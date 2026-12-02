"""Mending a finished deck, shape by shape.

The look-and-repair loop (services/mend.py) finds a defect on a slide (by the pictures, by the checks of qa.py) and mends it with one of a few typed operations on one shape:
set_text, set_size, set_box, clear, delete_slide, mark_tick, set_cell, crop_picture, delete_shape, add_text. Nothing else may change, and never a text the template shows as it is (its logo, footer, fixed labels): an operation on a
locked shape is refused. A patch carries the signature of the text the shape had when it was made, so the same patches can be applied to a deck that was built again, and a patch
whose shape has other text now (the author changed it) is not applied but reported as stale: the slide is looked at again.
"""
from __future__ import annotations

import copy
import hashlib
import io
import math
import re

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.text.text import _Paragraph
from pptx.util import Emu, Pt

from . import frames, package_check
from .textfit import FLOOR_PT, shorten

OPS = ("set_text", "set_size", "set_box", "clear", "delete_slide", "mark_tick", "set_cell", "crop_picture", "delete_shape", "add_text")
NUM = re.compile(r"\d+(?:[.,]\d+)*")
FOOTER = (PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE, PP_PLACEHOLDER.FOOTER)
EXTRA_OR_COPY = re.compile(r"^frr:(x\d+|f\d+:p(?:[2-9]|\d\d+))$")  # a slide the build added: an additional slide or a continuation page, never the template's own


def tag(sl) -> str:
    return sl._element.cSld.get("name") or ""


def _h(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:12]


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def sig(slide_tag: str, shape_id: int, text: str) -> str:
    return _h(slide_tag, shape_id, _norm(text))


def _frame_n(t: str) -> int | None:
    m = re.match(r"^frr:f(\d+):", t)
    return int(m.group(1)) if m else None


def _pt(sh) -> float:
    sizes = [r.font.size.pt for p in sh.text_frame.paragraphs for r in p.runs if r.font.size is not None]
    return max(sizes) if sizes else 0.0


def editable(template: bytes, plan: dict) -> dict:
    """Per template slide n: the shape ids the report fills (places, the title, tick boxes) and all the ids the template has. A shape of the deck is locked when the template has it and it is not one of the first."""
    prs = Presentation(io.BytesIO(template))
    out = {}
    for f, sl in zip(plan["frames"], prs.slides):
        mine = {int(r["shape"]) for r in f["regions"]}
        mine |= {int(c[k]) for c in f.get("choices", []) for k in ("box_shape", "label_shape") if c.get(k) is not None}
        if f.get("title_shape"):
            mine.add(int(f["title_shape"]))
        out[int(f["n"])] = (mine, {int(sh.shape_id) for sh in sl.shapes})
    return out


def is_locked(sl, sh, rules: dict) -> bool:
    try:
        if frames._ph(sh) in FOOTER:
            return True
    except Exception:  # noqa: BLE001
        pass
    n = _frame_n(tag(sl))
    if n is None or n not in rules:
        return False
    mine, all_ids = rules[n]
    return int(sh.shape_id) in all_ids and int(sh.shape_id) not in mine


def _cells(sh, rows: int = 8, cols: int = 6, width: int = 40) -> list[list[str]]:
    t = sh.table
    return [[_norm(t.cell(r, c).text)[:width] for c in range(min(cols, len(t.columns)))] for r in range(min(rows, len(t.rows)))]


def inventory(deck: bytes, template: bytes, plan: dict) -> list[dict]:
    """What a reviewer (or a model) needs to name a shape: per slide its tag and heading, and per shape id, kind, place on the slide (percent), text, size, and whether it may be changed.
    Kinds: text, table (with its cells), picture (with its aspect), box (a shape without text: a tick box, a frame, an empty place: `small` for a tick-box sized one)."""
    prs = Presentation(io.BytesIO(deck))
    W, H = int(prs.slide_width), int(prs.slide_height)
    rules = editable(template, plan)
    out = []
    for i, sl in enumerate(prs.slides, 1):
        shapes = []
        for sh in sl.shapes:
            if sh.width is None or sh.height is None or sh.shape_type in (6, 9):  # groups and lines
                continue
            has_tbl = getattr(sh, "has_table", False) and sh.has_table
            if has_tbl:
                kind = "table"
            elif sh.shape_type == 13:
                kind = "picture"
            elif sh.has_text_frame and sh.text_frame.text.strip():
                kind = "text"
            elif sh.shape_type in (1, 17) or (sh.has_text_frame and not sh.text_frame.text.strip()):  # autoshape / text box without text
                if int(sh.width) * int(sh.height) > 0.8 * W * H:  # a background
                    continue
                kind = "box"
            else:
                continue
            e = {"id": int(sh.shape_id), "kind": kind, "box": [round(100 * int(sh.left or 0) / W, 1), round(100 * int(sh.top or 0) / H, 1), round(100 * int(sh.width) / W, 1), round(100 * int(sh.height) / H, 1)],
                 "text": _norm(sh.text_frame.text)[:160] if kind == "text" else "", "pt": round(_pt(sh), 1) if kind == "text" else 0, "locked": is_locked(sl, sh, rules)}
            if kind == "table":
                e["cells"] = _cells(sh)
            elif kind == "picture":
                try:
                    px = sh.image.size
                    e["pixels"] = list(px)
                    e["crop"] = [round(100 * sh.crop_left), round(100 * sh.crop_top), round(100 * sh.crop_right), round(100 * sh.crop_bottom)]
                except Exception:  # noqa: BLE001
                    pass
            elif kind == "box":
                e["small"] = frames._tiny(sh, W, H)
                e["empty"] = True
            shapes.append(e)
        out.append({"n": i, "tag": tag(sl), "shapes": shapes[:48]})
    return out


def _shape(sl, sid: int):
    return next((sh for sh in sl.shapes if int(sh.shape_id) == int(sid)), None)


def _numbers(t: str) -> set[str]:
    return {m.replace(",", ".") for m in NUM.findall(t or "")}


# ------------------------------------------------------------------------------------------------ the operations
def _set_text(sh, text: str) -> None:
    tf = sh.text_frame
    models = [copy.deepcopy(p._p) for p in tf.paragraphs] or []
    for p in list(tf.paragraphs):
        p._p.getparent().remove(p._p)
    lines = text.split("\n") if text else [""]
    body = tf._txBody
    for k, line in enumerate(lines):
        if models:
            el = copy.deepcopy(models[min(k, len(models) - 1)])
            body.append(el)
            para = _Paragraph(el, tf)
        else:
            para = tf.add_paragraph()
        runs = list(para.runs)
        for extra in runs[1:]:
            extra._r.getparent().remove(extra._r)
        for br in el.findall("{http://schemas.openxmlformats.org/drawingml/2006/main}br") if models else []:
            el.remove(br)
        if runs:
            runs[0].text = line
        elif line:
            para.add_run().text = line


def _delete_slide(prs, sl) -> None:
    lst = prs.slides._sldIdLst
    for sid in list(lst):
        if prs.part.related_part(sid.rId) is sl.part:
            prs.part.drop_rel(sid.rId)
            lst.remove(sid)
            return


def _slide_text(sl) -> str:
    parts = []
    for x in sl.shapes:
        if x.has_text_frame:
            parts.append(_norm(x.text_frame.text))
        elif getattr(x, "has_table", False) and x.has_table:
            parts += [_norm(c.text) for r in x.table.rows for c in r.cells]
    return " ".join(parts)


def _fit_picture(sh, x: int, y: int, w: int, h: int) -> None:
    """The picture inside the box, as large as it can be without being stretched, centred (its crop counts)."""
    try:
        iw, ih = sh.image.size
    except Exception:  # noqa: BLE001
        sh.left, sh.top, sh.width, sh.height = Emu(x), Emu(y), Emu(w), Emu(h)
        return
    vw, vh = iw * (1 - sh.crop_left - sh.crop_right), ih * (1 - sh.crop_top - sh.crop_bottom)
    k = min(w / max(vw, 1), h / max(vh, 1))
    pw, ph = int(vw * k), int(vh * k)
    sh.left, sh.top, sh.width, sh.height = Emu(x + (w - pw) // 2), Emu(y + (h - ph) // 2), Emu(pw), Emu(ph)


def _set_cell(sh, row: int, col: int, text: str) -> None:
    cell = sh.table.cell(row, col)
    tf = cell.text_frame
    paras = tf.paragraphs
    for extra in paras[1:]:
        extra._p.getparent().remove(extra._p)
    p0 = tf.paragraphs[0]
    runs = list(p0.runs)
    for extra in runs[1:]:
        extra._r.getparent().remove(extra._r)
    if runs:
        runs[0].text = text
    else:
        p0.add_run().text = text


def _add_text(sl, box: list[float], text: str, pt: float, W: int, H: int) -> None:
    from pptx.dml.color import RGBColor

    x, y, w, h = [max(0.0, float(v)) for v in box]
    w, h = min(w, 100 - x), min(h, 100 - y)
    tb = sl.shapes.add_textbox(Emu(int(W * x / 100)), Emu(int(H * y / 100)), Emu(int(W * w / 100)), Emu(int(H * h / 100)))
    tf = tb.text_frame
    tf.word_wrap = True
    for k, line in enumerate(text.split("\n")):
        para = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
        r = para.add_run()
        r.text = line
        r.font.size = Pt(max(float(pt or 14), FLOOR_PT))
        r.font.color.rgb = RGBColor(0x26, 0x26, 0x26)


def _own_pt(sl) -> float:
    """The size of the writing around: what a new text on this slide should be set in."""
    sizes = [_pt(x) for x in sl.shapes if x.has_text_frame and x.text_frame.text.strip() and _pt(x)]
    sizes.sort()
    return sizes[len(sizes) // 2] if sizes else 14.0


def check(op: dict, prs, rules: dict, facts: str = "") -> str | None:
    """Why an operation may not be done (None when it may)."""
    if op.get("op") not in OPS:
        return "unknown operation"
    sl = next((s for s in prs.slides if tag(s) == op.get("slide")), None)
    if sl is None:
        return "no such slide"
    if op["op"] == "delete_slide":
        return None if EXTRA_OR_COPY.match(tag(sl)) else "only an additional slide or a continuation page may be removed"
    known = _numbers(_slide_text(sl)) | _numbers(facts)
    if op["op"] == "add_text":
        b, text = op.get("box") or [], str(op.get("text", "")).strip()
        if len(b) != 4 or not all(isinstance(v, (int, float)) for v in b) or b[2] < 5 or b[3] < 3 or b[0] < 0 or b[1] < 0:
            return "box out of range"
        if not text or len(text) > 700:
            return "no text, or too long"
        if _norm(text) in {_norm(x.text_frame.text) for x in sl.shapes if x.has_text_frame}:
            return "that text is already on the slide"
        if not _numbers(text) <= known:
            return "the new text has a figure that is not on the slide"
        return None
    sh = _shape(sl, op.get("shape", -1))
    if sh is None:
        return "no such shape"
    W, H = int(prs.slide_width), int(prs.slide_height)
    if op["op"] == "mark_tick":  # the box of a form is the template's, but filling it in is the report's job: any empty, small shape may get its mark
        if _slide_has_mark(sh):
            return "the box is not empty"
        return None if frames._tiny(sh, W, H) or max(int(sh.width), int(sh.height)) < W * 0.07 else "not a tick box (too large)"
    if is_locked(sl, sh, rules):
        return "the template's own text may not be changed"
    if op["op"] in ("set_text", "set_size", "clear") and not sh.has_text_frame:
        return "the shape holds no text"
    if op["op"] == "set_text":
        if not _numbers(str(op.get("text", ""))) <= known:
            return "the new text has a figure that is not on the slide"
    if op["op"] == "set_cell":
        if not (getattr(sh, "has_table", False) and sh.has_table):
            return "the shape is not a table"
        r, c = op.get("row", -1), op.get("col", -1)
        if not (isinstance(r, int) and isinstance(c, int) and 0 <= r < len(sh.table.rows) and 0 <= c < len(sh.table.columns)):
            return "no such cell"
        if not _numbers(str(op.get("text", ""))) <= known:
            return "the new text has a figure that is not on the slide"
    if op["op"] == "crop_picture":
        cr = op.get("crop") or []
        if sh.shape_type != 13 or len(cr) != 4 or not all(isinstance(v, (int, float)) and 0 <= v <= 45 for v in cr) or cr[0] + cr[2] > 80 or cr[1] + cr[3] > 80:
            return "not a picture, or the crop is out of range"
    if op["op"] == "delete_shape" and sh.is_placeholder and getattr(sh, "placeholder_format", None) is not None and sh.placeholder_format.type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE):
        return "the heading may not be removed"
    if op["op"] == "set_size" and not (4 <= float(op.get("pt", 0)) <= 60):
        return "size out of range"
    if op["op"] == "set_box":
        b = op.get("box") or []
        if len(b) != 4 or not all(isinstance(v, (int, float)) for v in b) or b[2] < 5 or b[3] < 3:
            return "box out of range"
    return None


def _slide_has_mark(sh) -> bool:
    return bool(sh.has_text_frame and sh.text_frame.text.strip())


def apply(deck: bytes, template: bytes, plan: dict, ops: list[dict], facts: str = "") -> tuple[bytes, list[dict], list[dict]]:
    """The deck with the operations done: (new file, done, refused or stale [with 'why']). An operation with a signature is only done when the shape still has the text it had then."""
    prs = Presentation(io.BytesIO(deck))
    rules = editable(template, plan)
    W, H = int(prs.slide_width), int(prs.slide_height)
    before = {(tag(s), int(sh.shape_id)): sig(tag(s), int(sh.shape_id), sh.text_frame.text if sh.has_text_frame else "") for s in prs.slides for sh in s.shapes}
    done, bad, deletes = [], [], []
    for op in ops:
        why = check(op, prs, rules, facts)
        if why is None and op.get("sig") and op.get("shape") is not None and op["op"] not in ("delete_slide", "add_text") and before.get((op["slide"], int(op["shape"]))) != op["sig"]:
            why = "stale: the shape has other text now"
        if why:
            bad.append({**op, "why": why})
            continue
        if op["op"] == "delete_slide":
            deletes.append(op)
            continue
        sl = next(s for s in prs.slides if tag(s) == op["slide"])
        if op["op"] == "add_text":
            _add_text(sl, op["box"], str(op["text"]).strip(), float(op.get("pt") or _own_pt(sl)), W, H)
            done.append(op)
            continue
        sh = _shape(sl, op["shape"])
        if op["op"] == "mark_tick":
            from .render_frames import tick_box

            tick_box(sl, sh)
        elif op["op"] == "set_cell":
            _set_cell(sh, int(op["row"]), int(op["col"]), str(op["text"]))
        elif op["op"] == "crop_picture":
            l, t, r, b = [float(v) / 100 for v in op["crop"]]
            x0, y0, w0, h0 = int(sh.left), int(sh.top), int(sh.width), int(sh.height)
            sh.crop_left, sh.crop_top, sh.crop_right, sh.crop_bottom = l, t, r, b
            _fit_picture(sh, x0, y0, w0, h0)
        elif op["op"] == "delete_shape":
            sh._element.getparent().remove(sh._element)
        elif op["op"] == "set_text":
            _set_text(sh, str(op["text"]))
        elif op["op"] == "clear":
            _set_text(sh, "")
        elif op["op"] == "set_size":
            pt = max(float(op["pt"]), FLOOR_PT) if sh.text_frame.text.strip() else float(op["pt"])
            for p in sh.text_frame.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(pt)
        elif op["op"] == "set_box":
            x, y, w, h = [max(0.0, float(v)) for v in op["box"]]
            w, h = min(w, 100 - x), min(h, 100 - y)
            if sh.shape_type == 13:  # a picture is never stretched: it takes the largest size that fits the box
                _fit_picture(sh, int(W * x / 100), int(H * y / 100), int(W * w / 100), int(H * h / 100))
            else:
                sh.left, sh.top, sh.width, sh.height = Emu(int(W * x / 100)), Emu(int(H * y / 100)), Emu(int(W * w / 100)), Emu(int(H * h / 100))
        done.append(op)
    for op in deletes:
        sl = next((s for s in prs.slides if tag(s) == op["slide"]), None)
        if sl is not None:
            _delete_slide(prs, sl)
            done.append(op)
    package_check.unique_shape_ids(prs)
    package_check.sync_sections(prs)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue(), done, bad


# ------------------------------------------------------------------------------------------------ what can be seen without looking
def capacity(sh, pt: float) -> int:
    """How many characters the shape holds at `pt` (an estimate: a little pessimistic, like fit.py)."""
    w = sh.width / 12700 - 14
    h = sh.height / 12700 - 7
    rows = max(1, int(h / (pt * 1.2)))
    per = max(4, int(w / (pt * 0.52)))
    return rows * per


def fit_ops(sl, sh, force: bool = False) -> list[dict]:
    """The operations that make a text fit its shape: first a smaller size (never below the floor, never below 85% of what it was), then a shorter text at a clause boundary.
    `force`: the picture shows that it does not fit, whatever the estimate says: the text is shortened by a fifth at least."""
    t = sl._element.cSld.get("name") or ""
    text = sh.text_frame.text
    cur = _pt(sh) or 14.0
    if not force and len(text) <= capacity(sh, cur) * 1.1:  # only what clearly does not fit: the borderline cases are for the eye (the pictures)
        return []
    low = max(float(FLOOR_PT), round(cur * 0.85))
    pt = cur
    while pt > low and len(text) > capacity(sh, pt):
        pt -= 1
    base = {"slide": t, "shape": int(sh.shape_id), "sig": sig(t, int(sh.shape_id), text)}
    ops = []
    if pt < cur:
        ops.append({**base, "op": "set_size", "pt": pt})
    cap = int(capacity(sh, pt))
    if force:
        cap = min(cap, int(len(text) * 0.8))
    if len(text) > cap:
        paras, out, used = text.split("\n"), [], 0
        for p in paras:
            room = cap - used - len(out)
            if len(p) <= room:
                out.append(p)
                used += len(p)
            elif room >= 24:
                out.append(shorten(p, room))
                break
            else:
                break
        ops.append({**base, "op": "set_text", "text": "\n".join(out)})
    return ops


def scan(deck: bytes, template: bytes, plan: dict) -> list[dict]:
    """The defects that can be found in the file itself, each with the operations that mend it: {slide: n, tag, shape, kind, message, fix: [ops]}."""
    from . import qa

    prs = Presentation(io.BytesIO(deck))
    rules = editable(template, plan)
    W, H = plan["size"]
    prompts = [p for p in {_norm(r["prompt"]) for f in plan["frames"] for r in f["regions"] if r.get("prompt")} if len(p) >= 8]
    fixed = {_norm(sh.text_frame.text) for s in Presentation(io.BytesIO(template)).slides for sh in s.shapes if sh.has_text_frame}
    prompts = [p for p in prompts if p not in fixed]
    out: list[dict] = []
    for i, sl in enumerate(prs.slides, 1):
        t = tag(sl)
        for sh in sl.shapes:
            if not sh.has_text_frame or not _norm(sh.text_frame.text) or is_locked(sl, sh, rules):
                continue
            text = _norm(sh.text_frame.text)
            base = {"slide": t, "shape": int(sh.shape_id), "sig": sig(t, int(sh.shape_id), sh.text_frame.text)}
            if frames._tiny(sh, W, H) and len(text) > 2:
                out.append({"n": i, "tag": t, "shape": base["shape"], "kind": "text_in_box", "message": f"A tick box holds text ('{text[:30]}')", "fix": [{**base, "op": "clear"}]})
                continue
            if any(p in text for p in prompts) and not any(len(text) > len(p) * 3 for p in prompts if p in text):
                out.append({"n": i, "tag": t, "shape": base["shape"], "kind": "prompt_left", "message": f"The template's prompt '{text[:40]}' is still there", "fix": [{**base, "op": "clear"}]})
                continue
            if _pt(sh) and _pt(sh) < FLOOR_PT - 0.01:
                out.append({"n": i, "tag": t, "shape": base["shape"], "kind": "too_small", "message": f"Text set at {_pt(sh):g} pt", "fix": [{**base, "op": "set_size", "pt": FLOOR_PT}]})
            fx = fit_ops(sl, sh)
            if fx:
                out.append({"n": i, "tag": t, "shape": base["shape"], "kind": "overflow", "message": f"The text '{text[:40]}…' is longer than its place", "fix": fx})
    for iss in qa.structure(template, deck, plan):
        if iss["kind"] == "duplicate" and iss.get("slide"):
            n = int(iss["slide"])
            t = tag(prs.slides[n - 1])
            if EXTRA_OR_COPY.match(t):
                out.append({"n": n, "tag": t, "shape": None, "kind": "duplicate", "message": "This slide repeats another one", "fix": [{"op": "delete_slide", "slide": t}]})
    return out
