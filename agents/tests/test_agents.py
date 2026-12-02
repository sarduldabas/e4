"""The pipeline agents: rules versions, model path with guard rails, and the HTTP envelope."""
from fastapi.testclient import TestClient

from app.agents.core import AgentRunner
from app.agents.evidence_extractor import Chunk, EvidenceExtractor, EvidenceExtractorInput
from app.agents.interviewer import Interviewer, InterviewerInput, InterviewSection
from app.agents.red_team import DraftSection, RedTeam, RedTeamInput
from app.agents.registry import build_registry
from app.agents.section_analyst import AnalystSection, CalcResult, Claim, EvidenceRef, SectionAnalyst, SectionAnalystInput
from app.agents.slide_writer import SlideSection, SlideWriter, SlideWriterInput
from app.agents.source_planner import PlanSection
from app.agents.verifier import Verifier, VerifierInput
from app.config import Settings
from app.llm import LlmError
from app.main import create_app

SECS = [PlanSection(key="options", title="Optionen und Kosten", required_inputs=["Die Kosten je Option"]),
        PlanSection(key="risks", title="Risiken", required_inputs=["Die wichtigsten Risiken"])]
EV = [EvidenceRef(id="e1", statement="Option A kostet 12 Mio € über 24 Monate.", quote="Option A kostet 12 Mio € über 24 Monate.", value=12, unit="M€"),
      EvidenceRef(id="e2", statement="Option B kostet 15,5 Mio €.", quote="Option B kostet 15,5 Mio €.", value=15.5, unit="M€")]


class Scripted:
    """Model double: returns the queued answers (dict) or raises (Exception)."""
    model = "fake-deployment"

    def __init__(self, *answers):
        self.answers, self.calls, self.last_usage = list(answers), [], {"prompt_tokens": 5, "completion_tokens": 3}

    def complete_json(self, system, user, **kw):
        self.calls.append((system, user, kw))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def test_each_call_is_recorded_under_the_deployment_of_its_tier():
    """With a model per tier the audit trail must name the model that really answered, not the default deployment."""
    from app.config import LlmSettings

    class Tiered(Scripted):
        def __init__(self, *a):
            super().__init__(*a)
            self._s = LlmSettings(endpoint="x", deployment="base", tier_deployments={"strong": "big-model", "small": "small-model", "vision": "eye-model"})

        def model_for(self, tier, with_images=False):
            return self._s.deployment_for("vision" if with_images else tier)

    chunk = {"locator": "p1", "text": "Option A kostet 12 Mio €."}
    model = {"items": [{"section_key": "optionen", "kind": "fact", "statement": "Option A kostet 12 Mio €.", "quote": "Option A kostet 12 Mio €.", "locator": "p1", "confidence": 0.9}]}
    res = AgentRunner(Tiered(model)).run(EvidenceExtractor(), EvidenceExtractorInput(sections=SECS, document_id="d", chunks=[chunk]))
    assert res.mode == "llm" and res.model == "base"  # the extractor runs on the standard tier, which has no deployment of its own
    assert Tiered().model_for("strong") == "big-model" and Tiered().model_for("standard", True) == "eye-model" and Tiered().model_for("small") == "small-model"


def test_registry_has_the_pipeline_agents_with_unique_ids():
    reg = build_registry()
    assert len(reg) == 24 and set(reg) == {"analysis-planner",
        "brief", "template-analyst", "interviewer", "source-planner", "source-screener", "web-researcher", "evidence-extractor",
        "asset-curator", "section-analyst", "verifier", "red-team", "slide-writer", "feedback-interpreter", "document-reader", "web-search", "storyline-architect", "slide-editor", "asset-analyst", "edit-planner", "picture-placer", "template-reader", "deck-inspector", "deck-repairer"}
    for a in reg.values():
        assert "JSON Schema" in a.system_prompt() and a.id in a.info()["endpoint"]


def test_evidence_quote_must_occur_in_the_chunk():
    chunk = Chunk(locator="S. 3", text="Option A kostet 12 Mio € über 24 Monate. Option B kostet 15,5 Mio €.")
    model = {"items": [
        {"section_key": "options", "kind": "number", "statement": "A kostet 12 Mio €", "quote": "Option A kostet 12 Mio € über 24 Monate.", "locator": "S. 3", "value": 12, "unit": "M€"},
        {"section_key": "options", "kind": "number", "statement": "A kostet 9 Mio €", "quote": "Option A kostet 9 Mio €", "locator": "S. 3", "value": 9, "unit": "M€"},  # invented quote
        {"section_key": "nope", "kind": "fact", "statement": "x", "quote": "Option B kostet 15,5 Mio €.", "locator": "S. 3"},  # unknown section
        {"section_key": "options", "kind": "number", "statement": "B kostet 20 Mio €", "quote": "Option B kostet 15,5 Mio €.", "locator": "S. 9", "value": 20, "unit": "M€"},  # wrong locator, number not in quote
    ]}
    res = AgentRunner(Scripted(model)).run(EvidenceExtractor(), EvidenceExtractorInput(sections=SECS, document_id="d", chunks=[chunk]))
    assert res.mode == "llm"
    items = res.output.items
    assert [i.statement for i in items] == ["A kostet 12 Mio €", "B kostet 20 Mio €"]
    assert items[1].locator == "S. 3" and items[1].value is None  # locator repaired, unsupported figure removed
    assert res.output.dropped == 2 and res.usage["prompt_tokens"] == 5


def test_invalid_answer_is_repaired_once_then_rules_take_over():
    inp = InterviewerInput(sections=[InterviewSection(key="a", title="A", required_inputs=["Kosten"])], user_text="Die Kosten liegen bei 5 Mio €.")
    fake = Scripted({"statements": "not a list"}, {"statements": "still not"})
    res = AgentRunner(fake).run(Interviewer(), inp)
    assert res.mode == "rules" and "model not used" in (res.note or "") and len(fake.calls) == 2
    assert "Fehler" not in res.output.model_dump_json()
    ok = Scripted({"statements": "bad"}, {"statements": [], "coverage": [], "done": False})
    assert AgentRunner(ok).run(Interviewer(), inp).mode == "llm"


def test_model_failure_falls_back_and_cools_down():
    fake = Scripted(LlmError("boom"))
    runner = AgentRunner(fake)
    inp = InterviewerInput(sections=[InterviewSection(key="a", title="A", required_inputs=["Kosten"])])
    assert runner.run(Interviewer(), inp).mode == "rules"
    assert runner.run(Interviewer(), inp).mode == "rules" and len(fake.calls) == 1  # no second call during the cooldown


def test_interviewer_stops_when_covered_or_user_done_and_never_invents_keys():
    secs = [InterviewSection(key="options", title="Optionen", required_inputs=["Die Kosten je Option"])]
    r = AgentRunner(None)
    out = r.run(Interviewer(), InterviewerInput(sections=secs, user_text="Die Kosten je Option sind 12 Mio € für A und 15 Mio € für B.")).output
    assert out.done and out.done_reason == "all_covered" and out.next_question is None
    out = r.run(Interviewer(), InterviewerInput(sections=secs, user_done=True)).output
    assert out.done_reason == "user_done" and out.open_points
    model = {"statements": [], "coverage": [{"section_key": "ghost", "required_input": "x", "covered": True}], "next_question": {"text": "Was kostet es?", "section_key": "ghost"}}
    out = AgentRunner(Scripted(model)).run(Interviewer(), InterviewerInput(sections=secs)).output
    assert [(c.section_key, c.covered) for c in out.coverage] == [("options", False)] and out.next_question.section_key is None


def test_analyst_drops_claims_without_valid_evidence():
    sec = AnalystSection(key="options", title="Optionen")
    model = {"headline": "A ist günstiger", "claims": [
        {"id": "k1", "text": "Option A kostet 12 Mio €.", "evidence_ids": ["e1"]},
        {"id": "k2", "text": "Option C kostet 3 Mio €.", "evidence_ids": ["e99"]},
        {"id": "k3", "text": "Ohne Beleg."}], "charts": [{"id": "ch", "title": "t", "labels": ["A"], "values": [12], "evidence_ids": ["e1"]}, {"id": "bad", "title": "t", "labels": ["A", "B"], "values": [1], "evidence_ids": ["e1"]}]}
    out = AgentRunner(Scripted(model)).run(SectionAnalyst(), SectionAnalystInput(section=sec, evidence=EV)).output
    assert [c.id for c in out.claims] == ["k1"] and [c.id for c in out.charts] == ["ch"]


def test_analyst_plan_only_accepts_numeric_evidence():
    sec = AnalystSection(key="options", title="Optionen")
    ev = EV + [EvidenceRef(id="e3", statement="Es gibt zwei Lieferanten.")]
    model = {"calculations": [{"id": "c1", "label": "Summe", "formula": "a+b", "variables": {"a": "e1", "b": "e2"}},
                              {"id": "c2", "label": "Falsch", "formula": "a+b", "variables": {"a": "e1", "b": "e3"}}]}
    out = AgentRunner(Scripted(model)).run(SectionAnalyst(), SectionAnalystInput(mode="plan", section=sec, evidence=ev)).output
    assert [c.id for c in out.calculations] == ["c1"]


def test_verifier_rules_catch_a_wrong_number_and_override_a_lenient_model():
    calc = [CalcResult(id="c1", label="Summe", formula="a+b", value=27.5, unit="M€")]
    claims = [Claim(id="k1", text="Option A kostet 12 Mio € über 24 Monate.", evidence_ids=["e1"]),
              Claim(id="k2", text="Option A kostet 14 Mio €.", evidence_ids=["e1"]),
              Claim(id="k3", text="Die Summe beträgt 27,5 Mio €.", calc_ids=["c1"]),
              Claim(id="k4", text="Kein Beleg.")]
    inp = VerifierInput(section_key="options", claims=claims, evidence=EV, calculations=calc)
    checks = {c.claim_id: c for c in AgentRunner(None).run(Verifier(), inp).output.checks}
    assert checks["k1"].verdict == "supported" and checks["k3"].verdict == "supported"
    assert checks["k2"].severity == "blocker" and checks["k4"].severity == "blocker"
    lenient = {"checks": [{"claim_id": "k1", "verdict": "supported"}, {"claim_id": "k2", "verdict": "supported"}]}  # skips k3, k4
    got = {c.claim_id: c for c in AgentRunner(Scripted(lenient)).run(Verifier(), inp).output.checks}
    assert set(got) == {"k1", "k2", "k3", "k4"} and got["k2"].verdict == "unsupported" and got["k2"].severity == "blocker"


def test_red_team_flags_unverified_sections_and_cross_section_conflicts():
    a = DraftSection(key="options", title="Optionen", claims=[Claim(id="k1", text="Option A kostet 12 Mio €.", evidence_ids=["e1"])])
    b = DraftSection(key="summary", title="Zusammenfassung", claims=[Claim(id="k1", text="Option A kostet 14 Mio €.", evidence_ids=["e1"])], verified=False)
    out = AgentRunner(None).run(RedTeam(), RedTeamInput(sections=[a, b], decision_requested="Freigabe")).output
    kinds = {(c.kind, c.severity) for c in out.challenges}
    assert ("inconsistency", "warning") in kinds and ("gap", "blocker") in kinds
    # a model that forgets the unverified section does not get it past the red team
    clean = AgentRunner(Scripted({"challenges": [], "verdict": "ok"})).run(RedTeam(), RedTeamInput(sections=[b])).output
    assert any(c.severity == "blocker" for c in clean.challenges)


def _sec():
    return SlideSection(key="options", title="Optionen", headline="A ist günstiger", claims=[Claim(id="k1", text="Option A kostet 12 Mio €.", evidence_ids=["e1"], calc_ids=[])])


def test_slide_writer_never_keeps_a_bullet_or_key_figure_without_an_approved_claim():
    model = {"slides": [{"layout": "kpi-bullets", "title": "A ist günstiger", "blocks": [
        {"slot": "kpis", "type": "kpis", "items": [{"value": "12,0", "unit": "Mio. €", "label": "Option A", "claim_ids": ["k1"]}, {"value": "99", "label": "Erfunden", "claim_ids": ["k9"]}]},
        {"slot": "bullets", "type": "bullets", "items": [{"text": "Option A kostet 12 Mio €.", "claim_ids": ["k1"]}, {"text": "Erfundene Aussage", "claim_ids": ["k7"]}, {"text": "Ohne Quelle", "claim_ids": []}]},
        {"slot": "chart", "type": "chart", "chart": {"labels": ["A"], "series": [{"name": "x", "values": [1]}]}, "claim_ids": ["k1"]}]}]}
    out = AgentRunner(Scripted(model)).run(SlideWriter(), SlideWriterInput(section=_sec())).output
    blocks = {b.slot: b for b in out.slides[0].blocks}
    assert [i["label"] for i in blocks["kpis"].items] == ["Option A"]
    assert [i["text"] for i in blocks["bullets"].items] == ["Option A kostet 12 Mio €."]
    assert "chart" not in blocks  # the layout has no chart slot


def test_slide_writer_falls_back_to_a_complete_slide_when_the_model_returns_nothing_usable():
    out = AgentRunner(Scripted({"slides": [{"layout": "nope", "title": "x", "blocks": []}]})).run(SlideWriter(), SlideWriterInput(section=_sec())).output
    assert out.slides and out.slides[0].blocks and out.slides[0].blocks[0].items[0]["claim_ids"] == ["k1"]


def test_storyline_architect_cites_only_approved_claims_and_keeps_next_steps_without_claims():
    from app.agents.slides_common import Number
    from app.agents.storyline_architect import ArchClaim, ArchSection, StorylineArchitect, StorylineInput
    inp = StorylineInput(decision_requested="Option A beschließen", sections=[ArchSection(key="options", title="Optionen", headline="A ist günstiger", claims=[ArchClaim(id="k1", text="Option A kostet 12 Mio €.")])],
                         numbers=[Number(ref="n1", label="Option A", text="12,0", value=12, unit="Mio. €", claim_ids=["k1"])])
    model = {"deck_title": "Lieferantenentscheidung", "slides_per_section": {"options": 2, "ghost": 3},
             "summary": {"layout": "exec-summary", "title": "A ist günstiger", "blocks": [
                 {"slot": "kpis", "type": "kpis", "items": [{"value": "12,0", "unit": "Mio. €", "label": "Option A", "claim_ids": ["k1"]}]},
                 {"slot": "bullets", "type": "bullets", "items": [{"text": "A kostet 12 Mio €", "claim_ids": ["k1"]}, {"text": "Erfunden", "claim_ids": ["k5"]}]},
                 {"slot": "callout", "type": "callout", "title": "Beschluss", "text": "A beschließen", "tone": "decision"}]},
             "decision": {"layout": "decision", "title": "Beschluss", "blocks": [
                 {"slot": "callout", "type": "callout", "title": "Beschlussvorschlag", "text": "Option A wird beschlossen.", "tone": "decision"},
                 {"slot": "bullets", "type": "bullets", "items": [{"text": "Grund ohne Beleg", "claim_ids": []}]},
                 {"slot": "bullets2", "type": "bullets", "items": [{"text": "Vertrag vorbereiten", "claim_ids": []}]}]}}
    out = AgentRunner(Scripted(model)).run(StorylineArchitect(), inp).output
    s = {b.slot: b for b in out.summary.blocks}
    assert [i["text"] for i in s["bullets"].items] == ["A kostet 12 Mio €"]
    d = {b.slot: b for b in out.decision.blocks}
    assert "bullets" not in d and d["bullets2"].items[0]["text"] == "Vertrag vorbereiten"
    assert out.slides_per_section == {"options": 2}


def test_slide_editor_leaves_the_slide_alone_when_the_change_cannot_be_applied():
    from app.agents.slide_editor import SlideEditor, SlideEditorInput
    from app.agents.slides_common import Block, SlideSpecOut
    cur = SlideSpecOut(layout="bullets", title="A ist günstiger", blocks=[Block(slot="bullets", type="bullets", items=[{"text": "A kostet 12 Mio €", "claim_ids": ["k1"]}])])
    bad = {"slide": {"layout": "zzz", "title": "x", "blocks": []}, "summary": "", "needs": ["Zahl fehlt"]}
    fake = Scripted(bad, bad, bad)  # the editor asks again with the problems, and gives up after the third answer
    out = AgentRunner(fake).run(SlideEditor(), SlideEditorInput(slide=cur, instruction="Ergänze die Marge")).output
    assert out.slide == cur and out.needs and "Zahl fehlt" in out.needs[0] and len(fake.calls) == 3
    assert "Problems with the previous attempt" in fake.calls[1][1] and "does not exist" in fake.calls[1][1]


def test_http_envelope_and_validation():
    client = TestClient(create_app(Settings(agent_mode="rules")))
    agents = client.get("/v1/agents").json()
    assert {a["id"] for a in agents if a["status"] == "available"} >= {"brief", "verifier", "red-team", "feedback-interpreter"}
    assert len(agents) == 24 and sum(a["id"] == "brief" for a in agents) == 1
    r = client.post("/v1/agents/template-analyst/run", json={"lang": "en", "topic": "x"})
    body = r.json()
    assert r.status_code == 200 and body["mode"] == "rules" and len(body["output"]["sections"]) == 5
    assert client.post("/v1/agents/verifier/run", json={}).status_code == 422
    assert client.post("/v1/agents/ghost/run", json={}).status_code == 404
    assert "properties" in client.get("/v1/agents/verifier/schema").json()["output"]


def test_brief_agent_runs_through_the_common_envelope_and_the_old_route_still_works():
    client = TestClient(create_app(Settings(agent_mode="rules")))
    body = {"lang": "de", "text": "Beschaffung von Batteriezellen für den Lenkungskreis am 12.12.2026, Entscheidung über die Lieferantenstrategie."}
    env = client.post("/v1/agents/brief/run", json=body).json()
    old = client.post("/v1/brief/assess", json=body).json()
    assert env["agent"] == "brief" and env["mode"] == "rules"
    assert env["output"]["strength"]["score"] == old["strength"]["score"] and env["output"]["understood"] == old["understood"]


def test_endpoint_is_built_from_resource_and_project_names(monkeypatch):
    from app import config
    for k in ("AZURE_OPENAI_ENDPOINT", "AZURE_AI_PROJECT_ENDPOINT", "AZURE_AI_FOUNDRY_PROJECT_ENDPOINT", "FOUNDRY_PROJECT_ENDPOINT", "PROJECT_ENDPOINT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AZURE_AI_FOUNDRY_RESOURCE", "vw-res")
    monkeypatch.setenv("AZURE_AI_PROJECT_NAME", "coe4")
    assert config._endpoint_from_env() == "https://vw-res.services.ai.azure.com/api/projects/coe4"
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://x.openai.azure.com/openai/v1")
    assert config._endpoint_from_env() == "https://x.openai.azure.com"


# ----------------------------------------------------------------------------- research planner
from app.agents.source_planner import Coverage, PlanSection, SourcePlanner, SourcePlannerInput, SourcePlannerOutput, SourceQuery  # noqa: E402
from app.agents.asset_analyst import AssetAnalyst, AssetAnalystInput, AssetRead, AssetAnalystOutput, AnalystAsset, AnalystSection as AssetSection, ChartData, ChartSeries, CropBox  # noqa: E402


def _planner_input(**kw):
    secs = [PlanSection(key="kosten", title="Kosten", purpose="Was kostet es", required_inputs=["Gesamtkosten", "Kosten pro Fahrzeug"]),
            PlanSection(key="risiken", title="Risiken", purpose="Welche Risiken")]
    return SourcePlannerInput(topic="Datenaufbereitung Flotte", sections=secs, available_kinds=["files", "jira", "confluence"], **kw)


def test_planner_plans_web_and_every_connector_by_default_without_a_model():
    out = SourcePlanner().rules(_planner_input())
    kinds = {q.kind for q in out.queries}
    assert {"web", "jira", "confluence", "files"} <= kinds
    assert any(q.kind == "web" and len(q.section_keys) == 2 for q in out.queries)  # topic-wide external context
    assert out.strategy and len(out.needs) == 2


def test_planner_keeps_web_even_if_the_model_forgets_it():
    a = SourcePlanner()
    inp = _planner_input()
    model_answer = SourcePlannerOutput(queries=[SourceQuery(id="x", kind="jira", query="blocked tickets", section_keys=["kosten"])])
    out = a.clean(inp, model_answer)
    assert any(q.kind == "web" for q in out.queries)
    assert {k for q in out.queries for k in q.section_keys} >= {"kosten", "risiken"}  # every section is served


def test_planner_without_web_never_plans_web():
    a = SourcePlanner()
    inp = _planner_input(allow_web=False)
    assert all(q.kind != "web" for q in a.rules(inp).queries)
    out = a.clean(inp, SourcePlannerOutput(queries=[SourceQuery(id="1", kind="web", query="markt", section_keys=["kosten"])]))
    assert not any(q.kind == "web" for q in out.queries)


def test_gap_round_only_searches_thin_sections_and_never_repeats():
    a = SourcePlanner()
    cov = [Coverage(section_key="kosten", evidence=12, numbers=5, internal=8, external=4), Coverage(section_key="risiken", evidence=1, internal=1, missing=["Lieferantenrisiko"])]
    first = a.rules(_planner_input(mode="gaps", coverage=cov))
    assert first.queries and all(q.section_keys == ["risiken"] for q in first.queries)
    again = a.rules(_planner_input(mode="gaps", coverage=cov, previous_queries=[q.query for q in first.queries]))
    assert not again.queries and again.enough
    full = [Coverage(section_key=k, evidence=9, numbers=3, internal=5, external=4) for k in ("kosten", "risiken")]
    assert a.rules(_planner_input(mode="gaps", coverage=full)).enough


def test_planner_drops_unknown_kinds_and_repeated_queries():
    a = SourcePlanner()
    inp = _planner_input(previous_queries=["alt"])
    out = a.clean(inp, SourcePlannerOutput(queries=[SourceQuery(id="1", kind="sap", query="kosten", section_keys=["kosten"]), SourceQuery(id="2", kind="jira", query="alt", section_keys=["kosten"]),
                                                  SourceQuery(id="3", kind="jira", query="Epic Datenaufbereitung", section_keys=["zzz"])]))
    assert all(q.kind != "sap" and q.query != "alt" for q in out.queries)
    assert next(q for q in out.queries if q.kind == "jira").section_keys == ["kosten", "risiken"]  # unknown key -> whole report


# ----------------------------------------------------------------------------- asset analyst
def test_asset_analyst_cleans_crop_chart_and_treatment():
    a = AssetAnalyst()
    inp = AssetAnalystInput(sections=[AssetSection(key="kosten", title="Kosten")], assets=[AnalystAsset(id="a1"), AnalystAsset(id="a2"), AnalystAsset(id="a3"), AnalystAsset(id="a4")])
    out = a.clean(inp, AssetAnalystOutput(assets=[
        AssetRead(id="a1", role="chart", treatment="redraw", crop=CropBox(x0=0.1, y0=0.2, x1=0.9, y1=0.7), section_keys=["kosten", "unbekannt"],
                  chart=ChartData(labels=["2024", "2025", "2026"], series=[ChartSeries(name="Kosten", values=[1.0, 2.0])])),
        AssetRead(id="a2", role="chart", treatment="redraw", chart=ChartData(labels=["A"], series=[ChartSeries(values=[1.0])]), crop=CropBox(x0=0, y0=0, x1=1, y1=1)),
        AssetRead(id="a3", role="logo", treatment="use"),
        AssetRead(id="zzz", role="photo")]))
    by = {r.id: r for r in out.assets}
    assert set(by) == {"a1", "a2", "a3", "a4"}  # unknown id dropped, skipped picture kept
    assert by["a1"].treatment == "redraw" and by["a1"].crop and by["a1"].section_keys == ["kosten"]
    assert by["a1"].chart.series[0].values == [1.0, 2.0, None]  # padded to the number of labels
    assert by["a2"].chart is None and by["a2"].treatment == "use" and by["a2"].crop is None  # one label is no chart; full-size crop is no crop
    assert by["a3"].treatment == "discard"  # logos are never used


def test_asset_analyst_without_a_vision_model_discards_only_tiny_pictures():
    out = AssetAnalyst().rules(AssetAnalystInput(assets=[AnalystAsset(id="a1", width=200, height=100), AnalystAsset(id="a2", width=900, height=500, caption="Kostenentwicklung")]))
    assert out.assets[0].treatment == "discard" and out.assets[1].treatment == "use"


def test_curator_uses_the_analysts_judgement():
    from app.agents.asset_curator import AssetCandidate, AssetCurator, AssetCuratorInput

    inp = AssetCuratorInput(topic="Kosten", sections=[PlanSection(key="kosten", title="Kosten Entwicklung")], candidates=[
        AssetCandidate(id="ok", kind="image", caption="Kostenentwicklung", description="Säulendiagramm der Kostenentwicklung", role="chart", width=800, treatment="redraw", has_data=True, section_hints=["kosten"]),
        AssetCandidate(id="logo", kind="image", caption="Kosten Logo", role="logo", width=800),
        AssetCandidate(id="no", kind="image", caption="Kostenentwicklung", treatment="discard", width=800)])
    out = AssetCurator().rules(inp)
    assert [c.asset_id for c in out.chosen] == ["ok"] and set(out.rejected) == {"logo", "no"}


# ---------------------------------------------------------------------------------------------- Ask AI: slide editor and edit planner
def _table_slide():
    from app.agents.slides_common import Block, SlideSpecOut
    return SlideSpecOut(layout="table-text", title="Option A ist am günstigsten", notes="n", blocks=[
        Block(slot="table", type="table", header=["Option", "Kosten (Mio. €)"], rows=[["A", "12"], ["B", "15,5"]], claim_ids=["k1"]),
        Block(slot="bullets", type="bullets", items=[{"text": "A kostet 12 Mio €", "claim_ids": ["k1"]}])])


def test_slide_editor_turns_a_table_into_a_chart_without_claim_ids_and_picks_the_layout():
    from app.agents.slide_editor import SlideEditor, SlideEditorInput
    chart = {"slot": "chart", "type": "chart", "chart": {"type": "bar", "title": "Kosten", "unit": "Mio. €", "labels": ["A", "B"], "series": [{"name": "Kosten", "values": [12, 15.5]}]}}
    answer = {"slide": {"title": "Option A ist am günstigsten", "blocks": [chart, {"slot": "bullets", "type": "bullets", "items": [{"text": "A kostet 12 Mio €", "claim_ids": ["k1"]}]}]}, "summary": "Tabelle als Balkendiagramm"}
    fake = Scripted(answer)
    out = AgentRunner(fake).run(SlideEditor(), SlideEditorInput(slide=_table_slide(), instruction="Mach aus der Tabelle ein Balkendiagramm")).output
    assert len(fake.calls) == 1  # nothing to correct
    assert out.slide.layout == "chart-text" and [b.type for b in out.slide.blocks] == ["chart", "bullets"]
    assert out.slide.blocks[0].claim_ids == ["k1"]  # inherited from the table it was made from


def test_slide_editor_is_asked_again_when_blocks_do_not_fit_and_the_second_answer_is_used():
    from app.agents.slide_editor import SlideEditor, SlideEditorInput
    t = {"slot": "table", "type": "table", "header": ["Option", "Kosten"], "rows": [["A", "12"]], "claim_ids": ["k1"]}
    chart = {"slot": "chart", "type": "chart", "chart": {"type": "column", "labels": ["A"], "series": [{"name": "K", "values": [12]}]}}
    callout = {"slot": "callout", "type": "callout", "text": "A ist günstiger"}
    first = {"slide": {"title": "x", "blocks": [t, chart, callout]}, "summary": "alles"}  # three blocks that share no layout
    second = {"slide": {"title": "x", "layout": "chart-table", "blocks": [chart, t]}, "summary": "Diagramm und Tabelle"}
    fake = Scripted(first, second)
    out = AgentRunner(fake).run(SlideEditor(), SlideEditorInput(slide=_table_slide(), instruction="Füge ein Diagramm hinzu")).output
    assert len(fake.calls) == 2 and "could not share the slide" in fake.calls[1][1]
    assert out.slide.layout == "chart-table" and [b.type for b in out.slide.blocks] == ["chart", "table"]


def test_slide_editor_returns_extra_slides_for_a_split_and_checks_them_too():
    from app.agents.slide_editor import SlideEditor, SlideEditorInput
    answer = {"slide": {"title": "Kosten", "blocks": [{"slot": "bullets", "type": "bullets", "items": [{"text": "A kostet 12 Mio €", "claim_ids": ["k1"]}]}]},
              "extra_slides": [{"title": "Vergleich", "blocks": [{"slot": "table", "type": "table", "header": ["Option", "Kosten"], "rows": [["A", "12"]]}]},
                               {"title": "Leer", "blocks": []}], "summary": "geteilt"}
    out = AgentRunner(Scripted(answer)).run(SlideEditor(), SlideEditorInput(slide=_table_slide(), instruction="Teile die Folie in zwei")).output
    assert len(out.extra_slides) == 1 and out.extra_slides[0].layout == "table" and out.extra_slides[0].blocks[0].claim_ids == ["k1"]


def test_slide_editor_challenges_an_unchanged_slide_without_a_reason():
    from app.agents.slide_editor import SlideEditor, SlideEditorInput
    same = {"slide": _table_slide().model_dump(), "summary": ""}
    explained = {"slide": _table_slide().model_dump(), "summary": "", "needs": ["Es gibt keine weiteren Zahlen."]}
    fake = Scripted(same, explained)
    out = AgentRunner(fake).run(SlideEditor(), SlideEditorInput(slide=_table_slide(), instruction="Ergänze eine Marge")).output
    assert len(fake.calls) == 2 and "unchanged" in fake.calls[1][1] and out.needs == ["Es gibt keine weiteren Zahlen."]


def _plan_input(text, scope="deck", selected="s3"):
    from app.agents.edit_planner import EditPlanInput, PlanSlide
    sl = [PlanSlide(id=f"s{i}", index=i, section_key="a" if i < 4 else "b", section="A" if i < 4 else "B", title=f"T{i}", locked=(i == 6), kind="sources" if i == 6 else "content") for i in range(1, 7)]
    return EditPlanInput(instruction=text, scope=scope, selected_slide_id=selected, selected_section_key="a", slides=sl, sections=[("a", "A"), ("b", "B")],
                         allowed_slide_ids=[s.id for s in sl] if scope == "deck" else (["s3"] if scope == "slide" else ["s1", "s2", "s3"]))


def test_edit_planner_rules_handle_the_footer_headline_colour_and_font_without_a_model():
    from app.agents.edit_planner import EditPlanner
    r = AgentRunner(None).run(EditPlanner(), _plan_input("Entferne die Fußzeile von allen Folien")).output
    assert r.ops[0].op == "set_style" and r.ops[0].style.footer == {"show": False}
    r = AgentRunner(None).run(EditPlanner(), _plan_input("Make the headline color green and remove the page numbers")).output
    assert r.ops[0].style.colors == {"title": "green"} and r.ops[0].style.footer == {"page_number": False}
    r = AgentRunner(None).run(EditPlanner(), _plan_input("Switch the font to Calibri")).output
    assert r.ops[0].style.fonts == {"heading": "Calibri", "body": "Calibri"}
    r = AgentRunner(None).run(EditPlanner(), _plan_input("Erkläre jeden Schritt ausführlicher")).output
    assert not r.ops and "Sprachmodell" in r.clarification


def test_edit_planner_keeps_only_valid_ops_within_the_scope():
    from app.agents.edit_planner import EditPlanner
    answer = {"ops": [
        {"op": "edit_slides", "slide_ids": ["s1", "s2", "s3", "s9"], "instruction": "Ausführlicher"},       # s1, s2 are out of the slide scope below
        {"op": "edit_slides", "slide_ids": ["s6"], "instruction": "x"},                                       # locked
        {"op": "delete_slides", "slide_ids": ["s6", "s3"]},
        {"op": "move_slide", "slide_id": "s3", "to_index": 99},
        {"op": "set_style", "style": {"colors": {"title": "green"}}},
        {"op": "set_style", "style": {}},                                                                       # nothing to change
        {"op": "rerun", "section_key": "zzz", "instruction": "mehr", "rerun_from": "collection"},               # unknown section -> selected slide's section
    ], "notes": ["Animationen sind nicht möglich."]}
    out = AgentRunner(Scripted(answer)).run(EditPlanner(), _plan_input("alles mögliche", scope="slide")).output
    kinds = [(o.op, o.slide_ids or o.slide_id or o.section_key) for o in out.ops]
    assert kinds == [("edit_slides", ["s3"]), ("delete_slides", ["s3"]), ("move_slide", "s3"), ("set_style", None), ("rerun", "a")]
    assert next(o for o in out.ops if o.op == "move_slide").to_index == 6 and out.notes == ["Animationen sind nicht möglich."]
    empty = AgentRunner(Scripted({"ops": []})).run(EditPlanner(), _plan_input("mach es besser")).output
    assert not empty.ops and empty.clarification


# ---------------------------------------------------------------------------------------------- the structure of a new report (template-analyst)
def _unit(n, title, **kw):
    from app.agents.template_analyst import RefUnit
    return RefUnit(n=n, title=title, **kw)


def _template_ref():
    from app.agents.template_analyst import Reference
    units = [_unit(1, "FAKOM Standard Template", layout="Title Slide"), _unit(2, "Management Summary", instructions=["Platzhalter"]), _unit(3, "Ausgangslage", instructions=["[Beschreiben Sie Anlass und Situation]"]),
             _unit(4, "Optionsvergleich", table_headers=[["Option", "Kosten", "Laufzeit"]], charts=["column: Kosten je Option"]), _unit(5, "Risiken", instructions=["Bitte hier die Risiken eintragen"]),
             _unit(6, "Verdeckte Hinweise", hidden=True), _unit(7, "Empfehlung"), _unit(8, "Vielen Dank")]
    return Reference(role="template", name="vorlage.pptx", kind="pptx", fill="empty", unit_count=8, units=units, layouts=["Title Slide", "Content"])


def _prior_ref():
    from app.agents.template_analyst import Reference
    units = [_unit(1, "1 Ausgangslage", level=1, page=2, body=["Der Vertrag mit Altlieferant läuft aus."], words=200), _unit(2, "1.1 Marktumfeld", level=2, page=3, words=90),
             _unit(3, "2 Qualifizierung Lieferant X", level=1, page=5, body=["Audit in Ungarn."], words=150), _unit(4, "3 Kosten und Wirtschaftlichkeit", level=1, page=7, words=220, figures=14),
             _unit(5, "4 Risiken", level=1, page=9, words=180), _unit(6, "5 Empfehlung", level=1, page=11, words=120)]
    return Reference(role="prior_report", name="bericht_2025.docx", kind="docx", fill="filled", unit_count=6, units=units)


def test_an_empty_template_gives_its_sections_in_order_with_guidance_and_the_automatic_slides_left_out():
    from app.agents.template_analyst import TemplateAnalyst, TemplateAnalystInput
    out = TemplateAnalyst().rules(TemplateAnalystInput(lang="de", topic="Dual Sourcing", references=[_template_ref()]))
    assert [s.title for s in out.sections] == ["Ausgangslage", "Optionsvergleich", "Risiken", "Empfehlung"]  # no cover, no summary, no hidden slide, no thank-you
    opt = out.sections[1]
    assert opt.units == ["T1:4"] and opt.basis == "Vorlage, Folie 4" and any("Option · Kosten · Laufzeit" in x for x in opt.required_inputs) and any("Diagramm" in x for x in opt.required_inputs)
    assert "Anlass und Situation" in out.sections[0].purpose + " ".join(out.sections[0].required_inputs) + out.sections[0].guidance
    reasons = {d.title: d.reason for d in out.dropped}
    assert "Management Summary" in reasons and "automatisch" in reasons["Management Summary"] and "Vielen Dank" in reasons and "Verdeckte Hinweise" in reasons
    assert out.reading and any("ausgeblendet" in p for p in out.open_points)


def test_a_previous_report_gives_its_chapters_not_its_subheadings():
    from app.agents.template_analyst import TemplateAnalyst, TemplateAnalystInput
    out = TemplateAnalyst().rules(TemplateAnalystInput(lang="en", topic="x", references=[_prior_ref()]))
    titles = [s.title for s in out.sections]
    assert "1.1 Marktumfeld" not in " ".join(titles) and len(titles) == 5
    assert out.sections[0].basis == "Previous report, p. 2" and "In the previous report" in out.sections[0].guidance


def test_the_template_governs_and_the_previous_report_only_adds_hints():
    from app.agents.template_analyst import TemplateAnalyst, TemplateAnalystInput
    out = TemplateAnalyst().rules(TemplateAnalystInput(lang="de", topic="x", references=[_template_ref(), _prior_ref()]))
    assert [s.title for s in out.sections] == ["Ausgangslage", "Optionsvergleich", "Risiken", "Empfehlung"]
    assert any("Qualifizierung Lieferant X" in p for p in out.open_points)


def test_without_any_reference_the_standard_structure_has_no_summary_section():
    from app.agents.template_analyst import TemplateAnalyst, TemplateAnalystInput
    out = TemplateAnalyst().rules(TemplateAnalystInput(lang="de", topic="x"))
    assert len(out.sections) == 5 and all(s.basis and s.rationale for s in out.sections) and not any("summary" in s.key for s in out.sections)


def test_the_model_is_asked_again_when_a_part_of_the_template_is_neither_used_nor_dropped_and_the_order_is_broken():
    from app.agents.template_analyst import TemplateAnalyst, TemplateAnalystInput
    inp = TemplateAnalystInput(lang="de", topic="Dual Sourcing", references=[_template_ref()])

    def sec(key, title, units, inputs=("Kosten je Option", "Termine")):
        return {"key": key, "title": title, "purpose": f"Das Gremium über {title} informieren", "required_inputs": list(inputs), "basis": "Template", "units": units}
    bad = {"sections": [sec("a", "Optionsvergleich", ["T1:4"]), sec("b", "Ausgangslage", ["T1:3"]), sec("c", "Risiken", ["T1:5"])], "dropped": [], "reading": "x", "open_points": []}  # order wrong, 7 missing
    good = {"sections": [sec("a", "Ausgangslage", ["T1:3"]), sec("b", "Optionsvergleich", ["T1:4"]), sec("c", "Risiken", ["T1:5"]), sec("d", "Empfehlung", ["T1:7"])],
            "dropped": [{"title": "FAKOM", "units": ["T1:1"], "reason": "Deckblatt"}, {"title": "Management Summary", "units": ["T1:2"], "reason": "automatisch"},
                        {"title": "Verdeckte", "units": ["T1:6"], "reason": "hidden"}, {"title": "Dank", "units": ["T1:8"], "reason": "Abschluss"}], "reading": "Leeres Template.", "open_points": []}
    fake = Scripted(bad, good)
    out = AgentRunner(fake).run(TemplateAnalyst(), inp).output
    assert [s.title for s in out.sections] == ["Ausgangslage", "Optionsvergleich", "Risiken", "Empfehlung"] and len(fake.calls) == 2
    asked = fake.calls[1][1]
    assert "Problems with the previous attempt" in asked and "T1:7" in asked and "order of template" in asked


def test_sections_the_author_added_stay_even_if_the_model_forgets_them_and_automatic_sections_are_removed():
    from app.agents.template_analyst import CurrentSection, TemplateAnalyst, TemplateAnalystInput, TemplateAnalystOutput, OutlineSection
    inp = TemplateAnalystInput(lang="de", topic="x", current_outline=[CurrentSection(key="a", title="Ausgangslage"), CurrentSection(key="m", title="Marktanteile in China", pinned=True, purpose="Zeigt die Lage"),
                                                                    CurrentSection(key="r", title="Risiken")])
    out = TemplateAnalystOutput(sections=[OutlineSection(key="s", title="Management Summary"), OutlineSection(key="a", title="Ausgangslage"), OutlineSection(key="r", title="Risiken")])
    res = TemplateAnalyst().clean(inp, out)
    assert [s.title for s in res.sections] == ["Ausgangslage", "Marktanteile in China", "Risiken"] and any(d.title == "Management Summary" for d in res.dropped)


# ------------------------------------------------------------------------------------------------ analysis brief and depth
def _brief_input(**kw):
    from app.agents.analysis_planner import AnalysisPlannerInput
    base = dict(lang="de", topic="Dual Sourcing für Hochvolt-Batteriezellen", decision_requested="Freigabe von Option A für den zweiten Lieferanten",
                sections=[PlanSection(key="options", title="Optionen und Kosten", required_inputs=["Kosten je Option"]), PlanSection(key="risks", title="Risiken und Gegenmaßnahmen"),
                          PlanSection(key="timeline", title="Zeitplan und Meilensteine")])
    return AnalysisPlannerInput(**{**base, **kw})


def test_the_analysis_brief_without_a_model_still_frames_the_case_and_every_section():
    from app.agents.analysis_planner import AnalysisPlanner
    out = AgentRunner(None).run(AnalysisPlanner(), _brief_input()).output
    assert out.case_type and out.core_question.startswith("Freigabe") and len(out.narrative) >= 3
    by = {f.key: f for f in out.sections}
    assert set(by) == {"options", "risks", "timeline"} and by["options"].visual == "comparison" and by["timeline"].visual == "timeline" and by["risks"].visual == "table"
    assert by["options"].analyses and by["options"].questions and by["risks"].challenges


def test_the_analysis_brief_from_the_model_is_cleaned_and_never_loses_a_section():
    from app.agents.analysis_planner import AnalysisPlanner
    model = {"case_type": "nonsense", "core_question": "Soll Option A beauftragt werden?", "working_answer": "Option A ist über fünf Jahre am günstigsten.", "options": ["Option A", "Option B", " "],
             "criteria": ["Kosten", "Risiko"], "narrative": ["Antwort", "Warum jetzt"],
             "sections": [{"key": "options", "role": "Vergleich", "questions": ["Was kostet jede Option über fünf Jahre?", ""], "analyses": ["Differenz in %"], "visual": "comparison", "data": "rich", "gaps": []},
                          {"key": "ghost", "questions": ["Gibt es nicht"]}]}
    out = AgentRunner(Scripted(model)).run(AnalysisPlanner(), _brief_input()).output
    assert out.case_type in ("investment-approval", "supplier-award", "make-or-buy", "other") and out.core_question.startswith("Soll Option A")  # an unknown type is derived again
    assert [f.key for f in out.sections] == ["options", "risks", "timeline"] and out.options == ["Option A", "Option B"]
    assert out.sections[0].questions == ["Was kostet jede Option über fünf Jahre?"] and out.sections[0].data == "unknown"  # "data" is only judged in refine mode
    assert out.sections[1].questions  # a section the model forgot gets its default frame


def test_refining_the_brief_judges_how_well_the_material_answers_each_section():
    from app.agents.analysis_planner import AnalysisPlanner
    cov = [Coverage(section_key="options", evidence=12, numbers=6), Coverage(section_key="risks", evidence=2, missing=["Eintrittswahrscheinlichkeit der Risiken"]), Coverage(section_key="timeline", evidence=0)]
    out = AgentRunner(None).run(AnalysisPlanner(), _brief_input(mode="refine", coverage=cov)).output
    by = {f.key: f for f in out.sections}
    assert (by["options"].data, by["risks"].data, by["timeline"].data) == ("rich", "thin", "none") and by["risks"].gaps == ["Eintrittswahrscheinlichkeit der Risiken"]


def test_the_analyst_must_back_every_answer_with_a_claim_and_unanswered_questions_stay_open():
    sec = AnalystSection(key="options", title="Optionen", questions=["Was kostet Option A?", "Was kostet Option B?"])
    ev = [EvidenceRef(id="e1", statement="Option A kostet 12 Mio €.", value=12, unit="Mio €")]
    model = {"headline": "A kostet 12 Mio €", "claims": [{"id": "k1", "text": "Option A kostet 12 Mio €.", "evidence_ids": ["e1"]}],
             "answers": [{"question_id": "q1", "status": "answered", "claim_ids": ["k1"]}, {"question_id": "q2", "status": "answered", "claim_ids": ["k9"]}, {"question_id": "q7", "status": "answered", "claim_ids": ["k1"]}]}
    out = AgentRunner(Scripted(model)).run(SectionAnalyst(), SectionAnalystInput(section=sec, evidence=ev)).output
    assert [(a.question_id, a.status, a.claim_ids) for a in out.answers] == [("q1", "answered", ["k1"]), ("q2", "open", [])]  # no claim behind it: open; unknown question id: dropped


def test_the_case_and_the_sections_questions_reach_the_analyst_and_the_extractor():
    sec = AnalystSection(key="options", title="Optionen", questions=["Was kostet Option A?"], analyses=["Differenz in %"], visual="comparison")
    sc = Scripted({"headline": "x", "claims": [], "charts": []})
    AgentRunner(sc).run(SectionAnalyst(), SectionAnalystInput(section=sec, brief={"core_question": "Soll A beauftragt werden?", "options": ["A", "B"]}))
    assert "Soll A beauftragt werden?" in sc.calls[0][1] and "Was kostet Option A?" in sc.calls[0][1] and "answers" in sc.calls[0][0]
    ex = EvidenceExtractor().rules(EvidenceExtractorInput(sections=[PlanSection(key="s", title="Kapitel", questions=["Wie hoch sind die Werkskosten in Zwickau?"])],
                                                          document_id="d", chunks=[Chunk(locator="S. 1", text="Die Werkskosten in Zwickau betragen 4,2 Mio €.")]))
    assert ex.items and ex.items[0].section_key == "s"  # a sentence that answers a question is found even if the title does not match


def test_the_red_team_asks_the_questions_the_brief_expects_when_the_draft_does_not_answer_them():
    d = DraftSection(key="options", title="Optionen", claims=[Claim(id="k1", text="Option A kostet 12 Mio €.", evidence_ids=["e1"])])
    out = RedTeam().rules(RedTeamInput(sections=[d], decision_requested="Option A", expected_questions=["Wie empfindlich ist das Ergebnis bei einem Lieferverzug von drei Monaten?", "Option A kostet wie viel?"]))
    texts = [c.text for c in out.challenges if c.kind == "question"]
    assert any("Lieferverzug" in t for t in texts) and not any(t.startswith("Option A kostet wie viel") for t in texts)


def test_the_storyline_plans_each_section_and_never_promises_a_picture_that_was_not_chosen():
    from app.agents.storyline_architect import ArchClaim, ArchSection, StorylineArchitect, StorylineInput
    secs = [ArchSection(key="a", title="A", claims=[ArchClaim(id="k1", text="x")], has_images=True), ArchSection(key="b", title="B", claims=[ArchClaim(id="k2", text="y")], has_images=False)]
    model = {"deck_title": "T", "section_plans": [{"key": "a", "slides": 2, "lead": "Option A ist am günstigsten", "visual": "image"}, {"key": "b", "slides": 5, "lead": "Risiken", "visual": "image"},
                                                 {"key": "zz", "slides": 1, "visual": "text"}]}
    out = AgentRunner(Scripted(model)).run(StorylineArchitect(), StorylineInput(sections=secs)).output
    plans = {p.key: p for p in out.section_plans}
    assert set(plans) == {"a", "b"} and plans["a"].visual == "image" and plans["b"].visual == "" and out.slides_per_section["a"] == 2


def _pic(i="a1", **kw):
    from app.agents.slide_writer import SlideAsset
    return SlideAsset(id=i, kind="image", caption="Montagelinie Werk Zwickau", description="Foto der Montagelinie", role="photo", source="Präsentation Werk", **kw)


def test_without_a_model_the_slide_writer_still_places_a_chosen_picture_and_uses_it_once():
    sec = SlideSection(key="plant", title="Werk", headline="Das Werk ist bereit", claims=[Claim(id=f"k{n}", text=f"Aussage {n} zum Werk.", evidence_ids=["e1"]) for n in range(1, 5)], assets=[_pic()])
    out = SlideWriter().rules(SlideWriterInput(section=sec, storyline={"slides": 2}))
    imgs = [b for sl in out.slides for b in sl.blocks if b.type == "image"]
    assert len(imgs) == 1 and imgs[0].asset_id == "a1" and any(sl.layout == "image-text" for sl in out.slides)


def test_a_model_that_uses_a_picture_twice_or_an_unknown_picture_gets_it_only_once():
    sec = SlideSection(key="plant", title="Werk", headline="h", claims=[Claim(id="k1", text="Das Werk ist bereit.", evidence_ids=["e1"])], assets=[_pic()])
    sl = lambda aid: {"layout": "image-text", "title": "Das Werk ist bereit", "blocks": [{"slot": "image", "type": "image", "asset_id": aid, "caption": "Linie"},
                                                                                  {"slot": "bullets", "type": "bullets", "items": [{"text": "Das Werk ist bereit.", "claim_ids": ["k1"]}]}]}
    out = AgentRunner(Scripted({"slides": [sl("a1"), sl("a1"), sl("zzz")]})).run(SlideWriter(), SlideWriterInput(section=sec)).output
    assert sum(1 for s in out.slides for b in s.blocks if b.type == "image") == 1


# ------------------------------------------------------------------------------------------------ picture placer
def _placer_in(**kw):
    from app.agents.picture_placer import PlacerInput
    base = {"lang": "de", "topic": "Zweiter Lieferant", "section_key": "options", "section_title": "Optionen und Kosten", "headline": "Option A ist günstiger",
            "slides": [{"id": "s1", "index": 3, "title": "Kosten der Optionen im Vergleich", "layout": "bullets", "bullets": 3},
                       {"id": "s2", "index": 4, "title": "Risiken", "layout": "bullets", "bullets": 4}],
            "claims": [{"id": "c1", "text": "Option A kostet 12 Mio € über fünf Jahre."}, {"id": "c2", "text": "Option B kostet 14 Mio €."}, {"id": "c3", "text": "Das Werk Zwickau liefert ab 2028."}],
            "pictures": [{"asset_id": "a1", "caption": "Kostenvergleich der Optionen", "description": "Balkendiagramm Kosten Option A und B", "role": "diagram", "width": 900, "height": 500, "aspect": 1.8,
                          "suggested_crop": {"x": 0.05, "y": 0.04, "w": 0.9, "h": 0.9},
                          "options": [{"option": "o1", "action": "beside_text", "slide_id": "s1", "layout": "image-text", "side": "left"},
                                      {"option": "o2", "action": "beside_text", "slide_id": "s2", "layout": "image-text", "side": "left"},
                                      {"option": "o3", "action": "new_slide", "after_slide_id": "s2", "layout": "image-full", "side": "full"}]}]}
    base.update(kw)
    return PlacerInput.model_validate(base)


def test_placer_rules_put_the_picture_next_to_the_slide_it_belongs_to_with_the_margin_crop():
    from app.agents.picture_placer import PicturePlacer
    out = PicturePlacer().rules(_placer_in())
    pl = out.placements[0]
    assert pl.option == "o1" and pl.crop and pl.crop.w == 0.9 and pl.caption


def test_placer_rules_give_a_wide_picture_or_an_unrelated_one_a_slide_of_its_own_with_claims():
    from app.agents.picture_placer import PicturePlacer
    inp = _placer_in()
    inp.pictures[0].caption, inp.pictures[0].description, inp.pictures[0].aspect = "Luftbild des Werks Zwickau", "Foto des Werks", 1.5
    inp.slides[0].title = "Termine"
    pl = PicturePlacer().rules(inp).placements[0]
    assert pl.option == "o3" and pl.title and pl.claim_ids == ["c3"]


def test_placer_clean_drops_unknown_options_claims_and_bad_crops_and_still_places_every_picture():
    from app.agents.picture_placer import PicturePlacer, PlacerOutput, Placement
    inp = _placer_in()
    bad = PlacerOutput(placements=[Placement(asset_id="a1", option="o9", claim_ids=["zzz"]), Placement(asset_id="nope", option="o1")])
    out = PicturePlacer().clean(inp, bad)
    assert [p.asset_id for p in out.placements] == ["a1"] and out.placements[0].option in ("o1", "o2", "o3")
    odd = PlacerOutput(placements=[Placement(asset_id="a1", option="o3", crop={"x": 0.8, "y": 0, "w": 0.5, "h": 1}, claim_ids=["c1", "zzz", "c2"], title="x" * 400)])
    fixed = PicturePlacer().clean(inp, odd).placements[0]
    assert fixed.crop is None and fixed.claim_ids == ["c1", "c2"] and len(fixed.title) <= 120


def test_placer_on_the_model_uses_its_choice_and_sends_the_picture_as_an_image():
    from app.agents.picture_placer import PicturePlacer
    inp = _placer_in()
    inp.pictures[0].image = "data:image/jpeg;base64,AAAA"
    ag = PicturePlacer()
    assert ag.images(inp) == ["data:image/jpeg;base64,AAAA"] and "AAAA" not in ag.user_message(inp)
    llm = Scripted({"placements": [{"asset_id": "a1", "option": "o2", "crop": {"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}, "caption": "Kosten A und B", "reason": "passt zu den Risiken"}]})
    res = AgentRunner(llm).run(ag, inp)
    assert res.mode == "llm" and res.output.placements[0].option == "o2" and res.output.placements[0].crop.w == 0.8


# ---------------------------------------------------------------------------------------------- observation 6: no fixed shape
def _arch(**kw):
    from app.agents.storyline_architect import ArchClaim, ArchSection, StorylineInput
    secs = [ArchSection(key="a", title="Lage", headline="Die Kosten steigen", claims=[ArchClaim(id="k1", text="Die Kosten steigen um 4 Prozent.")]),
            ArchSection(key="b", title="Risiken", headline="Zwei Risiken", claims=[ArchClaim(id="k2", text="Lieferengpass bei Zellen.", kind="risk")])]
    return StorylineInput(sections=secs, **kw)


def test_the_executive_slides_are_not_a_fixed_shape_and_can_be_left_out():
    from app.agents.storyline_architect import StorylineArchitect
    a = StorylineArchitect()
    out = a.clean(_arch(), a.rules(_arch()))
    assert out.decision is None  # no decision requested, no recommendation: no decision slide
    assert out.summary is not None and out.summary.layout == "bullets"  # no figures, no decision: neither key figures nor a callout
    out = a.clean(_arch(decision_requested="Freigabe von Option A"), a.rules(_arch(decision_requested="Freigabe von Option A")))
    assert out.decision is not None and {b.type for b in out.summary.blocks} == {"bullets", "callout"}


def test_a_template_without_summary_or_decision_slide_gets_none():
    from app.agents.storyline_architect import StorylineArchitect, StorylineOutput
    from app.agents.slides_common import Block, SlideSpecOut
    a = StorylineArchitect()
    inp = _arch(decision_requested="Freigabe", reference={"structure": "template", "has_summary": False, "has_decision": False})
    assert a.rules(inp).summary is None and a.rules(inp).decision is None
    model = StorylineOutput(summary=SlideSpecOut(layout="exec-summary", title="x", blocks=[Block(slot="bullets", type="bullets", items=[{"text": "t", "claim_ids": ["k1"]}])]))
    assert a.clean(inp, model).summary is None
    inp2 = _arch(decision_requested="Freigabe", reference={"structure": "previous", "has_summary": True, "has_decision": False})
    assert a.rules(inp2).summary is not None and a.rules(inp2).decision is None


def test_the_model_may_choose_the_layout_of_the_summary():
    from app.agents.storyline_architect import StorylineArchitect, StorylineOutput
    from app.agents.slides_common import Block, SlideSpecOut
    a = StorylineArchitect()
    model = StorylineOutput(summary=SlideSpecOut(layout="table", title="Option A gewinnt", blocks=[Block(slot="table", type="table", header=["Option", "Kosten"], rows=[["A", "12"]], claim_ids=["k1"])]))
    assert a.clean(_arch(), model).summary.layout == "table"


def test_a_chart_of_the_previous_report_comes_back_labelled_as_such():
    from app.agents.section_analyst import Claim
    sec = SlideSection(key="a", title="Kosten", claims=[Claim(id="k1", text="Die Kosten steigen.", kind="fact", evidence_ids=["e1"])],
                       reference_charts=[{"title": "Kosten je Jahr", "type": "column", "unit": "Mio. €", "labels": ["2023", "2024"], "series": [{"name": "Kosten", "values": [12.0, 14.5]}]}])
    out = SlideWriter().rules(SlideWriterInput(section=sec))
    ch = next(b for s in out.slides for b in s.blocks if b.type == "chart")
    assert "Vorbericht" in ch.chart["title"] and ch.chart["series"][0]["values"] == [12.0, 14.5]


def test_a_picture_slide_gets_a_message_as_title_never_the_alt_text():
    from app.agents.picture_placer import PicturePlacer
    inp = _placer_in()
    inp.pictures[0].caption, inp.pictures[0].description, inp.pictures[0].aspect = "red Volkswagen car", "red Volkswagen car", 1.5
    inp.slides[0].title = "Termine"
    pl = PicturePlacer().rules(inp).placements[0]
    assert pl.option == "o3" and "red Volkswagen car" not in pl.title  # the title is a claim of the section, not what is on the picture
    inp.claims = []
    assert PicturePlacer().rules(inp).placements[0].title.startswith("Optionen und Kosten")


def test_a_cover_with_a_picture_and_instruction_texts_is_still_the_cover_not_a_chapter():
    from app.agents.template_analyst import Reference, RefUnit, is_cover
    ref = Reference(role="template", name="t.pptx", kind="pptx", unit_count=3, units=[RefUnit(n=1, title="[Titel des Berichts]", layout="Title Slide", images=1),
                                                                                       RefUnit(n=2, title="Hintergrund", layout="Title and Content"), RefUnit(n=3, title="Optionen", layout="Title and Content")])
    assert is_cover(ref, ref.units[0]) and not is_cover(ref, ref.units[1])
    odd = ref.model_copy(update={"units": [RefUnit(n=1, title="Bericht", layout="Frontpage", images=2, words=8)] + ref.units[1:]})
    assert is_cover(odd, odd.units[0])  # a layout with a company-specific name


# ------------------------------------------------------------------------------------------------ model routing: default < tier < agent
def test_a_call_goes_to_the_deployment_of_its_agent_then_its_tier_then_the_default(monkeypatch):
    from app.config import CURRENT_AGENT, LlmSettings, _agent_deployments

    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_SECTION_ANALYST", "sonnet-x")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_SMALL", "luna")  # a tier name is never read as an agent
    s = LlmSettings(deployment="base", tier_deployments={"small": "luna", "strong": "", "vision": "vis"}, agent_deployments=_agent_deployments())
    assert s.agent_deployments == {"section-analyst": "sonnet-x"}
    assert s.deployment_for("small") == "luna" and s.deployment_for("strong") == "base" and s.deployment_for("vision") == "vis"
    token = CURRENT_AGENT.set("section-analyst")
    try:
        assert s.deployment_for("strong") == "sonnet-x" and s.deployment_for("small") == "sonnet-x"
    finally:
        CURRENT_AGENT.reset(token)
    assert s.deployment_for("strong") == "base"
    assert s.routing()["agents"] == {"section-analyst": "sonnet-x"} and s.routing()["tiers"]["small"] == "luna"


def test_the_runner_tells_the_client_which_agent_it_works_for():
    from app.agents.core import AgentRunner
    from app.agents.registry import build_registry
    from app.config import CURRENT_AGENT

    seen = []

    class Fake:
        model = "m"
        last_usage = {"prompt_tokens": 1, "completion_tokens": 1}

        def complete_json(self, system, user, *, tier=None, images=None):
            seen.append(CURRENT_AGENT.get())
            raise RuntimeError("stop here")  # not an LlmError: only the context is of interest

    reg = build_registry() if callable(build_registry) else build_registry
    agent = reg["source-screener"]
    try:
        AgentRunner(Fake(), "llm").run(agent, agent.input_model.model_validate({"lang": "de", "topic": "x", "sources": []}))
    except Exception:  # noqa: BLE001
        pass
    assert seen[:1] == ["source-screener"] and CURRENT_AGENT.get() is None


# ---------------------------------------------------------------------------------- Claude deployments (Anthropic API of Foundry)
def _claude_settings(**kw):
    from app.config import LlmSettings

    base = dict(endpoint="https://x.services.ai.azure.com", api_key="k", deployment="gpt-6-luna",
                tier_deployments={"small": "gpt-6-luna", "standard": "claude-sonnet-5-5", "strong": "claude-sonnet-5-5", "vision": "claude-sonnet-5-5"})
    base.update(kw)
    return LlmSettings(**base)


def test_claude_deployments_are_told_apart_and_web_search_stays_on_the_openai_api():
    s = _claude_settings(anthropic_deployments=("my-sonnet",))
    assert s.is_claude("claude-sonnet-5-5") and s.is_claude("my-sonnet") and not s.is_claude("gpt-6-luna")
    assert s.openai_deployment_for("standard") == "gpt-6-luna"  # the tier is Claude, web search needs the OpenAI API
    assert s.openai_deployment_for("small") == "gpt-6-luna"


def test_endpoint_pasted_with_the_anthropic_or_openai_path_is_cleaned():
    from app.config import _clean_endpoint

    for v in ("https://x.services.ai.azure.com/anthropic", "https://x.services.ai.azure.com/anthropic/", "https://x.services.ai.azure.com/openai/v1", "https://x.services.ai.azure.com/"):
        assert _clean_endpoint(v) == "https://x.services.ai.azure.com"


def test_claude_call_uses_the_messages_api_with_json_instruction_images_and_usage():
    from types import SimpleNamespace as NS

    from app.llm import AzureOpenAIClient

    seen = {}

    class Messages:
        def create(self, **kw):
            seen.update(kw)
            return NS(content=[NS(type="text", text='Here you go: {"ok": true, "n": 2}')], usage=NS(input_tokens=11, output_tokens=7))

    client = AzureOpenAIClient(_claude_settings())
    client._claude = NS(messages=Messages())
    out = client.complete_json("SYS", "hello", tier="strong", images=["data:image/png;base64,AAAA"])
    assert out == {"ok": True, "n": 2}  # a sentence around the object is tolerated
    assert seen["model"] == "claude-sonnet-5-5" and seen["max_tokens"] == 16000 and seen["system"].startswith("SYS")
    assert "one JSON object" in seen["system"]
    parts = seen["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "hello"} and parts[1]["source"] == {"type": "base64", "media_type": "image/png", "data": "AAAA"}
    assert client.last_usage == {"prompt_tokens": 11, "completion_tokens": 7}
    assert client.model_for("standard", web=True) == "gpt-6-luna" and client.model_for("standard") == "claude-sonnet-5-5"
    assert client.model_for("small") == "gpt-6-luna"


# ---------------------------------------------------------------------------------- the brief: fields read from what the author said
def test_brief_reads_topic_audience_date_and_no_web_from_a_dictated_sentence():
    from datetime import date

    from app.agents.brief_agent import BriefAgent
    from app.schemas import BriefAssessRequest

    text = "this is just for testing keep it minimal no website the topic is test xyz 8 is 6 December the audience or senior management"
    u = BriefAgent(today=date(2026, 11, 29)).assess(BriefAssessRequest(lang="en", text=text)).understood
    assert (u.topic, u.audience, u.date, u.web) == ("Test xyz", "Senior management", "06.12.2026", False)


def test_brief_reads_labelled_fields_in_german_and_english_and_what_the_author_typed_wins():
    from datetime import date

    from app.agents.brief_agent import BriefAgent
    from app.schemas import BriefAssessRequest, BriefOverrides

    ag = BriefAgent(today=date(2026, 11, 29))
    u = ag.assess(BriefAssessRequest(lang="de", text="Das Thema ist Ladeinfrastruktur 2027, Zielgruppe: Vorstand, die Entscheidung ist Freigabe von Option B. Sitzung am 3. Dezember")).understood
    assert (u.topic, u.audience, u.decision, u.date) == ("Ladeinfrastruktur 2027", "Vorstand", "Freigabe von Option B", "03.12.2026")
    u = ag.assess(BriefAssessRequest(lang="en", text="We need approval for the 4M budget. Presenting to senior management next week.")).understood
    assert (u.audience, u.decision) == ("Senior management", "Approval for the 4M budget")
    u = ag.assess(BriefAssessRequest(lang="en", text="The topic is X. The audience is the board.", overrides=BriefOverrides(audience="CFO", decision="Go"))).understood
    assert (u.audience, u.decision) == ("CFO", "Go")


def test_brief_fast_answer_uses_rules_only_and_the_model_fills_in_what_rules_missed(client_factory=None):
    from datetime import date

    from app.agents.brief_llm import LlmBriefAgent
    from app.schemas import BriefAssessRequest

    class Llm:
        model = "fake"
        calls = 0
        last_usage = {}

        def complete_json(self, system, user, **kw):
            Llm.calls += 1
            return {"topic": "Ladeinfrastruktur", "audience": "Aufsichtsrat", "decision": "Budget freigeben", "web": False, "description_quality": 0.6}

    llm = Llm()
    ag = LlmBriefAgent(llm, today=date(2026, 11, 29))
    req = BriefAssessRequest(lang="de", text="Wir müssen dem Gremium das Thema Ladeinfrastruktur erklären, ohne Internet.")
    quick = ag.rules.assess(req)  # what the fast path returns: no model call
    assert Llm.calls == 0 and quick.understood.web is False
    full = ag.assess(req)
    assert Llm.calls == 1 and (full.understood.audience, full.understood.decision) == ("Aufsichtsrat", "Budget freigeben")


def test_edit_planner_passes_a_table_style_on_as_a_look_change():
    from app.agents.edit_planner import EditPlanner
    answer = {"ops": [{"op": "set_style", "style": {"table": {"look": "grid", "header_color": "teal"}}}], "notes": []}
    out = AgentRunner(Scripted(answer)).run(EditPlanner(), _plan_input("gib mir einen anderen Tabellenstil", scope="slide")).output
    assert [o.op for o in out.ops] == ["set_style"] and out.ops[0].style.table == {"look": "grid", "header_color": "teal"}


def test_edit_planner_is_given_the_earlier_requests():
    from app.agents.edit_planner import EditPlanner
    recent = [{"request": "make the headline red", "scope": "slide", "target": "slide 4 “Kosten”", "did": [{"op": "set_style", "on": "slide 4", "style": {"colors": {"title": "#C0392B"}}}], "result": "Changed the look of 1 slide(s).", "undone": False}]
    inp = _plan_input("make it a little shorter", scope="slide").model_copy(update={"recent": recent})
    msg = EditPlanner().user_message(inp)
    assert "make the headline red" in msg and '"recent"' in msg and "CONTEXT" in EditPlanner.system
