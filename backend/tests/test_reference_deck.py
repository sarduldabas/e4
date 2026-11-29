"""The deck is built inside the committee's template, or inside the previous report when there is no template; only without both it has its own design."""
import io
import sys
from pathlib import Path

from pptx import Presentation

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "e2e"))
from make_samples import make_branded_deck  # noqa: E402

from app.core.ingest.office import read_pptx  # noqa: E402
from app.core.slides import normalise  # noqa: E402
from app.core.slides.render_pptx import build_pptx  # noqa: E402
from app.core.slides.theme import theme_of  # noqa: E402


def _specs():
    title = normalise({"kind": "title", "title": "Neuer Bericht", "subtitle": "FAKOM · 2026"}, "de")[0]
    a = normalise({"layout": "bullets", "title": "Die Kosten steigen um 4 Prozent", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Erster Punkt", "claim_ids": []}]}]}, "de")[0]
    b = normalise({"layout": "bullets", "title": "Zweite Folie", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Zweiter Punkt", "claim_ids": []}]}]}, "de")[0]
    return [title, a, b]


def _pics(slide):
    return [sh for sh in slide.shapes if sh.shape_type == 13]


def _texts(slide):
    return [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame]


def test_cover_of_the_reference_stays_with_its_picture_and_texts():
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=make_branded_deck())))
    cover = out.slides[0]
    assert len(_pics(cover)) == 1  # the red car is still there
    texts = _texts(cover)
    assert "Neuer Bericht" in texts and "FAKOM · 2026" in texts and "Vertraulich" in texts
    assert "Alter Berichtstitel" not in texts and "Alter Untertitel" not in texts
    assert len(out.slides) == 3  # the other slides of the reference are gone, the cover is not duplicated


def test_content_slides_keep_logo_band_and_footer_of_the_reference():
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=make_branded_deck())))
    for sl in list(out.slides)[1:]:
        assert sl.slide_layout.name == "Title and Content"  # the layout the reference's own content slides use
        assert len(_pics(sl)) == 1  # the logo
        assert any(sh.shape_type == 1 and sh.height < 400000 for sh in sl.shapes)  # the coloured band
        assert "VW Group Digital Solutions" in _texts(sl)
        assert len({sh.shape_id for sh in sl.shapes}) == len(list(sl.shapes))  # no clashing shape ids


def test_the_reference_footer_is_not_overdrawn_by_our_own():
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=make_branded_deck())))
    assert not any(sh.shape_type == 9 for sh in list(out.slides)[1].shapes)  # no connector line of our footer


def test_title_of_a_template_slide_is_not_forced_to_our_size():
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=make_branded_deck())))
    sl = list(out.slides)[1]
    assert sl.shapes.title.top == sl.slide_layout.placeholders[0].top  # it stays where the template has it


def test_own_design_uses_the_vw_colours():
    th = theme_of(None)
    assert th["colors"]["accent"] == "#008075" and th["colors"]["primary"] == "#002733" and th["palette"][0] == "#008075"
    assert "#00B0F0" not in str(th)
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=None)))
    assert len(out.slides) == 3


def test_a_deck_is_built_from_a_previous_report_like_from_a_template():
    out = Presentation(io.BytesIO(build_pptx(_specs(), template=make_branded_deck(chart=True))))
    assert len(_pics(out.slides[0])) == 1 and len(out.slides) == 3
    assert not any(getattr(sh, "has_chart", False) and sh.has_chart for sl in out.slides for sh in sl.shapes)  # the old chart is not carried over as it is


def test_cover_picture_and_repeating_logos_are_not_material():
    p = read_pptx(make_branded_deck(chart=True))
    assert p.images == []  # the car on the cover and the logo on every slide are the look of the deck
    assert len(p.charts) == 1 and p.stats["template_art"] == 4


# ---------------------------------------------------------------------------------------------- the whole workflow
import pytest  # noqa: E402

from app.models import Asset  # noqa: E402
from make_samples import write_all  # noqa: E402


def _case(make_client, tmp_path, with_template: bool, with_previous: bool):
    c = make_client()
    files = write_all(tmp_path / "samples")
    rid = c.post("/api/v1/reports", json={"title": "Dual Sourcing", "committee": "FAKOM"}).json()["id"]
    c.put(f"/api/v1/reports/{rid}/case", json={"topic": "Dual Sourcing für Hochvolt-Batteriezellen", "decision_requested": "Freigabe von Option A"})
    sent = [(n, "source", files[n].read_bytes()) for n in ("Angebote_Batteriezellen.docx", "Kostenmodell_Dual_Sourcing.xlsx", "Risiken_Dual_Sourcing.md", "Projektplan_Dual_Sourcing.txt")]
    if with_template:
        sent.append(("template.pptx", "template", make_branded_deck()))
    if with_previous:
        sent.append(("Vorbericht.pptx", "prior_report", make_branded_deck(chart=True)))
    for name, role, data in sent:
        assert c.post(f"/api/v1/reports/{rid}/files", files={"file": (name, data)}, data={"role": role}).status_code == 201
    base = f"/api/v1/reports/{rid}"
    c.post(f"{base}/outline/propose")
    assert c.get(f"{base}/jobs/{c.post(f'{base}/outline/approve').json()['job_id']}").json()["status"] == "done"
    return c, rid, base


@pytest.mark.parametrize("with_template,with_previous,basis", [(False, True, "previous"), (True, True, "template"), (False, False, "own")])
def test_the_deck_follows_template_then_previous_report_then_own_design(make_client, tmp_path, with_template, with_previous, basis):
    c, rid, base = _case(make_client, tmp_path, with_template, with_previous)
    deck = c.get(f"{base}/deck").json()
    assert deck["design"]["basis"] == basis
    out = Presentation(io.BytesIO(c.get(f"{base}/deck/download").content))
    first = out.slides[0]
    if basis == "own":
        assert not _pics(first)
    else:
        assert len(_pics(first)) == 1 and "Vertraulich" in _texts(first)  # the cover of the reference, its picture and label kept
    if with_previous:
        with c.app.state.db.session() as s:
            imgs = s.query(Asset).filter_by(report_id=rid, kind="image").all()
            assert not [a for a in imgs if a.width == 800]  # the red picture of the cover never reached the library


def test_charts_of_the_previous_report_are_handed_to_the_section_they_belong_to(make_client, tmp_path):
    from app.services import assets as assets_svc
    from app.services.ctx import outline

    c, rid, base = _case(make_client, tmp_path, False, True)
    with c.app.state.db.session() as s:
        secs = [(o.key, o.title, o.purpose or "", o.basis or "") for o in outline(s, rid)]
        got = assets_svc.reference_charts(s, rid, secs)
        print({k: [x["title"] or x["labels"] for x in v] for k, v in got.items()}, [x[3] for x in secs])
        charts = [a for a in s.query(Asset).filter_by(report_id=rid, kind="chart").all()]
    assert len(charts) == 1
    assert sum(len(v) for v in got.values()) == 1, got  # the one chart of the previous report belongs to some section
    item = next(iter(got.values()))[0]
    assert item["labels"] == ["2023", "2024", "2025"] and item["series"][0]["values"] == [12.0, 14.5, 17.2]


def test_scrub_leaves_no_empty_hole_and_source_tables_are_allowed():
    from app.core.slides import normalise
    from app.core.slides.spec import scrub
    from app.services.generate import table_numbers

    class A:  # a table taken from an uploaded document
        kind, table = "table", [["Option", "Gesamt"], ["A", "14,2"], ["B", "9,8"]]

    spec, _ = normalise({"layout": "table-text", "kind": "content", "title": "t", "blocks": [
        {"slot": "table", "type": "table", "header": ["Option", "Gesamt"], "rows": [["A", "14,2"]], "claim_ids": ["c1"]},
        {"slot": "bullets", "type": "bullets", "items": [{"text": "Option A ist am teuersten", "claim_ids": ["c1"]}]}]})
    kept, removed = scrub(spec, [], "de")  # nothing allowed: the table goes, the layout must follow
    assert removed and kept["layout"] != "table-text" and [b["type"] for b in kept["blocks"]] == ["bullets"]
    kept, removed = scrub(spec, table_numbers([A()]), "de")  # the source table's own figures are allowed
    assert not removed and kept["layout"] == "table-text"


DEFAULT_HEXES = ("002733", "008075", "6FDBCF", "E5E9EB", "E3F4FD", "994F00", "F0F1F2", "DFE2E6", "4D6870", "CD7F0A", "255F82", "0A7A2D", "D01628")


def _every_slide_xml(data: bytes) -> str:
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(data))
    return "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith(("ppt/slides/slide", "ppt/charts/chart")) and n.endswith(".xml"))


def test_a_template_deck_has_only_the_colours_of_the_template():
    """The template of the test kit is magenta and yellow. Tables, key figures, callouts, highlighted rows and charts must be magenta, yellow or tints of them: not a single colour of the VW default design."""
    from make_test_kit import make_template  # noqa: E402
    tpl = make_template()
    th = theme_of(tpl)
    assert th["colors"]["primary"] == "#C81478" and th["colors"]["accent"] == "#FFC800"  # what the template's own shapes show, not the unedited theme list
    assert all(c.lstrip("#").upper() not in DEFAULT_HEXES for c in list(th["colors"].values()) + th["palette"])
    specs = _specs()[:1] + [normalise({"layout": "table-callout", "title": "Option B ist am günstigsten", "blocks": [
        {"slot": "table", "type": "table", "header": ["Option", "Kosten"], "rows": [["A", "14,2"], ["B", "9,8"], ["C", "11,5"]], "highlight_row": 1, "claim_ids": ["c1"]},
        {"slot": "callout", "type": "callout", "title": "Hinweis", "text": "Nur ein Hinweis", "tone": "warn", "claim_ids": ["c1"]}]}, "de")[0],
        normalise({"layout": "kpi-chart", "title": "Bedarf wächst", "blocks": [
            {"slot": "kpis", "type": "kpis", "items": [{"value": "15,9", "unit": "MWh", "label": "Bedarf 2030", "claim_ids": ["c1"]}]},
            {"slot": "chart", "type": "chart", "chart": {"type": "column", "title": "Kosten", "unit": "Mio. EUR", "labels": ["A", "B", "C"], "series": [{"name": "Kosten", "values": [14.2, 9.8, 11.5]}], "highlight": 1}, "claim_ids": ["c1"]},
            {"slot": "bullets", "type": "bullets", "items": [{"text": "Text", "claim_ids": ["c1"]}]}]}, "de")[0]]
    xml = _every_slide_xml(build_pptx(specs, template=tpl)).upper()
    assert not [h for h in DEFAULT_HEXES if f'VAL="{h}"' in xml]


def test_key_figures_stay_short_and_titles_share_one_size():
    from app.core.slides.spec import _kpi_value
    assert _kpi_value("at least 60", "150 kW charging points", "Target at Ladepark Nord") == ("≥ 60", "", "150 kW charging points: Target at Ladepark Nord")
    assert _kpi_value("15,9", "MWh pro Tag", "Bedarf 2030")[:2] == ("15,9", "MWh pro Tag")
    long = "Die Gesamtkosten der günstigsten Variante liegen bei 9,8 Mio. EUR und damit klar unter den beiden anderen Optionen im Vergleich"
    specs = _specs()[:1] + [normalise({"layout": "bullets", "title": long, "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "x", "claim_ids": []}]}]}, "de")[0],
                            normalise({"layout": "bullets", "title": "Beschluss", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "y", "claim_ids": []}]}]}, "de")[0]]
    out = Presentation(io.BytesIO(build_pptx(specs, template=make_branded_deck())))
    sizes = {r.font.size for s in list(out.slides)[1:] for r in s.shapes.title.text_frame.paragraphs[0].runs if r.font.size}
    assert len(sizes) <= 1


def test_text_goes_into_the_templates_own_placeholders_and_the_deck_is_still_the_template():
    """Bullets of a text slide are written into the template's body placeholder: no font, size or colour is set on them. Master, layouts and theme stay byte-for-byte the same
    (canonical XML), the cover keeps its picture, and no font appears that the template does not use."""
    from make_test_kit import make_template  # noqa: E402
    from app.core.slides import fidelity
    tpl = make_template()
    text = normalise({"layout": "bullets", "title": "Option C ist die Empfehlung", "blocks": [{"slot": "bullets", "type": "bullets", "items": [
        {"text": "Option C kostet 11,5 Mio. EUR", "claim_ids": []}, {"text": "Inbetriebnahme im dritten Quartal 2027", "claim_ids": [], "level": 1}]}]}, "de")[0]
    two = normalise({"layout": "two-column", "title": "Chancen und Risiken", "blocks": [
        {"slot": "bullets", "type": "bullets", "items": [{"text": "Chance", "claim_ids": []}]}, {"slot": "bullets2", "type": "bullets", "items": [{"text": "Risiko", "claim_ids": []}]}]}, "de")[0]
    data = build_pptx(_specs()[:1] + [text, two], template=tpl)
    out = Presentation(io.BytesIO(data))
    body = [sh for sh in out.slides[1].placeholders if sh.placeholder_format.idx == 1]
    assert body and "Option C kostet" in body[0].text_frame.text
    assert all(r.font.size is None and r.font.name is None and r.font.color.type is None for p in body[0].text_frame.paragraphs for r in p.runs)  # the template decides how it looks
    assert [p.level for p in body[0].text_frame.paragraphs] == [0, 1]
    assert fidelity.check(tpl, data) == []


def test_the_closing_slide_of_a_template_stays_last_and_slides_use_the_layout_that_fits():
    from app.core.slides import fidelity
    tpl = make_branded_deck()
    prs = Presentation(io.BytesIO(tpl))
    last = prs.slides.add_slide(prs.slide_layouts[0])
    last.shapes.title.text = "Vielen Dank"
    buf = io.BytesIO()
    prs.save(buf)
    tpl = buf.getvalue()
    data = build_pptx(_specs(), template=tpl)
    out = Presentation(io.BytesIO(data))
    assert [s.shapes.title.text_frame.text for s in out.slides][-1] == "Vielen Dank" and len(out.slides) == 4
    assert fidelity.check(tpl, data) == []


# ------------------------------------------------------------------------------------------------ the preview in the browser draws the template too
def test_the_preview_gets_the_cover_the_bands_and_the_title_style_of_the_template():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "e2e"))
    from make_test_kit import make_template
    from app.core.slides import view

    tv = view.of(make_template())
    st = tv.static()
    cover = st["cover"]
    assert any(sh["t"] == "pic" for sh in cover["shapes"]), "the cover picture"
    assert any("TESTKIT" in (p["text"]) for sh in cover["shapes"] for p in sh.get("paras", [])), "the template's own label on the cover"
    assert cover["title"]["align"] == "center" and cover["title"]["font"] == "Georgia"
    proto = st["protos"][st["default"]]
    fills = {sh.get("fill") for sh in proto["shapes"]}
    assert "#C81478" in fills and "#FFC800" in fills, "band and stripe of the content slides"
    assert proto["title"]["align"] == "center" and proto["region"] and proto["body"]["font"] == "Georgia"
    # a slide that is only text: its own frame and size, from the template; a slide with a table: the bullets follow the table
    text = {"kind": "content", "layout": "bullets", "title": "T", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Ein Satz.", "level": 0}]}]}
    assert tv.slide(text)["text_boxes"][0]["size"] >= 30
    tab = {"kind": "content", "layout": "table-text", "title": "T", "blocks": [
        {"slot": "table", "type": "table", "header": ["A", "B"], "rows": [["1", "2"]], "widths": [1, 1], "size": 16},
        {"slot": "bullets", "type": "bullets", "items": [{"text": "Ein Satz.", "level": 0}], "size": 18}]}
    box = tv.slide(tab)["blocks"]["bullets"]["box"]
    assert box["y"] < 300, "the text follows a short table instead of sitting at the bottom"
    assert tv.title_px(["Kurz"]) >= tv.title_px(["Ein sehr langer Titel " * 6])
    assert view.of(b"not a deck") is None


def test_a_long_deck_keeps_every_slide_part_unique_and_the_closing_slide_last():
    """More slides than the template has used to give two slide parts one name (a file PowerPoint offers to repair) and lost the closing slide."""
    import collections
    import zipfile

    import tempfile

    from make_samples import write_all

    tpl = write_all(Path(tempfile.mkdtemp()))["template.pptx"].read_bytes()  # a template with a closing slide ("Vielen Dank")
    for n in (3, 6, 7, 14, 30):
        specs = [_specs()[0]] + [normalise({"layout": "bullets", "title": f"Folie {i}", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "Punkt", "claim_ids": []}]}]}, "de")[0] for i in range(n)]
        out = build_pptx(specs, template=tpl, lang="de")
        names = collections.Counter(zipfile.ZipFile(io.BytesIO(out)).namelist())
        assert [k for k, v in names.items() if v > 1] == [], n
        prs = Presentation(io.BytesIO(out))
        assert len(prs.slides) == n + 2 and "Dank" in prs.slides[len(prs.slides) - 1].shapes.title.text_frame.text, n


def test_table_looks_in_the_file():
    """Each table look is drawn as asked: header fill, tinted rows only when striped, borders on all sides for a grid, a coloured header text for minimal; a slide's main colour recolours its header."""
    def table_of(style):
        spec = normalise({"layout": "table-text", "title": "Kriterien", "blocks": [{"slot": "table", "type": "table", "header": ["Kriterium", "Wert"], "rows": [["A", "1"], ["B", "2"], ["C", "3"]]}]}, "de")[0]
        if style:
            spec["style"] = style
        prs = Presentation(io.BytesIO(build_pptx([normalise({"kind": "title", "title": "T"}, "de")[0], spec], lang="de")))
        return next(sh.table for sh in prs.slides[1].shapes if sh.has_table)
    striped = table_of(None)
    assert str(striped.cell(2, 0).fill.fore_color.rgb) != str(striped.cell(1, 0).fill.fore_color.rgb)  # every second row tinted
    plain = table_of({"table": {"look": "plain"}})
    assert str(plain.cell(2, 0).fill.fore_color.rgb) == str(plain.cell(1, 0).fill.fore_color.rgb)
    grid = table_of({"table": {"look": "grid"}})
    assert grid.cell(1, 0)._tc.xml.count("<a:ln") == 4
    minimal = table_of({"table": {"look": "minimal", "header_color": "#C81478"}})
    assert str(minimal.cell(0, 0).fill.fore_color.rgb) == "FFFFFF" and "C81478" in minimal.cell(0, 0)._tc.xml
    green = table_of({"primary_color": "#1E8E5A"})
    assert str(green.cell(0, 0).fill.fore_color.rgb) == "1E8E5A"


def test_an_emphasised_point_is_bold_in_the_file():
    spec = normalise({"layout": "bullets", "title": "Risiken", "blocks": [{"slot": "bullets", "type": "bullets", "items": [
        {"text": "Erster Punkt", "claim_ids": []}, {"text": "Wichtiger Punkt", "claim_ids": [], "emphasis": True}, {"text": "Dritter Punkt", "claim_ids": [], "emphasis": "yes"}]}]}, "de")[0]
    assert [bool(i.get("emphasis")) for i in spec["blocks"][0]["items"]] == [False, True, False]  # only a real true counts
    prs = Presentation(io.BytesIO(build_pptx([normalise({"kind": "title", "title": "T"}, "de")[0], spec], lang="de")))
    bold = {r.text: bool(r.font.bold) for sh in prs.slides[1].shapes if sh.has_text_frame for p in sh.text_frame.paragraphs for r in p.runs if "Punkt" in r.text}
    assert bold == {"Erster Punkt": False, "Wichtiger Punkt": True, "Dritter Punkt": False}
