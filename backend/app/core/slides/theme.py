"""Colours and fonts of a deck: the default theme, or the theme of an uploaded PowerPoint template."""
from __future__ import annotations

import io
import re
import zipfile

from .spec import default_theme
from .style import apply_style


def _hex(v: str) -> str:
    return "#" + v.upper()


def _lum(h: str) -> float:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _rgb(h: str) -> tuple[float, float, float]:
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def _mix(a: str, b: str, t: float) -> str:
    """a with a share t of b."""
    ra, rb = _rgb(a), _rgb(b)
    return "#" + "".join(f"{round((x * (1 - t) + y * t) * 255):02X}" for x, y in zip(ra, rb))


def _contrast(a: str, b: str) -> float:
    def lin(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    la, lb = (0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]) for c in (_rgb(a), _rgb(b)))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def legible(color: str, bg: str, need: float = 4.5) -> str:
    """The colour itself, or the nearest darker/lighter shade of it that can be read as text on bg."""
    if _contrast(color, bg) >= need:
        return color
    toward = "#000000" if _lum(bg) > 0.5 else "#FFFFFF"
    for i in range(1, 21):
        c = _mix(color, toward, i / 20)
        if _contrast(c, bg) >= need:
            return c
    return toward


def on_color(bg: str) -> str:
    """Text colour for a filled area: white or near-black, whichever reads better."""
    return "#FFFFFF" if _contrast("#FFFFFF", bg) >= _contrast("#111111", bg) else "#111111"


def _sat(h: str) -> float:
    r, g, b = _rgb(h)
    mx, mn = max(r, g, b), min(r, g, b)
    return 0.0 if mx == 0 else (mx - mn) / mx


def _apply_mods(h: str, node) -> str:
    """lumMod / lumOff / tint / shade of a colour element, as PowerPoint applies them (close enough for picking a palette)."""
    import colorsys
    r, g, b = _rgb(h)
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    for ch in node:
        tag = ch.tag.split("}")[1]
        try:
            v = int(ch.get("val", "0")) / 100000
        except ValueError:
            continue
        if tag == "lumMod":
            ll *= v
        elif tag == "lumOff":
            ll += v
        elif tag == "tint":
            ll = ll + (1 - ll) * (1 - v)
        elif tag == "shade":
            ll *= v
    ll = min(1.0, max(0.0, ll))
    r, g, b = colorsys.hls_to_rgb(hh, ll, ss)
    return "#" + "".join(f"{round(x * 255):02X}" for x in (r, g, b))


def _visible_colors(z: zipfile.ZipFile, scheme: dict[str, str]) -> tuple[list[str], str | None, str | None]:
    """The colours a reader of the template actually sees, most used first: fills of the shapes on the master, on the layouts the slides use and on the
    slides themselves (by area), and of the series in the charts. Returns (colours, background of the master, text colour of the master's body style).
    Pictures are not counted. This is what makes a deck look like its template when the theme itself was never edited."""
    from lxml import etree
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main", "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
          "c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
    names = z.namelist()
    used_layouts: set[str] = set()
    slides = sorted((n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[-1]))[:30]
    for sn in slides:
        rel = f"ppt/slides/_rels/{sn.split('/')[-1]}.rels"
        if rel in names:
            for m in re.finditer(r'Target="\.\./slideLayouts/(slideLayout\d+\.xml)"', z.read(rel).decode("utf-8", "ignore")):
                used_layouts.add(f"ppt/slideLayouts/{m.group(1)}")
    files = [n for n in names if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n)] + sorted(used_layouts) + slides
    weight: dict[str, float] = {}

    def resolve(clr) -> str | None:
        node = clr[0][0] if len(clr) and len(clr[0]) else None  # the colour element inside the solidFill
        if node is None:
            return None
        tag = node.tag.split("}")[1]
        if tag == "srgbClr":
            return _apply_mods(_hex(node.get("val")), node)
        if tag == "schemeClr":
            key = {"tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2"}.get(node.get("val"), node.get("val"))
            return _apply_mods(scheme[key], node) if key in scheme else None
        return None

    bg = body = None
    for fn in files:
        try:
            root = etree.fromstring(z.read(fn))
        except Exception:  # noqa: BLE001
            continue
        if "slideMaster" in fn and bg is None:
            bg = resolve(root.xpath("./p:cSld/p:bg/p:bgPr/a:solidFill", namespaces=ns))
            body = body or resolve(root.xpath("./p:txStyles/p:bodyStyle/a:lvl1pPr/a:defRPr/a:solidFill", namespaces=ns))
        for sp in root.xpath(".//p:sp[p:spPr/a:solidFill and p:spPr/a:xfrm] | .//p:cxnSp[p:spPr/a:solidFill]", namespaces=ns):
            col = resolve(sp.xpath("./p:spPr/a:solidFill", namespaces=ns))
            ext = sp.xpath("./p:spPr/a:xfrm/a:ext", namespaces=ns)
            if not col:
                continue
            area = (int(ext[0].get("cx", "0")) * int(ext[0].get("cy", "0")) / 1e10) if ext else 0.05
            if sp.xpath("./p:nvSpPr/p:nvPr/p:ph", namespaces=ns):  # a placeholder's fill is part of the template, count it like any shape
                area = max(area, 0.05)
            weight[col] = weight.get(col, 0) + min(area, 100.0) + 0.01
    for cn in (n for n in names if re.match(r"ppt/charts/chart\d+\.xml$", n)):
        try:
            root = etree.fromstring(z.read(cn))
        except Exception:  # noqa: BLE001
            continue
        for fill in root.xpath(".//c:ser/c:spPr/a:solidFill | .//c:dPt/c:spPr/a:solidFill", namespaces=ns):
            col = resolve([fill])
            if col:
                weight[col] = weight.get(col, 0) + 1.0
    out: list[str] = []
    for col, _ in sorted(weight.items(), key=lambda kv: -kv[1]):
        if _lum(col) > 0.93 and _sat(col) < 0.15:  # white and paper
            continue
        if any(sum(abs(a - b) for a, b in zip(_rgb(col), _rgb(o))) < 0.12 for o in out):  # nearly the same shade
            continue
        out.append(col)
    return out, bg, body


def theme_of(template: bytes | None, style: dict | None = None) -> dict:
    """The default theme, with colours and fonts taken from the template when it has a readable theme, and the author's deck style on top."""
    return apply_style(_template_theme(template), style)


def _template_theme(template: bytes | None) -> dict:
    th = default_theme()
    th = {"colors": dict(th["colors"]), "palette": list(th["palette"]), "fonts": dict(th["fonts"]), "from_template": False}
    if not template:
        return th
    try:
        z = zipfile.ZipFile(io.BytesIO(template))
        name = next(n for n in z.namelist() if re.match(r"ppt/theme/theme\d+\.xml$", n))
        xml = z.read(name).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return th
    clr = {}
    for key in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"):
        m = re.search(rf"<a:{key}>\s*<a:(?:srgbClr val|sysClr val=\"[^\"]*\" lastClr)=\"([0-9A-Fa-f]{{6}})\"", xml)
        if m:
            clr[key] = _hex(m.group(1))
    seen: list[str] = []
    bg_col = body_col = None
    try:
        seen, bg_col, body_col = _visible_colors(z, clr)
    except Exception:  # noqa: BLE001
        pass
    pal = [clr[k] for k in ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6") if k in clr]
    if seen or "accent1" in clr:
        dark_seen = [c for c in seen if _lum(c) < 0.35]
        # the colours of the shapes the author sees win over the theme list, which in many templates was never edited
        if dark_seen:
            primary = dark_seen[0]
        elif clr.get("dk2") and _lum(clr["dk2"]) < 0.35:
            primary = clr["dk2"]
        else:
            primary = next((c for c in (clr.get("accent1"), clr.get("dk1")) if c and _lum(c) < 0.5), th["colors"]["primary"])
        rest = [c for c in (seen if seen else pal) if c != primary]  # what is on the slides; the theme list only when the slides show nothing of their own
        distinct: list[str] = []
        for c in rest:
            if all(sum(abs(a - b) for a, b in zip(_rgb(c), _rgb(o))) >= 0.12 for o in distinct + [primary]):
                distinct.append(c)
        accent = next((c for c in distinct if _sat(c) > 0.25), distinct[0] if distinct else primary)
        bg = bg_col or "#FFFFFF"
        text = body_col or (clr["dk1"] if clr.get("dk1") and _lum(clr["dk1"]) < 0.3 else th["colors"]["text"])
        if _lum(bg) < 0.5 and _lum(text) < 0.5:
            text = "#FFFFFF"
        th["colors"].update({
            "primary": primary, "accent": accent, "text": text, "bg": bg,
            # neutrals are tints of the template's own colours: nothing of the default theme is left in a template deck
            "soft": _mix(bg, text, 0.06), "line": _mix(bg, text, 0.20), "muted": _mix(text, bg, 0.40), "highlight": _mix(bg, accent, 0.20),
            "on_primary": on_color(primary), "on_primary_muted": _mix(on_color(primary), primary, 0.12), "accent_on_dark": accent,
            "warn": legible(accent, bg), "good": legible(distinct[1] if len(distinct) > 1 else accent, bg), "crit": legible(primary, bg)})
        th["palette"] = ([primary, accent] + [c for c in distinct if c != accent])[:6]
        while len(th["palette"]) < 6:  # a template with two colours still needs six chart colours: shades of its own
            base = th["palette"][len(th["palette"]) % 2]
            th["palette"].append(_mix(base, bg if len(th["palette"]) % 4 < 2 else text, 0.35 + 0.1 * (len(th["palette"]) // 4)))
        th["from_template"] = True
    mf = re.search(r"<a:majorFont>\s*<a:latin typeface=\"([^\"]+)\"", xml)
    nf = re.search(r"<a:minorFont>\s*<a:latin typeface=\"([^\"]+)\"", xml)
    if mf and not mf.group(1).startswith("+"):
        th["fonts"]["heading"] = mf.group(1)
    if nf and not nf.group(1).startswith("+"):
        th["fonts"]["body"] = nf.group(1)
    return th
