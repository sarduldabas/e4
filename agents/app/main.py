"""Agents service. One HTTP endpoint per agent; the backend is the only caller."""
from __future__ import annotations

import logging

from fastapi import Body, FastAPI, HTTPException
from pydantic import ValidationError

from .agents.brief_agent import BriefAgent
from .agents.brief_llm import LlmBriefAgent
from .agents.core import AgentFailed, AgentRunner
from .agents.registry import build_registry
from .config import Settings, load_settings
from .llm import AzureOpenAIClient, LlmClient, LlmError
from .schemas import BriefAssessment, BriefAssessRequest

log = logging.getLogger("agents")

def build_brief_agent(settings: Settings, llm: LlmClient | None = None):
    """AGENT_MODE=rules: never call a model. llm: model, rules as safety net. auto: model if configured, else rules."""
    rules = BriefAgent()
    wants_llm = settings.agent_mode == "llm" or (settings.agent_mode == "auto" and settings.llm.configured)
    if not wants_llm:
        return rules, None
    if llm is None:
        if not settings.llm.configured:
            log.warning("AGENT_MODE=llm but the LLM settings are incomplete (see agents/.env.example); using the rules agent.")
            return rules, None
        llm = AzureOpenAIClient(settings.llm)
    return LlmBriefAgent(llm, rules), llm


def create_app(settings: Settings | None = None, llm: LlmClient | None = None) -> FastAPI:
    settings = settings or load_settings()
    brief_agent, llm = build_brief_agent(settings, llm)
    mode = "llm" if isinstance(brief_agent, LlmBriefAgent) else "rules"

    app = FastAPI(title="COE4 Agents", version="0.3.0", description="Agents behind the Committee Report Assistant.")
    registry = build_registry()
    # All agents (the brief agent included) share one runner: model when configured (AGENT_MODE auto/llm), rules version otherwise.
    runner = AgentRunner(llm if settings.agent_mode != "rules" else None, settings.agent_mode, settings.fallback)
    runner_mode = "llm" if runner.uses_model else "rules"
    registry["brief"].bind(brief_agent)
    agents = [{**a.info(), "mode": mode if a.id == "brief" else runner_mode, **({"endpoint": "/v1/brief/assess"} if a.id == "brief" else {})} for a in registry.values()]

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok", "service": "agents", "agents_available": [a["id"] for a in agents if a["status"] == "available"],
            "mode": mode, "agent_mode_setting": settings.agent_mode,
            "llm": {"configured": settings.llm.configured, "deployment": settings.llm.deployment or None, "routing": settings.llm.routing(),
                    "auth": "entra" if settings.llm.use_entra_id and not settings.llm.api_key else ("key" if settings.llm.api_key else None)},
        }

    @app.get("/health/llm")
    def health_llm() -> dict:
        """Calls the model once. Use it to check endpoint, deployment name and credentials from agents/.env."""
        if llm is None:
            return {"ok": False, "error": "No model in use (AGENT_MODE=rules, or endpoint, deployment and key are missing in agents/.env)."}
        try:
            ping = getattr(llm, "ping", None)
            result = ping() if ping else {"ok": bool(llm.complete_json("Reply with a JSON object.", 'Return {"ok": true}.'))}
        except LlmError as e:
            return {"ok": False, "deployment": llm.model, "error": str(e)}
        return {**result, "deployment": llm.model}

    @app.get("/health/models")
    def health_models() -> dict:
        """Calls every deployment that is in use once (the default, each tier, each agent with its own): a wrong name shows up here, not in the middle of a run."""
        r = settings.llm.routing()
        names = {d for d in [r["default"], *r["tiers"].values(), *r["agents"].values()] if d}
        if llm is None or not names:
            return {"ok": False, "error": "No model in use (AGENT_MODE=rules, or endpoint, deployment and key are missing in agents/.env).", "routing": r, "deployments": []}
        out = []
        for d in sorted(names):
            try:
                out.append({"deployment": d, **llm.ping(d)})
            except (LlmError, AttributeError) as e:
                out.append({"deployment": d, "ok": False, "error": str(e)[:300]})
        return {"ok": all(x["ok"] for x in out), "routing": r, "deployments": out}

    @app.get("/v1/agents")
    def list_agents() -> list[dict]:
        return agents

    @app.get("/v1/agents/{agent_id}/schema")
    def agent_schema(agent_id: str) -> dict:
        a = registry.get(agent_id)
        if not a:
            raise HTTPException(404, f"unknown agent '{agent_id}'")
        return {**a.info(), "input": a.input_model.model_json_schema(), "output": a.output_model.model_json_schema()}

    @app.post("/v1/agents/{agent_id}/run")
    def run_agent(agent_id: str, payload: dict = Body(...)) -> dict:
        """JSON in, JSON out. The same envelope for every agent; this is what moves to Foundry later."""
        a = registry.get(agent_id)
        if not a:
            raise HTTPException(404, f"unknown agent '{agent_id}'")
        try:
            inp = a.input_model.model_validate(payload)
        except ValidationError as e:
            raise HTTPException(422, detail=e.errors(include_url=False, include_context=False)) from e
        try:
            res = runner.run(a, inp)
        except AgentFailed as e:
            raise HTTPException(502, detail=str(e)) from e
        return {"agent": a.id, "version": a.version, "mode": res.mode, "model": res.model, "note": res.note,
                "usage": res.usage, "duration_ms": res.duration_ms, "output": res.output.model_dump(mode="json")}

    @app.post("/v1/brief/assess", response_model=BriefAssessment)
    def assess_brief(req: BriefAssessRequest) -> BriefAssessment:
        if req.fast:  # the quick reading by rules only, no model call; the page asks again for the full answer
            return getattr(brief_agent, "rules", brief_agent).assess(req)
        return brief_agent.assess(req)

    return app


app = create_app()
