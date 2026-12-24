from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from sqlalchemy import (
    select,
    func,
    or_,
)

from app.db.session import SessionLocal

from app.models import (
    Candidate,
    ClipAsset,
    ProcessingJob,
    Video,
)


BACKEND_DIR = Path(__file__).resolve().parents[2]

RESULTS_DIR = (
    BACKEND_DIR / "storage" / "processing_results"
)


def normalize_id(value):

    try:
        return str(UUID(value))

    except (ValueError, TypeError, AttributeError):

        raise HTTPException(
            status_code=400,
            detail="Invalid identifier.",
        )


def serialize_timestamp(value):

    return value.isoformat() if value else None


def serialize_candidate(candidate, job):

    return {
        "candidate_id": candidate.id,
        "source_candidate_id": (
            candidate.source_candidate_id
        ),
        "video_id": job.video_id,
        "job_id": job.id,
        "attempt": candidate.attempt_number,
        "title": candidate.title,
        "hook": candidate.hook,
        "summary": candidate.summary,
        "reason": candidate.reason,
        "start_seconds": candidate.start_seconds,
        "end_seconds": candidate.end_seconds,
        "duration_seconds": round(
            candidate.end_seconds
            - candidate.start_seconds,
            3,
        ),
        "duration_profile": (
            candidate.duration_profile
        ),
        "engagement_score": (
            candidate.engagement_score
        ),
        "created_at": serialize_timestamp(
            candidate.created_at
        ),
    }


def serialize_clip(
    clip,
    candidate,
    job,
    video,
    include_quality_report=False,
):

    reviewable = clip.quality_status in {
        "passed",
        "passed_with_warnings",
    }

    result = {
        "clip_id": clip.id,
        "candidate_id": candidate.id,
        "video_id": video.id,
        "job_id": job.id,
        "workspace_id": video.workspace_id,
        "source_filename": (
            video.original_filename
        ),
        "version": clip.version,
        "title": clip.title,
        "description": clip.description,
        "hashtags": clip.hashtags,
        "hook": candidate.hook,
        "engagement_score": (
            candidate.engagement_score
        ),
        "start_seconds": candidate.start_seconds,
        "end_seconds": candidate.end_seconds,
        "duration_seconds": clip.duration_seconds,
        "file_size_bytes": clip.file_size_bytes,
        "width": clip.width,
        "height": clip.height,
        "video_codec": clip.video_codec,
        "audio_codec": clip.audio_codec,
        "quality_status": clip.quality_status,
        "review_status": clip.review_status,
        "preview_url": (
            f"/api/v1/clips/{clip.id}/preview"
            if reviewable else None
        ),
        "created_at": serialize_timestamp(
            clip.created_at
        ),
        "updated_at": serialize_timestamp(
            clip.updated_at
        ),
    }

    if include_quality_report:

        result["quality_report"] = (
            clip.quality_report
        )

        result["candidate"] = (
            serialize_candidate(candidate, job)
        )

    return result


def clip_query():

    return (
        select(
            ClipAsset,
            Candidate,
            ProcessingJob,
            Video,
        )
        .join(
            Candidate,
            ClipAsset.candidate_id == Candidate.id,
        )
        .join(
            ProcessingJob,
            Candidate.processing_job_id
            == ProcessingJob.id,
        )
        .join(
            Video,
            ProcessingJob.video_id == Video.id,
        )
    )


def list_clips(
    search=None,
    review_status=None,
    quality_status=None,
    video_id=None,
    job_id=None,
    min_score=None,
    min_duration=None,
    max_duration=None,
    sort_by="newest",
    page=1,
    page_size=20,
):

    query = clip_query()

    if search and search.strip():

        pattern = f"%{search.strip()}%"

        query = query.where(
            or_(
                ClipAsset.title.ilike(pattern),
                ClipAsset.description.ilike(pattern),
                Candidate.hook.ilike(pattern),
            )
        )

    if review_status:

        query = query.where(
            ClipAsset.review_status
            == review_status
        )

    if quality_status:

        query = query.where(
            ClipAsset.quality_status
            == quality_status
        )

    if video_id:

        query = query.where(
            Video.id == normalize_id(video_id)
        )

    if job_id:

        query = query.where(
            ProcessingJob.id
            == normalize_id(job_id)
        )

    if min_score is not None:

        query = query.where(
            Candidate.engagement_score
            >= min_score
        )

    if min_duration is not None:

        query = query.where(
            ClipAsset.duration_seconds
            >= min_duration
        )

    if max_duration is not None:

        query = query.where(
            ClipAsset.duration_seconds
            <= max_duration
        )

    if (
        min_duration is not None
        and max_duration is not None
        and min_duration > max_duration
    ):

        raise HTTPException(
            status_code=400,
            detail="Invalid duration range.",
        )

    sorting = {
        "newest": ClipAsset.created_at.desc(),
        "oldest": ClipAsset.created_at.asc(),
        "highest_score": (
            Candidate.engagement_score.desc()
        ),
        "lowest_score": (
            Candidate.engagement_score.asc()
        ),
        "longest": ClipAsset.duration_seconds.desc(),
        "shortest": ClipAsset.duration_seconds.asc(),
    }

    with SessionLocal() as db:

        total = db.scalar(
            select(func.count())
            .select_from(query.subquery())
        )

        rows = db.execute(
            query
            .order_by(
                sorting[sort_by],
                ClipAsset.id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        clips = [
            serialize_clip(*row)
            for row in rows
        ]

    return {
        "total": total,
        "count": len(clips),
        "page": page,
        "page_size": page_size,
        "total_pages": (
            total + page_size - 1
        ) // page_size,
        "clips": clips,
    }


def get_clip(clip_id):

    clip_id = normalize_id(clip_id)

    with SessionLocal() as db:

        row = db.execute(
            clip_query().where(
                ClipAsset.id == clip_id
            )
        ).one_or_none()

        if row is None:

            raise HTTPException(
                status_code=404,
                detail="Clip not found.",
            )

        return serialize_clip(
            *row,
            include_quality_report=True,
        )


def get_clip_stats():

    with SessionLocal() as db:

        total_candidates = db.scalar(
            select(func.count())
            .select_from(Candidate)
        )

        total_clips = db.scalar(
            select(func.count())
            .select_from(ClipAsset)
        )

        rendered_candidates = db.scalar(
            select(
                func.count(
                    func.distinct(
                        ClipAsset.candidate_id
                    )
                )
            )
        )

        review_counts = {
            "not_ready": 0,
            "pending_review": 0,
            "approved": 0,
            "rejected": 0,
        }

        for status, count in db.execute(
            select(
                ClipAsset.review_status,
                func.count(),
            )
            .group_by(ClipAsset.review_status)
        ):

            review_counts[status] = count

        quality_counts = {
            "passed": 0,
            "passed_with_warnings": 0,
            "failed": 0,
        }

        for status, count in db.execute(
            select(
                ClipAsset.quality_status,
                func.count(),
            )
            .group_by(ClipAsset.quality_status)
        ):

            quality_counts[status] = count

        total_duration = db.scalar(
            select(
                func.coalesce(
                    func.sum(
                        ClipAsset.duration_seconds
                    ),
                    0,
                )
            )
        )

        total_bytes = db.scalar(
            select(
                func.coalesce(
                    func.sum(
                        ClipAsset.file_size_bytes
                    ),
                    0,
                )
            )
        )

    return {
        "total_candidates": total_candidates,
        "total_clips": total_clips,
        "rendered_candidates": rendered_candidates,
        "unrendered_candidates": (
            total_candidates - rendered_candidates
        ),
        "review_status": review_counts,
        "quality_status": quality_counts,
        "total_duration_seconds": round(
            total_duration, 3
        ),
        "total_file_size_bytes": total_bytes,
    }


def list_candidates(
    video_id=None,
    job_id=None,
    min_score=None,
    rendered=None,
    page=1,
    page_size=20,
):

    query = (
        select(Candidate, ProcessingJob)
        .join(
            ProcessingJob,
            Candidate.processing_job_id
            == ProcessingJob.id,
        )
    )

    if video_id:

        query = query.where(
            ProcessingJob.video_id
            == normalize_id(video_id)
        )

    if job_id:

        query = query.where(
            ProcessingJob.id
            == normalize_id(job_id)
        )

    if min_score is not None:

        query = query.where(
            Candidate.engagement_score
            >= min_score
        )

    has_asset = (
        select(ClipAsset.id)
        .where(
            ClipAsset.candidate_id == Candidate.id
        )
        .exists()
    )

    if rendered is True:
        query = query.where(has_asset)

    elif rendered is False:
        query = query.where(~has_asset)

    with SessionLocal() as db:

        total = db.scalar(
            select(func.count())
            .select_from(query.subquery())
        )

        rows = db.execute(
            query
            .order_by(
                Candidate.engagement_score.desc(),
                Candidate.id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

        candidates = [
            serialize_candidate(candidate, job)
            for candidate, job in rows
        ]

        candidate_ids = [
            item["candidate_id"]
            for item in candidates
        ]

        asset_counts = dict(
            db.execute(
                select(
                    ClipAsset.candidate_id,
                    func.count(),
                )
                .where(
                    ClipAsset.candidate_id.in_(
                        candidate_ids
                    )
                )
                .group_by(
                    ClipAsset.candidate_id
                )
            ).all()
        )

        for item in candidates:

            count = asset_counts.get(
                item["candidate_id"],
                0,
            )

            item["clip_count"] = count
            item["rendered"] = count > 0

    return {
        "total": total,
        "count": len(candidates),
        "page": page,
        "page_size": page_size,
        "total_pages": (
            total + page_size - 1
        ) // page_size,
        "candidates": candidates,
    }


def get_clip_preview_path(clip_id):

    clip_id = normalize_id(clip_id)

    with SessionLocal() as db:

        row = db.execute(
            clip_query().where(
                ClipAsset.id == clip_id
            )
        ).one_or_none()

        if row is None:

            raise HTTPException(
                status_code=404,
                detail="Clip not found.",
            )

        clip, candidate, job, video = row

        if clip.quality_status not in {
            "passed",
            "passed_with_warnings",
        }:

            raise HTTPException(
                status_code=409,
                detail="Clip is not available for preview.",
            )

        stored_path = Path(clip.clip_path)

        if stored_path.is_absolute():

            raise HTTPException(
                status_code=404,
                detail="Invalid clip asset.",
            )

        path = (
            BACKEND_DIR / stored_path
        ).resolve()

        expected_dir = (
            RESULTS_DIR
            / job.id
            / f"attempt_{candidate.attempt_number}"
            / "assets"
        ).resolve()

        if (
            not path.is_relative_to(
                RESULTS_DIR.resolve()
            )
            or path.parent != expected_dir
            or path.suffix.lower() != ".mp4"
            or not path.is_file()
        ):

            raise HTTPException(
                status_code=404,
                detail="Clip asset not found.",
            )

        return path
