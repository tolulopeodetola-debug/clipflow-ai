
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app.services.clip_renderer import render_clip, CLIP_DIR
from app.services.moment_detection import get_detected_moments

router = APIRouter(
    prefix="/api/v1/videos",
    tags=["Clip Rendering"],
)


@router.post("/{video_id}/candidates/{candidate_id}/render")
def render_video_clip(video_id: str, candidate_id: str):
    return render_clip(video_id, candidate_id)


@router.get("/{video_id}/candidates/{candidate_id}/clip")
def get_rendered_clip(video_id: str, candidate_id: str):
    data = get_detected_moments(video_id)

    candidate_exists = any(
        candidate.get("candidate_id") == candidate_id
        for candidate in data.get("candidates", [])
    )

    if not candidate_exists:
        raise HTTPException(
            status_code=404,
            detail="Candidate not found for this video.",
        )

    clip_path = CLIP_DIR / f"{candidate_id}.mp4"

    if not clip_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Rendered clip not found. Render the candidate first.",
        )

    return FileResponse(
        path=clip_path,
        media_type="video/mp4",
        filename=f"{candidate_id}.mp4",
    )
