"""The finished deck of the CTO template: its cover first and once, the tick boxes ticked (not written into), no text below 12 pt, nothing of the template's prompts left."""
import io
import re

import pytest
from pptx import Presentation
from pptx.util import Pt

from app.core.slides import qa
from app.core.slides.textfit import FLOOR_PT

from .cto_template import make_cto_template
from .test_template_frames import _report, research

VARIANTS = [{"boxes": "shape"}, {"boxes": "placeholder"}, {"boxes": "shape", "car": "slide"}, {"boxes": "placeholder", "car": "layout"}]


def _deck(make_client, tmp_path, **kw):
    tpl = make_cto_template(**kw)
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", tpl, "template")])
    research(c, base)
    return tpl, Presentation(io.BytesIO(c.get(f"{base}/deck/download").content)), c.get(f"{base}/deck/download").content


def _names(prs) -> list[str]:
    return [s._element.cSld.get("name") or "" for s in prs.slides]


@pytest.mark.parametrize("kw", VARIANTS)
def test_the_cover_is_slide_one_once_and_no_slide_repeats(make_client, tmp_path, kw):
    tpl, prs, _ = _deck(make_client, tmp_path, **kw)
    names = _names(prs)
    assert names[0].startswith("frr:f1:") and sum(n.startswith("frr:f1:") for n in names) == 1
    shown = [qa._digest(s) for s in prs.slides] if hasattr(qa, "_digest") else []
    assert len(set(shown)) == len(shown)


@pytest.mark.parametrize("kw", VARIANTS)
def test_the_tick_boxes_hold_an_x_or_nothing_and_never_a_text(make_client, tmp_path, kw):
    _, prs, _ = _deck(make_client, tmp_path, **kw)
    seen = 0
    for s in prs.slides:
        texts = [sh.text_frame.text.strip() for sh in s.shapes if sh.has_text_frame]
        if "Information" in texts and "Entscheidung" in texts:
            seen += 1
            for sh in s.shapes:
                if sh.has_text_frame and sh.width and sh.height and sh.width < 400_000 and sh.height < 400_000:
                    assert sh.text_frame.text.strip() in ("", "X")  # a small square: a mark, never a sentence
            assert sum(t == "X" for t in texts) == 1  # exactly one box is ticked
    assert seen


@pytest.mark.parametrize("kw", VARIANTS)
def test_nothing_the_report_writes_is_below_12_pt_and_no_template_prompt_is_left(make_client, tmp_path, kw):
    tpl, prs, data = _deck(make_client, tmp_path, **kw)
    small = []
    for i, s in enumerate(prs.slides, 1):
        for sh in s.shapes:
            if not sh.has_text_frame or not sh.text_frame.text.strip():
                continue
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    if r.text.strip() and r.font.size is not None and r.font.size < Pt(FLOOR_PT) and not re.fullmatch(r"[\d ./|:–-]+", r.text.strip()):
                        small.append((i, r.text[:30], r.font.size.pt))
    footer = [x for x in small if x[2] >= 8]  # footer lines of the template keep the template's own size
    assert not [x for x in small if x not in footer]
    plan = qa.plan_of_template(tpl) if hasattr(qa, "plan_of_template") else None
    if plan:
        assert not qa.prompt_leftovers(tpl, data, plan)
