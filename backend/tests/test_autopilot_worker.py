import tempfile
import threading
import unittest

from pathlib import Path
from unittest.mock import Mock

from app.workers.autopilot_worker import (
    AutopilotWorkerError,
    acquire_worker_lock,
    validate_worker_settings,
    run_worker,
    build_parser,
)


class TestAutopilotWorker(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        self.lock_path = (
            Path(temporary.name)
            / "autopilot.lock"
        )

        self.initialize = Mock()

        self.dispose = Mock()

        self.runner = Mock(
            side_effect=self.successful_cycle
        )

    def successful_cycle(self, *, limit, dry_run):

        return {
            "dry_run": dry_run,
            "discovered": 0,
            "processed": 0,
            "retry_persistence_failures": 0,
            "publishing_authorized": False,
        }

    def run_test_worker(self, **kwargs):

        settings = {
            "once": True,
            "lock_path": self.lock_path,
            "cycle_runner": self.runner,
            "initialize": self.initialize,
            "dispose": self.dispose,
        }

        settings.update(kwargs)

        return run_worker(**settings)

    def test_01_default_dry_run(self):

        result = self.run_test_worker()

        self.runner.assert_called_once_with(
            limit=50,
            dry_run=True,
        )

        self.assertTrue(result["dry_run"])

    def test_02_explicit_execution_mode(self):

        result = self.run_test_worker(
            dry_run=False
        )

        self.runner.assert_called_once_with(
            limit=50,
            dry_run=False,
        )

        self.assertFalse(result["dry_run"])

    def test_03_single_cycle(self):

        result = self.run_test_worker()

        self.assertEqual(
            result["cycles_attempted"], 1
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_04_custom_batch_limit(self):

        self.run_test_worker(limit=12)

        self.runner.assert_called_once_with(
            limit=12,
            dry_run=True,
        )

    def test_05_initialization_and_disposal(self):

        self.run_test_worker()

        self.initialize.assert_called_once()

        self.dispose.assert_called_once()

    def test_06_duplicate_worker_rejected(self):

        with acquire_worker_lock(self.lock_path):

            with self.assertRaises(
                AutopilotWorkerError
            ):

                self.run_test_worker()

        self.runner.assert_not_called()

        self.initialize.assert_not_called()

    def test_07_lock_released_after_completion(self):

        self.run_test_worker()

        self.run_test_worker()

        self.assertEqual(
            self.runner.call_count, 2
        )

    def test_08_initialization_failure_releases_lock(self):

        self.initialize.side_effect = RuntimeError(
            "Synthetic startup failure."
        )

        with self.assertRaises(RuntimeError):

            self.run_test_worker()

        self.dispose.assert_called_once()

        self.runner.assert_not_called()

        self.initialize.side_effect = None

        result = self.run_test_worker()

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_09_cycle_failure_reported(self):

        self.runner.side_effect = RuntimeError(
            "Synthetic cycle failure."
        )

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            result = self.run_test_worker()

        self.assertEqual(
            result["cycles_failed"], 1
        )

        self.assertEqual(
            result["cycles_completed"], 0
        )

    def test_10_preexisting_shutdown_request(self):

        stop = threading.Event()

        stop.set()

        result = self.run_test_worker(
            stop_event=stop
        )

        self.runner.assert_not_called()

        self.assertEqual(
            result["cycles_attempted"], 0
        )

    def test_11_continuous_worker_graceful_shutdown(self):

        stop = threading.Event()

        def cycle(**kwargs):

            stop.set()

            return self.successful_cycle(
                **kwargs
            )

        self.runner.side_effect = cycle

        result = self.run_test_worker(
            once=False,
            stop_event=stop,
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

        self.dispose.assert_called_once()

    def test_12_continuous_worker_recovers_cycle_failure(self):

        stop = Mock()

        stop.is_set.side_effect = [
            False,
            False,
            True,
        ]

        self.runner.side_effect = [
            RuntimeError("Synthetic failure."),
            self.successful_cycle(
                limit=50,
                dry_run=True,
            ),
        ]

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            result = self.run_test_worker(
                once=False,
                stop_event=stop,
                poll_interval=1,
            )

        self.assertEqual(
            result["cycles_attempted"], 2
        )

        self.assertEqual(
            result["cycles_failed"], 1
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_13_persistence_failure_stops_worker(self):

        self.runner.side_effect = None

        self.runner.return_value = {
            "dry_run": True,
            "publishing_authorized": False,
            "retry_persistence_failures": 1,
        }

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            result = self.run_test_worker(
                once=False
            )

        self.assertEqual(
            self.runner.call_count, 1
        )

        self.assertEqual(
            result["retry_persistence_failures"],
            1,
        )

    def test_14_unexpected_publishing_authorization(self):

        self.runner.side_effect = None

        self.runner.return_value = {
            "dry_run": True,
            "publishing_authorized": True,
        }

        with self.assertRaises(
            AutopilotWorkerError
        ):

            self.run_test_worker()

        self.dispose.assert_called_once()

    def test_15_unexpected_execution_mode(self):

        self.runner.side_effect = None

        self.runner.return_value = {
            "dry_run": False,
            "publishing_authorized": False,
        }

        with self.assertRaises(
            AutopilotWorkerError
        ):

            self.run_test_worker()

    def test_16_invalid_poll_intervals(self):

        for value in (
            0,
            -1,
            301,
            True,
            float("nan"),
            float("inf"),
            "30",
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotWorkerError
                ):

                    self.run_test_worker(
                        poll_interval=value
                    )

    def test_17_invalid_batch_limits(self):

        for value in (
            0,
            -1,
            1001,
            True,
            1.5,
            "50",
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    AutopilotWorkerError
                ):

                    self.run_test_worker(
                        limit=value
                    )

    def test_18_invalid_boolean_settings(self):

        for name in ("dry_run", "once"):

            with self.subTest(name=name):

                with self.assertRaises(
                    AutopilotWorkerError
                ):

                    self.run_test_worker(
                        **{name: 1}
                    )

    def test_19_cli_defaults_are_safe(self):

        args = build_parser().parse_args([])

        self.assertFalse(args.execute)

        self.assertFalse(args.once)

        self.assertEqual(args.limit, 50)

        self.assertEqual(
            args.poll_interval, 30
        )

    def test_20_cli_explicit_arguments(self):

        args = build_parser().parse_args(
            [
                "--execute",
                "--once",
                "--limit", "10",
                "--poll-interval", "5",
            ]
        )

        self.assertTrue(args.execute)

        self.assertTrue(args.once)

        self.assertEqual(args.limit, 10)

        self.assertEqual(
            args.poll_interval, 5
        )

    def test_21_worker_never_authorizes_publishing(self):

        result = self.run_test_worker()

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_22_invalid_settings_do_not_initialize(self):

        with self.assertRaises(
            AutopilotWorkerError
        ):

            self.run_test_worker(limit=0)

        self.initialize.assert_not_called()

        self.runner.assert_not_called()


if __name__ == "__main__":

    unittest.main()
