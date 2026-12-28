"""30-day Quarantine Bin folder management with restore and tombstone-preserving purge.

Below-threshold clips are moved cleanly into storage/quarantine/<clip_id>/ so they
do not clutter active production while remaining recoverable for 30 days. After
30 days, expired unpinned quarantined clips are purged with CleanupEvent tombstones.
"""
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import shutil

from sqlalchemy import event, select

from app.models import (
    Candidate, ClipAutopilot, PanelSession,
    CleanupEvent,
    ClipAsset,
    ProcessingJob,
    PublishingHandoff,
    QuarantinedClip,
    SourceProtection,
    Video,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
STORAGE_DIR = BACKEND_DIR / "storage"
DEFAULT_QUARANTINE_DAYS = 30


class QuarantineError(ValueError):
    """Quarantine action blocked by safety, pin, handoff, or path constraint."""


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _safe_resolve(raw_path: str, storage_dir: Path, backend_dir: Path) -> Path:
    p = Path(raw_path)
    raw = p if p.is_absolute() else backend_dir / p
    target = raw.resolve()
    if raw != target or not target.is_relative_to(storage_dir.resolve()):
        raise QuarantineError("Unsafe storage path or symlink.")
    return target


def _move(db, source, destination):
    if destination.exists() or destination.is_symlink():
        raise QuarantineError("Destination already exists. No file was overwritten.")
    shutil.move(str(source),str(destination))
    db.info.setdefault("clipflow_moves",[]).append((source,destination))
    if not db.info.get("clipflow_move_hooks"):
        db.info["clipflow_move_hooks"] = True
        event.listen(db,"after_rollback",_undo_moves)
        event.listen(db,"after_commit",_forget_moves)


def _undo_moves(db):
    for source,destination in reversed(db.info.pop("clipflow_moves",[])):
        if destination.is_file() and not source.exists():
            source.parent.mkdir(parents=True,exist_ok=True)
            shutil.move(str(destination),str(source))


def _forget_moves(db):
    db.info.pop("clipflow_moves",None)


def protected(db, workspace, clip):
    if clip.review_status == "approved" or db.scalar(select(ClipAutopilot.id).where(
            ClipAutopilot.clip_asset_id==clip.id, ClipAutopilot.human_hold_active.is_(True))):
        return True
    latest = set()
    for row in db.scalars(select(PanelSession).where(PanelSession.workspace_id==workspace,
            PanelSession.clip_asset_id==clip.id).order_by(PanelSession.created_at.desc(),PanelSession.id.desc())):
        if row.platform not in latest and (row.human_override_verdict or row.verdict) == "nominated":
            return True
        latest.add(row.platform)
    return False


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _clip_video(db, workspace: str, clip_id: str) -> tuple[ClipAsset, Video]:
    row = db.execute(
        select(ClipAsset, Video)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(ClipAsset.id == clip_id, Video.workspace_id == workspace)
    ).first()
    if not row:
        raise QuarantineError("Clip not found in workspace.")
    return row


def serialize_quarantine(row: QuarantinedClip, *, clip_title: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    delete_after = _as_utc(row.delete_after_at)
    remaining_seconds = max(0.0, (delete_after - now).total_seconds())
    days_remaining = round(remaining_seconds / 86400.0, 1)
    return {
        "id": row.id,
        "clip_asset_id": row.clip_asset_id,
        "clip_title": clip_title,
        "panel_session_id": row.panel_session_id,
        "status": row.status,
        "reason": row.reason,
        "file_size_bytes": row.file_size_bytes,
        "sha256": row.sha256,
        "original_clip_path": row.original_clip_path,
        "quarantine_clip_path": row.quarantine_clip_path,
        "quarantined_at": _utc(row.quarantined_at),
        "delete_after_at": _utc(row.delete_after_at),
        "days_remaining": days_remaining if row.status == "quarantined" else 0.0,
        "expired": row.status == "quarantined" and now >= delete_after,
        "restored_at": _utc(row.restored_at),
        "purged_at": _utc(row.purged_at),
    }


def quarantine_clip(
    db,
    workspace: str,
    clip_id: str,
    *,
    reason: str,
    panel_session_id: str | None = None,
    retention_days: int = DEFAULT_QUARANTINE_DAYS,
    now: datetime | None = None,
    storage_dir: Path | None = None,
    backend_dir: Path | None = None,
) -> dict:
    """Move a clip's MP4 & ASS files into storage/quarantine/<clip_id>/ with a 30-day TTL."""
    now = now or datetime.now(timezone.utc)
    storage_dir = (storage_dir or STORAGE_DIR).resolve()
    backend_dir = (backend_dir or storage_dir.parent).resolve()

    clip, video = _clip_video(db, workspace, clip_id)

    if protected(db,workspace,clip):
        raise QuarantineError("An approval, hold or another platform nomination protects this clip.")
    # Protect pinned sources and clips with durable publishing handoffs
    pin = db.get(SourceProtection, video.id)
    if pin and pin.pinned:
        raise QuarantineError("Source video is pinned and cannot be moved to quarantine.")
    if db.scalar(select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.clip_asset_id == clip.id)):
        raise QuarantineError("Clip has a durable publishing handoff and cannot be quarantined.")

    existing = db.scalar(
        select(QuarantinedClip).where(
            QuarantinedClip.clip_asset_id == clip.id,
            QuarantinedClip.status == "quarantined",
        )
    )
    if existing:
        return serialize_quarantine(existing, clip_title=clip.title, now=now)

    src_mp4 = _safe_resolve(clip.clip_path, storage_dir, backend_dir)
    if (not src_mp4.is_relative_to(storage_dir/"processing_results") or src_mp4.suffix != ".mp4"
            or not src_mp4.is_file() or src_mp4.is_symlink()):
        raise QuarantineError("Clip MP4 file is unavailable on disk.")

    q_dir = (storage_dir / "quarantine" / clip.id).resolve()
    if q_dir != storage_dir/"quarantine"/clip.id:
        raise QuarantineError("Invalid quarantine destination.")
    q_dir.mkdir(parents=True, exist_ok=True)

    dst_mp4 = q_dir / src_mp4.name
    digest = _sha256(src_mp4)
    size_bytes = src_mp4.stat().st_size
    if clip.caption_path:
        caption = _safe_resolve(clip.caption_path, storage_dir, backend_dir)
        if caption.parent != src_mp4.parent or caption.suffix != ".ass" or (q_dir/caption.name).exists():
            raise QuarantineError("Invalid or conflicting caption path.")
    _move(db, src_mp4, dst_mp4)

    orig_caption = clip.caption_path
    q_caption_rel = None
    if orig_caption:
        src_ass = _safe_resolve(orig_caption, storage_dir, backend_dir)
        if src_ass.is_file() and not src_ass.is_symlink():
            dst_ass = q_dir / src_ass.name
            _move(db, src_ass, dst_ass)
            q_caption_rel = str(dst_ass.relative_to(backend_dir))

    orig_clip_rel = clip.clip_path
    q_clip_rel = str(dst_mp4.relative_to(backend_dir))

    # Update clip asset paths so preview still works inside quarantine and mark rejected
    clip.clip_path = q_clip_rel
    if q_caption_rel:
        clip.caption_path = q_caption_rel
    if clip.review_status in {"pending_review", "not_ready"}:
        clip.review_status = "rejected"
    clip.updated_at = now

    record = QuarantinedClip(
        workspace_id=workspace,
        clip_asset_id=clip.id,
        panel_session_id=panel_session_id,
        original_clip_path=orig_clip_rel,
        quarantine_clip_path=q_clip_rel,
        original_caption_path=orig_caption,
        quarantine_caption_path=q_caption_rel,
        file_size_bytes=size_bytes,
        sha256=digest,
        reason=reason[:500],
        status="quarantined",
        quarantined_at=now,
        delete_after_at=now + timedelta(days=max(1, int(retention_days))),
    )
    db.add_all([clip, record])
    db.flush()
    return serialize_quarantine(record, clip_title=clip.title, now=now)


def restore_quarantined_clip(
    db,
    workspace: str,
    clip_id: str,
    *,
    now: datetime | None = None,
    storage_dir: Path | None = None,
    backend_dir: Path | None = None,
) -> dict:
    """Restore a quarantined clip back to its original storage path before day 30."""
    now = now or datetime.now(timezone.utc)
    storage_dir = (storage_dir or STORAGE_DIR).resolve()
    backend_dir = (backend_dir or storage_dir.parent).resolve()

    clip, _ = _clip_video(db, workspace, clip_id)
    record = db.scalar(
        select(QuarantinedClip)
        .where(
            QuarantinedClip.workspace_id == workspace,
            QuarantinedClip.clip_asset_id == clip.id,
            QuarantinedClip.status == "quarantined",
        )
        .order_by(QuarantinedClip.quarantined_at.desc())
        .limit(1)
    )
    if not record:
        raise QuarantineError("Clip is not currently in quarantine.")

    q_mp4 = _safe_resolve(record.quarantine_clip_path, storage_dir, backend_dir)
    orig_mp4 = _safe_resolve(record.original_clip_path, storage_dir, backend_dir)
    if not q_mp4.is_file() or q_mp4.is_symlink():
        raise QuarantineError("Quarantined media file is missing on disk.")
    orig_mp4.parent.mkdir(parents=True, exist_ok=True)
    if (q_mp4.parent != storage_dir/"quarantine"/clip.id or _sha256(q_mp4)!=record.sha256
            or not orig_mp4.is_relative_to(storage_dir/"processing_results")):
        raise QuarantineError("Quarantine file failed integrity checks.")
    _move(db,q_mp4,orig_mp4)

    if record.quarantine_caption_path and record.original_caption_path:
        q_ass = _safe_resolve(record.quarantine_caption_path, storage_dir, backend_dir)
        orig_ass = _safe_resolve(record.original_caption_path, storage_dir, backend_dir)
        if q_ass.is_file() and not q_ass.is_symlink():
            orig_ass.parent.mkdir(parents=True, exist_ok=True)
            _move(db,q_ass,orig_ass)
        clip.caption_path = record.original_caption_path

    # Remove empty quarantine clip directory if clean
    try:
        q_mp4.parent.rmdir()
    except OSError:
        pass

    clip.clip_path = record.original_clip_path
    if clip.review_status == "rejected":
        clip.review_status = "pending_review"
    clip.updated_at = now
    record.status = "restored"
    record.restored_at = now
    db.add_all([clip, record])
    db.flush()
    return serialize_quarantine(record, clip_title=clip.title, now=now)


def list_quarantined(db, workspace: str, *, include_history: bool = False, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    query = (
        select(QuarantinedClip, ClipAsset.title)
        .join(ClipAsset, ClipAsset.id == QuarantinedClip.clip_asset_id)
        .where(QuarantinedClip.workspace_id == workspace)
    )
    if not include_history:
        query = query.where(QuarantinedClip.status == "quarantined")
    rows = db.execute(query.order_by(QuarantinedClip.delete_after_at.asc())).all()
    return [serialize_quarantine(rec, clip_title=title, now=now) for rec, title in rows]


def execute_quarantine_purge(
    db,
    workspace: str,
    *,
    dry_run: bool = True,
    now: datetime | None = None,
    storage_dir: Path | None = None,
    backend_dir: Path | None = None,
) -> dict:
    """Preview or purge quarantined clips past their 30-day window with audit tombstones."""
    now = now or datetime.now(timezone.utc)
    storage_dir = (storage_dir or STORAGE_DIR).resolve()
    backend_dir = (backend_dir or storage_dir.parent).resolve()

    rows = db.execute(
        select(QuarantinedClip, ClipAsset, Video)
        .join(ClipAsset, ClipAsset.id == QuarantinedClip.clip_asset_id)
        .join(Candidate, Candidate.id == ClipAsset.candidate_id)
        .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
        .join(Video, Video.id == ProcessingJob.video_id)
        .where(
            QuarantinedClip.workspace_id == workspace,
            QuarantinedClip.status == "quarantined",
        )
        .order_by(QuarantinedClip.delete_after_at.asc())
    ).all()

    eligible = []
    purged_count = 0
    reclaimed_bytes = 0

    for record, clip, video in rows:
        if (protected(db,workspace,clip) or clip.review_status!="rejected"
                or clip.clip_path != record.quarantine_clip_path or video.workspace_id!=workspace
                or db.scalar(select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.clip_asset_id==clip.id))):
            continue
        if now < max(_as_utc(record.delete_after_at),_as_utc(record.quarantined_at)+timedelta(days=30)):
            continue
        pin = db.get(SourceProtection, video.id)
        if pin and pin.pinned:
            continue

        q_mp4 = _safe_resolve(record.quarantine_clip_path, storage_dir, backend_dir)
        if q_mp4.parent != storage_dir/"quarantine"/clip.id or q_mp4.suffix!=".mp4":
            continue
        if record.quarantine_caption_path:
            caption = _safe_resolve(record.quarantine_caption_path,storage_dir,backend_dir)
            if caption.parent != q_mp4.parent or caption.suffix != ".ass" or clip.caption_path != record.quarantine_caption_path:
                continue
        exists = q_mp4.is_file() and not q_mp4.is_symlink()
        if not exists or not record.sha256 or _sha256(q_mp4)!=record.sha256:
            continue
        size = q_mp4.stat().st_size if exists else record.file_size_bytes

        item = {
            "quarantine_id": record.id,
            "clip_asset_id": clip.id,
            "clip_title": clip.title,
            "relative_path": record.quarantine_clip_path,
            "file_size_bytes": size,
            "reason": f"Quarantine 30-day retention expired ({record.reason})",
            "status": "planned" if dry_run else ("deleted" if exists else "missing"),
        }
        eligible.append(item)

        if not dry_run:
            tombstone = CleanupEvent(
                workspace_id=workspace,
                executed_at=now,
                dry_run=False,
                artifact_type="published_clip",
                video_id=video.id,
                clip_asset_id=clip.id,
                relative_path=record.quarantine_clip_path,
                file_size_bytes=size,
                sha256=record.sha256,
                reason=item["reason"][:200],
                status="deleted" if exists else "missing",
                tombstone_json={
                    "quarantine_id": record.id,
                    "panel_session_id": record.panel_session_id,
                    "clip_title": clip.title,
                    "original_clip_path": record.original_clip_path,
                    "quarantine_reason": record.reason,
                },
            )
            db.add(tombstone)
            if exists:
                q_mp4.unlink()
                purged_count += 1
                reclaimed_bytes += size
            if record.quarantine_caption_path:
                q_ass = _safe_resolve(record.quarantine_caption_path, storage_dir, backend_dir)
                if q_ass.is_file() and not q_ass.is_symlink():
                    q_ass.unlink()
            try:
                q_mp4.parent.rmdir()
            except OSError:
                pass
            record.status = "purged"
            record.purged_at = now
            db.add(record)
            db.flush()

    return {
        "as_of": _utc(now),
        "dry_run": dry_run,
        "eligible_count": len(eligible),
        "purged_count": purged_count,
        "reclaimed_bytes": reclaimed_bytes,
        "eligible_bytes": sum(item["file_size_bytes"] for item in eligible),
        "items": eligible,
    }
