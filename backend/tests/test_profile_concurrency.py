"""Run real queue transactions and synthetic pipelines in disposable SQLite."""
import threading
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import test_processing_job_service
from app.models import ContentProfile, Video, Workspace
from app.services import processing_job_service as jobs
from app.workers import processing_worker, supervisor


class ProfileConcurrencyTests(unittest.TestCase):
    setUp = test_processing_job_service.ProcessingJobServiceTests.setUp

    def queue_brands(self):
        with self.SessionLocal.begin() as db:
            self.first = db.get(Video, self.video_id).workspace_id
            second = Workspace(name="Second", slug="second")
            db.add(second)
            db.flush()
            self.second = second.id
            db.add(ContentProfile(workspace_id=second.id))
            video = Video(workspace_id=second.id, original_filename="third.mp4",
                          stored_filename="third.mp4", file_size_bytes=1, status="uploaded")
            db.add(video)
            db.flush()
        return [jobs.create_job(v)["job_id"] for v in [*self.video_ids, video.id]]

    def test_fair_rotation(self):
        first, backlog, second = self.queue_brands()
        for expected in (first, second, backlog):
            self.assertEqual(jobs.claim_next_job()["job_id"], expected)
            jobs.complete_job(expected)

    def test_paused_and_archived_do_not_claim(self):
        self.queue_brands()
        jobs.claim_next_job()
        for status in ("paused", "archived", "active"):
            with self.SessionLocal.begin() as db:
                db.get(ContentProfile, self.second).status = status
            self.assertEqual(jobs.claim_next_job(2) is not None, status == "active")

    def test_competing_claims(self):
        first, backlog, second = self.queue_brands()
        with ThreadPoolExecutor(6) as pool:
            claimed = list(pool.map(jobs.claim_next_job, [2] * 6))
        self.assertCountEqual([row["job_id"] for row in claimed if row], [first, second])
        self.assertEqual(jobs.get_job(backlog)["status"], "queued")

    def test_two_pipelines_overlap_and_drain_on_shutdown(self):
        first, backlog, second = self.queue_brands()
        stop = threading.Event()
        rendezvous = threading.Barrier(2, timeout=5)

        def execute(job_id):
            rendezvous.wait()
            stop.set()
            return jobs.complete_job(job_id)

        with patch.object(processing_worker, "execute_pipeline", execute), \
             patch.object(processing_worker, "init_db"), \
             patch.object(processing_worker, "SessionLocal", self.SessionLocal), \
             patch.object(processing_worker, "LOCK_PATH", Path(self.temp_dir.name) / "lock"):
            processing_worker.run_worker(stop, poll_interval=0.01, concurrency=2)
        self.assertEqual([jobs.get_job(j)["status"] for j in (first, backlog, second)],
                         ["completed", "queued", "completed"])

    def test_pool_binds_each_profile(self):
        from app.services.profile_context import get_active_profile_slug
        self.queue_brands()
        barrier = threading.Barrier(2, timeout=5)

        def run(workspace):
            barrier.wait()
            return get_active_profile_slug()

        reports = supervisor.run_profiles(self.SessionLocal, [self.first, self.second], run, 2)
        self.assertEqual(reports, {self.first: "test", self.second: "second"})

    def test_parallel_dry_run_and_pause_recheck(self):
        self.queue_brands()
        ids = [self.first, self.second]
        results = supervisor.supervise_profiles(self.SessionLocal, ids, 2)
        for report in results.values():
            self.assertEqual(report["errors"], [])
            self.assertEqual(report["delivery"]["dispatched"], 0)
        with self.SessionLocal.begin() as db:
            db.get(ContentProfile, self.second).status = "paused"
        results = supervisor.supervise_profiles(self.SessionLocal, ids, 2)
        self.assertEqual(results[self.second], {"status": "paused"})

    def test_error_does_not_stop_siblings_or_expose_messages(self):
        self.queue_brands()
        calls = []

        def cycle(workspace):
            calls.append(workspace)
            if workspace == self.first:
                raise ValueError("private provider response")
            return {"status": "healthy"}

        reports = supervisor.run_profiles(
            self.SessionLocal, [self.first, self.first, self.second], cycle, 2
        )
        self.assertCountEqual(calls, [self.first, self.second])
        self.assertEqual(reports[self.first], {"status": "error", "error": "ValueError"})
        self.assertEqual(reports[self.second]["status"], "healthy")

    def test_pool_rechecks_pause_after_waiting_for_slot(self):
        self.queue_brands()

        def cycle(workspace):
            with self.SessionLocal.begin() as db:
                db.get(ContentProfile, self.second).status = "paused"
            return {"status": "healthy"}

        results = supervisor.run_profiles(self.SessionLocal, [self.first, self.second], cycle, 1)
        self.assertEqual(results[self.second]["status"], "paused")

    def test_one_failed_profile_keeps_aggregate_health_degraded(self):
        from app.services.profiles_service import list_profiles
        self.queue_brands()
        original = supervisor.run_delivery_cycle

        def cycle(factory, workspace, **options):
            if workspace == self.first:
                raise ValueError("private")
            return original(factory, workspace, **options)

        with patch.object(supervisor, "run_delivery_cycle", cycle):
            reports = supervisor.supervise_profiles(self.SessionLocal, [self.first, self.second], 2)
        self.assertEqual(reports[self.first]["delivery"]["status"], "error")
        self.assertEqual(reports[self.second]["errors"], [])
        with self.SessionLocal() as db:
            inventory = list_profiles(db)
        workers = {row["name"]: row for row in inventory["workers"]}
        self.assertEqual(workers["supervisor"]["concurrency"], 2)
        self.assertEqual(workers["supervisor"]["status"], "degraded")
        self.assertEqual(workers["delivery"]["status"], "degraded")
        statuses = {p["id"]: p["stats"]["supervisor_status"] for p in inventory["profiles"]}
        self.assertEqual(statuses[self.first], "degraded")
        self.assertEqual(statuses[self.second], "healthy")

    def test_parallel_profile_bootstrap(self):
        from app.services.profiles_service import list_profiles

        def initialize(_):
            with self.SessionLocal.begin() as db:
                return [p["id"] for p in list_profiles(db)["profiles"]]

        with ThreadPoolExecutor(4) as pool:
            reports = list(pool.map(initialize, range(4)))
        self.assertEqual(len(reports[0]), 2)
        self.assertTrue(all(r == reports[0] for r in reports))

    def test_concurrent_recovery_preserves_attempts(self):
        first, backlog, second = self.queue_brands()
        jobs.claim_next_job(2)
        jobs.claim_next_job(2)
        self.assertEqual(jobs.recover_interrupted_jobs(), 2)
        self.assertEqual(jobs.recover_interrupted_jobs(), 0)
        for job_id in (first, second):
            self.assertEqual(jobs.get_job(job_id)["status"], "interrupted")
            jobs.retry_job(job_id)
        self.assertEqual(jobs.get_job(backlog)["status"], "queued")
        attempts = [jobs.claim_next_job(2), jobs.claim_next_job(2)]
        self.assertEqual({j["job_id"]: j["attempt_count"] for j in attempts}, {first: 2, second: 2})

    def test_preview_matches_claims_without_writes(self):
        first, backlog, second = self.queue_brands()
        preview = jobs.preview_claims(4)
        self.assertEqual(preview["planned"], [
            {"profile": "test", "job_id": first}, {"profile": "second", "job_id": second}
        ])
        for job in (first, backlog, second):
            self.assertEqual(jobs.get_job(job)["attempt_count"], 0)
        self.assertEqual(jobs.claim_next_job(2)["job_id"], first)
        self.assertEqual(jobs.preview_claims(1)["planned"], [])
        self.assertEqual(jobs.preview_claims(2)["planned"], preview["planned"][1:])
        self.assertEqual(jobs.get_job(first)["status"], "running")
        with patch("app.services.worker_controls.paused", return_value=True):
            self.assertEqual(jobs.preview_claims(4)["planned"], [])

    def test_missing_default_cannot_list_multiple_legacy_workspaces(self):
        from fastapi import HTTPException
        with self.SessionLocal.begin() as db:
            db.add(Workspace(name="Legacy", slug="legacy"))
        with self.assertRaises(HTTPException) as error:
            jobs.list_jobs()
        self.assertEqual(error.exception.status_code, 404)
