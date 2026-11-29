"""The analysis brief: what the report must prove (case, core question, options, criteria, story) and, per section, the questions it must answer, the analyses that make it
insightful, the visual that carries it and what a sceptical member will ask. Made by the analysis-planner before the research and sharpened after the first reading; every later
step (research planning, extraction, analysis, storyline, slides, red team) works from it. Best effort: without a brief the pipeline works from the outline as before."""
from __future__ import annotations

import datetime as dt
import logging

from ..models import Evidence, FileRow
from .ctx import brief_text, Context, get_report, log_event, outline

log = logging.getLogger("frame")
FRAME_KEYS = ("role", "questions", "analyses", "visual", "challenges")


def stored(ctx: Context, rid: str) -> dict | None:
    with ctx.db.session() as s:
        return get_report(s, rid).analysis_brief


def case_brief(brief: dict | None) -> dict:
    """The part of the brief that every agent gets: the case itself."""
    b = brief or {}
    return {k: b.get(k) or ([] if k in ("options", "criteria", "narrative") else "") for k in ("case_type", "core_question", "working_answer", "options", "criteria", "narrative")}


def frame_of(brief: dict | None, key: str) -> dict:
    return next((f for f in (brief or {}).get("sections", []) if f.get("key") == key), {})


def enrich(sections: list[dict], brief: dict | None) -> list[dict]:
    """The section dicts of the pipeline, each with its questions (and the rest of its frame) added."""
    out = []
    for sec in sections:
        f = frame_of(brief, sec["key"])
        out.append({**sec, **{k: f[k] for k in FRAME_KEYS if f.get(k)}})
    return out


def expected_questions(brief: dict | None) -> list[str]:
    b = brief or {}
    qs = list(b.get("challenges") or [])
    for f in b.get("sections", []):
        qs += f.get("challenges") or []
    seen, out = set(), []
    for q in qs:
        if q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out[:10]


def build(ctx: Context, rid: str, mode: str, sections: list[dict], *, inventory: list[dict] | None = None, coverage: list[dict] | None = None) -> dict | None:
    """Ask the analysis planner (mode "frame" before the research, "refine" after reading) and store the brief. Returns it; None if it could not be made."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        prev = r.analysis_brief
        notes = {}
        for o in outline(s, rid):
            text = " ".join(x for x in ((o.guidance or "").strip(), (o.note or "").strip()) if x)
            if text:
                notes[o.key] = text[:500]
        statements = [e.statement for e in s.query(Evidence).filter_by(report_id=rid, origin="user").limit(30).all()]
        figures = []
        if mode == "refine":
            rows = s.query(Evidence).filter(Evidence.report_id == rid, Evidence.status == "active", Evidence.value.isnot(None)).order_by(Evidence.confidence.desc()).limit(60).all()
            figures = [f"{e.section_key}: {e.entity or ''} {e.period or ''} {e.value:g} {e.unit or ''} – {e.statement[:100]}".strip() for e in rows]
        names = inventory if inventory is not None else [{"name": f.name, "kind": f.kind} for f in s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role.in_(["source", "prior_report"])).all()]
        payload = {"lang": r.lang, "mode": mode, "topic": r.topic or r.title, "description": brief_text(r), "committee": r.committee or None, "decision_requested": r.decision_requested or "",
                   "sections": [{k: v for k, v in sec.items() if k in ("key", "title", "purpose", "required_inputs", "questions")} for sec in sections], "section_notes": notes,
                   "user_statements": statements, "inventory": names[:40], "coverage": coverage or [], "figures": figures,
                   **({"previous": {k: v for k, v in prev.items() if k not in ("mode", "stage", "updated")}} if prev and prev.get("sections") else {})}
    try:
        env = ctx.runner.run_env("analysis-planner", payload, report_id=rid)
    except Exception as e:  # noqa: BLE001  the report is made without a brief rather than not at all
        log.warning("analysis planner failed: %s", e)
        return prev
    out = env["output"]
    with ctx.db.session() as s:
        r = get_report(s, rid)
        old = {f["key"]: f for f in (r.analysis_brief or {}).get("sections", [])}
        merged = {**old, **{f["key"]: f for f in out["sections"]}}  # a rerun of some sections keeps the frames of the others
        order = [o["key"] for o in sections] + [k for k in old if k not in {o["key"] for o in sections}]
        brief = {**out, "sections": [merged[k] for k in order if k in merged], "mode": env.get("mode"), "stage": mode, "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        r.analysis_brief = brief
        log_event(s, rid, "analysis_brief", stage=mode, agent_mode=env.get("mode"), case_type=brief.get("case_type"), core_question=brief.get("core_question"),
                  options=brief.get("options"), sections=len(brief["sections"]), data={f["key"]: f.get("data") for f in brief["sections"]} if mode == "refine" else None)
    return brief
