"""Local import registry. Never fetch unverified links or retain URL secrets."""
from io import BytesIO
import re
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from sqlalchemy import select
from app.models import SourceEntry

MAX_ROWS = 500
MAX_BYTES = 2 * 1024 * 1024


def canonical(link):
    if len(link) > 2048 or any(c.isspace() for c in link):
        raise ValueError
    u = urlsplit(link)
    if u.scheme != "https" or not u.hostname or u.username is not None or u.port:
        raise ValueError
    host = u.hostname.removeprefix("www.")
    parts = u.path.strip("/").split("/")
    query = parse_qs(u.query, max_num_fields=50)
    if host in ("youtube.com", "m.youtube.com", "youtu.be"):
        key = (parts[0] if host == "youtu.be" and len(parts) == 1 else
               query.get("v", [""])[0] if parts == ["watch"] else
               parts[1] if len(parts) == 2 and parts[0] in ("shorts", "live", "embed") else "")
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
            return "youtube", "youtube:" + key
    if host == "drive.google.com":
        key = (parts[2] if parts[:2] == ["file", "d"] and len(parts) >= 3
               else query.get("id", [""])[0] if parts == ["open"] else "")
        if re.fullmatch(r"[A-Za-z0-9_-]{10,200}", key):
            return "drive", "drive:" + key
    patterns = {
        "instagram.com": ("instagram", r"/(?:reel|p)/([\w-]+)"),
        "tiktok.com": ("tiktok", r"/@[^/]+/video/(\d+)"),
        "facebook.com": ("facebook", r"/reel/(\d+)"),
        "x.com": ("x", r"/[^/]+/status/(\d+)"),
        "twitter.com": ("x", r"/[^/]+/status/(\d+)"),
        "threads.net": ("threads", r"/@[^/]+/post/([\w-]+)"),
        "threads.com": ("threads", r"/@[^/]+/post/([\w-]+)"),
    }
    if host in patterns:
        platform, pattern = patterns[host]
        match = re.fullmatch(pattern, u.path.rstrip("/"), flags=re.ASCII)
        if match and len(match[1]) <= 200:
            return platform, platform + ":" + match[1]
    raise ValueError


def spreadsheet(data):
    """Read literal A–C cells on sheet1. No macros, formulas or external references."""
    if len(data) > MAX_BYTES:
        raise ValueError
    with ZipFile(BytesIO(data)) as archive:
        files = archive.infolist()
        if len(files) > 200 or sum(f.file_size for f in files) > 12 * MAX_BYTES:
            raise ValueError

        def xml(name):
            raw = archive.read(name)
            if len(raw) > 4 * MAX_BYTES or b"\x00" in raw or b"<!" in raw:
                raise ValueError
            return ET.fromstring(raw.decode("utf-8-sig"))

        def literal(node):
            return "".join(t.text or "" for t in node.findall(".//{*}t")).strip()

        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = [literal(si) for si in xml("xl/sharedStrings.xml").findall("{*}si")]
        rows = []
        sheet = xml("xl/worksheets/sheet1.xml")
        for i, row in enumerate(sheet.findall("{*}sheetData/{*}row"), 1):
            number = int(row.get("r", i))
            if not 1 <= number <= 1048576 or len(rows) >= MAX_ROWS:
                raise ValueError
            values = ["", "", ""]
            try:
                for cell in row.findall("{*}c"):
                    col = re.fullmatch(r"([ABC])[0-9]+", cell.get("r", ""))
                    if not col:
                        continue
                    if cell.find("{*}f") is not None:
                        raise ValueError
                    value = cell.findtext("{*}v", "")
                    if cell.get("t") == "s":
                        if not value.isdecimal():
                            raise ValueError
                        value = strings[int(value)]
                    elif cell.get("t") == "inlineStr":
                        value = literal(cell)
                    values[ord(col[1])-65] = value.strip()
            except (ValueError, IndexError):
                values = ["", "", ""]
            if i == 1 and values[0].lower() in ("url", "link", "source url"):
                continue
            rows.append((number, *values))
        if not rows:
            raise ValueError
        return rows


def register(db, workspace_id, batch_id, method, number, link, creator="", niche="", video=None):
    entry = SourceEntry(workspace_id=workspace_id, batch_id=batch_id, method=method,
                        row_number=number, status="invalid", detail="Invalid or unsupported source.")
    try:
        if max(len(creator), len(niche)) > 200:
            raise ValueError
        platform, identity = ("local", link) if video else canonical(link.strip())
    except ValueError:
        db.add(entry)
        db.flush()
        return entry
    original = db.scalar(select(SourceEntry).where(
        SourceEntry.workspace_id == workspace_id, SourceEntry.identity == identity,
        SourceEntry.duplicate_of.is_(None)).order_by(SourceEntry.created_at))
    entry.creator, entry.niche = creator or None, niche or None
    entry.platform, entry.identity = platform, identity
    entry.video_id = video.id if video else None
    if original:
        entry.status, entry.duplicate_of = "duplicate", original.id
        entry.detail = "Already registered. No automatic acquisition."
    elif video:
        entry.status, entry.detail = "uploaded", "Local file recorded."
    else:
        entry.status = "blocked"
        entry.detail = ("Import from Drive or link an authorized upload." if platform == "drive"
                        else "Provider access unavailable. Attach an authorized local upload.")
    db.add(entry)
    db.flush()
    return entry
