"""Operator observations never assert a provider receipt or publication."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import SourceObservation as Observation, Video

MAX_DAYS = {"trend_data": 7, "historical_analytics": 90, "audience_profile": 90}


def latest(db, video):
    for kind in MAX_DAYS:
        row = db.scalar(select(Observation).join(Video).where(
            Video.id == video.id, Video.workspace_id == video.workspace_id,
            Observation.kind == kind).order_by(Observation.version.desc()).limit(1))
        if row:
            yield row


def active(row, now):
    start = row.observed_at.replace(tzinfo=timezone.utc)
    end = row.expires_at.replace(tzinfo=timezone.utc)
    return (row.withdrawn_at is None and start <= now < end
            and end - start <= timedelta(days=MAX_DAYS[row.kind]))


def evidence(db, video, now=None):
    now = now or datetime.now(timezone.utc)
    return tuple(dict(source=row.kind, reference=f"observation:{row.id}",
                      description=f"Operator observation dated {row.observed_at.date()} UTC. "
                                  f"{row.description}")
                 for row in latest(db, video) if active(row, now))


def references_current(db, video, payload, now=None):
    refs = payload.get("observation_references")
    if refs is None:
        return "observation_references" not in payload
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        return False
    current = {item["reference"] for item in evidence(db, video, now)}
    return len(set(refs)) == len(refs) and set(refs) <= current
