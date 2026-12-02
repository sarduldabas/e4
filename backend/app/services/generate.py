"""Stage 3: slides from approved claims, the PowerPoint file, versions and the 'changes since previous version' list."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from ..core.slides import normalise, numbers_not_in, scrub
from ..core.slides.spec import parse_numbers
from . import assets as assets_svc
from ..models import Asset, Claim, Deck, Flag, SectionDraft, Slide, Source
from . import frame as frame_svc, frameplan
from .outline import section_instructions
from .ctx import brief_text, Context, claim_payload, current_claims, draft_of, get_report, log_event, outline, set_state
from .jobs import Progress
from .numbers import allowed_numbers, section_numbers
from .slides import Ledger, build_deck_file, finish, legacy, put


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


_SUMMARY = re.compile(r"zusammenfassung|summary|management|executive|überblick|overview", re.I)
_DECISION = re.compile(r"beschluss|decision|resolution|entscheidung|empfehlung|recommendation", re.I)


def reference_flags(ctx: Context, rid: str) -> dict:
    """How the template / previous report shapes the executive slides: structure = topic | template | previous | both, and whether it has a summary / decision slide of its own."""
    from .outline import _mode_of, references_of

    try:
        refs = references_of(ctx, rid)
    except Exception:  # noqa: BLE001  an unreadable reference is not a reason to stop the deck
        return {"structure": "topic"}
    titles = [str(u.get("title") or "") for r in refs for u in r.get("units", [])]
    return {"structure": _mode_of(refs), "has_summary": any(_SUMMARY.search(t) for t in titles), "has_decision": any(_DECISION.search(t) for t in titles)}


def table_numbers(assets) -> list[float]:
    """The figures of tables taken from the uploaded documents: exact, grounded in the source file."""
    out: list[float] = []
    for a in assets:
        for row in (a.table or []) if a.kind == "table" else []:
            for cell in row:
                out += parse_numbers(str(cell))
    return out


def chart_numbers(charts: list[dict]) -> list[float]:
    """The values and numeric labels of the previous report's charts: exact figures from an uploaded document, shown as such ("Stand Vorbericht")."""
    out: list[float] = []
    for c in charts:
        for ser in c.get("series", []):
            out += [float(v) for v in ser.get("values", []) if isinstance(v, (int, float))]
        for lab in c.get("labels", []):
            try:
                out.append(float(str(lab).replace(",", ".")))
            except ValueError:
                continue
    return out


def run_generate(ctx: Context, rid: str, prog: Progress, only: list[str] | None = None, instructions: dict[str, str] | None = None) -> None:
    wanted_system = frameplan.system_wanted(ctx, rid)  # a template deck without a summary or decision slide gets none unless the author switched it on
    with ctx.db.session() as s:
        r = get_report(s, rid)
        set_state(s, r, "GENERATING")
        ver, lang = r.version_no, r.lang
        base = {"lang": lang, "topic": r.topic or r.title, "committee": r.committee or None}
        led = Ledger(s, rid, ver)
        have = {x.section_key for x in s.query(Slide).filter_by(report_id=rid, version_no=ver).all()}
        all_secs = outline(s, rid)
        standing = section_instructions(s, rid)  # what the template / previous report and the author say about each section
        secs = [o for o in all_secs if (o.key in only if only else o.key not in have)]
        approved = {o.key: current_claims(s, rid, ver, o.key, ("approved",)) for o in all_secs}
        drafts = {o.key: draft_of(s, rid, o.key, ver) for o in all_secs}
        brief = r.analysis_brief
        srcs = {x.id: x.title for x in s.query(Source).filter_by(report_id=rid).all()}
        picked = {o.key: assets_svc.slide_assets(s, rid, o.key) for o in all_secs}
        ref_charts = assets_svc.reference_charts(s, rid, [(o.key, o.title, o.purpose or "", o.basis or "") for o in all_secs])  # what the previous report showed, by section
        arch_in = {**base, "decision_requested": r.decision_requested or "", "description": brief_text(r), "brief": frame_svc.case_brief(brief), "reference": reference_flags(ctx, rid),
                   "sections": [{"key": o.key, "title": o.title, "headline": drafts[o.key].headline if drafts[o.key] else "", "claims": [claim_payload(c) for c in approved[o.key]],
                                 "open_points": drafts[o.key].open_points if drafts[o.key] else [], "role": frame_svc.frame_of(brief, o.key).get("role", ""),
                                 "visual": frame_svc.frame_of(brief, o.key).get("visual", ""), "has_images": any(a.kind == "image" for a in picked[o.key]),
                                 "open_questions": [q["text"] for q in ((drafts[o.key].quality or {}).get("questions", []) if drafts[o.key] else []) if q["status"] != "answered"][:3]}
                                for o in all_secs if approved[o.key]],
                   "numbers": [n for o in all_secs for n in section_numbers(approved[o.key], led.ev, led.calcs, lang, 8)][:24],
                   "challenges": [f.text[:200] for f in s.query(Flag).filter_by(report_id=rid, version_no=ver, origin="red_team", status="open").limit(8).all()]}
        work = []
        for o in secs:
            claims = approved[o.key]
            if not claims:
                continue
            d = drafts[o.key]
            assets = picked[o.key]
            prev = [x.spec for x in s.query(Slide).filter_by(report_id=rid, version_no=ver, section_key=o.key).order_by(Slide.position).all() if x.spec]
            work.append({"key": o.key, "title": o.title, "claims": claims, "numbers": section_numbers(claims, led.ev, led.calcs, lang),
                         "allowed": allowed_numbers(claims, led.ev, led.calcs) + chart_numbers(ref_charts.get(o.key, [])) + table_numbers(assets),
                         "payload": {**base, "section": {"key": o.key, "title": o.title, "layout": o.layout, "suggested_slides": o.suggested_slides, "headline": d.headline if d else "",
                                                         "claims": [claim_payload(c) for c in claims], "charts": d.charts if d else [], "open_points": d.open_points if d else [],
                                                         "reference_charts": ref_charts.get(o.key, []),
                                                         "assets": [{"id": a.id, "kind": a.kind, "caption": a.caption, "table": a.table, "description": a.description or "", "role": a.role or "",
                                                                    "source": srcs.get(a.source_id, ""), "origin": a.origin or "", "pinned": a.user_choice == "use"} for a in assets]},
                                     "instruction": " ".join(x for x in ((instructions or {}).get(o.key), standing.get(o.key)) if x) or None,
                                     "previous_slides": prev if (instructions or {}).get(o.key) else []}})
        gaps = [(o.key, o.title, (o.purpose or "").strip(), bool(o.frame)) for o in secs if not approved[o.key] and o.key not in have]  # no supported finding and no slide yet: the draft shows the gap instead of leaving it out
        keep_summary = {x.section_key: x for x in s.query(Slide).filter_by(report_id=rid, version_no=ver).all() if x.section_key in ("_summary", "_decision") and x.user_edited}
        all_claims = [c for o in all_secs for c in approved[o.key]]
        all_allowed = allowed_numbers(all_claims, led.ev, led.calcs)
    steps = len(work) + 3
    prog.update("storyline", 0, steps, ("Storyline planen", "Planning the storyline"))
    story = ctx.runner.run("storyline-architect", arch_in, report_id=rid) if work else {}  # nothing to tell a story about without findings
    per = story.get("slides_per_section", {})
    plans = {p["key"]: p for p in story.get("section_plans", [])}
    order = [w["key"] for w in work]

    def write(w):
        f, plan, i = frame_svc.frame_of(brief, w["key"]), plans.get(w["key"], {}), order.index(w["key"])
        payload = {**w["payload"], "numbers": w["numbers"],
                   "storyline": {"deck_title": story.get("deck_title", ""), "summary_title": story["summary"]["title"] if story.get("summary") else "", "index": i + 1, "count": len(work),
                                 "slides": per.get(w["key"], w["payload"]["section"]["suggested_slides"] or 1), "core_question": (brief or {}).get("core_question", ""),
                                 "lead": plan.get("lead", ""), "visual": plan.get("visual", "") or f.get("visual", ""), "role": f.get("role", ""), "questions": f.get("questions", []),
                                 "challenges": f.get("challenges", []), "previous_visuals": [plans.get(k, {}).get("visual", "") for k in order[max(0, i - 2):i]]}}
        return w["key"], write_section(ctx, rid, payload, w["allowed"], lang)

    prog.update("writing slides", 1, steps, (f"{len(work)} Abschnitte", f"Writing {len(work)} sections"))
    done = [1]
    results: dict[str, list[dict]] = {}

    def run_one(w):
        out = write(w)
        done[0] += 1
        prog.update("writing slides", done[0], steps, (f"Abschnitt „{w['title']}“ fertig", f"Section “{w['title']}” done"))
        return out
    with ThreadPoolExecutor(max_workers=max(1, ctx.settings.parallel_sections)) as pool:
        for key, specs in pool.map(run_one, work):
            results[key] = specs

    for g_key, g_title, g_purpose, g_frame in gaps:
        if g_frame:  # a slide of the template without a supported finding: its place shows one short marker (the template's own prompt and the section's purpose are instructions, not content)
            mark = _t(lang, "Offen – hierzu liegt noch kein belegter Inhalt vor.", "Open – no supported content for this yet.")
            results[g_key] = [{"layout": "text-callout", "kind": "content", "title": g_title, "gap": True, "blocks": [{"slot": "callout", "type": "callout", "title": _t(lang, "Noch offen", "Still open"), "text": mark}]}]
            continue
        note = _t(lang, "Noch keine belegten Aussagen. Material oder einen Link ergänzen und diesen Abschnitt neu recherchieren.", "No supported findings yet. Add material or a link and research this section again.")
        # a callout, not bullets: every bullet of the draft cites a finding, and this slide has none. The section's purpose stays visible as its title line.
        results[g_key] = [{"layout": "text-callout", "kind": "content", "title": g_title, "blocks": [{"slot": "callout", "type": "callout", "title": _t(lang, "Noch offen", "Still open"),
                                                                                               "text": (g_purpose + " — " if g_purpose else "") + note}]}]
    with ctx.db.session() as s:
        led = Ledger(s, rid, ver)
        for key, specs in results.items():
            for x in s.query(Slide).filter_by(report_id=rid, version_no=ver, section_key=key).all():
                s.delete(x)
            s.flush()
            for pos, sp in enumerate(specs):
                sp, _ = finish(led, sp, lang)
                put(s, rid, ver, key, pos, sp)
        for key, name in (("_summary", "summary"), ("_decision", "decision")):
            if key in keep_summary:
                continue
            for x in s.query(Slide).filter_by(report_id=rid, version_no=ver, section_key=key).all():
                s.delete(x)
            s.flush()
            raw = story.get(name)
            if raw and wanted_system[key]:
                sp, _ = normalise({**raw, "kind": "summary" if name == "summary" else "decision"}, lang)
                sp, removed = scrub(sp, all_allowed, lang)
                if sp["blocks"]:
                    sp, _ = finish(led, {**sp, "kind": "summary" if name == "summary" else "decision"}, lang)
                    put(s, rid, ver, key, 0, sp)
        d = s.query(Deck).filter_by(report_id=rid, version_no=ver).first()
        if d:
            d.storyline = {"deck_title": story.get("deck_title"), "slides_per_section": per, "section_plans": story.get("section_plans", [])}
    prog.update("building file", steps - 1, steps, ("PowerPoint erstellen", "Building the PowerPoint file"))
    build_deck_file(ctx, rid, full_check=True)
    try:  # a picture the author chose must be on a slide, whatever the writer thought of it
        from . import pictures
        pictures.sync(ctx, rid, [w["key"] for w in work] or None)
    except Exception:  # noqa: BLE001  the draft is complete without it; the library can place it again
        pass
    with ctx.db.session() as s:
        d = s.query(Deck).filter_by(report_id=rid, version_no=ver).first()
        if d:
            d.storyline = {"deck_title": story.get("deck_title"), "slides_per_section": per, "section_plans": story.get("section_plans", [])}
        r = get_report(s, rid)
        set_state(s, r, "DECK_REVIEW")
        log_event(s, rid, "deck_generated", version=ver)
    prog.update("done", steps, steps)


def write_section(ctx: Context, rid: str, payload: dict, allowed: list[float], lang: str) -> list[dict]:
    """The slides of one section: written by the slide-writer, every number checked against the ledger; one repair round, then scrubbing."""
    def check(out: dict):
        specs, issues = [], []
        for i, sl in enumerate(out["slides"]):
            sp, _ = normalise(sl, lang)
            bad = numbers_not_in(sp, allowed)
            specs.append(sp)
            if bad:
                issues.append({"slide": i, "message": _t(lang, f"Die Zahl(en) {', '.join(bad)} stehen nicht in den belegten Aussagen oder Berechnungen. Entferne sie oder nimm nur Zahlen aus 'numbers'.",
                                                         f"The number(s) {', '.join(bad)} are not in the verified claims or calculations. Remove them or use only numbers from 'numbers'.")})
        return specs, issues
    out = ctx.runner.run("slide-writer", payload, report_id=rid)
    specs, issues = check(out)
    if issues:
        out = ctx.runner.run("slide-writer", {**payload, "previous_slides": out["slides"], "issues": issues}, report_id=rid)
        specs, issues = check(out)
    final = []
    for sp in specs:
        sp, _ = scrub(sp, allowed, lang)
        if sp["blocks"]:
            final.append(sp)
    return final


def auto_approve(ctx: Context, rid: str, only: list[str] | None = None) -> int:
    """There is no approval step: what the verifier supports goes into the deck. A claim it flagged stays out and is listed as something to look at;
    the author can take it in with one click. Returns the number of claims that are in."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        n = 0
        for c in current_claims(s, rid, r.version_no, None, ("verified", "approved")):
            if only and c.section_key not in only:
                continue
            if c.status != "approved":
                c.status = "approved"
            n += 1
        total = s.query(Claim).filter_by(report_id=rid, version_no=r.version_no, status="approved").count()
        log_event(s, rid, "claims_taken_in", claims=n, sections=only or "all", total=total)  # none at all is possible: the draft then shows what is missing
        return n
