"""Local owner controls for the default workspace. No provider writes."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import (
    AutopilotPolicy, AutopilotRetry, ClipAsset, ClipAutopilot,
    ContentRightsEvidenceRecord, Video, Workspace,
)
from app.services.autopilot_config import (
    deserialize_autopilot_configuration,
)
from app.services.review_policy import effective_policy, paused_policy
from app.models import ContentProfile
from app.services.autopilot_eligibility_service import evaluate_autopilot_eligibility
from app.services.autopilot_hold_service import apply_clip_hold, AutopilotHoldError
from app.services.autopilot_readiness_service import evaluate_database_readiness
from app.services.clip_library_service import clip_query
from app.services.content_rights_verification_service import verify_content_rights
from app.services.profile_context import resolve_active_workspace
from app.services.video_service import DEFAULT_WORKSPACE_SLUG, get_default_workspace

router = APIRouter(prefix="/api/v1/operator", tags=["Operator"])


def owner(db):
    ws = resolve_active_workspace(db, create_default=False)
    return ws.id if ws is not None else None


def active_policy(db, workspace):
    return db.scalar(select(AutopilotPolicy).where(
        AutopilotPolicy.workspace_id == workspace, AutopilotPolicy.is_active.is_(True)
    ))


def utc(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PolicyChange(Input):
    enabled: StrictBool
    expected_updated_at: str | None


@router.put("/policy")
def set_policy(change: PolicyChange, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = get_default_workspace(db)
    policy = active_policy(db, workspace.id)
    if policy is None:
        if change.expected_updated_at is not None or change.enabled:
            raise HTTPException(409, "Create a paused policy before enabling it.")
        version = db.scalar(select(func.max(AutopilotPolicy.version)).where(
            AutopilotPolicy.workspace_id == workspace.id))
        policy = AutopilotPolicy(workspace_id=workspace.id, version=(version or 0) + 1,
                                 configuration=paused_policy(db, workspace.id))
        db.add(policy)
    elif change.enabled and utc(policy.updated_at) != change.expected_updated_at:
        raise HTTPException(409, "Policy changed. Refresh before resuming.")
    config = {**policy.configuration, "enabled": change.enabled}
    try:
        deserialize_autopilot_configuration(config)
    except ValueError as exc:
        raise HTTPException(409, "Invalid stored policy. Automation must stay off.") from exc
    policy.configuration = config
    db.commit()
    return {"enabled": change.enabled, "publishing_authorized": False}


@router.get("/autopilot")
def dashboard(page: int = Query(1, ge=1), db: Session = Depends(get_db)):
    workspace = owner(db)
    policy = active_policy(db, workspace)
    query = (clip_query().add_columns(ClipAutopilot)
             .outerjoin(ClipAutopilot, ClipAutopilot.clip_asset_id == ClipAsset.id)
             .where(Video.workspace_id == workspace))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.execute(query.order_by(ClipAsset.created_at.desc(), ClipAsset.id)
                      .offset((page - 1) * 20).limit(20)).all()
    retries = db.scalars(select(AutopilotRetry).where(
        AutopilotRetry.clip_asset_id.in_([row[0].id for row in rows]),
        AutopilotRetry.policy_id == (policy.id if policy else None),
    )).all()
    return {
        "policy": None if not policy else {
            "version": policy.version, "updated_at": utc(policy.updated_at),
            "configuration": effective_policy(db, policy).to_dict(),
        },
        "total": total, "page": page, "publishing_authorized": False,
        "clips": [{
            "id": clip.id, "title": clip.title, "review": clip.review_status,
            "state": lifecycle.state if lifecycle else "not_enrolled",
            "deadline": utc(lifecycle.review_deadline_at) if lifecycle else None,
            "held": bool(lifecycle and lifecycle.human_hold_active),
            "hold_reason": lifecycle.hold_reason if lifecycle else None,
            "retries": [{"action": r.action, "outcome": r.last_outcome,
                         "failures": r.consecutive_failures, "next": utc(r.next_retry_at)}
                        for r in retries if r.clip_asset_id == clip.id],
        } for clip, _, _, _, lifecycle in rows],
    }


class Intervention(Input):
    action: Literal["hold", "release"]
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/clips/{clip_id}/intervention")
def intervene(clip_id: UUID, change: Intervention, db: Session = Depends(get_db)):
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    db.rollback()  # Hold service owns its BEGIN IMMEDIATE transaction.
    try:
        return apply_clip_hold(db, workspace_id=workspace, clip_asset_id=str(clip_id),
                               action=change.action, reason=change.reason)
    except AutopilotHoldError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/clips/{clip_id}/dry-run")
def preview(clip_id: UUID, db: Session = Depends(get_db)):
    workspace = owner(db)
    clip = db.execute(clip_query().where(
        Video.workspace_id == workspace, ClipAsset.id == str(clip_id))).first()
    if not clip:
        raise HTTPException(404, "Clip not found.")
    identity = dict(workspace_id=workspace, clip_asset_id=str(clip_id))
    eligibility = evaluate_autopilot_eligibility(db, **identity)
    readiness = evaluate_database_readiness(db, **identity)
    return {"eligibility": eligibility.to_dict(), "handoff": readiness.to_dict(),
            "publishing_authorized": False}


def source(db, video_id):
    video = db.scalar(select(Video).where(Video.workspace_id == owner(db), Video.id == str(video_id)))
    if not video:
        raise HTTPException(404, "Source not found.")
    return video


class Evidence(Input):
    basis: Literal["owned", "licensed", "creator_permission", "public_domain"]
    evidence_reference: str = Field(min_length=1, max_length=2000)
    verified_by: str = Field(min_length=1, max_length=200)
    editing_allowed: StrictBool
    redistribution_allowed: StrictBool
    commercial_use_allowed: StrictBool
    expires_at: AwareDatetime | None = None
    expected_id: UUID | None


class Revocation(Input):
    reason: str = Field(min_length=1, max_length=2000)
    expected_id: UUID


@router.get("/videos/{video_id}/rights")
def rights(video_id: UUID, db: Session = Depends(get_db)):
    video = source(db, video_id)
    return verify_content_rights(db, workspace_id=video.workspace_id, video_id=video.id).to_dict()


@router.post("/videos/{video_id}/rights")
def save_rights(video_id: UUID, change: Evidence | Revocation, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    video = source(db, video_id)
    record = db.scalar(select(ContentRightsEvidenceRecord).where(
        ContentRightsEvidenceRecord.video_id == video.id
    ).order_by(ContentRightsEvidenceRecord.created_at.desc(), ContentRightsEvidenceRecord.id.desc()))
    if ((record and record.workspace_id != video.workspace_id)
            or (record.id if record else None) != (str(change.expected_id) if change.expected_id else None)):
        raise HTTPException(409, "Rights evidence changed. Refresh and review it.")
    now = datetime.now(timezone.utc)
    if isinstance(change, Revocation):
        if record.revoked:
            raise HTTPException(409, "Evidence already revoked.")
        record.revoked, record.revoked_at, record.revocation_reason = True, now, change.reason
    else:
        expiry = change.expires_at.astimezone(timezone.utc) if change.expires_at else None
        if expiry and expiry <= now:
            raise HTTPException(422, "Expiration must be in the future.")
        db.add(ContentRightsEvidenceRecord(
            workspace_id=video.workspace_id, video_id=video.id, verified_at=now,
            created_at=now, expires_at=expiry, **change.model_dump(exclude={"expected_id", "expires_at"})
        ))
    db.commit()
    return rights(video_id, db)


class ReviewSettings(Input):
    expected_updated_at: str
    human_review_required: StrictBool
    adaptive_review_enabled: StrictBool
    automatic_queue_handoff_enabled: StrictBool
    exceptional_review_minutes: int = Field(strict=True, ge=1, le=180)
    high_review_minutes: int = Field(strict=True, ge=1, le=180)
    standard_review_minutes: int = Field(strict=True, ge=1, le=180)
    maximum_review_minutes: int = Field(strict=True, ge=1, le=180)


@router.put("/policy/review")
def update_review(body: ReviewSettings, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    policy = active_policy(db, owner(db))
    if not policy or utc(policy.updated_at) != body.expected_updated_at:
        raise HTTPException(409, "Policy changed. Refresh before editing.")
    if policy.configuration.get("enabled") is not False:
        raise HTTPException(409, "Pause automation before editing the review policy.")
    config = dict(policy.configuration)
    config.update(human_review_required=body.human_review_required,
                  automatic_approval_enabled=not body.human_review_required,
                  automatic_queue_handoff_enabled=body.automatic_queue_handoff_enabled,
                  adaptive_review_enabled=body.adaptive_review_enabled)
    config["review"] = {**config["review"], **{
        key: value for key, value in body.model_dump().items() if key.endswith("_minutes")}}
    try:
        deserialize_autopilot_configuration(config)
    except ValueError as exc:
        raise HTTPException(422, "Review windows must increase from exceptional to maximum.") from exc
    profile = db.get(ContentProfile, policy.workspace_id)
    if profile and profile.review_mode == "human_review" and not body.human_review_required:
        raise HTTPException(409, "Switch the profile to Hybrid review before allowing automatic approval.")
    if profile and body.human_review_required:
        profile.review_mode = "human_review"
    policy.configuration = config
    db.commit()
    return {"enabled": False, "publishing_authorized": False}


class AutopilotRunBody(Input):
    dry_run: StrictBool = True
    limit: int = Field(default=20, ge=1, le=50, strict=True)


@router.post("/autopilot/run")
def trigger_autopilot_cycle(body: AutopilotRunBody, db: Session = Depends(get_db)):
    from sqlalchemy.orm import sessionmaker
    from app.services.autopilot_cycle_service import run_profile_cycle

    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    factory = sessionmaker(db.get_bind(), autoflush=False)
    return run_profile_cycle(factory, workspace, limit=body.limit, dry_run=body.dry_run)
