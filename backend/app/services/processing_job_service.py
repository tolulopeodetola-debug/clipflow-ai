import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, update, text, func

from app.db.session import SessionLocal
from app.models import ContentProfile, ProcessingJob, Video, Workspace


ACTIVE_STATUSES = ("queued", "running")
RETRYABLE_STATUSES = ("failed", "interrupted")


def utc_now():
    return datetime.now(timezone.utc)


def serialize_timestamp(value):
    if value is None:
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.isoformat()


def normalize_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(
            status_code=400,
            detail="Invalid identifier.",
        )


def serialize_job(job: ProcessingJob) -> dict:
    return {
        "job_id": job.id,
        "video_id": job.video_id,
        "status": job.status,
        "current_stage": job.current_stage,
        "progress": job.progress,
        "max_clips": job.max_clips,
        "language": job.language,
        "attempt_count": job.attempt_count,
        "error_message": job.error_message,
        "created_at": serialize_timestamp(job.created_at),
        "updated_at": serialize_timestamp(job.updated_at),
        "started_at": serialize_timestamp(job.started_at),
        "finished_at": serialize_timestamp(job.finished_at),
    }


def begin_queue_transaction(db):
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))


def create_job(
    video_id: str,
    max_clips: int = 5,
    language: str | None = None,
) -> dict:

    video_id = normalize_id(video_id)

    if not 1 <= max_clips <= 10:
        raise HTTPException(
            status_code=400,
            detail="max_clips must be between 1 and 10.",
        )

    if language is not None:
        language = language.strip().lower()

        if not 2 <= len(language) <= 10:
            raise HTTPException(
                status_code=400,
                detail="Invalid transcription language.",
            )

    with SessionLocal() as db:

        begin_queue_transaction(db)

        video = db.get(Video, video_id)

        if video is None:
            raise HTTPException(
                status_code=404,
                detail="Video not found.",
            )

        existing_job = db.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.video_id == video_id,
                ProcessingJob.status.in_(ACTIVE_STATUSES),
            )
            .order_by(ProcessingJob.created_at.desc())
        )

        if existing_job is not None:
            raise HTTPException(
                status_code=409,
                detail="An active processing job already exists.",
            )

        job = ProcessingJob(
            video_id=video_id,
            max_clips=max_clips,
            language=language,
            status="queued",
            current_stage="pending",
            progress=0,
        )

        db.add(job)
        db.flush()

        result = serialize_job(job)

        db.commit()

        return result


def get_job(job_id: str) -> dict:

    job_id = normalize_id(job_id)

    with SessionLocal() as db:

        job = db.get(ProcessingJob, job_id)

        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Processing job not found.",
            )

        return serialize_job(job)


def list_jobs(video_id: str | None = None, db=None) -> list[dict]:
    from contextlib import nullcontext
    from app.services.profile_context import active_workspace_filter_id

    ctx = nullcontext(db) if db is not None else SessionLocal()
    with ctx as session:

        statement = select(ProcessingJob).join(Video, ProcessingJob.video_id == Video.id)

        ws_id = active_workspace_filter_id(session)
        if ws_id is not None:
            statement = statement.where(Video.workspace_id == ws_id)

        if video_id is not None:
            video_id = normalize_id(video_id)

            statement = statement.where(
                ProcessingJob.video_id == video_id
            )

        statement = statement.order_by(
            ProcessingJob.created_at.desc(),
            ProcessingJob.id.desc(),
        )

        jobs = session.scalars(statement).all()

        return [serialize_job(job) for job in jobs]


def _running_workspaces(db):
    return db.scalars(
        select(Video.workspace_id).join(ProcessingJob, ProcessingJob.video_id == Video.id)
        .where(ProcessingJob.status == "running")
    ).all()


def _next_profile_job(db, excluded):
    # Least recently served brand first, FIFO within each brand.
    history = (
        select(Video.workspace_id, func.max(ProcessingJob.started_at).label("last_start"))
        .join(ProcessingJob, ProcessingJob.video_id == Video.id)
        .where(ProcessingJob.started_at.is_not(None))
        .group_by(Video.workspace_id).subquery()
    )
    return db.execute(
        select(ProcessingJob, Workspace.id, Workspace.slug, ContentProfile.max_clips_per_video)
        .join(Video, Video.id == ProcessingJob.video_id)
        .join(Workspace, Workspace.id == Video.workspace_id)
        .outerjoin(ContentProfile, ContentProfile.workspace_id == Video.workspace_id)
        .outerjoin(history, history.c.workspace_id == Video.workspace_id)
        .where(
            ProcessingJob.status == "queued",
            Video.workspace_id.not_in(excluded),
            ContentProfile.status.is_(None) | (ContentProfile.status == "active"),
        )
        .order_by(history.c.last_start.asc().nulls_first(),
                  ProcessingJob.created_at.asc(), ProcessingJob.id.asc())
        .limit(1)
    ).one_or_none()


def preview_claims(capacity: int = 1) -> dict:
    """Read the current queue without locking the worker, recovering or starting jobs."""
    from app.services.worker_controls import paused

    with SessionLocal() as db:
        db.execute(text("BEGIN"))
        running = _running_workspaces(db)
        excluded = list(running)
        generation_paused = paused("generation")
        planned = []
        while not generation_paused and len(excluded) < capacity:
            row = _next_profile_job(db, excluded)
            if row is None:
                break
            job, workspace_id, slug, _ = row
            planned.append({"profile": slug, "job_id": job.id})
            excluded.append(workspace_id)
        return {"dry_run": True, "concurrency": capacity, "running": len(running),
                "generation_paused": generation_paused, "planned": planned}


def claim_next_job(capacity: int = 1) -> dict | None:
    from app.services.worker_controls import paused

    with SessionLocal() as db:
        # BEGIN IMMEDIATE serializes all capacity checks and the claim itself.
        begin_queue_transaction(db)
        if paused("generation"):
            return None
        running = _running_workspaces(db)
        if len(running) >= capacity:
            return None
        row = _next_profile_job(db, running)
        if row is None:
            return None

        job, workspace_id, slug, clip_limit = row
        if clip_limit is not None and job.attempt_count == 0:
            job.max_clips = min(job.max_clips, clip_limit)
        job.status = "running"
        job.current_stage = "starting"
        job.progress = 0
        job.attempt_count += 1
        job.started_at = utc_now()
        job.finished_at = None
        job.error_message = None
        job.updated_at = utc_now()

        db.flush()

        result = serialize_job(job)

        db.commit()

        # Internal routing data only. Public job responses use serialize_job.
        return {**result, "workspace_id": workspace_id, "profile_slug": slug}


def update_job_progress(
    job_id: str,
    stage: str,
    progress: int,
) -> dict:

    job_id = normalize_id(job_id)

    if not 0 <= progress <= 99:
        raise HTTPException(
            status_code=400,
            detail="Running job progress must be between 0 and 99.",
        )

    if not stage or len(stage) > 50:
        raise HTTPException(
            status_code=400,
            detail="Invalid processing stage.",
        )

    with SessionLocal() as db:

        begin_queue_transaction(db)

        job = db.get(ProcessingJob, job_id)

        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Processing job not found.",
            )

        if job.status != "running":
            raise HTTPException(
                status_code=409,
                detail="Only running jobs can be updated.",
            )

        if progress < job.progress:
            raise HTTPException(
                status_code=409,
                detail="Job progress cannot move backwards.",
            )

        job.current_stage = stage
        job.progress = progress
        job.updated_at = utc_now()

        db.flush()

        result = serialize_job(job)

        db.commit()

        return result


def complete_job(job_id: str) -> dict:

    job_id = normalize_id(job_id)

    with SessionLocal() as db:

        begin_queue_transaction(db)

        job = db.get(ProcessingJob, job_id)

        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Processing job not found.",
            )

        if job.status != "running":
            raise HTTPException(
                status_code=409,
                detail="Only running jobs can be completed.",
            )

        job.status = "completed"
        job.current_stage = "completed"
        job.progress = 100
        job.finished_at = utc_now()
        job.updated_at = utc_now()
        job.error_message = None

        db.flush()

        result = serialize_job(job)

        db.commit()

        return result


def fail_job(
    job_id: str,
    error_message: str,
) -> dict:

    job_id = normalize_id(job_id)

    with SessionLocal() as db:

        begin_queue_transaction(db)

        job = db.get(ProcessingJob, job_id)

        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Processing job not found.",
            )

        if job.status != "running":
            raise HTTPException(
                status_code=409,
                detail="Only running jobs can be failed.",
            )

        job.status = "failed"
        job.error_message = str(error_message)[:2000]
        job.finished_at = utc_now()
        job.updated_at = utc_now()

        db.flush()

        result = serialize_job(job)

        db.commit()

        return result


def retry_job(job_id: str) -> dict:

    job_id = normalize_id(job_id)

    with SessionLocal() as db:

        begin_queue_transaction(db)

        job = db.get(ProcessingJob, job_id)

        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Processing job not found.",
            )

        if job.status not in RETRYABLE_STATUSES:
            raise HTTPException(
                status_code=409,
                detail="Only failed or interrupted jobs can be retried.",
            )

        active_job = db.scalar(
            select(ProcessingJob.id)
            .where(
                ProcessingJob.video_id == job.video_id,
                ProcessingJob.status.in_(ACTIVE_STATUSES),
                ProcessingJob.id != job.id,
            )
            .limit(1)
        )

        if active_job is not None:
            raise HTTPException(
                status_code=409,
                detail="Another active job exists for this video.",
            )

        job.status = "queued"
        job.current_stage = "pending"
        job.progress = 0
        job.error_message = None
        job.started_at = None
        job.finished_at = None
        job.updated_at = utc_now()

        db.flush()

        result = serialize_job(job)

        db.commit()

        return result


def recover_interrupted_jobs() -> int:

    with SessionLocal() as db:

        begin_queue_transaction(db)

        result = db.execute(
            update(ProcessingJob)
            .where(ProcessingJob.status == "running")
            .values(
                status="interrupted",
                error_message="Worker stopped before job completion.",
                finished_at=utc_now(),
                updated_at=utc_now(),
            )
        )

        count = result.rowcount

        db.commit()

        return count
