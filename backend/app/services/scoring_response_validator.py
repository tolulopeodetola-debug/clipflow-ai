import json

from pydantic import ValidationError

from app.services.scoring_contracts import (
    SCORING_DIMENSIONS,
    ScoringInput,
    ScoringAssessment,
)

from app.services.scoring_ai_service import (
    RawScoringResponse,
    ScoringAIResponseError,
    MAX_RESPONSE_CHARACTERS,
    SCORING_ENGINE_VERSION,
)

from app.services.scoring_prompt import (
    SCORING_PROMPT_VERSION,
    build_evidence_catalog,
)


REQUIRED_EVIDENCE_SOURCES = {
    "engagement": {
        "transcript",
        "visual_analysis",
        "audio_analysis",
    },
    "virality": {
        "transcript",
        "visual_analysis",
        "audio_analysis",
    },
    "trending": {
        "trend_data",
    },
    "views": {
        "historical_analytics",
    },
    "retention": {
        "transcript",
        "visual_analysis",
        "audio_analysis",
    },
    "hook": {
        "transcript",
        "visual_analysis",
        "audio_analysis",
    },
    "audience_relevance": {
        "audience_profile",
    },
    "uniqueness": {
        "duplicate_analysis",
    },
}


TOP_LEVEL_FIELDS = {
    "scoring_stage",
    "dimensions",
    "reasoning",
}


DIMENSION_FIELDS = {
    "score",
    "confidence",
    "reasoning",
    "evidence",
}


EVIDENCE_FIELDS = {
    "source",
    "description",
    "reference",
}


def reject_duplicate_keys(pairs):

    result = {}

    for key, value in pairs:

        if key in result:

            raise ScoringAIResponseError(
                "AI response contains duplicate JSON keys."
            )

        result[key] = value

    return result


def reject_nonfinite_constant(value):

    raise ScoringAIResponseError(
        "AI response contains a non-finite number."
    )


def parse_response_json(content: str) -> dict:

    if not isinstance(content, str):

        raise ScoringAIResponseError(
            "AI response must be a string."
        )

    if not content.strip():

        raise ScoringAIResponseError(
            "AI response is empty."
        )

    if len(content) > MAX_RESPONSE_CHARACTERS:

        raise ScoringAIResponseError(
            "AI response exceeds the size limit."
        )

    try:

        payload = json.loads(
            content,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_nonfinite_constant,
        )

    except (
        json.JSONDecodeError,
        RecursionError,
        ValueError,
    ):

        raise ScoringAIResponseError(
            "AI response is not valid JSON."
        ) from None

    if not isinstance(payload, dict):

        raise ScoringAIResponseError(
            "AI response must contain a JSON object."
        )

    return payload


def require_exact_fields(
    value,
    expected_fields: set[str],
    location: str,
):

    if not isinstance(value, dict):

        raise ScoringAIResponseError(
            f"Invalid object at {location}."
        )

    if set(value) != expected_fields:

        raise ScoringAIResponseError(
            f"Unexpected or missing fields at {location}."
        )


def resolve_evidence(
    evidence_items,
    catalog: dict,
    dimension_name: str,
) -> list[dict]:

    if not isinstance(evidence_items, list):

        raise ScoringAIResponseError(
            f"Invalid evidence list for {dimension_name}."
        )

    if len(evidence_items) > 50:

        raise ScoringAIResponseError(
            f"Too many evidence items for {dimension_name}."
        )

    resolved = []

    seen = set()

    for item in evidence_items:

        require_exact_fields(
            item,
            EVIDENCE_FIELDS,
            f"{dimension_name}.evidence",
        )

        reference = item["reference"]

        if (
            not isinstance(reference, str)
            or reference not in catalog
        ):

            raise ScoringAIResponseError(
                f"Unknown evidence reference for "
                f"{dimension_name}."
            )

        original = catalog[reference]

        if item["source"] != original["source"]:

            raise ScoringAIResponseError(
                f"Evidence source mismatch for "
                f"{dimension_name}."
            )

        if not isinstance(
            item["description"], str
        ):

            raise ScoringAIResponseError(
                f"Invalid evidence description for "
                f"{dimension_name}."
            )

        if reference in seen:

            raise ScoringAIResponseError(
                f"Duplicate evidence reference for "
                f"{dimension_name}."
            )

        seen.add(reference)

        # Never trust model-generated evidence descriptions.
        # Restore the original application-supplied record.
        resolved.append(dict(original))

    return resolved


def has_required_evidence(
    dimension_name: str,
    evidence: list[dict],
) -> bool:

    allowed_sources = REQUIRED_EVIDENCE_SOURCES[
        dimension_name
    ]

    suitable = [
        item
        for item in evidence
        if item["source"] in allowed_sources
    ]

    if not suitable:

        return False

    content_dimensions = {
        "engagement",
        "virality",
        "retention",
        "hook",
    }

    if dimension_name in content_dimensions:

        spoken_content = [
            item
            for item in suitable
            if item["source"] == "transcript"
            and item["description"].strip()
            and (
                item["reference"].startswith("transcript:")
                or item["reference"].startswith("opening:")
            )
        ]

        if dimension_name == "hook":

            return any(
                item["reference"].startswith("opening:")
                for item in spoken_content
            )

        return bool(spoken_content)

    return True


def validate_ai_response(
    scoring_input: ScoringInput,
    response: RawScoringResponse,
) -> ScoringAssessment:
    """
    Validate an untrusted model response.

    Reject malformed responses and invented references.

    Remove scores unsupported by required evidence.

    Return a validated assessment, never a publishing
    authorization.
    """

    scoring_input = ScoringInput.model_validate(
        scoring_input.model_dump()
    )

    if response.prompt_version != SCORING_PROMPT_VERSION:

        raise ScoringAIResponseError(
            "Scoring prompt version mismatch."
        )

    if (
        response.scoring_engine_version
        != SCORING_ENGINE_VERSION
    ):

        raise ScoringAIResponseError(
            "Scoring engine version mismatch."
        )

    payload = parse_response_json(
        response.content
    )

    require_exact_fields(
        payload,
        TOP_LEVEL_FIELDS,
        "assessment",
    )

    if (
        payload["scoring_stage"]
        != scoring_input.scoring_stage.value
    ):

        raise ScoringAIResponseError(
            "AI response scoring stage mismatch."
        )

    require_exact_fields(
        payload["dimensions"],
        set(SCORING_DIMENSIONS),
        "dimensions",
    )

    catalog = {
        item["reference"]: item
        for item in build_evidence_catalog(
            scoring_input
        )
    }

    normalized_dimensions = {}

    for name in SCORING_DIMENSIONS:

        dimension = payload["dimensions"][name]

        require_exact_fields(
            dimension,
            DIMENSION_FIELDS,
            name,
        )

        evidence = resolve_evidence(
            dimension["evidence"],
            catalog,
            name,
        )

        normalized_dimensions[name] = {
            "score": dimension["score"],
            "confidence": dimension["confidence"],
            "reasoning": dimension["reasoning"],
            "evidence": evidence,
        }

    normalized = {
        "scoring_stage": payload["scoring_stage"],
        "dimensions": normalized_dimensions,
        "reasoning": payload["reasoning"],
        "model_name": response.model_name,
        "scoring_engine_version": (
            response.scoring_engine_version
        ),
    }

    try:

        assessment = ScoringAssessment.model_validate(
            normalized
        )

    except ValidationError:

        raise ScoringAIResponseError(
            "AI response violates scoring contracts."
        ) from None

    normalized = assessment.model_dump()

    removed_dimensions = []

    for name in SCORING_DIMENSIONS:

        dimension = normalized["dimensions"][name]

        if dimension["score"] is None:

            dimension["evidence"] = []

            continue

        if not has_required_evidence(
            name,
            normalized_dimensions[name]["evidence"],
        ):

            normalized["dimensions"][name] = {
                "score": None,
                "confidence": None,
                "reasoning": (
                    "Assessment unavailable: required "
                    "supporting evidence was not supplied "
                    "or cited."
                ),
                "evidence": [],
            }

            removed_dimensions.append(name)

    if removed_dimensions:

        normalized["reasoning"] = (
            "Assessment validated with unsupported "
            "scores removed: "
            + ", ".join(removed_dimensions)
            + ". See individual dimension reasoning "
            "for the remaining assessments."
        )

    try:

        return ScoringAssessment.model_validate(
            normalized
        )

    except ValidationError:

        raise ScoringAIResponseError(
            "Normalized assessment violates scoring contracts."
        ) from None
