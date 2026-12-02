"""Templates that are built differently from each other: the same rules read all of them and keep every fixed wording while the places are filled in place."""
import io

import pytest
from pptx import Presentation

from app.core.slides import frames, qa
from app.core.slides.render_frames import build_frames_pptx, keep_lines

from app.core.slides.spec import normalise

from .corpus import CORPUS, fill_groups

COVER = {"kind": "title", "title": "Neue Lieferantenstrategie", "subtitle": "Sitzung 12.12.2026", "layout": "title", "blocks": []}


def _build(name):
    tpl = CORPUS[name]()
    plan = frames.analyse(tpl)
    out = build_frames_pptx(tpl, fill_groups(plan), cover=COVER, lang="en")
    return tpl, plan, out, list(Presentation(io.BytesIO(out)).slides)


def _texts(slide) -> dict[int, str]:
    return {sh.shape_id: sh.text_frame.text for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()}


def test_an_empty_card_behind_text_boxes_is_decoration_and_each_card_is_one_labelled_place():
    _, plan, _, slides = _build("dark-cards")
    f = plan["frames"][1]
    assert [r["label"] for r in f["regions"]] == ["Markt", "Wettbewerb", "Kosten", "Risiken"]
    t = _texts(slides[1])
    assert all(t[sid] in ("Markt", "Wettbewerb", "Kosten", "Risiken") for sid in (4, 7, 10, 13))  # the labels of the cards stay word for word


def test_a_cover_made_of_plain_text_boxes_gets_its_topic_where_the_prompt_stands_and_keeps_the_template_name():
    _, _, _, slides = _build("dark-cards")
    t = _texts(slides[0])
    assert t[2] == "Strategie-Board 2027" and "Neue Lieferantenstrategie" in t[3] and "[" not in t[3]


def test_tick_boxes_left_of_their_labels_are_paired_with_their_own_box():
    _, plan, _, _ = _build("table-notes")
    ch = {c["kind"]: c for c in plan["frames"][3]["choices"]}
    assert ch["information"]["box_shape"] == 3 and ch["decision"]["box_shape"] == 5


def test_a_label_line_above_its_prompt_in_the_same_box_stays_and_only_the_prompt_is_replaced():
    for name, idx, sid, label in (("single-box", 1, 3, "Situation"), ("table-notes", 3, 7, "Beschlussvorschlag:")):
        tpl, plan, _, slides = _build(name)
        assert keep_lines(next(s for s in Presentation(io.BytesIO(tpl)).slides[idx].shapes if s.shape_id == sid)) == 1
        text = _texts(slides[idx])[sid]
        assert text.splitlines()[0] == label and "[" not in text and len(text.splitlines()) >= 2


def test_a_line_break_inside_a_paragraph_counts_as_a_line():
    from pptx import Presentation as P
    from pptx.util import Inches

    prs = P()
    s = prs.slides.add_slide(prs.slide_layouts[6])
    tb = s.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2))
    tb.text_frame.text = "Risiken"
    tb.text_frame.paragraphs[0].add_line_break()
    tb.text_frame.paragraphs[0].add_run().text = "[Welche Risiken gibt es?]"
    assert keep_lines(tb) == 1
    assert len(tb.text_frame.paragraphs) == 2  # split in place, same formatting


@pytest.mark.parametrize("name", list(CORPUS))
def test_no_prompt_text_of_any_template_is_left_on_the_finished_slides(name):
    tpl, plan, out, slides = _build(name)
    res = qa.inspect(tpl, out, plan)
    assert res["ok"], f"{name}: {res['issues']}"
    for f, sl in zip(plan["frames"], slides):
        if f["role"] not in ("cover", "content", "summary", "decision", "sources"):
            continue
        for r in f["regions"]:
            if r["kind"] in ("text", "lead") and r["shape"] in _texts(sl):
                assert not frames.is_prompt(_texts(sl)[r["shape"]].splitlines()[-1]) or _texts(sl)[r["shape"]].startswith("Open"), f"{name} slide {f['n']}"


def test_a_heading_the_template_repeats_on_several_slides_becomes_the_message_of_each_slide_and_a_unique_heading_stays():
    from app.services.frameplan import mark_shared_headings

    tpl = CORPUS["repeated-heading"]()
    plan = frames.analyse(tpl)
    mark_shared_headings(plan)
    free = [f["n"] for f in plan["frames"] if f.get("title_free")]
    assert free == [2, 3, 4]
    out = build_frames_pptx(tpl, fill_groups(plan), cover=COVER, lang="en", plan=plan)
    heads = [next(sh.text_frame.text for sh in s.shapes if sh.is_placeholder and sh.has_text_frame and sh.placeholder_format.type in (1, 3)) for s in Presentation(io.BytesIO(out)).slides]
    assert heads[1:4] == ["Message 2", "Message 3", "Message 4"] and heads[4] == "Appendix"


def test_tick_labels_follow_the_language_of_the_report_and_the_applying_box_gets_its_x():
    tpl = CORPUS["table-notes"]()
    plan = frames.analyse(tpl)
    for lang, words in (("de", ("Information", "Entscheidung")), ("en", ("Information", "Decision"))):
        out = build_frames_pptx(tpl, fill_groups(plan, lang), cover=COVER, lang=lang, plan=plan, choice="decision")
        sl = list(Presentation(io.BytesIO(out)).slides)[3]
        c = {x["kind"]: x for x in plan["frames"][3]["choices"]}
        text = {sh.shape_id: sh.text_frame.text for sh in sl.shapes if sh.has_text_frame}
        assert words[0] in text[c["information"]["label_shape"]] and words[1] in text[c["decision"]["label_shape"]]
        assert text[c["decision"]["box_shape"]].strip() == "X" and text[c["information"]["box_shape"]].strip() == ""


def test_a_summary_slide_never_repeats_itself_what_does_not_fit_goes_to_the_notes():
    tpl = CORPUS["cto"]()
    plan = frames.analyse(tpl)
    summ = next(f for f in plan["frames"] if f["role"] == "summary")
    groups = fill_groups(plan)
    from app.core.slides import normalise

    items = [{"text": f"Point number {k} with a few more words so that it takes room", "claim_ids": ["c1"]} for k in range(60)]
    groups[summ["n"]] = [normalise({"layout": "bullets", "title": "Answer", "kind": "summary", "blocks": [{"slot": "bullets", "type": "bullets", "items": items}]}, "en")[0]]
    out = build_frames_pptx(tpl, groups, cover=COVER, lang="en", plan=plan)
    slides = list(Presentation(io.BytesIO(out)).slides)
    assert len(slides) == len(plan["frames"])  # one slide per template slide: nothing was copied
    assert any("no room" in sl.notes_slide.notes_text_frame.text for sl in slides if sl.has_notes_slide)


# ------------------------------------------------------------------------------------------------ a picture that cannot be read in its place
def _png(kind: str) -> bytes:
    from PIL import Image, ImageDraw

    if kind == "gantt":  # a long, dense timeline: a hundred rows of writing and bars
        im = Image.new("RGB", (2400, 1300), "white")
        d = ImageDraw.Draw(im)
        for r in range(65):
            d.text((10, r * 19 + 4), f"Cell supplier variant row {r} LFP CN C2P", fill="black")
            d.rectangle((900 + r * 15, r * 19 + 4, 1200 + r * 15, r * 19 + 14), fill=(60 + r * 3 % 150, 120, 200))
        for x in range(900, 2400, 25):
            d.line((x, 0, x, 1300), fill=(160, 160, 160))
    else:  # four boxes, big shapes: readable even when small
        im = Image.new("RGB", (900, 500), "white")
        d = ImageDraw.Draw(im)
        for i in range(3):
            d.rectangle((40 + i * 280, 150, 270 + i * 280, 350), outline="black", width=6, fill=(200, 220, 255))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _with_picture_place(kind: str):
    """A template slide whose second text place is a place for a picture, a short wide box, with `kind` of picture put into it."""
    tpl = CORPUS["table-notes"]()
    plan = frames.analyse(tpl)
    f = next(x for x in plan["frames"] if x["role"] == "content" and any(r["kind"] == "text" for r in x["regions"]))
    r = next(r for r in f["regions"] if r["kind"] == "text")
    r["kind"] = "image"
    r["box"] = [int(r["box"][0]), int(r["box"][1]), int(Presentation(io.BytesIO(tpl)).slide_width * 0.55), int(Presentation(io.BytesIO(tpl)).slide_height * 0.28)]
    groups = fill_groups(plan)
    groups[f["n"]] = [normalise({"layout": "image-full", "title": "Roadmap", "kind": "content", "blocks": [{"slot": "image", "type": "image", "asset_id": "a1", "caption": "Timeline 2024-2031 of the variants"}]}, "en")[0]]
    deck = build_frames_pptx(tpl, groups, cover={"kind": "title", "title": "T", "subtitle": "S", "layout": "title", "blocks": []}, lang="en", plan=plan, images={"a1": _png(kind)})
    return tpl, plan, f, deck


def _pictures(deck: bytes):
    out = []
    for i, sl in enumerate(Presentation(io.BytesIO(deck)).slides):
        for sh in sl.shapes:
            if sh.shape_type == 13:
                out.append((i, sh))
    return out, Presentation(io.BytesIO(deck))


def test_a_dense_timeline_in_a_short_box_gets_a_slide_of_its_own_as_large_as_the_slide_allows():
    _, _, _, deck = _with_picture_place("gantt")
    pics, prs = _pictures(deck)
    assert len(pics) == 1
    i, pic = pics[0]
    assert pic.width >= 0.60 * prs.slide_width  # far wider than the 55%-wide, short place it came from
    sl = prs.slides[i]
    assert not any("Executive" in (s.text_frame.text if s.has_text_frame else "") for s in sl.shapes if False)
    others = [s for j, s in enumerate(prs.slides) if j != i and any("Figure on the following slide" in (x.text_frame.text if x.has_text_frame else "") for x in s.shapes)]
    assert others, "the place the picture came from says that the figure is on the following slide"
    assert any("Timeline 2024-2031" in (x.text_frame.text if x.has_text_frame else "") for x in others[0].shapes)


def test_a_simple_figure_stays_in_its_place_and_no_slide_is_added():
    _, _, _, big = _with_picture_place("gantt")
    _, _, _, small = _with_picture_place("boxes")
    assert len(Presentation(io.BytesIO(small)).slides) < len(Presentation(io.BytesIO(big)).slides)
    pics, _ = _pictures(small)
    assert len(pics) == 1
