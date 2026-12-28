"""Read-only workspace reporting. No cleanup, model calls, or publishing."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, Field, StrictBool
from typing import Literal
from uuid import UUID
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.operator import Input, active_policy, owner
from app.api.lifecycle import settings
from app.db.session import get_db
from app.models import (SourceProtection, ClipAsset, Destination, DestinationConnection, ExportPlan,
                        ProcessingJob, PublishingHandoff, SourceEntry, Video)
from app.services.clip_library_service import clip_query
from app.services.production_metrics import production_metrics
from app.services.delivery_journal import delivery_summary
from app.services.analytics_feedback import (
    AnalyticsSnapshotError,
    list_snapshots,
    record_snapshot,
    score_calibration, editorial_feedback,
    snapshot_summary,
)
from app.services.replenishment_service import evaluate_refill, recent_runs, run_replenishment
from app.services.retention_preview import retention_preview
from app.services.retention_service import cleanup_history, plan_cleanup
from app.services.worker_health import acknowledge_alert, list_alerts, list_worker_health

router = APIRouter(prefix="/api/v1/operations", tags=["Workspace operations"])


def grouped(db, column, query):
    return dict(db.execute(query.with_only_columns(column, func.count(), maintain_column_froms=True)
                           .group_by(column)).all())


@router.get("/health")
def operational_health(db: Session = Depends(get_db)):
    from alembic.migration import MigrationContext

    workspace = owner(db)
    now = datetime.now(timezone.utc)
    rev = MigrationContext.configure(db.connection()).get_current_revision()
    policy = active_policy(db, workspace) if workspace else None
    record = settings(db, workspace)
    active_jobs = db.scalar(
        select(func.count()).select_from(ProcessingJob).join(Video).where(
            Video.workspace_id == workspace,
            ProcessingJob.status.in_(["queued", "running", "interrupted"]),
        )
    ) or 0 if workspace else 0
    failed_jobs = db.scalar(
        select(func.count()).select_from(ProcessingJob).join(Video).where(
            Video.workspace_id == workspace, ProcessingJob.status == "failed",
        )
    ) or 0 if workspace else 0
    pending_reviews = db.scalar(
        select(func.count()).select_from(
            clip_query().where(
                Video.workspace_id == workspace,
                ClipAsset.review_status == "pending_review",
            ).subquery()
        )
    ) or 0 if workspace else 0
    queued_handoffs = db.scalar(
        select(func.count()).select_from(PublishingHandoff).where(
            PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace
        )
    ) or 0 if workspace else 0
    from app.services.portfolio_metrics import export_progress, legacy_permission_ids, permission_gaps
    progress = export_progress(db, workspace, now)
    pending_ids = legacy_permission_ids(db, workspace)
    gaps = permission_gaps(db, workspace)
    permissions = len(gaps)
    total_destinations = db.scalar(
        select(func.count()).select_from(Destination).where(Destination.workspace_id == workspace)
    ) or 0 if workspace else 0
    connected_destinations = db.scalar(
        select(func.count()).select_from(DestinationConnection).where(
            DestinationConnection.workspace_id == workspace,
            DestinationConnection.status == "connected",
        )
    ) or 0 if workspace else 0
    from app.services.clip_identity import Catalogue
    media = Catalogue(db, workspace).summary()
    workers = list_worker_health(db, now=now)
    active_alerts = list_alerts(db, workspace, include_acknowledged=False, limit=10) if workspace else []
    worker_issues = [row["worker_name"] for row in workers if row["status"] != "healthy" or row["stale"]]
    issues = len(worker_issues) + len(active_alerts) + progress["overdue_exports"] + permissions
    return {
        **media,
        "status": "degraded" if issues else "ok",
        "worker_issues": worker_issues,
        "attention_count": issues,
        "overdue_exports": progress["overdue_exports"],
        "permissions_to_verify": permissions,
        "legacy_permission_video_ids": pending_ids, "permission_gap_ids": gaps,
        "as_of": now,
        "schema_revision": rev,
        "autopilot_configured": policy is not None,
        "autopilot_enabled": bool(policy and policy.configuration.get("enabled") is True),
        "active_jobs": active_jobs,
        "failed_jobs": failed_jobs,
        "pending_reviews": pending_reviews,
        "queued_handoffs": queued_handoffs,
        "planned_exports": progress["planned_exports_count"],
        "total_destinations": total_destinations,
        "connected_destinations": connected_destinations,
        "automatic_cleanup": bool(record.automatic_cleanup),
        "cleanup_frequency": record.cleanup_frequency,
        "deletion_enabled": False,
        "publishing_authorized": False,
        "workers": workers,
        "active_alert_count": len(active_alerts),
        "active_alerts": active_alerts,
    }


@router.get("/alerts")
def operational_alerts(include_acknowledged: bool = False, db: Session = Depends(get_db)):
    workspace = owner(db)
    return {
        "alerts": list_alerts(db, workspace, include_acknowledged=include_acknowledged)
        if workspace else []
    }


@router.post("/alerts/{alert_id}/acknowledge")
def ack_operational_alert(alert_id: UUID, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    updated = acknowledge_alert(db, workspace, str(alert_id))
    if not updated:
        raise HTTPException(404, "Alert not found.")
    db.commit()
    return updated


@router.get("/calibration")
def scoring_calibration(db: Session = Depends(get_db)):
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    return score_calibration(db, workspace)


@router.get("/analytics")
def analytics(db: Session = Depends(get_db)):
    workspace = owner(db)
    now = datetime.now(timezone.utc)
    clips = clip_query().where(Video.workspace_id == workspace)
    jobs = select(ProcessingJob).join(Video).where(Video.workspace_id == workspace)
    return {
        "as_of": now, "jobs": grouped(db, ProcessingJob.status, jobs),
        "quality": grouped(db, ClipAsset.quality_status, clips),
        "reviews": grouped(db, ClipAsset.review_status, clips),
        **production_metrics(db, workspace, now),
        "handoffs": db.scalar(select(func.count()).select_from(PublishingHandoff)
                             .where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace)),
        "duplicate_sources": db.scalar(select(func.count()).select_from(SourceEntry)
            .where(SourceEntry.workspace_id == workspace, SourceEntry.status == "duplicate")),
        **delivery_summary(db, workspace),
        **snapshot_summary(db, workspace),
        "editorial": editorial_feedback(db, workspace),
    }


class SnapshotInput(Input):
    plan_id: UUID
    observed_at: AwareDatetime
    views: int | None = Field(default=None, ge=0, strict=True)
    likes: int | None = Field(default=None, ge=0, strict=True)
    comments: int | None = Field(default=None, ge=0, strict=True)
    shares: int | None = Field(default=None, ge=0, strict=True)
    watch_time_seconds: float | None = Field(default=None, ge=0)
    retention_pct: float | None = Field(default=None, ge=0, le=100)
    source: Literal["provider_api", "operator_verified"] = "operator_verified"


@router.get("/metrics/snapshots")
def metric_snapshots(db: Session = Depends(get_db)):
    workspace = owner(db)
    return {"snapshots": list_snapshots(db, workspace) if workspace else []}


@router.post("/metrics/snapshots")
def create_metric_snapshot(body: SnapshotInput, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    try:
        snap = record_snapshot(
            db,
            workspace,
            plan_id=str(body.plan_id),
            observed_at=body.observed_at,
            views=body.views,
            likes=body.likes,
            comments=body.comments,
            shares=body.shares,
            watch_time_seconds=body.watch_time_seconds,
            retention_pct=body.retention_pct,
            source=body.source,
        )
    except AnalyticsSnapshotError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    from app.services.analytics_feedback import serialize_snapshot
    return serialize_snapshot(snap)


@router.get("/inventory")
def inventory(db: Session = Depends(get_db)):
    workspace = owner(db)
    sources = select(Video).where(Video.workspace_id == workspace)
    clips = clip_query().where(Video.workspace_id == workspace)
    active = db.scalar(select(func.count()).select_from(ProcessingJob).join(Video)
                       .where(Video.workspace_id == workspace,
                              ProcessingJob.status.in_(["queued", "running", "interrupted"])))
    from app.services.portfolio_metrics import export_progress
    plans = export_progress(db, workspace, datetime.now(timezone.utc))["planned_exports_count"]
    source_bytes = db.scalar(sources.with_only_columns(func.sum(Video.file_size_bytes)))
    clip_bytes = db.scalar(clips.with_only_columns(func.sum(ClipAsset.file_size_bytes)))
    record = settings(db, workspace)
    pins = db.scalars(select(SourceProtection.video_id).join(Video).where(
        Video.workspace_id == workspace, SourceProtection.pinned.is_(True))).all()
    now = datetime.now(timezone.utc)
    cleanup_plan = plan_cleanup(db, workspace, now=now) if workspace else {
        "eligible_count": 0, "reclaimable_bytes": 0, "items": [],
    }
    return {"dry_run": True, "deletion_enabled": False, "deletable_files": cleanup_plan["eligible_count"],
            "reclaimable_bytes": cleanup_plan["reclaimable_bytes"],
            "automatic_cleanup": bool(record.automatic_cleanup),
            "cleanup_frequency": record.cleanup_frequency,
            "protection": retention_preview(db, workspace, record, pins, now),
            "source_bytes": source_bytes or 0, "clip_bytes": clip_bytes or 0,
            "protected_jobs": active, "manual_plans": plans, "pinned_video_ids": pins,
            "version": record.version, "idle_hours": record.idle_hours,
            "retention_days": {"originals": record.original_days, "published_clips": record.clip_days,
                               "intermediate_audio": record.audio_days},
            "recent_cleanup_events": cleanup_history(db, workspace, limit=10) if workspace else [],
            "blockers": ["publication_unverified", "recovery_checks_pending"]}


@router.post("/cleanup/plan")
def cleanup_dry_run_plan(db: Session = Depends(get_db)):
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    return plan_cleanup(db, workspace)


@router.get("/cleanup/history")
def cleanup_event_history(db: Session = Depends(get_db)):
    workspace = owner(db)
    return {"events": cleanup_history(db, workspace) if workspace else []}


class RefillRunInput(Input):
    dry_run: StrictBool = True
    max_clips: int = Field(default=5, ge=1, le=20, strict=True)


@router.get("/refill")
def refill(db: Session = Depends(get_db)):
    workspace = owner(db)
    report = evaluate_refill(db, workspace)
    report["runs"] = recent_runs(db, workspace, limit=10) if workspace else []
    return report


@router.post("/refill/run")
def trigger_refill(body: RefillRunInput, db: Session = Depends(get_db)):
    db.execute(text("BEGIN IMMEDIATE"))
    workspace = owner(db)
    if not workspace:
        raise HTTPException(404, "Workspace not found.")
    result = run_replenishment(
        db,
        workspace,
        dry_run=body.dry_run,
        max_clips=body.max_clips,
    )
    if not body.dry_run and result["blockers"]:
        db.commit()
        raise HTTPException(
            409,
            "Replenishment blocked: " + ", ".join(result["blockers"]),
        )
    db.commit()
    return result


class WorkerCommand(Input):
    worker: Literal["processing", "supervisor"]
    action: Literal["start", "stop", "restart"]
    slots: int = Field(default=1, ge=1, le=4, strict=True)


@router.get("/workers")
def worker_status(db: Session = Depends(get_db)):
    from app.services.worker_manager import workers, host_resources, available_slots
    from app.services.worker_controls import paused
    from app.services.processing_job_service import preview_claims
    health = list_worker_health(db)
    managed = {key: worker.snapshot() for key, worker in workers.items()}
    preview = preview_claims(managed["processing"]["slots"])
    resources = host_resources()
    capacity = available_slots(managed["processing"]["slots"], resources)
    return {"managed": managed, "workers": health, "resources": resources,
            "effective_slots": 0 if paused("generation") else capacity,
            "running": preview["running"], "generation_paused": paused("generation"),
            "waiting_profiles": len(preview["planned"])}


@router.post("/workers")
def manage_worker(command: WorkerCommand, request: Request, db: Session = Depends(get_db)):
    from app.services.worker_manager import workers
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or request.headers.get("origin") not in {"http://127.0.0.1:3000", "http://localhost:3000"}
            or request.headers.get("x-clipflow-control") != "local-only"):
        raise HTTPException(403, "Worker control is restricted to the local workspace.")
    worker = workers[command.worker]
    if command.action == "start" and any(
            row["worker_name"] == command.worker and row["status"] not in {"not_started", "stopped"}
            and not row["stale"] for row in list_worker_health(db)):
        raise HTTPException(409, "Another worker recently checked in. Inspect it before starting.")
    try:
        return worker.control(command.action, command.slots)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "Worker state changed or launch failed. Check local processes.") from exc
