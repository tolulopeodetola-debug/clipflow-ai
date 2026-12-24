"""YouTube-specific adapter. No route or worker registers it for automatic dispatch."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from app.services.delivery_adapter import Receipt
from app.services.delivery_journal import DeliveryBlocked
from app.services.youtube_auth import API, YouTubeError, data, request, vault
from app.services.youtube_discovery import VIDEO

UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"


@dataclass(frozen=True)
class Upload:
    plan: str
    handoff: str
    path: Path
    digest: str
    title: str
    description: str
    privacy: str
    made_for_kids: bool
    synthetic_media: bool
    plan_revision: str = ""

    def metadata(self):
        if (not self.title.strip() or len(self.title) > 100 or len(self.description.encode()) > 5000
                or any(c in self.title+self.description for c in "<>")
                or self.privacy not in {"private", "unlisted", "public"}
                or type(self.made_for_kids) is not bool or type(self.synthetic_media) is not bool):
            raise DeliveryBlocked("Explicit valid YouTube metadata and audience choices are required.")
        return {"snippet":{"title":self.title, "description":self.description},
                "status":{"privacyStatus":self.privacy, "selfDeclaredMadeForKids":self.made_for_kids,
                          "containsSyntheticMedia":self.synthetic_media}}


def checked_location(url):
    if not isinstance(url,str) or not url.startswith(UPLOAD+"?") or urlsplit(url).fragment:
        raise DeliveryBlocked("Unexpected YouTube upload location.")
    return url


@dataclass(frozen=True)
class Recovery:
    plan: str
    handoff: str
    digest: str
    privacy: str


def recovery_adapter(account, plan):
    if plan.destination_id != account.binding.destination:
        raise DeliveryBlocked("YouTube destination mismatch.")
    key = account.binding.key + "/session/" + plan.id
    try:
        saved = json.loads(vault(account.store,"get_password",key) or "{}")
        if (saved["channel"] != account.binding.channel or saved["handoff"] != plan.handoff_id
                or saved["privacy"] not in ("private","unlisted","public")
                or saved["revision"] != plan.updated_at.isoformat()):
            raise DeliveryBlocked("YouTube recovery binding changed.")
        return YouTubeAdapter(account,Recovery(plan.id,plan.handoff_id,saved["digest"],saved["privacy"]))
    except (ValueError, KeyError, TypeError):
        raise DeliveryBlocked("No valid YouTube recovery state.") from None


class YouTubeAdapter:
    def __init__(self, account, upload):
        self.account = account
        self.upload = upload
        self.key = account.binding.key + "/session/" + upload.plan

    def check(self, plan, destination):
        if (plan != self.upload.plan or destination != self.account.binding.destination):
            raise DeliveryBlocked("YouTube destination or plan mismatch.")

    def receipt(self, outcome, remote=None, delay=0):
        return Receipt(self.upload.plan,self.account.binding.destination,outcome,remote,delay)

    def complete(self, response):
        if response.status_code in (200,201):
            try:
                item = response.json()
                if isinstance(item,dict) and isinstance(item.get("id"),str) and VIDEO.fullmatch(item["id"]):
                    return self.receipt("accepted",item["id"])
            except ValueError:
                pass
        return self.receipt("unknown")

    def submit(self, request_id, destination_id, handoff_id):
        self.check(request_id,destination_id)
        spec = self.upload
        if (not isinstance(spec,Upload) or handoff_id != spec.handoff
                or spec.path.is_symlink() or not spec.path.is_file()):
            raise DeliveryBlocked("Handoff or media unavailable.")
        metadata = spec.metadata()
        if vault(self.account.store,"get_password",self.key):
            raise DeliveryBlocked("Reconcile the existing upload session.")
        with spec.path.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest() != spec.digest:
                raise DeliveryBlocked("Media changed after authorization.")
            length = stream.seek(0,2)
            if not length:
                raise DeliveryBlocked("Empty upload.")
            stream.seek(0)
            headers = {"Authorization":"Bearer "+self.account.access()}
            response = request(self.account.http,"POST",UPLOAD,
                params={"part":"snippet,status","uploadType":"resumable","notifySubscribers":"false"},
                headers={**headers,"X-Upload-Content-Type":"video/mp4","X-Upload-Content-Length":str(length)},
                json=metadata)
            if response.status_code in (401,403):
                return self.receipt("expired" if response.status_code == 401 else "denied")
            if response.status_code == 429:
                wait = response.headers.get("retry-after","60")
                if wait.isdecimal() and len(wait) <= 5 and int(wait) <= 86400:
                    return self.receipt("throttled",delay=int(wait))
            if response.status_code != 200:
                return self.receipt("unknown")
            url = checked_location(response.headers.get("location"))
            vault(self.account.store,"set_password",self.key,json.dumps({
                "url":url, "length":length, "channel":self.account.binding.channel,
                "digest":spec.digest, "handoff":spec.handoff, "privacy":spec.privacy,
                "revision":spec.plan_revision}))
            try:
                result = request(self.account.http,"PUT",url,headers={**headers,"Content-Type":"video/mp4",
                    "Content-Length":str(length)},content=stream)
            except YouTubeError:
                return self.receipt("unknown")
            return self.complete(result)

    def lookup(self, request_id, destination_id, remote_id):
        self.check(request_id,destination_id)
        headers = {"Authorization":"Bearer "+self.account.access()}
        if remote_id is None:
            try:
                session = json.loads(vault(self.account.store,"get_password",self.key) or "{}")
                url = checked_location(session["url"])
                length = session["length"]
                if (session["channel"] != self.account.binding.channel
                        or session["digest"] != self.upload.digest or type(length) is not int or length <= 0
                        or session["handoff"] != self.upload.handoff or session["privacy"] != self.upload.privacy):
                    raise DeliveryBlocked("YouTube session does not match the approved request.")
            except (ValueError, KeyError, TypeError):
                raise DeliveryBlocked("No valid YouTube recovery session.") from None
            response = request(self.account.http,"PUT",url,headers={**headers,
                "Content-Length":"0","Content-Range":f"bytes */{length}"},content=b"")
            return self.complete(response)
        if not VIDEO.fullmatch(remote_id):
            raise DeliveryBlocked("Invalid YouTube receipt ID.")
        response = request(self.account.http,"GET",API+"videos",
            params={"id":remote_id,"part":"snippet,status"},headers=headers)
        items = data(response).get("items")
        if not isinstance(items,list) or len(items)!=1 or not isinstance(items[0],dict):
            return self.receipt("unknown")
        video = items[0]
        snippet, status = video.get("snippet"), video.get("status")
        if (video.get("id") != remote_id or not isinstance(snippet,dict) or not isinstance(status,dict)
                or snippet.get("channelId") != self.account.binding.channel):
            return self.receipt("unknown")
        if status.get("uploadStatus") in ("failed","rejected","deleted"):
            return self.receipt("rejected",remote_id)
        if (status.get("uploadStatus") == "processed" and status.get("privacyStatus") == "public"
                and self.upload.privacy == "public"):
            return self.receipt("verified",remote_id)
        return self.receipt("unknown")


def prepare(db, workspace, plan, privacy, made_for_kids, synthetic_media):
    """Produce a source-bound preview. This does not grant permission to dispatch."""
    from datetime import timezone
    from app.api.distribution import validate_handoff
    from app.models import ClipAsset, Destination, PublishingHandoff
    from app.services.delivery_journal import latest

    previous = latest(db,plan.id) if plan else None
    if not plan or plan.status != "planned" or (previous and previous.state != "retry_wait"):
        raise DeliveryBlocked("An active, unsubmitted plan is required.")
    account = db.get(Destination, plan.destination_id)
    if (not account or account.workspace_id != workspace
            or account.platform != "YouTube Shorts"):
        raise DeliveryBlocked("YouTube destination unavailable.")
    handoff = db.get(PublishingHandoff, plan.handoff_id)
    path = validate_handoff(db, workspace, handoff, plan.planned_at.replace(tzinfo=timezone.utc))
    clip = db.get(ClipAsset, handoff.clip_asset_id)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream,"sha256").hexdigest()
    upload = Upload(plan.id, handoff.id, path, digest, clip.title, clip.description or "",
                    privacy, made_for_kids, synthetic_media, plan.updated_at.isoformat())
    upload.metadata()
    return upload


def submit_approved(factory, account, approved, authorize):
    """Require an independent grant for the exact account and current preview."""
    from app.models import Destination
    from app.services.delivery_adapter import submit

    binding = account.binding

    def check(db, plan):
        if plan.destination_id != binding.destination:
            return False
        destination = db.get(Destination,plan.destination_id)
        if destination.handle != binding.handle:
            return False
        current = prepare(db,binding.workspace,plan,approved.privacy,approved.made_for_kids,
                          approved.synthetic_media)
        return current == approved and authorize(binding, current) is True

    return submit(factory,binding.workspace,approved.plan,YouTubeAdapter(account,approved),check)
