from dataclasses import dataclass
from math import isfinite

from app.services.scoring_contracts import ScoringEvidence


VALID_QUALITY_STATUSES = {
    "passed",
    "passed_with_warnings",
    "failed",
}


class RenderedEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class RenderedEvidenceResult:

    quality_status: str

    duration_seconds: float | None

    audio_duration_seconds: float | None

    total_checks: int

    passed_checks: int

    failed_checks: int

    warning_checks: int

    failed_check_names: tuple[str, ...]

    warning_check_names: tuple[str, ...]

    evidence: tuple[ScoringEvidence, ...]

    @property
    def quality_accepted(self):

        return self.quality_status in {
            "passed",
            "passed_with_warnings",
        }

    @property
    def available_sources(self):

        return tuple(dict.fromkeys(
            item.source.value
            for item in self.evidence
        ))

    def to_dict(self):

        return {
            "quality_status": self.quality_status,
            "quality_accepted": self.quality_accepted,
            "duration_seconds": self.duration_seconds,
            "audio_duration_seconds": (
                self.audio_duration_seconds
            ),
            "total_checks": self.total_checks,
            "passed_checks": self.passed_checks,
            "failed_checks": self.failed_checks,
            "warning_checks": self.warning_checks,
            "failed_check_names": list(
                self.failed_check_names
            ),
            "warning_check_names": list(
                self.warning_check_names
            ),
            "available_sources": list(
                self.available_sources
            ),
            "evidence": [
                item.model_dump(mode="json")
                for item in self.evidence
            ],
        }


def validate_object(value, field_name):

    if not isinstance(value, dict):

        raise RenderedEvidenceError(
            f"{field_name} must be an object."
        )

    return value


def validate_number(
    value,
    field_name,
    *,
    minimum=0,
):

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
    ):

        raise RenderedEvidenceError(
            f"{field_name} must be numeric."
        )

    try:

        value = float(value)

    except (OverflowError, ValueError):

        raise RenderedEvidenceError(
            f"{field_name} is invalid."
        ) from None

    if not isfinite(value) or value < minimum:

        raise RenderedEvidenceError(
            f"{field_name} is outside valid limits."
        )

    return value


def validate_count(value, field_name):

    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
    ):

        raise RenderedEvidenceError(
            f"{field_name} must be a non-negative integer."
        )

    return value


def validate_duration(value, field_name):

    if value is None:

        return None

    duration = validate_number(
        value,
        field_name,
    )

    if duration <= 0:

        raise RenderedEvidenceError(
            f"{field_name} must be positive."
        )

    return duration


def validate_quality_status(value):

    if (
        not isinstance(value, str)
        or value not in VALID_QUALITY_STATUSES
    ):

        raise RenderedEvidenceError(
            "Invalid quality control status."
        )

    return value


def validate_checks(report):

    checks = report.get("checks")

    if not isinstance(checks, list) or not checks:

        raise RenderedEvidenceError(
            "Quality report requires individual checks."
        )

    passed = 0

    failures = []

    warnings = []

    seen = set()

    for index, check in enumerate(checks):

        validate_object(
            check,
            f"checks[{index}]",
        )

        name = check.get("name")

        if (
            not isinstance(name, str)
            or not name
            or len(name) > 100
            or not name.isascii()
            or not name.replace("_", "").isalnum()
        ):

            raise RenderedEvidenceError(
                "Invalid quality check name."
            )

        if name in seen:

            raise RenderedEvidenceError(
                "Duplicate quality check name."
            )

        seen.add(name)

        result = check.get("passed")

        if not isinstance(result, bool):

            raise RenderedEvidenceError(
                "Quality check result must be boolean."
            )

        severity = check.get("severity")

        if severity not in ("error", "warning"):

            raise RenderedEvidenceError(
                "Invalid quality check severity."
            )

        if result:

            passed += 1

        elif severity == "error":

            failures.append(name)

        else:

            warnings.append(name)

    return {
        "total_checks": len(checks),
        "passed_checks": passed,
        "failed_checks": len(failures),
        "warning_checks": len(warnings),
        "failed_check_names": tuple(failures),
        "warning_check_names": tuple(warnings),
    }


def verify_summary(report, calculated):

    summary = validate_object(
        report.get("summary", {}),
        "summary",
    )

    # Some existing early-failure reports omit the summary.
    # Derive counts from individual checks in that case.
    if not summary:

        return

    for field in (
        "total_checks",
        "passed_checks",
        "failed_checks",
        "warning_checks",
    ):

        value = validate_count(
            summary.get(field),
            f"summary.{field}",
        )

        if value != calculated[field]:

            raise RenderedEvidenceError(
                f"Quality summary mismatch: {field}."
            )


def verify_status(status, calculated):

    if calculated["failed_checks"]:

        expected = "failed"

    elif calculated["warning_checks"]:

        expected = "passed_with_warnings"

    else:

        expected = "passed"

    if status != expected:

        raise RenderedEvidenceError(
            "Quality status conflicts with check results."
        )


def validate_measurement(
    analysis,
    field_name,
    duration=None,
):

    if field_name not in analysis:

        raise RenderedEvidenceError(
            f"Missing measurement: {field_name}."
        )

    value = validate_number(
        analysis[field_name],
        field_name,
    )

    # Small tolerance for media timestamp rounding.
    if duration is not None and value > duration + 0.1:

        raise RenderedEvidenceError(
            f"{field_name} exceeds media duration."
        )

    return value


def validate_event_count(analysis, field_name):

    events = analysis.get(field_name)

    if not isinstance(events, list):

        raise RenderedEvidenceError(
            f"{field_name} must be a list."
        )

    return len(events)


def extract_rendered_evidence(
    quality_report: dict,
    *,
    expected_quality_status: str | None = None,
) -> RenderedEvidenceResult:

    report = validate_object(
        quality_report,
        "quality_report",
    )

    status = validate_quality_status(
        report.get("status")
    )

    if expected_quality_status is not None:

        expected_quality_status = (
            validate_quality_status(
                expected_quality_status
            )
        )

        if status != expected_quality_status:

            raise RenderedEvidenceError(
                "Stored and reported quality status differ."
            )

    calculated = validate_checks(report)

    verify_summary(report, calculated)

    verify_status(status, calculated)

    media = validate_object(
        report.get("media", {}),
        "media",
    )

    duration = validate_duration(
        media.get("duration_seconds"),
        "media.duration_seconds",
    )

    audio_duration = validate_duration(
        media.get("audio_duration_seconds"),
        "media.audio_duration_seconds",
    )

    evidence = []

    # Only use explicitly selected fields.
    # Never forward raw paths, messages or exception details.

    quality_description = (
        f"Rendered clip quality control status: {status}. "
        f"Total checks: {calculated['total_checks']}. "
        f"Passed checks: {calculated['passed_checks']}. "
        f"Failed error checks: {calculated['failed_checks']}. "
        f"Warning checks: {calculated['warning_checks']}. "
        "Technical quality control does not establish "
        "audience engagement or publishing rights."
    )

    evidence.append(
        ScoringEvidence(
            source="quality_control",
            description=quality_description,
            reference="rendered:quality_control",
        )
    )

    visual = validate_object(
        report.get("visual_analysis", {}),
        "visual_analysis",
    )

    if visual:

        longest_black = validate_measurement(
            visual,
            "longest_black_seconds",
            duration,
        )

        longest_freeze = validate_measurement(
            visual,
            "longest_freeze_seconds",
            duration,
        )

        black_count = validate_event_count(
            visual,
            "black_events",
        )

        freeze_count = validate_event_count(
            visual,
            "freeze_events",
        )

        evidence.append(
            ScoringEvidence(
                source="visual_analysis",
                description=(
                    "Whole-clip technical visual analysis. "
                    f"Detected black events: {black_count}. "
                    f"Longest detected black interval: "
                    f"{longest_black:.3f} seconds. "
                    f"Detected freeze events: {freeze_count}. "
                    f"Longest detected freeze interval: "
                    f"{longest_freeze:.3f} seconds. "
                    "These are technical anomaly measurements, "
                    "not semantic visual observations or "
                    "opening-specific evidence."
                ),
                reference="rendered:visual_analysis",
            )
        )

    audio = validate_object(
        report.get("audio_analysis", {}),
        "audio_analysis",
    )

    if audio:

        longest_silence = validate_measurement(
            audio,
            "longest_silence_seconds",
            audio_duration or duration,
        )

        silence_count = validate_event_count(
            audio,
            "silence_events",
        )

        evidence.append(
            ScoringEvidence(
                source="audio_analysis",
                description=(
                    "Whole-clip technical audio analysis. "
                    f"Detected silence events: {silence_count}. "
                    f"Longest detected silence interval: "
                    f"{longest_silence:.3f} seconds. "
                    "These measurements do not establish "
                    "speech intelligibility, emotional tone "
                    "or opening-specific audio quality."
                ),
                reference="rendered:audio_analysis",
            )
        )

    if duration is not None:

        description = (
            f"Rendered video duration: "
            f"{duration:.3f} seconds."
        )

        if audio_duration is not None:

            description += (
                f" Audio duration: "
                f"{audio_duration:.3f} seconds."
                f" Absolute duration difference: "
                f"{abs(duration - audio_duration):.3f} seconds."
                " Duration alignment does not prove "
                "perceptual lip synchronization."
            )

        evidence.append(
            ScoringEvidence(
                source="content_metadata",
                description=description,
                reference="rendered:media",
            )
        )

    return RenderedEvidenceResult(
        quality_status=status,
        duration_seconds=duration,
        audio_duration_seconds=audio_duration,
        total_checks=calculated["total_checks"],
        passed_checks=calculated["passed_checks"],
        failed_checks=calculated["failed_checks"],
        warning_checks=calculated["warning_checks"],
        failed_check_names=calculated["failed_check_names"],
        warning_check_names=calculated["warning_check_names"],
        evidence=tuple(evidence),
    )
