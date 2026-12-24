from dataclasses import dataclass
from math import isfinite, fsum

from app.services.scoring_contracts import (
    ScoringEvidence,
)


OPENING_WINDOW_SECONDS = 5.0

MAX_TRANSCRIPT_CHARACTERS = 100000

MAX_EVIDENCE_CHARACTERS = 4000


class TranscriptEvidenceError(ValueError):
    pass


@dataclass(frozen=True)
class TimestampedWord:

    text: str

    source_start: float
    source_end: float

    relative_start: float
    relative_end: float

    def to_dict(self):

        return {
            "text": self.text,
            "source_start": self.source_start,
            "source_end": self.source_end,
            "relative_start": self.relative_start,
            "relative_end": self.relative_end,
        }


@dataclass(frozen=True)
class TranscriptEvidenceResult:

    start_seconds: float
    end_seconds: float
    duration_seconds: float

    transcript: str
    opening_transcript: str

    opening_duration_seconds: float

    words: tuple[TimestampedWord, ...]

    opening_words: tuple[TimestampedWord, ...]

    speech_seconds: float
    speech_coverage: float

    boundary_words_excluded: int

    evidence: tuple[ScoringEvidence, ...]

    @property
    def word_count(self):

        return len(self.words)

    @property
    def opening_word_count(self):

        return len(self.opening_words)

    @property
    def has_transcript(self):

        return bool(self.transcript)

    @property
    def has_opening_evidence(self):

        return bool(self.opening_transcript)

    def to_dict(self):

        return {
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
            "duration_seconds": self.duration_seconds,
            "transcript": self.transcript,
            "opening_transcript": (
                self.opening_transcript
            ),
            "opening_duration_seconds": (
                self.opening_duration_seconds
            ),
            "word_count": self.word_count,
            "opening_word_count": (
                self.opening_word_count
            ),
            "speech_seconds": self.speech_seconds,
            "speech_coverage": self.speech_coverage,
            "boundary_words_excluded": (
                self.boundary_words_excluded
            ),
            "has_transcript": self.has_transcript,
            "has_opening_evidence": (
                self.has_opening_evidence
            ),
            "words": [
                word.to_dict()
                for word in self.words
            ],
            "opening_words": [
                word.to_dict()
                for word in self.opening_words
            ],
            "evidence": [
                item.model_dump(mode="json")
                for item in self.evidence
            ],
        }


def validate_timestamp(
    value,
    field_name: str,
) -> float:

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
    ):

        raise TranscriptEvidenceError(
            f"{field_name} must be numeric."
        )

    try:

        value = float(value)

    except (OverflowError, ValueError):

        raise TranscriptEvidenceError(
            f"{field_name} is invalid."
        ) from None

    if not isfinite(value) or value < 0:

        raise TranscriptEvidenceError(
            f"{field_name} must be finite "
            "and non-negative."
        )

    return value


def normalize_words(
    transcript_payload: dict,
) -> list[dict]:

    if not isinstance(transcript_payload, dict):

        raise TranscriptEvidenceError(
            "Transcript payload must be an object."
        )

    records = transcript_payload.get("words", [])

    if not isinstance(records, list):

        raise TranscriptEvidenceError(
            "Transcript words must be a list."
        )

    normalized = []

    for index, record in enumerate(records):

        if not isinstance(record, dict):

            raise TranscriptEvidenceError(
                f"Invalid word record at index {index}."
            )

        start = validate_timestamp(
            record.get("start"),
            f"words[{index}].start",
        )

        end = validate_timestamp(
            record.get("end"),
            f"words[{index}].end",
        )

        if end < start:

            raise TranscriptEvidenceError(
                f"Invalid word interval at index {index}."
            )

        text = record.get("text")

        if not isinstance(text, str):

            raise TranscriptEvidenceError(
                f"Invalid word text at index {index}."
            )

        text = text.strip()

        if not text:

            continue

        normalized.append({
            "start": start,
            "end": end,
            "text": text,
        })

    normalized.sort(
        key=lambda item: (
            item["start"],
            item["end"],
        )
    )

    return normalized


def calculate_speech_seconds(
    intervals: list[tuple[float, float]],
) -> float:

    if not intervals:

        return 0.0

    intervals = sorted(intervals)

    merged = []

    current_start, current_end = intervals[0]

    for start, end in intervals[1:]:

        if start <= current_end:

            current_end = max(
                current_end,
                end,
            )

        else:

            merged.append((
                current_start,
                current_end,
            ))

            current_start = start
            current_end = end

    merged.append((
        current_start,
        current_end,
    ))

    return fsum(
        end - start
        for start, end in merged
    )


def extract_transcript_evidence(
    transcript_payload: dict,
    start_seconds: float,
    end_seconds: float,
) -> TranscriptEvidenceResult:

    start_seconds = validate_timestamp(
        start_seconds,
        "candidate.start",
    )

    end_seconds = validate_timestamp(
        end_seconds,
        "candidate.end",
    )

    if end_seconds <= start_seconds:

        raise TranscriptEvidenceError(
            "Candidate end must be greater than start."
        )

    words = normalize_words(
        transcript_payload
    )

    source_duration = transcript_payload.get(
        "duration_seconds"
    )

    if source_duration is not None:

        source_duration = validate_timestamp(
            source_duration,
            "transcript.duration_seconds",
        )

        if end_seconds > source_duration:

            raise TranscriptEvidenceError(
                "Candidate extends beyond source duration."
            )

        if any(
            word["end"] > source_duration
            for word in words
        ):

            raise TranscriptEvidenceError(
                "Word timestamps exceed source duration."
            )

    duration = end_seconds - start_seconds

    opening_duration = min(
        duration,
        OPENING_WINDOW_SECONDS,
    )

    opening_end = min(
        end_seconds,
        start_seconds + OPENING_WINDOW_SECONDS,
    )

    selected_words = []

    opening_words = []

    speech_intervals = []

    boundary_words_excluded = 0

    for word in words:

        word_start = word["start"]
        word_end = word["end"]

        if (
            word_end <= start_seconds
            or word_start >= end_seconds
        ):

            continue

        if word_end == word_start:

            continue

        overlap_start = max(
            word_start,
            start_seconds,
        )

        overlap_end = min(
            word_end,
            end_seconds,
        )

        speech_intervals.append((
            overlap_start,
            overlap_end,
        ))

        if (
            word_start < start_seconds
            or word_end > end_seconds
        ):

            boundary_words_excluded += 1

            continue

        timestamped_word = TimestampedWord(
            text=word["text"],
            source_start=word_start,
            source_end=word_end,
            relative_start=(
                word_start - start_seconds
            ),
            relative_end=(
                word_end - start_seconds
            ),
        )

        selected_words.append(
            timestamped_word
        )

        if word_end <= opening_end:

            opening_words.append(
                timestamped_word
            )

    transcript = " ".join(
        word.text
        for word in selected_words
    )

    opening_transcript = " ".join(
        word.text
        for word in opening_words
    )

    if len(transcript) > MAX_TRANSCRIPT_CHARACTERS:

        raise TranscriptEvidenceError(
            "Candidate transcript exceeds scoring limits."
        )

    speech_seconds = min(
        duration,
        calculate_speech_seconds(
            speech_intervals
        ),
    )

    speech_coverage = (
        speech_seconds / duration
    ) * 100.0

    evidence = []

    if opening_transcript:

        description = (
            f"Timestamped spoken content within the first "
            f"{opening_duration:.2f} seconds of the candidate. "
            f"Source interval: {start_seconds:.3f} "
            f"to {opening_end:.3f} seconds. "
            f"Transcript: {opening_transcript}"
        )

        if len(description) > MAX_EVIDENCE_CHARACTERS:

            raise TranscriptEvidenceError(
                "Opening transcript exceeds evidence limits."
            )

        evidence.append(
            ScoringEvidence(
                source="transcript",
                description=description,
                reference=(
                    f"opening:{start_seconds:.3f}"
                    f"-{opening_end:.3f}"
                ),
            )
        )

    if selected_words:

        evidence.append(
            ScoringEvidence(
                source="transcript",
                description=(
                    "Candidate transcript timing statistics. "
                    f"Duration: {duration:.3f} seconds. "
                    f"Fully contained words: "
                    f"{len(selected_words)}. "
                    f"Estimated timestamped speech duration: "
                    f"{speech_seconds:.3f} seconds. "
                    f"Estimated speech coverage: "
                    f"{speech_coverage:.2f} percent. "
                    f"Boundary-crossing words excluded "
                    f"from text: {boundary_words_excluded}. "
                    "These are transcript-derived timing "
                    "statistics, not measured viewer retention."
                ),
                reference=(
                    f"transcript_timing:{start_seconds:.3f}"
                    f"-{end_seconds:.3f}"
                ),
            )
        )

    return TranscriptEvidenceResult(
        start_seconds=start_seconds,
        end_seconds=end_seconds,
        duration_seconds=duration,
        transcript=transcript,
        opening_transcript=opening_transcript,
        opening_duration_seconds=opening_duration,
        words=tuple(selected_words),
        opening_words=tuple(opening_words),
        speech_seconds=speech_seconds,
        speech_coverage=speech_coverage,
        boundary_words_excluded=(
            boundary_words_excluded
        ),
        evidence=tuple(evidence),
    )
