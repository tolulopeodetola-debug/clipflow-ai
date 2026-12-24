from dataclasses import dataclass
from time import monotonic

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringAssessment,
    ScoringEvaluation,
    ScoringStage,
)

from app.services.scoring_config import (
    ScoringConfiguration,
    validate_scoring_configuration,
)

from app.services.scoring_ai_service import (
    request_ai_assessment,
    ScoringAIError,
    ScoringAIConfigurationError,
    ScoringAIRetryableError,
    ScoringAIResponseError,
)

from app.services.scoring_response_validator import (
    validate_ai_response,
)

from app.services.scoring_calculator import (
    WeightedScoringResult,
    calculate_weighted_scores,
)

from app.services.scoring_evaluator import (
    evaluate_scoring,
)


@dataclass(frozen=True)
class ScoringExecutionMetadata:

    requested_model: str
    actual_model: str
    prompt_version: str
    scoring_engine_version: str

    response_id: str | None

    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None

    latency_seconds: float


@dataclass(frozen=True)
class ScoringExecutionResult:

    workspace_id: str
    source_candidate_id: str
    clip_asset_id: str | None

    scoring_stage: ScoringStage

    assessment: ScoringAssessment

    weighted_scores: WeightedScoringResult

    evaluation: ScoringEvaluation

    metadata: ScoringExecutionMetadata

    configuration: ScoringConfiguration

    def to_dict(self) -> dict:

        return {
            "workspace_id": self.workspace_id,
            "source_candidate_id": (
                self.source_candidate_id
            ),
            "clip_asset_id": self.clip_asset_id,
            "scoring_stage": self.scoring_stage.value,
            "assessment": self.assessment.model_dump(
                mode="json"
            ),
            "weighted_scores": (
                self.weighted_scores.model_dump(
                    mode="json"
                )
            ),
            "evaluation": self.evaluation.model_dump(
                mode="json"
            ),
            "metadata": {
                "requested_model": (
                    self.metadata.requested_model
                ),
                "actual_model": (
                    self.metadata.actual_model
                ),
                "prompt_version": (
                    self.metadata.prompt_version
                ),
                "scoring_engine_version": (
                    self.metadata.scoring_engine_version
                ),
                "response_id": self.metadata.response_id,
                "input_tokens": self.metadata.input_tokens,
                "output_tokens": self.metadata.output_tokens,
                "total_tokens": self.metadata.total_tokens,
                "latency_seconds": (
                    self.metadata.latency_seconds
                ),
            },
            "configuration": self.configuration.to_dict(),
        }


class ScoringExecutionError(RuntimeError):

    def __init__(
        self,
        message: str,
        *,
        category: str,
        retryable: bool = False,
    ):

        super().__init__(message)

        self.category = category
        self.retryable = retryable


def execute_scoring(
    scoring_input: ScoringInput,
    configuration: ScoringConfiguration,
    *,
    client=None,
    model: str | None = None,
) -> ScoringExecutionResult:

    # Revalidate mutable input data at the execution boundary.
    scoring_input = ScoringInput.model_validate(
        scoring_input.model_dump()
    )

    # Capture an independent configuration snapshot.
    configuration = validate_scoring_configuration(
        **configuration.to_dict()
    )

    started = monotonic()

    try:

        response = request_ai_assessment(
            scoring_input,
            client=client,
            model=model,
        )

        assessment = validate_ai_response(
            scoring_input,
            response,
        )

    except ScoringAIConfigurationError:

        raise ScoringExecutionError(
            "Scoring configuration or authentication failed.",
            category="configuration",
            retryable=False,
        ) from None

    except ScoringAIRetryableError:

        raise ScoringExecutionError(
            "Scoring provider temporarily unavailable.",
            category="provider_retryable",
            retryable=True,
        ) from None

    except ScoringAIResponseError:

        raise ScoringExecutionError(
            "Scoring provider returned an invalid assessment.",
            category="invalid_response",
            retryable=False,
        ) from None

    except ScoringAIError:

        raise ScoringExecutionError(
            "Scoring provider request failed.",
            category="provider_failure",
            retryable=False,
        ) from None

    weighted_scores = calculate_weighted_scores(
        assessment,
        configuration,
    )

    evaluation = evaluate_scoring(
        scoring_input,
        assessment,
        configuration,
    )

    metadata = ScoringExecutionMetadata(
        requested_model=response.requested_model,
        actual_model=response.model_name,
        prompt_version=response.prompt_version,
        scoring_engine_version=(
            response.scoring_engine_version
        ),
        response_id=response.response_id,
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
        total_tokens=response.total_tokens,
        latency_seconds=round(
            monotonic() - started,
            4,
        ),
    )

    return ScoringExecutionResult(
        workspace_id=scoring_input.workspace_id,
        source_candidate_id=(
            scoring_input.source_candidate_id
        ),
        clip_asset_id=scoring_input.clip_asset_id,
        scoring_stage=scoring_input.scoring_stage,
        assessment=assessment,
        weighted_scores=weighted_scores,
        evaluation=evaluation,
        metadata=metadata,
        configuration=configuration,
    )


def score_preliminary(
    scoring_input: ScoringInput,
    configuration: ScoringConfiguration,
    *,
    client=None,
    model: str | None = None,
) -> ScoringExecutionResult:

    if (
        scoring_input.scoring_stage
        != ScoringStage.PRELIMINARY
    ):

        raise ScoringExecutionError(
            "Preliminary scoring requires preliminary input.",
            category="invalid_stage",
            retryable=False,
        )

    return execute_scoring_with_retries(
        scoring_input,
        configuration,
        client=client,
        model=model,
    )


def score_final(
    scoring_input: ScoringInput,
    configuration: ScoringConfiguration,
    *,
    client=None,
    model: str | None = None,
) -> ScoringExecutionResult:

    if scoring_input.scoring_stage != ScoringStage.FINAL:

        raise ScoringExecutionError(
            "Final scoring requires final input.",
            category="invalid_stage",
            retryable=False,
        )

    return execute_scoring_with_retries(
        scoring_input,
        configuration,
        client=client,
        model=model,
    )


def execute_scoring_with_retries(
    scoring_input: ScoringInput,
    configuration: ScoringConfiguration,
    *,
    client=None,
    model: str | None = None,
) -> ScoringExecutionResult:

    from app.services.scoring_retry_service import (
        retry_scoring_operation,
    )

    # Capture independent snapshots before retrying.
    scoring_input = ScoringInput.model_validate(
        scoring_input.model_dump()
    )

    configuration = validate_scoring_configuration(
        **configuration.to_dict()
    )

    return retry_scoring_operation(
        execute_scoring,
        error_type=ScoringExecutionError,
        args=(
            scoring_input,
            configuration,
        ),
        kwargs={
            "client": client,
            "model": model,
        },
    )
