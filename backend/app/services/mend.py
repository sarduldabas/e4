"""The look-and-repair loop: a deck is looked at and mended before the author sees it.

Build -> (checks of the file + the pictures of every slide, next to the template slide it was made from, judged by the deck-inspector) -> typed repairs of the shapes at fault (patch.py;
the deck-repairer where a rule is not enough) -> build/look again. At most ROUNDS rounds; a round that does not make it better is undone, so the author sees the best version there was.
What was done is kept as patches next to the report, so a deck built again (an edit, a restart) gets the same repairs: a patch whose shape has other text by then is dropped and the slide
is looked at again. The format is the loop's job; the author's review is for the content.
"""
from __future__ import annotations

import base64
import json
import re

from ..core.slides import patch, raster
from .ctx import Context

ROUNDS = 3
BATCH = 4
DPI = 90
MAX_SLIDES = 60


def _key(rid: str, ver: int) -> str:
    return f"reports/{rid}/patches/v{ver}.json"


def stored(ctx: Context, rid: str, ver: int) -> list[dict]:
    k = _key(rid, ver)
    if not ctx.store.exists(k):
        return []
    try:
        return json.loads(ctx.store.get(k))
    except ValueError:
        return []


def _rebase(kept: list[dict], new: list[dict]) -> list[dict]:
    """Operations found on an already mended deck carry the signature of the text of the first operation on the same shape: all are compared with the deck as it is built."""
    first = {(o["slide"], o.get("shape")): o.get("sig") for o in kept if o.get("sig")}
    out = []
    for o in new:
        k = (o["slide"], o.get("shape"))
        out.append({**o, "sig": first[k]} if k in first and o.get("sig") else o)
    return out


def _data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _template_pictures(ctx: Context, tpl: bytes) -> list[bytes]:
    dg = raster.digest(tpl)
    meta = f"previews/tpl/{dg}/n.json"
    if ctx.store.exists(meta):
        n = json.loads(ctx.store.get(meta))["n"]
        return [ctx.store.get(f"previews/tpl/{dg}/{i}.png") for i in range(1, n + 1)]
    pics = raster.pngs(tpl, DPI)
    for i, p in enumerate(pics, 1):
        ctx.store.put(f"previews/tpl/{dg}/{i}.png", p)
    ctx.store.put(meta, json.dumps({"n": len(pics)}).encode())
    return pics


def _look(ctx: Context, rid: str, lang: str, tpl: bytes, data: bytes, plan: dict, only: set[str] | None, tpl_pics: list[bytes]) -> tuple[list[dict], bool, list[bytes]]:
    """Issues the inspector sees: [{n, tag, shape, kind, message}], whether it looked, the pictures of the deck."""
    pics = raster.pngs(data, DPI)[:MAX_SLIDES]
    inv = patch.inventory(data, tpl, plan)
    if not pics or len(pics) != len(inv):
        return [], False, pics
    todo = [i for i in inv if only is None or i["tag"] in only]
    issues: list[dict] = []
    looked = False
    for b in range(0, len(todo), BATCH):
        part = todo[b:b + BATCH]
        slides = []
        for i in part:
            fn = patch._frame_n(i["tag"])
            f = plan["frames"][fn - 1] if fn and fn <= len(plan["frames"]) else None
            slides.append({"n": i["n"], "tag": i["tag"], "heading": (f or {}).get("title") or "", "places": [(r.get("prompt") or "")[:60] for r in (f or {}).get("regions", [])][:8],
                           "image": _data_url(pics[i["n"] - 1]), "template_image": _data_url(tpl_pics[fn - 1]) if f and fn - 1 < len(tpl_pics) else "", "shapes": i["shapes"]})
        try:
            env = ctx.runner.run_env("deck-inspector", {"lang": lang, "slides": slides}, report_id=rid)
        except Exception:  # noqa: BLE001  a failing call costs the look at these slides, not the deck
            continue
        if env.get("mode") != "llm":
            return [], False, pics
        looked = True
        tags = {i["n"]: i["tag"] for i in part}
        for x in env["output"].get("issues", []):
            issues.append({"n": x["slide"], "tag": tags.get(x["slide"], ""), "shape": x.get("shape"), "kind": x.get("kind", "other"), "message": x["message"]})
    return issues, looked, pics


def _ops_for(ctx: Context, rid: str, lang: str, tpl: bytes, data: bytes, plan: dict, issues: list[dict], pics: list[bytes], tpl_pics: list[bytes], note: str = "") -> list[dict]:
    """What mends the issues: a rule where there is one, the deck-repairer for the rest."""
    from pptx import Presentation
    import io

    prs = Presentation(io.BytesIO(data))
    by_tag = {patch.tag(s): s for s in prs.slides}
    inv = {i["tag"]: i for i in patch.inventory(data, tpl, plan)}
    ops: list[dict] = []
    open_by_slide: dict[str, list[dict]] = {}
    for x in issues:
        sl = by_tag.get(x["tag"])
        sh = patch._shape(sl, x["shape"]) if sl is not None and x.get("shape") is not None else None
        base = {"slide": x["tag"], "shape": x.get("shape"), "sig": patch.sig(x["tag"], int(x["shape"]), sh.text_frame.text if sh is not None and sh.has_text_frame else "") if sh is not None else None}
        k = x["kind"]
        if k in ("overflow", "cut_off") and sh is not None and sh.has_text_frame:
            ops += patch.fit_ops(sl, sh, force=True)
        elif k in ("prompt_left", "text_in_box") and sh is not None:
            ops.append({**base, "op": "clear"})
        elif k == "too_small" and sh is not None and sh.has_text_frame:
            ops.append({**base, "op": "set_size", "pt": max(patch.FLOOR_PT, round((patch._pt(sh) or 12) + 2))})
        elif k == "duplicate":
            ops.append({"op": "delete_slide", "slide": x["tag"]})
        else:
            open_by_slide.setdefault(x["tag"], []).append(x)
    for t, xs in open_by_slide.items():  # overlap, misaligned, empty place, mismatch, other: a model decides
        i = inv.get(t)
        if not i:
            continue
        fn = patch._frame_n(t)
        try:
            env = ctx.runner.run_env("deck-repairer", {"lang": lang, "n": i["n"], "tag": t, "image": _data_url(pics[i["n"] - 1]) if i["n"] - 1 < len(pics) else "",
                                                       "template_image": _data_url(tpl_pics[fn - 1]) if fn and fn - 1 < len(tpl_pics) else "", "shapes": i["shapes"], "note": note,
                                                       "issues": [{"shape": x.get("shape"), "kind": x["kind"], "message": x["message"]} for x in xs][:12]}, report_id=rid)
        except Exception:  # noqa: BLE001
            continue
        sl = by_tag.get(t)
        for o in env["output"].get("ops", []):
            op = {k2: v for k2, v in o.items() if v not in (None, "", [], 0)} | {"op": o["op"], "slide": t}
            sh = patch._shape(sl, o.get("shape")) if sl is not None and o.get("shape") is not None else None
            if sh is not None:
                op["shape"] = int(sh.shape_id)
                op["sig"] = patch.sig(t, int(sh.shape_id), sh.text_frame.text if sh.has_text_frame else "")
            ops.append(op)
    return [o for o in ops if o.get("op")]


def run(ctx: Context, rid: str, ver: int, lang: str, tpl: bytes, data: bytes, plan: dict, *, look: bool) -> tuple[bytes, dict]:
    """The deck mended: (file, {looked, rounds, fixed: [messages], left: [issues]}). Without `look` only the stored patches and the checks of the file are done (cheap, on every rebuild)."""
    kept, bad = [], []
    data, done, bad = patch.apply(data, tpl, plan, stored(ctx, rid, ver))
    kept = list(done)
    fixed: list[str] = []
    for _ in range(3):  # what the file itself shows
        found = patch.scan(data, tpl, plan)
        new = _rebase(kept, [op for f in found for op in f["fix"]])
        if not new:
            break
        data2, d2, _bad = patch.apply(data, tpl, plan, new)
        if not d2:
            break
        data, kept = data2, kept + d2
        fixed += [f["message"] for f in found]
    rep = {"looked": False, "rounds": 0, "fixed": fixed, "left": [], "why_not": None}
    if look and not raster.available():
        rep["why_not"] = "renderer"  # nothing can be drawn here: the vision check and the repair loop cannot run (and the author must be told why)
    if look and raster.available():
        try:
            tpl_pics = _template_pictures(ctx, tpl)
            issues, looked, pics = _look(ctx, rid, lang, tpl, data, plan, None, tpl_pics)
            rep["looked"] = looked
            if not looked:
                rep["why_not"] = "model"  # slides were drawn, but no vision model looked at them
            best = (len(issues), data, list(kept), list(fixed), issues)
            for rnd in range(ROUNDS if looked else 0):
                if not issues:
                    break
                rep["rounds"] = rnd + 1
                new = _rebase(kept, _ops_for(ctx, rid, lang, tpl, data, plan, issues, pics, tpl_pics, note=f"round {rnd + 1}"))
                data2, d2, _bad = patch.apply(data, tpl, plan, new)
                if not d2:
                    break
                touched = {o["slide"] for o in d2}
                issues2, looked2, pics2 = _look(ctx, rid, lang, tpl, data2, plan, None, tpl_pics)
                if not looked2 or len(issues2) >= len(issues):  # not better: the version before stays
                    break
                data, kept, issues, pics = data2, kept + d2, issues2, pics2
                fixed += [f"{o['op']} on {o['slide']}" for o in d2]
                best = (len(issues), data, list(kept), list(fixed), issues)
                if not touched:
                    break
            _, data, kept, fixed, issues = best
            rep["fixed"], rep["left"] = fixed, issues
        except Exception as e:  # noqa: BLE001  the loop must never cost the author the deck
            rep["why_not"] = f"error: {e.__class__.__name__}: {str(e)[:160]}"
    ctx.store.put(_key(rid, ver), json.dumps(kept, ensure_ascii=False).encode())
    return data, rep
