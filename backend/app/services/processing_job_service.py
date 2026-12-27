import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, update, text

from app.db.session import SessionLocal
from app.models import Video, ProcessingJob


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


def claim_next_job() -> dict | None:

    with SessionLocal() as db:

        begin_queue_transaction(db)

        from app.services.worker_controls import paused
        if paused("generation"):
            return None

        running_job = db.scalar(
            select(ProcessingJob.id)
            .where(ProcessingJob.status == "running")
            .limit(1)
        )

        if running_job is not None:
            return None

        job = db.scalar(
            select(ProcessingJob)
            .where(ProcessingJob.status == "queued")
            .order_by(
                ProcessingJob.created_at.asc(),
                ProcessingJob.id.asc(),
            )
            .limit(1)
        )

        if job is None:
            return None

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

        return result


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
