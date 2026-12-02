"""The checks on the finished deck of a report built inside a template, kept next to the deck and shown to the author.

Cheap checks (the file: nothing of the template lost, no prompt left, no text that cannot fit) run with every rebuild. The full check (also the rendered picture compared with the template's, and the
deck-inspector agent that looks at the slides) runs when a draft is generated and when the author asks for it. A finding never blocks anything: it is told to the author with the slide it is on.
"""
from __future__ import annotations

import base64
import json

from ..core.slides import qa, raster
from .ctx import Context

MAX_LOOK = 12


def _key(rid: str, ver: int) -> str:
    return f"reports/{rid}/qa/v{ver}.json"


def stored(ctx: Context, rid: str, ver: int) -> dict | None:
    k = _key(rid, ver)
    if not ctx.store.exists(k):
        return None
    try:
        return json.loads(ctx.store.get(k))
    except ValueError:
        return None


def check(ctx: Context, rid: str, ver: int, lang: str, template: bytes, deck: bytes, plan: dict, *, full: bool = False, mended: dict | None = None) -> dict:
    res = qa.inspect(template, deck, plan, pixels=full)
    if not full:  # keep what the last full check found about the picture, so a rebuild does not make a finding disappear without a new look
        old = stored(ctx, rid, ver) or {}
        res["issues"] += [i for i in old.get("issues", []) if i["kind"] in ("pixels", "visual")]
        res["checked"] = sorted(set(res["checked"]) | set(old.get("checked", [])))
        res["ok"] = not res["issues"]
        res["looked"], res["repaired"], res["look"] = old.get("looked", False), old.get("repaired", []), old.get("look")
    else:
        res["looked"] = False
        if mended and mended.get("looked"):  # the look-and-repair loop already looked at every slide (and mended what it could): what it left is what the author is told
            res["issues"] += [{"kind": "visual", "slide": i["n"], "message": i["message"], "what": i["kind"]} for i in mended.get("left", [])]
            res["checked"].append("visual")
            res["looked"] = True
        elif raster.available() and mended is None:  # (the loop tried already when `mended` is given: without a vision model nothing more can be seen)
            pics = raster.pngs(deck, 60)[:MAX_LOOK]
            for b in range(0, len(pics), 6):  # the agent takes six slides at a time
                slides = [{"n": b + i + 1, "image": "data:image/png;base64," + base64.b64encode(p).decode(), "places": [], "heading": ""} for i, p in enumerate(pics[b:b + 6])]
                try:
                    env = ctx.runner.run_env("deck-inspector", {"lang": lang, "slides": slides}, report_id=rid)
                except Exception:  # noqa: BLE001  the checks on the file stand without it
                    break
                if env.get("mode") != "llm":  # without a vision model nothing was looked at
                    break
                res["issues"] += [{"kind": "visual", "slide": i["slide"], "message": i["message"], "what": i.get("kind", "other")} for i in env["output"].get("issues", [])]
                res["looked"] = True
            if res["looked"]:
                res["checked"].append("visual")
        res["ok"] = not res["issues"]
        res["score"] = max(0.0, round(1.0 - 0.1 * len(res["issues"]), 2))
        res["repaired"] = (mended or {}).get("fixed", [])[:40]
        why = None if res["looked"] else ((mended or {}).get("why_not") or ("renderer" if not raster.available() else "model"))
        res["look"] = {"ran": bool(res["looked"]), "why_not": why, "fix": [] if res["looked"] else raster.diagnose()["fix"] if why == "renderer" else []}
    ctx.store.put(_key(rid, ver), json.dumps(res, ensure_ascii=False).encode())
    return res
