"""The analysis brief and the depth of the analysis: what the report must prove, how it steers every stage, and what is done when a section only lists facts."""
import io
import json

from docx import Document
from PIL import Image

from app.models import AgentRun, Event, SectionDraft
from app.services import depth

from .test_pipeline import case, research  # noqa: F401  (fixtures and helpers)


def test_the_brief_is_made_before_and_sharpened_after_the_reading_and_every_section_has_its_questions(case):
    c, rid, base = case
    research(c, base)
    b = c.get(f"{base}/analysis-brief").json()
    brief = b["brief"]
    assert brief["core_question"] and brief["case_type"] and brief["stage"] == "refine" and len(brief["narrative"]) >= 3
    keys = [s["key"] for s in c.get(f"{base}/outline").json() if s["included"]]
    assert [f["key"] for f in brief["sections"]] == keys and all(f["questions"] for f in brief["sections"]) and all(f["data"] != "unknown" for f in brief["sections"])
    with c.app.state.db.session() as s:
        stages = [e.payload["stage"] for e in s.query(Event).filter_by(report_id=rid, kind="analysis_brief").order_by(Event.created_at, Event.id).all()]
    assert stages[0] == "frame" and "refine" in stages[1:]


def test_the_questions_of_the_brief_reach_extraction_analysis_planning_and_the_red_team(case):
    c, rid, base = case
    research(c, base)
    with c.app.state.db.session() as s:
        runs = {}
        for r in s.query(AgentRun).filter_by(report_id=rid).all():
            runs.setdefault(r.agent_id, []).append(r.input or {})
    assert all(sec.get("questions") for sec in runs["evidence-extractor"][0]["sections"])
    assert runs["source-planner"][0]["brief"]["core_question"] and all(sec.get("questions") for sec in runs["source-planner"][0]["sections"])
    assert any(i["section"].get("questions") and i["brief"]["core_question"] for i in runs["section-analyst"])
    assert runs["red-team"][0]["core_question"] and "expected_questions" in runs["red-team"][0]


def test_each_section_records_how_deep_it_went_and_unanswered_questions_become_open_points(case):
    c, rid, base = case
    research(c, base)
    with c.app.state.db.session() as s:
        drafts = s.query(SectionDraft).filter_by(report_id=rid).all()
    assert drafts and all(d.quality and "questions" in d.quality and "problems" in d.quality for d in drafts)
    for d in drafts:
        for q in d.quality["questions"]:
            if q["status"] != "answered":
                assert any(q["text"] in p for p in d.open_points)  # the author is told what the analysis could not answer
    assert c.get(f"{base}/analysis-brief").json()["quality"]


def test_the_brief_covers_only_the_sections_that_are_rerun_and_keeps_the_others(case):
    c, rid, base = case
    research(c, base)
    before = {f["key"]: f for f in c.get(f"{base}/analysis-brief").json()["brief"]["sections"]}
    first = next(iter(before))
    assert c.post(f"{base}/research/rerun", json={"sections": [first]}).status_code in (200, 202)
    after = {f["key"] for f in c.get(f"{base}/analysis-brief").json()["brief"]["sections"]}
    assert after == set(before)


def _picture_report() -> bytes:
    d = Document()
    d.add_heading("Optionen und Kosten im Überblick", 1)
    d.add_paragraph("Abbildung: Vergleich der Optionen und Kosten für den zweiten Lieferanten, Werk Zwickau.")
    im = Image.new("RGB", (900, 520), (30, 90, 160))
    for x in range(0, 900, 60):
        for y in range(0, 520, 40):
            im.putpixel((x, y), (255, 255, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    d.add_picture(io.BytesIO(b.getvalue()))
    d.add_paragraph("Option A kostet 12 Mio € und Option B kostet 14 Mio € über fünf Jahre.")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_a_picture_from_the_material_is_chosen_for_its_section_and_placed_on_a_slide_without_a_model(case):
    c, rid, base = case
    assert c.post(f"{base}/files", files={"file": ("Optionen_Abbildung.docx", _picture_report())}, data={"role": "source"}).status_code == 201
    research(c, base)
    lib = c.get(f"{base}/assets").json()
    chosen = [a for a in lib if a["kind"] == "image" and a["chosen"] and a["section_key"]]
    assert chosen, [(a["kind"], a["treatment"], a["chosen"], a["section_key"]) for a in lib]
    d = c.get(f"{base}/deck").json()
    placed = [b for s in d["slides"] for b in (s["spec"] or {}).get("blocks", []) if b.get("type") == "image"]
    assert placed and all(p["asset_id"] in {a["id"] for a in chosen} for p in placed)
    assert len({p["asset_id"] for p in placed}) == len(placed)  # a picture appears once


# ------------------------------------------------------------------------------------------------ the depth check (pure code)
EV = [{"id": f"e{i}", "statement": f"Option {n} kostet {v} Mio €", "value": v, "unit": "Mio €", "entity": f"Option {n}"} for i, (n, v) in enumerate([("A", 12.0), ("B", 14.0), ("C", 15.5)], 1)]
SEC = {"key": "options", "title": "Optionen", "questions": ["Was kostet jede Option?", "Wo liegt der Break-even?"], "visual": "comparison"}


def test_a_section_that_lists_facts_without_comparing_them_is_sent_back():
    draft = {"headline": "Die Kosten der Optionen", "claims": [{"id": "k1", "text": "Option A kostet 12 Mio €", "kind": "number", "evidence_ids": ["e1"], "calc_ids": []}],
             "charts": [], "answers": [{"question_id": "q1", "status": "answered", "claim_ids": ["k1"]}]}
    p = depth.problems("de", draft, EV, [], SEC)
    text = " ".join(p)
    assert "vergleicht" in text and "Überschrift" in text and "q2" in text and "Diagramm" in text and len(p) <= 6


def test_a_section_that_compares_quantifies_and_answers_has_no_findings():
    draft = {"headline": "Option A ist mit 12 Mio € um 14 % günstiger als Option B",
             "claims": [{"id": f"k{i}", "text": "t", "kind": k, "evidence_ids": ["e1", "e2"], "calc_ids": ["c1"] if k == "analysis" else []} for i, k in enumerate(["number", "analysis", "fact", "risk"], 1)],
             "charts": [{"id": "ch1"}], "answers": [{"question_id": "q1", "status": "answered", "claim_ids": ["k1"]}, {"question_id": "q2", "status": "answered", "claim_ids": ["k2"]}]}
    assert depth.problems("de", draft, EV, [], SEC) == []
    assert depth.open_points_from("de", draft, SEC) == []


def test_questions_without_an_answer_are_told_to_the_author_once():
    draft = {"headline": "x", "claims": [], "open_points": ["Offen: Wo liegt der Break-even?"], "answers": [{"question_id": "q1", "status": "partly", "claim_ids": ["k1"], "note": "nur Option A"}]}
    pts = depth.open_points_from("de", draft, SEC)
    assert len(pts) == 1 and pts[0].startswith("Offen: Was kostet jede Option?") and "nur Option A" in pts[0]
    assert depth.comparable([]) is False and depth.comparable(EV) is True
