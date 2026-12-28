import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from app.services.local_inference import VISION, local_client, local_enabled, local_json_chat


BACKEND_DIR = Path(__file__).resolve().parents[2]


def load_scoring_environment():
    load_dotenv(
        dotenv_path=BACKEND_DIR / ".env",
        override=False,
    )

from openai import (
    OpenAI,
    OpenAIError,
    APITimeoutError,
    APIConnectionError,
    RateLimitError,
    AuthenticationError,
    APIStatusError,
)

from app.services.scoring_contracts import ScoringInput

from app.services.scoring_prompt import (
    SCORING_PROMPT_VERSION,
    build_scoring_messages,
)


LOCAL_ONLY = object()

DEFAULT_SCORING_MODEL = "gpt-4.1-mini"

SCORING_ENGINE_VERSION = "1.0"

REQUEST_TIMEOUT_SECONDS = 90

MAX_OUTPUT_TOKENS = 8000

MAX_RESPONSE_CHARACTERS = 100000

MAX_REQUEST_CHARACTERS = 120000


class ScoringAIError(RuntimeError):
    pass


class ScoringAIConfigurationError(ScoringAIError):
    pass


class ScoringAIRetryableError(ScoringAIError):
    pass


class ScoringAIResponseError(ScoringAIError):
    pass


@dataclass(frozen=True)
class RawScoringResponse:

    content: str

    requested_model: str

    model_name: str

    prompt_version: str

    scoring_engine_version: str

    response_id: str | None = None

    input_tokens: int | None = None

    output_tokens: int | None = None

    total_tokens: int | None = None


def get_scoring_model() -> str:

    load_scoring_environment()
    if local_enabled():
        return VISION

    return (
        os.getenv("OPENAI_SCORING_MODEL", "").strip()
        or os.getenv("OPENAI_MODEL", "").strip()
        or DEFAULT_SCORING_MODEL
    )


def get_scoring_client() -> OpenAI:

    load_scoring_environment()
    if local_enabled():
        return local_client()

    api_key = os.getenv(
        "OPENAI_API_KEY", ""
    ).strip()

    if not api_key:

        raise ScoringAIConfigurationError(
            "OPENAI_API_KEY is not configured."
        )

    return OpenAI(
        api_key=api_key,
        timeout=REQUEST_TIMEOUT_SECONDS,
        max_retries=0,
    )


def request_ai_assessment(
    scoring_input: ScoringInput,
    *,
    client=None,
    model: str | None = None,
) -> RawScoringResponse:
    """
    Request an untrusted AI scoring response.

    The returned content must pass independent
    response and evidence validation before use.
    """

    messages = build_scoring_messages(
        scoring_input
    )

    request_size = sum(
        len(message["content"])
        for message in messages
    )

    if request_size > MAX_REQUEST_CHARACTERS:

        raise ScoringAIConfigurationError(
            "Scoring request exceeds the input limit."
        )

    selected_model = (
        model.strip()
        if model is not None
        else get_scoring_model()
    )

    if not selected_model:

        raise ScoringAIConfigurationError(
            "Scoring model cannot be empty."
        )

    if client is LOCAL_ONLY or (client is None and local_enabled()):
        try:
            local_res = local_json_chat(
                messages,
                model=selected_model,
                temperature=0.2,
                timeout=REQUEST_TIMEOUT_SECONDS,
                num_predict=MAX_OUTPUT_TOKENS,
            )
        except Exception as exc:
            raise ScoringAIRetryableError(
                f"Local Ollama scoring request failed: {exc}"
            ) from None
        content = local_res["content"]
        if len(content) > MAX_RESPONSE_CHARACTERS:
            raise ScoringAIResponseError(
                "Local scoring response exceeded the maximum allowed size."
            )
        in_tok = local_res.get("prompt_eval_count")
        out_tok = local_res.get("eval_count")
        tot_tok = (in_tok + out_tok) if isinstance(in_tok, int) and isinstance(out_tok, int) else None
        return RawScoringResponse(
            content=content,
            requested_model=selected_model,
            model_name=local_res["model"],
            prompt_version=SCORING_PROMPT_VERSION,
            scoring_engine_version=SCORING_ENGINE_VERSION,
            response_id=None,
            input_tokens=in_tok if isinstance(in_tok, int) else None,
            output_tokens=out_tok if isinstance(out_tok, int) else None,
            total_tokens=tot_tok,
        )

    if client is None:

        client = get_scoring_client()

    try:
        response = client.chat.completions.create(
            model=selected_model,
            messages=messages,
            response_format={
                "type": "json_object",
            },
            max_completion_tokens=MAX_OUTPUT_TOKENS,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    except AuthenticationError:

        raise ScoringAIConfigurationError(
            "OpenAI authentication failed."
        ) from None

    except (
        APITimeoutError,
        APIConnectionError,
        RateLimitError,
    ):

        raise ScoringAIRetryableError(
            "OpenAI scoring service temporarily unavailable."
        ) from None

    except APIStatusError as exc:

        if exc.status_code in {408, 409, 429} or (
            exc.status_code >= 500
        ):

            raise ScoringAIRetryableError(
                "OpenAI scoring request temporarily failed."
            ) from None

        raise ScoringAIError(
            f"OpenAI scoring request failed "
            f"with status {exc.status_code}."
        ) from None

    except OpenAIError:

        raise ScoringAIError(
            "OpenAI scoring request failed."
        ) from None

    choices = getattr(
        response, "choices", None
    )

    if not choices:

        raise ScoringAIResponseError(
            "OpenAI returned no scoring choices."
        )

    choice = choices[0]

    message = choice.message

    if getattr(message, "refusal", None):

        raise ScoringAIResponseError(
            "OpenAI declined the scoring request."
        )

    if choice.finish_reason != "stop":

        raise ScoringAIResponseError(
            "OpenAI scoring response was incomplete."
        )

    content = getattr(
        message, "content", None
    )

    if not isinstance(content, str):

        raise ScoringAIResponseError(
            "OpenAI returned invalid scoring content."
        )

    content = content.strip()

    if not content:

        raise ScoringAIResponseError(
            "OpenAI returned an empty scoring response."
        )

    if len(content) > MAX_RESPONSE_CHARACTERS:

        raise ScoringAIResponseError(
            "OpenAI scoring response exceeds the size limit."
        )

    usage = getattr(
        response, "usage", None
    )

    return RawScoringResponse(
        content=content,
        requested_model=selected_model,
        model_name=(
            getattr(response, "model", None)
            or selected_model
        ),
        prompt_version=SCORING_PROMPT_VERSION,
        scoring_engine_version=SCORING_ENGINE_VERSION,
        response_id=getattr(response, "id", None),
        input_tokens=getattr(
            usage, "prompt_tokens", None
        ),
        output_tokens=getattr(
            usage, "completion_tokens", None
        ),
        total_tokens=getattr(
            usage, "total_tokens", None
        ),
    )
