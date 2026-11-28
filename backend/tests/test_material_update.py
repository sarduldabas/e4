"""Material added after the first draft: only the new files are read, the impact is shown per section, and only the chosen sections are written again."""
import io
import time

from docx import Document

from app.models import AgentRun, Claim, Slide

from .test_pipeline import case, research  # noqa: F401  (fixtures and helpers)


def _docx(title: str, lines: list[str]) -> bytes:
    d = Document()
    d.add_heading(title, 1)
    for ln in lines:
        d.add_paragraph(ln)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


NEW = _docx("Nachtrag Angebot Lieferant B", [
    "Optionen und Kosten: Option A kostet nach dem Nachtrag 13,5 Mio € über fünf Jahre, Option B kostet 14,2 Mio € über fünf Jahre.",
    "Risiken: Ein neues Risiko ist die Lieferzeit der Zellen aus Zwickau von 26 Wochen.",
])


def _wait(c, base, job_id):
    for _ in range(240):
        j = c.get(f"{base}/jobs/{job_id}").json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.5)
    raise AssertionError("job did not finish")


def _upload(c, base, name="Nachtrag.docx", data=NEW):
    assert c.post(f"{base}/files", files={"file": (name, data)}, data={"role": "source"}).status_code == 201


def test_new_files_are_listed_as_not_read_and_reading_changes_nothing_in_the_draft(case):
    c, rid, base = case
    research(c, base)
    assert c.get(f"{base}/material").json()["pending"] == []
    slides = [(x["id"], x["title"]) for x in c.get(f"{base}/deck").json()["slides"]]
    claims_before = c.get(f"{base}/findings").json()
    _upload(c, base)
    assert [f["name"] for f in c.get(f"{base}/material").json()["pending"]] == ["Nachtrag.docx"]

    j = _wait(c, base, c.post(f"{base}/material/read", json={}).json()["job_id"])
    assert j["status"] == "done", j
    m = c.get(f"{base}/material").json()
    assert m["pending"] == [] and len(m["updates"]) == 1
    u = m["updates"][0]
    assert u["status"] == "pending" and u["files"] == ["Nachtrag.docx"] and u["evidence_new"] > 0 and u["sections"]
    sec = next(iter(u["sections"].values()))
    assert sec["new"] > 0 and sec["level"] in ("high", "medium", "low") and sec["title"] and "edited_slides" in sec
    assert [(x["id"], x["title"]) for x in c.get(f"{base}/deck").json()["slides"]] == slides  # reading is free: no slide, no claim changed
    assert c.get(f"{base}/findings").json() == claims_before


def test_only_the_chosen_sections_are_written_again_and_the_rest_stays_byte_for_byte(case):
    c, rid, base = case
    research(c, base)
    _upload(c, base)
    assert _wait(c, base, c.post(f"{base}/material/read", json={}).json()["job_id"])["status"] == "done"
    u = c.get(f"{base}/material").json()["updates"][0]
    keys = list(u["sections"])
    pick = keys[0]
    all_keys = [s["key"] for s in c.get(f"{base}/outline").json() if s["included"]]
    before = {x["id"]: x for x in c.get(f"{base}/deck").json()["slides"]}
    other = {i: x for i, x in before.items() if x["section_key"] not in (pick, "_summary", "_decision", "_sources", "_changes", "_title")}
    assert other

    with c.app.state.db.session() as s:
        runs_before = s.query(AgentRun).filter_by(report_id=rid).count()
    j = _wait(c, base, c.post(f"{base}/material/updates/{u['id']}/apply", json={"sections": [pick]}).json()["job_id"])
    assert j["status"] == "done", j
    after = {x["id"]: x for x in c.get(f"{base}/deck").json()["slides"]}
    assert all(after[i]["spec"] == x["spec"] for i, x in other.items())  # the sections that were not chosen are untouched
    assert c.get(f"{base}/material").json()["updates"][0]["status"] == "applied" and c.get(f"{base}/material").json()["updates"][0]["applied"] == [pick]
    with c.app.state.db.session() as s:
        ran = [r.agent_id for r in s.query(AgentRun).filter_by(report_id=rid).order_by(AgentRun.created_at).all()][runs_before:]
    assert "source-planner" not in ran and "evidence-extractor" not in ran and "section-analyst" in ran  # no new research, only the chosen section is analysed
    assert ran.count("section-analyst") <= 4 and len(all_keys) > 1

    assert c.post(f"{base}/deck/ask/undo").status_code == 200  # the whole step is undone with one click
    assert {i: x["spec"] for i, x in {x["id"]: x for x in c.get(f"{base}/deck").json()["slides"]}.items()} == {i: x["spec"] for i, x in before.items()}


def test_nothing_new_to_read_and_the_wrong_state_are_refused(case):
    c, rid, base = case
    assert c.post(f"{base}/material/read", json={}).status_code == 409  # no draft yet
    research(c, base)
    j = c.post(f"{base}/material/read", json={}).json()["job_id"]
    assert _wait(c, base, j)["status"] == "failed"  # nothing new
    assert c.post(f"{base}/material/updates/mu-nope/apply", json={"sections": ["x"]}).status_code == 404


def test_a_dismissed_update_leaves_the_draft_and_is_not_offered_again(case):
    c, rid, base = case
    research(c, base)
    _upload(c, base)
    _wait(c, base, c.post(f"{base}/material/read", json={}).json()["job_id"])
    u = c.get(f"{base}/material").json()["updates"][0]
    assert c.post(f"{base}/material/updates/{u['id']}/dismiss").json()["status"] == "dismissed"
    assert c.get(f"{base}/material").json()["pending"] == []


def test_figures_that_differ_from_earlier_findings_are_reported_as_conflicts():
    from app.models import Evidence
    from app.services.update import _conflicts, _level
    old = [Evidence(id="e1", entity="Option A", value=12.0, unit="Mio €", period=None, statement="Option A kostet 12 Mio €")]
    new = [Evidence(id="e2", entity="option a", value=13.5, unit="Mio €", period=None, statement="Option A kostet 13,5 Mio €"),
           Evidence(id="e3", entity="Option B", value=14.0, unit="Mio €", period=None, statement="Option B kostet 14 Mio €")]
    c = _conflicts(new, old)
    assert len(c) == 1 and c[0]["old"] == 12.0 and c[0]["new"] == 13.5
    assert _level(1, 1, 1, 0, 0) == "high" and _level(2, 0, 0, 0, 0) == "medium" and _level(1, 0, 0, 0, 0) == "low" and _level(0, 0, 0, 0, 0) == "none"
