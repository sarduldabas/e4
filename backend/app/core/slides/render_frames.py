"""Builds the report INSIDE the template: every slide of the template stays, in its order, and is filled where it stands.

What the template says is never touched: headings, sub-headings (labels), column headers of tables, fixed sentences, agenda, appendix and thank-you slides, pictures,
colours, fonts, bullets. Only the places that the author is meant to fill (frames.py finds them) receive text, table rows or chart data. When the content of a
section is longer than its slide, the slide is copied (same look, same heading) and the rest continues on the copy. When the section has more to show than the slide has places for
(a picture, key figures next to a text-only slide), an additional slide in the look of the template follows it.

The frames of the template come from `frames.analyse`; the content from the slide specs of the deck (one list per frame).
"""
from __future__ import annotations

import copy
import collections
import io
import re

from lxml import etree
from pptx.chart.data import CategoryChartData
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.packuri import PackURI
from pptx.parts.chart import ChartPart
from pptx.util import Emu

from . import fit, frames, reference
from . import package_check
from .textfit import FLOOR_PT, MIN_SHARE, shorten
from .render_pptx import Deck, NS, _rgb
from .spec import fills_valid, layouts, normalise

A = NS["a"]
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
FILLED = ("content", "summary", "decision", "sources")
MIN_PT = FLOOR_PT
TOPIC_LABEL = re.compile(r"\b(topic|thema|betreff|subject|titel|title)\b", re.I)
RECOMMEND_LABEL = re.compile(r"\b(recommendation|empfehlung|beschluss|resolution|decision|entscheidung)\b", re.I)
MIN_SCALE = MIN_SHARE  # a text is made smaller than the template's size only down to this share (never below MIN_PT); beyond it the section continues on a copy of the slide


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


def _q(tag: str) -> str:
    return f"{{{A}}}{tag}"


# ------------------------------------------------------------------------------------------------------------------ copying slides
def _clone_chart_part(src_part):
    package = src_part.package
    partname = package.next_partname(ChartPart.partname_template)
    new = ChartPart.load(partname, src_part.content_type, package, src_part.blob)
    for ext in new._element.findall("{http://schemas.openxmlformats.org/drawingml/2006/chart}externalData"):
        new._element.remove(ext)
    try:
        xl = src_part.chart_workbook.xlsx_part
        if xl is not None:
            new.chart_workbook.update_from_xlsx_blob(xl.blob)
    except Exception:  # noqa: BLE001  a chart without its workbook still draws from its cached values
        pass
    return new


def clone_slide(prs, src, after=None):
    """A copy of a slide with its own shapes, pictures and charts, placed right after `after` (default: after `src`)."""
    new = prs.slides.add_slide(src.slide_layout)
    tree = new.shapes._spTree
    for el in list(tree):
        if el.tag.split("}")[1] in ("sp", "pic", "graphicFrame", "grpSp", "cxnSp"):
            tree.remove(el)
    for el in src.shapes._spTree:
        if el.tag.split("}")[1] in ("sp", "pic", "graphicFrame", "grpSp", "cxnSp"):
            tree.append(copy.deepcopy(el))
    relmap: dict[str, str] = {}
    for rid, rel in list(src.part.rels.items()):
        if rel.reltype in (RT.SLIDE_LAYOUT, RT.NOTES_SLIDE) or rel.reltype.endswith("/comments") or rel.reltype.endswith("/slideUpdateInfo"):  # one part per slide: notes, comments of the original are not shared with a copy
            continue
        try:
            if rel.is_external:
                relmap[rid] = new.part.relate_to(rel.target_ref, rel.reltype, is_external=True)
            elif rel.reltype == RT.CHART:
                relmap[rid] = new.part.relate_to(_clone_chart_part(rel.target_part), rel.reltype)
            else:
                relmap[rid] = new.part.relate_to(rel.target_part, rel.reltype)
        except Exception:  # noqa: BLE001
            continue
    for node in tree.iter():
        for k, v in list(node.attrib.items()):
            if k.startswith(f"{{{R}}}") and v in relmap:
                node.set(k, relmap[v])
    bg = src._element.cSld.find(f"{{{P}}}bg")
    if bg is not None:
        old = new._element.cSld.find(f"{{{P}}}bg")
        if old is not None:
            new._element.cSld.remove(old)
        new._element.cSld.insert(0, copy.deepcopy(bg))
    for att in ("showMasterSp",):
        if src._element.get(att) is not None:
            new._element.set(att, src._element.get(att))
    ids = prs.slides._sldIdLst
    el = ids[-1]
    ids.remove(el)
    anchor = after if after is not None else src
    pos = [s.slide_id for s in prs.slides].index(anchor.slide_id)
    ids.insert(pos + 1, el)
    return new


def _shape(sl, shape_id: int):
    for sh in sl.shapes:
        if int(sh.shape_id) == int(shape_id):
            return sh
    return None


def _remove(sl, sh) -> None:
    if sh is not None:
        sh._element.getparent().remove(sh._element)


# ------------------------------------------------------------------------------------------------------------------ text
def _first_rpr(p_el):
    r = p_el.find(_q("r"))
    if r is not None and r.find(_q("rPr")) is not None:
        return r.find(_q("rPr"))
    end = p_el.find(_q("endParaRPr"))
    return end


def _grey(rpr) -> bool:
    for c in rpr.findall(f"{_q('solidFill')}/{_q('srgbClr')}"):
        v = c.get("val", "")
        if len(v) == 6:
            r, g, b = int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
            if max(r, g, b) - min(r, g, b) < 18 and 0x70 <= r <= 0xC8:
                return True
    return False


def _split_breaks(body) -> None:
    """A line break inside a paragraph (Shift+Enter) becomes a paragraph of its own, so that "Label<br>[prompt]" can be handled line by line. Same look, same formatting."""
    for p in body.findall(_q("p")):
        if p.find(_q("br")) is None:
            continue
        pPr, end = p.find(_q("pPr")), p.find(_q("endParaRPr"))
        groups: list[list] = [[]]
        for ch in list(p):
            if ch.tag == _q("br"):
                groups.append([])
            elif ch.tag not in (_q("pPr"), _q("endParaRPr")):
                groups[-1].append(ch)
        at = list(body).index(p)
        body.remove(p)
        for k, g in enumerate(groups):
            q = etree.Element(_q("p"))
            if pPr is not None:
                q.append(copy.deepcopy(pPr))
            for ch in g:
                q.append(ch)
            if end is not None:
                q.append(copy.deepcopy(end))
            body.insert(at + k, q)


def keep_lines(sh) -> int:
    """How many leading paragraphs of a text box stay as they are: the label line that stands above the prompt ("Situation" / "[Describe the situation]"). The prompt (and anything after) is what
    the author's text replaces. 0 when the box is only a prompt, or has no fixed line before it."""
    from . import frames as _fr

    try:
        body = sh.text_frame._txBody
        _split_breaks(body)
        texts = [" ".join("".join(t.text or "" for t in p.iter(_q("t"))).split()) for p in body.findall(_q("p"))]
    except Exception:  # noqa: BLE001
        return 0
    for i, t in enumerate(texts):
        if _fr.is_prompt(t):
            return i if i > 0 and all(texts[:i]) else 0
    return 0


def _style_of(sh, prompt: bool, at: int = 0):
    """(pPr, rPr, has bullets) of the paragraph `at` (the prompt, after the kept label lines) of a template text: what the author's text will look like."""
    body = sh.text_frame._txBody
    paras = body.findall(_q("p"))
    p0 = paras[at] if len(paras) > at else (paras[0] if paras else None)
    pPr = copy.deepcopy(p0.find(_q("pPr"))) if p0 is not None and p0.find(_q("pPr")) is not None else None
    src = _first_rpr(p0) if p0 is not None else None
    rPr = None
    if src is not None:
        rPr = etree.Element(_q("rPr"))
        for k, v in src.attrib.items():
            rPr.set(k, v)
        for ch in src:
            rPr.append(copy.deepcopy(ch))
        if prompt:
            rPr.attrib.pop("i", None)
            if _grey(rPr):
                for sf in rPr.findall(_q("solidFill")):
                    rPr.remove(sf)
        rPr.attrib.pop("dirty", None)
        rPr.attrib.pop("err", None)
    bullets = pPr is not None and any(pPr.find(_q(t)) is not None for t in ("buChar", "buAutoNum", "buBlip"))
    no_bullet = pPr is not None and pPr.find(_q("buNone")) is not None
    return pPr, rPr, bullets, no_bullet


def _pt_of(sh, rpr) -> float:
    if rpr is not None and rpr.get("sz"):
        return int(rpr.get("sz")) / 100
    try:
        if sh.is_placeholder:
            lay = sh.part.slide.slide_layout
            for lp in lay.placeholders:
                if lp.placeholder_format.idx == sh.placeholder_format.idx:
                    v = lp._element.xpath(".//a:lstStyle/a:lvl1pPr/a:defRPr/@sz")
                    if v:
                        return int(v[0]) / 100
            v = lay.slide_master._element.xpath(".//p:txStyles/p:bodyStyle/a:lvl1pPr/a:defRPr/@sz")
            if v:
                return int(v[0]) / 100
    except Exception:  # noqa: BLE001
        pass
    return 18.0


def _no_bullet(pPr) -> None:
    """The paragraph is a statement or a one-line field, not a list: no bullet and no hanging indent, whatever the master says."""
    pPr.set("marL", "0")
    pPr.set("indent", "0")
    for tag in ("buNone", "buChar", "buAutoNum", "buBlip"):
        for el in pPr.findall(_q(tag)):
            pPr.remove(el)
    bu = etree.Element(_q("buNone"))
    at = len(pPr)
    for i, ch in enumerate(pPr):
        if ch.tag in (_q("tabLst"), _q("defRPr"), _q("extLst")):
            at = i
            break
    pPr.insert(at, bu)


class Page:
    """What one slide of a frame receives."""

    def __init__(self):
        self.text: dict[str, list[dict]] = {}     # region id -> items
        self.lead: dict[str, str] = {}
        self.table: dict[str, tuple[list[str], list[list[str]]]] = {}
        self.chart: dict[str, dict] = {}
        self.image: dict[str, dict] = {}
        self.free: dict | None = None             # a spec drawn into the free area (frames without places, or leftovers on an additional slide)
        self.extra = False                        # an additional slide: the places of the frame are taken off
        self.spec: dict = {}
        self.moved: dict[str, dict] = {}          # image places whose picture could not be read there: it is on a slide of its own (region id -> its block)
        self.spill: list[str] = []                # points that did not fit the slide of a summary or decision frame: they go to the speaker notes, not onto copies of the slide


def tick_box(sl, box) -> None:
    """An X in a tick box of the template (the box keeps its look; it only gets the mark)."""
    from pptx.enum.text import PP_ALIGN
    from pptx.dml.color import RGBColor

    size = max(10, min(18, int(box.height / 12700 * 0.62)))
    target = box
    if not (getattr(box, "has_text_frame", False) and box.has_text_frame):
        target = sl.shapes.add_textbox(box.left, box.top, box.width, box.height)
    tf = target.text_frame
    body = tf._txBody
    for p in body.findall(_q("p")):
        body.remove(p)
    p = etree.SubElement(body, _q("p"))
    pPr = etree.SubElement(p, _q("pPr"))
    pPr.set("algn", "ctr")
    pPr.set("marL", "0")
    pPr.set("indent", "0")
    etree.SubElement(pPr, _q("buNone"))
    r = etree.SubElement(p, _q("r"))
    rPr = etree.SubElement(r, _q("rPr"))
    rPr.set("lang", "en-GB")
    rPr.set("sz", str(size * 100))
    rPr.set("b", "1")
    fill = etree.SubElement(rPr, _q("solidFill"))
    etree.SubElement(fill, _q("srgbClr")).set("val", "000000")
    etree.SubElement(r, _q("t")).text = "X"
    bp = body.find(_q("bodyPr"))
    if bp is None:
        bp = etree.SubElement(body, _q("bodyPr"))
        body.insert(0, bp)
    for k in ("lIns", "rIns", "tIns", "bIns"):
        bp.set(k, "0")
    bp.set("anchor", "ctr")
    bp.set("wrap", "none")
    for ch in list(bp):
        bp.remove(ch)


class FrameDeck(Deck):
    def __init__(self, template: bytes, lang: str, style: dict | None = None, plan: dict | None = None, choice: str | None = None, topic: str = "", decision: str = ""):
        super().__init__(template, lang, style, keep_all=True)
        self.plan = plan or frames.analyse(template, "template")
        self.topic, self.decision = (topic or "").strip(), (decision or "").strip()  # what the places "Topic:" / "Recommendation" show on a slide that has no content of its own for them
        self.choice = choice if choice in ("information", "decision") else None  # which tick box of the template is ticked ("Information" / "Entscheidung")
        self._names: dict[int, str] = {}  # slide id -> where the slide comes from ("frr:f3:p1": page 1 of the template's slide 3, "frr:x1": an additional slide); read back by the checks
        self.furniture_floor = 0.85  # additional slides get the footer and the logos of the template, not the headings, labels and boxes of its content slides
        self._extras_layout()
        self.tbl = self.theme.get("table") or {}
        self.mode = self.plan.get("mode", "template")  # "previous": the template is a finished report, its headings are replaced by the new messages
        self.L = layouts()
        self._images: dict[str, bytes] = {}

    def _extras_layout(self) -> None:
        """Additional slides (the sources, a section the author added) are built on the plainest layout of the template: a title and a body to write in, nothing else drawn.
        The layouts of the template's own content slides are not used for this: they draw that slide's furniture (the heading "Executive Summary", the labels, the tick boxes), and an
        additional slide on them shows all of it again, under its own heading. Never a picture layout or a title layout (the cover's)."""
        W, H = int(self.prs.slide_width), int(self.prs.slide_height)
        slides = list(self.prs.slides)
        cover = {sl.slide_layout.name for i, sl in enumerate(slides) if i < len(self.plan["frames"]) and self.plan["frames"][i]["role"] in ("cover", "closing")}
        best, best_score = None, None
        for l in self.prs.slide_layouts:
            if reference._layout_is_title(l) or reference.layout_covers(l, W, H) or l.name in cover or not (l.name or "").strip():
                continue
            phs = {frames._ph(p) for p in l.placeholders}
            has_title = bool({PP_PLACEHOLDER.TITLE} & phs)
            has_body = bool({PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT} & phs)
            drawn_words = sum(len(frames._text(sh).split()) for sh in l.shapes if not sh.is_placeholder and getattr(sh, "has_text_frame", False) and sh.has_text_frame)  # labels and fixed texts the layout draws
            drawn_shapes = sum(1 for sh in l.shapes if not sh.is_placeholder and getattr(sh, "has_text_frame", False) and sh.has_text_frame and frames._text(sh))
            score = 3 * has_title + 3 * has_body - drawn_words / 4 - 2 * drawn_shapes - 0.5 * sum(1 for p in l.placeholders if frames._ph(p) not in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT, PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER))
            if best_score is None or score > best_score:
                best, best_score = l, score
        if best is not None and best_score >= 3:  # at least a title or a body, and little drawn
            self.ref.layout = best.name
            self.ref.protos = {}  # (the prototypes carry the layouts of the content slides: an additional slide uses the plain one)
            return
        for role in ("content", "summary", "decision", "sources"):  # nothing plain in this template: the layout of a content slide of the template
            for i, f in enumerate(self.plan["frames"]):
                if f["role"] == role and i < len(slides) and not reference.layout_covers(slides[i].slide_layout, W, H):
                    self.ref.layout = slides[i].slide_layout.name
                    return

    def _tick(self, sl, box) -> None:
        """An X in a tick box of the template (the box keeps its look; it only gets the mark)."""
        tick_box(sl, box)

    def _plain_layout(self):
        """The layout for a slide the template does not have (an additional section, the sources): the layout that the template's own content slides use most, and never a picture page (the
        cover's photograph) or a title-slide layout. None when the template tells nothing."""
        if getattr(self, "_plain", False) is not False:
            return self._plain
        W, H = int(self.prs.slide_width), int(self.prs.slide_height)
        by_name = {l.name: l for l in self.prs.slide_layouts}
        count: collections.Counter = collections.Counter(f.get("layout") for f in self.plan["frames"] if f["role"] in ("content", "summary", "decision", "sources") and f.get("layout") in by_name)
        for name, _n in count.most_common():
            lay = by_name[name]
            if any(str(p.placeholder_format.type).startswith("TITLE") for p in lay.placeholders) and not reference.layout_covers(lay, W, H) and not reference._layout_is_title(lay):
                self._plain = by_name[name]
                return self._plain
        self._plain = None
        return None

    def _layout(self, kind: str):
        base = super()._layout(kind)
        if kind == "content" and self.template and (reference.layout_covers(base, int(self.prs.slide_width), int(self.prs.slide_height)) or reference._layout_is_title(base)):
            lay = self._plain_layout()  # the reference's content layout turned out to be a picture page (the cover's photograph): a plain one of the template's own is used instead
            if lay is not None:
                return lay
        return base

    CHOICE_WORDS = {"information": {"information", "info", "zur information", "for information", "zur kenntnisnahme"},
                    "decision": {"entscheidung", "decision", "zur entscheidung", "for decision", "beschluss", "zur beschlussfassung"}}
    CHOICE_LABEL = {"information": ("Information", "Information"), "decision": ("Entscheidung", "Decision")}

    def _relabel(self, sl, c: dict) -> None:
        """The two tick boxes of a template can name themselves in different languages ("Information" / "Entscheidung" next to "Decision"): their words follow the language of the report. Only a label
        that says nothing but the choice is touched, and only its words (the box, the font, the colour stay)."""
        lab = _shape(sl, c["label_shape"]) if c.get("label_shape") is not None else None
        if lab is None or not getattr(lab, "has_text_frame", False):
            return
        runs = [r for p in lab.text_frame.paragraphs for r in p.runs if r.text.strip()]
        word = "".join(r.text for r in runs).strip().strip("".join(frames.TICK_GLYPHS) + ":–- ").lower()
        if len(runs) < 1 or word not in self.CHOICE_WORDS[c["kind"]]:
            return
        new = _t(self.lang, *self.CHOICE_LABEL[c["kind"]])
        done = False
        for r in runs:
            core = r.text.strip("".join(frames.TICK_GLYPHS) + ":–- ")
            if not core:
                continue
            if not done:
                r.text = r.text.replace(core, new, 1) if core in r.text else new
                done = True
            else:
                r.text = r.text.replace(core, "", 1)

    def _write_choices(self, sl, f: dict) -> None:
        """The tick box of the template that applies to this report ("Information" or "Entscheidung") gets its X."""
        for c in f.get("choices", []):
            self._relabel(sl, c)
        if not self.choice:
            return
        for c in f.get("choices", []):
            if c["kind"] != self.choice:
                continue
            if c.get("box_shape") is not None:
                box = _shape(sl, c["box_shape"])
                if box is not None:
                    self._tick(sl, box)
            else:  # the box is a glyph in the label's own text
                lab = _shape(sl, c["label_shape"])
                if lab is not None and getattr(lab, "has_text_frame", False):
                    for p in lab.text_frame.paragraphs:
                        for r in p.runs:
                            for g in frames.TICK_GLYPHS:
                                if g in r.text:
                                    r.text = r.text.replace(g, "\u2612", 1)

    # ------------------------------------------------------------ small helpers
    def _px(self, pt: float) -> float:
        return pt / (0.75 * self.cv.sy / 9525)

    def _marker(self) -> str:
        return _t(self.lang, "Offen – hierzu liegt noch kein belegter Inhalt vor.", "Open – no supported content for this yet.")

    def _kpi_lines(self, items: list[dict]) -> list[dict]:
        out = []
        for k in items:
            head = " ".join(x for x in (k.get("value", ""), k.get("unit", "")) if x)
            line = f"{head} – {k['label']}" if k.get("label") else head
            if k.get("delta"):
                line += f" ({k['delta']})"
            out.append({"text": line, "level": 0, "claim_ids": k.get("claim_ids", [])})
        return out

    # ------------------------------------------------------------ writing text in place
    def _fill_text(self, sh, items: list[dict], *, prompt: bool = True) -> None:
        """Writes the items into a text frame of the template with the template's own paragraph and font formatting."""
        from pptx.enum.text import MSO_AUTO_SIZE

        keep = keep_lines(sh)
        pPr0, rPr0, has_bu, no_bu = _style_of(sh, prompt, keep)
        if rPr0 is not None and rPr0.get("sz") and int(rPr0.get("sz")) < MIN_PT * 100:
            rPr0.set("sz", str(MIN_PT * 100))  # prompts are often set small: the author's text is readable
        w, h = (sh.width or 0) / self.cv.sx, (sh.height or 0) / self.cv.sy - self._kept_height(sh, keep)
        explicit = rPr0 is not None and rPr0.get("sz") is not None
        base_pt = max(MIN_PT, _pt_of(sh, rPr0))
        if not explicit:
            base_pt = min(base_pt, 20.0)  # a size only inherited from the master (often a title-sized 28 or 32) is not what the author's text should be set in
        oneline = ((sh.height or 0) / 12700 < base_pt * 2.3) and not keep  # a box of one line: a field, not a text
        base = self._px(base_pt)
        if oneline:  # a one-line field: the size at which one line fits its height, not more
            base = max(self._px(MIN_PT), min(base, (h - self._inset(sh)[1]) / fit.LINE_H))
        floor = max(self._px(MIN_PT), base * MIN_SCALE)  # the smallest size the author's text is set in: never below 12 pt, never below 85 % of the template's size
        sizes, v = [], base
        while v >= floor - 0.01:
            sizes.append(max(8, round(v)))
            v *= 0.96
        sizes = tuple(dict.fromkeys(sizes + [max(8, round(floor))]))
        items = self._shortened(sh, items, w, h, sizes)  # a text that does not fit at the smallest size is shortened, not shrunk further
        single = len(items) == 1 and not items[0].get("level")
        body = sh.text_frame._txBody
        for p in body.findall(_q("p"))[keep:]:  # the label lines above the prompt stay; the prompt and what follows is replaced
            body.remove(p)
        listy = len(items) > 1 or any(i.get("level") for i in items)
        add_bu = listy and not has_bu and not no_bu and not sh.is_placeholder
        for it in items:
            p = etree.SubElement(body, _q("p"))
            pPr = copy.deepcopy(pPr0) if pPr0 is not None else etree.Element(_q("pPr"))
            if len(pPr) or pPr.attrib or add_bu or it.get("level"):
                p.append(pPr)
            lvl = min(int(it.get("level") or 0), 1)
            if lvl and sh.is_placeholder:
                pPr.set("lvl", str(lvl))
            if (single and (not has_bu or oneline)) or (oneline and len(items) == 1):
                _no_bullet(pPr)
                p.append(pPr) if pPr.getparent() is None else None
            if add_bu and not it.get("heading"):
                pPr.set("marL", str(285750 * (1 + lvl)))
                pPr.set("indent", "-285750")
                for tag in ("buNone", "buChar", "buAutoNum"):
                    for x in pPr.findall(_q(tag)):
                        pPr.remove(x)
                bu = etree.SubElement(pPr, _q("buChar"))
                bu.set("char", "–" if lvl else "•")
            if it.get("heading") or it.get("emphasis") or it.get("bold"):
                pass
            if listy and pPr.find(_q("spcAft")) is None and not it.get("heading"):
                sp = etree.Element(_q("spcAft"))
                etree.SubElement(sp, _q("spcPts")).set("val", "500")
                # schema order: lnSpc, spcBef, spcAft, bu*
                at = 0
                for i, ch in enumerate(pPr):
                    if ch.tag in (_q("lnSpc"), _q("spcBef")):
                        at = i + 1
                pPr.insert(at, sp)
            r = etree.SubElement(p, _q("r"))
            rPr = copy.deepcopy(rPr0) if rPr0 is not None else etree.Element(_q("rPr"))
            if it.get("heading") or it.get("emphasis") or it.get("bold"):
                rPr.set("b", "1")
            rPr.set("lang", "de-DE" if self.lang == "de" else "en-GB")
            r.append(rPr)
            etree.SubElement(r, _q("t")).text = it["text"]
        if len(body.findall(_q("p"))) <= keep:
            etree.SubElement(body, _q("p"))
        # fit: the template's size where it fits; else a little smaller (never below the floor, see textfit.py): the frame is scaled down by PowerPoint's 'shrink text on overflow' value
        size, _ = self._fit_in(sh, [i["text"] for i in items], w, h, sizes, len(items) > 1)
        pt = max(float(MIN_PT), round(size * 0.75 * self.cv.sy / 9525 * 2) / 2)  # the size is written into every run: the same in PowerPoint, in other viewers and after a re-open
        for p_el in body.findall(_q("p"))[keep:]:
            for rp in p_el.iter(_q("rPr")):
                rp.set("sz", str(int(pt * 100)))
        bp = sh.text_frame._txBody.find(_q("bodyPr"))
        if bp is not None:
            bp.set("wrap", "square")
            for ch in list(bp):
                if ch.tag in (_q("normAutofit"), _q("spAutoFit")):
                    bp.remove(ch)
            if bp.find(_q("noAutofit")) is None:
                etree.SubElement(bp, _q("noAutofit"))

    def _kept_height(self, sh, keep: int) -> float:
        """Canvas px taken by the label lines that stay above the author's text."""
        if not keep:
            return 0.0
        total = 0.0
        for p in sh.text_frame._txBody.findall(_q("p"))[:keep]:
            rp = _first_rpr(p)
            pt = int(rp.get("sz")) / 100 if rp is not None and rp.get("sz") else 18.0
            total += self._px(pt) * fit.LINE_H
        return total

    def _inset(self, sh) -> tuple[float, float]:
        """The room a text frame keeps free inside its box (left + right, top + bottom), in canvas px: its own insets, else PowerPoint's defaults."""
        bp = sh.text_frame._txBody.find(_q("bodyPr"))
        g = lambda k, d: int(bp.get(k)) if bp is not None and bp.get(k) is not None else d  # noqa: E731
        return (g("lIns", 91440) + g("rIns", 91440)) / self.cv.sx, (g("tIns", 45720) + g("bIns", 45720)) / self.cv.sy

    def _fit_in(self, sh, texts: list[str], w: float, h: float, sizes: tuple, listy: bool) -> tuple[int, bool]:
        """The largest of `sizes` at which the texts fit the box of the shape (estimate, see fit.py), measured with the shape's own insets."""
        ix, iy = self._inset(sh)
        for fs in sizes:
            inner = w - ix - (fs * 1.4 if listy else 0)
            total = sum(fit.lines(t, fs, inner) * fs * fit.LINE_H for t in texts) + (len(texts) - 1) * fs * 0.5 * (1 if listy else 0) + iy
            if total <= h:
                return fs, True
        return sizes[-1], False

    def _shortened(self, sh, items: list[dict], w: float, h: float, sizes: tuple) -> list[dict]:
        """The items as they fit the box at the smallest allowed size: the longest text is shortened at a clause boundary until they do (the points the box cannot hold are the section's next slide)."""
        items = [dict(i) for i in items]
        for _ in range(40):
            _, ok = self._fit_in(sh, [i["text"] for i in items], w, h, (sizes[-1],), len(items) > 1)
            if ok or not items:
                break
            k = max(range(len(items)), key=lambda j: len(items[j]["text"]))
            if len(items[k]["text"]) <= 24:
                break
            items[k]["text"] = shorten(items[k]["text"], int(len(items[k]["text"]) * 0.88))
        return items

    def _capacity(self, sh, items: list[dict], prompt: bool = True) -> int:
        """How many of the items fit into the text frame at no less than MIN_SCALE of the template's size (at least one)."""
        keep = keep_lines(sh)
        _, rPr0, _, _ = _style_of(sh, prompt, keep)
        pt = max(MIN_PT, _pt_of(sh, rPr0))
        if rPr0 is None or rPr0.get("sz") is None:
            pt = min(pt, 20.0)
        base = self._px(pt)
        w, h = (sh.width or 0) / self.cv.sx, (sh.height or 0) / self.cv.sy - self._kept_height(sh, keep)
        lo = max(8, round(base * MIN_SCALE), round(self._px(MIN_PT)))
        n = 0
        for k in range(1, len(items) + 1):
            _, ok = self._fit_in(sh, [i["text"] for i in items[:k]], w, h, (lo,), k > 1)
            if not ok:
                break
            n = k
        return max(1, n)

    # ------------------------------------------------------------ tables in place
    @staticmethod
    def _set_cell(tc, text: str, bold: bool | None = None) -> None:
        body = tc.find(_q("txBody"))
        if body is None:
            return
        paras = body.findall(_q("p"))
        p0 = paras[0] if paras else etree.SubElement(body, _q("p"))
        for p in paras[1:]:
            body.remove(p)
        r0 = p0.find(_q("r"))
        rpr = None
        if r0 is not None and r0.find(_q("rPr")) is not None:
            rpr = copy.deepcopy(r0.find(_q("rPr")))
        elif p0.find(_q("endParaRPr")) is not None:
            e = p0.find(_q("endParaRPr"))
            rpr = etree.Element(_q("rPr"))
            for k, v in e.attrib.items():
                rpr.set(k, v)
            for ch in e:
                rpr.append(copy.deepcopy(ch))
        for x in list(p0):
            if x.tag in (_q("r"), _q("br"), _q("fld"), _q("endParaRPr")):
                p0.remove(x)
        r = etree.SubElement(p0, _q("r"))
        if rpr is not None:
            if bold is not None:
                rpr.set("b", "1" if bold else "0")
            r.append(rpr)
        etree.SubElement(r, _q("t")).text = text

    def _table_capacity(self, gf, rows: list[list[str]], bottom: int) -> int:
        tbl = gf.table
        head_h = int(tbl.rows[0].height) if len(tbl.rows) else 0
        sample = tbl.rows[1] if len(tbl.rows) > 1 else None
        row_h = int(sample.height) if sample is not None else int(head_h)
        widths = [int(c.width) / self.cv.sx for c in tbl.columns]
        fs = 14
        n, used = 0, int(gf.top) + head_h
        for row in rows:
            lines = max(fit.lines(str(row[i]) if i < len(row) else "", fs, max(40, widths[i] - 16)) for i in range(len(widths)))
            h = max(row_h, int((lines * fs * fit.LINE_H + 14) * self.cv.sy))
            if used + h > bottom and n >= 1:
                break
            used += h
            n += 1
        return max(1, n)

    def _fill_table(self, gf, header: list[str], rows: list[list[str]]) -> None:
        tbl = gf.table
        tr = tbl._tbl.tr_lst
        ncol = len(tbl.columns)
        if len(tr) == 0:
            return
        if not rows:  # nothing for this table: one row with the marker, so that the author sees it is open
            rows = [[self._marker()] + [""] * (ncol - 1)]
        head_tr = tr[0]
        body_trs = tr[1:]
        if body_trs:
            sample = copy.deepcopy(body_trs[0])
        else:
            sample = copy.deepcopy(head_tr)
            for tc in sample.findall(_q("tc")):
                pr = tc.find(_q("tcPr"))
                if pr is not None:
                    for f in pr.findall(_q("solidFill")):
                        pr.remove(f)
        for t in body_trs:
            tbl._tbl.remove(t)
        for row in rows:
            cells = [str(c) for c in row[:ncol]]
            if len(row) > ncol:
                cells[-1] = " · ".join(str(c) for c in row[ncol - 1:])
            cells += [""] * (ncol - len(cells))
            new = copy.deepcopy(sample)
            for tc, txt in zip(new.findall(_q("tc")), cells):
                self._set_cell(tc, txt, bold=None if body_trs else False)
            tbl._tbl.append(new)
        # the rows grow with their text: the frame's own row height is the minimum
        widths = [int(c.width) / self.cv.sx for c in tbl.columns]
        for r_el, row in zip(tbl._tbl.tr_lst[1:], rows):
            lines = max(fit.lines(str(row[i]) if i < len(row) else "", 14, max(40, widths[i] - 16)) for i in range(ncol))
            need = int((lines * 14 * fit.LINE_H + 14) * self.cv.sy)
            if need > int(r_el.get("h", "0")):
                r_el.set("h", str(need))
        gf.height = Emu(sum(int(r.get("h", "0")) for r in tbl._tbl.tr_lst))

    # ------------------------------------------------------------ charts and pictures in place
    def _fill_chart(self, gf, ch: dict) -> None:
        data = CategoryChartData()
        data.categories = [str(x) for x in ch["labels"]]
        for s in ch["series"]:
            data.add_series(s.get("name") or ch.get("unit") or " ", s["values"])
        gf.chart.replace_data(data)

    def _too_small(self, region: dict, blk: dict) -> bool:
        """Can the picture be read in this place? A figure (chart, plan, timeline, flowchart, screenshot) must be shown wide enough for its writing: how wide depends on how fine it is
        (pictures.character), not on the size of the template's box. A photo only must not be a speck. If not, it gets a slide of its own - a senior reader sees a figure he can read or none."""
        from . import pictures

        data = self._images.get(blk.get("asset_id"))
        if not data:
            return False
        try:
            x, y, w, h = [int(v) for v in region["box"]]
            if not pictures.readable_in(data, blk.get("crop"), w, h, int(self.prs.slide_width)):
                return True
            _, iw, ih = pictures.apply_crop(data, blk.get("crop"))
            pw, ph = pictures.fit(w, h, iw, ih)
        except Exception:  # noqa: BLE001
            return False
        return (pw * ph) / max(1, w * h) < 0.33

    def _fill_image(self, sl, sh, region: dict, blk: dict) -> None:
        from . import pictures

        data = self._images.get(blk.get("asset_id"))
        if not data:
            return
        data, iw, ih = pictures.apply_crop(data, blk.get("crop"))
        x, y, w, h = [int(v) for v in region["box"]]
        pw, ph = pictures.fit(w, h, iw, ih)
        pw, ph = int(pw), int(ph)
        pic = sl.shapes.add_picture(io.BytesIO(data), Emu(x + int((w - pw) / 2)), Emu(y + int((h - ph) / 2)), Emu(pw), Emu(ph))
        if sh is not None and sh.is_placeholder and sh.shape_type == MSO_SHAPE_TYPE.PLACEHOLDER and not getattr(sh, "has_text_frame", False):
            _remove(sl, sh)
        elif sh is not None and sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
            _remove(sl, sh)
        elif sh is not None and sh.is_placeholder:
            _remove(sl, sh)
        if blk.get("caption"):
            tb = sl.shapes.add_textbox(Emu(x), Emu(y + h - int(24 * self.cv.sy)), Emu(w), Emu(int(24 * self.cv.sy)))
            from .render_pptx import _frame, _run
            _run(_frame(tb).paragraphs[0], blk["caption"], size=11, color=self.c["muted"], font=self.font_b, cv=self.cv)

    def _text_role(self, r: dict) -> str:
        """What a text place is for, from its label and prompt: topic (one line naming the subject), decision (the recommendation) or body."""
        t = f"{r.get('label', '')} {r.get('prompt', '')}".lower()
        h = int(r["box"][3]) / max(1, int(self.prs.slide_height))
        if re.search(r"recommend|empfehl|beschluss|resolution|decision|entscheid", t) and not re.search(r"\b(risk|risiko|cost|kosten)\b", t):
            return "decision"
        if re.search(r"\b(topic|thema|betreff|subject|title description|titelbeschreibung)\b", t) and h <= 0.12:
            return "topic"
        return "body"

    # ------------------------------------------------------------ planning: which content goes to which place
    def _plan_pages(self, f: dict, spec: dict, src) -> list[Page]:
        regs = f["regions"]
        text_r = [r for r in regs if r["kind"] == "text"]
        lead_r = [r for r in regs if r["kind"] == "lead"]
        table_r = [r for r in regs if r["kind"] == "table"]
        chart_r = [r for r in regs if r["kind"] == "chart"]
        image_r = [r for r in regs if r["kind"] == "image"]
        blocks = spec.get("blocks") or []
        if spec.get("kind") == "sources" and not table_r and text_r:  # the list of sources in a template that has text places for it
            blocks = [{"slot": "bullets", "type": "bullets", "items": [{"text": " – ".join(c for c in row if c), "level": 0, "claim_ids": []} for row in b["rows"]]}
                      if b["type"] == "table" else b for b in blocks]
        bullets = [b for b in blocks if b["type"] == "bullets"]
        kpis = [b for b in blocks if b["type"] == "kpis"]
        callouts = [b for b in blocks if b["type"] == "callout"]
        tables = [b for b in blocks if b["type"] == "table"]
        charts = [b for b in blocks if b["type"] == "chart"]
        images = [b for b in blocks if b["type"] == "image"]
        mark = self._marker()
        pg = Page()
        pg.spec = spec
        left: list[dict] = []
        if not regs:  # a heading and nothing to fill: the content goes below the fixed texts
            pg.free = spec
            return [pg]
        # text places: one packet of bullets per place, in the order of the slide; key figures and the conclusion join the first / last place
        packets = [list(map(dict, b["items"])) for b in bullets]
        pre = [i for b in kpis for i in self._kpi_lines(b["items"])]
        post = []
        for b in callouts:
            line = f"{b['title']}: {b['text']}" if b.get("title") else b["text"]
            post.append({"text": line, "level": 0, "emphasis": True, "claim_ids": b.get("claim_ids", [])})
        msg = spec.get("title", "") if spec.get("kind") != "title" else ""
        roles = {r["id"]: self._text_role(r) for r in text_r}
        fills = spec.get("fills") or {}
        by_place = fills_valid(spec) and any(r["id"] in fills for r in text_r)
        if by_place:
            # the writer wrote the text of each place (by its id): it goes exactly there; a place it left out shows the marker, the bullets of the spec are the same texts again
            packets = [list(map(dict, fills.get(r["id"], []))) for r in text_r]
            pre, post = [], []
        elif text_r and len(bullets) < len(text_r) and any(v in ("topic", "decision") for v in roles.values()):
            # fewer groups of points than places and some places are named by the template ("Topic:", "Recommendation for a Resolution:"): the message goes to the topic, the conclusion to the
            # recommendation, the points to the other places - not simply in the order of the slide
            body = [r for r in text_r if roles[r["id"]] == "body"]
            bp = [list(p) for p in packets]
            dec = [{"text": b["text"], "level": 0, "emphasis": True, "claim_ids": b.get("claim_ids", [])} for b in callouts]  # the place is already headed "Recommendation ...": the text alone
            has_dec = any(v == "decision" for v in roles.values())
            if has_dec and not dec and bp and bp[-1] and (sum(len(p) for p in bp) >= 2 or not body):
                dec = [bp[-1].pop()]
            if not body:
                dec = [i for p in bp for i in p] + dec
                bp = []
            while len(bp) > len(body) and body:
                bp[len(body) - 1] += bp.pop(len(body))
            while len(bp) < len(body):
                bp.append([])
            if pre and bp:
                bp[0] = pre + bp[0]
            it = iter(bp)
            packets = [([{"text": msg, "level": 0, "claim_ids": []}] if msg else []) if roles[r["id"]] == "topic" else dec if roles[r["id"]] == "decision" else next(it, []) for r in text_r]
            pre, post = [], []
        elif text_r:
            while len(packets) > len(text_r):  # more groups of points than places: the rest continues in the last place
                packets[len(text_r) - 1] += packets.pop(len(text_r))
            while len(packets) < len(text_r):
                packets.append([])
            if pre:
                packets[0] = pre + packets[0]
            if post:
                packets[-1] = packets[-1] + post
            if not lead_r and len(text_r) == 1 and not text_r[0]["label"] and msg and (packets[0] or True):
                packets[0] = [{"text": msg, "level": 0, "heading": True}] + packets[0]  # one open text place: the message of the slide is its first line
        else:
            left_text = pre + [i for p in packets for i in p] + post
            if left_text and not lead_r:
                left.append({"slot": "bullets", "type": "bullets", "items": left_text})
            elif left_text:
                left.append({"slot": "bullets", "type": "bullets", "items": left_text})
        # per text place: the points that fit; the rest goes on copies of the slide
        chunks: dict[str, list[list[dict]]] = {}
        for r, items in zip(text_r, packets):
            sh = _shape(src, r["shape"])
            items = items or [{"text": mark, "level": 0}]
            parts, cur = [], items
            while cur:
                n = self._capacity(sh, cur) if sh is not None else len(cur)
                parts.append(cur[:n])
                cur = cur[n:]
            chunks[r["id"]] = parts
        tchunks: dict[str, list[list[list[str]]]] = {}
        theads: dict[str, list[str]] = {}
        for r, b in zip(table_r, tables):
            gf = _shape(src, r["shape"])
            rows = [list(map(str, x)) for x in b["rows"]]
            theads[r["id"]] = b.get("header") or r.get("header") or []
            parts, cur = [], rows
            bottom = int(f["free"][1] + f["free"][3]) if f.get("free") else int(self.prs.slide_height * 0.92)
            while cur:
                n = self._table_capacity(gf, cur, bottom) if gf is not None else len(cur)
                parts.append(cur[:n])
                cur = cur[n:]
            tchunks[r["id"]] = parts or [[]]
        for b in tables[len(table_r):] + charts[len(chart_r):] + images[len(image_r):]:
            left.append(b)
        moved: dict[str, dict] = {}
        for r, b in zip(image_r, images):  # a picture that cannot be read in its place (a long timeline in a short box, a tall flowchart in half a box) goes to a slide of its own, as large as the slide allows
            if self._too_small(r, b) and b not in left:
                left.append(b)
                moved[r["id"]] = b
        spill: list[str] = []
        if f["role"] in ("summary", "decision"):  # one slide by nature: what does not fit is not repeated on copies of the slide (five slides with the same heading), it goes to the notes
            for r in text_r:
                parts = chunks[r["id"]]
                spill += [i["text"] for part in parts[1:] for i in part]
                chunks[r["id"]] = parts[:1]
        n_pages = max([1] + [len(v) for v in chunks.values()] + [len(v) for v in tchunks.values()])
        pages: list[Page] = []
        for k in range(n_pages):
            p = Page()
            p.spec = spec
            p.spill = spill if k == 0 else []
            for r in text_r:
                parts = chunks[r["id"]]
                if k < len(parts):
                    p.text[r["id"]] = parts[k]
            if k == 0 and lead_r and msg:
                p.lead[lead_r[0]["id"]] = msg
            elif k == 0 and lead_r:
                p.lead[lead_r[0]["id"]] = ""
            for r in table_r:
                parts = tchunks.get(r["id"])
                if parts and k < len(parts):
                    p.table[r["id"]] = (theads[r["id"]], parts[k])
                elif parts is None and k == 0:
                    p.table[r["id"]] = (r.get("header") or [], [])
            if k == 0:
                for r, b in zip(chart_r, charts):
                    p.chart[r["id"]] = b["chart"]
                for r, b in zip(image_r, images):
                    if r["id"] not in moved:
                        p.image[r["id"]] = b
                p.moved = moved
            pages.append(p)
        if left:
            ex = Page()
            ex.extra = True
            kinds = {"bullets", "kpis", "callout", "table", "chart", "image"}
            lay = self._layout_for(left)
            only = [b for b in left if b["type"] == "image"]
            fig_title = (only[0].get("caption") or "").strip() if len(left) == 1 and only else ""  # a slide that shows one figure is headed by what the figure is, not by the heading of the slide it came from
            ex.free = normalise({**spec, "layout": lay, "blocks": [self._slot(b, lay, i, left) for i, b in enumerate(left)], "title": shorten(fig_title, 90) if fig_title else spec.get("title", "")}, self.lang)[0]
            ex.spec = spec
            pages.append(ex)
        return pages

    def _layout_for(self, blocks: list[dict]) -> str:
        have = [b["type"] for b in blocks]
        best, score = "bullets", None
        for name, lay in self.L["layouts"].items():
            slots = list(lay["slots"])
            types = [("bullets" if s.startswith("bullets") else s) for s in slots]
            pool = list(types)
            ok = True
            for t in have:
                if t in pool:
                    pool.remove(t)
                else:
                    ok = False
                    break
            if ok and (score is None or len(pool) < score):
                best, score = name, len(pool)
        return best

    def _slot(self, b: dict, layout: str, i: int, blocks: list[dict]) -> dict:
        slots = list(self.L["layouts"][layout]["slots"])
        taken = [x["slot"] for x in blocks[:i]] if all("slot" in x and x["slot"] in slots for x in blocks[:i]) else []
        for s in slots:
            if ("bullets" if s.startswith("bullets") else s) == b["type"] and s not in taken:
                return {**b, "slot": s}
        return b

    # ------------------------------------------------------------ writing a page
    def _default_text(self, r: dict) -> str:
        """What a text place shows when the report has nothing of its own for it: the topic of the report under a "Topic:" label, the decision asked for under "Recommendation"; else the marker."""
        lab = (r.get("label") or "").strip()
        if self.topic and TOPIC_LABEL.search(lab):
            return shorten(self.topic, 110)
        if self.decision and RECOMMEND_LABEL.search(lab):
            return shorten(self.decision, 220)
        return self._marker()

    def _drop_notes(self, sl, f: dict) -> None:
        """The designer's notes of the template slide ("slide optional with picture") are not part of a report."""
        for sid in f.get("notes", []):
            _remove(sl, _shape(sl, sid))

    def _write_page(self, sl, f: dict, pg: Page, *, first: bool, spec: dict) -> None:
        regs = {r["id"]: r for r in f["regions"]}
        self._drop_notes(sl, f)
        self._write_choices(sl, f)
        if pg.extra or pg.free is not None and not pg.text and not pg.table and not pg.chart and not pg.image:
            if pg.extra:  # an additional slide: the places of the frame and their labels are taken off
                for r in f["regions"]:
                    _remove(sl, _shape(sl, r["shape"]))
                    if r.get("label_shape"):
                        _remove(sl, _shape(sl, r["label_shape"]))
            self._free(sl, f, pg.free)
            return
        used = set(pg.text) | set(pg.lead) | set(pg.table) | set(pg.chart) | set(pg.image)
        for rid, r in regs.items():
            sh = _shape(sl, r["shape"])
            if sh is None:
                continue
            if rid not in used:
                if first and rid in pg.moved:  # the picture is on a slide of its own (as large as it needs): the place says so, in the words of the picture
                    _remove(sl, sh)
                    cap = (pg.moved[rid].get("caption") or "").strip()
                    ref = _t(self.lang, "Abbildung auf der Folgefolie", "Figure on the following slide")
                    self._marker_box(sl, r, f"{ref}: {shorten(cap, 120)}" if cap else ref)
                elif first and r["kind"] in ("chart", "image"):  # the slide has the place, the report has nothing for it: marker (label stays)
                    _remove(sl, sh)
                    self._marker_box(sl, r)
                elif first and r["kind"] in ("text", "lead"):  # the place and its label are the template's: they stay, with the topic / decision / marker in them
                    self._fill_text(sh, [{"text": self._default_text(r), "level": 0}], prompt=True)
                else:  # nothing more to say on this copy of the slide: the place goes away with its label
                    _remove(sl, sh)
                    if r.get("label_shape"):
                        _remove(sl, _shape(sl, r["label_shape"]))
                continue
            if rid in pg.text:
                self._fill_text(sh, pg.text[rid], prompt=bool(r.get("prompt")) or r.get("placeholder", False))
            elif rid in pg.lead:
                self._fill_text(sh, [{"text": pg.lead[rid] or self._marker(), "level": 0}], prompt=True)
            elif rid in pg.table:
                header, rows = pg.table[rid]
                self._fill_table(sh, header, rows)
            elif rid in pg.chart:
                self._fill_chart(sh, pg.chart[rid])
            elif rid in pg.image:
                self._fill_image(sl, sh, r, pg.image[rid])
        for rid, r in regs.items():  # a place of the frame that no content was assigned: marker instead of the template's prompt
            if rid in used:
                continue

    def _free(self, sl, f: dict, spec: dict) -> None:
        """Content in the free area of a slide: the layout of the spec, fitted into the space below the fixed texts."""
        cv = self.cv
        area = f.get("free") or [int(cv.W * 0.045), int(cv.H * 0.2), int(cv.W * 0.91), int(cv.H * 0.7)]
        cv.reg = tuple(area)
        cv.fscale = cv.region_scale()
        self._table_bottom = None
        lay = self.L["layouts"][spec["layout"]]["slots"]
        for b in spec["blocks"]:
            if b["slot"] not in lay:
                continue
            box = cv.slot(lay[b["slot"]])
            if b["type"] == "bullets" and spec["layout"] == "table-text" and self._table_bottom:
                top = int(self._table_bottom + 24 * cv.sy)
                if top < int(box[1]):
                    box = (box[0], Emu(top), box[2], Emu(int(box[1]) + int(box[3]) - top))
            getattr(self, "_" + b["type"])(sl, b, box, lay[b["slot"]])
            if b["type"] == "image":
                self.place_image(list(self.prs.slides).index(sl), lay[b["slot"]], self._images.get(b["asset_id"], b"") or b"", b.get("caption", ""), b.get("crop")) if self._images.get(b["asset_id"]) else None
        cv.fscale = 1.0

    def _marker_box(self, sl, r: dict, text: str | None = None) -> None:
        """A chart or picture place with nothing to show: the template's sample figures or picture go, a visible marker takes their place (the label stays)."""
        from .render_pptx import _frame, _run

        x, y, w, h = [int(v) for v in r["box"]]
        tb = sl.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
        tf = _frame(tb, margin=91440)
        tf.vertical_anchor = 3  # middle
        _run(tf.paragraphs[0], text or self._marker(), size=18 if not text else 16, color=self.c["muted"], font=self.font_b, cv=self.cv)

    def _clear_drops(self, sl, f: dict) -> None:
        """A previous report as the template: its own figures and source lines in fixed texts must not stay in the new report."""
        for sid in f.get("drops", []):
            sh = _shape(sl, sid)
            if sh is not None and getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    for r in p.runs:
                        r.text = ""

    # ------------------------------------------------------------ gaps
    def _blank(self, sl, f: dict) -> None:
        """A frame without any content: its prompts are replaced by a marker, so that no instruction text of the template ends up in the report."""
        mark = self._marker()
        self._drop_notes(sl, f)
        self._write_choices(sl, f)
        texts = [r for r in f["regions"] if r["kind"] == "text"] or [r for r in f["regions"] if r["kind"] == "lead"]
        special = {r["id"] for r in f["regions"] if r["kind"] in ("text", "lead") and self._default_text(r) != mark}  # the "Topic:" and "Recommendation" places have their own default
        texts = [r for r in texts if r["id"] not in special] or texts
        main = max(texts, key=lambda r: r["box"][2] * r["box"][3])["id"] if texts else None  # the marker goes into the largest text place: the one the content would fill
        for r in f["regions"]:
            sh = _shape(sl, r["shape"])
            if sh is None:
                continue
            if r["kind"] in ("text", "lead"):
                self._fill_text(sh, [{"text": self._default_text(r) if r["id"] in special else mark if r["id"] == main else "", "level": 0}], prompt=True)
            elif r["kind"] in ("image", "chart"):
                _remove(sl, sh)
                self._marker_box(sl, r)

    # ------------------------------------------------------------ cover
    def _cover(self, sl, f: dict, spec: dict | None) -> None:
        if not spec:
            return
        t, sub = reference.cover_shapes(sl)
        title, subtitle = spec.get("title", ""), spec.get("subtitle", "")
        t_fixed = t is not None and frames._text(t) and not frames.is_prompt(frames._text(t))
        s_prompt = sub is not None and (not frames._text(sub) or frames.is_prompt(frames._text(sub)))
        if t is not None and not t_fixed:
            reference.set_text(t, title)
            if sub is not None and s_prompt and subtitle:
                reference.set_text(sub, subtitle)
        elif t is not None:  # the template names itself on its cover: that stays; the topic goes where the template asks for it
            if sub is not None and s_prompt:
                reference.set_text(sub, " · ".join(x for x in (title, subtitle) if x))
        if t is None or sub is None:
            # a cover drawn with plain text boxes: a box that still holds a prompt ("[Topic and date]") gets the topic (two prompt boxes: title, then subtitle)
            prompts = sorted([sh for sh in sl.shapes if not sh.is_placeholder and getattr(sh, "has_text_frame", False) and sh.has_text_frame
                              and frames._text(sh) and frames.is_prompt(frames._text(sh)) and not frames._note(sh)], key=lambda sh: (int(sh.top or 0), int(sh.left or 0)))
            used = {int(x.shape_id) for x in (t, sub) if x is not None and frames._text(x) and not frames.is_prompt(frames._text(x))}
            prompts = [sh for sh in prompts if int(sh.shape_id) not in used]
            if len(prompts) >= 2:
                reference.set_text(prompts[0], title)
                reference.set_text(prompts[1], subtitle or title)
            elif prompts:
                reference.set_text(prompts[0], " · ".join(x for x in (title, subtitle) if x))
        self._notes(sl, spec)

    # ------------------------------------------------------------ the deck
    def build(self, groups: dict[int, list[dict]], cover: dict | None, extras: list[tuple[int | None, dict]], images: dict[str, bytes] | None) -> bytes:
        self._images = images or {}
        originals = list(self.prs.slides)
        last: dict[int, object] = {f["n"]: originals[i] for i, f in enumerate(self.plan["frames"])}  # frame number -> its last slide (where additional slides can follow)
        closing_at = next((i for i, f in enumerate(self.plan["frames"]) if f["role"] == "closing"), None)
        # a frame's pages are created from the untouched slide first, then filled
        work = []
        for i, f in enumerate(self.plan["frames"]):
            src = originals[i]
            self._names[src.slide_id] = f"frr:f{f['n']}:p1"
            if f["role"] == "cover":
                self._cover(src, f, cover)
            elif f["role"] in FILLED:
                specs = groups.get(f["n"]) or []
                pages: list[tuple[Page, dict]] = []
                for sp in specs:
                    pages += [(p, sp) for p in self._plan_pages(f, sp, src)]
                if not pages:
                    work.append((f, src, [], None))
                    continue
                slides_ = [src]
                prev = src
                for k, _ in enumerate(pages[1:], 2):
                    prev = clone_slide(self.prs, src, after=prev)
                    self._names[prev.slide_id] = f"frr:f{f['n']}:p{k}"
                    slides_.append(prev)
                work.append((f, src, list(zip(slides_, pages)), None))
        for f, src, items, _ in work:
            if not items:
                last[f["n"]] = src
                self._blank(src, f)
                if self.mode == "previous":
                    self._clear_drops(src, f)
                continue
            last[f["n"]] = items[-1][0]
            for k, (sl, (pg, sp)) in enumerate(items):
                self._write_page(sl, f, pg, first=k == 0, spec=sp)
                if self.mode == "previous":
                    self._clear_drops(sl, f)
                if self.mode == "previous" or f.get("title_free"):  # a heading the template repeats on several slides is the slide's message, not a fixed title
                    t = _shape(sl, f["title_shape"]) if f.get("title_shape") else None
                    if t is not None and sp.get("title") and not sp.get("gap"):
                        reference.set_text(t, sp["title"])
                sp_n = {**sp, "notes": (sp.get("notes", "") + ("\n\n" if sp.get("notes") else "") + _t(self.lang, "Nicht auf der Folie (kein Platz):", "Not on the slide (no room):") + "\n- " + "\n- ".join(pg.spill))} if pg.spill else sp
                self._notes(sl, sp_n)
                if k > 0 and len(items) > 1 and f.get("title_shape") and not f.get("title_free") and self.mode != "previous":  # a continuation page says that it is one: the same heading five times is not
                    t = _shape(sl, f["title_shape"])
                    if t is not None and getattr(t, "has_text_frame", False) and t.text_frame.text.strip():
                        reference.set_text(t, (sp.get("title") if pg.extra and sp.get("title") else f"{' '.join(f['title'].split())} ({k + 1}/{len(items)})"))
        # additional slides that belong to no frame (sections the author added, the change log ...): in the look of the template, after the frame
        # they were put behind (None: before the thank-you slide)
        for xi, (after, sp) in enumerate(extras, 1):
            ids = self.prs.slides._sldIdLst
            before = len(ids)
            self.slide(sp)
            self._names[self.prs.slides[len(self.prs.slides) - 1].slide_id] = f"frr:x{xi}"
            for b in sp.get("blocks", []):
                if b["type"] == "image" and self._images.get(b.get("asset_id")):
                    self.place_image(len(self.prs.slides) - 1, self.L["layouts"][sp["layout"]]["slots"][b["slot"]], self._images[b["asset_id"]], b.get("caption", ""), b.get("crop"))
            new = list(ids)[before:]
            anchor = last.get(after) if after else None
            if anchor is None and closing_at is not None:
                anchor_el = next(el for el in ids if int(el.get("id")) == originals[closing_at].slide_id)
                for el in new:
                    ids.remove(el)
                    ids.insert(list(ids).index(anchor_el), el)
            elif anchor is not None:
                anchor_el = next(el for el in ids if int(el.get("id")) == anchor.slide_id)
                at = list(ids).index(anchor_el)
                for k, el in enumerate(new):
                    ids.remove(el)
                    ids.insert(at + 1 + k, el)
                last[after] = next(sl for sl in self.prs.slides if sl.slide_id == int(new[-1].get("id")))
        return self.save()

    def save(self) -> bytes:
        for sl in self.prs.slides:
            nm = self._names.get(sl.slide_id)
            if nm:
                sl._element.cSld.set("name", nm)
        self.cover_open = False
        self.closing_el = None
        self.prs.part.rename_slide_parts([x.rId for x in self.prs.slides._sldIdLst])
        package_check.unique_shape_ids(self.prs)
        package_check.sync_sections(self.prs)  # the slide panel's sections must name every slide once: PowerPoint offers to "repair" a deck where they do not
        out = io.BytesIO()
        self.prs.save(out)
        return out.getvalue()


def build_frames_pptx(template: bytes, groups: dict[int, list[dict]], *, cover: dict | None = None, extras: list[tuple[int | None, dict]] | None = None, lang: str = "de",
                      images: dict[str, bytes] | None = None, style: dict | None = None, plan: dict | None = None, choice: str | None = None, topic: str = "", decision: str = "") -> bytes:
    """The template filled: `groups` maps the number of a frame (frames.analyse, 1-based) to the slide specs for it; `extras` are (frame number to follow or None, spec)."""
    d = FrameDeck(template, lang, style, plan, choice, topic, decision)
    return d.build(groups, cover, extras or [], images)
