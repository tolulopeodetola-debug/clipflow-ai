from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from app.services.profile_context import active_policy_workspace
from sqlalchemy import select, or_, and_, exists

from app.services.autopilot_fairness import (
    allocate_autopilot_batch,
)

from app.models import (
    ClipAsset,
    Candidate,
    ProcessingJob,
    Video,
    AutopilotPolicy,
    ClipAutopilot,
    AutopilotRetry,
)

from app.services.autopilot_config import (
    AutopilotConfigurationError,
    deserialize_autopilot_configuration,
)


class AutopilotDiscoveryError(ValueError):
    """Invalid autopilot discovery operation."""


@dataclass(frozen=True)
class AutopilotWorkItem:

    workspace_id: str
    clip_asset_id: str
    policy_id: str
    lifecycle_id: str | None
    action: str

    def to_dict(self):

        return asdict(self)


def utc_now():

    return datetime.now(timezone.utc)



def retry_allows_discovery(
    *,
    action,
    enabled_policies,
    retry_settings,
    now,
):

    """
    Exclude deferred retries before applying SQL limits.

    Retry identity is scoped to the current clip,
    active policy and requested action.
    """

    conditions = []

    for workspace_id, policy_id in enabled_policies.items():

        restriction = [
            AutopilotRetry.clip_asset_id == ClipAsset.id,
            AutopilotRetry.policy_id == policy_id,
            AutopilotRetry.action == action,
        ]

        if retry_settings[workspace_id]:

            restriction.append(
                AutopilotRetry.next_retry_at > now
            )

        blocked_retry = exists(
            select(AutopilotRetry.id).where(
                *restriction
            )
        ).correlate(ClipAsset)

        conditions.append(
            and_(
                Video.workspace_id == workspace_id,
                ~blocked_retry,
            )
        )

    return or_(*conditions)


def discover_autopilot_work(
    db,
    *,
    limit=50,
    prefer_enrollment=False,
    workspace_id=None,
):

    """
    Discover potential autopilot work.

    Read-only operation.

    Discovery does not establish eligibility or
    authorize approval or publishing.

    Each selected item must be independently
    revalidated by its transaction-owning service.
    """

    if type(prefer_enrollment) is not bool:
        raise AutopilotDiscoveryError("Priority preference must be a boolean.")

    if type(limit) is not int or not 1 <= limit <= 1000:

        raise AutopilotDiscoveryError(
            "Limit must be an integer between 1 and 1000."
        )

    now = utc_now()

    work_items = []

    with db.no_autoflush:

        policies = db.scalars(
            select(AutopilotPolicy)
            .where(
                AutopilotPolicy.is_active.is_(True),
                active_policy_workspace(),
                AutopilotPolicy.workspace_id == workspace_id if workspace_id is not None else True,
            )
            .order_by(
                AutopilotPolicy.workspace_id,
                AutopilotPolicy.id,
            )
        ).all()

        enabled_policies = {}
        retry_settings = {}

        for policy in policies:

            try:

                configuration = (
                    deserialize_autopilot_configuration(
                        policy.configuration
                    )
                )

            except AutopilotConfigurationError:

                continue

            if (
                configuration.enabled
                and configuration.automatic_approval_enabled
                and not configuration.human_review_required
            ):

                enabled_policies[policy.workspace_id] = (
                    policy.id
                )

                retry_settings[policy.workspace_id] = (
                    configuration.automatic_retries_enabled
                )

        if not enabled_policies:

            return []

        base_query = (
            select(
                ClipAsset,
                Video.workspace_id,
                ClipAutopilot,
            )
            .join(
                Candidate,
                ClipAsset.candidate_id == Candidate.id,
            )
            .join(
                ProcessingJob,
                Candidate.processing_job_id
                == ProcessingJob.id,
            )
            .join(
                Video,
                ProcessingJob.video_id == Video.id,
            )
            .outerjoin(
                ClipAutopilot,
                ClipAutopilot.clip_asset_id
                == ClipAsset.id,
            )
            .where(
                Video.workspace_id.in_(
                    list(enabled_policies)
                ),
                ProcessingJob.status == "completed",
                ClipAsset.review_status == "pending_review",
                ClipAsset.quality_status.in_(
                    ["passed", "passed_with_warnings"]
                ),
            )
        )

        policy_matches = or_(
            *[
                and_(
                    Video.workspace_id == workspace_id,
                    ClipAutopilot.policy_id == policy_id,
                )
                for workspace_id, policy_id
                in enabled_policies.items()
            ]
        )

        due_query = (
            base_query
            .where(
                policy_matches,
                retry_allows_discovery(
                    action="automatic_approve",
                    enabled_policies=enabled_policies,
                    retry_settings=retry_settings,
                    now=now,
                ),
                ClipAutopilot.state == "pending_review",
                ClipAutopilot.human_hold_active.is_(False),
                ClipAutopilot.handoff_at.is_(None),
                ClipAutopilot.approved_at.is_(None),
                ClipAutopilot.approval_origin.is_(None),
                ClipAutopilot.review_deadline_at.is_not(None),
                ClipAutopilot.review_deadline_at <= now,
            )
            .order_by(
                ClipAutopilot.review_deadline_at,
                ClipAsset.id,
            )
            .limit(limit)
        )

        approval_rows = db.execute(
            due_query
        ).all()

        approval_items = []

        for clip, workspace_id, lifecycle in approval_rows:

            approval_items.append(
                AutopilotWorkItem(
                    workspace_id=workspace_id,
                    clip_asset_id=clip.id,
                    policy_id=enabled_policies[workspace_id],
                    lifecycle_id=lifecycle.id,
                    action="automatic_approve",
                )
            )

        enrollment_query = (
            base_query
            .where(
                retry_allows_discovery(
                    action="enroll",
                    enabled_policies=enabled_policies,
                    retry_settings=retry_settings,
                    now=now,
                ),
                or_(
                    ClipAutopilot.id.is_(None),
                    and_(
                        policy_matches,
                        ClipAutopilot.state
                        == "awaiting_eligibility",
                        ClipAutopilot.human_hold_active
                        .is_(False),
                        ClipAutopilot.handoff_at.is_(None),
                        ClipAutopilot.approved_at.is_(None),
                        ClipAutopilot.approval_origin.is_(None),
                        ClipAutopilot.review_started_at
                        .is_(None),
                        ClipAutopilot.review_deadline_at
                        .is_(None),
                        ClipAutopilot.review_duration_minutes
                        .is_(None),
                    ),
                )
            )
            .order_by(
                ClipAsset.created_at,
                ClipAsset.id,
            )
            .limit(limit)
        )

        enrollment_rows = db.execute(
            enrollment_query
        ).all()

        enrollment_items = []

        for clip, workspace_id, lifecycle in enrollment_rows:

            enrollment_items.append(
                AutopilotWorkItem(
                    workspace_id=workspace_id,
                    clip_asset_id=clip.id,
                    policy_id=enabled_policies[workspace_id],
                    lifecycle_id=(
                        lifecycle.id
                        if lifecycle is not None
                        else None
                    ),
                    action="enroll",
                )
            )

        allocation = allocate_autopilot_batch(
            limit=limit,
            available_approvals=len(approval_items),
            available_enrollments=len(enrollment_items),
            prefer_enrollment=prefer_enrollment,
        )

        work_items.extend(
            approval_items[:allocation.approvals]
        )

        work_items.extend(
            enrollment_items[:allocation.enrollments]
        )

    return work_items
