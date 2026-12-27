"""Request-scoped active content profile (workspace) isolation context.

Defaults cleanly to the 'default' workspace so existing single-workspace calls
and tests remain 100% backward compatible while multi-profile requests pass
`X-ClipFlow-Profile: <slug>` (or `?profile=<slug>`) to operate strictly within
that brand's isolated workspace.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from app.models import Workspace, ContentProfile

DEFAULT_PROFILE_SLUG = "default"
DEFAULT_PROFILE_NAME = "Default Workspace"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

_ACTIVE_SLUG: ContextVar[str] = ContextVar("clipflow_active_profile_slug", default=DEFAULT_PROFILE_SLUG)
_EXPLICIT: ContextVar[bool] = ContextVar("clipflow_active_profile_explicit", default=False)


def normalize_slug(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        return DEFAULT_PROFILE_SLUG
    if not SLUG_RE.fullmatch(value):
        raise HTTPException(
            status_code=422,
            detail="Invalid profile slug. Use 1-64 lowercase letters, digits, hyphens, or underscores.",
        )
    return value


def get_active_profile_slug() -> str:
    return _ACTIVE_SLUG.get()


def is_explicit_profile_request() -> bool:
    return _EXPLICIT.get()


@contextmanager
def use_profile(slug: str, *, explicit: bool = True):
    clean = normalize_slug(slug)
    t_slug = _ACTIVE_SLUG.set(clean)
    t_exp = _EXPLICIT.set(explicit)
    try:
        yield clean
    finally:
        _ACTIVE_SLUG.reset(t_slug)
        _EXPLICIT.reset(t_exp)


def resolve_active_workspace(db, *, create_default: bool = True) -> Workspace | None:
    """Resolve the active Workspace for the current request/context."""
    slug = get_active_profile_slug()
    workspace = db.scalars(select(Workspace).where(Workspace.slug == slug)).one_or_none()
    if workspace is not None:
        return workspace
    if slug == DEFAULT_PROFILE_SLUG:
        if not create_default:
            return None
        # Two tabs can bootstrap a fresh SQLite database simultaneously.
        db.execute(insert(Workspace).values(name=DEFAULT_PROFILE_NAME, slug=slug)
                   .on_conflict_do_nothing(index_elements=["slug"]))
        return db.scalars(select(Workspace).where(Workspace.slug == slug)).one()
    raise HTTPException(status_code=404, detail=f"Content profile '{slug}' not found.")


def active_workspace_filter_id(db) -> str | None:
    """Return the active workspace_id for list/query isolation.

    Legacy installations may have a single unprofiled workspace. Never
    return an unscoped result when there are multiple possible owners.
    """
    slug = get_active_profile_slug()
    workspace = db.scalars(select(Workspace).where(Workspace.slug == slug)).one_or_none()
    if workspace is not None:
        return workspace.id
    if (is_explicit_profile_request() or slug != DEFAULT_PROFILE_SLUG
            or db.scalar(select(ContentProfile.workspace_id).limit(1))
            or db.scalar(select(Workspace.id).offset(1).limit(1))):
        raise HTTPException(status_code=404, detail=f"Content profile '{slug}' not found.")
    return None


def profile_active(db, workspace_id):
    profile = db.get(ContentProfile, workspace_id, populate_existing=True)
    return profile is None or profile.status == "active"


def active_policy_workspace():
    """SQL predicate shared by discovery, runtime readiness and handoff."""
    from app.models import AutopilotPolicy
    return AutopilotPolicy.workspace_id.not_in(
        select(ContentProfile.workspace_id).where(ContentProfile.status != "active")
    )
