import unittest

from unittest.mock import Mock, patch, call

from app.services.scoring_engine import (
    ScoringExecutionError,
)

from app.services.scoring_retry_service import (
    retry_scoring_operation,
    with_scoring_retries,
    SCORING_MAX_ATTEMPTS,
    SCORING_RETRY_DELAYS,
)


class ScoringRetryTests(unittest.TestCase):

    def setUp(self):

        self.operation = Mock()

        self.sleep_patcher = patch(
            "app.services.scoring_retry_service.time.sleep"
        )

        self.sleep = self.sleep_patcher.start()

        self.addCleanup(
            self.sleep_patcher.stop
        )

        self.logger_patcher = patch(
            "app.services.scoring_retry_service.logger"
        )

        self.logger = self.logger_patcher.start()

        self.addCleanup(
            self.logger_patcher.stop
        )

    def retryable_error(self):

        return ScoringExecutionError(
            "Temporary provider failure.",
            category="provider_retryable",
            retryable=True,
        )

    def permanent_error(self):

        return ScoringExecutionError(
            "Invalid scoring response.",
            category="invalid_response",
            retryable=False,
        )

    def execute(self, *args, **kwargs):

        return retry_scoring_operation(
            self.operation,
            error_type=ScoringExecutionError,
            args=args,
            kwargs=kwargs,
        )

    def test_success_first_attempt(self):

        self.operation.return_value = "success"

        self.assertEqual(
            self.execute(),
            "success",
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_success_second_attempt(self):

        self.operation.side_effect = [
            self.retryable_error(),
            "success",
        ]

        self.assertEqual(
            self.execute(),
            "success",
        )

        self.assertEqual(
            self.operation.call_count,
            2,
        )

        self.sleep.assert_called_once_with(
            2.0
        )

    def test_success_third_attempt(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.retryable_error(),
            "success",
        ]

        self.assertEqual(
            self.execute(),
            "success",
        )

        self.assertEqual(
            self.operation.call_count,
            3,
        )

        self.assertEqual(
            self.sleep.call_args_list,
            [
                call(2.0),
                call(5.0),
            ],
        )

    def test_retry_exhaustion(self):

        self.operation.side_effect = (
            self.retryable_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ) as caught:

            self.execute()

        self.assertTrue(
            caught.exception.retryable
        )

        self.assertEqual(
            self.operation.call_count,
            3,
        )

        self.assertEqual(
            self.sleep.call_count,
            2,
        )

    def test_permanent_failure_not_retried(self):

        self.operation.side_effect = (
            self.permanent_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ):

            self.execute()

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_permanent_failure_after_retry(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.permanent_error(),
        ]

        with self.assertRaises(
            ScoringExecutionError
        ) as caught:

            self.execute()

        self.assertFalse(
            caught.exception.retryable
        )

        self.assertEqual(
            self.operation.call_count,
            2,
        )

        self.sleep.assert_called_once_with(
            2.0
        )

    def test_unexpected_exception_not_retried(self):

        self.operation.side_effect = RuntimeError(
            "Unexpected programming error."
        )

        with self.assertRaises(RuntimeError):

            self.execute()

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_arguments_preserved(self):

        self.operation.side_effect = [
            self.retryable_error(),
            "success",
        ]

        self.execute(
            "candidate",
            model="test-model",
        )

        self.assertEqual(
            self.operation.call_args_list,
            [
                call(
                    "candidate",
                    model="test-model",
                ),
                call(
                    "candidate",
                    model="test-model",
                ),
            ],
        )

    def test_original_exception_preserved(self):

        error = self.retryable_error()

        self.operation.side_effect = error

        with self.assertRaises(
            ScoringExecutionError
        ) as caught:

            self.execute()

        self.assertIs(
            caught.exception,
            error,
        )

    def test_missing_evidence_not_retried(self):

        result = {
            "eligibility_status": (
                "insufficient_evidence"
            ),
            "overall_score": None,
        }

        self.operation.return_value = result

        self.assertIs(
            self.execute(),
            result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_blocked_assessment_not_retried(self):

        result = {
            "eligibility_status": "blocked",
        }

        self.operation.return_value = result

        self.assertIs(
            self.execute(),
            result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_retry_configuration(self):

        self.assertEqual(
            SCORING_MAX_ATTEMPTS,
            3,
        )

        self.assertEqual(
            len(SCORING_RETRY_DELAYS),
            SCORING_MAX_ATTEMPTS - 1,
        )

    def test_decorator_success(self):

        @with_scoring_retries(
            ScoringExecutionError
        )
        def operation(value):

            return value

        self.assertEqual(
            operation("success"),
            "success",
        )

    def test_decorator_retries(self):

        self.operation.side_effect = [
            self.retryable_error(),
            "success",
        ]

        @with_scoring_retries(
            ScoringExecutionError
        )
        def operation():

            return self.operation()

        self.assertEqual(
            operation(),
            "success",
        )

        self.assertEqual(
            self.operation.call_count,
            2,
        )

    def test_decorator_preserves_function_name(self):

        @with_scoring_retries(
            ScoringExecutionError
        )
        def scoring_function():

            return True

        self.assertEqual(
            scoring_function.__name__,
            "scoring_function",
        )

    def test_sensitive_error_message_not_logged(self):

        self.operation.side_effect = [
            ScoringExecutionError(
                "SENSITIVE_PROVIDER_MESSAGE",
                category="provider_retryable",
                retryable=True,
            ),
            "success",
        ]

        self.execute()

        self.assertNotIn(
            "SENSITIVE_PROVIDER_MESSAGE",
            str(self.logger.mock_calls),
        )


if __name__ == "__main__":

    unittest.main()
