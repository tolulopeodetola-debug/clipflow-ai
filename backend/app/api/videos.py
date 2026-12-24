import mimetypes

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import FileResponse

from app.services.video_service import (
    save_video,
    list_videos,
    get_video_file,
)


router = APIRouter(
    prefix="/api/v1/videos",
    tags=["Videos"],
)


@router.post("/upload")
async def upload_video(file: UploadFile = File(...)):
    return await save_video(file)


@router.get("")
def get_videos():

    videos = list_videos()

    return {
        "count": len(videos),
        "videos": videos,
    }


@router.get("/{video_id}/file")
def get_original_video(video_id: str):

    video_path = get_video_file(video_id)

    media_type, _ = mimetypes.guess_type(video_path.name)

    return FileResponse(
        path=video_path,
        media_type=media_type or "application/octet-stream",
        filename=video_path.name,
    )
