# Backend service

FastAPI service. Port 8001. It serves the front end, **owns the case workspace** (database and files) and runs the
**orchestrator** that calls the agents. It contains no agent logic.

```
pip install -r requirements.txt
cp .env.example .env        # optional
uvicorn app.main:app --port 8001 --reload
pip install -r requirements-dev.txt && pytest      # also starts the agents service in rules mode (needs ../agents)
```

## The case workspace (the "memory")
Agents are stateless: they get everything they need in each request and keep nothing. What the solution *remembers*
lives here, per report (a report is a case):

| Where | What |
|---|---|
| SQLite `data/coe4.db` (18 tables, `app/models.py`) | the ledger: brief, outline, interview turns, sources, **evidence** (statement + verbatim quote + locator + source), calculations, **claims** (each with its evidence and calculation ids), verifier/red-team flags, slides, decks, versions, jobs, **agent_runs** (input and output of every agent call), events (who approved what) |
| `data/files/reports/<id>/` | uploads, the parsed text of each source (`parsed/`), images (`assets/`), generated decks (`decks/v1.pptx`) |
| `data/connectors/<kind>/` | demo sources a connector can search: put files into `files/`, `sharepoint/`, `mail/`, `teams/`, `sap/` |

Moving on: `DATABASE_URL` points the same tables at PostgreSQL; `app/core/storage.py` (4 methods) is the only place to swap
for Azure Blob; `app/core/connectors.py` is where SharePoint, Exchange, Teams and SAP connectors go.

## Workflow (all under `/api/v1/reports/{id}`)
State machine: `SETUP → OUTLINE_REVIEW → COLLECTING → ANALYSING → (FINDINGS_REVIEW, transient) → GENERATING → DECK_REVIEW`. There is no final state:
the draft in `DECK_REVIEW` is saved as it is edited, and downloading it is recorded (`deck_exported`). A step in the wrong state answers `409`.

| Step | Endpoint | Agent(s) |
|---|---|---|
| brief, files | `PUT /case`, `POST /files` (role template / source / prior_report) | – |
| outline | `POST /outline/propose`, `PUT /outline` | template-analyst |
| interview | `POST /interview/turn` | interviewer |
| **approve the outline = the draft is made** | `POST /outline/approve` → one job | document-reader (scans, images), evidence-extractor (all text, in blocks) for the author's own material first, then source-planner (plan for this topic), web-search*, source-screener, a gap round (source-planner in gaps mode), asset-analyst (vision), asset-curator, then per section section-analyst (plan, write) + verifier (max 2 rounds), red-team over the whole draft, then storyline-architect and slide-writer (verified claims are taken in automatically; the rest stay out of the slides and are listed) |
| evidence | `GET /findings`, `PATCH /claims/{id}`, `POST /claims/{id}/include` (take a left-out finding into its slide), `POST /flags/{id}/resolve` (a note is optional) | verifier again on edited claims; slide-editor for `include` |
| the draft | `GET /deck` (slides with their claims, evidence and calculations, `attention`, `export`, `ai_undo`), `PATCH /deck/slides/{id}` (the whole slide spec), `POST /deck/slides/{id}/revise`, `POST .../undo`, `POST /deck/slides`, `PUT .../position`, `DELETE`, `GET /deck/download`; layouts: `GET /api/v1/slide-layouts` | slide-editor (PowerPoint is built by code from the same slide JSON) |
| Ask AI | `POST /deck/ask` `{text, scope: slide \| section \| deck, slide_id, section_key}` → `mode`: `done` (changed at once: `changed`, `summary`, `needs`, `warnings`), `job` (several slides or new research: poll the job, its summary is in `progress.result`) or `none` (`clarification` / `error`); `POST /deck/ask/undo` takes back the last request completely (slides, looks, order, rewritten sections) | edit-planner (what to do) → slide-editor per slide (content, checked against the ledger), code for looks/structure, the pipeline only for new research. Deck looks are kept in `Report.deck_style` |
| rebuild | `POST /deck/build` (retry after a failed job), `POST /research/rerun` | – |
| audit | `GET /events`, `GET /agent-runs?io=true`, `GET /agent-runs/summary`, `GET /sources`, `GET /jobs/{id}`; status for the page: `GET /api/v1/system/status` | – |

\* on unless the report has web research switched off (`use_web`, default on); `ALLOW_WEB` (default true) only decides whether cited pages are fetched and read in full; links named in the brief are fetched when it is on.

Rules the orchestrator enforces: nothing blocks the author (an open flag or a claim the verifier did not support is shown under *needs attention*, and the claim stays out of the slides); edited claims are verified again; every slide bullet must point to an approved claim;
chart numbers must be numbers from the ledger; calculations are computed by `app/core/calc.py`, not by a model;
**Pictures.** `backend/app/services/pictures.py` (`sync`) keeps the slides in line with what the author chose: it removes pictures that are no longer wanted (a slide made only for the picture is deleted; a text slide that was converted gets its text layout back, recorded in `Slide.meta`), and places pinned pictures through the `picture-placer`. The generator calls it after building the deck. Picture layouts: `image-text`, `text-image`, `image-narrow`, `image-wide`, `image-callout`, `image-full`; an optional `crop` ({x,y,w,h} as fractions) trims empty margins or focuses the picture; the front end and the PPTX draw the same crop.

**Adding material after the first draft** (`services/update.py`): upload with `POST /files` (allowed in the draft stage), `material/read`, look at the impact, `material/updates/{id}/apply` for the sections the author ticks. Stored in `Report.material_updates`. Cost: reading is one extraction per new file; applying costs about one section run per chosen section.

**Progress and audit.** A job's `progress` has `step`, `done/total`, an optional `sub` count inside the step (`{kind: sources|passages, done, total}`), `steps` (when each step started), `log` and `log_at` (messages in the report's language, with times) and `updated_at`. `GET /case` and `GET /jobs/{id}` add `activity` (agent calls made while the job ran, tokens, errors, time of the last call) and `now` (server clock), so the page can show how long a run has been going and prove that it is alive. `GET /agent-runs/summary` returns `total` (with `fallbacks`: calls that fell back to the rules after a model failure), `agents`, `models` (calls, tokens in/out, errors, average and slowest time, share of tokens and the agents that used it; calls on the rules version are one row without a model) and `steps` (the same per job). The model name of each call is the deployment of the agent's tier (`AZURE_OPENAI_DEPLOYMENT_<TIER>`), the vision one when pictures are sent.

Ask AI on a section or the whole deck first stores a snapshot (the last 5 are kept) and then redoes only what it touches; hand edits in a re-written section are replaced, `POST /deck/ask/undo` restores them.

**Export packing** (`app/core/slides/pack.py`, PowerPoint only; the web view keeps one slide per section slide): consecutive text slides of different sections share a page while the first is less than 75% full and the sum fits (at most 3 parts, 10 lines); each part's title becomes a bold heading line. `deck_view` reports `shares_with_next` and `export.slides` so the screen says how many pages the file will have.

## Settings
See `.env.example`: services, storage, `ALLOW_WEB`, `GAP_ROUNDS`, `MAX_ASSETS_ANALYSED`, and the reading limits `PARALLEL_CALLS`, `MAX_VISION_PAGES`, `EXTRACT_BATCH_CHARS`, `MAX_EXTRACT_CHARS`, `PASSAGE_CHARS`.

## Structure
`app/main.py` (app factory), `app/db.py`, `app/models.py`, `app/routers/` (brief, reports, workflow, system),
`app/services/` (orchestrator, outline, ingest, collect, retrieval, analyse, numbers, generate, slides, feedback, jobs, runner, ctx),
`app/core/` (parsers, calc, slides: layouts, fit, spec, theme, render_pptx; connectors, storage), `app/agents_client.py` (brief assessment), `app/seed.py`.


## Research plan and asset library endpoints
- `GET /api/v1/reports/{id}/research-plan`: the planner's strategy, needs and queries per round, what each round found, web notes
- `GET /api/v1/reports/{id}/assets`: every picture, chart and table with the analyst's description, treatment (use / redraw / discard) and the curator's choice
- `PATCH /api/v1/reports/{id}/assets/{asset_id}`: `user_choice` (`use`, `skip`, null), `section_key`, `caption`. In the draft stage the choice takes effect at once: `use` places the picture (the `picture-placer` agent picks slide, layout, crop and caption; text is moved by `normalise`, never rewritten), `skip`/null or another section takes it off again. Returns `{ok, section_key, placed, removed, notes}`
- `GET /api/v1/reports/{id}/material`: files waiting to be read and the earlier material updates
- `POST /api/v1/reports/{id}/material/read` `{links}`: job; reads **only** the new files and links (screen, read, extract, assess pictures, curate) and stores an impact per section (new findings and figures, conflicts with earlier evidence, open questions that may be answered, new pictures, slides the author edited, level high / medium / low). The draft is not changed
- `POST /api/v1/reports/{id}/material/updates/{id}/apply` `{sections}`: job; snapshot, then analysis and slides of the chosen sections only (no research planner, no gap rounds, no re-extraction); other sections stay as they are. `POST /deck/ask/undo` takes the whole step back
- `POST /api/v1/reports/{id}/material/updates/{id}/dismiss`
- `GET /api/v1/reports/{id}/assets/{asset_id}`: the picture itself

## Sample reports

A fresh database starts **empty** in Live mode: only the committees and their dates (master data) are seeded.
The three sample reports of the Demo are not created. To get them for a local look-around, set
`SEED_SAMPLE_REPORTS=true` before the first start (an existing database keeps what it has).
Live mode uses the same screens as Demo; the only difference is that everything comes from the agents and the backend.
