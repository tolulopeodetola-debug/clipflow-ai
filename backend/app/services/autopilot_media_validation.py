from pathlib import Path

from app.services.clip_library_service import (
    BACKEND_DIR,
    RESULTS_DIR,
)


class AutopilotMediaValidationError(ValueError):
    """Clip media failed autopilot validation."""


def validate_autopilot_media(
    *,
    clip,
    candidate,
    job,
) -> Path:

    if (
        clip.candidate_id != candidate.id
        or candidate.processing_job_id != job.id
    ):
        raise AutopilotMediaValidationError(
            "media_identity_mismatch"
        )

    if job.status != "completed":
        raise AutopilotMediaValidationError(
            "media_processing_incomplete"
        )

    if clip.quality_status not in {
        "passed",
        "passed_with_warnings",
    }:
        raise AutopilotMediaValidationError(
            "media_quality_not_accepted"
        )

    if (
        not isinstance(clip.clip_path, str)
        or not clip.clip_path.strip()
    ):
        raise AutopilotMediaValidationError(
            "media_path_invalid"
        )

    try:

        stored_path = Path(clip.clip_path)

        if (
            stored_path.is_absolute()
            or ".." in stored_path.parts
        ):
            raise AutopilotMediaValidationError(
                "media_path_invalid"
            )

        results_root = RESULTS_DIR.resolve()

        expected_dir = (
            results_root
            / job.id
            / f"attempt_{candidate.attempt_number}"
            / "assets"
        ).resolve()

        path = (
            BACKEND_DIR / stored_path
        ).resolve()

        if (
            not expected_dir.is_relative_to(results_root)
            or not path.is_relative_to(results_root)
            or path.parent != expected_dir
        ):
            raise AutopilotMediaValidationError(
                "media_path_outside_expected_directory"
            )

        if path.suffix.lower() != ".mp4":
            raise AutopilotMediaValidationError(
                "media_format_invalid"
            )

        if not path.is_file():
            raise AutopilotMediaValidationError(
                "media_file_missing"
            )

        actual_size = path.stat().st_size

        if actual_size <= 0:
            raise AutopilotMediaValidationError(
                "media_file_empty"
            )

        if (
            type(clip.file_size_bytes) is not int
            or clip.file_size_bytes <= 0
        ):
            raise AutopilotMediaValidationError(
                "media_stored_size_invalid"
            )

        if actual_size != clip.file_size_bytes:
            raise AutopilotMediaValidationError(
                "media_file_size_mismatch"
            )

        return path

    except AutopilotMediaValidationError:
        raise

    except (OSError, ValueError, RuntimeError) as exc:

        raise AutopilotMediaValidationError(
            "media_access_failed"
        ) from exc
