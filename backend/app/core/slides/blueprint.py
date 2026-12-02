"""The BLUEPRINT of a template: the frames (core/slides/frames.py) read by a program, checked by the eye of a vision model, and enriched with everything the writer and the renderer need later.

  facts      what the file says about each shape (text, size, bold, italic, grey, placeholder type, position)      -> sent to the template-reader together with a numbered picture of the slide
  annotate   the slide picture with every shape drawn and numbered
  apply      the answer of the template-reader on the frames: a shape it calls a place becomes one, a place it calls fixed text stops being one, labels, headings and roles are corrected;
             every difference to the program's reading is kept ("disagreements") so the author can look at exactly those slides
  enrich     per place: the requirement (what the template's own prompt asks, what must be covered, what is obligatory), the room it has (characters, lines)
  fields     footer / header fields with a value ("Datum: 01.01.2026", "OE: Exxx") that the author may want to fill in

The model only ever names shapes by their id from the file; the program checks every id and every answer. Without a model the program's reading stands and the requirements are read from the prompt texts by rules.
"""
from __future__ import annotations

import io
import re

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

from . import frames

FILLED = ("content", "summary", "decision", "sources")
SLIDE_ROLES = ("agenda", "summary", "decision", "sources", "content", "static")
PLACE_MIN_W, PLACE_MIN_H = 0.06, 0.04


# ------------------------------------------------------------------------------------------------------------- facts
def _run_facts(sh) -> dict:
    size, bold, italic, grey = None, False, False, False
    if getattr(sh, "has_text_frame", False) and sh.has_text_frame:
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                if not r.text.strip():
                    continue
                size = size or (r.font.size.pt if r.font.size else None)
                bold = bold or bool(r.font.bold)
                italic = italic or bool(r.font.italic)
                try:
                    rgb = r.font.color.rgb if r.font.color and r.font.color.type is not None else None
                except Exception:  # noqa: BLE001
                    rgb = None
                if rgb is not None and abs(rgb[0] - rgb[1]) < 12 and abs(rgb[1] - rgb[2]) < 12 and 100 <= rgb[0] <= 200:
                    grey = True
    return {"font_pt": size, "bold": bold, "italic": italic, "grey": grey}


def _kind(sh) -> str:
    if getattr(sh, "has_table", False) and sh.has_table:
        return "table"
    if getattr(sh, "has_chart", False) and sh.has_chart:
        return "chart"
    if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return "picture"
    if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
        return "group"
    return "placeholder" if sh.is_placeholder else "text"


def facts(template: bytes) -> list[dict]:
    prs = Presentation(io.BytesIO(template))
    W, H = int(prs.slide_width), int(prs.slide_height)
    out = []
    for s in prs.slides:
        shapes = []
        for sh in s.shapes:
            if sh.width is None or sh.height is None:
                continue
            ph = frames._ph(sh)
            shapes.append({"id": int(sh.shape_id), "kind": _kind(sh), "text": frames._text(sh)[:160], **_run_facts(sh),
                           "placeholder": str(ph).split(".")[-1].split(" ")[0] if ph is not None else "",
                           "box": [round(100 * int(sh.left or 0) / W), round(100 * int(sh.top or 0) / H), round(100 * int(sh.width) / W), round(100 * int(sh.height) / H)]})
        layout_texts = [frames._text(sh)[:120] for sh in s.slide_layout.shapes if frames._text(sh)][:6]
        out.append({"shapes": shapes, "layout_texts": layout_texts})
    return out


def code_read(f: dict) -> dict:
    return {"role": f["role"], "heading_shape": f.get("title_shape"), "heading": f.get("title", ""),
            "places": [{"shape": r["shape"], "kind": r["kind"], "label_shape": r.get("label_shape")} for r in f["regions"]]}


def annotate(png: bytes, shapes: list[dict]) -> bytes:
    """The picture of a slide with a frame and a number on every shape (the number is the shape id of the file)."""
    from PIL import Image, ImageDraw

    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    for sh in shapes:
        x, y, bw, bh = sh["box"]
        box = (int(x / 100 * w), int(y / 100 * h), int((x + bw) / 100 * w), int((y + bh) / 100 * h))
        d.rectangle(box, outline=(220, 30, 30), width=2)
        label = str(sh["id"])
        d.rectangle((box[0], box[1], box[0] + 7 * len(label) + 6, box[1] + 14), fill=(220, 30, 30))
        d.text((box[0] + 3, box[1] + 1), label, fill=(255, 255, 255))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def annotate_final(png: bytes, f: dict, shapes: list[dict]) -> bytes:
    """The picture of a slide with the FINISHED reading drawn on it: green = place to fill (with its kind), blue = heading, red = note to the author. Nothing else is framed."""
    from PIL import Image, ImageDraw

    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    by = {int(sh["id"]): sh for sh in shapes}
    marks = [(int(r["shape"]), (20, 150, 60), f'{r["shape"]} {r["kind"]}') for r in f.get("regions", [])]
    if f.get("title_shape"):
        marks.append((int(f["title_shape"]), (30, 80, 200), f'{f["title_shape"]} heading'))
    marks += [(int(i), (220, 30, 30), f"{i} note") for i in f.get("notes", [])]
    for i, colour, label in marks:
        sh = by.get(i)
        if not sh:
            continue
        x, y, bw, bh = sh["box"]
        box = (int(x / 100 * w), int(y / 100 * h), int((x + bw) / 100 * w), int((y + bh) / 100 * h))
        d.rectangle(box, outline=colour, width=3)
        d.rectangle((box[0], box[1], box[0] + 7 * len(label) + 6, box[1] + 14), fill=colour)
        d.text((box[0] + 3, box[1] + 1), label, fill=(255, 255, 255))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


# ------------------------------------------------------------------------------------------------------------- requirements and room
MUST = re.compile(r"(must|has to|have to|needs to|muss|müssen)\s+(still\s+|trotzdem\s+|dennoch\s+)?(be\s+)?(filled|completed|ausgefüllt|befüllt|gepflegt)", re.I)
EG = re.compile(r"""(?:e\.g\.|z\.\s?b\.|zum beispiel|for example)[:,]?\s*["“„'‚]([^"”“'’]{3,120})["”“'’]""", re.I)
LISTED = re.compile(r"(?:could be|may be|can be|kann sein|könnten sein|such as|wie z\.\s?b\.|e\.g\.|z\.\s?b\.|for example)\s*:\s*([^.()\n]{6,240})", re.I)


def clean_prompt(text: str) -> str:
    return re.sub(r"^[\[<{(]|[\]>})]$", "", (text or "").strip()).strip()


def requirement_from_prompt(prompt: str) -> dict:
    """What the template's prompt asks for, as far as plain rules can read it (the template-reader does it better; this is the fallback and the floor)."""
    p = clean_prompt(prompt)
    if not p:
        return {}
    rules, must = [], []
    m = MUST.search(prompt)
    if m:
        eg = EG.search(prompt)
        rules.append("Fill this place even if there is nothing to report" + (f": say so, for example “{eg.group(1).strip()}”" if eg else ": say that there is nothing"))
    lst = LISTED.search(p)
    if lst:
        must = [x.strip(" .;") for x in re.split(r",|;| / ", lst.group(1)) if 2 < len(x.strip(" .;")) < 60 and x.strip(" .;").lower() not in ("etc", "usw")][:8]
    fmt = "absolute and delta" if re.search(r"absolute\s*/\s*delta", p, re.I) else ""
    first = re.sub(r"[\[\]]", "", re.split(r"(?<=[.?!\]])\s", p)[0]).strip()
    return {"asks": first[:240], "must_cover": must, "rules": rules, "format": fmt, "length": "line" if len(p) < 40 else ""}


def room(box: list[int], size_pt: float = 14.0) -> dict:
    """How much text fits a place at a readable size: lines, characters per line, characters in all (the renderer shrinks the text a little when it is longer, never below 12 pt)."""
    w_pt, h_pt = max(10.0, box[2] / 12700 - 14), max(10.0, box[3] / 12700 - 8)
    per_line = max(8, int(w_pt / (size_pt * 0.5)))
    lines = max(1, int(h_pt / (size_pt * 1.25)))
    return {"lines": lines, "per_line": per_line, "chars": per_line * lines, "size_pt": size_pt}


def enrich(plan: dict) -> dict:
    for f in plan["frames"]:
        for r in f["regions"]:
            req = dict(r.get("requirement") or {})
            base = requirement_from_prompt(r.get("prompt", ""))
            for k, v in base.items():
                if v and not req.get(k):
                    req[k] = v
            if req:
                r["requirement"] = req
            if r["kind"] in ("text", "lead"):
                r["room"] = room(r["box"])
    return plan


# ------------------------------------------------------------------------------------------------------------- footer / header fields
FIELD = re.compile(r"^\s*[|·]?\s*([A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß .\-/]{1,28}?)\s*:\s*(\S.{0,60})$")


def fields(template: bytes, plan: dict, extra_ids: dict[int, set[int]] | None = None) -> list[dict]:
    """Fields with a value in the footer or header of the template slides: [{label, value, shapes: {slide n: shape id}}], one entry per label."""
    prs = Presentation(io.BytesIO(template))
    H = int(prs.slide_height)
    found: dict[str, dict] = {}
    for f, s in zip(plan["frames"], prs.slides):
        for sh in s.shapes:
            if sh.top is None or not getattr(sh, "has_text_frame", False) or not sh.has_text_frame:
                continue
            t = frames._text(sh)
            m = FIELD.match(t)
            edge = frames._ph(sh) in frames.EDGE
            if not m or (sh.top < H * 0.9 and not (extra_ids or {}).get(f["n"], set()) & {int(sh.shape_id)}) or edge:
                continue
            label = m.group(1).strip()
            e = found.setdefault(label.lower(), {"label": label, "value": m.group(2).strip(), "shapes": {}})
            e["shapes"][f["n"]] = int(sh.shape_id)
    return [e for e in found.values() if len(e["shapes"]) >= 1][:8]


# ------------------------------------------------------------------------------------------------------------- the reading on the frames
def _renumber(f: dict) -> None:
    W_H = f.get("_wh")  # noqa: F841
    f["regions"].sort(key=lambda r: (round(r["box"][1] / 275000), r["box"][0]))
    for k, r in enumerate(f["regions"], 1):
        r["id"] = f"r{k}"


def apply(template: bytes, plan: dict, reads: list[dict]) -> tuple[dict, list[dict]]:
    """The reading of the template-reader (list of {n, role, shapes, variant_of, note}) applied to the frames; returns (plan, disagreements)."""
    prs = Presentation(io.BytesIO(template))
    W, H = plan["size"]
    slides = list(prs.slides)
    dis: list[dict] = []
    by_n = {r["n"]: r for r in reads}
    for f, sl in zip(plan["frames"], slides):
        r = by_n.get(f["n"])
        if not r:
            continue
        shapes = {int(sh.shape_id): sh for sh in sl.shapes}
        read = {s["id"]: s for s in r.get("shapes", [])}
        if r.get("variant_of"):
            f["variant_of"] = r["variant_of"]
        if r.get("note"):
            f["note"] = r["note"][:300]
        if r.get("purpose"):
            f["purpose"] = r["purpose"][:240]
        if r.get("keep"):
            f["keep"] = list(r["keep"])[:12]
        f["instructions"] = [frames._text(shapes[i]) for i, s in read.items() if s["role"] == "instruction" and i in shapes and frames._text(shapes[i])]
        region_shapes = {int(x["shape"]) for x in f["regions"]}
        f["notes"] = sorted(set(f.get("notes", [])) | {i for i, s in read.items() if s["role"] == "instruction" and i in shapes and i not in region_shapes and 0 < frames._words(frames._text(shapes[i])) <= 20})  # a note to the author of the template is taken off the report
        if f["role"] in ("cover", "closing", "hidden"):
            continue
        # a slide's role: the eye may turn a content slide into a fixed one and the other way round, never a cover or a closing slide
        new_role = r.get("role")
        if new_role in SLIDE_ROLES and new_role != f["role"] and f["role"] in SLIDE_ROLES:
            dis.append({"n": f["n"], "what": "role", "program": f["role"], "eye": new_role})
            f["role"] = new_role
        if f["role"] not in FILLED:
            f["regions"], f["free"] = [], None
            continue
        have = {int(x["shape"]): x for x in f["regions"]}
        for i, s in read.items():
            sh = shapes.get(i)
            if sh is None:
                continue
            if s["role"] == "place" and i not in have and sh.width and sh.height and sh.width >= W * PLACE_MIN_W and sh.height >= H * PLACE_MIN_H and int(sh.top or 0) < H * frames.FOOTER_TOP:
                kind = s.get("place_kind") if s.get("place_kind") in ("text", "image", "table", "chart") else "text"
                if kind == "table" and not getattr(sh, "has_table", False):
                    kind = "text"
                if kind == "chart" and not getattr(sh, "has_chart", False):
                    kind = "text"
                f["regions"].append({"id": "", "kind": kind, "shape": i, "box": frames._box(sh), "label": "", "label_shape": None, "prompt": frames._text(sh)[:160] or frames.layout_prompt(sh)[:160],
                                     "placeholder": bool(sh.is_placeholder)})
                have[i] = f["regions"][-1]
                dis.append({"n": f["n"], "what": "place_added", "shape": i, "text": frames._text(sh)[:60]})
            elif s["role"] in ("fixed", "instruction", "metadata", "decoration", "heading") and i in have and have[i]["kind"] in ("text", "lead") and not sh.is_placeholder:
                f["regions"] = [x for x in f["regions"] if int(x["shape"]) != i]  # a box the program took for a place that is a fixed text
                del have[i]
                dis.append({"n": f["n"], "what": "place_removed", "shape": i, "text": frames._text(sh)[:60]})
        for i, s in read.items():
            x = have.get(i)
            if not x:
                continue
            if s.get("requirement"):
                x["requirement"] = {k: v for k, v in s["requirement"].items() if v}
            lab = s.get("label_shape")
            if lab and lab in shapes and getattr(shapes[lab], "has_text_frame", False) and frames._text(shapes[lab]) and lab != i:
                text = frames._first_line(shapes[lab]) if "\n" in shapes[lab].text_frame.text.strip() else frames._text(shapes[lab])
                if x.get("label_shape") != lab:
                    dis.append({"n": f["n"], "what": "label", "shape": i, "program": x.get("label", ""), "eye": text})
                x["label"], x["label_shape"] = text, lab
        hd = next((i for i, s in read.items() if s["role"] == "heading" and i in shapes and frames._text(shapes[i])), None)
        if hd and f.get("title_shape") != hd:
            dis.append({"n": f["n"], "what": "heading", "program": f.get("title", ""), "eye": frames._text(shapes[hd])})
            f["title"], f["title_shape"] = frames._text(shapes[hd]), hd
            f["regions"] = [x for x in f["regions"] if int(x["shape"]) != hd]
        _renumber(f)
        if not f["regions"]:
            t = shapes.get(f.get("title_shape")) if f.get("title_shape") else None
            f["free"] = frames._free_area(sl, t, set(), W, H)
        else:
            f["free"] = frames._free_area(sl, shapes.get(f.get("title_shape")) if f.get("title_shape") else None, {int(x["shape"]) for x in f["regions"]}, W, H)
    return plan, dis
