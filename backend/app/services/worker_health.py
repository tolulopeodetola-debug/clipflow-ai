"""Worker heartbeat registry and operator alert dispatcher (optional HTTPS webhook)."""
from datetime import datetime, timedelta, timezone
import os
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.models import OperationalAlert, WorkerHeartbeat

KNOWN_WORKERS = ("processing", "autopilot", "delivery", "lifecycle", "supervisor")
DEFAULT_STALE_SECONDS = 180


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def record_heartbeat(
    db,
    worker_name: str,
    *,
    status: str = "healthy",
    cycle_ms: int = 0,
    items_processed: int = 0,
    error: str | None = None,
    metadata: dict | None = None,
    now: datetime | None = None,
) -> WorkerHeartbeat:
    if worker_name not in KNOWN_WORKERS:
        raise ValueError(f"Unknown worker: {worker_name}")
    now = now or datetime.now(timezone.utc)
    # Concurrent first passes can race to create the shared heartbeat.
    if db.get_bind().dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
        db.execute(insert(WorkerHeartbeat).values(worker_name=worker_name)
                   .on_conflict_do_nothing(index_elements=["worker_name"]))
    row = db.get(WorkerHeartbeat, worker_name)
    if row is None:
        row = WorkerHeartbeat(worker_name=worker_name)
    row.status = status
    row.pid = os.getpid()
    row.last_seen_at = now
    row.last_cycle_ms = max(0, int(cycle_ms))
    row.items_processed = max(0, int(items_processed))
    row.last_error = error[:500] if error else None
    row.metadata_json = dict(metadata or {})
    db.add(row)
    db.flush()
    return row


def list_worker_health(
    db,
    *,
    now: datetime | None = None,
    stale_seconds: int = DEFAULT_STALE_SECONDS,
) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    rows = {r.worker_name: r for r in db.scalars(select(WorkerHeartbeat)).all()}
    out = []
    for name in KNOWN_WORKERS:
        row = rows.get(name)
        if row is None:
            out.append({
                "worker_name": name,
                "status": "not_started",
                "stale": False,
                "pid": None,
                "last_seen_at": None,
                "last_cycle_ms": None,
                "items_processed": 0,
                "last_error": None,
            })
            continue
        seen = _as_utc(row.last_seen_at)
        stale = (now - seen) > timedelta(seconds=stale_seconds) and row.status != "stopped"
        effective = "stale" if stale and row.status == "healthy" else row.status
        out.append({
            "worker_name": name,
            "status": effective,
            "mode": (row.metadata_json or {}).get("mode", "unknown"),
            "stale": stale,
            "pid": row.pid,
            "last_seen_at": _utc(seen),
            "last_cycle_ms": row.last_cycle_ms,
            "items_processed": row.items_processed,
            "last_error": row.last_error,
        })
    return out


def _post_webhook(payload: dict, *, http: httpx.Client | None = None) -> bool:
    url = os.getenv("CLIPFLOW_ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or host in {"localhost", "127.0.0.1", "::1"} or parts.fragment:
        return False
    body = {
        "text": f"[ClipFlow AI · {payload['severity'].upper()}] ({payload['category']}) {payload['message']}",
        "content": f"[ClipFlow AI · {payload['severity'].upper()}] ({payload['category']}) {payload['message']}",
        "alert": payload,
    }
    try:
        if http is not None:
            res = http.post(url, json=body, timeout=5)
        else:
            with httpx.Client(timeout=5) as client:
                res = client.post(url, json=body)
        return 200 <= res.status_code < 300
    except (httpx.HTTPError, OSError, ValueError):
        return False


def serialize_alert(row: OperationalAlert) -> dict:
    return {
        "id": row.id,
        "severity": row.severity,
        "category": row.category,
        "message": row.message,
        "acknowledged_at": _utc(row.acknowledged_at),
        "created_at": _utc(row.created_at),
    }


def emit_alert(
    db,
    workspace: str,
    *,
    severity: str = "warning",
    category: str,
    message: str,
    http: httpx.Client | None = None,
) -> dict:
    if severity not in {"info", "warning", "critical"}:
        severity = "warning"
    row = OperationalAlert(
        workspace_id=workspace,
        severity=severity,
        category=category[:64],
        message=message[:500],
        created_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    payload = serialize_alert(row)
    webhook_sent = _post_webhook(payload, http=http)
    return {**payload, "webhook_sent": webhook_sent}


def list_alerts(
    db,
    workspace: str,
    *,
    include_acknowledged: bool = False,
    limit: int = 30,
) -> list[dict]:
    query = select(OperationalAlert).where(OperationalAlert.workspace_id == workspace)
    if not include_acknowledged:
        query = query.where(OperationalAlert.acknowledged_at.is_(None))
    rows = db.scalars(
        query.order_by(OperationalAlert.created_at.desc(), OperationalAlert.id.desc()).limit(limit)
    ).all()
    return [serialize_alert(r) for r in rows]


def acknowledge_alert(db, workspace: str, alert_id: str) -> dict | None:
    row = db.scalar(
        select(OperationalAlert).where(
            OperationalAlert.id == str(alert_id),
            OperationalAlert.workspace_id == workspace,
        )
    )
    if not row:
        return None
    if row.acknowledged_at is None:
        row.acknowledged_at = datetime.now(timezone.utc)
        db.add(row)
        db.flush()
    return serialize_alert(row)
