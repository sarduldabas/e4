# COE4 Committee Report Assistant: solution

Three services. The front end only talks to the backend; the backend is the only caller of the agents.

```
 Browser (React)          Backend (FastAPI)            Agents (FastAPI)
 committee-report-   -->  backend/   :8001        -->  agents/    :8002
 assistant/ :5173         API, storage, CORS           one endpoint per agent
```

| Folder | Service | Port | Job |
|---|---|---|---|
| `committee-report-assistant/` | Front end (React 18 + Vite) | 5173 (dev) / 8080 (Docker) | The three stages: Brief, Analysis, Report. **Demo** mode (built-in sample data) and **Live** mode (the real backend and agents, plus the Agent log tab) |
| `backend/` | FastAPI | 8001 | Controls the front end: API, committees and reports storage, calls the agents, hides agent failures from the UI |
| `agents/` | FastAPI | 8002 | The **24 agents** (Brief, reading, research, analysis, slides; stateless, JSON in / JSON out). Each runs on your model (Foundry) or on a built-in rules version |

The **orchestrator** (plain Python state machine and job runner) lives in the backend. Agents never call each other; the orchestrator
calls them in order and keeps all state in the **case workspace** (database + files, see `backend/README.md`). The author does two things:
write the **brief** (and approve the outline), then work in one **draft** where research, analysis and slides come together. There
are no sign-offs: everything is saved as the author works, the saved draft is the final version, and downloading it is recorded.

**Architecture and hosting options (PDF, for the team):** [docs/COE4_Architecture_and_Hosting_Options.pdf](docs/COE4_Architecture_and_Hosting_Options.pdf): how the app works today, the 24 agents, three ways to host it on Azure, and the company login (Cloud IDP). Rebuild it with `pip install reportlab && python docs/build_architecture_pdf.py`.

## Run it

Needs Python 3.12+ and Node 20+. No Docker needed. Install once, then start; the app opens at http://localhost:5173 .
API docs: http://localhost:8001/docs and http://localhost:8002/docs .

| | Windows | macOS (or Linux) |
|---|---|---|
| Easiest | double-click `run.bat` (installs what is missing, starts, opens the browser) | open Terminal, type `bash ` (with the space), drag `run.command` into the window, press Enter. Installs everything that is missing (Apple developer tools, Homebrew, Python, Node, all packages), starts the three services and opens the browser. Safe to run again any time. |
| Install once | `.\start-all.ps1 -Install` | `bash setup.sh` (`bash setup.sh --with-office` also installs LibreOffice for old .doc/.xls/.ppt files) |
| Start | `.\start-all.ps1` (three windows) | `bash start-all.sh` (one terminal, Ctrl+C stops all; logs in `.logs/`) |
| Python / Node | `winget install Python.Python.3.12 OpenJS.NodeJS.LTS` | `brew install python@3.12 node` |

If PowerShell blocks the script: `powershell -NoProfile -ExecutionPolicy Bypass -File .\start-all.ps1`. Both start scripts free ports 5173, 8001 and 8002 first.
If pip or npm cannot reach the package index (company network), set the proxy or internal index for pip/npm first; pip and npm already retry using the Mac's own certificate store.

Model settings: `agents/.env` (setup.sh creates it from `agents/.env.example`, which lists every setting that is needed, empty). Sign-in is your Azure account (Entra ID), no key; paste your own `agents/.env` and `agents/.azure-auth-record.json` over the new ones if you have them. `bash check-model.sh` tests the connection.

With Docker: `docker compose up --build`, then open http://localhost:8080 .

Manually, one terminal each:
```
cd agents  && pip install -r requirements.txt && uvicorn app.main:app --port 8002 --reload
cd backend && pip install -r requirements.txt && uvicorn app.main:app --port 8001 --reload
cd committee-report-assistant && npm install && npm run dev
```
Tests (the backend tests start the agents service themselves): in `agents/` and `backend/`: `pip install -r requirements-dev.txt && python -m pytest -q`
(agents 85, backend 84 at the moment). Front end: `npm run build` inside `committee-report-assistant/`.
Whole workflow against the running services: `python e2e/run_e2e.py --url http://localhost:8001` (see below).

## What is connected today

Stage 1 (Brief):
- The brief goes front end -> `POST /api/v1/brief/assess` (backend) -> `POST /v1/brief/assess` (agent).
- The agent returns the score and label, a 2-3 line summary, up to 3 hints, up to 3 optional questions, and what it understood. Both cards in Stage 1 show this.
- German and English: the agent answers in the language the UI is in.
- Speech: the Speak button uses the browser's speech input (Chrome/Edge). See the privacy note below.
- If the backend or an agent is down, the front end silently uses its local logic, so nothing breaks and the page also works as a single file.

Stages 2 and 3 (Analysis, Report) run in the backend and, in **Live** mode, the front end uses them for everything:

- **Demo | Live toggle** (top bar, remembered in the browser). Demo keeps the built-in sample data and sends nothing. Live works on the backend: create a
  report, brief, upload files, outline, interview, research and analysis, review of claims and evidence, slides, export. Live shows an extra tab, **Agent log**:
  which agent did what, on the model or on rules, tokens and time per agent, every call with its input and output, and the decisions of the run.
- **Ingestion** (`backend/app/services/ingest.py`, `core/parsers`): any PDF (text, image, scanned), Word, PowerPoint, Excel, e-mail (.eml/.msg with attachments), image, text.
  Code does the reading and the structure; pages that code cannot read (scans, images, figures) go to the `document-reader` agent (vision model). Every file gets a quality
  report (read completely / in part / hardly readable, with warnings) that the page shows.
- **Exhaustive analysis**: all text of all sources is processed in blocks (parallel), evidence is extracted with verbatim quotes and locators, and the section analyst also
  reads the raw passages that matter for its section (retrieval) and may add evidence of its own that is checked against the passage text.
- **Web research is on for every report** (the author can switch it off under “More options”; `ALLOW_WEB=false` stops fetching cited pages): Foundry's own web search tool, no Bing key, no extra credentials. Every page used is listed as a source. The planner always plans external context (market, benchmarks, regulation) next to the internal sources, and a guard rail adds it if the model forgets.
- **Research is planned per topic, not from a fixed list.** The author's own material is read first; the research planner then sees what it covers and decides where to look (web, SharePoint, mail, Teams, SAP, Jira, Confluence: whatever the source catalogue in `backend/app/core/connectors.py` offers). After extraction it runs again in `gaps` mode for the sections that are still thin (`GAP_ROUNDS`, default 1). Every round, its reasoning and what it found are shown in the Research plan tab. A new connector needs a catalogue entry and a class with `available()`, `search()`, `fetch()`.
- **Analysis planning (the brief of the analysis).** Before any research the `analysis-planner` agent decides, from the topic, the author's wishes and the outline, what kind of case this is (decision, status, investment, risk, ...), the one question the report must answer, a working answer to test, the options and criteria, the story beats, and for every section its role, the questions it must answer, the analyses to run, the visual that fits, the challenges to expect and how much data there is. It runs again after the material is read (`refine`), when the data judgement per section is based on what was actually found. The brief steers the research planner (what to look for, each option separately, evidence against the working answer), the extractor, the section analyst (it answers each question with claims or says it is open), the red team (expected committee questions) and the storyline (slides and visual per section, varied layouts). `GET /api/v1/reports/{id}/analysis-brief` returns it with the depth record of each section.
- **Depth check.** After every section is written, code checks that it is more than a list of facts: enough claims for the evidence, a comparison where the figures are comparable, a headline with a number, no open question while evidence exists, a chart when the planned visual is a comparison, trend or share. On the model, the analyst gets one extra round with those findings; the result is kept only if it is not worse. Questions that stay unanswered are told to the author as open points.
- **Pictures in the deck.** The curator picks pictures per section (at most three, with the reason); the storyline marks which sections have pictures; the slide writer gives a picture a slide of its own (or beside text) with caption and source, each picture once, and never a picture the curator did not pick. Research capacity: up to 14 web pages, 12 queries, two gap rounds (`GAP_ROUNDS`, default 2).
- **Asset library.** Pictures are cut out of PDF pages at figure size with their caption (embedded bitmaps and vector charts), taken from Word, PowerPoint, mails and cited web pages; PowerPoint charts keep their exact numbers. The vision model looks at each picture (what it is, usable or not, crop box, chart data); chart numbers become evidence, so the chart is redrawn natively from verified numbers. The curator chooses from the whole catalogue; “Use” / “Skip” of the author always wins. Web pictures are marked “check rights”.
- **Slides**: one JSON per slide (`layout`, `blocks`, text sizes fitted on the server). The page and the PowerPoint file are drawn from the same JSON, so they match
  (a test checks every title, bullet, key figure and table cell). Charts are native PowerPoint charts. Numbers on a slide must come from the evidence or a calculation.
  Edit text right on the slide, or write a comment per slide for the slide editor (undo is kept); add, move, delete slides; download = what you see.
- Report structure (brief stage): the template analyst reads your **template** (.pptx, .docx, .pdf, .md or .txt; only a .pptx also gives the look of the slides) and / or a **previous report** in code (headings, slide titles, prompts, tables, charts, notes, hidden slides) and lets the language model work out what the new report should contain: which parts are sections, in which order, what is expected in each, and which parts are not chapters (cover, agenda, thank-you, and the management summary and decision slide, which the deck makes itself). A template governs, a previous report adds hints and chapters the template lacks (listed under "Please check"). Without either, it suggests a structure from the brief and the committee. In the app you can drag sections, add one anywhere, switch one off, rename it, comment on it and write general wishes; "Propose again" keeps your sections, comments and the order you made by hand. The comments and the expectations from the template go to the analysis and the slide writing as instructions (never as evidence).

Committees and reports are stored in the database; `PUT /api/v1/reports/{id}/workspace` still autosaves the Demo mode's state.

## Try the whole flow (no front end needed)
```
python e2e/make_samples.py sample-data          # template, offer (docx), cost model (xlsx), risks, plan: consistent numbers
python e2e/run_e2e.py --keep                    # starts both services on free ports, runs every step with checks, keeps e2e/out/deck_v1.pptx, deck_v2.pptx
python e2e/run_e2e.py --url http://localhost:8001   # same flow against the services you started (leaves a report in your database)
```
The run covers: upload -> outline -> interview -> research, analysis and deck in one go -> a wrong number is flagged and kept out of the
slides -> slide edit -> Ask AI on a section with undo -> PowerPoint with native chart, sources slide and short sections sharing a page. It needs no model: agents run in rules mode.
With your Foundry settings in `agents/.env` the same script runs on the model (`info agent modes used` shows which).

## Local first, Foundry later
| Today (local) | Later |
|---|---|
| agents: FastAPI + `openai` SDK against your endpoint, or rules | the same `POST /v1/agents/{id}/run` contract as Foundry agents / functions |
| SQLite `backend/data/coe4.db` | PostgreSQL: set `DATABASE_URL` |
| local file store `backend/data/files` | Azure Blob: implement the 4 methods in `backend/app/core/storage.py` |
| connectors = folders `backend/data/connectors/<kind>/` | SharePoint, Exchange, Teams, SAP in `backend/app/core/connectors.py` |
| threads in the backend | a queue / Durable Functions behind `services/jobs.py` |

Not verified yet: any call to a real Foundry model for the pipeline agents (including the web search tool and the vision model); only the SDK wiring was tested with a fake server. The model paths are tested with scripted model answers, including wrong ones.
Foundry settings are environment variables only (`agents/.env`): endpoint or resource + project name, deployment name, optional tenant id. No key is needed: with `AZURE_USE_ENTRA_ID=true` the first call opens a browser sign-in, after that the account is remembered (see `agents/README.md`).

## API overview

Backend (8001): `GET /health`, `GET /api/v1/agents`, `POST /api/v1/brief/assess`, committees and reports, and the workflow under `/api/v1/reports/{id}/...` (table in `backend/README.md`).
Errors: 503 when the agents service is down, 502 when an agent returns an error.
Agents (8002): `GET /health`, `GET /v1/agents`, `POST /v1/brief/assess`, `POST /v1/agents/{id}/run`, `GET /v1/agents/{id}/schema`.

The request and response models are in `agents/app/schemas.py` and are copied to `backend/app/schemas.py`. Services do not import each other; change both copies together (later: a shared package or OpenAPI-generated client).

## Things to know

- **Speech and privacy.** Chrome's speech recognition sends the audio to Google. The requirement "stays in the VW environment" is not met until this is replaced by Azure Speech in the VW tenant. Use only mock data until then.
- **The Brief agent uses a language model when configured.** Put your Foundry / Azure OpenAI settings in `agents/.env` (template: `agents/.env.example`), restart the agents service and check `http://localhost:8002/health/llm`. Without settings, or if the model fails, the built-in rules agent answers (`agent.mode: rules`), so the app never breaks. The text of the brief (not file contents) is sent to the model you configure.
- **CORS.** The backend allows `localhost:5173/4173` and the `null` origin (for opening `dist/index.html` from disk). Remove `null` outside demos (`CORS_ORIGINS`).
- No login yet. The database has the tables for versions and audit; users and roles are not built.
- Data from your uploads and the agent inputs/outputs are stored in `backend/data` (also in `agent_runs`). Delete a report and its files and audit trail go with it. Do not commit `backend/data` (it is in `.gitignore`).

## Status and open items

- **Never run against a real Foundry model yet:** the model paths of the 24 agents (the new `picture-placer`, `template-reader` and `deck-inspector` included) (including the web search tool and the vision model) were tested with scripted answers only; the e2e run uses the rules fallback. First real run: set up `agents/.env` (see `agents/README.md`), check `http://localhost:8002/health/llm`, run `e2e/run_e2e.py`, and confirm in the Agent log tab that the agents ran in `llm` mode. A silent fallback to `rules` is the main risk.
- Speech input still uses the browser (Chrome sends audio to Google); replace with Azure Speech in the VW tenant before real data.
- German wording needs a native-speaker review (VW terminology). The Demo language is not remembered between sessions.
- Group UI colours and fonts: not applied yet; instructions in `committee-report-assistant/VW_BRANDING.md` (needs the design-system URLs).
- No login and no roles; SQLite, local folders and threads stand in for PostgreSQL, SharePoint/Exchange/Teams/SAP and a queue (see "Local first, Foundry later").

## Documentation map (keep these current)

| File | What it is for |
|---|---|
| `README.md` (this file) | What the product does, how to run it, status and open items |
| `AGENTS.md` | Standing rules for any coding assistant (Claude, Copilot) working in this repository |
| `agents/README.md` | The agents, the model setup (Foundry, sign-in, troubleshooting), how to add an agent |
| `backend/README.md` | Case workspace, workflow endpoints, settings, structure |
| `committee-report-assistant/README.md` | Front end: screens, Demo and Live mode, language |
| `committee-report-assistant/VW_BRANDING.md` | The pending task: Group UI colours and fonts |

When behaviour, endpoints, agents, settings or run steps change, update the matching file in the same commit.

## The look-and-repair loop (before the author sees a draft)

A deck built inside the author's template is not shown as it comes out of the build. `backend/app/services/mend.py` first applies the repairs of earlier rounds, then mends what the file itself shows
(text in a tick box, a leftover template prompt, text under 12 pt, text that clearly does not fit, a repeated additional slide), then (on a new draft or "check again") renders every slide and lets
the `deck-inspector` compare it with the template slide it was made from. What it finds is mended with typed operations on one shape (`core/slides/patch.py`: set_text, set_size, set_box, clear,
delete_slide; the template's own text is locked) by a rule or by the `deck-repairer`; the deck is looked at again, at most 3 rounds, and a round that does not make it better is undone.
The repairs are kept as patches (`reports/<id>/patches/v<n>.json`) and are applied again when the deck is built again. What the loop could not mend is told to the author on the slide.
Needs LibreOffice and pdftoppm on the server for the pictures (`core/slides/raster.py`; the renderer is one module and can be replaced by one closer to PowerPoint). Tests: `tests/test_mend_loop.py`, `tests/test_patch.py`.
