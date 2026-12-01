"""A realistic BLANK committee template (PowerPoint) for tests: own colours and fonts, a coloured band and a logo on every slide, headings, labelled boxes,
an empty table with a header, an empty chart, prompt texts in brackets and slides that must stay as they are (agenda, appendix, thank-you).

    python backend/tests/blank_template.py out.pptx      writes the file (to look at it)
"""
from __future__ import annotations

import copy
import io
import sys

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Pt

W, H = 12192000, 6858000
BLUE, TEAL, GREY, LIGHT = RGBColor(0x00, 0x1E, 0x50), RGBColor(0x00, 0x8B, 0x8B), RGBColor(0x55, 0x5F, 0x6B), RGBColor(0xEE, 0xF3, 0xF8)
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def _logo() -> bytes:
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (240, 80), (0, 30, 80))
    d = ImageDraw.Draw(im)
    d.ellipse((10, 10, 70, 70), outline=(255, 255, 255), width=5)
    d.rectangle((90, 25, 220, 55), fill=(0, 139, 139))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _theme_and_master(prs) -> None:
    """Own colours (theme) and own fonts; title style of the master: bold, dark blue, 28 pt."""
    master = prs.slide_master
    theme_part = next(r.target_part for r in master.part.rels.values() if r.reltype.endswith("/theme"))
    xml = theme_part.blob.decode("utf-8")
    xml = xml.replace('<a:srgbClr val="1F497D"/>', '<a:srgbClr val="001E50"/>').replace('<a:srgbClr val="4F81BD"/>', '<a:srgbClr val="008B8B"/>')
    xml = xml.replace('typeface="Calibri"', 'typeface="Arial"')
    theme_part._blob = xml.encode("utf-8")
    ts = master._element.xpath("p:txStyles/p:titleStyle/a:lvl1pPr")[0]
    d = ts.find(f"{{{A}}}defRPr")
    d.set("sz", "2800")
    d.set("b", "1")
    for ch in list(d):
        if ch.tag.endswith("solidFill"):
            d.remove(ch)
    sf = etree.SubElement(d, f"{{{A}}}solidFill")
    etree.SubElement(sf, f"{{{A}}}srgbClr").set("val", "001E50")
    d.insert(0, sf)


def _band(layout) -> None:
    """A coloured band at the top and a thin line at the bottom, drawn on the layout (what most real templates do)."""
    tmp = Presentation()
    s = tmp.slides.add_slide(tmp.slide_layouts[6])
    top = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, Emu(260000))
    top.fill.solid()
    top.fill.fore_color.rgb = BLUE
    top.line.fill.background()
    line = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(457200), Emu(6420000), Emu(W - 914400), Emu(18000))
    line.fill.solid()
    line.fill.fore_color.rgb = TEAL
    line.line.fill.background()
    for sh in (top, line):
        layout._element.cSld.spTree.append(copy.deepcopy(sh._element))


def _tb(slide, x, y, w, h, text, *, size=14, bold=False, color=GREY, italic=False, align=None):
    tb = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run()
    r.text = text
    r.font.size, r.font.bold, r.font.italic = Pt(size), bold, italic
    r.font.color.rgb = color
    if align:
        p.alignment = align
    return tb


def _title(slide, text):
    t = slide.shapes.title
    t.text = text
    t.left, t.top, t.width, t.height = Emu(457200), Emu(380000), Emu(W - 914400), Emu(800000)
    return t


def _chrome(slide, n: int) -> None:
    """What sits on every content slide: logo, confidentiality note (static shapes of the slide itself)."""
    slide.shapes.add_picture(io.BytesIO(_logo()), Emu(W - 457200 - 960000), Emu(6470000), Emu(960000), Emu(320000))
    _tb(slide, 457200, 6470000, 6000000, 300000, "Vertraulich · Nur für Gremienzwecke", size=10)


def _box(slide, x, y, w, h, prompt):
    """A bordered box with a prompt text inside (the author is meant to write over it)."""
    sp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(x), Emu(y), Emu(w), Emu(h))
    sp.fill.solid()
    sp.fill.fore_color.rgb = LIGHT
    sp.line.color.rgb = TEAL
    sp.line.width = Pt(1.25)
    tf = sp.text_frame
    tf.word_wrap = True
    tf.paragraphs[0].alignment = PP_ALIGN.LEFT
    r = tf.paragraphs[0].add_run()
    r.text = prompt
    r.font.size, r.font.italic = Pt(14), True
    r.font.color.rgb = GREY
    return sp


def make_blank_template() -> bytes:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(W), Emu(H)
    _theme_and_master(prs)
    for lay in prs.slide_layouts:
        if lay.name in ("Title Only", "Title and Content", "Title Slide"):
            _band(lay)
    L = {l.name: l for l in prs.slide_layouts}

    # 1 cover
    s = prs.slides.add_slide(L["Title Slide"])
    s.shapes.title.text = "Gremienvorlage Technische Entwicklung"
    s.shapes.title.left, s.shapes.title.top, s.shapes.title.width, s.shapes.title.height = Emu(900000), Emu(2200000), Emu(W - 1800000), Emu(1300000)
    sub = s.placeholders[1]
    sub.text = "[Gremium · Datum · Fachbereich]"
    sub.left, sub.top, sub.width, sub.height = Emu(900000), Emu(3700000), Emu(W - 1800000), Emu(700000)
    s.shapes.add_picture(io.BytesIO(_logo()), Emu(900000), Emu(5400000), Emu(1500000), Emu(500000))

    # 2 agenda (static)
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Agenda")
    _tb(s, 700000, 1500000, 8000000, 3500000, "1  Ausgangslage und Anlass\n2  Optionen im Überblick\n3  Wirtschaftlichkeit\n4  Risiken und Maßnahmen\n5  Beschlussvorschlag", size=20)
    _chrome(s, 2)

    # 3 management summary (body placeholder with prompt)
    s = prs.slides.add_slide(L["Title and Content"])
    _title(s, "Management Summary")
    body = s.placeholders[1]
    body.left, body.top, body.width, body.height = Emu(457200), Emu(1400000), Emu(W - 914400), Emu(4800000)
    body.text_frame.text = "[Kernaussagen in maximal fünf Stichpunkten]"
    _chrome(s, 3)

    # 4 two labelled boxes
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Ausgangslage und Anlass")
    _tb(s, 457200, 1350000, 5400000, 380000, "Situation", size=16, bold=True, color=TEAL)
    _box(s, 457200, 1750000, 5400000, 4300000, "[Aktuelle Lage beschreiben]")
    _tb(s, 6300000, 1350000, 5400000, 380000, "Anlass / Problemstellung", size=16, bold=True, color=TEAL)
    _box(s, 6300000, 1750000, 5400000, 4300000, "[Warum jetzt eine Entscheidung nötig ist]")
    _chrome(s, 4)

    # 5 options table
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Optionen im Überblick")
    gf = s.shapes.add_table(3, 4, Emu(457200), Emu(1500000), Emu(W - 914400), Emu(2400000))
    for ci, h in enumerate(["Option", "Beschreibung", "Kosten (€)", "Risiko"]):
        gf.table.cell(0, ci).text = h
    _tb(s, 457200, 5600000, 9000000, 350000, "Alle Kosten netto, Stand Planungsrechnung.", size=11, italic=True)
    _chrome(s, 5)

    # 6 text left, chart right
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Wirtschaftlichkeit")
    _tb(s, 457200, 1350000, 5200000, 380000, "Kostenvergleich", size=16, bold=True, color=TEAL)
    _box(s, 457200, 1750000, 5200000, 4300000, "[Kosten je Option erläutern]")
    _tb(s, 6100000, 1350000, 5600000, 380000, "Entwicklung", size=16, bold=True, color=TEAL)
    cd = CategoryChartData()
    cd.categories = ["Option A", "Option B"]
    cd.add_series("Kosten", [1.0, 2.0])
    s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Emu(6100000), Emu(1750000), Emu(5600000), Emu(4300000), cd)
    _chrome(s, 6)

    # 7 heading only, with static column labels
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Risiken und Maßnahmen")
    _tb(s, 457200, 1250000, W - 914400, 380000, "Risiko  ·  Wahrscheinlichkeit  ·  Auswirkung  ·  Maßnahme", size=14, bold=True, color=TEAL)
    _chrome(s, 7)

    # 8 timeline
    s = prs.slides.add_slide(L["Title and Content"])
    _title(s, "Zeitplan und Meilensteine")
    body = s.placeholders[1]
    body.left, body.top, body.width, body.height = Emu(457200), Emu(1400000), Emu(W - 914400), Emu(4800000)
    body.text_frame.text = "[Meilensteine mit Datum]"
    _chrome(s, 8)

    # 9 decision: static lead sentence, then an empty body
    s = prs.slides.add_slide(L["Title and Content"])
    _title(s, "Beschlussvorschlag")
    _tb(s, 457200, 1300000, W - 914400, 450000, "Das Gremium wird gebeten, folgenden Beschluss zu fassen:", size=18, bold=True, color=BLUE)
    body = s.placeholders[1]
    body.left, body.top, body.width, body.height = Emu(457200), Emu(1900000), Emu(W - 914400), Emu(4200000)
    _chrome(s, 9)

    # 10 appendix (static)
    s = prs.slides.add_slide(L["Title Only"])
    _title(s, "Anhang")
    _tb(s, 700000, 1700000, 8000000, 800000, "Weitere Unterlagen auf Anfrage.", size=18)
    _chrome(s, 10)

    # 11 closing
    s = prs.slides.add_slide(L["Title Slide"])
    s.shapes.title.text = "Vielen Dank"
    s.shapes.title.left, s.shapes.title.top, s.shapes.title.width, s.shapes.title.height = Emu(900000), Emu(2400000), Emu(W - 1800000), Emu(1200000)
    s.placeholders[1].text = "Kontakt: committee-office@example.com"
    s.placeholders[1].left, s.placeholders[1].top, s.placeholders[1].width, s.placeholders[1].height = Emu(900000), Emu(3800000), Emu(W - 1800000), Emu(600000)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


if __name__ == "__main__":
    open(sys.argv[1] if len(sys.argv) > 1 else "blank_template.pptx", "wb").write(make_blank_template())
