# ClipFlow AI — Comprehensive V1 Documentation & Operations Runbook

[Import videos from links or Excel](Imports.md)

[Review automation, shortlist, worker controls and verified feedback](Automation.md)

[Current local panel architecture, delivery requirements and quarantine lifecycle](Panel-audit.md)

> **Version:** V2.0 Multi-Profile Platform (Schema Revision `0024`, 115 OpenAPI paths, 36 application tables, 13 Next.js routes)
> **Updated:** 27 December 2026
> **Scope:** Centralized autonomous multi-profile, multi-niche, multi-account content clipping & social media publishing platform (`R01–R13`, `B00–B12`, Test Crowd, 30-Day Quarantine, Comma/Excel YouTube Import, 3-Day Inactivity Auto-Sourcing, Hybrid Owner Direct-Publish, and Multi-Profile Brand OS).

---

## 1. Product Overview

ClipFlow AI turns authorized long-form video sources into platform-ready 9:16 vertical short-form clips with burned-in word-highlighted captions, optional workspace branding, automated technical QC, evidence-based 8-dimension AI scoring, hybrid human/autopilot review (up to a 180-minute ceiling), durable internal handoffs, multi-platform scheduling/preflight, guarded live publishing with receipt reconciliation, verified performance analytics, autonomous idle replenishment, and auditable retention cleanup.

### Core Safety & Engineering Invariants
- **Single-owner workspace:** Loopback defaults (`127.0.0.1`), workspace-scoped rows, and immutable job attempts.
- **No fabricated data:** Missing evidence, views, likes, comments, shares, or retention stay `null` (never invented or zero-filled).
- **Fail-closed gates:** Automatic approval and handoff require current verified commercial rights, passing technical QC, valid scoring provenance, and active policy checks. Human approval never waives rights or media checks.
- **Separation of states:** Scoring, content readiness, internal handoff (`queued`), delivery submission (`submitting`/`accepted`), and verified publication (`verified`) are strictly separate states.
- **No double posting:** Every remote submission is claimed inside a SQLite `BEGIN IMMEDIATE` transaction before contacting a provider; timeouts or unknown outcomes require read-only `lookup` reconciliation before any retry.
- **Secrets stay off disk/DB:** OAuth grants and access tokens live in macOS Keychain (`ClipFlow.YouTube.v1`, `ClipFlow.Meta.v1`, `ClipFlow.X.v1`) or server environment variables — never in SQLite, browser variables, logs, or Git.

### Production Resilience Architecture (Inspired by `yt-dlp`, `ClipsAI`, and `Postiz`)
- **Hardened YouTube Acquisition (`app/services/youtube_import.py`):** Automatic multi-client `yt-dlp` fallback (`default` → `web_safari,web_embedded` → `tv_embedded,web`), H.264/AAC MP4 format sorting (`-S`), structured terminal vs. retryable stderr classification, and persisted YouTube **chapters + Most-Replayed heatmap peaks** (`storage/metadata/<video_id>.json`).
- **Semantic Clipping & Dynamic 9:16 Reframing (`app/services/text_tiling.py`, `moment_detection.py`, `clip_renderer.py`):** Zero-heavy-ML lexical **TextTiling** topic-boundary detection for cleanly chunking long videos and generating deterministic fallback clips, YouTube chapter/heatmap signal injection into LLM prompts, and OpenCV HSV shot-boundary detection with per-shot face tracking + adjacent-segment merging + dynamic FFmpeg piecewise `crop` expressions in `smart_crop` mode.
- **Multi-Platform Delivery Hardening (`app/services/provider_errors.py`, `meta_delivery.py`, `x_delivery.py`, `youtube_delivery.py`, `platform_preflight.py`):** Platform-specific error taxonomy (`refresh_token`, `bad_body`, `rate_limited`, `scope_missing`, `disconnect`, `transient`), bounded Meta/Threads container polling (`IN_PROGRESS` → `FINISHED`) and X video transcoding status polling, strict per-platform caption character preflight checks, and canonical clickable `release_url` links in Schedule and delivery event timelines.

---

## 2. System Architecture

```mermaid
flowchart LR
    UI["Next.js 16 Operator UI\n(11 Screens · TanStack Query)"] <--> API["FastAPI REST API\n(80 Paths · SQLite + Alembic 0015)"]
    API --> PW["Processing Worker\n(FFmpeg · faster-whisper · OpenAI)"]
    API --> AW["Autopilot Worker\n(Eligibility · Deadlines · Handoff)"]
    API --> DW["Delivery Worker\n(Reconcile · Guarded Dispatch)"]
    API --> LW["Lifecycle Worker\n(Idle Refill · Retention Tombstones)"]
    PW --> ST["Local Media Storage\n(uploads · audio · processing_results)"]
    DW --> PR["Provider Registry\n(YouTube · Meta · X · TikTok Manual)"]
    PR <--> KC["macOS Keychain\n(OAuth Grants & Sessions)"]
```

### Tech Stack
- **Backend:** Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Alembic (`0024`), SQLite (foreign keys enabled), Pydantic v2, `faster-whisper` (CPU `int8`), OpenAI SDK, FFmpeg (`libass`, `libx264`, `drawtext`) & `ffprobe`, Pillow, OpenCV, SoundFile, `httpx`, `keyring` (macOS Keychain).
- **Frontend:** Next.js 16.5 (App Router, Webpack build), React 19, TypeScript, Tailwind CSS, TanStack Query, Lucide Icons, Base UI / shadcn primitives.

---

## 3. Quick Start (Local Development & Demo)

### Prerequisites
- macOS Apple Silicon (or Linux with FFmpeg `libass` + `libx264` + `drawtext` and `ffprobe` on `PATH`)
- Python 3.12 (`backend/.venv`)
- Node.js 26+ (`frontend/node_modules`)

### 1. Configure Environment
```sh
cd clipflow-ai/backend
cp .env.example .env
# Edit .env to add OPENAI_API_KEY and any optional social credentials
```

### 2. Migrate & Start Backend API
```sh
cd clipflow-ai/backend
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
- API root: `http://127.0.0.1:8000/`
- Health: `http://127.0.0.1:8000/health` and `http://127.0.0.1:8000/api/v1/operations/health`
- Interactive OpenAPI Docs: `http://127.0.0.1:8000/docs`

### 3. Start Frontend UI
```sh
cd clipflow-ai/frontend
npm ci
npm run dev
```
- Operator Dashboard: `http://localhost:3000`
- Optional custom backend URL: set `NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local` and include the frontend origin in `CLIPFLOW_CORS_ORIGINS` on the backend.

### 4. Background Workers (Separate Terminals)
[Multi-profile worker guide](Profile-concurrency.md). Processing executes by default. The supervisor and standalone delivery, lifecycle, panel and feedback workers accept the same `--concurrency 1` through `--concurrency 4` option. Use the supervisor for concurrent Autopilot passes. The standalone Autopilot worker retains its single loop.

| Worker | Dry-Run / Preview | Execute Mode |
|---|---|---|
| Processing | `.venv/bin/python -m app.workers.processing_worker --dry-run --concurrency 2` | `.venv/bin/python -m app.workers.processing_worker --concurrency 2` |
| Autopilot | `.venv/bin/python -m app.workers.autopilot_worker --once` | `.venv/bin/python -m app.workers.autopilot_worker --once --execute` |
| Delivery | `.venv/bin/python -m app.workers.delivery_worker --once` | `CLIPFLOW_LIVE_PUBLISHING_ENABLED=1 .venv/bin/python -m app.workers.delivery_worker --once --execute` |
| Lifecycle (Refill + Cleanup) | `.venv/bin/python -m app.workers.lifecycle_worker --once` | `.venv/bin/python -m app.workers.lifecycle_worker --once --execute-refill --execute-cleanup` |
| **Unified Supervisor (Recommended)** | `.venv/bin/python -m app.workers.supervisor --once` | `.venv/bin/python -m app.workers.supervisor --interval 60 --execute-autopilot` |

---

## 4. Database Schema (Alembic Revision `0024` · 36 Application Tables)

| Revision | Tables | Responsibility |
|---|---|---|
| `0001` | `workspaces`, `videos`, `processing_jobs`, `candidates`, `clip_assets`, `review_decisions` | Core workspace, uploads, durable jobs, attempts, rendered clips, and review history |
| `0002–0003` | `scoring_policies`, `clip_scores` | Versioned 8-dimension scoring policy and evidence-bearing preliminary/final assessments |
| `0004–0006` | `autopilot_policies`, `clip_autopilots`, `autopilot_events`, `autopilot_retries` | Hybrid review lifecycle, 180-min cap, holds/releases, transitions, and bounded retries |
| `0007–0008` | `publishing_handoffs`, `content_rights_evidence` | Durable internal handoff boundary and commercial rights evidence records |
| `0009` | `source_entries` | Canonical source registry, SHA-256 upload fingerprints, URL/Excel batch rows, duplicate links |
| `0010` | `destinations`, `export_plans` | Multi-platform destination profiles, timezone/cadence/daily limits, and export calendar |
| `0011` | `lifecycle_settings`, `source_protection` | Idle window (24–36h), retention periods (90d/90d/7d), activity clock, and source pins |
| `0012` | `source_observations` | Dated operator trend, audience, and historical analytics reports with versioning/withdrawal |
| `0013` | `delivery_events` | Append-only delivery receipt journal per export plan (`submitting`, `accepted`, `verified`, etc.) |
| `0014` | `metric_snapshots`, `replenishment_runs`, `cleanup_events` (+ `lifecycle_settings.automatic_cleanup`, `cleanup_frequency`) | Verified post performance snapshots, idle refill audit log, and retention cleanup tombstones |
| `0015` | `destination_connections` | Non-secret provider connection state, external account IDs, Keychain refs, scopes, and brand handles |
| `0016` | `worker_heartbeats`, `operational_alerts` | Live per-worker heartbeat monitoring (`processing`, `autopilot`, `delivery`, `lifecycle`, `supervisor`) and operator alert history with optional HTTPS webhook notifications |
| `0017` | `panel_sessions`, `panel_votes`, `quarantined_clips` | Platform-specific 5-judge test crowd sessions, individual votes/human overrides, and 30-day Quarantine Bin tracking (`storage/quarantine/`) |
| `0018` | `panel_sessions` adds `vision_model` and `media_sha256` | Local vision review provenance and delivery checks |
| `0019` | `auto_sourcing_configs`, `auto_sourcing_runs` | Inactivity-triggered YouTube creator auto-sourcing (default 3 days / 1–30 days configurable), zero-API-key RSS/yt-dlp discovery, deduplication, and audit history |
| `0020` | `content_profiles` | Multi-profile, multi-niche, multi-account brand OS (8 niche presets, isolated workspaces via `X-ClipFlow-Profile`, per-profile seed creators/channels/keywords, clipping rules, watermarks/framing/captions, daily targets, review mode, and multi-profile worker orchestration) |
| `0021` | `publishing_handoffs`, `autopilot_events` | Withdraw unused handoffs, retain history and enforce active uniqueness. |
| `0022` | `delivery_events` | Persist the fingerprint at submission. No historical backfill. |
| `0023` | `plan_decisions`, `edit_lineage` | Record plan decisions separately from receipts. Preserve edit ancestry and prevent duplicate renders. Downgrade requires both tables to be empty. |
| `0024` | `staged_media` | Retain the latest confirmed upload receipt per plan. Downgrade stops if receipts exist. |

Authoritative schema exports live in `docs/fresh.sql`, `docs/local.sql`, and `docs/orm.sql`.

---

## 5. Operator UI Screens (All 11 Frozen V1 Routes)

| Route | Screen | Key Capabilities |
|---|---|---|
| `/` | **Overview** | Live KPI counts, pipeline funnel, processing queue health, recent clips |
| `/sources` | **Sources** | Local upload, URL paste, `.xlsx` bulk import (up to 500 rows), rights evidence, scoring observations, Drive import, duplicate/similarity check |
| `/processing` | **Processing** | Job queue progress, stage tracking, attempt history, retry failed/interrupted jobs |
| `/clips` | **Clip Library** | Search, filter, sort, pagination, Range-206 video preview, QC report, 8-dimension scoring breakdown, metadata editor, readiness & download |
| `/reviews` | **Review Queue** | Human approve, reject, reopen, reason logging, full audit trail |
| `/panel` | **Test Crowd** | Platform-specific 5-judge community test crowd (YT, IG, TikTok, FB, X, Threads), nomination voting, human judge override, and 30-day Quarantine Bin with 1-click restore & purge preview |
| `/discovery` | **Discovery** | Opt-in YouTube channel/video search, evidence-based niche & trend ranking, idle replenishment preview, dry-run/guarded enqueue, run audit history |
| `/autopilot` | **Autopilot** | Paused-first policy creation, pause/resume, adaptive review window editor (1–180 min), clip hold/release, per-clip dry-run eligibility & handoff inspection |
| `/accounts` | **Accounts** | Server credential readiness panel, 6-platform destination profiles, Google OAuth / Keychain connect & disconnect, brand handle binding, 6-platform capability & release-gate matrix |
| `/schedule` | **Schedule** | Timezone-aware export calendar, slot availability check, performance-based recommended posting hours, 6-platform local preflight, guarded live publish / reconcile / sync metrics, delivery journal timeline, checked MP4 download |
| `/analytics` | **Analytics** | 24h production metrics (unique segments, repeat renders, median wait/processing), job/QC/review distributions, verified post performance (views/likes/comments/shares/retention), platform & niche breakdowns, delivery state summary |
| `/settings` | **Settings** | Storage inventory, retention preferences (90d/90d/7d + daily automatic cleanup toggle + 24–36h idle window), source pinning with protection reasons, dry-run cleanup planner, tombstone audit history |

---

## V2 review and operations

- `GET /api/v1/clips?view=review` selects pending groups before pagination. Supply `focus` with a pending clip ID to open that member on its page. `view=schedule` lists individual approvals after removing existing handoffs. The default library retains each record. Health and profile summaries distinguish review groups, unique media, copies and unverified files.
- `GET /api/v1/clips/{clip_id}/poster` selects a frame locally. `GET /api/v1/clips/{clip_id}/comparison` suggests same-source cuts with at least 50% overlap and samples frames for up to eight additional similar-length clips. Suggestions are advisory. They cannot change a decision or prove originality.
- A pending duplicate requires human review. An approved or queued copy in this profile blocks a second approval. Reuse after rejection or across profiles requires a reason and `confirm_reuse` on approval. Inspect the decision history first. In Schedule, follow each permission link to its source. Existing handoffs report `video_id` and current `rights_confirmed`. The API checks permissions again for the proposed export time. Reconcile overdue plans before retrying.
- `GET /api/v1/operations/workers` reports process state, check-ins, queue activity and host resources. Use Processing to issue a confirmed POST from the loopback UI on port 3000 with `X-ClipFlow-Control: local-only`. Select 1–4 slots for all active profiles, up to one job per profile. Processing runs real queued work with installed local models. Missing models can fail jobs. Supervisor preview skips discovery and records operational history. Neither managed process inherits provider credentials. A crashing process gets up to two restarts. Retry interrupted jobs manually. Standalone workers remain under their original operator’s control.
- Analytics returns an `editorial` section. Each verified plan contributes its latest observation. Compare retention within one platform, with at least three measured posts per duration group and two groups before suggesting a test. Missing data remains unknown. An observed difference cannot establish causation.

### Reviewing and recovering clips

- Use `export_ready` and `export_blockers` for manual downloads. A technically ready render can still lack permission or a required review. The publishing-ready list applies these checks. A download never verifies delivery.
- Dismiss copy records a rejection with the approved peer ID in `duplicate_of`. The server verifies identical media and current approval. A normal rejection retains the separate intentional reuse check.
- `GET /api/v1/clips/{clip_id}/editorial-checks` reports opening text, cue timing and phrases above 20 characters per second. `POST /api/v1/clips/{clip_id}/compare-stories` compares descriptions for up to 12 recent alternatives with local Ollama. Inspect the videos before relying on suggestions.
- `POST /api/v1/clips/{clip_id}/rescore` fills a missing final assessment using the stored transcript, quality report, policy and installed local model. Existing scores remain unchanged. Missing evidence can still prevent automatic eligibility.
- Verify the destination before cancelling an unused plan. Once all plans are cancelled and there is no delivery history, use Schedule or `POST /api/v1/distribution/handoffs/{handoff_id}/withdraw` with `confirmed_unpublished` set to true and a reason. Withdrawal returns the clip to review, preserves the original handoff and requires fresh approval. If delivery is uncertain, reconcile first.
- Worker check-ins distinguish preview and execution. Portfolio estimates multiply completed job-hours by the optional rate, counting overlapping jobs individually. Analytics uses the original handoff score from before the first submission and needs at least five paired samples per platform for the Test Crowd comparison.

Managed processing limits new work to one slot at 90% memory usage or higher, when one-minute load exceeds the CPU count, or below 5 GiB free. Below 2 GiB it pauses new work. Running jobs finish normally. Command-line loops can opt in with `CLIPFLOW_ADAPTIVE_SLOTS=1`.

### Editing and comparing

Use the full-screen editor from Review or the clip preview. Zoom the waveform from 1× to 8×, drag either endpoint and use **Play selection** to audition the trim. The preview still shows the edited version. Timed playback shows the original render. Arrow keys select a cue, K toggles playback, and Escape closes the editor outside an active render. These shortcuts yield to text and media controls.

Contiguous identical word highlights count as one visible phrase. Changing the text updates those highlights together. Timing changes affect one cue. If the word count changes, the edited phrase uses plain text because highlight timing is unknown. Review quiet audio intervals of at least 0.6 seconds before trimming. Optional edge trimming retains a short margin. Interior gaps are never cut automatically. Local transcripts can carry per-word confidence. Values below 65% are listening prompts. Missing confidence remains unknown.


1. Choose **Caption timeline and framing** in Review or Clip library. Use a cue or the dropdown to seek. Times are seconds from the beginning of the clip. Playback uses the original. Set in and out on the waveform and turn on **Show draft frame** to inspect the edited still. Use fit or blur to preserve wide scenes. Follow face estimates motion visually. Choose manual framing if it follows the wrong person. Caption drafts persist in local browser storage per profile, clip and version. Undo and redo last for the current editing session. Reset a draft to remove it from this browser.
2. The captions PUT accepts paired integer `start_cs` and `end_cs` in centiseconds, optional `expected_version` and at most 500 edited cues. An active handoff locks rendering. Each successful render creates another clip version. Follow the returned `clip_id`. The original keeps its file, decisions and scores. Review and score the new version separately. Open or compare prior cuts from version history. The optional `trim_start_cs` and `trim_end_cs` bound the retained interval. Keep at least one second and one cue when trimming. Use `crop_center` from 0 to 1 with smart crop to set a horizontal position. POST the same inputs with `preview_cs` to `/api/v1/clips/{clip_id}/caption-preview` for a temporary JPEG preview.
3. Find similar cuts to compare two players. The second player starts muted. Indexed uploads with at least 80% source interval overlap across profiles trigger a count in editorial checks. This is advisory. No other profile's titles or IDs are disclosed.
4. `POST /api/v1/clips/{clip_id}/hook-options` drafts two headlines with local Ollama. Check accuracy before a vote. Each reviewer picks one option on the same device. The order is randomized per vote. Use one alias per reviewer. Votes and aliases persist in this browser until replaced or browser storage is cleared. Codes cannot verify identity. End the vote to see results. A majority winner can replace a pending title only after confirmation. Clip metrics cannot establish headline lift. **Analyze story locally** requests a caption-only assessment of context, emotional arc and payoff from `POST /api/v1/clips/{clip_id}/story-review`. The model has no approval authority.
5. Use review tags to guide future selections. A fixed editorial reminder activates after three distinct human rejections with the same tag among the last 100 decisions for a profile. Only the most recent decision per clip counts. Reopening removes that signal. Dismissed duplicates and free-form note contents are excluded from prompts.

### Planning and interpreting results

- When a manual download is blocked, open **Schedule → Export plans**. The library checks the same decisions and directs multiple destinations to Schedule. For an overdue slot, verify the destination independently before recording a decision. A suspended, automatic, awaiting-approval or reported-posted plan prevents manual download. A checked unpublished plan without delivery history can return to manual work.
- Owner-reported posts no longer count as pending exports. Discovery identifies a separate hold on unverified owner reports. Review the saved link and plan history. Do not retry a publication or create a provider receipt from an owner statement. A manual-only post without independent provider evidence remains protected. Automatic refill stays blocked.
- **Test Crowd** comparisons group observations by distinct media fingerprint. Individual AI roles are separated by platform and model. Only a complete set of distinct roles recorded before submission contributes. At least five distinct renders and variation in both measures are needed for a correlation. This is observational evidence. It does not establish lift or automatically change weights.


- In Schedule, drag a future eligible plan to a date or select the plan and choose a date. The proposal preserves the local hour and minute and checks the destination timezone and limits. Confirm the reschedule to save. Rescheduling clears authorization and returns to manual export.
- Use **Plan action** to suspend an uncertain plan. If a provider attempt is unresolved, reconcile it before any retry. Otherwise check the destination, then record a public post URL and actual publishing time or confirm nothing was posted. Owner reports close the plan without verified analytics. Closing an unused plan cancels the slot. Withdraw an unused handoff separately to return the clip to review.
- All plans start as manual exports. The plan endpoints `POST /api/v1/distribution/plans/{plan_id}/approval-preview` and `POST /api/v1/distribution/plans/{plan_id}/decisions` separate inspection and authorization. A request for approval records intent only. Preview YouTube visibility, audience and synthetic media choices explicitly. A due plan requires an unpublished check within the last 30 minutes before automatic approval. Approval expires 30 minutes after the later of approval and scheduled time. A change to media, metadata, connection or settings requires a fresh review. A direct publish request requires the current decision ID and explicit confirmation. TikTok remains manual. A global dry run blocks submission even when the live switch is on.
- Analytics shows a daily editorial suggestion, with verified comparisons and active review reminders taking priority over general guidance. The retention forecast uses a historical average within the same platform and duration band. At least five earlier measured clips and three later tests are required. Average error is in percentage points. Test Crowd correlation excludes legacy attempts with no fingerprint.
- Profiles estimates net earnings for the last 24 hours from entered revenue minus entered additional costs and estimated compute. All inputs stay in the current view. Missing processing measurements leave the estimate blank. Treat the result as a planning estimate and reconcile with actual bills.

## 6. REST API Surface (115 Paths)

Full machine-readable contract: `docs/openapi.json`.

- **Health, Workers, Alerts & Calibration (`/health`, `/api/v1/operations/*`)**
  - `GET /health` checks API availability. `GET /api/v1/operations/health` reports degraded status for missed worker check-ins, unresolved alerts, past-due unverified exports or legacy permission grants. `worker_issues`, `overdue_exports` and `legacy_permission_video_ids` are computed at read time. `active_alert_count` describes the returned persistent alerts, which can be acknowledged independently. Acknowledging an alert cannot clear an underlying worker or permission issue.
  - `GET /api/v1/profiles` includes per-workspace pending reviews, outstanding exports, next future export, most recent verified delivery timestamp, permission review count and nullable verified views. A scheduled plan with a verified event no longer counts as outstanding.
  - `GET /api/v1/operations/alerts`, `POST /api/v1/operations/alerts/{id}/acknowledge`
  - `GET /api/v1/operations/analytics`, `GET/POST /api/v1/operations/metrics/snapshots`, `GET /api/v1/operations/calibration`
  - `GET /api/v1/operations/inventory`, `PUT /api/v1/operations/settings`, `POST /api/v1/operations/activity`, `PUT /api/v1/operations/videos/{video_id}/pin`
  - `POST /api/v1/operations/cleanup/plan`, `GET /api/v1/operations/cleanup/history`
  - `GET /api/v1/operations/refill`, `POST /api/v1/operations/refill/run`
- **Videos, Sources & Discovery (`/api/v1/videos/*`, `/api/v1/sources/*`)**
  - Upload, list, stream, process (`POST /api/v1/videos/{id}/process`) — supports local `faster-whisper` or `CLIPFLOW_TRANSCRIPTION_PROVIDER=openai`
  - Registry, bulk URL/Excel import, link local upload, similarity check, opt-in Drive import, opt-in YouTube search, dated observations (`GET/POST/PUT withdraw`), `GET /api/v1/sources/niche-ranking`
- **Jobs, Clips, Captions, Reviews & Metadata (`/api/v1/jobs/*`, `/api/v1/clips/*`)**
  - Job listing/status/retry/result; clip search/filter/stats/scoring/preview/download/readiness; approve/reject/reopen/history; metadata PATCH; **editable captions & framing/loudnorm re-render** (`GET/PUT /api/v1/clips/{id}/captions` supporting `blur_fill`, `smart_crop`, `pad`, and `-14 LUFS loudnorm`)
- **Autopilot & Rights (`/api/v1/operator/*`)**
  - Dashboard, paused-first policy toggle, review window editor, hold/release intervention, per-clip dry-run, source rights verify/append/revoke
- **Test Crowd Judges & 30-Day Quarantine (`/api/v1/panel/*`)**
  - `GET /api/v1/panel/personas`, `GET /api/v1/panel/sessions`, `POST /api/v1/panel/clips/{clip_id}/judge`, `POST /api/v1/panel/sessions/{session_id}/vote`
  - `GET /api/v1/panel/quarantine`, `POST /api/v1/panel/quarantine/{clip_id}`, `POST /api/v1/panel/quarantine/{clip_id}/restore`, `POST /api/v1/panel/quarantine/purge`
- **Accounts, Scheduling, Media Staging & Guarded Delivery (`/api/v1/distribution/*`)**
  - `GET /api/v1/distribution`, `GET /api/v1/distribution/capabilities`, `GET /api/v1/distribution/credentials-status`
  - `POST /api/v1/distribution/destinations`, `PUT .../brand`, `POST .../connect`, `POST .../disconnect`, `GET .../recommended-slots`
  - `POST /api/v1/distribution/plans/preview`, `PUT /api/v1/distribution/plans`, `POST .../cancel`, `GET .../download`
  - `POST .../preflight`, `POST .../youtube-preview`, `POST .../reels-preview`, `POST .../stage-media` (S3/Cloudflare R2 SigV4 HTTPS staging)
  - `GET .../events`, `POST .../publish`, `POST .../reconcile`, `POST .../sync-metrics`

---

## 7. Connecting Credentials & Going Live

Edit `clipflow-ai/backend/.env` (never commit `.env`):

1. **OpenAI (Live Moment Detection & 8-Dimension Scoring)**
   - Set `OPENAI_API_KEY=sk-...`
2. **YouTube Shorts (Fastest Live Social Publishing)**
   - In Google Cloud Console, enable **YouTube Data API v3**, create an **OAuth 2.0 Desktop App** client, and add your Google email as a Test User.
   - Set `CLIPFLOW_GOOGLE_CLIENT_ID` and `CLIPFLOW_GOOGLE_CLIENT_SECRET` in `backend/.env`.
   - Restart backend → open **Accounts** → add your YouTube Shorts destination → click **Connect YouTube account**, enter your Channel ID (`UC...`), and complete Google login in your browser (stored in macOS Keychain).
   - Or via CLI: `.venv/bin/python -m scripts.youtube_account connect <DESTINATION_UUID> <CHANNEL_ID>`.
3. **Meta (Instagram Reels, Facebook Reels, Threads)**
   - Meta account configuration uses `CLIPFLOW_META_APP_ID` and `CLIPFLOW_META_APP_SECRET`. Instagram Reels and Threads require a confirmed per-plan storage receipt. See [provider gates](Provider-gates.md). The old generic media base URL no longer authorizes delivery.
   - Bind your Page / IG Professional / Threads Account ID & access token in **Accounts** (stored in macOS Keychain).
4. **X (Twitter)**
   - Set `CLIPFLOW_X_CLIENT_ID` and `CLIPFLOW_X_CLIENT_SECRET` (requires paid X API write + video upload tier).
   - Bind your numeric X User ID & OAuth token in **Accounts**.
5. **Enable Guarded Live Publishing**
   - Set `CLIPFLOW_LIVE_PUBLISHING_ENABLED=1` and restart backend.
   - Start with `private` or `unlisted` visibility on YouTube, verify receipt with **Reconcile receipt**, then pull live counters with **Sync live metrics**.
6. **TikTok**
   - Kept strictly as **Manual Export Only** (TikTok Direct Post rules exclude private single-owner automation utilities). Use **Check TikTok format** and **Download MP4**.

---

## 8. Deployment Guide (GitHub & Vercel)

### GitHub (Private Repository)
Never commit `.env`, `clipflow.db`, `backend/storage/`, `backend/models/`, `.bak` files, or the local `docs/*.pdf` files (all ignored by root `.gitignore`).
```sh
gh auth login
gh repo create clipflow-ai --private --source=. --remote=origin --push
```

### Vercel (Next.js Frontend)
- Deploy `clipflow-ai/frontend` as a Vercel project (`frontend/vercel.json` is preconfigured for Next.js Webpack builds).
- Set `NEXT_PUBLIC_API_BASE_URL` in Vercel Project Environment Variables:
  - For local operator use: `http://127.0.0.1:8000/api/v1` (your local browser connects directly to your local FastAPI backend while viewing the Vercel-hosted UI — add your Vercel URL to `CLIPFLOW_CORS_ORIGINS` in `backend/.env`).
  - Note: The FastAPI media processing backend (FFmpeg, `faster-whisper`, SQLite, local disk storage, macOS Keychain) is designed for local single-owner execution in V1. Cloud object storage, PostgreSQL, and distributed GPU workers belong to V2.

---

## 9. Testing, Capacity & Backup/Restore Verification

```sh
# Backend full isolated regression suite (1,932 tests)
cd clipflow-ai/backend
env -u OPENAI_API_KEY -u YOUTUBE_API_KEY -u CLIPFLOW_DRIVE_ACCESS_TOKEN \
  -u CLIPFLOW_GOOGLE_CLIENT_ID -u CLIPFLOW_GOOGLE_CLIENT_SECRET \
  -u CLIPFLOW_META_APP_ID -u CLIPFLOW_META_APP_SECRET \
  -u CLIPFLOW_X_CLIENT_ID -u CLIPFLOW_X_CLIENT_SECRET \
  -u CLIPFLOW_LIVE_PUBLISHING_ENABLED \
  .venv/bin/python -m unittest discover -s tests -q

# Optional 50-clip offline capacity drill (5 jobs -> 50 unique clips in ~52s)
.venv/bin/python -m unittest discover -s tests -p workload_50.py -q

# Coordinated read-only SQLite backup & storage SHA-256 restore drill
.venv/bin/python -m scripts.backup_restore_drill

# Frontend tests, lint, TypeScript & production Webpack build
cd ../frontend
npm test && npm run lint && node_modules/.bin/tsc --noEmit --incremental false && npm run build
```

---

## 10. Live Demo Script (5-Minute Walkthrough)

1. **Overview (`/`) & Header Status:** Show live API connectivity, Autopilot status badge, database revision (`0015`), pipeline funnel, and existing generated clips.
2. **Sources (`/sources`):** Show uploaded videos, SHA-256 registry, bulk URL/Excel import, Source Rights panel, and Scoring Observations panel.
3. **Clips (`/clips`) & Reviews (`/reviews`):** Play a vertical 720×1280 captioned clip preview, inspect the 14-check QC report and 8-dimension scoring evidence, and review decision audit trail.
4. **Autopilot (`/autopilot`):** Show paused-first policy, adaptive review windows (up to 180 min), hold/release controls, and per-clip dry-run eligibility/handoff checks.
5. **Accounts (`/accounts`):** Show **Server credential & live readiness**, the **6-platform capability & release-gate matrix**, brand handle binding, and the YouTube Google OAuth / Meta / X Keychain connection panels.
6. **Schedule (`/schedule`):** Show destination calendar, slot check, recommended posting windows, universal 6-platform format preflight, guarded publish/reconcile/metrics controls, and MP4 download.
7. **Discovery (`/discovery`), Analytics (`/analytics`) & Settings (`/settings`):** Show niche & trend ranking, autonomous idle replenishment dry-run check, verified post performance dashboard, retention preferences (90d/90d/7d + daily cleanup), source pinning, and dry-run cleanup planner.
