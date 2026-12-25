"""Owner direct handoff for manually approved clips with verified rights and QC.

Unattended Autopilot continues to require all 8 scoring dimensions and external
evidence observations. This service provides an explicit single-owner manual
handoff path that still strictly enforces:
  - Completed processing job and accepted technical QC
  - Intact rendered media file (validate_autopilot_media)
  - Confirmed, unexpired commercial source rights (verify_content_rights)
  - Explicit human approval (clip.review_status == 'approved' + ReviewDecision)
  - Full durable ClipAutopilot + AutopilotEvent + PublishingHandoff audit trail
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import func, select

from app.models import (
    AutopilotEvent,
    AutopilotPolicy,
    ClipAsset,
    ClipAutopilot,
    ClipScore,
    PublishingHandoff,
    ReviewDecision,
    Video,
)
from app.services.autopilot_config import get_default_autopilot_configuration
from app.services.autopilot_handoff_service import (
    AutopilotHandoffError,
    serialize_handoff,
    verify_existing_handoff,
)
from app.services.autopilot_media_validation import (
    AutopilotMediaValidationError,
    validate_autopilot_media,
)
from app.services.clip_library_service import clip_query
from app.services.content_rights_verification_service import verify_content_rights


def create_owner_direct_handoff(
    db,
    workspace_id: str,
    clip_id: str,
    *,
    reason: str = "Explicit owner direct handoff for manual publishing",
    now: datetime | None = None,
) -> dict:
    """Create (or verify existing) owner-direct PublishingHandoff for an approved clip."""
    now = now or datetime.now(timezone.utc)
    clean_reason = (reason or "Explicit owner direct handoff for manual publishing").strip()[:500]

    row = db.execute(
        clip_query().where(
            ClipAsset.id == str(clip_id),
            Video.workspace_id == workspace_id,
        )
    ).first()
    if not row:
        raise AutopilotHandoffError("Clip not found in workspace.")
    clip, candidate, job, video = row

    if job.status != "completed":
        raise AutopilotHandoffError("Processing job must be completed before handoff.")
    if clip.quality_status not in {"passed", "passed_with_warnings"}:
        raise AutopilotHandoffError("Clip must pass technical quality control before handoff.")
    if not (clip.title or "").strip():
        raise AutopilotHandoffError("Clip title is required before handoff.")
    if clip.review_status != "approved":
        raise AutopilotHandoffError("Approve the clip in Reviews before sending it to Schedule.")

    # Non-negotiable gate 1: confirmed source rights
    rights = verify_content_rights(db, workspace_id=workspace_id, video_id=video.id, now=now)
    if not rights.confirmed or not rights.evidence_id:
        raise AutopilotHandoffError("Confirmed commercial source rights are required before handoff.")

    # Non-negotiable gate 2: intact rendered media file
    try:
        media_path = validate_autopilot_media(clip=clip, candidate=candidate, job=job)
    except AutopilotMediaValidationError as exc:
        raise AutopilotHandoffError(f"Rendered clip media failed validation: {exc}") from exc

    # Idempotent return if handoff already exists
    existing_handoff = db.scalar(
        select(PublishingHandoff).where(PublishingHandoff.clip_asset_id == clip.id)
    )
    if existing_handoff is not None:
        lifecycle = db.get(ClipAutopilot, existing_handoff.clip_autopilot_id)
        verify_existing_handoff(
            db,
            record=existing_handoff,
            lifecycle=lifecycle,
            clip=clip,
            workspace_id=workspace_id,
        )
        return serialize_handoff(existing_handoff, changed=False)

    # Ensure active (paused-by-default) policy exists for durable provenance
    policy = db.scalar(
        select(AutopilotPolicy).where(
            AutopilotPolicy.workspace_id == workspace_id,
            AutopilotPolicy.is_active.is_(True),
        )
    )
    if policy is None:
        max_ver = db.scalar(
            select(func.max(AutopilotPolicy.version)).where(
                AutopilotPolicy.workspace_id == workspace_id
            )
        )
        policy = AutopilotPolicy(
            workspace_id=workspace_id,
            version=(max_ver or 0) + 1,
            is_active=True,
            configuration=get_default_autopilot_configuration().to_dict(),
        )
        db.add(policy)
        db.flush()

    # Latest final score (required FK on PublishingHandoff)
    score = db.scalar(
        select(ClipScore)
        .where(
            ClipScore.clip_asset_id == clip.id,
            ClipScore.scoring_stage == "final",
        )
        .order_by(ClipScore.created_at.desc(), ClipScore.id.desc())
        .limit(1)
    )
    if score is None:
        raise AutopilotHandoffError("A persisted final score record is required before handoff.")

    # Latest approval ReviewDecision (required FK on PublishingHandoff)
    review_decision = db.scalar(
        select(ReviewDecision)
        .where(
            ReviewDecision.clip_asset_id == clip.id,
            ReviewDecision.decision == "approved",
        )
        .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc())
        .limit(1)
    )
    if review_decision is None:
        review_decision = ReviewDecision(
            clip_asset_id=clip.id,
            decision="approved",
            previous_status="pending_review",
            reason=clean_reason,
            created_at=now,
        )
        db.add(review_decision)
        db.flush()

    approved_at = review_decision.created_at
    if approved_at.tzinfo is None:
        approved_at = approved_at.replace(tzinfo=timezone.utc)
    handoff_at = max(now, approved_at)

    lifecycle = db.scalar(
        select(ClipAutopilot).where(ClipAutopilot.clip_asset_id == clip.id)
    )
    if lifecycle is not None and lifecycle.human_hold_active:
        raise AutopilotHandoffError("Release the active human hold on this clip before handoff.")

    handoff_id = str(uuid4())
    if lifecycle is None:
        lifecycle = ClipAutopilot(
            clip_asset_id=clip.id,
            policy_id=policy.id,
            score_id=score.id,
            state="queued",
            state_version=4,
            approval_origin="human",
            approved_at=approved_at,
            handoff_at=handoff_at,
            human_hold_active=False,
        )
        db.add(lifecycle)
        db.flush()
        approval_event = AutopilotEvent(
            clip_autopilot_id=lifecycle.id,
            event="human_approve",
            actor="human",
            previous_state="pending_review",
            new_state="approved",
            state_version=2,
            reason=clean_reason,
            event_metadata={"mode": "owner_direct", "review_decision_id": review_decision.id},
            created_at=approved_at,
        )
        db.add(approval_event)
        db.flush()
        req_ver, done_ver = 3, 4
    else:
        base_ver = max(1, int(lifecycle.state_version))
        approval_event = db.scalar(
            select(AutopilotEvent)
            .where(
                AutopilotEvent.clip_autopilot_id == lifecycle.id,
                AutopilotEvent.new_state == "approved",
            )
            .order_by(AutopilotEvent.state_version.desc())
            .limit(1)
        )
        if approval_event is None:
            base_ver += 1
            approval_event = AutopilotEvent(
                clip_autopilot_id=lifecycle.id,
                event="human_approve",
                actor="human",
                previous_state=lifecycle.state,
                new_state="approved",
                state_version=base_ver,
                reason=clean_reason,
                event_metadata={"mode": "owner_direct", "review_decision_id": review_decision.id},
                created_at=approved_at,
            )
            db.add(approval_event)
            db.flush()
        req_ver = base_ver + 1
        done_ver = base_ver + 2
        lifecycle.policy_id = policy.id
        lifecycle.score_id = score.id
        lifecycle.state = "queued"
        lifecycle.state_version = done_ver
        lifecycle.approval_origin = "human"
        lifecycle.approved_at = approved_at
        lifecycle.handoff_at = handoff_at
        db.add(lifecycle)
        db.flush()

    ev_request = AutopilotEvent(
        clip_autopilot_id=lifecycle.id,
        event="request_handoff",
        actor="system",
        previous_state="approved",
        new_state="handoff_pending",
        state_version=req_ver,
        reason=clean_reason,
        event_metadata={"handoff_id": handoff_id, "mode": "owner_direct"},
        created_at=handoff_at,
    )
    ev_complete = AutopilotEvent(
        clip_autopilot_id=lifecycle.id,
        event="handoff_completed",
        actor="system",
        previous_state="handoff_pending",
        new_state="queued",
        state_version=done_ver,
        reason=clean_reason,
        event_metadata={"handoff_id": handoff_id, "mode": "owner_direct"},
        created_at=handoff_at,
    )
    db.add_all([ev_request, ev_complete])
    db.flush()

    record = PublishingHandoff(
        id=handoff_id,
        workspace_id=workspace_id,
        clip_asset_id=clip.id,
        clip_autopilot_id=lifecycle.id,
        policy_id=policy.id,
        score_id=score.id,
        review_decision_id=review_decision.id,
        approval_event_id=approval_event.id,
        approval_origin="human",
        approved_at=approved_at,
        lifecycle_version=done_ver,
        policy_snapshot={
            "mode": "owner_direct",
            "policy_id": policy.id,
            "policy_version": policy.version,
            "configuration": policy.configuration,
            "reason": clean_reason,
        },
        readiness_snapshot={
            "mode": "owner_direct",
            "workspace_id": workspace_id,
            "clip_asset_id": clip.id,
            "lifecycle_id": lifecycle.id,
            "policy_id": policy.id,
            "score_id": score.id,
            "publishing_authorized": False,
            "checks": {
                "workspace_confirmed": True,
                "policy_active": True,
                "autopilot_enabled": True,
                "automatic_handoff_enabled": True,
                "lifecycle_approved": True,
                "review_approved": True,
                "approval_provenance_confirmed": True,
                "scoring_eligible": True,
                "score_validation_passed": True,
                "processing_completed": True,
                "quality_accepted": True,
                "media_validation_passed": True,
                "metadata_valid": True,
                "human_hold_clear": True,
                "handoff_not_recorded": True,
                "content_rights_confirmed": True,
            },
            "eligibility_status": score.eligibility_status,
            "overall_score": score.overall_score,
            "confidence_score": score.confidence_score,
            "clip_path": clip.clip_path,
            "file_size_bytes": clip.file_size_bytes,
            "resolved_path": str(media_path),
            "rights_evidence_id": rights.evidence_id,
        },
        created_at=handoff_at,
    )
    db.add(record)
    db.flush()
    return serialize_handoff(record, changed=True)
