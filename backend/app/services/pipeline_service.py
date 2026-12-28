import json
import logging
import shutil

from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

from app.services.video_service import get_video_file
from app.services.video_processing import extract_audio
from app.services.transcription_service import transcribe_audio
from app.services.moment_detection import detect_moments
from app.services.clip_renderer import render_clip
from app.services.clip_identity import previous_cuts, choose_distinct
from app.services.quality_control import run_quality_control

from app.services.processing_job_service import (
    get_job,
    update_job_progress,
    fail_job,
)

from app.services.job_completion_service import (
    complete_job_with_assets as complete_job,
)

from uuid import uuid4

from app.services.pipeline_scoring_service import (
    score_selected_candidates,
    score_rendered_clips,
)


logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
RESULTS_DIR = BACKEND_DIR / "storage" / "processing_results"

REVIEWABLE_STATUSES = {
    "passed",
    "passed_with_warnings",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def describe_error(exc):
    if isinstance(exc, HTTPException):
        return str(exc.detail)[:2000]

    return str(exc)[:2000]


def get_attempt_directory(job):
    return (
        RESULTS_DIR
        / job["job_id"]
        / f"attempt_{job['attempt_count']}"
    )


def save_result(result, attempt_dir):

    attempt_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    output_path = attempt_dir / "result.json"
    temporary_path = attempt_dir / "result.json.tmp"

    with temporary_path.open(
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            result,
            file,
            indent=2,
            ensure_ascii=False,
        )

    temporary_path.replace(output_path)

    return output_path


def get_pipeline_result(job_id):

    job = get_job(job_id)

    result_path = (
        get_attempt_directory(job)
        / "result.json"
    )

    if not result_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Processing result not available.",
        )

    with result_path.open(
        "r",
        encoding="utf-8",
    ) as file:

        return json.load(file)


def select_candidates(data, max_clips):

    candidates = data["candidates"]

    if not isinstance(candidates, list):
        raise ValueError(
            "Invalid candidate collection."
        )

    ranked = sorted(
        candidates,
        key=lambda item: item["engagement_score"],
        reverse=True,
    )

    selected = ranked[:max_clips]

    candidate_ids = [
        item["candidate_id"]
        for item in selected
    ]

    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError(
            "Duplicate candidate identifiers detected."
        )

    return selected


def preserve_assets(rendered, candidate_id, attempt_dir):

    clip_source = Path(rendered["clip_path"])

    caption_source = Path(
        rendered["captions"]["caption_file"]
    )

    if not clip_source.is_file():
        raise FileNotFoundError(
            "Rendered clip is missing."
        )

    if not caption_source.is_file():
        raise FileNotFoundError(
            "Rendered captions are missing."
        )

    asset_dir = attempt_dir / "assets"

    asset_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    clip_destination = (
        asset_dir / f"{candidate_id}.mp4"
    )

    caption_destination = (
        asset_dir / f"{candidate_id}.ass"
    )

    if (
        clip_destination.exists()
        or caption_destination.exists()
    ):
        raise FileExistsError(
            "Attempt assets already exist."
        )

    shutil.copy2(
        clip_source,
        clip_destination,
    )

    shutil.copy2(
        caption_source,
        caption_destination,
    )

    return {
        "clip_path": str(clip_destination),
        "caption_path": str(caption_destination),
        "file_size_bytes": (
            clip_destination.stat().st_size
        ),
    }


def summarize_clips(result):

    clips = result["clips"]

    passed = sum(
        clip["status"] == "passed"
        for clip in clips
    )

    warnings = sum(
        clip["status"] == "passed_with_warnings"
        for clip in clips
    )

    failed = sum(
        clip["status"] == "failed"
        for clip in clips
    )

    result["summary"] = {
        "detected_candidates": (
            result["detected_candidates"]
        ),
        "selected_candidates": (
            result["selected_candidates"]
        ),
        "processed_clips": len(clips),
        "passed_clips": passed,
        "warning_clips": warnings,
        "failed_clips": failed,
        "reviewable_clips": passed + warnings,
    }


def process_candidate(
    video_id,
    candidate,
    attempt_dir,
):

    candidate_id = candidate["candidate_id"]

    clip_result = {
        "candidate_id": candidate_id,
        "candidate": candidate,
        "status": "failed",
        "review_status": "not_ready",
        "assets": None,
        "quality_control": None,
        "error_message": None,
    }

    try:

        expected_prefix = f"{video_id}_"

        if (
            not candidate_id.startswith(expected_prefix)
            or not candidate_id[
                len(expected_prefix):
            ].isdigit()
        ):
            raise ValueError(
                "Invalid candidate identifier."
            )

        rendered = render_clip(
            video_id=video_id,
            candidate_id=candidate_id,
            platform="vertical",
        )

        assets = preserve_assets(
            rendered,
            candidate_id,
            attempt_dir,
        )

        clip_result["assets"] = assets

        quality_report = run_quality_control(
            video_path=assets["clip_path"],
            caption_path=assets["caption_path"],
        )

        clip_result["quality_control"] = (
            quality_report
        )

        status = quality_report["status"]

        if status not in {
            "passed",
            "passed_with_warnings",
            "failed",
        }:
            raise ValueError(
                "Unknown quality control status."
            )

        clip_result["status"] = status

        if status in REVIEWABLE_STATUSES:
            clip_result["review_status"] = (
                "pending_review"
            )
        else:
            clip_result["error_message"] = (
                "Clip failed quality control."
            )

    except Exception as exc:

        logger.exception(
            "Candidate processing failed: %s",
            candidate_id,
        )

        clip_result["status"] = "failed"

        clip_result["review_status"] = (
            "not_ready"
        )

        clip_result["error_message"] = (
            describe_error(exc)
        )

    return clip_result


def execute_pipeline(job_id):

    job = get_job(job_id)

    if job["status"] != "running":
        raise HTTPException(
            status_code=409,
            detail="Pipeline requires a running job.",
        )

    video_id = job["video_id"]

    attempt_dir = get_attempt_directory(job)

    # A claimed attempt must only be executed once.
    attempt_dir.mkdir(
        parents=True,
        exist_ok=False,
    )

    result = {
        "job_id": job_id,
        "video_id": video_id,
        "attempt": job["attempt_count"],
        "status": "running",
        "started_at": utc_now(),
        "finished_at": None,
        "detected_candidates": 0,
        "selected_candidates": 0,
        "preliminary_scoring": None,
        "final_scoring": None,
        "clips": [],
        "summary": {},
        "message": None,
        "error_message": None,
    }

    try:

        save_result(result, attempt_dir)

        update_job_progress(
            job_id,
            "validating_source",
            5,
        )

        get_video_file(video_id)

        update_job_progress(
            job_id,
            "audio_extraction",
            10,
        )

        audio = extract_audio(video_id)

        result["audio"] = {
            "duration_seconds": (
                audio["duration_seconds"]
            ),
            "audio_path": audio["audio_path"],
        }

        update_job_progress(
            job_id,
            "transcription",
            20,
        )

        transcript = transcribe_audio(
            video_id=video_id,
            language=job["language"],
        )

        result["transcription"] = {
            "language": transcript["language"],
            "duration_seconds": (
                transcript["duration_seconds"]
            ),
            "word_count": len(
                transcript.get("words", [])
            ),
        }

        update_job_progress(
            job_id,
            "moment_detection",
            40,
        )

        moments = detect_moments(video_id)

        ranked = select_candidates(moments, len(moments["candidates"]))
        candidates, skipped = choose_distinct(ranked, job["max_clips"], previous_cuts(video_id))
        result["skipped_repeated_intervals"] = skipped

        result["detected_candidates"] = len(
            moments["candidates"]
        )

        result["selected_candidates"] = len(
            candidates
        )

        result["moment_detection"] = {
            "model": moments.get("model"),
            "candidates": moments["candidates"],
        }

        save_result(result, attempt_dir)

        update_job_progress(
            job_id,
            "preliminary_scoring",
            45,
        )

        result["preliminary_scoring"] = (
            score_selected_candidates(
                video_id=video_id,
                candidates=candidates,
                transcript_payload=transcript,
            )
        )

        save_result(
            result,
            attempt_dir,
        )

        update_job_progress(
            job_id,
            "rendering_and_quality_control",
            55,
        )

        total = len(candidates)

        for index, candidate in enumerate(
            candidates,
            start=1,
        ):

            clip_result = process_candidate(
                video_id,
                candidate,
                attempt_dir,
            )

            if clip_result.get("assets"):

                clip_result["clip_asset_id"] = str(
                    uuid4()
                )

            result["clips"].append(
                clip_result
            )

            summarize_clips(result)

            save_result(
                result,
                attempt_dir,
            )

            progress = 55 + int(
                40 * index / total
            )

            update_job_progress(
                job_id,
                "rendering_and_quality_control",
                progress,
            )

        update_job_progress(
            job_id,
            "final_scoring",
            97,
        )

        result["final_scoring"] = (
            score_rendered_clips(
                video_id=video_id,
                clips=result["clips"],
                transcript_payload=transcript,
                preliminary_batch=result[
                    "preliminary_scoring"
                ],
            )
        )

        save_result(result, attempt_dir)

        update_job_progress(
            job_id,
            "finalizing",
            99,
        )

        summarize_clips(result)

        if total == 0:

            result["message"] = (
                "All cuts overlap prior renders." if skipped else "No suitable clip candidates were detected."
            )

        elif result["summary"]["reviewable_clips"] == 0:

            raise RuntimeError(
                "All selected clips failed processing "
                "or quality control."
            )

        elif result["summary"]["failed_clips"] > 0:

            result["message"] = (
                "Processing completed with some clip failures."
            )

        else:

            result["message"] = (
                "Processing completed successfully."
            )

        result["status"] = "completed"
        result["finished_at"] = utc_now()

        save_result(result, attempt_dir)

        complete_job(job_id)

        return result

    except Exception as exc:

        logger.exception(
            "Pipeline failed: %s",
            job_id,
        )

        result["status"] = "failed"
        result["finished_at"] = utc_now()

        result["error_message"] = (
            describe_error(exc)
        )

        summarize_clips(result)

        try:
            save_result(result, attempt_dir)
        finally:
            fail_job(
                job_id,
                result["error_message"],
            )

        return result
