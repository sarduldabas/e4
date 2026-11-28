"""Ask AI support: the snapshot that makes the last request undoable, and the pipeline's own re-run (research, analysis, slide writing) for sections.

The engine itself is services/editor.py (planner → operations carried out in place). What an Ask AI request replaces is saved first (a snapshot), so the last
request can be undone with one click. There are no versions and no approval steps."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, inspect as sa_inspect

from ..models import Calculation, Claim, DeckSnapshot, Feedback, SectionDraft, Slide
from . import slides as slides_service
from .analyse import run_analyse
from .collect import run_collect
from .ctx import Context, StateError, get_report, log_event, outline, require_state
from .generate import auto_approve, run_generate
from .jobs import Progress

KEEP_SNAPSHOTS = 10
SNAPSHOT_MODELS = (Slide, Claim, Calculation, SectionDraft)


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


# ---------------------------------------------------------------------------------------------- understanding the request
def interpret(ctx: Context, rid: str, text: str, selected_slide_id: str | None) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        order = {o.key: o.position for o in outline(s, rid)}
        slides = sorted(s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).all(), key=lambda x: (order.get(x.section_key, 99), x.position))
        payload = {"lang": r.lang, "feedback": text, "selected_slide_id": selected_slide_id,
                   "slides": [{"id": x.id, "index": i + 1, "section_key": x.section_key, "title": x.title, "claim_ids": [c for b in x.bullets for c in b.get("claim_ids", [])]} for i, x in enumerate(slides)],
                   "sections": [[o.key, o.title] for o in outline(s, rid)]}
    out = ctx.runner.run("feedback-interpreter", payload, report_id=rid)
    with ctx.db.session() as s:
        r = get_report(s, rid)
        fb = Feedback(report_id=rid, text=text, selected_slide_id=selected_slide_id, interpreted=out, status="planned" if out["changes"] else "new", version_no=r.version_no)
        s.add(fb)
        s.flush()
        log_event(s, rid, "ask_ai", scope="deck", changes=len(out["changes"]), clarification=bool(out.get("clarification")), text=text[:300])
        return {"id": fb.id, **out}


def plan_of(changes: list[dict]) -> dict:
    col, ana, sl, manual, skipped = {}, {}, {}, [], []
    for c in changes:
        sec = c.get("section_key")
        if c["action"] == "reorder":
            manual.append(c)
            continue
        if not sec:
            skipped.append(c)
            continue
        target = {"collection": col, "analysis": ana, "slides": sl}[c["rerun_from"]]
        target[sec] = (target.get(sec, "") + " " + c["instruction"]).strip()
    for k in list(ana):
        if k in col:
            del ana[k]
    for k in list(sl):
        if k in col or k in ana:
            sl.pop(k)
    return {"collect": col, "analyse": ana, "slides": sl, "manual": manual, "skipped": skipped}


def slide_result(res: dict) -> dict:
    """The answer for a change to one slide: `mode` says what kind of answer it is, `agent_mode` whether the language model or the rules made it."""
    return {**{k: v for k, v in res.items() if k != "mode"}, "mode": "slide", "agent_mode": res.get("mode")}


def ask(ctx: Context, rid: str, text: str, scope: str, slide_id: str | None = None, section_key: str | None = None) -> dict:
    """scope: 'slide' | 'section' | 'deck'. The engine is services/editor.py: a planner turns the request into operations, which are carried out in place."""
    from . import editor

    return editor.ask(ctx, rid, text, scope, slide_id, section_key)


# ---------------------------------------------------------------------------------------------- doing it
def run_ask(ctx: Context, rid: str, prog: Progress, plan: dict, label: str) -> None:
    keys = list(dict.fromkeys([*plan["collect"], *plan["analyse"], *plan["slides"]]))
    snapshot(ctx, rid, keys, label)
    run_reruns(ctx, rid, prog, plan)


def run_reruns(ctx: Context, rid: str, prog: Progress, plan: dict) -> None:
    """Runs collection, analysis and slide writing again for the sections of the plan (the snapshot for undo is taken by the caller)."""
    research = {**plan["analyse"], **plan["collect"]}
    keys = list(dict.fromkeys([*plan["collect"], *plan["analyse"], *plan["slides"]]))
    try:
        if plan["collect"]:
            run_collect(ctx, rid, prog, only=list(plan["collect"]))
        if research:
            run_analyse(ctx, rid, prog, only=list(research), instructions=research)
            auto_approve(ctx, rid, only=list(research))
        run_generate(ctx, rid, prog, only=keys, instructions={**plan["slides"], **research})
    except Exception:
        recover_state(ctx, rid)
        raise


def recover_state(ctx: Context, rid: str) -> None:
    """A step that failed half-way must not leave the draft locked: if there are slides, the report is a draft again."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        if r.state != "DECK_REVIEW" and s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).count():
            r.state, r.stage = "DECK_REVIEW", 2
            log_event(s, rid, "state", **{"from": "failed step", "to": "DECK_REVIEW"})


# ---------------------------------------------------------------------------------------------- undo of the last section-level change
def _dump(row) -> dict:
    out = {}
    for col in sa_inspect(row).mapper.column_attrs:
        v = getattr(row, col.key)
        out[col.key] = v.isoformat() if isinstance(v, datetime) else v
    return out


def _load(model, data: dict):
    kw = {}
    for col in sa_inspect(model).mapper.column_attrs:
        v = data.get(col.key)
        if isinstance(col.columns[0].type, DateTime) and isinstance(v, str):
            v = datetime.fromisoformat(v)
        kw[col.key] = v
    return model(**kw)


def _scope(keys: list[str]) -> list[str]:
    return list(dict.fromkeys([*keys, "_summary", "_decision"]))  # the summary and the decision slide are written again with the sections


def snapshot(ctx: Context, rid: str, keys: list[str], label: str, *, slides: bool = False) -> str:
    """Saves what an Ask AI change replaces, so that it can be undone with one click. `keys`: sections whose claims, calculations, drafts and slides change
    (research runs again); `slides`: also all slides and the deck style as they are (any edit of slides, looks, order). Returns the snapshot id."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        scope = _scope(keys) if keys else []
        data: dict = {"keys": scope, "rows": {m.__tablename__: [_dump(x) for x in s.query(m).filter(m.report_id == rid, m.version_no == r.version_no, m.section_key.in_(scope)).all()] for m in SNAPSHOT_MODELS} if scope else {}}
        if slides:
            data["slides"] = [_dump(x) for x in s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).all()]
            data["style"] = r.deck_style
        snap = DeckSnapshot(report_id=rid, label=label, data=data)
        s.add(snap)
        s.flush()
        sid = snap.id
        old = s.query(DeckSnapshot).filter_by(report_id=rid).order_by(DeckSnapshot.created_at.desc()).all()[KEEP_SNAPSHOTS:]
        for o in old:
            s.delete(o)
    return sid


def drop_snapshot(ctx: Context, snap_id: str) -> None:
    """A change that turned out to change nothing leaves nothing to undo."""
    with ctx.db.session() as s:
        snap = s.get(DeckSnapshot, snap_id)
        if snap:
            s.delete(snap)


def undo_ask(ctx: Context, rid: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        snap = s.query(DeckSnapshot).filter_by(report_id=rid).order_by(DeckSnapshot.created_at.desc()).first()
        if not snap:
            raise StateError("nothing to undo")
        scope, rows = snap.data.get("keys", []), snap.data.get("rows", {})
        whole = "slides" in snap.data  # an edit snapshot holds all slides; the per-section part then only brings back claims, calculations and drafts
        models = tuple(m for m in SNAPSHOT_MODELS if not (whole and m is Slide))
        if scope:
            for m in models:
                for x in s.query(m).filter(m.report_id == rid, m.version_no == r.version_no, m.section_key.in_(scope)).all():
                    s.delete(x)
        if whole:
            for x in s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).all():
                s.delete(x)
        s.flush()
        for m in models:
            for d in rows.get(m.__tablename__, []):
                s.add(_load(m, d))
        if whole:
            for d in snap.data["slides"]:
                s.add(_load(Slide, d))
            r.deck_style = snap.data.get("style")
        label = snap.label
        s.delete(snap)
        log_event(s, rid, "ask_ai_undone", text=label[:300])
    slides_service.build_deck_file(ctx, rid)
    return {"undone": label}
