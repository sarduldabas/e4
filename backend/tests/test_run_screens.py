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


def test_the_job_splits_calls_and_tokens_per_model_and_per_step(case):
    c, rid, base = case
    j = research(c, base)
    from app.models import Job

    t0 = now()
    with c.app.state.db.session() as s:
        job = s.get(Job, j["id"])
        job.progress = {**(job.progress or {}), "steps": [["reading", (t0 - timedelta(seconds=30)).isoformat()], ["analysing", (t0 - timedelta(seconds=10)).isoformat()]]}
        job.started_at, job.finished_at = t0 - timedelta(seconds=40), t0 + timedelta(seconds=5)
        s.query(AgentRun).filter_by(report_id=rid).delete()
        _run(s, rid, "evidence-extractor", "luna", pt=100, ct=10, at=t0 - timedelta(seconds=20))
        _run(s, rid, "evidence-extractor", "luna", pt=50, ct=5, at=t0 - timedelta(seconds=15))
        _run(s, rid, "section-analyst", "sonnet", pt=900, ct=300, at=t0 - timedelta(seconds=5))
        _run(s, rid, "verifier", None, mode="rules", at=t0 - timedelta(seconds=4))
    act = c.get(f"{base}/jobs/{j['id']}").json()["activity"]
    assert act["by_model"]["luna"] == {"calls": 2, "prompt_tokens": 150, "completion_tokens": 15}
    assert act["by_model"]["sonnet"]["calls"] == 1 and act["by_model"]["rules"]["calls"] == 1
    assert set(act["by_step"]["reading"]) == {"luna"} and set(act["by_step"]["analysing"]) == {"sonnet", "rules"}


def test_the_status_shows_which_deployment_each_tier_uses():
    from fastapi.testclient import TestClient
    import httpx
    from app.config import Settings
    from app.main import create_app

    routing = {"default": "base", "tiers": {"small": "luna", "standard": "base", "strong": "sonnet", "vision": "base"}, "agents": {"verifier": "big"}}

    def handler(req: httpx.Request):
        if req.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "mode": "llm", "llm": {"configured": True, "deployment": "base", "auth": "key", "routing": routing}})
        if req.url.path == "/health/models":
            return httpx.Response(200, json={"ok": False, "routing": routing, "deployments": [{"deployment": "big", "ok": False, "error": "DeploymentNotFound"}]})
        return httpx.Response(404)

    import tempfile
    from pathlib import Path

    app = create_app(Settings(data_dir=Path(tempfile.mkdtemp()) / "d"), inline_jobs=True)
    with TestClient(app) as c:
        c.app.state.agents._client = httpx.AsyncClient(base_url="http://agents", transport=httpx.MockTransport(handler))
        assert c.get("/api/v1/system/status").json()["llm"]["routing"]["tiers"]["small"] == "luna"
        chk = c.get("/api/v1/system/models/check").json()
        assert chk["ok"] is False and chk["deployments"][0]["error"] == "DeploymentNotFound"


def test_cancel_stops_a_run_at_the_next_progress_write_and_goes_back_to_the_outline():
    """The author can stop a run: it ends as cancelled (not failed), nothing is swallowed by the steps' own error handling, and the report is back at the outline."""
    import threading
    import time

    from app.db import Database
    from app.models import Job
    from app.services.jobs import JobRunner

    import tempfile
    from pathlib import Path
    d = Path(tempfile.mkdtemp())
    db = Database(f"sqlite:///{d / 'cancel.db'}", d)
    db.create_all()
    from app.models import Report
    with db.session() as s:
        r = Report(id="r_cancel", title="t", topic="t", description="", lang="de")
        s.add(r)
        s.flush()
        rid = r.id
        r.state = "COLLECTING"
    runner = JobRunner(db, workers=1)
    seen = []
    runner.on_cancel = lambda report_id, kind: seen.append((report_id, kind))
    started = threading.Event()

    def work(prog):
        started.set()
        for i in range(200):
            try:
                prog.update("reading", i, 200)  # a step's own `except Exception` must not catch the stop
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.02)

    jid = runner.submit(rid, "research", work)
    assert started.wait(3)
    assert runner.cancel(rid).id == jid
    assert runner.active(rid)  # still counts as busy until the run has really ended
    runner._futures[jid].result(timeout=5)
    with db.session() as s:
        j = s.get(Job, jid)
        assert j.status == "cancelled" and j.error is None
    assert seen == [(rid, "research")]
    assert runner.cancel(rid) is None  # nothing left to stop
    runner.shutdown()
