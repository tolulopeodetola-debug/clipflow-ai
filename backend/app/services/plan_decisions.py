"""Local plan intent is independent of a provider receipt or the global publishing switch."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import ClipAsset, Destination, DestinationConnection, ExportPlan, PlanDecision, PublishingHandoff
from app.services.delivery_journal import DeliveryBlocked, latest


def utc(value):
    return value.replace(tzinfo=timezone.utc)


def current(db, plan_id):
    return db.scalar(select(PlanDecision).where(PlanDecision.plan_id == plan_id)
                     .order_by(PlanDecision.id.desc()).limit(1))


def mode(decision):
    return decision.state if decision else "manual"


def closed_plans():
    return select(PlanDecision.plan_id).where(PlanDecision.state.in_(["reported_posted", "abandoned"]))


def may_change(db, plan):
    choice = current(db, plan.id)
    if mode(choice) in ("reported_posted", "abandoned", "suspended"):
        raise HTTPException(409, "Resolve this plan before making changes.")
    if (plan.status == "planned" and utc(plan.planned_at) <= datetime.now(timezone.utc)
            and mode(choice) != "confirmed_unpublished"):
        raise HTTPException(409, "Record a destination check before changing an overdue plan.")


def manual_blocker(db, plan):
    """One rule for planned downloads, library exports and upload preparation."""
    state = mode(current(db, plan.id))
    if plan.status != "planned" or latest(db, plan.id):
        return "delivery_history"
    if state not in ("manual", "confirmed_unpublished"):
        return "plan_" + state
    if utc(plan.planned_at) <= datetime.now(timezone.utc) and state != "confirmed_unpublished":
        return "plan_overdue"
    return None


def manual_path(db, workspace, plan):
    from app.api.distribution import validate_handoff
    if manual_blocker(db, plan):
        raise HTTPException(409, "Resolve the delivery decision in Schedule before exporting.")
    return validate_handoff(db, workspace, db.get(PublishingHandoff, plan.handoff_id), utc(plan.planned_at))


def library_blocker(db, workspace, clip_id):
    # An unscoped download cannot choose between several destination decisions.
    plans = db.scalars(select(ExportPlan).join(PublishingHandoff)
        .where(PublishingHandoff.clip_asset_id == clip_id,
               PublishingHandoff.workspace_id == workspace, PublishingHandoff.withdrawn_at.is_(None),
               ExportPlan.status == "planned")).all()
    for plan in plans:
        reason = manual_blocker(db, plan)
        if reason:
            return reason
        try:
            manual_path(db, workspace, plan)
        except HTTPException:
            return "plan_revalidation_failed"
    if len(plans) > 1:
        return "choose_destination"
    return None


def append(db, plan, state, reason, snapshot=None, post_key=None):
    now = datetime.now(timezone.utc)
    plan.updated_at = now
    item = PlanDecision(plan_id=plan.id, state=state, reason=reason, recorded_at=now,
                        snapshot=snapshot or {}, post_key=post_key)
    db.add(item)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This post has already been recorded.") from None
    return item


def post_identity(platform, url):
    # Retain only a public post URL. Never follow URLs or save tracking parameters.
    patterns = {
        "YouTube Shorts": (r"(?:www\.|m\.)?youtube\.com", r"/(?:shorts|live)/([\w-]+)"),
        "Instagram Reels": (r"(?:www\.)?instagram\.com", r"/(?:reel|p)/([\w-]+)"),
        "TikTok": (r"(?:www\.)?tiktok\.com", r"/@[\w.-]+/video/(\d+)"),
        "X": (r"(?:www\.)?(?:x|twitter)\.com", r"/[\w.-]+/status/(\d+)"),
        "Facebook Reels": (r"(?:www\.)?facebook\.com", r"/reel/(\d+)"),
        "Threads": (r"(?:www\.)?threads\.(?:com|net)", r"/@[\w.-]+/post/([\w-]+)"),
    }
    try:
        parsed = urlsplit(url)
        host, path = patterns[platform]
        if parsed.scheme != "https":
            raise ValueError
        domain = parsed.netloc.lower()
        clean = parsed.path.rstrip("/")
        if platform == "YouTube Shorts" and domain == "youtu.be":
            identifier = clean[1:]
        elif not re.fullmatch(host, domain):
            raise ValueError
        elif platform == "YouTube Shorts" and clean == "/watch":
            identifier = parse_qs(parsed.query).get("v", [""])[0]
        else:
            match = re.fullmatch(path, clean, re.ASCII)
            if not match:
                raise ValueError
            identifier = match.group(1)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", identifier):
            raise ValueError
        public = ("https://www.youtube.com/shorts/"+identifier if platform == "YouTube Shorts"
                  else "https://"+domain+clean)
        return platform+":"+identifier, public
    except (ValueError, KeyError):
        raise HTTPException(422, "Provide the public HTTPS post link for this destination.") from None


def preview(db, workspace, plan, choices, *, offline=False):
    from app.api.distribution import validate_handoff
    from app.services.staging import staged_url
    from app.services.youtube_delivery import Upload
    dest = db.get(Destination, plan.destination_id)
    conn = db.get(DestinationConnection, dest.id)
    handoff = db.get(PublishingHandoff, plan.handoff_id)
    if (plan.status != "planned" or dest.workspace_id != workspace or not handoff
            or handoff.workspace_id != workspace or handoff.withdrawn_at):
        raise DeliveryBlocked("Plan unavailable.")
    if dest.platform == "TikTok":
        raise DeliveryBlocked("TikTok requires manual export.")
    connected = bool(conn and conn.status=="connected" and conn.external_account_id
                     and conn.workspace_id==workspace and conn.platform==dest.platform)
    if not connected and not offline:
        raise DeliveryBlocked("Check the connected destination first.")
    path = validate_handoff(db, workspace, handoff, utc(plan.planned_at))
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    clip = db.get(ClipAsset, handoff.clip_asset_id)
    description = clip.description or ""
    caption = (clip.title + ("\n\n" + description if description else "")).strip()
    if dest.platform == "X" and len(caption) > 280:
        raise DeliveryBlocked("Shorten the post to 280 characters or fewer before approval.")
    if dest.platform == "YouTube Shorts":
        if set(choices) != {"privacy", "made_for_kids", "synthetic_media"}:
            raise DeliveryBlocked("Review visibility, audience and synthetic media before approval.")
        Upload(plan.id, handoff.id, path, digest, clip.title, description, **choices).metadata()
    elif choices:
        raise DeliveryBlocked("YouTube settings do not apply to this destination.")
    url = None
    if dest.platform in ("Instagram Reels", "Threads"):
        url = staged_url(db, plan, digest)
    payload = dict(plan_id=plan.id, handoff_id=handoff.id, workspace=workspace, clip_id=clip.id,
                   destination_id=dest.id, platform=dest.platform, handle=dest.handle,
                   account=conn.external_account_id if connected else None,
                   connection_at=utc(conn.updated_at).isoformat() if connected else None,
                   planned_at=utc(plan.planned_at).isoformat(), media_sha256=digest,
                   settings=choices, title=clip.title, description=description,
                   location_hash=hashlib.sha256(url.encode()).hexdigest() if url else None)
    payload["fingerprint"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return payload


def approval_expiry(plan, decision):
    return max(utc(plan.planned_at), utc(decision.recorded_at)) + timedelta(minutes=30)


def approved_snapshot(db, workspace, plan, expected_id=None):
    decision = current(db, plan.id)
    if mode(decision) != "automatic" or (expected_id is not None and decision.id != expected_id):
        raise DeliveryBlocked("This plan has no matching automatic publishing approval.")
    if datetime.now(timezone.utc) >= approval_expiry(plan, decision):
        raise DeliveryBlocked("Approval expired. Check delivery and approve the current plan again.")
    try:
        payload = preview(db, workspace, plan, decision.snapshot["settings"])
    except (OSError, HTTPException, KeyError) as exc:
        raise DeliveryBlocked("Cannot validate approved media or permissions.") from exc
    if payload != decision.snapshot:
        raise DeliveryBlocked("The account, schedule, metadata or media changed. Review this plan again.")
    return decision.id, payload


def decide(db, workspace, plan, body):
    from app.services.provider_registry import live_publishing_enabled
    if utc(plan.updated_at).isoformat() != body.expected_updated_at or plan.status != "planned":
        raise HTTPException(409, "Plan changed. Refresh and review its history.")
    last = current(db, plan.id)
    prior = latest(db, plan.id)
    state = body.state
    now = datetime.now(timezone.utc)
    due = utc(plan.planned_at) <= now
    if mode(last) in ("reported_posted", "abandoned") or (prior and prior.state == "verified"):
        raise HTTPException(409, "This plan is closed.")
    if prior and prior.state in ("submitting", "unknown", "accepted") and state != "suspended":
        raise HTTPException(409, "An uncertain submission requires provider reconciliation first.")
    if state == "reported_posted":
        if not body.published_at or body.published_at > now or not body.post_url:
            raise HTTPException(422, "Record the public post link and actual posting time.")
        key, link = post_identity(db.get(Destination, plan.destination_id).platform, body.post_url)
        return append(db, plan, state, body.reason, dict(post_url=link,
            published_at=body.published_at.astimezone(timezone.utc).isoformat()), key)
    if state == "automatic":
        if not live_publishing_enabled() or not body.confirm_automatic:
            raise HTTPException(409, "Live publishing and explicit per-plan approval are required.")
        if prior and prior.state != "retry_wait":
            raise HTTPException(409, "A terminal delivery attempt cannot be repeated.")
        if due and (mode(last) != "confirmed_unpublished" or now-utc(last.recorded_at) > timedelta(minutes=30)):
            raise HTTPException(409, "Check the destination and record that nothing was posted first.")
        payload = preview(db, workspace, plan, body.settings.model_dump() if body.settings else {})
        if payload["fingerprint"] != body.fingerprint:
            raise HTTPException(409, "The preview changed. Check current details before approving.")
        return append(db, plan, state, body.reason, payload)
    if state == "abandoned":
        if due and mode(last) != "confirmed_unpublished":
            raise HTTPException(409, "Confirm nothing was posted before closing this plan.")
        plan.status = "cancelled"
    if state == "confirmed_unpublished" and not due:
        raise HTTPException(409, "This plan is not due.")
    return append(db, plan, state, body.reason)
