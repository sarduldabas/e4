"""What the schema cannot see but PowerPoint refuses ("PowerPoint found a problem with content ... Repair"): the package of a deck must hold together.
Checked: every slide is in exactly one section when the deck has sections (and no section names a slide that is gone), every relationship id used in a slide exists, the target of every
relationship is in the package, slide ids are unique, and no slide has two shapes with the same id."""
from __future__ import annotations

import io
import posixpath
import re
import zipfile

from lxml import etree

NS = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main", "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
R = "{%s}" % NS["r"]


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    d, b = posixpath.split(part)
    name = posixpath.join(d, "_rels", b + ".rels")
    if name not in z.namelist():
        return {}
    root = etree.fromstring(z.read(name))
    out = {}
    for r in root:
        tgt = r.get("Target", "")
        if r.get("TargetMode") == "External":
            out[r.get("Id")] = ("external", tgt)
        else:
            out[r.get("Id")] = ("internal", posixpath.normpath(tgt[1:] if tgt.startswith("/") else posixpath.join(d, tgt)))
    return out


def sections(data: bytes) -> list[str]:
    """What is wrong with the sections of the slide panel."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        pres = etree.fromstring(z.read("ppt/presentation.xml"))
    ids = [i.get("id") for i in pres.findall(".//p:sldIdLst/p:sldId", NS)]
    listed = [i.get("id") for i in pres.findall(".//p14:sectionLst/p14:section/p14:sldIdLst/p14:sldId", NS)]
    if pres.find(".//p14:sectionLst", NS) is None:
        return []
    out = []
    gone = sorted(set(listed) - set(ids))
    if gone:
        out.append(f"a section names slides that are not in the deck ({', '.join(gone)})")
    missing = [i for i in ids if i not in listed]
    if missing:
        out.append(f"{len(missing)} slide(s) are in no section")
    if len(listed) != len(set(listed)):
        out.append("a slide is in two sections")
    return out


def check(data: bytes) -> list[str]:
    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        pres = etree.fromstring(z.read("ppt/presentation.xml"))
        ids = [i.get("id") for i in pres.findall(".//p:sldIdLst/p:sldId", NS)]
        if len(ids) != len(set(ids)):
            out.append("two slides have the same id")
        out += sections(data)
        for n in sorted(x for x in names if re.match(r"ppt/(slides|slideLayouts|slideMasters)/[^/]+\.xml$", x)):
            rels = _rels(z, n)
            root = etree.fromstring(z.read(n))
            used = {v for el in root.iter() for k, v in el.attrib.items() if k.startswith(R)}
            for rid in sorted(used):
                if rid not in rels:
                    out.append(f"{n}: relationship {rid} is used but does not exist")
            for rid, (kind, tgt) in rels.items():
                if kind == "internal" and tgt not in names:
                    out.append(f"{n}: relationship {rid} points to {tgt}, which is not in the package")
            if n.startswith("ppt/slides/"):
                seen, dup = set(), set()
                for el in root.iter("{%s}cNvPr" % NS["p"]):
                    i = el.get("id")
                    (dup if i in seen else seen).add(i)
                if dup:
                    out.append(f"{n}: shape id(s) {', '.join(sorted(dup))} used twice")
    return out


def unique_shape_ids(prs) -> int:
    """Every shape of a slide gets its own id (PowerPoint offers to "repair" a slide where two shapes share one: cloned shapes and cloned slides bring the id of the original along). The first
    shape keeps its id, so the references that point at it (animations, connectors) stay right; a later one gets the next free number. Returns how many were renumbered."""
    P = "{%s}" % NS["p"]
    changed = 0
    for sl in prs.slides:
        els = list(sl._element.iter(P + "cNvPr"))
        used = {int(e.get("id")) for e in els if (e.get("id") or "").isdigit()}
        nxt = max(used | {1}) + 1
        seen: set[str] = set()
        for e in els:
            i = e.get("id")
            if i is None or i in seen or not i.isdigit():
                if i is None or not i.isdigit() or i in seen:
                    e.set("id", str(nxt))
                    seen.add(str(nxt))
                    nxt += 1
                    changed += 1
                continue
            seen.add(i)
    return changed


def sync_sections(prs) -> None:
    """Make the section list of the slide panel say what the deck is now: every slide in exactly one section, in the order of the slides. A slide the template had stays in its section; a slide the
    build added (a copy, an additional slide) goes into the section of the slide before it; a slide that is gone is taken out. Without sections nothing is done."""
    pres = prs.part._element
    lst = pres.find(".//p14:sectionLst", NS)
    if lst is None:
        return
    secs = lst.findall("p14:section", NS)
    if not secs:
        return
    of = {}
    for k, s in enumerate(secs):
        for i in s.findall("p14:sldIdLst/p14:sldId", NS):
            of.setdefault(i.get("id"), k)
    ids = [i.get("id") for i in prs.slides._sldIdLst]
    mine, cur = {}, 0
    for i in ids:
        cur = max(cur, of.get(i, cur))  # never back to an earlier section: the sections must follow the order of the slides
        mine[i] = cur
    P14 = "{%s}" % NS["p14"]
    for k, s in enumerate(secs):
        box = s.find("p14:sldIdLst", NS)
        if box is None:
            box = etree.SubElement(s, P14 + "sldIdLst")
        for c in list(box):
            box.remove(c)
        for i in ids:
            if mine[i] == k:
                etree.SubElement(box, P14 + "sldId", id=i)
