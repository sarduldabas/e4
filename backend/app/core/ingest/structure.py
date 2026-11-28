"""The skeleton of a template or of a previous report: its headings, what stands under each, tables, charts, instructions to the author.

Code reads it exactly (python-pptx, python-docx, pdfplumber); the `template-analyst` agent then reasons about what it means for the new report.
One entry point, `read_structure`, for PowerPoint, Word, PDF, Markdown and plain text. Every reader returns the same shape:

    {"name", "kind", "unit_count", "fill": "empty|partly filled|filled", "units": [...], "layouts": [...], "layout_prompts": [...], "meta": {...}, "warnings": [...]}

A unit is one slide (PowerPoint) or one heading with what follows it (Word, PDF, text):
    {"n", "kind": "slide|heading", "level", "title", "section", "page", "layout", "body": [...], "instructions": [...], "table_headers": [[...]],
     "charts": [...], "images", "notes", "words", "figures", "hidden"}
`instructions` are texts that tell the author what to write ("[Describe the options]", "Click to add text", "TBD"); `body` is real content.
"""
from __future__ import annotations

import io
import re
from collections import Counter

MAX_UNITS = 120
BODY_SAMPLES = 3
SAMPLE_CHARS = 240
MAX_PDF_PAGES = 80

_INSTR = re.compile(
    r"^\s*[\[<{].{2,}[\]>}]\s*$|click to|klicken sie|hier (text |bitte )?(eintragen|einfügen|beschreib|ergänz)|\bbitte\b.{0,40}\b(eintragen|ergänzen|beschreib\w*|einfügen|ausfüllen|angeben|darstellen)|\bhier\b.{0,30}\b(eintragen|einfügen|ergänzen|darstellen|beschreiben)|"
    r"\b(enter|insert|add|describe|fill in)\b.{0,30}\b(here|your|the|text)\b|beschreiben sie|erläutern sie|nennen sie|stellen sie .{0,30} dar|platzhalter|placeholder|lorem ipsum|"
    r"\bx{3,}\b|\btbd\b|\btbc\b|\btba\b|\.{5,}|_{4,}|\bmax\.? \d+ (zeilen|bullets|punkte|lines|words|wörter)", re.I)
_DEFAULT_PROMPT = re.compile(r"click to edit|klicken sie|master|mastertext|zweite ebene|dritte ebene|vierte ebene|fünfte ebene|second level|third level|fourth level|fifth level|^\s*[‹<]?#[›>]?\s*$", re.I)
_NUM = re.compile(r"\d[\d.,]*")


def _clip(t: str, n: int = SAMPLE_CHARS) -> str:
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def is_instruction(text: str) -> bool:
    return bool(_INSTR.search(text or ""))


def _unit(n: int, kind: str, title: str | None, **kw) -> dict:
    return {"n": n, "kind": kind, "level": kw.pop("level", 1), "title": title or None, "section": kw.pop("section", None), "page": kw.pop("page", None), "layout": kw.pop("layout", None),
            "body": [], "instructions": [], "table_headers": [], "charts": [], "images": 0, "notes": "", "words": 0, "figures": 0, "hidden": False, **kw}


def _add_text(u: dict, text: str) -> None:
    text = " ".join((text or "").split())
    if not text:
        return
    if is_instruction(text):
        if len(u["instructions"]) < 6:
            u["instructions"].append(_clip(text))
        return
    u["words"] += len(text.split())
    u["figures"] += len(_NUM.findall(text))
    if len(u["body"]) < BODY_SAMPLES:
        u["body"].append(_clip(text))


def _fill(units: list[dict]) -> str:
    if not units:
        return "empty"
    words = sum(u["words"] for u in units) / len(units)
    instr = sum(len(u["instructions"]) for u in units)
    body = sum(len(u["body"]) for u in units)
    share = instr / (instr + body) if instr + body else 1.0
    if words < 15 or share > 0.6:
        return "empty"
    return "filled" if words >= 45 else "partly filled"


def _result(name: str, kind: str, units: list[dict], **kw) -> dict:
    warnings = list(kw.pop("warnings", []))
    if len(units) > MAX_UNITS:
        warnings.append(f"{len(units)} parts found, the first {MAX_UNITS} are shown")
        units = units[:MAX_UNITS]
    return {"name": name, "kind": kind, "unit_count": len(units), "fill": _fill(units), "units": units, "layouts": kw.pop("layouts", []), "layout_prompts": kw.pop("layout_prompts", []),
            "meta": kw.pop("meta", {}), "warnings": warnings}


# ---------------------------------------------------------------------------------------------------- PowerPoint
def _walk(shapes):
    for sh in shapes:
        yield sh
        if getattr(sh, "shape_type", None) == 6:  # group
            yield from _walk(sh.shapes)


def _pptx_sections(prs) -> dict[str, str]:
    """PowerPoint's own sections (named groups of slides) as {slide id: section name}."""
    out: dict[str, str] = {}
    try:
        p14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"
        for sec in prs.part._element.iter(p14 + "section"):
            for sid in sec.iter(p14 + "sldId"):
                out[sid.get("id")] = sec.get("name") or ""
    except Exception:  # noqa: BLE001
        return {}
    return out


def read_pptx_structure(data: bytes, name: str = "") -> dict:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    sections = _pptx_sections(prs)
    units: list[dict] = []
    used_layouts: dict[str, object] = {}
    for n, (s, sid) in enumerate(zip(prs.slides, prs.slides._sldIdLst), 1):
        title_shape = s.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
        u = _unit(n, "slide", title, layout=s.slide_layout.name, section=sections.get(str(sid.id)) or None)
        u["hidden"] = s._element.get("show") == "0"
        for sh in _walk(s.shapes):
            if sh == title_shape:
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                rows = [[c.text.strip() for c in r.cells] for r in sh.table.rows]
                if rows:
                    u["table_headers"].append([_clip(c, 40) for c in rows[0]][:8])
                    u["words"] += sum(len(c.split()) for r in rows[1:] for c in r)
                continue
            if getattr(sh, "has_chart", False) and sh.has_chart:
                try:
                    ch = sh.chart
                    label = str(ch.chart_type).split(".")[-1].split(" ")[0].lower()
                    ttl = ch.chart_title.text_frame.text.strip() if ch.has_title and ch.chart_title.has_text_frame else ""
                    u["charts"].append(_clip(f"{label}{': ' + ttl if ttl else ''}", 80))
                except Exception:  # noqa: BLE001
                    u["charts"].append("chart")
                continue
            if getattr(sh, "shape_type", None) == 13:
                u["images"] += 1
                continue
            if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                for para in sh.text_frame.paragraphs:
                    _add_text(u, "".join(r.text for r in para.runs) or para.text)
        try:
            if s.has_notes_slide and s.notes_slide.notes_text_frame is not None:
                u["notes"] = _clip(s.notes_slide.notes_text_frame.text, 300)
        except Exception:  # noqa: BLE001
            pass
        units.append(u)
        used_layouts.setdefault(s.slide_layout.name, s.slide_layout)
    prompts = []
    for lname, lay in list(used_layouts.items())[:14]:
        texts = []
        for ph in lay.placeholders:
            try:
                t = ph.text_frame.text.strip() if ph.has_text_frame else ""
            except Exception:  # noqa: BLE001
                t = ""
            kind = str(ph.placeholder_format.type)
            if t and not _DEFAULT_PROMPT.search(t) and not any(k in kind for k in ("TITLE", "DATE", "FOOTER", "SLIDE_NUMBER")):
                texts.append(_clip(t, 160))
        if texts:
            prompts.append({"layout": lname, "prompts": texts[:4]})
    cp = prs.core_properties
    return _result(name, "pptx", units, layouts=[l.name for l in prs.slide_layouts], layout_prompts=prompts, meta={"title": cp.title or "", "author": cp.author or "", "slides": len(prs.slides)})


# ---------------------------------------------------------------------------------------------------- Word
_HEAD_STYLE = re.compile(r"^(heading|überschrift|titel|title|subtitle|untertitel)\s*(\d)?", re.I)
_TOC_STYLE = re.compile(r"^(toc|verzeichnis|inhaltsverzeichnis|table of contents|index)", re.I)
_NUMBERED = re.compile(r"^((\d+(\.\d+){0,3})|([A-Z])|([IVX]+))[.)]?\s+\S")


def _docx_level(p) -> int | None:
    """Heading level of a paragraph (1-4), 0 for the document title, None for body text."""
    style = (p.style.name if p.style is not None else "") or ""
    m = _HEAD_STYLE.match(style)
    if m:
        if m.group(1).lower() in ("title", "titel", "subtitle", "untertitel") and not m.group(2):
            return 0
        return min(int(m.group(2) or 1), 4)
    try:
        lvl = p._p.pPr.outlineLvl.val if p._p.pPr is not None and p._p.pPr.outlineLvl is not None else None
        if lvl is not None and lvl < 9:
            return int(lvl) + 1
    except Exception:  # noqa: BLE001
        pass
    text = p.text.strip()
    runs = [r for r in p.runs if r.text.strip()]
    if text and len(text) <= 90 and _NUMBERED.match(text) and runs and all(r.bold for r in runs) and not text.endswith((".", ";", ",")):
        return min(text.split()[0].count(".") + 1 if re.match(r"^\d", text) else 1, 4)
    return None


def read_docx_structure(data: bytes, name: str = "") -> dict:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    d = docx.Document(io.BytesIO(data))
    units: list[dict] = []
    cur = _unit(0, "heading", None, level=0)  # text before the first heading
    title = ""
    for child in d.element.body.iterchildren():
        tag = child.tag.split("}")[-1]
        if tag == "p":
            p = Paragraph(child, d)
            style = (p.style.name if p.style is not None else "") or ""
            if _TOC_STYLE.match(style):
                continue
            text = p.text.strip()
            lvl = _docx_level(p)
            if lvl == 0:
                title = title or text
            elif lvl and text:
                cur = _unit(len(units) + 1, "heading", text, level=lvl)
                units.append(cur)
            else:
                if child.xpath(".//w:drawing") or child.xpath(".//w:pict"):
                    cur["images"] += 1
                _add_text(cur, text)
        elif tag == "tbl":
            t = Table(child, d)
            rows = [[c.text.strip() for c in r.cells] for r in t.rows]
            if rows:
                cur["table_headers"].append([_clip(c, 40) for c in rows[0]][:8])
                cur["words"] += sum(len(c.split()) for r in rows[1:] for c in r)
                cur["figures"] += sum(len(_NUM.findall(c)) for r in rows[1:] for c in r)
        elif tag == "sdt":  # content controls: placeholder text is an instruction to the author
            texts = " ".join(x.text or "" for x in child.iter() if x.tag.endswith("}t")).strip()
            if texts:
                if child.xpath(".//w:showingPlcHdr"):
                    cur["instructions"].append(_clip(texts))
                else:
                    _add_text(cur, texts)
    cp = d.core_properties
    warn = [] if units else ["no headings found: the document has no heading styles"]
    return _result(name, "docx", units, meta={"title": title or cp.title or "", "author": cp.author or ""}, warnings=warn)


# ---------------------------------------------------------------------------------------------------- PDF
def read_pdf_structure(data: bytes, name: str = "") -> dict:
    import pdfplumber

    units: list[dict] = []
    warnings: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = pdf.pages[:MAX_PDF_PAGES]
        lines: list[dict] = []  # {page, top, text, size, bold}
        for pn, page in enumerate(pages, 1):
            try:
                words = page.extract_words(extra_attrs=["size", "fontname"], keep_blank_chars=False, use_text_flow=False)
            except Exception:  # noqa: BLE001
                words = []
            rows: dict[int, list[dict]] = {}
            for w in words:
                rows.setdefault(round(w["top"] / 3), []).append(w)
            for key in sorted(rows):
                ws = sorted(rows[key], key=lambda w: w["x0"])
                text = " ".join(w["text"] for w in ws).strip()
                if text:
                    lines.append({"page": pn, "top": round(min(w["top"] for w in ws)), "text": text, "size": round(max(w["size"] for w in ws), 1),
                                  "rel": min(w["top"] for w in ws) / max(page.height, 1), "bold": sum("bold" in w["fontname"].lower() or "black" in w["fontname"].lower() for w in ws) > len(ws) / 2, "chars": sum(len(w["text"]) for w in ws)})
        if len(lines) < 5:
            return _result(name, "pdf", [], warnings=["the PDF has no readable text layer (scanned?): its structure could not be read"], meta={"pages": len(pdf.pages)})
        # running headers and footers: the same text near the top or bottom of many pages
        seen = Counter((l["text"][:40], l["top"] // 10) for l in lines)
        repeated = {k for k, c in seen.items() if c >= max(3, len(pages) * 0.4)}
        lines = [l for l in lines if not ((l["text"][:40], l["top"] // 10) in repeated and (l["rel"] < 0.12 or l["rel"] > 0.88)) and not re.fullmatch(r"(seite|page)?\s*\d+(\s*(/|von|of)\s*\d+)?", l["text"], re.I)]
        sizes = Counter()
        for l in lines:
            sizes[l["size"]] += l["chars"]
        body = sizes.most_common(1)[0][0]
        heads = [l for l in lines if len(l["text"]) <= 100 and len(l["text"]) >= 3 and not re.fullmatch(r"[\d\s.,%€$-]+", l["text"]) and
                 (l["size"] >= body * 1.12 or (l["bold"] and l["size"] >= body * 0.98 and not l["text"].endswith((".", ";", ","))))]
        hsizes = sorted({h["size"] for h in heads}, reverse=True)
        head_ids = {id(h) for h in heads}
        cur = None
        for l in lines:
            if id(l) in head_ids:
                lvl = min(hsizes.index(l["size"]) + 1, 4)
                if cur is not None and cur["level"] == lvl and cur["page"] == l["page"] and not cur["words"] and l["top"] - cur["_top"] < 40:  # a heading over two lines
                    cur["title"] = _clip(f"{cur['title']} {l['text']}", 120)
                    cur["_top"] = l["top"]
                    continue
                cur = _unit(len(units) + 1, "heading", _clip(l["text"], 120), level=lvl, page=l["page"])
                cur["_top"] = l["top"]
                units.append(cur)
            elif cur is not None:
                _add_text(cur, l["text"])
        for u in units:
            u.pop("_top", None)
        for pn in range(1, min(len(pages), 40) + 1):
            try:
                tabs = pages[pn - 1].extract_tables()
            except Exception:  # noqa: BLE001
                tabs = []
            if tabs:
                owner = next((u for u in reversed(units) if u["page"] and u["page"] <= pn), None)
                if owner is not None:
                    for t in tabs[:2]:
                        if t and t[0]:
                            owner["table_headers"].append([_clip(str(c or ""), 40) for c in t[0]][:8])
        meta = {"pages": len(pdf.pages), "title": (pdf.metadata or {}).get("Title", "") or ""}
    if not units:
        warnings.append("no headings could be recognised in the PDF")
    return _result(name, "pdf", units, meta=meta, warnings=warnings)


# ---------------------------------------------------------------------------------------------------- text, Markdown
_MD = re.compile(r"^(#{1,4})\s+(.+?)\s*#*$")
_TXT_NUM = re.compile(r"^(\d+(\.\d+){0,3})[.)]?\s+(\S.{2,90})$")


def read_text_structure(data: bytes, name: str = "") -> dict:
    text = data.decode("utf-8", errors="replace")
    units: list[dict] = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        m = _MD.match(line)
        t = _TXT_NUM.match(line) if not m else None
        if m or (t and len(line) <= 100 and not line.endswith(".")):
            title, lvl = (m.group(2), len(m.group(1))) if m else (t.group(3), t.group(1).count(".") + 1)
            cur = _unit(len(units) + 1, "heading", _clip(title, 120), level=min(lvl, 4))
            units.append(cur)
        elif cur is not None:
            _add_text(cur, line)
    return _result(name, "text", units, warnings=[] if units else ["no headings found"])


# ---------------------------------------------------------------------------------------------------- entry point
def read_structure(data: bytes, name: str = "") -> dict:
    """The skeleton of a template or previous report; an unreadable file gives an empty skeleton with a warning, never an exception."""
    from . import sniff

    kind = sniff(name, data)
    try:
        if kind in ("pptx", "potx"):
            return read_pptx_structure(data, name)
        if kind == "docx":
            return read_docx_structure(data, name)
        if kind == "pdf":
            return read_pdf_structure(data, name)
        if kind in ("md", "txt", "text"):
            return read_text_structure(data, name)
    except Exception as e:  # noqa: BLE001
        return _result(name, kind, [], warnings=[f"could not be read ({e.__class__.__name__}: {str(e)[:120]})"])
    return _result(name, kind, [], warnings=[f"the structure of a .{kind} file can not be read"])
