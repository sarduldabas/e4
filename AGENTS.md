# Instructions for coding assistants (AGENTS.md)

Read by Claude, GitHub Copilot and any other assistant working in this repository. Do not start a task the user did not ask for.

## The project
COE4 Committee Report Assistant: turns a committee brief and source documents into a checked, traceable PowerPoint report.
Three services: `committee-report-assistant/` (React + Vite, port 5173) -> `backend/` (FastAPI, port 8001) -> `agents/` (FastAPI, port 8002).
The front end only calls the backend; only the backend calls the agents; agents never call each other. Overview and status: `README.md`.

## Commands (from the repository root)
- Windows: `.\start-all.ps1 -Install` once, then `.\start-all.ps1` (or double-click `run.bat`). Mac: `./start-all.sh --install` once, then `./start-all.sh` (or `./run.command`).
- Tests: in `agents/` and `backend/`: `python -m pytest -q` (venv: `.venv\Scripts\python.exe` on Windows, `.venv/bin/python` on Mac). Backend tests start their own agents service.
- Whole workflow against running services: `python e2e/run_e2e.py --url http://localhost:8001`.
- Front end, inside `committee-report-assistant/`: `npm run dev`, `npm run build`.

## Common tasks
- **Connect the Foundry model:** follow `agents/README.md` ("Language model"). Ask the user for endpoint and deployment name; he signs in with his Azure account (Entra ID), not a key. Test with `/health/llm`, then run the e2e script and confirm the agents ran in `llm` mode.
- **Group UI colours and fonts:** follow `committee-report-assistant/VW_BRANDING.md` exactly (tokens only).

## Analysis quality (do not weaken)
The `analysis-planner` agent makes the brief (core question, working answer, per-section questions, analyses, visual) that every later stage reads; `backend/app/services/frame.py` builds and stores it and `backend/app/services/depth.py` is the code depth check. Keep both when changing the pipeline. Tests: `backend/tests/test_analysis_brief.py`, `agents/tests/test_agents.py`.

## Pictures and added material (do not weaken)
The author's picture choice goes through `backend/app/services/pictures.py` (`sync`) and the `picture-placer` agent: code builds the feasible options and applies the choice, the model picks among them and never rewrites slide text. Material added after the first draft goes through `backend/app/services/update.py`: reading changes nothing; applying rewrites only the sections the author ticked and is undoable. Tests: `backend/tests/test_analysis_brief.py`, `backend/tests/test_material_update.py`.

## Template, previous report, own design (do not weaken)
The deck is built INSIDE a reference PowerPoint file, never drawn over it: the uploaded template, else the previous report (`services/slides.py` `reference_deck`), and only without both with the own design (VW colours in `core/slides/theme.json`). `core/slides/reference.py` reads what a layout alone does not carry (cover slide with its pictures and texts, the layout the content slides use, the content area, repeating logos / bands / footer / slide number); `render_pptx.py` keeps them and replaces only titles and content. Pictures of the cover and pictures that repeat on three or more slides are the look of the deck, not material (`core/ingest/office.py` `_template_art`). Nothing about the executive slides is fixed: the `storyline-architect` chooses the layout of the summary and decision slide, may leave them out, and with a template / previous report adds them only if the reference has such a slide. Charts of the previous report are handed to their section (`services/assets.py` `reference_charts`) and come back labelled "Stand Vorbericht". Tests: `backend/tests/test_reference_deck.py`, `agents/tests/test_agents.py`.

- **Colours come from what the template shows.** `theme._visible_colors` reads the fills of the shapes on the master, on the layouts the slides use and on the slides (by area) and of the chart series;
  those win over the theme list, which many templates never edit. Neutrals (soft, line, muted, highlight) are tints of the template's own background, text and accent, and the text colour on a filled
  area is chosen by contrast. No colour of the default VW theme may appear in a template or previous-report deck (`test_a_template_deck_has_only_the_colours_of_the_template`). Never hard-code a colour in `render_pptx.py`.
- **The deck is built inside the template file, and text goes into the template's own placeholders.** `reference.read` makes one prototype per layout the content slides use (body placeholders, region,
  furniture). A text slide (one or two bullet blocks) takes the layout with that many body placeholders and the bullets are written into them with no font, size or colour set (only PowerPoint's
  "shrink on overflow" scale when needed); other slides take the most used layout and fit their blocks into its content region. The template's cover and its closing slide (last, "Danke/Kontakt") are kept.
  `fidelity.check(template, deck)` must return no problems: master, layouts and theme unchanged, every layout the template's, no foreign font, cover and closing in place.
- One title size for all content slides of a deck (`Deck.unify_titles`); body text sizes are capped (bullets and callouts 22 px, tables 18 px) so slides look alike.

## Rules
- Never commit secrets. `agents/.env` holds the Foundry settings and is git-ignored. Do not print keys or tokens.
- Do not invent endpoints, deployment names, tenant ids or URLs; ask the user.
- Keep changes small and in scope. No side refactoring, no agent frameworks (the owner wants plain Python loops), no new dependencies without asking.
- Every agent has a model path and a rules path. Keep both. Do not weaken the checks in an agent's `clean()` (unknown ids, quotes not verbatim in the text, numbers not in the quote are dropped), and do not remove the rules fallback.
- A claim must always trace claim -> evidence -> source -> locator. Parsing, arithmetic, charts and PowerPoint creation are done by code, never by the model.
- The request and response models exist in two copies (`agents/app/schemas.py` and `backend/app/schemas.py`). Change both together.
- UI text goes through `t('English text')` with the German line in `committee-report-assistant/src/i18n.de.js`. German is the default language.
- Run the tests of the service you changed and report honestly what you ran and what failed. A silent fallback to `mode: rules` is not a pass of a model test.
- Update the docs listed in the README "Documentation map" in the same change. Do not add new notes files; put status in the README.
- Do not push to GitHub unless the user asks.
