from math import isclose

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringAssessment,
    ScoringInput,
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

from app.services.scoring_response_validator import (
    has_required_evidence,
)


class AutopilotScoreValidationError(ValueError):
    """Stored scoring assessment failed revalidation."""


def require(condition, message):

    if not condition:

        raise AutopilotScoreValidationError(
            message
        )


def same_number(left, right):

    if left is None or right is None:

        return left is right

    if type(left) not in (int, float):

        return False

    if type(right) not in (int, float):

        return False

    return isclose(
        left,
        right,
        rel_tol=0,
        abs_tol=1e-10,
    )


def validate_stored_final_score(
    *,
    score,
    policy,
    clip,
    candidate,
    workspace_id,
):

    try:

        require(
            score.scoring_stage == "final",
            "Assessment is not final.",
        )

        require(
            score.clip_asset_id == clip.id
            and score.candidate_id == candidate.id
            and clip.candidate_id == candidate.id,
            "Assessment identity mismatch.",
        )

        require(
            score.policy_id == policy.id
            and policy.workspace_id == workspace_id
            and policy.is_active,
            "Assessment policy mismatch.",
        )

        require(
            score.policy_snapshot
            == get_policy_snapshot(policy),
            "Stored policy snapshot mismatch.",
        )

        payload = score.evidence

        require(
            type(payload) is dict,
            "Invalid stored evidence.",
        )

        require(
            payload.get("schema_version") == "1.0",
            "Unsupported evidence schema.",
        )

        dimensions = payload.get("dimensions")

        require(
            type(dimensions) is dict
            and set(dimensions) == set(SCORING_DIMENSIONS),
            "Invalid scoring dimensions.",
        )

        assessment = ScoringAssessment.model_validate({
            "scoring_stage": "final",
            "dimensions": dimensions,
            "reasoning": score.reasoning,
            "model_name": score.model_name,
            "scoring_engine_version": (
                score.scoring_engine_version
            ),
        })

        for name in SCORING_DIMENSIONS:

            dimension = assessment.dimensions[name]

            require(
                same_number(
                    dimension.score,
                    getattr(score, f"{name}_score"),
                ),
                f"Stored dimension mismatch: {name}.",
            )

            evidence = [
                item.model_dump(mode="json")
                for item in dimension.evidence
            ]

            if dimension.score is None:

                require(
                    not evidence,
                    f"Unexpected evidence: {name}.",
                )

                continue

            references = [
                item["reference"]
                for item in evidence
            ]

            require(
                all(
                    isinstance(reference, str)
                    and reference.strip()
                    for reference in references
                ),
                f"Invalid evidence reference: {name}.",
            )

            require(
                len(references) == len(set(references)),
                f"Duplicate evidence reference: {name}.",
            )

            require(
                has_required_evidence(
                    name,
                    evidence,
                ),
                f"Required evidence missing: {name}.",
            )

        configuration = get_policy_configuration(
            policy
        )

        weighted = calculate_weighted_scores(
            assessment,
            configuration,
        )

        for field in (
            "evidence_coverage",
            "available_dimensions",
            "missing_dimensions",
            "score_contributions",
            "confidence_contributions",
        ):

            require(
                field in payload
                and payload[field] == getattr(
                    weighted,
                    field,
                ),
                f"Stored calculation mismatch: {field}.",
            )

        require(
            same_number(
                score.overall_score,
                weighted.overall_score,
            ),
            "Overall score mismatch.",
        )

        require(
            same_number(
                score.confidence_score,
                weighted.confidence_score,
            ),
            "Confidence score mismatch.",
        )

        # This input reconstructs only the context
        # required by the deterministic evaluator.
        # It is not the original evidence catalog.

        scoring_input = ScoringInput(
            workspace_id=workspace_id,
            source_candidate_id=(
                candidate.source_candidate_id
            ),
            scoring_stage="final",
            title=clip.title,
            transcript="",
            start_seconds=candidate.start_seconds,
            end_seconds=candidate.end_seconds,
            clip_asset_id=clip.id,
            quality_status=clip.quality_status,
        )

        evaluation = evaluate_scoring(
            scoring_input,
            assessment,
            configuration,
        )

        require(
            evaluation.eligibility_status.value
            == score.eligibility_status,
            "Stored eligibility mismatch.",
        )

        require(
            list(evaluation.blockers)
            == score.blockers,
            "Stored scoring blockers mismatch.",
        )

        require(
            same_number(
                evaluation.overall_score,
                score.overall_score,
            ),
            "Evaluated overall score mismatch.",
        )

        require(
            same_number(
                evaluation.confidence_score,
                score.confidence_score,
            ),
            "Evaluated confidence mismatch.",
        )

        return evaluation

    except AutopilotScoreValidationError:

        raise

    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        ArithmeticError,
    ) as exc:

        raise AutopilotScoreValidationError(
            "Stored scoring assessment is invalid."
        ) from exc
