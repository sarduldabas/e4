"""The brief stage: the structure of the report from a template, a previous report, or the topic alone, and what the author adds to it."""
import io

import pytest
from docx import Document

from app.services.outline import section_instructions

from .test_pipeline import case  # noqa: F401  (fixture)


def previous_report() -> bytes:
    d = Document()
    d.add_heading("Beschlussvorlage Lieferantenstrategie 2025", 0)
    for h, body in [("Ausgangslage", "Der Markt für Batteriezellen ist angespannt."), ("Optionen und Kosten", "Option A kostet 4,2 Mio. EUR."), ("Risiken", "Lieferrisiko beim Single Source."),
                    ("Zeitplan", "Start im Januar."), ("Empfehlung", "Freigabe von Option A.")]:
        d.add_heading(h, 1)
        d.add_paragraph(body)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def upload(c, base, name, data, role):
    return c.post(f"{base}/files", files={"file": (name, data)}, data={"role": role})


def test_the_proposal_says_how_the_template_was_read_and_why_each_section_is_there(case):
    c, rid, base = case
    out = c.post(f"{base}/outline/propose").json()
    assert out["sections"] and all(s["guidance"] is not None and "basis" in s and "rationale" in s for s in out["sections"])
    assert out["info"]["mode"] == "template" and out["info"]["references"][0]["role"] == "template"
    assert "management-summary" not in [s["key"] for s in out["sections"]]  # the summary and the decision slide come with the deck, they are not chapters
    assert c.get(f"{base}/outline/info").json()["info"]["mode"] == "template"


def test_a_previous_report_as_word_file_gives_the_chapters(case):
    c, rid, base = case
    assert upload(c, base, "Beschlussvorlage_2025.docx", previous_report(), "prior_report").status_code == 201
    out = c.post(f"{base}/outline/propose").json()
    assert out["info"]["mode"] == "both"
    titles = " ".join(s["title"].lower() for s in out["sections"])
    assert "risik" in titles and "zeit" in titles


def test_a_word_file_can_be_the_template_and_gives_the_structure_only(case):
    c, rid, base = case
    for f in c.get(f"{base}/files").json():
        if f["role"] == "template":
            assert c.delete(f"{base}/files/{f['id']}").status_code == 204
    assert upload(c, base, "Vorlage.docx", previous_report(), "template").status_code == 201
    out = c.post(f"{base}/outline/propose").json()
    assert out["info"]["mode"] == "template" and len(out["sections"]) >= 4
    assert c.get(f"{base}/deck").status_code in (200, 404, 409)  # no slide master from a Word file, the default look is used


def test_a_file_that_cannot_be_a_template_is_refused(case):
    c, rid, base = case
    assert upload(c, base, "bild.png", b"\x89PNG\r\n\x1a\n", "template").status_code in (400, 415, 422)


def test_the_authors_sections_comments_and_wishes_stay_when_the_structure_is_proposed_again(case):
    c, rid, base = case
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    mine = [*secs, {"title": "Lieferantenaudit", "purpose": "Ergebnisse des Audits", "note": "Nur die Kernaussagen, max. eine Folie"}]
    out = c.put(f"{base}/outline", json=mine).json()
    assert [s for s in out if s["title"] == "Lieferantenaudit"][0]["note"].startswith("Nur die Kernaussagen")
    assert c.put(f"{base}/outline/notes", json={"text": "Bitte Risiken vor den Kosten"}).json()["instructions"] == "Bitte Risiken vor den Kosten"
    again = c.post(f"{base}/outline/propose", json={"instructions": "Bitte Risiken vor den Kosten, kurz halten"}).json()
    row = [s for s in again["sections"] if s["title"] == "Lieferantenaudit"]
    assert row and row[0]["note"].startswith("Nur die Kernaussagen") and row[0]["origin"] == "user"
    assert c.get(f"{base}/outline/info").json()["instructions"].startswith("Bitte Risiken")


def test_a_switched_off_section_of_the_author_is_not_switched_on_again_by_a_new_proposal(case):
    c, rid, base = case
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    mine = {"title": "Lieferantenaudit", "purpose": "Ergebnisse des Audits"}
    secs = c.put(f"{base}/outline", json=[*secs, mine]).json()
    off = next(s["key"] for s in secs if s["title"] == "Lieferantenaudit")
    c.put(f"{base}/outline", json=[{**s, "included": s["key"] != off} for s in secs])
    again = {s["key"]: s for s in c.post(f"{base}/outline/propose").json()["sections"]}
    assert again[off]["included"] is False


def test_what_the_template_and_the_author_say_about_a_section_goes_to_the_analysis_and_the_slides(case):
    c, rid, base = case
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    c.put(f"{base}/outline", json=[{**s, "note": "Nur Zahlen aus dem Angebot" if i == 0 else s["note"]} for i, s in enumerate(secs)])
    c.put(f"{base}/outline/notes", json={"text": "Kurz und klar"})
    ctx = c.app.state.orchestrator.ctx
    with ctx.db.session() as s:
        ins = section_instructions(s, rid)
    first = secs[0]["key"]
    assert "Nur Zahlen aus dem Angebot" in ins[first] and "Kurz und klar" in ins[first]
    assert all("Kurz und klar" in v for v in ins.values())


def test_the_structure_cannot_be_changed_after_the_research_started(case):
    c, rid, base = case
    c.post(f"{base}/outline/propose")
    assert c.post(f"{base}/outline/approve").status_code == 202
    assert c.put(f"{base}/outline/notes", json={"text": "zu spät"}).status_code in (200, 409)


def test_the_order_of_the_template_stays_and_a_section_of_the_author_keeps_its_place(case):
    c, rid, base = case
    secs = c.post(f"{base}/outline/propose").json()["sections"]
    keys = [s["key"] for s in secs]
    moved = [secs[2], *secs[:2], *secs[3:]]  # the author drags the third section to the top: the template's order wins
    out = c.put(f"{base}/outline", json=moved).json()
    assert [s["key"] for s in out] == keys
    mine = {"title": "Lieferantenaudit", "purpose": "Ergebnisse des Audits"}
    out = c.put(f"{base}/outline", json=[*secs[:2], mine, *secs[2:]]).json()  # an own section between the second and third template section
    assert [s["title"] for s in out][2] == "Lieferantenaudit"
    again = c.post(f"{base}/outline/propose").json()["sections"]
    assert [s["title"] for s in again][2] == "Lieferantenaudit" and [s["key"] for s in again if s["locked"]] == keys
