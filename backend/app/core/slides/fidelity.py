"""Is a finished deck still the committee's template? Compares the deck with the template it was built in.

Checks (each problem is one plain sentence):
  - the theme, the slide master and the layouts are the template's own, unchanged
  - every slide uses a layout the template has
  - no font is named on a slide that the template does not use (text inherits the template's fonts)
  - the template's cover and closing slides are still there (first and last) with their pictures
Used by the tests; the same call can audit a deck a user complains about.
"""
from __future__ import annotations

import io
import re
import zipfile

from lxml import etree
from pptx import Presentation

PARTS = re.compile(r"^ppt/(theme/theme\d+|slideMasters/slideMaster\d+|slideLayouts/slideLayout\d+)\.xml$")
INHERIT = ("+mn-lt", "+mj-lt", "+mn-ea", "+mj-ea", "+mn-cs", "+mj-cs", "")


_CHOICE = {"information": {"information", "info", "zur information", "for information", "zur kenntnisnahme"}, "decision": {"entscheidung", "decision", "zur entscheidung", "for decision", "beschluss", "zur beschlussfassung"}}


def _choice_word(text: str) -> str | None:
    w = " ".join(text.split()).strip("\u2610\u25a1\u2b1c:–- ").lower()
    return next((k for k, v in _CHOICE.items() if w in v), None)


def _canon(data: bytes) -> bytes:
    return etree.tostring(etree.fromstring(data), method="c14n")


def check(template: bytes, deck: bytes) -> list[str]:
    problems: list[str] = []
    zt, zd = zipfile.ZipFile(io.BytesIO(template)), zipfile.ZipFile(io.BytesIO(deck))
    for name in sorted(n for n in zt.namelist() if PARTS.match(n)):
        if name not in zd.namelist():
            problems.append(f"{name} is missing from the deck")
        elif _canon(zt.read(name)) != _canon(zd.read(name)):
            problems.append(f"{name} was changed")
    t_prs, d_prs = Presentation(io.BytesIO(template)), Presentation(io.BytesIO(deck))
    layouts = {lay.name for lay in t_prs.slide_layouts}
    for i, sl in enumerate(d_prs.slides, 1):
        if sl.slide_layout.name not in layouts:
            problems.append(f"slide {i} uses a layout the template does not have: {sl.slide_layout.name}")
    theme_fonts = set(re.findall(r'typeface="([^"]+)"', "".join(zt.read(n).decode("utf-8", "ignore") for n in zt.namelist() if PARTS.match(n))))
    slide_xml = [zd.read(n).decode("utf-8", "ignore") for n in zd.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)]
    own = {f for x in slide_xml for f in re.findall(r'<a:latin typeface="([^"]*)"', x)} - set(INHERIT)
    stray = {f for f in own if f not in theme_fonts}
    if stray:
        problems.append("fonts on slides that the template does not use: " + ", ".join(sorted(stray)))
    t_slides, d_slides = list(t_prs.slides), list(d_prs.slides)
    from . import reference
    ref = reference.read(t_prs)
    if ref.cover is not None:
        n_pics = sum(1 for sh in t_slides[ref.cover].shapes if sh.shape_type == 13)
        if sum(1 for sh in d_slides[0].shapes if sh.shape_type == 13) < n_pics:
            problems.append("the cover lost a picture of the template's cover")
    if ref.closing is not None:
        if d_slides[-1].slide_layout.name != t_slides[ref.closing].slide_layout.name:
            problems.append("the template's closing slide is not the last slide")
    return problems


def check_frames(template: bytes, deck: bytes, plan: dict | None = None) -> list[str]:
    """Is every slide of the template still in the deck, in its order, with everything the template itself says? (A template used as it is, not a previous report.)

    For each slide of the template: the deck has it (the first slide of its group, copies of it may follow), with the same layout, and every text and picture that is not a place for the
    author (heading, labels, column headers, fixed sentences, footers, agenda, thank-you ...) is still there, word for word, at the same place."""
    from . import frames

    problems = check(template, deck)
    plan = plan or frames.analyse(template, "template")
    t_slides = list(Presentation(io.BytesIO(template)).slides)
    d_slides = list(Presentation(io.BytesIO(deck)).slides)
    pos = 0
    for f, ts in zip(plan["frames"], t_slides):
        if f["role"] == "hidden" and not any(f["regions"]):
            pass
        title = f["title"] if f.get("title_shape") and not f.get("title_free") else ""  # a heading that the layout draws is not a text of the slide; one that the template repeats on several slides is the slide's message
        found = None
        while pos < len(d_slides):
            cand = d_slides[pos]
            pos += 1
            if cand.slide_layout.name == ts.slide_layout.name and (not title or any(" ".join(sh.text_frame.text.split()) == title for sh in cand.shapes if sh.has_text_frame)):
                found = cand
                break
        if found is None:
            problems.append(f"slide {f['n']} of the template ({title or f['role']}) is not in the deck, or not in its place")
            pos = max(pos, 0)
            continue
        own = {int(r["shape"]) for r in f["regions"]} | {int(i) for i in f.get("notes", [])}  # (a designer's note is taken off the report)
        own |= {int(f["title_shape"])} if (f["role"] == "cover" or f.get("title_free")) and f.get("title_shape") else set()
        words = {int(c["label_shape"]): c["kind"] for c in f.get("choices", []) if c.get("label_shape") is not None}  # the tick labels may change their language, not their meaning
        by_id = {int(sh.shape_id): sh for sh in found.shapes}
        for sh in ts.shapes:
            sid = int(sh.shape_id)
            if sid in own or (f["role"] == "cover" and sh.has_text_frame and sh.text_frame.text.strip()):
                continue
            if sid not in by_id:
                problems.append(f"slide {f['n']}: '{(sh.text_frame.text[:40] if sh.has_text_frame else sh.name)}' of the template is missing")
            elif sh.has_text_frame and sh.text_frame.text.strip() and " ".join(by_id[sid].text_frame.text.split()) != " ".join(sh.text_frame.text.split()):
                if sid in words and _choice_word(by_id[sid].text_frame.text) == _choice_word(sh.text_frame.text) == words[sid]:
                    continue
                problems.append(f"slide {f['n']}: the template's text '{sh.text_frame.text[:40]}' was changed")
        for r in f["regions"]:
            if r.get("label_shape") and int(r["label_shape"]) not in by_id and r["kind"] in ("text", "table", "chart", "lead") and f["role"] in ("content", "summary", "decision", "sources"):
                problems.append(f"slide {f['n']}: the label '{r['label']}' of the template is missing")
            if r["kind"] == "table":
                tbl = next((sh for sh in found.shapes if sh.has_table), None)
                if tbl is not None and [" ".join(c.text.split()) for c in tbl.table.rows[0].cells] != r.get("header"):
                    problems.append(f"slide {f['n']}: the table header of the template was changed")
    return problems
