"""Fill a missing final assessment from the original transcript and accepted render."""
import json
from threading import Lock
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import ClipAsset, ClipScore, Video
from app.services.clip_library_service import clip_query
from app.services.clip_identity import media_path, stamp
from app.services.local_inference import VISION
from app.services.pipeline_scoring_service import (
    PipelineScoringContext, PipelineScoringError, prior_segments, source_evidence,
    historical_scoring_evidence, score_pipeline_final_clip,
)
from app.services.scoring_ai_service import LOCAL_ONLY
from app.services.scoring_engine import ScoringExecutionError
from app.services.scoring_persistence_service import persist_scoring_result
from app.services.scoring_policy_service import get_active_policy, get_policy_configuration
from app.services.transcription_service import TRANSCRIPT_DIR

# Bound model memory. SQLite serializes final persistence across API processes.
_slot = Lock()


def inputs(db, workspace, identifier):
    row = db.execute(clip_query().where(
        ClipAsset.id == identifier, Video.workspace_id == workspace)).first()
    if not row:
        raise HTTPException(404, "Clip unavailable in this profile.")
    clip, candidate, job, video = row
    existing = db.scalar(select(ClipScore.id).where(ClipScore.clip_asset_id == identifier,
                                                     ClipScore.scoring_stage == "final"))
    if existing:
        return existing, None
    path = media_path(clip, candidate, job)
    if path is None or not clip.quality_report:
        raise HTTPException(409, "Restore the original render and quality report before scoring.")
    transcript = TRANSCRIPT_DIR / (str(UUID(video.id)) + ".json")
    try:
        if transcript.is_symlink() or not transcript.is_file():
            raise ValueError
        version = (clip.updated_at, clip.review_status, stamp(path), stamp(transcript))
        words = json.loads(transcript.read_text())
    except (OSError, ValueError):
        raise HTTPException(409, "Restore the original transcript before scoring.") from None
    policy = get_active_policy(db, workspace)
    context = PipelineScoringContext(
        workspace_id=workspace, video_id=video.id, policy_id=policy.id,
        policy_version=policy.version, configuration=get_policy_configuration(policy),
        prior_segments=tuple(tuple(item) for item in prior_segments(db, video) if item[2] != clip.id),
        observations=(*source_evidence(db, video), *historical_scoring_evidence(db, workspace, video)))
    data = dict(context=context, candidate=dict(candidate_id=candidate.source_candidate_id,
        start=candidate.start_seconds, end=candidate.end_seconds, hook=candidate.hook,
        summary=candidate.summary, title=clip.title), transcript_payload=words, clip_asset_id=identifier,
        quality_status=clip.quality_status, quality_report=clip.quality_report)
    identity = dict(candidate_id=candidate.id, processing_job_id=job.id,
                    attempt_number=candidate.attempt_number, policy_id=policy.id)
    return None, (version, data, identity)


def recover_score(db, workspace, identifier):
    if not _slot.acquire(blocking=False):
        raise HTTPException(409, "A local assessment is running. Try again when it finishes.")
    try:
        existing, snapshot = inputs(db, workspace, identifier)
        if existing:
            return {"changed": False, "score_id": existing}
        db.rollback()  # Never hold a write transaction while waiting for inference.
        _, data, identity = snapshot
        score = score_pipeline_final_clip(**data, client=LOCAL_ONLY, model=VISION)
        db.execute(text("BEGIN IMMEDIATE"))
        existing, current = inputs(db, workspace, identifier)
        if existing:
            return {"changed": False, "score_id": existing}
        if snapshot != current:
            raise HTTPException(409, "Clip, policy or evidence changed. Refresh and try again.")
        record = persist_scoring_result(db, **identity, scoring_input=score.scoring_input, result=score.result)
        response = {"changed": True, "score_id": record.id, "eligibility": record.eligibility_status}
        db.commit()
        return response
    except ScoringExecutionError as exc:
        raise HTTPException(503, f"Local assessment failed ({exc.category}). Check Ollama and {VISION}.") from None
    except (ValueError, PipelineScoringError):
        raise HTTPException(409, "The saved transcript, quality report or policy failed validation.") from None
    finally:
        _slot.release()
