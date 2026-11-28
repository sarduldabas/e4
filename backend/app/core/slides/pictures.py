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
