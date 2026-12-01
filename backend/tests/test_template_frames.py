"""An uploaded PowerPoint template is final: all its slides stay, in order, word for word, and the content is filled into its own places."""
import io

import pytest
from pptx import Presentation

from app.core.slides import frames, normalise
from app.core.slides.fidelity import check_frames
from app.core.slides.render_frames import build_frames_pptx

from .blank_template import make_blank_template

TPL = make_blank_template()
CL = lambda t: {"text": t, "claim_ids": ["c1"]}  # noqa: E731
SP = lambda d: normalise(d, "de")[0]  # noqa: E731
PROMPTS = ("[Aktuelle Lage", "[Warum jetzt", "[Kernaussagen", "[Kosten je Option", "[Meilensteine", "[Gremium")


def texts(prs) -> list[str]:
    out = []
    for s in prs.slides:
        parts = [sh.text_frame.text for sh in s.shapes if sh.has_text_frame]
        parts += [c.text for sh in s.shapes if sh.has_table for r in sh.table.rows for c in r.cells]
        out.append("\n".join(parts))
    return out


def groups() -> dict:
    return {
        3: [SP({"layout": "exec-summary", "kind": "summary", "title": "Dual Sourcing senkt das Ausfallrisiko um 80 %", "blocks": [
            {"slot": "kpis", "type": "kpis", "items": [{"value": "80", "unit": "%", "label": "weniger Ausfallrisiko", "claim_ids": ["c1"]}, {"value": "12,0", "unit": "Mio. €", "label": "Mehrkosten p.a.", "claim_ids": ["c1"]}]},
            {"slot": "bullets", "type": "bullets", "items": [CL("Dual Sourcing ist die wirtschaftlichste Option")]},
            {"slot": "callout", "type": "callout", "title": "Beschluss", "text": "Dual Sourcing freigeben", "tone": "decision", "claim_ids": ["c1"]}]})],
        4: [SP({"layout": "two-column", "title": "Lieferengpass", "blocks": [
            {"slot": "bullets", "type": "bullets", "items": [CL("Single Source bei Chip X")]}, {"slot": "bullets2", "type": "bullets", "items": [CL("Zwei Ausfälle 2025")]}]})],
        5: [SP({"layout": "table", "title": "Drei Optionen", "blocks": [{"slot": "table", "type": "table", "header": ["Option", "Beschreibung", "Kosten (€)", "Risiko"],
                                                                         "rows": [["A", "Single Source", "0", "hoch"], ["B", "Zweiter Lieferant", "12,0 Mio.", "niedrig"]], "claim_ids": ["c1"]}]})],
        6: [SP({"layout": "text-chart", "title": "Kosten", "blocks": [{"slot": "bullets", "type": "bullets", "items": [CL("B ist günstiger als C")]},
                                                                      {"slot": "chart", "type": "chart", "chart": {"type": "column", "title": "Kosten", "unit": "Mio. €", "labels": ["A", "B", "C"], "series": [{"name": "Kosten", "values": [0, 12, 80]}]}, "claim_ids": ["c1"]}]})],
        7: [SP({"layout": "bullets", "title": "Risiken", "blocks": [{"slot": "bullets", "type": "bullets", "items": [CL("Lieferant fällt aus")]}]})],
        8: [SP({"layout": "bullets", "title": "Zeitplan", "blocks": [{"slot": "bullets", "type": "bullets", "items": [CL("Q1 2027 Ausschreibung")]}]})],
        9: [SP({"layout": "decision", "kind": "decision", "title": "Beschluss", "blocks": [{"slot": "callout", "type": "callout", "title": "Beschlussvorschlag", "text": "Dual Sourcing wird freigegeben.", "tone": "decision"}]})],
    }


def test_every_slide_of_the_blank_template_is_read_with_its_role_and_its_places():
    plan = frames.analyse(TPL)
    roles = [f["role"] for f in plan["frames"]]
    assert roles == ["cover", "agenda", "summary", "content", "content", "content", "content", "content", "decision", "static", "closing"]
    f4 = plan["frames"][3]
    assert [r["label"] for r in f4["regions"]] == ["Situation", "Anlass / Problemstellung"] and all(r["kind"] == "text" for r in f4["regions"])
    f5 = plan["frames"][4]
    assert f5["regions"][0]["kind"] == "table" and f5["regions"][0]["header"] == ["Option", "Beschreibung", "Kosten (€)", "Risiko"]
    f6 = plan["frames"][5]
    assert [r["kind"] for r in f6["regions"]] == ["text", "chart"]


def test_the_template_is_the_report_all_slides_in_order_with_its_own_wording_and_the_content_in_its_places():
    out = build_frames_pptx(TPL, groups(), cover=SP({"kind": "title", "title": "Chip-Versorgung sichern", "subtitle": "Technischer Vorstand"}), lang="de")
    assert check_frames(TPL, out) == []
    prs = Presentation(io.BytesIO(out))
    tx = texts(prs)
    assert len(prs.slides) == 11
    for head in ("Agenda", "Management Summary", "Ausgangslage und Anlass", "Optionen im Überblick", "Wirtschaftlichkeit", "Risiken und Maßnahmen", "Zeitplan und Meilensteine", "Beschlussvorschlag", "Anhang", "Vielen Dank"):
        assert any(head in t for t in tx)
    assert "Situation" in tx[3] and "Anlass / Problemstellung" in tx[3] and "Single Source bei Chip X" in tx[3] and "Zwei Ausfälle 2025" in tx[3]  # each place has its own content
    tbl = next(sh for sh in prs.slides[4].shapes if sh.has_table).table
    assert [c.text for c in tbl.rows[0].cells] == ["Option", "Beschreibung", "Kosten (€)", "Risiko"] and tbl.rows[2].cells[1].text == "Zweiter Lieferant"
    ch = next(sh for sh in prs.slides[5].shapes if getattr(sh, "has_chart", False) and sh.has_chart).chart
    assert list(ch.plots[0].categories) == ["A", "B", "C"] and list(ch.plots[0].series[0].values) == [0, 12, 80]
    assert not any(p in t for t in tx for p in PROMPTS)  # no instruction text of the template is left in the report
    assert "Chip-Versorgung sichern" in tx[0] and "Gremienvorlage Technische Entwicklung" in tx[0]  # the template's own cover title stays, the topic comes where it asks for it


def test_a_long_section_continues_on_copies_of_the_slide_and_a_long_table_repeats_its_header():
    many = [CL(f"Meilenstein {i}: Ausschreibung, Bewertung der Angebote und Verhandlung mit den Lieferanten bis zum Quartalsende abschließen und dokumentieren " * 2) for i in range(1, 8)]
    g = groups()
    g[8] = [SP({"layout": "bullets", "title": "Zeitplan", "blocks": [{"slot": "bullets", "type": "bullets", "items": many}]})]
    g[5] = [SP({"layout": "table", "title": "Optionen", "blocks": [{"slot": "table", "type": "table", "header": ["a", "b", "c", "d"], "rows": [[f"Option {i}", "Beschreibung", f"{i},0", "mittel"] for i in range(1, 11)], "claim_ids": ["c1"]}]})]
    out = build_frames_pptx(TPL, g, lang="de")
    prs = Presentation(io.BytesIO(out))
    tx = texts(prs)
    assert sum("Zeitplan und Meilensteine" in t for t in tx) >= 2 and all(f"Meilenstein {i}:" in "\n".join(tx) for i in range(1, 8))
    assert sum("Optionen im Überblick" in t for t in tx) >= 2
    for s in prs.slides:  # every copy of the table slide keeps the template's header and carries rows
        for sh in s.shapes:
            if sh.has_table:
                assert [c.text for c in sh.table.rows[0].cells] == ["Option", "Beschreibung", "Kosten (€)", "Risiko"]
    assert all(f"Option {i}" in "\n".join(tx) for i in range(1, 11))
    assert check_frames(TPL, out) == []


def test_content_the_slide_has_no_place_for_gets_an_additional_slide_in_the_look_of_the_template():
    g = groups()
    g[5] = [SP({"layout": "table-text", "title": "Optionen", "blocks": [{"slot": "table", "type": "table", "header": ["a", "b", "c", "d"], "rows": [["A", "x", "1", "n"]], "claim_ids": ["c1"]},
                                                                      {"slot": "bullets", "type": "bullets", "items": [CL("Fazit zu den Optionen")]}]})]
    prs = Presentation(io.BytesIO(build_frames_pptx(TPL, g, lang="de")))
    tx = texts(prs)
    assert len(prs.slides) == 12 and "Fazit zu den Optionen" in tx[5]  # the slide after the table slide carries what the table slide has no place for


def test_a_frame_without_content_shows_a_marker_instead_of_the_prompt_and_keeps_its_heading():
    g = groups()
    del g[8]
    prs = Presentation(io.BytesIO(build_frames_pptx(TPL, g, lang="de")))
    t = texts(prs)[7]
    assert "Zeitplan und Meilensteine" in t and "Offen" in t and "[Meilensteine" not in t


def test_a_previous_report_as_the_template_keeps_its_structure_and_look_and_drops_its_old_figures():
    first = build_frames_pptx(TPL, groups(), cover=SP({"kind": "title", "title": "Alter Bericht", "subtitle": "x"}), lang="de")  # a finished report: the 'previous report'
    plan = frames.analyse(first, "previous")
    assert [f["role"] for f in plan["frames"]][2:4] == ["summary", "content"]
    g = {4: [SP({"layout": "two-column", "title": "Neue Aussage zur Lage", "blocks": [
        {"slot": "bullets", "type": "bullets", "items": [CL("Neue Lage")]}, {"slot": "bullets2", "type": "bullets", "items": [CL("Neuer Anlass")]}]})],
         5: [SP({"layout": "table", "title": "Neue Optionen", "blocks": [{"slot": "table", "type": "table", "header": ["Option", "Beschreibung", "Kosten (€)", "Risiko"],
                                                                         "rows": [["X", "Neu", "5,0 Mio.", "mittel"]], "claim_ids": ["c1"]}]})]}
    out = build_frames_pptx(first, g, plan=plan, lang="de")
    prs = Presentation(io.BytesIO(out))
    tx = "\n".join(texts(prs))
    assert len(prs.slides) == 11 and "Neue Lage" in tx and "Neuer Anlass" in tx and "Neue Aussage zur Lage" in tx
    assert "Single Source bei Chip X" not in tx and "Zweiter Lieferant" not in tx  # nothing of the old report's content
    assert "Agenda" in tx and "Vielen Dank" in tx  # its fixed slides stay


# ------------------------------------------------------------------------------------------------ the whole workflow
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "e2e"))
from make_samples import write_all  # noqa: E402

from .test_pipeline import research  # noqa: E402

SOURCES = ["Angebote_Batteriezellen.docx", "Kostenmodell_Dual_Sourcing.xlsx", "Risiken_Dual_Sourcing.md", "Projektplan_Dual_Sourcing.txt"]
CONTENT = ["Ausgangslage und Anlass", "Optionen im Überblick", "Wirtschaftlichkeit", "Risiken und Maßnahmen", "Zeitplan und Meilensteine"]


def _report(make_client, tmp_path, uploads: list[tuple[str, bytes, str]]):
    c = make_client()
    files = write_all(tmp_path / "samples")
    rid = c.post("/api/v1/reports", json={"title": "Dual Sourcing", "committee": "FAKOM"}).json()["id"]
    c.put(f"/api/v1/reports/{rid}/case", json={"topic": "Dual Sourcing für Hochvolt-Batteriezellen", "decision_requested": "Freigabe von Option A"})
    for name in SOURCES:
        assert c.post(f"/api/v1/reports/{rid}/files", files={"file": (name, files[name].read_bytes())}, data={"role": "source"}).status_code == 201
    for name, data, role in uploads:
        assert c.post(f"/api/v1/reports/{rid}/files", files={"file": (name, data)}, data={"role": role}).status_code == 201
    return c, rid, f"/api/v1/reports/{rid}"


def test_a_blank_template_gives_exactly_its_slides_as_locked_sections_and_suggestions_are_only_offered(make_client, tmp_path):
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", TPL, "template")])
    out = c.post(f"{base}/outline/propose").json()
    assert [s["title"] for s in out["sections"]] == CONTENT and all(s["locked"] and s["included"] for s in out["sections"])
    info = out["info"]
    assert info["structure"] == "frames" and info["frame_source"] == "template" and len(info["frames"]) == 11
    assert [f["role"] for f in info["frames"]][:3] == ["cover", "agenda", "summary"]
    assert all(s["included"] for s in out["sections"]) and all("title" in x for x in info["suggestions"])  # suggestions are a list for the author, not sections
    assert not any(x["title"] in [s["title"] for s in out["sections"]] for x in info["suggestions"])


def test_the_finished_file_is_the_template_filled_for_the_whole_workflow(make_client, tmp_path):
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", TPL, "template")])
    assert research(c, base)["status"] == "done"
    data = c.get(f"{base}/deck/download").content
    prs = Presentation(io.BytesIO(data))
    assert check_frames(TPL, data) == []  # every slide, heading, label and table header of the template is there, unchanged
    tx = texts(prs)
    for head in ["Agenda", "Management Summary", *CONTENT, "Beschlussvorschlag", "Anhang", "Vielen Dank"]:
        assert any(head in t for t in tx), head
    assert not any(p in t for t in tx for p in PROMPTS)
    d = c.get(f"{base}/deck").json()
    assert [s["section"] for s in d["slides"] if s["kind"] == "content"][:1] == [CONTENT[0]]


def test_only_a_previous_report_gives_its_slides_as_the_structure_and_the_template_wins_when_both_are_there(make_client, tmp_path):
    previous = build_frames_pptx(TPL, groups(), cover=SP({"kind": "title", "title": "Bericht 2025", "subtitle": "x"}), lang="de")
    c, rid, base = _report(make_client, tmp_path, [("Bericht2025.pptx", previous, "prior_report")])
    out = c.post(f"{base}/outline/propose").json()
    assert out["info"]["frame_source"] == "previous" and len(out["sections"]) >= 5 and all(s["locked"] for s in out["sections"])
    assert {s["title"] for s in out["sections"]} >= {"Optionen im Überblick", "Wirtschaftlichkeit"}
    c2, rid2, base2 = _report(make_client, tmp_path / "b", [("Vorlage.pptx", TPL, "template"), ("Bericht2025.pptx", previous, "prior_report")])
    both = c2.post(f"{base2}/outline/propose").json()
    assert both["info"]["frame_source"] == "template" and both["info"]["mode"] == "both" and [s["title"] for s in both["sections"]] == CONTENT


# ------------------------------------------------------------------------------------------------ a template built like the committee's own (heading on the layout, boxes with labels, empty placeholders)
from app.services import frameplan  # noqa: E402

from .cto_template import make_cto_template  # noqa: E402

CTO = make_cto_template()


def test_a_template_with_the_heading_on_the_layout_and_empty_placeholders_in_labelled_boxes_is_read_correctly():
    plan = frames.analyse(CTO)
    f = plan["frames"]
    assert [x["role"] for x in f] == ["cover", "summary", "summary", "content", "content"]
    assert f[1]["title"] == "Executive Summary" and f[1]["title_shape"] is None  # the heading is drawn by the layout
    assert [r["label"] for r in f[1]["regions"]] == ["Topic:", "Situation/Options:", "Recommendation for a Resolution:"]  # the first line of the box around each place
    assert f[1]["regions"][1]["prompt"] == "[Describe the situation and its origin/cause]"  # the prompt text lives on the layout
    assert [r["kind"] for r in f[2]["regions"]] == ["text", "text", "image", "text"] and f[2]["regions"][2]["label"] == "Image:"
    assert [r["label"] for r in f[3]["regions"]] == ["Risk Assessment:"] and [r["label"] for r in f[4]["regions"]] == ["Cost Situation:", "Scheduling Situation:"]


def test_sections_of_slides_with_the_same_heading_are_named_after_what_they_ask_for_and_the_page_text_is_true_to_the_template():
    plan = frames.analyse(CTO)
    plan["file"] = {"id": "f", "name": "Template CTO_English.pptx"}
    secs = frameplan.frame_sections(plan, "en")
    assert [s["frame"]["n"] for s in secs] == [3, 4, 5]  # slide 2 is the summary the deck writes itself
    assert [s["title"] for s in secs] == ["Executive Summary: Topic / Situation/Options / Image", "Managementzusammenfassung: Risk Assessment", "Managementzusammenfassung: Cost Situation / Scheduling Situation"]
    assert len({s["key"] for s in secs}) == 3 and "risk" in secs[1]["key"] and "cost" in secs[2]["key"]  # the analysis finds material by these words
    assert "overarching risk" in secs[1]["purpose"] and "Estimate which/how many costs" in secs[2]["purpose"]
    said = frameplan.reading(plan, "en")
    assert "5 slides" in said["reading"] and "Template CTO_English.pptx" in said["reading"] and any("share the heading" in p for p in said["open_points"])


def test_the_summary_fills_topic_with_its_message_the_recommendation_with_its_conclusion_and_the_situation_with_the_points():
    g = {2: [SP({"layout": "exec-summary", "kind": "summary", "title": "Dual Sourcing senkt das Ausfallrisiko um 80 %", "blocks": [
            {"slot": "bullets", "type": "bullets", "items": [CL("Single Source bei Chip X"), CL("Zwei Ausfälle 2025")]},
            {"slot": "callout", "type": "callout", "title": "Empfehlung", "text": "Dual Sourcing freigeben", "tone": "decision", "claim_ids": ["c1"]}]})],
         4: [SP({"layout": "bullets", "title": "Risiko", "blocks": [{"slot": "bullets", "type": "bullets", "items": [CL("Lieferant fällt aus")]}]})]}
    out = build_frames_pptx(CTO, g, cover=SP({"kind": "title", "title": "Chip-Versorgung", "subtitle": "CTO"}), lang="de")
    assert check_frames(CTO, out) == []
    prs = Presentation(io.BytesIO(out))
    assert len(prs.slides) >= 5
    s2 = prs.slides[1]
    by = {int(sh.shape_id): sh.text_frame.text for sh in s2.shapes if sh.has_text_frame}
    texts_of_s2 = list(by.values())
    assert any("Dual Sourcing senkt das Ausfallrisiko" in t for t in texts_of_s2)  # topic
    sit = next(t for t in texts_of_s2 if "Single Source bei Chip X" in t)
    assert "Zwei Ausfälle 2025" in sit and "Dual Sourcing freigeben" not in sit  # the situation holds the points, not the recommendation
    assert any(t.strip() == "Dual Sourcing freigeben" for t in texts_of_s2)  # the recommendation holds the conclusion, without repeating the label
    assert any("Topic:" in t for t in texts_of_s2) and any("Recommendation for a Resolution:" in t for t in texts_of_s2)  # the template's own labels are still there
    assert any("Executive Summary" in sh.text_frame.text for sh in prs.slides[1].slide_layout.shapes if sh.has_text_frame)
