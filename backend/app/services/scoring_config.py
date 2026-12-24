import math

from collections.abc import Mapping
from dataclasses import dataclass

from app.models.scoring_policy import (
    default_weights,
    default_thresholds,
)


SCORING_DIMENSIONS = (
    "engagement",
    "virality",
    "trending",
    "views",
    "retention",
    "hook",
    "audience_relevance",
    "uniqueness",
)

DEFAULT_MINIMUM_OVERALL_SCORE = 80.0

DEFAULT_MINIMUM_CONFIDENCE = 70.0

WEIGHT_TOLERANCE = 1e-8


class ScoringConfigurationError(ValueError):
    """Raised when a scoring configuration is invalid."""


def validate_number(value, field_name):

    if isinstance(value, bool):
        raise ScoringConfigurationError(
            f"{field_name} must be a number."
        )

    if not isinstance(value, (int, float)):
        raise ScoringConfigurationError(
            f"{field_name} must be a number."
        )

    if not 0 <= value <= 100:
        raise ScoringConfigurationError(
            f"{field_name} must be between 0 and 100."
        )

    value = float(value)

    if not math.isfinite(value):
        raise ScoringConfigurationError(
            f"{field_name} must be finite."
        )

    return value


def validate_dimensions(values, field_name):

    if not isinstance(values, Mapping):
        raise ScoringConfigurationError(
            f"{field_name} must be a mapping."
        )

    expected = set(SCORING_DIMENSIONS)
    supplied = set(values)

    missing = expected - supplied
    unknown = supplied - expected

    if missing:
        raise ScoringConfigurationError(
            f"{field_name} missing dimensions: "
            f"{', '.join(sorted(missing))}"
        )

    if unknown:
        raise ScoringConfigurationError(
            f"{field_name} contains unknown dimensions: "
            f"{', '.join(sorted(map(str, unknown)))}"
        )

    return {
        dimension: validate_number(
            values[dimension],
            f"{field_name}.{dimension}",
        )
        for dimension in SCORING_DIMENSIONS
    }


def validate_weights(weights):

    normalized = validate_dimensions(
        weights,
        "weights",
    )

    total = math.fsum(normalized.values())

    if not math.isclose(
        total,
        100.0,
        rel_tol=0.0,
        abs_tol=WEIGHT_TOLERANCE,
    ):
        raise ScoringConfigurationError(
            "Scoring weights must total 100. "
            f"Received: {total}."
        )

    return normalized


def validate_thresholds(thresholds):

    return validate_dimensions(
        thresholds,
        "thresholds",
    )


@dataclass(frozen=True)
class ScoringConfiguration:

    weights: dict[str, float]

    thresholds: dict[str, float]

    minimum_overall_score: float

    minimum_confidence: float

    def __post_init__(self):

        object.__setattr__(
            self,
            "weights",
            validate_weights(self.weights),
        )

        object.__setattr__(
            self,
            "thresholds",
            validate_thresholds(self.thresholds),
        )

        object.__setattr__(
            self,
            "minimum_overall_score",
            validate_number(
                self.minimum_overall_score,
                "minimum_overall_score",
            ),
        )

        object.__setattr__(
            self,
            "minimum_confidence",
            validate_number(
                self.minimum_confidence,
                "minimum_confidence",
            ),
        )

    def to_dict(self):

        return {
            "weights": validate_weights(self.weights),
            "thresholds": validate_thresholds(
                self.thresholds
            ),
            "minimum_overall_score": (
                self.minimum_overall_score
            ),
            "minimum_confidence": (
                self.minimum_confidence
            ),
        }


def validate_scoring_configuration(
    *,
    weights,
    thresholds,
    minimum_overall_score,
    minimum_confidence,
):

    return ScoringConfiguration(
        weights=weights,
        thresholds=thresholds,
        minimum_overall_score=minimum_overall_score,
        minimum_confidence=minimum_confidence,
    )


def get_default_scoring_configuration():

    return validate_scoring_configuration(
        weights=default_weights(),
        thresholds=default_thresholds(),
        minimum_overall_score=(
            DEFAULT_MINIMUM_OVERALL_SCORE
        ),
        minimum_confidence=(
            DEFAULT_MINIMUM_CONFIDENCE
        ),
    )
