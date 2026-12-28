"""Bounded local review. Never schedule, post, or permanently delete media."""
import argparse
import json
from time import sleep

from sqlalchemy import select, text

from app.workers.profile_pool import add_concurrency_argument, run_profiles
from app.services.profiles_service import list_active_workspace_ids
from app.services.profile_context import profile_active
from app.db.session import SessionLocal
from app.models import (Candidate, ClipAsset, ClipAutopilot, PublishingHandoff, SourceProtection, PanelVote,
                        ProcessingJob, QuarantinedClip, Video)
from app.services import local_inference, quarantine_service
from app.services.test_crowd_service import (
    PLATFORM_PERSONAS, PanelError, evaluate_clip_panel, latest_session,
)


def candidates(workspace):
    return (select(ClipAsset.id).join(Candidate, ClipAsset.candidate_id == Candidate.id)
            .join(ProcessingJob, Candidate.processing_job_id == ProcessingJob.id)
            .join(Video, ProcessingJob.video_id == Video.id)
            .where(Video.workspace_id == workspace, ProcessingJob.status == "completed",
                   ClipAsset.quality_status.in_(["passed", "passed_with_warnings"]),
                   ClipAsset.review_status.in_(["pending_review", "approved"]),
                   ~select(ClipAutopilot.id).where(ClipAutopilot.clip_asset_id == ClipAsset.id,
                        ClipAutopilot.human_hold_active.is_(True)).exists(),
                   ~select(QuarantinedClip.id).where(QuarantinedClip.clip_asset_id == ClipAsset.id,
                        QuarantinedClip.status == "quarantined").exists())
            .order_by(ClipAsset.created_at, ClipAsset.id))


def untouched(db, session):
    return not session or (not session.human_override_verdict and not db.scalar(
        select(PanelVote.id).where(PanelVote.session_id == session.id,
                                  PanelVote.judge_type != "ai_persona")))


def pending(db, workspace, platforms):
    for clip_id in db.scalars(candidates(workspace)):
        for platform in platforms:
            current = latest_session(db, workspace, clip_id, platform)
            if (current is None or not current.vision_model) and untouched(db, current):
                yield clip_id, platform


def quarantine_if_unanimous_rejection(db, workspace, clip_id, platforms):
    sessions = [latest_session(db, workspace, clip_id, p) for p in platforms]
    if not all(s and s.vision_model and s.verdict == "quarantined" and
               untouched(db, s) and s.panel_size == 5 for s in sessions):
        return False
    clip = db.get(ClipAsset, clip_id)
    _, video = quarantine_service._clip_video(db, workspace, clip_id)
    pin = db.get(SourceProtection, video.id)
    if (clip.review_status != "pending_review" or (pin and pin.pinned)
            or quarantine_service.protected(db, workspace, clip)
            or db.scalar(select(PublishingHandoff.id).where(PublishingHandoff.withdrawn_at.is_(None), PublishingHandoff.clip_asset_id == clip_id))):
        return False
    root = quarantine_service.BACKEND_DIR.resolve()
    path = quarantine_service._safe_resolve(clip.clip_path, root / "storage", root)
    if {s.media_sha256 for s in sessions} != {local_inference.digest(path)}:
        return False
    quarantine_service.quarantine_clip(
        db, workspace, clip_id, reason="Below threshold on all selected platforms",
        panel_session_id=sessions[-1].id)
    return True


def run_cycle(factory, workspace, *, platforms=None, limit=6, execute=False, quarantine=False, offset=0):
    selected = tuple(dict.fromkeys(PLATFORM_PERSONAS if platforms is None else platforms))
    if not selected or set(selected) - PLATFORM_PERSONAS.keys() or not 1 <= limit <= 60:
        raise ValueError("Choose supported platforms and a limit of 1–60 panels.")
    with factory() as db:
        work = list(pending(db, workspace, selected))
    start = offset % max(1, len(work))
    batch = (work[start:] + work[:start])[:limit]
    report = dict(pending=len(work), batch=batch, judged=0, quarantined=0, errors=[])
    if not execute:
        return report
    for clip_id, platform in batch:
        from app.services.worker_controls import paused
        if paused("panels"):
            report["paused"] = True
            break
        with factory() as db:
            try:
                db.execute(text("BEGIN IMMEDIATE"))
                if not profile_active(db, workspace):
                    report["paused"] = True
                    break
                session = latest_session(db, workspace, clip_id, platform)
                if ((session and session.vision_model) or not untouched(db, session)
                        or not db.scalar(candidates(workspace).where(ClipAsset.id == clip_id))):
                    continue
                evaluate_clip_panel(db, workspace, clip_id, platform=platform,
                                    engine="ollama", auto_quarantine=False)
                if not db.scalar(candidates(workspace).where(ClipAsset.id == clip_id)):
                    db.rollback()
                    continue
                moved = False
                if quarantine:
                    try:
                        moved = quarantine_if_unanimous_rejection(db, workspace, clip_id, selected)
                    except quarantine_service.QuarantineError:
                        # Roll back any partially moved pair and leave the panel pending.
                        db.rollback()
                        report["errors"].append([clip_id, platform, "protected or invalid media"])
                        continue
                db.commit()
                report["judged"] += 1
                report["quarantined"] += int(moved)
            except (PanelError, OSError):
                db.rollback()
                report["errors"].append([clip_id, platform, "review incomplete"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", action="append", choices=PLATFORM_PERSONAS)
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--quarantine", action="store_true")
    parser.add_argument("--watch", action="store_true")
    add_concurrency_argument(parser)
    args = parser.parse_args()
    offsets = {}
    while True:
        with SessionLocal() as db:
            workspaces = list_active_workspace_ids(db)

        def cycle(workspace):
            return run_cycle(SessionLocal, workspace, platforms=args.platform, limit=args.limit, quarantine=args.quarantine,
                             execute=args.execute,
                             offset=offsets.get(workspace, 0))

        reports = run_profiles(SessionLocal, workspaces, cycle, args.concurrency)
        for workspace, report in reports.items():
            print(json.dumps({"workspace": workspace, **report}), flush=True)
            offsets[workspace] = offsets.get(workspace, 0) + len(report.get("errors", []))
        if not args.watch:
            return
        sleep(60)


if __name__ == "__main__":
    main()
