import tempfile
import threading
import unittest

from pathlib import Path
from unittest.mock import Mock

from app.workers.autopilot_worker import (
    run_worker,
)


class TestAutopilotWorkerResilience(unittest.TestCase):

    def simulate(
        self,
        *,
        limit=1,
        cycles=4,
        failure_at=None,
        persistence_failure_at=None,
    ):

        stop = threading.Event()

        calls = []

        def runner(**kwargs):

            calls.append(dict(kwargs))

            number = len(calls)

            if number >= cycles:

                stop.set()

            if number == failure_at:

                raise RuntimeError(
                    "Synthetic worker cycle failure."
                )

            return {
                "dry_run": kwargs["dry_run"],
                "publishing_authorized": False,
                "discovered": 0,
                "processed": 0,
                "enrolled": 0,
                "approved": 0,
                "blocked": 0,
                "failed": 0,
                "retry_persistence_failures": (
                    1
                    if number == persistence_failure_at
                    else 0
                ),
            }

        initialize = Mock()
        dispose = Mock()

        with tempfile.TemporaryDirectory() as directory:

            result = run_worker(
                limit=limit,
                poll_interval=1,
                dry_run=True,
                once=False,
                stop_event=stop,
                lock_path=(
                    Path(directory) / "worker.lock"
                ),
                cycle_runner=runner,
                initialize=initialize,
                dispose=dispose,
            )

        initialize.assert_called_once()
        dispose.assert_called_once()

        return result, calls

    def priorities(self, calls):

        return [
            call.get(
                "prefer_enrollment",
                False,
            )
            for call in calls
        ]

    def test_01_single_item_worker_alternates(self):

        result, calls = self.simulate()

        self.assertEqual(
            self.priorities(calls),
            [False, True, False, True],
        )

        self.assertEqual(
            result["cycles_completed"], 4
        )

    def test_02_default_batch_unaffected(self):

        result, calls = self.simulate(
            limit=50,
            cycles=2,
        )

        self.assertEqual(
            self.priorities(calls),
            [False, False],
        )

        self.assertEqual(
            result["cycles_completed"], 2
        )

    def test_03_recovers_failed_cycle(self):

        result, calls = self.simulate(
            cycles=3,
            failure_at=2,
        )

        self.assertEqual(
            result["cycles_attempted"], 3
        )

        self.assertEqual(
            result["cycles_completed"], 2
        )

        self.assertEqual(
            result["cycles_failed"], 1
        )

    def test_04_alternation_survives_cycle_failure(self):

        _, calls = self.simulate(
            cycles=3,
            failure_at=2,
        )

        self.assertEqual(
            self.priorities(calls),
            [False, True, False],
        )

    def test_05_persistence_failure_stops_worker(self):

        result, calls = self.simulate(
            cycles=5,
            persistence_failure_at=2,
        )

        self.assertEqual(len(calls), 2)

        self.assertEqual(
            result["retry_persistence_failures"],
            1,
        )

    def test_06_dry_run_propagated(self):

        result, calls = self.simulate(
            cycles=2,
        )

        self.assertTrue(
            all(
                call["dry_run"] is True
                for call in calls
            )
        )

        self.assertTrue(result["dry_run"])

    def test_07_publishing_remains_disabled(self):

        result, _ = self.simulate(
            cycles=1,
        )

        self.assertIs(
            result["publishing_authorized"],
            False,
        )

    def test_08_shutdown_stops_dispatch(self):

        result, calls = self.simulate(
            cycles=1,
        )

        self.assertEqual(len(calls), 1)

        self.assertEqual(
            result["cycles_attempted"], 1
        )

    def test_09_restart_resets_priority(self):

        _, first = self.simulate(cycles=2)

        _, second = self.simulate(cycles=2)

        self.assertEqual(
            self.priorities(first),
            self.priorities(second),
        )

    def test_10_batch_limit_preserved(self):

        _, calls = self.simulate(
            limit=25,
            cycles=2,
        )

        self.assertTrue(
            all(
                call["limit"] == 25
                for call in calls
            )
        )


if __name__ == "__main__":

    unittest.main()
