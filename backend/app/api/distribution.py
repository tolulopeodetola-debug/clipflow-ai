"""Local manual-export calendar. No OAuth tokens or remote post claims."""
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, Field, StrictBool
from app.services.autopilot_media_validation import AutopilotMediaValidationError, validate_autopilot_media
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.operator import Input, owner, utc
from app.db.session import get_db
from app.models import (AutopilotPolicy, ClipAsset, ClipAutopilot, DeliveryEvent, Destination,
                        DestinationConnection, ClipScore, ExportPlan, PublishingHandoff, Video)
from app.services.source_observations import references_current
from app.services.autopilot_eligibility_service import evaluate_autopilot_eligibility
from app.services.autopilot_handoff_service import verify_existing_handoff, AutopilotHandoffError
from app.services.clip_library_service import clip_query
from app.services.delivery_journal import latest as latest_delivery, DeliveryBlocked
from app.services import plan_decisions as decisions
from app.models import PlanDecision
from app.services.content_rights_verification_service import verify_content_rights
from app.services.provider_capabilities import list_capabilities
from app.services.provider_errors import canonical_release_url
from app.services.video_service import get_default_workspace

router = APIRouter(prefix="/api/v1/distribution", tags=["Manual export planning"])
Platform = Literal["TikTok", "Instagram Reels", "Facebook Reels", "YouTube Shorts", "X", "Threads"]


class Profile(Input):
    platform: Platform
    handle: str = Field(pattern=r"^@?[A-Za-z0-9_.-]{1,99}$")
    timezone_name: str = Field(min_length=1, max_length=80)
    daily_limit: int = Field(ge=1, le=1000)
    spacing_minutes: int = Field(ge=1, le=1440)


class Slot(Input):
    destination_id: UUID
    handoff_id: UUID
    planned_at: AwareDatetime
    expected_updated_at: str | None = None


@router.post("/destinations")
def add_profile(profile: Profile, db: Session = Depends(get_db)):
    try:
        ZoneInfo(profile.timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(422, "Use an IANA time zone such as America/Detroit.") from exc
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = get_default_workspace(db)
    handle = profile.handle.lstrip("@").lower()
    existing = db.scalar(select(Destination.id).where(Destination.workspace_id == workspace.id,
        Destination.platform == profile.platform, Destination.handle == handle))
    if existing:
        raise HTTPException(409, "Destination already exists.")
    account = Destination(workspace_id=workspace.id, **{**profile.model_dump(), "handle": handle})
    db.add(account)
    db.flush()
    result = {"id": account.id, "connected": False}
    db.commit()
    return result


@router.get("/capabilities")
def capabilities():
    return {"platforms": list_capabilities(), "publishing_authorized": False}


@router.get("/credentials-status")
def get_credentials_status():
    from app.services.provider_registry import credentials_status
    return credentials_status()


class ConnectDestination(Input):
    external_account_id: str = Field(min_length=1, max_length=200)
    access_token: str | None = Field(default=None, min_length=1, max_length=2000)
    scopes: list[str] = Field(default_factory=list)


@router.post("/destinations/{destination_id}/connect")
def connect_account(destination_id: UUID, body: ConnectDestination, db: Session = Depends(get_db)):
    from app.services.delivery_journal import DeliveryBlocked
    from app.services.meta_delivery import MetaError
    from app.services.provider_registry import connect_destination
    from app.services.x_delivery import XError
    from app.services.youtube_auth import YouTubeError

    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    account = db.get(Destination, str(destination_id))
    if not account or account.workspace_id != workspace:
        raise HTTPException(404, "Destination unavailable.")
    try:
        conn = connect_destination(
            db,
            account,
            external_account_id=body.external_account_id,
            access_token=body.access_token,
            scopes=body.scopes,
        )
    except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return {
        "destination_id": account.id,
        "platform": account.platform,
        "status": conn.status,
        "external_account_id": conn.external_account_id,
        "granted_scopes": list(conn.granted_scopes_json or []),
        "last_verified_at": utc(conn.last_verified_at),
    }


@router.post("/destinations/{destination_id}/disconnect")
def disconnect_account(destination_id: UUID, db: Session = Depends(get_db)):
    from app.services.delivery_journal import DeliveryBlocked
    from app.services.meta_delivery import MetaError
    from app.services.provider_registry import disconnect_destination
    from app.services.x_delivery import XError
    from app.services.youtube_auth import YouTubeError

    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    account = db.get(Destination, str(destination_id))
    if not account or account.workspace_id != workspace:
        raise HTTPException(404, "Destination unavailable.")
    try:
        conn = disconnect_destination(db, account)
    except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return {"destination_id": account.id, "status": conn.status}


class BrandHandle(Input):
    brand_handle: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9 @._-]{1,24}$",
    )


@router.put("/destinations/{destination_id}/brand")
def set_brand_handle(destination_id: UUID, body: BrandHandle, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    account = db.get(Destination, str(destination_id))
    if not account or account.workspace_id != workspace:
        raise HTTPException(404, "Destination unavailable.")
    conn = db.get(DestinationConnection, account.id)
    if conn is None:
        conn = DestinationConnection(
            destination_id=account.id,
            workspace_id=workspace,
            platform=account.platform,
            status="disconnected",
            granted_scopes_json=[],
            updated_at=datetime.now(timezone.utc),
        )
    conn.brand_handle = body.brand_handle
    conn.updated_at = datetime.now(timezone.utc)
    db.add(conn)
    db.commit()
    return {"destination_id": account.id, "brand_handle": conn.brand_handle}


@router.get("")
def calendar(db: Session = Depends(get_db)):
    workspace = owner(db)
    accounts = db.scalars(select(Destination).where(Destination.workspace_id == workspace)
                          .order_by(Destination.platform, Destination.handle)).all()
    connections = {
        c.destination_id: c
        for c in db.scalars(
            select(DestinationConnection).where(DestinationConnection.workspace_id == workspace)
        ).all()
    } if workspace else {}
    handoffs = db.execute(clip_query()
        .join(PublishingHandoff, ClipAsset.id == PublishingHandoff.clip_asset_id)
        .with_only_columns(PublishingHandoff, ClipAsset.title, Video.id, maintain_column_froms=True)
        .where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace, Video.workspace_id == workspace)
        .order_by(PublishingHandoff.created_at.desc())).all()
    rights = {video_id: verify_content_rights(db, workspace_id=workspace, video_id=video_id).confirmed
              for video_id in {row[2] for row in handoffs}}
    plans = db.scalars(select(ExportPlan).where(
        ExportPlan.destination_id.in_([a.id for a in accounts]),
        ExportPlan.handoff_id.in_([h.id for h, _, _ in handoffs])).order_by(ExportPlan.planned_at)).all()
    latest_by_plan = {p.id: latest_delivery(db, p.id) for p in plans}
    by_id = {p.id: p for p in plans}
    history = {p.id: [] for p in plans}
    for item in db.scalars(select(PlanDecision).where(PlanDecision.plan_id.in_(list(history)))
                           .order_by(PlanDecision.id.desc())):
        history[item.plan_id].append(dict(id=item.id,state=item.state,reason=item.reason,
            expires_at=utc(decisions.approval_expiry(by_id[item.plan_id],item)) if item.state=="automatic" else None,
            recorded_at=utc(item.recorded_at), settings=item.snapshot.get("settings"),
            media_sha256=item.snapshot.get("media_sha256"), planned_at=item.snapshot.get("planned_at"),
            account=item.snapshot.get("account"), post_url=item.snapshot.get("post_url"), published_at=item.snapshot.get("published_at")))

    def conn_payload(account):
        c = connections.get(account.id)
        if not c:
            return {
                "status": "disconnected",
                "external_account_id": None,
                "brand_handle": None,
                "granted_scopes": [],
                "last_verified_at": None,
                "last_error": None,
            }
        return {
            "status": c.status,
            "external_account_id": c.external_account_id,
            "brand_handle": c.brand_handle,
            "granted_scopes": list(c.granted_scopes_json or []),
            "last_verified_at": utc(c.last_verified_at),
            "last_error": c.last_error,
        }

    account_by_id = {a.id: a for a in accounts}

    def delivery_payload(plan):
        ev = latest_by_plan.get(plan.id)
        if not ev:
            return None
        dest = account_by_id.get(plan.destination_id)
        return {
            "state": ev.state,
            "attempt": ev.attempt,
            "recorded_at": utc(ev.recorded_at),
            "retry_after": utc(ev.retry_after),
            "remote_id": ev.remote_id,
            "release_url": (
                canonical_release_url(dest.platform, ev.remote_id, dest.handle)
                if dest and ev.remote_id
                else None
            ),
        }

    return {"destinations": [{"id": a.id, "platform": a.platform, "handle": a.handle,
            "timezone": a.timezone_name, "daily_limit": a.daily_limit,
            "spacing_minutes": a.spacing_minutes,
            "connected": bool(connections.get(a.id) and connections[a.id].status == "connected"),
            "connection": conn_payload(a)} for a in accounts],
            "handoffs": [{"id": h.id, "title": title, "clip_id": h.clip_asset_id,
                          "video_id": video_id, "rights_confirmed": rights[video_id],
                          "can_withdraw": not any(p.handoff_id == h.id and
                              (p.status != "cancelled" or latest_by_plan[p.id]) for p in plans)}
                         for h, title, video_id in handoffs],
            "plans": [{"id": p.id, "destination_id": p.destination_id, "handoff_id": p.handoff_id,
                       "planned_at": utc(p.planned_at), "status": p.status, "updated_at": utc(p.updated_at),
                       "decision_history": history[p.id],
                       "delivery_mode": history[p.id][0]["state"] if history[p.id] else "manual",
                       "latest_delivery": delivery_payload(p)}
                      for p in plans], "publishing_authorized": False}


def validate_handoff(db, workspace, handoff, when):
    if not handoff or handoff.workspace_id != workspace or handoff.withdrawn_at is not None:
        raise HTTPException(404, "Handoff unavailable.")
    row = db.execute(clip_query().where(ClipAsset.id == handoff.clip_asset_id,
                                        Video.workspace_id == workspace)).first()
    if not row:
        raise HTTPException(409, "Clip unavailable.")
    clip, candidate, job, video = row
    lifecycle = db.get(ClipAutopilot, handoff.clip_autopilot_id)
    try:
        verify_existing_handoff(db, record=handoff, lifecycle=lifecycle,
                                clip=clip, workspace_id=workspace)
    except AutopilotHandoffError as exc:
        raise HTTPException(409, "Handoff failed revalidation.") from exc
    from app.services.clip_identity import duplicate_gate
    issue = duplicate_gate(db, clip, workspace)
    if issue:
        raise HTTPException(409, issue.replace("_", " ").capitalize())
    is_owner_direct = (
        isinstance(handoff.policy_snapshot, dict)
        and handoff.policy_snapshot.get("mode") == "owner_direct"
    )
    if is_owner_direct:
        if (
            job.status != "completed"
            or clip.quality_status not in {"passed", "passed_with_warnings"}
            or not clip.title.strip()
        ):
            raise HTTPException(409, "Clip quality, job state or title is invalid. Review the clip.")
    else:
        policy = db.get(AutopilotPolicy, handoff.policy_id)
        current = evaluate_autopilot_eligibility(db, workspace_id=workspace, clip_asset_id=clip.id)
        if (not policy or not policy.is_active or policy.configuration != handoff.policy_snapshot.get("configuration")
                or current.score_id != handoff.score_id or not current.score_validation_passed
                or not current.media_validation_passed or current.policy_id != handoff.policy_id
                or set(current.blockers) != {"handoff_already_recorded"} or not clip.title.strip()):
            raise HTTPException(409, "Policy, score, metadata or media has changed. Review the clip.")
        score = db.get(ClipScore, handoff.score_id)
        if not score or not references_current(db, video, score.evidence, when):
            raise HTTPException(409, "Scoring observations must cover the planned time.")
    for instant in (datetime.now(timezone.utc), when):
        rights = verify_content_rights(db, workspace_id=workspace, video_id=video.id, now=instant)
        if not rights.confirmed or not rights.evidence_id:
            raise HTTPException(409, "Source rights must cover the planned time.")


    try:
        return validate_autopilot_media(clip=clip, candidate=candidate, job=job)
    except AutopilotMediaValidationError as exc:
        raise HTTPException(409, "Media is unavailable or changed.") from exc


class OwnerHandoffBody(Input):
    reason: str = Field(
        default="Explicit owner direct handoff for manual publishing",
        min_length=3,
        max_length=500,
    )


@router.post("/clips/{clip_id}/owner-handoff")
def owner_direct_handoff(clip_id: UUID, body: OwnerHandoffBody, db: Session = Depends(get_db)):
    from app.services.owner_handoff_service import create_owner_direct_handoff

    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = create_owner_direct_handoff(
            db, workspace, str(clip_id), reason=body.reason
        )
    except AutopilotHandoffError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.get("/plans/{plan_id}/download", response_class=FileResponse)
def download(plan_id: UUID, db: Session = Depends(get_db)):
    workspace = owner(db)
    record = db.scalar(select(ExportPlan).join(Destination).where(
        ExportPlan.id == str(plan_id), Destination.workspace_id == workspace))
    if not record or record.status != "planned":
        raise HTTPException(409, "An active plan is required.")
    decisions.may_change(db, record)
    if latest_delivery(db, record.id) or decisions.mode(decisions.current(db,record.id)) == "automatic":
        raise HTTPException(409, "Check delivery before exporting this plan.")
    handoff = db.get(PublishingHandoff, record.handoff_id)
    path = validate_handoff(db, workspace, handoff, record.planned_at.replace(tzinfo=timezone.utc))
    return FileResponse(path, filename=f"clipflow-{handoff.clip_asset_id}.mp4",
                        media_type="video/mp4", headers={"Cache-Control": "no-store"})


def check_slot(slot: Slot, db: Session):
    workspace = owner(db)
    account = db.get(Destination, str(slot.destination_id))
    if not account or account.workspace_id != workspace:
        raise HTTPException(404, "Destination unavailable.")
    when = slot.planned_at.astimezone(timezone.utc)
    if when <= datetime.now(timezone.utc):
        raise HTTPException(422, "Choose a future time.")
    handoff = db.get(PublishingHandoff, str(slot.handoff_id))
    validate_handoff(db, workspace, handoff, when)
    existing = db.scalar(select(ExportPlan).where(ExportPlan.destination_id == account.id,
                                                 ExportPlan.handoff_id == handoff.id))
    unchanged = bool(existing and existing.status == "planned" and utc(existing.planned_at) == when.isoformat())
    if existing and not unchanged:
        decisions.may_change(db, existing)
    if existing and not unchanged and latest_delivery(db, existing.id):
        raise HTTPException(409, "Delivery history exists. Reconcile before changing this plan.")
    if not unchanged and (utc(existing.updated_at) if existing else None) != slot.expected_updated_at:
        raise HTTPException(409, "Review the current plan before rescheduling.")
    zone = ZoneInfo(account.timezone_name)
    count = 0
    for other in db.scalars(select(ExportPlan).where(ExportPlan.destination_id == account.id,
                                                    ExportPlan.status == "planned")):
        if other is existing or decisions.mode(decisions.current(db,other.id))=="abandoned":
            continue
        time = other.planned_at.replace(tzinfo=timezone.utc)
        if abs(time - when) < timedelta(minutes=account.spacing_minutes):
            raise HTTPException(409, "This conflicts with the destination spacing rule.")
        count += time.astimezone(zone).date() == when.astimezone(zone).date()
    if count >= account.daily_limit:
        raise HTTPException(409, "Destination daily limit reached.")
    return account, handoff, when, existing, unchanged, count


@router.post("/plans/preview")
def preview(slot: Slot, db: Session = Depends(get_db)):
    account, _, when, _, unchanged, count = check_slot(slot, db)
    return {"dry_run": True, "publishing_authorized": False, "unchanged": unchanged,
            "destination_time": when.astimezone(ZoneInfo(account.timezone_name)).isoformat(),
            "timezone": account.timezone_name, "daily_limit": account.daily_limit,
            "planned_count": count + 1, "remaining_slots": account.daily_limit - count - 1}


@router.put("/plans")
def plan(slot: Slot, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    account, handoff, when, existing, unchanged, _ = check_slot(slot, db)
    if unchanged:
        return {"id": existing.id, "changed": False, "publishing_authorized": False}
    record = existing or ExportPlan(destination_id=account.id, handoff_id=handoff.id)
    record.planned_at, record.status = when, "planned"
    db.add(record)
    db.flush()
    if existing:
        decisions.append(db, record, "manual", "Rescheduled for manual export. Prior authorization cleared.")
    result = {"id": record.id, "changed": True, "publishing_authorized": False}
    db.commit()
    return result


class Cancel(Input):
    expected_updated_at: str


@router.post("/plans/{plan_id}/cancel")
def cancel(plan_id: UUID, change: Cancel, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    record = db.scalar(select(ExportPlan).join(Destination).where(
        ExportPlan.id == str(plan_id), Destination.workspace_id == owner(db)))
    if not record:
        raise HTTPException(404, "Plan not found.")
    if latest_delivery(db, record.id):
        raise HTTPException(409, "Delivery history exists. Reconcile before cancelling.")
    if utc(record.updated_at) != change.expected_updated_at:
        raise HTTPException(409, "Plan changed. Refresh before cancelling.")
    decisions.may_change(db, record)
    decisions.append(db, record, "manual", "Plan cancelled. Prior authorization cleared.")
    record.status = "cancelled"
    db.commit()
    return {"status": "cancelled"}


class YouTubePreview(Input):
    privacy: Literal["private", "unlisted", "public"]
    made_for_kids: StrictBool
    synthetic_media: StrictBool


@router.post("/plans/{plan_id}/youtube-preview")
def youtube_preview(plan_id: UUID, body: YouTubePreview, db: Session = Depends(get_db)):
    from app.services.youtube_delivery import prepare
    from app.services.delivery_journal import DeliveryBlocked

    workspace = owner(db)
    plan = db.scalar(select(ExportPlan).join(Destination).where(
        ExportPlan.id == str(plan_id), Destination.workspace_id == workspace))
    try:
        upload = prepare(db, workspace, plan, **body.model_dump())
    except DeliveryBlocked as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError:
        raise HTTPException(409, "Cannot read the planned clip.") from None
    return {"dry_run": True, "publishing_authorized": False, "metadata": upload.metadata(),
            "media_sha256": upload.digest, "destination_id": plan.destination_id,
            "plan_updated_at": utc(plan.updated_at)}


@router.post("/plans/{plan_id}/reels-preview")
def reels_preview(plan_id: UUID, db: Session = Depends(get_db)):
    from app.services.reels_preflight import evaluate, inspect

    workspace = owner(db)
    row = db.execute(select(ExportPlan, Destination.platform).join(Destination).where(
        ExportPlan.id == str(plan_id), ExportPlan.status == "planned",
        Destination.workspace_id == workspace,
        Destination.platform.in_(["Instagram Reels", "Facebook Reels"]))).first()
    if not row:
        raise HTTPException(404, "Active Reels plan unavailable.")
    plan, platform = row
    path = validate_handoff(db, workspace, db.get(PublishingHandoff, plan.handoff_id),
                            plan.planned_at.replace(tzinfo=timezone.utc))
    return evaluate(platform, inspect(path))


@router.get("/destinations/{destination_id}/recommended-slots")
def destination_recommended_slots(destination_id: UUID, db: Session = Depends(get_db)):
    from app.services.analytics_feedback import AnalyticsSnapshotError, recommended_slots

    workspace = owner(db)
    try:
        return recommended_slots(db, workspace, str(destination_id))
    except AnalyticsSnapshotError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/plans/{plan_id}/preflight")
def universal_preflight(plan_id: UUID, db: Session = Depends(get_db)):
    from app.services.platform_preflight import preflight_clip

    workspace = owner(db)
    row = db.execute(
        select(ExportPlan, Destination.platform)
        .join(Destination)
        .where(
            ExportPlan.id == str(plan_id),
            ExportPlan.status == "planned",
            Destination.workspace_id == workspace,
        )
    ).first()
    if not row:
        raise HTTPException(404, "Active plan unavailable.")
    plan, platform = row
    handoff = db.get(PublishingHandoff, plan.handoff_id)
    path = validate_handoff(
        db,
        workspace,
        handoff,
        plan.planned_at.replace(tzinfo=timezone.utc),
    )
    clip = db.get(ClipAsset, handoff.clip_asset_id)
    return preflight_clip(
        platform,
        path,
        title=clip.title if clip else "",
        description=(clip.description or "") if clip else "",
    )


@router.get("/plans/{plan_id}/events")
def plan_delivery_events(plan_id: UUID, db: Session = Depends(get_db)):
    workspace = owner(db)
    row = db.execute(
        select(ExportPlan, Destination)
        .join(Destination)
        .where(ExportPlan.id == str(plan_id), Destination.workspace_id == workspace)
    ).first()
    if not row:
        raise HTTPException(404, "Plan not found.")
    plan, dest = row
    events = db.scalars(
        select(DeliveryEvent)
        .where(DeliveryEvent.plan_id == plan.id)
        .order_by(DeliveryEvent.sequence.asc())
    ).all()
    return {
        "plan_id": plan.id,
        "events": [
            {
                "id": e.id,
                "sequence": e.sequence,
                "attempt": e.attempt,
                "state": e.state,
                "recorded_at": utc(e.recorded_at),
                "retry_after": utc(e.retry_after),
                "remote_id": e.remote_id,
                "release_url": (
                    canonical_release_url(dest.platform, e.remote_id, dest.handle)
                    if e.remote_id
                    else None
                ),
            }
            for e in events
        ],
    }


class ApprovalPreview(Input):
    settings: YouTubePreview | None = None


class PlanChange(ApprovalPreview):
    state: Literal["manual", "awaiting_approval", "automatic", "suspended",
                   "confirmed_unpublished", "reported_posted", "abandoned"]
    expected_updated_at: str
    reason: str = Field(min_length=3, max_length=500)
    post_url: str | None = Field(default=None, max_length=512)
    published_at: AwareDatetime | None = None
    confirm_automatic: StrictBool = False
    fingerprint: str | None = Field(default=None, max_length=64)


def owned_plan(db, workspace, plan_id):
    row = db.scalar(select(ExportPlan).join(Destination)
        .join(PublishingHandoff, PublishingHandoff.id == ExportPlan.handoff_id)
        .where(ExportPlan.id == str(plan_id), Destination.workspace_id == workspace,
               PublishingHandoff.workspace_id == workspace, PublishingHandoff.withdrawn_at.is_(None)))
    if not row:
        raise HTTPException(404, "Plan unavailable.")
    return row


@router.post("/plans/{plan_id}/approval-preview")
def approval_preview(plan_id: UUID, body: ApprovalPreview, db: Session = Depends(get_db)):
    workspace = owner(db)
    plan = owned_plan(db, workspace, plan_id)
    try:
        return decisions.preview(db, workspace, plan, body.settings.model_dump() if body.settings else {}, offline=True)
    except (DeliveryBlocked, OSError) as exc:
        raise HTTPException(409, str(exc) if isinstance(exc, DeliveryBlocked) else "Check the render.") from None


@router.post("/plans/{plan_id}/decisions")
def record_decision(plan_id: UUID, body: PlanChange, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    plan = owned_plan(db, workspace, plan_id)
    try:
        item = decisions.decide(db, workspace, plan, body)
    except (DeliveryBlocked, OSError) as exc:
        raise HTTPException(409, str(exc) if isinstance(exc, DeliveryBlocked) else "Check the render.") from None
    result = dict(id=item.id, state=item.state, updated_at=utc(plan.updated_at))
    db.commit()
    return result


class PublishPlanInput(Input):
    authorized: StrictBool
    decision_id: int = Field(strict=True, gt=0)


@router.post("/plans/{plan_id}/publish")
def publish_plan(plan_id: UUID, body: PublishPlanInput, db: Session = Depends(get_db)):
    from sqlalchemy.orm import sessionmaker
    from app.services.delivery_journal import DeliveryBlocked
    from app.services.meta_delivery import MetaError
    from app.services.provider_registry import dispatch_plan
    from app.services.x_delivery import XError
    from app.services.youtube_auth import YouTubeError

    if not body.authorized:
        raise HTTPException(422, "Explicit operator authorization is required before publishing.")
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    factory = sessionmaker(bind=db.get_bind())
    try:
        return dispatch_plan(
            factory,
            workspace,
            str(plan_id),
            expected_decision_id=body.decision_id,
        )
    except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/plans/{plan_id}/reconcile")
def reconcile_plan_endpoint(plan_id: UUID, db: Session = Depends(get_db)):
    from sqlalchemy.orm import sessionmaker
    from app.services.delivery_journal import DeliveryBlocked
    from app.services.meta_delivery import MetaError
    from app.services.provider_registry import reconcile_plan
    from app.services.x_delivery import XError
    from app.services.youtube_auth import YouTubeError

    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    factory = sessionmaker(bind=db.get_bind())
    try:
        return reconcile_plan(factory, workspace, str(plan_id))
    except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/plans/{plan_id}/sync-metrics")
def sync_plan_metrics_endpoint(plan_id: UUID, db: Session = Depends(get_db)):
    from app.services.delivery_journal import DeliveryBlocked
    from app.services.meta_delivery import MetaError
    from app.services.provider_registry import sync_plan_metrics
    from app.services.x_delivery import XError
    from app.services.youtube_auth import YouTubeError

    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        result = sync_plan_metrics(db, workspace, str(plan_id))
    except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.post("/plans/{plan_id}/stage-media")
def stage_plan_media(plan_id: UUID, db: Session = Depends(get_db)):
    from app.services.media_hosting import MediaHostingError, media_hosting_configured, stage_clip_media

    if not media_hosting_configured():
        raise HTTPException(
            503,
            "R2/S3 media hosting is not configured. Set CLIPFLOW_MEDIA_HOST_* variables on the backend.",
        )
    workspace = owner(db)
    row = db.execute(
        select(ExportPlan, Destination.platform)
        .join(Destination)
        .where(
            ExportPlan.id == str(plan_id),
            ExportPlan.status == "planned",
            Destination.workspace_id == workspace,
        )
    ).first()
    if not row:
        raise HTTPException(404, "Active export plan unavailable.")
    plan, _platform = row
    from app.services.worker_controls import publishing_paused
    if publishing_paused(_platform):
        raise HTTPException(409, "Publishing paused by owner.")
    handoff = db.get(PublishingHandoff, plan.handoff_id)
    path = validate_handoff(
        db, workspace, handoff, plan.planned_at.replace(tzinfo=timezone.utc)
    )
    from app.services.test_crowd_service import require_nomination
    from app.services.delivery_journal import DeliveryBlocked
    try:
        require_nomination(db, workspace, handoff.clip_asset_id, _platform, path)
    except DeliveryBlocked as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        return stage_clip_media(path, f"clips/{handoff.clip_asset_id}.mp4")
    except MediaHostingError as exc:
        raise HTTPException(502, str(exc)) from exc


class Withdrawal(Input):
    reason: str = Field(min_length=3, max_length=1000)
    confirmed_unpublished: StrictBool


@router.post("/handoffs/{handoff_id}/withdraw")
def withdraw_handoff(handoff_id: UUID, body: Withdrawal, db: Session = Depends(get_db)):
    """Reopen only an unused handoff. Serialize against plan creation and delivery claims."""
    from app.models import AutopilotEvent, ReviewDecision
    if not body.confirmed_unpublished or len(body.reason.strip()) < 3:
        raise HTTPException(422, "Confirm nothing was posted and record a reason.")
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    record = db.get(PublishingHandoff, str(handoff_id))
    if not record or record.workspace_id != workspace:
        raise HTTPException(404, "Handoff unavailable.")
    if record.withdrawn_at:
        return {"changed": False, "clip_id": record.clip_asset_id}
    row = db.execute(clip_query().where(ClipAsset.id == record.clip_asset_id,
                                         Video.workspace_id == workspace)).first()
    if not row:
        raise HTTPException(409, "Source workspace changed.")
    clip = row[0]
    lifecycle = db.get(ClipAutopilot, record.clip_autopilot_id)
    try:
        verify_existing_handoff(db, record=record, lifecycle=lifecycle, clip=clip, workspace_id=workspace)
    except AutopilotHandoffError as exc:
        raise HTTPException(409, "Verify handoff history before withdrawing.") from exc
    plans = db.scalars(select(ExportPlan).where(ExportPlan.handoff_id == record.id)).all()
    if any(p.status != "cancelled" or latest_delivery(db, p.id) for p in plans):
        raise HTTPException(409, "Cancel all unused plans first. Delivery history prevents withdrawal.")
    now = datetime.now(timezone.utc)
    reason = body.reason.strip()
    review = ReviewDecision(clip_asset_id=clip.id, previous_status="approved", decision="reopened",
                            reviewer_type="human", reviewer_identifier="owner:withdrawal",
                            reason=reason, created_at=now)
    db.add(review)
    db.flush()
    record.withdrawn_at = now
    clip.review_status = "pending_review"
    clip.updated_at = now
    lifecycle.state = "awaiting_eligibility"
    lifecycle.state_version += 1
    lifecycle.approval_origin = lifecycle.approved_at = lifecycle.handoff_at = None
    lifecycle.review_started_at = lifecycle.review_deadline_at = lifecycle.review_duration_minutes = None
    lifecycle.updated_at = now
    lifecycle.blockers = []
    db.add(AutopilotEvent(clip_autopilot_id=lifecycle.id, event="human_reopen", actor="human",
        previous_state="queued", new_state=lifecycle.state, state_version=lifecycle.state_version,
        created_at=now, reason=reason, event_metadata={"action": "withdraw_unused_handoff",
            "handoff_id": record.id, "review_decision_id": review.id, "workspace_id": workspace,
            "confirmed_unpublished": True, "cancelled_plans": [p.id for p in plans]}))
    db.commit()
    return {"changed": True, "clip_id": clip.id}
