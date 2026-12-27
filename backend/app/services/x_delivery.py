"""X (Twitter) Posts + chunked video upload adapter.

Implements delivery_adapter.Adapter:
- Allowlisted official HTTPS hosts only (api.x.com, upload.x.com).
- OAuth tokens stored strictly in macOS Keychain (never in DB, logs, or responses).
- Bounded chunked upload (INIT -> APPEND -> FINALIZE -> STATUS) before creating a Post.
- Never assumes provider idempotency: timeout/unknown requires read-only lookup reconciliation.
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

X_API = "https://api.x.com/2/"
X_UPLOAD = "https://upload.x.com/1.1/media/upload.json"
ALLOWED_HOSTS = frozenset({"api.x.com", "upload.x.com"})
SERVICE = "ClipFlow.X.v1"
ID_RE = re.compile(r"^[0-9]{1,30}$")
CHUNK_SIZE = 4 * 1024 * 1024


class XError(RuntimeError):
    """Fixed, non-sensitive error safe for operator display."""


def keychain():
    try:
        from keyring.backends.macOS import Keyring
        return Keyring()
    except Exception:
        raise XError("The optional macOS Keychain backend is unavailable.") from None


def vault(store, operation, key, *values):
    try:
        return getattr(store, operation)(SERVICE, key, *values)
    except Exception:
        raise XError("Keychain operation failed.") from None


def checked_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ALLOWED_HOSTS or parts.fragment:
        raise XError("Unexpected X API endpoint.")
    return url


@dataclass(frozen=True)
class XBinding:
    workspace: str
    destination: str
    account_id: str
    handle: str

    def __post_init__(self):
        if not ID_RE.fullmatch(self.account_id):
            raise XError("Expected a numeric X user ID.")

    @property
    def key(self) -> str:
        return f"{self.workspace}/{self.destination}"


@dataclass(frozen=True)
class XUpload:
    plan: str
    handoff: str
    path: Path
    digest: str
    text: str


class XAccount:
    def __init__(self, binding: XBinding, http: httpx.Client, store):
        self.binding = binding
        self.http = http
        self.store = store

    def save_token(self, access_token: str):
        if not isinstance(access_token, str) or not access_token.strip():
            raise XError("A non-empty X OAuth token is required.")
        vault(
            self.store,
            "set_password",
            self.binding.key,
            json.dumps({"account_id": self.binding.account_id, "token": access_token.strip()}),
        )

    def token(self) -> str:
        try:
            row = json.loads(vault(self.store, "get_password", self.binding.key) or "{}")
            if (
                row.get("account_id") == self.binding.account_id
                and isinstance(row.get("token"), str)
                and row["token"]
            ):
                return row["token"]
        except (ValueError, KeyError, TypeError):
            pass
        raise XError("No matching X Keychain credential.")

    def disconnect(self):
        if vault(self.store, "get_password", self.binding.key):
            vault(self.store, "delete_password", self.binding.key)

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        checked_url(url)
        headers = {**kwargs.pop("headers", {}), "Authorization": "Bearer " + self.token()}
        try:
            return self.http.request(method, url, headers=headers, **kwargs)
        except (httpx.HTTPError, OSError, ValueError):
            raise XError("X API request interrupted.") from None


class XAdapter:
    def __init__(self, account: XAccount, upload: XUpload):
        self.account = account
        self.upload = upload
        self.session_key = account.binding.key + "/session/" + upload.plan

    def _check(self, request_id: str, destination_id: str):
        if request_id != self.upload.plan or destination_id != self.account.binding.destination:
            raise DeliveryBlocked("X destination or plan mismatch.")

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
            "X",
            response.status_code,
            response.text,
            retry_after_header=response.headers.get("retry-after"),
        )
        return self._receipt(diag.outcome, wait_seconds=diag.wait_seconds)

    def submit(self, request_id: str, destination_id: str, handoff_id: str) -> Receipt:
        self._check(request_id, destination_id)
        spec = self.upload
        if handoff_id != spec.handoff or spec.path.is_symlink() or not spec.path.is_file():
            raise DeliveryBlocked("Handoff or media unavailable.")
        if vault(self.account.store, "get_password", self.session_key):
            raise DeliveryBlocked("Reconcile the existing X upload session first.")
        text = spec.text.strip()
        if not text or len(text) > 280:
            raise DeliveryBlocked("X post text must be between 1 and 280 characters.")

        raw = spec.path.read_bytes()
        if not raw or hashlib.sha256(raw).hexdigest() != spec.digest:
            raise DeliveryBlocked("Media empty or changed after authorization.")

        try:
            init = self.account.request(
                "POST",
                X_UPLOAD,
                data={
                    "command": "INIT",
                    "total_bytes": str(len(raw)),
                    "media_type": "video/mp4",
                    "media_category": "tweet_video",
                },
            )
            if init.status_code not in (200, 201, 202):
                return self._map_error(init)
            media_id = str(init.json().get("media_id_string") or "")
            if not ID_RE.fullmatch(media_id):
                return self._receipt("unknown")
            vault(
                self.account.store,
                "set_password",
                self.session_key,
                json.dumps({"media_id": media_id, "digest": spec.digest}),
            )

            for index, offset in enumerate(range(0, len(raw), CHUNK_SIZE)):
                chunk = raw[offset : offset + CHUNK_SIZE]
                app_res = self.account.request(
                    "POST",
                    X_UPLOAD,
                    data={"command": "APPEND", "media_id": media_id, "segment_index": str(index)},
                    files={"media": ("clip.mp4", chunk, "video/mp4")},
                )
                if app_res.status_code not in (200, 201, 202, 204):
                    return self._receipt("unknown")

            fin = self.account.request(
                "POST",
                X_UPLOAD,
                data={"command": "FINALIZE", "media_id": media_id},
            )
            if fin.status_code not in (200, 201, 202):
                return self._receipt("unknown")
            proc = fin.json().get("processing_info")
            if isinstance(proc, dict) and proc.get("state") in {"pending", "in_progress"}:
                max_polls = 10
                poll_cap = float(os.getenv("CLIPFLOW_X_POLL_MAX_SECONDS", "5.0"))
                state = proc.get("state")
                for _ in range(max_polls):
                    wait_hint = proc.get("check_after_secs") if isinstance(proc, dict) else 0
                    if isinstance(wait_hint, (int, float)) and wait_hint > 0 and poll_cap > 0:
                        time.sleep(min(float(wait_hint), poll_cap))
                    st = self.account.request(
                        "GET",
                        X_UPLOAD,
                        params={"command": "STATUS", "media_id": media_id},
                    )
                    if st.status_code != 200:
                        return self._map_error(st)
                    proc = st.json().get("processing_info") or {}
                    state = proc.get("state")
                    if state == "succeeded":
                        break
                    if state == "failed":
                        return self._receipt("rejected")
                    if state not in {"pending", "in_progress"}:
                        return self._receipt("unknown")
                if state != "succeeded":
                    return self._receipt("unknown")

            post = self.account.request(
                "POST",
                X_API + "tweets",
                json={"text": text, "media": {"media_ids": [media_id]}},
            )
            if post.status_code not in (200, 201):
                return self._map_error(post)
            tweet_id = str((post.json().get("data") or {}).get("id") or "")
            if ID_RE.fullmatch(tweet_id):
                return self._receipt("accepted", tweet_id)
            return self._receipt("unknown")
        except DeliveryBlocked:
            raise
        except (XError, ValueError):
            return self._receipt("unknown")

    def lookup(self, request_id: str, destination_id: str, remote_id: str | None) -> Receipt:
        self._check(request_id, destination_id)
        if remote_id is None:
            # Never infer tweet creation from media upload alone; fail closed for operator verification.
            return self._receipt("unknown")
        if not ID_RE.fullmatch(remote_id):
            raise DeliveryBlocked("Invalid X post ID.")
        res = self.account.request(
            "GET",
            f"{X_API}tweets/{remote_id}",
            params={"tweet.fields": "author_id,public_metrics"},
        )
        if res.status_code != 200:
            return self._receipt("unknown")
        row = res.json().get("data")
        if not isinstance(row, dict) or row.get("id") != remote_id:
            return self._receipt("unknown")
        if str(row.get("author_id") or "") != self.account.binding.account_id:
            return self._receipt("unknown")
        return self._receipt("verified", remote_id)

    def fetch_metrics(self, remote_id: str) -> dict:
        if not ID_RE.fullmatch(remote_id):
            raise XError("Invalid X post ID.")
        res = self.account.request(
            "GET",
            f"{X_API}tweets/{remote_id}",
            params={"tweet.fields": "author_id,public_metrics"},
        )
        if res.status_code != 200:
            raise XError("X post metrics unavailable.")
        row = res.json().get("data")
        if not isinstance(row, dict) or str(row.get("author_id") or "") != self.account.binding.account_id:
            raise XError("X post ownership could not be verified.")
        pm = row.get("public_metrics") if isinstance(row.get("public_metrics"), dict) else {}

        def metric(key: str):
            val = pm.get(key)
            return val if type(val) is int and val >= 0 else None

        return {
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "views": metric("impression_count"),
            "likes": metric("like_count"),
            "comments": metric("reply_count"),
            "shares": metric("retweet_count"),
            "retention": None,
        }
