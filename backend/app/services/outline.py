"""Stage 1: outline from the template, and the interview."""
from __future__ import annotations

import json
import re
import threading
import unicodedata

from ..core.ingest import read_structure
from ..models import Evidence, FileRow, InterviewTurn, OutlineSection, Source
from . import frameplan
from .ctx import brief_text, Context, StateError, get_report, log_event, outline, require_state, set_state


def slugify(text: str) -> str:
    t = text.lower().replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    s = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or "section"


def section_view(o: OutlineSection) -> dict:
    return {"key": o.key, "title": o.title, "purpose": o.purpose, "layout": o.layout, "required_inputs": o.required_inputs,
            "suggested_slides": o.suggested_slides, "origin": o.origin, "included": o.included, "position": o.position,
            "guidance": o.guidance or "", "basis": o.basis or "", "rationale": o.rationale or "", "note": o.note or "", "locked": bool(o.frame), "frame": o.frame}


MAX_REFERENCES = 2  # templates and previous reports each: the newest ones


def _structure_of(ctx: Context, rid: str, f: FileRow) -> dict:
    """The skeleton of a template / previous report (read in code once, then kept next to the file)."""
    key = f"reports/{rid}/structure/{f.id}.json"
    if ctx.store.exists(key):
        try:
            return json.loads(ctx.store.get(key))
        except ValueError:
            pass
    st = read_structure(ctx.store.get(f.key), f.name)
    ctx.store.put(key, json.dumps(st, ensure_ascii=False).encode())
    return st


def references_of(ctx: Context, rid: str) -> list[dict]:
    with ctx.db.session() as s:
        files = s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role.in_(["template", "prior_report"])).order_by(FileRow.created_at.desc()).all()
        picked: list[FileRow] = []
        for role in ("template", "prior_report"):
            picked += [f for f in files if f.role == role][:MAX_REFERENCES]
        picked.sort(key=lambda f: f.created_at)
        rows = [(f.id, f.role, f.name, f.key) for f in picked]
    refs = []
    for fid, role, name, key in rows:
        with ctx.db.session() as s:
            f = s.get(FileRow, fid)
            st = _structure_of(ctx, rid, f)
        refs.append({"role": role, **{k: v for k, v in st.items() if k != "name"}, "name": name})
    return refs


def _current(rows: list[OutlineSection]) -> list[dict]:
    return [{"key": o.key, "title": o.title, "purpose": o.purpose or "", "included": o.included, "pinned": o.origin == "user" or bool((o.note or "").strip()), "note": (o.note or "")[:400]} for o in rows]


def _mode_of(refs: list[dict]) -> str:
    roles = {r["role"] for r in refs if r.get("units")}
    return "both" if len(roles) == 2 else "template" if "template" in roles else "previous" if roles else "topic"


_PROPOSING: dict[str, threading.Lock] = {}
_PROPOSING_GUARD = threading.Lock()


def propose_outline(ctx: Context, rid: str, instructions: str | None = None) -> dict:
    """One proposal per report at a time: a template uploaded while the first proposal is still being made is read by the next one, which starts when the first is done
    (otherwise the slower, older proposal could finish last and put the structure made without the template back)."""
    with _PROPOSING_GUARD:
        lock = _PROPOSING.setdefault(rid, threading.Lock())
    with lock:
        return _propose_outline(ctx, rid, instructions)


def _propose_outline(ctx: Context, rid: str, instructions: str | None = None) -> dict:
    """The structure of the report: from the template and / or a previous report (read in code, interpreted by the template-analyst agent), or from the topic alone.
    Sections the author added or edited, and the author's comments, are kept; sections the author switched off stay off."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "SETUP", "OUTLINE_REVIEW")
        wishes_changed = instructions is not None and (instructions.strip() or None) != (r.outline_info or {}).get("wishes_used")  # compared with the wishes the last proposal was made with
        if instructions is not None:
            r.outline_notes = instructions.strip()[:2000] or None
        notes_text = r.outline_notes or ""
        author_order = bool((r.outline_info or {}).get("order_by_author"))
        current = _current(s.query(OutlineSection).filter_by(report_id=rid).order_by(OutlineSection.position).all())
        sources = [f.name for f in s.query(FileRow).filter_by(report_id=rid, role="source").limit(30).all()]
        payload = {"lang": r.lang, "topic": r.topic or r.title, "description": brief_text(r), "committee": r.committee or None, "decision_requested": r.decision_requested or "",
                   "current_outline": current, "instructions": notes_text, "materials": sources}
    refs = references_of(ctx, rid)
    payload["references"] = refs
    fplan = frameplan.plan_of(ctx, rid)  # a PowerPoint template (or previous report) fixes the structure: its slides are the sections
    env = ctx.runner.run_env("template-analyst", payload, report_id=rid)
    out = env["output"]
    suggestions: list[dict] = []
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "SETUP", "OUTLINE_REVIEW")
        old = s.query(OutlineSection).filter_by(report_id=rid).all()
        if fplan:
            out, suggestions = frameplan.merge_with_analyst(fplan, out, refs, r.lang, old)
            author_order = False
        keep_author_order = author_order and not (wishes_changed and env.get("mode") == "llm")  # new wishes may ask for another order: a language model can follow them, the rules cannot
        by_title = {o.title.strip().lower(): o for o in old}
        by_key = {o.key: o for o in old}
        keep: dict[str, OutlineSection] = {}
        plan = []
        for sec in out["sections"]:
            row = by_title.get(sec["title"].strip().lower()) or by_key.get(sec["key"])
            if row is not None and row.id in keep:
                row = None
            if row is not None:
                keep[row.id] = row
            plan.append((sec, row))
        for o in old:
            if o.id not in keep:
                s.delete(o)
        s.flush()
        used = {o.key for o in keep.values()}
        items = []
        for sec, row in plan:
            if row is None:
                key, n = sec["key"], 2
                while key in used:
                    key, n = f"{sec['key']}-{n}", n + 1
                used.add(key)
                row = OutlineSection(report_id=rid, key=key, origin="agent")
                s.add(row)
            items.append((sec, row))
        if keep_author_order:  # the author moved sections by hand: that order stays, new sections go behind the section that precedes them in the proposal
            mine = [it for o in sorted(keep.values(), key=lambda o: o.position) for it in items if it[1] is o]
            at, prev = list(mine), None
            for it in items:
                if it not in mine:
                    at.insert(at.index(prev) + 1 if prev in at else 0, it)
                prev = it
            items = at
        for pos, (sec, row) in enumerate(items):
            row.position = pos
            if sec.get("frame"):  # a slide of the template: its heading is the template's, it stays in the report, in its place
                row.title, row.purpose, row.frame, row.included, row.origin = sec["title"], sec.get("purpose", ""), sec["frame"], True, "agent"
            elif row.origin == "agent" or not row.title:
                row.title, row.purpose, row.frame = sec["title"], sec.get("purpose", ""), None
            row.layout = sec.get("layout") or row.layout
            row.required_inputs = sec.get("required_inputs") or row.required_inputs or []
            row.suggested_slides = sec.get("suggested_slides", row.suggested_slides or 1)
            row.guidance, row.basis, row.rationale = sec.get("guidance", ""), sec.get("basis", ""), sec.get("rationale", "")
        extra = {}
        if fplan:
            extra = {"structure": "frames", "frame_source": fplan.get("mode"), "frame_file": (fplan.get("file") or {}).get("name"), "frames": frameplan.overview(fplan, r.lang),
                     "suggestions": suggestions, "extras": (r.outline_info or {}).get("extras", {})}
        said = {"reading": out.get("reading", ""), "dropped": out.get("dropped", []), "open_points": out.get("open_points", [])}
        if fplan:  # the analyst's reading described a structure it chose itself: with a template deck the page says what is true of the template
            said = {**frameplan.reading(fplan, r.lang), "dropped": []}
        r.outline_info = {**extra, "order_by_author": keep_author_order, "wishes_used": r.outline_notes, "mode": _mode_of(refs), "reading": said["reading"], "dropped": said["dropped"], "open_points": said["open_points"], "notes": out.get("notes"),
                          "agent_mode": env.get("mode"), "references": [{"role": x["role"], "name": x["name"], "kind": x.get("kind", ""), "fill": x.get("fill", ""), "units": x.get("unit_count", 0),
                                                                           "warnings": x.get("warnings", [])} for x in refs]}
        set_state(s, r, "OUTLINE_REVIEW")
        log_event(s, rid, "outline_proposed", sections=len(out["sections"]), mode=r.outline_info["mode"], references=len(refs))
        s.flush()
        return {"sections": [section_view(o) for o in outline(s, rid, False)], "info": r.outline_info, "notes": out.get("notes")}


def outline_info(ctx: Context, rid: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        return {"info": r.outline_info, "instructions": r.outline_notes or ""}


def set_outline_notes(ctx: Context, rid: str, text: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "SETUP", "OUTLINE_REVIEW", "COLLECTING")
        r.outline_notes = (text or "").strip()[:2000] or None
        log_event(s, rid, "outline_notes_saved")
        return {"instructions": r.outline_notes or ""}


def section_instructions(s, rid: str) -> dict[str, str]:
    """What the author and the template / previous report say about each section, as one instruction for the analysis and the slide writing.
    (Guidance describes what is expected; it is not evidence and no figure in it may be used.)"""
    r = get_report(s, rid)
    de = r.lang == "de"
    out: dict[str, str] = {}
    for o in outline(s, rid):
        parts = []
        if o.guidance:
            parts.append(("Vorgabe aus Template/Vorbericht (kein Beleg, keine Zahlen daraus übernehmen): " if de else "Guidance from the template / previous report (not evidence, take no figures from it): ") + o.guidance)
        if o.frame and o.frame.get("describe"):
            parts.append(o.frame["describe"])  # the places of the template slide this section fills (for the slide writer; the analysis does not see it)
        if (o.note or "").strip():
            parts.append(("Hinweis des Autors zu diesem Abschnitt: " if de else "Author's note on this section: ") + o.note.strip())
        if r.outline_notes:
            parts.append(("Allgemeine Wünsche des Autors zum Bericht: " if de else "The author's general wishes for the report: ") + r.outline_notes)
        if parts:
            out[o.key] = " ".join(parts)
    return out


def get_outline(ctx: Context, rid: str) -> list[dict]:
    with ctx.db.session() as s:
        get_report(s, rid)
        return [section_view(o) for o in outline(s, rid, False)]


def update_outline(ctx: Context, rid: str, sections: list[dict]) -> list[dict]:
    """The user's edited outline replaces the old one (order, titles, purposes, removed or added sections)."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "SETUP", "OUTLINE_REVIEW", "COLLECTING")
        old = {o.key: o for o in s.query(OutlineSection).filter_by(report_id=rid).all()}
        before = [o.key for o in sorted(old.values(), key=lambda o: o.position)]
        extras = dict((r.outline_info or {}).get("extras", {}))
        for sec in sections:  # the summary and decision slide a template does not have: switched on or off here
            if sec.get("system") in ("summary", "decision"):
                extras[sec["system"]] = bool(sec.get("included", True))
        sections = [x for x in sections if not x.get("system")]
        seen: set[str] = set()
        order: list[str] = []
        for pos, sec in enumerate(sections):
            title = (sec.get("title") or "").strip()
            if not title:
                continue
            key = sec.get("key") if sec.get("key") in old else slugify(title)
            while key in seen:
                key += "-2"
            seen.add(key)
            order.append(key)
            row = old.get(key)
            if not row:
                row = OutlineSection(report_id=rid, key=key, origin="user")
                s.add(row)
                old[key] = row
            locked = bool(row.frame)  # a slide of the uploaded template: heading and presence are the template's
            edited = (not locked) and (row.title != title or row.purpose != sec.get("purpose", row.purpose))
            row.position = pos
            if not locked:
                row.title = title
            row.purpose = sec.get("purpose", row.purpose or "")
            row.layout = sec.get("layout", row.layout)
            row.required_inputs = sec.get("required_inputs", row.required_inputs or [])
            row.suggested_slides = max(1, min(int(sec.get("suggested_slides", row.suggested_slides or 1)), 4))
            row.included = True if locked else bool(sec.get("included", True))
            if "note" in sec:
                note = (sec.get("note") or "").strip()[:1000] or None
                edited = edited or note != (row.note or None)
                row.note = note
            if edited and row.origin == "agent":
                row.origin = "user"
        locked_rows = sorted([o for o in old.values() if o.frame], key=lambda o: int(o.frame.get("n", 0)))
        lk = [o.key for o in locked_rows]
        for i, k in enumerate(lk):  # a template slide cannot be taken out: it comes back behind the one before it
            if k not in order:
                prevk = lk[i - 1] if i else None
                order.insert(order.index(prevk) + 1 if prevk in order else 0, k)
                seen.add(k)
                old[k].included = True
        slots = [i for i, k in enumerate(order) if k in lk]
        for i, k in zip(slots, lk):  # and the template's order stays
            order[i] = k
        for pos, k in enumerate(order):
            old[k].position = pos
        for k, row in old.items():
            if k not in seen:
                row.included = False  # kept in the ledger, out of the report
        if extras != (r.outline_info or {}).get("extras", {}):
            r.outline_info = {**(r.outline_info or {}), "extras": extras}
        if [k for k in before if k in seen] != [k for k in order if k in before]:  # the author moved sections: a later proposal keeps that order
            r.outline_info = {**(r.outline_info or {}), "order_by_author": True}
        log_event(s, rid, "outline_edited", sections=len(seen))
        s.flush()
        return [section_view(o) for o in outline(s, rid, False)]


# ---------------------------------------------------------------- interview
def interview_turn(ctx: Context, rid: str, text: str = "", done: bool = False) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "OUTLINE_REVIEW", "COLLECTING")
        secs = outline(s, rid)
        if not secs:
            raise StateError("propose the outline first")
        turns = s.query(InterviewTurn).filter_by(report_id=rid).order_by(InterviewTurn.created_at, InterviewTurn.id).all()
        known = [{"label": e.kind, "statement": e.statement, "section_key": e.section_key}
                 for e in s.query(Evidence).filter(Evidence.report_id == rid, Evidence.origin != "user", Evidence.status == "active").limit(60).all()]
        payload = {"lang": r.lang, "topic": r.topic or r.title, "description": brief_text(r),
                   "sections": [{"key": o.key, "title": o.title, "required_inputs": o.required_inputs} for o in secs],
                   "turns": [{"role": t.role, "text": t.text} for t in turns], "user_text": text.strip(), "known_evidence": known,
                   "questions_asked": sum(1 for t in turns if t.role == "agent"), "user_done": done}
    out = ctx.runner.run("interviewer", payload, report_id=rid)
    with ctx.db.session() as s:
        if text.strip():
            s.add(InterviewTurn(report_id=rid, role="user", text=text.strip()))
        for st in out["statements"]:
            s.add(Evidence(report_id=rid, section_key=st.get("section_key") or "_general", origin="user", kind={"decision": "decision", "risk": "risk", "number": "number"}.get(st["kind"], "fact"),
                           statement=st["statement"], quote=st["statement"], locator="Interview", value=st.get("value"), unit=st.get("unit"), confidence=0.9))
        nq = out.get("next_question")
        if nq and not out["done"]:
            s.add(InterviewTurn(report_id=rid, role="agent", text=nq["text"], section_key=nq.get("section_key")))
        log_event(s, rid, "interview_turn", statements=len(out["statements"]), done=out["done"], reason=out.get("done_reason"))
    return out


def get_interview(ctx: Context, rid: str) -> dict:
    with ctx.db.session() as s:
        get_report(s, rid)
        turns = s.query(InterviewTurn).filter_by(report_id=rid).order_by(InterviewTurn.created_at, InterviewTurn.id).all()
        ev = s.query(Evidence).filter_by(report_id=rid, origin="user").order_by(Evidence.created_at).all()
        return {"turns": [{"role": t.role, "text": t.text, "section_key": t.section_key} for t in turns],
                "statements": [{"id": e.id, "section_key": e.section_key, "kind": e.kind, "statement": e.statement, "value": e.value, "unit": e.unit} for e in ev]}
