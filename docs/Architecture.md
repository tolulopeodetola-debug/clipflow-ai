# Architecture and contracts · 2026-12-28

[Import videos from links or Excel](Imports.md)

[Review automation, shortlist, worker controls and verified feedback](Automation.md)

[Current local panel architecture, delivery requirements and quarantine lifecycle](Panel-audit.md)

## V2 media identity and local workers

Before rendering, rank candidates in the current profile and skip intervals that overlap at least 90% of the longer cut. The check covers selected cuts and completed, available, quality-accepted renders from the same video or matching uploaded source hash. Record skipped candidate IDs and fill remaining slots from lower-ranked moments. This can also skip a deliberate rerender in a new job for the same source. Explicit caption editing remains separate.

The review index checks media location, job, quality and length. For equal-size candidates it uses SHA-256 cached against file metadata. A missing file remains a separate unverified record. Only verified exact matches collapse into a group. Portfolio checks surface a reuse flag without other profiles’ titles or decisions. Approval and internal handoff enforce reuse rules. A human reuse decision records a digest in the reviewer identifier and a reason. Changing the bytes invalidates that confirmation. These checks leave individual attempts and historical decisions intact. Reads still scale with library size and cold reads can require hashing large files.

One local API process owns the managed child handles. Child startup uses an allowlist of environment variables, local models and offline supervision. A filesystem lock prevents overlapping supervisors on the same installation. Process state and persisted heartbeats are separate signals. A stale heartbeat never authorizes signalling an arbitrary PID. Run a single API instance on loopback.

## V2 delivery consistency

The calendar, library and upload preparation consult the same manual plan blocker. A library export with multiple active plans requires a destination choice in Schedule. Preview remains available for editorial work. A manual publication report closes local planning and preserves a distinct refill hold until provider verification. It never establishes verified metrics or authorizes deletion.

Staging reserves a plan revision under a short write lock and releases it before upload. The object key includes the plan and nominated render digest. The uploader checks the bytes again before sending. Another short transaction checks the revision, permissions, nomination and digest before retaining a receipt. If an external write completes during a competing decision, inspect storage independently. ClipFlow cannot undo that remote write. The receipt stores no bearer URL. Preview and dispatch reproduce the URL with its original signing time and verify its hash. A change to the binding, media or schedule, or insufficient remaining link life, prevents submission. A storage receipt records the upload response. It cannot prove the object will remain accessible.

## V2 editing and feedback

Caption edits render to unique paths. After rendering, a short write transaction checks the source and active handoff again, allocates the next candidate version and stores a separate clip with its own QC. Consumers of the captions PUT must follow the returned clip ID. A trim creates a new interval for scoring and shifts retained captions to the new start. The editor deduplicates renders by source file attributes, version, watermark, script and settings. Smart crop weights lower-face motion by local audio energy when several faces are present. It skips quiet samples and falls back to visual evidence if audio is unavailable. Music and overlapping voices can mislead this heuristic. Inspect the draft frame and adjust the crop manually if needed.

The processing loop started from the dashboard samples disk, memory and load before admitting new jobs. It can reduce concurrency or pause admissions without interrupting active FFmpeg work. The scheduler still serializes claims and keeps one running job per profile.

The delivery claim checks the prepared media against the nomination and saves its SHA-256 on the submitting event. Score calibration reads the score bound to the plan's handoff before the first attempt. Panel comparisons require the same platform, profile, clip, a pre-submission session and the fingerprint of the verified attempt. The retention baseline uses distinct clips, with only observations recorded before each later submission contributing to its estimate. No score weights change automatically.

## Runtime

The Next.js 16 App Router and React 19 client use TanStack Query, fetch helpers in frontend/src/lib/api and clip-specific clients in components/clips. Tailwind, Base UI and Lucide supply presentation. package-lock.json pins the npm graph. src/config/app.ts defines browser endpoints. src/config/navigation.ts exposes all eleven V1 routes. External workflows and storage controls are limited as documented in README.md.

FastAPI app/main.py registers routers, loopback CORS, startup schema checks and a legacy POST guard. SQLAlchemy sessions use SQLite with foreign keys enabled. DATABASE_URL defaults to backend/clipflow.db. Relative media paths point into backend/storage. Preserve files and rows together. The API health endpoint only reports process health.

1. Upload persists source information. POST /api/v1/videos/{video_id}/process submits a job. processing_job_service handles retries and interruption recovery. processing_worker runs the pipeline separately.
2. pipeline_service extracts audio, transcribes with faster-whisper small on CPU int8, selects moments, scores candidates, renders and checks clips, then scores rendered output. clip_renderer fits display aspect ratio inside a padded 720×1280 canvas before burning captions. Optional CLIPFLOW_WATERMARKS entries are selected by the owning workspace slug. Media tools include FFmpeg, ffprobe, SoundFile, OpenCV and Pillow. Moment detection and AI scoring can invoke OpenAI. Treat missing evidence as unknown. scoring_config and models/scoring_policy define dimensions, thresholds and weights.
3. Job completion and clip persistence associate outputs with attempts. The library exposes previews, metadata, review and scoring. clip_delivery_service reports content readiness only. Its rights and platform flags explicitly say validation was skipped.
4. autopilot_worker runs internal discovery and bounded cycles. Eligibility, deadline, hold, human decision, approval, retry and fairness services govern transitions. Automatic approval verifies commercial editing and redistribution rights and records the evidence ID. autopilot_readiness_service independently invokes verify_content_rights at transfer. The production worker scans approved lifecycle rows after a successful review cycle, skipping dispatch on retry persistence failure. A process-local cursor rotates through blocked rows. Restart begins from the first remaining approval. Dry runs evaluate readiness without queue writes. autopilot_handoff_service checks readiness and records a durable internal handoff. A human-only review policy can wake the worker for approved transfers. No external destination task or provider receipt follows. Internal discovery concerns existing records, separate from creator search.

## Concurrent profiles · V2

[Audit and operations](Profile-concurrency.md). The browser keeps the active slug in session storage. Requests bind a context variable using `X-ClipFlow-Profile` or the media URL's `profile` query parameter. The API verifies the owning video for clip, job and video paths. The profile inventory is intentionally portfolio-wide. These boundaries support one trusted operator on loopback.

A single file-locked processing coordinator recovers interrupted jobs once and runs up to four threads. SQLite serializes admission with `BEGIN IMMEDIATE`. The query excludes running and inactive workspaces, orders by least recent start and then by job creation time and ID, and records a unique attempt before releasing the transaction. The read-only preview uses the same selector. The pipeline binds the claimed profile and uses independent sessions. Startup of the shared local transcription model is synchronized.

The supervisor and standalone profile pools recheck admission at slot entry. Review discovery and approved handoffs take the target workspace explicitly. Each supervisor loop maintains a handoff cursor per profile. The supervisor writes aggregated worker health and profile outcomes together after the pass. A failure in one profile remains visible even when another finishes successfully.

## Database

[Local SQLite DDL](local.sql) and [fresh migration DDL](fresh.sql) contain schema only. Both are at revision 0024. Constraint ordering differs. [ORM DDL](orm.sql) reflects application metadata. Alembic owns migrations. init_db checks heads and table presence. Never assume those checks prove full schema equivalence.

| Revisions | Tables and responsibility |
|---|---|
| 0001 | workspaces scope videos and processing_jobs. candidates identify moments by job, attempt and source candidate. clip_assets retain media and quality state. review_decisions preserve history. |
| 0002–0003 | scoring_policies and clip_scores store policy and evidence-bearing assessments with identity indexes. |
| 0004–0006 | autopilot_policies configure review. clip_autopilots track lifecycle and version. autopilot_events constrain actor and transition with unique lifecycle version. autopilot_retries persist retry state. 0006 adds approved release. |
| 0007–0008 | publishing_handoffs capture internal transfer. content_rights_evidence records source authorization evidence. |
| 0009 | source_entries records upload hashes, normalized provider identities, method, batch, row, creator, niche, status, duplicate linkage and optional video association. |
| 0010 | destinations stores local profiles and time-zone limits. export_plans enforces a single row per destination and handoff. Only planned and cancelled states exist. |
| 0011 | lifecycle_settings holds a workspace preference version, idle interval, three retention periods and latest interaction time. source_protection holds one pin flag and change timestamp per video. |
| 0012 | source_observations stores the report identifier, summary, observation and expiry dates, revision and withdrawal per video and evidence type. |
| 0013 | delivery_events records an ordered receipt journal by plan. Each attempt stores a normalized state, timestamp, optional retry time and provider identifier. |
| 0014 | metric_snapshots stores verified post performance history (nullable counters, never fabricated). replenishment_runs audits idle-window refill evaluations and enqueues. cleanup_events records auditable retention plans and tombstones. lifecycle_settings adds automatic_cleanup (default true) and cleanup_frequency (daily). |
| 0015 | destination_connections stores non-secret per-destination connection state, external account IDs, opaque credential refs, scopes and optional brand_handle. |
| 0016 | worker_heartbeats tracks live worker status/latency/errors and operational_alerts stores workspace alerts with optional HTTPS webhook notifications. |
| 0017 | panel_sessions and panel_votes store 5-judge platform test-crowd evaluations and human overrides; quarantined_clips tracks 30-day quarantined media in storage/quarantine/ with restore and tombstone purge. |
| 0018 | panel_sessions adds vision_model and media_sha256 |
| 0019 | auto_sourcing_configs and auto_sourcing_runs store workspace-specific discovery settings and outcomes. |
| 0020 | content_profiles supplies brand rules and worker admission status for each workspace. |
| 0021 | publishing_handoffs retains withdrawn history. Partial unique indexes enforce one active handoff per clip and lifecycle. autopilot_events records a human return from queued to awaiting eligibility. |
| 0022 | delivery_events.media_sha256 binds new submitting events to validated media. Existing rows stay null. |
| 0023 | plan_decisions retains plan history and unique owner-reported post IDs. edit_lineage links derived cuts to a parent and root and deduplicates identical render requests. |
| 0024 | staged_media stores one receipt per plan, including the object key, media and URL fingerprints, issue time, expiry and scheduled time. |

## HTTP surface

[OpenAPI](openapi.json) lists all 115 paths, methods, parameters, declared bodies and response schemas. Some handlers return dictionaries with little schema detail. See backend/app/api for runtime behavior. Root and /health sit outside /api/v1.

| Group | Operations |
|---|---|
| videos | Upload, list, stream source, list candidates, retrieve clip, submit processing |
| jobs | List, inspect, retry, retrieve result and preview candidate output |
| clips and candidates | Browse, stats, detail, scoring, preview, metadata, approve, reject, reopen, review history, readiness, publishing-ready list and download |

The middleware returns 409 for direct POST extraction, transcription, moment detection, render and quality-check despite their presence in OpenAPI. Additional routers expose the following local functionality. Keep operator access local.

| Prefix under /api/v1 | Operations |
|---|---|
| panel | Platform votes, restore and purge preview, destination shortlist and host-local worker pauses |
| operator | Paginated autopilot state, guarded policy changes, hold and release, dry-run eligibility and handoff checks, source rights verification, append and revocation |
| sources | Register normalized links, parse bounded spreadsheets, filter the registry, rank niches from verified metrics/trend notes and attach a local upload. Registration dates are filtered in UTC. The importer never fetches a pasted URL. An opt-in metadata endpoint queries fixed YouTube API hosts on explicit confirmation. Drive status and confirmed file acquisition use separate routes. Local similarity checks are read-only. |
| distribution | Destination profiles, credential readiness status, six-platform capability matrix, Keychain-backed account connect/disconnect, brand handle bindings, manual calendar, universal six-platform local preflight, guarded live publish/reconcile/sync-metrics endpoints (behind `CLIPFLOW_LIVE_PUBLISHING_ENABLED=1`), delivery journal timelines and verified-snapshot slot recommendations. Planning rechecks handoff identity, media, policy and rights at current and planned times. SQLite immediate transactions serialize changes. An updated timestamp protects rescheduling and cancellation. Download repeats the checks. |
| operations | Operational health summary, processing, QC, review, handoff and verified post metric snapshot reporting, recorded storage sizes, refill blockers, candidate preview and audited refill execution, dry-run retention planning and cleanup tombstones. Versioned preference updates, source protection and a body-free presence signal are separate writes. |

## Recovery

Stop writers before taking a coordinated SQLite backup and matching storage snapshot. Protect credentials separately. Run `.venv/bin/python -m scripts.backup_restore_drill` in backend/ to verify an isolated online SQLite backup, integrity and foreign-key checks, Alembic revision and SHA-256 checksums across media storage without modifying source files. Keep the prior copy until recovery is proven.

## Production metrics

In the trailing 24 hours Analytics counts reviewable renders passing technical quality checks and excluding rejected clips. New segments group by indexed upload SHA-256 and the exact candidate start and end. The earliest currently reviewable render determines whether that segment is new. Unindexed renders stay separate. Remuxes, overlapping intervals and changed encodings can still inflate the segment count. No unique-content or published-output target is inferred.

Timing samples cover completed jobs finishing within the same rolling period. Median wait uses first attempts only. Median processing uses the latest recorded start and finish. Missing or inconsistent times are excluded. Missing medians and disconnected platform metrics remain null.

### Source acquisition and comparison

GET /api/v1/sources/drive reports configuration and the byte limit. POST /api/v1/sources/{entry_id}/drive requires a JSON boolean authorized set to true. A POSIX file lock serializes transfers per registration. After checksum and ffprobe validation, a SQLite immediate transaction rechecks workspace, identity and duplicate status, adds a video and upload digest and links the original reference. A hard link places verified bytes in uploads. Filesystem changes and SQLite commits are separate, so a process crash can leave an orphan. No worker or rights approval starts here.

POST /api/v1/sources/{video_id}/similarity compares stored SHA-256 identities across the workspace and checks up to eight recent remaining files. Five grayscale samples produce 256-bit horizontal difference hashes cached in process by file metadata. Durations must agree within 3%. At least three informative pairs must match within 32 bits, with at most one mismatch. The response includes matches, compared and unchecked counts. This heuristic can miss edits or flag common imagery. It supplies no clip-level scoring evidence.

### Prior clip evidence

At each scoring stage, pipeline_scoring_service reads completed jobs in the source workspace. It considers the current attempt of each completed job and only clips that passed quality checks, including passes with warnings. The video must have the same ID or an identical registered upload SHA-256. An exact start and end match contributes one duplicate_analysis record referencing a prior clip ID. The ID is chosen deterministically so multiple renders do not multiply evidence. This describes processed footage only. It cannot establish publication, output equivalence or permission. No match supplies no uniqueness evidence. Source-level visual hints stay outside scoring.

### Operator evidence and protection checks

GET and POST /api/v1/sources/{video_id}/observations read the latest revisions and record confirmed reports. PUT /api/v1/sources/{video_id}/observations/{observation_id}/withdraw invalidates a current record. SQLite immediate transactions serialize version checks. Withdrawal advances the version. Superseded observations never become active again. UTC timestamps are required for comparison. The browser converts local times to UTC.

Each scoring stage reads fresh observations for the workspace video. Only the summary and observation date enter the model evidence description. Scoring artifacts and clip_scores.evidence retain observation references. Autopilot checks those references against the latest valid rows. Export checks also cover the planned instant. Operator confirmation does not prove provider identity, performance, rights or delivery. Missing metrics remain unknown.

PUT /api/v1/operator/policy/review requires the current paused policy timestamp. The existing policy validator enforces ordered review windows up to 180 minutes. The endpoint leaves mandatory safety controls intact. POST /api/v1/distribution/plans/preview runs the same checks as a write without reserving a slot. The write repeats checks inside an immediate transaction. GET /api/v1/operations/inventory groups protection reasons by source. Its dates describe original retention thresholds only. All files remain protected.

### Delivery journal

delivery_adapter exposes submit and lookup through an internal protocol. delivery_journal serializes claims with SQLite immediate transactions and rejects stale receipt events. The request identity is the existing unique destination and handoff plan. The provider call runs outside the claim transaction. Recovery uses lookup only. The workspace analytics query counts the most recent event per plan and keeps unavailable publication evidence null. See [provider gates](Provider-gates.md) for operating limits. Provider calls remain disabled by default. The latest plan decision determines eligibility. Old plans without decisions default to manual. A provider submission requires current approval of the exact media, metadata, account binding, time and settings. The claim rechecks this under the write lock. A reported post closes local work without creating a provider receipt.

### YouTube account and delivery boundary

POST /api/v1/distribution/plans/{plan_id}/youtube-preview validates an existing plan, returns a media fingerprint and previews title, description, privacy, audience and synthetic-media declarations. It performs no OAuth, remote call or journal write. The internal adapter compares the plan revision and approved media again before claiming. The account CLI matches the default workspace, destination, channel ID and handle. Refresh grants and resumable session locations belong in macOS Keychain. Receipt recovery has no media submission capability. Only a processed, public video under the expected channel can become a verified public post. See [provider gates](Provider-gates.md).

POST /api/v1/distribution/plans/{plan_id}/reels-preview selects the active workspace plan, revalidates the handoff and runs a bounded local ffprobe inspection. Instagram and Facebook checks use separate profiles. The API returns diagnostic flags without media paths or provider credentials. See [provider gates](Provider-gates.md).
