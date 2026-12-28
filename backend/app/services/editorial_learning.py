"""Workspace-only editorial signals. Free-form review notes never enter a prompt."""
from collections import Counter, defaultdict
from statistics import mean

from sqlalchemy import select

from app.models import (Candidate, ClipAsset, DeliveryEvent, ProcessingJob,
                        ReviewDecision, SourceEntry, Video)

HINTS = {
    "Slow start": "Start at the first specific claim or action.",
    "Missing context": "Keep enough setup to understand the people and stakes.",
    "Weak ending": "Include the answer or outcome before cutting.",
    "Repetitive": "Choose distinct claims and avoid repeating the same story.",
}


def review_patterns(db, workspace):
    decisions = db.scalars(select(ReviewDecision)
        .join(ClipAsset, ReviewDecision.clip_asset_id == ClipAsset.id)
        .join(Candidate).join(ProcessingJob).join(Video)
        .where(Video.workspace_id == workspace, ReviewDecision.reviewer_type == "human")
        .order_by(ReviewDecision.created_at.desc(), ReviewDecision.id.desc()).limit(100))
    seen, counts = set(), Counter()
    for decision in decisions:
        if decision.clip_asset_id in seen:
            continue
        seen.add(decision.clip_asset_id)
        if decision.decision != "rejected" or (decision.reviewer_identifier or "").startswith("owner:duplicate:"):
            continue
        for tag in HINTS:
            if "[" + tag + "]" in (decision.reason or ""):
                counts[tag] += 1
    return [dict(tag=k, count=v, hint=HINTS[k], active=v >= 3) for k, v in counts.most_common()]


def repeat_profile_count(db, workspace, row):
    """Return a count only. Match re-encoded cuts of a common, indexed upload."""
    from app.services.clip_identity import overlap
    _, candidate, _, video = row
    keys = select(SourceEntry.identity).where(SourceEntry.workspace_id == workspace,
        SourceEntry.video_id == video.id, SourceEntry.method == "upload", SourceEntry.identity.like("sha256:%"))
    others = db.execute(select(Video.workspace_id, Candidate.start_seconds, Candidate.end_seconds)
        .select_from(SourceEntry).join(Video, Video.id == SourceEntry.video_id)
        .join(ProcessingJob, ProcessingJob.video_id == Video.id)
        .join(Candidate, Candidate.processing_job_id == ProcessingJob.id)
        .join(ClipAsset, ClipAsset.candidate_id == Candidate.id)
        .where(SourceEntry.workspace_id == Video.workspace_id, Video.workspace_id != workspace,
               SourceEntry.method == "upload", SourceEntry.identity.in_(keys),
               ProcessingJob.status == "completed", ClipAsset.quality_status.in_(["passed","passed_with_warnings"])))
    return len({owner for owner, start, end in others
                if overlap((candidate.start_seconds, candidate.end_seconds), (start, end)) >= .8})


def duration_band(seconds):
    return "Under 30s" if seconds < 30 else "30–59s" if seconds < 60 else "60s+"


def forecast(samples):
    """Estimate retention by platform and length. Validate on later, distinct clips."""
    by_band = defaultdict(list)
    for platform, band, submitted, available, clip_id, retention in samples:
        by_band[platform, band].append((submitted, available, clip_id, retention))
    results = []
    for (platform, band), rows in sorted(by_band.items()):
        seen, history, errors = set(), [], []
        for submitted, available, clip_id, value in sorted(rows):
            if clip_id in seen or submitted >= available:
                continue
            seen.add(clip_id)
            prior = [r for ready, r in history if ready < submitted]
            if len(prior) >= 5:
                errors.append(abs(mean(prior)-value))
            history.append((available, value))
        if len(errors) >= 3:
            results.append(dict(platform=platform, band=band, samples=len(history),
                estimate=round(mean(r for _, r in history), 1), tests=len(errors),
                error=round(mean(errors), 1)))
    return results


def retention_outlook(db, snapshots, clips):
    from app.services.analytics_feedback import _as_utc
    from sqlalchemy import func
    first = dict(db.execute(select(DeliveryEvent.plan_id, func.min(DeliveryEvent.recorded_at))
        .where(DeliveryEvent.plan_id.in_([s.plan_id for s in snapshots]), DeliveryEvent.state=="submitting")
        .group_by(DeliveryEvent.plan_id)).all())
    return forecast((s.platform, duration_band(clips[s.clip_asset_id][0].duration_seconds),
                     _as_utc(first[s.plan_id]), max(_as_utc(s.recorded_at), _as_utc(s.observed_at)),
                     s.clip_asset_id, s.retention_pct) for s in snapshots
                    if s.clip_asset_id in clips and s.plan_id in first and s.retention_pct is not None)
