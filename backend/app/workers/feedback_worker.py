"""Opt-in provider reads for verified posts. Never fabricate missed observations."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from time import sleep

from sqlalchemy import select

from app.api.operator import owner
from app.db.session import SessionLocal
from app.models import DeliveryEvent, Destination, ExportPlan, MetricSnapshot
from app.services.analytics_feedback import _as_utc
from app.services.delivery_journal import latest
from app.services.provider_registry import sync_plan_metrics

HOURS = (1, 24, 168, 720)


def due(db, workspace, now):
    rows = db.scalars(select(DeliveryEvent).join(ExportPlan, ExportPlan.id == DeliveryEvent.plan_id)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .where(Destination.workspace_id == workspace, Destination.platform != "TikTok",
               DeliveryEvent.state == "verified").order_by(DeliveryEvent.recorded_at))
    for event in rows:
        if not event.remote_id or latest(db, event.plan_id).id != event.id:
            continue
        start = _as_utc(event.recorded_at)
        hour = max((h for h in HOURS if start + timedelta(hours=h) <= now), default=None)
        if hour and not db.scalar(select(MetricSnapshot.id).where(
                MetricSnapshot.workspace_id == workspace, MetricSnapshot.plan_id == event.plan_id,
                MetricSnapshot.remote_id == event.remote_id,
                MetricSnapshot.observed_at >= start + timedelta(hours=hour),
                MetricSnapshot.observed_at <= now)):
            yield dict(plan_id=event.plan_id, hours=hour)


def run_cycle(factory, workspace, *, execute=False, now=None, limit=10, offset=0):
    now = now or datetime.now(timezone.utc)
    with factory() as db:
        jobs = list(due(db, workspace, now))
    offset %= max(1, len(jobs))
    report = dict(due=len(jobs), batch=(jobs[offset:] + jobs[:offset])[:limit], synced=0, failed=[])
    if execute:
        for job in report["batch"]:
            from app.services.worker_controls import paused
            if paused("feedback"):
                report["paused"] = True
                break
            try:
                with factory.begin() as db:
                    sync_plan_metrics(db, workspace, job["plan_id"])
                report["synced"] += 1
            except Exception:
                # Provider messages can contain credentials. Report only local plan IDs.
                report["failed"].append(job["plan_id"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    offset = 0
    while True:
        with SessionLocal() as db:
            workspace = owner(db)
        if not workspace:
            return
        report = run_cycle(SessionLocal, workspace, execute=args.execute, offset=offset)
        print(json.dumps(report), flush=True)
        if not args.watch:
            return
        offset += len(report["failed"])
        sleep(900)


if __name__ == "__main__":
    main()
