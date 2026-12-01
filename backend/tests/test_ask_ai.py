"""Ask AI: the planner's operations are carried out in place, within the scope, and the whole request can be undone with one click.
The language model is replaced by a script here (the planner and the slide editor answer what the test says); everything else is real."""
import io

import pytest
from pptx import Presentation

from .test_pipeline import case, research  # noqa: F401


class Script:
    """Stands in for ctx.runner.run_env: the planner returns `plan`; the slide editor applies `edit(payload) -> slide` (default: leave the slide as it is)."""

    def __init__(self, ctx, plan, edit=None, fail_planner=False):
        self.real, self.plan, self.edit, self.fail_planner = ctx.runner.run_env, plan, edit, fail_planner
        self.editor_calls: list[dict] = []
        ctx.runner.run_env = self

    def __call__(self, agent_id, payload, **kw):
        if agent_id == "edit-planner":
            if self.fail_planner:
                raise RuntimeError("model down")
            return {"mode": "llm", "output": self.plan(payload) if callable(self.plan) else self.plan}
        if agent_id == "slide-editor" and self.edit:
            self.editor_calls.append(payload)
            slide = self.edit(payload)
            return {"mode": "llm", "output": {"slide": slide, "summary": "Done.", "needs": [], "extra_slides": []}}
        return self.real(agent_id, payload, **kw)


def deck(c, base):
    return c.get(f"{base}/deck").json()


def content_slides(d):
    return [s for s in d["slides"] if s["kind"] == "content"]


def test_a_look_for_the_whole_deck_is_kept_in_the_deck_style_and_shows_in_the_file_and_can_be_undone(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    before = deck(c, base)
    assert before["style"] == {}
    Script(ctx, {"ops": [{"op": "set_style", "style": {"colors": {"title": "green"}, "footer": {"show": False}}}], "notes": []})
    r = c.post(f"{base}/deck/ask", json={"text": "Headline green, no footer anywhere", "scope": "deck"}).json()
    assert r["mode"] == "done" and r["changed"] and r["undo"]
    d = deck(c, base)
    assert d["style"]["colors"]["title"].startswith("#") and d["style"]["footer"]["show"] is False
    assert d["theme"]["colors"]["title"] == d["style"]["colors"]["title"] and d["theme"]["footer"]["show"] is False
    assert d["ai_undo"]
    prs = Presentation(io.BytesIO(c.get(f"{base}/deck/download").content))
    assert len(prs.slides) >= 3
    assert c.post(f"{base}/deck/ask/undo").status_code == 200
    assert deck(c, base)["style"] == {} and deck(c, base)["ai_undo"] is None


def test_a_look_on_a_slide_stays_on_that_slide_and_deck_only_looks_are_reported(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    s1, s2 = content_slides(deck(c, base))[:2]
    Script(ctx, {"ops": [{"op": "set_style", "style": {"colors": {"title": "#1E8E5A"}, "footer": {"page_number": False}, "fonts": {"heading": "Georgia"}}}], "notes": []})
    r = c.post(f"{base}/deck/ask", json={"text": "green headline, no page number, Georgia", "scope": "slide", "slide_id": s1["id"]}).json()
    assert r["mode"] == "done" and r["changed"] and r["needs"]  # the font is for the whole deck
    d = deck(c, base)
    a, b = (next(s for s in d["slides"] if s["id"] == i) for i in (s1["id"], s2["id"]))
    assert a["spec"]["style"] == {"title_color": "#1E8E5A", "hide_page_number": True}
    assert "style" not in b["spec"] and d["style"] == {}


def test_a_request_for_the_deck_edits_every_slide_in_a_job_and_the_summary_is_kept_with_the_job(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    d = deck(c, base)
    assert len(content_slides(d)) >= 2

    def edit(payload):
        slide = dict(payload["slide"])
        slide["title"] = "Neu: " + " ".join(slide["title"].split()[:2])
        return slide

    sc = Script(ctx, lambda p: {"ops": [{"op": "edit_slides", "slide_ids": [i for i in p["allowed_slide_ids"]], "instruction": "shorter titles"}], "notes": []}, edit)
    r = c.post(f"{base}/deck/ask", json={"text": "Titel überall kürzen", "scope": "deck"}).json()
    assert r["mode"] == "job"
    job = c.get(f"{base}/jobs/{r['job_id']}").json()
    assert job["status"] == "done" and job["progress"]["result"]["changed"]
    after = deck(c, base)
    assert all(s["title"].startswith("Neu: ") for s in content_slides(after))
    assert len(sc.editor_calls) >= len(d["slides"]) - len([x for x in d["slides"] if x["locked"]])  # one call per slide the scope allows
    assert c.post(f"{base}/deck/ask/undo").status_code == 200
    assert [s["title"] for s in deck(c, base)["slides"]] == [s["title"] for s in d["slides"]]  # all of it comes back with one click


def test_the_scope_is_kept_a_slide_request_can_not_touch_other_slides(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    d = deck(c, base)
    first, other = content_slides(d)[:2]
    Script(ctx, {"ops": [{"op": "delete_slides", "slide_ids": [other["id"]]}, {"op": "edit_slides", "slide_ids": [other["id"]], "instruction": "x"}], "notes": []},
           lambda p: {**p["slide"], "title": "Changed"})
    r = c.post(f"{base}/deck/ask", json={"text": "delete the other slide", "scope": "slide", "slide_id": first["id"]}).json()
    assert r["mode"] == "done" and not r["changed"]
    after = deck(c, base)
    assert [s["id"] for s in after["slides"]] == [s["id"] for s in d["slides"]] and after["ai_undo"] is None  # nothing changed, nothing to undo


def test_delete_and_move_work_within_the_scope_and_undo_brings_them_back(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    d = deck(c, base)
    ids = [s["id"] for s in d["slides"]]
    cs = content_slides(d)
    Script(ctx, {"ops": [{"op": "delete_slides", "slide_ids": [cs[0]["id"]]}], "notes": []})
    r = c.post(f"{base}/deck/ask", json={"text": "remove this slide", "scope": "slide", "slide_id": cs[0]["id"]}).json()
    assert r["mode"] == "done" and r["changed"]
    assert cs[0]["id"] not in [s["id"] for s in deck(c, base)["slides"]]
    c.post(f"{base}/deck/ask/undo")
    assert [s["id"] for s in deck(c, base)["slides"]] == ids


def test_an_unusable_planner_answer_is_a_sentence_not_an_error(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    Script(ctx, {}, fail_planner=True)
    r = c.post(f"{base}/deck/ask", json={"text": "make it better please", "scope": "deck"})
    assert r.status_code == 200 and r.json()["mode"] == "none" and r.json()["error"]
    Script(ctx, {"ops": [], "clarification": "Which slide?", "notes": []})
    r = c.post(f"{base}/deck/ask", json={"text": "make it better please", "scope": "deck"}).json()
    assert r["mode"] == "none" and r["clarification"] == "Which slide?"


def test_numbers_that_are_in_no_evidence_are_not_written_onto_a_slide(case):
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    s1 = content_slides(deck(c, base))[0]

    def edit(p):
        slide = dict(p["slide"])
        slide["blocks"] = [*slide["blocks"], {"slot": "callout", "type": "callout", "title": "Fazit", "text": "Spart 987654321 € pro Jahr."}] if False else slide["blocks"]
        slide["title"] = "Spart 987654321 € pro Jahr"
        return slide

    Script(ctx, {"ops": [{"op": "edit_slides", "slide_ids": [s1["id"]], "instruction": "put a saving in the title"}], "notes": []}, edit)
    r = c.post(f"{base}/deck/ask", json={"text": "put a saving in the title", "scope": "slide", "slide_id": s1["id"]}).json()
    after = next(s for s in deck(c, base)["slides"] if s["id"] == s1["id"])
    assert "987654321" not in after["title"] and "987654321" not in str(after["spec"]["blocks"])


def test_table_look_and_a_slides_main_colour_are_carried_out_on_that_slide_and_show_in_the_file(case):
    """"A different style of table" and "a different colour" on one slide: the table header, the key figures and the headline of THAT slide change (nothing else), also in the PowerPoint file."""
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    d0 = deck(c, base)
    s1, s2 = content_slides(d0)[:2]
    Script(ctx, {"ops": [{"op": "set_style", "style": {"table": {"look": "grid", "header_color": "teal"}, "colors": {"primary": "#1E8E5A"}}}], "notes": []})
    r = c.post(f"{base}/deck/ask", json={"text": "give this table another style and colour", "scope": "slide", "slide_id": s1["id"]}).json()
    assert r["mode"] == "done" and r["changed"] and not r["needs"]
    d = deck(c, base)
    a, b = (next(s for s in d["slides"] if s["id"] == i) for i in (s1["id"], s2["id"]))
    assert a["spec"]["style"] == {"title_color": "#1E8E5A", "primary_color": "#1E8E5A", "table": {"look": "grid", "header_color": "#0F8B8D"}}
    assert "style" not in b["spec"] and d["style"] == {}
    # a second request keeps what was chosen before: the look changes, the header colour stays
    Script(ctx, {"ops": [{"op": "set_style", "style": {"table": {"look": "minimal"}}}], "notes": []})
    c.post(f"{base}/deck/ask", json={"text": "minimal table", "scope": "slide", "slide_id": s1["id"]})
    a = next(s for s in deck(c, base)["slides"] if s["id"] == s1["id"])
    assert a["spec"]["style"]["table"] == {"look": "minimal", "header_color": "#0F8B8D"}
    assert c.get(f"{base}/deck/download").status_code == 200
    # for the whole deck: the deck style holds it and replaces what single slides chose
    Script(ctx, {"ops": [{"op": "set_style", "style": {"table": {"look": "plain"}}}], "notes": []})
    c.post(f"{base}/deck/ask", json={"text": "all tables plain", "scope": "deck"})
    d = deck(c, base)
    assert d["style"]["table"] == {"look": "plain"} and d["theme"]["table"] == {"look": "plain"}
    assert "table" not in (next(s for s in d["slides"] if s["id"] == s1["id"])["spec"].get("style") or {})


def test_a_follow_up_request_sees_what_was_asked_and_done_before(case):
    """"Make the headline red", then "make it a little shorter": the planner of the second request is told what the first was about (and what was taken back), so it can say "the headline"."""
    c, rid, base = case
    research(c, base)
    ctx = c.app.state.ctx
    s1 = content_slides(deck(c, base))[0]
    seen: list[list[dict]] = []

    def plan(payload):
        seen.append(payload["recent"])
        if len(seen) == 1:
            return {"ops": [{"op": "set_style", "style": {"colors": {"title": "red"}}}], "notes": []}
        if len(seen) == 2:
            return {"ops": [], "clarification": "Which part should be shorter?", "notes": []}
        return {"ops": [{"op": "set_style", "style": {"colors": {"title": "blue"}}}], "notes": []}

    Script(ctx, plan)
    ask = lambda text: c.post(f"{base}/deck/ask", json={"text": text, "scope": "slide", "slide_id": s1["id"]}).json()  # noqa: E731
    assert ask("make the headline red")["mode"] == "done"
    assert seen[0] == []  # nothing before
    assert ask("make it a little shorter")["mode"] == "none"
    first = seen[1][0]  # the second request is told about the first
    assert first["request"] == "make the headline red" and first["scope"] == "slide" and not first["undone"]
    assert first["target"].startswith("slide ") and s1["title"][:20] in first["target"]
    assert first["did"][0]["op"] == "set_style" and first["did"][0]["style"]["colors"]["title"].startswith("#") and first["result"]
    assert c.post(f"{base}/deck/ask/undo").status_code == 200
    assert ask("blue instead")["mode"] == "done"
    third = seen[2]  # the third sees all of it: the change, the question that was asked, and that the change was taken back
    assert [r["request"] for r in third] == ["make the headline red", "make it a little shorter"]
    assert third[0]["undone"] is True and "Which part" in third[1]["result"]


def test_a_new_version_keeps_the_closed_deck_as_a_file_and_work_goes_on_in_the_next(case):
    c, rid, base = case
    assert c.post(f"{base}/versions").status_code == 409  # no draft yet
    research(c, base)
    v = c.get(f"{base}/versions").json()
    assert v["current"] == 1 and [x["label"] for x in v["versions"]] == ["v1"] and v["can_start"] and v["versions"][0]["current"]
    slides_v1 = len(deck(c, base)["slides"])
    started = c.post(f"{base}/versions")
    assert started.status_code == 201
    v = started.json()
    assert v["current"] == 2 and [(x["label"], x["current"]) for x in v["versions"]] == [("v2", True), ("v1", False)] and v["versions"][1]["file"] and v["versions"][1]["slides"] > 0
    assert c.get(f"{base}/case").json()["version"] == "v2"
    assert len(deck(c, base)["slides"]) == slides_v1  # the same draft, carried on
    old_file = c.get(f"{base}/versions/1/download")
    assert old_file.status_code == 200 and "_v1.pptx" in old_file.headers["content-disposition"]
    n_v1 = len(Presentation(io.BytesIO(old_file.content)).slides)
    # work on v2 does not touch the file of v1
    s1 = content_slides(deck(c, base))[0]
    assert c.delete(f"{base}/deck/slides/{s1['id']}").status_code == 204
    assert len(Presentation(io.BytesIO(c.get(f"{base}/versions/1/download").content)).slides) == n_v1
    assert c.get(f"{base}/deck/download").content != old_file.content  # the file of v2 follows the work; the template's slide of the deleted section stays in it (marked open)
    assert len(Presentation(io.BytesIO(c.get(f"{base}/deck/download").content)).slides) <= n_v1
    assert c.post(f"{base}/deck/ask/undo").status_code == 409  # an undo does not reach back into the closed version
    assert c.get(f"{base}/versions/9/download").status_code == 404
    third = c.post(f"{base}/versions").json()
    assert third["current"] == 3 and [x["label"] for x in third["versions"]] == ["v3", "v2", "v1"]
    assert [e["kind"] for e in c.get(f"{base}/events").json() if e["kind"] == "version_started"] == ["version_started", "version_started"]
