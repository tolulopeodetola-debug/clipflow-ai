import os
import re

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from app.api.profile_guard import require_media_owner
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.db.init_db import init_db
from app.db.session import engine
from app.services.profile_context import (
    DEFAULT_PROFILE_SLUG,
    normalize_slug,
    use_profile,
)

from app.api.videos import router as videos_router
from app.api.processing import router as processing_router
from app.api.transcription import router as transcription_router
from app.api.moments import router as moments_router
from app.api.clips import router as clips_router
from app.api.quality import router as quality_router
from app.api.jobs import router as jobs_router


@asynccontextmanager
async def lifespan(app: FastAPI):

    init_db()

    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title="ClipFlow AI",
    description=(
        "AI-powered video clipping "
        "and content automation platform"
    ),
    version="0.1.0",
    lifespan=lifespan,
)


LEGACY_PROCESSING_PATTERN = re.compile(
    r"^/api/v1/videos/[^/]+/"
    r"(?:extract-audio|transcribe|detect-moments"
    r"|candidates/[^/]+/(?:render|quality-check))/?$"
)


@app.middleware("http")
async def protect_processing_pipeline(
    request: Request,
    call_next,
):

    if (
        request.method == "POST"
        and LEGACY_PROCESSING_PATTERN.fullmatch(
            request.url.path
        )
    ):

        return JSONResponse(
            status_code=409,
            content={
                "detail": (
                    "Manual processing is disabled. "
                    "Use the automated processing endpoint."
                )
            },
        )

    return await call_next(request)


@app.middleware("http")
async def bind_active_profile(
    request: Request,
    call_next,
):
    raw_header = request.headers.get("X-ClipFlow-Profile")
    raw_query = request.query_params.get("profile")
    raw = raw_header if raw_header is not None and raw_header.strip() else raw_query
    if raw is not None and raw.strip():
        try:
            slug = normalize_slug(raw)
        except Exception as exc:
            detail = getattr(exc, "detail", "Invalid profile slug.")
            return JSONResponse(status_code=422, content={"detail": detail})
        with use_profile(slug, explicit=True):
            return await call_next(request)
    with use_profile(DEFAULT_PROFILE_SLUG, explicit=False):
        return await call_next(request)


_default_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]
_extra_origins = [
    origin.strip()
    for origin in os.getenv("CLIPFLOW_CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys([*_default_origins, *_extra_origins])),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(videos_router, dependencies=[Depends(require_media_owner)])
app.include_router(processing_router, dependencies=[Depends(require_media_owner)])
app.include_router(transcription_router, dependencies=[Depends(require_media_owner)])
app.include_router(moments_router, dependencies=[Depends(require_media_owner)])
app.include_router(clips_router, dependencies=[Depends(require_media_owner)])
app.include_router(quality_router, dependencies=[Depends(require_media_owner)])
app.include_router(jobs_router, dependencies=[Depends(require_media_owner)])

from app.api.clip_library import router as clip_library_router
from app.api.clip_delivery import router as clip_delivery_router
app.include_router(clip_delivery_router, dependencies=[Depends(require_media_owner)])
app.include_router(clip_library_router, dependencies=[Depends(require_media_owner)])

from app.api.clip_reviews import router as clip_reviews_router
app.include_router(clip_reviews_router, dependencies=[Depends(require_media_owner)])

from app.api.clip_metadata import router as clip_metadata_router
app.include_router(clip_metadata_router, dependencies=[Depends(require_media_owner)])


@app.get("/")
def root():

    return {
        "name": "ClipFlow AI",
        "status": "running",
        "version": "0.1.0",
    }


@app.get("/health")
def health():

    return {"status": "healthy"}

from app.api.operator import router as operator_router
app.include_router(operator_router)

from app.api.sources import router as sources_router
app.include_router(sources_router)

from app.api.distribution import router as distribution_router
app.include_router(distribution_router)

from app.api.operations import router as operations_router
app.include_router(operations_router)

from app.api.lifecycle import router as lifecycle_router
app.include_router(lifecycle_router)

from app.api.test_crowd import router as test_crowd_router
app.include_router(test_crowd_router)

from app.api.profiles import router as profiles_router
app.include_router(profiles_router)
