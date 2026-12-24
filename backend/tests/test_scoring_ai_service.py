import json
import os
import unittest

from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from openai import (
    APITimeoutError,
    APIConnectionError,
    AuthenticationError,
    RateLimitError,
    APIStatusError,
    OpenAIError,
)

from app.services.scoring_contracts import ScoringInput

from app.services.scoring_ai_service import (
    DEFAULT_SCORING_MODEL,
    MAX_RESPONSE_CHARACTERS,
    MAX_OUTPUT_TOKENS,
    REQUEST_TIMEOUT_SECONDS,
    RawScoringResponse,
    ScoringAIError,
    ScoringAIConfigurationError,
    ScoringAIRetryableError,
    ScoringAIResponseError,
    get_scoring_model,
    get_scoring_client,
    request_ai_assessment,
)


class ScoringAIServiceTests(unittest.TestCase):

    def setUp(self):

        environment_patcher = patch(
            "app.services.scoring_ai_service."
            "load_scoring_environment"
        )

        environment_patcher.start()

        self.addCleanup(environment_patcher.stop)

        self.scoring_input = ScoringInput(
            workspace_id="test-workspace",
            source_candidate_id="test-candidate",
            scoring_stage="preliminary",
            title="Synthetic gaming clip",
            transcript="Example transcript.",
            start_seconds=10,
            end_seconds=55,
        )

        self.client = Mock()

        self.create = (
            self.client.chat.completions.create
        )

        self.create.return_value = (
            self.make_response()
        )

    def make_response(
        self,
        content='{"example": true}',
        finish_reason="stop",
        refusal=None,
        usage=True,
    ):

        return SimpleNamespace(
            id="test-response",
            model="test-model-version",
            choices=[
                SimpleNamespace(
                    finish_reason=finish_reason,
                    message=SimpleNamespace(
                        content=content,
                        refusal=refusal,
                    ),
                )
            ],
            usage=(
                SimpleNamespace(
                    prompt_tokens=1000,
                    completion_tokens=500,
                    total_tokens=1500,
                )
                if usage else None
            ),
        )

    def request(self, **changes):

        options = {
            "client": self.client,
            "model": "test-model",
        }

        options.update(changes)

        return request_ai_assessment(
            self.scoring_input,
            **options,
        )

    def make_http_error(
        self,
        error_class,
        status_code,
    ):

        request = httpx.Request(
            "POST",
            "https://api.openai.com/v1/chat/completions",
        )

        response = httpx.Response(
            status_code,
            request=request,
        )

        return error_class(
            "Synthetic API error.",
            response=response,
            body=None,
        )

    def test_default_model(self):

        with patch.dict(os.environ, {}, clear=True):

            self.assertEqual(
                get_scoring_model(),
                DEFAULT_SCORING_MODEL,
            )

    def test_existing_model_configuration(self):

        with patch.dict(
            os.environ,
            {"OPENAI_MODEL": "existing-model"},
            clear=True,
        ):

            self.assertEqual(
                get_scoring_model(),
                "existing-model",
            )

    def test_scoring_model_override(self):

        with patch.dict(
            os.environ,
            {
                "OPENAI_MODEL": "existing-model",
                "OPENAI_SCORING_MODEL": "scoring-model",
            },
            clear=True,
        ):

            self.assertEqual(
                get_scoring_model(),
                "scoring-model",
            )

    def test_blank_model_configuration(self):

        with patch.dict(
            os.environ,
            {
                "OPENAI_MODEL": "existing-model",
                "OPENAI_SCORING_MODEL": "   ",
            },
            clear=True,
        ):

            self.assertEqual(
                get_scoring_model(),
                "existing-model",
            )

    def test_missing_api_key(self):

        with patch.dict(os.environ, {}, clear=True):

            with self.assertRaises(
                ScoringAIConfigurationError
            ):

                get_scoring_client()

    def test_client_configuration(self):

        with patch.dict(
            os.environ,
            {"OPENAI_API_KEY": "synthetic-key"},
            clear=True,
        ):

            with patch(
                "app.services.scoring_ai_service.OpenAI"
            ) as factory:

                get_scoring_client()

                factory.assert_called_once_with(
                    api_key="synthetic-key",
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    max_retries=0,
                )

    def test_successful_request(self):

        result = self.request()

        self.assertIsInstance(
            result,
            RawScoringResponse,
        )

        self.assertEqual(
            result.content,
            '{"example": true}',
        )

    def test_request_parameters(self):

        self.request()

        arguments = self.create.call_args.kwargs

        self.assertEqual(
            arguments["model"],
            "test-model",
        )

        self.assertEqual(
            arguments["response_format"],
            {"type": "json_object"},
        )

        self.assertEqual(
            arguments["max_completion_tokens"],
            MAX_OUTPUT_TOKENS,
        )

        self.assertEqual(
            arguments["timeout"],
            REQUEST_TIMEOUT_SECONDS,
        )

    def test_prompt_messages_sent(self):

        self.request()

        messages = (
            self.create.call_args.kwargs["messages"]
        )

        self.assertEqual(
            [message["role"] for message in messages],
            ["system", "user"],
        )

        payload = json.loads(
            messages[1]["content"]
        )

        self.assertEqual(
            payload["scoring_stage"],
            "preliminary",
        )

    def test_requested_and_actual_model(self):

        result = self.request()

        self.assertEqual(
            result.requested_model,
            "test-model",
        )

        self.assertEqual(
            result.model_name,
            "test-model-version",
        )

    def test_usage_tracking(self):

        result = self.request()

        self.assertEqual(
            result.input_tokens,
            1000,
        )

        self.assertEqual(
            result.output_tokens,
            500,
        )

        self.assertEqual(
            result.total_tokens,
            1500,
        )

    def test_missing_usage_allowed(self):

        self.create.return_value = (
            self.make_response(usage=False)
        )

        result = self.request()

        self.assertIsNone(result.input_tokens)
        self.assertIsNone(result.output_tokens)
        self.assertIsNone(result.total_tokens)

    def test_response_metadata(self):

        result = self.request()

        self.assertEqual(
            result.response_id,
            "test-response",
        )

        self.assertEqual(
            result.prompt_version,
            "1.2",
        )

        self.assertEqual(
            result.scoring_engine_version,
            "1.0",
        )

    def test_empty_choices_rejected(self):

        self.create.return_value.choices = []

        with self.assertRaises(
            ScoringAIResponseError
        ):

            self.request()

    def test_empty_content_rejected(self):

        for content in ["", "   ", None]:

            with self.subTest(content=content):

                self.create.return_value = (
                    self.make_response(
                        content=content
                    )
                )

                with self.assertRaises(
                    ScoringAIResponseError
                ):

                    self.request()

    def test_truncated_response_rejected(self):

        self.create.return_value = (
            self.make_response(
                finish_reason="length"
            )
        )

        with self.assertRaises(
            ScoringAIResponseError
        ):

            self.request()

    def test_filtered_response_rejected(self):

        self.create.return_value = (
            self.make_response(
                finish_reason="content_filter"
            )
        )

        with self.assertRaises(
            ScoringAIResponseError
        ):

            self.request()

    def test_refusal_rejected(self):

        self.create.return_value = (
            self.make_response(
                refusal="Synthetic refusal."
            )
        )

        with self.assertRaises(
            ScoringAIResponseError
        ):

            self.request()

    def test_oversized_response_rejected(self):

        self.create.return_value = (
            self.make_response(
                content="x" * (
                    MAX_RESPONSE_CHARACTERS + 1
                )
            )
        )

        with self.assertRaises(
            ScoringAIResponseError
        ):

            self.request()

    def test_oversized_request_rejected(self):

        with patch(
            "app.services.scoring_ai_service."
            "MAX_REQUEST_CHARACTERS",
            10,
        ):

            with self.assertRaises(
                ScoringAIConfigurationError
            ):

                self.request()

        self.create.assert_not_called()

    def test_blank_explicit_model_rejected(self):

        with self.assertRaises(
            ScoringAIConfigurationError
        ):

            self.request(model="   ")

        self.create.assert_not_called()

    def test_timeout_retryable(self):

        self.create.side_effect = APITimeoutError(
            request=httpx.Request(
                "POST",
                "https://api.openai.com",
            )
        )

        with self.assertRaises(
            ScoringAIRetryableError
        ):

            self.request()

    def test_connection_error_retryable(self):

        self.create.side_effect = APIConnectionError(
            request=httpx.Request(
                "POST",
                "https://api.openai.com",
            )
        )

        with self.assertRaises(
            ScoringAIRetryableError
        ):

            self.request()

    def test_rate_limit_retryable(self):

        self.create.side_effect = (
            self.make_http_error(
                RateLimitError,
                429,
            )
        )

        with self.assertRaises(
            ScoringAIRetryableError
        ):

            self.request()

    def test_server_error_retryable(self):

        self.create.side_effect = (
            self.make_http_error(
                APIStatusError,
                503,
            )
        )

        with self.assertRaises(
            ScoringAIRetryableError
        ):

            self.request()

    def test_authentication_failure(self):

        self.create.side_effect = (
            self.make_http_error(
                AuthenticationError,
                401,
            )
        )

        with self.assertRaises(
            ScoringAIConfigurationError
        ):

            self.request()

    def test_permanent_request_failure(self):

        self.create.side_effect = (
            self.make_http_error(
                APIStatusError,
                400,
            )
        )

        with self.assertRaises(
            ScoringAIError
        ) as result:

            self.request()

        self.assertNotIsInstance(
            result.exception,
            ScoringAIRetryableError,
        )

    def test_generic_error_sanitized(self):

        self.create.side_effect = OpenAIError(
            "Sensitive synthetic error details."
        )

        with self.assertRaises(
            ScoringAIError
        ) as result:

            self.request()

        self.assertNotIn(
            "Sensitive",
            str(result.exception),
        )

    def test_no_automatic_retry(self):

        self.create.side_effect = APITimeoutError(
            request=httpx.Request(
                "POST",
                "https://api.openai.com",
            )
        )

        with self.assertRaises(
            ScoringAIRetryableError
        ):

            self.request()

        self.create.assert_called_once()

    def test_raw_response_not_trusted(self):

        self.create.return_value = (
            self.make_response(
                content="Invalid JSON"
            )
        )

        result = self.request()

        self.assertEqual(
            result.content,
            "Invalid JSON",
        )

        self.assertFalse(
            hasattr(result, "eligibility_status")
        )

    def test_input_not_mutated(self):

        original = self.scoring_input.model_dump()

        self.request()

        self.assertEqual(
            self.scoring_input.model_dump(),
            original,
        )


if __name__ == "__main__":

    unittest.main()
