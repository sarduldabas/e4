"""The template as the structure of the report.

An uploaded PowerPoint template is final: each of its slides is a frame (core/slides/frames.py), the report keeps all of them in order, and the sections of the outline ARE the
frames that have something to fill. If only a previous report is uploaded (as PowerPoint), it is read the same way and its frames become the structure. If both are uploaded,
the template governs and the previous report is only a reference for depth. Only without any PowerPoint reference does the outline come from the topic.
Nothing here asks a language model for the structure: it is read in code, so it cannot be reworded, merged or dropped.
"""
from __future__ import annotations

import json
import re
import unicodedata

from ..core.slides import frames as fr
from ..models import FileRow
from .ctx import Context

PPT = ("pptx", "potx")
SYSTEM_ROLES = {"summary": "_summary", "decision": "_decision", "sources": "_sources"}


def slug(text: str) -> str:
    t = text.lower().replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()).strip("-")[:40] or "section"


def source(s, rid: str) -> tuple[FileRow | None, str]:
    """(file, "template" | "previous"): the PowerPoint file whose slides are the frames of the report. (None, "none") when there is no PowerPoint reference."""
    tpl = s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role == "template").all()
    if tpl and not any(f.kind in PPT for f in tpl):
        return None, "none"  # the committee's template is a Word or PDF document: the structure is read from it by the analyst, a previous deck must not override it
    for role, tag in (("template", "template"), ("prior_report", "previous")):
        f = s.query(FileRow).filter(FileRow.report_id == rid, FileRow.role == role, FileRow.kind.in_(PPT)).order_by(FileRow.created_at.desc()).first()
        if f:
            return f, tag
    return None, "none"


def plan_of(ctx: Context, rid: str) -> dict | None:
    """The frames of the reference deck (read once, kept next to the file); None when the report has no PowerPoint template or previous report to build on."""
    with ctx.db.session() as s:
        f, mode = source(s, rid)
        if f is None:
            return None
        fid, key, name = f.id, f.key, f.name
    cache = f"reports/{rid}/frames/{fid}-{mode}-v3.json"
    if ctx.store.exists(cache):
        try:
            return json.loads(ctx.store.get(cache))
        except ValueError:
            pass
    plan = fr.analyse(ctx.store.get(key), mode)
    if not fr.usable(plan):
        return None
    plan["file"] = {"id": fid, "name": name}
    ctx.store.put(cache, json.dumps(plan, ensure_ascii=False).encode())
    return plan


# ------------------------------------------------------------------------------------------------------------- sections
def layout_hint(f: dict) -> str | None:
    """The layout of the writer that matches the places of a frame (the writer's blocks then land in the right places)."""
    regs = f["regions"]
    kinds = [r["kind"] for r in regs if r["kind"] != "lead"]
    texts = [r for r in regs if r["kind"] == "text"]
    if not kinds:
        return "bullets"
    if kinds == ["text"]:
        return "bullets"
    if kinds == ["text", "text"]:
        return "two-column"
    if kinds == ["table"]:
        return "table"
    if kinds == ["chart"]:
        return "chart"
    if kinds == ["image"]:
        return "image-full"
    ordered = sorted([r for r in regs if r["kind"] != "lead"], key=lambda r: (r["box"][0], r["box"][1]))
    order = [r["kind"] for r in ordered]
    if sorted(kinds) == ["chart", "text"]:
        return "text-chart" if order[0] == "text" else "chart-text"
    if sorted(kinds) == ["table", "text"]:
        return "table-text"
    if sorted(kinds) == ["image", "text"]:
        return "text-image" if order[0] == "text" else "image-text"
    if sorted(kinds) == ["chart", "table"]:
        return "chart-table"
    return "two-column" if len(texts) >= 2 else None


def describe(f: dict, lang: str) -> str:
    """What the writer must know about the slide it fills: the fixed places, in order, and what the template says about each."""
    de = lang == "de"
    parts = []
    for k, r in enumerate(f["regions"], 1):
        lab = f"„{r['label']}“" if r.get("label") else ("(ohne Überschrift)" if de else "(no label)")
        if r["kind"] in ("text", "lead"):
            what = ("Text" if de else "text") + (f", die Vorlage fragt: {r['prompt']}" if r.get("prompt") and de else f", the template asks: {r['prompt']}" if r.get("prompt") else "")
        elif r["kind"] == "table":
            what = ("Tabelle mit den festen Spalten " if de else "table with the fixed columns ") + " | ".join(r.get("header", []))
        elif r["kind"] == "chart":
            what = ("Diagramm" if de else "chart") + (f" ({r.get('chart_type')})" if r.get("chart_type") else "")
        else:
            what = "Bild" if de else "picture"
        parts.append(f"{k}) {lab}: {what}")
    if not parts:
        return ""
    head = ("FESTE FOLIE DER VORLAGE (Überschrift und Aufbau stehen fest, nur der Inhalt wird eingesetzt). Die Folie hat diese Stellen in dieser Reihenfolge: " if de
            else "FIXED TEMPLATE SLIDE (heading and structure are fixed, only the content is filled in). The slide has these places in this order: ")
    tail = (" Schreibe zu JEDER Stelle genau einen passenden Block in dieser Reihenfolge (Text = bullets/bullets2, Tabelle = table mit genau diesen Spalten, Diagramm = chart) und wähle das passende Layout."
            if de else " Write exactly one matching block for EACH place in this order (text = bullets/bullets2, table = table with exactly these columns, chart = chart) and choose the matching layout.")
    return head + "; ".join(parts) + "." + tail


def required_inputs(f: dict, lang: str) -> list[str]:
    de = lang == "de"
    out = []
    for r in f["regions"]:
        if r["kind"] == "table":
            out.append((f"Tabelle „{r.get('label') or f['title']}“: " if de else f"Table “{r.get('label') or f['title']}”: ") + ", ".join(r.get("header", [])))
        elif r["kind"] == "chart":
            out.append((f"Zahlenreihe für das Diagramm „{r.get('label') or f['title']}“" if de else f"Figures for the chart “{r.get('label') or f['title']}”"))
        elif r["kind"] == "image":
            out.append(f"Bild oder Diagramm für „{r.get('label') or f['title']}“" if de else f"Picture or diagram for “{r.get('label') or f['title']}”")
        elif r.get("prompt"):
            out.append(re.sub(r"^[\[<{(]|[\]>})]$", "", r["prompt"]).strip()[:140])
        elif r.get("label"):
            out.append(r["label"])
    return [x for x in dict.fromkeys(out) if x][:6]


def frame_sections(plan: dict, lang: str) -> list[dict]:
    """The sections of the outline: one per frame with something to fill (the first summary, decision and sources frame belong to the slides the deck writes by itself)."""
    mode = plan.get("mode", "template")
    who = ("Vorlage" if mode == "template" else "Vorbericht") if lang == "de" else ("Template" if mode == "template" else "Previous report")
    taken: set[str] = set()
    keys: set[str] = set()
    out = []
    for f in plan["frames"]:
        role = f["role"]
        if role in SYSTEM_ROLES and SYSTEM_ROLES[role] not in taken:
            taken.add(SYSTEM_ROLES[role])
            continue
        if role not in fr_filled():
            continue
        title = f["title"] or next((r["label"] for r in f["regions"] if r.get("label")), "") or (f"Folie {f['n']}" if lang == "de" else f"Slide {f['n']}")
        labels = [r["label"] for r in f["regions"] if r.get("label")]
        purpose = "; ".join(labels) if labels else next((re.sub(r"^[\[<{(]|[\]>})]$", "", r["prompt"]).strip() for r in f["regions"] if r.get("prompt")), "")
        key = slug(title)  # the analysis finds a section's material by its words: the key carries the title, not just a number
        if key in keys:
            key = f"{key[:34]}-{f['n']}"
        keys.add(key)
        out.append({"key": key, "title": title[:200], "purpose": purpose[:380], "layout": layout_hint(f), "required_inputs": required_inputs(f, lang), "suggested_slides": 1,
                    "guidance": "", "basis": f"{who}, {'Folie' if lang == 'de' else 'slide'} {f['n']}",
                    "rationale": ("Fester Bestandteil der Vorlage: bleibt wörtlich erhalten." if lang == "de" else "Fixed part of the template: kept word for word.") if mode == "template"
                    else ("Aufbau des Vorberichts: wird übernommen, die Überschrift folgt der neuen Aussage." if lang == "de" else "Structure of the previous report: taken over, the heading follows the new message."),
                    "frame": {"n": f["n"], "mode": mode, "role": role, "describe": describe(f, lang)}})
    return out


def fr_filled() -> tuple[str, ...]:
    return ("content", "summary", "decision", "sources")


def overview(plan: dict, lang: str) -> list[dict]:
    """Every slide of the reference deck for the page that shows the structure: what it is and what happens to it."""
    de = lang == "de"
    what = {"cover": ("Titelfolie: bleibt, Titel und Untertitel werden eingesetzt", "Cover: kept, title and subtitle filled in"),
            "closing": ("Schlussfolie: bleibt unverändert", "Closing slide: kept as it is"),
            "agenda": ("Agenda: bleibt unverändert", "Agenda: kept as it is"),
            "static": ("Feste Folie: bleibt unverändert", "Fixed slide: kept as it is"),
            "hidden": ("Ausgeblendete Folie: bleibt unverändert", "Hidden slide: kept as it is"),
            "summary": ("Management Summary: wird aus allen Abschnitten geschrieben", "Management summary: written from all sections"),
            "decision": ("Beschlussfolie: wird aus den Ergebnissen geschrieben", "Decision slide: written from the findings"),
            "sources": ("Quellen: werden eingetragen", "Sources: filled in"),
            "content": ("Abschnitt: wird gefüllt", "Section: filled")}
    return [{"n": f["n"], "role": f["role"], "title": f["title"], "action": what[f["role"]][0 if de else 1],
             "places": [{"label": r.get("label", ""), "kind": r["kind"]} for r in f["regions"]]} for f in plan["frames"]]


def system_frames(plan: dict | list) -> dict[str, int]:
    """Which frame holds the summary / decision / sources slide of the deck (the first of each kind). Takes the plan or the overview kept in the outline info."""
    out: dict[str, int] = {}
    for f in (plan["frames"] if isinstance(plan, dict) else plan):
        key = SYSTEM_ROLES.get(f["role"])
        if key and key not in out:
            out[key] = f["n"]
    return out


def _norm(t: str) -> str:
    return re.sub(r"[\W_]+", " ", (t or "").lower()).strip()


def merge_with_analyst(plan: dict, out: dict, refs: list[dict], lang: str, old_rows: list) -> tuple[dict, list[dict]]:
    """The output of the outline step for a report built on a template deck: (sections, suggestions).
    Sections = the frames (locked) in the template's order, each enriched with what the analyst understood about it (purpose, inputs), plus the sections the author added.
    Suggestions = what the analyst would add on top (not part of the template): shown to the author, off until they are taken in."""
    mode = plan.get("mode", "template")
    secs = frame_sections(plan, lang)
    # the id the analyst gave the reference deck (T1, P1 ...): units are cited as "T1:4"
    counts = {"template": 0, "prior_report": 0}
    ref_id = None
    for r in refs:
        counts[r["role"]] += 1
        if r["role"] == ("template" if mode == "template" else "prior_report") and r.get("name") == (plan.get("file") or {}).get("name"):
            ref_id = f"{'T' if r['role'] == 'template' else 'P'}{counts[r['role']]}"
    by_unit = {}
    for a in out.get("sections", []):
        for u in a.get("units", []):
            by_unit.setdefault(u, a)
    covered: set[int] = set()
    for sec in secs:
        n = sec["frame"]["n"]
        a = by_unit.get(f"{ref_id}:{n}") if ref_id else None
        if a is None:
            continue
        covered.add(id(a))
        if (a.get("purpose") or "").strip():
            sec["purpose"] = a["purpose"].strip()[:400]
        if a.get("required_inputs"):
            sec["required_inputs"] = [x for x in a["required_inputs"] if x][:6] or sec["required_inputs"]
        if (a.get("guidance") or "").strip():
            sec["guidance"] = a["guidance"].strip()
    titles = {_norm(s["title"]) for s in secs}
    sugg: list[dict] = []
    for a in out.get("sections", []):
        if id(a) in covered or _norm(a.get("title", "")) in titles:
            continue
        mine = [u for u in a.get("units", []) if ref_id and u.startswith(ref_id + ":")]
        if mine:
            continue  # a part of the template deck that the analyst grouped with another one: it is in the structure as its own frame
        sugg.append({"title": a["title"], "purpose": a.get("purpose", ""), "required_inputs": a.get("required_inputs", []), "layout": a.get("layout"), "suggested_slides": a.get("suggested_slides", 1),
                     "guidance": a.get("guidance", ""), "basis": a.get("basis", ""), "rationale": a.get("rationale", "")})
    sugg = sugg[:4]
    # sections the author added stay where they were: behind the frame section that preceded them
    have_roles = {f["role"] for f in plan["frames"]}
    ordered_old = sorted(old_rows, key=lambda o: o.position)
    for k, o in enumerate(ordered_old):
        if o.frame or o.origin != "user":
            continue
        prev = next((p.key for p in reversed(ordered_old[:k]) if p.key in {x["key"] for x in secs} or any(y.get("title") == p.title and y.get("user") for y in secs)), None)
        sec = {"key": o.key, "title": o.title, "purpose": o.purpose or "", "layout": o.layout, "required_inputs": o.required_inputs or [], "suggested_slides": o.suggested_slides or 1,
               "guidance": o.guidance or "", "basis": o.basis or "", "rationale": o.rationale or "", "user": True}
        at = next((i + 1 for i, x in enumerate(secs) if x["key"] == prev), None)
        secs.insert(at if at is not None else len(secs), sec)
    for role, key, de, en in (("summary", "summary", "Management Summary", "Executive summary"), ("decision", "decision", "Beschlussfolie", "Decision slide")):
        if role not in have_roles:
            sugg.append({"system": key, "title": de if lang == "de" else en, "purpose": "", "required_inputs": [], "layout": None, "suggested_slides": 1, "guidance": "", "basis": "",
                         "rationale": ("Die Vorlage hat keine solche Folie. Sie wird nur erstellt, wenn Sie sie hinzufügen." if lang == "de" else "The template has no such slide. It is only created if you add it.")})
    return {**out, "sections": secs}, sugg


def system_wanted(ctx: Context, rid: str) -> dict[str, bool]:
    """Which of the slides the deck writes by itself (_summary, _decision, _sources) the report gets. Without a template deck: all. With one: the summary and decision slide only if the template has a slide for them
    or the author switched them on; the sources slide always (an additional slide before the thank-you slide when the template has no place for it)."""
    plan = plan_of(ctx, rid)
    if plan is None:
        return {"_summary": True, "_decision": True, "_sources": True}
    have = system_frames(plan)
    with ctx.db.session() as s:
        from .ctx import get_report
        extras = (get_report(s, rid).outline_info or {}).get("extras", {})
    return {"_summary": "_summary" in have or bool(extras.get("summary")), "_decision": "_decision" in have or bool(extras.get("decision")), "_sources": True}  # the list of sources is evidence, not structure: it follows the sections


def order_positions(plan: list | None, rows: list) -> dict[str, float]:
    """Where each slide group sits in the deck when the template's slides are the frame: the position of its frame (user-added sections follow the frame before them)."""
    pos: dict[str, float] = {}
    if not plan:
        return pos
    sysf = system_frames(plan)
    first = min((o.frame["n"] for o in rows if o.frame), default=None)
    last_n = 0
    k = 0
    for o in sorted(rows, key=lambda o: o.position):
        if o.frame:
            last_n, k = o.frame["n"], 0
            pos[o.key] = last_n * 10
        else:
            k += 1
            pos[o.key] = last_n * 10 + k  # an added section: right behind the frame before it
    last_content = max((o.frame["n"] for o in rows if o.frame), default=0)
    pos["_title"] = -3
    pos["_summary"] = sysf["_summary"] * 10 if "_summary" in sysf else ((first or 1) * 10 - 5)
    pos["_decision"] = sysf["_decision"] * 10 if "_decision" in sysf else last_content * 10 + 5
    pos["_sources"] = sysf["_sources"] * 10 if "_sources" in sysf else 10**6 + 1
    pos["_changes"] = 10**6 + 2
    return pos
