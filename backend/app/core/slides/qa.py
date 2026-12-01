"""Checks on a deck built inside a template, made on the FILE and on its PICTURE: the author never receives a deck that lost a part of the template, left a prompt text behind or wrote outside its places.

  shapes   every slide of the template is in the deck, in order, and every text, label and header that is not a place to write is unchanged       (fidelity.check_frames)
  prompts  no instruction text of the template ("[Describe the situation]") is left in the deck
  pixels   the rendered deck is identical to the rendered template everywhere outside the places to write (a lost footer, a moved logo, text that runs out of its place)
  boxes    a place that holds text that does not fit it (estimated from the text and the font size; the picture check is the second opinion)

`inspect(template, deck, plan)` returns {"ok", "score", "issues": [{"kind", "slide", "message"}], "checked": [...]}; the pixel check is skipped (and said so) when no renderer is installed.
"""
from __future__ import annotations

import io
import math

from pptx import Presentation
from pptx.enum.shapes import PP_PLACEHOLDER

from . import fidelity, frames, raster

PIXEL_LIMIT = 0.004  # share of the pixels outside the places that may differ (anti-aliasing, a slide number)


def _norm(t: str) -> str:
    return " ".join((t or "").split())


def prompt_leftovers(template: bytes, deck: bytes, plan: dict) -> list[dict]:
    """Prompt texts of the template that are still in the deck."""
    prompts = {_norm(r["prompt"]) for f in plan["frames"] for r in f["regions"] if r.get("prompt")}
    own = {(i, r["shape"]) for i, f in enumerate(plan["frames"]) for r in f["regions"]}
    keep = {_norm(sh.text_frame.text) for i, s in enumerate(Presentation(io.BytesIO(template)).slides) for sh in s.shapes
            if sh.has_text_frame and (i, int(sh.shape_id)) not in own}  # a text the template shows as it is (not a place to write)
    prompts = {p for p in prompts if p and p not in keep}
    out = []
    for i, s in enumerate(Presentation(io.BytesIO(deck)).slides, 1):
        for sh in s.shapes:
            if sh.has_text_frame and _norm(sh.text_frame.text) in prompts:
                out.append({"kind": "prompt", "slide": i, "message": f"The prompt text '{_norm(sh.text_frame.text)[:60]}' of the template is still on the slide."})
    return out


def _masks(template: bytes, plan: dict) -> dict[int, list[tuple[float, float, float, float]]]:
    """Per frame: the places that may change, as fractions of the slide (x, y, w, h)."""
    W, H = plan["size"]
    prs = Presentation(io.BytesIO(template))
    out: dict[int, list] = {}
    for f, sl in zip(plan["frames"], prs.slides):
        boxes = [r["box"] for r in f["regions"]]
        if f["role"] == "cover":
            boxes += [[int(sh.left or 0), int(sh.top or 0), int(sh.width or 0), int(sh.height or 0)] for sh in sl.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        for sh in sl.shapes:
            if frames._ph(sh) in (PP_PLACEHOLDER.SLIDE_NUMBER, PP_PLACEHOLDER.DATE) or int(sh.shape_id) in f.get("drops", []):
                boxes.append([int(sh.left or 0), int(sh.top or 0), int(sh.width or 0), int(sh.height or 0)])
        if plan.get("mode") == "previous" and f.get("title_shape"):
            t = next((sh for sh in sl.shapes if int(sh.shape_id) == int(f["title_shape"])), None)
            if t is not None:
                boxes.append([int(t.left or 0), int(t.top or 0), int(t.width or 0), int(t.height or 0)])
        out[f["n"]] = [(b[0] / W, b[1] / H, b[2] / W, b[3] / H) for b in boxes]
    return out


def pixel_diff(template: bytes, deck: bytes, plan: dict) -> list[dict] | None:
    """None when pictures cannot be made here."""
    if not raster.available():
        return None
    from PIL import Image, ImageChops

    t_png, d_png = raster.pngs(template, 50), raster.pngs(deck, 50)
    if not t_png or not d_png:
        return None
    t_ids = [int(s.slide_id) for s in Presentation(io.BytesIO(template)).slides]
    d_ids = [int(s.slide_id) for s in Presentation(io.BytesIO(deck)).slides]
    masks = _masks(template, plan)
    out = []
    for f, tid, ti in zip(plan["frames"], t_ids, range(len(t_ids))):
        if tid not in d_ids or ti >= len(t_png) or d_ids.index(tid) >= len(d_png):
            continue
        a = Image.open(io.BytesIO(t_png[ti])).convert("L")
        b = Image.open(io.BytesIO(d_png[d_ids.index(tid)])).convert("L")
        if a.size != b.size:
            b = b.resize(a.size)
        diff = ImageChops.difference(a, b).point(lambda v: 255 if v > 48 else 0)
        w, h = diff.size
        for x, y, bw, bh in masks.get(f["n"], []):
            pad = 3
            box = (max(0, int(x * w) - pad), max(0, int(y * h) - pad), min(w, int((x + bw) * w) + pad), min(h, int((y + bh) * h) + pad))
            diff.paste(0, box)
        share = diff.histogram()[255] / max(1, w * h)
        if share > PIXEL_LIMIT:
            out.append({"kind": "pixels", "slide": d_ids.index(tid) + 1, "message": f"{share * 100:.1f} % of slide {f['n']} of the template looks different outside its places to write (a lost or moved part, or text running out of its place)."})
    return out


def overfull(deck: bytes) -> list[dict]:
    """Text that cannot fit its box, estimated from the length and the font size (the second opinion is the picture)."""
    out = []
    for i, s in enumerate(Presentation(io.BytesIO(deck)).slides, 1):
        for sh in s.shapes:
            if not sh.has_text_frame or not sh.width or not sh.height or sh.shape_type is None:
                continue
            tf = sh.text_frame
            body = tf._txBody.find("{http://schemas.openxmlformats.org/drawingml/2006/main}bodyPr")
            scale = 1.0
            if body is not None:
                fit = body.find("{http://schemas.openxmlformats.org/drawingml/2006/main}normAutofit")
                if fit is not None and fit.get("fontScale"):
                    scale = int(fit.get("fontScale")) / 100000
            need, w_pt, h_pt = 0.0, sh.width / 12700 - 14, sh.height / 12700 - 7
            for p in tf.paragraphs:
                size = next((r.font.size.pt for r in p.runs if r.font.size), 14.0) * scale
                chars = max(1, int(w_pt / (size * 0.5)))
                need += max(1, math.ceil(len(p.text) / chars)) * size * 1.2
            if need > h_pt * 1.25 and need - h_pt > 30 and len(tf.text) > 60:
                out.append({"kind": "overfull", "slide": i, "message": f"The text in '{_norm(tf.text)[:40]}…' is longer than its place."})
    return out


def inspect(template: bytes, deck: bytes, plan: dict, pixels: bool = True) -> dict:
    issues: list[dict] = [{"kind": "shapes", "slide": None, "message": m} for m in fidelity.check_frames(template, deck)]
    issues += prompt_leftovers(template, deck, plan)
    px = pixel_diff(template, deck, plan) if pixels else None
    issues += px or []
    issues += overfull(deck)
    checked = ["shapes", "prompts", "boxes"] + (["pixels"] if px is not None else [])
    score = max(0.0, 1.0 - 0.1 * len(issues))
    return {"ok": not issues, "score": round(score, 2), "issues": issues, "checked": checked}
