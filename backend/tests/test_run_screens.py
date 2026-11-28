"""What the progress screen and the agent log are built from: step timing, counts, proof of life, and the totals per model."""
from datetime import timedelta

from app.models import AgentRun, now

from .test_pipeline import case, research  # noqa: F401  (fixtures and helpers)


def _run(s, rid, agent, model, mode="llm", pt=0, ct=0, ms=1000, status="ok", note=None, job_id=None, at=None):
    s.add(AgentRun(report_id=rid, job_id=job_id, agent_id=agent, mode=mode, model=model, status=status, note=note, duration_ms=ms, usage={"prompt_tokens": pt, "completion_tokens": ct},
                   created_at=at or now()))


def test_tokens_are_counted_per_model_and_fallbacks_are_told_apart(case):
    c, rid, base = case
    with c.app.state.db.session() as s:
        _run(s, rid, "section-analyst", "gpt-big", pt=1000, ct=200, ms=4000)
        _run(s, rid, "section-analyst", "gpt-big", pt=500, ct=100, ms=2000)
        _run(s, rid, "evidence-extractor", "gpt-small", pt=3000, ct=900, ms=1500)
        _run(s, rid, "slide-writer", "gpt-big", pt=700, ct=300, ms=3000, status="error")
        _run(s, rid, "verifier", None, mode="rules", note="model not used: timeout")           # the model failed, the rules answered
        _run(s, rid, "interviewer", None, mode="rules")                                         # meant to run on rules
    sm = c.get(f"{base}/agent-runs/summary").json()
    by = {m["model"]: m for m in sm["models"]}
    assert set(by) == {"gpt-big", "gpt-small", None}
    assert (by["gpt-big"]["calls"], by["gpt-big"]["prompt_tokens"], by["gpt-big"]["completion_tokens"], by["gpt-big"]["errors"]) == (3, 2200, 600, 1)
    assert by["gpt-big"]["agents"] == ["section-analyst", "slide-writer"] and by["gpt-big"]["max_ms"] == 4000 and by["gpt-big"]["avg_ms"] == 3000
    assert (by["gpt-small"]["prompt_tokens"], by["gpt-small"]["completion_tokens"]) == (3000, 900)
    assert by[None]["calls"] == 2 and by[None]["fallbacks"] == 1 and by[None]["prompt_tokens"] == 0  # "rules" row: no tokens, one fallback
    assert [m["model"] for m in sm["models"]][-1] is None  # the rules row comes last
    assert abs(sum(m["share"] for m in sm["models"]) - 1) < 0.01
    assert sm["total"]["fallbacks"] == 1 and sm["total"]["prompt_tokens"] == 5200 and sm["total"]["calls"] == 6
    sa = next(a for a in sm["agents"] if a["agent"] == "section-analyst")
    assert sa["model_calls"] == {"gpt-big": 2} and sa["models"] == ["gpt-big"]


def test_the_job_shows_step_times_counts_and_proof_of_life(case):
    c, rid, base = case
    j = research(c, base)
    done = c.get(f"{base}/jobs/{j['id']}").json()
    p = done["progress"]
    steps = [x[0] for x in p["steps"]]
    assert steps[0] in ("planning", "reading") and "analysing" in steps and steps[-1] == "done"
    assert len(p["log"]) == len(p["log_at"]) and p["updated_at"] and "sub" not in p  # the count belongs to its step and is gone when the step ends
    assert done["now"] >= done["started_at"] >= done["created_at"] and done["finished_at"]
    act = done["activity"]
    assert act["calls"] > 5 and act["last_call_at"] and act["prompt_tokens"] >= 0 and act["errors"] == 0
    assert c.get(f"{base}/case").json()["job"]["activity"]["calls"] == act["calls"]
    assert all("Abschnitt" in m or "Quellen" in m or "Analyse" in m or "Recherche" in m or "Gesamt" in m or "Storyline" in m or "Power" in m or "Eigenes" in m or "Bilder" in m
               or "Lücken" in m or "Beleg" in m or "Suchan" in m or "Websuch" in m or "Text" in m or "Kandidat" in m for m in p["log"])  # the report is German: so are the messages


def test_messages_follow_the_language_of_the_report(case):
    c, rid, base = case
    c.put(f"{base}/case", json={"lang": "en"})
    p = research(c, base) and c.get(f"{base}/case").json()["job"]["progress"]
    assert any("Reading" in m or "Planning" in m for m in p["log"]) and not any("Abschnitt" in m for m in p["log"])
