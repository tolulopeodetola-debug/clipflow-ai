"""Bounded delivery worker for due scheduled plans and pending receipt reconciliation.

Defaults strictly to read-only dry-run mode. Execution requires BOTH --execute
and CLIPFLOW_LIVE_PUBLISHING_ENABLED=1. Reconciles pending receipts before any
new submission to prevent double posting.
"""
import argparse
from datetime import datetime, timezone
import json

from sqlalchemy import select

from app.workers.profile_pool import add_concurrency_argument, run_profiles
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.models import Destination, DestinationConnection, ExportPlan
from app.services.delivery_journal import DeliveryBlocked, MAX_ATTEMPTS, latest as latest_delivery
from app.services.meta_delivery import MetaError
from app.services.provider_registry import (
    dispatch_plan,
    live_publishing_enabled,
    reconcile_plan,
)
from app.services.x_delivery import XError
from app.services.youtube_auth import YouTubeError


def run_delivery_cycle(
    factory,
    workspace: str,
    *,
    execute: bool = False,
    now: datetime | None = None,
    limit: int = 10,
    http=None,
    store=None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    from app.services.plan_decisions import approval_expiry, current, mode
    reconcile_candidates = []
    dispatch_candidates = []

    with factory() as db:
        rows = db.execute(
            select(ExportPlan, Destination, DestinationConnection)
            .join(Destination, Destination.id == ExportPlan.destination_id)
            .outerjoin(DestinationConnection, DestinationConnection.destination_id == Destination.id)
            .where(Destination.workspace_id == workspace, ExportPlan.status == "planned")
            .order_by(ExportPlan.planned_at.asc())
        ).all()
        for plan, dest, conn in rows:
            prior = latest_delivery(db, plan.id)
            connected = bool(conn and conn.status == "connected" and conn.external_account_id)
            if prior and prior.state in {"submitting", "unknown", "accepted"}:
                reconcile_candidates.append({
                    "plan_id": plan.id,
                    "platform": dest.platform,
                    "state": prior.state,
                    "connected": connected,
                })
                continue
            if prior and prior.state in {"verified", "rejected", "denied", "expired", "exhausted"}:
                continue
            if prior and prior.state == "retry_wait":
                if (
                    not prior.retry_after
                    or prior.retry_after.replace(tzinfo=timezone.utc) > now
                    or prior.attempt >= MAX_ATTEMPTS
                ):
                    continue
            due = plan.planned_at.replace(tzinfo=timezone.utc) <= now
            decision = current(db, plan.id)
            if due and mode(decision) == "automatic" and now < approval_expiry(plan, decision):
                dispatch_candidates.append({
                    "decision_id": decision.id,
                    "plan_id": plan.id,
                    "platform": dest.platform,
                    "connected": connected,
                    "manual_only": dest.platform == "TikTok",
                })

    reconciled = []
    dispatched = []
    errors = []

    if execute:
        for item in reconcile_candidates[:limit]:
            if not item["connected"]:
                continue
            try:
                res = reconcile_plan(factory, workspace, item["plan_id"], http=http, store=store)
                reconciled.append({"plan_id": item["plan_id"], "state": res["state"]})
            except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
                errors.append({"plan_id": item["plan_id"], "action": "reconcile", "error": str(exc)})

        if live_publishing_enabled():
            for item in dispatch_candidates[:limit]:
                if not item["connected"] or item["manual_only"]:
                    continue
                try:
                    res = dispatch_plan(factory, workspace, item["plan_id"], expected_decision_id=item["decision_id"], http=http, store=store)
                    dispatched.append({"plan_id": item["plan_id"], "state": res["state"]})
                except (DeliveryBlocked, YouTubeError, MetaError, XError) as exc:
                    errors.append({"plan_id": item["plan_id"], "action": "dispatch", "error": str(exc)})

    return {
        "as_of": now.isoformat(),
        "dry_run": not execute,
        "live_publishing_enabled": live_publishing_enabled(),
        "pending_reconciliation": reconcile_candidates[:limit],
        "due_plans": dispatch_candidates[:limit],
        "reconciled": reconciled,
        "dispatched": dispatched,
        "errors": errors,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Run a single delivery pass and exit")
    parser.add_argument("--execute", action="store_true", help="Execute reconciliation and authorized dispatch")
    parser.add_argument("--limit", type=int, default=10, help="Maximum items per pass")
    add_concurrency_argument(parser)
    args = parser.parse_args()
    init_db()
    from app.services.profiles_service import list_active_workspace_ids

    with SessionLocal() as db:
        workspaces = list_active_workspace_ids(db)
    if not workspaces:
        print(json.dumps({"status": "no_workspace"}))
        return
    per_profile = run_profiles(
        SessionLocal, workspaces,
        lambda ws: run_delivery_cycle(SessionLocal, ws, execute=args.execute, limit=args.limit),
        args.concurrency,
    )
    output = per_profile[workspaces[0]] if len(workspaces) == 1 else {"profiles": per_profile}
    print(json.dumps(output, default=str))


if __name__ == "__main__":
    main()
