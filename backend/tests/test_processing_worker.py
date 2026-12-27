import tempfile
import threading
import unittest
import uuid

from pathlib import Path
from unittest.mock import patch

from app.workers import processing_worker as worker


class ProcessingWorkerTests(unittest.TestCase):

    def setUp(self):

        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        self.root = Path(self.temp_dir.name)

        self.job_id = str(uuid.uuid4())

        self.job = {
            "job_id": self.job_id,
            "video_id": str(uuid.uuid4()),
            "workspace_id": str(uuid.uuid4()),
            "profile_slug": "test",
            "attempt_count": 1,
            "status": "running",
        }

        patcher = patch.object(
            worker,
            "LOCK_PATH",
            self.root / "worker.lock",
        )

        patcher.start()
        self.addCleanup(patcher.stop)

        self.enterContext(patch.object(worker, "processing_health"))
        self.mocks = {}

        dependencies = [
            "claim_next_job",
            "get_job",
            "fail_job",
            "recover_interrupted_jobs",
            "execute_pipeline",
            "ensure_default_policy",
            "SessionLocal",
            "init_db",
            "engine",
        ]

        for name in dependencies:

            patcher = patch.object(worker, name)

            self.mocks[name] = patcher.start()

            self.addCleanup(patcher.stop)

        self.mocks[
            "claim_next_job"
        ].return_value = self.job

        self.mocks[
            "get_job"
        ].return_value = {
            **self.job,
            "status": "completed",
        }

        self.mocks[
            "execute_pipeline"
        ].return_value = {
            "status": "completed",
        }

        self.mocks[
            "recover_interrupted_jobs"
        ].return_value = 0

    def test_empty_queue(self):

        self.mocks[
            "claim_next_job"
        ].return_value = None

        self.assertFalse(
            worker.process_next_job()
        )

        self.mocks[
            "execute_pipeline"
        ].assert_not_called()

    def test_job_is_executed(self):

        self.assertTrue(
            worker.process_next_job()
        )

        self.mocks[
            "execute_pipeline"
        ].assert_called_once_with(
            self.job_id
        )

    def test_successful_job_is_not_failed(self):

        worker.process_next_job()

        self.mocks[
            "fail_job"
        ].assert_not_called()

    def test_pipeline_failure_is_not_failed_twice(self):

        self.mocks[
            "execute_pipeline"
        ].return_value = {
            "status": "failed",
        }

        self.mocks[
            "get_job"
        ].return_value = {
            **self.job,
            "status": "failed",
        }

        self.assertTrue(
            worker.process_next_job()
        )

        self.mocks[
            "fail_job"
        ].assert_not_called()

    def test_unexpected_pipeline_exception(self):

        self.mocks[
            "execute_pipeline"
        ].side_effect = RuntimeError(
            "Unexpected test failure"
        )

        self.mocks[
            "get_job"
        ].return_value = self.job

        with self.assertLogs(
            'app.workers.processing_worker',
            level='ERROR',
        ) as captured_logs:
            self.assertTrue(
                worker.process_next_job()
            )

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.mocks[
            "fail_job"
        ].assert_called_once()

        self.assertEqual(
            self.mocks["fail_job"].call_args.args[0],
            self.job_id,
        )

    def test_exception_does_not_overwrite_completed_job(self):

        self.mocks[
            "execute_pipeline"
        ].side_effect = RuntimeError(
            "Exception after completion"
        )

        with self.assertLogs(
            'app.workers.processing_worker',
            level='ERROR',
        ) as captured_logs:
            worker.process_next_job()

        self.assertTrue(
            any(
                record.exc_info is not None
                for record in captured_logs.records
            )
        )

        self.mocks[
            "fail_job"
        ].assert_not_called()

    def test_unfinalized_job_is_failed(self):

        self.mocks[
            "get_job"
        ].return_value = self.job

        with self.assertLogs(
            'app.workers.processing_worker',
            level='ERROR',
        ) as captured_logs:
            worker.process_next_job()

        self.assertTrue(
            any(
                record.exc_info is not None
                and isinstance(
                    record.exc_info[1], RuntimeError
                )
                and str(record.exc_info[1]) == (
                    'Pipeline returned without finalizing the job.'
                )
                for record in captured_logs.records
            )
        )

        self.mocks[
            "fail_job"
        ].assert_called_once()

    def test_worker_lock_is_exclusive(self):

        with worker.acquire_worker_lock():

            with self.assertRaises(
                worker.WorkerAlreadyRunningError
            ):

                with worker.acquire_worker_lock():
                    pass

    def test_worker_lock_is_released(self):

        with worker.acquire_worker_lock():
            pass

        with worker.acquire_worker_lock():
            pass

    def test_startup_recovers_interrupted_jobs(self):

        self.mocks[
            "claim_next_job"
        ].return_value = None

        worker.run_worker(
            stop_event=threading.Event(),
            once=True,
        )

        self.mocks[
            "init_db"
        ].assert_called_once()

        self.mocks[
            "recover_interrupted_jobs"
        ].assert_called_once()

    def test_second_worker_cannot_recover_active_jobs(self):

        with worker.acquire_worker_lock():

            with self.assertRaises(
                worker.WorkerAlreadyRunningError
            ):

                worker.run_worker(
                    stop_event=threading.Event(),
                    once=True,
                )

        self.mocks[
            "recover_interrupted_jobs"
        ].assert_not_called()

    def test_once_mode_processes_one_job(self):

        worker.run_worker(
            stop_event=threading.Event(),
            once=True,
        )

        self.mocks[
            "claim_next_job"
        ].assert_called_once()

        self.mocks[
            "execute_pipeline"
        ].assert_called_once()

    def test_shutdown_prevents_new_jobs(self):

        stop_event = threading.Event()

        stop_event.set()

        worker.run_worker(
            stop_event=stop_event,
        )

        self.mocks[
            "claim_next_job"
        ].assert_not_called()

    def test_shutdown_after_active_job(self):

        stop_event = threading.Event()

        def execute_and_stop(job_id):

            stop_event.set()

            return {
                "status": "completed",
            }

        self.mocks[
            "execute_pipeline"
        ].side_effect = execute_and_stop

        worker.run_worker(
            stop_event=stop_event,
        )

        self.mocks[
            "claim_next_job"
        ].assert_called_once()

    def test_database_connections_are_disposed(self):

        worker.run_worker(
            stop_event=threading.Event(),
            once=True,
        )

        self.mocks[
            "engine"
        ].dispose.assert_called_once()

    def test_invalid_poll_interval(self):

        with self.assertRaises(ValueError):

            worker.run_worker(
                stop_event=threading.Event(),
                poll_interval=0,
            )


if __name__ == "__main__":
    unittest.main()
