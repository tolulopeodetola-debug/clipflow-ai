# Destination capabilities and release gates

Provider references reviewed 23 December 2026. No developer project, OAuth grant, paid entitlement, platform quota, account or live post was tested. Every saved profile is local and disconnected. The validated local delivery path is a user-initiated file export. Later adapter work is documented below. A profile, calendar entry or successful download cannot establish a published post.

| Destination | Official reference | Release gate |
|---|---|---|
| TikTok | [Content Sharing Guidelines](https://developers.tiktok.com/docs/en/content-sharing-guidelines) and [Posting API](https://developers.tiktok.com/docs/en/content-posting-api-overview) | The private owner utility conflicts with the Direct Post intended-use rules. The guidelines also restrict promotional branding and require user control and consent. Keep manual export. Record owner acceptance of this limitation. |
| Instagram Reels | [Instagram content publishing](https://developers.facebook.com/documentation/instagram-platform/content-publishing) | Verify professional account, login method, publishing permission, media transfer and container processing. Check publishing limits and confirm resulting media ID. |
| Facebook Reels | [Reels publishing](https://developers.facebook.com/documentation/video-api/guides/reels-publishing) | Verify Page access and publishing permissions including pages_manage_posts. Validate upload session, processing status and final Page post. |
| YouTube Shorts | [videos.insert](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert) | Verify project, OAuth upload scope, channel, quotas, explicit privacy selection and visibility restrictions. Verify actual publication and Shorts classification independently. |
| X | [Posts API](https://docs.x.com/xdks/ruby/reference/clients/posts) | Confirm write and video upload access, approved cost ceiling and account identity. Reconcile media processing and post ID. Do not assume provider idempotency is enabled. |
| Threads | [Threads posts](https://developers.facebook.com/documentation/threads/posts) | Verify threads_content_publish access, app review or tester role, media processing and final post lookup. |

## Remaining engineering

1. Validate app registration, callback URLs, least-privilege scopes and review status for each permitted provider. Store only opaque credential references in application data. Implement OAuth state, refresh, disconnect and revocation. Never paste tokens into handles, evidence, documentation or Git.
2. Keep scheduling and manual exports usable without credentials. Before enabling remote dispatch, connect the internal journal to an explicitly authorized account task. A manual export plan grants no posting permission. Revalidate policy, approval history, rights, media and destination rules immediately before a write.
3. Exercise expired grants, permission failures, throttling, bounded retries with jitter and ambiguous responses against controlled test doubles. Reconcile uncertain outcomes before resending. Enable real posts only with explicit authorization for the account and content.
4. Verify a remote post by provider ID before recording success. Capture timestamped analytics from authorized responses. Leave unavailable metrics null. Block automatic refill and lifecycle deletion while outcomes remain unresolved.

## YouTube discovery and quota

The separate public metadata adapter uses the official [channel lookup](https://developers.google.com/youtube/v3/docs/channels/list), [search](https://developers.google.com/youtube/v3/docs/search/list) and [video details](https://developers.google.com/youtube/v3/docs/videos/list) endpoints. It accepts an explicit handle or channel ID, or requires channel selection after a name search. It checks channel identity, public visibility and publication dates again before showing results. An absent view count remains unavailable. Provider view totals describe public source videos. They are never treated as account analytics, a trend score, rights evidence or confirmation of publication. Live quota and key access remain untested.

## Google Drive source import · B04

Leave CLIPFLOW_DRIVE_IMPORT at 0 for offline operation. On a trusted loopback server only, enable it with 1 and supply CLIPFLOW_DRIVE_ACCESS_TOKEN from the server environment. Use a short-lived read grant limited to authorized files. Never put the grant in the browser, a pasted URL or version control. There is no token refresh. Configuration status only checks for the flag and token. A 401 requires renewed authorization. Each confirmed attempt can consume quota and disk space.

The importer uses [Drive files.get](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/get) and requires [file metadata](https://developers.google.com/workspace/drive/api/reference/rest/v3/files) including download permission, size and SHA-256. It accepts MP4, MOV, M4V and WebM blobs up to 2 GiB. It rejects redirects and unverified media. Retry requests recheck metadata and use [partial downloads](https://developers.google.com/workspace/drive/api/guides/manage-downloads) for matching incomplete files. A full response restarts the transfer. Private partials under storage/uploads/.drive-staging can remain after interruption or a version change. Protect these as original media. No automatic retention cleanup.

Before live use, validate a permitted small file, interrupted transfer, revoked access, duplicate linkage and separate rights review with the owner's account. Mock tests establish local behavior only.

## Delivery recovery · 24 December 2026

The internal adapter contract and SQLite journal have only been exercised with controlled doubles. No adapter is registered and no HTTP endpoint or worker invokes submission. A future integration must bind the operator's specific account, clip, privacy settings and permission to the plan, check token scope and identity, and validate platform requirements before allowing the claim. The authorization callback must perform local checks only inside the write lock. Never wire an unconditional grant into production.

The stable plan ID identifies the request. A committed submitting record precedes any adapter call. A crash or unknown result requires lookup. A missing receipt is inconclusive. An accepted identifier requires a matching subsequent verification before it counts in Analytics. Only an explicit throttle confirming no write can defer a retry. The journal caps submissions at four with exponential delays, provider minimums and up to ten seconds of jitter. A grant failure, rejection, exhausted budget or mismatched receipt cannot trigger automatic resubmission. A plan with journal history cannot be casually moved or cancelled. No remote cancellation or recovery override is available.

Open work includes provider-specific adapters, secure account binding, credential renewal, independent receipt checks, capability and quota validation, and a controlled recovery path for terminal failures. Verify these against authorized test accounts before enabling workers. The status totals do not imply measured views or retention.

## YouTube desktop integration · 24 December 2026

Local scheduling and preflight work without Google credentials. The account command requires the optional macOS dependency set in backend/requirements-youtube.txt. It explicitly selects the [macOS Keychain backend](https://keyring.readthedocs.io/en/latest/) and has no plaintext fallback. Use a dedicated Google desktop client. Supply CLIPFLOW_GOOGLE_CLIENT_ID and CLIPFLOW_GOOGLE_CLIENT_SECRET through the invoking process environment. Keep grants, session URLs and codes out of logs, database records, Git and chat.

The Accounts screen shows the destination UUID. The operator command accepts a destination UUID and the expected immutable YouTube channel ID. The stored handle must match the channel custom URL. Run only during authorized account testing. Google calls consume quota. A disconnect revokes Google access and can affect other grants for the project. No command below posts a video.

| Command from backend/ | Effect |
|---|---|
| .venv/bin/python -m scripts.youtube_account connect DESTINATION CHANNEL | Opens the [desktop OAuth consent flow](https://developers.google.com/identity/protocols/oauth2/native-app) with a single-use state, S256 PKCE and a temporary IPv4 loopback listener. Requests youtube.readonly and youtube.upload. Stores a refresh grant only after [channel verification](https://developers.google.com/youtube/v3/docs/channels/list). |
| .venv/bin/python -m scripts.youtube_account check DESTINATION CHANNEL | Refreshes access and checks scopes, channel ID and handle. |
| .venv/bin/python -m scripts.youtube_account reconcile DESTINATION CHANNEL --plan PLAN | Uses an existing Keychain session and the pending journal event. A completed session can yield an accepted ID. A separate lookup checks public processing status. Incomplete or missing receipts remain unresolved. No second upload occurs. |
| .venv/bin/python -m scripts.youtube_account metrics DESTINATION CHANNEL --plan PLAN [--save] | Reads [video statistics](https://developers.google.com/youtube/v3/docs/videos/list) for a verified, still-public channel video. Outputs timestamped aggregate counters and optionally persists a snapshot into `metric_snapshots` when `--save` is passed. Missing metrics stay null. |
| .venv/bin/python -m scripts.youtube_account disconnect DESTINATION CHANNEL | Requests revocation and removes the refresh grant only after Google confirms success, marking `destination_connections` disconnected. |
| .venv/bin/python -m scripts.youtube_account cleanup-revoked DESTINATION CHANNEL | Clears local Keychain grant and session entries after external revocation without mutating remote state, marking `destination_connections` revoked. |

The internal adapter implements [resumable session initialization and status probes](https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol). A single media PUT follows authorization and checksum checks. HTTP 308 and ambiguous responses remain unresolved. Automatic partial-byte continuation is disabled. The provider must return the expected fixed Google upload endpoint. No HTTP route, CLI command or automatic worker submits media. The explicit privacy, audience and synthetic-media choices made in Schedule are temporary previews.

Before release, test channel and handle binding, consent denial, rotation and revocation on an approved account. Confirm quota, privacy restrictions and [Google API data retention obligations](https://developers.google.com/youtube/terms/developer-policies). Add grant and session cleanup for external revocation, secure per-plan authorization, and controlled private or unlisted outcomes. Private or unlisted uploads cannot count as verified public posts. Shorts classification is not inferred from upload success.

## Meta media preflight · 24 December 2026

The local Reels checks use the [Instagram publishing reference](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api?entity=request-23987686-894be833-d0b6-4877-859e-c61ae6474d64) and [Facebook Reels reference](https://www.postman.com/meta/facebook/documentation/r56bjfd/facebook-api) from Meta. They inspect the planned MP4 with ffprobe. Instagram checks codecs, sample rate, average frame rate, size, average bitrate, width and duration. Audio bitrate and framing targets are advisory. Facebook checks duration, minimum frame rate, resolution and vertical geometry. Local checks cannot confirm provider acceptance or detect every encoding restriction. Recheck provider requirements before enabling dispatch. The [Threads video container](https://www.postman.com/meta/threads/request/34203612-a51eb091-5c5e-436a-b4bb-c3d53c8aa901) requires an externally reachable asset. No local media is exposed.

## Multi-platform adapters and live publishing gate · 24 December 2026

All five API-capable V1 destinations now have Keychain-backed, host-allowlisted `delivery_adapter.Adapter` implementations wired through `app/services/provider_registry.py` and `app/workers/delivery_worker.py`:

- **YouTube Shorts** (`youtube_auth.py`, `youtube_delivery.py`, `youtube_metrics.py`): Desktop OAuth (S256 PKCE), resumable upload, lookup reconciliation and aggregate video metrics.
- **Instagram Reels, Facebook Reels & Threads** (`meta_delivery.py`): Graph API / Threads API container & Reels upload-session flows, receipt lookup and insights reader. Instagram Reels and Threads require a matching receipt from the staging workflow below.
- **X** (`x_delivery.py`): Chunked media upload (`INIT`/`APPEND`/`FINALIZE`/`STATUS`), v2 tweet creation, author-verified lookup reconciliation and public metrics reader.
- **TikTok**: Strictly blocked from automated dispatch (`manual_export_only`).

All live remote submissions remain disabled by default behind `CLIPFLOW_LIVE_PUBLISHING_ENABLED=0`. No real provider OAuth flow, live upload, post or billing action has been executed. Keep `GLOBAL_DRY_RUN=true` during local testing. It overrides the publishing switch. Any live trial requires separate owner authorization and a connected account.

## Plan authorization · 28 December 2026

Every existing and future calendar item defaults to manual export. An execution-enabled worker only considers due plans with unexpired automatic approval. It reconciles unresolved attempts separately. The account, connection revision, schedule, upload settings, metadata and media fingerprint must match the saved preview. A public link supplied by the owner remains a local report. See the [operator guide](DOCUMENTATION.md) for recovery steps.

## External storage · revision 0024

Only Instagram Reels and Threads can use staging. Keep live publishing off during development. The `stage-media` endpoint requires `confirm_upload` set to true and the calendar's `expected_updated_at`. The profile and platform must allow delivery, dry run must be off, hosting must be configured and the operator must explicitly authorize the upload. A clicked upload can incur charges or expose a file externally. Staging alone cannot authorize publication.

Use the configured `CLIPFLOW_MEDIA_HOST_*` storage settings. An optional `CLIPFLOW_MEDIA_HOST_PUBLIC_BASE_URL` must map to the same object key as the storage bucket. Otherwise ClipFlow issues a 24-hour signed URL and requires 35 minutes of coverage after the later of now or the scheduled time. The API returns receipt metadata and omits the signed URL. A storage or credential change can invalidate it. Review the remote object before retrying any interrupted upload. The former `CLIPFLOW_META_MEDIA_BASE_URL` fallback is no longer used.
