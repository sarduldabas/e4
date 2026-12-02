"""The deck as data: every slide is one spec (core/slides). The web page shows it, the PowerPoint file is built from it, edits change it."""
from __future__ import annotations

import copy
import json
import re

from ..core.slides import qa, raster
from ..core.slides.view import of as template_view
from ..core.slides import build_frames_pptx, build_pptx, claim_ids_of, clean_style, merge, normalise, numbers_not_in, pack_plan, parse_numbers, scrub, theme_of
from ..core.slides.spec import bad_numbers, block_numbers
from . import assets as assets_svc, deckqa, frameplan, mend
from ..models import Asset, Calculation, Claim, Deck, DeckSnapshot, Evidence, FileRow, Flag, Report, SectionDraft, Slide, Source
from .ctx import Context, NotFound, StateError, current_claims, draft_of, get_report, log_event, outline, require_state
from .numbers import allowed_numbers, section_numbers

SYSTEM_ORDER = {"_title": -3, "_summary": -2, "_decision": 10**6, "_sources": 10**6 + 1, "_changes": 10**6 + 2}
LOCKED_KINDS = ("sources", "changes")
HISTORY = 20


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


def order_map(s, rid: str) -> dict[str, int]:
    rows = outline(s, rid)
    if any(o.frame for o in rows):  # the report is built on the slides of the template: the deck follows their order
        frames = (get_report(s, rid).outline_info or {}).get("frames")
        if frames:
            return frameplan.order_positions(frames, rows)
    return {**{o.key: o.position for o in rows}, **SYSTEM_ORDER}


def ordered(s, rid: str, ver: int) -> list[Slide]:
    om = order_map(s, rid)
    rows = [x for x in s.query(Slide).filter_by(report_id=rid, version_no=ver).all() if x.section_key in om]
    rows.sort(key=lambda x: (om[x.section_key], x.position))
    return rows


def legacy(spec: dict) -> tuple[list[dict], dict | None, list[str]]:
    """The older flat fields of a slide (bullets, chart, asset ids), derived from its spec."""
    bullets, chart, assets = [], None, []
    for b in spec["blocks"]:
        if b["type"] == "bullets":
            bullets += [{"text": i["text"], "claim_ids": i["claim_ids"]} for i in b["items"]]
        elif b["type"] == "chart" and chart is None:
            c = b["chart"]
            chart = {"type": c["type"], "title": c["title"], "unit": c["unit"], "labels": c["labels"], "values": c["series"][0]["values"]}
        elif b["type"] == "image":
            assets.append(b["asset_id"])
    return bullets, chart, assets


class Ledger:
    """Claims, evidence and sources of one version, loaded once: used to write source lines and to check numbers."""

    def __init__(self, s, rid: str, ver: int):
        self.claims = {c.id: c for c in s.query(Claim).filter_by(report_id=rid, version_no=ver).all()}
        self.ev = {e.id: e for e in s.query(Evidence).filter_by(report_id=rid).all()}
        self.srcs = {x.id: x for x in s.query(Source).filter_by(report_id=rid).all()}
        self.calcs = {k.id: k for k in s.query(Calculation).filter_by(report_id=rid, version_no=ver).all()}

    def label(self, e: Evidence, lang: str) -> str:
        if e.origin == "user":
            return _t(lang, "Angabe des Autors", "Author's input")
        return self.srcs[e.source_id].title if e.source_id in self.srcs else ""

    def refs(self, claim_ids: list[str], lang: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for cid in claim_ids:
            c = self.claims.get(cid)
            for eid in (c.evidence_ids if c else []):
                e = self.ev.get(eid)
                if e:
                    r = (self.label(e, lang), e.locator or "")
                    if r[0] and r not in out:
                        out.append(r)
        return out

    def evidence_lines(self, claim_ids: list[str], lang: str) -> list[str]:
        lines: list[str] = []
        for cid in claim_ids:
            c = self.claims.get(cid)
            for eid in (c.evidence_ids if c else [])[:3]:
                e = self.ev.get(eid)
                if e:
                    lab = self.label(e, lang)
                    lines.append(f"- {e.statement} [{lab}{', ' + e.locator if e.locator else ''}]")
        return list(dict.fromkeys(lines))


def finish(led: Ledger, spec: dict, lang: str, *, keep_notes: bool = True) -> tuple[dict, list[str]]:
    """Normalises a spec and writes its source line and evidence list from the claims it cites."""
    spec, warnings = normalise(spec, lang)
    ids = claim_ids_of(spec)
    refs = led.refs(ids, lang)
    spec["source_line"] = (_t(lang, "Quellen: ", "Sources: ") + "; ".join(f"{a}{' (' + b + ')' if b else ''}" for a, b in refs[:3]) + (" …" if len(refs) > 3 else ""))[:400] if refs else ""
    spec["evidence"] = led.evidence_lines(ids, lang)[:40]
    return spec, warnings


def put(s, rid: str, ver: int, section_key: str, position: int, spec: dict, *, user_edited: bool = False) -> Slide:
    bullets, chart, assets = legacy(spec)
    row = Slide(report_id=rid, version_no=ver, section_key=section_key, position=position, title=spec["title"][:300], bullets=bullets, chart=chart, asset_ids=assets,
                notes=spec.get("notes", ""), layout=spec["layout"], spec=spec, kind=spec.get("kind", "content"), history=[], user_edited=user_edited)
    s.add(row)
    return row


def refresh_system_slides(ctx: Context, rid: str) -> None:
    """Title and sources slides follow the content: recomputed whenever slides are generated or edited."""
    want_sources = frameplan.system_wanted(ctx, rid)["_sources"]  # a template deck without a sources slide gets none
    with ctx.db.session() as s:
        r = get_report(s, rid)
        ver, lang = r.version_no, r.lang
        led = Ledger(s, rid, ver)
        body = [x for x in ordered(s, rid, ver) if x.section_key not in SYSTEM_ORDER or x.section_key in ("_summary", "_decision")]
        used: dict[str, set[str]] = {}
        for x in body:
            for label, loc in led.refs(claim_ids_of(x.spec or {"blocks": []}), lang):
                used.setdefault(label, set()).add(loc)
        def upsert(key: str, spec: dict | None) -> None:
            row = s.query(Slide).filter_by(report_id=rid, version_no=ver, section_key=key).first()
            if spec is None:
                if row:
                    s.delete(row)
                return
            if row is None:
                put(s, rid, ver, key, 0, spec)
            elif not row.user_edited:  # an edited title slide is the author's
                if (row.spec or {}).get("style"):  # a look chosen for this slide stays
                    spec = {**spec, "style": row.spec["style"]}
                bullets, chart, assets = legacy(spec)
                row.spec, row.title, row.bullets, row.chart, row.asset_ids, row.layout, row.kind = spec, spec["title"][:300], bullets, chart, assets, spec["layout"], spec.get("kind", "content")

        date = ".".join(reversed(r.date.split("-"))) if lang == "de" and len(r.date) == 10 and r.date[4] == "-" else r.date
        upsert("_title", normalise({"kind": "title", "title": r.title, "subtitle": " · ".join(x for x in [r.committee, date, r.version] if x)}, lang)[0])
        rows = [[k, ", ".join(sorted(v - {""})) or "–"] for k, v in sorted(used.items())][:10]
        upsert("_sources", normalise({"kind": "sources", "layout": "table", "title": _t(lang, "Quellenverzeichnis", "Sources"), "blocks": [
            {"slot": "table", "type": "table", "header": [_t(lang, "Quelle", "Source"), _t(lang, "Fundstellen", "Locations")], "rows": rows}]}, lang)[0] if used and want_sources else None)


def packed(s, rid: str, ver: int, lang: str, rows: list[Slide], specs: list[dict]) -> tuple[list[dict], list[list[int]]]:
    """The slides as the file has them: short text slides of neighbouring sections share a page (core/slides/pack.py). Also returns the groups of slide indexes."""
    sections = [x.section_key for x in rows]
    groups = pack_plan(specs, sections)
    if all(len(g) == 1 for g in groups):
        return specs, groups
    led = Ledger(s, rid, ver)
    titles = {o.key: o.title for o in outline(s, rid)}
    out = []
    for g in groups:
        if len(g) == 1:
            out.append(specs[g[0]])
        else:
            merged, _ = finish(led, merge([specs[i] for i in g], [titles.get(sections[i], sections[i]) for i in g]), lang)
            out.append(merged)
    return out, groups



def reference_deck(s, rid: str):
    """(file row, "template" | "previous") of the PowerPoint file the deck is built inside: the template when there is one, otherwise the previous report.
    (None, "own") when neither was uploaded as a PowerPoint file: only then the deck gets its own design."""
    for role, tag in (("template", "template"), ("prior_report", "previous")):
        f = s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role == role, FileRow.kind.in_(("pptx", "potx"))).order_by(FileRow.created_at.desc()).first()
        if f:
            return f, tag
    return None, "own"


def deck_specs(ctx: Context, rid: str) -> tuple[list[dict], dict[str, bytes], bytes | None, str]:
    """(specs in order, image bytes by asset id, template bytes, language): everything the PowerPoint file is built from."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        lang = r.lang
        rows = ordered(s, rid, r.version_no)
        specs = [normalise(x.spec, lang)[0] if x.spec else normalise({"layout": "bullets", "title": x.title, "blocks": [{"slot": "bullets", "type": "bullets", "items": x.bullets}]}, lang)[0] for x in rows]
        specs, _ = packed(s, rid, r.version_no, lang, rows, specs)
        assets = {a.id: a for a in s.query(Asset).filter_by(report_id=rid).all()}
        images = {}
        for sp in specs:
            for b in sp["blocks"]:
                a = assets.get(b.get("asset_id")) if b["type"] == "image" else None
                if a and a.key:
                    images[a.id] = ctx.store.get(a.key)
        tpl, _ = reference_deck(s, rid)
        tpl_bytes = ctx.store.get(tpl.key) if tpl else None
    return specs, images, tpl_bytes, lang


def frame_inputs(ctx: Context, rid: str, plan: dict) -> tuple[dict[int, list[dict]], dict | None, list[tuple[int | None, dict]], dict[str, bytes], bytes, str, int]:
    """What the template deck is filled with: the slide specs of each frame, the cover, the additional slides (with the frame they follow), pictures, the template, the language."""
    wanted = frameplan.system_wanted(ctx, rid)
    with ctx.db.session() as s:
        r = get_report(s, rid)
        lang = r.lang
        rows = ordered(s, rid, r.version_no)
        specs = [normalise(x.spec, lang)[0] if x.spec else normalise({"layout": "bullets", "title": x.title, "blocks": [{"slot": "bullets", "type": "bullets", "items": x.bullets}]}, lang)[0] for x in rows]
        secs = sorted(outline(s, rid), key=lambda o: o.position)
        fmap = {o.key: int(o.frame["n"]) for o in secs if o.frame}
        anchor: dict[str, int | None] = {}
        prev: int | None = None
        for o in secs:
            if o.frame:
                prev = int(o.frame["n"])
            else:
                anchor[o.key] = prev
        sysf = frameplan.system_frames(plan)
        first_c, last_c = (min(fmap.values()), max(fmap.values())) if fmap else (None, None)
        groups: dict[int, list[dict]] = {}
        cover, extras = None, []
        for x, sp in zip(rows, specs):
            k = x.section_key
            if k == "_title":
                cover = sp
            elif k in fmap:
                if not sp.get("gap") or x.user_edited:  # no content for this slide of the template: it stays as the template has it, with a marker where the text goes (until the author writes into it)
                    groups.setdefault(fmap[k], []).append(sp)
            elif k in ("_summary", "_decision", "_sources"):
                if k in sysf:
                    groups.setdefault(sysf[k], []).append(sp)
                elif wanted.get(k):
                    extras.append((None if k == "_sources" else (first_c - 1 if first_c and first_c > 1 else None) if k == "_summary" else last_c, sp))  # a slide the template does not have: behind the cover / the last section / before the thank-you slide
            elif k == "_changes":
                extras.append((None, sp))
            else:
                extras.append((anchor.get(k), sp))  # a section the author added: behind the template slide before it
        assets = {a.id: a for a in s.query(Asset).filter_by(report_id=rid).all()}
        images = {}
        for sp in specs:
            for b in sp["blocks"]:
                a = assets.get(b.get("asset_id")) if b["type"] == "image" else None
                if a and a.key:
                    images[a.id] = ctx.store.get(a.key)
        f = s.get(FileRow, plan["file"]["id"])
        tpl = ctx.store.get(f.key)
    return groups, cover, extras, images, tpl, lang, len(rows)


def deck_preview(ctx: Context, rid: str) -> dict:
    """The deck as it is now, as pictures of the finished file (one per slide, made by LibreOffice: a close view of PowerPoint, not PowerPoint itself); kept by the content of the file,
    so a deck that has not changed is not drawn again. {"available": False} where pictures cannot be made: the page then shows its own drawing."""
    if not raster.available():
        return {"available": False, "pages": 0, "digest": "", "why": "renderer", "fix": raster.diagnose()["fix"]}
    built = build_deck_file(ctx, rid)
    data = ctx.store.get(built["key"])
    dg = raster.digest(data)
    meta = f"previews/{rid}/{dg}/meta.json"
    if ctx.store.exists(meta):
        return json.loads(ctx.store.get(meta))
    pics = raster.pngs(data, 80)
    if not pics:
        return {"available": False, "pages": 0, "digest": dg}
    for i, png in enumerate(pics, 1):
        ctx.store.put(f"previews/{rid}/{dg}/{i}.png", png)
    out = {"available": True, "pages": len(pics), "digest": dg}
    ctx.store.put(meta, json.dumps(out).encode())
    return out


def deck_preview_page(ctx: Context, rid: str, digest: str, n: int) -> bytes:
    key = f"previews/{rid}/{re.sub(r'[^0-9a-f]', '', digest)[:16]}/{int(n)}.png"
    if not ctx.store.exists(key):
        raise NotFound("no preview picture")
    return ctx.store.get(key)


def _distinct(extras: list) -> list:
    """Additional slides without the ones that are the same slide twice."""
    seen, out = set(), []
    for after, sp in extras:
        k = json.dumps([after, sp.get("title"), sp.get("blocks"), sp.get("fills")], sort_keys=True, default=str)
        if k not in seen:
            seen.add(k)
            out.append((after, sp))
    return out


def qa_names(data: bytes) -> list[str]:
    from pptx import Presentation
    import io

    return [(sl._element.cSld.get("name") or "") for sl in Presentation(io.BytesIO(data)).slides]


def deck_choice(s, rid: str, rep) -> tuple[str, bool]:
    """Which tick box of the template applies ("information" / "decision"), and whether the author chose it. The author's choice wins; otherwise a decision is the answer when the brief asks for one
    or the deck has a decision slide with content; otherwise the report is for information."""
    c = (rep.outline_info or {}).get("choice")
    if c in ("information", "decision"):
        return c, True
    if (rep.decision_requested or "").strip():
        return "decision", False
    d = s.query(Slide).filter_by(report_id=rid, version_no=rep.version_no, section_key="_decision").first()
    return ("decision" if d and (d.spec or {}).get("blocks") else "information"), False


def set_choice(ctx: Context, rid: str, choice: str | None) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        info = dict(r.outline_info or {})
        if choice in ("information", "decision"):
            info["choice"] = choice
        else:
            info.pop("choice", None)
        r.outline_info = info
        return {"choice": deck_choice(s, rid, r)[0], "chosen": choice in ("information", "decision")}


def build_deck_file(ctx: Context, rid: str, full_check: bool = False) -> dict:
    refresh_system_slides(ctx, rid)
    plan = frameplan.plan_of(ctx, rid)
    if plan:  # the template's own slides are the deck: all of them stay, filled in place (core/slides/render_frames.py)
        groups, cover, extras, images, tpl, lang, count = frame_inputs(ctx, rid, plan)
        with ctx.db.session() as s:
            rep = get_report(s, rid)
            choice, _chosen = deck_choice(s, rid, rep)  # the tick box of the template that applies: "Entscheidung" when a decision is asked for or the author chose it
            topic, decision = (rep.topic or rep.title or "").strip(), (rep.decision_requested or "").strip()  # for the places "Topic:" and "Recommendation" of a slide that has nothing of its own for them
        extras = _distinct(extras)
        data = build_frames_pptx(tpl, groups, cover=cover, extras=extras, lang=lang, images=images, plan=plan, choice=choice, topic=topic, decision=decision)
        for _ in range(2):  # a finding the build can mend itself is mended before the author sees the deck: an additional slide that is a copy of another goes
            bad = {int(i["slide"]) for i in qa.structure(tpl, data, plan) if i["kind"] == "duplicate" and i.get("slide")}
            names = qa_names(data)
            drop = {int(names[i - 1].split(":x")[1]) - 1 for i in bad if i - 1 < len(names) and names[i - 1].startswith("frr:x")}
            if not drop:
                break
            extras = [e for k, e in enumerate(extras) if k not in drop]
            data = build_frames_pptx(tpl, groups, cover=cover, extras=extras, lang=lang, images=images, plan=plan, choice=choice, topic=topic, decision=decision)
        with ctx.db.session() as s:
            ver_now = get_report(s, rid).version_no
        data, fin = mend.run(ctx, rid, ver_now, lang, tpl, data, plan, look=full_check)  # mended before the author sees it: patches of earlier rounds, the file's own defects, and (on a new draft) what the pictures show
        specs = [None] * count
        count = len(qa_names(data))  # the number of slides the FILE has (copies and additional slides included), not the number of sections
        qa_args = (tpl, data, plan, lang, fin)
    else:
        specs, images, tpl, lang = deck_specs(ctx, rid)
        with ctx.db.session() as s:
            style = clean_style(get_report(s, rid).deck_style)
        data = build_pptx(specs, template=tpl, lang=lang, images=images, style=style)
        qa_args = None
    with ctx.db.session() as s:
        r = get_report(s, rid)
        ver = r.version_no
        key = f"reports/{rid}/decks/v{ver}.pptx"
        ctx.store.put(key, data)
        old = s.query(Deck).filter_by(report_id=rid, version_no=ver).first()
        changes = old.changes if old else []
        storyline = old.storyline if old else None
        if old:
            s.delete(old)
            s.flush()
        s.add(Deck(report_id=rid, version_no=ver, key=key, slide_count=count if qa_args else len(specs), changes=changes, storyline=storyline))
    if qa_args:  # a deck built inside the author's template is checked against it
        try:
            deckqa.check(ctx, rid, ver, qa_args[3], qa_args[0], qa_args[1], qa_args[2], full=full_check, mended=qa_args[4])
        except Exception:  # noqa: BLE001  a failing check must never cost the author the deck
            pass
    return {"key": key, "slides": len(specs)}


# ---------------------------------------------------------------------------------------------- reading
def _claim_view(c: Claim, led: Ledger, lang: str) -> dict:
    return {"id": c.id, "text": c.text, "status": c.status, "verdict": c.verdict, "issues": c.issues,
            "evidence": [{"id": e.id, "statement": e.statement, "quote": e.quote, "locator": e.locator, "source": led.label(e, lang), "origin": e.origin}
                         for e in (led.ev.get(i) for i in c.evidence_ids) if e][:6],
            "calculations": [{"id": k.id, "label": k.label, "formula": k.formula, "value": k.value, "unit": k.unit} for k in (led.calcs.get(i) for i in c.calc_ids) if k]}


def attention(s, rid: str, ver: int, slides: list[dict], titles: dict[str, str]) -> list[dict]:
    """What the author may want to look at: claims the verifier left out of the slides, and open flags. Nothing here blocks the download."""
    first: dict[str, str] = {}
    by_claim: dict[str, str] = {}
    for x in slides:
        first.setdefault(x["section_key"], x["id"])
        for c in x["claims"]:
            by_claim.setdefault(c["id"], x["id"])
    items: list[dict] = []
    left_out = s.query(Claim).filter_by(report_id=rid, version_no=ver, status="flagged").order_by(Claim.section_key, Claim.position).all()
    ids = {c.id for c in left_out}
    for c in left_out:
        items.append({"kind": "claim", "id": c.id, "severity": "warning", "text": c.text, "issues": c.issues, "section_key": c.section_key,
                      "section": titles.get(c.section_key, c.section_key), "slide_id": first.get(c.section_key)})
    for f in s.query(Flag).filter_by(report_id=rid, version_no=ver, status="open").order_by(Flag.created_at).all():
        if f.severity not in ("blocker", "warning") or (f.claim_id and f.claim_id in ids):
            continue
        items.append({"kind": "flag", "id": f.id, "severity": f.severity, "text": f.text, "issues": [], "origin": f.origin, "section_key": f.section_key,
                      "section": titles.get(f.section_key or "", ""), "slide_id": by_claim.get(f.claim_id or "") or first.get(f.section_key or "")})
    items.sort(key=lambda i: (i["severity"] != "blocker", i["kind"] != "claim"))
    return items


def deck_view(ctx: Context, rid: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        ver, lang = r.version_no, r.lang
        titles = {o.key: o.title for o in outline(s, rid)}
        led = Ledger(s, rid, ver)
        d = s.query(Deck).filter_by(report_id=rid, version_no=ver).first()
        tpl, basis = reference_deck(s, rid)
        rows = ordered(s, rid, ver)
        specs = [normalise(x.spec or {"layout": "bullets", "title": x.title, "blocks": [{"slot": "bullets", "type": "bullets", "items": x.bullets}]}, lang)[0] for x in rows]
        frame_mode = bool((r.outline_info or {}).get("frames")) and any(o.frame for o in outline(s, rid))
        _, groups = ([], [[i] for i in range(len(rows))]) if frame_mode else packed(s, rid, ver, lang, rows, specs)  # the template's slides are not packed together
        joins = {g[k] for g in groups for k in range(len(g) - 1)}  # a slide that shares its page with the next one in the file
        flags = s.query(Flag).filter_by(report_id=rid, version_no=ver, status="open").all()
        sys_titles = {"_title": _t(lang, "Titel", "Title"), "_summary": _t(lang, "Management Summary", "Executive summary"), "_decision": _t(lang, "Beschluss", "Decision"),
                      "_sources": _t(lang, "Quellen", "Sources")}
        tpl_bytes = ctx.store.get(tpl.key) if tpl else None
        theme = theme_of(tpl_bytes, r.deck_style)
        tv = template_view(tpl_bytes)  # what the committee's template shows around the content: the preview draws it, so it looks like the file
        if tv is not None:
            theme["view"] = {**tv.static(), "title_px": tv.title_px([sp["title"] for sp in specs if sp.get("kind") != "title" and sp.get("title")])}
        slides = []
        for n, (x, spec) in enumerate(zip(rows, specs), 1):
            ids = claim_ids_of(spec)
            slides.append({"id": x.id, "tview": tv.slide(spec) if tv is not None else None, "n": n, "section_key": x.section_key, "section": titles.get(x.section_key) or sys_titles.get(x.section_key, x.section_key),
                           "kind": x.kind, "locked": x.kind in LOCKED_KINDS, "title": x.title, "spec": spec, "bullets": x.bullets, "chart": x.chart, "notes": x.notes, "asset_ids": x.asset_ids,
                           "user_edited": x.user_edited, "can_undo": bool(x.history), "shares_with_next": (n - 1) in joins,
                           "claims": [_claim_view(led.claims[cid], led, lang) for cid in ids if cid in led.claims],
                           "attention": sum(1 for f in flags if f.claim_id in ids and f.severity in ("blocker", "warning"))})
        undo = s.query(DeckSnapshot).filter_by(report_id=rid).order_by(DeckSnapshot.created_at.desc()).first()
        return {"version": r.version, "state": r.state, "has_file": bool(d), "slides": slides, "theme": theme, "style": clean_style(r.deck_style),
                "template": tpl.name if tpl else None, "design": {"basis": basis, "name": tpl.name if tpl else None}, "attention": attention(s, rid, ver, slides, titles), "export": {"slides": (d.slide_count if frame_mode and d else len(groups)), "shared": sum(1 for g in groups if len(g) > 1)},
                "ai_undo": {"label": undo.label} if undo else None, "template_mode": frame_mode, "template_choice": dict(zip(("value", "chosen"), deck_choice(s, rid, r))) if frame_mode else None,
                "template_check": deckqa.stored(ctx, rid, ver) if frame_mode else None}


# ---------------------------------------------------------------------------------------------- editing
def _slide(s, rid: str, sid: str, ver: int) -> Slide:
    x = s.get(Slide, sid)
    if not x or x.report_id != rid or x.version_no != ver:
        raise NotFound(sid)
    return x


def _push(x: Slide) -> None:
    x.history = (list(x.history or []) + [copy.deepcopy(x.spec)])[-HISTORY:]


def _apply(x: Slide, spec: dict) -> None:
    bullets, chart, assets = legacy(spec)
    x.spec, x.title, x.bullets, x.chart, x.asset_ids, x.notes, x.layout = spec, spec["title"][:300], bullets, chart, assets, spec.get("notes", ""), spec["layout"]
    x.user_edited = True


def _number_warnings(led: Ledger, spec: dict, lang: str, extra: list[float] = ()) -> list[str]:
    allowed = allowed_numbers(list(led.claims.values()), led.ev, led.calcs) + list(extra)
    bad = numbers_not_in(spec, allowed)
    return [(_t(lang, f"Die Zahl {b} steht in keiner belegten Aussage.", f"The number {b} is not in any verified claim.")) for b in bad]


def patch_slide(ctx: Context, rid: str, sid: str, *, title: str | None = None, bullets: list[str] | None = None, spec: dict | None = None) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        x = _slide(s, rid, sid, r.version_no)
        if x.kind in LOCKED_KINDS:
            raise StateError("this slide is generated from the other slides and can not be edited")
        led = Ledger(s, rid, r.version_no)
        cur = copy.deepcopy(x.spec) if x.spec else normalise({"layout": "bullets", "title": x.title, "blocks": []}, r.lang)[0]
        new = copy.deepcopy(spec) if spec is not None else cur
        if title is not None and title.strip():
            new["title"] = title.strip()
        if bullets is not None:  # the older way: the bullets of the first text block, claim links kept by position
            blk = next((b for b in new["blocks"] if b["type"] == "bullets"), None)
            if blk is None:
                blk = {"slot": "bullets", "type": "bullets", "items": []}
                new["blocks"].append(blk)
            old = blk["items"]
            blk["items"] = [{"text": t.strip(), "claim_ids": old[i]["claim_ids"] if i < len(old) else []} for i, t in enumerate(b for b in bullets if b.strip())]
        new.setdefault("kind", cur.get("kind", "content"))
        new, warnings = finish(led, new, r.lang)
        _push(x)
        _apply(x, new)
        warnings = _number_warnings(led, new, r.lang) + warnings
        log_event(s, rid, "slide_edited", slide=sid, warnings=len(warnings))
    build_deck_file(ctx, rid)
    return {"id": sid, "warnings": warnings, "spec": new}


def _editor_payload(s, r: Report, led: Ledger, instruction: str, spec: dict, key: str, *, sid: str | None, all_claims: bool, position: str) -> dict:
    lang, ver = r.lang, r.version_no
    approved = current_claims(s, r.id, ver, None if (all_claims or key.startswith("_")) else key, ("approved",))
    d = draft_of(s, r.id, key, ver) if not key.startswith("_") else None
    charts = d.charts if d else []
    assets = assets_svc.offered_assets(s, r.id, key if not key.startswith("_") else "")
    titles = [y.title for y in ordered(s, r.id, ver) if y.id != sid][:30]
    return {"lang": lang, "topic": r.topic or r.title, "slide": spec, "instruction": instruction.strip()[:2000], "position": position,
            "claims": [{"id": c.id, "text": c.text, "kind": c.kind} for c in approved[:150]],
            "numbers": section_numbers(approved, led.ev, led.calcs, lang, limit=80 if all_claims else 40),
            "charts": charts, "assets": [{"id": a.id, "kind": a.kind, "caption": a.caption, "table": a.table, "description": (a.description or "")[:300], "role": a.role or "", "origin": a.origin or "",
                                                                 "source": a.locator or ""} for a in assets], "other_titles": titles}


def _checked(led: Ledger, out_slide: dict, kind: str, lang: str, allowed: list[float], before: dict | None = None) -> tuple[dict, list[str], list[str]]:
    """A slide the editor returned, made valid: sources written, figures that are not in the evidence removed (a title or subtitle with such a figure keeps its old text).
    Returns (spec, warnings, removed)."""
    new, warnings = finish(led, {**out_slide, "kind": kind}, lang)
    new, removed = scrub(new, allowed, lang)
    for field in ("title", "subtitle"):
        bad = bad_numbers(new.get(field, ""), allowed) if field in new else []
        if bad:
            removed.append(f"{', '.join(bad)}: {field}")
            new[field] = (before or {}).get(field, "")
    new, _ = finish(led, {**new, "kind": kind}, lang)
    return new, warnings, removed


def compute_revision(ctx: Context, rid: str, instruction: str, *, sid: str | None = None, spec: dict | None = None, section_key: str | None = None,
                     all_claims: bool = False, position: str = "") -> dict:
    """Carries out an instruction on one slide (an existing one, or a placeholder for a new one) with the slide-editor agent and checks the result against the
    ledger. Writes nothing: returns {before, new, extras, summary, needs, warnings, mode, changed}. Safe to run for several slides at once."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        lang, ver = r.lang, r.version_no
        led = Ledger(s, rid, ver)
        if sid:
            x = _slide(s, rid, sid, ver)
            if x.kind in LOCKED_KINDS:
                raise StateError("this slide is generated from the other slides and can not be edited")
            before, kind, key = copy.deepcopy(x.spec) if x.spec else normalise({"layout": "bullets", "title": x.title, "blocks": []}, lang)[0], x.kind, x.section_key
        else:
            before, kind, key = copy.deepcopy(spec), "content", section_key or ""
        payload = _editor_payload(s, r, led, instruction, before, key, sid=sid, all_claims=all_claims, position=position)
        allowed = allowed_numbers(list(led.claims.values()), led.ev, led.calcs) + parse_numbers(instruction) + [v for b in before["blocks"] for v in block_numbers(b)]
    env = _run_editor(ctx, rid, payload)
    out = env["output"]
    with ctx.db.session() as s:
        led = Ledger(s, rid, get_report(s, rid).version_no)
        new, warnings, removed = _checked(led, out["slide"], kind, lang, allowed, before)
        keep_style = before.get("style")
        if removed and env.get("mode") == "llm":  # figures that are not in the evidence: one more try, with the list
            env2 = _run_editor(ctx, rid, {**payload, "problems": [(_t(lang, "Diese Zahlen stehen in keinem Beleg und wurden entfernt: ", "These figures are in no evidence and were removed: ") + "; ".join(removed[:6])) +
                                                                  _t(lang, ". Verwende nur Zahlen aus „numbers“, „charts“, „claims“, der Folie oder der Anweisung.", ". Use only figures from \"numbers\", \"charts\", \"claims\", the slide or the instruction.")]})
            new2, warnings2, removed2 = _checked(led, env2["output"]["slide"], kind, lang, allowed, before)
            if len(removed2) < len(removed):
                env, out, new, warnings, removed = env2, env2["output"], new2, warnings2, removed2
        extras = []
        for ex in out.get("extra_slides", [])[:2]:
            e, _, _ = _checked(led, ex, "content", lang, allowed, None)
            extras.append(e)
    if keep_style:  # the look of the slide is not the editor's to change
        new["style"] = keep_style
        extras = [{**e, "style": keep_style} for e in extras]
    needs = list(out.get("needs", [])) + [_t(lang, f"Nicht übernommen (Zahl nicht in den Belegen): {m}", f"Not applied (number not in the evidence): {m}") for m in removed]
    return {"before": before, "new": new, "extras": extras, "summary": out.get("summary", ""), "needs": needs, "warnings": warnings, "mode": env.get("mode"), "changed": new != {k: v for k, v in before.items() if k != "gap"} or bool(extras)}


def _run_editor(ctx: Context, rid: str, payload: dict) -> dict:
    """The slide-editor agent; a failed call (network, timeout, an answer that is not usable) is tried once more."""
    try:
        return ctx.runner.run_env("slide-editor", payload, report_id=rid)
    except Exception:  # noqa: BLE001
        return ctx.runner.run_env("slide-editor", payload, report_id=rid)


def revise_slide(ctx: Context, rid: str, sid: str, instruction: str) -> dict:
    """A reviewer's comment on one slide, carried out by the slide-editor agent and checked against the ledger (kept for flags and the older endpoint)."""
    rev = compute_revision(ctx, rid, instruction, sid=sid)
    with ctx.db.session() as s:
        r = get_report(s, rid)
        x = _slide(s, rid, sid, r.version_no)
        if rev["changed"]:
            _push(x)
            _apply(x, rev["new"])
            log_event(s, rid, "slide_revised", slide=sid, mode=rev["mode"], instruction=instruction[:200])
    if rev["changed"]:
        build_deck_file(ctx, rid)
    return {"id": sid, "changed": rev["changed"], "summary": rev["summary"], "needs": rev["needs"], "mode": rev["mode"], "spec": rev["new"], "warnings": rev["warnings"]}


def undo_slide(ctx: Context, rid: str, sid: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        x = _slide(s, rid, sid, r.version_no)
        if not x.history:
            raise StateError("nothing to undo")
        hist = list(x.history)
        prev = hist.pop()
        _apply(x, prev)
        x.history = hist
        x.user_edited = bool(hist)
        log_event(s, rid, "slide_undo", slide=sid)
    build_deck_file(ctx, rid)
    return {"id": sid, "spec": prev}


def insert_after(s, rid: str, ver: int, after: str | None, spec: dict, *, section_key: str | None = None) -> Slide:
    """A new content slide after the slide `after` (in its section; or at the end of the last section). Positions of the later slides move up."""
    rows = ordered(s, rid, ver)
    ref = next((y for y in rows if y.id == after), None)
    key = ref.section_key if ref and not ref.section_key.startswith("_") else (section_key or next((y.section_key for y in reversed(rows) if not y.section_key.startswith("_")), None))
    if not key:
        raise StateError("there is no section to add the slide to")
    pos = (ref.position + 1) if ref and ref.section_key == key else 10_000
    for y in rows:
        if y.section_key == key and y.position >= pos:
            y.position += 1
    row = put(s, rid, ver, key, pos, spec, user_edited=True)
    s.flush()
    return row


def add_slide(ctx: Context, rid: str, after: str | None, layout: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        ver, lang = r.version_no, r.lang
        led = Ledger(s, rid, ver)
        spec, _ = finish(led, {"layout": layout, "title": _t(lang, "Neue Folie", "New slide"), "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": _t(lang, "Text eingeben", "Enter text")}]}] if layout != "table" else []}, lang)
        row = insert_after(s, rid, ver, after, spec)
        sid = row.id
        log_event(s, rid, "slide_added", slide=sid)
    build_deck_file(ctx, rid)
    return {"id": sid}


def delete_slide(ctx: Context, rid: str, sid: str, *, build: bool = True) -> None:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        x = _slide(s, rid, sid, r.version_no)
        if x.kind in ("title",) or x.kind in LOCKED_KINDS:
            raise StateError("this slide can not be deleted")
        s.delete(x)
        log_event(s, rid, "slide_deleted", slide=sid)
    if build:
        build_deck_file(ctx, rid)


def move_slide(ctx: Context, rid: str, sid: str, index: int, *, build: bool = True) -> None:
    """Moves a content slide to position `index` (0-based) among the slides; it joins the section of the slide before it."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        ver = r.version_no
        rows = ordered(s, rid, ver)
        x = _slide(s, rid, sid, ver)
        if x.section_key.startswith("_"):
            raise StateError("this slide can not be moved")
        rows.remove(x)
        lo = next((i for i, y in enumerate(rows) if y.section_key not in ("_title", "_summary")), 0)
        hi = next((i for i, y in enumerate(rows) if y.section_key in ("_decision", "_sources", "_changes")), len(rows))
        index = max(lo, min(index, hi))
        rows.insert(index, x)
        neighbour = next((y for y in reversed(rows[:index]) if not y.section_key.startswith("_")), None) or next((y for y in rows[index + 1:] if not y.section_key.startswith("_")), None)
        x.section_key = neighbour.section_key if neighbour else x.section_key
        by_section: dict[str, int] = {}
        for y in rows:
            if y.section_key.startswith("_"):
                continue
            y.position = by_section.get(y.section_key, 0)
            by_section[y.section_key] = y.position + 1
        # the sections follow the order of their first slide
        seen: list[str] = []
        for y in rows:
            if not y.section_key.startswith("_") and y.section_key not in seen:
                seen.append(y.section_key)
        sec = {o.key: o for o in outline(s, rid)}
        for i, k in enumerate(seen):
            if k in sec:
                sec[k].position = i
        rest = [o for o in sec.values() if o.key not in seen]
        for j, o in enumerate(rest):
            o.position = len(seen) + j
        log_event(s, rid, "slide_moved", slide=sid, index=index)
    if build:
        build_deck_file(ctx, rid)
