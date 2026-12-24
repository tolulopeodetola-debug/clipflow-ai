
from fastapi import APIRouter

from app.services.moment_detection import (
    detect_moments,
    get_detected_moments,
)

router = APIRouter(
    prefix="/api/v1/videos",
    tags=["AI Moment Detection"],
)


@router.post("/{video_id}/detect-moments")
def detect_video_moments(video_id: str):
    return detect_moments(video_id)


@router.get("/{video_id}/candidates")
def get_video_candidates(video_id: str):
    return get_detected_moments(video_id)
