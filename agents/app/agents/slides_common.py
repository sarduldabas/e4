"""What the slide agents share: the layout catalogue, the block model and the checks every agent applies to blocks it returns.

The catalogue mirrors backend/app/core/slides/layouts.json (names, slots, capacity). The backend validates and fits the result again before it
is shown; these checks keep the agents from returning ids or structures that do not exist.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SLOT_TYPES = {"kpis": "kpis", "chart": "chart", "bullets": "bullets", "bullets2": "bullets", "table": "table", "callout": "callout", "image": "image"}

LAYOUTS: dict[str, dict] = {
    "exec-summary": {"slots": ["kpis", "bullets", "callout"], "use": "Management summary: 3-4 key figures, 3-5 key messages, the decision requested."},
    "kpi-chart": {"slots": ["kpis", "chart", "bullets"], "use": "Key figures on top, one chart, 2-4 bullets with the reading of the chart."},
    "chart-text": {"slots": ["chart", "bullets"], "use": "Large chart left, 2-5 bullets right."},
    "text-chart": {"slots": ["bullets", "chart"], "use": "Bullets left, large chart right."},
    "kpi-bullets": {"slots": ["kpis", "bullets"], "use": "2-4 key figures and 3-6 bullets below (no chart)."},
    "bullets": {"slots": ["bullets"], "use": "Plain text, 3-6 bullets. Use only when nothing is quantified."},
    "two-column": {"slots": ["bullets", "bullets2"], "use": "Two lists side by side (pros/cons, today/target, risks/measures)."},
    "table": {"slots": ["table"], "use": "A comparison table, up to 10 rows x 6 columns."},
    "table-text": {"slots": ["table", "bullets"], "use": "Table (up to 4-5 rows) with 2-3 bullets below."},
    "table-callout": {"slots": ["table", "callout"], "use": "Comparison table with the conclusion in a highlighted box."},
    "image-text": {"slots": ["image", "bullets"], "use": "A picture from the sources with bullets."},
    "text-image": {"slots": ["bullets", "image"], "use": "Bullets left, a picture from the sources right."},
    "image-narrow": {"slots": ["image", "bullets"], "use": "A portrait-format picture (narrow) with wide text beside it."},
    "image-wide": {"slots": ["image", "bullets"], "use": "A wide picture across the slide with 2-3 short bullets below."},
    "image-callout": {"slots": ["image", "callout"], "use": "A picture with the conclusion in a highlighted box."},
    "image-full": {"slots": ["image"], "use": "One picture over the whole slide (large diagram or screenshot)."},
    "decision": {"slots": ["callout", "bullets", "bullets2"], "use": "Decision slide: the proposed resolution (callout), reasons (bullets), next steps (bullets2)."},
    "chart": {"slots": ["chart"], "use": "One large chart and nothing else."},
    "chart-callout": {"slots": ["chart", "callout"], "use": "Chart left, the conclusion in a highlighted box right."},
    "chart-table": {"slots": ["chart", "table"], "use": "Chart left, the underlying table right."},
    "text-callout": {"slots": ["bullets", "callout"], "use": "Bullets left, the conclusion in a highlighted box right."},
}

LAYOUT_HELP = "\n".join(f'- "{k}": slots {v["slots"]}. {v["use"]}' for k, v in LAYOUTS.items())

BLOCK_HELP = """Blocks (each has "slot" and "type"; the slot decides the type):
- slot "kpis", type "kpis": "items": 2-4 of {"value": "12,0", "unit": "Mio. €", "label": "what it is, with object and period", "delta": "+3,2 Mio. €" (optional), "tone": "up"|"down"|"neutral", "claim_ids": [...], "calc_ids": [...]}.
  "value" is the number as written in the sources or calculations (same value, same decimals), in German notation for "de".
- slot "chart", type "chart": "chart": {"type": "column"|"bar"|"line"|"donut"|"stacked", "title": "what, unit, period", "unit": "Mio. €", "labels": [...], "series": [{"name": "...", "values": [numbers]}], "highlight": index or null}, "claim_ids": [...], "calc_ids": [...].
  Use only the charts offered in the request (same labels and values; you may change type, title and highlight).
- slot "bullets" / "bullets2", type "bullets": "items": [{"text": "...", "claim_ids": [...]}] (at most 6, each at most 22 words, one idea). An item can carry
  "emphasis": true (shown bold; use it only when the reviewer asks to emphasise or highlight a point, then for that point only).
- slot "table", type "table": "header": [...], "rows": [[...]], "highlight_row": index or null, "claim_ids": [...], "calc_ids": [...]. Cells hold values from the request only.
- slot "callout", type "callout": "title": "short label", "text": "one or two sentences", "tone": "decision"|"info"|"warn"|"good", "claim_ids": [...].
- slot "image", type "image": "asset_id": id of an offered image, "caption": "...", optional "crop": {"x","y","w","h"} as fractions of the picture."""


class Block(BaseModel):
    model_config = ConfigDict(extra="ignore")
    slot: str
    type: Literal["kpis", "chart", "bullets", "table", "callout", "image"]
    items: list[dict] = Field(default_factory=list)
    chart: dict | None = None
    header: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    highlight_row: int | None = None
    title: str = ""
    text: str = ""
    tone: str | None = None
    asset_id: str | None = None
    caption: str = ""
    crop: dict | None = None
    claim_ids: list[str] = Field(default_factory=list)
    calc_ids: list[str] = Field(default_factory=list)


class Fill(BaseModel):
    """The text of ONE place of a template slide (its id, "r1", "r2" ... as listed in the instruction): what the writer wants to see in exactly that place."""
    model_config = ConfigDict(extra="ignore")
    place: str
    items: list[dict] = Field(default_factory=list)  # {"text", "level", "emphasis", "claim_ids"}


class SlideSpecOut(BaseModel):
    model_config = ConfigDict(extra="ignore")
    layout: str = ""  # may be left empty: the layout is then chosen from the blocks
    title: str
    blocks: list[Block] = Field(default_factory=list)
    notes: str = ""
    fills: list[Fill] = Field(default_factory=list)  # template slides only: the text of each text place, by place id


class Number(BaseModel):
    """A figure of the ledger a slide may show: from an approved claim's evidence or from a calculation done in code."""
    ref: str
    label: str
    text: str  # as it may be written on a slide, e.g. "12,0"
    value: float
    unit: str | None = None
    entity: str | None = None
    period: str | None = None
    claim_ids: list[str] = Field(default_factory=list)
    calc_ids: list[str] = Field(default_factory=list)


PRIORITY = ["chart", "table", "kpis", "bullets", "callout", "image"]  # what is kept when the blocks do not fit any layout together


def block_slots(blocks: list[Block]) -> list[str] | None:
    """Slots for the blocks by type (the first bullets block is 'bullets', a second one 'bullets2'); None if a type occurs twice (except bullets)."""
    out, seen = [], {}
    for b in blocks:
        n = seen.get(b.type, 0)
        seen[b.type] = n + 1
        if b.type == "bullets":
            if n > 1:
                return None
            out.append("bullets" if n == 0 else "bullets2")
        else:
            if n:
                return None
            out.append(b.type)
    return out


def fit_layout(blocks: list[Block], preferred: str = "") -> tuple[str, list[Block], list[str]]:
    """(layout, blocks with the slots of that layout, dropped types). The preferred layout is kept when the blocks fit it; else the layout with the
    fewest unused slots that holds all blocks; if none does, the least important block types are left out until one does."""
    notes: list[str] = []
    work = list(blocks)
    while work:
        slots = block_slots(work)
        if slots is not None:
            need = sorted(slots)
            fits = [k for k, v in LAYOUTS.items() if all(x in v["slots"] for x in need)]
            if fits:
                best = preferred if preferred in fits else min(fits, key=lambda k: (len(LAYOUTS[k]["slots"]) - len(need), list(LAYOUTS).index(k)))
                order = {t: i for i, t in enumerate(LAYOUTS[best]["slots"])}
                placed = sorted((b.model_copy(update={"slot": sl}) for b, sl in zip(work, slots)), key=lambda b: order[b.slot])
                return best, placed, notes
        drop = max(work, key=lambda b: PRIORITY.index(b.type) if b.type in PRIORITY else 99)
        work.remove(drop)
        notes.append(drop.type)
    return "bullets", [], notes


def combos_help() -> str:
    """What fits together on one slide: the block combinations the layouts offer."""
    return "; ".join(sorted({" + ".join(v["slots"]).replace("bullets2", "bullets") for v in LAYOUTS.values()}, key=len))


def check_blocks(blocks: list[Block], layout: str, *, claim_ids: set[str], calc_ids: set[str], assets: set[str], unlinked_ok: set[str] | None = None,
                 inherit: tuple[list[str], list[str]] | None = None, problems: list[str] | None = None) -> list[Block]:
    """Drops what cannot stand: wrong slots, unknown ids, empty blocks. Never invents anything. `unlinked_ok` names slots whose
    bullets may stand without a claim (next steps proposed to the committee; wording the author asked for)."""
    if layout not in LAYOUTS:
        return []
    slots = LAYOUTS[layout]["slots"]
    out, used = [], set()
    why = problems if problems is not None else []
    inh_cl, inh_ca = inherit or ([], [])  # what a block derived from the slide's own content (a chart made from its table) may cite
    for b in blocks:
        if b.slot not in slots or b.slot in used or SLOT_TYPES.get(b.slot) != b.type:
            why.append(f"a {b.type} block sits in slot '{b.slot}', which layout '{layout}' does not have for it")
            continue
        cl = [i for i in b.claim_ids if i in claim_ids]
        ca = [i for i in b.calc_ids if i in calc_ids]
        if b.type in ("chart", "table", "callout") and not (cl or ca):
            cl, ca = list(inh_cl), list(inh_ca)
        upd: dict = {"claim_ids": cl, "calc_ids": ca}
        if b.type in ("bullets", "kpis"):
            items = []
            for it in b.items:
                if isinstance(it, str):
                    it = {"text": it}
                it = dict(it)
                it["claim_ids"] = [i for i in it.get("claim_ids", []) if i in claim_ids]
                if b.type == "kpis":
                    it["calc_ids"] = [i for i in it.get("calc_ids", []) if i in calc_ids]
                    if not (it["claim_ids"] or it["calc_ids"]):
                        it["claim_ids"], it["calc_ids"] = list(inh_cl), list(inh_ca)
                    if not (it["claim_ids"] or it["calc_ids"]):
                        why.append(f"key figure '{str(it.get('label', ''))[:40]}' has no source")
                        continue  # a key figure without its source is not shown
                elif not (it.get("text") or "").strip() or (not it["claim_ids"] and b.slot not in (unlinked_ok or set())):
                    continue  # a bullet without an approved claim behind it is dropped
                items.append(it)
            if not items:
                continue
            upd["items"] = items
        elif b.type == "chart":
            c = dict(b.chart or {})
            if not c.get("labels") or not c.get("series"):
                why.append("the chart has no labels or no series")
                continue
            if not (cl or ca):
                why.append("the chart cites no claim or calculation, and the slide has none to inherit")
                continue
            upd["chart"] = c
        elif b.type == "table":
            if not b.rows or not (cl or ca):
                why.append("the table is empty or cites no claim or calculation")
                continue
        elif b.type == "callout":
            if not b.text.strip():
                continue
        elif b.type == "image":
            if b.asset_id not in assets:
                continue
        out.append(b.model_copy(update=upd))
        used.add(b.slot)
    return out
