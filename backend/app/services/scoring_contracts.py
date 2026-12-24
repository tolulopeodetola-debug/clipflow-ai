from enum import Enum
from math import isfinite
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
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


class ScoringStage(str, Enum):

    PRELIMINARY = "preliminary"
    FINAL = "final"


class EligibilityStatus(str, Enum):

    PENDING = "pending"
    ELIGIBLE = "eligible"
    BLOCKED = "blocked"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class EvidenceSource(str, Enum):

    TRANSCRIPT = "transcript"
    CONTENT_METADATA = "content_metadata"
    VISUAL_ANALYSIS = "visual_analysis"
    AUDIO_ANALYSIS = "audio_analysis"
    QUALITY_CONTROL = "quality_control"
    TREND_DATA = "trend_data"
    HISTORICAL_ANALYTICS = "historical_analytics"
    AUDIENCE_PROFILE = "audience_profile"
    DUPLICATE_ANALYSIS = "duplicate_analysis"


ScoreValue = Annotated[
    float,
    Field(
        ge=0,
        le=100,
        allow_inf_nan=False,
        strict=True,
    ),
]


class ScoringContract(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        allow_inf_nan=False,
    )


class ScoringEvidence(ScoringContract):

    source: EvidenceSource

    description: str = Field(
        min_length=1,
        max_length=4000,
    )

    reference: str | None = Field(
        default=None,
        max_length=1000,
    )

    @field_validator("description")
    @classmethod
    def validate_description(cls, value):

        value = value.strip()

        if not value:
            raise ValueError(
                "Evidence description cannot be empty."
            )

        return value


class DimensionAssessment(ScoringContract):

    score: ScoreValue | None = None

    confidence: ScoreValue | None = None

    reasoning: str = Field(
        min_length=1,
        max_length=4000,
    )

    evidence: list[ScoringEvidence] = Field(
        default_factory=list,
        max_length=50,
    )

    @field_validator(
        "score",
        "confidence",
        mode="before",
    )
    @classmethod
    def validate_numeric_value(cls, value):

        if value is None:
            return value

        if isinstance(value, bool):
            raise ValueError(
                "Boolean values are not valid scores."
            )

        if not isinstance(value, (int, float)):
            raise ValueError(
                "Scores must be numeric."
            )

        if not isfinite(value):
            raise ValueError(
                "Scores must be finite."
            )

        return value

    @field_validator("reasoning")
    @classmethod
    def validate_reasoning(cls, value):

        value = value.strip()

        if not value:
            raise ValueError(
                "Assessment reasoning is required."
            )

        return value

    @model_validator(mode="after")
    def validate_evidence_requirements(self):

        if self.score is not None:

            if self.confidence is None:
                raise ValueError(
                    "A score requires confidence."
                )

            if not self.evidence:
                raise ValueError(
                    "A score requires supporting evidence."
                )

        elif self.confidence is not None:

            raise ValueError(
                "Confidence requires an available score."
            )

        return self


class ScoringInput(ScoringContract):

    workspace_id: str = Field(
        min_length=1,
        max_length=100,
    )

    source_candidate_id: str = Field(
        min_length=1,
        max_length=100,
    )

    scoring_stage: ScoringStage

    title: str = Field(
        min_length=1,
        max_length=500,
    )

    transcript: str = Field(
        default="",
        max_length=100000,
    )

    hook: str | None = Field(
        default=None,
        max_length=4000,
    )

    summary: str | None = Field(
        default=None,
        max_length=10000,
    )

    start_seconds: float = Field(
        ge=0,
        strict=True,
    )

    end_seconds: float = Field(
        gt=0,
        strict=True,
    )

    niche: str | None = Field(
        default=None,
        max_length=200,
    )

    clip_asset_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )

    quality_status: str | None = None

    evidence: list[ScoringEvidence] = Field(
        default_factory=list,
        max_length=200,
    )

    @field_validator(
        "workspace_id",
        "source_candidate_id",
        "title",
        "clip_asset_id",
    )
    @classmethod
    def validate_nonempty_text(cls, value):

        if value is None:
            return value

        value = value.strip()

        if not value:
            raise ValueError(
                "Value cannot be empty."
            )

        return value

    @model_validator(mode="after")
    def validate_scoring_stage(self):

        if self.end_seconds <= self.start_seconds:
            raise ValueError(
                "End time must exceed start time."
            )

        if self.scoring_stage == ScoringStage.PRELIMINARY:

            if self.clip_asset_id is not None:
                raise ValueError(
                    "Preliminary scoring cannot reference "
                    "a rendered clip."
                )

            if self.quality_status is not None:
                raise ValueError(
                    "Preliminary scoring cannot include "
                    "final quality status."
                )

        if self.scoring_stage == ScoringStage.FINAL:

            if not self.clip_asset_id:
                raise ValueError(
                    "Final scoring requires a clip asset."
                )

            if self.quality_status not in {
                "passed",
                "passed_with_warnings",
                "failed",
            }:
                raise ValueError(
                    "Final scoring requires a valid "
                    "quality status."
                )

        return self

    @property
    def duration_seconds(self):

        return self.end_seconds - self.start_seconds


class ScoringAssessment(ScoringContract):

    scoring_stage: ScoringStage

    dimensions: dict[str, DimensionAssessment]

    reasoning: str = Field(
        min_length=1,
        max_length=10000,
    )

    model_name: str | None = Field(
        default=None,
        max_length=200,
    )

    scoring_engine_version: str = Field(
        default="1.0",
        min_length=1,
        max_length=50,
    )

    @field_validator("dimensions")
    @classmethod
    def validate_dimensions(cls, value):

        expected = set(SCORING_DIMENSIONS)
        received = set(value)

        if expected != received:

            missing = sorted(expected - received)
            unknown = sorted(received - expected)

            raise ValueError(
                f"Invalid scoring dimensions. "
                f"Missing: {missing}. "
                f"Unknown: {unknown}."
            )

        return value

    @property
    def available_dimensions(self):

        return [
            name
            for name in SCORING_DIMENSIONS
            if self.dimensions[name].score is not None
        ]

    @property
    def missing_dimensions(self):

        return [
            name
            for name in SCORING_DIMENSIONS
            if self.dimensions[name].score is None
        ]

    @property
    def has_complete_scores(self):

        return not self.missing_dimensions


class ScoringEvaluation(ScoringContract):

    overall_score: ScoreValue | None = None

    confidence_score: ScoreValue | None = None

    eligibility_status: EligibilityStatus

    blockers: list[str] = Field(
        default_factory=list,
    )

    missing_dimensions: list[str] = Field(
        default_factory=list,
    )

    @model_validator(mode="after")
    def validate_eligibility(self):

        if self.eligibility_status == EligibilityStatus.ELIGIBLE:

            if self.overall_score is None:
                raise ValueError(
                    "Eligible assessment requires "
                    "an overall score."
                )

            if self.confidence_score is None:
                raise ValueError(
                    "Eligible assessment requires "
                    "a confidence score."
                )

            if self.blockers:
                raise ValueError(
                    "Eligible assessment cannot "
                    "contain blockers."
                )

            if self.missing_dimensions:
                raise ValueError(
                    "Eligible assessment cannot "
                    "have missing dimensions."
                )

        return self
