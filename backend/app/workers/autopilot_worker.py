import argparse
import fcntl
import json
import logging
import math
import signal
import threading

from contextlib import contextmanager
from pathlib import Path

from app.db.init_db import init_db
from app.services.autopilot_handoff_service import run_handoff_batch
from app.db.session import engine, SessionLocal

from app.services.autopilot_runtime_service import (
    load_autopilot_runtime_settings,
)

from app.services.autopilot_cycle_service import (
    run_autopilot_cycle,
)


logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]

LOCK_PATH = (
    BACKEND_DIR
    / "storage"
    / "locks"
    / "autopilot_worker.lock"
)

DEFAULT_POLL_INTERVAL = 30
DEFAULT_BATCH_LIMIT = 50


class AutopilotWorkerError(RuntimeError):
    """Invalid or unavailable autopilot worker."""


@contextmanager
def acquire_worker_lock(lock_path=LOCK_PATH):

    path = Path(lock_path)

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with path.open("a+") as handle:

        try:

            fcntl.flock(
                handle.fileno(),
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )

        except BlockingIOError as exc:

            raise AutopilotWorkerError(
                "Another autopilot worker is running."
            ) from exc

        try:

            yield

        finally:

            fcntl.flock(
                handle.fileno(),
                fcntl.LOCK_UN,
            )


def validate_worker_settings(
    *,
    poll_interval,
    limit,
    dry_run,
    once,
):

    if (
        type(poll_interval) not in (int, float)
        or not math.isfinite(poll_interval)
        or not 1 <= poll_interval <= 300
    ):

        raise AutopilotWorkerError(
            "Poll interval must be between 1 and 300 seconds."
        )

    if type(limit) is not int or not 1 <= limit <= 1000:

        raise AutopilotWorkerError(
            "Batch limit must be between 1 and 1000."
        )

    if type(dry_run) is not bool:

        raise AutopilotWorkerError(
            "Dry-run must be a boolean."
        )

    if type(once) is not bool:

        raise AutopilotWorkerError(
            "Once must be a boolean."
        )


def read_worker_runtime_settings(
    *,
    fallback_poll_interval,
):

    with SessionLocal() as db:

        return load_autopilot_runtime_settings(
            db,
            fallback_poll_interval=(
                fallback_poll_interval
            ),
        )


def run_worker(
    *,
    poll_interval=DEFAULT_POLL_INTERVAL,
    limit=DEFAULT_BATCH_LIMIT,
    dry_run=True,
    once=False,
    stop_event=None,
    lock_path=LOCK_PATH,
    cycle_runner=None,
    initialize=None,
    dispose=None,
    runtime_loader=None,
):

    validate_worker_settings(
        poll_interval=poll_interval,
        limit=limit,
        dry_run=dry_run,
        once=once,
    )

    stop = (
        stop_event
        if stop_event is not None
        else threading.Event()
    )

    runner = (
        cycle_runner
        if cycle_runner is not None
        else run_autopilot_cycle
    )

    initialize = (
        initialize
        if initialize is not None
        else init_db
    )

    dispose = (
        dispose
        if dispose is not None
        else engine.dispose
    )

    # Production workers always load persisted policies.
    # Injected cycle runners remain isolated from the live DB.
    if runtime_loader is None and cycle_runner is None:

        runtime_loader = read_worker_runtime_settings

    handoff_cursor = None
    summary = {
        "handoffs_queued": 0,
        "handoffs_planned": 0,
        "handoffs_blocked": 0,
        "cycles_attempted": 0,
        "idle_iterations": 0,
        "configuration_loads": 0,
        "configuration_failures": 0,
        "effective_poll_interval_seconds": poll_interval,
        "cycles_completed": 0,
        "cycles_failed": 0,
        "retry_persistence_failures": 0,
        "dry_run": dry_run,
        "publishing_authorized": False,
    }

    with acquire_worker_lock(lock_path):

        try:

            initialize()

            logger.info(
                "Autopilot worker started. "
                "dry_run=%s limit=%s poll_interval=%s",
                dry_run,
                limit,
                poll_interval,
            )

            while not stop.is_set():

                effective_poll_interval = poll_interval

                if runtime_loader is not None:

                    try:

                        runtime = runtime_loader(
                            fallback_poll_interval=(
                                math.ceil(poll_interval)
                            ),
                        )

                        validate_worker_settings(
                            poll_interval=(
                                runtime.poll_interval_seconds
                            ),
                            limit=limit,
                            dry_run=dry_run,
                            once=once,
                        )

                        effective_poll_interval = (
                            runtime.poll_interval_seconds
                        )

                        summary["configuration_loads"] += 1

                        summary[
                            "effective_poll_interval_seconds"
                        ] = effective_poll_interval

                    except Exception:

                        summary[
                            "configuration_failures"
                        ] += 1

                        logger.exception(
                            "Autopilot runtime configuration "
                            "could not be loaded. "
                            "Work dispatch suspended."
                        )

                        if once:

                            break

                        stop.wait(poll_interval)

                        continue

                    if runtime.idle:

                        summary["idle_iterations"] += 1

                        logger.info(
                            "Autopilot idle: no eligible "
                            "automatic approval policies."
                        )

                        if once:

                            break

                        stop.wait(effective_poll_interval)

                        continue

                if runtime_loader is not None and stop.is_set():

                    break

                summary["cycles_attempted"] += 1

                try:

                    result = runner(limit=limit, dry_run=dry_run, **({"prefer_enrollment": True} if limit == 1 and summary["cycles_attempted"] % 2 == 0 else {}))

                    if (
                        result.get("publishing_authorized")
                        is not False
                    ):

                        raise AutopilotWorkerError(
                            "Unexpected publishing authorization."
                        )

                    if result.get("dry_run") is not dry_run:

                        raise AutopilotWorkerError(
                            "Unexpected cycle execution mode."
                        )


                    persistence_failures = result.get(
                        "retry_persistence_failures",
                        0,
                    )

                    summary[
                        "retry_persistence_failures"
                    ] += persistence_failures

                    if not persistence_failures and cycle_runner is None:
                        batch = run_handoff_batch(
                            SessionLocal, limit=limit, dry_run=dry_run, after=handoff_cursor
                        )
                        handoff_cursor = batch["after"]
                        for status in ("queued", "planned", "blocked"):
                            summary["handoffs_" + status] += batch[status]
                        logger.info("Internal handoffs planned=%d queued=%d blocked=%d",
                                    batch["planned"], batch["queued"], batch["blocked"])

                    summary["cycles_completed"] += 1
                    logger.info(
                        "Autopilot cycle: %s",
                        json.dumps(
                            {
                                "discovered": result.get(
                                    "discovered", 0
                                ),
                                "processed": result.get(
                                    "processed", 0
                                ),
                                "enrolled": result.get(
                                    "enrolled", 0
                                ),
                                "approved": result.get(
                                    "approved", 0
                                ),
                                "blocked": result.get(
                                    "blocked", 0
                                ),
                                "failed": result.get(
                                    "failed", 0
                                ),
                                "retry_persistence_failures":
                                    persistence_failures,
                            }
                        ),
                    )

                    if persistence_failures:

                        logger.error(
                            "Retry persistence failure detected. "
                            "Stopping worker for safe recovery."
                        )

                        break

                except AutopilotWorkerError:

                    summary["cycles_failed"] += 1

                    raise

                except Exception:

                    summary["cycles_failed"] += 1

                    logger.exception(
                        "Autopilot cycle failed."
                    )

                if once:

                    break

                stop.wait(effective_poll_interval)

        finally:

            dispose()

            logger.info(
                "Autopilot worker stopped."
            )

    return summary


def build_parser():

    parser = argparse.ArgumentParser(
        description="ClipFlow AI autopilot worker."
    )

    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one cycle and exit.",
    )

    parser.add_argument(
        "--execute",
        action="store_true",
        help="Explicitly enable autonomous processing.",
    )

    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL,
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_BATCH_LIMIT,
    )

    return parser


def main(argv=None):

    logging.basicConfig(
        level=logging.INFO,
        format=(
            "%(asctime)s | %(levelname)s | "
            "%(name)s | %(message)s"
        ),
    )

    args = build_parser().parse_args(argv)

    stop = threading.Event()

    def request_shutdown(signum, frame):

        stop.set()

    previous_handlers = {}

    for sig in (signal.SIGINT, signal.SIGTERM):

        previous_handlers[sig] = signal.signal(
            sig,
            request_shutdown,
        )

    try:

        summary = run_worker(
            poll_interval=args.poll_interval,
            limit=args.limit,
            dry_run=not args.execute,
            once=args.once,
            stop_event=stop,
        )

        print(json.dumps(summary, indent=2))

        if summary["retry_persistence_failures"]:

            return 1

        if args.once and (
            summary["cycles_failed"]
            or summary["configuration_failures"]
        ):

            return 1

        return 0

    except Exception:

        logger.exception(
            "Autopilot worker terminated."
        )

        return 1

    finally:

        for sig, handler in previous_handlers.items():

            signal.signal(sig, handler)


if __name__ == "__main__":

    raise SystemExit(main())
