"""The blueprint of a template: requirements from the prompts, the reading of the eye on the frames, the cache by content, and the author's corrections."""
from __future__ import annotations

import io
import json

from app.core.slides import blueprint as bp, frames
from app.services import frameplan

from .cto_template import make_cto_template

CTO = make_cto_template()


def _plan():
    p = frames.analyse(CTO)
    bp.enrich(p)
    return p


def test_the_prompt_of_the_risk_slide_becomes_requirements_the_writer_can_follow():
    p = _plan()
    risk = next(r for f in p["frames"] for r in f["regions"] if r["label"].startswith("Risk Assessment"))
    req = risk["requirement"]
    assert "financial" in req["must_cover"] and "scheduling" in req["must_cover"]
    assert any("There are no risks" in x for x in req["rules"])  # the slide must be filled even when there is nothing to report
    cost = next(r for f in p["frames"] for r in f["regions"] if r["label"].startswith("Cost Situation"))
    assert cost["requirement"]["format"] == "absolute and delta"
    assert risk["room"]["chars"] > 500 and all(r["room"]["chars"] > 0 for f in p["frames"] for r in f["regions"] if r["kind"] in ("text", "lead"))


def test_footer_fields_with_a_value_are_found_once_per_label_across_the_slides():
    fl = {x["label"]: x for x in bp.fields(CTO, _plan())}
    assert {"Datum", "OE", "KSU-Klasse", "Einstufung"} <= set(fl)
    assert fl["Einstufung"]["value"] == "VERTRAULICH" and len(fl["Datum"]["shapes"]) == 4


def test_the_eye_can_add_a_place_remove_a_fixed_text_and_the_program_keeps_the_rest_and_the_differences_are_recorded():
    p = _plan()
    f3 = p["frames"][3]  # the risk slide
    keep = [r["shape"] for r in f3["regions"]]
    footer = next(x for x in bp.facts(CTO)[3]["shapes"] if x["text"].startswith("Datum"))
    # the eye wrongly calls the footer a place: it is dropped by the rules (a place lies above the footer band)
    reads = [{"n": 4, "role": "content", "shapes": [{"id": footer["id"], "role": "place", "place_kind": "text"}] + [{"id": s, "role": "place", "place_kind": "text"} for s in keep]}]
    p2, dis = bp.apply(CTO, p, reads)
    assert [r["shape"] for r in p2["frames"][3]["regions"]] == keep
    # the eye turns a place into a fixed text (a plain text box, not a placeholder): it stops being a place and the difference is kept
    plain = next((r for f in p["frames"] for r in f["regions"] if not r["placeholder"]), None)
    if plain:
        n = next(f["n"] for f in p["frames"] if plain in f["regions"])
        p3, dis = bp.apply(CTO, p, [{"n": n, "role": "content", "shapes": [{"id": plain["shape"], "role": "fixed"}]}])
        assert any(d["what"] == "place_removed" and d["n"] == n for d in dis)


def test_a_slide_the_eye_calls_a_cover_stays_unchanged_and_an_unknown_answer_changes_nothing():
    p = _plan()
    before = json.dumps(p, sort_keys=True)
    p2, dis = bp.apply(CTO, p, [{"n": 99, "role": "static", "shapes": []}])
    assert json.dumps(p2, sort_keys=True) == before and dis == []
    p3, dis = bp.apply(CTO, p, [{"n": 1, "role": "content", "shapes": []}])
    assert p3["frames"][0]["role"] == "cover"


def test_the_picture_of_a_slide_carries_a_frame_and_the_id_of_every_shape():
    from app.core.slides import raster

    if not raster.available():
        return
    pics = raster.pngs(CTO, 40)
    fa = bp.facts(CTO)
    out = bp.annotate(pics[1], fa[1]["shapes"])
    assert out[:4] == b"\x89PNG" and out != pics[1]


def test_corrections_of_the_author_are_applied_on_every_report_of_the_template():
    p = _plan()
    first = p["frames"][3]["regions"][0]
    p2 = frameplan.apply_corrections(json.loads(json.dumps(p)), {"not_places": [{"n": 4, "shape": first["shape"]}]})
    assert first["shape"] not in [r["shape"] for r in p2["frames"][3]["regions"]]
    assert [r["id"] for r in p2["frames"][3]["regions"]] == [f"r{k}" for k in range(1, len(p2["frames"][3]["regions"]) + 1)]


# ------------------------------------------------------------------------------------------------ content written per place
from app.core.slides import normalise  # noqa: E402
from app.core.slides.render_frames import build_frames_pptx  # noqa: E402
from pptx import Presentation  # noqa: E402


def _risk_deck(spec: dict, plan: dict | None = None) -> str:
    plan = plan or _plan()
    data = build_frames_pptx(CTO, {4: [normalise(spec, "en")[0]]}, lang="en", plan=plan)
    return "\n".join(sh.text_frame.text for sh in Presentation(io.BytesIO(data)).slides[3].shapes if sh.has_text_frame)


def _risk_spec(**kw) -> dict:
    return {"layout": "bullets", "title": "Risks", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Single source for chip X", "claim_ids": ["c1"]}]}], **kw}


def test_the_text_a_place_was_written_for_goes_exactly_into_that_place():
    p = _plan()
    rid = p["frames"][3]["regions"][0]["id"]
    out = _risk_deck(_risk_spec(fills=[{"place": rid, "items": [{"text": "There are no risks", "claim_ids": ["c1"]}]}]), p)
    assert "There are no risks" in out


def test_the_text_of_a_place_the_author_has_changed_afterwards_is_not_overwritten_by_the_old_fills():
    p = _plan()
    rid = p["frames"][3]["regions"][0]["id"]
    spec = normalise(_risk_spec(fills=[{"place": rid, "items": [{"text": "Old fill text", "claim_ids": ["c1"]}]}]), "en")[0]
    assert spec["fills"][rid][0]["text"] == "Old fill text" and spec["fills_sig"]
    spec["blocks"][0]["items"][0]["text"] = "Edited by the author"  # an edit of the slide changes its blocks, not the fills
    data = build_frames_pptx(CTO, {4: [normalise(spec, "en")[0]]}, lang="en", plan=p)
    txt = "\n".join(sh.text_frame.text for sh in Presentation(io.BytesIO(data)).slides[3].shapes if sh.has_text_frame)
    assert "Edited by the author" in txt and "Old fill text" not in txt


def test_a_figure_in_a_fill_that_the_ledger_does_not_contain_is_removed_like_one_in_a_bullet():
    from app.core.slides import scrub

    spec = normalise(_risk_spec(fills=[{"place": "r1", "items": [{"text": "Costs of 99,5 Mio. € are expected", "claim_ids": []}, {"text": "No risk found", "claim_ids": []}]}]), "en")[0]
    out, removed = scrub(spec, [12.0], "en")
    assert [i["text"] for i in out["fills"]["r1"]] == ["No risk found"] and removed


def test_a_box_the_author_marks_as_not_a_place_stays_out_in_the_next_proposal(make_client, tmp_path):
    from .test_template_frames import _report

    c, rid, base = _report(make_client, tmp_path, [("Vorlage.pptx", CTO, "template")])
    first = c.post(f"{base}/outline/propose").json()
    shape = frames.analyse(CTO)["frames"][3]["regions"][0]["shape"]
    assert c.post(f"{base}/outline/not-a-place", json={"slide": 4, "shape": shape}).json()["ok"] is True
    again = c.post(f"{base}/outline/propose").json()
    assert len(first["sections"]) == len(again["sections"])
    desc = lambda out: next(s for s in out["sections"] if s["frame"]["n"] == 4)["frame"]["describe"]  # noqa: E731
    assert desc(first).count("[r") == desc(again).count("[r") + 1


def test_the_finished_reading_is_checked_by_a_second_look_that_can_correct_it_and_names_its_gaps():
    """First look = the reader; second look = the same reader as reviewer of the finished reading (frames drawn on the picture). Its corrections are applied and recorded."""
    from types import SimpleNamespace

    n, missed = 4, 3  # a box of the risk slide that the program did not take as a place
    base = frames.analyse(CTO)
    assert missed not in [r["shape"] for r in base["frames"][n - 1]["regions"]]
    calls = []

    class Runner:
        def run_env(self, agent, payload, report_id=None):
            calls.append(payload.get("stage", "read"))
            slides = []
            for s in payload["slides"]:
                shapes = [{"id": p["shape"], "role": "place", "place_kind": p["kind"] if p["kind"] in ("text", "image", "table", "chart") else "text"} for p in s["code"]["places"]]
                if payload.get("stage") == "verify" and s["n"] == n:  # the reviewer sees a place without a frame
                    shapes = shapes + [{"id": missed, "role": "place", "place_kind": "text"}]
                    slides.append({"n": s["n"], "role": "content", "shapes": shapes, "gaps": ["a place with no frame"], "purpose": "risk overview", "keep": ["legend"]})
                else:
                    slides.append({"n": s["n"], "role": "content", "shapes": shapes})
            return {"mode": "llm", "output": {"slides": slides}}

    plan = frameplan.build_blueprint(SimpleNamespace(runner=Runner()), "r1", CTO, "template")
    assert calls.count("read") >= 1 and calls.count("verify") >= 1
    ver = plan["reading"]["verification"]
    assert ver["by"] == "vision" and {"n": n, "gap": "a place with no frame"} in ver["gaps"]
    assert any(c["what"] == "place_added" and c["n"] == n and c["shape"] == missed for c in ver["changes"])
    f = next(x for x in plan["frames"] if x["n"] == n)
    assert missed in [r["shape"] for r in f["regions"]] and f.get("purpose") == "risk overview" and f.get("keep") == ["legend"]
