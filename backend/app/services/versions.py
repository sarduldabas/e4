"""Versions of the draft. A new version keeps the deck as it is now (its PowerPoint file, for download) and carries on working on the same material as the next version.

The working data (claims, calculations, section drafts, flags, slides, feedback) belongs to the current version only; starting a new version moves it on (same rows, next number),
so nothing is copied and nothing can point to a copy. What stays behind is the finished file of every earlier version and a line in the log.
"""
from __future__ import annotations

from ..core.storage import safe_name
from ..models import Calculation, Claim, Deck, DeckSnapshot, Feedback, Flag, SectionDraft, Slide
from . import slides as slides_service
from .ctx import Context, NotFound, StateError, get_report, log_event, require_state

MOVED = (Claim, Calculation, SectionDraft, Flag, Slide, Feedback)  # what belongs to the current version


def _fmt(dt) -> str:
    return dt.strftime("%d.%m.%Y, %H:%M") if dt else ""


def list_versions(ctx: Context, rid: str) -> dict:
    """Newest first: the current version (editable) and the earlier ones (download only)."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        decks = {d.version_no: d for d in s.query(Deck).filter_by(report_id=rid).all()}
        nums = sorted(set(decks) | {r.version_no}, reverse=True)
        items = []
        for n in nums:
            d = decks.get(n)
            items.append({"no": n, "label": f"v{n}", "current": n == r.version_no, "slides": d.slide_count if d else 0, "created": _fmt(d.created_at) if d else "", "file": bool(d)})
        return {"current": r.version_no, "versions": items, "can_start": r.state == "DECK_REVIEW"}


def start_new_version(ctx: Context, rid: str) -> dict:
    with ctx.db.session() as s:
        r = get_report(s, rid)
        require_state(r, "DECK_REVIEW")
    if ctx.jobs.active(rid):
        raise StateError("another step is still running for this report")
    slides_service.build_deck_file(ctx, rid)  # the file of the version that is closed is exactly the deck as it is now
    with ctx.db.session() as s:
        r = get_report(s, rid)
        old, new = r.version_no, r.version_no + 1
        for m in MOVED:
            s.query(m).filter(m.report_id == rid, m.version_no == old).update({"version_no": new}, synchronize_session=False)
        s.query(DeckSnapshot).filter_by(report_id=rid).delete(synchronize_session=False)  # an undo can not reach back into the closed version
        r.version, r.version_no = f"v{new}", new
        r.status = "Draft"
        log_event(s, rid, "version_started", **{"from": f"v{old}", "to": f"v{new}"})
    slides_service.build_deck_file(ctx, rid)  # the deck of the new version (same slides)
    return list_versions(ctx, rid)


def version_file(ctx: Context, rid: str, no: int) -> tuple[str, bytes]:
    """The PowerPoint file of a version (an earlier one as it was when it was closed)."""
    with ctx.db.session() as s:
        r = get_report(s, rid)
        d = s.query(Deck).filter_by(report_id=rid, version_no=no).first()
        if not d:
            raise NotFound(f"v{no}")
        key, title = d.key, r.title
    return f"{safe_name(title)[:60]}_v{no}.pptx", ctx.store.get(key)
