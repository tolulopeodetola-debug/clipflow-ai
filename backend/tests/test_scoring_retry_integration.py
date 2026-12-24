import unittest

from unittest.mock import Mock, patch, call

from app.services import scoring_engine as engine

from app.services.scoring_engine import (
    ScoringExecutionError,
)

from app.services.scoring_config import (
    get_default_scoring_configuration,
)

from app.services.scoring_contracts import (
    ScoringInput,
    ScoringStage,
)


class ScoringRetryIntegrationTests(unittest.TestCase):

    def setUp(self):

        self.configuration = (
            get_default_scoring_configuration()
        )

        self.preliminary = ScoringInput(
            workspace_id="workspace-test",
            source_candidate_id="candidate-test",
            scoring_stage=ScoringStage.PRELIMINARY,
            title="Test candidate",
            transcript="A test transcript.",
            start_seconds=0.0,
            end_seconds=40.0,
        )

        final_data = self.preliminary.model_dump()

        final_data.update(
            scoring_stage=ScoringStage.FINAL,
            clip_asset_id="asset-test",
            quality_status="passed",
        )

        self.final = ScoringInput.model_validate(
            final_data
        )

        self.result = Mock()

        operation_patch = patch(
            "app.services.scoring_engine.execute_scoring",
            return_value=self.result,
        )

        sleep_patch = patch(
            "app.services.scoring_retry_service.time.sleep"
        )

        logger_patch = patch(
            "app.services.scoring_retry_service.logger"
        )

        self.operation = operation_patch.start()

        self.sleep = sleep_patch.start()

        self.logger = logger_patch.start()

        self.addCleanup(operation_patch.stop)

        self.addCleanup(sleep_patch.stop)

        self.addCleanup(logger_patch.stop)

    def retryable_error(self):

        return ScoringExecutionError(
            "Temporary provider failure.",
            category="provider_retryable",
            retryable=True,
        )

    def permanent_error(self):

        return ScoringExecutionError(
            "Invalid response.",
            category="invalid_response",
            retryable=False,
        )

    def preliminary_score(self, **kwargs):

        return engine.score_preliminary(
            self.preliminary,
            self.configuration,
            **kwargs,
        )

    def final_score(self, **kwargs):

        return engine.score_final(
            self.final,
            self.configuration,
            **kwargs,
        )

    def test_preliminary_first_attempt_success(self):

        self.assertIs(
            self.preliminary_score(),
            self.result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_final_first_attempt_success(self):

        self.assertIs(
            self.final_score(),
            self.result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_preliminary_retry_success(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.result,
        ]

        self.assertIs(
            self.preliminary_score(),
            self.result,
        )

        self.assertEqual(
            self.operation.call_count,
            2,
        )

        self.sleep.assert_called_once_with(2.0)

    def test_final_retry_success(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.retryable_error(),
            self.result,
        ]

        self.assertIs(
            self.final_score(),
            self.result,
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

    def test_preliminary_retry_exhaustion(self):

        self.operation.side_effect = (
            self.retryable_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ):

            self.preliminary_score()

        self.assertEqual(
            self.operation.call_count,
            3,
        )

    def test_final_retry_exhaustion(self):

        self.operation.side_effect = (
            self.retryable_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ):

            self.final_score()

        self.assertEqual(
            self.operation.call_count,
            3,
        )

    def test_preliminary_permanent_failure(self):

        self.operation.side_effect = (
            self.permanent_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ):

            self.preliminary_score()

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_final_permanent_failure(self):

        self.operation.side_effect = (
            self.permanent_error()
        )

        with self.assertRaises(
            ScoringExecutionError
        ):

            self.final_score()

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_preliminary_stage_guard(self):

        with self.assertRaises(
            ScoringExecutionError
        ) as caught:

            engine.score_preliminary(
                self.final,
                self.configuration,
            )

        self.assertEqual(
            caught.exception.category,
            "invalid_stage",
        )

        self.operation.assert_not_called()

    def test_final_stage_guard(self):

        with self.assertRaises(
            ScoringExecutionError
        ) as caught:

            engine.score_final(
                self.preliminary,
                self.configuration,
            )

        self.assertEqual(
            caught.exception.category,
            "invalid_stage",
        )

        self.operation.assert_not_called()

    def test_client_and_model_forwarded(self):

        client = Mock()

        self.operation.side_effect = [
            self.retryable_error(),
            self.result,
        ]

        self.final_score(
            client=client,
            model="test-model",
        )

        for attempt in self.operation.call_args_list:

            self.assertIs(
                attempt.kwargs["client"],
                client,
            )

            self.assertEqual(
                attempt.kwargs["model"],
                "test-model",
            )

    def test_input_snapshot_preserved(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.result,
        ]

        self.preliminary_score()

        first = self.operation.call_args_list[0].args[0]

        second = self.operation.call_args_list[1].args[0]

        self.assertIs(first, second)

        self.assertIsNot(
            first,
            self.preliminary,
        )

        self.assertEqual(
            first.model_dump(),
            self.preliminary.model_dump(),
        )

    def test_policy_snapshot_preserved(self):

        self.operation.side_effect = [
            self.retryable_error(),
            self.result,
        ]

        self.final_score()

        first = self.operation.call_args_list[0].args[1]

        second = self.operation.call_args_list[1].args[1]

        self.assertIs(first, second)

        self.assertIsNot(
            first,
            self.configuration,
        )

        self.assertEqual(
            first.to_dict(),
            self.configuration.to_dict(),
        )

    def test_unexpected_error_not_retried(self):

        self.operation.side_effect = RuntimeError(
            "Unexpected programming error."
        )

        with self.assertRaises(RuntimeError):

            self.final_score()

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_insufficient_evidence_not_retried(self):

        result = Mock()

        result.evaluation.eligibility_status = (
            "insufficient_evidence"
        )

        self.operation.return_value = result

        self.assertIs(
            self.final_score(),
            result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()

    def test_blocked_assessment_not_retried(self):

        result = Mock()

        result.evaluation.eligibility_status = (
            "blocked"
        )

        self.operation.return_value = result

        self.assertIs(
            self.final_score(),
            result,
        )

        self.operation.assert_called_once()

        self.sleep.assert_not_called()


if __name__ == "__main__":

    unittest.main()
