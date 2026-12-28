"""Unified supervised worker runner with heartbeats and operational alerts.

Runs bounded passes of autopilot, delivery and lifecycle. Processing is separate. Defaults strictly to
safe dry-run mode unless explicit --execute-* flags are supplied.
"""
import argparse
import json
import os
import fcntl
import signal
import threading
from pathlib import Path
from time import monotonic

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).resolve().parents[2] / ".env")

from app.workers.profile_pool import add_concurrency_argument, run_profiles
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.services.auto_sourcing_service import run_auto_sourcing
from app.services.autopilot_cycle_service import run_profile_cycle
from app.services.quarantine_service import execute_quarantine_purge
from app.services.replenishment_service import run_replenishment
from app.services.retention_service import execute_cleanup
from app.services.worker_health import emit_alert, record_heartbeat
from app.workers.delivery_worker import run_delivery_cycle


def _profile_pass(
    factory, workspace, *, execute_autopilot=False, execute_delivery=False,
    execute_refill=False, execute_cleanup_flag=False, handoff_after=None,
):
    summary = {"errors": []}

    def autopilot():
        report = run_profile_cycle(
            factory, workspace, limit=50, dry_run=not execute_autopilot, after=handoff_after
        )
        return {"items": report["processed_count"], "handoffs": report["handoffs"],
                "failures": report["failed"], "dry_run": report["dry_run"]}

    def delivery():
        report = run_delivery_cycle(factory, workspace, execute=execute_delivery)
        return {"reconciled": len(report["reconciled"]), "dispatched": len(report["dispatched"]),
                "items": len(report["reconciled"]) + len(report["dispatched"]),
                "due_plans": len(report["due_plans"]), "failures": len(report["errors"]),
                "pending_reconciliation": len(report["pending_reconciliation"])}

    def lifecycle():
        with factory.begin() as db:
            refill = run_replenishment(db, workspace, dry_run=not execute_refill)
            cleanup = execute_cleanup(db, workspace, dry_run=not execute_cleanup_flag)
            purge = execute_quarantine_purge(db, workspace, dry_run=not execute_cleanup_flag)
        if os.getenv("CLIPFLOW_OFFLINE_SUPERVISOR") == "1":
            sourcing = {"run": {"status": "offline", "acquired_video_ids": []}}
        else:
            sourcing = run_auto_sourcing(factory, workspace, dry_run=not execute_refill)
        return {
            "refill_status": refill["run"]["status"],
            "auto_sourcing_status": sourcing["run"]["status"],
            "deleted_count": cleanup["deleted_count"],
            "quarantine_purged": purge["purged_count"],
            "items": (int(refill["enqueued"]) + len(sourcing["run"]["acquired_video_ids"])
                      + int(cleanup["deleted_count"]) + int(purge["purged_count"])),
        }

    for name, action in (("autopilot", autopilot), ("delivery", delivery), ("lifecycle", lifecycle)):
        start = monotonic()
        try:
            result = action()
            failures = result.get("failures", 0)
            result["status"] = "degraded" if failures else "healthy"
            error = f"{failures} failed items" if failures else None
        except Exception as exc:
            # Do not put provider responses or credentials in shared health or alerts.
            error = type(exc).__name__
            result = {"status": "error", "items": 0}
        summary[name] = {**result, "cycle_ms": int((monotonic() - start) * 1000)}
        if error:
            summary["errors"].append({"worker": name, "error": error})
            with factory.begin() as db:
                emit_alert(db, workspace, severity="critical" if name == "delivery" else "warning",
                           category=f"worker_{name}", message=error)
    return summary


def supervise_profiles(factory, workspaces, concurrency=1, *, cursors=None, **flags):
    """Publish one heartbeat per worker after all profiles finish, in one transaction."""
    start = monotonic()
    def run(workspace):
        after = cursors.get(workspace) if cursors is not None else None
        return _profile_pass(factory, workspace, handoff_after=after, **flags)

    results = run_profiles(factory, workspaces, run, concurrency)
    reports = {ws: row for ws, row in results.items()
               if row.get("status") not in {"paused", "archived"}}
    if not reports:
        return results
    if cursors is not None:
        for workspace, report in reports.items():
            handoffs = report.get("autopilot", {}).get("handoffs")
            if handoffs:
                cursors[workspace] = handoffs["after"]

    with factory.begin() as db:
        modes = {"autopilot": flags.get("execute_autopilot"), "delivery": flags.get("execute_delivery"),
                 "lifecycle": flags.get("execute_refill") or flags.get("execute_cleanup_flag")}
        statuses = {}
        for name in ("autopilot", "delivery", "lifecycle"):
            rows = [report.get(name, {}) for report in reports.values()]
            failed = sum(row.get("status") != "healthy" for row in rows)
            record_heartbeat(
                db, name, status="degraded" if failed else "healthy",
                cycle_ms=max(row.get("cycle_ms", 0) for row in rows),
                items_processed=sum(row.get("items", 0) for row in rows),
                error=f"{failed} affected profiles" if failed else None,
                metadata={"profiles": len(reports), "affected": failed,
                          "mode": "execution" if modes[name] else "preview"},
            )
        for ws, report in reports.items():
            statuses[ws] = ("error" if report.get("status") else
                            "degraded" if report["errors"] else "healthy")
        record_heartbeat(
            db, "supervisor",
            status="degraded" if any(s != "healthy" for s in statuses.values()) else "healthy",
            cycle_ms=int((monotonic() - start) * 1000),
            items_processed=sum(s == "healthy" for s in statuses.values()),
            metadata={"concurrency": concurrency, "profiles": statuses,
                      "mode": "execution" if any(modes.values()) else "preview"},
        )
    return results


def run_supervised_pass(factory, workspace: str, **flags) -> dict:
    return supervise_profiles(factory, [workspace], **flags)[workspace]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run a single supervised pass and exit")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between cycles when looping")
    parser.add_argument("--execute-autopilot", action="store_true")
    parser.add_argument("--execute-delivery", action="store_true")
    parser.add_argument("--execute-refill", action="store_true")
    parser.add_argument("--execute-cleanup", action="store_true")
    add_concurrency_argument(parser)
    args = parser.parse_args()
    init_db()
    from app.services.profiles_service import list_active_workspace_ids

    if os.getenv("CLIPFLOW_OFFLINE_SUPERVISOR") == "1" and any((
            args.execute_autopilot, args.execute_delivery, args.execute_refill, args.execute_cleanup)):
        parser.error("Offline supervision only supports previews")
    lock = Path(__file__).resolve().parents[2] / "storage" / "supervisor.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another supervisor is running.")
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        try:
            run_loop(args, list_active_workspace_ids, stop)
        finally:
            if not args.once:
                mark_stopped()


def mark_stopped():
    with SessionLocal.begin() as db:
        for name in ("autopilot", "delivery", "lifecycle", "supervisor"):
            record_heartbeat(db, name, status="stopped")


def run_loop(args, list_active_workspace_ids, stop):
    cursors = {}
    while not stop.is_set():
        with SessionLocal() as db:
            workspaces = list_active_workspace_ids(db)
        if not workspaces:
            print(json.dumps({"status": "no_workspace"}))
            if args.once:
                return
        else:
            results = supervise_profiles(
                SessionLocal, workspaces, concurrency=args.concurrency, cursors=cursors,
                execute_autopilot=args.execute_autopilot,
                execute_delivery=args.execute_delivery,
                execute_refill=args.execute_refill,
                execute_cleanup_flag=args.execute_cleanup,
            )
            output = results[workspaces[0]] if len(workspaces) == 1 else {"profiles": results}
            print(json.dumps(output, default=str), flush=True)
            if args.once:
                return
        stop.wait(max(5, args.interval))


if __name__ == "__main__":
    main()
