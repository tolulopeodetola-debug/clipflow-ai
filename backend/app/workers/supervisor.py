"""Unified supervised worker runner with heartbeats and operational alerts.

Runs bounded passes of processing, autopilot, delivery, and lifecycle workers
from one process instead of four separate terminals. Defaults strictly to
safe dry-run mode unless explicit --execute-* flags are supplied.
"""
import argparse
import json
from pathlib import Path
from time import monotonic, sleep

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).resolve().parents[2] / ".env")

from app.api.operator import owner
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.services.auto_sourcing_service import run_auto_sourcing
from app.services.autopilot_cycle_service import run_autopilot_cycle
from app.services.quarantine_service import execute_quarantine_purge
from app.services.replenishment_service import run_replenishment
from app.services.retention_service import execute_cleanup
from app.services.worker_health import emit_alert, record_heartbeat
from app.workers.delivery_worker import run_delivery_cycle


def run_supervised_pass(
    factory,
    workspace: str,
    *,
    execute_autopilot: bool = False,
    execute_delivery: bool = False,
    execute_refill: bool = False,
    execute_cleanup_flag: bool = False,
) -> dict:
    """Execute one supervised pass across autopilot, delivery, and lifecycle workers."""
    sup_start = monotonic()
    summary = {"autopilot": None, "delivery": None, "lifecycle": None, "errors": []}

    # 1. Autopilot pass
    t0 = monotonic()
    try:
        ap = run_autopilot_cycle(
            limit=50, dry_run=not execute_autopilot, session_factory=factory
        )
        items = int(getattr(ap, "processed_count", 0) or len(getattr(ap, "results", ())))
        with factory.begin() as db:
            record_heartbeat(
                db,
                "autopilot",
                status="healthy",
                cycle_ms=int((monotonic() - t0) * 1000),
                items_processed=items,
                metadata={"dry_run": not execute_autopilot},
            )
        summary["autopilot"] = {"status": "healthy", "items": items}
    except Exception as exc:
        msg = str(exc)[:400]
        summary["errors"].append({"worker": "autopilot", "error": msg})
        with factory.begin() as db:
            record_heartbeat(db, "autopilot", status="error", cycle_ms=int((monotonic() - t0) * 1000), error=msg)
            emit_alert(db, workspace, severity="warning", category="worker_autopilot", message=msg)

    # 2. Delivery pass
    t0 = monotonic()
    try:
        dl = run_delivery_cycle(factory, workspace, execute=execute_delivery)
        items = len(dl["reconciled"]) + len(dl["dispatched"])
        err_text = "; ".join(e["error"] for e in dl["errors"]) if dl["errors"] else None
        with factory.begin() as db:
            record_heartbeat(
                db,
                "delivery",
                status="degraded" if err_text else "healthy",
                cycle_ms=int((monotonic() - t0) * 1000),
                items_processed=items,
                error=err_text,
                metadata={"due_plans": len(dl["due_plans"]), "pending_reconciliation": len(dl["pending_reconciliation"])},
            )
            if err_text:
                emit_alert(db, workspace, severity="warning", category="worker_delivery", message=err_text)
        summary["delivery"] = {
            "status": "degraded" if err_text else "healthy",
            "reconciled": len(dl["reconciled"]),
            "dispatched": len(dl["dispatched"]),
        }
    except Exception as exc:
        msg = str(exc)[:400]
        summary["errors"].append({"worker": "delivery", "error": msg})
        with factory.begin() as db:
            record_heartbeat(db, "delivery", status="error", cycle_ms=int((monotonic() - t0) * 1000), error=msg)
            emit_alert(db, workspace, severity="critical", category="worker_delivery", message=msg)

    # 3. Lifecycle (replenishment + inactivity auto-sourcing + retention + 30-day quarantine purge) pass
    t0 = monotonic()
    try:
        with factory.begin() as db:
            rf = run_replenishment(db, workspace, dry_run=not execute_refill)
            cl = execute_cleanup(db, workspace, dry_run=not execute_cleanup_flag)
            qp = execute_quarantine_purge(db, workspace, dry_run=not execute_cleanup_flag)
        asrc = run_auto_sourcing(factory, workspace, dry_run=not execute_refill)
        with factory.begin() as db:
            items = (
                int(rf["enqueued"])
                + len(asrc["run"]["acquired_video_ids"])
                + int(cl["deleted_count"])
                + int(qp["purged_count"])
            )
            record_heartbeat(
                db,
                "lifecycle",
                status="healthy",
                cycle_ms=int((monotonic() - t0) * 1000),
                items_processed=items,
                metadata={
                    "refill_status": rf["run"]["status"],
                    "auto_sourcing_status": asrc["run"]["status"],
                    "cleanup_events": len(cl["events"]),
                    "quarantine_purged": qp["purged_count"],
                },
            )
        summary["lifecycle"] = {
            "status": "healthy",
            "refill_status": rf["run"]["status"],
            "auto_sourcing_status": asrc["run"]["status"],
            "deleted_count": cl["deleted_count"],
            "quarantine_purged": qp["purged_count"],
        }
    except Exception as exc:
        msg = str(exc)[:400]
        summary["errors"].append({"worker": "lifecycle", "error": msg})
        with factory.begin() as db:
            record_heartbeat(db, "lifecycle", status="error", cycle_ms=int((monotonic() - t0) * 1000), error=msg)
            emit_alert(db, workspace, severity="warning", category="worker_lifecycle", message=msg)

    # 4. Supervisor heartbeat
    with factory.begin() as db:
        record_heartbeat(
            db,
            "supervisor",
            status="degraded" if summary["errors"] else "healthy",
            cycle_ms=int((monotonic() - sup_start) * 1000),
            items_processed=3 - len(summary["errors"]),
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run a single supervised pass and exit")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between cycles when looping")
    parser.add_argument("--execute-autopilot", action="store_true")
    parser.add_argument("--execute-delivery", action="store_true")
    parser.add_argument("--execute-refill", action="store_true")
    parser.add_argument("--execute-cleanup", action="store_true")
    args = parser.parse_args()
    init_db()
    from app.services.profiles_service import list_active_workspace_ids

    while True:
        with SessionLocal() as db:
            workspaces = list_active_workspace_ids(db)
        if not workspaces:
            print(json.dumps({"status": "no_workspace"}))
            if args.once:
                return
        else:
            results = {}
            for workspace in workspaces:
                results[workspace] = run_supervised_pass(
                    SessionLocal,
                    workspace,
                    execute_autopilot=args.execute_autopilot,
                    execute_delivery=args.execute_delivery,
                    execute_refill=args.execute_refill,
                    execute_cleanup_flag=args.execute_cleanup,
                )
            output = results[workspaces[0]] if len(workspaces) == 1 else {"profiles": results}
            print(json.dumps(output, default=str), flush=True)
            if args.once:
                return
        sleep(max(5, args.interval))


if __name__ == "__main__":
    main()
