import re
from dataclasses import dataclass

from sqlalchemy import select

from app.models import Candidate, ClipAsset, ProcessingJob, SourceEntry, Video
from app.db.session import SessionLocal
from app.services.source_observations import evidence as source_evidence
from app.services.analytics_feedback import historical_scoring_evidence

from app.services.scoring_config import (
    ScoringConfiguration,
)

from app.services.scoring_contracts import (
    ScoringInput,
)

from app.services.scoring_policy_service import (
    get_active_policy,
    get_policy_configuration,
)

from app.services.scoring_input_service import (
    assemble_preliminary_input,
)

from app.services.scoring_engine import (
    ScoringExecutionResult,
    score_preliminary,
)


class PipelineScoringError(RuntimeError):
    """Invalid pipeline scoring operation."""


@dataclass(frozen=True)
class PipelineScoringContext:

    workspace_id: str
    video_id: str
    policy_id: str
    policy_version: int
    configuration: ScoringConfiguration
    observations: tuple[dict, ...] = ()
    prior_segments: tuple[tuple[float, float, str], ...] = ()


def prior_segments(db, video):
    """Only previously completed, reviewable renders from this source or identical uploads."""
    uploads = select(SourceEntry.video_id).where(
        SourceEntry.workspace_id == video.workspace_id, SourceEntry.method == "upload")
    digest = db.scalar(select(SourceEntry.identity).where(
        SourceEntry.workspace_id == video.workspace_id, SourceEntry.method == "upload",
        SourceEntry.video_id == video.id))
    same_source = Video.id == video.id
    if re.fullmatch(r"sha256:[a-f0-9]{64}", digest or ""):
        same_source = same_source | Video.id.in_(uploads.where(SourceEntry.identity == digest))
    return tuple(db.execute(
        select(Candidate.start_seconds, Candidate.end_seconds, ClipAsset.id)
        .select_from(Video)
        .join(ProcessingJob, ProcessingJob.video_id == Video.id)
        .join(Candidate, Candidate.processing_job_id == ProcessingJob.id)
        .join(ClipAsset, ClipAsset.candidate_id == Candidate.id)
        .where(Video.workspace_id == video.workspace_id, same_source,
               ProcessingJob.status == "completed",
               Candidate.attempt_number == ProcessingJob.attempt_count,
               ClipAsset.quality_status.in_(("passed", "passed_with_warnings")))
        .order_by(ClipAsset.id)))


def with_duplicate_evidence(context, start, end, records):
    if records is not None and not isinstance(records, (list, tuple)):
        return records  # Preserve the input validator's rejection of malformed evidence.
    observations = getattr(context, "observations", ())
    if observations:
        records = [*(records or ()), *observations]
    for lower, upper, asset_id in context.prior_segments:
        if start == lower and end == upper:
            return [*(records or ()), {
                "source": "duplicate_analysis",
                "reference": f"prior-clip:{asset_id}",
                "description": (
                    f"A completed local render used the same source interval "
                    f"({lower} to {upper} seconds). Publication and output identity are unknown."
                ),
            }]
    return records


@dataclass(frozen=True)
class PipelineScore:

    policy_id: str
    policy_version: int
    scoring_input: ScoringInput
    result: ScoringExecutionResult

    def to_dict(self):

        return {
            "policy_id": self.policy_id,
            "policy_version": self.policy_version,
            "scoring_input": (
                self.scoring_input.model_dump(
                    mode="json"
                )
            ),
            "result": self.result.to_dict(),
        }


def load_pipeline_scoring_context(
    video_id: str,
) -> PipelineScoringContext:

    with SessionLocal() as db:

        video = db.get(Video, video_id)

        if video is None:

            raise PipelineScoringError(
                "Source video not found."
            )

        policy = get_active_policy(
            db,
            video.workspace_id,
        )

        return PipelineScoringContext(
            workspace_id=video.workspace_id,
            video_id=video.id,
            policy_id=policy.id,
            policy_version=policy.version,
            prior_segments=prior_segments(db, video),
            observations=(
                *source_evidence(db, video),
                *historical_scoring_evidence(db, video.workspace_id, video),
            ),
            configuration=get_policy_configuration(
                policy
            ),
        )


def get_candidate_interval(candidate):

    if not isinstance(candidate, dict):

        raise PipelineScoringError(
            "Candidate must be an object."
        )

    start = candidate.get(
        "start_seconds",
        candidate.get("start"),
    )

    end = candidate.get(
        "end_seconds",
        candidate.get("end"),
    )

    if start is None or end is None:

        raise PipelineScoringError(
            "Candidate timestamps are missing."
        )

    if (
        "start_seconds" in candidate
        and "start" in candidate
        and candidate["start_seconds"]
        != candidate["start"]
    ):

        raise PipelineScoringError(
            "Conflicting candidate start timestamps."
        )

    if (
        "end_seconds" in candidate
        and "end" in candidate
        and candidate["end_seconds"]
        != candidate["end"]
    ):

        raise PipelineScoringError(
            "Conflicting candidate end timestamps."
        )

    return start, end


def score_pipeline_candidate(
    *,
    context: PipelineScoringContext,
    candidate: dict,
    transcript_payload: dict,
    external_evidence=None,
    client=None,
    model=None,
) -> PipelineScore:

    start, end = get_candidate_interval(
        candidate
    )

    candidate_id = candidate.get(
        "candidate_id"
    )

    if (
        not isinstance(candidate_id, str)
        or not candidate_id.strip()
    ):

        raise PipelineScoringError(
            "Candidate identity is missing."
        )

    assembled = assemble_preliminary_input(
        workspace_id=context.workspace_id,
        source_video_id=context.video_id,
        source_candidate_id=candidate_id,
        title=candidate.get("title"),
        start_seconds=start,
        end_seconds=end,
        transcript_payload=transcript_payload,
        hook=candidate.get("hook"),
        summary=candidate.get("summary"),
        niche=candidate.get("niche"),
        external_evidence=with_duplicate_evidence(context, start, end, external_evidence),
    )

    scoring_input = assembled.scoring_input

    result = score_preliminary(
        scoring_input,
        context.configuration,
        client=client,
        model=model,
    )

    return PipelineScore(
        policy_id=context.policy_id,
        policy_version=context.policy_version,
        scoring_input=scoring_input,
        result=result,
    )


def score_selected_candidates(
    *,
    video_id: str,
    candidates: list,
    transcript_payload: dict,
    client=None,
    model=None,
):

    from app.services.scoring_engine import (
        ScoringExecutionError,
    )

    from app.services.scoring_input_service import (
        ScoringInputAssemblyError,
    )

    from app.services.scoring_policy_service import (
        ScoringPolicyError,
    )

    batch = {
        "schema_version": "1.0",
        "scoring_stage": "preliminary",
        "policy_id": None,
        "policy_version": None,
        "status": "completed",
        "scores": [],
        "failures": [],
        "summary": {
            "requested": len(candidates),
            "scored": 0,
            "failed": 0,
        },
    }

    if not candidates:

        batch["status"] = "skipped"

        return batch

    try:

        context = load_pipeline_scoring_context(
            video_id
        )

    except (
        PipelineScoringError,
        ScoringPolicyError,
    ):

        batch["status"] = "failed"

        for candidate in candidates:

            batch["failures"].append({
                "source_candidate_id": (
                    candidate.get("candidate_id")
                ),
                "category": "configuration",
                "retryable": False,
                "message": (
                    "Unable to resolve scoring policy."
                ),
            })

        batch["summary"]["failed"] = len(
            candidates
        )

        return batch

    batch["policy_id"] = context.policy_id

    batch["policy_version"] = (
        context.policy_version
    )

    for candidate in candidates:

        candidate_id = candidate.get(
            "candidate_id"
        )

        try:

            scored = score_pipeline_candidate(
                context=context,
                candidate=candidate,
                transcript_payload=transcript_payload,
                client=client,
                model=model,
            )

            batch["scores"].append(
                scored.to_dict()
            )

        except ScoringExecutionError as exc:

            batch["failures"].append({
                "source_candidate_id": candidate_id,
                "category": exc.category,
                "retryable": exc.retryable,
                "message": (
                    "Preliminary scoring execution failed."
                ),
            })

        except (
            PipelineScoringError,
            ScoringInputAssemblyError,
        ):

            batch["failures"].append({
                "source_candidate_id": candidate_id,
                "category": "invalid_input",
                "retryable": False,
                "message": (
                    "Unable to assemble scoring input."
                ),
            })

    scored_count = len(batch["scores"])

    failed_count = len(batch["failures"])

    batch["summary"]["scored"] = scored_count

    batch["summary"]["failed"] = failed_count

    if failed_count:

        batch["status"] = (
            "partial"
            if scored_count
            else "failed"
        )

    return batch


def score_pipeline_final_clip(
    *,
    context: PipelineScoringContext,
    candidate: dict,
    transcript_payload: dict,
    clip_asset_id: str,
    quality_status: str,
    quality_report: dict,
    external_evidence=None,
    client=None,
    model=None,
) -> PipelineScore:

    from uuid import UUID

    from app.services.scoring_input_service import (
        assemble_final_input,
    )

    from app.services.scoring_engine import (
        score_final,
    )

    if not isinstance(clip_asset_id, str):

        raise PipelineScoringError(
            "Clip asset identity must be a UUID."
        )

    try:

        normalized_asset_id = str(
            UUID(clip_asset_id)
        )

    except (ValueError, TypeError, AttributeError):

        raise PipelineScoringError(
            "Clip asset identity must be a UUID."
        ) from None

    start, end = get_candidate_interval(
        candidate
    )

    candidate_id = candidate.get(
        "candidate_id"
    )

    if (
        not isinstance(candidate_id, str)
        or not candidate_id.strip()
    ):

        raise PipelineScoringError(
            "Candidate identity is missing."
        )

    assembled = assemble_final_input(
        workspace_id=context.workspace_id,
        source_video_id=context.video_id,
        source_candidate_id=candidate_id,
        title=candidate.get("title"),
        start_seconds=start,
        end_seconds=end,
        transcript_payload=transcript_payload,
        hook=candidate.get("hook"),
        summary=candidate.get("summary"),
        niche=candidate.get("niche"),
        clip_asset_id=normalized_asset_id,
        quality_status=quality_status,
        quality_report=quality_report,
        external_evidence=with_duplicate_evidence(context, start, end, external_evidence),
    )

    scoring_input = assembled.scoring_input

    rendered_duration = (
        assembled.rendered_result.duration_seconds
    )

    if rendered_duration is not None:

        difference = abs(
            rendered_duration
            - scoring_input.duration_seconds
        )

        if difference > 0.1:

            raise PipelineScoringError(
                "Rendered duration does not match "
                "the candidate interval."
            )

    result = score_final(
        scoring_input,
        context.configuration,
        client=client,
        model=model,
    )

    return PipelineScore(
        policy_id=context.policy_id,
        policy_version=context.policy_version,
        scoring_input=scoring_input,
        result=result,
    )


def load_attempt_scoring_context(
    video_id: str,
    policy_id: str,
    policy_version: int,
) -> PipelineScoringContext:

    from app.services.scoring_policy_service import (
        get_policy,
    )

    with SessionLocal() as db:

        video = db.get(Video, video_id)

        if video is None:

            raise PipelineScoringError(
                "Source video not found."
            )

        policy = get_policy(
            db,
            video.workspace_id,
            policy_id,
        )

        if policy.version != policy_version:

            raise PipelineScoringError(
                "Scoring policy version mismatch."
            )

        return PipelineScoringContext(
            workspace_id=video.workspace_id,
            video_id=video.id,
            policy_id=policy.id,
            policy_version=policy.version,
            prior_segments=prior_segments(db, video),
            observations=(
                *source_evidence(db, video),
                *historical_scoring_evidence(db, video.workspace_id, video),
            ),
            configuration=get_policy_configuration(
                policy
            ),
        )


def score_rendered_clips(
    *,
    video_id: str,
    clips: list,
    transcript_payload: dict,
    preliminary_batch: dict,
    client=None,
    model=None,
):

    from app.services.scoring_engine import (
        ScoringExecutionError,
    )

    from app.services.scoring_input_service import (
        ScoringInputAssemblyError,
    )

    from app.services.scoring_policy_service import (
        ScoringPolicyError,
    )

    reviewable = [
        clip
        for clip in clips
        if clip["status"] in {
            "passed",
            "passed_with_warnings",
        }
    ]

    batch = {
        "schema_version": "1.0",
        "scoring_stage": "final",
        "policy_id": preliminary_batch.get("policy_id"),
        "policy_version": preliminary_batch.get(
            "policy_version"
        ),
        "status": "completed",
        "scores": [],
        "failures": [],
        "summary": {
            "requested": len(reviewable),
            "scored": 0,
            "failed": 0,
            "skipped": len(clips) - len(reviewable),
        },
    }

    if not reviewable:

        batch["status"] = "skipped"

        return batch

    def record_failure(
        clip,
        category,
        retryable,
        message,
    ):

        batch["failures"].append({
            "source_candidate_id": clip["candidate_id"],
            "clip_asset_id": clip.get("clip_asset_id"),
            "category": category,
            "retryable": retryable,
            "message": message,
        })

    try:

        if (
            not batch["policy_id"]
            or batch["policy_version"] is None
        ):

            raise PipelineScoringError(
                "Attempt scoring policy unavailable."
            )

        context = load_attempt_scoring_context(
            video_id,
            batch["policy_id"],
            batch["policy_version"],
        )

    except (
        PipelineScoringError,
        ScoringPolicyError,
    ):

        for clip in reviewable:

            record_failure(
                clip,
                "configuration",
                False,
                "Unable to resolve attempt scoring policy.",
            )

        batch["status"] = "failed"

        batch["summary"]["failed"] = len(reviewable)

        return batch

    for clip in reviewable:

        try:

            if not clip.get("assets"):

                raise PipelineScoringError(
                    "Rendered assets unavailable."
                )

            scored = score_pipeline_final_clip(
                context=context,
                candidate=clip["candidate"],
                transcript_payload=transcript_payload,
                clip_asset_id=clip.get("clip_asset_id"),
                quality_status=clip["status"],
                quality_report=clip.get("quality_control"),
                client=client,
                model=model,
            )

            batch["scores"].append(
                scored.to_dict()
            )

        except ScoringExecutionError as exc:

            record_failure(
                clip,
                exc.category,
                exc.retryable,
                "Final scoring execution failed.",
            )

        except (
            PipelineScoringError,
            ScoringInputAssemblyError,
        ):

            record_failure(
                clip,
                "invalid_input",
                False,
                "Unable to assemble final scoring input.",
            )

    scored_count = len(batch["scores"])

    failed_count = len(batch["failures"])

    batch["summary"]["scored"] = scored_count

    batch["summary"]["failed"] = failed_count

    if failed_count:

        batch["status"] = (
            "partial"
            if scored_count
            else "failed"
        )

    return batch
