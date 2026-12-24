"""Canonical provider capability matrix for the six frozen V1 platforms.

Reflects docs/Provider-gates.md strictly: never claims automatic posting or
analytics access without verified credentials and platform approval.
"""

PROVIDER_CAPABILITIES: tuple[dict, ...] = (
    {
        "platform": "YouTube Shorts",
        "delivery_mode": "oauth_desktop_cli",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": False,
        "credential_store": "macOS Keychain (scripts.youtube_account)",
        "required_scopes": [
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/youtube.upload",
        ],
        "analytics_access": "Aggregate public video counters via youtube.readonly; retention requires YouTube Analytics API",
        "format_summary": "9:16 H.264/AAC MP4, <= 180s (<= 60s recommended), title <= 100 chars",
        "gate_status": "local_adapter_verified_live_oauth_pending",
        "blockers": [
            "Controlled live desktop OAuth consent & channel verification required",
            "Google project quota & privacy visibility review required before live dispatch",
        ],
        "official_docs": "https://developers.google.com/youtube/data/reference/rest/v3/videos/insert",
    },
    {
        "platform": "Instagram Reels",
        "delivery_mode": "api_gated_manual_export",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": True,
        "credential_store": "Pending Meta App Review",
        "required_scopes": [
            "instagram_basic",
            "instagram_content_publish",
            "instagram_manage_insights",
        ],
        "analytics_access": "Insights available only after professional account + Meta App Review",
        "format_summary": "9:16 H.264/HEVC + AAC 48kHz, 23–60 fps, <= 25 Mbps, 3–900s, <= 1 GB",
        "gate_status": "external_blocker_app_review_and_media_url",
        "blockers": [
            "Professional Instagram account & Meta App Review required",
            "Managed HTTPS media hosting required for container upload",
        ],
        "official_docs": "https://developers.facebook.com/documentation/instagram-platform/content-publishing",
    },
    {
        "platform": "Facebook Reels",
        "delivery_mode": "api_gated_manual_export",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": False,
        "credential_store": "Pending Meta App Review",
        "required_scopes": [
            "pages_show_list",
            "pages_read_engagement",
            "pages_manage_posts",
        ],
        "analytics_access": "Page Reels insights require approved Page permissions",
        "format_summary": "9:16 square pixels, >= 540x960, >= 23 fps, 4–60s",
        "gate_status": "external_blocker_page_permissions",
        "blockers": [
            "Facebook Page access & pages_manage_posts App Review required",
            "Upload session & final Page post verification pending live account",
        ],
        "official_docs": "https://developers.facebook.com/documentation/video-api/guides/reels-publishing",
    },
    {
        "platform": "TikTok",
        "delivery_mode": "manual_export_only",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": False,
        "credential_store": "Not applicable (manual export)",
        "required_scopes": [],
        "analytics_access": "Manual operator reporting only",
        "format_summary": "9:16 H.264/HEVC + AAC MP4, 3–600s, <= 500 MB",
        "gate_status": "policy_manual_only",
        "blockers": [
            "TikTok Direct Post intended-use rules exclude private single-owner automation utilities",
            "Keep manual export and check promotional branding guidelines before sharing",
        ],
        "official_docs": "https://developers.tiktok.com/docs/en/content-sharing-guidelines",
    },
    {
        "platform": "X",
        "delivery_mode": "api_gated_manual_export",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": False,
        "credential_store": "Pending paid API tier & OAuth",
        "required_scopes": [
            "tweet.read",
            "tweet.write",
            "users.read",
            "media.write",
            "offline.access",
        ],
        "analytics_access": "Non-public metrics require paid X API tier",
        "format_summary": "H.264 + AAC MP4, <= 140s, <= 512 MB, <= 60 fps, <= 1920px",
        "gate_status": "external_blocker_api_tier_and_cost",
        "blockers": [
            "Paid X API write + video upload entitlement & budget approval required",
            "Idempotency not assumed; chunked media upload reconciliation required",
        ],
        "official_docs": "https://docs.x.com/xdks/ruby/reference/clients/posts",
    },
    {
        "platform": "Threads",
        "delivery_mode": "api_gated_manual_export",
        "automatic_dispatch_enabled": False,
        "manual_export_supported": True,
        "local_preflight_supported": True,
        "requires_public_media_url": True,
        "credential_store": "Pending Meta App Review",
        "required_scopes": [
            "threads_basic",
            "threads_content_publish",
            "threads_manage_insights",
        ],
        "analytics_access": "Threads insights require threads_manage_insights approval",
        "format_summary": "H.264/HEVC + AAC MP4, <= 300s, <= 1 GB, externally reachable HTTPS URL",
        "gate_status": "external_blocker_app_review_and_media_url",
        "blockers": [
            "threads_content_publish permission & Meta tester/App Review required",
            "Managed HTTPS media hosting required for video container creation",
        ],
        "official_docs": "https://developers.facebook.com/documentation/threads/posts",
    },
)

CAPABILITIES_BY_PLATFORM = {item["platform"]: item for item in PROVIDER_CAPABILITIES}


def list_capabilities() -> list[dict]:
    return [dict(item) for item in PROVIDER_CAPABILITIES]


def get_capability(platform: str) -> dict | None:
    item = CAPABILITIES_BY_PLATFORM.get(platform)
    return dict(item) if item else None
