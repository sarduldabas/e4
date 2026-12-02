"""Making a text fit a place without making it small: the text is shortened at a natural boundary (a sentence, a clause), never in the middle of a word, and the font stays readable.

Typography policy of the deck builder (all sizes in points):
  FLOOR_PT   nothing the report writes is set smaller than this (the template's own fixed texts are not touched)
  MIN_SHARE  a text may be set smaller than the template's size for its place, but only down to this share of it (and never below FLOOR_PT); beyond that the section continues on a copy of the slide
"""
from __future__ import annotations

import re

FLOOR_PT = 12
MIN_SHARE = 0.85
CLAUSE = re.compile(r"[.;:!?](?=\s)|(?<=\s)[–—-](?=\s)|,(?=\s)|\s(?=(?:und|and|oder|or|sowie|while|whereas|wobei|aber|but)\s)", re.I)
TAIL_WORDS = {"und", "and", "oder", "or", "der", "die", "das", "den", "dem", "des", "the", "a", "an", "of", "to", "in", "für", "for", "mit", "with", "von", "by", "bei", "at", "on", "zu", "als", "as", "is", "ist", "are", "sind"}


def shorten(text: str, limit: int) -> str:
    """The text cut to at most `limit` characters: at the last sentence or clause boundary that keeps at least 40 % of the room, else at a word boundary with an ellipsis."""
    t = " ".join((text or "").split())
    if limit <= 0 or len(t) <= limit:
        return t
    best = -1
    for m in CLAUSE.finditer(t[: limit + 1]):
        if m.start() >= limit * 0.4:
            best = m.start() if t[m.start()] not in ".;:!?" else m.start() + (1 if t[m.start()] == "." else 0)
    if best > 0:
        return t[:best].rstrip(" ,;:–—-")
    cut = t[: max(1, limit - 1)]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    words = cut.split()
    while len(words) > 1 and words[-1].lower().strip(",;:") in TAIL_WORDS:
        words.pop()
    return " ".join(words).rstrip(" ,;:–—-") + "…"
