"""Agent 1: template-analyst. Works out the structure of the new report: from the committee's template, from a previous report, from both, or from the topic alone.

The skeleton of every reference (headings or slides, instructions to the author, table headers, charts, what stands under each) is read in code by the backend
(`backend/app/core/ingest/structure.py`). This agent reasons about what it means: what the committee expects, which parts of a previous report are recurring structure
and which belonged to its own topic, and what the new report needs on top. Its answer is checked in code (every substantive part of a reference is used or explicitly
left out, order of a template kept, no generic inputs, the author's own sections kept) and, if something is wrong, the model is asked again with the list of problems."""
from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ..llm import LlmError
from .core import BaseAgent
from .knowledge import DEFAULT_OUTLINE, TOPICS, classify, i, topic_by_key
from .util import clip, pick, slug, tokens

Lang = Literal["de", "en"]
MAX_SECTIONS = 12
MAX_ROUNDS = 3

# titles of parts that are not sections of the new report: cover, agenda, thanks, appendix ... and the two slides the deck creates by itself
STRUCTURAL = ("agenda", "inhalt", "contents", "table of contents", "thank", "dank", "questions", "fragen", "backup", "appendix", "anhang", "deckblatt", "cover", "titelfolie",
              "title slide", "disclaimer", "vertraulich", "confidential", "impressum", "version", "änderungshistorie", "change history", "revision", "abkürzung", "glossar", "glossary",
              "quellenverzeichnis", "sources", "literatur", "references", "verteiler", "distribution")
AUTOMATIC = ("management summary", "zusammenfassung", "executive summary", "kurzfassung", "management-summary", "beschluss", "decision requested", "beschlussvorschlag",
             "beschlussempfehlung", "decision")
GENERIC = re.compile(r"wichtigsten fakten|key facts|relevante informationen|relevant information|^\s*(infos?|information(en)?|inhalt|content)\s*$", re.I)


# ------------------------------------------------------------------------------------------------ models
class RefUnit(BaseModel):
    n: int
    kind: str = "slide"
    level: int = 1
    title: str | None = None
    section: str | None = None
    page: int | None = None
    layout: str | None = None
    body: list[str] = Field(default_factory=list)  # real content under it (samples)
    instructions: list[str] = Field(default_factory=list)  # texts that tell the author what to write
    table_headers: list[list[str]] = Field(default_factory=list)
    charts: list[str] = Field(default_factory=list)
    images: int = 0
    notes: str = ""
    words: int = 0
    figures: int = 0
    hidden: bool = False


class Reference(BaseModel):
    ref_id: str = ""  # T1, T2 (templates), P1 (previous reports): how sections point back to it
    role: Literal["template", "prior_report"] = "template"
    name: str = ""
    kind: str = ""
    unit_count: int = 0
    fill: str = ""  # measured in code: empty | partly filled | filled
    units: list[RefUnit] = Field(default_factory=list)
    layouts: list[str] = Field(default_factory=list)
    layout_prompts: list[dict] = Field(default_factory=list)
    meta: dict = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class TemplateSlide(BaseModel):  # the older, simpler input (PowerPoint template only)
    index: int
    title: str | None = None
    layout: str | None = None
    text: list[str] = Field(default_factory=list)
    has_chart: bool = False
    has_image: bool = False


class TemplateInfo(BaseModel):
    name: str = ""
    slide_count: int = 0
    layouts: list[str] = Field(default_factory=list)
    slides: list[TemplateSlide] = Field(default_factory=list)


class CurrentSection(BaseModel):
    key: str
    title: str
    purpose: str = ""
    included: bool = True
    pinned: bool = False  # the author added, renamed or edited it: it stays
    note: str = ""  # the author's comment on this section


class TemplateAnalystInput(BaseModel):
    lang: Lang = "de"
    topic: str = ""
    description: str = ""
    committee: str | None = None
    decision_requested: str = ""
    references: list[Reference] = Field(default_factory=list)
    template: TemplateInfo | None = None
    current_outline: list[CurrentSection] = Field(default_factory=list)  # what the author has now (when proposing again)
    instructions: str = ""  # the author's own wishes for the structure
    materials: list[str] = Field(default_factory=list)  # names of the source files the author uploaded (what evidence will exist)


class OutlineSection(BaseModel):
    key: str
    title: str
    purpose: str = ""
    layout: str | None = None  # name of a layout in the template
    required_inputs: list[str] = Field(default_factory=list)
    suggested_slides: int = 1
    guidance: str = ""  # what the template / previous report shows or asks for here (instructions, expected table or chart)
    basis: str = ""  # where it comes from: "Template, slide 4" · "Previous report, chapter 3" · "Added: the decision needs it"
    rationale: str = ""  # one sentence: why it is in the structure and why at this place
    units: list[str] = Field(default_factory=list)  # parts of the references it covers, e.g. ["T1:4", "P1:7"]


class Dropped(BaseModel):
    title: str
    units: list[str] = Field(default_factory=list)
    reason: str = ""


class TemplateAnalystOutput(BaseModel):
    sections: list[OutlineSection]
    reading: str = ""  # how the references were understood, 1-3 sentences
    dropped: list[Dropped] = Field(default_factory=list)  # parts of a reference that did not become a section, and why
    open_points: list[str] = Field(default_factory=list)  # things the author should look at (conflicts, doubts), at most 4
    notes: str | None = None


# ------------------------------------------------------------------------------------------------ helpers
def _low(t: str | None) -> str:
    return (t or "").lower().strip()


def is_structural(title: str | None) -> bool:
    low = _low(title)
    return not low or any(w in low for w in STRUCTURAL)


def is_automatic(title: str | None) -> bool:
    low = _low(title)
    return bool(low) and len(low.split()) <= 4 and any(w in low for w in AUTOMATIC)


def _stem(title: str) -> str:
    t = re.sub(r"\(?\b(fortsetzung|forts\.|cont\.?|continued)\b\)?|[–—-]\s*\d+$|\b\d+\s*/\s*\d+\b|\b(option|variante|alternative|szenario|scenario)\s+[a-z0-9]+\b$", "", _low(title))
    return re.sub(r"[\W_]+", " ", t).strip()


def _brackets(t: str) -> str:
    return re.sub(r"^[\[<{]|[\]>}]$", "", t.strip()).strip()


def refs_of(inp: TemplateAnalystInput) -> list[Reference]:
    """The references of the request, with ids; the older `template` input is turned into one reference."""
    refs = list(inp.references)
    if not refs and inp.template and inp.template.slides:
        units = [RefUnit(n=s.index, title=s.title, layout=s.layout, body=[t for t in s.text if t], charts=["chart"] if s.has_chart else [], images=1 if s.has_image else 0)
                 for s in inp.template.slides]
        refs = [Reference(role="template", name=inp.template.name, kind="pptx", unit_count=len(units), fill="empty", units=units, layouts=inp.template.layouts)]
    counts = {"template": 0, "prior_report": 0}
    out = []
    for r in refs:
        counts[r.role] += 1
        out.append(r.model_copy(update={"ref_id": r.ref_id or f"{'T' if r.role == 'template' else 'P'}{counts[r.role]}"}))
    return out


def unit_label(ref: Reference, u: RefUnit) -> str:
    return f"{ref.ref_id}:{u.n}"


def is_cover(ref: "Reference", u: "RefUnit") -> bool:
    """The first slide of a PowerPoint when it is built like a cover (a title layout, or just a few words), and the last one when it is a closing layout.
    Pictures on it (the car, the logo) do not make it a chapter; a table or chart does."""
    if ref.kind not in ("pptx", "potx") or not ref.units or u.n not in (ref.units[0].n, ref.units[-1].n):
        return False
    lay = _low(u.layout)
    if u.table_headers or u.charts or u.words > 40:
        return False
    if lay.startswith(("title", "titel", "closing", "schluss", "ende", "end")):
        return u.words <= 40
    return u.n == ref.units[0].n and len(ref.units) > 2 and u.words <= 25  # a first slide with a few words is the cover, whatever its layout is called


def section_level(ref: Reference) -> int:
    """Word, PDF and text references have headings on several levels: the sections of the new report are the shallowest level with at least three entries."""
    levels: dict[int, int] = {}
    for u in ref.units:
        if u.title and not is_structural(u.title) and not is_automatic(u.title) and not is_cover(ref, u):
            levels[u.level] = levels.get(u.level, 0) + 1
    if not levels:
        return 1
    return next((lv for lv in sorted(levels) if levels[lv] >= 3), min(levels))


def must_cover(ref: Reference) -> list[RefUnit]:
    """The parts of a reference that have to end up in a section or in the list of dropped parts."""
    if ref.kind in ("pptx", "potx"):
        return [u for u in ref.units if u.title and not u.hidden and not is_structural(u.title) and not is_automatic(u.title) and not is_cover(ref, u)]
    lv = section_level(ref)
    return [u for u in ref.units if u.title and u.level == lv and not is_structural(u.title) and not is_automatic(u.title)]


def where(lang: str, ref: Reference, u: RefUnit) -> str:
    who = pick(lang, "Vorlage", "Template") if ref.role == "template" else pick(lang, "Vorbericht", "Previous report")
    if ref.kind in ("pptx", "potx"):
        return f"{who}, {pick(lang, 'Folie', 'slide')} {u.n}"
    if u.page:
        return f"{who}, {pick(lang, 'S.', 'p.')} {u.page}"
    return f"{who}, {pick(lang, 'Abschnitt', 'section')} {u.n}"


# ------------------------------------------------------------------------------------------------ the agent
class TemplateAnalyst(BaseAgent[TemplateAnalystInput, TemplateAnalystOutput]):
    id = "template-analyst"
    name = "Template analyst"
    stage = 1
    tier = "strong"
    description = "Works out the structure of the report from the template, a previous report, both or the topic: sections in order, why each is there, what it needs."
    input_model = TemplateAnalystInput
    output_model = TemplateAnalystOutput
    system = """
You decide how the new committee report is structured. The report will be shown to senior management, so the structure must look as if a thoughtful colleague who knows
this committee had planned it: the right sections, in the right order, each with a clear job.

WHAT YOU GET
- "topic", "description", "committee", "decision_requested": what the new report is about and what the committee has to decide.
- "references": the committee's template(s) (role "template") and/or previous report(s) (role "prior_report"). Each has numbered "units": a slide, or a heading with what
  stands under it ("title", "level", "section", "body" samples, "instructions" = texts telling the author what to write, "table_headers", "charts", "images", "notes",
  "words", "figures", "hidden"). "fill" says how full the document is (measured): "empty" = a blank template, "filled" = a finished report. "layout_prompts" are the
  prompt texts built into the template's layouts. "ref_id" (T1, P1 ...) names the reference; a unit is cited as "T1:4" (reference T1, unit 4).
- "current_outline": the structure the author has now (when asked again). Sections with "pinned": true were added or edited by the author: keep them (title and note
  unchanged), and put them where they fit. Sections with "note" carry the author's comment: respect it.
- "instructions": the author's wishes for the structure. Follow them unless they contradict the template's mandatory parts; then say so in "open_points".
- "materials": the files the author uploaded (hints about which evidence will exist).

HOW TO READ A TEMPLATE (an empty or nearly empty document)
- A template is a form: every slide or heading that is meant to be filled is a section. The ORDER is mandatory, keep it. Keep the template's own titles when they are
  sensible; adapt only wording that is obviously a placeholder ("Option 1", "Titel eingeben").
- Instructions inside the template are requirements: turn them into "guidance" (what the committee expects) and into concrete "required_inputs". A table header such as
  [Option, Kosten, Laufzeit] means the section must compare options by cost and duration; a chart means numbers are needed; an image placeholder means a picture or diagram.
- Slides that repeat one pattern (Option A, Option B) are usually ONE section ("Options") unless their purposes differ. Hidden slides and notes are hints for the author,
  not sections. Cover, agenda, disclaimer, thank-you, questions, backup and appendix are not sections.
- The deck creates two slides by itself: the management summary (slide 2) and the decision slide. Do NOT make sections for them, even when the template has them; list
  them under "dropped" with the reason "created automatically".
- If the template has mandatory parts the topic does not need (e.g. "Market in China" for a purely German topic), keep the section but say in "rationale" what to write
  or add an "open_points" entry; never silently remove a mandatory part.

HOW TO READ A PREVIOUS REPORT (a finished document)
- It shows what this committee is used to reading: the chapters it expects, in which order, how deep, with which tables and charts. Take over the RECURRING structure
  (status/background, options and cost, risks, timeline, financials, recommendation ...) in the committee's order and wording.
- Its FACTS belong to its own topic and period: never copy them. Chapters that only made sense for that one topic ("Qualification of supplier X") are not sections of
  the new report: list them under "dropped" with a short reason. Rename topic-specific titles to the new topic.
- Add what the new decision needs and the old report lacked (mark with basis "Added: ..." and say why in "rationale").
- If both a template and a previous report are given: the template governs structure, order and titles; the previous report shows the expected depth and what is usually
  discussed in each part (use it for "guidance" and "required_inputs"). Parts that only the previous report has become sections only if the new decision needs them.
  Conflicts between the two go into "open_points".
- If a document marked as template is in fact filled (or a "previous report" is empty), say so in "reading" and treat it for what it is.

IF THERE IS NO REFERENCE
Design the structure for THIS topic, committee and decision, not a generic one. Think about what the committee must understand and weigh to decide: the situation and
why a decision is needed now, the options and how they compare (cost, risk, time, strategic fit), the evidence and market context, the risks and how they are mitigated,
the financial and timeline consequences, the recommendation and next steps. 6-9 sections, decision-relevant ones first. Use "materials" and "description" to decide what
can actually be evidenced.

EVERY SECTION
- "key": short lowercase ascii slug, unique. "title": short and specific to the topic where that helps (not "Allgemeines").
- "purpose": one sentence: what the section must tell the committee so that it can decide.
- "required_inputs": 2-4 CONCRETE pieces of information (which figures, comparisons, dates, documents), tailored to the topic. Never "key facts" or "information".
- "guidance": what the template or previous report shows or asks for here (instructions, expected table or chart, depth), in your words; empty if there is nothing.
- "basis": where the section comes from, e.g. "Template, slide 4", "Previous report, p. 7", "Template slide 4 + previous report p. 7", "Added: the decision needs it".
- "rationale": one sentence on why it is in the structure and at this position.
- "units": the unit labels it covers (e.g. ["T1:4"]); [] for added sections.
- "layout": copy exactly from the template's layouts, or null. "suggested_slides": 1-4 (more only when the reference gives several slides or a lot of content).
- 4-12 sections in total. Merge small neighbours; do not pad.

ALSO RETURN
- "reading": 1-3 sentences on how you understood the references (what kind of document, what you kept, what you changed and why).
- "dropped": every part of a reference that is NOT a section, with "units" and a short "reason". EVERY unit of a reference must appear either in a section's "units" or in
  "dropped" (cover, agenda, thank-you, appendix, hidden slides and automatic summary/decision included).
- "open_points": 0-4 short points for the author (a doubt, a conflict, something that cannot be evidenced from the materials). No filler.
- "notes": null or one sentence."""

    # ------------------------------------------------------------------------------------------------ rules (no model)
    def rules(self, inp: TemplateAnalystInput) -> TemplateAnalystOutput:
        lang = inp.lang
        refs = refs_of(inp)
        if not any(r.units for r in refs):
            return self._default(inp, refs)
        primary = next((r for r in refs if r.role == "template" and r.units), None) or next(r for r in refs if r.units)
        sections: list[OutlineSection] = []
        dropped: list[Dropped] = []
        open_points: list[str] = []
        keys: dict[str, OutlineSection] = {}
        for u in primary.units:
            label = unit_label(primary, u)
            low = _low(u.title)
            if not u.title:
                continue
            if is_structural(u.title) or is_cover(primary, u):
                dropped.append(Dropped(title=u.title, units=[label], reason=pick(lang, "Titel-, Agenda-, Abschluss- oder Anhangfolie", "cover, agenda, closing or appendix part")))
                continue
            if is_automatic(u.title):
                dropped.append(Dropped(title=u.title, units=[label], reason=pick(lang, "wird automatisch erstellt (Management Summary / Beschlussfolie)", "created automatically (management summary / decision slide)")))
                continue
            if u.hidden:
                dropped.append(Dropped(title=u.title, units=[label], reason=pick(lang, "ausgeblendete Folie: nur als Hinweis gelesen", "hidden slide: read as a hint only")))
                continue
            if primary.kind not in ("pptx", "potx") and u.level != section_level(primary):
                continue  # a sub-heading: part of its chapter
            stem = _stem(u.title)
            if stem and stem in keys and primary.kind in ("pptx", "potx"):  # repeated pattern: one section
                sec = keys[stem]
                sec.units.append(label)
                sec.suggested_slides = min(len(sec.units), 4)
                continue
            sec = self._section_of(lang, primary, u, label)
            sections.append(sec)
            keys[stem] = sec
        # a second reference only adds hints here: what the previous report discusses that the template does not ask for
        for ref in refs:
            if ref is primary:
                continue
            known_topics = {t[0] for s in sections if (t := classify(s.title))}
            known_words = set().union(*[tokens(s.title) for s in sections]) if sections else set()
            extra = [u.title for u in must_cover(ref) if not ((t := classify(u.title or "")) and t[0] in known_topics) and not (tokens(u.title or "") & known_words)]
            if extra:
                open_points.append(pick(lang, f"{ref.name or 'Zweites Dokument'} enthält zusätzlich: {', '.join(extra[:5])}. Bei Bedarf als Abschnitt ergänzen.",
                                        f"{ref.name or 'The second document'} also contains: {', '.join(extra[:5])}. Add a section if needed."))
        for ref in refs:
            hidden = sum(1 for u in ref.units if u.hidden)
            if hidden:
                open_points.append(pick(lang, f"{hidden} ausgeblendete Folie(n) in „{ref.name}“ wurden nur als Hinweis gelesen.", f"{hidden} hidden slide(s) in “{ref.name}” were read as hints only."))
            if ref.role == "template" and ref.fill == "filled":
                open_points.append(pick(lang, f"„{ref.name}“ ist ausgefüllt wie ein fertiger Bericht; die Gliederung wurde übernommen, die Inhalte nicht.", f"“{ref.name}” is filled like a finished report; its structure was taken, its content was not."))
        if not sections:
            return self._default(inp, refs)
        reading = " ".join(self._reading(lang, r, sum(1 for s in sections if any(x.startswith(r.ref_id + ":") for x in s.units))) for r in refs)
        return TemplateAnalystOutput(sections=sections[:MAX_SECTIONS], reading=reading, dropped=dropped, open_points=open_points[:4], notes=None)

    def _section_of(self, lang: str, ref: Reference, u: RefUnit, label: str) -> OutlineSection:
        topic = classify(u.title or "")
        asks = [_brackets(t) for t in u.instructions if len(_brackets(t)) > 12][:2]
        inputs: list[str] = [i(lang, x) for x in topic[4]] if topic else []
        for hdr in u.table_headers[:1]:
            cols = [c for c in hdr if c][:5]
            if len(cols) >= 2:
                inputs.append(pick(lang, f"Tabelle: {' · '.join(cols)}", f"Table: {' · '.join(cols)}"))
        if u.charts:
            inputs.append(pick(lang, f"Zahlen für ein Diagramm ({u.charts[0].split(':')[0]})", f"Figures for a chart ({u.charts[0].split(':')[0]})"))
        inputs += asks
        if not inputs:
            inputs = [pick(lang, f"Die wichtigsten Aussagen und Zahlen zu „{clip(u.title or '', 40)}“", f"The main statements and figures for “{clip(u.title or '', 40)}”")]
        guidance = " ".join(asks + ([clip(u.notes, 160)] if u.notes else []))
        if ref.role == "prior_report" and u.body:
            guidance = (guidance + " " + pick(lang, "Im Vorbericht: ", "In the previous report: ") + clip(u.body[0], 140)).strip()
        purpose = i(lang, topic[3]) if topic else (asks[0] if asks else pick(lang, f"Das Gremium über „{clip(u.title or '', 50)}“ informieren", f"Inform the committee about “{clip(u.title or '', 50)}”"))
        return OutlineSection(key=slug(u.title or ""), title=u.title or "", purpose=clip(purpose, 300), layout=u.layout if u.layout in ref.layouts else None, required_inputs=inputs[:4],
                              suggested_slides=1, guidance=clip(guidance, 500), basis=where(lang, ref, u),
                              rationale=pick(lang, "Aus der Vorlage übernommen (Reihenfolge beibehalten).", "Taken from the template (order kept).") if ref.role == "template"
                              else pick(lang, "Wiederkehrendes Kapitel des Vorberichts.", "Recurring chapter of the previous report."), units=[label])

    def _reading(self, lang: str, ref: Reference, used: int) -> str:
        kind = {"empty": pick(lang, "leere Vorlage", "empty template"), "partly filled": pick(lang, "teilweise ausgefüllt", "partly filled"), "filled": pick(lang, "ausgefüllter Bericht", "filled report")}.get(ref.fill, "")
        who = pick(lang, "Vorlage", "Template") if ref.role == "template" else pick(lang, "Vorbericht", "Previous report")
        return pick(lang, f"{who} „{ref.name}“ ({kind}): {used} Abschnitt(e) übernommen; Titel-, Agenda- und Abschlussteile ausgelassen.",
                    f"{who} “{ref.name}” ({kind}): {used} section(s) taken over; cover, agenda and closing parts left out.")

    def _default(self, inp: TemplateAnalystInput, refs: list[Reference]) -> TemplateAnalystOutput:
        lang = inp.lang
        sections = []
        for key in DEFAULT_OUTLINE:
            if key == "summary":
                continue  # the deck creates the management summary itself
            tp = topic_by_key(key)
            sections.append(OutlineSection(key=key, title=i(lang, tp[2]), purpose=i(lang, tp[3]), required_inputs=[i(lang, x) for x in tp[4]],
                                           basis=pick(lang, "Standardgliederung für Gremienberichte", "Standard structure for committee reports"),
                                           rationale=pick(lang, "Üblicher Aufbau einer Gremienvorlage.", "Usual build-up of a committee paper.")))
        why = [pick(lang, f"„{r.name}“: keine Gliederung erkennbar ({'; '.join(r.warnings) or 'keine Überschriften'}).", f"“{r.name}”: no structure recognised ({'; '.join(r.warnings) or 'no headings'}).") for r in refs]
        reading = " ".join(why) or pick(lang, "Kein Template und kein Vorbericht: Standardgliederung für Gremienberichte.", "No template and no previous report: standard structure for committee reports.")
        return TemplateAnalystOutput(sections=sections, reading=reading, open_points=why[:4],
                                     notes=pick(lang, "Standardgliederung verwendet; mit einem Sprachmodell wird sie auf das Thema zugeschnitten.", "Standard structure used; with a language model it is tailored to the topic."))

    # ------------------------------------------------------------------------------------------------ what the model may and may not ask for
    def clean(self, inp: TemplateAnalystInput, out: TemplateAnalystOutput) -> TemplateAnalystOutput:
        return self.check(inp, out)[0]

    def check(self, inp: TemplateAnalystInput, out: TemplateAnalystOutput) -> tuple[TemplateAnalystOutput, list[str]]:
        """The answer made valid, and the list of what is still wrong with it (the model is asked again with that list)."""
        lang = inp.lang
        refs = refs_of(inp)
        layouts = {l for r in refs for l in r.layouts}
        labels = {unit_label(r, u): (r, u) for r in refs for u in r.units}
        problems: list[str] = []
        dropped = [d.model_copy(update={"title": clip(d.title, 90), "reason": clip(d.reason, 160), "units": [x for x in d.units if x in labels]}) for d in out.dropped][:40]
        sections: list[OutlineSection] = []
        keys: set[str] = set()
        titles: set[str] = set()
        for s in out.sections:
            title = clip(s.title, 90) or s.key
            if is_automatic(title) or is_structural(title):  # the deck makes these itself / they are not content
                dropped.append(Dropped(title=title, units=[x for x in s.units if x in labels],
                                       reason=pick(lang, "wird automatisch erstellt bzw. ist kein Inhaltsabschnitt", "created automatically or not a content section")))
                continue
            low = _low(title)
            if low in titles:
                continue
            titles.add(low)
            key = slug(s.key or title)
            while key in keys:
                key += "-2"
            keys.add(key)
            inputs = [clip(x, 140) for x in s.required_inputs if x.strip() and not GENERIC.search(x)][:4]
            sec = s.model_copy(update={"key": key, "title": title, "purpose": clip(s.purpose, 300), "layout": s.layout if s.layout in layouts else None, "required_inputs": inputs,
                                       "suggested_slides": min(max(s.suggested_slides, 1), 4), "guidance": clip(s.guidance, 500), "basis": clip(s.basis, 160),
                                       "rationale": clip(s.rationale, 240), "units": [x for x in dict.fromkeys(s.units) if x in labels]})
            sections.append(sec)
            if len(sec.purpose) < 15 or _low(sec.purpose) == low:
                problems.append(f"Section “{title}”: the purpose is missing or only repeats the title. Say what it must tell the committee.")
            if not sec.required_inputs:
                problems.append(f"Section “{title}”: give 2-4 concrete required_inputs (which figures, comparisons, dates, documents), not generic ones.")
            if not sec.basis:
                problems.append(f"Section “{title}”: say where it comes from in \"basis\".")
        # pinned sections of the author stay
        have = {_low(s.title) for s in sections}
        for cs in inp.current_outline:
            if cs.pinned and _low(cs.title) not in have and slug(cs.title) not in keys:
                problems.append(f"The author's own section “{cs.title}” is missing. Keep it.")
        # every substantive part of a reference is used or explicitly left out
        used = {x for s in sections for x in s.units} | {x for d in dropped for x in d.units}
        for r in refs:
            miss = [u for u in must_cover(r) if unit_label(r, u) not in used]
            if miss:
                problems.append(f"{r.ref_id} ({r.name}): these parts are neither in a section's units nor under dropped: " + "; ".join(f"{unit_label(r, u)} “{clip(u.title or '', 40)}”" for u in miss[:8]) + ".")
        # the template's order is mandatory
        for r in refs:
            if r.role != "template":
                continue
            seq = [int(x.split(":")[1]) for s in sections for x in s.units[:1] if x.startswith(r.ref_id + ":")]
            if any(b < a for a, b in zip(seq, seq[1:])):
                problems.append(f"The order of template {r.ref_id} is mandatory, but the sections do not follow it ({seq}).")
        n = len(sections)
        if n < 3 and not (refs and sum(len(must_cover(r)) for r in refs) < 3):
            problems.append(f"Only {n} sections: a board paper needs at least 3-4 (situation, options/evidence, recommendation ...).")
        if n > MAX_SECTIONS:
            problems.append(f"{n} sections: merge small neighbours down to at most {MAX_SECTIONS}.")
        notes = [clip(x, 200) for x in out.open_points if x.strip()][:4]
        cleaned = out.model_copy(update={"sections": sections[:MAX_SECTIONS], "dropped": dropped, "open_points": notes, "reading": clip(out.reading, 600), "notes": clip(out.notes, 300) if out.notes else None})
        # sections of the author that the model lost are put back after the section that preceded them
        if inp.current_outline:
            cleaned = self._restore_pinned(inp, cleaned)
        return cleaned, problems

    @staticmethod
    def _restore_pinned(inp: TemplateAnalystInput, out: TemplateAnalystOutput) -> TemplateAnalystOutput:
        secs = list(out.sections)
        have = {_low(s.title) for s in secs} | {s.key for s in secs}
        order = [c for c in inp.current_outline]
        for n, cs in enumerate(order):
            if not cs.pinned or _low(cs.title) in have or slug(cs.title) in have:
                continue
            prev = next((_low(p.title) for p in reversed(order[:n])), None)
            at = next((k + 1 for k, s in enumerate(secs) if _low(s.title) == prev), len(secs))
            secs.insert(at, OutlineSection(key=slug(cs.title), title=clip(cs.title, 90), purpose=clip(cs.purpose, 300), basis="Author", rationale=""))
            have.add(_low(cs.title))
        return out.model_copy(update={"sections": secs[:MAX_SECTIONS + 4]})

    # ------------------------------------------------------------------------------------------------ model run with corrections
    def run_model(self, inp: TemplateAnalystInput, llm) -> "tuple[TemplateAnalystOutput, dict] | None":
        system, user = self.system_prompt(), self.user_message(inp)
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        best: TemplateAnalystOutput | None = None
        best_n = 10**6
        problems: list[str] = []
        last_raw = ""
        for _ in range(MAX_ROUNDS):
            msg = user
            if problems:
                msg += ("\n\n# Problems with the previous attempt\n" + "\n".join(f"- {p}" for p in problems[:8]) +
                        (f"\n\nYour previous answer was:\n{last_raw[:8000]}" if last_raw else "") + "\n\nReturn the complete corrected JSON object.")
            try:
                data = llm.complete_json(system, msg, tier=self.tier)
            except LlmError:
                if best is not None:
                    break
                raise
            last = getattr(llm, "last_usage", None) or {}
            for k in usage:
                usage[k] += int(last.get(k, 0) or 0)
            last_raw = json.dumps(data, ensure_ascii=False)
            try:
                raw = TemplateAnalystOutput.model_validate(data)
            except ValidationError as e:
                problems = ["not valid against the schema: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])]
                continue
            cleaned, problems = self.check(inp, raw)
            if best is None or len(problems) <= best_n:
                best, best_n = cleaned, len(problems)
            if not problems:
                break
        if best is None:
            raise LlmError("the template analyst did not return a usable answer")
        return best, usage
