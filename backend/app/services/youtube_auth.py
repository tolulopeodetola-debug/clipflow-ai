"""Google desktop OAuth for an explicitly selected YouTube destination."""
import base64
import hashlib
from http.client import HTTPSConnection, HTTPException
from contextlib import contextmanager
import json
import os
import secrets
import time
import webbrowser
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.services.youtube_discovery import CHANNEL

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3/"
SCOPES = frozenset("https://www.googleapis.com/auth/youtube." + x for x in ("readonly", "upload"))
SERVICE = "ClipFlow.YouTube.v1"


class YouTubeError(RuntimeError):
    """Only fixed, non-sensitive messages may reach the operator."""


class GoogleTransport:
    """Avoid request URL logging, environment proxies and automatic redirects."""
    def request(self, method, url, **kwargs):
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in {"www.googleapis.com", "oauth2.googleapis.com"}
                or parts.fragment):
            raise YouTubeError("Unexpected Google endpoint.")
        target = parts.path + ("?" + parts.query if parts.query else "")
        if "params" in kwargs:
            target += "?" + urlencode(kwargs["params"])
        headers = dict(kwargs.get("headers", {}))
        body = kwargs.get("content")
        if "data" in kwargs:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(kwargs["data"]).encode()
        if "json" in kwargs:
            headers["Content-Type"] = "application/json"
            body = json.dumps(kwargs["json"]).encode()
        connection = HTTPSConnection(parts.netloc, timeout=30)
        try:
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise YouTubeError("Google response exceeded the expected size.")
            return httpx.Response(response.status, headers={"location":response.getheader("Location",""),
                                  "retry-after":response.getheader("Retry-After","60")}, content=raw)
        finally:
            connection.close()


@contextmanager
def client():
    yield GoogleTransport()


def request(http, method, url, **kwargs):
    try:
        return http.request(method, url, **kwargs)
    except (httpx.HTTPError, HTTPException, ValueError, OSError):
        raise YouTubeError("Google request interrupted.") from None


def data(response):
    if response.status_code == 200:
        try:
            result = response.json()
            if isinstance(result, dict):
                return result
        except ValueError:
            pass
    raise YouTubeError("Google response unavailable. Check consent, account and quota.")


@dataclass(frozen=True)
class Binding:
    workspace: str
    destination: str
    channel: str
    handle: str

    def __post_init__(self):
        if not CHANNEL.fullmatch(self.channel):
            raise YouTubeError("Expected a YouTube channel ID.")

    @property
    def key(self):
        return f"{self.workspace}/{self.destination}"


@dataclass
class Consent:
    redirect: str
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64), repr=False)
    deadline: float = field(default_factory=lambda: time.monotonic()+180)
    used: bool = field(default=False, init=False)

    def url(self, client_id):
        digest = hashlib.sha256(self.verifier.encode("ascii")).digest()
        return AUTH + "?" + urlencode(dict(client_id=client_id, redirect_uri=self.redirect,
            response_type="code", scope=" ".join(sorted(SCOPES)), state=self.state,
            code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="),
            code_challenge_method="S256", access_type="offline", prompt="consent"))

    def consume(self, path):
        parts = urlsplit(path)
        params = parse_qs(parts.query, keep_blank_values=True)
        if (self.used or time.monotonic() >= self.deadline or parts.path != "/callback"
                or parts.netloc or parts.scheme or params.get("state") != [self.state]
                or "error" in params or len(params.get("code", [])) != 1
                or not params["code"][0]):
            raise YouTubeError("Invalid, declined or expired Google consent.")
        self.used = True
        return params["code"][0]


def browser_consent(client_id):
    result = []

    class Handler(BaseHTTPRequestHandler):
        timeout = 4

        def log_message(self, *args):
            pass  # Callback query contains an authorization code.

        def do_GET(self):
            try:
                if self.headers.get("Host") != server_host:
                    raise YouTubeError("Unexpected callback host.")
                code = consent.consume(self.path)
            except (ValueError, YouTubeError):
                self.send_error(400, "Invalid callback")
                return
            result.append(code)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Consent received. Check ClipFlow in the terminal for channel verification.")

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server_host = f"127.0.0.1:{server.server_port}"
        consent = Consent(f"http://{server_host}/callback")
        if not webbrowser.open(consent.url(client_id)):
            raise YouTubeError("Could not start the local browser.")
        server.timeout = 1
        while not result and time.monotonic() < consent.deadline:
            server.handle_request()
    if not result:
        raise YouTubeError("Consent timed out.")
    return dict(grant_type="authorization_code", code=result[0],
                code_verifier=consent.verifier, redirect_uri=consent.redirect)


def keychain():
    try:
        from keyring.backends.macOS import Keyring
        return Keyring()
    except Exception:
        raise YouTubeError("The optional macOS Keychain backend is unavailable.") from None


def vault(store, operation, key, *values):
    try:
        return getattr(store, operation)(SERVICE, key, *values)
    except Exception:
        raise YouTubeError("Keychain operation failed.") from None


class Account:
    def __init__(self, binding, http, store):
        self.binding, self.http, self.store = binding, http, store
        self.client_id = os.getenv("CLIPFLOW_GOOGLE_CLIENT_ID", "").strip()
        self.secret = os.getenv("CLIPFLOW_GOOGLE_CLIENT_SECRET", "").strip()
        if not self.client_id or not self.secret:
            raise YouTubeError("Google desktop OAuth configuration is missing.")

    def exchange(self, params):
        payload = data(request(self.http, "POST", TOKEN, data={
            "client_id": self.client_id, "client_secret": self.secret, **params}))
        token = payload.get("access_token")
        scope = payload.get("scope")
        if (not isinstance(token, str) or not token or payload.get("token_type") != "Bearer"
                or not isinstance(scope, str) or not SCOPES.issubset(scope.split())):
            raise YouTubeError("Google did not confirm both requested scopes.")
        channels = data(request(self.http, "GET", API+"channels",
            params={"mine":"true", "part":"id,snippet"},
            headers={"Authorization":"Bearer "+token}))
        items = channels.get("items")
        if (not isinstance(items, list) or len(items) != 1 or channels.get("nextPageToken")
                or not isinstance(items[0], dict) or items[0].get("id") != self.binding.channel
                or not isinstance(items[0].get("snippet"), dict)
                or str(items[0]["snippet"].get("customUrl","")).lower() != "@"+self.binding.handle.lower()):
            raise YouTubeError("Google channel ID or handle does not match the selected profile.")
        return token, payload.get("refresh_token")

    def save(self, refresh):
        if not isinstance(refresh, str) or not refresh:
            raise YouTubeError("No refresh grant returned. Reauthorize this channel.")
        vault(self.store,"set_password",self.binding.key,json.dumps({
            "channel":self.binding.channel, "client_id":self.client_id, "refresh":refresh}))

    def grant(self):
        try:
            row = json.loads(vault(self.store,"get_password",self.binding.key) or "{}")
            if (row["channel"] == self.binding.channel and row["client_id"] == self.client_id
                    and isinstance(row["refresh"],str) and row["refresh"]):
                return row["refresh"]
        except (ValueError, KeyError, TypeError):
            pass
        raise YouTubeError("No matching Keychain grant.")

    def connect(self):
        if vault(self.store,"get_password",self.binding.key):
            raise YouTubeError("This destination already has a grant. Check it or disconnect first.")
        _, refresh = self.exchange(browser_consent(self.client_id))
        self.save(refresh)

    def access(self):
        token, rotated = self.exchange(dict(grant_type="refresh_token", refresh_token=self.grant()))
        if rotated:
            self.save(rotated)
        return token

    def disconnect(self):
        response = request(self.http,"POST",REVOKE,data={"token":self.grant()})
        if response.status_code != 200:
            raise YouTubeError("Google did not confirm revocation. The local grant remains.")
        vault(self.store,"delete_password",self.binding.key)

    def cleanup_revoked(self, session_plan_ids=()):
        """Clear local Keychain state after external revocation without mutating remote state."""
        removed = False
        if vault(self.store, "get_password", self.binding.key):
            vault(self.store, "delete_password", self.binding.key)
            removed = True
        for plan_id in session_plan_ids:
            session_key = self.binding.key + "/session/" + str(plan_id)
            if vault(self.store, "get_password", session_key):
                vault(self.store, "delete_password", session_key)
                removed = True
        return removed
