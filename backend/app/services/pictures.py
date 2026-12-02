"""Pictures the author chose, placed on the slides of their section, and taken away again when the author removes them.

The author clicks "use" for a picture and names a section (or leaves it to the system). `sync` then makes the slides of that section show what the author wants:
  1. options   code     where the picture could go: next to the text of an existing slide (only layouts into which the text still fits) or on a slide of its own
  2. choice    agent    the picture-placer picks one option per picture, the crop and the caption (and for a slide of its own: title and claims)
  3. apply     code     the layout changes, text and figures move unchanged, the slide is fitted again, the PowerPoint file is rebuilt
Taking a picture away undoes it: a slide made for the picture goes, a slide that shared its space with text gets its text layout back.
"""
from __future__ import annotations

import copy

from ..core.parsers import thumbnail_data_url
from ..core.slides import normalise, pictures as pic_code, scrub
from ..core.slides.spec import bad_numbers
from ..models import Asset, Slide, Source
from . import assets as assets_svc
from .ctx import Context, current_claims, draft_of, get_report, log_event, outline
from .numbers import allowed_numbers
from .slides import LOCKED_KINDS, Ledger, _apply, _push, build_deck_file, finish, insert_after, ordered

BESIDE = ("image-text", "text-image", "image-narrow", "image-wide")
OWN = ("image-full", "image-wide", "image-text", "text-image", "image-narrow", "image-callout")
SIDE = {"image-text": "left", "text-image": "right", "image-narrow": "left", "image-wide": "top", "image-callout": "left", "image-full": "full"}
NO_IMAGE_LAYOUT = {"bullets": "bullets", "callout": "text-callout"}


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


def _image_blocks(spec: dict) -> list[dict]:
    return [b for b in (spec or {}).get("blocks", []) if b.get("type") == "image"]


def _fits(spec: dict, layout: str, lang: str) -> bool:
    """The text of a slide moved into a layout with a picture: does it still fit its box, every bullet kept?"""
    bullets = [b for b in spec["blocks"] if b["type"] == "bullets"]
    if len(bullets) != 1 or len(spec["blocks"]) != 1:
        return False
    trial = {**spec, "layout": layout, "blocks": [{**bullets[0], "slot": "bullets"}, {"slot": "image", "type": "image", "asset_id": "x"}]}
    new, warnings = normalise(trial, lang)
    got = next((b for b in new["blocks"] if b["type"] == "bullets"), None)
    return not warnings and bool(got) and len(got["items"]) == len(bullets[0]["items"])


# --------------------------------------------------------------------------- take away
def _remove(ctx: Context, rid: str, asset_ids: set[str]) -> list[dict]:
    """The pictures `asset_ids` come off every slide that shows them."""
    out: list[dict] = []
    with ctx.db.session() as s:
        r = get_report(s, rid)
        lang, ver = r.lang, r.version_no
        led = Ledger(s, rid, ver)
        for x in ordered(s, rid, ver):
            if x.kind in LOCKED_KINDS or not x.spec:
                continue
            gone = [b for b in _image_blocks(x.spec) if b["asset_id"] in asset_ids]
            if not gone:
                continue
            rest = [b for b in x.spec["blocks"] if b not in gone]
            if (x.meta or {}).get("picture") == "new" or not rest:
                s.flush()
                out.append({"asset_id": gone[0]["asset_id"], "slide": x.title, "action": "slide_removed"})
                s.delete(x)
                continue
            kinds = [b["type"] for b in rest]
            layout = "text-callout" if kinds == ["bullets", "callout"] else "bullets"
            for b in rest:
                if b["type"] == "bullets":
                    b["slot"] = "bullets"
                elif b["type"] == "callout":
                    b["slot"] = "callout"
            new, _ = finish(led, {**x.spec, "layout": layout, "blocks": rest}, lang)
            _push(x)
            _apply(x, new)
            x.meta = None
            out.append({"asset_id": gone[0]["asset_id"], "slide": x.title, "action": "picture_removed"})
        s.flush()
        for sec in {x.section_key for x in s.query(Slide).filter_by(report_id=rid, version_no=ver).all()}:  # close the gaps in the positions
            rows = sorted([x for x in s.query(Slide).filter_by(report_id=rid, version_no=ver, section_key=sec).all()], key=lambda y: y.position)
            for i, y in enumerate(rows):
                y.position = i
    return out


# --------------------------------------------------------------------------- options and placement
# a figure that is read for its writing is not squeezed next to text: how much of the slide it needs depends on how fine it is (code: pictures.character), not on any template
def _layouts_for(pic: dict) -> tuple[tuple, tuple]:
    """(layouts beside text, layouts on a slide of its own) that show this picture large enough to read it."""
    need = pic.get("needs", "any")
    if need == "full":
        return (), ("image-full", "image-wide")  # a dense plan or timeline: the whole slide (or the full width)
    if need == "large":
        return ("image-wide",), ("image-full", "image-wide", "image-callout")
    return BESIDE, OWN


def _options(slides: list[dict], pic: dict, lang: str, last_id: str | None) -> list[dict]:
    opts: list[dict] = []
    n = 0
    beside, own = _layouts_for(pic)
    for sl in slides:
        if sl["pictures"]:
            continue
        for layout in beside:
            if _fits(sl["spec"], layout, lang):
                n += 1
                opts.append({"option": f"o{n}", "action": "beside_text", "slide_id": sl["id"], "layout": layout, "side": SIDE[layout]})
    for layout in own:
        n += 1
        opts.append({"option": f"o{n}", "action": "new_slide", "after_slide_id": last_id, "layout": layout, "side": SIDE[layout]})
    return opts


def sync(ctx: Context, rid: str, keys: list[str] | None = None) -> dict:
    """Makes the slides show exactly the pictures the author wants for `keys` (all sections when None). Returns what was placed and what was taken away."""
    result = {"placed": [], "removed": [], "notes": []}
    with ctx.db.session() as s:
        r = get_report(s, rid)
        ver, lang = r.version_no, r.lang
        if not s.query(Slide).filter_by(report_id=rid, version_no=ver).count():
            return result  # no draft yet: the choice is used when the slides are written
        secs = [o for o in outline(s, rid)]
        wanted: dict[str, set[str]] = {o.key: {a.id for a in assets_svc.slide_assets(s, rid, o.key) if a.kind == "image"} for o in secs}  # may stay on the slides
        pinned: dict[str, set[str]] = {o.key: {a.id for a in assets_svc.slide_assets(s, rid, o.key) if a.kind == "image" and a.user_choice == "use"} for o in secs}  # must be on them
        shown: dict[str, set[str]] = {}
        for x in ordered(s, rid, ver):
            for b in _image_blocks(x.spec or {}):
                shown.setdefault(x.section_key, set()).add(b["asset_id"])
    # 1. what comes off: shown on a slide of a section that does not want it any more (or at all)
    off: set[str] = set()
    for key, ids in shown.items():
        if key.startswith("_"):
            continue
        off |= {i for i in ids if i not in wanted.get(key, set())}
    if off:
        result["removed"] = _remove(ctx, rid, off)
    # 2. what goes on, section by section
    todo = [o for o in secs if (not keys or o.key in keys) and (pinned[o.key] - shown.get(o.key, set()))]
    for o in todo:
        try:
            result["placed"] += _place_section(ctx, rid, o.key, o.title, sorted(pinned[o.key] - shown.get(o.key, set())), lang)
        except Exception as e:  # noqa: BLE001  one section failing must not lose the others
            result["notes"].append(f"{o.title}: {e.__class__.__name__}: {e}"[:240])
    if result["placed"] or result["removed"]:
        build_deck_file(ctx, rid)
        with ctx.db.session() as s:
            log_event(s, rid, "pictures_synced", placed=len(result["placed"]), removed=len(result["removed"]))
    return result


def _place_section(ctx: Context, rid: str, key: str, title: str, asset_ids: list[str], lang: str) -> list[dict]:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        ver = r.version_no
        rows = [x for x in ordered(s, rid, ver) if x.section_key == key and x.kind not in LOCKED_KINDS and x.spec]
        approved = current_claims(s, rid, ver, key, ("approved",))
        d = draft_of(s, rid, key, ver)
        slides = [{"id": x.id, "index": i + 1, "title": x.title, "layout": x.layout, "spec": copy.deepcopy(x.spec), "user_edited": x.user_edited,
                   "pictures": [b["asset_id"] for b in _image_blocks(x.spec)]} for i, x in enumerate(ordered(s, rid, ver)) if x.id in {y.id for y in rows}]
        srcs = {z.id: z.title for z in s.query(Source).filter_by(report_id=rid).all()}
        pics = []
        for aid in asset_ids:
            a = s.get(Asset, aid)
            if not a or not a.key:
                continue
            data = ctx.store.get(a.key)
            w, h = (a.width or 0, a.height or 0)
            if not (w and h):
                w, h = pic_code.size_of(data) or (0, 0)
            ch = pic_code.character(data)
            needs = "any" if ch["kind"] == "photo" else {"low": "any", "medium": "large", "high": "full"}[ch["detail"]]
            pics.append({"asset_id": a.id, "kind": ch["kind"], "detail": ch["detail"], "needs": needs, "caption": a.caption or "", "description": a.description or "", "role": a.role or "", "source": srcs.get(a.source_id, ""), "width": w, "height": h,
                         "aspect": round(w / h, 3) if w and h else 0.0, "pinned": a.user_choice == "use", "suggested_crop": pic_code.margin_crop(data), "image": thumbnail_data_url(data, 800) or ""})
        led = Ledger(s, rid, ver)
        allowed = allowed_numbers(approved, led.ev, led.calcs)
        claims = {c.id: c.text for c in approved}
        headline = d.headline if d else ""
        topic = r.topic or r.title
    if not pics:
        return []  # a section without slides still gets its picture: on a slide of its own
    last_id = slides[-1]["id"] if slides else None
    for p in pics:
        p["options"] = _options(slides, p, lang, last_id)
    env = ctx.runner.run_env("picture-placer", {"lang": lang, "topic": topic, "section_key": key, "section_title": title, "headline": headline,
                                                 "slides": [{"id": x["id"], "index": x["index"], "title": x["title"], "layout": x["layout"] or "", "user_edited": x["user_edited"],
                                                             "bullets": sum(len(b.get("items", [])) for b in x["spec"]["blocks"] if b["type"] == "bullets")} for x in slides],
                                                 "claims": [{"id": k, "text": v} for k, v in claims.items()][:60], "pictures": pics}, report_id=rid)
    placed: list[dict] = []
    by_asset = {p["asset_id"]: p for p in pics}
    for pl in env["output"]["placements"]:
        opt = next((o for p in pics for o in p["options"] if p["asset_id"] == pl["asset_id"] and o["option"] == pl["option"]), None)
        if not opt:
            continue
        crop = pl.get("crop") or None
        with ctx.db.session() as s:
            r = get_report(s, rid)
            ver = r.version_no
            led = Ledger(s, rid, ver)
            caption = (pl.get("caption") or by_asset[pl["asset_id"]]["caption"] or "")[:160]
            image = {"slot": "image", "type": "image", "asset_id": pl["asset_id"], "caption": caption}
            if crop:
                image["crop"] = crop
            if opt["action"] == "beside_text":
                x = s.get(Slide, opt["slide_id"])
                if not x or not x.spec:
                    continue
                bullets = next(b for b in x.spec["blocks"] if b["type"] == "bullets")
                spec = {**x.spec, "layout": opt["layout"], "blocks": [{**bullets, "slot": "bullets"}, image]}
                new, _ = finish(led, spec, lang)
                _push(x)
                _apply(x, new)
                x.meta = {"picture": "beside", "asset": pl["asset_id"]}
                placed.append({"asset_id": pl["asset_id"], "slide_id": x.id, "action": "beside_text", "layout": opt["layout"], "title": x.title, "section_key": key, "reason": pl.get("reason", "")})
            else:
                ids = [c for c in pl.get("claim_ids", []) if c in claims][:3]
                ttl = (pl.get("title") or (f"{title}: {caption}" if caption else title)).strip()  # never just the picture's own description
                if bad_numbers(ttl, allowed):
                    ttl = title
                blocks = [image]
                if opt["layout"] == "image-callout" and ids:
                    blocks.append({"slot": "callout", "type": "callout", "title": "", "text": claims[ids[0]], "tone": "info", "claim_ids": ids[:1]})
                elif opt["layout"] != "image-full" and ids:
                    blocks.append({"slot": "bullets", "type": "bullets", "items": [{"text": claims[c], "claim_ids": [c]} for c in ids]})
                spec = {"layout": opt["layout"], "kind": "content", "title": ttl, "blocks": blocks, "notes": ""}
                spec, _ = finish(led, spec, lang)
                spec, _ = scrub(spec, allowed, lang)
                spec, _ = finish(led, spec, lang)
                rows = [y for y in ordered(s, rid, ver) if y.section_key == key and y.kind not in LOCKED_KINDS]
                after = rows[-1].id if rows else None
                row = insert_after(s, rid, ver, after, spec, section_key=key)
                row.meta = {"picture": "new", "asset": pl["asset_id"]}
                placed.append({"asset_id": pl["asset_id"], "slide_id": row.id, "action": "new_slide", "layout": opt["layout"], "title": ttl, "section_key": key, "reason": pl.get("reason", "")})
    return placed


def where(ctx: Context, rid: str) -> dict[str, dict]:
    """asset id -> {slide_id, index, title} for the pictures that are on a slide now."""
    out: dict[str, dict] = {}
    with ctx.db.session() as s:
        r = get_report(s, rid)
        for i, x in enumerate(ordered(s, rid, r.version_no)):
            for b in _image_blocks(x.spec or {}):
                out.setdefault(b["asset_id"], {"slide_id": x.id, "index": i + 1, "title": x.title})
    return out
