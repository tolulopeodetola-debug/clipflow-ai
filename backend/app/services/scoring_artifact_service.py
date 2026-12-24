import math

from dataclasses import fields

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringStage,
    ScoringAssessment,
    ScoringEvaluation,
)

from app.services.scoring_calculator import (
    WeightedScoringResult,
)

from app.services.scoring_config import (
    validate_scoring_configuration,
)

from app.services.scoring_engine import (
    ScoringExecutionMetadata,
    ScoringExecutionResult,
)

from app.services.pipeline_scoring_service import (
    PipelineScore,
)


class ScoringArtifactError(ValueError):
    """Invalid persisted scoring artifact."""


def require_fields(payload, expected):

    if not isinstance(payload, dict):

        raise ScoringArtifactError(
            "Scoring artifact must be an object."
        )

    if set(payload) != set(expected):

        raise ScoringArtifactError(
            "Unexpected scoring artifact fields."
        )


def deserialize_metadata(payload):

    require_fields(
        payload,
        {
            field.name
            for field in fields(
                ScoringExecutionMetadata
            )
        },
    )

    for name in (
        "requested_model",
        "actual_model",
        "prompt_version",
        "scoring_engine_version",
    ):

        value = payload[name]

        if (
            not isinstance(value, str)
            or not value.strip()
        ):

            raise ScoringArtifactError(
                f"Invalid execution metadata: {name}."
            )

    response_id = payload["response_id"]

    if response_id is not None:

        if (
            not isinstance(response_id, str)
            or not response_id.strip()
        ):

            raise ScoringArtifactError(
                "Invalid provider response identity."
            )

    for name in (
        "input_tokens",
        "output_tokens",
        "total_tokens",
    ):

        value = payload[name]

        if value is not None:

            if type(value) is not int or value < 0:

                raise ScoringArtifactError(
                    f"Invalid token count: {name}."
                )

    latency = payload["latency_seconds"]

    if (
        type(latency) not in (int, float)
        or not math.isfinite(latency)
        or latency < 0
    ):

        raise ScoringArtifactError(
            "Invalid scoring latency."
        )

    return ScoringExecutionMetadata(
        **payload
    )


def deserialize_execution_result(payload):

    require_fields(
        payload,
        {
            "workspace_id",
            "source_candidate_id",
            "clip_asset_id",
            "scoring_stage",
            "assessment",
            "weighted_scores",
            "evaluation",
            "metadata",
            "configuration",
        },
    )

    try:

        return ScoringExecutionResult(
            workspace_id=payload["workspace_id"],
            source_candidate_id=payload[
                "source_candidate_id"
            ],
            clip_asset_id=payload["clip_asset_id"],
            scoring_stage=ScoringStage(
                payload["scoring_stage"]
            ),
            assessment=ScoringAssessment.model_validate(
                payload["assessment"]
            ),
            weighted_scores=(
                WeightedScoringResult.model_validate(
                    payload["weighted_scores"]
                )
            ),
            evaluation=ScoringEvaluation.model_validate(
                payload["evaluation"]
            ),
            metadata=deserialize_metadata(
                payload["metadata"]
            ),
            configuration=validate_scoring_configuration(
                **payload["configuration"]
            ),
        )

    except (ValueError, TypeError, KeyError):

        raise ScoringArtifactError(
            "Invalid scoring execution artifact."
        ) from None


def deserialize_pipeline_score(payload):

    require_fields(
        payload,
        {
            "policy_id",
            "policy_version",
            "scoring_input",
            "result",
        },
    )

    policy_id = payload["policy_id"]

    policy_version = payload["policy_version"]

    if (
        not isinstance(policy_id, str)
        or not policy_id.strip()
    ):

        raise ScoringArtifactError(
            "Invalid artifact policy identity."
        )

    if (
        type(policy_version) is not int
        or policy_version < 1
    ):

        raise ScoringArtifactError(
            "Invalid artifact policy version."
        )

    try:

        scoring_input = ScoringInput.model_validate(
            payload["scoring_input"]
        )

    except (ValueError, TypeError):

        raise ScoringArtifactError(
            "Invalid scoring input artifact."
        ) from None

    result = deserialize_execution_result(
        payload["result"]
    )

    for name in (
        "workspace_id",
        "source_candidate_id",
        "clip_asset_id",
        "scoring_stage",
    ):

        if getattr(
            scoring_input,
            name,
        ) != getattr(
            result,
            name,
        ):

            raise ScoringArtifactError(
                f"Scoring artifact identity mismatch: {name}."
            )

    if (
        result.assessment.scoring_stage
        != scoring_input.scoring_stage
    ):

        raise ScoringArtifactError(
            "Assessment stage mismatch."
        )

    return PipelineScore(
        policy_id=policy_id,
        policy_version=policy_version,
        scoring_input=scoring_input,
        result=result,
    )
