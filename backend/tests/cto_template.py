"""A template built like the committee template photographed by the author (Template CTO): the heading of the summary slides is a text of the LAYOUT (the slide has none),
the sub-headings ("Topic:", "Situation/Options:", "Risk Assessment:") are the first line of an outer box, the places to write are EMPTY placeholders inside those boxes
(their prompt text comes from the layout), two slides carry the same German placeholder title, and a red note marks a slide as optional.

    python backend/tests/cto_template.py out.pptx
"""
from __future__ import annotations

import io
import sys

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Emu, Pt

W, H = 12192000, 6858000
NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
PROMPTS = {
    10: "[Title description]", 11: "[Describe the situation and its origin/cause]", 12: "[Brief description of the decision/recommendation]",
    13: "[Visual representation if necessary/helpful]", 14: "[Assess whether there is/could be an overarching risk in your case, and if so, which one] - Risks could be: financial, scheduling, problems and impact on the supply chain, in component development, etc. (If there are no risks, this slide must still be filled out, e.g. “There are no risks”.)",
    15: "[Estimate which/how many costs will be incurred: individual costs, investment and development costs → Absolute/Delta]",
    16: "[Describe the scheduling effects of the current situation and the alternative course of action]"}


def _fx(x: float, y: float, w: float, h: float) -> tuple[int, int, int, int]:
    return int(W * x), int(H * y), int(W * w), int(H * h)


def _sp_xml(sid: int, name: str, x: int, y: int, w: int, h: int, idx: int, text: str = "") -> str:
    para = f'<a:p><a:r><a:rPr lang="en-US"/><a:t>{text}</a:t></a:r></a:p>' if text else '<a:p><a:endParaRPr lang="en-US"/></a:p>'
    return (f'<p:sp {NS}><p:nvSpPr><p:cNvPr id="{sid}" name="{name}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph idx="{idx + 10}"/></p:nvPr></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:lstStyle/>{para}</p:txBody></p:sp>')


def _layout_text(layout, x, y, w, h, text, size=28) -> None:
    xml = (f'<p:sp {NS}><p:nvSpPr><p:cNvPr id="90" name="Layout heading"/><p:cNvSpPr txBox="1"/><p:nvPr userDrawn="1"/></p:nvSpPr>'
           f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
           f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" sz="{size * 100}" b="1"/><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>')
    layout.shapes._spTree.append(etree.fromstring(xml))


def _layout_phs(layout, boxes: dict[int, tuple]) -> None:
    for idx, (x, y, w, h) in boxes.items():
        layout.shapes._spTree.append(etree.fromstring(_sp_xml(100 + idx, f"Content {idx}", x, y, w, h, idx, PROMPTS[idx])))


def _container(slide, x, y, w, h, label) -> None:
    ex, ey, ew, eh = _fx(x, y, w, h)
    sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(ex), Emu(ey), Emu(ew), Emu(eh))
    sh.fill.background()
    sh.line.color.rgb = RGBColor(0x88, 0x88, 0x88)
    tf = sh.text_frame
    tf.vertical_anchor = 1  # top
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run()
    r.text = label
    r.font.bold = True
    r.font.size = Pt(18)
    r.font.color.rgb = RGBColor(0, 0, 0)


def _ph(slide, x, y, w, h, idx: int) -> None:
    ex, ey, ew, eh = _fx(x, y, w, h)
    sid = max([int(i) for i in slide.shapes._spTree.xpath("//p:cNvPr/@id")] + [1]) + 1
    slide.shapes._spTree.append(etree.fromstring(_sp_xml(sid, f"Content Placeholder {idx}", ex, ey, ew, eh, idx)))


def _note(slide, x, y, w, h, text, red=False) -> None:
    ex, ey, ew, eh = _fx(x, y, w, h)
    tb = slide.shapes.add_textbox(Emu(ex), Emu(ey), Emu(ew), Emu(eh))
    r = tb.text_frame.paragraphs[0].add_run()
    r.text = text
    r.font.size = Pt(11 if not red else 20)
    if red:
        r.font.color.rgb = RGBColor(0xC0, 0, 0)
        tb.line.color.rgb = RGBColor(0xC0, 0, 0)


def _footer(slide, n: int) -> None:
    for x, t in ((0.04, f"{n}  INTERNAL"), (0.10, "Datum: 01.01.2026"), (0.25, "| OE: Exxx"), (0.45, "| KSU-Klasse: 5.2"), (0.70, "| Einstufung: VERTRAULICH")):
        _note(slide, x, 0.94, 0.2, 0.04, t)


def _badges(slide) -> None:
    for x, t in ((0.62, "Information"), (0.79, "Entscheidung")):
        ex, ey, ew, eh = _fx(x, 0.05, 0.15, 0.05)
        sh = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(ex), Emu(ey), Emu(ew), Emu(eh))
        sh.text_frame.text = t
        sh.text_frame.paragraphs[0].runs[0].font.size = Pt(12)


def make_cto_template() -> bytes:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(W), Emu(H)
    cover_l, title_only, blank = prs.slide_layouts[0], prs.slide_layouts[5], prs.slide_layouts[6]
    _layout_text(blank, int(W * 0.06), int(H * 0.05), int(W * 0.5), int(H * 0.08), "Executive Summary")
    s1 = prs.slides.add_slide(cover_l)
    s1.shapes.title.text = "Template CTO"
    s1.placeholders[1].text = "[Subtitle]"
    # 2: executive summary without picture
    s2 = prs.slides.add_slide(blank)
    _badges(s2)
    _container(s2, 0.06, 0.15, 0.88, 0.06, "Topic:")
    _ph(s2, 0.15, 0.158, 0.77, 0.045, 10)
    _container(s2, 0.06, 0.24, 0.88, 0.38, "Situation/Options:")
    _ph(s2, 0.07, 0.27, 0.85, 0.3, 11)
    _container(s2, 0.06, 0.68, 0.88, 0.14, "Recommendation for a Resolution:")
    _ph(s2, 0.07, 0.72, 0.84, 0.09, 12)
    _footer(s2, 2)
    # 3: the same with a picture, marked optional
    s3 = prs.slides.add_slide(blank)
    _badges(s3)
    _container(s3, 0.06, 0.15, 0.88, 0.06, "Topic:")
    _ph(s3, 0.15, 0.158, 0.77, 0.045, 10)
    _container(s3, 0.06, 0.24, 0.45, 0.38, "Situation/Options:")
    _ph(s3, 0.07, 0.27, 0.43, 0.3, 11)
    _container(s3, 0.53, 0.24, 0.41, 0.38, "Image:")
    _ph(s3, 0.54, 0.27, 0.39, 0.3, 13)
    _note(s3, 0.6, 0.33, 0.3, 0.08, "Folie optional mit Bild", red=True)
    _container(s3, 0.06, 0.68, 0.88, 0.14, "Recommendation for a Resolution:")
    _ph(s3, 0.07, 0.72, 0.84, 0.09, 12)
    _footer(s3, 3)
    # 4: risk (both German placeholder titles are the same)
    s4 = prs.slides.add_slide(title_only)
    s4.shapes.title.text = "Managementzusammenfassung"
    _container(s4, 0.06, 0.2, 0.88, 0.62, "Risk Assessment:")
    _ph(s4, 0.07, 0.25, 0.86, 0.55, 14)
    _footer(s4, 4)
    # 5: cost and schedule
    s5 = prs.slides.add_slide(title_only)
    s5.shapes.title.text = "Managementzusammenfassung"
    _container(s5, 0.06, 0.2, 0.88, 0.3, "Cost Situation:")
    _ph(s5, 0.07, 0.25, 0.86, 0.23, 15)
    _container(s5, 0.06, 0.52, 0.88, 0.3, "Scheduling Situation:")
    _ph(s5, 0.07, 0.57, 0.86, 0.23, 16)
    _footer(s5, 5)
    for s in (s4, s5):
        s.shapes.title.left, s.shapes.title.top, s.shapes.title.width, s.shapes.title.height = Emu(int(W * 0.06)), Emu(int(H * 0.04)), Emu(int(W * 0.8)), Emu(int(H * 0.1))
    _layout_phs(blank, {10: _fx(0.15, 0.15, 0.77, 0.045), 11: _fx(0.07, 0.27, 0.85, 0.3), 12: _fx(0.07, 0.69, 0.84, 0.09), 13: _fx(0.55, 0.27, 0.37, 0.3),
                        14: _fx(0.06, 0.22, 0.88, 0.55), 15: _fx(0.06, 0.2, 0.88, 0.25), 16: _fx(0.06, 0.55, 0.88, 0.25)})  # after the slides: add_slide would copy them in
    _layout_phs(title_only, {14: _fx(0.06, 0.22, 0.88, 0.55), 15: _fx(0.06, 0.2, 0.88, 0.25), 16: _fx(0.06, 0.55, 0.88, 0.25)})
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


if __name__ == "__main__":
    open(sys.argv[1] if len(sys.argv) > 1 else "cto.pptx", "wb").write(make_cto_template())
