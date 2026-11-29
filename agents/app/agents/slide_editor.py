"""Agent: slide-editor. Carries out a reviewer's instruction on ONE slide and returns the revised slide (and, if asked, further slides).

The instruction can be anything about content, structure or presentation of the slide: elaborate a point, shorten, turn a table into a chart or a chart
into a table, add a chart / key figures / a conclusion box, split the slide in two, change the layout. What it must not do is leave the evidence:
figures come from the claims, the ledger numbers, the slide itself or the reviewer's own words.

Robustness: the model may leave the layout out or pick one that does not fit its blocks (the layout is then chosen from the blocks); a chart or table
derived from the slide's own content inherits that slide's sources; and when the answer has problems (blocks that could not stand, nothing done and nothing
explained) the model is asked once or twice more with the exact problems before the editor gives up.
"""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ..llm import LlmError
from .core import BaseAgent
from .section_analyst import ChartSpec
from .slide_writer import SlideAsset
from .slides_common import BLOCK_HELP, LAYOUT_HELP, LAYOUTS, Block, Number, SlideSpecOut, block_slots, check_blocks, combos_help, fit_layout
from .util import clip, pick

Lang = Literal["de", "en"]
MAX_ROUNDS = 3  # the first answer and up to two corrections


class EditClaim(BaseModel):
    id: str
    text: str
    kind: str = "fact"


class SlideEditorInput(BaseModel):
    lang: Lang = "de"
    topic: str = ""
    slide: SlideSpecOut
    instruction: str  # the reviewer's instruction, in their words
    claims: list[EditClaim] = Field(default_factory=list)  # approved claims of the section (and of the slide)
    numbers: list[Number] = Field(default_factory=list)
    charts: list[ChartSpec] = Field(default_factory=list)
    assets: list[SlideAsset] = Field(default_factory=list)
    other_titles: list[str] = Field(default_factory=list)  # titles of the other slides, to avoid repetition
    position: str = ""  # e.g. "slide 4 of 12, section 'Options and costs'"
    problems: list[str] = Field(default_factory=list)  # set by the caller on a second attempt: what was wrong with the first result


class SlideEditorOutput(BaseModel):
    slide: SlideSpecOut
    summary: str = ""  # one sentence: what was changed
    needs: list[str] = Field(default_factory=list)  # what could not be done and why (e.g. a figure that is not in the sources)
    extra_slides: list[SlideSpecOut] = Field(default_factory=list)  # further slides that follow this one (a split), at most 2


def _slide_ids(inp: SlideEditorInput) -> tuple[list[str], list[str]]:
    """Claim and calculation ids the slide cites now: what a block derived from the slide's own content may cite."""
    cl: list[str] = []
    ca: list[str] = []
    for b in inp.slide.blocks:
        cl += b.claim_ids + [i for it in b.items for i in it.get("claim_ids", [])]
        ca += b.calc_ids + [i for it in b.items for i in it.get("calc_ids", [])]
    return list(dict.fromkeys(cl)), list(dict.fromkeys(ca))


class SlideEditor(BaseAgent[SlideEditorInput, SlideEditorOutput]):
    id = "slide-editor"
    name = "Slide editor"
    stage = 3
    tier = "strong"
    description = "Carries out an instruction on one slide (wording, depth, layout, chart, table, key figures, split) without leaving the evidence."
    input_model = SlideEditorInput
    output_model = SlideEditorOutput
    system = f"""
A reviewer gives an instruction ("instruction") about ONE slide of a board paper. Carry it out and return the complete revised slide ("slide"), a
one-sentence "summary" of what you changed in the language of the report, and "needs": what you could not do and why.
Do what was asked, fully: a reviewer who asks for a chart expects a chart, one who asks to elaborate expects visibly more substance. Change only what the
instruction touches; keep the rest of the slide as it is (same claim ids, same numbers, same wording).

WHAT YOU CAN DO
- Wording: reword, shorten, elaborate, change tone, rewrite the title (keep it a full-sentence message), reorder, add or remove points, edit the speaker notes.
- Elaborate / "go deeper" / "explain more": give each point a fuller statement and add the points the claims and numbers support (up to 6 bullets of at
  most 22 words). If the material holds no more facts, explain what the facts mean (causes, consequences, what the committee has to weigh) without new
  figures or new facts, and say in "needs" that no further source material was available.
- Table to chart (or chart to table): build the chart from the table's rows: labels from the first column, one series per numeric column, values exactly as in
  the table. Type: "column"/"bar" to compare items, "line" for a development over time, "donut" for shares of a whole, "stacked" for parts of totals - or the
  type the reviewer names. A chart or table you derive from content already on the slide needs no new claim ids (leave them empty; they are inherited).
  Keep both only if the reviewer asks for both (layout "chart-table"), otherwise replace.
- Add a chart: take the series from "charts" or "numbers" (labels and values exactly as given); you may pick the type, title and highlight. Without
  suitable figures in the material do not invent any: say in "needs" which figures are missing.
- Key figures ("kpis"), a conclusion or decision box ("callout"), a comparison table: build them from claims and numbers.
- Layout: pick the layout that fits what the slide now holds, or leave "layout" empty and it is chosen from your blocks. These block combinations fit on one
  slide: {combos_help()}. If the content does not fit one slide, or the reviewer asks to split it, put the first part in "slide" and the rest in
  "extra_slides" (at most 2).
- Highlight a bar or table row, change the chart type, rename series, add a caption.
- Emphasise a point ("make the second point stand out", "highlight the risk"): set "emphasis": true on that bullet only (it is shown bold); you may also move it to the
  top or sharpen its wording if the reviewer asks for that. Take an earlier emphasis away when asked ("no bold", "remove the emphasis").
- Pictures: "assets" lists the pictures of the material (id, description, source). To add one, use a layout with an image slot (image-text, text-image, image-wide,
  image-narrow, image-full, image-callout) and a block {{"slot": "image", "type": "image", "asset_id": ..., "caption": ...}}; pick the one the reviewer describes
  (by what it shows, by its source file, or by "the diagram / the photo"). To change its size: a larger picture = a layout that gives it more room (image-full >
  image-wide > image-text), a smaller one = the reverse, "cut away the margins / show only the left half" = "crop" ({{"x","y","w","h"}} as fractions). To remove a
  picture, leave the image block out and choose a layout without an image slot. Use only ids from "assets"; if the one asked for is not there, say so in "needs".

WHAT YOU MUST NOT DO
- Facts and figures come only from "claims", "numbers", "charts", the current slide and the reviewer's own words. Text and numbers the reviewer writes in the
  instruction are theirs and may go on the slide as written. Never invent a figure, name, date or source; if something is missing, name the gap in "needs".
- Colours, fonts, the footer, page numbers and changes to the whole deck are handled elsewhere: if the instruction asks for them, do not touch the
  slide for it and say so in "needs".
- Do not return an unchanged slide without saying in "needs" why nothing was changed.
{LAYOUT_HELP}
{BLOCK_HELP}"""

    # ------------------------------------------------------------------------------------------------ rules (no model)
    def rules(self, inp: SlideEditorInput) -> SlideEditorOutput:
        return SlideEditorOutput(slide=inp.slide, summary="", needs=[pick(inp.lang, "Die Änderung benötigt das Sprachmodell; die Folie blieb unverändert.", "This change needs the language model; the slide was left unchanged.")])

    # ------------------------------------------------------------------------------------------------ checking what the model returned
    def _fix(self, inp: SlideEditorInput, sl: SlideSpecOut, problems: list[str], tag: str) -> SlideSpecOut | None:
        """One slide checked: layout chosen from the blocks if needed, blocks that cannot stand dropped. Appends what went wrong to `problems`."""
        claim_ids = {c.id for c in inp.claims}
        cl_now, ca_now = _slide_ids(inp)
        claim_ids |= set(cl_now)
        calc_ids = {i for n in inp.numbers for i in n.calc_ids} | {i for ch in inp.charts for i in ch.calc_ids} | set(ca_now)
        assets = {a.id for a in inp.assets if a.kind == "image"} | {b.asset_id for b in inp.slide.blocks if b.asset_id}
        layout = sl.layout if sl.layout in LAYOUTS else ""
        if sl.layout and not layout:
            problems.append(f"{tag}layout '{sl.layout}' does not exist")
        slots = block_slots(sl.blocks)
        consistent = bool(layout) and slots is not None and all(b.slot in LAYOUTS[layout]["slots"] and b.slot == s for b, s in zip(sl.blocks, slots))
        blocks = sl.blocks
        if not consistent:
            layout, blocks, dropped = fit_layout(sl.blocks, layout)
            if dropped:
                problems.append(f"{tag}{', '.join(dropped)} could not share the slide with the other blocks; only these combinations fit on one slide: {combos_help()}. "
                                "Put the rest on an extra slide, or choose fewer blocks")
        sub: list[str] = []
        blocks = check_blocks(blocks, layout, claim_ids=claim_ids, calc_ids=calc_ids, assets=assets, unlinked_ok={"bullets", "bullets2"}, inherit=(cl_now, ca_now), problems=sub)
        problems += [tag + x for x in sub]
        if not blocks:
            return None
        return sl.model_copy(update={"layout": layout, "blocks": blocks, "title": clip(sl.title, 150) or inp.slide.title, "notes": clip(sl.notes or inp.slide.notes, 1800)})

    def check(self, inp: SlideEditorInput, out: SlideEditorOutput) -> tuple[SlideEditorOutput, list[str]]:
        """(the answer with everything untrustworthy removed, the problems found: what the model should fix if it gets another try)."""
        problems: list[str] = []
        needs = [clip(n, 240) for n in out.needs][:4]
        main = self._fix(inp, out.slide, problems, "")
        extras: list[SlideSpecOut] = []
        for k, ex in enumerate(out.extra_slides[:2], 1):
            e = self._fix(inp, ex, problems, f"extra slide {k}: ")
            if e and (ex.title or "").strip():
                extras.append(e)
        if main is None:
            problems.append("the slide has no valid content after the checks")
            return SlideEditorOutput(slide=inp.slide, summary="", needs=needs + [pick(inp.lang, "Die Änderung konnte nicht umgesetzt werden; die Folie blieb unverändert.", "The change could not be applied; the slide was left unchanged.")]), problems
        same = main.model_dump(exclude={"notes"}) == inp.slide.model_dump(exclude={"notes"}) and main.notes == inp.slide.notes and not extras
        if same and not needs:
            problems.append("you returned the slide unchanged and gave no reason in \"needs\": make the change, or say in \"needs\" why it can not be made")
        return SlideEditorOutput(slide=main, summary=clip(out.summary, 240), needs=needs, extra_slides=extras), problems

    def clean(self, inp: SlideEditorInput, out: SlideEditorOutput) -> SlideEditorOutput:
        return self.check(inp, out)[0]

    # ------------------------------------------------------------------------------------------------ model run with corrections
    def run_model(self, inp: SlideEditorInput, llm) -> "tuple[SlideEditorOutput, dict] | None":
        system, user = self.system_prompt(), self.user_message(inp)
        usage = {"prompt_tokens": 0, "completion_tokens": 0}
        best: SlideEditorOutput | None = None
        best_n = 10**6  # number of problems of the best answer so far
        problems: list[str] = list(inp.problems)
        last_raw = ""
        for attempt in range(MAX_ROUNDS):
            msg = user
            if problems:
                msg += ("\n\n# Problems with the previous attempt\n" + "\n".join(f"- {p}" for p in problems[:8]) +
                        (f"\n\nYour previous answer was:\n{last_raw[:6000]}" if last_raw else "") + "\n\nReturn the complete corrected JSON object.")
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
                raw = SlideEditorOutput.model_validate(data)
            except ValidationError as e:
                problems = ["not valid against the schema: " + "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])]
                continue
            cleaned, problems = self.check(inp, raw)
            if best is None or len(problems) <= best_n:
                best, best_n = cleaned, len(problems)
            if not problems:
                break
        if best is None:
            raise LlmError("the slide editor did not return a usable answer")
        return best, usage
