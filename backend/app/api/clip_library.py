from typing import Literal

import logging

from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Response,
)

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models import Workspace

from app.services.video_service import (
    DEFAULT_WORKSPACE_SLUG,
)

from app.services.scoring_read_service import (
    get_clip_scoring,
    ScoringReadError,
    ScoringReadNotFoundError,
    ScoringReadConsistencyError,
)


from fastapi.responses import FileResponse

from app.services.clip_library_service import (
    list_clips,
    get_clip,
    get_clip_stats,
    list_candidates,
    get_clip_preview_path,
)


router = APIRouter(
    prefix="/api/v1",
    tags=["Clip Library"],
)


ReviewStatus = Literal[
    "not_ready",
    "pending_review",
    "approved",
    "rejected",
]

QualityStatus = Literal[
    "passed",
    "passed_with_warnings",
    "failed",
]

SortOption = Literal[
    "newest",
    "oldest",
    "highest_score",
    "lowest_score",
    "longest",
    "shortest",
]


@router.get("/clips")
def get_clips(
    search: str | None = Query(
        default=None,
        max_length=200,
    ),
    review_status: ReviewStatus | None = None,
    quality_status: QualityStatus | None = None,
    video_id: str | None = None,
    job_id: str | None = None,
    min_score: float | None = Query(
        default=None,
        ge=1,
        le=100,
    ),
    min_duration: float | None = Query(
        default=None,
        ge=0,
    ),
    max_duration: float | None = Query(
        default=None,
        gt=0,
    ),
    sort_by: SortOption = "newest",
    view: Literal["review", "schedule"] | None = None,
    focus: UUID | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(
        default=20,
        ge=1,
        le=100,
    ),
    db: Session = Depends(get_db),
):

    return list_clips(
        search=search,
        review_status=review_status,
        quality_status=quality_status,
        video_id=video_id,
        job_id=job_id,
        min_score=min_score,
        min_duration=min_duration,
        max_duration=max_duration,
        sort_by=sort_by, view=view, focus=str(focus) if focus else None,
        page=page,
        page_size=page_size,
        db=db,
    )


@router.get("/clips/stats")
def get_library_stats():

    return get_clip_stats()


@router.get("/clips/{clip_id}")
def get_clip_details(clip_id: str):

    return get_clip(clip_id)



logger = logging.getLogger(__name__)


def resolve_scoring_workspace(db: Session) -> str:
    from app.services.profile_context import resolve_active_workspace

    workspace = resolve_active_workspace(db, create_default=False)

    if workspace is None:

        raise HTTPException(
            status_code=404,
            detail="Clip not found.",
        )

    return workspace.id


@router.get("/clips/{clip_id}/scoring")
def get_clip_scoring_details(
    clip_id: str,
    response: Response,
    db: Session = Depends(get_db),
):

    response.headers["Cache-Control"] = "no-store"

    try:

        clip_id = str(UUID(clip_id))

    except (ValueError, TypeError, AttributeError):

        raise HTTPException(
            status_code=400,
            detail="Invalid clip identifier.",
        ) from None

    workspace_id = resolve_scoring_workspace(db)

    try:

        return get_clip_scoring(
            db,
            clip_asset_id=clip_id,
            workspace_id=workspace_id,
        )

    except ScoringReadNotFoundError:

        raise HTTPException(
            status_code=404,
            detail="Clip not found.",
        ) from None

    except ScoringReadConsistencyError:

        logger.error(
            "Stored scoring assessment is inconsistent."
        )

        raise HTTPException(
            status_code=500,
            detail="Scoring assessment is unavailable.",
        ) from None

    except ScoringReadError:

        logger.error(
            "Scoring read operation failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Scoring assessment is unavailable.",
        ) from None


@router.get("/clips/{clip_id}/preview")
def preview_clip(clip_id: str):

    path = get_clip_preview_path(clip_id)

    return FileResponse(
        path=path,
        media_type="video/mp4",
    )


@router.get("/clips/{clip_id}/poster")
def clip_poster(clip_id: str):
    from app.services.clip_identity import poster, stamp
    path = get_clip_preview_path(clip_id)
    try:
        jpg = poster(path, stamp(path))
    except OSError:
        jpg = None
    if not jpg:
        raise HTTPException(404, "Frame unavailable.")
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


@router.get("/clips/{clip_id}/comparison")
def clip_comparison(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.clip_identity import compare_cuts
    return compare_cuts(db, resolve_scoring_workspace(db), str(clip_id))


@router.get("/candidates")
def get_candidates(
    video_id: str | None = None,
    job_id: str | None = None,
    min_score: float | None = Query(
        default=None,
        ge=1,
        le=100,
    ),
    rendered: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(
        default=20,
        ge=1,
        le=100,
    ),
):

    return list_candidates(
        video_id=video_id,
        job_id=job_id,
        min_score=min_score,
        rendered=rendered,
        page=page,
        page_size=page_size,
    )


@router.post("/clips/{clip_id}/rescore")
def rescore_clip(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.rescore import recover_score
    return recover_score(db, resolve_scoring_workspace(db), str(clip_id))


@router.get("/clips/{clip_id}/editorial-checks")
def editorial_checks(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.editorial_checks import diagnostics
    return diagnostics(db, resolve_scoring_workspace(db), str(clip_id))


@router.post("/clips/{clip_id}/compare-stories")
def story_comparison(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.editorial_checks import compare_stories
    return compare_stories(db, resolve_scoring_workspace(db), str(clip_id))


@router.post("/clips/{clip_id}/story-review")
def analyze_story(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.editorial_checks import story_review
    return story_review(db, resolve_scoring_workspace(db), str(clip_id))


@router.post("/clips/{clip_id}/hook-options")
def hook_options(clip_id: UUID, db: Session = Depends(get_db)):
    from app.services.editorial_checks import hook_options as generate
    return generate(db, resolve_scoring_workspace(db), str(clip_id))
