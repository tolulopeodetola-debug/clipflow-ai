# ClipFlow review and release backlog · 24 December 2026

[Review automation, shortlist, worker controls and verified feedback](Automation.md)

**Release remains on hold.** The existing pipeline covers ingestion, transcription, candidate scoring, rendering, review, scheduling, provider adapters, analytics and retention. This audit found gaps between the presence of those components and evidence that they work together in production. Earlier deployment notes describe older builds.

## Changes made

| Finding | Resolution |
| --- | --- |
| Existing personas could judge metadata without seeing the render. | Five separate local Ollama calls use the selected platform's roles. Each gets three frames, title, duration and available interval transcript. KPI scores and other votes are withheld. |
| A configured provider key could cause paid inference. | The panel defaults to loopback Ollama. Local configuration selects Ollama for detection and scoring and keeps local transcription. Failed vision review saves no replacement verdict. |
| A delivery could bypass review. | Staging and delivery claims require the latest nomination for that platform, five distinct roster members, qualifying votes and average, no veto or active quarantine, and a matching MP4 SHA-256. Owner restoration alone cannot authorize publication. |
| Losing on one platform could remove another platform's winner. | Preserve current winners. A later vision win restores a matching automatic quarantine, respecting manual decisions. Approved, held, pinned and handed-off clips have protection checks. |
| File moves could overwrite media or outlive a rolled-back transaction. | Validate paths and destinations, reverse moves on database rollback, verify fingerprints before restore or purge and enforce at least 30 days. Filesystem operations still require backups for crash recovery. |
| Purge preview could hit the wrong route and report zero bytes. | Constrain the manual route to UUIDs and return eligible bytes separately from reclaimed bytes. |

## Operating the panel

Use **Test Crowd** at `/panel`. Choose a clip and one of YouTube Shorts, Instagram Reels, TikTok, Facebook Reels, X or Threads. Run each desired platform separately. Results show current winners first. Default thresholds are **3 of 5** nominations and **65/100** average across all five judges. A winner can proceed through the existing rights, quality, approval, destination and schedule checks. A vote never creates a post by itself. Rejudge a changed render or an older metadata-only nomination.

Automatic quarantine is selected by default. The MP4 and associated ASS caption move to `backend/storage/quarantine/<clip_id>/`. Review or restore from the same page. The 30-day clock starts on quarantine. Expiry makes verified files eligible for the next execution-enabled cleanup pass. Preview is read-only. The existing worker's cleanup switch also covers other retention categories. No deletion schedule was enabled during the audit.

For local inference use `CLIPFLOW_AI_PROVIDER=ollama` and `CLIPFLOW_TRANSCRIPTION_PROVIDER=local`. Restart existing backend and worker processes to pick up environment changes. The installed model is `qwen3.5:4b` at `127.0.0.1:11434`. Keep Ollama on loopback. The panel uses [vision](https://docs.ollama.com/capabilities/vision) and [structured outputs](https://docs.ollama.com/capabilities/structured-outputs). Text calls use [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility). No model download is needed on the audited machine.

## Release priorities

1. **P0 — Validate the complete local pipeline.** Run representative rights-cleared sources through detection, scoring, render and per-platform review. Measure failure rate, latency, framing, caption timing and usable clips per day. The 50-interval synthetic render exercise measures throughput only. The local JSON check and five synthetic video votes prove connectivity and response parsing. They do not establish audience accuracy.
2. **P0 — Verify delivery and recovery.** Rehearse each enabled destination using authorized test accounts. Verify approval, media identity, retry, duplicate prevention, remote ID reconciliation and metrics before enabling unattended posting. No live provider delivery was attempted here.
3. **P0 — Validate retention in operations.** Review eligible files and backups before enabling destructive cleanup. Verify a restore after interruption on a disposable library. Keep originals and protected media outside the quarantine purge.
4. **P1 — Evaluate panel usefulness.** Compare votes with owner ratings and observed retention by platform. Record false rejections and adjust the configurable thresholds only with evidence. A single model playing five roles can make correlated mistakes. Three stills and transcript excerpts miss motion, tone and sound.
5. **V2 — Optional improvements.** Add audio and motion analysis, independent model ensembles and outcome-based judge calibration. See the automation update for batch review and destination limits.

## Verification record

- Isolated backend suite passed 1,939 tests in 41.627 seconds. Provider responses were simulated.
- Frontend passed 8 tests, ESLint, TypeScript and a production build.
- Revision 0018 passed fresh and populated rehearsals, SQLite integrity and foreign-key checks. A verified backup preceded the local migration. All 30 application tables retained their original rows.
- Local Qwen returned five pass votes on a synthetic test pattern and a valid structured text response. No customer media was submitted to a remote model.
