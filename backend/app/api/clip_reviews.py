from uuid import UUID
from fastapi import APIRouter

from pydantic import BaseModel, Field, StrictBool

from app.services.clip_review_service import (
    approve_clip,
    reject_clip,
    reopen_clip,
    get_review_history,
)


router = APIRouter(
    prefix="/api/v1/clips",
    tags=["Clip Reviews"],
)


class ReviewRequest(BaseModel):
    duplicate_of: UUID | None = None
    confirm_reuse: StrictBool = False

    reason: str | None = Field(
        default=None,
        max_length=2000,
    )


@router.post("/{clip_id}/approve")
def approve(
    clip_id: str,
    request: ReviewRequest | None = None,
):

    return approve_clip(
        clip_id,
        request.reason if request else None,
        confirm_reuse=bool(request and request.confirm_reuse),
    )


@router.post("/{clip_id}/reject")
def reject(
    clip_id: str,
    request: ReviewRequest | None = None,
):

    return reject_clip(
        clip_id,
        request.reason if request else None,
        duplicate_of=str(request.duplicate_of) if request and request.duplicate_of else None,
    )


@router.post("/{clip_id}/reopen")
def reopen(
    clip_id: str,
    request: ReviewRequest | None = None,
):

    return reopen_clip(
        clip_id,
        request.reason if request else None,
    )


@router.get("/{clip_id}/reviews")
def review_history(clip_id: str):

    return get_review_history(clip_id)
