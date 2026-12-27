"""Centralized multi-profile, multi-niche content brand management API."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services import profiles_service

router = APIRouter(prefix="/api/v1/profiles", tags=["Content profiles"])

FramingMode = Literal["pad", "blur_fill", "smart_crop"]
CaptionStyle = Literal["bold_yellow", "clean_white", "neon_cyan", "minimal_lower"]
ReviewMode = Literal["human_review", "hybrid_autopilot", "full_autopilot"]
ProfileStatus = Literal["active", "paused", "archived"]


class CreateProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=64)
    category: str = Field(default="Custom Niche", min_length=1, max_length=80)
    niche: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    seed_creators: list[str] = Field(default_factory=list, max_length=50)
    seed_channels: list[str] = Field(default_factory=list, max_length=50)
    keywords: list[str] | None = Field(default=None, max_length=50)
    min_clip_seconds: int | None = Field(default=None, ge=10, le=90, strict=True)
    max_clip_seconds: int | None = Field(default=None, ge=15, le=180, strict=True)
    max_clips_per_video: int | None = Field(default=None, ge=1, le=10, strict=True)
    selection_criteria: str | None = Field(default=None, max_length=2000)
    watermark_handle: str | None = Field(default=None, max_length=24)
    framing_mode: FramingMode | None = None
    caption_style: CaptionStyle | None = None
    audio_loudnorm: StrictBool | None = None
    daily_post_target: int | None = Field(default=None, ge=1, le=50, strict=True)
    review_mode: ReviewMode | None = None
    auto_sourcing_enabled: StrictBool = False
    auto_sourcing_inactivity_days: int = Field(default=3, ge=1, le=30, strict=True)


class UpdateProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    niche: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    status: ProfileStatus | None = None
    seed_creators: list[str] | None = Field(default=None, max_length=50)
    seed_channels: list[str] | None = Field(default=None, max_length=50)
    keywords: list[str] | None = Field(default=None, max_length=50)
    min_clip_seconds: int | None = Field(default=None, ge=10, le=90, strict=True)
    max_clip_seconds: int | None = Field(default=None, ge=15, le=180, strict=True)
    max_clips_per_video: int | None = Field(default=None, ge=1, le=10, strict=True)
    selection_criteria: str | None = Field(default=None, max_length=2000)
    watermark_handle: str | None = Field(default=None, max_length=24)
    clear_watermark: StrictBool = False
    framing_mode: FramingMode | None = None
    caption_style: CaptionStyle | None = None
    audio_loudnorm: StrictBool | None = None
    daily_post_target: int | None = Field(default=None, ge=1, le=50, strict=True)
    review_mode: ReviewMode | None = None
    auto_sourcing_enabled: StrictBool | None = None
    auto_sourcing_inactivity_days: int | None = Field(default=None, ge=1, le=30, strict=True)


@router.get("")
def get_profiles(include_archived: bool = Query(False), db: Session = Depends(get_db)):
    result = profiles_service.list_profiles(db, include_archived=include_archived)
    db.commit()
    return result


@router.get("/presets")
def get_profile_presets():
    return {"presets": list(profiles_service.PROFILE_PRESETS)}


@router.post("", status_code=201)
def create_content_profile(body: CreateProfileBody, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    result = profiles_service.create_profile(db, **body.model_dump())
    db.commit()
    return result


@router.get("/{profile_ref}")
def get_content_profile(profile_ref: str, db: Session = Depends(get_db)):
    ws = profiles_service.find_workspace(db, profile_ref)
    profile = profiles_service.ensure_profile(db, ws)
    result = profiles_service.serialize_profile(db, ws, profile)
    db.commit()
    return result


@router.put("/{profile_ref}")
def update_content_profile(profile_ref: str, body: UpdateProfileBody, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    result = profiles_service.update_profile(db, profile_ref, **body.model_dump())
    db.commit()
    return result


@router.delete("/{profile_ref}")
def delete_content_profile(profile_ref: str, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    result = profiles_service.archive_profile(db, profile_ref)
    db.commit()
    return result
