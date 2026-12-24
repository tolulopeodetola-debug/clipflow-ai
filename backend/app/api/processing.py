from fastapi import APIRouter

from app.services.video_processing import extract_audio

router = APIRouter(
    prefix="/api/v1/videos",
    tags=["Video Processing"],
)


@router.post("/{video_id}/extract-audio")
def extract_video_audio(video_id: str):
    return extract_audio(video_id)
