import logging

from dataclasses import dataclass, asdict

from app.services.profile_context import active_policy_workspace
from sqlalchemy import select

from app.models import AutopilotPolicy, ClipAutopilot

from app.services.autopilot_config import (
    AutopilotConfigurationError,
    deserialize_autopilot_configuration,
)


logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL = 30


class AutopilotRuntimeError(ValueError):
    """Invalid autopilot runtime configuration."""


@dataclass(frozen=True)
class AutopilotRuntimeSettings:

    active_policy_count: int
    enabled_policy_count: int
    disabled_policy_count: int
    invalid_policy_count: int
    automatic_approval_policy_count: int
    eligible_workspace_ids: tuple[str, ...]
    poll_interval_seconds: int
    pending_handoff: bool = False

    @property
    def idle(self):

        return self.automatic_approval_policy_count == 0 and not self.pending_handoff

    def to_dict(self):

        result = asdict(self)

        result["eligible_workspace_ids"] = list(
            self.eligible_workspace_ids
        )

        result["schema_version"] = "1.0"
        result["idle"] = self.idle
        result["publishing_authorized"] = False

        return result


def load_autopilot_runtime_settings(
    db,
    *,
    fallback_poll_interval=DEFAULT_POLL_INTERVAL,
):

    if (
        type(fallback_poll_interval) is not int
        or not 1 <= fallback_poll_interval <= 300
    ):

        raise AutopilotRuntimeError(
            "Fallback polling interval must be "
            "an integer between 1 and 300."
        )

    enabled_count = 0
    disabled_count = 0
    invalid_count = 0

    handoff_policies = []
    eligible_workspaces = []
    intervals = []

    with db.no_autoflush:

        policies = db.scalars(
            select(AutopilotPolicy)
            .where(
                AutopilotPolicy.is_active.is_(True), active_policy_workspace()
            )
            .order_by(
                AutopilotPolicy.workspace_id,
                AutopilotPolicy.id,
            )
        ).all()

        for policy in policies:

            try:

                configuration = (
                    deserialize_autopilot_configuration(
                        policy.configuration
                    )
                )

            except AutopilotConfigurationError:

                invalid_count += 1

                logger.warning(
                    "Invalid autopilot policy excluded: %s",
                    policy.id,
                )

                continue

            if not configuration.enabled:

                disabled_count += 1

                continue

            enabled_count += 1
            if configuration.automatic_queue_handoff_enabled:
                handoff_policies.append(policy.id)

            if (
                not configuration.automatic_approval_enabled
                or configuration.human_review_required
            ):

                continue

            interval = (
                configuration.worker_poll_seconds
            )

            if (
                type(interval) is not int
                or not 1 <= interval <= 300
            ):

                raise AutopilotRuntimeError(
                    "Invalid persisted polling interval."
                )

            intervals.append(interval)

            eligible_workspaces.append(
                policy.workspace_id
            )

        # A human-approved clip can await transfer even when automatic
        # approval is disabled for every workspace.
        pending = bool(handoff_policies and not eligible_workspaces and db.scalar(
            select(ClipAutopilot.id).where(
                ClipAutopilot.policy_id.in_(handoff_policies),
                ClipAutopilot.state == "approved",
                ClipAutopilot.human_hold_active.is_(False),
                ClipAutopilot.handoff_at.is_(None),
            ).limit(1)
        ))

    return AutopilotRuntimeSettings(
        active_policy_count=len(policies),
        pending_handoff=pending,
        enabled_policy_count=enabled_count,
        disabled_policy_count=disabled_count,
        invalid_policy_count=invalid_count,
        automatic_approval_policy_count=len(
            eligible_workspaces
        ),
        eligible_workspace_ids=tuple(
            eligible_workspaces
        ),
        poll_interval_seconds=(
            min(intervals)
            if intervals
            else fallback_poll_interval
        ),
    )
