"""Centralized multi-profile brand management service.

Each ContentProfile is backed by a Workspace. Metrics are grouped by workspace.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert

from app.models import (
    AutopilotPolicy,
    AutoSourcingConfig,
    ClipAsset,
    ContentProfile,
    Destination,
    DestinationConnection,
    LifecycleSettings,
    ProcessingJob,
    SourceEntry,
    Video,
    WorkerHeartbeat,
    Workspace,
)
from app.services.clip_library_service import clip_query
from app.services.worker_health import list_worker_health
from app.services.scoring_policy_service import ensure_default_policy
from app.services.profile_context import DEFAULT_PROFILE_SLUG, SLUG_RE, normalize_slug, resolve_active_workspace, use_profile

WATERMARK_RE = re.compile(r"^[A-Za-z0-9 @._-]{1,24}$")

PROFILE_PRESETS: tuple[dict, ...] = (
    {
        "category": "Influencer Clipping",
        "niche": "Creator & Influencer Highlights",
        "description": "Individual influencers or a curated roster of creators clipped for high-retention shorts.",
        "min_clip_seconds": 20,
        "max_clip_seconds": 60,
        "max_clips_per_video": 5,
        "selection_criteria": "Prioritize punchy opinions, viral stories, emotional reactions, and strong first-3-second hooks.",
        "framing_mode": "blur_fill",
        "caption_style": "bold_yellow",
        "audio_loudnorm": True,
        "daily_post_target": 5,
        "review_mode": "hybrid_autopilot",
        "keywords": ["viral", "reaction", "storytime", "highlights"],
    },
    {
        "category": "Entertainment",
        "niche": "Celebrity News & Interviews",
        "description": "Celebrity interviews, pop-culture moments, red carpet reactions, and entertainment breakdowns.",
        "min_clip_seconds": 25,
        "max_clip_seconds": 75,
        "max_clips_per_video": 5,
        "selection_criteria": "Extract surprising reveals, funny banter, controversial takes, and memorable interview quotes.",
        "framing_mode": "blur_fill",
        "caption_style": "bold_yellow",
        "audio_loudnorm": True,
        "daily_post_target": 4,
        "review_mode": "hybrid_autopilot",
        "keywords": ["interview", "celebrity", "pop culture", "entertainment"],
    },
    {
        "category": "Sports",
        "niche": "Premier League & Football Highlights",
        "description": "Premier League, football, and high-energy sports highlights, tactical breakdowns, and post-match reactions.",
        "min_clip_seconds": 15,
        "max_clip_seconds": 60,
        "max_clips_per_video": 6,
        "selection_criteria": "Capture decisive goals, dramatic saves, heated pundit debates, and post-match manager soundbites.",
        "framing_mode": "smart_crop",
        "caption_style": "neon_cyan",
        "audio_loudnorm": True,
        "daily_post_target": 6,
        "review_mode": "hybrid_autopilot",
        "keywords": ["Premier League", "football", "highlights", "post match"],
    },
    {
        "category": "Gaming",
        "niche": "Streamers & Gaming Highlights",
        "description": "Streamers, clutch gameplay, ranked grinds, and gaming creator reactions.",
        "min_clip_seconds": 15,
        "max_clip_seconds": 60,
        "max_clips_per_video": 5,
        "selection_criteria": "Highlight clutch plays, unexpected fails, lobby reactions, and high-energy callouts.",
        "framing_mode": "blur_fill",
        "caption_style": "neon_cyan",
        "audio_loudnorm": True,
        "daily_post_target": 5,
        "review_mode": "hybrid_autopilot",
        "keywords": ["gaming", "clutch", "ranked", "streamer highlights"],
    },
    {
        "category": "Movies & TV",
        "niche": "Movie Scenes & TV Commentary",
        "description": "Iconic movie scenes, television highlights, Easter egg breakdowns, and film commentary.",
        "min_clip_seconds": 30,
        "max_clip_seconds": 90,
        "max_clips_per_video": 4,
        "selection_criteria": "Select self-contained dramatic payoffs, plot twists, and sharp film analysis with clean pacing.",
        "framing_mode": "blur_fill",
        "caption_style": "clean_white",
        "audio_loudnorm": True,
        "daily_post_target": 3,
        "review_mode": "human_review",
        "keywords": ["movie breakdown", "film scenes", "tv highlights", "cinema"],
    },
    {
        "category": "Podcasts",
        "niche": "Podcast Clips & Conversations",
        "description": "Engaging long-form conversations, founder interviews, and debate highlights.",
        "min_clip_seconds": 30,
        "max_clip_seconds": 90,
        "max_clips_per_video": 5,
        "selection_criteria": "Find complete self-contained insights, counter-intuitive lessons, and tense back-and-forth exchanges.",
        "framing_mode": "smart_crop",
        "caption_style": "bold_yellow",
        "audio_loudnorm": True,
        "daily_post_target": 4,
        "review_mode": "hybrid_autopilot",
        "keywords": ["podcast", "interview", "conversation", "founder"],
    },
    {
        "category": "Motivation",
        "niche": "Inspirational & Educational Clips",
        "description": "Inspirational speeches, mindset advice, productivity lessons, and educational explainers.",
        "min_clip_seconds": 25,
        "max_clip_seconds": 75,
        "max_clips_per_video": 4,
        "selection_criteria": "Prioritize clear, quotable takeaways with strong emotional build-up and a crisp closing lesson.",
        "framing_mode": "smart_crop",
        "caption_style": "clean_white",
        "audio_loudnorm": True,
        "daily_post_target": 3,
        "review_mode": "hybrid_autopilot",
        "keywords": ["motivation", "mindset", "advice", "education"],
    },
    {
        "category": "Custom Niche",
        "niche": "Custom Content Brand",
        "description": "Any user-defined content category with custom sources, branding, and publishing rules.",
        "min_clip_seconds": 30,
        "max_clip_seconds": 90,
        "max_clips_per_video": 5,
        "selection_criteria": "",
        "framing_mode": "blur_fill",
        "caption_style": "bold_yellow",
        "audio_loudnorm": True,
        "daily_post_target": 3,
        "review_mode": "hybrid_autopilot",
        "keywords": [],
    },
)

PRESET_BY_CATEGORY = {item["category"].lower(): item for item in PROFILE_PRESETS}


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    slug = slug[:60] or "profile"
    return slug


def _clean_string_list(values: list[str] | None, *, max_items: int = 50, max_len: int = 200) -> list[str]:
    if not values:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        item = str(raw or "").strip()[:max_len]
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
        if len(cleaned) >= max_items:
            break
    return cleaned


def _validate_watermark(value: str | None) -> str | None:
    if value is None:
        return None
    clean = value.strip()
    if not clean:
        return None
    if not WATERMARK_RE.fullmatch(clean):
        raise HTTPException(
            422,
            "Watermark handle must be 1–24 ASCII letters, digits, spaces, or @ . _ - characters.",
        )
    return clean


def ensure_profile(db, workspace: Workspace) -> ContentProfile:
    """Return the workspace's ContentProfile, creating default metadata lazily if absent."""
    profile = db.get(ContentProfile, workspace.id)
    if profile is not None:
        return profile
    now = datetime.now(timezone.utc)
    policy = db.scalar(select(AutopilotPolicy).where(
        AutopilotPolicy.workspace_id == workspace.id, AutopilotPolicy.is_active.is_(True)))
    human = bool(policy and policy.configuration.get("human_review_required"))
    statement = insert(ContentProfile).values(
        workspace_id=workspace.id,
        category="Custom Niche",
        niche="General Short-Form",
        description="Primary ClipFlow workspace brand.",
        status="active",
        seed_creators_json=[],
        seed_channels_json=[],
        keywords_json=[],
        min_clip_seconds=30,
        max_clip_seconds=90,
        max_clips_per_video=5,
        selection_criteria="",
        watermark_handle=None,
        framing_mode="pad" if workspace.slug == DEFAULT_PROFILE_SLUG else "blur_fill",
        caption_style="bold_yellow",
        audio_loudnorm=True,
        daily_post_target=3,
        review_mode="human_review" if human else "hybrid_autopilot",
        created_at=now,
        updated_at=now,
    )
    db.execute(statement.on_conflict_do_nothing(index_elements=["workspace_id"]))
    return db.get(ContentProfile, workspace.id)


def _profile_metrics(db, workspace_id: str) -> dict:
    sources_count = db.scalar(
        select(func.count()).select_from(SourceEntry).where(SourceEntry.workspace_id == workspace_id)
    ) or 0
    videos_count = db.scalar(
        select(func.count()).select_from(Video).where(Video.workspace_id == workspace_id)
    ) or 0
    jobs = dict(db.execute(
        select(ProcessingJob.status, func.count()).select_from(ProcessingJob)
        .join(Video, ProcessingJob.video_id == Video.id)
        .where(Video.workspace_id == workspace_id).group_by(ProcessingJob.status)
    ).all())
    active_jobs_count = sum(jobs.get(state, 0) for state in ("queued", "running", "interrupted"))
    clips_count = db.scalar(
        select(func.count()).select_from(
            clip_query().where(Video.workspace_id == workspace_id).subquery()
        )
    ) or 0
    approved_clips_count = db.scalar(
        select(func.count()).select_from(
            clip_query()
            .where(Video.workspace_id == workspace_id, ClipAsset.review_status == "approved")
            .subquery()
        )
    ) or 0
    destinations = db.scalars(
        select(Destination)
        .where(Destination.workspace_id == workspace_id)
        .order_by(Destination.platform, Destination.handle)
    ).all()
    connections = {
        c.destination_id: c
        for c in db.scalars(
            select(DestinationConnection).where(DestinationConnection.workspace_id == workspace_id)
        ).all()
    }
    accounts = [
        {
            "id": d.id,
            "platform": d.platform,
            "handle": d.handle,
            "timezone": d.timezone_name,
            "daily_limit": d.daily_limit,
            "spacing_minutes": d.spacing_minutes,
            "connected": bool(connections.get(d.id) and connections[d.id].status == "connected"),
            "brand_handle": connections[d.id].brand_handle if connections.get(d.id) else None,
        }
        for d in destinations
    ]
    from app.services.portfolio_metrics import export_progress, permission_gaps
    from app.services.clip_identity import Catalogue
    from app.services.analytics_feedback import _latest_snapshots_per_plan

    from app.services.production_metrics import production_metrics
    now = datetime.now(timezone.utc)
    production = production_metrics(db, workspace_id, now)
    progress = export_progress(db, workspace_id, now)
    views = [item.views for item in _latest_snapshots_per_plan(db, workspace_id) if item.views is not None]
    pending = db.scalar(select(func.count()).select_from(clip_query().where(
        Video.workspace_id == workspace_id, ClipAsset.review_status == "pending_review").subquery()))
    auto_src = db.get(AutoSourcingConfig, workspace_id)
    return {
        "sources_count": int(sources_count),
        "videos_count": int(videos_count),
        "jobs": jobs,
        "active_jobs_count": int(active_jobs_count),
        "clips_count": int(clips_count),
        "approved_clips_count": int(approved_clips_count),
        "destinations_count": len(accounts),
        "connected_accounts_count": sum(1 for a in accounts if a["connected"]),
        **progress,
        **production,
        **Catalogue(db, workspace_id).summary(),
        "next_export_at": _utc(progress["next_export_at"]),
        "last_verified_at": _utc(progress["last_verified_at"]),
        "pending_reviews": pending,
        "permissions_to_verify": len(permission_gaps(db, workspace_id)),
        "verified_views": sum(views) if views else None,
        "auto_sourcing_enabled": bool(auto_src and auto_src.enabled),
        "auto_sourcing_inactivity_days": int(auto_src.inactivity_days) if auto_src else 3,
        "accounts": accounts,
    }


def serialize_profile(db, workspace: Workspace, profile: ContentProfile) -> dict:
    stats = _profile_metrics(db, workspace.id)
    return {
        "id": workspace.id,
        "name": workspace.name,
        "slug": workspace.slug,
        "is_default": workspace.slug == DEFAULT_PROFILE_SLUG,
        "category": profile.category,
        "niche": profile.niche,
        "description": profile.description,
        "status": profile.status,
        "sources_config": {
            "seed_creators": list(profile.seed_creators_json or []),
            "seed_channels": list(profile.seed_channels_json or []),
            "keywords": list(profile.keywords_json or []),
        },
        "clipping_rules": {
            "min_clip_seconds": int(profile.min_clip_seconds),
            "max_clip_seconds": int(profile.max_clip_seconds),
            "max_clips_per_video": int(profile.max_clips_per_video),
            "selection_criteria": profile.selection_criteria,
        },
        "branding": {
            "watermark_handle": profile.watermark_handle,
            "framing_mode": profile.framing_mode,
            "caption_style": profile.caption_style,
            "audio_loudnorm": bool(profile.audio_loudnorm),
        },
        "publishing": {
            "daily_post_target": int(profile.daily_post_target),
            "review_mode": profile.review_mode,
        },
        "stats": stats,
        "created_at": _utc(profile.created_at),
        "updated_at": _utc(profile.updated_at),
    }


def find_workspace(db, profile_ref: str) -> Workspace:
    ref = (profile_ref or "").strip()
    if not ref:
        raise HTTPException(404, "Content profile not found.")
    ws = None
    try:
        UUID(ref)
        ws = db.get(Workspace, ref)
    except ValueError:
        pass
    if ws is None:
        ws = db.scalar(select(Workspace).where(Workspace.slug == ref.lower()))
    if ws is None:
        raise HTTPException(404, f"Content profile '{ref}' not found.")
    return ws


def list_profiles(db, *, include_archived: bool = False) -> dict:
    # Ensure the default workspace always exists so single-owner installs see it immediately.
    with use_profile(DEFAULT_PROFILE_SLUG):
        resolve_active_workspace(db)

    workspaces = db.scalars(
        select(Workspace).order_by(
            (Workspace.slug != DEFAULT_PROFILE_SLUG).asc(),
            Workspace.created_at.asc(),
            Workspace.name.asc(),
        )
    ).all()

    items: list[dict] = []
    for ws in workspaces:
        profile = ensure_profile(db, ws)
        if not include_archived and profile.status == "archived":
            continue
        items.append(serialize_profile(db, ws, profile))

    health = list_worker_health(db)
    workers = []
    for row in health:
        name = row["worker_name"]
        worker = {"name": name, "status": row["status"], "mode": row.get("mode")}
        if name in {"processing", "supervisor"} and not row["stale"]:
            heartbeat = db.get(WorkerHeartbeat, name)
            if heartbeat and heartbeat.status != "stopped":
                worker["concurrency"] = heartbeat.metadata_json.get("concurrency")
                if name == "supervisor":
                    statuses = heartbeat.metadata_json.get("profiles", {})
                    for item in items:
                        item["stats"]["supervisor_status"] = statuses.get(item["id"])
        workers.append(worker)

    totals = {
        "total_profiles": len(items),
        "active_profiles": sum(1 for i in items if i["status"] == "active"),
        "total_accounts": sum(i["stats"]["destinations_count"] for i in items),
        "connected_accounts": sum(i["stats"]["connected_accounts_count"] for i in items),
        "total_clips": sum(i["stats"]["clips_count"] for i in items),
        "total_planned_exports": sum(i["stats"]["planned_exports_count"] for i in items),
    }
    return {
        "workers": workers,
        "profiles": items,
        "totals": totals,
        "presets": list(PROFILE_PRESETS),
    }


def create_profile(
    db,
    *,
    name: str,
    slug: str | None = None,
    category: str = "Custom Niche",
    niche: str | None = None,
    description: str | None = None,
    seed_creators: list[str] | None = None,
    seed_channels: list[str] | None = None,
    keywords: list[str] | None = None,
    min_clip_seconds: int | None = None,
    max_clip_seconds: int | None = None,
    max_clips_per_video: int | None = None,
    selection_criteria: str | None = None,
    watermark_handle: str | None = None,
    framing_mode: str | None = None,
    caption_style: str | None = None,
    audio_loudnorm: bool | None = None,
    daily_post_target: int | None = None,
    review_mode: str | None = None,
    auto_sourcing_enabled: bool = False,
    auto_sourcing_inactivity_days: int = 3,
) -> dict:
    clean_name = name.strip()
    if not clean_name or len(clean_name) > 200:
        raise HTTPException(422, "Profile name must be between 1 and 200 characters.")

    resolved_slug = normalize_slug(slug) if slug and slug.strip() else _slugify(clean_name)
    if not SLUG_RE.fullmatch(resolved_slug):
        raise HTTPException(422, "Invalid profile slug.")
    if db.scalar(select(Workspace.id).where(Workspace.slug == resolved_slug)):
        raise HTTPException(409, f"A content profile with slug '{resolved_slug}' already exists.")

    preset = PRESET_BY_CATEGORY.get(category.strip().lower(), PRESET_BY_CATEGORY["custom niche"])
    min_s = min_clip_seconds if min_clip_seconds is not None else preset["min_clip_seconds"]
    max_s = max_clip_seconds if max_clip_seconds is not None else preset["max_clip_seconds"]
    if max_s < min_s:
        raise HTTPException(422, "max_clip_seconds must be greater than or equal to min_clip_seconds.")

    clean_watermark = _validate_watermark(watermark_handle)
    now = datetime.now(timezone.utc)

    ws = Workspace(name=clean_name, slug=resolved_slug, created_at=now, updated_at=now)
    db.add(ws)
    db.flush()
    ensure_default_policy(db, ws.id)

    profile = ContentProfile(
        workspace_id=ws.id,
        category=preset["category"] if category.strip().lower() in PRESET_BY_CATEGORY else category.strip()[:80],
        niche=(niche.strip() if niche and niche.strip() else preset["niche"])[:200],
        description=(description.strip() if description is not None else preset["description"])[:2000],
        status="active",
        seed_creators_json=_clean_string_list(seed_creators),
        seed_channels_json=_clean_string_list(seed_channels),
        keywords_json=_clean_string_list(keywords if keywords is not None else preset["keywords"]),
        min_clip_seconds=min_s,
        max_clip_seconds=max_s,
        max_clips_per_video=max_clips_per_video if max_clips_per_video is not None else preset["max_clips_per_video"],
        selection_criteria=(
            selection_criteria.strip() if selection_criteria is not None else preset["selection_criteria"]
        )[:2000],
        watermark_handle=clean_watermark,
        framing_mode=framing_mode or preset["framing_mode"],
        caption_style=caption_style or preset["caption_style"],
        audio_loudnorm=audio_loudnorm if audio_loudnorm is not None else preset["audio_loudnorm"],
        daily_post_target=daily_post_target if daily_post_target is not None else preset["daily_post_target"],
        review_mode=review_mode or preset["review_mode"],
        created_at=now,
        updated_at=now,
    )
    db.add(profile)
    db.add(
        LifecycleSettings(
            workspace_id=ws.id,
            version=0,
            idle_hours=24,
            original_days=90,
            clip_days=90,
            audio_days=7,
            automatic_cleanup=True,
            cleanup_frequency="daily",
        )
    )
    db.add(
        AutoSourcingConfig(
            workspace_id=ws.id,
            enabled=auto_sourcing_enabled,
            inactivity_days=max(1, min(30, int(auto_sourcing_inactivity_days))),
            max_videos_per_run=2,
            auto_approve_youtube_download=False,
            auto_queue_clipping=True,
            auto_record_rights=False,
            target_platforms_json=["YouTube Shorts"],
            updated_at=now,
        )
    )
    db.flush()
    return serialize_profile(db, ws, profile)


def update_profile(db, profile_ref: str, **updates) -> dict:
    ws = find_workspace(db, profile_ref)
    profile = ensure_profile(db, ws)
    now = datetime.now(timezone.utc)

    if updates.get("name") is not None:
        clean_name = updates["name"].strip()
        if not clean_name or len(clean_name) > 200:
            raise HTTPException(422, "Profile name must be between 1 and 200 characters.")
        ws.name = clean_name
        ws.updated_at = now

    if updates.get("status") == "archived" and ws.slug == DEFAULT_PROFILE_SLUG:
        raise HTTPException(409, "The default workspace profile cannot be archived.")

    min_s = updates.get("min_clip_seconds") if updates.get("min_clip_seconds") is not None else profile.min_clip_seconds
    max_s = updates.get("max_clip_seconds") if updates.get("max_clip_seconds") is not None else profile.max_clip_seconds
    if max_s < min_s:
        raise HTTPException(422, "max_clip_seconds must be greater than or equal to min_clip_seconds.")

    if updates.get("review_mode") and updates["review_mode"] != profile.review_mode:
        from app.services.review_policy import apply_review_mode

        policy = db.scalar(select(AutopilotPolicy).where(
            AutopilotPolicy.workspace_id == ws.id, AutopilotPolicy.is_active.is_(True)))
        if policy:
            policy.configuration = apply_review_mode(policy.configuration, updates["review_mode"])
            policy.updated_at = now

    simple_fields = (
        "category",
        "niche",
        "description",
        "status",
        "min_clip_seconds",
        "max_clip_seconds",
        "max_clips_per_video",
        "selection_criteria",
        "framing_mode",
        "caption_style",
        "audio_loudnorm",
        "daily_post_target",
        "review_mode",
    )
    for field in simple_fields:
        val = updates.get(field)
        if val is not None:
            setattr(profile, field, val)

    if "watermark_handle" in updates and updates["watermark_handle"] is not None:
        profile.watermark_handle = _validate_watermark(updates["watermark_handle"])
    elif updates.get("clear_watermark"):
        profile.watermark_handle = None

    if updates.get("seed_creators") is not None:
        profile.seed_creators_json = _clean_string_list(updates["seed_creators"])
    if updates.get("seed_channels") is not None:
        profile.seed_channels_json = _clean_string_list(updates["seed_channels"])
    if updates.get("keywords") is not None:
        profile.keywords_json = _clean_string_list(updates["keywords"])

    if updates.get("auto_sourcing_enabled") is not None or updates.get("auto_sourcing_inactivity_days") is not None:
        cfg = db.get(AutoSourcingConfig, ws.id)
        if cfg is None:
            cfg = AutoSourcingConfig(workspace_id=ws.id, updated_at=now)
        if updates.get("auto_sourcing_enabled") is not None:
            cfg.enabled = bool(updates["auto_sourcing_enabled"])
        if updates.get("auto_sourcing_inactivity_days") is not None:
            cfg.inactivity_days = max(1, min(30, int(updates["auto_sourcing_inactivity_days"])))
        cfg.updated_at = now
        db.add(cfg)

    profile.updated_at = now
    db.add_all([ws, profile])
    db.flush()
    return serialize_profile(db, ws, profile)


def archive_profile(db, profile_ref: str) -> dict:
    ws = find_workspace(db, profile_ref)
    if ws.slug == DEFAULT_PROFILE_SLUG:
        raise HTTPException(409, "The default workspace profile cannot be archived.")
    profile = ensure_profile(db, ws)
    profile.status = "archived"
    profile.updated_at = datetime.now(timezone.utc)
    db.add(profile)
    db.flush()
    return {"id": ws.id, "slug": ws.slug, "status": "archived"}


def list_active_workspace_ids(db) -> list[str]:
    """Return all non-archived, non-paused workspace IDs for multi-profile worker orchestration."""
    workspaces = db.scalars(select(Workspace).order_by(Workspace.created_at.asc())).all()
    active_ids: list[str] = []
    for ws in workspaces:
        profile = db.get(ContentProfile, ws.id)
        if profile is None or profile.status == "active":
            active_ids.append(ws.id)
    return active_ids
