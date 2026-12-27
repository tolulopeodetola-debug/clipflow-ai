import logging

from dataclasses import dataclass, asdict, replace
from datetime import datetime, timezone
from time import monotonic

from app.db.session import SessionLocal

from app.services.autopilot_retry_service import (
    record_retry_outcome,
)

from app.services.autopilot_discovery_service import (
    discover_autopilot_work,
)

from app.services.autopilot_deadline_service import (
    AutopilotDeadlineError,
    enroll_clip_for_review,
)

from app.services.autopilot_approval_service import (
    AutopilotApprovalError,
    automatically_approve_clip,
)

from app.services.autopilot_eligibility_service import (
    AutopilotEligibilityError,
)


logger = logging.getLogger(__name__)


class AutopilotCycleError(ValueError):
    """Invalid autonomous processing cycle."""


@dataclass(frozen=True)
class AutopilotCycleOutcome:

    workspace_id: str
    clip_asset_id: str
    action: str
    status: str
    lifecycle_id: str | None = None
    reason: str | None = None
    retry_persisted: bool | None = None
    next_retry_at: str | None = None
    retry_persistence_error: str | None = None


def run_autopilot_cycle(
    *,
    limit=50,
    dry_run=True,
    session_factory=None,
    prefer_enrollment=False,
    workspace_id=None,
):

    """
    Execute one bounded autonomous processing cycle.

    Discovery uses a separate read session.

    Each work item uses its own transaction-owning
    service and database session.

    Dry-run mode is enabled by default.

    This service never creates publishing jobs
    or publishes external content.
    """

    if type(prefer_enrollment) is not bool:
        raise AutopilotCycleError("Priority preference must be a boolean.")

    if type(limit) is not int or not 1 <= limit <= 1000:

        raise AutopilotCycleError(
            "Limit must be an integer between 1 and 1000."
        )

    if type(dry_run) is not bool:

        raise AutopilotCycleError(
            "Dry-run must be a boolean."
        )

    factory = (
        session_factory
        if session_factory is not None
        else SessionLocal
    )

    started_at = datetime.now(timezone.utc)

    started_clock = monotonic()

    outcomes = []

    with factory() as session:

        items = discover_autopilot_work(
            session,
            limit=limit,
            **({"workspace_id": workspace_id} if workspace_id is not None else {}),
            **(
                {"prefer_enrollment": True}
                if prefer_enrollment
                else {}
            ),
        )

    for item in items:

        if dry_run:

            outcomes.append(
                AutopilotCycleOutcome(
                    workspace_id=item.workspace_id,
                    clip_asset_id=item.clip_asset_id,
                    action=item.action,
                    status="planned",
                    lifecycle_id=item.lifecycle_id,
                )
            )

            continue

        attempted_at = datetime.now(timezone.utc)

        try:

            with factory() as session:

                if item.action == "enroll":

                    result = enroll_clip_for_review(
                        session,
                        workspace_id=item.workspace_id,
                        clip_asset_id=item.clip_asset_id,
                    )

                    status = (
                        "enrolled"
                        if result["created"]
                        else "unchanged"
                    )

                elif item.action == "automatic_approve":

                    result = automatically_approve_clip(
                        session,
                        workspace_id=item.workspace_id,
                        clip_asset_id=item.clip_asset_id,
                    )

                    status = (
                        "approved"
                        if result["changed"]
                        else "unchanged"
                    )

                else:

                    raise AutopilotCycleError(
                        "Unsupported work item action."
                    )

            outcomes.append(
                AutopilotCycleOutcome(
                    workspace_id=item.workspace_id,
                    clip_asset_id=item.clip_asset_id,
                    action=item.action,
                    status=status,
                    lifecycle_id=result["lifecycle_id"],
                )
            )

        except (
            AutopilotDeadlineError,
            AutopilotApprovalError,
            AutopilotEligibilityError,
        ) as exc:

            outcomes.append(
                AutopilotCycleOutcome(
                    workspace_id=item.workspace_id,
                    clip_asset_id=item.clip_asset_id,
                    action=item.action,
                    status="blocked",
                    lifecycle_id=item.lifecycle_id,
                    reason=str(exc)[:1000],
                )
            )

        except Exception:

            logger.exception(
                "Autopilot work item failed: %s",
                item.clip_asset_id,
            )

            outcomes.append(
                AutopilotCycleOutcome(
                    workspace_id=item.workspace_id,
                    clip_asset_id=item.clip_asset_id,
                    action=item.action,
                    status="failed",
                    lifecycle_id=item.lifecycle_id,
                    reason="Unexpected processing failure.",
                )
            )


        # Persist the result using a separate clean session.
        # The underlying operation may already be committed.
        outcome = outcomes[-1]

        try:

            with factory() as retry_session:

                retry_result = record_retry_outcome(
                    retry_session,
                    workspace_id=item.workspace_id,
                    clip_asset_id=item.clip_asset_id,
                    policy_id=item.policy_id,
                    action=item.action,
                    outcome=outcome.status,
                    attempted_at=attempted_at,
                    reason=outcome.reason,
                )

            retry = retry_result["retry"]

            outcomes[-1] = replace(
                outcome,
                retry_persisted=True,
                next_retry_at=(
                    retry["next_retry_at"]
                    if retry is not None
                    else None
                ),
            )

        except Exception:

            logger.exception(
                "Autopilot retry persistence failed: %s",
                item.clip_asset_id,
            )

            outcomes[-1] = replace(
                outcome,
                retry_persisted=False,
                retry_persistence_error=(
                    "Retry outcome could not be persisted."
                ),
            )

    counts = {
        status: sum(
            outcome.status == status
            for outcome in outcomes
        )
        for status in (
            "planned",
            "enrolled",
            "approved",
            "unchanged",
            "blocked",
            "failed",
        )
    }

    return {
        "schema_version": "1.0",
        "dry_run": dry_run,
        "started_at": started_at.isoformat(),
        "finished_at": (
            datetime.now(timezone.utc).isoformat()
        ),
        "duration_seconds": round(
            monotonic() - started_clock,
            6,
        ),
        "discovered": len(items),
        "retry_persistence_failures": sum(
            outcome.retry_persisted is False
            for outcome in outcomes
        ),
        "processed": len(outcomes) - counts["planned"],
        **counts,
        "outcomes": [
            asdict(outcome)
            for outcome in outcomes
        ],
        "publishing_authorized": False,
    }


def run_profile_cycle(factory, workspace_id, *, limit, dry_run, after=None):
    """Review and revisit approved clips for one profile, never publish."""
    from app.services.autopilot_handoff_service import run_handoff_batch

    if not workspace_id:
        raise AutopilotCycleError("Select a workspace.")
    review = run_autopilot_cycle(
        session_factory=factory, workspace_id=workspace_id, limit=limit, dry_run=dry_run
    )
    if review["retry_persistence_failures"]:
        raise AutopilotCycleError("Retry persistence failed. Handoffs stopped.")
    handoffs = run_handoff_batch(
        factory, workspace_id=workspace_id, limit=limit, dry_run=dry_run, after=after
    )
    return {
        "dry_run": dry_run,
        "processed_count": review["discovered"] if dry_run else review["processed"],
        "failed": review["failed"],
        "handoffs": handoffs,
        "publishing_authorized": False,
    }
