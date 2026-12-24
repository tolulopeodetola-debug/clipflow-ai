"""Read-only, ephemeral counters for an owned channel's verified publication."""
from datetime import datetime, timezone
import re

from app.models import Destination, ExportPlan, PublishingHandoff
from app.services.delivery_journal import latest
from app.services.youtube_auth import API, YouTubeError, data, request
from app.services.youtube_discovery import VIDEO


def verified_video(db, binding, plan_id):
    plan = db.get(ExportPlan, str(plan_id))
    if not plan or plan.destination_id != binding.destination:
        raise YouTubeError("No matching YouTube plan.")
    destination = db.get(Destination, plan.destination_id)
    handoff = db.get(PublishingHandoff, plan.handoff_id)
    event = latest(db, plan.id)
    if (not destination or destination.platform != "YouTube Shorts"
            or destination.workspace_id != binding.workspace or destination.handle != binding.handle
            or not handoff or handoff.workspace_id != binding.workspace
            or not event or event.state != "verified" or not VIDEO.fullmatch(event.remote_id or "")):
        raise YouTubeError("A verified YouTube publication is required.")
    return event.remote_id


def counters(account, remote_id):
    if not VIDEO.fullmatch(remote_id):
        raise YouTubeError("Invalid verified publication identity.")
    response = request(account.http, "GET", API+"videos",
        params={"id":remote_id, "part":"snippet,status,statistics"},
        headers={"Authorization":"Bearer "+account.access()})
    rows = data(response).get("items")
    if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
        raise YouTubeError("The provider did not confirm the publication.")
    row = rows[0]
    snippet, status, stats = row.get("snippet"), row.get("status"), row.get("statistics")
    if (row.get("id") != remote_id or not isinstance(snippet,dict)
            or snippet.get("channelId") != account.binding.channel or not isinstance(status,dict)
            or status.get("uploadStatus") != "processed" or status.get("privacyStatus") != "public"):
        raise YouTubeError("Publication ownership or visibility changed.")

    def count(key):
        value = stats.get(key) if isinstance(stats,dict) else None
        return int(value) if isinstance(value,str) and re.fullmatch(r"[0-9]{1,20}",value) else None

    return {"observed_at":datetime.now(timezone.utc).isoformat(),
            "views":count("viewCount"), "likes":count("likeCount"),
            "comments":count("commentCount"), "retention":None}
