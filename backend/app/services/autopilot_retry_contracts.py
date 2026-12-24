from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


AUTOPILOT_RETRY_SCHEMA_VERSION = "1.0"

RETRY_DELAYS_SECONDS = (
    30,
    60,
    300,
    900,
    1800,
    3600,
)

MAX_RETRY_DELAY_SECONDS = 3600

BLOCKED_RECHECK_SECONDS = 900


class AutopilotRetryError(ValueError):
    """Invalid autopilot retry configuration or state."""


def normalize_retry_timestamp(value):

    if not isinstance(value, datetime):

        raise AutopilotRetryError(
            "A datetime timestamp is required."
        )

    if (
        value.tzinfo is None
        or value.utcoffset() is None
    ):

        raise AutopilotRetryError(
            "Timezone-aware timestamp is required."
        )

    return value.astimezone(timezone.utc)


def calculate_retry_delay_seconds(
    consecutive_failures,
):

    if (
        type(consecutive_failures) is not int
        or consecutive_failures < 1
    ):

        raise AutopilotRetryError(
            "Consecutive failures must be a positive integer."
        )

    index = min(
        consecutive_failures - 1,
        len(RETRY_DELAYS_SECONDS) - 1,
    )

    return RETRY_DELAYS_SECONDS[index]


@dataclass(frozen=True)
class AutopilotRetrySchedule:

    outcome: str
    consecutive_failures: int
    attempted_at: datetime
    retry_at: datetime | None
    delay_seconds: int | None

    def is_due(self, now):

        now = normalize_retry_timestamp(now)

        return (
            self.retry_at is not None
            and now >= self.retry_at
        )

    def to_dict(self):

        return {
            "schema_version": AUTOPILOT_RETRY_SCHEMA_VERSION,
            "outcome": self.outcome,
            "consecutive_failures": self.consecutive_failures,
            "attempted_at": self.attempted_at.isoformat(),
            "retry_at": (
                self.retry_at.isoformat()
                if self.retry_at is not None
                else None
            ),
            "delay_seconds": self.delay_seconds,
            "automatic_approval_authorized": False,
            "publishing_authorized": False,
        }


def calculate_retry_schedule(
    *,
    outcome,
    previous_failures,
    attempted_at,
):

    if (
        type(previous_failures) is not int
        or previous_failures < 0
    ):

        raise AutopilotRetryError(
            "Previous failures must be a nonnegative integer."
        )

    if (
        type(outcome) is not str
        or outcome not in {
            "enrolled",
            "approved",
            "unchanged",
            "blocked",
            "failed",
        }
    ):

        raise AutopilotRetryError(
            "Unsupported retry outcome."
        )

    attempted_at = normalize_retry_timestamp(
        attempted_at
    )

    if outcome in {
        "enrolled",
        "approved",
        "unchanged",
    }:

        return AutopilotRetrySchedule(
            outcome=outcome,
            consecutive_failures=0,
            attempted_at=attempted_at,
            retry_at=None,
            delay_seconds=None,
        )

    failures = previous_failures + 1

    delay = calculate_retry_delay_seconds(
        failures
    )

    if outcome == "blocked":

        delay = max(
            delay,
            BLOCKED_RECHECK_SECONDS,
        )

    try:

        retry_at = attempted_at + timedelta(
            seconds=delay
        )

    except OverflowError as exc:

        raise AutopilotRetryError(
            "Retry timestamp exceeds supported range."
        ) from exc

    return AutopilotRetrySchedule(
        outcome=outcome,
        consecutive_failures=failures,
        attempted_at=attempted_at,
        retry_at=retry_at,
        delay_seconds=delay,
    )
