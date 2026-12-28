"""One nominated object per plan. Persist only a receipt, never a signed URL."""
from datetime import datetime, timedelta, timezone
import hashlib
import os

from fastapi import HTTPException
from sqlalchemy import text

from app.models import Destination, StagedMedia
from app.services import media_hosting as host
from app.services.delivery_journal import DeliveryBlocked
from app.services.plan_decisions import manual_path, utc
from app.services.profile_context import profile_active
from app.services.test_crowd_service import require_nomination
from app.services.worker_controls import publishing_paused

URL_PLATFORMS = {"Instagram Reels", "Threads"}
LIFETIME = 86400
MARGIN = timedelta(minutes=35)


def _deadline(plan):
    return max(datetime.now(timezone.utc), utc(plan.planned_at)) + MARGIN


def stage_info(row, plan):
    return dict(media_sha256=row.media_sha256, issued_at=utc(row.issued_at),
                expires_at=utc(row.expires_at) if row.expires_at else None,
                needs_refresh=utc(row.scheduled_at) != utc(plan.planned_at) or
                bool(row.expires_at and utc(row.expires_at) <= _deadline(plan)))


def staged_url(db, plan, digest):
    row = db.get(StagedMedia, plan.id)
    if (not row or row.media_sha256 != digest or not host.media_hosting_configured()
            or stage_info(row, plan)["needs_refresh"]):
        raise DeliveryBlocked("Stage the nominated file for this plan and time before approval.")
    ttl = int((utc(row.expires_at) - utc(row.issued_at)).total_seconds()) if row.expires_at else LIFETIME
    try:
        location = host.asset_url(row.object_key, utc(row.issued_at), ttl)
    except (ValueError, host.MediaHostingError):
        raise DeliveryBlocked("Review the storage configuration.") from None
    if hashlib.sha256(location.encode()).hexdigest() != row.location_hash:
        raise DeliveryBlocked("The storage location changed. Stage the file again.")
    return location


def _check(db, workspace, plan, stamp):
    from app.services.provider_registry import live_publishing_enabled
    if not live_publishing_enabled() or not host.media_hosting_configured():
        raise HTTPException(409, "Staging needs live publishing, configured storage and dry run off.")
    if utc(plan.updated_at).isoformat() != stamp:
        raise HTTPException(409, "Plan changed. Refresh before staging.")
    platform = db.get(Destination, plan.destination_id).platform
    if platform not in URL_PLATFORMS or publishing_paused(platform) or not profile_active(db, workspace):
        raise HTTPException(409, "Staging unavailable for this profile or destination.")
    if (not os.getenv("CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL", "").strip()
            and _deadline(plan) >= datetime.now(timezone.utc) + timedelta(seconds=LIFETIME)):
        raise HTTPException(409, "Stage closer to the scheduled time. The signed link would expire.")
    path = manual_path(db, workspace, plan)
    from app.models import PublishingHandoff
    clip = db.get(PublishingHandoff, plan.handoff_id).clip_asset_id
    try:
        return path, require_nomination(db, workspace, clip, platform, path)
    except (DeliveryBlocked, OSError):
        raise HTTPException(409, "Review the nomination and media for this destination.") from None


def stage(db, identifier, body):
    from app.api.distribution import owned_plan
    from app.api.operator import owner
    if not body.confirm_upload:
        raise HTTPException(422, "Explicit external upload confirmation required.")
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    plan = owned_plan(db, workspace, identifier)
    path, digest = _check(db, workspace, plan, body.expected_updated_at)
    # Reserve this request once, then release the write lock before storage I/O.
    issued = datetime.now(timezone.utc)
    plan.updated_at = issued
    key = f"clips/{identifier}/{digest}.mp4"
    db.commit()
    try:
        result = host.stage_clip_media(path, key, expected_digest=digest, expires_seconds=LIFETIME)
    except (host.MediaHostingError, OSError, ValueError):
        raise HTTPException(502, "Storage upload unconfirmed. Check the bucket before retrying.") from None

    db.execute(text("BEGIN IMMEDIATE"))
    db.expire_all()
    plan = owned_plan(db, workspace, identifier)
    try:
        _, current_digest = _check(db, workspace, plan, issued.isoformat())
        if current_digest != digest or result["sha256"] != digest or result["object_key"] != key:
            raise HTTPException(409, "Media changed.")
    except HTTPException:
        raise HTTPException(409, "Uploaded file no longer matches this plan. Inspect storage before retrying.") from None
    start = result["issued_at"]
    ttl = result["expires_seconds"]
    row = db.merge(StagedMedia(plan_id=identifier, object_key=key, media_sha256=digest,
        location_hash=hashlib.sha256(result["media_url"].encode()).hexdigest(),
        issued_at=start, expires_at=start + timedelta(seconds=ttl) if ttl else None,
        scheduled_at=plan.planned_at))
    plan.updated_at = datetime.now(timezone.utc)
    receipt = stage_info(row, plan)
    db.commit()
    return receipt
