from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ClipAsset,
    Video,
    ClipAutopilot,
    AutopilotPolicy,
    PublishingHandoff,
)

from app.services.clip_library_service import clip_query

from app.services.autopilot_config import (
    AutopilotConfigurationError,
    deserialize_autopilot_configuration,
)

from app.services.autopilot_eligibility_service import (
    normalize_identifier,
    evaluate_autopilot_eligibility,
    AutopilotEligibilityNotFoundError,
)

from app.services.autopilot_approval_provenance import (
    ApprovalProvenance,
    ApprovalProvenanceError,
    verify_approval_provenance,
)

from app.services.content_rights_verification_service import (
    VerifiedContentRights,
    ContentRightsVerificationError,
    verify_content_rights,
)

from app.services.autopilot_readiness_contracts import (
    AutopilotReadinessError,
    MandatoryReadinessEvidence,
    MandatoryReadinessResult,
    evaluate_mandatory_readiness,
)


@dataclass(frozen=True)
class DatabaseReadinessResult:

    workspace_id: str
    clip_asset_id: str
    video_id: str
    lifecycle_id: str | None
    policy_id: str | None
    score_id: str | None
    evaluated_at: datetime

    mandatory: MandatoryReadinessResult

    approval_provenance: ApprovalProvenance | None
    content_rights: VerifiedContentRights | None

    diagnostics: tuple[str, ...]

    @property
    def ready(self) -> bool:

        return self.mandatory.ready

    @property
    def blockers(self) -> tuple[str, ...]:

        return self.mandatory.blockers

    def to_dict(self) -> dict:

        return {
            **self.mandatory.to_dict(),

            "workspace_id": self.workspace_id,
            "clip_asset_id": self.clip_asset_id,
            "video_id": self.video_id,
            "lifecycle_id": self.lifecycle_id,
            "policy_id": self.policy_id,
            "score_id": self.score_id,

            "evaluated_at": (
                self.evaluated_at.isoformat()
            ),

            "approval_provenance": (
                self.approval_provenance.to_dict()
                if self.approval_provenance is not None
                else None
            ),

            "content_rights": (
                self.content_rights.to_dict()
                if self.content_rights is not None
                else None
            ),

            "diagnostics": list(self.diagnostics),

            "publishing_authorized": False,
        }


def evaluate_database_readiness(
    db: Session,
    *,
    workspace_id: str,
    clip_asset_id: str,
) -> DatabaseReadinessResult:

    workspace_id = normalize_identifier(
        workspace_id,
        "workspace_id",
    )

    clip_asset_id = normalize_identifier(
        clip_asset_id,
        "clip_asset_id",
    )

    if db.new or db.dirty or db.deleted:

        raise AutopilotReadinessError(
            "Readiness requires a clean database session."
        )

    now = datetime.now(timezone.utc)

    diagnostics = []

    provenance = None
    rights = None
    configuration = None

    with db.no_autoflush:

        db.expire_all()

        row = db.execute(
            clip_query().where(
                ClipAsset.id == clip_asset_id,
                Video.workspace_id == workspace_id,
            )
        ).one_or_none()

        if row is None:

            raise AutopilotEligibilityNotFoundError(
                "Clip not found in workspace."
            )

        clip, candidate, job, video = row

        eligibility = evaluate_autopilot_eligibility(
            db,
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
        )

        diagnostics.extend(
            eligibility.blockers
        )

        lifecycle = db.scalars(
            select(ClipAutopilot).where(
                ClipAutopilot.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        policy = (
            db.get(
                AutopilotPolicy,
                eligibility.policy_id,
            )
            if eligibility.policy_id is not None
            else None
        )

        policy_active = bool(
            policy is not None
            and policy.workspace_id == workspace_id
            and policy.is_active is True
            and lifecycle is not None
            and lifecycle.policy_id == policy.id
            and "autopilot_policy_conflict"
                not in eligibility.blockers
        )

        if policy_active:

            try:

                configuration = (
                    deserialize_autopilot_configuration(
                        policy.configuration
                    )
                )

            except AutopilotConfigurationError:

                diagnostics.append(
                    "autopilot_configuration_invalid"
                )

        try:

            provenance = verify_approval_provenance(
                db,
                workspace_id=workspace_id,
                clip_asset_id=clip_asset_id,
            )

        except ApprovalProvenanceError:

            diagnostics.append(
                "approval_provenance_invalid"
            )

        provenance_confirmed = bool(
            provenance is not None
            and lifecycle is not None
            and policy is not None
            and provenance.workspace_id == workspace_id
            and provenance.clip_asset_id == clip_asset_id
            and provenance.lifecycle_id == lifecycle.id
            and provenance.policy_id == policy.id
            and provenance.lifecycle_version
                == lifecycle.state_version
            and provenance.approved_at <= now
        )

        if provenance is not None and not provenance_confirmed:

            diagnostics.append(
                "approval_provenance_identity_mismatch"
            )

        if (
            provenance_confirmed
            and configuration is not None
            and provenance.approval_origin == "automation"
            and configuration.human_review_required
        ):

            provenance_confirmed = False

            diagnostics.append(
                "mandatory_human_approval_missing"
            )

        try:

            rights = verify_content_rights(
                db,
                workspace_id=workspace_id,
                video_id=video.id,
                now=now,
                commercial_use_required=True,
            )

        except ContentRightsVerificationError:

            diagnostics.append(
                "content_rights_verification_failed"
            )

        if rights is not None:

            diagnostics.extend(
                rights.blockers
            )

        rights_confirmed = bool(
            rights is not None
            and rights.confirmed
            and rights.workspace_id == workspace_id
            and rights.video_id == video.id
            and rights.evidence_id
            and rights.commercial_use_required is True
        )

        existing_handoff = db.scalars(
            select(PublishingHandoff).where(
                PublishingHandoff.clip_asset_id
                == clip_asset_id
            )
        ).one_or_none()

        metadata_valid = bool(
            isinstance(clip.title, str)
            and clip.title.strip()
            and len(clip.title) <= 500
            and (
                clip.description is None
                or (
                    isinstance(clip.description, str)
                    and len(clip.description) <= 5000
                )
            )
            and type(clip.hashtags) is list
            and len(clip.hashtags) <= 30
            and all(
                isinstance(tag, str)
                and bool(tag.strip())
                for tag in clip.hashtags
            )
        )

        score_confirmed = bool(
            eligibility.eligible
            and eligibility.score_id is not None
            and eligibility.scoring_eligibility_status
                == "eligible"
            and lifecycle is not None
            and (
                lifecycle.score_id is None
                or lifecycle.score_id
                    == eligibility.score_id
            )
        )

        evidence = MandatoryReadinessEvidence(

            workspace_confirmed=(
                video.workspace_id == workspace_id
            ),

            policy_active=policy_active,

            autopilot_enabled=bool(
                configuration is not None
                and configuration.enabled
            ),

            automatic_handoff_enabled=bool(
                configuration is not None
                and configuration
                    .automatic_queue_handoff_enabled
            ),

            lifecycle_approved=bool(
                lifecycle is not None
                and lifecycle.state == "approved"
            ),

            review_approved=(
                clip.review_status == "approved"
            ),

            approval_provenance_confirmed=(
                provenance_confirmed
            ),

            scoring_eligible=score_confirmed,

            score_validation_passed=(
                eligibility.score_validation_passed
            ),

            processing_completed=(
                job.status == "completed"
            ),

            quality_accepted=(
                clip.quality_status in {
                    "passed",
                    "passed_with_warnings",
                }
            ),

            media_validation_passed=(
                eligibility.media_validation_passed
            ),

            metadata_valid=metadata_valid,

            human_hold_clear=bool(
                lifecycle is not None
                and lifecycle.human_hold_active is False
                and lifecycle.state != "held"
            ),

            handoff_not_recorded=bool(
                lifecycle is not None
                and lifecycle.handoff_at is None
                and lifecycle.state != "queued"
                and existing_handoff is None
            ),

            content_rights_confirmed=rights_confirmed,
        )

        mandatory = evaluate_mandatory_readiness(
            evidence
        )

        return DatabaseReadinessResult(
            workspace_id=workspace_id,
            clip_asset_id=clip_asset_id,
            video_id=video.id,

            lifecycle_id=(
                lifecycle.id
                if lifecycle is not None
                else None
            ),

            policy_id=eligibility.policy_id,
            score_id=eligibility.score_id,
            evaluated_at=now,

            mandatory=mandatory,
            approval_provenance=provenance,
            content_rights=rights,

            diagnostics=tuple(
                dict.fromkeys(diagnostics)
            ),
        )
