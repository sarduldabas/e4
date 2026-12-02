"""Draws slide specs into a PowerPoint file. Everything on a slide comes from the spec: no text, number or colour is decided here."""
from __future__ import annotations

import io

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt

from . import fit, package_check, reference
from .spec import layouts
from .style import footer_parts, title_color
from .theme import on_color, theme_of

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
TONES = {"decision": "primary", "info": "accent", "warn": "warn", "good": "good"}


def _rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h.lstrip("#").upper())


AREA = (56, 142, 1168, 516)  # where the slots of the layouts sit on the 1280 x 720 canvas: x, y, w, h


class Canvas:
    def __init__(self, prs, region=None):
        self.W, self.H = prs.slide_width, prs.slide_height
        self.sx, self.sy = self.W / 1280, self.H / 720
        self.reg = region  # where content goes on the template's slides (EMU); None: the default area
        self.fscale = 1.0

    def slot(self, b: dict) -> tuple[Emu, Emu, Emu, Emu]:
        """A slot of a layout, fitted into the content area of the template's layout (the default canvas when there is no template)."""
        if not self.reg:
            return self.box(b)
        rx, ry, rw, rh = self.reg
        ax, ay, aw, ah = AREA
        return (Emu(int(rx + (b["x"] - ax) / aw * rw)), Emu(int(ry + (b["y"] - ay) / ah * rh)), Emu(int(b["w"] / aw * rw)), Emu(int(b["h"] / ah * rh)))

    def region_scale(self) -> float:
        """How much smaller the content area is than the default one (text is made smaller by the same factor, never larger)."""
        if not self.reg:
            return 1.0
        ax, ay, aw, ah = AREA
        return max(0.6, min(1.0, (self.reg[2] / (aw * self.sx)) ** 0.5 * (self.reg[3] / (ah * self.sy)) ** 0.5))

    def box(self, b: dict) -> tuple[Emu, Emu, Emu, Emu]:
        return Emu(int(b["x"] * self.sx)), Emu(int(b["y"] * self.sy)), Emu(int(b["w"] * self.sx)), Emu(int(b["h"] * self.sy))

    def pt(self, size: float) -> Pt:
        return Pt(size * self.fscale * self.sy / 9525 * 0.75)  # canvas px -> points (on the default 13.333 in wide slide 1 px = 0.75 pt)


def _frame(shape, *, margin=0.0, anchor=MSO_ANCHOR.TOP):
    tf = shape.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.vertical_anchor = anchor
    m = Emu(int(margin))
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = m
    return tf


def _run(par, text, *, size, color, bold=False, font=None, cv=None):
    r = par.add_run()
    r.text = text
    r.font.size = cv.pt(size)
    r.font.bold = bold
    r.font.color.rgb = _rgb(color)
    if font:
        r.font.name = font
    return r


def _rect(sl, x, y, w, h, fill, *, line=None, shape=MSO_SHAPE.RECTANGLE):
    sp = sl.shapes.add_shape(shape, x, y, w, h)
    sp.shadow.inherit = False
    st = sp._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style")
    if st is not None:
        sp._element.remove(st)  # the theme's shape style would add a shadow and a line
    if fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = _rgb(fill)
    else:
        sp.fill.background()
    if line:
        sp.line.color.rgb = _rgb(line)
        sp.line.width = Pt(0.75)
    else:
        sp.line.fill.background()
    return sp


def _bullet(par, level: int, size_px: float, cv: Canvas):
    pPr = par._p.get_or_add_pPr()
    indent = int(size_px * 1.1 * cv.sx)
    pPr.set("marL", str(indent * (1 + level)))
    pPr.set("indent", str(-indent))
    for tag in ("buNone", "buChar", "buAutoNum"):
        for el in pPr.findall(f"a:{tag}", NS):
            pPr.remove(el)
    bu = etree.SubElement(pPr, f"{{{NS['a']}}}buChar")
    bu.set("char", "–" if level else "•")


class Deck:
    def __init__(self, template: bytes | None, lang: str, style: dict | None = None, keep_all: bool = False):
        self.lang = lang
        self.theme = theme_of(template, style)
        self.template = bool(template)
        self.ref = reference.Reference()
        self.cover_open = False
        self.closing_el = None
        if template:
            self.ref, self.prs = reference.of(template)
            ids = self.prs.slides._sldIdLst
            for i, sld in enumerate(list(ids)):
                if keep_all:  # frame mode (render_frames): every slide of the template stays; the renderer fills them in place
                    continue
                if i == self.ref.cover:  # the cover of the reference stays: its pictures and texts are part of the look
                    self.cover_open = True
                    continue
                if i == self.ref.closing:  # so does its closing slide (contact, thank you): it is moved to the end when the deck is saved
                    self.closing_el = sld
                    continue
                self.prs.part.drop_rel(sld.rId)
                ids.remove(sld)
        else:
            self.prs = Presentation()
            self.prs.slide_width, self.prs.slide_height = Emu(12192000), Emu(6858000)
        self.cv = Canvas(self.prs, self.ref.region)
        self.c = self.theme["colors"]
        self.L = layouts()
        fs = self.theme.get("fonts_set", [])  # a font the author chose wins over the template's
        self.font_h = self.theme["fonts"]["heading"] if (not self.template or "heading" in fs) else None
        self.font_b = self.theme["fonts"]["body"] if (not self.template or "body" in fs) else None
        self.has_ftr = any(f.kind == "edge" and f.ph == reference.PP_PLACEHOLDER.FOOTER for f in self.ref.furniture)
        self.has_num = any(f.kind == "edge" and f.ph == reference.PP_PLACEHOLDER.SLIDE_NUMBER for f in self.ref.furniture)
        self.n = 0
        self.proto = None  # the prototype (layout of the reference) of the slide being built
        self.furniture_floor = None  # a share of the slide height: only the footer zone and logos of the reference are copied onto a new slide (the frame mode sets it)
        self._titles: list = []  # (title shape, shrunk size or None) of the content slides: one size for all of them in the end

    # ------------------------------------------------------------ layouts of the template
    def _layout(self, kind: str):
        ls = list(self.prs.slide_layouts)
        if not self.template:
            return ls[6] if len(ls) > 6 else ls[-1]  # blank
        if kind == "content" and self.ref.layout:  # the layout the reference's own content slides use (or the one of the prototype chosen for this slide)
            for l in ls:
                if l.name == (self.proto.layout if self.proto else self.ref.layout):
                    return l
        def has(l, t):
            return any(str(p.placeholder_format.type).startswith(t) for p in l.placeholders)
        if kind == "title":
            for l in ls:
                if has(l, "CENTER_TITLE") or (has(l, "TITLE") and has(l, "SUBTITLE")):
                    return l
            return ls[0]
        for l in ls:  # a layout with a title and nothing else
            if has(l, "TITLE") and len(l.placeholders) <= 4 and not has(l, "BODY") and not has(l, "SUBTITLE") and not has(l, "OBJECT"):
                return l
        for l in ls:
            if has(l, "TITLE") and not has(l, "SUBTITLE"):
                return l
        return ls[-1]

    def _clear_placeholders(self, sl, keep):
        for ph in list(sl.placeholders):
            if ph not in keep:
                ph._element.getparent().remove(ph._element)

    # ------------------------------------------------------------ slides
    def _kept_cover(self, spec: dict) -> None:
        """The reference's own first slide, with its pictures and texts: only the title and the subtitle are replaced."""
        sl = self.prs.slides[0]
        t, sub = reference.cover_shapes(sl)
        if t is not None:
            reference.set_text(t, spec["title"])
        if sub is not None and spec.get("subtitle"):
            reference.set_text(sub, spec["subtitle"])
        self._notes(sl, spec)
        self.cover_open = False
        self.n += 1

    def title_slide(self, spec: dict) -> None:
        if self.cover_open:
            return self._kept_cover(spec)
        sl = self.prs.slides.add_slide(self._layout("title"))
        cv, c = self.cv, self.c
        if self.template:
            t = sl.shapes.title
            if t is not None:
                t.text = spec["title"]
            subs = [p for p in sl.placeholders if p.placeholder_format.idx == 1]
            if subs:
                subs[0].text = spec.get("subtitle", "")
            self._clear_placeholders(sl, [p for p in [t] + subs if p is not None])
        else:
            _rect(sl, 0, 0, cv.W, cv.H, c["primary"])
            _rect(sl, Emu(int(56 * cv.sx)), Emu(int(250 * cv.sy)), Emu(int(8 * cv.sx)), Emu(int(190 * cv.sy)), c.get("accent_on_dark", c["accent"]))
            tb = sl.shapes.add_textbox(Emu(int(88 * cv.sx)), Emu(int(240 * cv.sy)), Emu(int(1100 * cv.sx)), Emu(int(130 * cv.sy)))
            tf = _frame(tb, anchor=MSO_ANCHOR.TOP)
            _run(tf.paragraphs[0], spec["title"], size=spec.get("title_size", 40) + 10, color=c["on_primary"], bold=True, font=self.font_h, cv=cv)
            sb = sl.shapes.add_textbox(Emu(int(88 * cv.sx)), Emu(int(392 * cv.sy)), Emu(int(1100 * cv.sx)), Emu(int(60 * cv.sy)))
            _run(_frame(sb).paragraphs[0], spec.get("subtitle", ""), size=22, color=c.get("on_primary_muted", "#E5E9EB"), font=self.font_b, cv=cv)
        self._notes(sl, spec)
        self.n += 1

    def slide(self, spec: dict) -> None:
        """One slide, with its own look on top of the deck's: its main colour (table header, key figures) and its table style."""
        st = spec.get("style") or {}
        base_c, base_t = self.c, getattr(self, "tbl", {})
        if spec.get("kind") != "title":
            if st.get("primary_color"):
                self.c = {**base_c, "primary": st["primary_color"], "on_primary": on_color(st["primary_color"])}
            self.tbl = {**(self.theme.get("table") or {}), **(st.get("table") or {})}
        try:
            self._slide(spec)
        finally:
            self.c, self.tbl = base_c, base_t

    def _slide(self, spec: dict) -> None:
        if spec.get("kind") == "title":
            return self.title_slide(spec)
        cv, c, L = self.cv, self.c, self.L
        self.proto = self._proto_for(spec)
        if self.proto:
            cv.reg = self.proto.region
        cv.fscale = 1.0  # titles are sized on their own, not by the content area of the slide before
        sl = self.prs.slides.add_slide(self._layout("content"))
        tx, ty, tw, th = cv.box(L["title_box"])
        t = sl.shapes.title
        if t is not None and self.template:
            t.text = spec["title"]
            own = (spec.get("style") or {}).get("title_color") or ("title" in self.theme.get("colors_set", []) or "primary" in self.theme.get("colors_set", [])) and title_color(self.theme, spec)
            size = self._title_size(t, spec["title"])
            self._titles.append((t, size))
            for p in t.text_frame.paragraphs:
                for r in p.runs:
                    if size:
                        r.font.size = cv.pt(size)
                    if own:
                        r.font.color.rgb = _rgb(own)
                    if self.font_h:
                        r.font.name = self.font_h
            texts = self._text_only(spec)
            bodies = self._body_placeholders(sl, len(texts)) if texts else []
            self._clear_placeholders(sl, [t] + bodies)
        else:
            if t is not None:
                self._clear_placeholders(sl, [])
            _rect(sl, Emu(int(56 * cv.sx)), Emu(int(40 * cv.sy)), Emu(int(6 * cv.sx)), Emu(int(70 * cv.sy)), c["accent"])
            tb = sl.shapes.add_textbox(Emu(int(76 * cv.sx)), ty, Emu(int(1148 * cv.sx)), th)
            tf = _frame(tb, anchor=MSO_ANCHOR.MIDDLE)
            _run(tf.paragraphs[0], spec["title"], size=spec["title_size"], color=title_color(self.theme, spec), bold=True, font=self.font_h, cv=cv)
        if self.template:
            reference.add_furniture(sl, self.proto or self.ref, self.furniture_floor)
        lay = L["layouts"][spec["layout"]]["slots"]
        cv.fscale = cv.region_scale()
        self._table_bottom = None
        if self.template and t is not None and texts and len(bodies) == len(texts):
            for ph, b in zip(bodies, texts):  # the template's own text frames: its font, size, bullets and colours are kept
                self._fill_body(ph, b)
            self._footer(sl, spec)
            self._notes(sl, spec)
            self.n += 1
            return
        for b in spec["blocks"]:
            box = cv.slot(lay[b["slot"]])
            if b["type"] == "bullets" and spec["layout"] == "table-text" and self._table_bottom:
                top = int(self._table_bottom + 24 * cv.sy)  # the text follows the table; no hole between them when the table is short
                if top < int(box[1]):
                    box = (box[0], Emu(top), box[2], Emu(int(box[1]) + int(box[3]) - top))
            getattr(self, "_" + b["type"])(sl, b, box, lay[b["slot"]])
        cv.fscale = 1.0
        self._footer(sl, spec)
        self._notes(sl, spec)
        self.n += 1

    def _title_size(self, t, text: str) -> float | None:
        """None when the template's own title size fits the long action title; else a smaller size (canvas px) at which it does."""
        cv = self.cv
        pt = self._inherited_pt(t) or 32.0
        px = pt * 9525 / (0.75 * cv.sy)
        w = ((t.width or 0) - 2 * 91440) / cv.sx
        h = ((t.height or 0) - 2 * 45720) / cv.sy
        if w <= 0 or h <= 0:
            return None
        size, floor = px, px * 0.62
        while size > floor and fit.lines(text, size * 1.04, w) * size * 1.2 > h:
            size *= 0.93
        return None if size >= px else max(size, floor)

    # ------------------------------------------------------------ the template's own text frames
    def _proto_for(self, spec: dict):
        return reference.proto_for(self.ref, spec)

    @staticmethod
    def _text_only(spec: dict) -> list[dict]:
        return reference.text_only(spec)

    def _body_placeholders(self, sl, n: int) -> list:
        from pptx.enum.shapes import PP_PLACEHOLDER
        phs = [p for p in sl.placeholders if p.placeholder_format.type in (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT)
               and (p.width or 0) >= self.prs.slide_width * 0.15 and (p.height or 0) >= self.prs.slide_height * 0.15]
        phs = sorted(phs, key=lambda p: (int(p.left or 0) // max(1, int(self.prs.slide_width * 0.05)), int(p.top or 0)))
        return phs[:n] if len(phs) >= n else []

    def _body_pt(self, ph) -> float:
        """The size the template gives the first level of this body placeholder (28 pt when it says nothing)."""
        try:
            lay = ph.part.slide.slide_layout
            for lp in lay.placeholders:
                if lp.placeholder_format.idx == ph.placeholder_format.idx:
                    v = lp._element.xpath(".//a:lstStyle/a:lvl1pPr/a:defRPr/@sz")
                    if v:
                        return int(v[0]) / 100
            v = lay.slide_master._element.xpath(".//p:txStyles/p:bodyStyle/a:lvl1pPr/a:defRPr/@sz")
            if v:
                return int(v[0]) / 100
        except Exception:  # noqa: BLE001
            pass
        return 28.0

    def _fill_body(self, ph, b: dict) -> None:
        """Writes the bullets into a body placeholder of the template and sets nothing about how they look: font, size, bullets, indents and colours are the template's.
        Only when the text would not fit is the whole frame scaled down (PowerPoint's own 'shrink text on overflow')."""
        from pptx.enum.text import MSO_AUTO_SIZE
        cv = self.cv
        tf = ph.text_frame
        first = True
        for it in b["items"]:
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            if it.get("heading"):  # the title of a section that shares the slide: no bullet, bold
                pPr = p._p.get_or_add_pPr()
                pPr.set("marL", "0")
                pPr.set("indent", "0")
                etree.SubElement(pPr, f"{{{NS['a']}}}buNone")
                r = p.add_run()
                r.text = it["text"]
                r.font.bold = True
                continue
            p.level = min(int(it.get("level") or 0), 1)
            run = p.add_run()
            run.text = it["text"]
            if it.get("emphasis"):  # the reviewer asked to emphasise this point: bold (the template's own colours stay)
                run.font.bold = True
        pt = self._body_pt(ph)
        px = pt / (0.75 * cv.sy / 9525)
        w, h = (ph.width or 0) / cv.sx, (ph.height or 0) / cv.sy
        sizes, v = [], px
        while v >= px * 0.55:
            sizes.append(max(8, round(v)))
            v *= 0.93
        size, fits = fit.bullets_size([i["text"] for i in b["items"]], w, h, sizes=tuple(dict.fromkeys(sizes)))
        scale = max(0.55, min(1.0, size / px))
        if scale < 0.98:
            tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            na = tf._txBody.bodyPr.find(f"{{{NS['a']}}}normAutofit")
            if na is not None:
                na.set("fontScale", str(int(scale * 20) * 5000))
                if scale < 0.8:
                    na.set("lnSpcReduction", "10000")

    def unify_titles(self) -> None:
        """Slide titles of one deck have one size: the smallest any of the long action titles needed (a short title next to long ones must not be bigger)."""
        sizes = [sz for _, sz in self._titles if sz]
        if not sizes:
            return
        size = min(sizes)
        self.cv.fscale = 1.0
        for t, sz in self._titles:
            if sz == size:
                continue
            for p in t.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = self.cv.pt(size)

    @staticmethod
    def _inherited_pt(t) -> float | None:
        try:
            for r in (r for p in t.text_frame.paragraphs for r in p.runs):
                if r.font.size:
                    return r.font.size.pt
            idx = t.placeholder_format.idx
            lay = t.part.slide.slide_layout
            for ph in lay.placeholders:
                if ph.placeholder_format.idx == idx:
                    v = ph._element.xpath(".//a:lstStyle/a:lvl1pPr/a:defRPr/@sz")
                    if v:
                        return int(v[0]) / 100
            v = lay.slide_master._element.xpath(".//p:titleStyle/a:lvl1pPr/a:defRPr/@sz")
            return int(v[0]) / 100 if v else None
        except Exception:  # noqa: BLE001
            return None

    def _footer(self, sl, spec):
        cv, c, L = self.cv, self.c, self.L
        draw, left, page = footer_parts(self.theme, spec)
        if not draw:
            return
        line = True
        if self.template and not self.theme.get("footer_set"):  # the reference has its own footer and slide number: they stay as they are
            if self.has_ftr:
                return
            line, page = False, page and not self.has_num
            if not left:
                return
        x, y, w, h = cv.box(L["footer_box"])
        if self.template and not self.theme.get("footer_set"):
            y = Emu(int(y - 26 * cv.sy))  # the reference has its own footer text or band down there: the source line sits just above it
        if line:
            ln = sl.shapes.add_connector(1, x, Emu(int(y - 6 * cv.sy)), Emu(x + int(1168 * cv.sx)), Emu(int(y - 6 * cv.sy)))
            ln.line.color.rgb = _rgb(c["line"])
            ln.line.width = Pt(0.5)
            st = ln._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}style")
            if st is not None:
                ln._element.remove(st)
        if left:
            tb = sl.shapes.add_textbox(x, y, w, h)
            _run(_frame(tb).paragraphs[0], left, size=11, color=c["muted"], font=self.font_b, cv=cv)
        if page:
            px, py, pw, ph = cv.box(L["page_box"])
            pb = sl.shapes.add_textbox(px, py, pw, ph)
            p = _frame(pb).paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT
            _run(p, str(self.n + 1), size=11, color=c["muted"], font=self.font_b, cv=cv)

    def _notes(self, sl, spec):
        text = spec.get("notes", "")
        if spec.get("evidence"):
            text += ("\n\n" if text else "") + ("Belege:" if self.lang == "de" else "Evidence:") + "\n" + "\n".join(spec["evidence"])
        if text:
            sl.notes_slide.notes_text_frame.text = text

    # ------------------------------------------------------------ blocks
    def _template_size(self, sl, b, box) -> int | None:
        """In a template deck loose bullets (next to a chart, in a second column) are as big as the template's body text allows: its body size is the ceiling,
        and they shrink only as far as the box needs. None when the template says nothing."""
        cv = self.cv
        bodies = [p for p in sl.slide_layout.placeholders if p.placeholder_format.type in (2, 7)]  # BODY, OBJECT
        if not bodies:
            return None
        pt = self._body_pt_of_layout(sl.slide_layout, bodies[0].placeholder_format.idx)
        px = pt / (0.75 * cv.sy / 9525) / max(cv.fscale, 0.01)
        sizes, v = [], px * 0.85
        while v >= 12:
            sizes.append(round(v))
            v *= 0.93
        size, _ = fit.bullets_size([i["text"] for i in b["items"]], int(box[2]) / cv.sx / max(cv.fscale, 0.01), int(box[3]) / cv.sy / max(cv.fscale, 0.01), sizes=tuple(dict.fromkeys(sizes)) or (12,))
        return size

    @staticmethod
    def _body_pt_of_layout(lay, idx) -> float:
        try:
            for lp in lay.placeholders:
                if lp.placeholder_format.idx == idx:
                    v = lp._element.xpath(".//a:lstStyle/a:lvl1pPr/a:defRPr/@sz")
                    if v:
                        return int(v[0]) / 100
            v = lay.slide_master._element.xpath(".//p:txStyles/p:bodyStyle/a:lvl1pPr/a:defRPr/@sz")
            if v:
                return int(v[0]) / 100
        except Exception:  # noqa: BLE001
            pass
        return 28.0

    def _bullets(self, sl, b, box, raw):
        cv, c = self.cv, self.c
        if self.template:
            ts = self._template_size(sl, b, box)
            if ts:
                b = {**b, "size": ts}
        tb = sl.shapes.add_textbox(*box)
        tf = _frame(tb, margin=fit.PAD * cv.sx * 0.6)
        for i, it in enumerate(b["items"]):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            if it.get("heading"):  # the title of a section that shares the slide: no bullet, bold, in the main colour
                p.space_before = cv.pt(b["size"] * 0.3) if i else cv.pt(0)
                p.space_after = cv.pt(b["size"] * 0.3)
                p.line_spacing = 1.0
                _run(p, it["text"], size=b["size"], color=c["primary"], bold=True, font=self.font_h, cv=cv)
                continue
            sz = b["size"] - (2 if it["level"] else 0)
            _bullet(p, it["level"], sz, cv)
            p.space_after = cv.pt(b["size"] * 0.5)
            p.line_spacing = 1.0
            _run(p, it["text"], size=sz, color=c["primary"] if it.get("emphasis") else c["text"], bold=bool(it.get("emphasis")), font=self.font_b, cv=cv)

    def _kpis(self, sl, b, box, raw):
        cv, c = self.cv, self.c
        x, y, w, h = box
        n, gap = len(b["items"]), int(16 * cv.sx)
        tw = int((w - gap * (n - 1)) / n)
        for i, k in enumerate(b["items"]):
            tx = x + i * (tw + gap)
            _rect(sl, Emu(tx), y, Emu(tw), h, c["soft"])
            _rect(sl, Emu(tx), y, Emu(int(5 * cv.sx)), h, c["accent"])
            tb = sl.shapes.add_textbox(Emu(tx + int(18 * cv.sx)), Emu(y + int(10 * cv.sy)), Emu(tw - int(30 * cv.sx)), Emu(h - int(16 * cv.sy)))
            tf = _frame(tb)
            p = tf.paragraphs[0]
            _run(p, k["value"], size=b["size"], color=c["primary"], bold=True, font=self.font_h, cv=cv)
            if k["unit"]:
                _run(p, " " + k["unit"], size=max(12, b["size"] * 0.4), color=c["muted"], font=self.font_b, cv=cv)
            p2 = tf.add_paragraph()
            _run(p2, k["label"], size=b["label_size"], color=c["text"], font=self.font_b, cv=cv)
            if k.get("delta"):
                p3 = tf.add_paragraph()
                col = {"up": c["good"], "down": c["crit"]}.get(k["tone"], c["muted"])
                _run(p3, k["delta"], size=b["label_size"], color=col, bold=True, font=self.font_b, cv=cv)

    def _callout(self, sl, b, box, raw):
        cv, c = self.cv, self.c
        tone = c[TONES.get(b["tone"], "accent")]
        dark = b["tone"] == "decision"
        _rect(sl, *box, c["primary"] if dark else c["soft"])
        _rect(sl, box[0], box[1], Emu(int(8 * cv.sx)), box[3], tone if not dark else c["accent"])
        tb = sl.shapes.add_textbox(Emu(box[0] + int(28 * cv.sx)), Emu(box[1] + int(14 * cv.sy)), Emu(box[2] - int(48 * cv.sx)), Emu(box[3] - int(28 * cv.sy)))
        tf = _frame(tb, anchor=MSO_ANCHOR.MIDDLE)
        col = c["on_primary"] if dark else c["text"]
        if b["title"]:
            _run(tf.paragraphs[0], b["title"], size=b["size"] * 0.7, color=c["accent"] if dark else tone, bold=True, font=self.font_h, cv=cv)
            p = tf.add_paragraph()
            p.space_before = cv.pt(6)
        else:
            p = tf.paragraphs[0]
        _run(p, b["text"], size=b["size"], color=col, bold=dark, font=self.font_h if dark else self.font_b, cv=cv)

    def _table(self, sl, b, box, raw):
        cv, c = self.cv, self.c
        tstyle = getattr(self, "tbl", None) or {}
        look = tstyle.get("look", "striped")
        rows = ([b["header"]] if b["header"] else []) + b["rows"]
        cols = len(rows[0])
        gf = sl.shapes.add_table(len(rows), cols, *box)
        tbl = gf.table
        tblPr = gf._element.graphic.graphicData.tbl.tblPr
        tblPr.set("firstRow", "0")
        tblPr.set("bandRow", "0")
        sid = tblPr.find(f"{{{NS['a']}}}tableStyleId")
        if sid is not None:
            sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # "No Style, No Grid": every fill and line below is explicit
        def isnum(t: str) -> bool:
            t = t.replace(".", "").replace(",", "").replace(" ", "").replace("%", "").replace("−", "").replace("-", "").replace("+", "")
            return bool(t) and t.isdigit()
        numcol = [all(isnum(r[ci]) or not r[ci] for r in b["rows"]) and any(isnum(r[ci]) for r in b["rows"]) for ci in range(cols)]
        wsum = sum(b["widths"]) or 1
        for ci in range(cols):
            tbl.columns[ci].width = Emu(int(box[2] * b["widths"][ci] / wsum))
        for ri, row in enumerate(rows):
            is_head = bool(b["header"]) and ri == 0
            data_i = ri - (1 if b["header"] else 0)
            hl = b.get("highlight_row") is not None and data_i == b["highlight_row"]
            lines = max(fit.lines(row[ci], b["size"], b["widths"][ci] - 16) for ci in range(cols))
            tbl.rows[ri].height = Emu(int((lines * b["size"] * fit.LINE_H + 14) * cv.sy))
            self._table_bottom = int(box[1]) + sum(int(r.height) for r in list(tbl.rows)[: ri + 1])
            for ci in range(cols):
                cell = tbl.cell(ri, ci)
                cell.margin_left = cell.margin_right = Emu(int(8 * cv.sx))
                cell.margin_top = cell.margin_bottom = Emu(int(5 * cv.sy))
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.fill.solid()
                head_fill = tstyle.get("header_color") or c["primary"]
                if is_head and look == "minimal":
                    fill, ink = c["bg"], head_fill
                elif is_head:
                    fill, ink = head_fill, on_color(head_fill) if tstyle.get("header_color") else c["on_primary"]
                else:
                    fill = c.get("highlight", "#E3F4FD") if hl else c["soft"] if (look == "striped" and data_i % 2 == 1) else c["bg"]
                    ink = c["text"]
                cell.fill.fore_color.rgb = _rgb(fill)
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                txt = row[ci]
                p.alignment = PP_ALIGN.RIGHT if numcol[ci] and ci > 0 else PP_ALIGN.LEFT
                _run(p, txt, size=b["size"], color=ink, bold=is_head or hl or ci == 0, font=self.font_b, cv=cv)
                if look == "grid":
                    self._cell_border(cell, c["line"], ("lnL", "lnR", "lnT", "lnB"))
                elif is_head and look == "minimal":
                    self._cell_border(cell, head_fill, ("lnB",), 28575)
                else:
                    self._cell_border(cell, c["line"])

    @staticmethod
    def _cell_border(cell, color: str, sides=("lnB",), width: int = 6350):
        tcPr = cell._tc.get_or_add_tcPr()
        for side in sides:
            ln = etree.SubElement(tcPr, f"{{{NS['a']}}}{side}")
            ln.set("w", str(width))
            sf = etree.SubElement(ln, f"{{{NS['a']}}}solidFill")
            etree.SubElement(sf, f"{{{NS['a']}}}srgbClr").set("val", color.lstrip("#").upper())
        # schema order: borders before fill
        fills = [el for el in tcPr if el.tag.endswith("solidFill")]
        for f in fills:
            tcPr.remove(f)
            tcPr.append(f)

    def _chart(self, sl, b, box, raw):
        cv, c, pal = self.cv, self.c, self.theme["palette"]
        ch = b["chart"]
        x, y, w, h = box
        if ch["title"]:
            tb = sl.shapes.add_textbox(x, y, w, Emu(int(34 * cv.sy)))
            _run(_frame(tb).paragraphs[0], ch["title"] + (f" ({ch['unit']})" if ch["unit"] and ch["unit"] not in ch["title"] else ""), size=17, color=c["text"], bold=True, font=self.font_b, cv=cv)
            y, h = Emu(y + int(36 * cv.sy)), Emu(h - int(36 * cv.sy))
        data = CategoryChartData()
        data.categories = ch["labels"]
        for s in ch["series"]:
            data.add_series(s["name"] or ch["unit"] or " ", s["values"])
        kind = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS,
                "donut": XL_CHART_TYPE.DOUGHNUT, "stacked": XL_CHART_TYPE.COLUMN_STACKED}[ch["type"]]
        gf = sl.shapes.add_chart(kind, x, y, w, h, data)
        chart = gf.chart
        chart.has_title = False
        chart.font.size = cv.pt(16)
        chart.font.color.rgb = _rgb(c["text"])
        if self.font_b:
            chart.font.name = self.font_b
        multi = len(ch["series"]) > 1 or ch["type"] == "donut"
        chart.has_legend = multi
        if multi:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart.legend.include_in_layout = False
            chart.legend.font.size = cv.pt(16)
        plot = chart.plots[0]
        plot.has_data_labels = True
        dl = plot.data_labels
        dl.font.size = cv.pt(16)
        dl.font.bold = True
        dl.show_value = True
        dl.number_format, dl.number_format_is_linked = "General", False
        if ch["type"] == "donut":
            dl.font.color.rgb = _rgb("#FFFFFF")
            pts = plot.series[0].points
            for i in range(len(ch["labels"])):
                pts[i].format.fill.solid()
                pts[i].format.fill.fore_color.rgb = _rgb(pal[i % len(pal)])
            return
        if ch["type"] != "stacked":
            dl.position = XL_LABEL_POSITION.OUTSIDE_END if ch["type"] in ("column", "bar") else XL_LABEL_POSITION.ABOVE
        for i, s in enumerate(plot.series):
            col = _rgb(pal[i % len(pal)])
            if ch["type"] == "line":
                s.format.line.color.rgb = col
                s.format.line.width = Pt(2.5)
                s.marker.format.fill.solid()
                s.marker.format.fill.fore_color.rgb = col
                s.smooth = False
            else:
                s.format.fill.solid()
                s.format.fill.fore_color.rgb = col if len(ch["series"]) > 1 or ch["highlight"] is None else _rgb(pal[2])
        if ch["highlight"] is not None and len(ch["series"]) == 1 and ch["type"] in ("column", "bar"):
            pt = plot.series[0].points[ch["highlight"]]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(pal[0])
        if ch["type"] in ("column", "bar", "stacked"):
            plot.gap_width = 60
        va, ca = chart.value_axis, chart.category_axis
        va.has_major_gridlines = False
        va.visible = False
        if min(v for sr in ch["series"] for v in sr["values"]) >= 0:
            va.minimum_scale = 0  # bars start at zero in the page and in PowerPoint (auto-scaling would cut the axis)
        ca.format.line.color.rgb = _rgb(c["line"])
        ca.tick_labels.font.size = cv.pt(16)
        if ch["type"] == "bar":
            ca.reverse_order = True

    def _image(self, sl, b, box, raw, data: bytes | None = None):
        # images are put in by `place_image` once the bytes are known (the spec only names the asset)
        pass

    def place_image(self, sl_index: int, slot: dict, data: bytes, caption: str, crop: dict | None = None):
        from . import pictures

        sl = self.prs.slides[sl_index]
        cv = self.cv
        x, y, w, h = cv.slot(slot)
        data, iw, ih = pictures.apply_crop(data, crop)
        room = h - int(32 * cv.sy) if caption else h
        pw, ph = pictures.fit(w, room, iw, ih)
        pw, ph = int(pw), int(ph)
        top = y + int((room - ph) / 2)  # centred in the slot, both ways
        sl.shapes.add_picture(io.BytesIO(data), Emu(x + int((w - pw) / 2)), Emu(top), Emu(pw), Emu(ph))
        if caption:
            tb = sl.shapes.add_textbox(x, Emu(top + ph + int(6 * cv.sy)), w, Emu(int(26 * cv.sy)))
            _run(_frame(tb).paragraphs[0], caption, size=11, color=self.c["muted"], font=self.font_b, cv=cv)

    def save(self) -> bytes:
        if self.cover_open:  # the specs had no title slide: the reference's cover would show someone else's title
            ids = self.prs.slides._sldIdLst
            sld = ids[0]
            self.prs.part.drop_rel(sld.rId)
            ids.remove(sld)
        if self.closing_el is not None:
            ids = self.prs.slides._sldIdLst
            ids.remove(self.closing_el)
            ids.append(self.closing_el)
        # every slide part gets its own name, in the order of the deck: the kept cover and closing slide still carry the names they had in the template,
        # and a new slide numbered by the count of slides could take the name of the closing slide (two parts of one name = a file PowerPoint repairs)
        self.prs.part.rename_slide_parts([x.rId for x in self.prs.slides._sldIdLst])
        package_check.unique_shape_ids(self.prs)
        package_check.sync_sections(self.prs)  # the sections of the slide panel name every slide once (PowerPoint "repairs" a deck where they do not)
        out = io.BytesIO()
        self.prs.save(out)
        return out.getvalue()


def build_pptx(specs: list[dict], *, template: bytes | None = None, lang: str = "de", images: dict[str, bytes] | None = None, style: dict | None = None) -> bytes:
    """specs: normalised slide specs (the first may be of kind 'title'). images: asset id -> bytes for image blocks."""
    d = Deck(template, lang, style)
    L = layouts()
    for i, spec in enumerate(specs):
        d.slide(spec)
        for b in spec["blocks"]:
            if b["type"] == "image" and images and b["asset_id"] in images:
                d.place_image(len(d.prs.slides) - 1, L["layouts"][spec["layout"]]["slots"][b["slot"]], images[b["asset_id"]], b.get("caption", ""), b.get("crop"))
    d.unify_titles()
    return d.save()
