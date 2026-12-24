import json
import math
from pathlib import Path

from sqlalchemy import select

from app.models import Candidate, ClipAsset


BACKEND_DIR = Path(__file__).resolve().parents[2]

RESULTS_DIR = (
    BACKEND_DIR / "storage" / "processing_results"
)

REVIEWABLE_STATUSES = {
    "passed",
    "passed_with_warnings",
}

QUALITY_STATUSES = {
    "passed",
    "passed_with_warnings",
    "failed",
}


def get_attempt_directory(job):

    return (
        RESULTS_DIR
        / job.id
        / f"attempt_{job.attempt_count}"
    )


def load_processing_result(job):

    result_path = (
        get_attempt_directory(job) / "result.json"
    )

    if not result_path.is_file():
        raise FileNotFoundError(
            "Processing result does not exist."
        )

    with result_path.open(
        "r",
        encoding="utf-8",
    ) as file:

        return json.load(file)


def validate_result(job, result):

    if result.get("job_id") != job.id:
        raise ValueError("Result job ID mismatch.")

    if result.get("video_id") != job.video_id:
        raise ValueError("Result video ID mismatch.")

    if result.get("attempt") != job.attempt_count:
        raise ValueError("Result attempt mismatch.")

    if result.get("status") != "completed":
        raise ValueError(
            "Only completed results can be imported."
        )

    if job.status not in {"running", "completed"}:
        raise ValueError(
            "Job is not eligible for persistence."
        )

    if job.attempt_count < 1:
        raise ValueError("Invalid attempt number.")


def validate_candidate(job, data):

    source_id = data["candidate_id"]

    prefix = f"{job.video_id}_"

    if (
        not source_id.startswith(prefix)
        or not source_id[len(prefix):].isdigit()
    ):
        raise ValueError(
            "Invalid source candidate identifier."
        )

    start = float(data["start"])
    end = float(data["end"])
    score = float(data["engagement_score"])

    if not all(
        math.isfinite(value)
        for value in (start, end, score)
    ):
        raise ValueError("Non-finite candidate values.")

    if start < 0 or end <= start:
        raise ValueError("Invalid candidate timestamps.")

    if not 1 <= score <= 100:
        raise ValueError("Invalid engagement score.")

    if not str(data["title"]).strip():
        raise ValueError("Candidate title is empty.")


def resolve_asset_path(
    job,
    source_candidate_id,
    supplied_path,
    extension,
):

    asset_dir = (
        get_attempt_directory(job) / "assets"
    ).resolve()

    expected_path = (
        asset_dir
        / f"{source_candidate_id}.{extension}"
    ).resolve()

    actual_path = Path(supplied_path).resolve()

    if (
        actual_path != expected_path
        or actual_path.parent != asset_dir
    ):
        raise ValueError("Unexpected asset path.")

    if not actual_path.is_file():
        raise FileNotFoundError(
            f"Missing {extension} asset."
        )

    if actual_path.stat().st_size <= 0:
        raise ValueError("Asset file is empty.")

    return actual_path


def relative_storage_path(path):

    return path.relative_to(
        BACKEND_DIR.resolve()
    ).as_posix()


def sanitize_quality_report(value):

    if isinstance(value, dict):

        return {
            key: sanitize_quality_report(item)
            for key, item in value.items()
            if key not in {
                "path",
                "video_path",
                "caption_path",
                "audio_path",
                "clip_path",
            }
        }

    if isinstance(value, list):

        return [
            sanitize_quality_report(item)
            for item in value
        ]

    return value


def persist_candidate(db, job, data):

    validate_candidate(job, data)

    existing = db.scalar(
        select(Candidate).where(
            Candidate.processing_job_id == job.id,
            Candidate.attempt_number
            == job.attempt_count,
            Candidate.source_candidate_id
            == data["candidate_id"],
        )
    )

    if existing is not None:
        return existing, False

    candidate = Candidate(
        processing_job_id=job.id,
        attempt_number=job.attempt_count,
        source_candidate_id=data["candidate_id"],
        start_seconds=float(data["start"]),
        end_seconds=float(data["end"]),
        title=data["title"],
        hook=data.get("hook"),
        summary=data.get("summary"),
        reason=data.get("reason"),
        engagement_score=float(
            data["engagement_score"]
        ),
        duration_profile=data.get(
            "duration_profile"
        ),
    )

    db.add(candidate)
    db.flush()

    return candidate, True


def persist_clip_asset(
    db,
    job,
    candidate,
    clip_data,
):

    from uuid import UUID

    reserved_asset_id = clip_data.get("clip_asset_id")

    if reserved_asset_id is not None:

        if not isinstance(reserved_asset_id, str):

            raise ValueError(
                "Invalid reserved clip asset identity."
            )

        try:

            normalized_id = str(UUID(reserved_asset_id))

        except (ValueError, TypeError, AttributeError):

            raise ValueError(
                "Invalid reserved clip asset identity."
            ) from None

        if normalized_id != reserved_asset_id:

            raise ValueError(
                "Noncanonical reserved clip asset identity."
            )

    quality_status = clip_data["status"]

    if quality_status not in QUALITY_STATUSES:
        raise ValueError("Unknown quality status.")

    assets = clip_data.get("assets")

    if not assets:

        if reserved_asset_id is not None:

            raise ValueError(
                "Reserved clip identity has no assets."
            )

        if quality_status in REVIEWABLE_STATUSES:
            raise ValueError(
                "Reviewable clip has no assets."
            )

        return None, False

    source_id = candidate.source_candidate_id

    clip_path = resolve_asset_path(
        job,
        source_id,
        assets["clip_path"],
        "mp4",
    )

    caption_path = resolve_asset_path(
        job,
        source_id,
        assets["caption_path"],
        "ass",
    )

    actual_size = clip_path.stat().st_size

    if actual_size != int(assets["file_size_bytes"]):
        raise ValueError("Clip file size mismatch.")

    existing = db.scalar(
        select(ClipAsset).where(
            ClipAsset.candidate_id == candidate.id,
            ClipAsset.version == 1,
        )
    )

    if existing is not None:

        if (
            reserved_asset_id is not None
            and existing.id != reserved_asset_id
        ):

            raise ValueError(
                "Existing clip asset identity mismatch."
            )

        if existing.clip_path != relative_storage_path(
            clip_path
        ):
            raise ValueError(
                "Existing clip asset path mismatch."
            )

        return existing, False

    quality_report = (
        clip_data.get("quality_control") or {}
    )

    if quality_status in REVIEWABLE_STATUSES:

        if quality_report.get("status") != quality_status:
            raise ValueError(
                "Quality report status mismatch."
            )

    media = quality_report.get("media") or {}

    duration = float(
        media.get("duration_seconds")
        or (
            candidate.end_seconds
            - candidate.start_seconds
        )
    )

    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid clip duration.")

    checks = {
        check["name"]: check
        for check in quality_report.get("checks", [])
    }

    resolution = (
        checks.get("video_resolution", {})
        .get("details", {})
        .get("actual")
    )

    width = 720
    height = 1280

    if resolution:
        width, height = map(
            int,
            resolution.lower().split("x"),
        )

    video_codec = (
        checks.get("video_codec", {})
        .get("details", {})
        .get("actual")
        or "h264"
    )

    audio_codec = (
        checks.get("audio_codec", {})
        .get("details", {})
        .get("actual")
        or "aac"
    )

    review_status = (
        "pending_review"
        if quality_status in REVIEWABLE_STATUSES
        else "not_ready"
    )

    identity_values = (
        {"id": reserved_asset_id}
        if reserved_asset_id is not None
        else {}
    )

    if (
        reserved_asset_id is not None
        and db.get(ClipAsset, reserved_asset_id) is not None
    ):

        raise ValueError(
            "Reserved clip asset identity already exists."
        )

    clip = ClipAsset(
        **identity_values,
        candidate_id=candidate.id,
        version=1,
        title=candidate.title,
        description=candidate.summary,
        hashtags=[],
        clip_path=relative_storage_path(clip_path),
        caption_path=relative_storage_path(
            caption_path
        ),
        file_size_bytes=actual_size,
        duration_seconds=duration,
        width=width,
        height=height,
        video_codec=video_codec,
        audio_codec=audio_codec,
        quality_status=quality_status,
        quality_report=sanitize_quality_report(
            quality_report
        ),
        review_status=review_status,
    )

    db.add(clip)
    db.flush()

    return clip, True


def persist_processing_result(db, job, result):

    validate_result(job, result)

    candidates = result["moment_detection"]["candidates"]

    clips = result["clips"]

    if not isinstance(candidates, list):
        raise ValueError("Invalid candidate collection.")

    if not isinstance(clips, list):
        raise ValueError("Invalid clip collection.")

    candidate_map = {}

    summary = {
        "candidates_created": 0,
        "candidates_existing": 0,
        "clips_created": 0,
        "clips_existing": 0,
        "clips_without_assets": 0,
    }

    for data in candidates:

        source_id = data["candidate_id"]

        if source_id in candidate_map:
            raise ValueError(
                "Duplicate candidate in result."
            )

        candidate, created = persist_candidate(
            db,
            job,
            data,
        )

        candidate_map[source_id] = candidate

        key = (
            "candidates_created"
            if created
            else "candidates_existing"
        )

        summary[key] += 1

    seen_clips = set()

    for clip_data in clips:

        source_id = clip_data["candidate_id"]

        if source_id in seen_clips:
            raise ValueError(
                "Duplicate clip in result."
            )

        seen_clips.add(source_id)

        if source_id not in candidate_map:
            raise ValueError(
                "Clip references an unknown candidate."
            )

        candidate = candidate_map[source_id]

        clip, created = persist_clip_asset(
            db,
            job,
            candidate,
            clip_data,
        )

        if clip is None:

            summary["clips_without_assets"] += 1

        elif created:

            summary["clips_created"] += 1

        else:

            summary["clips_existing"] += 1

    db.flush()

    return summary
