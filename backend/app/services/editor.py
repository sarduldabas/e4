"""Ask AI: any request in plain words about one slide, one section or the whole deck, carried out in place.

1. The edit-planner agent reads the request and the deck and returns operations (edit slides, add a slide, delete, move, change looks, research again).
2. Looks (colours, fonts, footer) and structure (delete, move) are done here, in code, for exactly the slides the scope allows.
3. Content changes go to the slide-editor agent, one slide at a time (several at once for a section or the deck), and every result is checked against the ledger.
4. Research again (rare) runs through the pipeline's own job.
Before anything changes, the deck is saved (feedback.snapshot) so the whole request can be undone with one click. One slide and no research: the answer comes back at
once (mode "done"); anything bigger runs as a job (mode "job") whose summary is kept with the job (progress.result)."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor

from ..core.slides import clean_slide_style, clean_style, merge_style, normalise
from ..models import Event, Slide
from . import feedback
from . import slides as svc
from .ctx import Context, StateError, get_report, log_event, outline, require_state
from .jobs import Busy, Progress
from .runner import AgentCallFailed

MAX_PARALLEL = 4
SLIDE_STYLE_COLORS = ("title", "primary")  # what a single slide can have in its own colour: its headline


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


# ---------------------------------------------------------------------------------------------- reading the deck for the planner
def _content_of(spec: dict) -> list[str]:
    out = []
    for b in spec.get("blocks", []):
        t = b.get("type")
        if t == "bullets":
            out.append(f"bullets({len(b.get('items', []))})")
        elif t == "table":
            out.append(f"table({len(b.get('rows', []))}x{len(b.get('header') or (b.get('rows') or [[]])[0])})")
        elif t == "chart":
            out.append(f"chart({(b.get('chart') or {}).get('type', '')})")
        elif t == "kpis":
            out.append(f"kpis({len(b.get('items', []))})")
        else:
            out.append(t or "block")
    return out


def _preview(spec: dict) -> str:
    parts: list[str] = []
    for b in spec.get("blocks", []):
        if b.get("type") == "bullets":
            parts += [i.get("text", "") for i in b.get("items", [])]
        elif b.get("type") == "callout":
            parts.append(b.get("text", ""))
        elif b.get("type") == "kpis":
            parts += [f"{i.get('value', '')} {i.get('label', '')}" for i in b.get("items", [])]
    return " | ".join(p for p in parts if p)[:240]


def _scope_ids(rows: list[Slide], scope: str, slide_id: str | None, section_key: str | None) -> list[str]:
    free = [x for x in rows if x.kind not in svc.LOCKED_KINDS]
    if scope == "slide":
        return [x.id for x in free if x.id == slide_id]
    if scope == "section":
        return [x.id for x in free if x.section_key == section_key]
    return [x.id for x in free]


def _planner_input(s, r, rows: list[Slide], text: str, scope: str, slide_id: str | None, section_key: str | None, allowed: list[str]) -> tuple[dict, dict[str, str]]:
    titles = {o.key: o.title for o in outline(s, r.id)}
    sys_titles = {"_title": _t(r.lang, "Titel", "Title"), "_summary": _t(r.lang, "Management Summary", "Executive summary"), "_decision": _t(r.lang, "Beschluss", "Decision"),
                  "_sources": _t(r.lang, "Quellen", "Sources"), "_changes": _t(r.lang, "Änderungen", "Changes")}
    slides = []
    for n, x in enumerate(rows, 1):
        spec = x.spec or {"layout": x.layout or "bullets", "title": x.title, "blocks": []}
        slides.append({"id": x.id, "index": n, "section_key": x.section_key, "section": titles.get(x.section_key) or sys_titles.get(x.section_key, x.section_key), "kind": x.kind,
                       "locked": x.kind in svc.LOCKED_KINDS, "layout": spec.get("layout", ""), "title": x.title, "content": _content_of(spec), "preview": _preview(spec),
                       "style": clean_slide_style(spec.get("style"))})
    payload = {"lang": r.lang, "instruction": text, "scope": scope, "selected_slide_id": slide_id, "selected_section_key": section_key, "slides": slides,
               "sections": [[o.key, o.title] for o in outline(s, r.id)], "allowed_slide_ids": allowed, "style": clean_style(r.deck_style)}
    return payload, titles


def _plan(ctx: Context, rid: str, payload: dict) -> dict:
    try:
        return ctx.runner.run_env("edit-planner", payload, report_id=rid)["output"]
    except AgentCallFailed:
        return ctx.runner.run_env("edit-planner", payload, report_id=rid)["output"]


# ---------------------------------------------------------------------------------------------- what was asked before (the conversation)
RECENT_REQUESTS = 5


def _clip(v, n: int = 300) -> str:
    return " ".join(str(v or "").split())[:n]


def _target_of(scope: str, op: dict, allowed: list[str], pos: dict[str, int], titles: dict[str, str], section: str = "") -> str:
    ids = [i for i in (op.get("slide_ids") or ([op["slide_id"]] if op.get("slide_id") else [])) if i in pos]
    if ids:
        return ", ".join(f"slide {pos[i]} “{_clip(titles.get(i, ''), 50)}”" for i in ids[:6]) + (" …" if len(ids) > 6 else "")
    if op.get("op") == "set_style" and scope == "deck":
        return "the whole deck"
    if op.get("op") == "set_style" and scope == "section":
        return f"the slides of the section “{section}”"
    return ", ".join(f"slide {pos[i]} “{_clip(titles.get(i, ''), 50)}”" for i in allowed[:6] if i in pos)


def _did(op: dict, scope: str, allowed: list[str], pos: dict[str, int], titles: dict[str, str]) -> dict:
    """One operation of a plan, short, for the next request to see: what kind, on what, how."""
    out = {"op": op["op"], "on": _target_of(scope, op, allowed, pos, titles)}
    if op["op"] in ("edit_slides", "add_slide", "rerun") and op.get("instruction"):
        out["instruction"] = _clip(op["instruction"])
    if op["op"] == "set_style":
        out["style"] = clean_style(op.get("style") or {})
    if op["op"] == "move_slide":
        out["to_index"] = op.get("to_index")
    return out


def _recent(s, rid: str) -> list[dict]:
    """The reviewer's last requests on this deck, oldest first, with what was done and whether it was taken back, so that "make it shorter" after "make the headline red" is understood."""
    evs = s.query(Event).filter(Event.report_id == rid, Event.kind.in_(["ask_ai_done", "ask_ai_clarify", "ask_ai_undone"])).order_by(Event.created_at.desc(), Event.id.desc()).limit(40).all()
    out: list[dict] = []
    undo = 0  # an undo takes back the newest change that is not taken back yet
    for e in evs:  # newest first
        p = e.payload or {}
        if e.kind == "ask_ai_undone":
            undo += 1
        elif e.kind == "ask_ai_clarify":
            out.append({"request": p.get("text", ""), "scope": p.get("scope", ""), "target": p.get("target", ""), "did": [], "result": "The assistant asked: " + _clip(p.get("question", "")), "undone": False})
        elif p.get("changed") is False:
            out.append({"request": p.get("text", ""), "scope": p.get("scope", ""), "target": p.get("target", ""), "did": p.get("ops", []), "result": "Nothing was changed. " + _clip(p.get("needs", ""), 200), "undone": False})
        else:
            gone = undo > 0
            undo = max(0, undo - 1)
            out.append({"request": p.get("text", ""), "scope": p.get("scope", ""), "target": p.get("target", ""), "did": p.get("ops", []), "result": _clip(p.get("summary", ""), 300), "undone": gone})
        if len(out) >= RECENT_REQUESTS:
            break
    return list(reversed(out))


# ---------------------------------------------------------------------------------------------- entry point
def ask(ctx: Context, rid: str, text: str, scope: str, slide_id: str | None = None, section_key: str | None = None) -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("write what should change")
    if scope not in ("slide", "section", "deck"):
        raise ValueError("scope must be slide, section or deck")
    if scope == "slide" and not slide_id:
        raise ValueError("choose a slide")
    if scope == "section" and not section_key:
        raise ValueError("choose a section")
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        lang = r.lang
        rows = svc.ordered(s, rid, r.version_no)
        if scope == "slide" and not any(x.id == slide_id for x in rows):
            raise StateError("this slide does not exist any more")
        allowed = _scope_ids(rows, scope, slide_id, section_key)
        payload, titles = _planner_input(s, r, rows, text, scope, slide_id, section_key, allowed)
        payload["recent"] = _recent(s, rid)  # before this request is logged: the conversation so far
        pos_now = {x.id: i + 1 for i, x in enumerate(rows)}
        where = _target_of(scope, {}, allowed, pos_now, {x.id: x.title for x in rows}, titles.get(section_key or "", ""))
        log_event(s, rid, "ask_ai", scope=scope, slide=slide_id, section=section_key, text=text[:300])
    if ctx.jobs.active(rid):
        raise Busy("another step is still running for this report")
    try:
        plan = _plan(ctx, rid, payload)
    except Exception as e:  # noqa: BLE001  the person gets a sentence, not a stack trace
        return {"mode": "none", "error": _t(lang, "Der KI-Assistent konnte die Anfrage gerade nicht verarbeiten. Bitte noch einmal versuchen.", "The AI assistant could not process the request just now. Please try again."),
                "detail": f"{e.__class__.__name__}: {e}"[:300], "notes": []}
    ops = [o for o in plan.get("ops", []) if o.get("op")]
    if not ops:
        question = plan.get("clarification") or _t(lang, "Was genau soll geändert werden?", "What exactly should be changed?")
        with ctx.db.session() as s:
            log_event(s, rid, "ask_ai_clarify", text=text[:300], scope=scope, target=where, question=question[:300])  # the answer to the question is a follow-up
        return {"mode": "none", "clarification": question, "notes": plan.get("notes", [])}
    units = sum(len(o.get("slide_ids") or []) for o in ops if o["op"] == "edit_slides") + sum(1 for o in ops if o["op"] == "add_slide")
    reruns = [o for o in ops if o["op"] == "rerun"]
    if reruns or units > 1:
        label = [titles.get(o.get("section_key") or "", o.get("section_key") or "") for o in reruns] or [x["title"] for x in payload["slides"] if x["id"] in allowed][:6]
        job = ctx.jobs.submit(rid, "ask", lambda prog: prog.set_result(execute(ctx, rid, text, scope, allowed, ops, plan.get("notes", []), prog, where)))
        return {"mode": "job", "job_id": job, "sections": [x for x in label if x], "rewrites": bool(reruns), "notes": plan.get("notes", [])}
    return execute(ctx, rid, text, scope, allowed, ops, plan.get("notes", []), None, where)


# ---------------------------------------------------------------------------------------------- doing it
def _slide_style_patch(patch: dict) -> tuple[dict, list[str]]:
    """What of a style change a single slide can have: its headline colour and no footer / no page number. The rest is for the whole deck."""
    out: dict = {}
    colors = patch.get("colors") or {}
    c = next((colors[k] for k in SLIDE_STYLE_COLORS if colors.get(k)), None)
    if c:
        out["title_color"] = c
    if colors.get("primary"):
        out["primary_color"] = colors["primary"]  # "a different colour" for a slide: headline, table header and key figures
    if patch.get("table"):
        out["table"] = patch["table"]
    ft = patch.get("footer") or {}
    if ft.get("show") is False:
        out["hide_footer"] = True
    elif ft.get("show") is True:
        out["hide_footer"] = False
    if ft.get("page_number") is False:
        out["hide_page_number"] = True
    elif ft.get("page_number") is True:
        out["hide_page_number"] = False
    rest = [k for k in ("fonts", "accent", "text", "muted") if patch.get(k)] + [f"colors.{k}" for k in colors if k not in SLIDE_STYLE_COLORS] + [f"footer.{k}" for k in ft if k in ("source_line", "text")]
    return out, rest


def _set_style(ctx: Context, rid: str, op: dict, scope: str, allowed: list[str], lang: str) -> tuple[bool, list[str], str]:
    """Returns (changed, needs, what was done). Whole deck: Report.deck_style; otherwise the style of the slides concerned."""
    patch = clean_style(op.get("style") or {})
    if not patch:
        return False, [_t(lang, "Die Gestaltungsänderung war nicht eindeutig (Farbe, Schrift oder Fußzeile).", "The look change was not clear (colour, font or footer).")], ""
    named = [i for i in op.get("slide_ids") or [] if i in allowed]
    with ctx.db.session() as s:
        r = get_report(s, rid)
        rows = svc.ordered(s, rid, r.version_no)
        if not named and scope == "deck":
            r.deck_style = merge_style(r.deck_style, patch) or None
            for x in rows:  # a look chosen for the whole deck replaces what single slides had chosen for the same thing
                st = clean_slide_style((x.spec or {}).get("style"))
                drop = (["title_color"] if "title" in patch.get("colors", {}) or "primary" in patch.get("colors", {}) else []) + (["primary_color"] if "primary" in patch.get("colors", {}) else []) + (["table"] if patch.get("table") else []) + \
                       (["hide_footer"] if "show" in patch.get("footer", {}) else []) + (["hide_page_number"] if "page_number" in patch.get("footer", {}) else [])
                if any(k in st for k in drop):
                    spec = copy.deepcopy(x.spec)
                    left = {k: v for k, v in st.items() if k not in drop}
                    if left:
                        spec["style"] = left
                    else:
                        spec.pop("style", None)
                    x.spec = spec
            return True, [], _t(lang, "Gestaltung für die ganze Präsentation geändert.", "Changed the look of the whole deck.")
        slide_patch, rest = _slide_style_patch(patch)
        targets = named or allowed
        needs = [_t(lang, f"{', '.join(rest)} gilt nur für die ganze Präsentation – dafür „Gesamte Präsentation“ wählen.", f"{', '.join(rest)} applies to the whole deck only – choose “Whole deck” for that.")] if rest else []
        if not slide_patch:
            return False, needs, ""
        n = 0
        for x in rows:
            if x.id not in targets:
                continue
            spec = copy.deepcopy(x.spec) if x.spec else normalise({"layout": x.layout or "bullets", "title": x.title, "blocks": []}, lang)[0]
            st = clean_slide_style(spec.get("style"))
            for k, v in slide_patch.items():
                if v is False:
                    st.pop(k, None)
                elif k == "table":
                    st["table"] = {**st.get("table", {}), **v}  # a new header colour keeps the look chosen before, and the other way round
                else:
                    st[k] = v
            if st:
                spec["style"] = st
            else:
                spec.pop("style", None)
            x.spec = spec
            n += 1
        return n > 0, needs, _t(lang, f"Gestaltung für {n} Folie(n) geändert.", f"Changed the look of {n} slide(s).")


def _compute_unit(ctx: Context, rid: str, unit: dict) -> dict:
    try:
        rev = svc.compute_revision(ctx, rid, unit["instruction"], sid=unit.get("sid"), spec=unit.get("spec"), section_key=unit.get("section_key"), position=unit.get("position", ""),
                                   all_claims=unit.get("all_claims", False))
        return {**unit, "rev": rev}
    except Exception as e:  # noqa: BLE001  one slide failing must not lose the others
        return {**unit, "error": f"{e.__class__.__name__}: {e}"[:300]}


def execute(ctx: Context, rid: str, text: str, scope: str, allowed: list[str], ops: list[dict], notes: list[str], prog: Progress | None, where: str = "") -> dict:
    """Carries out the operations of a plan and returns the answer (mode "done"). The deck is saved first so that everything can be undone together."""
    def step(msg: str, done: int | None = None, total: int | None = None) -> None:
        if prog:
            prog.update(msg, done, total, message=msg)

    with ctx.db.session() as s:
        r = get_report(s, rid)
        lang = r.lang
        ver = r.version_no
        before = svc.ordered(s, rid, ver)
        titles = {x.id: x.title for x in before}
        pos0 = {x.id: i + 1 for i, x in enumerate(before)}  # the numbers of the slides as the reviewer saw them when asking
    brief_ops = [_did(o, scope, allowed, pos0, titles) for o in ops]
    rerun_ops = [o for o in ops if o["op"] == "rerun" and o.get("section_key")]
    snap = feedback.snapshot(ctx, rid, [o["section_key"] for o in rerun_ops], text[:120], slides=True)
    changed: list[dict] = []
    needs: list[str] = []
    warnings: list[str] = []
    done_text: list[str] = []
    touched = False
    try:
        # 1. looks
        for op in [o for o in ops if o["op"] == "set_style"]:
            step(_t(lang, "Gestaltung anpassen …", "Changing the look …"))
            ok, n, what = _set_style(ctx, rid, op, scope, allowed, lang)
            touched |= ok
            needs += n
            if what:
                done_text.append(what)
        # 2. content: edits and new slides, several at once
        units: list[dict] = []
        with ctx.db.session() as s:
            rows = svc.ordered(s, rid, ver)
            pos = {x.id: i + 1 for i, x in enumerate(rows)}
            sec_of = {x.id: x.section_key for x in rows}
            lang_spec = normalise({"layout": "bullets", "title": "", "blocks": []}, lang)[0]
        for op in ops:
            if op["op"] == "edit_slides":
                for sid in [i for i in op.get("slide_ids") or [] if i in allowed]:
                    units.append({"kind": "edit", "sid": sid, "instruction": op.get("instruction", ""), "position": f"slide {pos.get(sid, '?')} of {len(pos)}", "all_claims": scope == "deck"})
            elif op["op"] == "add_slide":
                after = op.get("after_slide_id")
                key = sec_of.get(after) or ""
                units.append({"kind": "add", "after": after, "instruction": op.get("instruction", ""), "spec": copy.deepcopy(lang_spec), "section_key": key if not key.startswith("_") else None,
                              "position": f"new slide after slide {pos.get(after, len(pos))} of {len(pos)}", "all_claims": True})
        if units:
            step(_t(lang, f"{len(units)} Folie(n) werden überarbeitet …", f"Revising {len(units)} slide(s) …"), 0, len(units))
            if len(units) == 1:
                results = [_compute_unit(ctx, rid, units[0])]
            else:
                with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(units))) as pool:
                    results = list(pool.map(lambda u: _compute_unit(ctx, rid, u), units))
            with ctx.db.session() as s:
                for n, u in enumerate(results, 1):
                    rev = u.get("rev")
                    name = titles.get(u.get("sid") or "", "") or _t(lang, "neue Folie", "new slide")
                    if not rev:
                        needs.append(f"{name}: " + _t(lang, "konnte nicht überarbeitet werden – bitte noch einmal versuchen.", "could not be revised – please try again."))
                        continue
                    warnings += rev["warnings"]
                    needs += [f"{name}: {m}" for m in rev["needs"]]
                    if not rev["changed"]:
                        continue
                    if u["kind"] == "edit":
                        x = svc._slide(s, rid, u["sid"], ver)
                        svc._apply(x, rev["new"])
                        last = x
                    else:
                        last = svc.insert_after(s, rid, ver, u.get("after"), rev["new"], section_key=u.get("section_key"))
                    for ex in rev["extras"]:
                        last = svc.insert_after(s, rid, ver, last.id, ex)
                    touched = True
                    changed.append({"id": last.id if u["kind"] == "add" else u["sid"], "title": rev["new"].get("title", ""), "summary": rev["summary"], "added": u["kind"] == "add"})
                    if rev["summary"]:
                        done_text.append(f"{name}: {rev['summary']}" if u["kind"] == "edit" else rev["summary"])
            step(_t(lang, "Folien übernommen.", "Slides updated."), len(units), len(units))  # outside the transaction: the progress is written to the same database
        # 3. structure
        for op in [o for o in ops if o["op"] == "delete_slides"]:
            for sid in [i for i in op.get("slide_ids") or [] if i in allowed]:
                try:
                    svc.delete_slide(ctx, rid, sid, build=False)
                    touched = True
                    done_text.append(_t(lang, f"Folie „{titles.get(sid, '')}“ gelöscht.", f"Deleted slide “{titles.get(sid, '')}”."))
                except StateError as e:
                    needs.append(f"{titles.get(sid, '')}: {e}")
        for op in [o for o in ops if o["op"] == "move_slide"]:
            sid, to = op.get("slide_id"), op.get("to_index")
            if sid in allowed and to:
                try:
                    svc.move_slide(ctx, rid, sid, int(to) - 1, build=False)
                    touched = True
                    done_text.append(_t(lang, f"Folie „{titles.get(sid, '')}“ verschoben.", f"Moved slide “{titles.get(sid, '')}”."))
                except StateError as e:
                    needs.append(f"{titles.get(sid, '')}: {e}")
        if touched:
            svc.build_deck_file(ctx, rid)
        # 4. research again (a job, so there is a progress to report to)
        if rerun_ops and prog:
            plan = feedback.plan_of([{"action": "rerun", "section_key": o["section_key"], "rerun_from": o.get("rerun_from") or "analysis", "instruction": o.get("instruction", "")} for o in rerun_ops])
            step(_t(lang, "Neue Recherche und Analyse …", "Researching and analysing again …"))
            feedback.run_reruns(ctx, rid, prog, plan)
            touched = True
            done_text.append(_t(lang, f"{len(plan['collect']) + len(plan['analyse']) + len(plan['slides'])} Abschnitt(e) neu erstellt.", f"Rewrote {len(plan['collect']) + len(plan['analyse']) + len(plan['slides'])} section(s)."))
    except Exception:
        feedback.recover_state(ctx, rid)
        if not touched:
            feedback.drop_snapshot(ctx, snap)
        raise
    if not touched:
        feedback.drop_snapshot(ctx, snap)
    with ctx.db.session() as s:
        log_event(s, rid, "ask_ai_done", changed=touched, slides=len(changed), text=text[:300], scope=scope, target=where, ops=brief_ops,
                  summary=(" ".join(done_text) if touched else "")[:600], needs=" ".join(needs)[:300])
    return {"mode": "done", "changed": touched, "summary": " ".join(done_text) if touched else "", "slides": changed, "needs": needs, "warnings": warnings, "notes": notes,
            "undo": touched}
