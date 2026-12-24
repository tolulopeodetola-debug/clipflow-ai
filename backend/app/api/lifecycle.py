"""Workspace lifecycle preferences. Storage access is strictly read-only."""
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.operator import Input, owner, source, utc
from app.db.session import get_db
from app.models import LifecycleSettings, SourceProtection
from app.services.video_service import get_default_workspace

router = APIRouter(prefix="/api/v1/operations", tags=["Lifecycle settings"])


class Preferences(Input):
    version: int = Field(ge=0, strict=True)
    idle_hours: int = Field(ge=24, le=36, strict=True)
    original_days: int = Field(ge=1, le=36500, strict=True)
    clip_days: int = Field(ge=1, le=36500, strict=True)
    audio_days: int = Field(ge=1, le=36500, strict=True)
    automatic_cleanup: StrictBool | None = None


class Pin(Input):
    pinned: StrictBool


def settings(db, workspace):
    record = db.get(LifecycleSettings, workspace) if workspace else None
    return record or LifecycleSettings(workspace_id=workspace, version=0, idle_hours=24,
                                       original_days=90, clip_days=90, audio_days=7,
                                       automatic_cleanup=True, cleanup_frequency="daily")


def activity_window(record, now):
    last = utc(record.last_activity)
    threshold = datetime.fromisoformat(last) + timedelta(hours=record.idle_hours) if last else None
    return {"last_activity": last, "idle_hours": record.idle_hours,
            "eligible_after": threshold, "elapsed": bool(threshold and now >= threshold)}


@router.put("/settings")
def preferences(body: Preferences, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    record = settings(db, get_default_workspace(db).id)
    if body.version != record.version:
        raise HTTPException(409, "Settings changed. Refresh before saving again.")
    for name, value in body.model_dump(exclude={"version"}).items():
        if value is not None:
            setattr(record, name, value)
    record.version += 1
    record.last_activity = datetime.now(timezone.utc)
    db.add(record)
    db.commit()
    return {
        "version": record.version,
        "automatic_cleanup": bool(record.automatic_cleanup),
        "cleanup_frequency": record.cleanup_frequency,
        "deletion_enabled": False,
    }


@router.post("/activity")
def activity(db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        return {"recorded": False}
    record = settings(db, workspace)
    record.last_activity = datetime.now(timezone.utc)
    db.add(record)
    db.commit()
    return {"recorded": True}


@router.put("/videos/{video_id}/pin")
def pin(video_id: UUID, body: Pin, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    video = source(db, video_id)
    protection = db.get(SourceProtection, video.id) or SourceProtection(video_id=video.id)
    protection.pinned = body.pinned
    protection.changed_at = datetime.now(timezone.utc)
    record = settings(db, video.workspace_id)
    record.last_activity = protection.changed_at
    db.add_all([protection, record])
    db.commit()
    return {"pinned": body.pinned, "deletion_enabled": False}
