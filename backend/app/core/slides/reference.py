"""What a reference deck (the committee's template, or the previous report) gives the new deck, read in code.

The new deck is built INSIDE the reference file: its slide master, layouts, theme, fonts and colours stay as they are. On top of that this module
finds the things a layout alone does not carry, so nothing of the original is lost:

  cover      the first slide when it is a title slide (with its pictures, logos, extra text): it is kept and only its title and subtitle are replaced
  layout     the layout the content slides of the reference use most often (the new content slides use it too)
  region     the area of that layout where content goes (its body placeholder), the slots of our layouts are fitted into it
  furniture  things that sit on the slides themselves and repeat on most content slides: a logo, a coloured band, a "Confidential" label,
             the footer and the slide number. They are copied to every new slide.

Nothing here decides what the report says. It only decides where it goes and what stays around it.
"""
from __future__ import annotations

import copy
import io
from collections import Counter
from dataclasses import dataclass, field

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

TITLES = (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.VERTICAL_TITLE)
SUBTITLES = (PP_PLACEHOLDER.SUBTITLE,)
BODIES = (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT)
EDGE = (PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.FOOTER, PP_PLACEHOLDER.DATE)
MAX_FURNITURE = 14
R_NS = ("r:embed", "r:link", "r:id=", "r:pict")


@dataclass
class Furniture:
    kind: str  # pic | xml | edge
    left: int = 0
    top: int = 0
    width: int = 0
    height: int = 0
    blob: bytes = b""
    element: object = None
    ph: object = None  # placeholder type of an edge element (slide number, footer, date)


@dataclass
class Reference:
    cover: int | None = None  # index of the cover slide to keep
    layout: str | None = None  # name of the layout the content slides use
    region: tuple[int, int, int, int] | None = None  # x, y, w, h (EMU) where content goes
    furniture: list[Furniture] = field(default_factory=list)
    has_summary: bool = False
    has_decision: bool = False
    warnings: list[str] = field(default_factory=list)


def _ph_type(sh):
    try:
        return sh.placeholder_format.type if sh.is_placeholder else None
    except Exception:  # noqa: BLE001
        return None


def _text(sh) -> str:
    return " ".join(sh.text_frame.text.split()) if getattr(sh, "has_text_frame", False) and sh.has_text_frame else ""


def _has_rel(el) -> bool:
    from lxml import etree

    raw = etree.tostring(el)
    return any(k.encode() in raw for k in R_NS)


def is_cover(slide, index: int, layout_has_title_slide: bool) -> bool:
    """The first slide of the reference is a cover when it is built like one: a title slide layout, or few words and no chart or table."""
    if index != 0:
        return False
    words, tables, charts = 0, 0, 0
    for sh in slide.shapes:
        if getattr(sh, "has_chart", False) and sh.has_chart:
            charts += 1
        if getattr(sh, "has_table", False) and sh.has_table:
            tables += 1
        words += len(_text(sh).split())
    if charts or tables:
        return False
    return layout_has_title_slide or words <= 40


def _layout_is_title(layout) -> bool:
    types = {_ph_type(p) for p in layout.placeholders}
    return PP_PLACEHOLDER.CENTER_TITLE in types or (PP_PLACEHOLDER.SUBTITLE in types)


def _sig(sh) -> tuple:
    return (str(sh.shape_type), round((sh.left or 0) / 20000), round((sh.top or 0) / 20000), round((sh.width or 0) / 20000), round((sh.height or 0) / 20000), _text(sh)[:30])


def _region(layout, W: int, H: int) -> tuple[int, int, int, int] | None:
    body = [p for p in layout.placeholders if _ph_type(p) in BODIES and p.width and p.height]
    if body:
        b = max(body, key=lambda p: p.width * p.height)
        if b.width >= W * 0.45 and b.height >= H * 0.3:
            return int(b.left), int(b.top), int(b.width), int(b.height)
    tl = next((p for p in layout.placeholders if _ph_type(p) in TITLES and p.height), None)
    top = int(tl.top + tl.height + H * 0.03) if tl is not None else int(H * 0.2)
    if top > H * 0.4:
        return None
    left = int(tl.left) if tl is not None else int(W * 0.044)
    return left, top, int(W - 2 * left), int(H * 0.93 - top)


def read(prs) -> Reference:
    """Reads an opened Presentation (before any slide is dropped)."""
    ref = Reference()
    slides = list(prs.slides)
    W, H = int(prs.slide_width), int(prs.slide_height)
    if not slides:
        return ref
    if is_cover(slides[0], 0, _layout_is_title(slides[0].slide_layout)):
        ref.cover = 0
    content = [(i, s) for i, s in enumerate(slides) if i != ref.cover and s._element.get("show") != "0"]
    ref.has_summary = any(any(k in (_text(s.shapes.title) if s.shapes.title is not None else "").lower() for k in ("zusammenfassung", "summary", "management")) for _, s in content)
    ref.has_decision = any(any(k in (_text(s.shapes.title) if s.shapes.title is not None else "").lower() for k in ("beschluss", "decision", "resolution", "entscheidung")) for _, s in content)
    if not content:
        return ref
    names = Counter(s.slide_layout.name for _, s in content)
    ref.layout = names.most_common(1)[0][0]
    layout = next(s.slide_layout for _, s in content if s.slide_layout.name == ref.layout)
    ref.region = _region(layout, W, H)

    # what repeats on the content slides themselves
    seen: Counter = Counter()
    first: dict[tuple, object] = {}
    edge: dict[object, object] = {}
    for _, s in content:
        done = set()
        for sh in s.shapes:
            t = _ph_type(sh)
            if t in EDGE:
                if s.slide_layout.name == ref.layout and t not in edge:
                    edge[t] = sh
                continue
            if t is not None or sh.width is None or sh.height is None:
                continue
            if getattr(sh, "has_chart", False) and sh.has_chart or getattr(sh, "has_table", False) and sh.has_table:
                continue
            sig = _sig(sh)
            if sig in done:
                continue
            done.add(sig)
            seen[sig] += 1
            first.setdefault(sig, sh)
    need = max(2, -(-len(content) // 2))  # on at least half of the content slides
    for sig, n in seen.most_common():
        if n < need or len(ref.furniture) >= MAX_FURNITURE:
            continue
        sh = first[sig]
        # large pictures and big text boxes are content, not furniture
        if (sh.width or 0) * (sh.height or 0) > W * H * 0.35:
            continue
        if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
            try:
                ref.furniture.append(Furniture("pic", int(sh.left), int(sh.top), int(sh.width), int(sh.height), blob=sh.image.blob))
            except Exception:  # noqa: BLE001
                ref.warnings.append("a repeated picture could not be copied")
        elif not _has_rel(sh._element):
            ref.furniture.append(Furniture("xml", int(sh.left), int(sh.top), int(sh.width), int(sh.height), element=copy.deepcopy(sh._element)))
        else:
            ref.warnings.append("a repeated shape with embedded media was left out")
    for t, sh in edge.items():
        ref.furniture.append(Furniture("edge", element=copy.deepcopy(sh._element), ph=t))
    return ref


def of(data: bytes) -> tuple[Reference, "Presentation"]:
    prs = Presentation(io.BytesIO(data))
    return read(prs), prs


# ---------------------------------------------------------------------------------------------------- writing into slides
def set_text(shape, text: str) -> None:
    """Replaces the text of a shape and keeps the formatting of its first run (font, size, colour)."""
    tf = shape.text_frame
    paras = tf.paragraphs
    first = paras[0]
    for p in paras[1:]:
        p._p.getparent().remove(p._p)
    runs = first.runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r._r.getparent().remove(r._r)
    else:
        first.text = text


def _font_px(shape) -> float:
    best = 0.0
    for p in shape.text_frame.paragraphs:
        for r in p.runs:
            if r.font.size:
                best = max(best, r.font.size.pt)
    return best


def cover_shapes(slide) -> tuple[object | None, object | None]:
    """(title shape, subtitle shape) of a kept cover slide: placeholders first, otherwise by size of the text."""
    title = sub = None
    for sh in slide.shapes:
        t = _ph_type(sh)
        if t in TITLES and title is None:
            title = sh
        elif t in SUBTITLES and sub is None:
            sub = sh
    if title is None:
        texts = [sh for sh in slide.shapes if _text(sh) and _ph_type(sh) not in EDGE]
        if texts:
            title = max(texts, key=lambda sh: (_font_px(sh), len(_text(sh))))
    if sub is None:
        rest = [sh for sh in slide.shapes if _text(sh) and sh is not title and _ph_type(sh) not in EDGE and (sh.top or 0) >= ((title.top or 0) if title is not None else 0)]
        if rest:
            sub = min(rest, key=lambda sh: sh.top or 0)
    return title, sub


def _fresh_ids(tree, el) -> None:
    """A copied shape gets ids that no other shape of the slide has (PowerPoint repairs files with clashing ids)."""
    ids = [int(x) for x in tree.xpath("//p:cNvPr/@id") if str(x).isdigit()]
    nxt = max(ids or [1]) + 1
    for c in el.xpath(".//p:cNvPr"):
        c.set("id", str(nxt))
        nxt += 1


def add_furniture(slide, ref: Reference) -> None:
    """Copies what repeats on the reference's content slides onto a new content slide (behind the content)."""
    tree = slide.shapes._spTree
    at = 2
    layout_edge = {}
    for sh in slide.slide_layout.placeholders:
        layout_edge.setdefault(_ph_type(sh), sh)
    for f in ref.furniture:
        try:
            if f.kind == "pic":
                pic = slide.shapes.add_picture(io.BytesIO(f.blob), f.left, f.top, f.width, f.height)
                tree.remove(pic._element)
                tree.insert(at, pic._element)
                at += 1
            elif f.kind == "xml":
                el = copy.deepcopy(f.element)
                _fresh_ids(tree, el)
                tree.insert(at, el)
                at += 1
            elif f.kind == "edge" and f.ph in layout_edge and not any(_ph_type(x) == f.ph for x in slide.placeholders):
                el = copy.deepcopy(f.element)
                _fresh_ids(tree, el)
                tree.append(el)
        except Exception:  # noqa: BLE001  one decoration that cannot be copied must not stop the deck
            continue
