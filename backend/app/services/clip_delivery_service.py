from fastapi import HTTPException

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import ClipAsset, ProcessingJob, Video
from app.services.profile_context import active_workspace_filter_id

from app.services.clip_library_service import (
    normalize_id,
    serialize_clip,
    clip_query,
    get_clip_preview_path,
)


REVIEWABLE_QUALITY = {
    "passed",
    "passed_with_warnings",
}


def evaluate_readiness(clip, candidate, job, video):

    checks = {
        "processing_completed": (
            job.status == "completed"
        ),
        "quality_accepted": (
            clip.quality_status in REVIEWABLE_QUALITY
        ),
        "approved": (
            clip.review_status == "approved"
        ),
        "valid_title": (
            isinstance(clip.title, str)
            and bool(clip.title.strip())
            and len(clip.title) <= 500
        ),
        "media_available": False,
        "media_size_valid": False,
    }

    warnings = []

    if clip.quality_status == "passed_with_warnings":
        warnings.append(
            "Clip passed quality control with warnings."
        )

    if not clip.description:
        warnings.append(
            "No publishing description supplied."
        )

    if not clip.hashtags:
        warnings.append(
            "No hashtags supplied."
        )

    if checks["quality_accepted"]:

        try:

            path = get_clip_preview_path(clip.id)

            checks["media_available"] = True

            checks["media_size_valid"] = (
                path.stat().st_size
                == clip.file_size_bytes
                and clip.file_size_bytes > 0
            )

        except (HTTPException, OSError):
            pass

    blockers = [
        name
        for name, passed in checks.items()
        if not passed
    ]

    return {
        "clip_id": clip.id,
        "ready": not blockers,
        "scope": "content_readiness",
        "review_status": clip.review_status,
        "quality_status": clip.quality_status,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "platform_validation": "not_performed",
        "content_rights_validation": "not_performed",
    }


def get_publishing_readiness(clip_id):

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

        return evaluate_readiness(*row)


def list_publishing_ready(
    page=1,
    page_size=20,
):

    with SessionLocal() as db:

        workspace = active_workspace_filter_id(db)
        rows = db.execute(
            clip_query().where(Video.workspace_id == workspace if workspace is not None else True)
            .where(
                ClipAsset.review_status == "approved",
                ClipAsset.quality_status.in_(
                    REVIEWABLE_QUALITY
                ),
                ProcessingJob.status == "completed",
            )
            .order_by(
                ClipAsset.created_at.desc(),
                ClipAsset.id.asc(),
            )
        ).all()

        ready_clips = []

        for row in rows:

            readiness = evaluate_readiness(*row)

            if readiness["ready"]:

                item = serialize_clip(*row)

                item["publishing_readiness"] = (
                    readiness
                )

                ready_clips.append(item)

        total = len(ready_clips)

        start = (page - 1) * page_size

        clips = ready_clips[
            start:start + page_size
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


def get_download_asset(clip_id):

    clip_id = normalize_id(clip_id)

    path = get_clip_preview_path(clip_id)

    return {
        "path": path,
        "filename": f"clipflow-{clip_id}.mp4",
    }
