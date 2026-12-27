"""Postiz-inspired structured provider error classification and canonical release URLs.

Maps platform-specific HTTP/JSON error payloads from YouTube, Instagram Reels,
Facebook Reels, Threads, and X into ClipFlow's fail-closed delivery outcomes
(`expired`, `denied`, `throttled`, `rejected`, `unknown`) plus safe, operator-
friendly remediation guidance without exposing secrets or raw token material.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

Outcome = Literal["expired", "denied", "throttled", "rejected", "unknown"]
Category = Literal[
    "refresh_token",
    "bad_body",
    "rate_limited",
    "scope_missing",
    "disconnect",
    "transient",
    "unknown",
]

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_SAFE_HANDLE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,99}$")


@dataclass(frozen=True)
class ProviderDiagnostic:
    outcome: Outcome
    category: Category
    message: str
    wait_seconds: int = 0


def _parse_retry_after(header_value: str | None, default: int = 60) -> int:
    raw = (header_value or "").strip()
    if raw.isdecimal() and len(raw) <= 5:
        val = int(raw)
        if 1 <= val <= 86400:
            return val
    return default


def classify_provider_error(
    platform: str,
    status_code: int,
    body: str = "",
    *,
    retry_after_header: str | None = None,
) -> ProviderDiagnostic:
    """Classify a non-2xx provider response into an authoritative ClipFlow outcome + hint."""
    text = (body or "")[:4000]
    low = text.lower()
    retry_wait = _parse_retry_after(retry_after_header, default=60)

    # Platform-specific structured rules (mirroring Postiz provider handleErrors catalogs).
    if platform == "YouTube Shorts":
        if "quotaexceeded" in low or "dailylimitexceeded" in low:
            return ProviderDiagnostic(
                "throttled",
                "rate_limited",
                "YouTube Data API daily quota reached. Retry after quota reset.",
                wait_seconds=max(retry_wait, 3600),
            )
        if "uploadlimitexceeded" in low:
            return ProviderDiagnostic(
                "throttled",
                "rate_limited",
                "YouTube channel upload limit reached. Wait before uploading more clips.",
                wait_seconds=max(retry_wait, 3600),
            )
        if "youtubesignuprequired" in low:
            return ProviderDiagnostic(
                "denied",
                "disconnect",
                "This Google account does not have an active YouTube channel yet.",
            )
        if any(tok in low for tok in ("invalidtitle", "invaliddescription", "videotoolong", "invalidvideometadata")):
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "YouTube rejected the clip metadata or video format. Check title/description length and aspect ratio.",
            )
        if "invalid_grant" in low or "token has been expired or revoked" in low:
            return ProviderDiagnostic(
                "expired",
                "refresh_token",
                "YouTube OAuth grant expired or was revoked. Reconnect the YouTube destination.",
            )

    elif platform in {"Instagram Reels", "Facebook Reels"}:
        if "revoked_access_token" in low or '"error_subcode":33' in low or "session has been invalidated" in low:
            return ProviderDiagnostic(
                "expired",
                "refresh_token",
                "Meta access session was invalidated or revoked. Reconnect this destination.",
            )
        if "not an instagram business" in low:
            return ProviderDiagnostic(
                "denied",
                "disconnect",
                "Instagram account must be a Business or Creator account linked to a Facebook Page.",
            )
        if "2207053" in text or "2207026" in text or "2207023" in text:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "Meta rejected the video encoding or size (check H.264/AAC, <= 300 MB, <= 1920px).",
            )
        if "2207010" in text:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "Instagram/Facebook caption exceeds the 2,200-character limit.",
            )
        if "2207050" in text or "2207051" in text:
            return ProviderDiagnostic(
                "denied",
                "bad_body",
                "Meta restricted publishing activity on this account.",
            )
        if "2207003" in text or "2207052" in text or "an unknown error occurred" in low:
            return ProviderDiagnostic(
                "throttled",
                "transient",
                "Meta timed out fetching the staged video URL. Retry shortly.",
                wait_seconds=max(retry_wait, 120),
            )
        if "2207020" in text or "2207008" in text or "2207006" in text:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "Meta media container expired or could not be found. Re-stage and retry.",
            )

    elif platform == "Threads":
        if "error validating access token" in low:
            return ProviderDiagnostic(
                "expired",
                "refresh_token",
                "Threads access token expired. Reconnect the Threads destination.",
            )
        if "4279009" in text:
            return ProviderDiagnostic(
                "throttled",
                "transient",
                "Threads media container is still processing. Retry in a few seconds.",
                wait_seconds=30,
            )
        if "text must be at most 500 characters" in low:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "Threads post text exceeds the 500-character limit.",
            )
        if "4279013" in text or "2207051" in text:
            return ProviderDiagnostic(
                "denied",
                "bad_body",
                "Threads restricted publishing on this account.",
            )
        if "the media could not be fetched from this uri" in low:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "Threads could not fetch the staged HTTPS video URL. Verify R2/S3 public accessibility.",
            )

    elif platform == "X":
        if "unsupported authentication" in low:
            return ProviderDiagnostic(
                "expired",
                "refresh_token",
                "X authentication expired or lacks required OAuth 2.0 scopes. Reconnect X.",
            )
        if "too many requests" in low or "usage-capped" in low:
            return ProviderDiagnostic(
                "throttled",
                "rate_limited",
                "X posting rate limit or monthly cap reached. Wait before retrying.",
                wait_seconds=max(retry_wait, 900),
            )
        if "service unavailable" in low:
            return ProviderDiagnostic(
                "throttled",
                "transient",
                "X API is temporarily unavailable. Retry shortly.",
                wait_seconds=max(retry_wait, 120),
            )
        if "duplicate-rules" in low or "duplicate content" in low:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "X rejected this post as duplicate content.",
            )
        if "user-suspended" in low or "temporarily locked" in low:
            return ProviderDiagnostic(
                "denied",
                "disconnect",
                "X account is suspended or temporarily locked.",
            )
        if "longer than 2 minutes" in low or "media ids are invalid" in low:
            return ProviderDiagnostic(
                "rejected",
                "bad_body",
                "X rejected the video attachment (check duration <= 140s and H.264/AAC encoding).",
            )

    # Generic HTTP fallbacks (strictly preserving ClipFlow's 401/403/429 semantics).
    if status_code == 401:
        return ProviderDiagnostic(
            "expired",
            "refresh_token",
            f"{platform} authorization expired (HTTP 401). Reconnect the destination.",
        )
    if status_code == 403:
        return ProviderDiagnostic(
            "denied",
            "scope_missing",
            f"{platform} denied this publish request (HTTP 403). Check account permissions and scopes.",
        )
    if status_code == 429:
        return ProviderDiagnostic(
            "throttled",
            "rate_limited",
            f"{platform} rate limit reached (HTTP 429). Wait {retry_wait}s before retrying.",
            wait_seconds=retry_wait,
        )
    if status_code in (500, 502, 503, 504):
        return ProviderDiagnostic(
            "unknown",
            "transient",
            f"{platform} returned a transient server error (HTTP {status_code}). Reconcile before retrying.",
            wait_seconds=retry_wait,
        )
    return ProviderDiagnostic(
        "unknown",
        "unknown",
        f"{platform} returned an ambiguous response (HTTP {status_code}). Reconcile before retrying.",
    )


def canonical_release_url(platform: str, remote_id: str | None, handle: str | None = None) -> str | None:
    """Build a safe, clickable public URL for a published remote_id when deterministically known."""
    if not isinstance(remote_id, str) or not _SAFE_ID_RE.fullmatch(remote_id):
        return None
    clean_handle = (handle or "").lstrip("@").strip()
    if clean_handle and not _SAFE_HANDLE_RE.fullmatch(clean_handle):
        clean_handle = ""

    if platform == "YouTube Shorts":
        return f"https://www.youtube.com/shorts/{remote_id}"
    if platform == "X":
        if clean_handle:
            return f"https://x.com/{clean_handle}/status/{remote_id}"
        return f"https://x.com/i/status/{remote_id}"
    if platform == "Facebook Reels":
        return f"https://www.facebook.com/reel/{remote_id}"
    if platform == "Instagram Reels":
        if clean_handle:
            return f"https://www.instagram.com/{clean_handle}/"
        return None
    if platform == "Threads":
        if clean_handle:
            return f"https://www.threads.net/@{clean_handle}"
        return None
    return None
