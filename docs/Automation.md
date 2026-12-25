# Review automation and publication feedback

24 December 2026 · B05–B10, R09–R12 and the Test Crowd extension · schema 0018

## Operating boundaries

The backend and UI are intended for a single owner on loopback. The control API is unauthenticated. Do not expose it on a public interface. Restart the local backend and frontend after upgrading. No migration, credentials or paid services are needed for preview. These two workers run independently of the supervisor so that slower local inference cannot delay delivery reconciliation. Use one instance of each worker per library.

From the backend directory, these commands preview work once.

```sh
.venv/bin/python -m app.workers.panel_worker
.venv/bin/python -m app.workers.feedback_worker
```

### Review

The panel worker considers completed clips with passing quality and a pending or approved review. It skips active holds, rejected clips, existing vision reviews and owner decisions. Existing media changes require deliberate rejudging in Test Crowd. Each cycle handles up to six clip and platform pairs by default. Five model calls per pair means one full six-platform clip can require 30 calls. A failed pair remains pending. Committed reviews survive restarts.

- `--execute` saves reviews using local Ollama. `--watch` repeats after a 60-second delay. `--limit` accepts 1 through 60.
- Repeating `--platform` restricts the review set. Omitting it selects all six platforms. Keep the same set across a batch.
- `--quarantine` with execution moves an eligible pending clip only when the final review completes and all selected platforms have rejected the same media. Restricting the platform set narrows that condition. Existing nominations, approvals, pins, holds, handoffs and manual decisions remain protected. There is no retrospective sweep of earlier rejects. The manual page retains its separate single-platform behavior.
- Quarantine remains reversible. Permanent deletion is outside this worker. Existing retention execution requires separate authorization.

### Shortlist and controls

Test Crowd shows recommendations per destination in its local day. The read-only shortlist considers approved, unheld handoffs with current platform votes, checks the MP4 fingerprint, excludes booked clips, ranks by approval, average and virality, and limits picks to one per source and remaining daily capacity. It suppresses identical media among recommendations. The calendar still enforces spacing. Rights, scoring, scheduling and final authorization remain separate checks. A recommendation never creates a plan.

The worker controls write empty pause markers under ignored backend storage. Clearing a pause can let an already-running worker proceed. It grants no new permission. The generation pause blocks new processing claims. Panel and feedback pauses apply between worker tasks. Publishing pauses apply globally or by platform at staging and delivery claim time. In-flight actions, manual exports and receipt reconciliation remain available. Pauses do not revoke credentials, interrupt a running inference or stop the cleanup worker.

### Feedback

Feedback execution reads connected provider APIs and may consume quotas or incur costs. Keep it in preview until authorized. With execution enabled, `--watch` waits 15 minutes between cycles. Each cycle handles up to ten due plans. TikTok is manual-only. Timing starts at the verified receipt because actual publication timestamps are not always available. Checkpoints are 1, 24, 168 and 720 hours. Missed checkpoints collapse into the latest due observation. A delayed snapshot records the actual observation time. Existing matching snapshots suppress redundant reads. Failed reads stay due. The existing Analytics page consumes snapshots for score calibration. No persona weights change automatically.

## Remaining validation

1. Benchmark local inference on authorized material and compare results with owner ratings. Verify model failure recovery under sustained load.
2. Test stage, dispatch, reconciliation and metrics against authorized test destinations. Verify retention restoration using disposable copies before enabling cleanup.
3. Follow up in V2 on per-judge calibration with sufficient real outcomes, cross-model consensus, motion and audio review, near-duplicate and contextual review, brand diversity, cost and revenue accounting, and storage budgets. The shortlist uses explicit ranking rules. Its source and file checks do not establish copyright clearance or semantic uniqueness.
