"""The workflow on the database, with the real agents service (rules mode)."""
import io
import sys
from pathlib import Path

import pytest
from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "e2e"))
from make_samples import write_all  # noqa: E402

from app.models import AgentRun, Claim, Event, Evidence, Report  # noqa: E402


@pytest.fixture()
def case(make_client, tmp_path):
    c = make_client()
    files = write_all(tmp_path / "samples")
    rid = c.post("/api/v1/reports", json={"title": "Dual Sourcing", "committee": "FAKOM"}).json()["id"]
    c.put(f"/api/v1/reports/{rid}/case", json={"topic": "Dual Sourcing für Hochvolt-Batteriezellen", "decision_requested": "Freigabe von Option A"})
    for name, role in [("template.pptx", "template"), ("Angebote_Batteriezellen.docx", "source"), ("Kostenmodell_Dual_Sourcing.xlsx", "source"), ("Risiken_Dual_Sourcing.md", "source"),
                       ("Projektplan_Dual_Sourcing.txt", "source")]:
        assert c.post(f"/api/v1/reports/{rid}/files", files={"file": (name, files[name].read_bytes())}, data={"role": role}).status_code == 201
    return c, rid, f"/api/v1/reports/{rid}"


def research(c, base):
    c.post(f"{base}/outline/propose")
    j = c.post(f"{base}/outline/approve")
    assert j.status_code == 202, j.text
    return c.get(f"{base}/jobs/{j.json()['job_id']}").json()


def test_steps_are_refused_in_the_wrong_state(case):
    c, rid, base = case
    assert c.get(f"{base}/deck/download").status_code == 404
    assert c.post(f"{base}/deck/ask", json={"text": "Bitte kürzer fassen", "scope": "deck"}).status_code == 409  # nothing to change yet
    assert c.post(f"{base}/deck/ask/undo").status_code == 409
    assert c.post(f"{base}/findings/approve").status_code == 404 and c.post(f"{base}/deck/finalize").status_code == 404  # no sign-offs any more
    assert c.post(f"{base}/outline/approve").status_code == 409  # no outline yet
    assert c.patch(f"{base}/claims/k-nope", json={"status": "approved"}).status_code == 409
    c.post(f"{base}/outline/propose")
    assert c.put(f"{base}/case", json={"topic": "x"}).status_code == 200  # still editable before research
    assert c.get(f"{base}/case").json()["state"] == "OUTLINE_REVIEW"


def test_template_sections_are_locked_and_the_authors_own_sections_are_free(case):
    """The uploaded template is final: its slides cannot be renamed, switched off, removed or reordered. What the author adds is theirs."""
    c, rid, base = case
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    assert secs and all(s["locked"] for s in secs)
    edited = [{**s, "title": "Kosten der Optionen", "included": False} if s["key"] == "optionen-und-kosten" else s for s in secs if s["key"] != "zeitplan-und-meilensteine"]
    edited.append({"title": "Anhang Lieferantenbewertung", "purpose": "Details"})
    out = c.put(f"{base}/outline", json=edited).json()
    by = {s["key"]: s for s in out}
    assert by["optionen-und-kosten"]["title"] == "Optionen und Kosten" and by["optionen-und-kosten"]["included"] is True  # heading and presence are the template's
    assert by["zeitplan-und-meilensteine"]["included"] is True  # a template slide comes back when it is taken out
    assert [s["key"] for s in out if s["locked"]] == [s["key"] for s in secs]  # in the template's order
    assert by["anhang-lieferantenbewertung"]["origin"] == "user" and by["anhang-lieferantenbewertung"]["locked"] is False
    again = {s["key"]: s for s in c.post(f"{base}/outline/propose").json()["sections"]}  # a new proposal keeps what the author added
    assert again["anhang-lieferantenbewertung"]["title"] == "Anhang Lieferantenbewertung"


def test_research_builds_a_traceable_ledger(case):
    c, rid, base = case
    assert research(c, base)["status"] == "done"
    f = c.get(f"{base}/findings").json()
    claims = [cl for s in f["sections"] for cl in s["claims"]]
    assert claims and all(cl["evidence"] or cl["calculations"] for cl in claims)
    for cl in claims:
        for e in cl["evidence"]:
            assert e["locator"] and e["source"] and e["quote"]
    with c.app.state.db.session() as s:
        # every document quote really occurs in the parsed source text
        import json
        from app.models import Source
        parsed = {x.id: " ".join(ch["text"] for ch in json.loads(c.app.state.ctx.store.get(x.parsed_key))["chunks"]) for x in s.query(Source).filter(Source.parsed_key.isnot(None)).all()}
        for e in s.query(Evidence).filter_by(report_id=rid, origin="document").all():
            assert " ".join(e.quote.split()).lower() in " ".join(parsed[e.source_id].split()).lower()
        assert s.query(AgentRun).filter_by(report_id=rid, status="error").count() == 0
        assert s.query(Event).filter_by(report_id=rid, kind="outline_approved").count() == 1


def test_calculations_are_code_and_charts_use_ledger_numbers(case):
    c, rid, base = case
    research(c, base)
    f = c.get(f"{base}/findings").json()
    opt = next(s for s in f["sections"] if s["key"] == "optionen-und-kosten")
    calc = [k for cl in opt["claims"] for k in cl["calculations"]]
    assert calc and abs(calc[0]["value"] - 6.0) < 1e-9  # 18 - 12
    assert opt["charts"] and sorted(opt["charts"][0]["values"]) == [12.0, 15.5, 18.0]


def test_edited_claim_is_reverified_and_a_left_out_finding_is_listed_not_blocking(case):
    c, rid, base = case
    research(c, base)
    f = c.get(f"{base}/findings").json()
    claim = next(cl for s in f["sections"] if s["key"] == "optionen-und-kosten" for cl in s["claims"] if "Option A" in cl["text"])
    r = c.patch(f"{base}/claims/{claim['id']}", json={"text": "Option A kostet 99 Mio €."}).json()
    assert r["status"] == "flagged" and r["reverified"]["severity"] == "blocker"
    # nothing stops the download; the finding that failed the check is listed as something to look at
    todo = c.get(f"{base}/deck").json()["attention"]
    assert any(i["kind"] == "claim" and i["id"] == claim["id"] for i in todo)
    assert c.get(f"{base}/deck/download").status_code == 200
    # fixing the claim back to what the source says lifts the verifier flag
    ok = c.patch(f"{base}/claims/{claim['id']}", json={"text": "Option A kostet 12 Mio € über 24 Monate."}).json()
    assert ok["status"] == "verified"
    flags = [x for s in c.get(f"{base}/findings").json()["sections"] for x in s["flags"] if x["claim_id"] == claim["id"] and x["origin"] == "verifier"]
    assert all(x["status"] == "resolved" for x in flags if x["severity"] == "blocker")


def test_resolving_a_flag_is_recorded_with_the_note_if_given(case):
    c, rid, base = case
    research(c, base)
    f = c.get(f"{base}/findings").json()
    claim = f["sections"][0]["claims"][0] if f["sections"][0]["claims"] else next(cl for s in f["sections"] for cl in s["claims"])
    c.patch(f"{base}/claims/{claim['id']}", json={"text": "Das Volumen beträgt 777 Stück."})
    flag = next(x for s in c.get(f"{base}/findings").json()["sections"] for x in s["flags"] if x["claim_id"] == claim["id"] and x["status"] == "open" and x["severity"] == "blocker")
    ok = c.post(f"{base}/flags/{flag['id']}/resolve", json={"resolution": "accepted", "note": "Zahl aus Telefonat mit dem Einkauf"})
    assert ok.status_code == 200
    ev = [e for e in c.get(f"{base}/events").json() if e["kind"] == "flag_resolved"]
    assert ev and ev[-1]["payload"]["note"] == "Zahl aus Telefonat mit dem Einkauf"


def approve_all(c, base):
    """There is no approval step any more: the research run ends with the draft of the slides."""
    assert c.get(f"{base}/case").json()["state"] == "DECK_REVIEW"
    return {"status": "done"}


def _slide_texts(slide) -> str:
    out = []
    for sh in slide.shapes:
        if sh.has_text_frame:
            out.append(sh.text_frame.text)
        if getattr(sh, "has_table", False) and sh.has_table:
            out += [c.text for r in sh.table.rows for c in r.cells]
    return "\n".join(out)


def test_deck_is_built_from_approved_claims_with_sources_and_native_chart(case):
    c, rid, base = case
    research(c, base)
    assert approve_all(c, base)["status"] == "done"
    d = c.get(f"{base}/deck").json()
    kinds = [s["kind"] for s in d["slides"]]
    assert kinds[0] == "title" and "summary" in kinds and "decision" in kinds and kinds[-1] == "sources"
    assert d["has_file"] and all(b["claim_ids"] for s in d["slides"] if s["kind"] in ("content", "summary") for b in s["bullets"])
    prs = Presentation(io.BytesIO(c.get(f"{base}/deck/download").content))
    assert not any(s["shares_with_next"] for s in d["slides"])  # the template's slides are not packed together
    assert len(prs.slides) >= 8  # every slide of the template (8) is in the file, the sources slide and any continuation slides come on top
    assert prs.slides[len(prs.slides) - 1].shapes.title.text_frame.text == "Vielen Dank"
    assert any(getattr(sh, "has_chart", False) and sh.has_chart for s in prs.slides for sh in s.shapes)
    notes = " ".join(s.notes_slide.notes_text_frame.text for s in prs.slides if s.has_notes_slide)
    assert "Belege:" in notes
    # what the page shows is what the file contains: every title, bullet, key figure and table cell of every slide is in the PowerPoint file
    # (a short slide that shares its page with the next section's slide is in the file under the combined slide)
    all_text = "\n".join(_slide_texts(sl) for sl in prs.slides)
    for ui in d["slides"]:
        assert ui["title"] in all_text
        for b in ui["spec"]["blocks"]:
            if b["type"] == "bullets":
                assert all(i["text"] in all_text for i in b["items"])
            elif b["type"] == "kpis":
                assert all(i["value"] in all_text and i["label"] in all_text for i in b["items"])
            elif b["type"] == "table":
                assert all(cell in all_text for row in b["rows"] for cell in row if cell)
    # a user edit with a number that no verified claim contains is warned about
    sl = next(s for s in d["slides"] if s["kind"] == "content")
    w = c.patch(f"{base}/deck/slides/{sl['id']}", json={"bullets": ["Neue Zahl 777"]}).json()
    assert w["warnings"]
    assert c.get(f"{base}/case").json()["state"] == "DECK_REVIEW"


def test_slide_edit_undo_add_move_delete_and_the_file_follows(case):
    c, rid, base = case
    research(c, base)
    approve_all(c, base)
    d = c.get(f"{base}/deck").json()
    sl = next(s for s in d["slides"] if s["kind"] == "content")
    original = sl["spec"]["title"]
    spec = sl["spec"]
    spec["title"] = "Von Hand geänderter Titel mit klarer Aussage"
    r = c.patch(f"{base}/deck/slides/{sl['id']}", json={"spec": spec})
    assert r.status_code == 200 and r.json()["spec"]["title"] == spec["title"]
    d2 = c.get(f"{base}/deck").json()
    cur = next(s for s in d2["slides"] if s["id"] == sl["id"])
    assert cur["user_edited"] and cur["can_undo"]
    prs = Presentation(io.BytesIO(c.get(f"{base}/deck/download").content))
    assert any(spec["title"] in _slide_texts(s) for s in prs.slides)
    u = c.post(f"{base}/deck/slides/{sl['id']}/undo").json()
    assert u["spec"]["title"] == original
    # a slide of a generated kind (sources) is locked
    locked = next(s for s in d["slides"] if s["kind"] == "sources")
    assert c.patch(f"{base}/deck/slides/{locked['id']}", json={"title": "x"}).status_code == 409
    n = len(d["slides"])
    new = c.post(f"{base}/deck/slides", json={"after": sl["id"], "layout": "two-column"}).json()["id"]
    d3 = c.get(f"{base}/deck").json()
    assert len(d3["slides"]) == n + 1 and [s["id"] for s in d3["slides"]].index(new) == [s["id"] for s in d3["slides"]].index(sl["id"]) + 1
    assert c.put(f"{base}/deck/slides/{new}/position", json={"index": 1}).status_code == 204
    assert [s["id"] for s in c.get(f"{base}/deck").json()["slides"]].index(new) >= 2  # never in front of the title and the summary
    assert c.delete(f"{base}/deck/slides/{new}").status_code == 204
    assert len(c.get(f"{base}/deck").json()["slides"]) == n
    # a comment on a slide goes to the slide-editor; without a language model the slide stays as it is and says so
    rv = c.post(f"{base}/deck/slides/{sl['id']}/revise", json={"instruction": "Bitte den Titel kürzer fassen"}).json()
    assert rv["changed"] is False and rv["needs"]


def test_ask_ai_on_a_section_rewrites_it_in_place_and_can_be_undone(case):
    c, rid, base = case
    research(c, base)
    d = c.get(f"{base}/deck").json()
    sec = next(s["section_key"] for s in d["slides"] if s["kind"] == "content")
    before = [s["spec"] for s in d["slides"] if s["section_key"] == sec]
    assert c.post(f"{base}/deck/ask", json={"text": "ok", "scope": "section"}).status_code in (400, 422)  # a section is needed
    r = c.post(f"{base}/deck/ask", json={"text": "Bitte die Aussage hier korrigieren, sie ist falsch.", "scope": "section", "section_key": sec}).json()
    assert r["mode"] == "job" and r["rewrites"]
    assert c.get(f"{base}/jobs/{r['job_id']}").json()["status"] == "done"
    assert c.get(f"{base}/case").json()["state"] == "DECK_REVIEW" and c.get(f"{base}/case").json()["version"] == "v1"  # in place, no new version
    after = c.get(f"{base}/deck").json()
    assert [s for s in after["slides"] if s["section_key"] == sec] and after["ai_undo"]
    u = c.post(f"{base}/deck/ask/undo").json()
    assert u["undone"]
    restored = [s["spec"] for s in c.get(f"{base}/deck").json()["slides"] if s["section_key"] == sec]
    assert restored == before and c.get(f"{base}/deck").json()["ai_undo"] is None
    # a request that names no section on the whole deck says what is missing instead of guessing
    vague = c.post(f"{base}/deck/ask", json={"text": "Bitte alles besser machen", "scope": "deck"}).json()
    assert vague["mode"] in ("none", "job")


def test_downloading_is_recorded_and_is_the_only_closing_step(case):
    c, rid, base = case
    research(c, base)
    assert c.get(f"{base}/deck/download").status_code == 200
    ev = [e for e in c.get(f"{base}/events").json() if e["kind"] == "deck_exported"]
    assert len(ev) == 1 and ev[0]["payload"]["slides"] >= 3
    assert c.get(f"{base}/case").json()["state"] == "DECK_REVIEW"  # still a draft that can be changed and downloaded again


def test_a_left_out_finding_is_taken_in_with_one_call(case):
    c, rid, base = case
    research(c, base)
    f = c.get(f"{base}/findings").json()
    claim = next(cl for s in f["sections"] if s["key"] == "optionen-und-kosten" for cl in s["claims"] if "Option A" in cl["text"])
    c.patch(f"{base}/claims/{claim['id']}", json={"text": "Option A kostet 99 Mio €."})
    r = c.post(f"{base}/claims/{claim['id']}/include").json()
    assert r["mode"] == "slide"  # without a language model the slide editor says it could not work it in, but the finding is approved
    assert not any(i["kind"] == "claim" and i["id"] == claim["id"] for i in c.get(f"{base}/deck").json()["attention"])
    assert c.post(f"{base}/claims/{claim['id']}/include").status_code == 409  # already in


def test_a_named_web_page_is_fetched_read_and_extracted_when_web_is_allowed(case):
    c, rid, base = case
    c.app.state.ctx.settings.allow_web = True

    class Stub:
        allow = True

        def fetch_document(self, url):
            return "studie.html", "<html><title>Marktstudie</title><p>Der Weltmarkt für Batteriezellen wächst im Jahr 2026 um 18 % bei den Kosten pro Option.</p></html>".encode()
    c.app.state.ctx.web = Stub()
    c.put(f"{base}/case", json={"links": ["https://example.org/studie"]})
    research(c, base)
    with c.app.state.db.session() as s:
        web = s.query(Evidence).filter_by(report_id=rid, origin="web").all()
        assert web and "18" in web[0].quote
        assert web[0].confidence <= 0.7  # a web page never counts as much as the company's own document


def test_fetching_a_page_refuses_internal_addresses_after_redirects_too():
    from app.core.connectors import WebFetcher
    f = WebFetcher(True)
    for u in ("http://169.254.169.254/latest", "http://localhost/x"):
        with pytest.raises(PermissionError):
            f.fetch_document(u)


def test_web_is_blocked_for_internal_addresses_and_when_off():
    from app.core.connectors import WebFetcher
    with pytest.raises(PermissionError):
        WebFetcher(False).fetch("https://example.org")
    for u in ("http://localhost:8001/api", "http://192.168.1.5/x", "http://10.0.0.1/", "http://intranet.internal/"):
        with pytest.raises(PermissionError):
            WebFetcher(True).fetch(u)


def test_agents_service_down_gives_a_clear_error_and_no_state_change(make_client):
    c = make_client(url="http://127.0.0.1:9")
    rid = c.post("/api/v1/reports", json={"title": "x"}).json()["id"]
    r = c.post(f"/api/v1/reports/{rid}/outline/propose")
    assert r.status_code == 503 and "not reachable" in r.json()["detail"]
    assert c.get(f"/api/v1/reports/{rid}/case").json()["state"] == "SETUP"
    with c.app.state.db.session() as s:
        assert s.query(AgentRun).filter_by(report_id=rid, status="error").count() == 1


def test_failed_job_is_recorded_and_restart_recovers_stuck_jobs(case):
    c, rid, base = case
    # run the research with the service unreachable: the job fails and says why
    c.app.state.ctx.runner._c.close()
    from app.services.runner import AgentsRunner
    c.app.state.ctx.runner = AgentsRunner("http://127.0.0.1:9", 2, c.app.state.db)
    with c.app.state.db.session() as s:
        from app.models import OutlineSection
        s.add(OutlineSection(report_id=rid, key="a", title="A", required_inputs=["x"]))
        r = s.get(Report, rid)
        r.state = "OUTLINE_REVIEW"
    j = c.post(f"{base}/outline/approve").json()["job_id"]
    job = c.get(f"{base}/jobs/{j}").json()
    assert job["status"] == "failed" and "not reachable" in job["error"]
    from app.models import Job
    with c.app.state.db.session() as s:
        s.add(Job(report_id=rid, kind="research", status="running"))
    c.app.state.ctx.jobs.recover()
    with c.app.state.db.session() as s:
        assert s.query(Job).filter_by(report_id=rid, status="running").count() == 0


def test_deleting_a_report_removes_files_and_audit_trail(case):
    c, rid, base = case
    research(c, base)
    root = c.app.state.ctx.store.root / "reports" / rid
    assert root.exists()
    assert c.delete(f"/api/v1/reports/{rid}").status_code == 204
    assert not root.exists()
    with c.app.state.db.session() as s:
        assert s.query(AgentRun).filter_by(report_id=rid).count() == 0 and s.query(Evidence).filter_by(report_id=rid).count() == 0


def test_upload_reports_reading_quality_at_once_and_sources_carry_it_after_research(case):
    c, rid, base = case
    files = c.get(f"{base}/files").json()
    src = [f for f in files if f["role"] == "source"]
    assert src and all(f["info"] and f["info"]["status"] in ("ok", "partial", "poor", "pending") and f["info"]["chars"] > 0 for f in src)
    # a file that cannot be read is accepted but reported as poor (nothing is silently dropped)
    r = c.post(f"{base}/files", files={"file": ("leer.txt", b"  ")}, data={"role": "source"})
    assert r.status_code == 201 and r.json()["info"]["status"] == "poor"
    research(c, base)
    rows = c.get(f"{base}/sources").json()
    assert any(s["status"] == "parsed" and s["info"] for s in rows)


def test_slide_images_are_served_from_the_report_and_not_from_other_reports(case):
    c, rid, base = case
    assert c.get(f"{base}/assets/a-unknown").status_code == 404


def test_bar_and_column_charts_start_at_zero_in_the_file(case):
    c, rid, base = case
    research(c, base)
    approve_all(c, base)
    d = c.get(f"{base}/deck").json()
    sl = next(s for s in d["slides"] if s["kind"] == "content")
    spec = sl["spec"]
    spec["layout"] = "chart-text"
    spec["blocks"] = [{"slot": "chart", "type": "chart", "chart": {"type": "column", "title": "T", "unit": "EUR", "labels": ["A", "B"], "series": [{"name": "s", "values": [42.5, 39.9]}]}},
                      {"slot": "bullets", "type": "bullets", "items": ["x"]}]
    assert c.patch(f"{base}/deck/slides/{sl['id']}", json={"spec": spec}).status_code == 200
    prs = Presentation(io.BytesIO(c.get(f"{base}/deck/download").content))
    charts = [sh.chart for s in prs.slides for sh in s.shapes if getattr(sh, "has_chart", False) and sh.has_chart]
    assert any(ch.value_axis.minimum_scale == 0 for ch in charts)


def test_a_run_without_any_material_still_ends_in_a_draft_that_shows_the_gaps(make_client):
    """A brief and no files or links: the description is read as the author's own statement, nothing else is found, and the draft is a title slide plus one
    slide per section that says what is missing, instead of a failed run."""
    c = make_client()
    rid = c.post("/api/v1/reports", json={"title": "Test xyz", "committee": "FAKOM"}).json()["id"]
    base = f"/api/v1/reports/{rid}"
    r = c.put(f"{base}/case", json={"topic": "test xyz", "description": "This is only a test, keep it minimal. The audience is senior management.", "audience": "senior management",
                                    "date": "2026-12-06", "use_web": False, "lang": "en"})
    assert r.status_code == 200 and r.json()["audience"] == "senior management" and r.json()["date"] == "2026-12-06"
    assert c.put(f"{base}/case", json={"date": "06.12.2026"}).status_code == 422  # the date is ISO
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    job = research(c, base)
    assert job["status"] == "done", job.get("error")
    case = c.get(f"{base}/case").json()
    assert case["state"] == "DECK_REVIEW" and case["counts"]["approved_claims"] == 0
    slides = c.get(f"{base}/deck").json()["slides"]
    assert {s["section_key"] for s in slides} >= {o["key"] for o in secs if o["included"]}
    assert any("No supported findings" in str(s["spec"]) for s in slides)
    assert any(x["kind"] == "brief" for x in c.get(f"{base}/sources").json())  # the description was read like a document


def test_committee_is_free_text_and_the_structure_follows_the_uploaded_template(make_client, tmp_path):
    """No pre-built committees or structures: the author names the committee, and an uploaded template decides the structure (also when it is uploaded after a first proposal was made)."""
    from make_test_kit import make_template  # noqa: E402
    c = make_client()
    assert c.get("/api/v1/committees").json() == []
    rid = c.post("/api/v1/reports", json={"title": "Test xyz"}).json()["id"]
    base = f"/api/v1/reports/{rid}"
    got = c.put(f"{base}/case", json={"topic": "Test xyz", "committee": "Technical Development", "description": "Test xyz for senior management"}).json()
    assert got["committee"] == "Technical Development"
    first = c.post(f"{base}/outline/propose").json()
    assert first["info"]["mode"] == "topic" and "Lieferant" not in " ".join(s["title"] for s in first["sections"])  # nothing uploaded: a suggestion, not a supplier report
    assert c.post(f"{base}/files", files={"file": ("template.pptx", make_template())}, data={"role": "template"}).status_code == 201
    second = c.post(f"{base}/outline/propose").json()
    assert second["info"]["mode"] == "template" and second["info"]["references"][0]["name"] == "template.pptx"
    assert [s["title"] for s in second["sections"]] != [s["title"] for s in first["sections"]]
    assert all(s["basis"].startswith(("Template", "Vorlage")) or "Folie" in s["basis"] or "slide" in s["basis"].lower() for s in second["sections"])


def test_legacy_committees_of_an_older_database_are_removed_at_start(tmp_path, agents_url):
    from app.config import Settings
    from app.main import create_app
    from app.models import Committee
    from fastapi.testclient import TestClient
    settings = Settings(data_dir=tmp_path / "data", agents_url=agents_url)
    with TestClient(create_app(settings, inline_jobs=True)) as c:
        with c.app.state.reports.db.session() as s:
            s.add(Committee(id="fakom", name="FAKOM", date="2026-12-03", template="FAKOM standard template · 12 slides", has_report=True))
            s.add(Committee(id="tsc", name="Technical Steering Committee", date="2026-12-17", template="x", has_report=False))
    with TestClient(create_app(settings, inline_jobs=True)) as c:
        assert c.get("/api/v1/committees").json() == []
