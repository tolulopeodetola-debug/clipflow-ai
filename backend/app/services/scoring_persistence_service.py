import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Candidate,
    ClipAsset,
    ClipScore,
    ProcessingJob,
    ScoringPolicy,
    Video,
)

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringInput,
    ScoringAssessment,
    ScoringStage,
)

from app.services.scoring_engine import (
    ScoringExecutionResult,
)

from app.services.scoring_policy_service import (
    get_policy_configuration,
    get_policy_snapshot,
)

from app.services.scoring_calculator import (
    calculate_weighted_scores,
)

from app.services.scoring_evaluator import (
    evaluate_scoring,
)

from app.services.scoring_prompt import (
    build_evidence_catalog,
)

from app.services.scoring_response_validator import (
    has_required_evidence,
)


class ScoringPersistenceError(ValueError):
    """Invalid scoring persistence request."""


class ScoringOwnershipError(ScoringPersistenceError):
    """Scoring records do not share the required ownership."""


class ScoringConsistencyError(ScoringPersistenceError):
    """Scoring results are internally inconsistent."""


class ScoringPersistenceConflictError(ScoringPersistenceError):
    """An incompatible assessment already exists."""


def require_record(
    db: Session,
    model,
    identifier: str,
    label: str,
):

    record = db.get(model, identifier)

    if record is None:

        raise ScoringOwnershipError(
            f"{label} not found."
        )

    return record


def validate_ownership(
    db: Session,
    *,
    scoring_input: ScoringInput,
    candidate_id: str,
    policy_id: str,
    processing_job_id: str,
    attempt_number: int,
):

    candidate = require_record(
        db,
        Candidate,
        candidate_id,
        "Candidate",
    )

    job = require_record(
        db,
        ProcessingJob,
        processing_job_id,
        "Processing job",
    )

    video = require_record(
        db,
        Video,
        job.video_id,
        "Video",
    )

    policy = require_record(
        db,
        ScoringPolicy,
        policy_id,
        "Scoring policy",
    )

    if candidate.processing_job_id != job.id:

        raise ScoringOwnershipError(
            "Candidate belongs to another processing job."
        )

    if (
        isinstance(attempt_number, bool)
        or not isinstance(attempt_number, int)
        or attempt_number < 1
        or candidate.attempt_number != attempt_number
    ):

        raise ScoringOwnershipError(
            "Candidate attempt does not match."
        )

    if (
        video.workspace_id
        != scoring_input.workspace_id
    ):

        raise ScoringOwnershipError(
            "Video belongs to another workspace."
        )

    if (
        policy.workspace_id
        != scoring_input.workspace_id
    ):

        raise ScoringOwnershipError(
            "Policy belongs to another workspace."
        )

    if (
        candidate.source_candidate_id
        != scoring_input.source_candidate_id
    ):

        raise ScoringOwnershipError(
            "Source candidate identity does not match."
        )

    if (
        abs(
            candidate.start_seconds
            - scoring_input.start_seconds
        ) > 0.001
        or abs(
            candidate.end_seconds
            - scoring_input.end_seconds
        ) > 0.001
    ):

        raise ScoringConsistencyError(
            "Candidate timestamps do not match."
        )

    asset = None

    if scoring_input.scoring_stage == ScoringStage.FINAL:

        asset = require_record(
            db,
            ClipAsset,
            scoring_input.clip_asset_id,
            "Clip asset",
        )

        if asset.candidate_id != candidate.id:

            raise ScoringOwnershipError(
                "Clip asset belongs to another candidate."
            )

        if (
            asset.quality_status
            != scoring_input.quality_status
        ):

            raise ScoringConsistencyError(
                "Clip quality status does not match."
            )

        if (
            abs(
                asset.duration_seconds
                - scoring_input.duration_seconds
            ) > 0.1
        ):

            raise ScoringConsistencyError(
                "Rendered duration does not match."
            )

    return candidate, policy, asset


def validate_assessment_evidence(
    scoring_input: ScoringInput,
    assessment: ScoringAssessment,
):

    catalog = {
        item["reference"]: item
        for item in build_evidence_catalog(
            scoring_input
        )
    }

    for name in SCORING_DIMENSIONS:

        dimension = assessment.dimensions[name]

        if dimension.score is None:

            if dimension.evidence:

                raise ScoringConsistencyError(
                    f"Unexpected evidence for missing score: {name}."
                )

            continue

        resolved = []

        references = set()

        for evidence in dimension.evidence:

            item = evidence.model_dump(
                mode="json"
            )

            reference = item["reference"]

            if reference not in catalog:

                raise ScoringConsistencyError(
                    f"Unknown evidence reference: {name}."
                )

            if reference in references:

                raise ScoringConsistencyError(
                    f"Duplicate evidence reference: {name}."
                )

            if item != catalog[reference]:

                raise ScoringConsistencyError(
                    f"Evidence content does not match: {name}."
                )

            references.add(reference)

            resolved.append(item)

        if not has_required_evidence(
            name,
            resolved,
        ):

            raise ScoringConsistencyError(
                f"Required evidence is missing: {name}."
            )


def validate_execution_result(
    *,
    scoring_input: ScoringInput,
    result: ScoringExecutionResult,
    policy: ScoringPolicy,
):

    if (
        result.workspace_id
        != scoring_input.workspace_id
        or result.source_candidate_id
        != scoring_input.source_candidate_id
        or result.clip_asset_id
        != scoring_input.clip_asset_id
        or result.scoring_stage
        != scoring_input.scoring_stage
    ):

        raise ScoringConsistencyError(
            "Scoring execution identity does not match."
        )

    configuration = get_policy_configuration(
        policy
    )

    if (
        result.configuration.to_dict()
        != configuration.to_dict()
    ):

        raise ScoringConsistencyError(
            "Execution configuration does not match policy."
        )

    assessment = ScoringAssessment.model_validate(
        result.assessment.model_dump()
    )

    if (
        assessment.scoring_stage
        != scoring_input.scoring_stage
    ):

        raise ScoringConsistencyError(
            "Assessment stage does not match."
        )

    if (
        assessment.model_name
        != result.metadata.actual_model
        or assessment.scoring_engine_version
        != result.metadata.scoring_engine_version
    ):

        raise ScoringConsistencyError(
            "Execution metadata does not match assessment."
        )

    validate_assessment_evidence(
        scoring_input,
        assessment,
    )

    weighted = calculate_weighted_scores(
        assessment,
        configuration,
    )

    evaluation = evaluate_scoring(
        scoring_input,
        assessment,
        configuration,
    )

    if (
        weighted.model_dump(mode="json")
        != result.weighted_scores.model_dump(mode="json")
    ):

        raise ScoringConsistencyError(
            "Weighted scoring result does not match."
        )

    if (
        evaluation.model_dump(mode="json")
        != result.evaluation.model_dump(mode="json")
    ):

        raise ScoringConsistencyError(
            "Eligibility evaluation does not match."
        )

    return assessment, weighted, evaluation


def build_score_values(
    *,
    candidate: Candidate,
    policy: ScoringPolicy,
    asset: ClipAsset | None,
    scoring_input: ScoringInput,
    result: ScoringExecutionResult,
    assessment: ScoringAssessment,
    weighted,
    evaluation,
):

    execution = result.to_dict()

    evidence = {
        "schema_version": "1.0",
        "dimensions": {
            name: assessment.dimensions[name].model_dump(
                mode="json"
            )
            for name in SCORING_DIMENSIONS
        },
        "evidence_coverage": weighted.evidence_coverage,
        "available_dimensions": weighted.available_dimensions,
        "missing_dimensions": weighted.missing_dimensions,
        "score_contributions": weighted.score_contributions,
        "confidence_contributions": (
            weighted.confidence_contributions
        ),
        "execution_metadata": execution["metadata"],
    }

    references = [item.reference for item in scoring_input.evidence
                  if item.reference and item.reference.startswith("observation:")]
    if references:
        evidence["observation_references"] = references

    values = {
        "candidate_id": candidate.id,
        "clip_asset_id": (
            asset.id if asset is not None else None
        ),
        "policy_id": policy.id,
        "scoring_stage": scoring_input.scoring_stage.value,
        "overall_score": weighted.overall_score,
        "confidence_score": weighted.confidence_score,
        "evidence": evidence,
        "reasoning": assessment.reasoning,
        "eligibility_status": (
            evaluation.eligibility_status.value
        ),
        "blockers": list(evaluation.blockers),
        "model_name": assessment.model_name,
        "scoring_engine_version": (
            assessment.scoring_engine_version
        ),
        "policy_snapshot": get_policy_snapshot(policy),
    }

    for name in SCORING_DIMENSIONS:

        values[f"{name}_score"] = (
            assessment.dimensions[name].score
        )

    # Reject invalid JSON values and detach mutable objects.

    try:

        return json.loads(
            json.dumps(
                values,
                allow_nan=False,
            )
        )

    except (TypeError, ValueError):

        raise ScoringConsistencyError(
            "Scoring persistence data is not valid JSON."
        ) from None


def find_existing_score(
    db: Session,
    *,
    candidate_id: str,
    clip_asset_id: str | None,
    policy_id: str,
    scoring_stage: str,
):

    statement = select(ClipScore).where(
        ClipScore.policy_id == policy_id,
        ClipScore.scoring_stage == scoring_stage,
    )

    if scoring_stage == "preliminary":

        statement = statement.where(
            ClipScore.candidate_id == candidate_id,
            ClipScore.clip_asset_id.is_(None),
        )

    else:

        statement = statement.where(
            ClipScore.clip_asset_id == clip_asset_id,
        )

    return db.execute(
        statement
    ).scalar_one_or_none()


def verify_existing_score(
    existing: ClipScore,
    values: dict,
):

    for field, expected in values.items():

        actual = getattr(existing, field)

        if actual != expected:

            raise ScoringPersistenceConflictError(
                f"Existing assessment differs: {field}."
            )

    return existing


def persist_scoring_result(
    db: Session,
    *,
    scoring_input: ScoringInput,
    result: ScoringExecutionResult,
    candidate_id: str,
    policy_id: str,
    processing_job_id: str,
    attempt_number: int,
) -> ClipScore:

    """
    Persist a validated intelligent scoring assessment.

    The caller owns the database transaction.

    No commit, rollback, AI request, review decision
    or publishing operation is performed here.
    """

    scoring_input = ScoringInput.model_validate(
        scoring_input.model_dump()
    )

    candidate, policy, asset = validate_ownership(
        db,
        scoring_input=scoring_input,
        candidate_id=candidate_id,
        policy_id=policy_id,
        processing_job_id=processing_job_id,
        attempt_number=attempt_number,
    )

    assessment, weighted, evaluation = (
        validate_execution_result(
            scoring_input=scoring_input,
            result=result,
            policy=policy,
        )
    )

    values = build_score_values(
        candidate=candidate,
        policy=policy,
        asset=asset,
        scoring_input=scoring_input,
        result=result,
        assessment=assessment,
        weighted=weighted,
        evaluation=evaluation,
    )

    existing = find_existing_score(
        db,
        candidate_id=values["candidate_id"],
        clip_asset_id=values["clip_asset_id"],
        policy_id=values["policy_id"],
        scoring_stage=values["scoring_stage"],
    )

    if existing is not None:

        return verify_existing_score(
            existing,
            values,
        )

    record = ClipScore(**values)

    db.add(record)

    db.flush()

    return record
