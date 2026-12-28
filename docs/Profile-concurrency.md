# ClipFlow V2 profile concurrency audit · 27 December 2026

**Multiple active profiles can process clips concurrently on one host.** Select a profile in each browser tab. Run one processing coordinator with two slots to start. A single profile still processes one video at a time. More profiles can wait in the queue.

## What was already there

Revision `4b4240c` included migration 0020, eight presets, profile management and switching, per-workspace sources, clip settings, branding, delivery destinations, schedules and metrics. It supported multiple stored profiles. A global running-job check serialized all processing. Some workers looped serially or used only the default workspace. Browser tabs shared a saved selection.

The private checkout also contained pending edits for parallel admission, worker pools, media guards, per-tab storage and worker health. The runnable copy matched the committed source before this work. Additional testing identified an unscoped manual Autopilot cycle, missing scoring initialization, racing first visits and shared heartbeat updates that could hide failures.

## Concurrency backlog delivered

| Area | Behavior and evidence |
| --- | --- |
| R01, R03–R07 · B01, B04 | The coordinator claims under a SQLite write lock, rotates by least recent start and uses FIFO within each profile. Claims bind the owner's slug and apply its clip ceiling to the first attempt. New profiles receive a scoring policy. Existing workspaces without policy history initialize on processing. Invalid policy history fails closed. |
| R08–R10 · B02–B03, B05–B07 | Review and internal handoff honor the selected workspace. The supervisor rotates blocked handoffs per profile. Enrollment, approval, handoff and new delivery claims recheck pause status. Existing human decisions, evidence and delivery journal checks remain in force. |
| R11–R12 · B08–B10 | Delivery, lifecycle, panel and feedback passes share bounded profile admission. Panel and feedback retries keep separate offsets. Failures return a profile-specific outcome so siblings can finish. |
| R13 · B11 | Browser tabs use session storage. Preview and download URLs identify the profile. The API checks video, job and clip ownership before opening files or mutating records. Profiles shows queue counts, worker slots and recent supervisor outcomes. |
| R03, R13 · B00, B12 | A read-only queue preview, contention and recovery tests, concurrent render drill and aggregate health checks cover the local execution path. Production acceptance remains open. |

## Operator checklist

1. Restart the API and frontend after upgrading. In **Profiles**, create or resume at least two profiles. Open two tabs and pick a different profile in each. Queue an authorized video in each.
2. In `backend/`, run `.venv/bin/python -m app.workers.processing_worker --dry-run --concurrency 2`. The preview reads available slots and honors the global generation pause. It leaves existing running attempts untouched.
3. After authorizing the configured inference providers and any model downloads, run `.venv/bin/python -m app.workers.processing_worker --concurrency 2` to execute work. Use one instance per library. Stop it gracefully before changing the slot count. Check **Profiles** for running and queued counts. Retry interrupted attempts manually from **Processing**.
4. For a separate supervisor preview, use an isolated, uncredentialed installation and run `.venv/bin/python -m app.workers.supervisor --once --concurrency 2`. This can write local run history, alerts and heartbeats. Configured discovery can access external services. The supervisor does not start the processing, panel or feedback workers.
5. To run just the offline concurrent render check, use `.venv/bin/python -m unittest discover -s tests -p workload_50.py -k five_profile -q` in a disposable backend copy without credentials.

## Limits

Concurrency is per process, defaults to one and is capped at four. The standalone Autopilot worker remains a single loop. Use the supervisor for parallel review and avoid running overlapping worker types against the same library. The supervisor waits for its slowest profile before the next pass. SQLite still serializes writes. The CPU, disk, model and provider limits are shared.

Profile pause blocks new admissions. Already admitted work can finish. Global worker pause controls still affect the whole host. A profile selector does not authenticate users. Keep the service on loopback. No migration, live provider enablement or paid provisioning is necessary for the local preview. See [verification and open release work](V1.md).
