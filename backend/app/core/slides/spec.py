"""The slide specification: the one JSON document that the web page shows and the PowerPoint file is built from.

A slide is {layout, title, blocks[], notes, ...}. A layout (layouts.json) names slots with a position on a 1280x720 canvas; each block sits in
one slot. `normalise` makes any input valid (unknown layout, wrong slot, too many items, text that does not fit) and computes the font sizes, so that
the renderers only draw. Numbers are checked against the ledger by `numbers_not_in` before a generated slide is accepted.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from . import fit
from .style import clean_slide_style

HERE = Path(__file__).parent
SLOT_TYPES = {"kpis": "kpis", "chart": "chart", "bullets": "bullets", "bullets2": "bullets", "table": "table", "callout": "callout", "image": "image"}
CHART_TYPES = ("column", "bar", "line", "donut", "stacked")


@lru_cache(maxsize=1)
def layouts() -> dict:
    return json.loads((HERE / "layouts.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def default_theme() -> dict:
    return json.loads((HERE / "theme.json").read_text(encoding="utf-8"))


def _s(x, n: int) -> str:
    return re.sub(r"[ \t]+", " ", str(x if x is not None else "")).strip()[:n]


def _ids(x) -> list[str]:
    return [str(i) for i in (x or []) if i][:12]


def _num(x) -> float | None:
    try:
        v = float(x)
        return v if v == v and abs(v) < 1e15 else None
    except (TypeError, ValueError):
        return None


def _block(raw: dict, slot: str, lim: dict, box: dict, warnings: list[str]) -> dict | None:
    t = SLOT_TYPES[slot]
    if raw.get("type") != t:
        return None
    if t == "bullets":
        items = []
        raw_items = [({"text": it} if isinstance(it, str) else it) for it in (raw.get("items") or [])]
        cap = lim[slot] + sum(1 for it in raw_items if it.get("heading"))  # a heading line (sections sharing a slide) is not a point
        for it in raw_items[:cap]:
            text = _s(it.get("text"), lim["bullet_chars"])
            if text:
                items.append({"text": text, "claim_ids": _ids(it.get("claim_ids")), "level": 1 if it.get("level") == 1 else 0, **({"heading": True} if it.get("heading") else {}), **({"emphasis": True} if it.get("emphasis") is True else {})})
        if not items:
            return None
        size, ok = fit.bullets_size([i["text"] for i in items], box["w"], box["h"])
        if not ok:
            warnings.append(f"{slot}: text too long for the box")
        return {"type": t, "slot": slot, "items": items, "size": size}
    if t == "kpis":
        ks = []
        for k in (raw.get("items") or [])[: lim["kpis"]]:
            value, unit, label = _kpi_value(_s(k.get("value"), 40), _s(k.get("unit"), 80), _s(k.get("label"), 120))
            if value and label:
                ks.append({"value": value, "unit": unit, "label": label, "delta": _s(k.get("delta"), 18) or None,
                           "tone": k.get("tone") if k.get("tone") in ("up", "down", "neutral") else "neutral", "claim_ids": _ids(k.get("claim_ids")), "calc_ids": _ids(k.get("calc_ids"))})
        if not ks:
            return None
        vs, ls = fit.kpi_sizes(len(ks), box["w"], [(k["value"], k["unit"], k["label"]) for k in ks])
        return {"type": t, "slot": slot, "items": ks, "size": vs, "label_size": ls}
    if t == "chart":
        c = raw.get("chart") or raw
        labels = [_s(x, 40) for x in (c.get("labels") or [])][:12]
        series = []
        for s in (c.get("series") or []):
            vals = [_num(v) for v in (s.get("values") or [])][: len(labels)]
            if len(vals) == len(labels) and all(v is not None for v in vals):
                series.append({"name": _s(s.get("name"), 40), "values": vals})
        ctype = c.get("type") if c.get("type") in CHART_TYPES else "column"
        if ctype == "donut" and series:
            series = series[:1]
        if not labels or not series or (ctype == "donut" and any(v < 0 for v in series[0]["values"])):
            return None
        hl = c.get("highlight")
        return {"type": t, "slot": slot, "chart": {"type": ctype, "title": _s(c.get("title"), 120), "unit": _s(c.get("unit"), 20), "labels": labels, "series": series[:4],
                                                    "highlight": hl if isinstance(hl, int) and 0 <= hl < len(labels) else None}, "claim_ids": _ids(raw.get("claim_ids")), "calc_ids": _ids(raw.get("calc_ids"))}
    if t == "table":
        header = [_s(x, 40) for x in (raw.get("header") or [])][: lim["table_cols"]]
        rows = [[_s(x, 90) for x in r][: lim["table_cols"]] for r in (raw.get("rows") or [])][: lim["table_rows"]]
        rows = [r for r in rows if any(r)]
        if not rows:
            return None
        cols = max([len(header)] + [len(r) for r in rows])
        header = header + [""] * (cols - len(header)) if header else []
        rows = [r + [""] * (cols - len(r)) for r in rows]
        size, widths, ok = fit.table_size(header, rows, box["w"], box["h"])
        if not ok:
            warnings.append("table: too many lines for the box")
        hr = raw.get("highlight_row")
        return {"type": t, "slot": slot, "header": header, "rows": rows, "size": size, "widths": [round(w, 1) for w in widths],
                "highlight_row": hr if isinstance(hr, int) and 0 <= hr < len(rows) else None, "claim_ids": _ids(raw.get("claim_ids")), "calc_ids": _ids(raw.get("calc_ids")),
                "caption": _s(raw.get("caption"), 120)}
    if t == "callout":
        text, title = _s(raw.get("text"), lim["callout_chars"]), _s(raw.get("title"), 80)
        if not text:
            return None
        size, ok = fit.callout_size(title, text, box["w"], box["h"])
        if not ok:
            warnings.append("callout: text too long for the box")
        return {"type": t, "slot": slot, "title": title, "text": text, "tone": raw.get("tone") if raw.get("tone") in ("info", "decision", "warn", "good") else "info", "size": size, "claim_ids": _ids(raw.get("claim_ids"))}
    if t == "image":
        if not raw.get("asset_id"):
            return None
        out = {"type": t, "slot": slot, "asset_id": str(raw["asset_id"]), "caption": _s(raw.get("caption"), 160)}
        crop = clean_crop(raw.get("crop"))
        if crop:
            out["crop"] = crop
        return out
    return None


def clean_crop(c) -> dict | None:
    """A crop box as fractions of the picture {x, y, w, h}; None when it is missing, unreadable or (almost) the whole picture."""
    try:
        x, y, w, h = (float(c[k]) for k in ("x", "y", "w", "h"))
    except (TypeError, KeyError, ValueError):
        return None
    x, y = min(max(x, 0.0), 0.9), min(max(y, 0.0), 0.9)
    w, h = min(w, 1 - x), min(h, 1 - y)
    if w < 0.1 or h < 0.1 or (w > 0.985 and h > 0.985):
        return None
    return {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)}


_QUALIFIERS = (("at least", "≥"), ("mindestens", "≥"), ("min.", "≥"), ("more than", ">"), ("over", ">"), ("über", ">"), ("mehr als", ">"),
               ("around", "~"), ("about", "~"), ("approx.", "~"), ("approximately", "~"), ("rund", "~"), ("etwa", "~"), ("ca.", "~"), ("circa", "~"), ("up to", "≤"), ("bis zu", "≤"))


def _kpi_value(value: str, unit: str, label: str) -> tuple[str, str, str]:
    """A key figure is a short number: "at least 60" becomes "≥ 60"; a unit that is really a description ("150 kW charging points") goes in front of the label,
    so nothing is cut off in the middle of a word."""
    low = value.lower()
    for word, sym in _QUALIFIERS:
        if low.startswith(word + " "):
            value = f"{sym} {value[len(word) + 1:].strip()}"
            break
    if len(value) > 14:
        m = re.match(r"^(\S{1,8}\s*[\d.,]+\S*)\s+(.+)$", value)  # "~ 60 charging points": figure first, the rest is the unit
        if m:
            value, unit = m.group(1), f"{m.group(2)} {unit}".strip()
        else:
            value = value[:14]
    if len(unit) > 12:
        label = f"{unit}: {label}" if label else unit
        unit = ""
    return value, unit, label[:100]


PLACE = re.compile(r"r\d{1,2}")


def blocks_sig(blocks: list[dict]) -> str:
    """A fingerprint of the blocks of a slide: the per-place texts (`fills`) belong to exactly these blocks and are ignored as soon as somebody changes them."""
    return hashlib.sha1(json.dumps(blocks, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _fills(raw) -> dict[str, list[dict]]:
    """The text of each place of a template slide, from the writer (list of {place, items}) or from a stored spec (dict): only valid place ids, only text items."""
    if isinstance(raw, list):
        raw = {x.get("place"): x.get("items") for x in raw if isinstance(x, dict)}
    out: dict[str, list[dict]] = {}
    for k, items in (raw or {}).items():
        if not isinstance(k, str) or not PLACE.fullmatch(k):
            continue
        clean = []
        for i in items or []:
            t = _s(i.get("text") if isinstance(i, dict) else i, 400)
            if t:
                clean.append({"text": t, "level": 1 if isinstance(i, dict) and i.get("level") == 1 else 0, **({"emphasis": True} if isinstance(i, dict) and i.get("emphasis") else {}),
                              "claim_ids": _ids(i.get("claim_ids")) if isinstance(i, dict) else []})
        if clean:
            out[k] = clean[:10]
    return out


def fills_valid(spec: dict) -> bool:
    return bool(spec.get("fills")) and spec.get("fills_sig") == blocks_sig(spec.get("blocks") or [])


def normalise(spec: dict, lang: str = "de") -> tuple[dict, list[str]]:
    """A valid slide from any input. Returns (spec, warnings); warnings name what was cut or does not fit."""
    L = layouts()
    warnings: list[str] = []
    name = spec.get("layout") if spec.get("layout") in L["layouts"] else "bullets"
    lay = L["layouts"][name]
    lim = {**L["limits"]}
    title = _s(spec.get("title"), lim["title_chars"]) or "—"
    tsize, ok = fit.title_size(title, L["title_box"]["w"], L["title_box"]["h"])
    if not ok:
        warnings.append("title: too long")
    blocks, used = [], set()
    for raw in spec.get("blocks") or []:
        slot = raw.get("slot")
        if slot not in lay["slots"] or slot in used:
            continue
        b = _block(raw, slot, lim, lay["slots"][slot], warnings)
        if b:
            blocks.append(b)
            used.add(slot)
    blocks.sort(key=lambda b: list(lay["slots"]).index(b["slot"]))
    out = {"layout": name, "kind": spec.get("kind") if spec.get("kind") in ("title", "summary", "content", "decision", "sources", "changes") else "content",
           "title": title, "title_size": tsize, "blocks": blocks, "notes": _s(spec.get("notes"), 1800), "source_line": _s(spec.get("source_line"), 400),
           "evidence": [_s(x, 320) for x in (spec.get("evidence") or [])][:40]}
    if spec.get("kind") == "title":
        out.update({"layout": "title", "subtitle": _s(spec.get("subtitle"), 200), "blocks": []})
    elif (fl := _fills(spec.get("fills"))):
        out["fills"] = fl
        out["fills_sig"] = spec.get("fills_sig") or blocks_sig(blocks)
    if (st := clean_slide_style(spec.get("style"))):
        out["style"] = st
    if spec.get("gap"):
        out["gap"] = True  # a slide of the template with nothing supported to say yet: the deck shows a marker in its place, not a made-up text
    return out, warnings


def block_numbers(b: dict) -> list[float]:
    """The numbers a block shows: what must come from the ledger."""
    out: list[float] = []
    if b["type"] == "chart":
        for s in b["chart"]["series"]:
            out += s["values"]
    elif b["type"] in ("kpis", "bullets", "table", "callout"):
        texts = []
        if b["type"] == "kpis":
            texts = [k["value"] for k in b["items"]]
        elif b["type"] == "bullets":
            texts = [i["text"] for i in b["items"]]
        elif b["type"] == "table":
            texts = [c for r in b["rows"] for c in r]
        else:
            texts = [b["text"]]
        for t in texts:
            out += parse_numbers(t)
    return out


_NUM = re.compile(r"(?<![\w.])[-+]?\d{1,3}(?:[.  ]\d{3})+(?:,\d+)?|[-+]?\d+(?:[.,]\d+)?")


def parse_numbers(text: str) -> list[float]:
    out = []
    for m in _NUM.findall(text or ""):
        t = m.replace(" ", "").replace(" ", "")
        if re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})+(,\d+)?", t):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", ".")
        try:
            out.append(float(t))
        except ValueError:
            pass
    return out


def numbers_not_in(spec: dict, allowed: list[float]) -> list[str]:
    """Numbers shown on the slide that no evidence, calculation or claim contains. Years, small counts and list numbers are not checked."""
    bad: list[str] = []
    for b in spec["blocks"]:
        for v in block_numbers(b):
            if abs(v - round(v)) < 1e-9 and (1900 <= v <= 2100 or abs(v) <= 12):
                continue
            if _is_bad([v], allowed):
                bad.append(f"{v:g}")
    for items in (spec.get("fills") or {}).values():
        for i in items:
            for v in parse_numbers(i["text"]):
                if not (abs(v - round(v)) < 1e-9 and (1900 <= v <= 2100 or abs(v) <= 12)) and _is_bad([v], allowed):
                    bad.append(f"{v:g}")
    return bad


def _is_bad(values: list[float], allowed: list[float]) -> list[str]:
    bad = []
    for v in values:
        if abs(v - round(v)) < 1e-9 and (1900 <= v <= 2100 or abs(v) <= 12):
            continue
        if not any(abs(v - a) <= 1e-6 * max(1.0, abs(a)) or (abs(a) >= 1 and abs(v - a) <= 0.0051 * (1 if abs(a) < 100 else 10) and round(a, 1) == round(v, 1)) for a in allowed):
            bad.append(f"{v:g}")
    return bad


def bad_numbers(text: str, allowed: list[float]) -> list[str]:
    """Numbers in a text (a title, a subtitle) that the ledger does not contain."""
    return _is_bad(parse_numbers(text), allowed)


def scrub(spec: dict, allowed: list[float], lang: str = "de") -> tuple[dict, list[str]]:
    """Removes what shows a number the ledger does not contain: single bullets and key figures, whole tables, charts and callouts."""
    removed: list[str] = []
    blocks = []
    for b in spec["blocks"]:
        if b["type"] == "bullets":
            keep = []
            for it in b["items"]:
                bad = _is_bad(parse_numbers(it["text"]), allowed)
                (removed.append(f"{', '.join(bad)}: {it['text'][:50]}") if bad else keep.append(it))
            if keep:
                blocks.append({**b, "items": keep})
        elif b["type"] == "kpis":
            keep = []
            for it in b["items"]:
                bad = _is_bad(parse_numbers(it["value"]), allowed)
                (removed.append(f"{', '.join(bad)}: {it['label'][:50]}") if bad else keep.append(it))
            if keep:
                blocks.append({**b, "items": keep})
        else:
            bad = _is_bad(block_numbers(b), allowed) if b["type"] in ("chart", "table", "callout") else []
            if bad:
                removed.append(f"{', '.join(bad)}: {b['type']}")
            else:
                blocks.append(b)
    fills = {}
    for k, items in (spec.get("fills") or {}).items():
        keep = []
        for it in items:
            bad = _is_bad(parse_numbers(it["text"]), allowed)
            (removed.append(f"{', '.join(bad)}: {it['text'][:50]}") if bad else keep.append(it))
        if keep:
            fills[k] = keep
    base = {**spec, "layout": _layout_for(spec.get("layout"), blocks), "blocks": blocks, "fills": fills}
    if fills_valid(spec):
        base.pop("fills_sig", None)  # the texts belong to these blocks: they are signed again for the blocks that remain
    return normalise(base)[0], removed


def _layout_for(name: str | None, blocks: list[dict]) -> str | None:
    """When scrubbing took out a table or chart, the slide must not keep a layout with an empty hole: the layout whose slots are exactly the remaining ones."""
    L = layouts()["layouts"]
    if name not in L or not blocks:
        return name
    have = {b["slot"] for b in blocks}
    if have == set(L[name]["slots"]) or have >= set(L[name]["slots"]):
        return name
    fits = [k for k, v in L.items() if set(v["slots"]) == have and k not in ("title",)]
    return fits[0] if fits else name


def claim_ids_of(spec: dict) -> list[str]:
    ids: list[str] = []
    for b in spec["blocks"]:
        if b["type"] == "bullets":
            for i in b["items"]:
                ids += i["claim_ids"]
        elif b["type"] == "kpis":
            for i in b["items"]:
                ids += i["claim_ids"]
        else:
            ids += b.get("claim_ids", [])
    for items in (spec.get("fills") or {}).values():
        for i in items:
            ids += i.get("claim_ids", [])
    return list(dict.fromkeys(ids))


def copy_spec(spec: dict) -> dict:
    return copy.deepcopy(spec)
