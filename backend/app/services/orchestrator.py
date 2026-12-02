"""The orchestrator: owns the case state and decides what runs next. One checkpoint remains: the author approves the outline. After that the research,
the slides and every edit run in one draft that saves itself; downloading the file is recorded.
Plain Python, no agent framework. Agents are called only through `ctx.runner`, never by each other."""
from __future__ import annotations

from datetime import datetime

from ..core.parsers import SUPPORTED, kind_of
from ..core.storage import safe_name, sha256
from ..models import now, AgentRun, Asset, Calculation, Claim, Deck, Event, Evidence, FileRow, Flag, Job, Report, SectionDraft, Slide, Source
from . import frameplan
from . import slides as slides_service
from . import analyse, collect, feedback, generate, outline as outline_svc, versions
from .ctx import (Blocked, Context, NotFound, StateError, calc_payload, claim_payload, current_claims, draft_of, get_report, log_event, open_blockers, outline,
                  require_state, set_state, STAGE_OF)
from .jobs import Busy, Progress


class Orchestrator:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        ctx.jobs.on_cancel = self._after_cancel

    # ------------------------------------------------------------------ stopping a run
    def cancel(self, rid: str) -> dict:
        """The author stops the running step. Nothing already made is thrown away: a draft that exists stays as it was, a first run that was
        stopped puts the report back to the outline, where the author can change something and start again."""
        with self.ctx.db.session() as s:
            get_report(s, rid)
        j = self.ctx.jobs.cancel(rid)
        if not j:
            raise Blocked("nothing is running for this report")
        with self.ctx.db.session() as s:
            log_event(s, rid, "run_cancelled", job=j.kind)
        return self.case(rid)

    def _after_cancel(self, rid: str, kind: str) -> None:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            if s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).count():
                if r.state != "DECK_REVIEW":
                    log_event(s, rid, "state", **{"from": r.state, "to": "DECK_REVIEW", "why": "run cancelled"})
                    r.state, r.stage = "DECK_REVIEW", 2
            elif r.state in ("COLLECTING", "ANALYSING", "FINDINGS_REVIEW", "GENERATING"):
                log_event(s, rid, "state", **{"from": r.state, "to": "OUTLINE_REVIEW", "why": "run cancelled"})
                r.state, r.stage = "OUTLINE_REVIEW", STAGE_OF["OUTLINE_REVIEW"]

    # ------------------------------------------------------------------ the case itself
    def case(self, rid: str) -> dict:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            ver = r.version_no
            job = s.query(Job).filter_by(report_id=rid).order_by(Job.created_at.desc()).first()
            blockers = open_blockers(s, rid, ver)
            deck = s.query(Deck).filter_by(report_id=rid, version_no=ver).first()
            counts = {
                "files": s.query(FileRow).filter_by(report_id=rid).count(),
                "sources": s.query(Source).filter(Source.report_id == rid, Source.status == "parsed").count(),
                "evidence": s.query(Evidence).filter_by(report_id=rid, status="active").count(),
                "claims": s.query(Claim).filter(Claim.report_id == rid, Claim.version_no == ver, Claim.status != "rejected").count(),
                "approved_claims": s.query(Claim).filter_by(report_id=rid, version_no=ver, status="approved").count(),
                "slides": s.query(Slide).filter_by(report_id=rid, version_no=ver).count(),
            }
            return {"id": r.id, "title": r.title, "topic": r.topic, "description": r.description, "audience": r.audience or "", "decision_requested": r.decision_requested, "lang": r.lang, "links": r.links or [],
                    "use_web": r.use_web is not False, "web_enabled": self.ctx.settings.allow_web, "committee": r.committee, "date": r.date, "version": r.version, "version_no": ver, "state": r.state, "stage": r.stage, "counts": counts,
                    "open_blockers": len(blockers), "deck": {"version": deck.version_no, "slides": deck.slide_count, "changes": deck.changes} if deck else None,
                    "job": self._job_view(s, job) if job else None}

    def _job_view(self, s, j: Job) -> dict:
        """The job as the page sees it. `activity` is the proof of life: how many agent calls this job has made, how many tokens they used, and when the last one
        finished. `now` is the server clock, so the page can count the elapsed time without depending on the clock of the computer."""
        # most calls carry only the report id, so a job's calls are those made while it ran
        q = s.query(AgentRun.created_at, AgentRun.usage, AgentRun.model, AgentRun.mode, AgentRun.status).filter(AgentRun.report_id == j.report_id)
        rows = q.filter(AgentRun.created_at >= (j.started_at or j.created_at), AgentRun.created_at <= (j.finished_at or now())).all()
        activity = {"calls": len(rows), "errors": sum(1 for r in rows if r.status != "ok"), "last_call_at": max((r.created_at for r in rows), default=None),
                    "prompt_tokens": sum(int((r.usage or {}).get("prompt_tokens", 0) or 0) for r in rows),
                    "completion_tokens": sum(int((r.usage or {}).get("completion_tokens", 0) or 0) for r in rows),
                    "models": sorted({r.model for r in rows if r.model})}
        activity["by_model"], activity["by_step"] = self._usage_split(j, rows)
        if activity["last_call_at"]:
            activity["last_call_at"] = activity["last_call_at"].isoformat()
        return {"id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress, "error": j.error, "created_at": j.created_at.isoformat(),
                "started_at": j.started_at.isoformat() if j.started_at else None, "finished_at": j.finished_at.isoformat() if j.finished_at else None,
                "now": now().isoformat(), "activity": activity}

    @staticmethod
    def _usage_split(j: Job, rows) -> tuple[dict, dict]:
        """Which model did how much: per model, and per step of the run (a call belongs to the step that was running when it finished). The page shows it next to the time."""
        from datetime import datetime

        marks = []
        for k, at in (j.progress or {}).get("steps") or []:
            try:
                marks.append((datetime.fromisoformat(str(at).replace("Z", "")), k))
            except ValueError:
                continue
        by_model: dict = {}
        by_step: dict = {}
        for r in rows:
            u = r.usage or {}
            pt, ct = int(u.get("prompt_tokens", 0) or 0), int(u.get("completion_tokens", 0) or 0)
            name = r.model if (r.mode == "llm" and r.model) else None
            key = next((k for at, k in reversed(marks) if at <= r.created_at), marks[0][1] if marks else "")
            for bucket, k in ((by_model, name or "rules"), (by_step.setdefault(key, {}), name or "rules")):
                m = bucket.setdefault(k, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})
                m["calls"] += 1
                m["prompt_tokens"] += pt
                m["completion_tokens"] += ct
        return by_model, by_step


    def job(self, rid: str, job_id: str) -> dict:
        with self.ctx.db.session() as s:
            j = s.get(Job, job_id)
            if not j or j.report_id != rid:
                raise NotFound(job_id)
            return self._job_view(s, j)

    def set_case(self, rid: str, data: dict) -> dict:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            if r.state not in ("SETUP", "OUTLINE_REVIEW"):
                raise StateError("the brief can only be changed before the research starts")
            for k in ("topic", "description", "decision_requested", "lang", "title", "audience"):
                if data.get(k) is not None:
                    setattr(r, k, data[k])
            if data.get("links") is not None:
                r.links = [str(x)[:500] for x in data["links"]][:50]
            if data.get("use_web") is not None:
                r.use_web = bool(data["use_web"])
            if data.get("committee") is not None:
                r.committee = " ".join(str(data["committee"]).split())[:120]  # free text: the committee as the author names it
                r.committee_id = None
            elif data.get("committee_id"):
                from ..models import Committee
                c = s.get(Committee, data["committee_id"])
                if c:
                    r.committee_id, r.committee, r.date = c.id, c.name, c.date
            import re as _re
            if data.get("date") is not None and (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(data["date"]))):
                r.date = data["date"]  # the meeting date the author named wins over the committee's own
            log_event(s, rid, "brief_saved")
        return self.case(rid)

    # ------------------------------------------------------------------ files
    def add_file(self, rid: str, role: str, name: str, data: bytes) -> dict:
        if role not in ("template", "source", "prior_report"):
            raise ValueError("role must be template, source or prior_report")
        kind = kind_of(name)
        if role == "template" and kind not in ("pptx", "potx", "docx", "pdf", "md", "txt"):
            raise ValueError("the template must be a .pptx (it also gives the look of the slides), or a .docx, .pdf, .md or .txt (it gives the structure only)")
        if kind not in SUPPORTED and role != "template":
            raise ValueError(f"file type .{kind} is not supported (supported: {', '.join(sorted(SUPPORTED))})")
        if len(data) > self.ctx.settings.max_upload_mb * 1024 * 1024:
            raise ValueError(f"file larger than {self.ctx.settings.max_upload_mb} MB")
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            if r.state not in ("SETUP", "OUTLINE_REVIEW", "COLLECTING", "FEEDBACK", "DECK_REVIEW", "FINDINGS_REVIEW", "FINAL"):
                raise StateError("files can not be added now")
            from .ingest import preflight
            f = FileRow(report_id=rid, role=role, name=safe_name(name), kind=kind, key="", size=len(data), sha256=sha256(data),
                        info=preflight(name, data) if role != "template" else None)
            s.add(f)
            s.flush()
            f.key = self.ctx.store.put(f"reports/{rid}/files/{f.id}-{f.name}", data)
            log_event(s, rid, "file_added", name=f.name, role=role)
            return self._file_view(f)

    @staticmethod
    def _file_view(f: FileRow) -> dict:
        return {"id": f.id, "role": f.role, "name": f.name, "kind": f.kind, "size": f.size, "info": f.info}

    def files(self, rid: str) -> list[dict]:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            return [self._file_view(f) for f in s.query(FileRow).filter_by(report_id=rid).order_by(FileRow.created_at).all()]

    def delete_file(self, rid: str, fid: str) -> None:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "SETUP", "OUTLINE_REVIEW")
            f = s.get(FileRow, fid)
            if not f or f.report_id != rid:
                raise NotFound(fid)
            self.ctx.store.delete_prefix(f.key)
            s.delete(f)

    def sources(self, rid: str) -> list[dict]:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            return [{"id": x.id, "kind": x.kind, "title": x.title, "status": x.status, "relevance": x.relevance, "section_keys": x.section_keys, "reason": x.reason,
                     "chunks": x.chunk_count, "error": x.error, "duplicate_of": x.duplicate_of, "ref": x.ref if x.kind == "web" and x.ref.startswith("http") else None,
                     "info": x.info} for x in s.query(Source).filter_by(report_id=rid).order_by(Source.created_at).all()]

    # ------------------------------------------------------------------ checkpoint 1: outline
    def propose_outline(self, rid: str, instructions: str | None = None) -> dict:
        return outline_svc.propose_outline(self.ctx, rid, instructions)

    def not_a_place(self, rid: str, n: int, shape: int) -> dict:
        return frameplan.not_a_place(self.ctx, rid, n, shape)

    def outline_info(self, rid: str) -> dict:
        return outline_svc.outline_info(self.ctx, rid)

    def set_outline_notes(self, rid: str, text: str) -> dict:
        return outline_svc.set_outline_notes(self.ctx, rid, text)

    def get_outline(self, rid: str) -> list[dict]:
        return outline_svc.get_outline(self.ctx, rid)

    def update_outline(self, rid: str, sections: list[dict]) -> list[dict]:
        return outline_svc.update_outline(self.ctx, rid, sections)

    def interview(self, rid: str, text: str = "", done: bool = False) -> dict:
        return outline_svc.interview_turn(self.ctx, rid, text, done)

    def get_interview(self, rid: str) -> dict:
        return outline_svc.get_interview(self.ctx, rid)

    def approve_outline(self, rid: str) -> str:
        """The author approves the outline: research, analysis and the first draft of the slides are made in one run."""
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            if r.state not in ("OUTLINE_REVIEW", "COLLECTING", "ANALYSING"):
                raise StateError(f"the outline can not be approved in state {r.state}")
            if not outline(s, rid):
                raise Blocked("the outline has no sections")
            log_event(s, rid, "outline_approved", sections=len(outline(s, rid)))

        def job(prog: Progress) -> None:
            collect.run_collect(self.ctx, rid, prog)
            analyse.run_analyse(self.ctx, rid, prog)
            self._build(rid, prog)

        return self.ctx.jobs.submit(rid, "research", job)

    def _build(self, rid: str, prog: Progress, only: list[str] | None = None) -> None:
        """Findings that the verifier supports are taken in and the slides are written. No approval in between."""
        generate.auto_approve(self.ctx, rid, only=only)
        try:
            generate.run_generate(self.ctx, rid, prog, only=only)
        except Exception:
            feedback.recover_state(self.ctx, rid)
            raise

    def build_deck(self, rid: str) -> str:
        """Writes the slides again from what has been found (after a failed attempt, or when slides are missing)."""
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "FINDINGS_REVIEW", "DECK_REVIEW")
        return self.ctx.jobs.submit(rid, "generate", lambda prog: self._build(rid, prog, None))

    def rerun_research(self, rid: str, sections: list[str] | None = None) -> str:
        """Research and write one section (or all) again; the slides of those sections are replaced, the rest of the draft stays."""
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "FINDINGS_REVIEW", "DECK_REVIEW", "COLLECTING", "ANALYSING")
            log_event(s, rid, "rerun", sections=sections or "all")
            had_slides = s.query(Slide).filter_by(report_id=rid, version_no=r.version_no).count() > 0
        label = ", ".join(sections) if sections else "all"

        def job(prog: Progress) -> None:
            if had_slides:
                feedback.snapshot(self.ctx, rid, sections or [o["key"] for o in self.get_outline(rid)], f"research again: {label}"[:120])
            try:
                collect.run_collect(self.ctx, rid, prog, only=sections)
                analyse.run_analyse(self.ctx, rid, prog, only=sections)
                generate.auto_approve(self.ctx, rid, only=sections)
                generate.run_generate(self.ctx, rid, prog, only=sections)
            except Exception:
                feedback.recover_state(self.ctx, rid)
                raise

        return self.ctx.jobs.submit(rid, "research", job)

    # ------------------------------------------------------------------ material added after the first draft
    def material(self, rid: str) -> dict:
        from . import update
        with self.ctx.db.session() as s:
            get_report(s, rid)
        return {"pending": update.pending_files(self.ctx, rid), "updates": update.updates(self.ctx, rid)}

    def material_read(self, rid: str, links: list[str] | None = None) -> str:
        """Reads the files and links added since the draft and works out what they change. The draft is not touched."""
        from . import update
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "DECK_REVIEW")
            log_event(s, rid, "material_read_start", links=len(links or []))

        def job(prog: Progress) -> None:
            update.read_new(self.ctx, rid, prog, links)

        return self.ctx.jobs.submit(rid, "material", job)

    def material_apply(self, rid: str, uid: str, sections: list[str]) -> str:
        from . import update
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "DECK_REVIEW")
            if not any(u["id"] == uid for u in (r.material_updates or [])):
                raise NotFound(uid)

        def job(prog: Progress) -> None:
            update.apply(self.ctx, rid, prog, uid, sections)

        return self.ctx.jobs.submit(rid, "material", job)

    def material_dismiss(self, rid: str, uid: str) -> dict:
        from . import update
        with self.ctx.db.session() as s:
            get_report(s, rid)
        return update.dismiss(self.ctx, rid, uid)

    # ------------------------------------------------------------------ the evidence behind the slides
    def findings(self, rid: str) -> dict:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            ver = r.version_no
            ev = {e.id: e for e in s.query(Evidence).filter_by(report_id=rid).all()}
            srcs = {x.id: x for x in s.query(Source).filter_by(report_id=rid).all()}
            calcs = {c.id: c for c in s.query(Calculation).filter_by(report_id=rid, version_no=ver).all()}
            flags = s.query(Flag).filter_by(report_id=rid, version_no=ver).order_by(Flag.created_at).all()
            sections = []
            for o in outline(s, rid):
                d = draft_of(s, rid, o.key, ver)
                claims = []
                for c in current_claims(s, rid, ver, o.key):
                    claims.append({
                        "id": c.id, "text": c.text, "kind": c.kind, "status": c.status, "verdict": c.verdict, "issues": c.issues, "confidence": c.confidence, "user_edited": c.user_edited,
                        "evidence": [{"id": e.id, "statement": e.statement, "quote": e.quote, "locator": e.locator, "origin": e.origin, "value": e.value, "unit": e.unit,
                                      "source": ("Ihre Angabe" if e.origin == "user" else srcs[e.source_id].title if e.source_id in srcs else "")} for e in (ev.get(i) for i in c.evidence_ids) if e],
                        "calculations": [{"id": k.id, "label": k.label, "formula": k.formula, "value": k.value, "unit": k.unit} for k in (calcs.get(i) for i in c.calc_ids) if k]})
                sections.append({"key": o.key, "title": o.title, "headline": d.headline if d else "", "verified": d.verified if d else None, "open_points": d.open_points if d else [],
                                 "charts": d.charts if d else [], "claims": claims,
                                 "flags": [self._flag_view(f) for f in flags if f.section_key == o.key]})
            return {"version": r.version, "state": r.state, "sections": sections, "general_flags": [self._flag_view(f) for f in flags if not f.section_key],
                    "open_blockers": sum(1 for f in flags if f.status == "open" and f.severity == "blocker")}

    @staticmethod
    def _flag_view(f: Flag) -> dict:
        return {"id": f.id, "claim_id": f.claim_id, "section_key": f.section_key, "origin": f.origin, "kind": f.kind, "severity": f.severity, "text": f.text,
                "status": f.status, "resolution": f.resolution, "note": f.note}

    def update_claim(self, rid: str, claim_id: str, text: str | None = None, status: str | None = None) -> dict:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "FINDINGS_REVIEW", "DECK_REVIEW")
            c = s.get(Claim, claim_id)
            if not c or c.report_id != rid or c.version_no != r.version_no:
                raise NotFound(claim_id)
            if text is not None and text.strip() and text.strip() != c.text:
                c.text, c.user_edited, c.status = text.strip(), True, "draft"
                log_event(s, rid, "claim_edited", claim=claim_id)
                edited = True
            else:
                edited = False
            if status:
                if status not in ("approved", "rejected", "verified"):
                    raise ValueError("status must be approved, rejected or verified")
                if status == "approved" and c.status == "flagged" and not edited:
                    raise Blocked("resolve the verifier flag on this claim first")
                if status == "rejected":
                    c.status = "rejected"
                    for f in s.query(Flag).filter_by(report_id=rid, claim_id=claim_id, status="open").all():
                        f.status, f.resolution = "resolved", "rejected"
                    log_event(s, rid, "claim_rejected", claim=claim_id)
                elif not edited:
                    c.status = status
        result = analyse.reverify_claim(self.ctx, rid, claim_id) if edited else None  # an edited claim is verified again before it counts
        with self.ctx.db.session() as s:
            c = s.get(Claim, claim_id)
            if edited and status == "approved" and c.status == "verified":
                c.status = "approved"
            return {"id": c.id, "text": c.text, "status": c.status, "verdict": c.verdict, "issues": c.issues, "reverified": result}

    def resolve_flag(self, rid: str, flag_id: str, resolution: str, note: str | None = None) -> dict:
        if resolution not in ("accepted", "dismissed", "rejected"):
            raise ValueError("resolution must be accepted, dismissed or rejected")
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "FINDINGS_REVIEW", "DECK_REVIEW")
            f = s.get(Flag, flag_id)
            if not f or f.report_id != rid:
                raise NotFound(flag_id)
            if resolution == "rejected":
                if not f.claim_id:
                    raise ValueError("only a flag on a claim can be resolved by rejecting the claim")
                c = s.get(Claim, f.claim_id)
                c.status = "rejected"
            elif f.origin == "verifier" and f.claim_id and resolution == "accepted":
                c = s.get(Claim, f.claim_id)
                if c and c.status == "flagged":
                    c.status = "verified"
            f.status, f.resolution, f.note = "resolved", resolution, note
            log_event(s, rid, "flag_resolved", flag=flag_id, resolution=resolution, severity=f.severity, note=note)
            return self._flag_view(f)

    def include_claim(self, rid: str, claim_id: str) -> dict:
        """A finding the verifier left out is taken in: it becomes an approved claim and the slide editor works it into the section's last slide."""
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "DECK_REVIEW")
            c = s.get(Claim, claim_id)
            if not c or c.report_id != rid or c.version_no != r.version_no:
                raise NotFound(claim_id)
            if c.status not in ("flagged", "verified", "draft"):
                raise StateError("this finding is already part of the draft or was removed")
            c.status = "approved"
            for f in s.query(Flag).filter_by(report_id=rid, claim_id=claim_id, status="open").all():
                f.status, f.resolution, f.note = "resolved", "accepted", "taken in by the author"
            log_event(s, rid, "claim_included", claim=claim_id)
            text, key, lang = c.text, c.section_key, r.lang
            last = [x for x in slides_service.ordered(s, rid, r.version_no) if x.section_key == key and x.kind == "content"]
            target = last[-1].id if last else None
        if target is None:
            return {"mode": "job", "job_id": self.ctx.jobs.submit(rid, "generate", lambda prog: generate.run_generate(self.ctx, rid, prog, only=[key]))}
        instr = ("Nimm diese belegte Aussage auf der Folie auf: " if lang == "de" else "Work this verified finding into the slide: ") + text
        return feedback.slide_result(slides_service.revise_slide(self.ctx, rid, target, instr))

    # ------------------------------------------------------------------ the draft
    def deck(self, rid: str) -> dict:
        return slides_service.deck_view(self.ctx, rid)

    def update_slide(self, rid: str, slide_id: str, title: str | None = None, bullets: list[str] | None = None, spec: dict | None = None) -> dict:
        return slides_service.patch_slide(self.ctx, rid, slide_id, title=title, bullets=bullets, spec=spec)

    def revise_slide(self, rid: str, slide_id: str, instruction: str) -> dict:
        return slides_service.revise_slide(self.ctx, rid, slide_id, instruction)

    def undo_slide(self, rid: str, slide_id: str) -> dict:
        return slides_service.undo_slide(self.ctx, rid, slide_id)

    def add_slide(self, rid: str, after: str | None, layout: str) -> dict:
        return slides_service.add_slide(self.ctx, rid, after, layout)

    def delete_slide(self, rid: str, slide_id: str) -> None:
        slides_service.delete_slide(self.ctx, rid, slide_id)

    def move_slide(self, rid: str, slide_id: str, index: int) -> None:
        slides_service.move_slide(self.ctx, rid, slide_id, index)

    def reorder_slides(self, rid: str, section_order: list[str]) -> list[str]:
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            require_state(r, "DECK_REVIEW")
            rows = {o.key: o for o in outline(s, rid)}
            if set(section_order) != set(rows):
                raise ValueError("send every section key exactly once")
            for i, k in enumerate(section_order):
                rows[k].position = i
            log_event(s, rid, "reordered", order=section_order)
        generate.build_deck_file(self.ctx, rid)
        return section_order

    def set_deck_choice(self, rid: str, choice: str | None) -> dict:
        r = slides_service.set_choice(self.ctx, rid, choice)
        generate.build_deck_file(self.ctx, rid)
        return r

    def deck_preview(self, rid: str) -> dict:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            if not s.query(Deck).filter_by(report_id=rid, version_no=get_report(s, rid).version_no).first():
                raise NotFound("no deck yet")
        return slides_service.deck_preview(self.ctx, rid)

    def deck_preview_page(self, rid: str, digest: str, n: int) -> bytes:
        return slides_service.deck_preview_page(self.ctx, rid, digest, n)

    def deck_file(self, rid: str) -> tuple[str, bytes]:
        """The PowerPoint file is built from the slides as they are now (short sections share a page, see core/slides/pack.py)."""
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            d = s.query(Deck).filter_by(report_id=rid, version_no=r.version_no).first()
            if not d:
                raise NotFound("no deck yet")
            name = f"{safe_name(r.title)[:60]}_{r.version}.pptx"
        generate.build_deck_file(self.ctx, rid)
        with self.ctx.db.session() as s:
            r = get_report(s, rid)
            d = s.query(Deck).filter_by(report_id=rid, version_no=r.version_no).first()
            key = d.key
            r.status = "Presented"
            log_event(s, rid, "deck_exported", version=r.version, slides=d.slide_count)  # the downloaded state is the final version: no separate approval
        return name, self.ctx.store.get(key)

    def versions(self, rid: str) -> dict:
        return versions.list_versions(self.ctx, rid)

    def start_version(self, rid: str) -> dict:
        return versions.start_new_version(self.ctx, rid)

    def version_file(self, rid: str, no: int) -> tuple[str, bytes]:
        return versions.version_file(self.ctx, rid, no)

    def ask_ai(self, rid: str, text: str, scope: str, slide_id: str | None = None, section_key: str | None = None) -> dict:
        return feedback.ask(self.ctx, rid, text, scope, slide_id, section_key)

    def undo_ask_ai(self, rid: str) -> dict:
        return feedback.undo_ask(self.ctx, rid)

    # ------------------------------------------------------------------ audit
    def events(self, rid: str) -> list[dict]:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            return [{"kind": e.kind, "payload": e.payload, "at": e.created_at.isoformat()} for e in s.query(Event).filter_by(report_id=rid).order_by(Event.created_at, Event.id).all()]

    def analysis_brief(self, rid: str) -> dict:
        with self.ctx.db.session() as s:
            return {"brief": get_report(s, rid).analysis_brief, "quality": {d.section_key: d.quality for d in s.query(SectionDraft).filter_by(report_id=rid, version_no=get_report(s, rid).version_no).all()}}

    def research_plan(self, rid: str) -> dict:
        """What the research planner decided per round (strategy, needs, queries) and what each round found; web problems as notes."""
        with self.ctx.db.session() as s:
            get_report(s, rid)
            rows = s.query(Event).filter(Event.report_id == rid, Event.kind.in_(["research_plan", "web_search_note"])).order_by(Event.created_at, Event.id).all()
            return {"rounds": [e.payload for e in rows if e.kind == "research_plan"], "web_notes": [e.payload.get("note") for e in rows if e.kind == "web_search_note"][-3:]}

    def asset_library(self, rid: str) -> list[dict]:
        from . import assets as assets_svc
        with self.ctx.db.session() as s:
            get_report(s, rid)
        return assets_svc.library(self.ctx, rid)

    def patch_asset(self, rid: str, aid: str, data: dict) -> dict:
        from . import assets as assets_svc
        with self.ctx.db.session() as s:
            get_report(s, rid)
        return assets_svc.patch(self.ctx, rid, aid, data)

    def asset_bytes(self, rid: str, asset_id: str) -> tuple[bytes, str]:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            a = s.get(Asset, asset_id)
            if not a or a.report_id != rid or not a.key:
                raise NotFound(asset_id)
            data = self.ctx.store.get(a.key)
        mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg" if data[:3] == b"\xff\xd8\xff" else "image/gif" if data[:3] == b"GIF" else "image/webp" if data[8:12] == b"WEBP" else "application/octet-stream"
        return data, mime

    def agent_runs(self, rid: str, with_io: bool = False) -> list[dict]:
        with self.ctx.db.session() as s:
            get_report(s, rid)
            rows = s.query(AgentRun).filter_by(report_id=rid).order_by(AgentRun.created_at, AgentRun.id).all()
            return [{"id": a.id, "agent": a.agent_id, "mode": a.mode, "model": a.model, "status": a.status, "error": a.error, "note": a.note, "duration_ms": a.duration_ms, "usage": a.usage,
                     "at": a.created_at.isoformat(), **({"input": a.input, "output": a.output} if with_io else {})} for a in rows]

    def agent_summary(self, rid: str) -> dict:
        """The audit view: calls, tokens and time per agent, per model and per step, and which calls ran on a model and which on the rules version.
        A call that fell back to the rules after a model failure is counted separately from a call that was meant to run on rules."""
        with self.ctx.db.session() as s:
            get_report(s, rid)
            rows = s.query(AgentRun).with_entities(AgentRun.id, AgentRun.agent_id, AgentRun.job_id, AgentRun.mode, AgentRun.model, AgentRun.status, AgentRun.note, AgentRun.duration_ms,
                                                   AgentRun.usage, AgentRun.created_at).filter_by(report_id=rid).order_by(AgentRun.created_at, AgentRun.id).all()
            jobs = [(j.id, j.kind, j.started_at or j.created_at, j.finished_at or now()) for j in s.query(Job).filter_by(report_id=rid).order_by(Job.created_at).all()]
            kinds = {j[0]: j[1] for j in jobs}

        def job_of(a):  # the job that was running when the call finished (calls from the editor outside a job belong to none)
            return a.job_id if a.job_id in kinds else next((j[0] for j in jobs if j[2] <= a.created_at <= j[3]), None)

        def pt(a): return int((a.usage or {}).get("prompt_tokens", 0) or 0)
        def ct(a): return int((a.usage or {}).get("completion_tokens", 0) or 0)
        def fell_back(a): return a.mode != "llm" and a.status == "ok" and bool(a.note) and a.note.startswith(("model not used", "model temporarily skipped"))

        def bucket(d, key, a, extra=None):
            p = d.setdefault(key, {"calls": 0, "errors": 0, "fallbacks": 0, "prompt_tokens": 0, "completion_tokens": 0, "duration_ms": 0, "agents": set(), **(extra or {})})
            p["calls"] += 1
            p["errors"] += a.status != "ok"
            p["fallbacks"] += fell_back(a)
            p["prompt_tokens"] += pt(a)
            p["completion_tokens"] += ct(a)
            p["duration_ms"] += a.duration_ms or 0
            p["agents"].add(a.agent_id)
            return p

        per, models, steps = {}, {}, {}
        for a in rows:
            p = bucket(per, a.agent_id, a, {"agent": a.agent_id, "llm": 0, "rules": 0, "models": set(), "model_calls": {}})
            if a.status == "ok":
                p["llm" if a.mode == "llm" else "rules"] += 1
            if a.model:
                p["models"].add(a.model)
                p["model_calls"][a.model] = p["model_calls"].get(a.model, 0) + 1
            # one row per model: calls that ran on the rules version have no model and are listed under "rules"
            m = bucket(models, a.model if (a.mode == "llm" and a.model) else "", a, {"model": a.model if (a.mode == "llm" and a.model) else None})
            m["max_ms"] = max(m.get("max_ms", 0), a.duration_ms or 0)
            jid = job_of(a)
            bucket(steps, jid or "", a, {"job_id": jid, "kind": kinds.get(jid, "other"), "first": a.created_at, "last": a.created_at, "models": set()})
            st = steps[jid or ""]
            st["last"] = max(st["last"], a.created_at)
            if a.model:
                st["models"].add(a.model)

        def out(d, sort):
            return sorted(({**p, "agents": sorted(p["agents"]), **({"models": sorted(p["models"])} if "models" in p else {}),
                            **({"first": p["first"].isoformat(), "last": p["last"].isoformat()} if "first" in p else {})} for p in d.values()), key=sort)

        agents = out(per, lambda p: -p["duration_ms"])
        by_model = out(models, lambda p: (p["model"] is None, -(p["prompt_tokens"] + p["completion_tokens"])))
        for m in by_model:
            m["avg_ms"] = round(m["duration_ms"] / m["calls"]) if m["calls"] else 0
            m["share"] = round((m["prompt_tokens"] + m["completion_tokens"]) / max(1, sum(x["prompt_tokens"] + x["completion_tokens"] for x in by_model)), 3)
        by_step = out(steps, lambda p: p["first"])
        tot = {"calls": len(rows), "llm": sum(p["llm"] for p in agents), "rules": sum(p["rules"] for p in agents), "errors": sum(p["errors"] for p in agents),
               "fallbacks": sum(p["fallbacks"] for p in agents), "prompt_tokens": sum(p["prompt_tokens"] for p in agents),
               "completion_tokens": sum(p["completion_tokens"] for p in agents), "duration_ms": sum(p["duration_ms"] for p in agents)}
        return {"total": tot, "agents": agents, "models": by_model, "steps": by_step}

    def purge(self, rid: str) -> None:
        """Called when a report is deleted: its files and its audit trail go with it."""
        self.ctx.store.delete_prefix(f"reports/{rid}")
        with self.ctx.db.session() as s:
            s.query(AgentRun).filter_by(report_id=rid).delete()
