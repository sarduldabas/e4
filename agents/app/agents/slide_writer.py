"""Agent: slide-writer. Turns the approved claims of one section into finished slide specs (layout, action title, key figures, chart, table, bullets)."""
from __future__ import annotations

import re

from typing import Literal

from pydantic import BaseModel, Field

from .core import BaseAgent
from .section_analyst import ChartSpec, Claim
from .slides_common import BLOCK_HELP, LAYOUT_HELP, Block, Number, SlideSpecOut, check_blocks
from .util import clip, pick

Lang = Literal["de", "en"]


class SlideAsset(BaseModel):
    id: str
    kind: Literal["image", "table", "chart"]
    caption: str = ""
    table: list[list[str]] | None = None  # the rows of a table taken from a source (first row = header)
    description: str = ""  # what the picture shows (the asset analyst's reading)
    role: str = ""  # photo | diagram | screenshot | chart | table_image ...
    source: str = ""  # where it comes from
    origin: str = ""  # document | web | crop
    reason: str = ""  # why the curator chose it for the section
    pinned: bool = False  # the author chose this picture for the section: it must be on a slide


class SlideSection(BaseModel):
    key: str
    title: str
    layout: str | None = None  # a wish from the outline; may be ignored
    suggested_slides: int = 1
    headline: str = ""
    claims: list[Claim] = Field(default_factory=list)  # approved only
    charts: list[ChartSpec] = Field(default_factory=list)
    assets: list[SlideAsset] = Field(default_factory=list)
    open_points: list[str] = Field(default_factory=list)
    reference_charts: list[dict] = Field(default_factory=list)  # charts the previous report showed for this section (its numbers are allowed on a slide, as "previous report")


class Storyline(BaseModel):
    deck_title: str = ""
    summary_title: str = ""
    index: int = 1
    count: int = 1
    slides: int = 1  # how many slides this section gets
    core_question: str = ""  # what the whole report answers
    lead: str = ""  # the message this section's slides must land
    visual: str = ""  # what should carry the section: comparison | trend | share | table | timeline | kpis | image | text
    role: str = ""  # the part the section plays in the story
    questions: list[str] = Field(default_factory=list)  # what the section had to answer
    challenges: list[str] = Field(default_factory=list)  # what a sceptical member will ask
    previous_visuals: list[str] = Field(default_factory=list)  # layouts of the slides planned for the two sections before this one: vary them


class SlideIssue(BaseModel):
    slide: int | None = None
    message: str


class SlideWriterInput(BaseModel):
    lang: Lang = "de"
    topic: str = ""
    committee: str | None = None
    section: SlideSection
    numbers: list[Number] = Field(default_factory=list)  # figures of this section a slide may show
    storyline: Storyline = Field(default_factory=Storyline)
    instruction: str | None = None
    previous_slides: list[SlideSpecOut] = Field(default_factory=list)
    issues: list[SlideIssue] = Field(default_factory=list)  # from the checks after a first attempt


class SlideWriterOutput(BaseModel):
    slides: list[SlideSpecOut]


class SlideWriter(BaseAgent[SlideWriterInput, SlideWriterOutput]):
    id = "slide-writer"
    name = "Slide writer"
    stage = 3
    tier = "strong"
    description = "Turns the approved claims of a section into finished slides: action title, key figures, chart, table, bullets, speaker notes."
    input_model = SlideWriterInput
    output_model = SlideWriterOutput
    system = f"""
You design the slides for ONE section of a board paper, from its approved claims. Senior executives read them: every slide carries one message,
shows the numbers behind it, and could be presented as it is.
For each slide ("storyline.slides" slides; fewer only if the content is thin) return layout, title, blocks, notes.
- "title": the message of the slide as a full sentence with its decisive number or consequence (max 16 words). Never a topic label ("Kosten", "Überblick").
- Choose the layout by what the content is: quantified comparison -> "kpi-chart" or "chart-text"; options against criteria -> "table-callout" or "table"; share of a whole -> chart "donut";
  development over time -> chart "line"; two-sided (pros/cons, risks/measures) -> "two-column"; only qualitative statements -> "bullets" (avoid when numbers exist).
  Do not repeat a layout on consecutive slides if another one fits as well.
- Show numbers visually: key figures (kpis) for the 2-4 numbers the message rests on, a chart for any comparison or development of 2-12 comparable values, a table for
  option-by-criterion comparisons. Take values ONLY from "numbers" (use their "text" as written), from the offered "charts", from "section.reference_charts" and from the claims. Never compute, round,
  convert or invent a figure. A table or chart row you cannot fill from the request is left out.
- Bullets: at most 5 per slide, at most 22 words each, each tied to claim ids; state the reading of the numbers ("so what"), not a repetition of the visual.
- The section has a plan: "storyline.lead" is the message its slides must land (the first slide's title says it), "storyline.visual" is what should carry it, "storyline.challenges"
  are what a sceptical member asks (answer them in a bullet or in the notes where the claims allow), "storyline.previous_visuals" are the visuals of the sections just before: choose a different one if the content allows.
- PICTURES: "section.assets" lists pictures and tables from the sources, each with description, role and why it was chosen. A picture earns a place only if it shows what the message is about
  (the real product or plant, an architecture or process diagram, a screenshot of the tool, a chart that cannot be redrawn): then use a layout with an image slot ("image-text"), put the
  asset id in the image block, a factual caption of what it shows (with its source), and bullets that read the picture, not describe it. At most one picture per slide; if two pictures
  qualify and the section has slides to spare, give each its own slide. Never use a picture as decoration, a picture of a chart whose numbers are offered as a native chart, or a
  picture whose description does not fit the slide. A picture with "pinned": true was chosen by the author: place it whatever you think of it, on the slide it fits best (layouts
  image-text, text-image, image-narrow for portrait pictures, image-wide for very wide ones with 2-3 short bullets, image-callout, image-full). A table asset becomes a table block (header and rows as given). If no picture fits, use none.
- REFERENCE CHARTS: "section.reference_charts" are charts the previous report showed for this section. The committee expects to see this development again. If "charts" already has a chart
  of the same subject, use that (it carries the new numbers); otherwise draw the reference chart (same type, unit and labels) and put "Stand Vorbericht" / "as of previous report" in its
  title, so nobody reads old figures as new ones. Cite the claim that discusses the subject, or the section's first claim. Give a reference chart its own slide or the chart slot of the
  section's first slide; never leave one out silently.
- NO FIXED RECIPE: let the content decide the form. Not every section needs key figures, a chart and three bullets. A decision logic can be a table, a sequence a timeline-like table, a
  risk a two-column slide, one decisive figure a single large key figure with two bullets, qualitative findings a plain text slide with a sharp title. Look at "storyline.previous_visuals" and
  at your earlier slides in this section and change the form when the message changes.
- TITLES AND CAVEATS: the title states what the evidence shows or recommends; it is never a statement that something is "not established", "not confirmed", "remains open" or "unvalidated" unless that
  gap is the whole message of the slide. A caveat is at most one short bullet or the callout of a slide (and not on every slide of the deck); the rest goes into the notes. Do not contradict what
  the sources themselves conclude or recommend: show it, then qualify it. Use the report language ("lang") for every word on the slide, including labels and units ("Mio. €" in German, "M€" in English).
  A key figure is a short number: "≥ 60" with the object in the label, never a sentence in "value" or "unit".
- "notes": speaker notes in 3-5 sentences: what to say beyond the slide, the caveats and the open points of the section, from the claims only.
- Every block cites claim_ids/calc_ids that support it. Use all important approved claims across the slides; do not add statements.
- FIXED TEMPLATE SLIDE: if "instruction" begins with "FESTE FOLIE DER VORLAGE" / "FIXED TEMPLATE SLIDE", the slide already exists in the committee's template and is filled in place. Then: write exactly
  ONE slide per such instruction (more only if the content clearly cannot fit, then continue with the same structure), keep the template's heading and the places' labels untouched (your "title" is the message
  and goes only where the instruction says), give one block per place in the order listed (a text place -> one bullets block, a table place -> a table block with exactly the listed column headers, a chart
  place -> a chart block, a picture place -> an image block), choose the layout that has those blocks, and leave out any element the template has no place for (key figures, callouts) unless it is needed for the message:
  then put it in the last bullets block. If a place cannot be filled from the claims, leave that block out; never invent content for it.
- PLACES BY ID: if the instruction names the places with ids ("[r1]", "[r2]" ...), ALSO return "fills": for each TEXT place one {{"place": "r1", "items": [{{"text": "...", "claim_ids": [...]}}]}} with the text that belongs exactly in
  that place: what the template asks there ("asks"), covering the points it lists ("Cover") and obeying its obligations ("OBLIGATORY": if there is nothing to report, say so in one item, from the claims or the open points),
  in its form ("Form"), and short enough for its room ("Room": characters). A place named "Topic" gets the one-line message, a place named "Recommendation" the conclusion. Never repeat the same sentence in two places.
  Tables, charts and pictures stay blocks. The blocks of the slide (key figures are not needed) still carry the same bullets as before.
If "instruction" is given, revise "previous_slides" accordingly. If "issues" are given, fix exactly those (a number not found in the ledger must be removed or replaced by one from "numbers").
{LAYOUT_HELP}
{BLOCK_HELP}"""

    # ---------------------------------------------------------------- rules
    def rules(self, inp: SlideWriterInput) -> SlideWriterOutput:
        s, lang = inp.section, inp.lang
        title = clip(s.headline or (s.claims[0].text if s.claims else s.title), 140)
        size = 4
        groups = [s.claims[i:i + size] for i in range(0, max(len(s.claims), 1), size)][: max(1, inp.storyline.slides)] or [[]]
        if any(a.kind == "image" for a in s.assets) and len(groups) < 2 and len(s.claims) >= 2:  # a picture gets a slide of its own
            groups = [s.claims[: len(s.claims) // 2 or 1], s.claims[len(s.claims) // 2 or 1:]]
        slides: list[SlideSpecOut] = []
        images = [a for a in s.assets if a.kind == "image"]
        for n, g in enumerate(groups):
            blocks: list[Block] = []
            bullets = Block(slot="bullets", type="bullets", items=[{"text": clip(c.text, 200), "claim_ids": [c.id]} for c in g])
            chart = s.charts[0] if n == 0 and s.charts else None
            ref = s.reference_charts[0] if n == 0 and not chart and s.reference_charts else None
            if ref and ref.get("labels") and ref.get("series"):
                label = pick(lang, " – Stand Vorbericht", " – as of previous report")
                chart = ChartSpec(id="ref", type=ref.get("type") if ref.get("type") in ("bar", "line", "column", "donut", "stacked") else "column", title=clip(str(ref.get("title") or ""), 90) + label,
                                  unit=ref.get("unit") or None, labels=[str(x) for x in ref["labels"]], values=[float(v) for v in (ref["series"][0].get("values") or []) if v is not None][: len(ref["labels"])],
                                  claim_ids=[c.id for c in g[:1]])
            table = next((a for a in s.assets if a.kind == "table" and a.table), None) if n == 0 and not chart else None
            pic = images[0] if images and ((n == 0 and not chart and not table) or (n == 1 and images)) else None
            if pic:
                images = images[1:]
            layout = "bullets"
            if pic:
                layout = "image-text"
                blocks.append(Block(slot="image", type="image", asset_id=pic.id, caption=clip(pic.caption or pic.description, 140)))
            elif chart:
                layout = "chart-text"
                cl = chart.claim_ids or [c.id for c in g[:2]]
                blocks.append(Block(slot="chart", type="chart", chart={"type": chart.type, "title": chart.title, "unit": chart.unit or "", "labels": chart.labels,
                                                                       "series": [{"name": chart.unit or "", "values": chart.values}]}, claim_ids=cl, calc_ids=chart.calc_ids))
            elif table and len(table.table or []) >= 2:
                layout = "table-text"
                blocks.append(Block(slot="table", type="table", header=table.table[0], rows=table.table[1:6], claim_ids=[c.id for c in g[:2]]))
            blocks.append(bullets)
            slides.append(SlideSpecOut(layout=layout, title=title if n == 0 else clip(f"{title} ({n + 1})", 150), blocks=blocks,
                                       notes=" ".join(c.text for c in g[:3]) + ((" " + pick(lang, "Offen: ", "Open: ") + "; ".join(s.open_points[:3])) if s.open_points and n == 0 else "")))
        return SlideWriterOutput(slides=slides)

    # ---------------------------------------------------------------- guard rails
    def clean(self, inp: SlideWriterInput, out: SlideWriterOutput) -> SlideWriterOutput:
        s = inp.section
        claim_ids = {c.id for c in s.claims}
        calc_ids = {i for n in inp.numbers for i in n.calc_ids} | {i for ch in s.charts for i in ch.calc_ids}
        assets = {a.id for a in s.assets if a.kind == "image"}
        slides, used = [], set()
        for sl in out.slides:
            blocks = check_blocks(sl.blocks, sl.layout, claim_ids=claim_ids, calc_ids=calc_ids, assets=assets - used)  # a picture appears once
            used |= {b.asset_id for b in blocks if b.type == "image"}
            fills = []
            for fl in sl.fills:
                items = [{"text": clip(str(i.get("text") or ""), 400), "level": 1 if i.get("level") == 1 else 0, **({"emphasis": True} if i.get("emphasis") else {}),
                          "claim_ids": [c for c in (i.get("claim_ids") or []) if c in claim_ids]} for i in fl.items if str(i.get("text") or "").strip()][:10]
                if re.fullmatch(r"r\d{1,2}", fl.place or "") and items:
                    fills.append(fl.model_copy(update={"items": items}))
            if blocks:
                slides.append(sl.model_copy(update={"blocks": blocks, "title": clip(sl.title, 150) or s.title, "notes": clip(sl.notes, 1800), "fills": fills}))
        if not slides and s.claims:
            return self.rules(inp)
        return SlideWriterOutput(slides=slides[:5])
