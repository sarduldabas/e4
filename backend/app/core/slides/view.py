"""What the preview in the browser needs to show the committee's template as it is: its cover, its bands, logos, labels and footer, its title and text styles.

The PowerPoint file is built inside the template file (see `reference.py`), so there everything of the template is there by itself. The browser cannot open a
PowerPoint file; it draws each slide from its spec. For a deck with a template this module reads, in code, what the template shows around the content and hands it over as
plain shapes (position, colour, picture, text with its font, size and colour on the 1280 x 720 canvas). Nothing here decides what the report says.

  TemplateView(data).static()        cover and content chrome, title / body styles, footer flags: one per deck
  TemplateView(data).slide(spec)     where this slide's text goes in the template (its own body frames) and how large it is
  TemplateView(data).title_px(titles)  the one size all the slide titles share (the smallest any of the long titles needs)
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile
from functools import lru_cache

from lxml import etree
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

from . import fit, reference
from .theme import _apply_mods, _hex

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS = {"a": A, "p": P}
MAX_PICTURES = 8
MAX_PIC_PX = 1400
TITLE_TYPES = reference.TITLES
BODY_TYPES = reference.BODIES
CLR_MAP_DEFAULT = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}


def _x(el, path: str):
    return etree._Element.xpath(el, path, namespaces=NS) if el is not None else []


class TemplateView:
    def __init__(self, data: bytes):
        self.prs = Presentation(io.BytesIO(data))
        self.ref = reference.read(self.prs)
        self.W, self.H = int(self.prs.slide_width), int(self.prs.slide_height)
        self.k = 1280 / self.W  # EMU -> canvas px
        self.pt_px = 1280 / (self.W / 12700)  # points -> canvas px
        self.scheme, self.fonts = self._theme(data)
        self.pictures = 0
        slides = list(self.prs.slides)
        self.cover_slide = slides[self.ref.cover] if self.ref.cover is not None else None

    # ------------------------------------------------------------------------------------------------ theme
    @staticmethod
    def _theme(data: bytes) -> tuple[dict[str, str], dict[str, str]]:
        scheme, fonts = {}, {}
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            name = next(n for n in z.namelist() if re.match(r"ppt/theme/theme\d+\.xml$", n))
            root = etree.fromstring(z.read(name))
        except Exception:  # noqa: BLE001
            return scheme, fonts
        for key in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink"):
            n = root.xpath(f"//a:clrScheme/a:{key}/*", namespaces=NS)
            if n:
                v = n[0].get("val") if n[0].tag.endswith("srgbClr") else n[0].get("lastClr")
                if v:
                    scheme[key] = _hex(v)
        for key, tag in (("major", "majorFont"), ("minor", "minorFont")):
            v = root.xpath(f"//a:fontScheme/a:{tag}/a:latin/@typeface", namespaces=NS)
            if v:
                fonts[key] = v[0]
        return scheme, fonts

    def _clr_map(self, sh) -> dict[str, str]:
        try:
            part = sh.part
            master = part.slide_layout.slide_master if hasattr(part, "slide_layout") else part.slide_master
            m = master._element.xpath("p:clrMap")
            if m:
                return {k: v for k, v in m[0].attrib.items()}
        except Exception:  # noqa: BLE001
            pass
        return CLR_MAP_DEFAULT

    def colour(self, el, cmap: dict[str, str] | None = None) -> str | None:
        """The colour a fill / text colour element stands for (the first child of a:solidFill, a:srgbClr and so on) as #RRGGBB."""
        if el is None:
            return None
        tag = el.tag.split("}")[1]
        if tag == "solidFill":
            kids = list(el)
            return self.colour(kids[0], cmap) if kids else None
        base = None
        if tag == "srgbClr":
            base = _hex(el.get("val", "000000"))
        elif tag == "sysClr":
            base = _hex(el.get("lastClr", "000000"))
        elif tag == "schemeClr":
            v = el.get("val", "tx1")
            cm = cmap or CLR_MAP_DEFAULT
            v = cm.get(v, CLR_MAP_DEFAULT.get(v, v))
            base = self.scheme.get(v) or self.scheme.get({"phClr": "accent1"}.get(v, v))
        elif tag == "prstClr":
            base = {"black": "#000000", "white": "#FFFFFF"}.get(el.get("val", ""), "#000000")
        if base is None:
            return None
        return _apply_mods(base, el)

    def font_name(self, face: str | None) -> str | None:
        if not face:
            return None
        if face in ("+mj-lt", "+mj-ea", "+mj-cs"):
            return self.fonts.get("major")
        if face in ("+mn-lt", "+mn-ea", "+mn-cs"):
            return self.fonts.get("minor")
        return face

    # ------------------------------------------------------------------------------------------------ inherited text style
    @staticmethod
    def _ph_chain(sh):
        """The shape itself, the placeholder of its layout and the one of its master it stands for (the places a text style may come from)."""
        out = [sh._element]
        try:
            if not sh.is_placeholder:
                return out, None
            kind = sh.placeholder_format.type
            idx = sh.placeholder_format.idx
            part = sh.part
            lay = part.slide_layout if hasattr(part, "slide_layout") else None
            master = lay.slide_master if lay is not None else part.slide_master
            if lay is not None and sh._element is not lay._element:
                for ph in lay.placeholders:
                    if ph.placeholder_format.idx == idx:
                        out.append(ph._element)
                        break
            for ph in master.placeholders:
                if ph.placeholder_format.type == kind or (kind in TITLE_TYPES and ph.placeholder_format.type in TITLE_TYPES) or (kind in BODY_TYPES and ph.placeholder_format.type in BODY_TYPES):
                    out.append(ph._element)
                    break
            style = "titleStyle" if kind in TITLE_TYPES else "bodyStyle" if kind in BODY_TYPES + (PP_PLACEHOLDER.SUBTITLE,) else "otherStyle"
            return out, master._element.xpath(f"p:txStyles/p:{style}")[0] if master._element.xpath(f"p:txStyles/p:{style}") else None
        except Exception:  # noqa: BLE001
            return out, None

    def text_style(self, sh) -> dict:
        """Size (pt), bold, italic, colour, font, alignment and anchor a text of this shape has when its runs say nothing, taken from the shape, its layout and its master."""
        chain, txstyle = self._ph_chain(sh)
        out: dict = {}
        for el in chain:
            for lp in _x(el, "p:txBody/a:lstStyle/a:lvl1pPr"):
                d = lp.find(f"{{{A}}}defRPr")
                if lp.get("algn") and "align" not in out:
                    out["align"] = lp.get("algn")
                if d is not None:
                    if d.get("sz") and "size" not in out:
                        out["size"] = int(d.get("sz")) / 100
                    if d.get("b") is not None and "bold" not in out:
                        out["bold"] = d.get("b") == "1"
                    if d.get("i") is not None and "italic" not in out:
                        out["italic"] = d.get("i") == "1"
                    sf = d.find(f"{{{A}}}solidFill")
                    if sf is not None and "color" not in out:
                        out["color"] = self.colour(sf, self._clr_map(sh))
                    lat = d.find(f"{{{A}}}latin")
                    if lat is not None and "font" not in out:
                        out["font"] = self.font_name(lat.get("typeface"))
            bp = el.find(f"{{{P}}}txBody/{{{A}}}bodyPr")
            if bp is not None and bp.get("anchor") and "anchor" not in out:
                out["anchor"] = bp.get("anchor")
        if txstyle is not None:
            lp = txstyle.find(f"{{{A}}}lvl1pPr")
            if lp is not None:
                if lp.get("algn") and "align" not in out:
                    out["align"] = lp.get("algn")
                d = lp.find(f"{{{A}}}defRPr")
                if d is not None:
                    if d.get("sz") and "size" not in out:
                        out["size"] = int(d.get("sz")) / 100
                    if d.get("b") is not None and "bold" not in out:
                        out["bold"] = d.get("b") == "1"
                    sf = d.find(f"{{{A}}}solidFill")
                    if sf is not None and "color" not in out:
                        out["color"] = self.colour(sf, self._clr_map(sh))
                    lat = d.find(f"{{{A}}}latin")
                    if lat is not None and "font" not in out:
                        out["font"] = self.font_name(lat.get("typeface"))
        # text in a shape that has a style (autoshapes of PowerPoint): its font reference colour
        if "color" not in out:
            fr = _x(sh._element, "p:style/a:fontRef/*")
            if fr:
                out["color"] = self.colour(fr[0], self._clr_map(sh))
        out.setdefault("size", 18.0)
        out.setdefault("color", self.scheme.get("dk1", "#000000"))
        out.setdefault("font", self.fonts.get("minor"))
        return out

    # ------------------------------------------------------------------------------------------------ shapes
    def _box(self, sh, dx=0.0, dy=0.0, sx=1.0, sy=1.0) -> dict:
        return {"x": round((dx + (sh.left or 0) * sx) * self.k, 1), "y": round((dy + (sh.top or 0) * sy) * self.k, 1),
                "w": round((sh.width or 0) * sx * self.k, 1), "h": round((sh.height or 0) * sy * self.k, 1)}

    def _fill(self, sh):
        el = sh._element
        sp = el.find(f"{{{P}}}spPr")
        cm = self._clr_map(sh)
        if sp is not None:
            if sp.find(f"{{{A}}}noFill") is not None:
                return None
            sf = sp.find(f"{{{A}}}solidFill")
            if sf is not None:
                return self.colour(sf, cm)
            gf = sp.find(f"{{{A}}}gradFill")
            if gf is not None:
                stops = _x(gf, "a:gsLst/a:gs/*[1]")
                return self.colour(stops[0], cm) if stops else None
        ref = _x(el, "p:style/a:fillRef")
        if ref and ref[0].get("idx", "0") != "0" and len(ref[0]):
            return self.colour(ref[0][0], cm)
        return None

    def _line(self, sh):
        el = sh._element
        sp = el.find(f"{{{P}}}spPr")
        cm = self._clr_map(sh)
        ln = sp.find(f"{{{A}}}ln") if sp is not None else None
        if ln is not None:
            if ln.find(f"{{{A}}}noFill") is not None:
                return None, 0.0
            sf = ln.find(f"{{{A}}}solidFill")
            w = int(ln.get("w", "12700")) * self.k
            if sf is not None:
                return self.colour(sf, cm), max(0.5, round(w, 1))
        ref = _x(el, "p:style/a:lnRef")
        if ref and ref[0].get("idx", "0") != "0" and len(ref[0]):
            return self.colour(ref[0][0], cm), 1.0
        return None, 0.0

    def _picture(self, sh) -> str | None:
        if self.pictures >= MAX_PICTURES:
            return None
        try:
            from PIL import Image

            blob = sh.image.blob
            im = Image.open(io.BytesIO(blob))
            im.load()
            cl, cr, ct, cb = (getattr(sh, n, 0) or 0 for n in ("crop_left", "crop_right", "crop_top", "crop_bottom"))
            if cl or cr or ct or cb:
                w, h = im.size
                im = im.crop((int(cl * w), int(ct * h), int(w - cr * w), int(h - cb * h)))
            if max(im.size) > MAX_PIC_PX:
                im.thumbnail((MAX_PIC_PX, MAX_PIC_PX))
            buf = io.BytesIO()
            if im.mode in ("RGBA", "LA", "P"):
                im.convert("RGBA").save(buf, "PNG", optimize=True)
                mime = "image/png"
            else:
                im.convert("RGB").save(buf, "JPEG", quality=82)
                mime = "image/jpeg"
            self.pictures += 1
            return f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception:  # noqa: BLE001  a picture that cannot be read is left out of the preview, the file has it
            return None

    def _paras(self, sh) -> list[dict]:
        base = self.text_style(sh)
        cm = self._clr_map(sh)
        paras = []
        for p in sh.text_frame.paragraphs:
            runs = []
            for r in p.runs:
                if not r.text:
                    continue
                rp = r._r.find(f"{{{A}}}rPr")
                run = {"text": r.text}
                if rp is not None:
                    if rp.get("sz"):
                        run["size"] = int(rp.get("sz")) / 100
                    if rp.get("b") is not None:
                        run["bold"] = rp.get("b") == "1"
                    if rp.get("i") is not None:
                        run["italic"] = rp.get("i") == "1"
                    sf = rp.find(f"{{{A}}}solidFill")
                    if sf is not None:
                        run["color"] = self.colour(sf, cm)
                    lat = rp.find(f"{{{A}}}latin")
                    if lat is not None:
                        run["font"] = self.font_name(lat.get("typeface"))
                runs.append(run)
            if not runs:
                continue
            ppr = p._p.find(f"{{{A}}}pPr")
            algn = (ppr.get("algn") if ppr is not None else None) or base.get("align") or "l"
            first = runs[0]
            paras.append({"text": "".join(r["text"] for r in runs), "align": {"ctr": "center", "r": "right", "just": "justify"}.get(algn, "left"),
                          "size": round(first.get("size", base["size"]) * self.pt_px, 1), "bold": first.get("bold", base.get("bold", False)),
                          "italic": first.get("italic", base.get("italic", False)), "color": first.get("color") or base["color"], "font": first.get("font") or base.get("font")})
        return paras

    def shape(self, sh, dx=0.0, dy=0.0, sx=1.0, sy=1.0, out=None) -> list[dict]:
        """One drawable thing (or the things of a group) as plain data; placeholders are the caller's business."""
        out = out if out is not None else []
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            try:
                xf = sh._element.xpath("p:grpSpPr/a:xfrm")[0]
                off, ext = xf.find(f"{{{A}}}off"), xf.find(f"{{{A}}}ext")
                co, ce = xf.find(f"{{{A}}}chOff"), xf.find(f"{{{A}}}chExt")
                gsx = int(ext.get("cx")) / max(1, int(ce.get("cx")))
                gsy = int(ext.get("cy")) / max(1, int(ce.get("cy")))
                ndx = dx + (int(off.get("x")) - int(co.get("x")) * gsx) * sx
                ndy = dy + (int(off.get("y")) - int(co.get("y")) * gsy) * sy
                for c in sh.shapes:
                    self.shape(c, ndx, ndy, sx * gsx, sy * gsy, out)
            except Exception:  # noqa: BLE001
                pass
            return out
        if sh.is_placeholder or sh.width is None or sh.height is None:
            return out
        if getattr(sh, "has_chart", False) and sh.has_chart or getattr(sh, "has_table", False) and sh.has_table:
            return out
        box = self._box(sh, dx, dy, sx, sy)
        try:
            rot = float(sh.rotation or 0)
        except Exception:  # noqa: BLE001
            rot = 0.0
        if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
            src = self._picture(sh)
            if src:
                out.append({"t": "pic", **box, "src": src, "rot": rot})
            return out
        geom = (sh._element.xpath("p:spPr/a:prstGeom/@prst") or ["rect"])[0]
        fill, (line, lw) = self._fill(sh), self._line(sh)
        if sh.shape_type == MSO_SHAPE_TYPE.LINE or geom in ("line", "straightConnector1"):
            if line:
                out.append({"t": "rect", **box, "w": max(box["w"], lw), "h": max(box["h"], lw), "fill": line, "rot": rot})
            return out
        item: dict = {"t": "ellipse" if geom == "ellipse" else "rect", **box, "fill": fill, "line": line, "lw": lw, "rot": rot}
        if geom == "roundRect":
            item["radius"] = round(min(box["w"], box["h"]) * 0.16, 1)
        if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
            paras = self._paras(sh)
            if paras:
                item["paras"] = paras
                item["anchor"] = {"ctr": "middle", "b": "bottom"}.get((sh._element.xpath("p:txBody/a:bodyPr/@anchor") or ["t"])[0], "top")
        if fill or line or item.get("paras"):
            out.append(item)
        return out

    def shapes_of(self, container, skip=()) -> list[dict]:
        out: list[dict] = []
        for sh in container.shapes:
            if id(sh) in skip:
                continue
            self.shape(sh, out=out)
        return out

    def _background(self, *parts) -> str:
        """The page colour: the slide's own, else its layout's, else its master's, else the theme's light colour."""
        for part in parts:
            for el in _x(part._element, "p:cSld/p:bg/p:bgPr/a:solidFill/*[1]"):
                c = self.colour(el, CLR_MAP_DEFAULT)
                if c:
                    return c
            for el in _x(part._element, "p:cSld/p:bg/p:bgRef/*[1]"):
                c = self.colour(el, CLR_MAP_DEFAULT)
                if c:
                    return c
        return self.scheme.get("lt1", "#FFFFFF")

    def _layout_chrome(self, layout) -> list[dict]:
        out: list[dict] = []
        show_master = layout._element.get("showMasterSp") != "0"
        if show_master:
            out += self.shapes_of(layout.slide_master)
        out += self.shapes_of(layout)
        return out

    # ------------------------------------------------------------------------------------------------ text frames
    def _frame(self, sh) -> dict:
        st = self.text_style(sh)
        box = self._box(sh)
        anchor = {"ctr": "middle", "b": "bottom"}.get(st.get("anchor", "t"), "top")
        return {**box, "size": round(st["size"] * self.pt_px, 1), "bold": bool(st.get("bold")), "italic": bool(st.get("italic")), "color": st["color"], "font": st.get("font"),
                "align": {"ctr": "center", "r": "right", "just": "justify"}.get(st.get("align", "l"), "left"), "anchor": anchor}

    def _bullet_style(self, sh) -> dict:
        """What the first level of a body placeholder looks like: size (canvas px), colour, font, and the bullet character."""
        st = self.text_style(sh)
        bullet = "•"
        for el in self._ph_chain(sh)[0]:
            ch = _x(el, "p:txBody/a:lstStyle/a:lvl1pPr/a:buChar/@char")
            if ch:
                bullet = ch[0]
                break
            if _x(el, "p:txBody/a:lstStyle/a:lvl1pPr/a:buNone"):
                bullet = ""
                break
        return {"size": round(st["size"] * self.pt_px, 1), "color": st["color"], "font": st.get("font"), "bullet": bullet}

    # ------------------------------------------------------------------------------------------------ public
    def static(self) -> dict:
        """Cover and content chrome of the template, for the whole deck (read once)."""
        if not hasattr(self, "_static"):
            self._static = self._build_static()
        return self._static

    def _build_static(self) -> dict:
        view: dict = {"canvas": {"w": 1280, "h": 720}, "has_footer": False, "has_number": False, "cover": None, "protos": {}, "default": self.ref.layout}
        view["has_footer"] = any(f.kind == "edge" and f.ph == PP_PLACEHOLDER.FOOTER for f in self.ref.furniture)
        view["has_number"] = any(f.kind == "edge" and f.ph == PP_PLACEHOLDER.SLIDE_NUMBER for f in self.ref.furniture)
        # the cover: the template's own first slide when it is one, else the layout the title slides of the file use
        if self.cover_slide is not None:
            sl = self.cover_slide
            t, sub = reference.cover_shapes(sl)
            skip = {id(x) for x in (t, sub) if x is not None}
            shapes = self._layout_chrome(sl.slide_layout) + self.shapes_of(sl, skip)
            view["cover"] = {"bg": self._background(sl, sl.slide_layout, sl.slide_layout.slide_master), "shapes": shapes,
                             "title": self._frame(t) if t is not None else None, "subtitle": self._frame(sub) if sub is not None else None}
        else:
            lay = next((l for l in self.prs.slide_layouts if reference._layout_is_title(l)), None)
            if lay is not None:
                title = next((p for p in lay.placeholders if reference._ph_type(p) in TITLE_TYPES), None)
                sub = next((p for p in lay.placeholders if reference._ph_type(p) in reference.SUBTITLES), None)
                view["cover"] = {"bg": self._background(lay, lay.slide_master), "shapes": self._layout_chrome(lay),
                                 "title": self._frame(title) if title is not None else None, "subtitle": self._frame(sub) if sub is not None else None}
        for name, proto in self.ref.protos.items():
            lay = next((l for l in self.prs.slide_layouts if l.name == name), None)
            if lay is None:
                continue
            slide = next((s for s in self.prs.slides if s.slide_layout.name == name), None)
            shapes = self._layout_chrome(lay)
            for f in proto.furniture:
                if f.shape is not None:
                    self.shape(f.shape, out=shapes)
            tshape = (slide.shapes.title if slide is not None and slide.shapes.title is not None else None) or next((p for p in lay.placeholders if reference._ph_type(p) in TITLE_TYPES), None)
            body = None
            if proto.body:
                bph = next((p for p in (slide.placeholders if slide is not None else lay.placeholders) if reference._ph_type(p) in BODY_TYPES), None)
                body = self._bullet_style(bph) if bph is not None else None
            view["protos"][name] = {"bg": self._background(*( [slide] if slide is not None else []), lay, lay.slide_master), "shapes": shapes,
                                    "title": self._frame(tshape) if tshape is not None else None, "body": body, "count": proto.count,
                                    "region": [round(v * self.k, 1) for v in proto.region] if proto.region else None,
                                    "columns": [[round(v * self.k, 1) for v in b] for b in proto.body]}
        return view

    def slide(self, spec: dict) -> dict | None:
        """For one content slide: which prototype of the template it sits on and, for a slide that is only text, where the text goes and how large it is."""
        if spec.get("kind") == "title":
            return None
        proto = reference.proto_for(self.ref, spec)
        if proto is None:
            return {"proto": None}
        out: dict = {"proto": proto.layout}
        out["blocks"] = self._blocks(spec, proto)
        texts = reference.text_only(spec)
        if texts and proto.body and len(proto.body) >= len(texts):
            view = self._static_cache()
            style = (view["protos"].get(proto.layout) or {}).get("body") or {"size": 28 * self.pt_px}
            boxes, sizes = [], []
            for (x, y, w, h), b in zip(proto.body, texts):
                bw, bh = w * self.k, h * self.k
                px = style["size"]
                cand, v = [], px
                while v >= px * 0.55:
                    cand.append(max(8, round(v)))
                    v *= 0.93
                size, _ = fit.bullets_size([i["text"] for i in b["items"]], bw, bh, sizes=tuple(dict.fromkeys(cand)))
                boxes.append({"x": round(x * self.k, 1), "y": round(y * self.k, 1), "w": round(bw, 1), "h": round(bh, 1), "size": size})
            out["text_boxes"] = boxes
        return out

    def _blocks(self, spec: dict, proto) -> dict:
        """Where the loose bullets of a slide that also has a table, chart or tiles go, and how large they are: as the PowerPoint file sets them (a template deck makes them as big as
        the template's body text allows, and lets the text follow a short table). Boxes in canvas px."""
        from .spec import layouts as load_layouts  # noqa: PLC0415

        L = load_layouts()
        lay = (L["layouts"].get(spec.get("layout")) or {}).get("slots") or {}
        ax, ay, aw, ah = 56, 142, 1168, 516
        reg = [v * self.k for v in proto.region] if proto.region else None

        def slot(b):
            if not reg:
                return dict(b)
            return {"x": reg[0] + (b["x"] - ax) / aw * reg[2], "y": reg[1] + (b["y"] - ay) / ah * reg[3], "w": b["w"] / aw * reg[2], "h": b["h"] / ah * reg[3]}

        f = max(0.6, min(1.0, (reg[2] / aw) ** 0.5 * (reg[3] / ah) ** 0.5)) if reg else 1.0
        style = (self._static_cache()["protos"].get(proto.layout) or {}).get("body")
        out, table_bottom = {}, None
        for b in spec.get("blocks") or []:
            sl = lay.get(b["slot"])
            if not sl:
                continue
            box = slot(sl)
            if b["type"] == "table":
                rows = ([b["header"]] if b.get("header") else []) + b["rows"]
                tot = 0.0
                for row in rows:
                    n = max(fit.lines(row[ci], b["size"], b["widths"][ci] - 16) for ci in range(len(row)))
                    tot += n * b["size"] * fit.LINE_H + 14
                table_bottom = box["y"] + tot
            elif b["type"] == "bullets":
                if table_bottom is not None and spec.get("layout") == "table-text":
                    top = table_bottom + 24
                    if top < box["y"]:
                        box = {**box, "y": top, "h": box["y"] + box["h"] - top}
                size = None
                if style:
                    px = style["size"] / max(f, 0.01)
                    sizes, v = [], px * 0.85
                    while v >= 12:
                        sizes.append(round(v))
                        v *= 0.93
                    size, _ = fit.bullets_size([i["text"] for i in b["items"]], box["w"] / max(f, 0.01), box["h"] / max(f, 0.01), sizes=tuple(dict.fromkeys(sizes)) or (12,))
                out[b["slot"]] = {"box": {k: round(v, 1) for k, v in box.items()}, "size": size}
        return out

    def _static_cache(self) -> dict:
        return self.static()

    def title_px(self, titles: list[str]) -> float | None:
        """The size (canvas px) the long titles of the deck share: the template's own, or the smallest any title needs to fit its box (the PowerPoint file does the same)."""
        view = self._static_cache()
        proto = view["protos"].get(self.ref.layout or "") or next(iter(view["protos"].values()), None)
        t = proto and proto.get("title")
        if not t:
            return None
        px = t["size"]
        w, h = t["w"] - 2 * 91440 * self.k, t["h"] - 2 * 45720 * self.k
        if w <= 0 or h <= 0:
            return px
        sizes = []
        for text in titles:
            size, floor = px, px * 0.62
            while size > floor and fit.lines(text, size * 1.04, w) * size * 1.2 > h:
                size *= 0.93
            sizes.append(max(size, floor) if size < px else px)
        return round(min(sizes), 1) if sizes else px


@lru_cache(maxsize=4)
def _cached(key: str, data: bytes) -> "TemplateView":
    return TemplateView(data)


def of(data: bytes | None) -> "TemplateView | None":
    """The view of a template (kept for the next request); None when there is no template or it cannot be read."""
    if not data:
        return None
    try:
        return _cached(hashlib.sha1(data).hexdigest(), data)
    except Exception:  # noqa: BLE001  an unreadable template falls back to the app's own drawing
        return None
