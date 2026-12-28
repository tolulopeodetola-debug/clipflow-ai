from dataclasses import dataclass, asdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Workspace,
    Video,
    ProcessingJob,
    Candidate,
    ClipAsset,
    ClipScore,
    ScoringPolicy,
    AutopilotPolicy,
    ClipAutopilot,
)

from app.services.review_policy import effective_policy
from app.services.autopilot_config import (
    AutopilotConfigurationError,
)


from app.services.autopilot_score_validation import (
    AutopilotScoreValidationError,
    validate_stored_final_score,
)

from app.services.autopilot_media_validation import (
    AutopilotMediaValidationError,
    validate_autopilot_media,
)


ELIGIBILITY_SCHEMA_VERSION = "1.0"

ACCEPTED_QUALITY = {
    "passed",
    "passed_with_warnings",
}


class AutopilotEligibilityError(ValueError):
    """Invalid eligibility evaluation request."""


class AutopilotEligibilityNotFoundError(
    AutopilotEligibilityError
):
    """Clip or workspace could not be found."""


@dataclass(frozen=True)
class AutopilotEligibilityResult:

    workspace_id: str

    clip_asset_id: str

    policy_id: str | None

    scoring_policy_id: str | None

    score_id: str | None

    lifecycle_id: str | None

    review_status: str

    quality_status: str

    scoring_eligibility_status: str | None

    overall_score: float | None

    confidence_score: float | None

    blockers: tuple[str, ...]

    warnings: tuple[str, ...]

    score_validation_passed: bool

    media_validation_passed: bool

    @property
    def preliminary_checks_passed(self) -> bool:

        return not self.blockers

    @property
    def eligible(self) -> bool:

        return (
            not self.blockers
            and self.score_validation_passed
            and self.media_validation_passed
        )

    def to_dict(self) -> dict:

        return {
            "schema_version": ELIGIBILITY_SCHEMA_VERSION,
            **asdict(self),
            "blockers": list(self.blockers),
            "warnings": list(self.warnings),
            "preliminary_checks_passed": (
                self.preliminary_checks_passed
            ),
            "eligible": self.eligible,
            "evaluation_complete": True,
            "automatic_approval_authorized": False,
            "publishing_authorized": False,
        }


def normalize_identifier(
    value,
    field_name,
) -> str:

    if not isinstance(value, str):

        raise AutopilotEligibilityError(
            f"Invalid {field_name}."
        )

    try:

        return str(UUID(value))

    except (ValueError, TypeError, AttributeError):

        raise AutopilotEligibilityError(
            f"Invalid {field_name}."
        ) from None


def evaluate_autopilot_eligibility(
    db: Session,
    *,
    workspace_id: str,
    clip_asset_id: str,
) -> AutopilotEligibilityResult:

    workspace_id = normalize_identifier(
        workspace_id,
        "workspace_id",
    )

    clip_asset_id = normalize_identifier(
        clip_asset_id,
        "clip_asset_id",
    )

    with db.no_autoflush:

        workspace = db.get(
            Workspace,
            workspace_id,
        )

        if workspace is None:

            raise AutopilotEligibilityNotFoundError(
                "Workspace not found."
            )

        row = db.execute(
            select(
                ClipAsset,
                Candidate,
                ProcessingJob,
                Video,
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
            .where(
                ClipAsset.id == clip_asset_id,
                Video.workspace_id == workspace_id,
            )
        ).one_or_none()

        if row is None:

            raise AutopilotEligibilityNotFoundError(
                "Clip not found in workspace."
            )

        clip, candidate, job, video = row

        from app.services.clip_identity import duplicate_gate
        duplicate = duplicate_gate(db, clip, workspace_id, automated=clip.review_status == "pending_review")
        blockers = [duplicate] if duplicate else []

        warnings = []

        score_validation_passed = False

        media_validation_passed = False

        if job.status != "completed":

            blockers.append(
                "processing_not_completed"
            )

        if clip.quality_status not in ACCEPTED_QUALITY:

            blockers.append(
                "quality_not_accepted"
            )

        elif clip.quality_status == "passed_with_warnings":

            warnings.append(
                "quality_passed_with_warnings"
            )

        if clip.review_status == "rejected":

            blockers.append(
                "human_rejected"
            )

        elif clip.review_status not in (
            "pending_review",
            "approved",
        ):

            blockers.append(
                "review_status_not_accepted"
            )

        policies = db.scalars(
            select(AutopilotPolicy)
            .where(
                AutopilotPolicy.workspace_id
                == workspace_id,
                AutopilotPolicy.is_active.is_(True),
            )
        ).all()

        policy = None

        configuration = None

        if not policies:

            blockers.append(
                "autopilot_policy_missing"
            )

        elif len(policies) != 1:

            blockers.append(
                "autopilot_policy_conflict"
            )

        else:

            policy = policies[0]

            try:

                configuration = effective_policy(db, policy)

            except AutopilotConfigurationError:

                blockers.append(
                    "autopilot_configuration_invalid"
                )

        if configuration is not None:

            if not configuration.enabled:

                blockers.append(
                    "autopilot_disabled"
                )

            if configuration.human_review_required:

                warnings.append(
                    "mandatory_human_review"
                )

            if not configuration.automatic_approval_enabled:

                warnings.append(
                    "automatic_approval_disabled"
                )

            if not configuration.automatic_queue_handoff_enabled:

                warnings.append(
                    "automatic_queue_handoff_disabled"
                )

        lifecycle = db.scalars(
            select(ClipAutopilot)
            .where(
                ClipAutopilot.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        if lifecycle is not None:

            lifecycle_policy = db.get(
                AutopilotPolicy,
                lifecycle.policy_id,
            )

            if (
                lifecycle_policy is None
                or lifecycle_policy.workspace_id
                != workspace_id
            ):

                blockers.append(
                    "lifecycle_workspace_mismatch"
                )

            if (
                lifecycle.human_hold_active
                or lifecycle.state == "held"
            ):

                blockers.append(
                    "human_hold_active"
                )

            if lifecycle.state == "rejected":

                blockers.append(
                    "lifecycle_rejected"
                )

            if (
                lifecycle.state == "queued"
                or lifecycle.handoff_at is not None
            ):

                blockers.append(
                    "handoff_already_recorded"
                )

            if (
                policy is not None
                and lifecycle.policy_id != policy.id
            ):

                blockers.append(
                    "lifecycle_policy_outdated"
                )

            if lifecycle.score_id is not None:

                lifecycle_score = db.get(
                    ClipScore,
                    lifecycle.score_id,
                )

                if (
                    lifecycle_score is None
                    or lifecycle_score.clip_asset_id
                    != clip_asset_id
                    or lifecycle_score.candidate_id
                    != candidate.id
                    or lifecycle_score.scoring_stage
                    != "final"
                ):

                    blockers.append(
                        "lifecycle_score_mismatch"
                    )

        scoring_policies = db.scalars(
            select(ScoringPolicy)
            .where(
                ScoringPolicy.workspace_id
                == workspace_id,
                ScoringPolicy.is_active.is_(True),
            )
        ).all()

        scoring_policy = None

        score = None

        if not scoring_policies:

            blockers.append(
                "scoring_policy_missing"
            )

        elif len(scoring_policies) != 1:

            blockers.append(
                "scoring_policy_conflict"
            )

        else:

            scoring_policy = scoring_policies[0]

            scores = db.scalars(
                select(ClipScore)
                .where(
                    ClipScore.clip_asset_id
                    == clip_asset_id,
                    ClipScore.policy_id
                    == scoring_policy.id,
                    ClipScore.scoring_stage
                    == "final",
                )
            ).all()

            if not scores:

                blockers.append(
                    "current_final_score_missing"
                )

            elif len(scores) != 1:

                blockers.append(
                    "final_score_conflict"
                )

            else:

                score = scores[0]

                if score.candidate_id != candidate.id:

                    blockers.append(
                        "score_candidate_mismatch"
                    )

                if score.eligibility_status != "eligible":

                    blockers.append(
                        "final_score_not_eligible"
                    )

                if score.overall_score is None:

                    blockers.append(
                        "overall_score_missing"
                    )

                if score.confidence_score is None:

                    blockers.append(
                        "confidence_score_missing"
                    )

                if (
                    type(score.blockers) is not list
                    or score.blockers
                ):

                    blockers.append(
                        "stored_scoring_blockers"
                    )

                if (
                    type(score.evidence) is not dict
                    or not score.evidence
                ):

                    blockers.append(
                        "scoring_evidence_missing"
                    )

                if (
                    lifecycle is not None
                    and lifecycle.score_id is not None
                    and lifecycle.score_id != score.id
                ):

                    blockers.append(
                        "lifecycle_score_outdated"
                    )

        if score is not None and scoring_policy is not None:

            try:

                evaluation = validate_stored_final_score(
                    score=score,
                    policy=scoring_policy,
                    clip=clip,
                    candidate=candidate,
                    workspace_id=workspace_id,
                )

                from app.services.source_observations import references_current

                score_validation_passed = references_current(db, video, score.evidence)
                if not score_validation_passed:
                    blockers.append("scoring_observation_outdated")

                if evaluation.eligibility_status.value != "eligible":

                    blockers.append(
                        "revalidated_score_not_eligible"
                    )

            except AutopilotScoreValidationError:

                blockers.append(
                    "stored_score_validation_failed"
                )

        try:

            validate_autopilot_media(
                clip=clip,
                candidate=candidate,
                job=job,
            )

            media_validation_passed = True

        except AutopilotMediaValidationError as exc:

            blockers.append(str(exc))

        return AutopilotEligibilityResult(
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
            policy_id=(
                policy.id if policy else None
            ),
            scoring_policy_id=(
                scoring_policy.id
                if scoring_policy else None
            ),
            score_id=(
                score.id if score else None
            ),
            lifecycle_id=(
                lifecycle.id
                if lifecycle else None
            ),
            review_status=clip.review_status,
            quality_status=clip.quality_status,
            scoring_eligibility_status=(
                score.eligibility_status
                if score else None
            ),
            overall_score=(
                score.overall_score
                if score else None
            ),
            confidence_score=(
                score.confidence_score
                if score else None
            ),
            blockers=tuple(blockers),
            warnings=tuple(warnings),
            score_validation_passed=score_validation_passed,
            media_validation_passed=media_validation_passed,
        )
