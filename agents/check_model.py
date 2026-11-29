"""Checks the connection to the model in plain words. Run it from the project folder with check-model.bat (Windows) or ./check-model.sh (Mac / Linux).

It reads agents/.env exactly like the agents service does, then tests step by step: the settings, the network, one call per model deployment,
a picture call (the vision deployment) and the web search. For each failure it says what is probably wrong and what to change. No key is ever printed.
"""
from __future__ import annotations

import base64
import io
import re
import socket
import sys
import time
from urllib.parse import urlparse

sys.path.insert(0, __file__.rsplit("check_model.py", 1)[0] or ".")

from app.config import ENV_FILE, load_settings  # noqa: E402
from app.llm import AzureOpenAIClient, LlmError  # noqa: E402

problems: list[str] = []
warnings: list[str] = []


def ok(msg): print(f"  OK   {msg}")
def bad(msg, fix=""):
    print(f"  !!   {msg}")
    if fix:
        print(f"       -> {fix}")
    problems.append(msg)
def note(msg): print(f"       {msg}")
def head(msg): print(f"\n== {msg}")


def hint_for(err: str, deployment: str) -> str:
    m = re.search(r" (\d{3}):", err)
    code = int(m.group(1)) if m else 0
    low = err.lower()
    if code == 401 or "authenticat" in low or "invalid subscription key" in low:
        return "The key is wrong, or it belongs to another resource than the endpoint. Copy endpoint and Key 1 again from the SAME resource (Foundry portal > your project > Overview, or Azure portal > the resource > Keys and Endpoint)."
    if code == 403:
        return "Access denied. With a key: check that the resource allows your network (Networking > 'All networks'). With Entra ID: your account needs the role 'Cognitive Services OpenAI User' on the resource."
    if code == 404 or "deploymentnotfound" in low or "does not exist" in low:
        return f"The deployment '{deployment}' does not exist on this endpoint. AZURE_OPENAI_DEPLOYMENT is the DEPLOYMENT NAME shown under Deployments in Foundry (not the model name); copy it exactly, including capitals."
    if code == 429 or "quota" in low or "rate limit" in low:
        return "The deployment's tokens-per-minute quota is used up. In Foundry open Deployments > your deployment > Edit and raise the rate limit (100k or more), or wait a minute and run again."
    if "timeout" in low or "timed out" in low:
        return "The model did not answer in time. Set LLM_TIMEOUT_SECONDS=120 in agents/.env; check your internet or VPN."
    if "connection" in low or "resolve" in low or "ssl" in low or "certificate" in low:
        return "No connection to Azure. Check internet, VPN and proxy; a company certificate can cause 'SSL' errors (set HTTPS_PROXY if you use a proxy)."
    if code == 400 and ("response_format" in low or "json" in low):
        return "This model does not accept JSON mode here. Tell me the exact message and I adapt the call."
    if code == 400:
        return "The service rejected the request. If AZURE_OPENAI_API_VERSION is set, clear it (the default API is recommended); otherwise send me the message above."
    return "Send me this message and I will tell you what to change."


def one_call(client, tier, label, images=None):
    dep = client._s.deployment_for("vision" if images else tier)
    t = time.perf_counter()
    try:
        out = client.complete_json("Reply with one JSON object.", 'Return {"ok": true}.' if not images else 'What colour is this picture? Return {"colour": "<one word>"}.', tier=tier, images=images)
        ok(f"{label}: deployment '{dep}' answered in {round((time.perf_counter() - t) * 1000)} ms" + (f" ({out})" if images else ""))
        return True
    except LlmError as e:
        bad(f"{label}: deployment '{dep}' failed: {e}", hint_for(str(e), dep))
        return False


def main() -> int:
    print("Model connection check (no key is shown)")
    head("1. Settings")
    s = load_settings()
    l = s.llm
    if ENV_FILE.exists():
        ok(f"found {ENV_FILE}")
    else:
        bad(f"{ENV_FILE} does not exist", "Copy agents/.env.example to agents/.env and fill in the values.")
        return 1
    note(f"AGENT_MODE = {s.agent_mode}")
    if s.agent_mode == "rules":
        bad("AGENT_MODE=rules: the model is never called", "Set AGENT_MODE=auto in agents/.env.")
    if not l.endpoint:
        bad("AZURE_OPENAI_ENDPOINT is empty", "Paste the endpoint, e.g. https://<name>.openai.azure.com")
    else:
        host = urlparse(l.endpoint).hostname or ""
        ok(f"endpoint host: {host}")
        if not l.endpoint.startswith("https://"):
            bad("the endpoint does not start with https://", "Paste it as shown in Foundry.")
        if not host.endswith((".openai.azure.com", ".services.ai.azure.com", ".cognitiveservices.azure.com")):
            warnings.append("unusual endpoint host")
            note("This host is not one of the usual Azure ones (.openai.azure.com, .services.ai.azure.com, .cognitiveservices.azure.com); fine for a private endpoint.")
        if "/api/projects/" in l.endpoint.lower() and l.api_key:
            note("A project URL with a key: if it fails with 401/404, use the resource endpoint (https://<name>.openai.azure.com) instead.")
    if not l.deployment:
        bad("AZURE_OPENAI_DEPLOYMENT is empty", "Paste the deployment name from Foundry > Deployments.")
    else:
        ok(f"deployment: {l.deployment}")
    tiers = {t: d for t, d in l.tier_deployments.items() if d}
    if tiers:
        note("deployments per tier: " + ", ".join(f"{t}={d}" for t, d in tiers.items()))
    if l.api_key:
        ok(f"sign-in: API key ({len(l.api_key)} characters)")
        if len(l.api_key) < 30 or " " in l.api_key:
            bad("the API key looks incomplete", "Copy Key 1 again; no spaces or quotes around it.")
    elif l.use_entra_id:
        ok("sign-in: Entra ID (your Azure account); a browser tab may open the first time")
    else:
        bad("no API key and Entra ID is off", "Set AZURE_OPENAI_API_KEY, or AZURE_USE_ENTRA_ID=true.")
    if l.api_version:
        note(f"AZURE_OPENAI_API_VERSION = {l.api_version} (empty is recommended)")
    note(f"LLM_TIMEOUT_SECONDS = {l.timeout_seconds:g}" + ("  (60 to 120 is better for real runs)" if l.timeout_seconds < 60 else ""))
    if problems:
        return finish()

    head("2. Network")
    try:
        socket.getaddrinfo(urlparse(l.endpoint).hostname, 443)
        ok("the endpoint name resolves")
    except OSError:
        bad("the endpoint name cannot be found", "Check the spelling of the endpoint and your internet / VPN connection.")
        return finish()

    head("3. The model")
    client = AzureOpenAIClient(l)
    done = set()
    first_ok = one_call(client, None, "default")
    done.add(l.deployment)
    for t, d in tiers.items():
        if d not in done:
            one_call(client, t, f"tier {t}")
            done.add(d)

    head("4. Pictures (vision)")
    try:
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (200, 20, 30)).save(buf, "PNG")
        png = buf.getvalue()
    except Exception:  # noqa: BLE001  tiny fixed red PNG when Pillow is not installed in this environment
        png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")
    if first_ok:
        one_call(client, "strong", "picture call", images=["data:image/png;base64," + base64.b64encode(png).decode()])
    else:
        note("skipped (the plain call failed)")

    head("5. Web research")
    if first_ok:
        try:
            res = client.web_search("What is the capital of France? One word.", instructions="Answer briefly.")
            ok(f"web search works ({len(res['sources'])} sources)")
        except LlmError as e:
            warnings.append("web search")
            print("  --   web search does not work here:", str(e)[:200])
            note("The app still works. Switch 'Research on the web' off for tests, or try AZURE_WEB_SEARCH_TOOL=web_search in agents/.env.")
    else:
        note("skipped")
    return finish()


def finish() -> int:
    print()
    if problems:
        print(f"RESULT: {len(problems)} problem(s). Fix the first one, run this check again.")
        return 1
    print("RESULT: the model is reachable. Restart the app (run.bat / ./start-all.sh) and run a report." + (" (see the notes above)" if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
