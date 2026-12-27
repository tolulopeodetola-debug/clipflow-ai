"""Standalone lifecycle worker for idle replenishment and daily retention cleanup.

Defaults to read-only dry-run mode. Explicit --execute-refill or --execute-cleanup
flags are required to enqueue jobs or delete expired verified artifacts.
"""
import argparse
import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).resolve().parents[2] / ".env")

from app.workers.profile_pool import add_concurrency_argument, run_profiles
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.services.auto_sourcing_service import run_auto_sourcing
from app.services.quarantine_service import execute_quarantine_purge
from app.services.replenishment_service import run_replenishment
from app.services.retention_service import execute_cleanup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run a single lifecycle pass and exit")
    parser.add_argument(
        "--execute-refill",
        action="store_true",
        help="Allow enqueueing one authorized upload when idle conditions are met",
    )
    parser.add_argument(
        "--execute-cleanup",
        action="store_true",
        help="Allow deleting verified expired files after writing audit tombstones",
    )
    add_concurrency_argument(parser)
    args = parser.parse_args()
    init_db()
    from app.services.profiles_service import list_active_workspace_ids

    with SessionLocal() as db:
        workspaces = list_active_workspace_ids(db)
    if not workspaces:
        print(json.dumps({"status": "no_workspace"}))
        return

    def cycle(workspace):
        with SessionLocal.begin() as db:
            refill_result = run_replenishment(db, workspace, dry_run=not args.execute_refill)
            cleanup_result = execute_cleanup(db, workspace, dry_run=not args.execute_cleanup)
            quarantine_result = execute_quarantine_purge(db, workspace, dry_run=not args.execute_cleanup)
        auto_sourcing_result = run_auto_sourcing(SessionLocal, workspace, dry_run=not args.execute_refill)
        return {
            "refill": refill_result,
            "auto_sourcing": auto_sourcing_result,
            "cleanup": cleanup_result,
            "quarantine_purge": quarantine_result,
        }

    per_profile = run_profiles(SessionLocal, workspaces, cycle, args.concurrency)
    output = per_profile[workspaces[0]] if len(workspaces) == 1 else {"profiles": per_profile}
    print(json.dumps(output, default=str))


if __name__ == "__main__":
    main()
