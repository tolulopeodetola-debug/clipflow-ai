"""Unified provider registry, credential readiness, and guarded delivery orchestration.

All live remote submissions are gated behind:
1. CLIPFLOW_LIVE_PUBLISHING_ENABLED=1 (default off),
2. A connected DestinationConnection with Keychain-backed credentials,
3. Full handoff/rights/media/scoring revalidation inside delivery_journal.
"""
from datetime import datetime, timezone
import hashlib
import os

import httpx
from sqlalchemy import select

from app.api.distribution import validate_handoff
from app.models import (
    ClipAsset,
    Destination,
    DestinationConnection,
    ExportPlan,
    PublishingHandoff,
)
from app.services.analytics_feedback import AnalyticsSnapshotError, record_snapshot, serialize_snapshot
from app.services.delivery_adapter import reconcile, submit
from app.services.delivery_journal import DeliveryBlocked, latest as latest_delivery
from app.services.meta_delivery import (
    MetaAccount,
    MetaAdapter,
    MetaBinding,
    MetaError,
    MetaUpload,
    keychain as meta_keychain,
)
from app.services.x_delivery import (
    XAccount,
    XAdapter,
    XBinding,
    XError,
    XUpload,
    keychain as x_keychain,
)
from app.services.youtube_auth import (
    Account as YouTubeAccount,
    Binding as YouTubeBinding,
    SCOPES as YT_SCOPES,
    YouTubeError,
    client as yt_client,
    keychain as yt_keychain,
)
from app.services.youtube_delivery import (
    YouTubeAdapter,
    prepare as prepare_youtube,
    recovery_adapter as yt_recovery_adapter,
)
from app.services.youtube_metrics import counters as yt_counters, verified_video as yt_verified_video

SUPPORTED_API_PLATFORMS = frozenset({
    "YouTube Shorts",
    "Instagram Reels",
    "Facebook Reels",
    "Threads",
    "X",
})


def _env_present(name: str) -> bool:
    return bool(os.getenv(name, "").strip())


def live_publishing_enabled() -> bool:
    return (os.getenv("GLOBAL_DRY_RUN", "").strip().lower() in {"", "false", "0", "off"}
            and os.getenv("CLIPFLOW_LIVE_PUBLISHING_ENABLED", "0").strip() == "1")


def credentials_status() -> dict:
    """Report configuration presence only. Never returns or logs secret values."""
    from app.services.media_hosting import media_hosting_configured

    yt_oauth = _env_present("CLIPFLOW_GOOGLE_CLIENT_ID") and _env_present("CLIPFLOW_GOOGLE_CLIENT_SECRET")
    meta_app = _env_present("CLIPFLOW_META_APP_ID") and _env_present("CLIPFLOW_META_APP_SECRET")
    meta_media_host = media_hosting_configured()
    x_app = _env_present("CLIPFLOW_X_CLIENT_ID") and _env_present("CLIPFLOW_X_CLIENT_SECRET")
    return {
        "live_publishing_enabled": live_publishing_enabled(),
        "openai_configured": _env_present("OPENAI_API_KEY"),
        "youtube_oauth_configured": yt_oauth,
        "youtube_discovery_enabled": (
            os.getenv("CLIPFLOW_YOUTUBE_DISCOVERY", "0").strip() == "1" and _env_present("YOUTUBE_API_KEY")
        ),
        "google_drive_enabled": (
            os.getenv("CLIPFLOW_DRIVE_IMPORT", "0").strip() == "1"
            and _env_present("CLIPFLOW_DRIVE_ACCESS_TOKEN")
        ),
        "meta_app_configured": meta_app,
        "meta_media_host_configured": meta_media_host,
        "r2_s3_media_host_configured": media_hosting_configured(),
        "x_app_configured": x_app,
        "alert_webhook_configured": _env_present("CLIPFLOW_ALERT_WEBHOOK_URL"),
        "transcription_provider": os.getenv("CLIPFLOW_TRANSCRIPTION_PROVIDER", "local").strip().lower() or "local",
        "framing_mode": os.getenv("CLIPFLOW_FRAMING_MODE", "pad").strip().lower() or "pad",
        "audio_loudnorm_enabled": os.getenv("CLIPFLOW_AUDIO_LOUDNORM", "0").strip() == "1",
        "tiktok_mode": "manual_export_only",
    }


def _upsert_connection(
    db,
    destination: Destination,
    *,
    status: str,
    external_account_id: str | None = None,
    credential_ref: str | None = None,
    scopes: list[str] | None = None,
    error: str | None = None,
) -> DestinationConnection:
    now = datetime.now(timezone.utc)
    conn = db.get(DestinationConnection, destination.id)
    if conn is None:
        conn = DestinationConnection(
            destination_id=destination.id,
            workspace_id=destination.workspace_id,
            platform=destination.platform,
            granted_scopes_json=[],
            updated_at=now,
        )
    conn.status = status
    if status == "connected":
        conn.external_account_id = external_account_id
        conn.credential_ref = credential_ref
        conn.granted_scopes_json = list(scopes or [])
        conn.last_verified_at = now
        conn.last_error = None
    else:
        conn.external_account_id = None
        conn.credential_ref = None
        conn.granted_scopes_json = []
        conn.last_error = error[:300] if error else None
    conn.updated_at = now
    db.add(conn)
    db.flush()
    return conn


def connect_destination(
    db,
    destination: Destination,
    *,
    external_account_id: str,
    access_token: str | None = None,
    scopes: list[str] | None = None,
    http=None,
    store=None,
) -> DestinationConnection:
    """Connect a destination via Keychain-backed OAuth or verified token binding."""
    platform = destination.platform
    if platform == "TikTok":
        raise DeliveryBlocked("TikTok is manual export only.")
    if platform not in SUPPORTED_API_PLATFORMS:
        raise DeliveryBlocked(f"Unsupported platform: {platform}")

    if platform == "YouTube Shorts":
        binding = YouTubeBinding(destination.workspace_id, destination.id, external_account_id, destination.handle)
        vault_store = store or yt_keychain()
        if http is not None:
            account = YouTubeAccount(binding, http, vault_store)
            account.connect()
        else:
            with yt_client() as transport:
                account = YouTubeAccount(binding, transport, vault_store)
                account.connect()
        return _upsert_connection(
            db,
            destination,
            status="connected",
            external_account_id=binding.channel,
            credential_ref=binding.key,
            scopes=sorted(YT_SCOPES),
        )

    if platform in {"Instagram Reels", "Facebook Reels", "Threads"}:
        binding = MetaBinding(
            destination.workspace_id, destination.id, platform, external_account_id, destination.handle
        )
        vault_store = store or meta_keychain()
        client = http or httpx.Client(timeout=30)
        try:
            account = MetaAccount(binding, client, vault_store)
            account.save_token(access_token or "")
        finally:
            if http is None:
                client.close()
        return _upsert_connection(
            db,
            destination,
            status="connected",
            external_account_id=binding.account_id,
            credential_ref=binding.key,
            scopes=scopes or [],
        )

    # X
    binding = XBinding(destination.workspace_id, destination.id, external_account_id, destination.handle)
    vault_store = store or x_keychain()
    client = http or httpx.Client(timeout=30)
    try:
        account = XAccount(binding, client, vault_store)
        account.save_token(access_token or "")
    finally:
        if http is None:
            client.close()
    return _upsert_connection(
        db,
        destination,
        status="connected",
        external_account_id=binding.account_id,
        credential_ref=binding.key,
        scopes=scopes or [],
    )


def disconnect_destination(db, destination: Destination, *, http=None, store=None) -> DestinationConnection:
    conn = db.get(DestinationConnection, destination.id)
    if not conn or conn.status != "connected" or not conn.external_account_id:
        return _upsert_connection(db, destination, status="disconnected")

    platform = destination.platform
    if platform == "YouTube Shorts":
        binding = YouTubeBinding(
            destination.workspace_id, destination.id, conn.external_account_id, destination.handle
        )
        vault_store = store or yt_keychain()
        if http is not None:
            YouTubeAccount(binding, http, vault_store).disconnect()
        else:
            with yt_client() as transport:
                YouTubeAccount(binding, transport, vault_store).disconnect()
    elif platform in {"Instagram Reels", "Facebook Reels", "Threads"}:
        binding = MetaBinding(
            destination.workspace_id, destination.id, platform, conn.external_account_id, destination.handle
        )
        client = http or httpx.Client(timeout=30)
        try:
            MetaAccount(binding, client, store or meta_keychain()).disconnect()
        finally:
            if http is None:
                client.close()
    elif platform == "X":
        binding = XBinding(
            destination.workspace_id, destination.id, conn.external_account_id, destination.handle
        )
        client = http or httpx.Client(timeout=30)
        try:
            XAccount(binding, client, store or x_keychain()).disconnect()
        finally:
            if http is None:
                client.close()

    return _upsert_connection(db, destination, status="disconnected")


def _build_plan_context(db, workspace: str, plan_id: str):
    row = db.execute(
        select(ExportPlan, Destination, PublishingHandoff)
        .join(Destination, Destination.id == ExportPlan.destination_id)
        .join(PublishingHandoff, PublishingHandoff.id == ExportPlan.handoff_id)
        .where(
            ExportPlan.id == str(plan_id),
            Destination.workspace_id == workspace,
            PublishingHandoff.workspace_id == workspace,
        )
    ).first()
    if not row:
        raise DeliveryBlocked("Export plan unavailable in workspace.")
    plan, destination, handoff = row
    if destination.platform == "TikTok":
        raise DeliveryBlocked("TikTok is manual export only.")
    if destination.platform not in SUPPORTED_API_PLATFORMS:
        raise DeliveryBlocked(f"Unsupported platform: {destination.platform}")
    conn = db.get(DestinationConnection, destination.id)
    if not conn or conn.status != "connected" or not conn.external_account_id:
        raise DeliveryBlocked(f"Connect the {destination.platform} destination before dispatching.")
    return plan, destination, handoff, conn


def dispatch_plan(
    factory,
    workspace: str,
    plan_id: str,
    *,
    expected_decision_id: int | None = None,
    http=None,
    store=None,
) -> dict:
    """Guarded single-plan submission through delivery_journal & platform adapter."""
    if not live_publishing_enabled():
        raise DeliveryBlocked(
            "Live publishing is disabled. Check dry-run mode and the publishing switch."
        )

    with factory() as db:
        plan, destination, handoff, conn = _build_plan_context(db, workspace, plan_id)
        from app.services.plan_decisions import approved_snapshot
        decision_id, frozen = approved_snapshot(db, workspace, plan, expected_decision_id)

        def authorized(locked, current):
            # The claim holds the write lock. Do not accept revoked or superseded consent.
            return (live_publishing_enabled() and current.id == plan_id and
                    approved_snapshot(locked, workspace, current, decision_id)[1] == frozen)

        platform = destination.platform
        external_id = conn.external_account_id
        handle = destination.handle

        if platform == "YouTube Shorts":
            approved = prepare_youtube(db, workspace, plan, **frozen["settings"])
            binding = YouTubeBinding(workspace, destination.id, external_id, handle)
            if http is not None:
                adapter = YouTubeAdapter(YouTubeAccount(binding, http, store or yt_keychain()), approved)
                return submit(factory, workspace, plan.id, adapter, authorized)
            with yt_client() as transport:
                adapter = YouTubeAdapter(YouTubeAccount(binding, transport, store or yt_keychain()), approved)
                return submit(factory, workspace, plan.id, adapter, authorized)

        path = validate_handoff(db, workspace, handoff, plan.planned_at.replace(tzinfo=timezone.utc))
        clip = db.get(ClipAsset, handoff.clip_asset_id)
        with path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        caption = (clip.title + ("\n\n" + clip.description if clip.description else "")).strip()

        if platform in {"Instagram Reels", "Facebook Reels", "Threads"}:
            from app.services.staging import staged_url
            binding = MetaBinding(workspace, destination.id, platform, external_id, handle)
            location = None
            if platform in {"Instagram Reels", "Threads"}:
                location = staged_url(db, plan, digest)
                if hashlib.sha256(location.encode()).hexdigest() != frozen["location_hash"]:
                    raise DeliveryBlocked("Staged asset changed. Review the plan again.")
            upload = MetaUpload(
                plan=plan.id,
                handoff=handoff.id,
                path=path,
                digest=digest,
                caption=caption,
                public_media_url=location,
            )
            client = http or httpx.Client(timeout=30)
            try:
                adapter = MetaAdapter(MetaAccount(binding, client, store or meta_keychain()), upload)
                return submit(factory, workspace, plan.id, adapter, authorized)
            finally:
                if http is None:
                    client.close()

        # X
        binding = XBinding(workspace, destination.id, external_id, handle)
        upload = XUpload(plan=plan.id, handoff=handoff.id, path=path, digest=digest, text=caption)
        client = http or httpx.Client(timeout=30)
        try:
            adapter = XAdapter(XAccount(binding, client, store or x_keychain()), upload)
            return submit(factory, workspace, plan.id, adapter, authorized)
        finally:
            if http is None:
                client.close()


def reconcile_plan(factory, workspace: str, plan_id: str, *, http=None, store=None) -> dict:
    """Read-only lookup reconciliation across any connected API platform."""
    with factory() as db:
        plan, destination, handoff, conn = _build_plan_context(db, workspace, plan_id)
        platform = destination.platform
        external_id = conn.external_account_id
        handle = destination.handle
        clip_id = handoff.clip_asset_id
        plan_snapshot = plan

        if platform == "YouTube Shorts":
            binding = YouTubeBinding(workspace, destination.id, external_id, handle)
            if http is not None:
                adapter = yt_recovery_adapter(YouTubeAccount(binding, http, store or yt_keychain()), plan_snapshot)
                return reconcile(factory, workspace, plan.id, adapter)
            with yt_client() as transport:
                adapter = yt_recovery_adapter(YouTubeAccount(binding, transport, store or yt_keychain()), plan_snapshot)
                return reconcile(factory, workspace, plan.id, adapter)

        if platform in {"Instagram Reels", "Facebook Reels", "Threads"}:
            binding = MetaBinding(workspace, destination.id, platform, external_id, handle)
            upload = MetaUpload(plan=plan.id, handoff=handoff.id, path=None, digest="", caption="")  # type: ignore[arg-type]
            client = http or httpx.Client(timeout=30)
            try:
                adapter = MetaAdapter(MetaAccount(binding, client, store or meta_keychain()), upload)
                return reconcile(factory, workspace, plan.id, adapter)
            finally:
                if http is None:
                    client.close()

        binding = XBinding(workspace, destination.id, external_id, handle)
        upload = XUpload(plan=plan.id, handoff=handoff.id, path=None, digest="", text="")  # type: ignore[arg-type]
        client = http or httpx.Client(timeout=30)
        try:
            adapter = XAdapter(XAccount(binding, client, store or x_keychain()), upload)
            return reconcile(factory, workspace, plan.id, adapter)
        finally:
            if http is None:
                client.close()


def sync_plan_metrics(db, workspace: str, plan_id: str, *, http=None, store=None) -> dict:
    """Fetch verified publication counters from the connected provider and persist a snapshot."""
    plan, destination, handoff, conn = _build_plan_context(db, workspace, plan_id)
    event = latest_delivery(db, plan.id)
    if not event or event.state != "verified" or not event.remote_id:
        raise DeliveryBlocked("A verified publication receipt is required before syncing metrics.")

    platform = destination.platform
    external_id = conn.external_account_id
    handle = destination.handle

    if platform == "YouTube Shorts":
        binding = YouTubeBinding(workspace, destination.id, external_id, handle)
        remote = yt_verified_video(db, binding, plan.id)
        if http is not None:
            payload = yt_counters(YouTubeAccount(binding, http, store or yt_keychain()), remote)
        else:
            with yt_client() as transport:
                payload = yt_counters(YouTubeAccount(binding, transport, store or yt_keychain()), remote)
    elif platform in {"Instagram Reels", "Facebook Reels", "Threads"}:
        binding = MetaBinding(workspace, destination.id, platform, external_id, handle)
        upload = MetaUpload(plan=plan.id, handoff=handoff.id, path=None, digest="", caption="")  # type: ignore[arg-type]
        client = http or httpx.Client(timeout=30)
        try:
            adapter = MetaAdapter(MetaAccount(binding, client, store or meta_keychain()), upload)
            payload = adapter.fetch_metrics(event.remote_id)
        finally:
            if http is None:
                client.close()
    else:
        binding = XBinding(workspace, destination.id, external_id, handle)
        upload = XUpload(plan=plan.id, handoff=handoff.id, path=None, digest="", text="")  # type: ignore[arg-type]
        client = http or httpx.Client(timeout=30)
        try:
            adapter = XAdapter(XAccount(binding, client, store or x_keychain()), upload)
            payload = adapter.fetch_metrics(event.remote_id)
        finally:
            if http is None:
                client.close()

    try:
        snap = record_snapshot(
            db,
            workspace,
            plan_id=plan.id,
            observed_at=datetime.fromisoformat(payload["observed_at"]),
            views=payload.get("views"),
            likes=payload.get("likes"),
            comments=payload.get("comments"),
            shares=payload.get("shares"),
            retention_pct=payload.get("retention"),
            source="provider_api",
        )
    except AnalyticsSnapshotError as exc:
        raise DeliveryBlocked(str(exc)) from exc
    return serialize_snapshot(snap)
