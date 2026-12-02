"""Pictures on slides: cropping, trimming of empty margins, and the size a picture takes in a slot. Code only: no model decides pixels."""
from __future__ import annotations

import io

from PIL import Image, ImageChops


def size_of(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return None


def apply_crop(data: bytes, crop: dict | None) -> tuple[bytes, int, int]:
    """The picture cut to the crop box (fractions). Returns the bytes unchanged when there is no crop."""
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        w, h = im.size
        if not crop:
            return data, w, h
        box = (int(crop["x"] * w), int(crop["y"] * h), int(min(1.0, crop["x"] + crop["w"]) * w), int(min(1.0, crop["y"] + crop["h"]) * h))
        if box[2] - box[0] < 8 or box[3] - box[1] < 8:
            return data, w, h
        part = im.crop(box)
        out = io.BytesIO()
        part.convert("RGBA" if part.mode in ("RGBA", "LA", "P") else "RGB").save(out, "PNG")
        return out.getvalue(), part.size[0], part.size[1]


def margin_crop(data: bytes, pad: float = 0.012, min_gain: float = 0.06) -> dict | None:
    """The crop box that removes empty (single-colour) margins of a screenshot or figure, with a small padding; None when little would be gained."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            rgb = im.convert("RGB")
            w, h = rgb.size
            if w < 60 or h < 60:
                return None
            small = rgb.resize((min(w, 400), max(1, int(h * min(w, 400) / w))))
            bg = Image.new("RGB", small.size, small.getpixel((0, 0)))
            diff = ImageChops.difference(small, bg).convert("L").point(lambda v: 255 if v > 18 else 0)
            box = diff.getbbox()
    except Exception:  # noqa: BLE001
        return None
    if not box:
        return None
    sw, sh = small.size
    x0, y0, x1, y1 = box[0] / sw, box[1] / sh, box[2] / sw, box[3] / sh
    x0, y0, x1, y1 = max(0.0, x0 - pad), max(0.0, y0 - pad), min(1.0, x1 + pad), min(1.0, y1 + pad)
    if (x1 - x0) * (y1 - y0) > 1 - min_gain:
        return None
    return {"x": round(x0, 4), "y": round(y0, 4), "w": round(x1 - x0, 4), "h": round(y1 - y0, 4)}


def fit(slot_w: float, slot_h: float, pic_w: int, pic_h: int) -> tuple[float, float]:
    """The size of a picture inside a slot: as large as fits, never stretched."""
    k = min(slot_w / pic_w, slot_h / pic_h)
    return pic_w * k, pic_h * k


# ----------------------------------------------------------------------------- can it be read where it is shown?
def character(data: bytes) -> dict:
    """What kind of picture this is and how fine its details are, found in code from the pixels (no model, no template):
    kind    "photo" (rich in colours: a person, a building, a product - fine at any size) or "figure" (few flat colours: a chart, a plan, a flowchart, a table, a screenshot - its writing must be readable)
    detail  "low" | "medium" | "high": how much fine structure (lines, small writing) there is for each part of the picture; a timeline with a hundred rows is "high"
    Never raises: a picture that cannot be read is treated as a medium figure."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            w0, h0 = im.size
            g = im.convert("RGB")
            k = 1000 / max(w0, h0)
            small = g.resize((max(1, int(w0 * min(1, k))), max(1, int(h0 * min(1, k)))))
    except Exception:  # noqa: BLE001
        return {"kind": "figure", "detail": "medium", "ink": 0.0}
    sw, sh = small.size
    post = small.point(lambda v: (v >> 4) << 4)  # 16 levels per channel: antialiasing and soft shadows do not make a figure look like a photo
    counts = sorted(post.getcolors(maxcolors=sw * sh) or [], reverse=True)
    total = max(1, sw * sh)
    top = sum(c for c, _ in counts[:12]) / total
    kind = "figure" if top >= 0.80 else "photo"
    # the share of pixels that sit on a sharp edge (small writing, thin lines, grid): a measure of how much fine structure the picture carries
    grey = small.convert("L")
    px = grey.load()
    edges = 0
    for y in range(0, sh - 1, 2):
        for x in range(0, sw - 1, 2):
            v = px[x, y]
            if abs(v - px[x + 1, y]) > 48 or abs(v - px[x, y + 1]) > 48:
                edges += 1
    ink = edges / max(1, (sw // 2) * (sh // 2))
    longest = max(w0, h0)
    # many pixels with many edges = an A3 plan or a long timeline squeezed into one picture; a few shapes with big writing = low
    if kind == "photo":
        detail = "low"
    elif ink >= 0.09 or (ink >= 0.05 and longest >= 1800):
        detail = "high"
    elif ink >= 0.035 or longest >= 1400:
        detail = "medium"
    else:
        detail = "low"
    return {"kind": kind, "detail": detail, "ink": round(ink, 4)}


# the least share of the slide's width a figure must be shown at, for its writing to be read: dense plans need nearly the whole width
NEED_SHARE = {"photo": 0.0, "low": 0.28, "medium": 0.45, "high": 0.70}


def needs_share(data: bytes, crop: dict | None = None) -> float:
    c = character(apply_crop(data, crop)[0] if crop else data)
    return NEED_SHARE["photo"] if c["kind"] == "photo" else NEED_SHARE[c["detail"]]


def readable_in(data: bytes, crop: dict | None, box_w: float, box_h: float, slide_w: float) -> bool:
    """Is the picture, fitted into a box of this size, shown wide enough to read? (a figure must reach its share of the slide's width; a photo only must not be a speck)"""
    cut, iw, ih = apply_crop(data, crop)
    pw, ph = fit(box_w, box_h, iw, ih)
    c = character(cut)
    if c["kind"] == "photo":
        return pw * ph >= 0.04 * slide_w * slide_w * 0.5625 and pw >= 0.12 * slide_w
    return pw >= NEED_SHARE[c["detail"]] * slide_w
