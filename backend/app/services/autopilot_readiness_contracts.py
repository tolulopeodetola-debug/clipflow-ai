from dataclasses import dataclass, fields


READINESS_SCHEMA_VERSION = "1.0"


class AutopilotReadinessError(ValueError):
    """Invalid mandatory readiness evidence."""


@dataclass(frozen=True)
class MandatoryReadinessEvidence:

    workspace_confirmed: bool = False

    policy_active: bool = False

    autopilot_enabled: bool = False

    automatic_handoff_enabled: bool = False

    lifecycle_approved: bool = False

    review_approved: bool = False

    approval_provenance_confirmed: bool = False

    scoring_eligible: bool = False

    score_validation_passed: bool = False

    processing_completed: bool = False

    quality_accepted: bool = False

    media_validation_passed: bool = False

    metadata_valid: bool = False

    human_hold_clear: bool = False

    handoff_not_recorded: bool = False

    content_rights_confirmed: bool = False

    def __post_init__(self):

        for field in fields(self):

            value = getattr(self, field.name)

            if type(value) is not bool:

                raise AutopilotReadinessError(
                    f"{field.name} must be a boolean."
                )


@dataclass(frozen=True)
class MandatoryReadinessResult:

    evidence: MandatoryReadinessEvidence

    def __post_init__(self):

        if type(self.evidence) is not MandatoryReadinessEvidence:

            raise AutopilotReadinessError(
                "Invalid mandatory readiness evidence."
            )

    @property
    def blockers(self) -> tuple[str, ...]:

        return tuple(
            field.name
            for field in fields(self.evidence)
            if not getattr(
                self.evidence,
                field.name,
            )
        )

    @property
    def ready(self) -> bool:

        return not self.blockers

    def to_dict(self) -> dict:

        return {
            "schema_version": READINESS_SCHEMA_VERSION,

            "scope": "internal_publishing_handoff",

            "checks": {
                field.name: getattr(
                    self.evidence,
                    field.name,
                )
                for field in fields(self.evidence)
            },

            "blockers": list(self.blockers),

            "ready": self.ready,

            "mandatory_readiness_confirmed": (
                self.ready
            ),

            "handoff_created": False,

            "automatic_approval_authorized": False,

            "platform_validation": "not_performed",

            "publishing_authorized": False,
        }


def evaluate_mandatory_readiness(
    evidence: MandatoryReadinessEvidence,
) -> MandatoryReadinessResult:

    return MandatoryReadinessResult(
        evidence=evidence,
    )
