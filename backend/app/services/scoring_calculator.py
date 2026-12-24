import math

from pydantic import BaseModel, ConfigDict

from app.services.scoring_config import (
    SCORING_DIMENSIONS,
    ScoringConfiguration,
    validate_scoring_configuration,
)

from app.services.scoring_contracts import (
    ScoringAssessment,
    ScoreValue,
)


class WeightedScoringResult(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
    )

    overall_score: ScoreValue | None = None

    confidence_score: ScoreValue | None = None

    evidence_coverage: ScoreValue

    available_dimensions: list[str]

    missing_dimensions: list[str]

    score_contributions: dict[str, ScoreValue | None]

    confidence_contributions: dict[str, ScoreValue | None]

    @property
    def is_complete(self):

        return not self.missing_dimensions


def calculate_weighted_scores(
    assessment: ScoringAssessment,
    configuration: ScoringConfiguration,
) -> WeightedScoringResult:
    """Calculate scores without inventing missing evidence."""

    # Revalidate nested values because dictionaries
    # and lists may have changed since construction.
    assessment = ScoringAssessment.model_validate(
        assessment.model_dump()
    )

    configuration = validate_scoring_configuration(
        **configuration.to_dict()
    )

    available_dimensions = []
    missing_dimensions = []

    score_contributions = {}
    confidence_contributions = {}

    total_weight = math.fsum(
        configuration.weights.values()
    )

    for name in SCORING_DIMENSIONS:

        dimension = assessment.dimensions[name]

        weight = (
            configuration.weights[name]
            / total_weight
        )

        if dimension.score is None:

            missing_dimensions.append(name)

            score_contributions[name] = None

            confidence_contributions[name] = None

            continue

        available_dimensions.append(name)

        score_contributions[name] = (
            dimension.score * weight
        )

        confidence_contributions[name] = (
            dimension.confidence * weight
        )

    evidence_coverage = min(
        100.0,
        math.fsum(
            configuration.weights[name]
            for name in available_dimensions
        ) / total_weight * 100,
    )

    overall_score = None

    confidence_score = None

    if not missing_dimensions:

        overall_score = min(
            100.0,
            math.fsum(
                score_contributions.values()
            ),
        )

        confidence_score = min(
            100.0,
            math.fsum(
                confidence_contributions.values()
            ),
        )

    return WeightedScoringResult(
        overall_score=overall_score,
        confidence_score=confidence_score,
        evidence_coverage=evidence_coverage,
        available_dimensions=available_dimensions,
        missing_dimensions=missing_dimensions,
        score_contributions=score_contributions,
        confidence_contributions=confidence_contributions,
    )
