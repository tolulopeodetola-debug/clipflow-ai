import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import fcntl
import json
import logging
import signal
import threading

from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(dotenv_path=BACKEND_DIR / ".env")

from app.db.init_db import init_db
from app.workers.profile_pool import add_concurrency_argument
from app.db.session import engine, SessionLocal
from app.services.worker_health import record_heartbeat
from app.services.profile_context import use_profile
from app.services.scoring_policy_service import ensure_default_policy

from app.services.processing_job_service import (
    claim_next_job,
    preview_claims,
    get_job,
    fail_job,
    recover_interrupted_jobs,
)

from app.services.pipeline_service import execute_pipeline


logger = logging.getLogger(__name__)

LOCK_PATH = (
    BACKEND_DIR
    / "storage"
    / "locks"
    / "processing_worker.lock"
)

DEFAULT_POLL_INTERVAL = 2.0


class WorkerAlreadyRunningError(RuntimeError):
    pass


@contextmanager
def acquire_worker_lock():

    LOCK_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with LOCK_PATH.open("a+") as lock_file:

        try:
            fcntl.flock(
                lock_file.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

        except BlockingIOError as exc:

            raise WorkerAlreadyRunningError(
                "Another processing worker is already running."
            ) from exc

        try:
            yield

        finally:
            fcntl.flock(
                lock_file.fileno(),
                fcntl.LOCK_UN,
            )


def process_next_job(capacity=1):
    job = claim_next_job(capacity)

    if job is None:
        return False

    job_id = job["job_id"]

    logger.info(
        "Processing job %s | video=%s | attempt=%s",
        job_id,
        job["video_id"],
        job["attempt_count"],
    )

    try:

        with use_profile(job["profile_slug"]):
            # Also cover workspaces created before scoring was initialized.
            with SessionLocal.begin() as db:
                ensure_default_policy(db, job["workspace_id"])
            result = execute_pipeline(job_id)

        current_job = get_job(job_id)

        if current_job["status"] == "running":

            raise RuntimeError(
                "Pipeline returned without finalizing the job."
            )

        logger.info(
            "Job %s finished | database_status=%s | result_status=%s",
            job_id,
            current_job["status"],
            result.get("status"),
        )

    except Exception:

        logger.exception(
            "Unexpected pipeline execution failure: %s",
            job_id,
        )

        current_job = get_job(job_id)

        if current_job["status"] == "running":

            fail_job(
                job_id,
                "Unexpected worker execution failure. "
                "See local worker logs.",
            )

    return True


@contextmanager
def processing_health(concurrency):
    finished = threading.Event()

    def report(status):
        try:
            with SessionLocal.begin() as db:
                record_heartbeat(db, "processing", status=status,
                                 metadata={"concurrency": concurrency, "mode": "execution"})
        except Exception:
            logger.exception("Cannot update processing heartbeat")

    def monitor():
        while not finished.wait(45):
            report("healthy")

    report("healthy")
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join()
        report("stopped")


def slot_limit(concurrency):
    from os import getenv
    from app.services.worker_manager import available_slots, host_resources
    if getenv("CLIPFLOW_ADAPTIVE_SLOTS") != "1":
        return concurrency
    try:
        return available_slots(concurrency, host_resources())
    except OSError:
        logger.warning("Resource probe unavailable, limiting processing to one slot.")
        return 1


def run_worker(
    stop_event,
    poll_interval=DEFAULT_POLL_INTERVAL,
    once=False,
    concurrency=1,
):
    if concurrency not in range(1, 5):
        raise ValueError("Concurrency must be 1–4")

    if poll_interval <= 0:
        raise ValueError(
            "Poll interval must be greater than zero."
        )

    with acquire_worker_lock():

        try:

            init_db()

            recovered = recover_interrupted_jobs()

            logger.info(
                "Recovered %s interrupted jobs.",
                recovered,
            )

            logger.info(
                "ClipFlow processing worker started."
            )

            if once:
                if not stop_event.is_set():
                    process_next_job()
                return

            with processing_health(concurrency), ThreadPoolExecutor(max_workers=concurrency) as pool:
                pending = set()
                while not stop_event.is_set():
                    capacity = slot_limit(concurrency)
                    while len(pending) < capacity and not stop_event.is_set():
                        pending.add(pool.submit(process_next_job, capacity))
                    if not pending:
                        stop_event.wait(poll_interval)
                        continue
                    done, pending = wait(pending, timeout=poll_interval, return_when=FIRST_COMPLETED)
                    if not done:
                        continue
                    results = [future.result() for future in done]
                    if not any(results):
                        stop_event.wait(poll_interval)

        finally:

            engine.dispose()

            logger.info(
                "ClipFlow processing worker stopped."
            )


def main():

    parser = argparse.ArgumentParser(
        description="ClipFlow AI processing worker"
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Process at most one queued job and exit.",
    )

    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
        help="Seconds between empty-queue checks.",
    )

    parser.add_argument("--dry-run", action="store_true",
                        help="Preview the next available slots and exit without processing.")
    add_concurrency_argument(parser)
    args = parser.parse_args()

    if args.poll_interval <= 0:
        parser.error(
            "--poll-interval must be greater than zero"
        )

    if args.dry_run:
        init_db()
        print(json.dumps(preview_claims(args.concurrency)))
        return 0

    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s | %(levelname)s | "
            "%(name)s | %(message)s"
        ),
    )

    stop_event = threading.Event()

    def request_shutdown(signum, frame):

        logger.info(
            "Shutdown requested. Finishing active job."
        )

        stop_event.set()

    signal.signal(
        signal.SIGINT,
        request_shutdown,
    )

    signal.signal(
        signal.SIGTERM,
        request_shutdown,
    )

    try:

        run_worker(
            stop_event=stop_event,
            poll_interval=args.poll_interval,
            once=args.once,
            concurrency=args.concurrency,
        )

    except WorkerAlreadyRunningError as exc:

        logger.error("%s", exc)

        return 1

    except Exception:

        logger.exception(
            "Processing worker stopped unexpectedly."
        )

        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
