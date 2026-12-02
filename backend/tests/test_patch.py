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
