"""Explain protection for each source tree. Never enumerate or mutate media paths."""
from collections import defaultdict
from datetime import timedelta, timezone

from sqlalchemy import select

from app.models import (ClipAsset, ClipAutopilot, Destination, ExportPlan,
                        ProcessingJob, PublishingHandoff, Video)
from app.services.clip_library_service import clip_query


def retention_preview(db, workspace, preferences, pins, now):
    reasons = defaultdict(set)
    for vid in pins:
        reasons[vid].add("pinned")
    for vid, status in db.execute(select(ProcessingJob.video_id, ProcessingJob.status)
                                  .join(Video).where(Video.workspace_id == workspace)):
        if status in ("queued", "running", "interrupted"):
            reasons[vid].add("processing_pending")
        if status == "failed":
            reasons[vid].add("failed_attempt")
    records = (clip_query().outerjoin(ClipAutopilot, ClipAutopilot.clip_asset_id == ClipAsset.id)
               .outerjoin(PublishingHandoff, (PublishingHandoff.clip_asset_id == ClipAsset.id)
                          & PublishingHandoff.withdrawn_at.is_(None) & (PublishingHandoff.workspace_id == workspace))
               .outerjoin(ExportPlan, (ExportPlan.handoff_id == PublishingHandoff.id)
                          & (ExportPlan.status == "planned")
                          & ExportPlan.destination_id.in_(select(Destination.id).where(
                              Destination.workspace_id == workspace)))
               .where(Video.workspace_id == workspace)
               .with_only_columns(Video.id, ClipAsset.review_status, ClipAutopilot.human_hold_active,
                                  PublishingHandoff.id, ExportPlan.id))
    for vid, review, held, handoff, plan in db.execute(records):
        if review in ("pending_review", "not_ready"):
            reasons[vid].add("review_pending")
        if held:
            reasons[vid].add("human_hold")
        if handoff:
            reasons[vid].add("handoff_unreconciled")
        if plan:
            reasons[vid].add("manual_export_planned")
        reasons[vid].add("publication_unverified")
    result = []
    for video in db.scalars(select(Video).where(Video.workspace_id == workspace).order_by(Video.id)):
        threshold = video.created_at.replace(tzinfo=timezone.utc) + timedelta(days=preferences.original_days)
        if now < threshold:
            reasons[video.id].add("original_retention_window")
        reasons[video.id].add("recovery_checks_pending")
        result.append(dict(video_id=video.id, original_retention_until=threshold,
                           protected=True, reasons=sorted(reasons[video.id])))
    return result
