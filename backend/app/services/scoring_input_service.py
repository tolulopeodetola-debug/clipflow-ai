from dataclasses import dataclass

from pydantic import ValidationError

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringStage,
)

from app.services.scoring_transcript_evidence import (
    TranscriptEvidenceResult,
    TranscriptEvidenceError,
    extract_transcript_evidence,
)

from app.services.scoring_rendered_evidence import (
    RenderedEvidenceResult,
    RenderedEvidenceError,
    extract_rendered_evidence,
)

from app.services.scoring_external_evidence import (
    ExternalEvidenceResult,
    ExternalEvidenceError,
    collect_external_evidence,
)


class ScoringInputAssemblyError(ValueError):
    pass


@dataclass(frozen=True)
class ScoringInputAssemblyResult:

    scoring_input: ScoringInput

    transcript_result: TranscriptEvidenceResult

    rendered_result: RenderedEvidenceResult | None

    external_result: ExternalEvidenceResult

    @property
    def available_sources(self):

        sources = {
            item.source.value
            for item in self.scoring_input.evidence
        }

        if self.scoring_input.transcript.strip():

            sources.add("transcript")

        return tuple(sorted(sources))

    @property
    def evidence_count(self):

        return len(self.scoring_input.evidence)

    @property
    def missing_external_dimensions(self):

        return self.external_result.missing_dimensions

    @property
    def has_opening_evidence(self):

        return (
            self.transcript_result.has_opening_evidence
        )

    def to_dict(self):

        return {
            "scoring_input": (
                self.scoring_input.model_dump(
                    mode="json"
                )
            ),
            "available_sources": list(
                self.available_sources
            ),
            "evidence_count": self.evidence_count,
            "has_opening_evidence": (
                self.has_opening_evidence
            ),
            "missing_external_dimensions": list(
                self.missing_external_dimensions
            ),
            "transcript_result": (
                self.transcript_result.to_dict()
            ),
            "rendered_result": (
                self.rendered_result.to_dict()
                if self.rendered_result is not None
                else None
            ),
            "external_result": (
                self.external_result.to_dict()
            ),
        }


def validate_source_video(
    source_video_id,
    transcript_payload,
):

    if (
        not isinstance(source_video_id, str)
        or not source_video_id.strip()
    ):

        raise ScoringInputAssemblyError(
            "Source video ID is required."
        )

    if not isinstance(transcript_payload, dict):

        raise ScoringInputAssemblyError(
            "Transcript payload must be an object."
        )

    transcript_video_id = transcript_payload.get(
        "video_id"
    )

    if transcript_video_id != source_video_id:

        raise ScoringInputAssemblyError(
            "Transcript does not belong "
            "to the source video."
        )


def validate_stage(
    scoring_stage,
    clip_asset_id,
    quality_status,
    quality_report,
):

    try:

        stage = ScoringStage(scoring_stage)

    except (ValueError, TypeError):

        raise ScoringInputAssemblyError(
            "Invalid scoring stage."
        ) from None

    if stage == ScoringStage.PRELIMINARY:

        if any(
            value is not None
            for value in (
                clip_asset_id,
                quality_status,
                quality_report,
            )
        ):

            raise ScoringInputAssemblyError(
                "Preliminary scoring cannot contain "
                "rendered clip information."
            )

    else:

        if (
            not isinstance(clip_asset_id, str)
            or not clip_asset_id.strip()
        ):

            raise ScoringInputAssemblyError(
                "Final scoring requires a clip asset ID."
            )

        if quality_status is None:

            raise ScoringInputAssemblyError(
                "Final scoring requires quality status."
            )

        if quality_report is None:

            raise ScoringInputAssemblyError(
                "Final scoring requires a quality report."
            )

    return stage


def assemble_scoring_input(
    *,
    workspace_id,
    source_video_id,
    source_candidate_id,
    scoring_stage,
    title,
    start_seconds,
    end_seconds,
    transcript_payload,
    hook=None,
    summary=None,
    niche=None,
    clip_asset_id=None,
    quality_status=None,
    quality_report=None,
    external_evidence=None,
) -> ScoringInputAssemblyResult:

    stage = validate_stage(
        scoring_stage,
        clip_asset_id,
        quality_status,
        quality_report,
    )

    validate_source_video(
        source_video_id,
        transcript_payload,
    )

    try:

        transcript_result = (
            extract_transcript_evidence(
                transcript_payload,
                start_seconds,
                end_seconds,
            )
        )

    except TranscriptEvidenceError:

        raise ScoringInputAssemblyError(
            "Transcript evidence extraction failed."
        ) from None

    try:

        external_result = collect_external_evidence(
            external_evidence
        )

    except ExternalEvidenceError:

        raise ScoringInputAssemblyError(
            "External evidence validation failed."
        ) from None

    rendered_result = None

    evidence = list(
        transcript_result.evidence
    )

    if stage == ScoringStage.FINAL:

        try:

            rendered_result = (
                extract_rendered_evidence(
                    quality_report,
                    expected_quality_status=(
                        quality_status
                    ),
                )
            )

        except RenderedEvidenceError:

            raise ScoringInputAssemblyError(
                "Rendered evidence extraction failed."
            ) from None

        evidence.extend(
            rendered_result.evidence
        )

    evidence.extend(
        external_result.evidence
    )

    identities = set()

    for item in evidence:

        identity = (
            item.source.value,
            item.reference,
        )

        if identity in identities:

            raise ScoringInputAssemblyError(
                "Duplicate assembled evidence reference."
            )

        identities.add(identity)

    try:

        scoring_input = ScoringInput(
            workspace_id=workspace_id,
            source_candidate_id=source_candidate_id,
            scoring_stage=stage,
            title=title,
            transcript=transcript_result.transcript,
            hook=hook,
            summary=summary,
            start_seconds=(
                transcript_result.start_seconds
            ),
            end_seconds=(
                transcript_result.end_seconds
            ),
            niche=niche,
            clip_asset_id=clip_asset_id,
            quality_status=quality_status,
            evidence=evidence,
        )

    except ValidationError:

        raise ScoringInputAssemblyError(
            "Assembled scoring input is invalid."
        ) from None

    return ScoringInputAssemblyResult(
        scoring_input=scoring_input,
        transcript_result=transcript_result,
        rendered_result=rendered_result,
        external_result=external_result,
    )


def assemble_preliminary_input(
    **kwargs,
) -> ScoringInputAssemblyResult:

    if "scoring_stage" in kwargs:

        raise ScoringInputAssemblyError(
            "Preliminary stage is assigned automatically."
        )

    return assemble_scoring_input(
        scoring_stage=ScoringStage.PRELIMINARY,
        **kwargs,
    )


def assemble_final_input(
    **kwargs,
) -> ScoringInputAssemblyResult:

    if "scoring_stage" in kwargs:

        raise ScoringInputAssemblyError(
            "Final stage is assigned automatically."
        )

    return assemble_scoring_input(
        scoring_stage=ScoringStage.FINAL,
        **kwargs,
    )
