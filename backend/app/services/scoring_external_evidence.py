from dataclasses import dataclass

from pydantic import ValidationError

from app.services.scoring_contracts import ScoringEvidence


EXTERNAL_EVIDENCE_SOURCES = (
    "trend_data",
    "historical_analytics",
    "audience_profile",
    "duplicate_analysis",
)

SOURCE_DIMENSIONS = {
    "trend_data": "trending",
    "historical_analytics": "views",
    "audience_profile": "audience_relevance",
    "duplicate_analysis": "uniqueness",
}

MAX_EXTERNAL_EVIDENCE_RECORDS = 100


class ExternalEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class ExternalEvidenceResult:

    evidence: tuple[ScoringEvidence, ...]

    available_sources: tuple[str, ...]

    missing_sources: tuple[str, ...]

    @property
    def available_dimensions(self):

        return tuple(
            SOURCE_DIMENSIONS[source]
            for source in self.available_sources
        )

    @property
    def missing_dimensions(self):

        return tuple(
            SOURCE_DIMENSIONS[source]
            for source in self.missing_sources
        )

    @property
    def is_complete(self):

        return not self.missing_sources

    @property
    def evidence_count(self):

        return len(self.evidence)

    def to_dict(self):

        return {
            "evidence_count": self.evidence_count,
            "is_complete": self.is_complete,
            "available_sources": list(
                self.available_sources
            ),
            "missing_sources": list(
                self.missing_sources
            ),
            "available_dimensions": list(
                self.available_dimensions
            ),
            "missing_dimensions": list(
                self.missing_dimensions
            ),
            "evidence": [
                item.model_dump(mode="json")
                for item in self.evidence
            ],
        }


def normalize_external_record(
    record,
    index,
):

    if isinstance(record, ScoringEvidence):

        payload = record.model_dump()

    elif isinstance(record, dict):

        payload = record

    else:

        raise ExternalEvidenceError(
            f"Invalid evidence record at index {index}."
        )

    try:

        evidence = ScoringEvidence.model_validate(
            payload
        )

    except ValidationError:

        raise ExternalEvidenceError(
            f"Invalid evidence record at index {index}."
        ) from None

    source = evidence.source.value

    if source not in EXTERNAL_EVIDENCE_SOURCES:

        raise ExternalEvidenceError(
            f"Unsupported external evidence source "
            f"at index {index}."
        )

    reference = evidence.reference

    if (
        not isinstance(reference, str)
        or not reference.strip()
    ):

        raise ExternalEvidenceError(
            f"External evidence requires a reference "
            f"at index {index}."
        )

    reference = reference.strip()

    if reference.lower().startswith("opening:"):

        raise ExternalEvidenceError(
            "External evidence cannot represent "
            "opening-specific observations."
        )

    return ScoringEvidence(
        source=evidence.source,
        description=evidence.description,
        reference=reference,
    )


def collect_external_evidence(
    records=None,
) -> ExternalEvidenceResult:

    if records is None:

        records = []

    if not isinstance(records, (list, tuple)):

        raise ExternalEvidenceError(
            "External evidence must be a list or tuple."
        )

    if len(records) > MAX_EXTERNAL_EVIDENCE_RECORDS:

        raise ExternalEvidenceError(
            "Too many external evidence records."
        )

    normalized = []

    seen = set()

    available = set()

    for index, record in enumerate(records):

        evidence = normalize_external_record(
            record,
            index,
        )

        source = evidence.source.value

        identity = (
            source,
            evidence.reference,
        )

        if identity in seen:

            raise ExternalEvidenceError(
                "Duplicate external evidence reference."
            )

        seen.add(identity)

        available.add(source)

        normalized.append(evidence)

    available_sources = tuple(
        source
        for source in EXTERNAL_EVIDENCE_SOURCES
        if source in available
    )

    missing_sources = tuple(
        source
        for source in EXTERNAL_EVIDENCE_SOURCES
        if source not in available
    )

    return ExternalEvidenceResult(
        evidence=tuple(normalized),
        available_sources=available_sources,
        missing_sources=missing_sources,
    )
