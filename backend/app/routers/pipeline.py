"""The report workflow: files, outline, interview, then one draft (research, slides, edits, Ask AI, download). All state lives in the ledger."""
from __future__ import annotations

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/reports/{rid}", tags=["workflow"])


def orch(request: Request):
    return request.app.state.orchestrator


class CaseIn(BaseModel):
    title: str | None = None
    topic: str | None = None
    description: str | None = None
    decision_requested: str | None = None
    audience: str | None = Field(default=None, max_length=300)
    date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")  # the meeting date, ISO
    lang: str | None = Field(default=None, pattern="^(de|en)$")
    links: list[str] | None = None
    use_web: bool | None = None
    committee_id: str | None = None
    committee: str | None = Field(default=None, max_length=120)  # the committee as the author names it (free text)


class SectionIn(BaseModel):
    key: str | None = None
    title: str
    purpose: str = ""
    layout: str | None = None
    required_inputs: list[str] = Field(default_factory=list)
    suggested_slides: int = 1
    included: bool = True
    note: str | None = Field(default=None, max_length=1000)  # the author's comment on the section


class ProposeIn(BaseModel):
    instructions: str | None = Field(default=None, max_length=2000)  # the author's wishes for the structure (saved with the report)


class NotesIn(BaseModel):
    text: str = Field(default="", max_length=2000)


class TurnIn(BaseModel):
    text: str = Field("", max_length=8000)
    done: bool = False


class ClaimPatch(BaseModel):
    text: str | None = Field(default=None, max_length=1500)
    status: str | None = None


class FlagResolve(BaseModel):
    resolution: str
    note: str | None = Field(default=None, max_length=1000)


class SlidePatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    bullets: list[str] | None = None
    spec: dict | None = None  # the whole slide as the page shows it (see /api/v1/slide-layouts)


class ReviseIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=2000)


class SlideAddIn(BaseModel):
    after: str | None = None
    layout: str = "bullets"


class SlideMoveIn(BaseModel):
    index: int = Field(ge=0)


class OrderIn(BaseModel):
    sections: list[str]


class AskIn(BaseModel):
    text: str = Field(min_length=3, max_length=4000)
    scope: str = Field(default="slide", pattern="^(slide|section|deck)$")
    slide_id: str | None = None
    section_key: str | None = None


class RerunIn(BaseModel):
    sections: list[str] | None = None


# --- case and files
@router.get("/case", summary="State, counts and the latest job of a report")
def get_case(rid: str, request: Request):
    return orch(request).case(rid)


@router.put("/case", summary="Brief: topic, description, decision requested, language, links")
def put_case(rid: str, body: CaseIn, request: Request):
    return orch(request).set_case(rid, body.model_dump())


@router.get("/files")
def files(rid: str, request: Request):
    return orch(request).files(rid)


@router.post("/files", status_code=201, summary="Upload the template (role=template), a source, or the previous report")
async def upload(rid: str, request: Request, file: UploadFile = File(...), role: str = Form("source")):
    data = await file.read()
    return orch(request).add_file(rid, role, file.filename or "file", data)


@router.delete("/files/{fid}", status_code=204)
def delete_file(rid: str, fid: str, request: Request):
    orch(request).delete_file(rid, fid)
    return Response(status_code=204)


@router.get("/sources", summary="What the research found, and what was selected or rejected")
def sources(rid: str, request: Request):
    return orch(request).sources(rid)


# --- checkpoint 1
@router.post("/outline/propose", summary="Template-analyst: propose the structure from the template and / or a previous report, or from the topic. Sections the author added or edited stay")
def propose(rid: str, request: Request, body: ProposeIn | None = None):
    return orch(request).propose_outline(rid, body.instructions if body else None)


class NotAPlaceIn(BaseModel):
    slide: int
    shape: int


@router.post("/outline/not-a-place", summary="The author says a box of the template is not a place to write; remembered for this template file. Takes effect with the next structure proposal")
def not_a_place(rid: str, body: NotAPlaceIn, request: Request):
    return orch(request).not_a_place(rid, body.slide, body.shape)


@router.get("/outline/info", summary="How the template / previous report was read (reading, parts left out, open points) and the author's instructions for the structure")
def outline_info(rid: str, request: Request):
    return orch(request).outline_info(rid)


@router.put("/outline/notes", summary="Save the author's instructions for the structure")
def outline_notes(rid: str, body: NotesIn, request: Request):
    return orch(request).set_outline_notes(rid, body.text)


@router.get("/outline")
def get_outline(rid: str, request: Request):
    return orch(request).get_outline(rid)


@router.put("/outline", summary="Save the user's edited outline")
def put_outline(rid: str, sections: list[SectionIn], request: Request):
    return orch(request).update_outline(rid, [s.model_dump(exclude_unset=True) for s in sections])


@router.get("/interview")
def get_interview(rid: str, request: Request):
    return orch(request).get_interview(rid)


@router.post("/interview/turn", summary="Interviewer: say or type something (empty text = ask the first question)")
def turn(rid: str, body: TurnIn, request: Request):
    return orch(request).interview(rid, body.text, body.done)


@router.post("/outline/approve", status_code=202, summary="Approve the outline: research, analysis and the first draft of the slides run in one go")
def approve_outline(rid: str, request: Request):
    return {"job_id": orch(request).approve_outline(rid)}


@router.post("/research/rerun", status_code=202, summary="Research and write some sections (or all) again; the slides of those sections are replaced")
def rerun(rid: str, request: Request, body: RerunIn | None = None):
    return {"job_id": orch(request).rerun_research(rid, body.sections if body else None)}


class MaterialReadIn(BaseModel):
    links: list[str] = Field(default_factory=list, max_length=10)


class MaterialApplyIn(BaseModel):
    sections: list[str] = Field(min_length=1)


@router.get("/material", summary="Material added after the first draft: files not read yet, and what each batch changes (per section) with its status")
def material(rid: str, request: Request):
    return orch(request).material(rid)


@router.post("/material/read", status_code=202, summary="Read the new files and links (only those) and work out which sections they affect. The draft is not changed")
def material_read(rid: str, request: Request, body: MaterialReadIn | None = None):
    return {"job_id": orch(request).material_read(rid, body.links if body else None)}


@router.post("/material/updates/{uid}/apply", status_code=202, summary="Write analysis and slides again for the chosen sections only, with the new evidence (undo: POST /deck/ask/undo)")
def material_apply(rid: str, uid: str, body: MaterialApplyIn, request: Request):
    return {"job_id": orch(request).material_apply(rid, uid, body.sections)}


@router.post("/material/updates/{uid}/dismiss", summary="Leave the draft as it is; the new material stays in the library")
def material_dismiss(rid: str, uid: str, request: Request):
    return orch(request).material_dismiss(rid, uid)


@router.post("/jobs/cancel", summary="Stop the running step (research, draft, rerun). The draft that exists stays; a first run goes back to the outline")
def cancel_job(rid: str, request: Request):
    return orch(request).cancel(rid)


@router.get("/jobs/{job_id}")
def job(rid: str, job_id: str, request: Request):
    return orch(request).job(rid, job_id)


# --- the evidence behind the draft
@router.get("/findings", summary="Sections with claims, evidence, calculations and flags")
def findings(rid: str, request: Request):
    return orch(request).findings(rid)


@router.patch("/claims/{claim_id}", summary="Edit (verified again), approve or reject a claim")
def patch_claim(rid: str, claim_id: str, body: ClaimPatch, request: Request):
    return orch(request).update_claim(rid, claim_id, body.text, body.status)


@router.post("/flags/{flag_id}/resolve")
def resolve(rid: str, flag_id: str, body: FlagResolve, request: Request):
    return orch(request).resolve_flag(rid, flag_id, body.resolution, body.note)


@router.post("/claims/{claim_id}/include", summary="Take a finding that the verifier left out into the draft")
def include_claim(rid: str, claim_id: str, request: Request):
    return orch(request).include_claim(rid, claim_id)


@router.post("/deck/build", status_code=202, summary="Write the slides again from the findings (after a failed attempt)")
def build_deck(rid: str, request: Request):
    return {"job_id": orch(request).build_deck(rid)}


# --- the draft
@router.get("/deck")
def deck(rid: str, request: Request):
    return orch(request).deck(rid)


@router.patch("/deck/slides/{slide_id}")
def patch_slide(rid: str, slide_id: str, body: SlidePatch, request: Request):
    return orch(request).update_slide(rid, slide_id, body.title, body.bullets, body.spec)


@router.post("/deck/slides", status_code=201, summary="Add a slide after another one")
def add_slide(rid: str, body: SlideAddIn, request: Request):
    return orch(request).add_slide(rid, body.after, body.layout)


@router.post("/deck/slides/{slide_id}/revise", summary="Slide-editor: carry out a reviewer's comment on this slide")
def revise_slide(rid: str, slide_id: str, body: ReviseIn, request: Request):
    return orch(request).revise_slide(rid, slide_id, body.instruction)


@router.post("/deck/slides/{slide_id}/undo", summary="Back to the slide before its last change")
def undo_slide(rid: str, slide_id: str, request: Request):
    return orch(request).undo_slide(rid, slide_id)


@router.put("/deck/slides/{slide_id}/position", status_code=204, summary="Move a slide to position `index` (0-based)")
def move_slide(rid: str, slide_id: str, body: SlideMoveIn, request: Request):
    orch(request).move_slide(rid, slide_id, body.index)


@router.delete("/deck/slides/{slide_id}", status_code=204)
def delete_slide(rid: str, slide_id: str, request: Request):
    orch(request).delete_slide(rid, slide_id)


@router.get("/analysis-brief", summary="What the report must prove (case, core question, options, story, per-section questions) and how deep each section went")
def analysis_brief(rid: str, request: Request):
    return orch(request).analysis_brief(rid)


@router.get("/research-plan", summary="The research planner's decisions per round and what each round found")
def research_plan(rid: str, request: Request):
    return orch(request).research_plan(rid)


@router.get("/assets", summary="The asset library: all pictures, charts and tables found in the sources, with the analyst's description and the curator's choice")
def assets(rid: str, request: Request):
    return orch(request).asset_library(rid)


class AssetPatch(BaseModel):
    user_choice: str | None = None
    section_key: str | None = None
    caption: str | None = None


@router.patch("/assets/{asset_id}", summary="Use this asset (user_choice=use), never use it (skip), or hand the decision back to the curator (null)")
def patch_asset(rid: str, asset_id: str, body: AssetPatch, request: Request):
    return orch(request).patch_asset(rid, asset_id, body.model_dump(exclude_unset=True))


@router.get("/assets/{asset_id}", summary="An image of the report (used by slides)")
def asset(rid: str, asset_id: str, request: Request):
    data, mime = orch(request).asset_bytes(rid, asset_id)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


@router.put("/deck/order")
def order(rid: str, body: OrderIn, request: Request):
    return {"sections": orch(request).reorder_slides(rid, body.sections)}


class ChoiceIn(BaseModel):
    choice: str | None = Field(default=None, pattern="^(information|decision)$")  # null: back to the automatic choice


@router.put("/deck/choice", summary="Which tick box of the template applies (Information or Decision); null lets the deck decide from the brief and the content")
def deck_choice(rid: str, body: ChoiceIn, request: Request):
    return orch(request).set_deck_choice(rid, body.choice)


@router.get("/deck/download", summary="The PowerPoint file of the draft as it is now. Downloading is recorded; there is no separate approval.")
def download(rid: str, request: Request):
    name, data = orch(request).deck_file(rid)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/deck/preview", summary="The deck as pictures of the finished file (exact view, made on the server); available is false where this cannot be made")
def deck_preview(rid: str, request: Request):
    return orch(request).deck_preview(rid)


@router.get("/deck/preview/{digest}/{n}.png", summary="One slide of the exact view")
def deck_preview_page(rid: str, digest: str, n: int, request: Request):
    return Response(orch(request).deck_preview_page(rid, digest, n), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/versions", summary="The versions of the draft: the current one and the earlier ones (download only)")
def versions(rid: str, request: Request):
    return orch(request).versions(rid)


@router.post("/versions", status_code=201, summary="Start the next version: the deck as it is now stays as a file of the version that ends, work goes on as the next version")
def start_version(rid: str, request: Request):
    return orch(request).start_version(rid)


@router.get("/versions/{no}/download", summary="The PowerPoint file of a version")
def version_download(rid: str, no: int, request: Request):
    name, data = orch(request).version_file(rid, no)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/deck/ask", summary="Ask AI: any request in plain words about one slide, one section or the whole deck. mode done (changed at once), job (several slides or new research: poll the job; its result is in progress.result) or none (a question back)")
def ask_ai(rid: str, body: AskIn, request: Request):
    return orch(request).ask_ai(rid, body.text, body.scope, body.slide_id, body.section_key)


@router.post("/deck/ask/undo", summary="Undo the last Ask AI change (slides, looks and order, or sections written again)")
def undo_ask(rid: str, request: Request):
    return orch(request).undo_ask_ai(rid)


# --- audit
@router.get("/events", summary="Decisions and state changes")
def events(rid: str, request: Request):
    return orch(request).events(rid)


@router.get("/agent-runs/summary", summary="Calls, tokens and time per agent, model vs. rules")
def agent_runs_summary(rid: str, request: Request):
    return orch(request).agent_summary(rid)


@router.get("/agent-runs", summary="Every agent call of this report (add io=true for inputs and outputs)")
def agent_runs(rid: str, request: Request, io: bool = Query(False)):
    return orch(request).agent_runs(rid, io)
