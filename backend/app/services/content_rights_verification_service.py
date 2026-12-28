from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Video,
    ContentRightsEvidenceRecord,
)

from app.services.content_rights_contracts import (
    ContentRightsError,
    ContentRightsEvidence,
    RightsBasis,
    evaluate_content_rights,
)


class ContentRightsVerificationError(ValueError):
    """Content rights verification failed."""


def normalize_timestamp(value):

    if value is None:
        return None

    if not isinstance(value, datetime):

        raise ContentRightsVerificationError(
            "Invalid persisted timestamp."
        )

    if value.tzinfo is None:

        return value.replace(
            tzinfo=timezone.utc
        )

    return value.astimezone(
        timezone.utc
    )


def validate_identifier(value, name):

    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 36
    ):

        raise ContentRightsVerificationError(
            f"Invalid {name}."
        )


@dataclass(frozen=True)
class VerifiedContentRights:

    workspace_id: str

    video_id: str

    evidence_id: str | None

    basis: str | None

    evaluated_at: datetime

    commercial_use_required: bool

    blockers: tuple[str, ...]

    @property
    def confirmed(self):

        return not self.blockers

    def to_dict(self):

        return {
            "schema_version": "1.0",
            "scope": "persisted_source_content_authorization",
            "workspace_id": self.workspace_id,
            "video_id": self.video_id,
            "evidence_id": self.evidence_id,
            "basis": self.basis,
            "evaluated_at": self.evaluated_at.isoformat(),
            "commercial_use_required": (
                self.commercial_use_required
            ),
            "blockers": list(self.blockers),
            "content_rights_confirmed": self.confirmed,
            "platform_validation": "not_performed",
            "publishing_authorized": False,
        }


def verify_content_rights(
    db: Session,
    *,
    workspace_id: str,
    video_id: str,
    now: datetime | None = None,
    commercial_use_required: bool = True,
) -> VerifiedContentRights:

    validate_identifier(
        workspace_id,
        "workspace_id",
    )

    validate_identifier(
        video_id,
        "video_id",
    )

    if type(commercial_use_required) is not bool:

        raise ContentRightsVerificationError(
            "Invalid commercial use requirement."
        )

    if now is None:

        now = datetime.now(timezone.utc)

    if (
        not isinstance(now, datetime)
        or now.tzinfo is None
        or now.utcoffset() is None
    ):

        raise ContentRightsVerificationError(
            "Evaluation time must be timezone-aware."
        )

    now = now.astimezone(timezone.utc)

    def result(
        blockers,
        evidence_id=None,
        basis=None,
    ):

        return VerifiedContentRights(
            workspace_id=workspace_id,
            video_id=video_id,
            evidence_id=evidence_id,
            basis=basis,
            evaluated_at=now,
            commercial_use_required=(
                commercial_use_required
            ),
            blockers=tuple(blockers),
        )

    with db.no_autoflush:

        video = db.scalars(
            select(Video)
            .where(Video.id == video_id)
            .execution_options(
                populate_existing=True
            )
        ).one_or_none()

        if (
            video is None
            or video.workspace_id != workspace_id
        ):

            return result(
                ("source_video_not_found",)
            )

        records = db.scalars(
            select(ContentRightsEvidenceRecord)
            .where(
                ContentRightsEvidenceRecord.video_id
                == video_id
            )
            .order_by(
                ContentRightsEvidenceRecord.created_at.desc(),
                ContentRightsEvidenceRecord.id.desc(),
            )
            .limit(2)
            .execution_options(
                populate_existing=True
            )
        ).all()

        if not records:

            return result(
                ("authorization_evidence_missing",)
            )

        record = records[0]

        if record.workspace_id != workspace_id:

            return result(
                ("authorization_workspace_mismatch",)
            )

        try:

            created_at = normalize_timestamp(
                record.created_at
            )

            verified_at = normalize_timestamp(
                record.verified_at
            )

            revoked_at = normalize_timestamp(
                record.revoked_at
            )

            if (
                created_at is None
                or verified_at is None
                or verified_at > created_at
            ):

                raise ContentRightsVerificationError(
                    "Inconsistent evidence timestamps."
                )

            if created_at > now:

                return result(
                    ("authorization_record_in_future",),
                    record.id,
                    record.basis,
                )

            if len(records) > 1:

                previous_created_at = (
                    normalize_timestamp(
                        records[1].created_at
                    )
                )

                if previous_created_at == created_at:

                    return result(
                        ("authorization_history_ambiguous",)
                    )

            if record.revoked:

                if (
                    revoked_at is None
                    or revoked_at < created_at
                    or revoked_at > now
                    or not isinstance(
                        record.revocation_reason,
                        str,
                    )
                    or not record.revocation_reason.strip()
                ):

                    raise ContentRightsVerificationError(
                        "Inconsistent revocation evidence."
                    )

            elif (
                revoked_at is not None
                or record.revocation_reason is not None
            ):

                raise ContentRightsVerificationError(
                    "Unexpected revocation evidence."
                )

            # Historical import attestations covered retrieval, not commercial use.
            if record.evidence_reference == "Operator confirmed rights on import" and not record.revoked:
                return result(("documented_source_permission_required",), record.id, record.basis)

            evidence = ContentRightsEvidence(
                basis=RightsBasis(record.basis),
                evidence_reference=(
                    record.evidence_reference
                ),
                verified_by=record.verified_by,
                verified_at=verified_at,
                valid_from=normalize_timestamp(
                    record.valid_from
                ),
                expires_at=normalize_timestamp(
                    record.expires_at
                ),
                editing_allowed=record.editing_allowed,
                redistribution_allowed=(
                    record.redistribution_allowed
                ),
                commercial_use_allowed=(
                    record.commercial_use_allowed
                ),
                revoked=record.revoked,
            )

            assessment = evaluate_content_rights(
                evidence,
                now=now,
                commercial_use_required=(
                    commercial_use_required
                ),
            )

        except (
            ValueError,
            TypeError,
            ContentRightsError,
            ContentRightsVerificationError,
        ):

            return result(
                ("authorization_evidence_inconsistent",),
                record.id,
                record.basis,
            )

        return result(
            assessment.blockers,
            record.id,
            record.basis,
        )
