"""Retention planner and auditable storage cleanup with tombstone preservation.

Defaults (R12): automatic_cleanup=True, 90d originals, 90d published clips, 7d
intermediate audio, daily frequency. Never deletes active, pinned, pending,
held, or unverified media. Retains canonical DB rows, fingerprints, decisions,
and analytics snapshots across cleanup.
"""
import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from app.api.lifecycle import settings as lifecycle_settings
from app.models import (
    CleanupEvent,
    ClipAsset,
    ClipAutopilot,
    DeliveryEvent,
    Destination,
    ExportPlan,
    ProcessingJob,
    PublishingHandoff,
    SourceEntry,
    SourceProtection,
    Video,
)
from app.services.clip_library_service import clip_query

BACKEND_DIR = Path(__file__).resolve().parents[2]
STORAGE_DIR = BACKEND_DIR / "storage"


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _safe_file(path: Path, root: Path) -> Path | None:
    if not path.exists() or not path.is_file() or path.is_symlink():
        return None
    try:
        resolved = path.resolve()
        resolved_root = root.resolve()
        if not resolved.is_relative_to(resolved_root):
            return None
        return resolved
    except OSError:
        return None


def _file_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _verified_clip_publications(db, workspace: str) -> dict[str, list[dict]]:
    """Map clip_asset_id -> list of verified delivery records."""
    latest_seq = (
        select(
            DeliveryEvent.plan_id,
            func.max(DeliveryEvent.sequence).label("seq"),
        )
        .group_by(DeliveryEvent.plan_id)
        .subquery()
    )
    rows = db.execute(
        select(
            PublishingHandoff.clip_asset_id,
            DeliveryEvent.remote_id,
            DeliveryEvent.recorded_at,
            Destination.platform,
            ExportPlan.id,
        )
        .join(ExportPlan, ExportPlan.handoff_id == PublishingHandoff.id)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .join(
            latest_seq,
            latest_seq.c.plan_id == ExportPlan.id,
        )
        .join(
            DeliveryEvent,
            (DeliveryEvent.plan_id == latest_seq.c.plan_id)
            & (DeliveryEvent.sequence == latest_seq.c.seq),
        )
        .where(
            PublishingHandoff.workspace_id == workspace,
            Destination.workspace_id == workspace,
            DeliveryEvent.state == "verified",
        )
    ).all()
    by_clip: dict[str, list[dict]] = {}
    for clip_id, remote_id, recorded_at, platform, plan_id in rows:
        by_clip.setdefault(clip_id, []).append({
            "plan_id": plan_id,
            "platform": platform,
            "remote_id": remote_id,
            "verified_at": _as_utc(recorded_at),
        })
    return by_clip


def _unverified_planned_clips(db, workspace: str, verified_plan_ids: set[str]) -> set[str]:
    rows = db.execute(
        select(PublishingHandoff.clip_asset_id, ExportPlan.id)
        .join(ExportPlan, ExportPlan.handoff_id == PublishingHandoff.id)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .where(
            PublishingHandoff.workspace_id == workspace,
            Destination.workspace_id == workspace,
            ExportPlan.status == "planned",
        )
    ).all()
    return {clip_id for clip_id, plan_id in rows if plan_id not in verified_plan_ids}


def plan_cleanup(
    db,
    workspace: str,
    *,
    now: datetime | None = None,
    storage_dir: Path | None = None,
    backend_dir: Path | None = None,
) -> dict:
    """Compute exact deletable files and per-source protection reasons (read-only)."""
    now = now or datetime.now(timezone.utc)
    storage_dir = (storage_dir or STORAGE_DIR).resolve()
    backend_dir = (backend_dir or storage_dir.parent).resolve()
    prefs = lifecycle_settings(db, workspace)

    pins = set(
        db.scalars(
            select(SourceProtection.video_id)
            .join(Video)
            .where(Video.workspace_id == workspace, SourceProtection.pinned.is_(True))
        ).all()
    )

    jobs_by_video: dict[str, list[ProcessingJob]] = {}
    for job in db.scalars(
        select(ProcessingJob).join(Video).where(Video.workspace_id == workspace)
    ).all():
        jobs_by_video.setdefault(job.video_id, []).append(job)

    verified_by_clip = _verified_clip_publications(db, workspace)
    verified_plan_ids = {
        rec["plan_id"] for recs in verified_by_clip.values() for rec in recs
    }
    unverified_planned_clips = _unverified_planned_clips(db, workspace, verified_plan_ids)

    clips_by_video: dict[str, list[tuple[ClipAsset, ClipAutopilot | None]]] = {}
    for clip, _, _, video, autopilot in db.execute(
        clip_query()
        .add_columns(ClipAutopilot)
        .outerjoin(ClipAutopilot, ClipAutopilot.clip_asset_id == ClipAsset.id)
        .where(Video.workspace_id == workspace)
    ).all():
        clips_by_video.setdefault(video.id, []).append((clip, autopilot))

    source_entries_by_video: dict[str, SourceEntry] = {}
    for entry in db.scalars(
        select(SourceEntry)
        .where(SourceEntry.workspace_id == workspace, SourceEntry.video_id.is_not(None))
        .order_by(SourceEntry.created_at.desc())
    ).all():
        source_entries_by_video.setdefault(entry.video_id, entry)

    candidates: list[dict] = []
    videos = db.scalars(
        select(Video).where(Video.workspace_id == workspace).order_by(Video.id)
    ).all()

    for video in videos:
        vid_jobs = jobs_by_video.get(video.id, [])
        vid_clips = clips_by_video.get(video.id, [])
        entry = source_entries_by_video.get(video.id)
        pinned = video.id in pins
        has_active_job = any(j.status in {"queued", "running", "interrupted", "failed"} for j in vid_jobs)
        has_pending_review = any(
            clip.review_status in {"pending_review", "not_ready"} or (ap and ap.human_hold_active)
            for clip, ap in vid_clips
        )
        has_unverified_plan = any(clip.id in unverified_planned_clips for clip, _ in vid_clips)

        # 1. Intermediate audio (7d default): eligible when not pinned, all jobs completed, no pending review
        if not pinned and not has_active_job and not has_pending_review and vid_jobs:
            latest_finish = max(
                (_as_utc(j.finished_at or j.updated_at or j.created_at) for j in vid_jobs),
                default=_as_utc(video.created_at),
            )
            audio_threshold = latest_finish + timedelta(days=prefs.audio_days)
            if now >= audio_threshold:
                audio_path = storage_dir / "audio" / f"{video.id}.wav"
                safe = _safe_file(audio_path, storage_dir)
                if safe is not None:
                    candidates.append({
                        "artifact_type": "intermediate_audio",
                        "video_id": video.id,
                        "clip_asset_id": None,
                        "relative_path": str(safe.relative_to(backend_dir)),
                        "file_size_bytes": safe.stat().st_size,
                        "sha256": _file_sha256(safe),
                        "reason": f"Intermediate audio exceeded {prefs.audio_days}-day retention after job completion",
                        "tombstone": {
                            "original_filename": video.original_filename,
                            "source_identity": entry.identity if entry else None,
                            "creator": entry.creator if entry else None,
                            "niche": entry.niche if entry else None,
                        },
                    })

        # 2. Published clips (90d default): require verified publication and no pending plan/hold
        all_clips_verified_and_aged = bool(vid_clips)
        for clip, autopilot in vid_clips:
            verifications = verified_by_clip.get(clip.id, [])
            if (
                pinned
                or has_active_job
                or clip.review_status in {"pending_review", "not_ready"}
                or (autopilot and autopilot.human_hold_active)
                or clip.id in unverified_planned_clips
                or not verifications
            ):
                all_clips_verified_and_aged = False
                continue

            latest_verified = max(v["verified_at"] for v in verifications)
            clip_threshold = latest_verified + timedelta(days=prefs.clip_days)
            if now < clip_threshold:
                all_clips_verified_and_aged = False
                continue

            clip_file = backend_dir / clip.clip_path
            safe = _safe_file(clip_file, storage_dir)
            if safe is not None:
                candidates.append({
                    "artifact_type": "published_clip",
                    "video_id": video.id,
                    "clip_asset_id": clip.id,
                    "relative_path": str(safe.relative_to(backend_dir)),
                    "file_size_bytes": safe.stat().st_size,
                    "sha256": _file_sha256(safe),
                    "reason": f"Verified published clip exceeded {prefs.clip_days}-day retention",
                    "tombstone": {
                        "clip_title": clip.title,
                        "review_status": clip.review_status,
                        "quality_status": clip.quality_status,
                        "remote_publications": [
                            {
                                "platform": v["platform"],
                                "remote_id": v["remote_id"],
                                "verified_at": _utc(v["verified_at"]),
                            }
                            for v in verifications
                        ],
                    },
                })

        # 3. Original video (90d default): require not pinned, no active jobs/pending review/plans,
        # all derived clips verified & aged, and original age >= original_days
        orig_threshold = _as_utc(video.created_at) + timedelta(days=prefs.original_days)
        if (
            not pinned
            and not has_active_job
            and not has_pending_review
            and not has_unverified_plan
            and all_clips_verified_and_aged
            and now >= orig_threshold
        ):
            orig_path = storage_dir / "uploads" / video.stored_filename
            safe = _safe_file(orig_path, storage_dir)
            if safe is not None:
                candidates.append({
                    "artifact_type": "original_video",
                    "video_id": video.id,
                    "clip_asset_id": None,
                    "relative_path": str(safe.relative_to(backend_dir)),
                    "file_size_bytes": safe.stat().st_size,
                    "sha256": _file_sha256(safe),
                    "reason": f"Original source exceeded {prefs.original_days}-day retention after verified publication",
                    "tombstone": {
                        "original_filename": video.original_filename,
                        "stored_filename": video.stored_filename,
                        "source_identity": entry.identity if entry else None,
                        "creator": entry.creator if entry else None,
                        "niche": entry.niche if entry else None,
                    },
                })

    return {
        "as_of": _utc(now),
        "dry_run": True,
        "automatic_cleanup": bool(prefs.automatic_cleanup),
        "cleanup_frequency": prefs.cleanup_frequency,
        "eligible_count": len(candidates),
        "reclaimable_bytes": sum(c["file_size_bytes"] for c in candidates),
        "items": candidates,
    }


def serialize_cleanup_event(row: CleanupEvent) -> dict:
    return {
        "id": row.id,
        "executed_at": _utc(row.executed_at),
        "dry_run": row.dry_run,
        "artifact_type": row.artifact_type,
        "video_id": row.video_id,
        "clip_asset_id": row.clip_asset_id,
        "relative_path": row.relative_path,
        "file_size_bytes": row.file_size_bytes,
        "sha256": row.sha256,
        "reason": row.reason,
        "status": row.status,
        "tombstone": row.tombstone_json,
    }


def cleanup_history(db, workspace: str, *, limit: int = 30) -> list[dict]:
    rows = db.scalars(
        select(CleanupEvent)
        .where(CleanupEvent.workspace_id == workspace)
        .order_by(CleanupEvent.executed_at.desc(), CleanupEvent.id.desc())
        .limit(limit)
    ).all()
    return [serialize_cleanup_event(r) for r in rows]


def execute_cleanup(
    db,
    workspace: str,
    *,
    dry_run: bool = True,
    now: datetime | None = None,
    storage_dir: Path | None = None,
    backend_dir: Path | None = None,
) -> dict:
    """Record tombstones and (only when dry_run=False) unlink verified expired files."""
    now = now or datetime.now(timezone.utc)
    storage_dir = (storage_dir or STORAGE_DIR).resolve()
    backend_dir = (backend_dir or storage_dir.parent).resolve()
    plan = plan_cleanup(db, workspace, now=now, storage_dir=storage_dir, backend_dir=backend_dir)

    events = []
    deleted_count = 0
    reclaimed_bytes = 0

    for item in plan["items"]:
        target = _safe_file(backend_dir / item["relative_path"], storage_dir)
        if dry_run:
            status = "planned" if target is not None else "missing"
        elif target is None:
            status = "missing"
        else:
            status = "deleted"

        event = CleanupEvent(
            workspace_id=workspace,
            executed_at=now,
            dry_run=dry_run,
            artifact_type=item["artifact_type"],
            video_id=item["video_id"],
            clip_asset_id=item["clip_asset_id"],
            relative_path=item["relative_path"],
            file_size_bytes=item["file_size_bytes"],
            sha256=item["sha256"],
            reason=item["reason"][:200],
            status=status,
            tombstone_json=item["tombstone"],
        )
        db.add(event)
        db.flush()

        if not dry_run and status == "deleted" and target is not None:
            target.unlink()
            deleted_count += 1
            reclaimed_bytes += item["file_size_bytes"]

        events.append(serialize_cleanup_event(event))

    return {
        "as_of": _utc(now),
        "dry_run": dry_run,
        "deleted_count": deleted_count,
        "reclaimed_bytes": reclaimed_bytes,
        "events": events,
    }
