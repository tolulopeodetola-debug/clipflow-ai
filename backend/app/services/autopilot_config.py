from dataclasses import asdict, dataclass, field
from math import isfinite


AUTOPILOT_CONFIG_VERSION = "1.0"

MAXIMUM_ALLOWED_REVIEW_MINUTES = 180

DEFAULT_DAILY_CLIP_TARGET = 50

DEFAULT_WORKER_POLL_SECONDS = 30


class AutopilotConfigurationError(ValueError):
    """Invalid autopilot configuration or duration input."""


def validate_boolean(name: str, value: bool) -> None:
    if type(value) is not bool:
        raise AutopilotConfigurationError(
            f"{name} must be a boolean."
        )


def validate_integer(
    name: str,
    value: int,
    minimum: int,
    maximum: int,
) -> None:
    if type(value) is not int:
        raise AutopilotConfigurationError(
            f"{name} must be an integer."
        )

    if not minimum <= value <= maximum:
        raise AutopilotConfigurationError(
            f"{name} must be between "
            f"{minimum} and {maximum}."
        )


def validate_score(name: str, value: float) -> None:
    if type(value) not in (int, float):
        raise AutopilotConfigurationError(
            f"{name} must be numeric."
        )

    if not 0 <= value <= 100 or not isfinite(value):
        raise AutopilotConfigurationError(
            f"{name} must be finite and between 0 and 100."
        )


@dataclass(frozen=True)
class AdaptiveReviewConfiguration:
    exceptional_score_threshold: float = 90.0

    high_score_threshold: float = 85.0

    exceptional_review_minutes: int = 30

    high_review_minutes: int = 60

    standard_review_minutes: int = 180

    maximum_review_minutes: int = 180

    def __post_init__(self) -> None:
        validate_score(
            "exceptional_score_threshold",
            self.exceptional_score_threshold,
        )

        validate_score(
            "high_score_threshold",
            self.high_score_threshold,
        )

        if (
            self.exceptional_score_threshold
            <= self.high_score_threshold
        ):
            raise AutopilotConfigurationError(
                "Exceptional score threshold must exceed "
                "the high score threshold."
            )

        validate_integer(
            "maximum_review_minutes",
            self.maximum_review_minutes,
            1,
            MAXIMUM_ALLOWED_REVIEW_MINUTES,
        )

        for name in (
            "exceptional_review_minutes",
            "high_review_minutes",
            "standard_review_minutes",
        ):
            validate_integer(
                name,
                getattr(self, name),
                1,
                self.maximum_review_minutes,
            )

        if not (
            self.exceptional_review_minutes
            <= self.high_review_minutes
            <= self.standard_review_minutes
        ):
            raise AutopilotConfigurationError(
                "Review durations must be ordered "
                "from shortest to longest."
            )


@dataclass(frozen=True)
class AutopilotConfiguration:
    enabled: bool = True

    operating_mode: str = "hybrid"

    human_review_required: bool = False

    adaptive_review_enabled: bool = True

    daily_unique_clip_target: int = (
        DEFAULT_DAILY_CLIP_TARGET
    )

    worker_poll_seconds: int = (
        DEFAULT_WORKER_POLL_SECONDS
    )

    automatic_approval_enabled: bool = True

    automatic_queue_handoff_enabled: bool = True

    automatic_retries_enabled: bool = True

    protect_rejected_clips: bool = True

    protect_manually_held_clips: bool = True

    revalidate_eligibility_at_deadline: bool = True

    restart_recovery_enabled: bool = True

    bypass_missing_evidence: bool = False

    review: AdaptiveReviewConfiguration = field(
        default_factory=AdaptiveReviewConfiguration
    )

    def __post_init__(self) -> None:
        boolean_fields = (
            "enabled",
            "human_review_required",
            "adaptive_review_enabled",
            "automatic_approval_enabled",
            "automatic_queue_handoff_enabled",
            "automatic_retries_enabled",
            "protect_rejected_clips",
            "protect_manually_held_clips",
            "revalidate_eligibility_at_deadline",
            "restart_recovery_enabled",
            "bypass_missing_evidence",
        )

        for name in boolean_fields:
            validate_boolean(
                name,
                getattr(self, name),
            )

        if self.operating_mode != "hybrid":
            raise AutopilotConfigurationError(
                "V1 supports hybrid autopilot mode only."
            )

        validate_integer(
            "daily_unique_clip_target",
            self.daily_unique_clip_target,
            1,
            10000,
        )

        validate_integer(
            "worker_poll_seconds",
            self.worker_poll_seconds,
            1,
            300,
        )

        if not isinstance(
            self.review,
            AdaptiveReviewConfiguration,
        ):
            raise AutopilotConfigurationError(
                "review must be an "
                "AdaptiveReviewConfiguration."
            )

        if not self.protect_rejected_clips:
            raise AutopilotConfigurationError(
                "Rejected clip protection is mandatory."
            )

        if not self.protect_manually_held_clips:
            raise AutopilotConfigurationError(
                "Manual hold protection is mandatory."
            )

        if not self.revalidate_eligibility_at_deadline:
            raise AutopilotConfigurationError(
                "Eligibility revalidation is mandatory."
            )

        if not self.restart_recovery_enabled:
            raise AutopilotConfigurationError(
                "Restart recovery is mandatory."
            )

        if self.bypass_missing_evidence:
            raise AutopilotConfigurationError(
                "Missing scoring evidence cannot be bypassed."
            )

        if (
            self.human_review_required
            and self.automatic_approval_enabled
        ):
            raise AutopilotConfigurationError(
                "Mandatory human review cannot be combined "
                "with automatic approval."
            )

    def to_dict(self) -> dict:
        return {
            "schema_version": AUTOPILOT_CONFIG_VERSION,
            **asdict(self),
        }


def get_default_autopilot_configuration(
) -> AutopilotConfiguration:
    return AutopilotConfiguration()


def calculate_review_window_minutes(
    *,
    overall_score: float | None,
    eligibility_status: str,
    configuration: AutopilotConfiguration,
) -> int | None:
    """
    Calculate the automatic review window.

    None means that an automatic approval deadline
    must not be created.

    This function does not approve clips, create
    deadlines, or perform publishing operations.
    """

    if not isinstance(
        configuration,
        AutopilotConfiguration,
    ):
        raise AutopilotConfigurationError(
            "Invalid autopilot configuration."
        )

    valid_statuses = (
        "pending",
        "eligible",
        "blocked",
        "insufficient_evidence",
    )

    if eligibility_status not in valid_statuses:
        raise AutopilotConfigurationError(
            "Invalid eligibility status."
        )

    if overall_score is not None:
        validate_score(
            "overall_score",
            overall_score,
        )

    if not configuration.enabled:
        return None

    if configuration.human_review_required:
        return None

    if not configuration.automatic_approval_enabled:
        return None

    if eligibility_status != "eligible":
        return None

    if overall_score is None:
        raise AutopilotConfigurationError(
            "An eligible clip must have an overall score."
        )

    review = configuration.review

    if not configuration.adaptive_review_enabled:
        return review.maximum_review_minutes

    if overall_score >= review.exceptional_score_threshold:
        return review.exceptional_review_minutes

    if overall_score >= review.high_score_threshold:
        return review.high_review_minutes

    return review.standard_review_minutes


def deserialize_autopilot_configuration(
    payload: dict,
) -> AutopilotConfiguration:
    """
    Reconstruct and validate a persisted autopilot
    configuration.

    Stored configurations must contain every required
    field. Missing values must never silently inherit
    defaults.

    This function performs no database writes.
    """

    from dataclasses import fields

    if type(payload) is not dict:
        raise AutopilotConfigurationError(
            "Stored autopilot configuration must be an object."
        )

    expected_fields = {
        item.name
        for item in fields(AutopilotConfiguration)
    } | {"schema_version"}

    if set(payload) != expected_fields:
        raise AutopilotConfigurationError(
            "Stored autopilot configuration fields are invalid."
        )

    if (
        type(payload["schema_version"]) is not str
        or payload["schema_version"]
        != AUTOPILOT_CONFIG_VERSION
    ):
        raise AutopilotConfigurationError(
            "Unsupported autopilot configuration schema version."
        )

    review_payload = payload["review"]

    if type(review_payload) is not dict:
        raise AutopilotConfigurationError(
            "Stored review configuration must be an object."
        )

    expected_review_fields = {
        item.name
        for item in fields(AdaptiveReviewConfiguration)
    }

    if set(review_payload) != expected_review_fields:
        raise AutopilotConfigurationError(
            "Stored review configuration fields are invalid."
        )

    review = AdaptiveReviewConfiguration(
        **review_payload
    )

    values = {
        key: value
        for key, value in payload.items()
        if key not in {"schema_version", "review"}
    }

    return AutopilotConfiguration(
        **values,
        review=review,
    )

