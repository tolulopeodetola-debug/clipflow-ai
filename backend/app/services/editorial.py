"""Advisory selection. Only the delivery journal can authorize submission."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import (Candidate, ClipAsset, ClipAutopilot, ClipScore, Destination, ExportPlan,
                        ProcessingJob, PublishingHandoff, Video)
from app.services import quarantine_service
from app.services.delivery_journal import DeliveryBlocked
from app.services.test_crowd_service import latest_session, require_nomination


def shortlist(db, workspace, platform, now=None):
    now = now or datetime.now(timezone.utc)
    result = []
    root = quarantine_service.BACKEND_DIR.resolve()
    for dest in db.scalars(select(Destination).where(
            Destination.workspace_id == workspace, Destination.platform == platform)):
        zone = ZoneInfo(dest.timezone_name)
        plans = db.execute(select(ExportPlan, PublishingHandoff.clip_asset_id)
            .join(PublishingHandoff, ExportPlan.handoff_id == PublishingHandoff.id)
            .where(ExportPlan.destination_id == dest.id, ExportPlan.status == "planned")).all()
        booked = {clip_id for _, clip_id in plans}
        used = sum(plan.planned_at.replace(tzinfo=timezone.utc).astimezone(zone).date()
                   == now.astimezone(zone).date() for plan, _ in plans)
        remaining = max(0, dest.daily_limit - used)
        choices = []
        seen = set()
        rows = db.execute(select(PublishingHandoff, ClipAsset, ClipScore, Video.id)
            .join(ClipAsset, ClipAsset.id == PublishingHandoff.clip_asset_id)
            .join(ClipAutopilot, ClipAutopilot.id == PublishingHandoff.clip_autopilot_id)
            .join(ClipScore, ClipScore.id == PublishingHandoff.score_id)
            .join(Candidate, Candidate.id == ClipAsset.candidate_id)
            .join(ProcessingJob, ProcessingJob.id == Candidate.processing_job_id)
            .join(Video, Video.id == ProcessingJob.video_id)
            .where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.workspace_id == workspace, Video.workspace_id == workspace,
                   ClipAutopilot.human_hold_active.is_(False),
                   ClipAsset.review_status == "approved", ClipAsset.quality_status.in_(
                       ["passed", "passed_with_warnings"])))
        for handoff, clip, score, source in rows:
            panel = latest_session(db, workspace, clip.id, platform)
            if not panel or not panel.media_sha256:
                continue
            if clip.id in booked:
                seen.add(panel.media_sha256)
                continue
            if not remaining:
                continue
            try:
                path = quarantine_service._safe_resolve(clip.clip_path, root / "storage", root)
                require_nomination(db, workspace, clip.id, platform, path)
            except (DeliveryBlocked, OSError, quarantine_service.QuarantineError):
                continue
            choices.append((panel, clip, score, source, handoff))
        choices.sort(key=lambda x: (-x[0].approval_pct, -x[0].average_score,
                                    -(x[2].virality_score or 0), x[1].id))
        sources = set()
        picks = []
        for panel, clip, score, source, handoff in choices:
            if len(picks) >= remaining:
                break
            if source in sources or panel.media_sha256 in seen:
                continue
            seen.add(panel.media_sha256)
            sources.add(source)
            picks.append(dict(clip_id=clip.id, title=clip.title, handoff_id=handoff.id,
                              approval=panel.approval_pct, average=panel.average_score,
                              virality=score.virality_score))
        result.append(dict(destination_id=dest.id, handle=dest.handle, timezone=dest.timezone_name,
                           remaining=remaining, daily_limit=dest.daily_limit, picks=picks))
    return result
