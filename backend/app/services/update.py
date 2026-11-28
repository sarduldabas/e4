"""Material added after the first draft: read only what is new, show what it changes, update only the sections the author picks.

  read    the new files (and links) are screened, read and extracted like the first material, and their pictures looked at. Nothing in the draft changes.
  impact  per section: new findings, figures that differ from what was found before, open questions the new material may answer, new pictures, edited slides at risk
  apply   for the sections the author ticks: analysis and slides are written again with the new evidence, everything else stays; the whole step can be undone (Ask AI undo)
Cost: extraction of the new files only, plus the analysis and slide writing of the ticked sections. The research planner, gap rounds, the storyline of the other
sections and everything the author did not tick are not run again.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from ..models import Asset, Evidence, FileRow, Report, SectionDraft, Slide, Source
from . import assets as assets_svc
from . import feedback, frame as frame_svc
from .analyse import run_analyse
from .collect import _Round
from .ctx import Context, NotFound, StateError, get_report, log_event, outline, require_state
from .generate import auto_approve, run_generate
from .jobs import Progress

_W = re.compile(r"[^\W_]{4,}")


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


def _words(text: str) -> set[str]:
    return {w.lower()[:6] for w in _W.findall(text or "")}


def pending_files(ctx: Context, rid: str) -> list[dict]:
    """Uploaded files that have not been read yet (added after the first draft)."""
    with ctx.db.session() as s:
        read = {x.file_id for x in s.query(Source).filter_by(report_id=rid).all() if x.file_id}
        return [{"id": f.id, "name": f.name, "kind": f.kind, "size": f.size, "info": f.info} for f in s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role.in_(["source", "prior_report"])).all()
                if f.id not in read]


def _conflicts(new: list[Evidence], old: list[Evidence]) -> list[dict]:
    """New figures that differ from an earlier figure about the same thing (same entity, unit and period)."""
    out = []
    index: dict[tuple, list[Evidence]] = {}
    for e in old:
        if e.value is not None and e.entity:
            index.setdefault((e.entity.casefold().strip(), (e.unit or "").casefold(), (e.period or "").casefold()), []).append(e)
    for e in new:
        if e.value is None or not e.entity:
            continue
        for o in index.get((e.entity.casefold().strip(), (e.unit or "").casefold(), (e.period or "").casefold()), []):
            if abs(e.value - o.value) > 0.01 * max(abs(o.value), 1e-9):
                out.append({"entity": e.entity, "unit": e.unit or "", "period": e.period or "", "new": e.value, "old": o.value, "new_statement": e.statement[:200], "old_statement": o.statement[:200]})
                break
    return out


def _level(n_new: int, n_numbers: int, conflicts: int, answers: int, pictures: int) -> str:
    if conflicts or answers or n_new >= 6 or n_numbers >= 3:
        return "high"
    if n_new >= 2 or pictures:
        return "medium"
    return "low" if n_new else "none"


def read_new(ctx: Context, rid: str, prog: Progress, links: list[str] | None = None) -> str:
    """Reads the new material and works out what it changes. Returns the id of the update record. The draft itself is not touched."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        lang = r.lang
        base = {"lang": lang, "topic": r.topic or r.title}
        secs = [{"key": o.key, "title": o.title, "purpose": o.purpose, "required_inputs": o.required_inputs} for o in outline(s, rid)]
        brief = r.analysis_brief
        known = {x.ref for x in s.query(Source).filter_by(report_id=rid).all()}
        parsed = [x.id for x in s.query(Source).filter_by(report_id=rid, status="parsed").all()]
        before_ev = {e.id for e in s.query(Evidence).filter_by(report_id=rid).all()}
        before_assets = {a.id for a in s.query(Asset).filter_by(report_id=rid).all()}
        read_ids = {x.file_id for x in s.query(Source).filter_by(report_id=rid).all() if x.file_id}
        uploads = [f for f in s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role.in_(["source", "prior_report"])).all() if f.id not in read_ids]
        names = [f.name for f in uploads]
        s.expunge_all()
    links = [u for u in (links or []) if u and u not in known][:10]
    if not uploads and not links:
        raise StateError(_t(lang, "Es gibt kein neues Material zu lesen.", "There is no new material to read."))
    sections = frame_svc.enrich(secs, brief)
    rnd = _Round(ctx, rid, prog, base, sections, lang)
    rnd.known_refs = known
    rnd.brief = brief
    for sid in parsed:  # what is read stays read
        rnd.extracted.add(sid)
        rnd.origin_of.setdefault(sid, "document")
    prog.update("reading", 0, 4, _t(lang, "Neues Material lesen", "Reading the new material"))
    rnd.add_own(uploads, links)
    rnd.process()
    prog.update("assets", 2, 4, _t(lang, "Bilder prüfen", "Looking at pictures"))
    assets_svc.assess(ctx, rid, base, sections)
    assets_svc.chart_evidence(ctx, rid, sections)
    with ctx.db.session() as s:
        new_asset_ids = {a.id for a in s.query(Asset).filter_by(report_id=rid).all() if a.id not in before_assets}
    assets_svc.curate_new(ctx, rid, base, sections, new_asset_ids)
    prog.update("impact", 3, 4, _t(lang, "Auswirkungen prüfen", "Working out what changes"))
    with ctx.db.session() as s:
        ev = s.query(Evidence).filter_by(report_id=rid, status="active").all()
        new_ev = [e for e in ev if e.id not in before_ev]
        old_ev = [e for e in ev if e.id in before_ev]
        new_srcs = [x for x in s.query(Source).filter_by(report_id=rid).all() if x.ref in {f"upload:{f.id}" for f in uploads} | set(links)]
        drafts = {d.section_key: d for d in s.query(SectionDraft).filter_by(report_id=rid, version_no=get_report(s, rid).version_no).all()}
        edited: dict[str, int] = {}
        for x in s.query(Slide).filter_by(report_id=rid, version_no=get_report(s, rid).version_no).all():
            if x.user_edited and not x.section_key.startswith("_"):
                edited[x.section_key] = edited.get(x.section_key, 0) + 1
        pics: dict[str, int] = {}
        for a in s.query(Asset).filter_by(report_id=rid).all():
            if a.id in new_asset_ids and a.chosen and a.section_key and a.kind == "image" and a.treatment != "discard":
                pics[a.section_key] = pics.get(a.section_key, 0) + 1
        impact: dict[str, dict] = {}
        for sec in sections:
            key = sec["key"]
            mine = [e for e in new_ev if e.section_key == key]
            if not mine and not pics.get(key):
                continue
            conf = _conflicts(mine, old_ev)
            qs = [q for q in ((drafts[key].quality or {}).get("questions", []) if key in drafts else []) if q.get("status") != "answered"]
            texts = [_words(e.statement) for e in mine]
            may = [q["text"] for q in qs if (qw := _words(q["text"])) and any(len(qw & tw) / len(qw) >= 0.34 for tw in texts)][:4]
            n_num = sum(1 for e in mine if e.value is not None)
            impact[key] = {"title": sec["title"], "new": len(mine), "numbers": n_num, "conflicts": conf[:5], "may_answer": may, "pictures": pics.get(key, 0), "edited_slides": edited.get(key, 0),
                           "examples": [e.statement[:180] for e in sorted(mine, key=lambda e: -e.confidence)[:3]], "level": _level(len(mine), n_num, len(conf), len(may), pics.get(key, 0))}
        general = [e for e in new_ev if e.section_key not in impact and e.section_key not in {x["key"] for x in sections}]
        failed = [{"title": x.title, "error": (x.error or "")[:160]} for x in new_srcs if x.status == "failed"]
        record = {"id": "mu-" + uuid.uuid4().hex[:8], "created": datetime.now(timezone.utc).isoformat(), "files": names, "links": links, "status": "pending",
                  "sources": [{"id": x.id, "title": x.title, "status": (x.info or {}).get("status", x.status), "warnings": ((x.info or {}).get("warnings") or [])[:3]} for x in new_srcs if x.status != "failed"],
                  "failed": failed, "evidence_new": len(new_ev), "evidence_unassigned": len(general), "pictures_new": sum(pics.values()), "sections": impact, "applied": [], "result": None}
        r = get_report(s, rid)
        r.material_updates = [record, *list(r.material_updates or [])][:20]
        log_event(s, rid, "material_read", files=len(names), links=len(links), evidence=len(new_ev), sections=len(impact))
    prog.update("done", 4, 4, _t(lang, "Neues Material gelesen", "New material read"))
    return record["id"]


def updates(ctx: Context, rid: str) -> list[dict]:
    with ctx.db.session() as s:
        return list(get_report(s, rid).material_updates or [])


def _set(ctx: Context, rid: str, uid: str, **fields) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        rows = list(r.material_updates or [])
        for i, u in enumerate(rows):
            if u["id"] == uid:
                rows[i] = {**u, **fields}
                r.material_updates = rows
                return rows[i]
    raise NotFound(uid)


def dismiss(ctx: Context, rid: str, uid: str) -> dict:
    return _set(ctx, rid, uid, status="dismissed")


def _instruction(lang: str, u: dict, key: str, edited: int) -> tuple[str, str]:
    """(for the analysis, for the slides)"""
    info = u["sections"].get(key, {})
    names = ", ".join(u["files"] + u["links"])[:300]
    conf = "; ".join(f"{c['entity']}: {c['old']:g} → {c['new']:g}{(' ' + c['unit']) if c['unit'] else ''}" for c in info.get("conflicts", []))
    ana = _t(lang, f"Neues Material wurde ergänzt ({names}). Berücksichtige die neuen Belege, behalte was weiterhin gilt. ", f"New material was added ({names}). Use the new evidence and keep what still holds. ")
    if conf:
        ana += _t(lang, f"Neue Zahlen weichen von früheren ab ({conf}): nenne beide mit Quelle und sage, welche gilt. ", f"New figures differ from earlier ones ({conf}): state both with their source and say which applies. ")
    if info.get("may_answer"):
        ana += _t(lang, "Das neue Material kann diese offenen Fragen beantworten: ", "The new material may answer these open questions: ") + " | ".join(info["may_answer"]) + ". "
    sl = _t(lang, "Das Material wurde ergänzt. Behalte Aufbau und Wortlaut der bisherigen Folien, wo sich nichts ändert; ergänze und korrigiere nur, was die neuen Erkenntnisse betrifft. ",
            "Material was added. Keep the structure and wording of the existing slides where nothing changes; add and correct only what the new findings affect. ")
    if edited:
        sl += _t(lang, f"{edited} Folie(n) wurden vom Autor bearbeitet: ihren Wortlaut beibehalten. ", f"{edited} slide(s) were edited by the author: keep their wording. ")
    return ana.strip(), sl.strip()


def apply(ctx: Context, rid: str, prog: Progress, uid: str, keys: list[str]) -> None:
    """Writes the analysis and the slides again for the chosen sections only, with the new evidence; undoable with the Ask AI undo."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
        lang = r.lang
        u = next((x for x in (r.material_updates or []) if x["id"] == uid), None)
        if not u:
            raise NotFound(uid)
        valid = {o.key for o in outline(s, rid)}
    keys = [k for k in dict.fromkeys(keys) if k in valid]
    if not keys:
        raise StateError(_t(lang, "Bitte mindestens einen Abschnitt wählen.", "Please choose at least one section."))
    insts = {k: _instruction(lang, u, k, u["sections"].get(k, {}).get("edited_slides", 0)) for k in keys}
    feedback.snapshot(ctx, rid, keys, _t(lang, "Neues Material einarbeiten", "Add new material")[:120], slides=True)
    try:
        run_analyse(ctx, rid, prog, only=keys, instructions={k: v[0] for k, v in insts.items()})
        auto_approve(ctx, rid, only=keys)
        run_generate(ctx, rid, prog, only=keys, instructions={k: v[1] for k, v in insts.items()})
    except Exception:
        feedback.recover_state(ctx, rid)
        raise
    _set(ctx, rid, uid, status="applied", applied=keys, result={"sections": keys, "at": datetime.now(timezone.utc).isoformat()})
    with ctx.db.session() as s:
        log_event(s, rid, "material_applied", sections=keys)
