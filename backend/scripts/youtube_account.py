"""Explicit local OAuth operations only. This command cannot upload media."""
import argparse
import json
import logging
from pathlib import Path
from dotenv import load_dotenv
from uuid import UUID

from datetime import datetime, timezone

from sqlalchemy import select

from app.api.operator import owner
from app.db.init_db import init_db
from app.db.session import SessionLocal
from app.models import Destination, DestinationConnection, ExportPlan
from app.services.delivery_adapter import reconcile
from app.services.delivery_journal import DeliveryBlocked
from app.services.youtube_delivery import recovery_adapter
from app.services.youtube_metrics import counters, verified_video
from app.services.youtube_auth import Account, Binding, SCOPES, YouTubeError, client, keychain


def _sync_connection(target, status, *, error=None):
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        conn = db.get(DestinationConnection, target.destination)
        if conn is None:
            conn = DestinationConnection(
                destination_id=target.destination,
                workspace_id=target.workspace,
                platform="YouTube Shorts",
                granted_scopes_json=[],
                updated_at=now,
            )
        conn.status = status
        conn.external_account_id = target.channel if status == "connected" else None
        conn.credential_ref = target.key if status == "connected" else None
        conn.granted_scopes_json = sorted(SCOPES) if status == "connected" else []
        if status == "connected":
            conn.last_verified_at = now
        conn.last_error = error[:300] if error else None
        conn.updated_at = now
        db.add(conn)


def binding(db, destination_id, channel):
    profile = db.scalar(select(Destination).where(Destination.id == str(destination_id),
                        Destination.workspace_id == owner(db), Destination.platform == "YouTube Shorts"))
    if not profile:
        raise YouTubeError("YouTube destination unavailable in this workspace.")
    return Binding(profile.workspace_id, profile.id, channel, profile.handle)


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["connect", "check", "disconnect", "cleanup-revoked", "metrics", "reconcile"],
    )
    parser.add_argument("destination", type=UUID)
    parser.add_argument("channel")
    parser.add_argument("--plan", type=UUID, help="Export plan ID for metrics or reconciliation")
    parser.add_argument("--save", action="store_true", help="Persist fetched metrics snapshot locally")
    args = parser.parse_args()
    if (args.action in ("metrics","reconcile")) != (args.plan is not None):
        parser.error("--plan is required only for metrics or reconciliation")
    if args.save and args.action != "metrics":
        parser.error("--save is valid only with metrics")
    logging.disable(logging.CRITICAL)
    init_db()
    try:
        with SessionLocal() as db:
            target = binding(db, args.destination, args.channel)
            if args.action == "metrics":
                remote = verified_video(db, target, args.plan)
        with client() as http:
            account = Account(target, http, keychain())
            if args.action == "metrics":
                payload = counters(account, remote)
                if args.save:
                    from datetime import datetime
                    from app.services.analytics_feedback import AnalyticsSnapshotError, record_snapshot
                    try:
                        with SessionLocal.begin() as db:
                            record_snapshot(
                                db,
                                target.workspace,
                                plan_id=str(args.plan),
                                observed_at=datetime.fromisoformat(payload["observed_at"]),
                                views=payload["views"],
                                likes=payload["likes"],
                                comments=payload["comments"],
                                retention_pct=payload["retention"],
                                source="provider_api",
                            )
                    except AnalyticsSnapshotError as exc:
                        raise DeliveryBlocked(str(exc)) from exc
                print(json.dumps(payload))
                return
            if args.action == "reconcile":
                with SessionLocal() as db:
                    plan = db.get(ExportPlan,str(args.plan))
                    if not plan:
                        raise DeliveryBlocked("Plan unavailable.")
                    adapter = recovery_adapter(account,plan)
                result = reconcile(SessionLocal,target.workspace,str(args.plan),adapter)
                print("Delivery state",result["state"])
                return
            if args.action == "connect":
                account.connect()
                _sync_connection(target, "connected")
            elif args.action == "check":
                account.access()
                _sync_connection(target, "connected")
            elif args.action == "cleanup-revoked":
                with SessionLocal() as db:
                    plan_ids = db.scalars(
                        select(ExportPlan.id).where(ExportPlan.destination_id == target.destination)
                    ).all()
                account.cleanup_revoked(plan_ids)
                _sync_connection(target, "revoked", error="Cleared local grant after external revocation.")
            else:
                account.disconnect()
                _sync_connection(target, "disconnected")
    except (YouTubeError, DeliveryBlocked) as exc:
        raise SystemExit(str(exc)) from None
    messages = {
        "disconnect": "Grant revoked.",
        "cleanup-revoked": "Local grant and session keys cleared.",
    }
    print(messages.get(args.action, "Channel ownership and scopes verified."))


if __name__ == "__main__":
    main()
