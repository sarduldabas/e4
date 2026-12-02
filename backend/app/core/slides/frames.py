"""Reads a PowerPoint template (or a previous report used as one) slide by slide, as FRAMES.

The committee's template is final: every slide of it is in the new deck, in the same order, with its own wording (headings, sub-headings, labels, column headers,
fixed sentences), colours, fonts, pictures and shapes. What changes is only what the template leaves open for the author. This module finds out, in code,
what that is on each slide:

  role      cover | closing | agenda | summary | decision | sources | content | static | hidden
              content   a slide with something to fill: it becomes a section of the report
              static    a slide that stays exactly as it is (agenda, disclaimer, appendix divider, thank-you ...)
  title     the heading of the slide (kept word by word)
  regions   the places the author is meant to fill: a body placeholder, a box with a prompt text ("[Describe the situation]") or empty, a table (its
            header stays), a chart (its look stays), a picture placeholder. Each has the label (sub-heading) that stands above or next to it
  free      the free area of a slide that has a heading but no marked place to write (content goes below its fixed texts)

A previous report that is used as the template (mode "previous") is read the same way, except that its content (long texts, tables, charts, big pictures)
counts as the open places, and that its titles may be replaced.

Nothing here decides what the report says. All boxes are in EMU on the slide.
"""
from __future__ import annotations

import io
import re

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

from . import reference

TITLES = reference.TITLES
BODIES = reference.BODIES
EDGE = reference.EDGE

# agenda, contents, disclaimer, appendix divider, thank-you ...: slides that stay as they are
STATIC_TITLE = re.compile(
    r"\b(agenda|tagesordnung|inhalt(s(verzeichnis)?)?|contents?|table of contents|disclaimer|haftungsausschluss|impressum|vertraulich(keit)?|confidential(ity)?|"
    r"anhang|appendix|backup|glossar(y)?|abkürzung(en|sverzeichnis)?|abbreviations?|version(en|shistorie)?|änderungshistorie|change (history|log)|revision(s)?|"
    r"verteiler|distribution|dank|thank|fragen|questions|q\s*&\s*a|kontakt|contact|ende|the end)\b", re.I)
SOURCES_TITLE = re.compile(r"\b(quellen(verzeichnis)?|sources?|literatur(verzeichnis)?|references?|bibliograph\w*)\b", re.I)
SUMMARY_TITLE = re.compile(r"\b(management[- ]?summary|zusammenfassung|executive summary|kurzfassung|summary|überblick auf einen blick)\b", re.I)
DECISION_TITLE = re.compile(r"\b(beschluss(vorschlag|empfehlung|antrag)?|decision( requested)?|resolution|entscheidung(svorschlag)?|recommendation|empfehlung)\b", re.I)
DIVIDER_LAYOUT = re.compile(r"section|abschnitt|trenn|divider|kapitel|chapter", re.I)
PROMPT_CUES = ("click to", "klicken sie", "eingeben", "einfügen", "platzhalter", "placeholder", "lorem ipsum", "insert", "enter text", "add text", "your text", "ihr text",
               "beschreibung", "describe", "xxx", "tbd", "tba", "text hier", "hier text", "bitte ", "please ")
SOURCE_LINE = re.compile(r"^\s*(quelle|quellen|source|sources|stand)\b", re.I)

MIN_REGION_W, MIN_REGION_H = 0.12, 0.07  # of the slide: smaller empty shapes are decoration, not places to write
FOOTER_TOP = 0.90  # shapes whose top lies below this share of the slide height are footer furniture


def _text(sh) -> str:
    return " ".join(sh.text_frame.text.split()) if getattr(sh, "has_text_frame", False) and sh.has_text_frame else ""


def _words(t: str) -> int:
    return len(t.split())


def is_prompt(text: str) -> bool:
    """A text that tells the author what to write (to be written over), as opposed to a fixed wording of the template."""
    t = text.strip()
    if not t:
        return True
    if re.fullmatch(r"[\[<{(«‹].*[\]>})»›]", t, re.S):
        return True
    low = t.lower()
    if len(t) <= 200 and any(c in low for c in PROMPT_CUES):
        return True
    if re.fullmatch(r"[.…_\-–x ]{3,}", low):
        return True
    return False


def _ph(sh):
    return reference._ph_type(sh)


def _box(sh) -> list[int]:
    return [int(sh.left or 0), int(sh.top or 0), int(sh.width or 0), int(sh.height or 0)]


def _font_pt(sh) -> float:
    best = 0.0
    if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                if r.font.size:
                    best = max(best, r.font.size.pt)
    return best


def title_shape(slide, H: int):
    """The heading of a slide: its title placeholder, else the biggest text in the upper part."""
    t = slide.shapes.title
    if t is not None and _text(t):
        return t
    cands = [sh for sh in slide.shapes if _text(sh) and _ph(sh) not in EDGE and (sh.top or 0) < H * 0.3 and sh.shape_type != MSO_SHAPE_TYPE.GROUP]
    if not cands:
        return t
    return max(cands, key=lambda sh: (_font_pt(sh), -(sh.top or 0)))


def layout_heading(slide, H: int) -> str:
    """The heading a slide gets from its LAYOUT (a template often draws "Executive Summary" on the layout, the slide itself has no title): the biggest real text of the layout's upper part."""
    best, key = "", None
    for sh in slide.slide_layout.shapes:
        t = _text(sh)
        if not t or _ph(sh) in EDGE or sh.top is None or sh.top >= H * 0.25 or sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            continue
        if _ph(sh) is not None and (is_prompt(t) or re.search(r"click to|klicken sie|master", t, re.I)):
            continue  # the prompt of a placeholder, not a heading
        if _words(t) > 9:
            continue
        k = (_font_pt(sh), -sh.top)
        if key is None or k > key:
            best, key = t, k
    return best


def heading(slide, H: int) -> tuple:
    """(shape, text) of the heading: the slide's own title, else the layout's heading text (no shape on the slide), else the biggest text of the slide's upper part."""
    t = slide.shapes.title
    if t is not None and _text(t):
        return t, _text(t)
    lh = layout_heading(slide, H)
    if lh:
        return None, lh
    sh = title_shape(slide, H)
    return sh, (_text(sh) if sh is not None else "")


def layout_prompt(sh) -> str:
    """The prompt text a placeholder shows (kept on the layout when the slide's placeholder is empty)."""
    try:
        base = sh._base_placeholder
        t = _text(base) if base is not None and _ph(base) not in EDGE else ""
    except Exception:  # noqa: BLE001
        return ""
    return "" if re.search(r"click to|klicken sie|master (title|text)", t, re.I) else t


IMAGE_WORDS = re.compile(r"\b(image|images|picture|photo|bild|bilder|foto|abbildung|grafik|visual(?:ization|isation)?|screenshot)\b", re.I)
def _hidden(slide) -> bool:
    return slide._element.get("show") == "0"


IMAGE_LABEL = re.compile(r"^(image|images|bild|bilder|abbildung|picture|photo|foto|grafik|graphic|diagram|diagramm)\b[\s:.-]*$", re.I)
NOTE_WORDS = re.compile(r"\b(optional|folie|slide|hinweis|anmerkung|bitte|löschen|delete|remove|vorlage|template|note|beispiel|example|platzhalter|placeholder)\b", re.I)


def _is_red(rgb) -> bool:
    try:
        r, g, b = rgb[0], rgb[1], rgb[2]
    except Exception:  # noqa: BLE001
        return False
    return r >= 170 and g <= 90 and b <= 90


def _note(sh) -> bool:
    """A designer's note on the template slide ("Folie optional mit Bild"): short text, written in red, not a placeholder. It is an instruction to the author of the template, not part of a report."""
    if not (getattr(sh, "has_text_frame", False) and sh.has_text_frame) or getattr(sh, "is_placeholder", False):
        return False
    txt = _text(sh)
    if not txt or _words(txt) > 12:
        return False
    runs = [r for p in sh.text_frame.paragraphs for r in p.runs if r.text.strip()]
    if not runs:
        return False
    try:
        red = all(r.font.color is not None and r.font.color.type is not None and _is_red(r.font.color.rgb) for r in runs)
    except Exception:  # noqa: BLE001
        return False
    if not red:
        return False
    try:
        red_line = sh.line.fill.type is not None and _is_red(sh.line.color.rgb)
    except Exception:  # noqa: BLE001
        red_line = False
    return red_line or bool(NOTE_WORDS.search(txt))


def _holds_text(sh, shapes: list) -> bool:
    """An empty shape with at least one other shape carrying text lying completely inside it (a card, a panel, a frame)."""
    x0, y0, x1, y1 = int(sh.left), int(sh.top), int(sh.left) + int(sh.width), int(sh.top) + int(sh.height)
    for o in shapes:
        if o is sh or o.width is None or o.height is None or not (getattr(o, "has_text_frame", False) and o.has_text_frame and _text(o)):
            continue
        if int(o.left) >= x0 - 1 and int(o.top) >= y0 - 1 and int(o.left) + int(o.width) <= x1 + 1 and int(o.top) + int(o.height) <= y1 + 1:
            return True
    return False


def _has_prompt_paragraph(sh) -> bool:
    """A text box whose label is followed by a paragraph in brackets: "Decision proposal:\n[What should the committee decide?]"."""
    try:
        lines = [" ".join(x.split()) for p in sh.text_frame.paragraphs for x in re.split(r"[\v\n]", p.text)]  # a line break inside a paragraph (Shift+Enter) counts as a line too
        return any(re.fullmatch(r"[\[<{«‹][^\]>}»›]{4,}[\]>}»›]", x) for x in lines)
    except Exception:  # noqa: BLE001
        return False


def _is_deco(sh, W: int, H: int) -> bool:
    """A big empty shape that is a background panel, not a place to write."""
    w, h = sh.width or 0, sh.height or 0
    return w >= W * 0.9 and h >= H * 0.8


def _first_line(sh) -> str:
    for p in sh.text_frame.paragraphs:
        for part in re.split(r"[\v\n]", p.text):
            t = " ".join(part.split())
            if t:
                return t
    return ""


def _label_for(box: list[int], statics: list, W: int, H: int):
    """The sub-heading of a region: the first line of the box that surrounds it ("Situation/Options:" with the place to write inside), else the short fixed text right above it (or right at its left)."""
    x, y, w, h = box
    slack_x, slack_y = W * 0.012, H * 0.012
    inside, best_d = None, None
    for sh in statics:
        t = _first_line(sh) if getattr(sh, "has_text_frame", False) and sh.has_text_frame else ""
        if not t or _words(t) > 9 or sh.top is None or sh.width is None:
            continue
        sx, sy, sw, shh = _box(sh)
        if sx <= x + slack_x and sy <= y + slack_y and sx + sw >= x + w - slack_x and sy + shh >= y + h - slack_y and (sw * shh) < W * H * 0.9:
            area = sw * shh  # the smallest box that holds the place
            if best_d is None or area < best_d:
                inside, best_d = sh, area
    if inside is not None:
        return inside
    best, best_d = None, None
    for sh in statics:
        t = _text(sh)
        if not t or _words(t) > 9 or sh.top is None or sh.width is None:
            continue
        sx, sy, sw, shh = _box(sh)
        above = sy + shh <= y + H * 0.01 and (y - (sy + shh)) <= H * 0.12 and not (sx + sw < x or sx > x + w)
        left = sx + sw <= x + W * 0.01 and (x - (sx + sw)) <= W * 0.15 and not (sy + shh < y or sy > y + h) and sy >= y - H * 0.02
        if not (above or left):
            continue
        d = (y - (sy + shh)) if above else (x - (sx + sw)) * 0.5 + 1
        if best is None or d < best_d:
            best, best_d = sh, d
    return best


def _free_area(slide, title, regions_shapes: set, W: int, H: int) -> list[int]:
    """Where content goes on a slide that has a heading but no marked place: below the heading and the fixed texts that lie under it, above the footer."""
    left = int(title.left) if title is not None and title.left is not None else int(W * 0.045)
    width = W - 2 * left
    if title is not None and title.width and title.left is not None and title.width < W * 0.6:
        left, width = int(W * 0.045), int(W * 0.91)
    y0 = int((title.top + title.height) if title is not None and title.top is not None else H * 0.18)
    y1 = int(H * 0.93)
    for sh in slide.shapes:
        if (title is not None and int(sh.shape_id) == int(title.shape_id)) or int(sh.shape_id) in regions_shapes or sh.top is None or sh.height is None:
            continue
        top, bot = int(sh.top), int(sh.top + sh.height)
        if top >= H * FOOTER_TOP or (top >= H * 0.5 and (_text(sh) or sh.shape_type == MSO_SHAPE_TYPE.GROUP) and not (sh.width or 0) >= W * 0.9):
            y1 = min(y1, top - int(H * 0.01))  # the footer and fixed notes under the content (a source note, a legend) stay clear
        elif top < H * 0.45 and bot < H * 0.6 and (_text(sh) or sh.shape_type == MSO_SHAPE_TYPE.GROUP):
            y0 = max(y0, bot)
    y0 += int(H * 0.025)
    if y0 > H * 0.6 or y1 - y0 < H * 0.15:  # the fixed texts take everything: fall back to the area under the heading
        y0 = int((title.top + title.height) + H * 0.03) if title is not None and title.top is not None else int(H * 0.2)
    return [left, y0, width, max(int(H * 0.1), y1 - y0)]



TINY_W, TINY_H = 0.06, 0.025  # a place to write is at least this share of the slide wide and high; anything smaller (a tick box, a bullet dot, a logo slot) is never written into
CHOICE_INFO = re.compile(r"^\W*(zur\s+)?(information|kenntnis(nahme)?|for\s+information|information\s+only)\W*$", re.I)
CHOICE_DECISION = re.compile(r"^\W*(zur\s+)?(entscheidung|decision|for\s+decision|beschluss|genehmigung|approval)\W*$", re.I)
TICK_GLYPHS = ("\u2610", "\u25a1", "\u2b1c")  # ballot box, white square


def _tiny(sh, W: int, H: int) -> bool:
    """A shape too small to hold writing: narrow, or a small near-square (tick boxes, dots)."""
    if sh.width is None or sh.height is None:
        return False
    w, h = int(sh.width), int(sh.height)
    return w < W * TINY_W or h < H * TINY_H or (max(w, h) < W * 0.07 and 0.5 < w / max(h, 1) < 2.0)


def _choices(shapes: list, W: int, H: int) -> list[dict]:
    """Tick boxes beside a short choice label ("Information", "Entscheidung"): the author ticks the one that applies.
    [{kind: information | decision, label, label_shape, box_shape (None when the box is a glyph in the label's own text)}]"""
    out: list[dict] = []
    flat = [sh for sh in shapes if sh.width is not None and sh.height is not None and sh.shape_type != MSO_SHAPE_TYPE.GROUP]
    labs, cands = [], []
    for lab in flat:
        if not (getattr(lab, "has_text_frame", False) and lab.has_text_frame):
            continue
        raw = _text(lab)
        bare = raw.strip(" ".join(TICK_GLYPHS) + " \t")
        kind = "information" if CHOICE_INFO.match(bare) else "decision" if CHOICE_DECISION.match(bare) else None
        if not kind or _words(bare) > 4:
            continue
        labs.append((lab, kind, bare, any(g in raw for g in TICK_GLYPHS)))
        for sq in flat:
            if sq is lab or not _tiny(sq, W, H) or (getattr(sq, "has_text_frame", False) and sq.has_text_frame and _text(sq) and _text(sq) not in TICK_GLYPHS):
                continue
            cx, cy = int(sq.left) + int(sq.width) // 2, int(sq.top) + int(sq.height) // 2
            slack = int(W * 0.04)
            if int(lab.left) - slack <= cx <= int(lab.left) + int(lab.width) + slack and int(lab.top) - slack <= cy <= int(lab.top) + int(lab.height) + slack:
                dl, dr = abs(cx - int(lab.left)), abs(cx - (int(lab.left) + int(lab.width)))
                cands.append((min(dl, dr), int(lab.shape_id), int(sq.shape_id), "left" if dl <= dr else "right"))

    def assign(side: str | None) -> tuple[dict, int]:
        taken_l, taken_b, got, cost = set(), set(), {}, 0
        for d, li, bi, sd in sorted(cands):  # the closest pairs first: a box belongs to one label only
            if (side and sd != side) or li in taken_l or bi in taken_b:
                continue
            taken_l.add(li)
            taken_b.add(bi)
            got[li] = bi
            cost += d
        return got, cost

    # the boxes of one slide stand on the same side of their labels: the side that pairs the most labels (then the smallest distances) wins
    options = [assign("left"), assign("right")]
    best = max(options, key=lambda o: (len(o[0]), -o[1]))
    pair = best[0] if len(best[0]) >= len(assign(None)[0]) else assign(None)[0]
    for lab, kind, bare, glyph in labs:
        li = int(lab.shape_id)
        if li in pair:
            out.append({"kind": kind, "label": bare, "label_shape": li, "box_shape": pair[li]})
        elif glyph:
            out.append({"kind": kind, "label": bare, "label_shape": li, "box_shape": None})
    return out


def _classify(slide, idx: int, n: int, ctx: dict, mode: str) -> dict:
    W, H = ctx["W"], ctx["H"]
    layout_name = slide.slide_layout.name or ""
    title, ttext = heading(slide, H)
    hidden = _hidden(slide)
    shapes = list(slide.shapes)
    regions: list[dict] = []
    region_ids: set = set()
    drops: list[int] = []
    notes: list[int] = []
    statics = []

    def add_region(sh, kind: str, prompt: str = "", placeholder: bool = False):
        regions.append({"id": "", "kind": kind, "shape": int(sh.shape_id), "box": _box(sh), "label": "", "label_shape": None, "prompt": prompt[:700], "placeholder": placeholder})
        region_ids.add(int(sh.shape_id))

    tid = int(title.shape_id) if title is not None else None
    for sh in shapes:
        if tid is not None and int(sh.shape_id) == tid:
            continue
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP or sh.width is None or sh.height is None:
            statics.append(sh)
            continue
        t = _ph(sh)
        if t in EDGE:
            continue
        if getattr(sh, "has_table", False) and sh.has_table:
            add_region(sh, "table")
            continue
        if getattr(sh, "has_chart", False) and sh.has_chart:
            add_region(sh, "chart")
            continue
        if t == PP_PLACEHOLDER.PICTURE:
            (statics.append(sh) if _tiny(sh, W, H) else add_region(sh, "image", placeholder=True))
            continue
        if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
            big = (sh.width * sh.height) > W * H * 0.12
            if mode == "previous" and big and ctx["pic_count"].get(sh.image.sha1 if hasattr(sh, "image") else "", 0) < 2:
                add_region(sh, "image")
            else:
                statics.append(sh)
            continue
        if not (getattr(sh, "has_text_frame", False) and sh.has_text_frame):
            statics.append(sh)
            continue
        txt = _text(sh)
        if not txt and t is None and _holds_text(sh, shapes):  # an empty card or panel with text boxes on top of it: decoration, the boxes on it are the places
            statics.append(sh)
            continue
        if _note(sh):  # a designer's note on the slide: taken off the report, not a text to keep nor a place to write
            notes.append(int(sh.shape_id))
            continue
        if _tiny(sh, W, H):  # a tick box, a dot: never a place to write (the tick boxes are read as choices below)
            statics.append(sh)
            continue
        if t in BODIES:
            if is_prompt(txt) or mode == "previous":
                prompt = txt or layout_prompt(sh)
                add_region(sh, "image" if (not txt and IMAGE_WORDS.search(prompt)) else "text", prompt, placeholder=True)
            else:
                statics.append(sh)
            continue
        if t == PP_PLACEHOLDER.SUBTITLE and idx not in (0, n - 1):
            if is_prompt(txt) or mode == "previous":
                add_region(sh, "lead" if sh.height < H * 0.12 else "text", txt, placeholder=True)
            else:
                statics.append(sh)
            continue
        if _is_deco(sh, W, H):
            statics.append(sh)
            continue
        big_enough = sh.width >= W * MIN_REGION_W and sh.height >= H * MIN_REGION_H
        if mode == "previous":
            if SOURCE_LINE.match(txt):
                drops.append(int(sh.shape_id))
                continue
            if big_enough and H * 0.12 < sh.top < H * FOOTER_TOP:  # a box of the body area, whatever it says: it held the old report's content
                add_region(sh, "text", txt)
            elif re.search(r"\d{2,}", txt) and sh.top < H * FOOTER_TOP:
                drops.append(int(sh.shape_id))  # a figure or date of the old report in a fixed text: it must not stay in the new one
            else:
                statics.append(sh)
            continue
        if is_prompt(txt) and txt and not big_enough and sh.width >= W * 0.35 and sh.top < H * 0.4 and _words(txt) <= 16:
            add_region(sh, "lead", txt)  # a one-line prompt under the heading ("[Key message of this slide]")
        elif (is_prompt(txt) or _has_prompt_paragraph(sh)) and big_enough:
            add_region(sh, "text", txt)
        else:
            statics.append(sh)

    # labels and order of regions
    regions.sort(key=lambda r: (round(r["box"][1] / (H * 0.04)), r["box"][0]))
    labelled: set = set()
    tick_labels = {c["label_shape"] for c in _choices(shapes, W, H)}  # "Information" / "Decision" next to a tick box are not the labels of a place
    for k, r in enumerate(regions, 1):
        r["id"] = f"r{k}"
        lab = _label_for(r["box"], [s for s in statics if id(s) not in labelled and int(s.shape_id) not in tick_labels], W, H)
        if lab is not None:
            r["label"], r["label_shape"] = (_first_line(lab) if _words(_text(lab)) > 9 or "\n" in lab.text_frame.text.strip() else _text(lab)), int(lab.shape_id)
            labelled.add(id(lab))
            if r["kind"] == "text" and not r.get("prompt") and IMAGE_LABEL.match(r["label"].strip()):
                r["kind"] = "image"  # an empty box under the label "Image:" / "Bild:" is for a picture, not for text
        if r["kind"] == "table":
            sh = next(s for s in shapes if int(s.shape_id) == r["shape"])
            rows = sh.table.rows
            r["header"] = [" ".join(c.text.split()) for c in rows[0].cells] if len(rows) else []
            r["rows"] = len(rows) - 1
        if r["kind"] == "chart":
            sh = next(s for s in shapes if int(s.shape_id) == r["shape"])
            try:
                ch = sh.chart
                r["chart_type"] = str(ch.chart_type).split(".")[-1].split(" ")[0]
            except Exception:  # noqa: BLE001
                r["chart_type"] = ""

    static_words = sum(_words(_text(s)) for s in statics if _ph(s) not in EDGE) + (0 if title is None else 0)
    pics = sum(1 for s in statics if s.shape_type == MSO_SHAPE_TYPE.PICTURE)

    # role
    role = "content"
    if hidden:
        role = "hidden"
    elif idx == 0 and reference.is_cover(slide, 0, reference._layout_is_title(slide.slide_layout)) and n > 1:
        role = "cover"
    elif idx == n - 1 and idx > 0 and reference.is_closing(slide, idx, n):
        role = "closing"
    elif not ttext and not regions:
        role = "static"
    elif ttext and SOURCES_TITLE.search(ttext) and _words(ttext) <= 4 and regions:
        role = "sources"
    elif ttext and STATIC_TITLE.search(ttext) and _words(ttext) <= 5:
        role = "agenda" if re.search(r"agenda|tagesordnung|inhalt|contents?", ttext, re.I) else "static"
    elif DIVIDER_LAYOUT.search(layout_name) and not regions:
        role = "static"
    elif ttext and SUMMARY_TITLE.search(ttext) and _words(ttext) <= 6:
        role = "summary"
    elif ttext and DECISION_TITLE.search(ttext) and _words(ttext) <= 6:
        role = "decision"
    elif not regions and (static_words > 45 or reference._layout_is_title(slide.slide_layout)):
        role = "static"  # a lot of fixed text and nothing to fill: a text slide of the template (rules, legal text ...)
    if role not in ("content", "summary", "decision", "sources"):
        regions, region_ids = [], set()  # these slides stay as they are (the cover gets its title and subtitle by position, not by region)
    free = _free_area(slide, title, region_ids, W, H) if role in ("content", "summary", "decision", "sources") else None
    choices = _choices(shapes, W, H) if role in ("content", "summary", "decision", "sources") else []
    return {"n": idx + 1, "choices": choices, "role": role, "title": ttext, "title_shape": int(title.shape_id) if title is not None else None, "layout": layout_name, "hidden": hidden,
            "regions": regions, "free": free, "drops": drops, "notes": notes, "static_words": static_words, "pictures": pics, "key": None}


def analyse(data: bytes, mode: str = "template") -> dict:
    """{size: [W, H], mode, frames: [frame, ...]} for a PowerPoint file; mode 'previous' reads a finished report as the template."""
    prs = Presentation(io.BytesIO(data))
    slides = list(prs.slides)
    W, H = int(prs.slide_width), int(prs.slide_height)
    pic_count: dict = {}
    for s in slides:
        seen = set()
        for sh in s.shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    h = sh.image.sha1
                except Exception:  # noqa: BLE001
                    continue
                if h not in seen:
                    seen.add(h)
                    pic_count[h] = pic_count.get(h, 0) + 1
    ctx = {"W": W, "H": H, "pic_count": pic_count}
    frames = [_classify(s, i, len(slides), ctx, mode) for i, s in enumerate(slides)]
    return {"size": [W, H], "mode": mode, "frames": frames}


def usable(plan: dict) -> bool:
    """A template with at least one slide that has something to fill or to say (a deck made of one title slide cannot give a structure)."""
    return any(f["role"] in ("content", "summary", "decision", "sources") for f in plan.get("frames", []))
