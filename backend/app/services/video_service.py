import hashlib
import mimetypes
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import UploadFile, HTTPException
from sqlalchemy import select, text
from app.services.source_registry import register
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import SessionLocal
from app.models import Workspace, Video
from app.services.profile_context import (
    DEFAULT_PROFILE_NAME,
    DEFAULT_PROFILE_SLUG,
    active_workspace_filter_id,
    resolve_active_workspace,
)


BACKEND_DIR = Path(__file__).resolve().parents[2]

UPLOAD_DIR = BACKEND_DIR / "storage" / "uploads"

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm"}

MAX_FILE_SIZE = 2 * 1024 * 1024 * 1024

DEFAULT_WORKSPACE_NAME = DEFAULT_PROFILE_NAME
DEFAULT_WORKSPACE_SLUG = DEFAULT_PROFILE_SLUG


def get_default_workspace(db) -> Workspace:
    return resolve_active_workspace(db, create_default=True)


def serialize_video(video: Video) -> dict:
    created_at = video.created_at

    if created_at.tzinfo is None:
        created_at = created_at.replace(
            tzinfo=timezone.utc
        )

    return {
        "video_id": video.id,
        "original_filename": video.original_filename,
        "stored_filename": video.stored_filename,
        "file_size_bytes": video.file_size_bytes,
        "status": video.status,
        "created_at": created_at.isoformat(),
    }


async def save_video(file: UploadFile):
    original_name = file.filename or "video"

    extension = Path(original_name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        await file.close()

        raise HTTPException(
            status_code=400,
            detail=f"Unsupported video format: {extension}",
        )

    if len(original_name) > 500:
        await file.close()

        raise HTTPException(
            status_code=400,
            detail="Video filename is too long.",
        )

    video_id = str(uuid.uuid4())

    stored_name = f"{video_id}{extension}"

    destination = UPLOAD_DIR / stored_name

    digest = hashlib.sha256()
    total_size = 0

    try:
        with destination.open("wb") as buffer:

            while chunk := await file.read(1024 * 1024):

                total_size += len(chunk)

                if total_size > MAX_FILE_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail="Video exceeds the 2 GB upload limit.",
                    )

                digest.update(chunk)
                buffer.write(chunk)

        if total_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Uploaded video is empty.",
            )

        mime_type, _ = mimetypes.guess_type(stored_name)

        with SessionLocal() as db:

            db.execute(text("BEGIN IMMEDIATE"))
            workspace = get_default_workspace(db)

            video = Video(
                id=video_id,
                workspace_id=workspace.id,
                original_filename=original_name,
                stored_filename=stored_name,
                file_size_bytes=total_size,
                mime_type=mime_type,
                duration_seconds=None,
                source_type="upload",
                status="uploaded",
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )

            db.add(video)
            db.flush()
            entry = register(db, workspace.id, str(uuid.uuid4()), "upload", 1,
                             "sha256:" + digest.hexdigest(), video=video)
            duplicate = entry.duplicate_of is not None
            db.commit()

        return {
            "video_id": video_id,
            "duplicate": duplicate,
            "original_filename": original_name,
            "stored_filename": stored_name,
            "file_size_bytes": total_size,
            "status": "uploaded",
        }

    except SQLAlchemyError as exc:

        destination.unlink(missing_ok=True)

        raise HTTPException(
            status_code=500,
            detail="Could not save video metadata.",
        ) from exc

    except Exception:

        destination.unlink(missing_ok=True)

        raise

    finally:

        await file.close()


def list_videos(db=None) -> list[dict]:
    from contextlib import nullcontext

    try:
        ctx = nullcontext(db) if db is not None else SessionLocal()
        with ctx as session:

            stmt = select(Video)
            ws_id = active_workspace_filter_id(session)
            if ws_id is not None:
                stmt = stmt.where(Video.workspace_id == ws_id)

            videos = session.scalars(
                stmt.order_by(
                    Video.created_at.desc(),
                    Video.id.desc(),
                )
            ).all()

            return [
                serialize_video(video)
                for video in videos
            ]

    except SQLAlchemyError as exc:

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve videos.",
        ) from exc


def get_video_file(video_id: str) -> Path:

    try:
        video_id = str(uuid.UUID(video_id))

    except (ValueError, TypeError):

        raise HTTPException(
            status_code=400,
            detail="Invalid video ID.",
        )

    try:
        with SessionLocal() as db:

            video = db.get(Video, video_id)

            if video is None:
                raise HTTPException(
                    status_code=404,
                    detail="Video not found.",
                )

            stored_name = video.stored_filename

    except SQLAlchemyError as exc:

        raise HTTPException(
            status_code=500,
            detail="Could not retrieve video metadata.",
        ) from exc

    if not stored_name or Path(stored_name).name != stored_name:

        raise HTTPException(
            status_code=500,
            detail="Invalid stored video filename.",
        )

    video_path = UPLOAD_DIR / stored_name

    if not video_path.is_file():

        raise HTTPException(
            status_code=404,
            detail="Uploaded video file not found.",
        )

    return video_path
