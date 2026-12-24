
from fastapi import APIRouter, Query

from app.services.transcription_service import transcribe_audio

router = APIRouter(
    prefix="/api/v1/videos",
    tags=["Transcription"],
)


@router.post("/{video_id}/transcribe")
def transcribe_video(
    video_id: str,
    language: str | None = Query(
        default=None,
        min_length=2,
        max_length=10,
    ),
):
    return transcribe_audio(
        video_id=video_id,
        language=language,
    )
