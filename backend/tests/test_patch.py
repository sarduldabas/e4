"""patch.py: the few typed operations on a finished deck, and what they refuse."""
import io

import pytest
from pptx import Presentation

from app.core.slides import frames, patch

from .cto_template import make_cto_template
from .test_template_frames import _report, research




def _deck(make_client, tmp_path):
    tpl = make_cto_template(boxes="shape")
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", tpl, "template")])
    research(c, base)
    return tpl, c.get(f"{base}/deck/download").content, frames.analyse(tpl)


def test_operations_are_typed_and_the_template_s_own_text_is_locked(make_client, tmp_path):
    tpl, deck, plan = _deck(make_client, tmp_path)
    inv = patch.inventory(deck, tpl, plan)
    assert inv[0]["tag"].startswith("frr:f1:")
    locked = [(s["tag"], x) for s in inv for x in s["shapes"] if x["locked"]]
    free = [(s["tag"], x) for s in inv for x in s["shapes"] if not x["locked"] and x["kind"] == "text" and len(x["text"]) > 20]
    assert locked and free
    t, sh = locked[0]
    _, done, bad = patch.apply(deck, tpl, plan, [{"op": "clear", "slide": t, "shape": sh["id"]}, {"op": "explode", "slide": t, "shape": 1}])
    assert not done and {b["why"] for b in bad} == {"the template's own text may not be changed", "unknown operation"}
    t, sh = free[0]
    ok, done, bad = patch.apply(deck, tpl, plan, [{"op": "set_size", "slide": t, "shape": sh["id"], "pt": 8}, {"op": "set_text", "slide": t, "shape": sh["id"], "text": "Kurz 987654"}])
    assert len(done) == 1 and bad[0]["why"] == "the new text has a figure that is not on the slide"  # a figure that is nowhere on the slide is not written in
    sl = next(s for s in Presentation(io.BytesIO(ok)).slides if (s._element.cSld.get("name") or "") == t)
    assert min(r.font.size.pt for x in sl.shapes if int(x.shape_id) == sh["id"] for p in x.text_frame.paragraphs for r in p.runs) >= 12  # never below the floor


def test_a_patch_is_not_applied_to_a_shape_whose_text_changed_and_only_copies_may_be_deleted(make_client, tmp_path):
    tpl, deck, plan = _deck(make_client, tmp_path)
    inv = patch.inventory(deck, tpl, plan)
    t, sh = next((s["tag"], x) for s in inv for x in s["shapes"] if not x["locked"] and x["kind"] == "text" and len(x["text"]) > 20)
    op = {"op": "clear", "slide": t, "shape": sh["id"], "sig": patch.sig(t, sh["id"], "the text it had when the patch was made")}
    _, done, bad = patch.apply(deck, tpl, plan, [op])
    assert not done and bad[0]["why"].startswith("stale")
    _, done, bad = patch.apply(deck, tpl, plan, [{"op": "delete_slide", "slide": inv[0]["tag"]}])
    assert not done and "only an additional slide" in bad[0]["why"]  # the template's own slide stays


# ------------------------------------------------------------------------------------------------ the wider vocabulary (any template, any defect a model can see)
def _plain_deck():
    from app.core.slides.render_frames import build_frames_pptx

    from .corpus import CORPUS, fill_groups

    tpl = CORPUS["table-notes"]()
    plan = frames.analyse(tpl)
    deck = build_frames_pptx(tpl, fill_groups(plan), cover={"kind": "title", "title": "T", "subtitle": "S", "layout": "title", "blocks": []}, lang="en", plan=plan)
    return tpl, plan, deck


def _slide(deck, tag):
    return next(s for s in Presentation(io.BytesIO(deck)).slides if patch.tag(s) == tag)


def test_an_empty_box_can_be_ticked_even_though_it_is_the_template_s_own_shape_and_a_filled_one_cannot():
    tpl, plan, deck = _plain_deck()
    inv = patch.inventory(deck, tpl, plan)
    boxes = [(s["tag"], x) for s in inv for x in s["shapes"] if x["kind"] == "box" and x.get("small")]
    assert boxes  # the empty tick boxes are listed, so that a reviewer can name them
    t, b = boxes[0]
    new, done, bad = patch.apply(deck, tpl, plan, [{"op": "mark_tick", "slide": t, "shape": b["id"]}])
    assert done and not bad
    sh = next(x for x in _slide(new, t).shapes if int(x.shape_id) == b["id"])
    assert sh.text_frame.text.strip() == "X"
    again = patch.apply(new, tpl, plan, [{"op": "mark_tick", "slide": t, "shape": b["id"]}])
    assert not again[1] and again[2][0]["why"] == "the box is not empty"
    big = next((x for s in inv for x in s["shapes"] if x["kind"] == "text" and x["box"][2] > 20), None)
    assert big and patch.apply(deck, tpl, plan, [{"op": "mark_tick", "slide": inv[1]["tag"], "shape": big["id"]}])[2]  # a text shape is no tick box


def test_a_table_cell_a_new_text_a_cropped_picture_and_a_stray_shape_are_done_without_inventing_facts():
    tpl, plan, deck = _plain_deck()
    prs = Presentation(io.BytesIO(deck))
    sl = next(s for s in prs.slides if any(getattr(x, "has_table", False) and x.has_table for x in s.shapes))
    t = patch.tag(sl)
    tbl = next(x for x in sl.shapes if getattr(x, "has_table", False) and x.has_table)
    from pptx.util import Inches
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (400, 800), (200, 30, 30)).save(buf, "PNG")  # a tall picture
    pic = sl.shapes.add_picture(io.BytesIO(buf.getvalue()), Inches(1), Inches(1), Inches(1), Inches(2))
    stray = sl.shapes.add_shape(1, Inches(0.1), Inches(0.1), Inches(0.5), Inches(0.5))
    out = io.BytesIO()
    prs.save(out)
    deck = out.getvalue()
    inv = {x["id"]: x for s in patch.inventory(deck, tpl, plan) if s["tag"] == t for x in s["shapes"]}
    assert inv[int(tbl.shape_id)]["cells"] and inv[int(pic.shape_id)]["pixels"] == [400, 800]
    ops = [{"op": "set_cell", "slide": t, "shape": int(tbl.shape_id), "row": 1, "col": 0, "text": "Completed entry"},
           {"op": "set_cell", "slide": t, "shape": int(tbl.shape_id), "row": 1, "col": 1, "text": "costs 987654 EUR"},  # a figure nowhere on the slide
           {"op": "add_text", "slide": t, "box": [10, 80, 50, 6], "text": "Source: the slide's own caption"},
           {"op": "add_text", "slide": t, "box": [10, 80, 50, 6], "text": "Source: the slide's own caption"},  # the same text again: refused (a rebuilt deck would get it twice)
           {"op": "crop_picture", "slide": t, "shape": int(pic.shape_id), "crop": [0, 0, 0, 25]},
           {"op": "set_box", "slide": t, "shape": int(pic.shape_id), "box": [50, 20, 40, 40]},
           {"op": "delete_shape", "slide": t, "shape": int(stray.shape_id)}]
    new, done, bad = patch.apply(deck, tpl, plan, ops)
    assert [o["op"] for o in done] == ["set_cell", "add_text", "crop_picture", "set_box", "delete_shape"]
    assert {b["why"] for b in bad} == {"the new text has a figure that is not on the slide", "that text is already on the slide"}
    sl2 = _slide(new, t)
    t2 = next(x for x in sl2.shapes if getattr(x, "has_table", False) and x.has_table)
    assert t2.table.cell(1, 0).text == "Completed entry"
    assert any(x.has_text_frame and x.text_frame.text.startswith("Source:") for x in sl2.shapes)
    p2 = next(x for x in sl2.shapes if x.shape_type == 13)
    assert abs(p2.width / p2.height - (400 / (800 * 0.75))) < 0.02  # cropped and fitted, never stretched
    assert p2.width <= 0.4 * prs.slide_width * 1.001 and p2.height <= 0.4 * prs.slide_height * 1.001
    assert int(stray.shape_id) not in {int(x.shape_id) for x in sl2.shapes}
