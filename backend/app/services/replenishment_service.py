"""Idle-window autonomous replenishment with historical deduplication and audit trail."""
from datetime import datetime, timezone
from statistics import mean

from sqlalchemy import func, select

from app.api.lifecycle import activity_window, settings as lifecycle_settings
from app.models import (
    CleanupEvent,
    DeliveryEvent,
    Destination,
    ExportPlan,
    MetricSnapshot,
    ProcessingJob,
    PublishingHandoff,
    ReplenishmentRun,
    SourceEntry,
    Video,
)
from app.services.content_rights_verification_service import verify_content_rights
from app.services.video_service import UPLOAD_DIR


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _latest_delivery_states(db, workspace: str) -> dict[str, str]:
    latest_seq = (
        select(
            DeliveryEvent.plan_id,
            func.max(DeliveryEvent.sequence).label("seq"),
        )
        .group_by(DeliveryEvent.plan_id)
        .subquery()
    )
    rows = db.execute(
        select(DeliveryEvent.plan_id, DeliveryEvent.state)
        .join(
            latest_seq,
            (DeliveryEvent.plan_id == latest_seq.c.plan_id)
            & (DeliveryEvent.sequence == latest_seq.c.seq),
        )
        .join(ExportPlan, ExportPlan.id == DeliveryEvent.plan_id)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .where(Destination.workspace_id == workspace)
    ).all()
    return {plan_id: state for plan_id, state in rows}


def _niche_scores(db, workspace: str) -> dict[str, float]:
    rows = db.execute(
        select(MetricSnapshot.niche, MetricSnapshot.views, MetricSnapshot.retention_pct)
        .where(
            MetricSnapshot.workspace_id == workspace,
            MetricSnapshot.niche.is_not(None),
        )
    ).all()
    grouped: dict[str, list[float]] = {}
    for niche, views, retention in rows:
        if views is None and retention is None:
            continue
        score = float(views or 0) * (1.0 + (float(retention or 0) / 100.0))
        grouped.setdefault(niche, []).append(score)
    return {niche: round(mean(vals), 2) for niche, vals in grouped.items()}


def _already_processed_identities(db, workspace: str) -> set[str]:
    """Fingerprints that already produced jobs or were tombstoned after cleanup."""
    processed_hashes = set(
        db.scalars(
            select(SourceEntry.identity)
            .join(ProcessingJob, ProcessingJob.video_id == SourceEntry.video_id)
            .where(
                SourceEntry.workspace_id == workspace,
                SourceEntry.identity.like("sha256:%"),
            )
        ).all()
    )
    tombstoned = set(
        f"sha256:{digest}"
        for digest in db.scalars(
            select(CleanupEvent.sha256).where(
                CleanupEvent.workspace_id == workspace,
                CleanupEvent.dry_run.is_(False),
                CleanupEvent.status == "deleted",
                CleanupEvent.sha256.is_not(None),
            )
        ).all()
        if digest
    )
    return processed_hashes | tombstoned


def evaluate_refill(db, workspace: str, now: datetime | None = None, *, upload_dir=None) -> dict:
    """Evaluate all R11 idle-replenishment gates and rank eligible local sources."""
    now = now or datetime.now(timezone.utc)
    upload_dir = upload_dir or UPLOAD_DIR
    record = lifecycle_settings(db, workspace)
    window = activity_window(record, now)

    delivery_states = _latest_delivery_states(db, workspace)
    verified_plan_ids = {pid for pid, st in delivery_states.items() if st == "verified"}
    in_flight_plans = {
        pid
        for pid, st in delivery_states.items()
        if st in {"submitting", "unknown", "accepted", "retry_wait"}
    }

    blockers: list[str] = []
    if not verified_plan_ids:
        blockers.append("publication_state_unverified")

    if not window["last_activity"]:
        blockers.append("activity_window_unverified")
    elif not window["elapsed"]:
        blockers.append("recent_workspace_activity")

    active_job = db.scalar(
        select(ProcessingJob.id)
        .join(Video)
        .where(
            Video.workspace_id == workspace,
            ProcessingJob.status.in_(["queued", "running", "interrupted"]),
        )
    )
    if active_job:
        blockers.append("processing_pending")

    planned_ids = db.scalars(
        select(ExportPlan.id)
        .join(Destination)
        .where(Destination.workspace_id == workspace, ExportPlan.status == "planned")
    ).all()
    from app.services.plan_decisions import closed_plans
    reported = set(db.scalars(closed_plans())).intersection(planned_ids) - verified_plan_ids
    if reported:
        blockers.append("owner_report_unverified")
    pending_plans = set(planned_ids) - verified_plan_ids - reported
    if pending_plans or (in_flight_plans - reported):
        blockers.append("export_plans_pending")

    handoff_ids = db.scalars(
        select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace)
    ).all()
    if handoff_ids:
        verified_handoffs = set(
            db.scalars(
                select(ExportPlan.handoff_id).where(ExportPlan.id.in_(verified_plan_ids))
            ).all()
        ) if verified_plan_ids else set()
        reported_handoffs = set(db.scalars(select(ExportPlan.handoff_id).where(ExportPlan.id.in_(reported))))
        if set(handoff_ids) - verified_handoffs - reported_handoffs:
            blockers.append("handoffs_unreconciled")

    seen_identities = _already_processed_identities(db, workspace)
    niche_perf = _niche_scores(db, workspace)

    rows = db.execute(
        select(Video, SourceEntry)
        .outerjoin(
            SourceEntry,
            (SourceEntry.video_id == Video.id)
            & (SourceEntry.workspace_id == workspace)
            & (SourceEntry.method == "upload"),
        )
        .where(
            Video.workspace_id == workspace,
            ~select(ProcessingJob.id).where(ProcessingJob.video_id == Video.id).exists(),
            SourceEntry.duplicate_of.is_(None),
        )
        .order_by(Video.created_at.desc())
        .limit(100)
    ).all()

    candidates = []
    for video, source in rows:
        if not source or source.identity in seen_identities:
            continue
        authorization = verify_content_rights(db, workspace_id=workspace, video_id=video.id, now=now)
        if not authorization.confirmed:
            continue
        path = upload_dir / video.stored_filename
        if (
            not path.is_file()
            or path.is_symlink()
            or path.resolve().parent != upload_dir.resolve()
            or path.stat().st_size != video.file_size_bytes
        ):
            continue
        niche = source.niche.strip() if isinstance(source.niche, str) and source.niche.strip() else None
        perf_score = niche_perf.get(niche) if niche else None
        reason = (
            f"Authorized upload in verified-performing niche '{niche}' (index {perf_score})"
            if perf_score is not None
            else "Authorized local upload with no processing attempts"
        )
        candidates.append({
            "video_id": video.id,
            "name": video.original_filename,
            "creator": source.creator,
            "niche": niche,
            "performance_index": perf_score,
            "reason": reason,
            "_sort_key": (perf_score is not None, perf_score or 0.0, video.created_at),
        })

    candidates.sort(key=lambda item: item["_sort_key"], reverse=True)
    for item in candidates:
        item.pop("_sort_key", None)

    return {
        "dry_run": True,
        "ready": not blockers and bool(candidates),
        "blockers": blockers,
        "candidates": candidates,
        "activity": window,
        "enqueued": 0,
    }


def serialize_run(row: ReplenishmentRun) -> dict:
    return {
        "id": row.id,
        "triggered_at": _utc(row.triggered_at),
        "dry_run": row.dry_run,
        "status": row.status,
        "idle_hours": row.idle_hours,
        "last_activity_at": _utc(row.last_activity_at),
        "blockers": list(row.blockers_json or []),
        "selected_video_id": row.selected_video_id,
        "created_job_id": row.created_job_id,
        "rationale": row.rationale,
    }


def recent_runs(db, workspace: str, *, limit: int = 15) -> list[dict]:
    rows = db.scalars(
        select(ReplenishmentRun)
        .where(ReplenishmentRun.workspace_id == workspace)
        .order_by(ReplenishmentRun.triggered_at.desc(), ReplenishmentRun.id.desc())
        .limit(limit)
    ).all()
    return [serialize_run(r) for r in rows]


def run_replenishment(
    db,
    workspace: str,
    *,
    dry_run: bool = True,
    now: datetime | None = None,
    max_clips: int = 5,
    language: str | None = None,
    upload_dir=None,
) -> dict:
    """Evaluate and optionally enqueue one authorized source after the idle window."""
    now = now or datetime.now(timezone.utc)
    evaluation = evaluate_refill(db, workspace, now=now, upload_dir=upload_dir)
    record = lifecycle_settings(db, workspace)
    blockers = evaluation["blockers"]
    candidates = evaluation["candidates"]

    selected_video_id = None
    created_job_id = None

    if blockers:
        status = "blocked"
        rationale = "Blocked by: " + ", ".join(blockers)
    elif not candidates:
        status = "no_candidates"
        rationale = "Idle window met, but no eligible authorized local uploads remain."
    elif dry_run:
        top = candidates[0]
        selected_video_id = top["video_id"]
        status = "previewed"
        rationale = f"Dry-run selected {top['name']}: {top['reason']}"
    else:
        top = candidates[0]
        selected_video_id = top["video_id"]
        job = ProcessingJob(
            video_id=selected_video_id,
            status="queued",
            current_stage="queued",
            progress=0,
            max_clips=max_clips,
            language=language,
            attempt_count=0,
        )
        db.add(job)
        db.flush()
        created_job_id = job.id
        status = "enqueued"
        rationale = f"Enqueued {top['name']} for processing: {top['reason']}"

    audit = ReplenishmentRun(
        workspace_id=workspace,
        triggered_at=now,
        dry_run=dry_run,
        status=status,
        idle_hours=record.idle_hours,
        last_activity_at=record.last_activity,
        blockers_json=blockers,
        selected_video_id=selected_video_id,
        created_job_id=created_job_id,
        rationale=rationale[:500],
    )
    db.add(audit)
    db.flush()

    return {
        "run": serialize_run(audit),
        "dry_run": dry_run,
        "ready": evaluation["ready"],
        "blockers": blockers,
        "candidates": candidates,
        "activity": evaluation["activity"],
        "enqueued": 1 if created_job_id else 0,
    }
