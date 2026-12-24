"""Bounded, user-initiated public metadata lookups. No media or OAuth access."""
import html
import os
import re
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

CHANNEL = re.compile(r"UC[A-Za-z0-9_-]{22}")
VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
BASE = "https://youtube.googleapis.com/youtube/v3/"


def configured():
    return (os.getenv("CLIPFLOW_YOUTUBE_DISCOVERY") == "1"
            and bool(os.getenv("YOUTUBE_API_KEY", "").strip()))


def request_items(resource, **params):
    if not configured():
        raise HTTPException(503, "YouTube search is disabled or missing a server key.")
    try:
        response = httpx.get(BASE + resource, params=params, timeout=10,
                             headers={"X-Goog-Api-Key": os.environ["YOUTUBE_API_KEY"].strip()},
                             follow_redirects=False, trust_env=False)
        if response.status_code in (403, 429):
            raise HTTPException(503, "YouTube refused access. Check API permissions and quota.")
        response.raise_for_status()
        items = response.json().get("items", [])
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise ValueError
        return items
    except (httpx.HTTPError, ValueError, AttributeError, UnicodeError):
        raise HTTPException(502, "YouTube metadata could not be loaded.") from None


def resolve(reference):
    if "://" in reference:
        try:
            u = urlsplit(reference)
        except ValueError:
            raise HTTPException(422, "Invalid channel URL.") from None
        path = u.path.strip("/")
        if (u.scheme != "https" or u.netloc not in {"youtube.com", "www.youtube.com", "m.youtube.com"}
                or not (path.startswith("@") or path.startswith("channel/"))):
            raise HTTPException(422, "Enter a YouTube channel URL, handle or name.")
        reference = path.removeprefix("channel/")
        if not (reference.startswith("@") or CHANNEL.fullmatch(reference)):
            raise HTTPException(422, "Invalid channel reference.")
    if CHANNEL.fullmatch(reference):
        return reference, []
    if reference.startswith("@"):
        if not re.fullmatch(r"@[\w.\-·]{1,100}", reference):
            raise HTTPException(422, "Invalid YouTube handle.")
        rows = request_items("channels", part="id", forHandle=reference)
        if not rows or not CHANNEL.fullmatch(str(rows[0].get("id", ""))):
            raise HTTPException(404, "No channel matched this handle.")
        return rows[0]["id"], []
    if any(c in reference for c in "/?&=#"):
        raise HTTPException(422, "Use a creator name, channel ID or handle.")
    rows = request_items("search", part="snippet", type="channel", q=reference, maxResults=5)
    choices = []
    for row in rows:
        snippet = row.get("snippet") or {}
        channel = snippet.get("channelId", "") if isinstance(snippet, dict) else ""
        if CHANNEL.fullmatch(str(channel)) and isinstance(snippet.get("title"), str):
            choices.append({"id": channel, "title": html.unescape(snippet["title"])})
    return None, choices


def stamp(day):
    return datetime.combine(day, time.min, timezone.utc).isoformat().replace("+00:00", "Z")


def search(reference, start: date | None, end: date | None, order):
    if (start and end and start > end) or end == date.max:
        raise HTTPException(422, "Choose a valid publication date range.")
    channel, choices = resolve(reference)
    if not channel:
        return {"channels": choices, "videos": []}
    filters = {}
    if start:
        filters["publishedAfter"] = stamp(start)
    if end:
        filters["publishedBefore"] = stamp(end + timedelta(days=1))
    rows = request_items("search", part="snippet", channelId=channel, type="video",
                         order=order, maxResults=20, **filters)
    ids = []
    for row in rows:
        identity = row.get("id")
        key = identity.get("videoId") if isinstance(identity, dict) else None
        if isinstance(key, str) and VIDEO.fullmatch(key) and key not in ids:
            ids.append(key)
    details = request_items("videos", part="snippet,statistics,status", id=",".join(ids)) if ids else []
    by_id = {v["id"]: v for v in details if isinstance(v.get("id"), str)}
    videos = []
    for key in ids:
        record = by_id.get(key, {})
        try:
            snippet = record["snippet"]
            if snippet["channelId"] != channel or record["status"]["privacyStatus"] != "public":
                continue
            published = datetime.fromisoformat(snippet["publishedAt"])
            if not published.tzinfo:
                continue
            day = published.astimezone(timezone.utc).date()
            if (start and day < start) or (end and day > end):
                continue
            title = html.unescape(snippet["title"])
            creator = html.unescape(snippet["channelTitle"])
            views = record.get("statistics", {}).get("viewCount")
            videos.append({"id": key, "channel_id": channel, "title": title, "creator": creator,
                           "published_at": published, "views": int(views) if isinstance(views, str)
                           and re.fullmatch(r"[0-9]{1,15}", views) else None})
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            continue
    return {"channels": [], "videos": videos}
