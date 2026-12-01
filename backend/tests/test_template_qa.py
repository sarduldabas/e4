"""The checks on a finished deck: run on every template of the test set. A deck that lost a part of the template, left a prompt behind or wrote outside its places is caught here."""
import io

import pytest
from pptx import Presentation

from app.core.slides import frames, qa, raster
from app.core.slides.render_frames import build_frames_pptx

from .corpus import CORPUS, fill_groups
from .cto_template import make_cto_template

needs_render = pytest.mark.skipif(not raster.available(), reason="no LibreOffice / pdftoppm here")


@pytest.mark.parametrize("name", list(CORPUS))
def test_every_template_of_the_set_is_read_and_comes_back_whole(name):
    tpl = CORPUS[name]()
    plan = frames.analyse(tpl)
    assert frames.usable(plan), f"{name}: nothing to fill was found"
    assert any(f["regions"] for f in plan["frames"]), f"{name}: no place to write was found"
    out = build_frames_pptx(tpl, fill_groups(plan), cover={"kind": "title", "title": "Topic", "subtitle": "Sub", "layout": "title", "blocks": []}, lang="en")
    res = qa.inspect(tpl, out, plan)
    assert res["ok"], f"{name}: {res['issues']}"
    assert len(Presentation(io.BytesIO(out)).slides) >= len(plan["frames"])  # nothing was left out, slides may be added


@needs_render
def test_the_check_on_the_picture_catches_a_lost_part_of_the_template():
    tpl = make_cto_template()
    plan = frames.analyse(tpl)
    out = build_frames_pptx(tpl, fill_groups(plan), lang="en")
    prs = Presentation(io.BytesIO(out))
    sl = prs.slides[3]
    for sh in list(sl.shapes):
        if sh.has_text_frame and "Datum" in sh.text_frame.text:  # the footer of the template is lost
            sh._element.getparent().remove(sh._element)
    buf = io.BytesIO()
    prs.save(buf)
    res = qa.inspect(tpl, buf.getvalue(), plan)
    assert not res["ok"] and any(i["kind"] in ("shapes", "pixels") for i in res["issues"])


def test_a_prompt_text_that_stays_in_the_deck_is_reported():
    tpl = CORPUS["columns"]()
    plan = frames.analyse(tpl)
    res = qa.prompt_leftovers(tpl, tpl, plan)  # the unfilled template itself: its prompts are all still there
    assert any("Describe option A" in i["message"] for i in res)
    out = build_frames_pptx(tpl, fill_groups(plan), lang="en")
    assert qa.prompt_leftovers(tpl, out, plan) == []


def test_the_exact_preview_gives_one_picture_per_slide_of_the_finished_file_and_is_kept_by_its_content(make_client, tmp_path):
    from app.core.slides import raster

    from .test_template_frames import TPL, _report, research

    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", TPL, "template")])
    assert research(c, base)["status"] == "done"
    out = c.get(f"{base}/deck/preview").json()
    if not raster.available():
        assert out["available"] is False
        return
    assert out["available"] and out["pages"] == len(Presentation(io.BytesIO(c.get(f"{base}/deck/download").content)).slides)
    png = c.get(f"{base}/deck/preview/{out['digest']}/1.png")
    assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert c.get(f"{base}/deck/preview").json()["digest"] == out["digest"]  # nothing changed: the same pictures
    assert c.get(f"{base}/deck/preview/{out['digest']}/999.png").status_code == 404
