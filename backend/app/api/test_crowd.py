"""Test-crowd judging panel and 30-day Quarantine Bin API."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StrictBool
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.operator import Input, owner
from app.db.session import get_db
from app.services.quarantine_service import (
    QuarantineError,
    execute_quarantine_purge,
    list_quarantined,
    quarantine_clip,
    restore_quarantined_clip,
)
from app.services.test_crowd_personas import list_all_personas
from app.services.test_crowd_service import (
    PanelError,
    cast_human_panel_decision,
    evaluate_clip_panel,
    list_panel_sessions,
)

router = APIRouter(prefix="/api/v1/panel", tags=["Test Crowd & Quarantine"])

PlatformName = Literal[
    "YouTube Shorts",
    "Instagram Reels",
    "TikTok",
    "Facebook Reels",
    "X",
    "Threads",
]


@router.get("/personas")
def personas():
    return {"platforms": list_all_personas()}


@router.get("/sessions")
def sessions(
    platform: PlatformName | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
):
    workspace = owner(db)
    if not workspace:
        return {"sessions": [], "nominated_clip_ids": []}
    rows = list_panel_sessions(db, workspace, platform=platform, limit=limit)
    nominated = sorted({r["clip_asset_id"] for r in rows if r["vision_winner"]})
    return {"sessions": rows, "nominated_clip_ids": nominated}


class JudgeClipRequest(Input):
    platform: PlatformName
    nomination_threshold: float = Field(default=60.0, ge=60.0, le=100.0)
    min_avg_score: float = Field(default=65.0, ge=0.0, le=100.0)
    auto_quarantine: StrictBool = True
    use_ai: StrictBool | None = None
    engine: Literal["ollama","heuristic","openai"] | None = None


@router.post("/clips/{clip_id}/judge")
def judge_clip(clip_id: UUID, body: JudgeClipRequest, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = evaluate_clip_panel(
            db,
            workspace,
            str(clip_id),
            platform=body.platform,
            nomination_threshold=body.nomination_threshold,
            min_avg_score=body.min_avg_score,
            auto_quarantine=body.auto_quarantine,
            use_ai=body.use_ai,
            engine=body.engine,
        )
    except PanelError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


class HumanPanelVoteRequest(Input):
    vote: Literal["nominate", "pass"] | None = None
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    critique: str | None = Field(default=None, min_length=1, max_length=500)
    override_verdict: Literal["nominated", "quarantined"] | None = None
    override_reason: str | None = Field(default=None, min_length=1, max_length=500)


@router.post("/sessions/{session_id}/vote")
def human_panel_vote(session_id: UUID, body: HumanPanelVoteRequest, db: Session = Depends(get_db)):
    if body.vote is None and body.override_verdict is None:
        raise HTTPException(422, "Provide either a human judge vote or an override verdict.")
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = cast_human_panel_decision(
            db,
            workspace,
            str(session_id),
            vote=body.vote,
            score=body.score,
            critique=body.critique,
            override_verdict=body.override_verdict,
            override_reason=body.override_reason,
        )
    except (PanelError, QuarantineError) as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.get("/quarantine")
def quarantine_list(include_history: bool = False, db: Session = Depends(get_db)):
    workspace = owner(db)
    items = list_quarantined(db, workspace, include_history=include_history) if workspace else []
    active_count = sum(1 for item in items if item["status"] == "quarantined")
    total_bytes = sum(item["file_size_bytes"] for item in items if item["status"] == "quarantined")
    return {
        "retention_days": 30,
        "active_count": active_count,
        "quarantined_bytes": total_bytes,
        "items": items,
    }


class ManualQuarantineRequest(Input):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/quarantine/{clip_id:uuid}")
def manual_quarantine(clip_id: UUID, body: ManualQuarantineRequest, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = quarantine_clip(db, workspace, str(clip_id), reason=body.reason)
    except QuarantineError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.post("/quarantine/{clip_id}/restore")
def restore_from_quarantine(clip_id: UUID, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = restore_quarantined_clip(db, workspace, str(clip_id))
    except QuarantineError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


class QuarantinePurgeRequest(Input):
    dry_run: StrictBool = True


@router.post("/quarantine/purge")
def purge_expired_quarantine(body: QuarantinePurgeRequest, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    result = execute_quarantine_purge(db, workspace, dry_run=body.dry_run)
    db.commit()
    return result


@router.get("/shortlist")
def editorial_shortlist(platform: PlatformName, db: Session = Depends(get_db)):
    from app.services.editorial import shortlist
    workspace = owner(db)
    return {"destinations": shortlist(db, workspace, platform) if workspace else []}


class PauseRequest(Input):
    target: str
    paused: StrictBool


@router.get("/controls")
def controls():
    from app.services.worker_controls import TARGETS, paused
    return {target: paused(target) for target in TARGETS}


@router.post("/controls")
def update_control(body: PauseRequest):
    from app.services.worker_controls import set_paused
    try:
        set_paused(body.target, body.paused)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "Unable to update this worker control.") from exc
    return controls()
