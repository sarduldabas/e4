"""The look-and-repair loop: a deck is looked at (by a scripted vision model here), mended with typed operations and looked at again before the author sees it.
A round that does not make the deck better is undone; the repairs are kept as patches and come back when the deck is built again."""
import io

import pytest
from pptx import Presentation

from app.core.slides import raster
from app.services import mend, slides as slides_svc
from app.services.ctx import get_report

from .cto_template import make_cto_template
from .test_template_frames import _report, research

pytestmark = pytest.mark.skipif(not raster.available(), reason="needs LibreOffice and pdftoppm")


class Eyes:
    """Stands in for the vision agents. The inspector reports one misplaced shape until the repairer has moved it (or for ever when `stubborn`)."""

    def __init__(self, ctx, stubborn=False):
        self.real, self.stubborn = ctx.runner.run_env, stubborn
        self.target = None  # (tag, shape id)
        self.fixed = False
        self.looks = 0
        self.pictures = 0
        ctx.runner.run_env = self

    def __call__(self, agent_id, payload, **kw):
        if agent_id == "deck-inspector":
            self.looks += 1
            self.pictures += sum(bool(s["image"]) + bool(s["template_image"]) for s in payload["slides"])
            if self.fixed and not self.stubborn:
                return {"mode": "llm", "output": {"issues": []}}
            for s in payload["slides"]:
                mine = [x for x in s["shapes"] if x["kind"] == "text" and not x["locked"] and len(x["text"]) > 30]
                if mine and (self.target is None or self.target[0] == s["tag"]):
                    self.target = (s["tag"], mine[0]["id"])
                    return {"mode": "llm", "output": {"issues": [{"slide": s["n"], "shape": mine[0]["id"], "kind": "misaligned", "message": "The text sits off its frame."}]}}
            return {"mode": "llm", "output": {"issues": []}}
        if agent_id == "deck-repairer":
            assert payload["issues"] and payload["image"]
            self.fixed = True
            return {"mode": "llm", "output": {"ops": [{"op": "set_box", "shape": payload["issues"][0]["shape"], "box": [6, 30, 50, 40]}], "summary": "moved"}}
        return self.real(agent_id, payload, **kw)


def _build(make_client, tmp_path, stubborn=False):
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", make_cto_template(boxes="shape"), "template")])
    ctx = c.app.state.ctx
    eyes = Eyes(ctx, stubborn)
    research(c, base)
    with ctx.db.session() as s:
        ver = get_report(s, rid).version_no
    return c, ctx, rid, base, ver, eyes


def _box(deck: bytes, tag: str, sid: int):
    prs = Presentation(io.BytesIO(deck))
    sl = next(s for s in prs.slides if (s._element.cSld.get("name") or "") == tag)
    sh = next(x for x in sl.shapes if int(x.shape_id) == sid)
    return round(100 * sh.left / prs.slide_width), round(100 * sh.top / prs.slide_height)


def test_what_the_pictures_show_is_mended_before_the_author_sees_the_deck_and_the_repair_survives_a_rebuild(make_client, tmp_path):
    c, ctx, rid, base, ver, eyes = _build(make_client, tmp_path)
    assert eyes.looks >= 2 and eyes.fixed  # looked, mended, looked again
    assert eyes.pictures > eyes.looks  # the template slide came with the result
    tag, sid = eyes.target
    deck = c.get(f"{base}/deck/download").content
    assert _box(deck, tag, sid) == (6, 30)
    patches = mend.stored(ctx, rid, ver)
    assert any(p["op"] == "set_box" and p["shape"] == sid for p in patches)
    slides_svc.build_deck_file(ctx, rid)  # built again, without a new look
    assert _box(c.get(f"{base}/deck/download").content, tag, sid) == (6, 30)
    qa = c.get(f"{base}/deck").json()["template_check"]
    assert qa["looked"] and not [i for i in qa["issues"] if i["kind"] == "visual"]


def test_a_round_that_does_not_make_the_deck_better_is_undone(make_client, tmp_path):
    c, ctx, rid, base, ver, eyes = _build(make_client, tmp_path, stubborn=True)
    tag, sid = eyes.target
    assert _box(c.get(f"{base}/deck/download").content, tag, sid) != (6, 30)  # the repair did not help, so it was not kept
    assert not [p for p in mend.stored(ctx, rid, ver) if p["op"] == "set_box"]
    qa = c.get(f"{base}/deck").json()["template_check"]
    assert [i for i in qa["issues"] if i["kind"] == "visual"]  # and the author is told what is left
    assert eyes.looks <= 1 + mend.ROUNDS


class Reviewer:
    """A scripted vision model that knows nothing about this template: it reports what a person would (an empty option box, an empty labelled box, a tiny picture) and mends it only through
    the typed operations it is given in the payload (shape ids, 'ticks.apply', the brief)."""

    def __init__(self, ctx):
        self.real = ctx.runner.run_env
        self.ticked = set()
        self.payloads = []
        ctx.runner.run_env = self

    def __call__(self, agent_id, payload, **kw):
        if agent_id == "deck-inspector":
            out = []
            for s in payload["slides"]:
                for x in s["shapes"]:
                    if x["kind"] == "box" and x.get("small") and (s["tag"], x["id"]) not in self.ticked:
                        out.append({"slide": s["n"], "shape": x["id"], "kind": "unticked", "message": "An option box is not ticked.", "severity": "blocker", "fix": "tick the box"})
                        break
                if out:
                    break
            return {"mode": "llm", "output": {"issues": out}}
        if agent_id == "deck-repairer":
            self.payloads.append(payload)
            ops = []
            for x in payload["issues"]:
                if x["kind"] == "unticked":
                    ops.append({"op": "mark_tick", "shape": x["shape"]})
                    self.ticked.add((payload["tag"], x["shape"]))
            return {"mode": "llm", "output": {"ops": ops, "summary": "ticked"}}
        return self.real(agent_id, payload, **kw)


def test_a_gap_the_model_finds_is_mended_with_the_typed_operations_until_none_is_left(make_client, tmp_path):
    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", make_cto_template(boxes="shape"), "template")])
    ctx = c.app.state.ctx
    rv = Reviewer(ctx)
    research(c, base)
    with ctx.db.session() as s:
        ver = get_report(s, rid).version_no
    assert rv.ticked and rv.payloads  # the repairer was asked, and ticked
    p = rv.payloads[0]
    assert p["brief"]["topic"] and p["ticks"]["apply"] in ("information", "decision") and p["content"]  # it was given the brief, the option that applies and the deck's own statements
    patches = mend.stored(ctx, rid, ver)
    assert any(o["op"] == "mark_tick" for o in patches)
    qa = c.get(f"{base}/deck").json()["template_check"]
    assert qa["looked"] and not [i for i in qa["issues"] if i["kind"] == "visual"]  # nothing is left for the author
    deck = c.get(f"{base}/deck/download").content
    prs = Presentation(io.BytesIO(deck))
    marked = [sh for sl in prs.slides for sh in sl.shapes if sh.has_text_frame and sh.text_frame.text.strip() == "X"]
    assert len(marked) >= 2  # the repaired boxes carry their mark in the finished file
