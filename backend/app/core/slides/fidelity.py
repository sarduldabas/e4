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
