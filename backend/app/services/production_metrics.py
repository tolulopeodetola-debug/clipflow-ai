"""Local production counts. These never assert reach, publication or editorial quality."""
from datetime import timedelta
from statistics import median

from sqlalchemy import func, select

from app.models import Candidate, ClipAsset, ProcessingJob, SourceEntry, Video
from app.services.clip_library_service import clip_query


def production_metrics(db, workspace, now):
    start = now - timedelta(days=1)
    # An upload hash survives retries, renaming and duplicate Video rows.
    # Count exact time windows once, on their first successful render.
    uploads = (select(SourceEntry.video_id, func.min(SourceEntry.identity).label("identity"))
               .where(SourceEntry.workspace_id == workspace, SourceEntry.method == "upload",
                      SourceEntry.identity.like("sha256:%"))
               .group_by(SourceEntry.video_id)
               .having(func.count(func.distinct(SourceEntry.identity)) == 1).subquery())
    reviewable = (clip_query().outerjoin(uploads, uploads.c.video_id == Video.id)
                  .where(Video.workspace_id == workspace, ClipAsset.created_at <= now,
                         ClipAsset.quality_status.in_(["passed", "passed_with_warnings"]),
                         ClipAsset.review_status != "rejected"))
    segments = (reviewable.where(uploads.c.identity.is_not(None))
                .with_only_columns(uploads.c.identity, Candidate.start_seconds, Candidate.end_seconds,
                                   func.min(ClipAsset.created_at).label("first_render"))
                .group_by(uploads.c.identity, Candidate.start_seconds, Candidate.end_seconds)
                .subquery())
    unique = db.scalar(select(func.count()).select_from(segments).where(segments.c.first_render >= start))
    recent = reviewable.where(ClipAsset.created_at >= start).subquery()
    total = db.scalar(select(func.count()).select_from(recent))
    missing = db.scalar(select(func.count()).select_from(reviewable.where(
        ClipAsset.created_at >= start, uploads.c.identity.is_(None)).subquery()))

    jobs = db.execute(select(ProcessingJob.created_at, ProcessingJob.started_at,
                             ProcessingJob.finished_at, ProcessingJob.attempt_count)
                      .join(Video).where(Video.workspace_id == workspace,
                         ProcessingJob.status == "completed",
                         ProcessingJob.finished_at.between(start, now)))
    waits, durations = [], []
    for created, started, finished, attempts in jobs:
        if not started or not created <= started <= finished:
            continue
        durations.append((finished - started).total_seconds())
        if attempts == 1:
            waits.append((started - created).total_seconds())

    return {
        "reviewable_last_24h": total,
        "new_segments_last_24h": unique,
        "repeat_renders_last_24h": total - unique - missing,
        "unindexed_last_24h": missing,
        "median_wait_seconds": round(median(waits), 2) if waits else None,
        "wait_samples": len(waits),
        "median_processing_seconds": round(median(durations), 2) if durations else None,
        "processing_samples": len(durations),
        "processing_seconds": round(sum(durations), 2) if durations else None,
    }
