
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException

from app.services.quality_control import run_quality_control


router = APIRouter(
    prefix="/api/v1/videos",
    tags=["Quality Control"],
)

BACKEND_DIR = Path(__file__).resolve().parents[2]

CANDIDATE_DIR = BACKEND_DIR / "storage" / "candidates"
CLIP_DIR = BACKEND_DIR / "storage" / "clips"
CAPTION_DIR = BACKEND_DIR / "storage" / "captions"


@router.post("/{video_id}/candidates/{candidate_id}/quality-check")
def quality_check_clip(
    video_id: str,
    candidate_id: str,
):
    try:
        video_id = str(uuid.UUID(video_id))
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    expected_prefix = f"{video_id}_"

    if not candidate_id.startswith(expected_prefix):
        raise HTTPException(
            status_code=400,
            detail="Candidate ID does not belong to this video.",
        )

    candidate_path = CANDIDATE_DIR / f"{video_id}.json"

    if not candidate_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Candidates not found. Detect moments first.",
        )

    try:
        with candidate_path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError):
        raise HTTPException(
            status_code=500,
            detail="Could not read candidate metadata.",
        )

    candidate = next(
        (
            item
            for item in data.get("candidates", [])
            if item.get("candidate_id") == candidate_id
        ),
        None,
    )

    if candidate is None:
        raise HTTPException(
            status_code=404,
            detail="Candidate not found.",
        )

    clip_path = CLIP_DIR / f"{candidate_id}.mp4"

    caption_path = (
        CAPTION_DIR / f"{candidate_id}_vertical.ass"
    )

    try:
        report = run_quality_control(
            video_path=clip_path,
            caption_path=caption_path,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Quality control failed unexpectedly: {exc}",
        )

    return {
        "video_id": video_id,
        "candidate_id": candidate_id,
        "title": candidate.get("title"),
        "quality_control": report,
    }
