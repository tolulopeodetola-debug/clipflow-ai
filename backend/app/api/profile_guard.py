"""Check ownership before legacy ID-only media handlers open files or mutate rows."""
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from app.db.session import get_db
from app.models import Video, ProcessingJob, ClipAsset
from app.services.clip_library_service import clip_query
from app.services.profile_context import active_workspace_filter_id


def require_media_owner(request: Request, db=Depends(get_db)):
    params = request.path_params
    if not params.keys() & {"clip_id", "job_id", "video_id"}:
        return
    if "clip_id" in params:
        query = clip_query().with_only_columns(Video.id, maintain_column_froms=True)
        key, column = "clip_id", ClipAsset.id
    elif "job_id" in params:
        query = select(Video.id).join(ProcessingJob, ProcessingJob.video_id == Video.id)
        key, column = "job_id", ProcessingJob.id
    else:
        query = select(Video.id)
        key, column = "video_id", Video.id
    try:
        identifier = str(UUID(str(params[key])))
    except ValueError:
        raise HTTPException(400, "Invalid media ID.") from None
    workspace = active_workspace_filter_id(db)
    if workspace is None:
        raise HTTPException(404, "Workspace not found.")
    if db.scalar(query.where(Video.workspace_id == workspace, column == identifier)) is None:
        raise HTTPException(404, "Media not found.")
