# ClipFlow AI

[Import videos from links or Excel](docs/Imports.md)

[Review automation, shortlist, worker controls and verified feedback](docs/Automation.md)

Single-owner production workspace for authorized short-form video. [Comprehensive documentation & runbook](docs/DOCUMENTATION.md) · [V1 audit, roadmap and handoff](docs/V1.md) · [Architecture and contracts](docs/Architecture.md) · [Provider gates](docs/Provider-gates.md) · [Agent instructions](AGENTS.md)

[Local Ollama panel, posting rules, retention and release priorities](docs/Panel-audit.md)

## Local setup

Use [observed versions](docs/runtime-versions.txt). Install FFmpeg with libass, libx264 and drawtext, plus ffprobe on PATH. The vertical caption profile uses Verdana Bold at its macOS system path. In a **new disposable checkout** with no inherited database or API credentials, from backend/ run

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The pinned environment passed pip check. Installation into a fresh virtual environment remains unverified. Never apply these migration instructions to an existing database without backup and rehearsal. Export DATABASE_URL before process startup if overriding the default. See backend/.env.example. Check /health and /docs. Keep this unauthenticated development API local.

In frontend/ run `npm ci` then `npm run dev`. Defaults target loopback ports 3000 and 8000. See frontend/.env.example. Public browser variables must never contain secrets.

Processing is separate. After authorizing model downloads and any API spend, run `.venv/bin/python -m app.workers.processing_worker` in backend/ against an isolated queue. First transcription can fetch Whisper small. Leave automation and live providers disabled during baseline checks.

## Daily workspace

Home opens the current profile’s review queue, export exceptions, source permissions and worker check-ins. Profiles compares all brands in one view. Content groups Sources, Discovery, Processing and Clip library. Review includes the video queue and Test crowd. Publishing groups Schedule and Accounts. Analytics shows measured performance. Autopilot and Settings remain accessible from the sidebar.

Review groups identical files while preserving every attempt and decision in Clip library. Open a group to compare decisions, inspect the opening hook and check for overlapping cuts. Arrow keys move between clips. Alt+A and Alt+R ask for confirmation. A draft note stays in the current browser tab until submitted or cleared. Schedule shows the remaining checks for approved clips and links to the relevant permissions.

Use **Sources → Source library → Source rights** to replace any generic import confirmation with evidence for the specific video. Confirm only the permissions you actually hold. Retrieval and queueing cannot grant redistribution or commercial rights. The API rejects requests to set `auto_rights` or `auto_record_rights` to true. Existing records are preserved for audit.

Human Review overrides conflicting stored settings. Switching review modes pauses an existing policy. Choose Hybrid review before enabling automatic approval, then inspect the paused policy in Autopilot. A daily goal is a planning target. Destination limits govern scheduling. Caption style changes apply to new renders.

Check the destination before retrying a past-due export. Missing delivery confirmation does not establish whether a manual post occurred. API availability, worker check-ins, automation policy, human approval and live publication are separate signals.

## Running multiple profiles

Use **Profiles** to create or resume each brand. Select a different profile in each browser tab. Each tab keeps its own selection across reloads. A fresh tab defaults to the default workspace unless the browser copied an opener's session. The profile cards show queued, running, failed and interrupted jobs plus recent supervisor status.

**Processing → Local workers** controls all active profiles on this machine. Starting Processing runs queued jobs with installed local models. Supervisor preview records local checks with external discovery, delivery and cleanup execution disabled. Stop and restart only apply to workers started by this API instance. See the [runbook](docs/DOCUMENTATION.md) for limits.

From `backend/`, preview the next two processing slots without starting jobs, downloading models, recording heartbeats or changing attempts.

```sh
.venv/bin/python -m app.workers.processing_worker --dry-run --concurrency 2
```

After approving model use and reviewing the queue, start **one** processing worker for this library. The command below executes jobs and may use configured providers.

```sh
.venv/bin/python -m app.workers.processing_worker --concurrency 2
```

The range is 1–4, with 1 as the default. A profile uses at most one processing slot. A second slot needs a different eligible profile. Pausing or archiving prevents new claims and leaves queued jobs intact. Let current jobs finish before restarting. A restart marks interrupted attempts for manual retry. The processing worker's `--once` still runs at most one job.

For a separate preview of review, internal handoff, delivery and lifecycle work on an isolated, uncredentialed installation, use `.venv/bin/python -m app.workers.supervisor --once --concurrency 2`. The supervisor writes local operational records and can perform configured discovery lookups. Use one supervisor per library. Keep overlapping standalone passes off. [Concurrency audit, limits and tests](docs/Profile-concurrency.md).

## Workspace branding

Export `CLIPFLOW_WATERMARKS='{"default":"@YourHandle"}'` in the processing worker environment to opt in. Keys are workspace slugs. Omitted workspaces render without a mark. Handles accept 1–24 ASCII letters, digits, spaces and @ . _ - characters. Invalid configured text fails the render. A padded 720×1280 frame preserves the complete source and the caption layout. Branding affects future renders only.

## Regression checks

In a disposable backend copy with external credentials unset run `.venv/bin/python -m unittest discover -s tests -q`. Tests build local Alembic databases and synthetic assets. No private database, model download or existing storage is required. Expected failure-injection traces can appear in a passing run. Check the process exit code and final summary.

In frontend/ use Node 26 as recorded in docs/runtime-versions.txt. Run `npm test`, `npm run lint`, `node_modules/.bin/tsc --noEmit --incremental false` and `npm run build`. Webpack and Turbopack use the same Tailwind PostCSS plugin. Both production builds check for compiled layout and navigation rules. The default production build uses Webpack. `npm run build:turbo` retains the Turbopack path for hosts that permit worker port binding. Node tests cover download policy, display helpers, per-tab selection and profile-specific media URLs. For an optional browser regression, run the frontend and uncredentialed API on loopback with two playable pending groups in the default profile and Chrome installed. With playwright-core 1.50.1 available via Node module resolution or NODE_PATH, run `node tests/workspace-smoke.mjs`. It checks all 13 screens at 1390 and 375 pixels, verifies landscape player clearance at 844 × 390, opens a specific clip, checks navigation, draft restoration and the permissions link when present, and blocks browser writes.

## Internal handoff

Against a disposable migrated database, `.venv/bin/python -m app.workers.autopilot_worker --once` previews one cycle. Execution requires explicit `--execute` and can change reviews and internal queue records. Each cycle processes up to the configured limit for review work and separately up to that limit for existing approved clips. A missing or expired rights record blocks automatic approval. Human approval never waives handoff checks. A queued record does not authorize posting. External dispatch requires separate provider setup and authorization.

The two original PDFs in docs/ stay local because the checkpoint materials include personal conversation references. The scope matrix travels with source. Keep private backups of those originals, SQLite and corresponding storage separately from Git.

## Operator workflows

- **Sources** accepts local uploads, pasted HTTPS references and literal Excel rows. Use an .xlsx workbook up to 2 MB with URL, creator and niche in columns A–C of sheet1, up to 500 data rows. Formulas are invalid. The registry keeps normalized provider identities and row outcomes. Link a permitted local copy to a blocked reference. Drive import is disabled by default. See [provider gates](docs/Provider-gates.md) for authorization and retry behavior. Check for duplicates compares registered file hashes and samples recent local videos using FFmpeg and ffprobe. Visual matches require human review.
- Expand **Source rights** on a video to record or revoke verified permissions. Store a local document reference without credentials. The operator remains responsible for verifying the underlying authorization.
- **Autopilot** creates a paused policy. Review the settings and per-clip checks before enabling. A dry run cannot grant publishing permission. Holds and releases require a reason. The worker is separate from the web server.
- **Accounts** records local destination preferences. **Schedule** accepts clips with durable internal handoffs and supports rescheduling, cancellation and checked manual downloads. Enter times in the browser's local zone. Limits use the destination zone. Review [provider gates](docs/Provider-gates.md) before sharing content.
- **Discovery** searches the registry and previews authorized local refill candidates. **Analytics** reports internal operational counts. **Settings** shows a read-only inventory and stores source pins, retention preferences and the refill idle window. No external analytics, automatic replenishment or deletion runs from these views.
- **Review** offers Dismiss copy when an identical approved clip exists. Compare the decisions before dismissing. Rescore clip uses installed local Ollama to fill a missing final assessment. It leaves the video and review decision intact. Manual export requires current permissions and a valid approval.
- **Schedule** can return an unused handoff to review. Verify the destination first. Cancel every unused plan, confirm nothing was published and supply a reason. Any delivery activity prevents withdrawal.

- **Home** reports manual export readiness, the number of review groups, approvals and overdue plans. Open **Schedule** for individual blockers. A past-due plan without a receipt needs a destination check. Schedule saves the reason and timestamp. A reported link stays separate from verified receipts. Suspend an uncertain plan and reconcile before retrying.
- **Review → Caption timeline and framing** lets you scrub audio, edit captions, trim the cut and check a draft frame before rendering with local FFmpeg. Each new version needs review. Open earlier cuts from version history. Drafts and headline votes stay in this browser. **Opening, captions and story similarity** offers a local story critique and a randomized headline test. Applying a preferred headline requires confirmation.
- **Schedule** defaults every plan to manual export, including existing plans. Optional automatic delivery requires explicit approval of a connected destination, exact content and settings. Changing the schedule clears approval. Keep `GLOBAL_DRY_RUN=true` and `CLIPFLOW_LIVE_PUBLISHING_ENABLED=0` for local use. See the [operator guide](docs/DOCUMENTATION.md) for recovery and expiry rules.
- **Analytics** explains rejection patterns and estimates retention by platform and duration once enough time-ordered results exist. **Profiles** includes a session-only calculator using the last 24 hours of measured compute. See the [runbook](docs/DOCUMENTATION.md) for assumptions.

[Release checks and current evidence](docs/Release-checks.md) cover export safety, recovery, editing and concurrency. The full-screen editor keeps playback visible while you zoom, trim and correct a phrase. Desktop shortcuts include the arrow keys for cue selection and K for playback when focus is outside form fields and video controls.

Migration head is 0024. The staging receipt table starts empty. Downgrade stops if it contains records. Revision 0023 protects plan decisions and edit history. The delivery journal now records submitted media identity. Historical submissions without fingerprints remain unknown. Downgrade refuses to lose this evidence. Stop writers before upgrading. Revision 0021 retains withdrawn handoffs and limits each clip to one active handoff. Once a withdrawal exists, rollback requires a verified pre-upgrade backup and a plan for subsequent changes. For existing installations, first back up the database and media and rehearse on a disposable copy. After upgrading, run `.venv/bin/python -m scripts.index_uploads` in backend/ to preview historical file indexing. The optional `--apply` flag adds registry rows for existing uploads without modifying media. Repeated runs skip indexed videos. The working database in this workspace has already been upgraded and indexed.

- **Multi-Profile Brand OS (`0020`):** Operate multiple independent content profiles (e.g., Influencer Clipping, Entertainment, Sports, Gaming, Movies & TV, Podcasts, Motivation, Custom Niche) from `/profiles` and the global Profile Switcher (`X-ClipFlow-Profile`). Each profile isolates its own sources, videos, clipping rules, branding/watermarks, schedules, analytics, and connected social media accounts across TikTok, Instagram Reels, Facebook Reels, YouTube Shorts, X, and Threads, with multi-profile background worker orchestration.

- **Extraction, Clipping & Publishing Resilience (yt-dlp / ClipsAI / Postiz Patterns):**
  - **Hardened YouTube Acquisition:** Multi-client `yt-dlp` player fallback (`default` → `web_safari,web_embedded` → `tv_embedded,web`), `-S res:1080,vcodec:h264,acodec:aac,ext:mp4:m4a` format sorting, structured stderr error classification (private/live/geo/oversize/403), and YouTube chapter + **Most-Replayed heatmap** signal persistence (`storage/metadata/<video_id>.json`).
  - **Semantic Segmentation & Dynamic Reframing:** Lightweight pure-Python **TextTiling** (`app/services/text_tiling.py`) topic-boundary chunking for long transcripts + deterministic fallback candidate generation + YouTube heatmap/chapter prompt grounding, paired with **scene-cut-aware dynamic 9:16 `smart_crop`** (OpenCV HSV shot-boundary detection, per-shot frontal/profile face tracking, identical-shot merging, and piecewise FFmpeg `crop` expressions).
  - **Multi-Platform Publishing Resilience:** Structured per-platform error classification (`app/services/provider_errors.py`) covering YouTube, Instagram Reels, Facebook Reels, Threads, and X error codes; bounded Meta/Threads container polling (`IN_PROGRESS` → `FINISHED`) and X video `STATUS` polling; caption-length preflight enforcement across all 6 platforms; and clickable canonical `release_url` links surfaced in Schedule & delivery journals.

- **Sources & Inactivity Auto-Sourcing (`0019`):** Paste a single link, multiple comma-separated or line-separated links, or upload an `.xlsx` workbook (Columns A–D) with optional explicit direct YouTube retrieval rights (`youtube_approved=true`) and automatic clipping queue (`queue=true`). In **Discovery**, configure the inactivity auto-sourcing duration (default `3` days, range `1–30` days) to automatically discover fresh YouTube videos from previously registered creators/channels (via YouTube Data API when configured, or zero-API-key YouTube channel RSS + `yt-dlp` fallback), retrieve them, and queue clipping.

## Optional YouTube metadata search

Discovery works locally by default. To opt in, set CLIPFLOW_YOUTUBE_DISCOVERY=1 and YOUTUBE_API_KEY in the backend process environment, then restart that process. Keep the key server-side. Never prefix it with NEXT_PUBLIC. The configuration indicator checks presence only. The server sends no YouTube requests until the operator confirms quota use for a lookup.

Enter a creator name to find candidate channels, then select the right channel and confirm the video search. A handle or channel ID can be used directly. Publication dates are inclusive UTC days. Each confirmed action makes at most three metadata requests and shows up to 20 public matches. Registering a result adds its reference and channel name to the local registry. No media is fetched and no rights are granted. Use the separate registration date filters to find saved references.

## Lifecycle preferences

Settings saves the idle window (24–36 hours), retention periods (90 days for originals and published clips, 7 days for intermediate audio by default) and per-source pins. Pins cover the source and its derived media. A local presence signal is sent at most once per minute after trusted pointer or keyboard input under normal operation. It contains no keys, positions or text. Only the latest timestamp is kept. Background polling does not count as activity. The activity clock is advisory. Unknown publication state blocks refill. No automatic deletion or job creation is enabled by these preferences.

### Scoring evidence and review controls

In Sources, open Scoring evidence on an upload. Record a dated trend report, audience profile or historical analytics summary with a plain report identifier. Use aggregate information you have verified. The summary goes into future scoring requests. Never enter sensitive data. Report identifiers stay local. The default validity limits are seven days for trends and 90 days for audience or historical reports. A replacement or withdrawal can block a prior score from automation. Reprocess only when authorized to use the model and its associated budget.

Pause Autopilot to edit review settings. Saving leaves automation paused. Existing deadlines stay unchanged. In Schedule, Check time evaluates a proposed manual export without saving. Settings lists retention thresholds and source protection reasons. No remote publishing, automatic deletion or refill is enabled by these controls.

## YouTube account and delivery checks

Accounts shows each YouTube destination ID. Schedule offers a local metadata check for a planned YouTube clip. It rechecks rights, media and scoring without opening a Google session. The optional desktop account command uses macOS Keychain and the dependencies in backend/requirements-youtube.txt. See [provider gates](docs/Provider-gates.md) for the explicit account commands and limitations. Live submission is disconnected.

Schedule also checks planned files locally across all six V1 platforms (`POST /api/v1/distribution/plans/{plan_id}/preflight`, plus dedicated YouTube metadata and Meta Reels checks) and displays performance-based posting windows once verified metric snapshots exist.

## Lifecycle, delivery workers, supervisor and restore drill

- Run `.venv/bin/python -m app.workers.supervisor --once` in backend/ for a single unified dry-run pass across autopilot, delivery and lifecycle workers with live heartbeat recording in `worker_heartbeats` and alert monitoring in `operational_alerts`.
- Standalone lifecycle, delivery, panel, feedback and autopilot workers preview by default. Remote dispatch requires separate authorization and live publishing configuration. Processing executes by default. Use its explicit `--dry-run` for a queue preview.
- Framing & audio polish: `CLIPFLOW_FRAMING_MODE=pad|blur_fill|smart_crop` and `CLIPFLOW_AUDIO_LOUDNORM=0|1`, plus inline subtitle typo editing & re-render via `GET/PUT /api/v1/clips/{clip_id}/captions`.
- Run `.venv/bin/python -m scripts.backup_restore_drill` to verify an isolated online SQLite backup and SHA-256 media parity.
- See `backend/.env.example` for all optional provider credentials (OpenAI, Whisper API, YouTube OAuth/Discovery, Google Drive, Meta Graph/Threads, X, R2/S3 media staging and HTTPS alert webhook). Secrets stay strictly server-side or in macOS Keychain.

## Optional offline workload

In a disposable backend copy with external credentials unset, run the following command. Five generated inputs are processed in a temporary workspace. Allow time and disk space for 50 FFmpeg renders and a separate five-profile check with four simultaneous slots. Append `-k five_profile` to run only the concurrent render check. The transcript, selected intervals and scoring responses are synthetic. This drill measures local pipeline behavior only.

```sh
.venv/bin/python -m unittest discover -s tests -p workload_50.py -q
```
