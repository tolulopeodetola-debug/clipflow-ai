"""S3 / Cloudflare R2 compatible SigV4 media staging for URL-based providers (Instagram/Threads).

Zero third-party SDK dependencies: uses standard-library HMAC-SHA256 SigV4 + httpx.
Strictly requires HTTPS remote endpoints and rejects loopback/private hosts.
"""
from datetime import datetime, timezone
import hashlib
import hmac
import os
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx


class MediaHostingError(RuntimeError):
    """Fixed, non-sensitive error safe for operator display."""


def media_hosting_configured() -> bool:
    return all(
        bool(os.getenv(k, "").strip())
        for k in (
            "CLIPFLOW_MEDIA_HOST_ENDPOINT",
            "CLIPFLOW_MEDIA_HOST_BUCKET",
            "CLIPFLOW_MEDIA_HOST_ACCESS_KEY",
            "CLIPFLOW_MEDIA_HOST_SECRET_KEY",
        )
    )


def _checked_endpoint(raw: str) -> str:
    url = raw.strip().rstrip("/")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or not host
        or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
        or host.endswith(".local")
        or parts.fragment or parts.query or parts.username is not None
    ):
        raise MediaHostingError("Media host endpoint must be a public HTTPS URL.")
    return url


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret).encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


def sign_s3_put_headers(
    *,
    endpoint: str,
    bucket: str,
    object_key: str,
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str = "auto",
    now: datetime | None = None,
) -> tuple[str, dict[str, str]]:
    """Build S3/R2 SigV4 PUT URL and headers."""
    endpoint = _checked_endpoint(endpoint)
    parts = urlsplit(endpoint)
    host = parts.netloc
    clean_key = object_key.lstrip("/")
    canonical_uri = "/" + quote(f"{bucket}/{clean_key}", safe="/-_.~")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    canonical_headers = (
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_sha256}\n"
        f"x-amz-date:{amz_date}\n"
    )
    signed_headers = "host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join([
        "PUT",
        canonical_uri,
        "",
        canonical_headers,
        signed_headers,
        payload_sha256,
    ])
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    signature = hmac.new(
        _signing_key(secret_key, date_stamp, region),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    auth = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    url = f"{endpoint}{canonical_uri}"
    headers = {
        "Authorization": auth,
        "x-amz-content-sha256": payload_sha256,
        "x-amz-date": amz_date,
        "Content-Type": "video/mp4",
    }
    return url, headers


def presigned_get_url(
    *,
    endpoint: str,
    bucket: str,
    object_key: str,
    access_key: str,
    secret_key: str,
    region: str = "auto",
    expires_seconds: int = 3600,
    now: datetime | None = None,
) -> str:
    """Generate a short-lived SigV4 presigned HTTPS GET URL for container ingestion."""
    endpoint = _checked_endpoint(endpoint)
    parts = urlsplit(endpoint)
    host = parts.netloc
    clean_key = object_key.lstrip("/")
    canonical_uri = "/" + quote(f"{bucket}/{clean_key}", safe="/-_.~")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"

    query_params = [
        ("X-Amz-Algorithm", "AWS4-HMAC-SHA256"),
        ("X-Amz-Credential", f"{access_key}/{credential_scope}"),
        ("X-Amz-Date", amz_date),
        ("X-Amz-Expires", str(max(60, min(int(expires_seconds), 86400)))),
        ("X-Amz-SignedHeaders", "host"),
    ]
    canonical_query = urlencode(query_params, quote_via=quote)
    canonical_request = "\n".join([
        "GET",
        canonical_uri,
        canonical_query,
        f"host:{host}\n",
        "host",
        "UNSIGNED-PAYLOAD",
    ])
    string_to_sign = "\n".join([
        "AWS4-HMAC-SHA256",
        amz_date,
        credential_scope,
        hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
    ])
    signature = hmac.new(
        _signing_key(secret_key, date_stamp, region),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{endpoint}{canonical_uri}?{canonical_query}&X-Amz-Signature={signature}"


def asset_url(key, issued, ttl):
    public = os.getenv("CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL", "").strip()
    if public:
        return _checked_endpoint(public) + "/" + key.lstrip("/")
    return presigned_get_url(
        endpoint=os.getenv("CLIPFLOW_MEDIA_HOST_ENDPOINT", ""),
        bucket=os.getenv("CLIPFLOW_MEDIA_HOST_BUCKET", "").strip(),
        object_key=key, access_key=os.getenv("CLIPFLOW_MEDIA_HOST_ACCESS_KEY", "").strip(),
        secret_key=os.getenv("CLIPFLOW_MEDIA_HOST_SECRET_KEY", "").strip(),
        region=os.getenv("CLIPFLOW_MEDIA_HOST_REGION", "auto").strip() or "auto",
        expires_seconds=ttl, now=issued)


def stage_clip_media(
    path: Path,
    object_key: str,
    *,
    http: httpx.Client | None = None,
    expected_digest: str,
    expires_seconds: int = 3600,
) -> dict:
    """Upload a verified local MP4 to configured S3/R2 bucket and return its HTTPS URL."""
    from app.services.provider_registry import live_publishing_enabled
    if not live_publishing_enabled():
        raise MediaHostingError("External staging is disabled.")
    if not media_hosting_configured():
        raise MediaHostingError(
            "R2/S3 media hosting is not configured. Set CLIPFLOW_MEDIA_HOST_* variables."
        )
    if path.is_symlink() or not path.is_file():
        raise MediaHostingError("Clip media file is unavailable.")
    raw = path.read_bytes()
    if not raw:
        raise MediaHostingError("Cannot stage an empty media file.")

    endpoint = _checked_endpoint(os.getenv("CLIPFLOW_MEDIA_HOST_ENDPOINT", ""))
    bucket = os.getenv("CLIPFLOW_MEDIA_HOST_BUCKET", "").strip()
    access_key = os.getenv("CLIPFLOW_MEDIA_HOST_ACCESS_KEY", "").strip()
    secret_key = os.getenv("CLIPFLOW_MEDIA_HOST_SECRET_KEY", "").strip()
    region = os.getenv("CLIPFLOW_MEDIA_HOST_REGION", "auto").strip() or "auto"
    public_base = os.getenv("CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL", "").strip().rstrip("/")

    digest = hashlib.sha256(raw).hexdigest()
    if not expected_digest or digest != expected_digest:
        raise MediaHostingError("The nominated file changed before upload.")
    issued = datetime.now(timezone.utc).replace(microsecond=0)
    expires_seconds = min(86400, max(60, expires_seconds))
    media_url = asset_url(object_key, issued, expires_seconds)
    put_url, headers = sign_s3_put_headers(
        endpoint=endpoint,
        bucket=bucket,
        object_key=object_key,
        payload_sha256=digest,
        access_key=access_key,
        secret_key=secret_key,
        region=region,
    )
    try:
        if http is not None:
            res = http.put(put_url, headers=headers, content=raw, timeout=60)
        else:
            with httpx.Client(timeout=60) as client:
                res = client.put(put_url, headers=headers, content=raw)
    except (httpx.HTTPError, OSError, ValueError):
        raise MediaHostingError("Media staging upload interrupted.") from None
    if res.status_code not in (200, 201, 204):
        raise MediaHostingError(f"Media staging upload failed with status {res.status_code}.")

    url_mode = "public_base_url" if public_base else "presigned_get"
    return {
        "issued_at": issued,
        "bucket": bucket,
        "object_key": object_key.lstrip("/"),
        "sha256": digest,
        "bytes": len(raw),
        "media_url": media_url,
        "url_mode": url_mode,
        "expires_seconds": None if url_mode == "public_base_url" else expires_seconds,
    }
