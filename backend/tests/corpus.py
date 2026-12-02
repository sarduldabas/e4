"""The test set of templates. Every template is built differently on purpose (how a real committee template differs from the next one): the same checks run on each of them.

  blank       headings, labelled boxes, a table with a header, a chart, prompts in brackets, an agenda, an appendix and a thank-you slide
  cto         the heading drawn by the layout, boxes whose first line is the label with an EMPTY placeholder inside, two slides with the same title
  single-box  the label and its prompt are two paragraphs of ONE text box (bold label, grey italic prompt), a picture placeholder, a table
  columns     title placeholder, two body placeholders that hold their prompt on the slide, a footer with metadata, a divider slide

A real template from the author can be added to this dict (anonymised) and every check then runs on it too.
"""
from __future__ import annotations

import io

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Emu, Pt

from app.core.slides import frames, normalise

from .blank_template import make_blank_template
from .cto_template import make_cto_template

W, H = 12192000, 6858000


def _prs():
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(W), Emu(H)
    return prs


def _fx(x, y, w, h):
    return Emu(int(W * x)), Emu(int(H * y)), Emu(int(W * w)), Emu(int(H * h))


def make_single_box_template() -> bytes:
    prs = _prs()
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = "Gremienvorlage"
    cover.placeholders[1].text = "[Thema und Datum]"
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Ausgangslage"
    for i, (label, prompt) in enumerate((("Situation", "[Beschreiben Sie die aktuelle Lage]"), ("Anlass", "[Warum wird jetzt entschieden?]"))):
        tb = s.shapes.add_textbox(*_fx(0.06, 0.2 + i * 0.3, 0.88, 0.26))
        tf = tb.text_frame
        tf.word_wrap = True
        r = tf.paragraphs[0].add_run()
        r.text = label
        r.font.bold = True
        r.font.size = Pt(18)
        p = tf.add_paragraph()
        r2 = p.add_run()
        r2.text = prompt
        r2.font.italic = True
        r2.font.size = Pt(14)
        r2.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
    t = prs.slides.add_slide(prs.slide_layouts[5])
    t.shapes.title.text = "Optionen"
    gf = t.shapes.add_table(3, 3, *_fx(0.06, 0.25, 0.88, 0.3))
    for c, h in enumerate(("Option", "Beschreibung", "Kosten")):
        gf.table.cell(0, c).text = h
    pic = prs.slides.add_slide(prs.slide_layouts[8])
    pic.shapes.title.text = "Anlage und Skizze"
    end = prs.slides.add_slide(prs.slide_layouts[6])
    tb = end.shapes.add_textbox(*_fx(0.3, 0.4, 0.4, 0.1))
    tb.text_frame.text = "Vielen Dank"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_columns_template() -> bytes:
    prs = _prs()
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = "Committee paper"
    cover.placeholders[1].text = "[Subtitle]"
    s = prs.slides.add_slide(prs.slide_layouts[3])  # title + two content placeholders
    s.shapes.title.text = "Options and consequences"
    s.placeholders[1].text = "[Describe option A and its consequences]"
    s.placeholders[2].text = "[Describe option B and its consequences]"
    for x, t in ((0.04, "Page 2"), (0.3, "Owner: Dept. XYZ"), (0.6, "Classification: CONFIDENTIAL")):
        tb = s.shapes.add_textbox(*_fx(x, 0.94, 0.25, 0.04))
        tb.text_frame.text = t
    div = prs.slides.add_slide(prs.slide_layouts[2])
    div.shapes.title.text = "Appendix"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _dark(prs, layout_idx=6):
    """A slide on a dark background (white text): a template does not have to be white."""
    s = prs.slides.add_slide(prs.slide_layouts[layout_idx])
    bg = s.background.fill
    bg.solid()
    bg.fore_color.rgb = RGBColor(0x14, 0x1E, 0x32)
    return s


def _tx(slide, x, y, w, h, text, size=14, bold=False, italic=False, color=(255, 255, 255)):
    tb = slide.shapes.add_textbox(*_fx(x, y, w, h))
    tb.text_frame.word_wrap = True
    for k, line in enumerate(text.split("\n")):  # one paragraph per line, as PowerPoint stores it
        para = tb.text_frame.paragraphs[0] if k == 0 else tb.text_frame.add_paragraph()
        r = para.add_run()
        r.text, r.font.size, r.font.bold, r.font.italic = line, Pt(size), bold, italic
        r.font.color.rgb = RGBColor(*color)
    return tb


def make_dark_cards_template() -> bytes:
    """Dark 16:9 template: a 2x2 grid of cards (each card = a bold label on top of a grey prompt in its own text box), a heading drawn as a plain text box (no title placeholder)."""
    prs = _prs()
    c = _dark(prs)
    _tx(c, 0.08, 0.35, 0.84, 0.15, "Strategie-Board 2027", 40, True)
    _tx(c, 0.08, 0.55, 0.6, 0.08, "[Thema und Sitzungsdatum]", 18, italic=True, color=(160, 170, 190))
    s = _dark(prs)
    _tx(s, 0.06, 0.05, 0.88, 0.1, "Lage in vier Feldern", 30, True)
    for k, (lab, prompt) in enumerate((("Markt", "[Wie entwickelt sich der Markt?]"), ("Wettbewerb", "[Wer sind die Wettbewerber?]"), ("Kosten", "[Welche Kosten fallen an?]"), ("Risiken", "[Was kann schiefgehen?]"))):
        x, y = 0.06 + (k % 2) * 0.45, 0.2 + (k // 2) * 0.38
        card = s.shapes.add_shape(1, *_fx(x, y, 0.43, 0.34))
        card.fill.solid()
        card.fill.fore_color.rgb = RGBColor(0x24, 0x34, 0x52)
        card.line.fill.background()
        _tx(s, x + 0.02, y + 0.02, 0.39, 0.06, lab, 18, True)
        _tx(s, x + 0.02, y + 0.09, 0.39, 0.22, prompt, 14, italic=True, color=(150, 160, 180))
    e = _dark(prs)
    _tx(e, 0.3, 0.45, 0.4, 0.1, "Ende der Vorlage", 28, True)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_placeholder_only_43_template() -> bytes:
    """4:3 template that draws everything with layout placeholders: title, a body placeholder per slide (empty, prompt only in the layout), a two-content slide, a footer text box with metadata."""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(9144000), Emu(6858000)
    t = prs.slides.add_slide(prs.slide_layouts[0])
    t.shapes.title.text = "Vorstandsvorlage"
    t.placeholders[1].text = "[Titel der Vorlage]"
    a = prs.slides.add_slide(prs.slide_layouts[1])
    a.shapes.title.text = "Sachstand"
    b = prs.slides.add_slide(prs.slide_layouts[3])
    b.shapes.title.text = "Gegenüberstellung"
    for sl in (a, b):
        tb = sl.shapes.add_textbox(Emu(457200), Emu(6300000), Emu(8229600), Emu(300000))
        tb.text_frame.text = "Stand: 01.01.2027 | Bereich: Exxx | Klassifizierung: VERTRAULICH"
        tb.text_frame.paragraphs[0].runs[0].font.size = Pt(10)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_table_notes_template() -> bytes:
    """Table-heavy template: a status table with fixed row labels, an optional slide with a red designer's note, tick boxes (empty squares with a label) and a chart slide."""
    prs = _prs()
    c = prs.slides.add_slide(prs.slide_layouts[0])
    c.shapes.title.text = "Statusbericht"
    c.placeholders[1].text = "[Projekt, Datum]"
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Projektstatus"
    gf = s.shapes.add_table(4, 3, *_fx(0.06, 0.22, 0.88, 0.4))
    for r, row in enumerate((("Bereich", "Status", "Kommentar"), ("Kosten", "", ""), ("Termine", "", ""), ("Qualität", "", ""))):
        for k, v in enumerate(row):
            gf.table.cell(r, k).text = v
    o = prs.slides.add_slide(prs.slide_layouts[5])
    o.shapes.title.text = "Zusatzinformation"
    _tx(o, 0.06, 0.88, 0.88, 0.06, "Folie optional – nur bei Bedarf mit Bild füllen", 14, True, color=(220, 30, 30))
    d = prs.slides.add_slide(prs.slide_layouts[5])
    d.shapes.title.text = "Beschlussvorlage"
    for k, lab in enumerate(("Information", "Entscheidung")):
        box = d.shapes.add_shape(1, *_fx(0.62 + k * 0.17, 0.06, 0.03, 0.05))
        box.fill.background()
        box.line.color.rgb = RGBColor(0, 0, 0)
        _tx(d, 0.66 + k * 0.17, 0.06, 0.13, 0.05, lab, 14, color=(0, 0, 0))
    _tx(d, 0.06, 0.2, 0.88, 0.5, "Beschlussvorschlag:\n[Was soll der Ausschuss beschließen?]", 16, color=(60, 60, 60))
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_repeated_heading_template() -> bytes:
    """Every content slide carries the same heading (a copied placeholder title) and asks for different things; one slide has its own heading."""
    prs = _prs()
    c = prs.slides.add_slide(prs.slide_layouts[0])
    c.shapes.title.text = "Board Template"
    c.placeholders[1].text = "[Topic and date]"
    for label in ("Market", "Cost", "Risks"):
        sl = prs.slides.add_slide(prs.slide_layouts[5])
        sl.shapes.title.text = "Executive Summary"
        tb = sl.shapes.add_textbox(*_fx(0.06, 0.25, 0.88, 0.5))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.paragraphs[0].add_run().text = label
        tf.add_paragraph().add_run().text = f"[Describe {label.lower()}]"
    sl = prs.slides.add_slide(prs.slide_layouts[5])
    sl.shapes.title.text = "Appendix"
    tb = sl.shapes.add_textbox(*_fx(0.06, 0.25, 0.88, 0.5))
    tb.text_frame.text = "[Details]"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


CORPUS = {"repeated-heading": make_repeated_heading_template, "blank": make_blank_template, "cto": make_cto_template, "single-box": make_single_box_template, "columns": make_columns_template, "dark-cards": make_dark_cards_template, "placeholders-4x3": make_placeholder_only_43_template, "table-notes": make_table_notes_template}


def fill_groups(plan: dict, lang: str = "en") -> dict:
    """Content for every place of every slide the template has, made from its labels (what a writer would have produced, in the shape of the specs)."""
    cl = lambda t: {"text": t, "claim_ids": ["c1"]}  # noqa: E731
    out: dict[int, list] = {}
    for f in plan["frames"]:
        if f["role"] not in ("content", "summary", "decision", "sources"):
            continue
        blocks, texts = [], 0
        for r in f["regions"]:
            if r["kind"] == "table":
                hdr = r.get("header") or ["A", "B"]
                blocks.append({"slot": "table", "type": "table", "header": hdr, "rows": [[f"{h} 1" for h in hdr], [f"{h} 2" for h in hdr]], "claim_ids": ["c1"]})
            elif r["kind"] == "chart":
                blocks.append({"slot": "chart", "type": "chart", "chart": {"type": "column", "title": "T", "unit": "M€", "labels": ["A", "B"], "series": [{"name": "S", "values": [1, 2]}]}, "claim_ids": ["c1"]})
            elif r["kind"] in ("text", "lead"):
                texts += 1
        if texts:
            blocks.insert(0, {"slot": "bullets", "type": "bullets", "items": [cl(f"Finding {k} for {f['n']}") for k in range(1, 3)]})
        layout = "bullets" if not blocks or (len(blocks) == 1 and blocks[0]["type"] == "bullets") else None
        if layout is None:
            kinds = [b["type"] for b in blocks]
            layout = "table" if kinds == ["table"] else "text-chart" if kinds == ["bullets", "chart"] else "table-callout" if "table" in kinds else "bullets"
            if layout != "bullets" and layout != "table":
                blocks = [b for b in blocks if b["type"] in ("bullets", "chart")] if layout == "text-chart" else blocks
        spec = normalise({"layout": layout, "title": f"Message {f['n']}", "kind": "summary" if f["role"] == "summary" else "content", "blocks": blocks}, lang)[0]
        out[f["n"]] = [spec]
    return out
