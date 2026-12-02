"""A deck that PowerPoint opens without offering to "repair" it: the sections of the slide panel name every slide once, relationships and shape ids hold together, and (where the Office schemas
are at hand) the XML is valid. Built on a template with a "Template" section like the real one, with copies of a slide and additional slides."""
import io
import subprocess
import sys
from pathlib import Path

import pytest
from pptx import Presentation

from app.core.slides import frames, normalise, package_check, patch
from app.core.slides.render_frames import build_frames_pptx

from .corpus import fill_groups
from .cto_template import make_cto_template

VALIDATE = Path("/mnt/skills/public/pptx/scripts/office/validate.py")


def _deck(sections=True):
    tpl = make_cto_template(sections=sections)
    plan = frames.analyse(tpl)
    g = fill_groups(plan)
    n = sorted(g)[0]
    g[n] = g[n] * 3  # copies of the slide
    ex = normalise({"layout": "bullets", "kind": "content", "title": "Extra", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Eins"}]}]}, "en")[0]
    out = build_frames_pptx(tpl, g, cover={"kind": "title", "title": "T", "subtitle": "S", "layout": "title", "blocks": []}, extras=[(None, ex), (None, ex)], lang="en", plan=plan)
    return tpl, plan, out


def test_the_template_with_sections_is_a_whole_package():
    assert package_check.check(make_cto_template(sections=True)) == []


def test_copies_and_additional_slides_are_in_the_sections_of_the_slide_panel():
    tpl, plan, out = _deck()
    assert len(Presentation(io.BytesIO(out)).slides) > 5
    assert package_check.check(out) == []


def test_a_broken_section_list_is_found_and_a_removed_slide_leaves_it():
    tpl, plan, out = _deck()
    prs = Presentation(io.BytesIO(out))
    first = prs.slides._sldIdLst[0]
    stale = package_check.NS["p14"]
    lst = prs.part._element.find(".//p14:sectionLst/p14:section/p14:sldIdLst", package_check.NS)
    lst.remove(lst[-1])  # a slide in no section
    buf = io.BytesIO()
    prs.save(buf)
    assert any("no section" in m for m in package_check.check(buf.getvalue()))
    prs = Presentation(io.BytesIO(out))
    package_check.sync_sections(prs)
    buf = io.BytesIO()
    prs.save(buf)
    assert package_check.check(buf.getvalue()) == []
    # removing a copy through a repair keeps the sections whole
    names = [s._element.cSld.get("name") for s in Presentation(io.BytesIO(out)).slides]
    copy = next(n for n in names if n.startswith("frr:x"))
    new, done, bad = patch.apply(out, tpl, plan, [{"op": "delete_slide", "slide": copy}])
    assert done and package_check.check(new) == []


def test_additional_slides_do_not_sit_on_a_layout_that_draws_the_furniture_of_a_content_slide():
    tpl, plan, out = _deck(sections=False)
    prs = Presentation(io.BytesIO(out))
    for sl in prs.slides:
        if (sl._element.cSld.get("name") or "").startswith("frr:x"):
            assert sl.slide_layout.name == "Title and Content"  # the plainest layout, not the one with the template's labels


@pytest.mark.skipif(not VALIDATE.exists(), reason="the Office schemas are not here")
def test_the_xml_is_valid_against_the_office_schema(tmp_path):
    _, _, out = _deck()
    f = tmp_path / "deck.pptx"
    f.write_bytes(out)
    r = subprocess.run([sys.executable, str(VALIDATE), str(f)], cwd=VALIDATE.parent, capture_output=True, text=True)
    assert "PASSED" in r.stdout, r.stdout + r.stderr


def test_the_designers_note_is_off_the_report_and_an_empty_box_under_an_image_label_is_an_image_place():
    from app.core.slides.fidelity import check_frames

    tpl = make_cto_template()
    plan = frames.analyse(tpl)
    assert any(f.get("notes") for f in plan["frames"])  # "Folie optional mit Bild", written in red
    img = [r for f in plan["frames"] for r in f["regions"] if (r.get("label") or "").lower().startswith("image")]
    assert img and all(r["kind"] == "image" for r in img)
    out = build_frames_pptx(tpl, fill_groups(plan), lang="en", plan=plan)
    texts = " ".join(sh.text_frame.text for s in Presentation(io.BytesIO(out)).slides for sh in s.shapes if sh.has_text_frame)
    assert "optional" not in texts.lower()
    assert check_frames(tpl, out, plan) == []  # taking the note off is not a loss of the template


def test_the_places_topic_and_recommendation_show_the_topic_and_the_decision_when_the_report_has_nothing_of_its_own():
    tpl = make_cto_template()
    plan = frames.analyse(tpl)
    out = build_frames_pptx(tpl, {}, lang="en", plan=plan, choice="decision", topic="Dual Sourcing für Hochvolt-Batteriezellen", decision="Freigabe von Option A")
    prs = Presentation(io.BytesIO(out))
    texts = [sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame]
    assert "Dual Sourcing für Hochvolt-Batteriezellen" in texts and "Freigabe von Option A" in texts
    assert not any("[Title description]" in t or "[Brief description" in t for t in texts)
