from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.services.processing_job_service import (
    create_job,
    get_job,
    list_jobs,
    retry_job,
)

from app.services.pipeline_service import (
    get_pipeline_result,
    get_attempt_directory,
)


router = APIRouter(
    prefix="/api/v1",
    tags=["Processing Jobs"],
)


class ProcessingRequest(BaseModel):

    max_clips: int = Field(
        default=5,
        ge=1,
        le=10,
    )

    language: str | None = Field(
        default=None,
        min_length=2,
        max_length=10,
    )


@router.post(
    "/videos/{video_id}/process",
    status_code=202,
)
def submit_processing_job(
    video_id: str,
    request: ProcessingRequest,
):

    return create_job(
        video_id=video_id,
        max_clips=request.max_clips,
        language=request.language,
    )


@router.get("/jobs")
def get_processing_jobs(
    video_id: str | None = None,
):

    jobs = list_jobs(video_id=video_id)

    return {
        "count": len(jobs),
        "jobs": jobs,
    }


@router.get("/jobs/{job_id}")
def get_processing_job(job_id: str):

    return get_job(job_id)


@router.post(
    "/jobs/{job_id}/retry",
    status_code=202,
)
def retry_processing_job(job_id: str):

    return retry_job(job_id)


def load_completed_result(job_id: str):

    job = get_job(job_id)

    if job["status"] != "completed":

        raise HTTPException(
            status_code=409,
            detail="Processing job is not completed.",
        )

    result = get_pipeline_result(job_id)

    if (
        result.get("status") != "completed"
        or result.get("job_id") != job["job_id"]
        or result.get("video_id") != job["video_id"]
        or result.get("attempt") != job["attempt_count"]
    ):

        raise HTTPException(
            status_code=409,
            detail="Processing result is inconsistent.",
        )

    return job, result


@router.get("/jobs/{job_id}/result")
def get_processing_result(job_id: str):

    job, result = load_completed_result(job_id)

    clips = []

    for clip in result.get("clips", []):

        candidate_id = clip["candidate_id"]

        reviewable = (
            clip["status"]
            in {"passed", "passed_with_warnings"}
            and clip["review_status"] == "pending_review"
        )

        clips.append({
            "candidate_id": candidate_id,
            "candidate": clip["candidate"],
            "status": clip["status"],
            "review_status": clip["review_status"],
            "quality_control": clip["quality_control"],
            "preview_url": (
                f"/api/v1/jobs/{job_id}/clips/{candidate_id}"
                if reviewable
                else None
            ),
            "error_message": (
                "Clip processing or quality control failed."
                if clip["status"] == "failed"
                else None
            ),
        })

    return {
        "job_id": job["job_id"],
        "video_id": job["video_id"],
        "attempt": result["attempt"],
        "status": result["status"],
        "summary": result["summary"],
        "message": result["message"],
        "clips": clips,
    }


@router.get(
    "/jobs/{job_id}/clips/{candidate_id}"
)
def preview_processing_clip(
    job_id: str,
    candidate_id: str,
):

    job, result = load_completed_result(job_id)

    prefix = f"{job['video_id']}_"

    if (
        not candidate_id.startswith(prefix)
        or not candidate_id[len(prefix):].isdigit()
    ):

        raise HTTPException(
            status_code=404,
            detail="Clip not found.",
        )

    clip = next(
        (
            item
            for item in result.get("clips", [])
            if item["candidate_id"] == candidate_id
        ),
        None,
    )

    if clip is None:

        raise HTTPException(
            status_code=404,
            detail="Clip not found.",
        )

    if (
        clip["status"]
        not in {"passed", "passed_with_warnings"}
        or clip["review_status"] != "pending_review"
    ):

        raise HTTPException(
            status_code=409,
            detail="Clip is not available for review.",
        )

    asset_dir = (
        get_attempt_directory(job) / "assets"
    ).resolve()

    clip_path = (
        asset_dir / f"{candidate_id}.mp4"
    ).resolve()

    if (
        clip_path.parent != asset_dir
        or not clip_path.is_file()
    ):

        raise HTTPException(
            status_code=404,
            detail="Clip asset not found.",
        )

    return FileResponse(
        path=clip_path,
        media_type="video/mp4",
    )
