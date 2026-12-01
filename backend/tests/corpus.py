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


CORPUS = {"blank": make_blank_template, "cto": make_cto_template, "single-box": make_single_box_template, "columns": make_columns_template}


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
