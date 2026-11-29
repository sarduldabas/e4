"""Agent: storyline-architect. Plans the executive layer of the deck: the answer-first summary and the decision slide."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .core import BaseAgent
from .slides_common import BLOCK_HELP, LAYOUT_HELP, LAYOUTS, Block, Number, SlideSpecOut, check_blocks, fit_layout
from .util import clip, pick

Lang = Literal["de", "en"]


class ArchClaim(BaseModel):
    id: str
    text: str
    kind: str = "fact"


class ArchSection(BaseModel):
    key: str
    title: str
    headline: str = ""
    claims: list[ArchClaim] = Field(default_factory=list)  # approved only
    open_points: list[str] = Field(default_factory=list)
    role: str = ""  # the part the section plays in the story (analysis brief)
    visual: str = ""  # what the analysis planner expects to carry it
    open_questions: list[str] = Field(default_factory=list)  # questions of the section the analysis could not answer
    has_images: bool = False  # pictures from the sources were chosen for this section


class StorylineInput(BaseModel):
    lang: Lang = "de"
    topic: str = ""
    committee: str | None = None
    decision_requested: str = ""
    description: str = ""
    sections: list[ArchSection] = Field(default_factory=list)
    numbers: list[Number] = Field(default_factory=list)  # the figures a key-figure tile may show
    challenges: list[str] = Field(default_factory=list)  # open objections of the red team, short
    calc_ids: list[str] = Field(default_factory=list)
    brief: dict = Field(default_factory=dict)  # case_type, core_question, working_answer, options, criteria, narrative (analysis brief)
    reference: dict = Field(default_factory=dict)  # structure: topic | template | previous | both; has_summary / has_decision: the reference has such a slide of its own


class SectionPlan(BaseModel):
    key: str
    slides: int = 1  # clamped to 1-3 in clean
    lead: str = ""  # the message the section's slides must land, one sentence taken from its approved claims
    visual: str = ""  # comparison | trend | share | table | timeline | kpis | image | text


class StorylineOutput(BaseModel):
    deck_title: str = ""
    summary: SlideSpecOut | None = None
    decision: SlideSpecOut | None = None
    slides_per_section: dict[str, int] = Field(default_factory=dict)
    section_plans: list[SectionPlan] = Field(default_factory=list)


class StorylineArchitect(BaseAgent[StorylineInput, StorylineOutput]):
    id = "storyline-architect"
    name = "Storyline architect"
    stage = 3
    tier = "strong"
    description = "Plans the executive layer of the deck: answer-first summary with key figures, the decision slide, and how many slides each section gets."
    input_model = StorylineInput
    output_model = StorylineOutput
    system = f"""
You are the chief of staff who prepares the board paper. The deck is read by senior executives who decide in minutes. You write the two
slides they read first and the one they decide on, from the APPROVED claims of the sections. Return:
- "deck_title": the report title as a statement of what the deck asks for (max 14 words), not a topic label.
- "summary": the slide the committee reads first, or null when it would add nothing (a short or purely descriptive report). Its "layout" is YOURS to choose from the catalogue
  below by what the answer needs; there is no standard shape. Key figures (kpis) only if two or more figures decide the matter; a chart if one development or comparison IS the answer;
  a table if the answer is a ranking or choice among options; a callout (tone "decision") only if a decision is really requested; plain bullets if the answer is qualitative.
  Two reports on different topics must not get the same summary slide. "title": the answer in one sentence, with its key number if there is one. Pick figures from "numbers"
  only (their "text" as is; the tile label names object and period; "delta" only if the difference is a listed number). Every block cites claim_ids or calc_ids; every bullet cites
  claim ids. Say what the sections say; add nothing.
- "decision": the slide the committee decides on, or null when "decision_requested" is empty and no claim recommends anything. Choose its layout too ("decision" is the usual one:
  callout with the resolution proposed - tone "decision", title like "Beschlussvorschlag" - bullets with the reasons (claim ids) and bullets2 with next steps; if the claims contain no
  next steps, propose at most 3 obvious ones without claim ids, never new facts, figures or dates). When the claims contain a recommendation (kind "recommendation", or a source's own proposal), the callout states it as the resolution
  proposed, attributed to its source, the reasons are the claims for it (figures included), and the next steps are the dated next steps of the sources; add what speaks against it as one bullet
  (risks, the cheaper alternative and its lock-in), never as the headline. Only when the claims contain NO recommendation and "decision_requested" is empty, say in the callout what is needed to decide
  and list the open points as reasons - do not recommend. The same holds for "summary": its title gives the answer the sources give (the recommended option and the figure that carries it), not a statement that nothing is decided.
- "reference": when "reference.structure" is template, previous or both, the committee's own template or the previous report fixes the shape of the deck. Then return a summary only if
  "reference.has_summary" and a decision slide only if "reference.has_decision"; otherwise null. Keep the wording and shape such a slide would have there (same kind of blocks).
- "slides_per_section": for each section key how many slides it deserves (1-3): more where there is more to quantify or compare.
- "section_plans": for each section {{"key", "slides" (1-3, as above), "lead" (the one message its slides must land, a sentence of at most 25 words from its approved claims, no new facts),
  "visual" (comparison | trend | share | table | timeline | kpis | image | text: what carries the section; vary it across the deck, never the same for three sections in a row if
  the content allows, and use "image" only where "has_images" is true and the picture shows the point)}}. The order of the sections is the order of the story.
"brief" is the case: the summary's title answers "core_question"; the key messages follow the "narrative" beats that the claims support; "options" are named the same way everywhere.
A section's "open_questions" are what the analysis could not answer: if one changes the decision, it belongs in the key messages or the next steps.
Open objections ("challenges") belong in the key messages or next steps where they change the decision.
The layouts you may choose from:
{LAYOUT_HELP}
{BLOCK_HELP}"""

    def rules(self, inp: StorylineInput) -> StorylineOutput:
        lang = inp.lang
        first = [(s, s.claims[0]) for s in inp.sections if s.claims]
        ref = inp.reference or {}
        fixed = ref.get("structure", "topic") != "topic"  # the template / previous report decides which executive slides exist
        kp = []
        for n in inp.numbers[:4]:
            kp.append({"value": n.text, "unit": n.unit or "", "label": clip(n.label, 60), "claim_ids": n.claim_ids[:2], "calc_ids": n.calc_ids[:2]})
        blocks = []
        if len(kp) >= 2:
            blocks.append(Block(slot="kpis", type="kpis", items=kp[:3]))
        if first:
            blocks.append(Block(slot="bullets", type="bullets", items=[{"text": clip(s.headline or c.text, 190), "claim_ids": [c.id]} for s, c in first[:5]]))
        if inp.decision_requested.strip():
            blocks.append(Block(slot="callout", type="callout", title=pick(lang, "Beschlussvorschlag", "Decision requested"), tone="decision", text=clip(inp.decision_requested, 400)))
        title = clip(inp.sections[0].headline, 150) if inp.sections and inp.sections[0].headline else clip(inp.topic, 150)
        reasons = [{"text": clip(c.text, 190), "claim_ids": [c.id]} for s in inp.sections for c in s.claims if c.kind in ("recommendation", "analysis")][:4]
        layout, placed, _ = fit_layout(blocks) if blocks else ("bullets", [], [])
        summary = SlideSpecOut(layout=layout, title=title, blocks=placed) if placed and len(first) >= 2 and (not fixed or ref.get("has_summary")) else None
        decision = None
        if (inp.decision_requested.strip() or reasons) and (not fixed or ref.get("has_decision")):
            dblocks = [Block(slot="callout", type="callout", title=pick(lang, "Beschlussvorschlag", "Proposed resolution"), tone="decision",
                             text=clip(inp.decision_requested or pick(lang, "Das Gremium wird um Kenntnisnahme gebeten.", "The committee is asked to take note."), 400))]
            if reasons:
                dblocks.append(Block(slot="bullets", type="bullets", items=reasons))
            decision = SlideSpecOut(layout="decision", title=pick(lang, "Beschlussvorschlag", "Proposed resolution"), blocks=dblocks)
        return StorylineOutput(deck_title=clip(inp.topic, 120), summary=summary, decision=decision,
                               slides_per_section={s.key: 1 for s in inp.sections},
                               section_plans=[SectionPlan(key=s.key, slides=1, lead=clip(s.headline or (s.claims[0].text if s.claims else ""), 200), visual=s.visual) for s in inp.sections])

    def clean(self, inp: StorylineInput, out: StorylineOutput) -> StorylineOutput:
        claim_ids = {c.id for s in inp.sections for c in s.claims}
        calc_ids = {i for n in inp.numbers for i in n.calc_ids} | set(inp.calc_ids)
        ref = inp.reference or {}
        fixed = ref.get("structure", "topic") != "topic"
        allowed = {"summary": [k for k in LAYOUTS if k not in ("decision", "image-text", "text-image", "image-narrow", "image-wide", "image-callout", "image-full")],
                   "decision": ["decision", "text-callout", "table-callout", "chart-callout", "two-column", "bullets"]}
        fb = None
        res: dict = {}
        for name, unl in (("summary", set()), ("decision", {"bullets2"})):
            sp = getattr(out, name)
            if sp is None or (fixed and not ref.get(f"has_{name}")):
                res[name] = None  # the model left it out on purpose, or the template / previous report has no such slide
                continue
            layout = sp.layout if sp.layout in allowed[name] else ""
            blocks = check_blocks(sp.blocks, layout, claim_ids=claim_ids, calc_ids=calc_ids, assets=set(), unlinked_ok=unl) if layout else []
            if not blocks:  # no or unusable layout: the layout that holds the blocks the model gave
                layout, fitted, _ = fit_layout(sp.blocks, "decision" if name == "decision" else "")
                if layout in allowed[name]:
                    blocks = check_blocks(fitted, layout, claim_ids=claim_ids, calc_ids=calc_ids, assets=set(), unlinked_ok=unl)
            if blocks:
                res[name] = sp.model_copy(update={"layout": layout, "blocks": blocks, "title": clip(sp.title, 150), "notes": clip(sp.notes, 900)})
            else:
                fb = fb or self.rules(inp)
                res[name] = getattr(fb, name)
        keys = {s.key for s in inp.sections}
        per = {k: max(1, min(3, int(v))) for k, v in out.slides_per_section.items() if k in keys}
        plans, pseen = [], set()
        for p in out.section_plans:
            if p.key in keys and p.key not in pseen:
                pseen.add(p.key)
                per.setdefault(p.key, max(1, min(3, int(p.slides))))
                vis = p.visual if p.visual in ("comparison", "trend", "share", "table", "timeline", "kpis", "image", "text") else ""
                if vis == "image" and not next((s.has_images for s in inp.sections if s.key == p.key), False):
                    vis = ""  # no picture was chosen for this section
                plans.append(p.model_copy(update={"slides": per.get(p.key, 1), "lead": clip(p.lead, 220), "visual": vis}))
        return StorylineOutput(deck_title=clip(out.deck_title or inp.topic, 140), summary=res.get("summary"), decision=res.get("decision"),
                               slides_per_section={k: per.get(k, 1) for k in keys}, section_plans=plans)
