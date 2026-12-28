from fastapi import APIRouter, Query
from fastapi.responses import FileResponse

from app.services.clip_delivery_service import (
    get_download_asset,
    get_publishing_readiness,
    list_publishing_ready,
)


router = APIRouter(
    prefix="/api/v1/clips",
    tags=["Clip Delivery"],
)


@router.get("/publishing-ready")
def publishing_ready(
    page: int = Query(
        default=1,
        ge=1,
    ),
    page_size: int = Query(
        default=20,
        ge=1,
        le=100,
    ),
):

    return list_publishing_ready(
        page=page,
        page_size=page_size,
    )


@router.get("/{clip_id}/readiness")
def clip_readiness(clip_id: str):

    return get_publishing_readiness(
        clip_id
    )


@router.get("/{clip_id}/download")
def download_clip(clip_id: str):

    asset = get_download_asset(clip_id)

    return FileResponse(
        path=asset["path"],
        filename=asset["filename"],
        media_type="video/mp4",
        content_disposition_type="attachment",
        headers={"Cache-Control":"no-store"},
    )
