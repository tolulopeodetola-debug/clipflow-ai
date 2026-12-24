from uuid import UUID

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

from app.services.scoring_config import (
    ScoringConfigurationError,
    validate_scoring_configuration,
)

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
)


class ScoringReadError(ValueError):
    pass


class ScoringReadNotFoundError(ScoringReadError):
    pass


class ScoringReadConsistencyError(ScoringReadError):
    pass


def normalize_scoring_identifier(value):

    if not isinstance(value, str):
        raise ScoringReadError(
            "Invalid identifier."
        )

    try:
        return str(UUID(value))

    except (ValueError, TypeError):
        raise ScoringReadError(
            "Invalid identifier."
        ) from None


def serialize_score_summary(
    score: ClipScore,
    policy: ScoringPolicy,
) -> dict:

    snapshot = score.policy_snapshot
    evidence = score.evidence

    if not isinstance(snapshot, dict):
        raise ScoringReadConsistencyError(
            "Invalid policy snapshot."
        )

    if not isinstance(evidence, dict):
        raise ScoringReadConsistencyError(
            "Invalid scoring evidence."
        )

    if score.policy_id != policy.id:
        raise ScoringReadConsistencyError(
            "Scoring policy mismatch."
        )

    if snapshot.get("policy_id") != policy.id:
        raise ScoringReadConsistencyError(
            "Policy snapshot identity mismatch."
        )

    if snapshot.get("version") != policy.version:
        raise ScoringReadConsistencyError(
            "Policy snapshot version mismatch."
        )

    if (
        snapshot.get("workspace_id")
        != policy.workspace_id
    ):
        raise ScoringReadConsistencyError(
            "Policy snapshot workspace mismatch."
        )

    try:

        configuration = validate_scoring_configuration(
            weights=snapshot["weights"],
            thresholds=snapshot["thresholds"],
            minimum_overall_score=(
                snapshot["minimum_overall_score"]
            ),
            minimum_confidence=(
                snapshot["minimum_confidence"]
            ),
        ).to_dict()

    except (KeyError, ScoringConfigurationError):

        raise ScoringReadConsistencyError(
            "Invalid historical policy configuration."
        ) from None

    weights = configuration.get("weights")
    thresholds = configuration.get("thresholds")

    if (
        not isinstance(weights, dict)
        or not isinstance(thresholds, dict)
        or set(weights) != set(SCORING_DIMENSIONS)
        or set(thresholds) != set(SCORING_DIMENSIONS)
    ):
        raise ScoringReadConsistencyError(
            "Invalid scoring policy dimensions."
        )

    dimensions = {}
    available_dimensions = []
    missing_dimensions = []

    for name in SCORING_DIMENSIONS:

        value = getattr(
            score,
            f"{name}_score",
        )

        threshold = thresholds[name]

        if value is None:

            status = "missing_evidence"
            missing_dimensions.append(name)

        elif value + 1e-10 < threshold:

            status = "below_threshold"
            available_dimensions.append(name)

        else:

            status = "meets_threshold"
            available_dimensions.append(name)

        dimensions[name] = {
            "score": value,
            "weight": weights[name],
            "threshold": threshold,
            "status": status,
        }

    return {
        "score_id": score.id,
        "candidate_id": score.candidate_id,
        "clip_asset_id": score.clip_asset_id,
        "scoring_stage": score.scoring_stage,
        "overall_score": score.overall_score,
        "confidence_score": score.confidence_score,
        "eligibility_status": (
            score.eligibility_status
        ),
        "blockers": list(score.blockers),
        "evidence_coverage": evidence.get(
            "evidence_coverage"
        ),
        "available_dimensions": (
            available_dimensions
        ),
        "missing_dimensions": (
            missing_dimensions
        ),
        "dimensions": dimensions,
        "policy": {
            "policy_id": policy.id,
            "version": policy.version,
            "name": snapshot.get("name"),
            "minimum_overall_score": (
                configuration[
                    "minimum_overall_score"
                ]
            ),
            "minimum_confidence": (
                configuration[
                    "minimum_confidence"
                ]
            ),
        },
        "model_name": score.model_name,
        "scoring_engine_version": (
            score.scoring_engine_version
        ),
        "created_at": (
            score.created_at.isoformat()
        ),
    }


def get_clip_scoring(
    db: Session,
    *,
    clip_asset_id: str,
    workspace_id: str,
) -> dict:

    clip_asset_id = normalize_scoring_identifier(
        clip_asset_id
    )

    workspace_id = normalize_scoring_identifier(
        workspace_id
    )

    statement = (
        select(ClipAsset)
        .join(
            Candidate,
            Candidate.id == ClipAsset.candidate_id,
        )
        .join(
            ProcessingJob,
            ProcessingJob.id
            == Candidate.processing_job_id,
        )
        .join(
            Video,
            Video.id == ProcessingJob.video_id,
        )
        .where(
            ClipAsset.id == clip_asset_id,
            Video.workspace_id == workspace_id,
        )
    )

    asset = db.execute(
        statement
    ).scalar_one_or_none()

    if asset is None:
        raise ScoringReadNotFoundError(
            "Clip not found."
        )

    preliminary_statement = (
        select(ClipScore, ScoringPolicy)
        .join(
            ScoringPolicy,
            ScoringPolicy.id
            == ClipScore.policy_id,
        )
        .where(
            ClipScore.candidate_id
            == asset.candidate_id,
            ClipScore.scoring_stage
            == "preliminary",
            ClipScore.clip_asset_id.is_(None),
            ScoringPolicy.workspace_id
            == workspace_id,
        )
        .order_by(
            ScoringPolicy.version.desc(),
            ClipScore.created_at.desc(),
            ClipScore.id.desc(),
        )
    )

    final_statement = (
        select(ClipScore, ScoringPolicy)
        .join(
            ScoringPolicy,
            ScoringPolicy.id
            == ClipScore.policy_id,
        )
        .where(
            ClipScore.candidate_id
            == asset.candidate_id,
            ClipScore.clip_asset_id == asset.id,
            ClipScore.scoring_stage == "final",
            ScoringPolicy.workspace_id
            == workspace_id,
        )
        .order_by(
            ScoringPolicy.version.desc(),
            ClipScore.created_at.desc(),
            ClipScore.id.desc(),
        )
    )

    final_row = db.execute(
        final_statement.limit(1)
    ).first()

    # When a final assessment exists, select the
    # preliminary assessment from the same policy.
    if final_row is not None:

        preliminary_statement = (
            preliminary_statement.where(
                ClipScore.policy_id
                == final_row[0].policy_id
            )
        )

    preliminary_row = db.execute(
        preliminary_statement.limit(1)
    ).first()

    preliminary = (
        serialize_score_summary(*preliminary_row)
        if preliminary_row is not None
        else None
    )

    final = (
        serialize_score_summary(*final_row)
        if final_row is not None
        else None
    )

    if final is not None:
        scoring_status = "final_available"

    elif preliminary is not None:
        scoring_status = "preliminary_only"

    else:
        scoring_status = "not_scored"

    return {
        "schema_version": "1.0",
        "clip_asset_id": asset.id,
        "candidate_id": asset.candidate_id,
        "scoring_status": scoring_status,
        "quality_status": asset.quality_status,
        "review_status": asset.review_status,
        "preliminary": preliminary,
        "final": final,
    }
