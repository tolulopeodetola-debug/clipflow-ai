import re

from datetime import datetime, timezone

from fastapi import HTTPException

from app.db.session import SessionLocal

from app.models import ClipAsset

from app.services.processing_job_service import (
    begin_queue_transaction,
)

from app.services.clip_library_service import (
    normalize_id,
    serialize_clip,
    clip_query,
)


ALLOWED_FIELDS = {
    "title",
    "description",
    "hashtags",
}

HASHTAG_PATTERN = re.compile(
    r"^#[\w]+$",
    re.UNICODE,
)


def normalize_title(value):

    if not isinstance(value, str):

        raise HTTPException(
            status_code=400,
            detail="Title must be a string.",
        )

    value = value.strip()

    if not value:

        raise HTTPException(
            status_code=400,
            detail="Title cannot be empty.",
        )

    if len(value) > 500:

        raise HTTPException(
            status_code=400,
            detail="Title exceeds 500 characters.",
        )

    return value


def normalize_description(value):

    if value is None:
        return None

    if not isinstance(value, str):

        raise HTTPException(
            status_code=400,
            detail="Invalid description.",
        )

    value = value.strip()

    if len(value) > 5000:

        raise HTTPException(
            status_code=400,
            detail=(
                "Description exceeds "
                "5000 characters."
            ),
        )

    return value or None


def normalize_hashtags(values):

    if not isinstance(values, list):

        raise HTTPException(
            status_code=400,
            detail="Hashtags must be a list.",
        )

    if len(values) > 30:

        raise HTTPException(
            status_code=400,
            detail="Maximum 30 hashtags allowed.",
        )

    normalized = []
    seen = set()

    for value in values:

        if not isinstance(value, str):

            raise HTTPException(
                status_code=400,
                detail="Invalid hashtag.",
            )

        tag = value.strip()

        if not tag.startswith("#"):
            tag = "#" + tag

        if (
            len(tag) > 100
            or not HASHTAG_PATTERN.fullmatch(tag)
        ):

            raise HTTPException(
                status_code=400,
                detail=f"Invalid hashtag: {tag}",
            )

        key = tag.casefold()

        if key in seen:
            continue

        seen.add(key)

        normalized.append(tag)

    return normalized


def update_clip_metadata(
    clip_id: str,
    updates: dict,
):

    clip_id = normalize_id(clip_id)

    if not updates:

        raise HTTPException(
            status_code=400,
            detail="No metadata changes supplied.",
        )

    if set(updates) - ALLOWED_FIELDS:

        raise HTTPException(
            status_code=400,
            detail="Unsupported metadata fields.",
        )

    normalized = {}

    if "title" in updates:

        normalized["title"] = normalize_title(
            updates["title"]
        )

    if "description" in updates:

        normalized["description"] = (
            normalize_description(
                updates["description"]
            )
        )

    if "hashtags" in updates:

        normalized["hashtags"] = (
            normalize_hashtags(
                updates["hashtags"]
            )
        )

    with SessionLocal() as db:

        try:

            begin_queue_transaction(db)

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

            if clip.review_status != "pending_review":

                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Clip must be pending review "
                        "before metadata can be edited."
                    ),
                )

            if clip.quality_status not in {
                "passed",
                "passed_with_warnings",
            }:

                raise HTTPException(
                    status_code=409,
                    detail="Clip failed quality control.",
                )

            changed_fields = []

            for field, value in normalized.items():

                if getattr(clip, field) != value:

                    setattr(clip, field, value)

                    changed_fields.append(field)

            if changed_fields:

                clip.updated_at = datetime.now(
                    timezone.utc
                )

                db.flush()

            response = {
                "changed": bool(changed_fields),
                "changed_fields": changed_fields,
                "clip": serialize_clip(*row),
            }

            db.commit()

            return response

        except Exception:

            db.rollback()

            raise
