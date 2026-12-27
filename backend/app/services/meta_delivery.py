"""Meta Graph & Threads delivery adapter (Instagram Reels, Facebook Reels, Threads).

Strict fail-closed adapter implementing delivery_adapter.Adapter:
- Allowlisted official HTTPS hosts only (graph.facebook.com, rupload.facebook.com, graph.threads.net).
- OAuth tokens stay strictly in macOS Keychain (never in SQLite, logs, or API responses).
- Instagram Reels & Threads require an explicit, verified HTTPS public media URL.
- Timeout or ambiguous responses return 'unknown' and require read-only lookup reconciliation.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import httpx

from app.services.delivery_adapter import Receipt
from app.services.delivery_journal import DeliveryBlocked
from app.services.provider_errors import classify_provider_error

GRAPH_API = "https://graph.facebook.com/v21.0/"
RUPLOAD_API = "https://rupload.facebook.com/video-upload/v21.0/"
THREADS_API = "https://graph.threads.net/v1.0/"
ALLOWED_HOSTS = frozenset({"graph.facebook.com", "rupload.facebook.com", "graph.threads.net"})
SERVICE = "ClipFlow.Meta.v1"
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")


class MetaError(RuntimeError):
    """Fixed, non-sensitive error safe for operator display."""


def keychain():
    try:
        from keyring.backends.macOS import Keyring
        return Keyring()
    except Exception:
        raise MetaError("The optional macOS Keychain backend is unavailable.") from None


def vault(store, operation, key, *values):
    try:
        return getattr(store, operation)(SERVICE, key, *values)
    except Exception:
        raise MetaError("Keychain operation failed.") from None


def checked_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ALLOWED_HOSTS or parts.fragment:
        raise MetaError("Unexpected Meta API endpoint.")
    return url


def checked_public_media_url(url: str | None) -> str:
    if not isinstance(url, str) or not url.strip():
        raise DeliveryBlocked("A publicly reachable HTTPS media URL is required for Instagram/Threads.")
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or not host
        or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
        or host.endswith(".local")
        or parts.fragment
    ):
        raise DeliveryBlocked("Media URL must be a public HTTPS URL without loopback hosts or fragments.")
    return url.strip()


@dataclass(frozen=True)
class MetaBinding:
    workspace: str
    destination: str
    platform: str
    account_id: str
    handle: str

    def __post_init__(self):
        if self.platform not in {"Instagram Reels", "Facebook Reels", "Threads"}:
            raise MetaError("Unsupported Meta destination platform.")
        if not ID_RE.fullmatch(self.account_id):
            raise MetaError("Invalid Meta account or Page ID.")

    @property
    def key(self) -> str:
        return f"{self.workspace}/{self.destination}"


@dataclass(frozen=True)
class MetaUpload:
    plan: str
    handoff: str
    path: Path
    digest: str
    caption: str
    public_media_url: str | None = None


class MetaAccount:
    def __init__(self, binding: MetaBinding, http: httpx.Client, store):
        self.binding = binding
        self.http = http
        self.store = store

    def save_token(self, access_token: str):
        if not isinstance(access_token, str) or not access_token.strip():
            raise MetaError("A non-empty Meta access token is required.")
        vault(
            self.store,
            "set_password",
            self.binding.key,
            json.dumps({
                "account_id": self.binding.account_id,
                "platform": self.binding.platform,
                "token": access_token.strip(),
            }),
        )

    def token(self) -> str:
        try:
            row = json.loads(vault(self.store, "get_password", self.binding.key) or "{}")
            if (
                row.get("account_id") == self.binding.account_id
                and row.get("platform") == self.binding.platform
                and isinstance(row.get("token"), str)
                and row["token"]
            ):
                return row["token"]
        except (ValueError, KeyError, TypeError):
            pass
        raise MetaError("No matching Meta Keychain credential.")

    def disconnect(self):
        if vault(self.store, "get_password", self.binding.key):
            vault(self.store, "delete_password", self.binding.key)

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        checked_url(url)
        headers = {**kwargs.pop("headers", {}), "Authorization": "Bearer " + self.token()}
        try:
            return self.http.request(method, url, headers=headers, **kwargs)
        except (httpx.HTTPError, OSError, ValueError):
            raise MetaError("Meta API request interrupted.") from None


class MetaAdapter:
    def __init__(self, account: MetaAccount, upload: MetaUpload):
        self.account = account
        self.upload = upload
        self.session_key = account.binding.key + "/session/" + upload.plan

    def _check(self, request_id: str, destination_id: str):
        if request_id != self.upload.plan or destination_id != self.account.binding.destination:
            raise DeliveryBlocked("Meta destination or plan mismatch.")

    def _receipt(self, outcome: str, remote_id: str | None = None, wait_seconds: int = 0) -> Receipt:
        return Receipt(
            self.upload.plan,
            self.account.binding.destination,
            outcome,  # type: ignore[arg-type]
            remote_id,
            wait_seconds,
        )

    def _map_error(self, response: httpx.Response) -> Receipt:
        diag = classify_provider_error(
            self.account.binding.platform,
            response.status_code,
            response.text,
            retry_after_header=response.headers.get("retry-after"),
        )
        return self._receipt(diag.outcome, wait_seconds=diag.wait_seconds)

    def _is_container_still_processing(self, response: httpx.Response) -> bool:
        body = (response.text or "").lower()
        return any(
            tok in body
            for tok in ("9007", "2207027", "4279009", "in_progress", "not ready", "media id is not available")
        )

    def poll_container_until_ready(
        self,
        base: str,
        container_id: str,
        *,
        max_polls: int = 12,
        poll_interval: float | None = None,
    ) -> str:
        """Postiz-inspired bounded status polling for Meta/Threads video containers."""
        interval = (
            poll_interval
            if poll_interval is not None
            else float(os.getenv("CLIPFLOW_META_POLL_SECONDS", "2.0"))
        )
        for _ in range(max_polls):
            res = self.account.request(
                "GET",
                f"{base}{container_id}",
                params={"fields": "id,status,status_code,error_message"},
            )
            if res.status_code != 200:
                return "UNKNOWN"
            body = res.json()
            status_val = str(body.get("status_code") or body.get("status") or "").upper()
            if status_val in {"FINISHED", "PUBLISHED"}:
                return status_val
            if status_val in {"ERROR", "EXPIRED"}:
                return status_val
            if interval > 0:
                time.sleep(min(interval, 5.0))
        return "TIMEOUT"

    def _publish_with_container_wait(
        self,
        base: str,
        publish_url: str,
        container_id: str,
    ) -> Receipt:
        publish = self.account.request("POST", publish_url, data={"creation_id": container_id})
        if publish.status_code not in (200, 201) and self._is_container_still_processing(publish):
            state = self.poll_container_until_ready(base, container_id)
            if state in {"ERROR", "EXPIRED"}:
                return self._receipt("rejected", container_id)
            if state not in {"FINISHED", "PUBLISHED"}:
                return self._receipt("unknown")
            publish = self.account.request("POST", publish_url, data={"creation_id": container_id})
        if publish.status_code not in (200, 201):
            return self._map_error(publish)
        post_id = publish.json().get("id")
        if isinstance(post_id, str) and ID_RE.fullmatch(post_id):
            return self._receipt("accepted", post_id)
        return self._receipt("unknown")

    def _verify_local_file(self) -> bytes:
        spec = self.upload
        if spec.path.is_symlink() or not spec.path.is_file():
            raise DeliveryBlocked("Media file unavailable.")
        raw = spec.path.read_bytes()
        if not raw:
            raise DeliveryBlocked("Empty media file.")
        if hashlib.sha256(raw).hexdigest() != spec.digest:
            raise DeliveryBlocked("Media digest changed after authorization.")
        return raw

    def submit(self, request_id: str, destination_id: str, handoff_id: str) -> Receipt:
        self._check(request_id, destination_id)
        if handoff_id != self.upload.handoff:
            raise DeliveryBlocked("Handoff identity mismatch.")
        if vault(self.account.store, "get_password", self.session_key):
            raise DeliveryBlocked("Reconcile the existing Meta upload session first.")

        raw = self._verify_local_file()
        platform = self.account.binding.platform
        account_id = self.account.binding.account_id

        try:
            if platform == "Instagram Reels":
                media_url = checked_public_media_url(self.upload.public_media_url)
                create = self.account.request(
                    "POST",
                    f"{GRAPH_API}{account_id}/media",
                    data={
                        "media_type": "REELS",
                        "video_url": media_url,
                        "caption": self.upload.caption[:2200],
                    },
                )
                if create.status_code not in (200, 201):
                    return self._map_error(create)
                container_id = create.json().get("id")
                if not isinstance(container_id, str) or not ID_RE.fullmatch(container_id):
                    return self._receipt("unknown")
                vault(
                    self.account.store,
                    "set_password",
                    self.session_key,
                    json.dumps({"container_id": container_id, "platform": platform}),
                )
                return self._publish_with_container_wait(
                    GRAPH_API,
                    f"{GRAPH_API}{account_id}/media_publish",
                    container_id,
                )

            if platform == "Threads":
                media_url = checked_public_media_url(self.upload.public_media_url)
                create = self.account.request(
                    "POST",
                    f"{THREADS_API}{account_id}/threads",
                    data={
                        "media_type": "VIDEO",
                        "video_url": media_url,
                        "text": self.upload.caption[:500],
                    },
                )
                if create.status_code not in (200, 201):
                    return self._map_error(create)
                container_id = create.json().get("id")
                if not isinstance(container_id, str) or not ID_RE.fullmatch(container_id):
                    return self._receipt("unknown")
                vault(
                    self.account.store,
                    "set_password",
                    self.session_key,
                    json.dumps({"container_id": container_id, "platform": platform}),
                )
                return self._publish_with_container_wait(
                    THREADS_API,
                    f"{THREADS_API}{account_id}/threads_publish",
                    container_id,
                )

            # Facebook Reels 3-step upload session
            start = self.account.request(
                "POST",
                f"{GRAPH_API}{account_id}/video_reels",
                data={"upload_phase": "start"},
            )
            if start.status_code not in (200, 201):
                return self._map_error(start)
            video_id = start.json().get("video_id")
            if not isinstance(video_id, str) or not ID_RE.fullmatch(video_id):
                return self._receipt("unknown")
            vault(
                self.account.store,
                "set_password",
                self.session_key,
                json.dumps({"video_id": video_id, "platform": platform}),
            )
            upload_res = self.account.request(
                "POST",
                f"{RUPLOAD_API}{video_id}",
                headers={"offset": "0", "file_size": str(len(raw)), "Content-Type": "application/octet-stream"},
                content=raw,
            )
            if upload_res.status_code not in (200, 201):
                return self._receipt("unknown")
            finish = self.account.request(
                "POST",
                f"{GRAPH_API}{account_id}/video_reels",
                data={
                    "upload_phase": "finish",
                    "video_id": video_id,
                    "video_state": "PUBLISHED",
                    "description": self.upload.caption[:2200],
                },
            )
            if finish.status_code not in (200, 201) or not finish.json().get("success"):
                return self._receipt("unknown")
            return self._receipt("accepted", video_id)
        except DeliveryBlocked:
            raise
        except (MetaError, ValueError):
            return self._receipt("unknown")

    def lookup(self, request_id: str, destination_id: str, remote_id: str | None) -> Receipt:
        self._check(request_id, destination_id)
        platform = self.account.binding.platform
        base = THREADS_API if platform == "Threads" else GRAPH_API

        if remote_id is None:
            saved = json.loads(vault(self.account.store, "get_password", self.session_key) or "{}")
            cid = saved.get("container_id") or saved.get("video_id")
            if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
                raise DeliveryBlocked("No valid Meta recovery session.")
            res = self.account.request("GET", f"{base}{cid}", params={"fields": "id,status,status_code"})
            if res.status_code != 200:
                return self._receipt("unknown")
            body = res.json()
            code = str(body.get("status_code") or "").upper()
            if code in {"ERROR", "EXPIRED"}:
                return self._receipt("rejected", cid)
            if code in {"PUBLISHED", "FINISHED"} or (
                isinstance(body.get("status"), dict)
                and body["status"].get("video_status") == "ready"
            ):
                return self._receipt("accepted", cid)
            return self._receipt("unknown")

        if not ID_RE.fullmatch(remote_id):
            raise DeliveryBlocked("Invalid Meta receipt ID.")
        fields = "id,status" if platform == "Facebook Reels" else "id,media_type,permalink"
        res = self.account.request("GET", f"{base}{remote_id}", params={"fields": fields})
        if res.status_code != 200:
            return self._receipt("unknown")
        body = res.json()
        if body.get("id") != remote_id:
            return self._receipt("unknown")
        if platform == "Facebook Reels":
            st = body.get("status")
            if isinstance(st, dict) and st.get("video_status") == "error":
                return self._receipt("rejected", remote_id)
            if isinstance(st, dict) and st.get("video_status") == "ready":
                return self._receipt("verified", remote_id)
            return self._receipt("unknown")
        if isinstance(body.get("permalink"), str) and body["permalink"].startswith("https://"):
            return self._receipt("verified", remote_id)
        return self._receipt("unknown")

    def fetch_metrics(self, remote_id: str) -> dict:
        if not ID_RE.fullmatch(remote_id):
            raise MetaError("Invalid Meta publication ID.")
        platform = self.account.binding.platform
        base = THREADS_API if platform == "Threads" else GRAPH_API
        metrics = "views,likes,replies,reposts" if platform == "Threads" else "plays,likes,comments,shares"
        res = self.account.request("GET", f"{base}{remote_id}/insights", params={"metric": metrics})
        if res.status_code != 200:
            raise MetaError("Meta insights unavailable.")
        rows = res.json().get("data", [])
        values: dict[str, int | None] = {}
        for row in rows if isinstance(rows, list) else []:
            name = row.get("name")
            vals = row.get("values") or []
            raw = vals[0].get("value") if vals and isinstance(vals[0], dict) else None
            if isinstance(name, str) and type(raw) is int and raw >= 0:
                values[name] = raw
        return {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "views": values.get("views") if platform == "Threads" else values.get("plays"),
            "likes": values.get("likes"),
            "comments": values.get("replies") if platform == "Threads" else values.get("comments"),
            "shares": values.get("reposts") if platform == "Threads" else values.get("shares"),
            "retention": None,
        }
