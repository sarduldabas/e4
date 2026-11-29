"""Agent: edit-planner. Turns ANY instruction on a slide, a section or the whole deck into a short list of concrete operations.

The planner decides WHAT has to happen and to which slides; it does not write slide content. Content is written by the slide-editor, one slide at a time;
looks (colours, fonts, footer) are changed in code; structure (add, delete, move) is done in code; new research is the pipeline's job.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from .core import BaseAgent
from .util import clip, pick

Lang = Literal["de", "en"]
Scope = Literal["slide", "section", "deck"]
MAX_OPS = 12
MAX_IDS = 60


class PlanSlide(BaseModel):
    id: str
    index: int  # 1-based, as the reviewer sees it
    section_key: str
    section: str = ""
    kind: str = "content"
    locked: bool = False  # generated slides (sources, changes) can not be edited
    layout: str = ""
    title: str = ""
    content: list[str] = Field(default_factory=list)  # e.g. ["bullets(4)", "chart(column)", "table(5x3)"]
    preview: str = ""  # the first words of the slide's text
    style: dict = Field(default_factory=dict)  # this slide's own look overrides, if any


class StylePatch(BaseModel):
    """Looks. Colours as hex ("#1E8E5A") or a plain colour word; fonts by name. Leave out what stays as it is."""
    colors: dict[str, str] = Field(default_factory=dict)  # keys: title (the slide headlines), primary (main brand colour: titles, key figures, table headers, title slide), accent, text, muted
    fonts: dict[str, str] = Field(default_factory=dict)  # keys: heading, body
    table: dict[str, str] = Field(default_factory=dict)  # keys: look (striped | plain | grid | minimal), header_color (hex or colour word)
    footer: dict[str, bool | str] = Field(default_factory=dict)  # keys: show (whole footer), source_line (sources text on the left), page_number: true/false; text: own footer text


class PlanOp(BaseModel):
    op: Literal["edit_slides", "add_slide", "delete_slides", "move_slide", "set_style", "rerun"]
    slide_ids: list[str] = Field(default_factory=list)  # edit_slides, delete_slides; set_style: only for named slides (empty = per scope)
    instruction: str = ""  # edit_slides: what to do on each of the slides; add_slide: what the new slide shows; rerun: what to research or recalculate
    after_slide_id: str | None = None  # add_slide
    slide_id: str | None = None  # move_slide
    to_index: int | None = None  # move_slide: the new position, 1-based
    section_key: str | None = None  # rerun
    rerun_from: Literal["slides", "analysis", "collection"] = "analysis"  # rerun: what runs again
    style: StylePatch | None = None  # set_style


class EditPlanInput(BaseModel):
    lang: Lang = "de"
    instruction: str
    scope: Scope = "slide"
    selected_slide_id: str | None = None
    selected_section_key: str | None = None
    slides: list[PlanSlide] = Field(default_factory=list)
    sections: list[tuple[str, str]] = Field(default_factory=list)  # (key, title)
    allowed_slide_ids: list[str] = Field(default_factory=list)  # the slides the scope allows to change
    style: dict = Field(default_factory=dict)  # the deck style now
    recent: list[dict] = Field(default_factory=list)  # the reviewer's last requests on this deck, oldest first: request, scope, target, did (the operations), result, undone


class EditPlanOutput(BaseModel):
    ops: list[PlanOp] = Field(default_factory=list)
    clarification: str | None = None  # one short question, only if the instruction can not be acted on at all
    notes: list[str] = Field(default_factory=list)  # parts of the instruction that can not be done, and why


COLOUR_WORDS = ("blue", "blau", "dunkelblau", "hellblau", "green", "grün", "gruen", "dunkelgrün", "red", "rot", "orange", "yellow", "gelb", "purple", "violett", "lila",
                "black", "schwarz", "gray", "grey", "grau", "teal", "petrol", "türkis", "pink", "brown", "braun", "white", "weiß", "weiss")
FONT_WORDS = ("Arial", "Calibri", "Cambria", "Candara", "Century Gothic", "Garamond", "Georgia", "Helvetica", "Segoe UI", "Tahoma", "Times New Roman", "Trebuchet MS", "Verdana")
_OFF = r"(remove|delete|hide|drop|without|no more|get rid|entfern|lösch|ausblend|weglass|streich|ohne|weg\b|raus)"
_ON = r"(show|add|insert|display|put|einblend|zeig|hinzu|ergänz|einfüg|mit\b)"


class EditPlanner(BaseAgent[EditPlanInput, EditPlanOutput]):
    id = "edit-planner"
    name = "Edit planner"
    stage = 3
    tier = "standard"
    description = "Turns an instruction on a slide, a section or the whole deck into concrete operations (rewrite slides, add or delete slides, colours, fonts, footer, new research)."
    input_model = EditPlanInput
    output_model = EditPlanOutput
    system = """
A reviewer gives ONE instruction on a finished slide deck ("instruction"). "scope" says how far it reaches: "slide" (the selected slide), "section" (the slides of
the selected section) or "deck" (all slides). Plan what has to happen as a short list of operations ("ops"). You decide WHAT and to WHICH slides; you do not
write slide content. Refer to slides only by the ids in "slides"; only the ids in "allowed_slide_ids" may be changed.

OPERATIONS
- "edit_slides": change the content or structure of the slides in "slide_ids" (elaborate, shorten, reword, add or remove a point, turn a table into a chart or a
  chart into a table, add a chart, key figures or a conclusion box, change a title, split a slide, change the layout, edit speaker notes). "instruction": what to
  do on EACH of these slides, complete and self-contained, in the reviewer's words (the slide editor sees only this and the slide). One op can name many slides
  when the same thing is asked of all of them. If different slides need different things, use one op each.
- "add_slide": a new slide after "after_slide_id" ("instruction": what it shows). Only when a new slide is asked for.
- "delete_slides": remove the slides in "slide_ids".
- "move_slide": move "slide_id" to "to_index" (1-based position in the deck).
- "set_style": looks. "style" holds only what changes: "colors" (keys title = the slide headlines, primary = the main brand colour for titles, key figures, table
  headers and the title slide, accent, text, muted; value a hex like "#1E8E5A" or a plain colour word; for ONE slide "primary" recolours its headline, its table header and
  its key figures), "table" (how tables look: "look" = striped (filled header, every second row tinted) | plain (filled header, thin lines) | grid (lines around every
  cell) | minimal (no fill, coloured header text with a line below); "header_color" = the colour of the table header; "a different style of table" = pick another look
  than the one the slide has, "no stripes" = plain, "with borders / grid" = grid), "fonts" (heading, body; a common font name), "footer"
  (show: false removes the whole footer line; source_line: false removes only the sources text; page_number: false/true; text: an own footer text).
  Leave "slide_ids" empty to apply it as the scope says (selected slide / its section / whole deck), or name slides if the reviewer names them.
- "rerun": the content itself is to be researched or recalculated again (a fact is wrong, a figure must be recalculated, more research on a topic is needed).
  "section_key": which section; "rerun_from": "collection" (new sources needed), "analysis" (facts or figures change), "slides" (only the slide wording).
  Only for requests that need new facts; wording, charts and tables of what is already there are "edit_slides".
- The look of a table (style, stripes, borders, header colour) is "set_style" with "table", NOT "edit_slides" and never "not possible".

CONTEXT: "recent" holds the reviewer's last requests on this deck, oldest first ("request", "scope", "target" = what it concerned, "did" = the operations that were carried
out, "result", "undone": true if the reviewer took it back). The reviewer talks to you like to a colleague, so a short follow-up refers to what the previous request
was about: "make it a little shorter" after "make the headline red" means the HEADLINE; "also on the next slide", "the same here", "and bold", "bigger", "that one too",
"undo that", "no, the other colour" continue the previous request (same kind of change, same element) on the slide that is selected now, or the one named. A request
that names its own element or slide ("shorten the third bullet") does not depend on the earlier one. When the follow-up is about an element, say in "instruction"
which element ("shorten the headline of this slide to about 8 words, change nothing else"); the slide editor sees only your "instruction", never "recent". A request that
was "undone" is not to be repeated unless asked again. If the instruction depends on the previous request and "recent" does not tell what it was, ask ONE short question.

RULES
- Do the whole instruction: split a compound request into several ops. Use as few ops as possible.
- "this slide" / no slide named: the selected slide. A named slide ("slide 4", "the risk slide") is the one in "slides" with that index or title.
- A request for the whole deck that is about content ("make everything shorter", "add a conclusion to every slide") is one "edit_slides" naming all allowed
  slides; one about looks is one "set_style".
- Never put locked slides in edit_slides or delete_slides. Do not invent ids.
- What cannot be done by any operation (e.g. an animation, a video, a different file format, changing the template's master layout) goes into "notes",
  briefly, in the language of the report; do the rest.
- Only if the instruction is so vague that no operation can be derived ("make it better"), return no ops and ask ONE short question in "clarification"."""

    # ------------------------------------------------------------------------------------------------ rules (no model): looks only
    def rules(self, inp: EditPlanInput) -> EditPlanOutput:
        low = inp.instruction.lower()
        ops: list[PlanOp] = []
        footer: dict[str, bool | str] = {}
        if re.search(r"footer|fußzeile|fusszeile", low):
            if re.search(_OFF, low):
                footer["show"] = False
            elif re.search(_ON, low):
                footer["show"] = True
        if re.search(r"page number|seitenzahl|seitennummer|folienzahl|foliennummer", low):
            if re.search(_OFF, low):
                footer["page_number"] = False
            elif re.search(_ON, low):
                footer["page_number"] = True
        if re.search(r"(source|quellen)[ -]?(line|angabe|zeile)|quellenzeile", low) and re.search(_OFF, low):
            footer["source_line"] = False
        style = StylePatch(footer=footer) if footer else StylePatch()
        colour = next((w for w in sorted(COLOUR_WORDS, key=len, reverse=True) if re.search(rf"\b{w}", low)), None)
        hexm = re.search(r"#[0-9a-f]{6}\b", low)
        colour = hexm.group(0) if hexm else colour
        if colour:
            if re.search(r"headline|title|überschrift|titel|heading", low):
                style.colors["title"] = colour
            elif re.search(r"colou?r theme|farbschema|farbwelt|main colou?r|hauptfarbe|brand|primary|haupt", low):
                style.colors["primary"] = colour
        font = next((f for f in FONT_WORDS if f.lower() in low), None)
        if font and re.search(r"font|schrift", low):
            style.fonts = {"heading": font, "body": font}
        if style.colors or style.fonts or style.footer or style.table:
            ops.append(PlanOp(op="set_style", style=style))
        if not ops and inp.scope == "section" and inp.selected_section_key in {k for k, _ in inp.sections}:
            # without a language model the pipeline's own rules write the section's slides again (what the earlier Ask AI did)
            ops.append(PlanOp(op="rerun", section_key=inp.selected_section_key, rerun_from="slides", instruction=inp.instruction))
        if not ops:
            return EditPlanOutput(clarification=pick(inp.lang, "Diese Änderung benötigt das Sprachmodell. Ohne es kann ich nur die Fußzeile, Seitenzahlen, Überschriftsfarbe und Schriftart ändern.",
                                                    "This change needs the language model. Without it I can only change the footer, page numbers, headline colour and font."))
        return EditPlanOutput(ops=ops)

    # ------------------------------------------------------------------------------------------------ what the model may and may not ask for
    def clean(self, inp: EditPlanInput, out: EditPlanOutput) -> EditPlanOutput:
        by_id = {s.id: s for s in inp.slides}
        allowed = {i for i in (inp.allowed_slide_ids or [s.id for s in inp.slides]) if i in by_id and not by_id[i].locked}
        order = {s.id: n for n, s in enumerate(inp.slides)}
        keys = {k for k, _ in inp.sections}
        notes = [clip(n, 240) for n in out.notes][:4]
        ops: list[PlanOp] = []
        for op in out.ops:
            ids = list(dict.fromkeys(i for i in op.slide_ids if i in by_id))[:MAX_IDS]
            if op.op == "edit_slides":
                ids = sorted((i for i in ids if i in allowed), key=order.get)
                if not ids or not op.instruction.strip():
                    continue
                ops.append(PlanOp(op="edit_slides", slide_ids=ids, instruction=clip(op.instruction, 1200)))
            elif op.op == "add_slide":
                after = op.after_slide_id if op.after_slide_id in by_id else (inp.selected_slide_id if inp.selected_slide_id in by_id else None)
                if not op.instruction.strip():
                    continue
                ops.append(PlanOp(op="add_slide", after_slide_id=after, instruction=clip(op.instruction, 1200)))
            elif op.op == "delete_slides":
                ids = [i for i in ids if i in allowed and by_id[i].kind not in ("title",)]
                if ids:
                    ops.append(PlanOp(op="delete_slides", slide_ids=ids))
            elif op.op == "move_slide":
                if op.slide_id in allowed and op.to_index:
                    ops.append(PlanOp(op="move_slide", slide_id=op.slide_id, to_index=max(1, min(int(op.to_index), len(inp.slides)))))
            elif op.op == "set_style":
                st = op.style
                if st and (st.colors or st.fonts or st.footer or st.table):
                    ops.append(PlanOp(op="set_style", slide_ids=[i for i in ids if i in allowed], style=st))
            elif op.op == "rerun":
                sk = op.section_key if op.section_key in keys else (by_id[inp.selected_slide_id].section_key if inp.selected_slide_id in by_id else inp.selected_section_key)
                if sk in keys and op.instruction.strip():
                    ops.append(PlanOp(op="rerun", section_key=sk, instruction=clip(op.instruction, 600), rerun_from=op.rerun_from))
        clar = out.clarification if not ops else None
        if not ops and not clar:
            clar = pick(inp.lang, "Was genau soll geändert werden?", "What exactly should change?")
        return EditPlanOutput(ops=ops[:MAX_OPS], clarification=clar, notes=notes)
