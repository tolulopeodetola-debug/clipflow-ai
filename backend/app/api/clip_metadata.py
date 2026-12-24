from fastapi import APIRouter

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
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
