import os
import re

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.db.init_db import init_db
from app.db.session import engine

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


app.include_router(videos_router)
app.include_router(processing_router)
app.include_router(transcription_router)
app.include_router(moments_router)
app.include_router(clips_router)
app.include_router(quality_router)
app.include_router(jobs_router)

from app.api.clip_library import router as clip_library_router
from app.api.clip_delivery import router as clip_delivery_router
app.include_router(clip_delivery_router)
app.include_router(clip_library_router)

from app.api.clip_reviews import router as clip_reviews_router
app.include_router(clip_reviews_router)

from app.api.clip_metadata import router as clip_metadata_router
app.include_router(clip_metadata_router)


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
