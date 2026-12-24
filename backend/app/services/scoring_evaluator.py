from math import isclose

from app.services.scoring_config import (
    SCORING_DIMENSIONS,
    ScoringConfiguration,
    validate_scoring_configuration,
)

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringAssessment,
    ScoringEvaluation,
    ScoringStage,
    EligibilityStatus,
)

from app.services.scoring_calculator import (
    calculate_weighted_scores,
)


THRESHOLD_TOLERANCE = 1e-10


def meets_threshold(
    value: float,
    minimum: float,
) -> bool:

    return (
        value >= minimum
        or isclose(
            value,
            minimum,
            rel_tol=0,
            abs_tol=THRESHOLD_TOLERANCE,
        )
    )


def evaluate_scoring(
    scoring_input: ScoringInput,
    assessment: ScoringAssessment,
    configuration: ScoringConfiguration,
) -> ScoringEvaluation:
    """Evaluate scoring eligibility against an active policy."""

    scoring_input = ScoringInput.model_validate(
        scoring_input.model_dump()
    )

    assessment = ScoringAssessment.model_validate(
        assessment.model_dump()
    )

    configuration = validate_scoring_configuration(
        **configuration.to_dict()
    )

    if (
        scoring_input.scoring_stage
        != assessment.scoring_stage
    ):

        raise ValueError(
            "Scoring input and assessment stages "
            "must match."
        )

    calculated = calculate_weighted_scores(
        assessment,
        configuration,
    )

    blockers = []

    missing_dimensions = list(
        calculated.missing_dimensions
    )

    # Quality control is a mandatory final-stage gate.
    if (
        scoring_input.scoring_stage
        == ScoringStage.FINAL
        and scoring_input.quality_status == "failed"
    ):

        blockers.append(
            "quality_control_failed"
        )

    # Every dimension has an independent threshold.
    # Zero weight does not disable its threshold.
    for name in SCORING_DIMENSIONS:

        dimension = assessment.dimensions[name]

        if dimension.score is None:

            continue

        minimum = configuration.thresholds[name]

        if not meets_threshold(
            dimension.score,
            minimum,
        ):

            blockers.append(
                f"dimension_below_threshold:{name}"
            )

    # Aggregate thresholds are only evaluated when
    # all required scores are available.
    if calculated.overall_score is not None:

        if not meets_threshold(
            calculated.overall_score,
            configuration.minimum_overall_score,
        ):

            blockers.append(
                "overall_score_below_threshold"
            )

    if calculated.confidence_score is not None:

        if not meets_threshold(
            calculated.confidence_score,
            configuration.minimum_confidence,
        ):

            blockers.append(
                "confidence_below_threshold"
            )

    # A known failure takes precedence over
    # missing evidence.
    if blockers:

        status = EligibilityStatus.BLOCKED

    elif missing_dimensions:

        status = (
            EligibilityStatus.INSUFFICIENT_EVIDENCE
        )

    elif (
        scoring_input.scoring_stage
        == ScoringStage.PRELIMINARY
    ):

        status = EligibilityStatus.PENDING

    else:

        status = EligibilityStatus.ELIGIBLE

    return ScoringEvaluation(
        overall_score=calculated.overall_score,
        confidence_score=calculated.confidence_score,
        eligibility_status=status,
        blockers=blockers,
        missing_dimensions=missing_dimensions,
    )
