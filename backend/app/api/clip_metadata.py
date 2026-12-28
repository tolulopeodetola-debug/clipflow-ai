from typing import Literal
from fastapi import APIRouter, Depends

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
)
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services.caption_editor_service import (
    get_clip_captions,
    update_captions_and_rerender,
)
from app.services.clip_metadata_service import (
    update_clip_metadata,
)


router = APIRouter(
    prefix="/api/v1/clips",
    tags=["Clip Metadata"],
)


class ClipMetadataRequest(BaseModel):

    model_config = ConfigDict(
        extra="forbid"
    )

    title: str | None = Field(
        default=None,
        max_length=500,
    )

    description: str | None = Field(
        default=None,
        max_length=5000,
    )

    hashtags: list[str] | None = Field(
        default=None,
        max_length=30,
    )


@router.patch("/{clip_id}/metadata")
def update_metadata(
    clip_id: str,
    request: ClipMetadataRequest,
):

    updates = request.model_dump(
        exclude_unset=True
    )

    return update_clip_metadata(
        clip_id,
        updates,
    )


class CaptionLineEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int = Field(ge=0, strict=True)
    text: str = Field(min_length=1, max_length=300)
    start_cs: int | None = Field(default=None, ge=0, strict=True)
    end_cs: int | None = Field(default=None, gt=0, strict=True)


class CaptionRerenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int | None = Field(default=None, ge=1, strict=True)
    edits: list[CaptionLineEdit] = Field(default_factory=list, max_length=500)
    framing_mode: Literal["pad", "blur_fill", "smart_crop"] = "pad"
    normalize_audio: StrictBool = False
    trim_start_cs: int = Field(default=0, ge=0, strict=True)
    trim_end_cs: int | None = Field(default=None, gt=0, strict=True)
    crop_center: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


@router.get("/{clip_id}/captions")
def read_clip_captions(clip_id: str, db: Session = Depends(get_db)):
    return get_clip_captions(db, clip_id, editor=True)


class FrameRequest(CaptionRerenderRequest):
    preview_cs: int = Field(ge=0, strict=True)


@router.post("/{clip_id}/caption-preview")
def preview_captions(clip_id: str, request: FrameRequest, db: Session = Depends(get_db)):
    return update_captions_and_rerender(db, clip_id, **request.model_dump())


@router.put("/{clip_id}/captions")
def edit_clip_captions(
    clip_id: str,
    request: CaptionRerenderRequest,
    db: Session = Depends(get_db),
):
    result = update_captions_and_rerender(db, clip_id, **request.model_dump())
    db.commit()
    return result
