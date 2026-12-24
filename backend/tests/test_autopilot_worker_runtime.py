import tempfile
import threading
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from app.services.autopilot_runtime_service import (
    AutopilotRuntimeSettings,
)

from app.workers.autopilot_worker import (
    run_worker,
    main,
)


class TestAutopilotWorkerRuntime(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        self.lock_path = (
            Path(temporary.name) / "worker.lock"
        )

        self.initialize = Mock()
        self.dispose = Mock()

        self.loader = Mock(
            return_value=self.settings()
        )

        self.runner = Mock(
            side_effect=self.successful_cycle
        )

    def settings(self, idle=False, interval=30):

        count = 0 if idle else 1

        return AutopilotRuntimeSettings(
            active_policy_count=count,
            enabled_policy_count=count,
            disabled_policy_count=0,
            invalid_policy_count=0,
            automatic_approval_policy_count=count,
            eligible_workspace_ids=(
                () if idle else ("test-workspace",)
            ),
            poll_interval_seconds=interval,
        )

    def successful_cycle(self, *, limit, dry_run):

        return {
            "dry_run": dry_run,
            "discovered": 0,
            "processed": 0,
            "retry_persistence_failures": 0,
            "publishing_authorized": False,
        }

    def run_test_worker(self, **changes):

        arguments = {
            "once": True,
            "lock_path": self.lock_path,
            "initialize": self.initialize,
            "dispose": self.dispose,
            "cycle_runner": self.runner,
            "runtime_loader": self.loader,
        }

        arguments.update(changes)

        return run_worker(**arguments)

    def test_01_configuration_loaded(self):

        result = self.run_test_worker()

        self.loader.assert_called_once_with(
            fallback_poll_interval=30
        )

        self.assertEqual(
            result["configuration_loads"], 1
        )

    def test_02_enabled_policy_dispatches_cycle(self):

        result = self.run_test_worker()

        self.runner.assert_called_once_with(
            limit=50,
            dry_run=True,
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_03_idle_policy_prevents_dispatch(self):

        self.loader.return_value = self.settings(
            idle=True
        )

        result = self.run_test_worker()

        self.runner.assert_not_called()

        self.assertEqual(
            result["idle_iterations"], 1
        )

        self.assertEqual(
            result["cycles_attempted"], 0
        )

    def test_04_idle_mode_preserves_execution_safety(self):

        self.loader.return_value = self.settings(
            idle=True
        )

        result = self.run_test_worker(
            dry_run=False
        )

        self.runner.assert_not_called()

        self.assertFalse(
            result["publishing_authorized"]
        )

    def test_05_policy_poll_interval_used(self):

        self.loader.return_value = self.settings(
            interval=15
        )

        result = self.run_test_worker()

        self.assertEqual(
            result["effective_poll_interval_seconds"],
            15,
        )

    def test_06_custom_fallback_interval(self):

        self.run_test_worker(
            poll_interval=60
        )

        self.loader.assert_called_once_with(
            fallback_poll_interval=60
        )

    def test_07_fractional_fallback_normalized(self):

        self.run_test_worker(
            poll_interval=2.5
        )

        self.loader.assert_called_once_with(
            fallback_poll_interval=3
        )

    def test_08_configuration_failure_blocks_dispatch(self):

        self.loader.side_effect = RuntimeError(
            "Synthetic configuration failure."
        )

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            result = self.run_test_worker()

        self.runner.assert_not_called()

        self.assertEqual(
            result["configuration_failures"], 1
        )

        self.assertEqual(
            result["cycles_attempted"], 0
        )

    def test_09_invalid_poll_interval_blocks_dispatch(self):

        self.loader.return_value = self.settings(
            interval=0
        )

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            result = self.run_test_worker()

        self.runner.assert_not_called()

        self.assertEqual(
            result["configuration_failures"], 1
        )

    def test_10_configuration_reloaded_each_iteration(self):

        stop = threading.Event()

        self.loader.side_effect = [
            self.settings(interval=1),
            self.settings(interval=5),
        ]

        def cycle(**kwargs):

            if self.runner.call_count == 2:

                stop.set()

            return self.successful_cycle(**kwargs)

        self.runner.side_effect = cycle

        with patch.object(stop, "wait"):

            result = self.run_test_worker(
                once=False,
                stop_event=stop,
            )

        self.assertEqual(
            result["configuration_loads"], 2
        )

        self.assertEqual(
            result["cycles_completed"], 2
        )

        self.assertEqual(
            result["effective_poll_interval_seconds"],
            5,
        )

    def test_11_idle_worker_detects_enabled_policy(self):

        stop = threading.Event()

        self.loader.side_effect = [
            self.settings(idle=True, interval=1),
            self.settings(interval=5),
        ]

        def cycle(**kwargs):

            stop.set()

            return self.successful_cycle(**kwargs)

        self.runner.side_effect = cycle

        with patch.object(stop, "wait"):

            result = self.run_test_worker(
                once=False,
                stop_event=stop,
            )

        self.assertEqual(
            result["idle_iterations"], 1
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_12_worker_detects_disabled_policy(self):

        stop = threading.Event()

        def load(**kwargs):

            if self.loader.call_count == 1:

                return self.settings(interval=1)

            return self.settings(
                idle=True,
                interval=5,
            )

        self.loader.side_effect = load

        def wait(interval):

            if interval == 5:

                stop.set()

        with patch.object(
            stop,
            "wait",
            side_effect=wait,
        ):

            result = self.run_test_worker(
                once=False,
                stop_event=stop,
            )

        self.assertEqual(
            result["cycles_completed"], 1
        )

        self.assertEqual(
            result["idle_iterations"], 1
        )

    def test_13_configuration_failure_recovers(self):

        stop = threading.Event()

        self.loader.side_effect = [
            RuntimeError(
                "Synthetic configuration failure."
            ),
            self.settings(interval=1),
        ]

        def cycle(**kwargs):

            stop.set()

            return self.successful_cycle(**kwargs)

        self.runner.side_effect = cycle

        with self.assertLogs(
            "app.workers.autopilot_worker",
            level="ERROR",
        ):

            with patch.object(stop, "wait"):

                result = self.run_test_worker(
                    once=False,
                    stop_event=stop,
                )

        self.assertEqual(
            result["configuration_failures"], 1
        )

        self.assertEqual(
            result["cycles_completed"], 1
        )

    def test_14_shutdown_prevents_configuration_loading(self):

        stop = threading.Event()
        stop.set()

        result = self.run_test_worker(
            stop_event=stop
        )

        self.loader.assert_not_called()
        self.runner.assert_not_called()

        self.assertEqual(
            result["configuration_loads"], 0
        )

    def test_15_shutdown_during_configuration_loading(self):

        stop = threading.Event()

        def load(**kwargs):

            stop.set()

            return self.settings()

        self.loader.side_effect = load

        result = self.run_test_worker(
            stop_event=stop
        )

        self.runner.assert_not_called()

        self.assertEqual(
            result["cycles_attempted"], 0
        )

    def test_16_retry_persistence_failure_stops_worker(self):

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

        self.loader.assert_called_once()
        self.runner.assert_called_once()

        self.assertEqual(
            result["retry_persistence_failures"],
            1,
        )

    def test_17_production_worker_loads_configuration(self):

        with patch(
            "app.workers.autopilot_worker."
            "read_worker_runtime_settings",
            return_value=self.settings(idle=True),
        ) as loader:

            with patch(
                "app.workers.autopilot_worker."
                "run_autopilot_cycle"
            ) as runner:

                result = self.run_test_worker(
                    cycle_runner=None,
                    runtime_loader=None,
                )

        loader.assert_called_once()
        runner.assert_not_called()

        self.assertEqual(
            result["idle_iterations"], 1
        )

    def test_18_policy_polling_controls_wait(self):

        stop = threading.Event()

        self.loader.return_value = self.settings(
            interval=17
        )

        def wait(interval):

            stop.set()

        with patch.object(
            stop,
            "wait",
            side_effect=wait,
        ) as wait_mock:

            self.run_test_worker(
                once=False,
                stop_event=stop,
            )

        wait_mock.assert_called_once_with(17)

    def test_19_idle_worker_releases_resources(self):

        self.loader.return_value = self.settings(
            idle=True
        )

        self.run_test_worker()

        self.initialize.assert_called_once()
        self.dispose.assert_called_once()

    def test_20_cli_configuration_failure_exit_code(self):

        with patch(
            "app.workers.autopilot_worker.run_worker",
            return_value={
                "retry_persistence_failures": 0,
                "cycles_failed": 0,
                "configuration_failures": 1,
            },
        ):

            with patch("builtins.print"):

                result = main(["--once"])

        self.assertEqual(result, 1)


if __name__ == "__main__":

    unittest.main()
