from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum


CONTENT_RIGHTS_SCHEMA_VERSION = "1.0"


class ContentRightsError(ValueError):
    """Invalid content rights evidence."""


class RightsBasis(str, Enum):

    OWNED = "owned"
    LICENSED = "licensed"
    CREATOR_PERMISSION = "creator_permission"
    PUBLIC_DOMAIN = "public_domain"
    UNKNOWN = "unknown"


def validate_timestamp(value, name):

    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ContentRightsError(
            f"{name} must be a timezone-aware datetime."
        )

    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ContentRightsEvidence:

    basis: RightsBasis = RightsBasis.UNKNOWN

    evidence_reference: str | None = None

    verified_by: str | None = None

    verified_at: datetime | None = None

    valid_from: datetime | None = None

    expires_at: datetime | None = None

    editing_allowed: bool = False

    redistribution_allowed: bool = False

    commercial_use_allowed: bool = False

    revoked: bool = False

    def __post_init__(self):

        if not isinstance(self.basis, RightsBasis):

            raise ContentRightsError(
                "Invalid rights basis."
            )

        for name in (
            "editing_allowed",
            "redistribution_allowed",
            "commercial_use_allowed",
            "revoked",
        ):

            if type(getattr(self, name)) is not bool:

                raise ContentRightsError(
                    f"{name} must be a boolean."
                )

        for name, maximum in (
            ("evidence_reference", 2000),
            ("verified_by", 200),
        ):

            value = getattr(self, name)

            if value is not None:

                if (
                    not isinstance(value, str)
                    or not value.strip()
                    or len(value) > maximum
                ):
                    raise ContentRightsError(
                        f"Invalid {name}."
                    )

        for name in (
            "verified_at",
            "valid_from",
            "expires_at",
        ):

            value = getattr(self, name)

            if value is not None:

                object.__setattr__(
                    self,
                    name,
                    validate_timestamp(value, name),
                )

        if (
            self.valid_from is not None
            and self.expires_at is not None
            and self.expires_at <= self.valid_from
        ):
            raise ContentRightsError(
                "Authorization expiry must follow its start."
            )


@dataclass(frozen=True)
class ContentRightsResult:

    blockers: tuple[str, ...]

    evaluated_at: datetime

    commercial_use_required: bool

    @property
    def confirmed(self):

        return not self.blockers

    def to_dict(self):

        return {
            "schema_version": CONTENT_RIGHTS_SCHEMA_VERSION,
            "scope": "source_content_authorization",
            "evaluated_at": self.evaluated_at.isoformat(),
            "commercial_use_required": self.commercial_use_required,
            "blockers": list(self.blockers),
            "content_rights_confirmed": self.confirmed,
            "platform_validation": "not_performed",
            "publishing_authorized": False,
        }


def evaluate_content_rights(
    evidence: ContentRightsEvidence,
    *,
    now: datetime,
    commercial_use_required: bool = True,
) -> ContentRightsResult:

    if type(evidence) is not ContentRightsEvidence:

        raise ContentRightsError(
            "Invalid content rights evidence."
        )

    if type(commercial_use_required) is not bool:

        raise ContentRightsError(
            "Commercial use requirement must be a boolean."
        )

    now = validate_timestamp(now, "now")

    blockers = []

    if evidence.basis == RightsBasis.UNKNOWN:

        blockers.append("rights_basis_unknown")

    if evidence.evidence_reference is None:

        blockers.append("authorization_evidence_missing")

    if evidence.verified_by is None:

        blockers.append("verifier_missing")

    if evidence.verified_at is None:

        blockers.append("verification_timestamp_missing")

    elif evidence.verified_at > now:

        blockers.append("verification_timestamp_in_future")

    if (
        evidence.valid_from is not None
        and now < evidence.valid_from
    ):

        blockers.append("authorization_not_yet_effective")

    if (
        evidence.expires_at is not None
        and now >= evidence.expires_at
    ):

        blockers.append("authorization_expired")

    if evidence.revoked:

        blockers.append("authorization_revoked")

    if not evidence.editing_allowed:

        blockers.append("editing_not_authorized")

    if not evidence.redistribution_allowed:

        blockers.append("redistribution_not_authorized")

    if (
        commercial_use_required
        and not evidence.commercial_use_allowed
    ):

        blockers.append("commercial_use_not_authorized")

    return ContentRightsResult(
        blockers=tuple(blockers),
        evaluated_at=now,
        commercial_use_required=commercial_use_required,
    )
