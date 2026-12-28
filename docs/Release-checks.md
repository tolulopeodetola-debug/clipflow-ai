# ClipFlow release checks

Reviewed 28 December 2026 against base `73350eb` and migration 0024. Use these same checks on future builds. Record a dated revision, the fixture and environment, and a pass, failure or unverified result for each check. Additions to the checklist start a new comparison series. Do not treat unverified checks as passes or convert counts to a product rating.

## Reproducible local checks

| Check | Acceptance condition | Evidence on this build |
| --- | --- | --- |
| Export decisions | Schedule and library both reject unresolved overdue, suspended, awaiting-approval and reported-posted exports. A checked, unpublished eligible fixture downloads the same asset in both. | Passed in the isolated decision matrix. |
| External staging | No storage write in dry run or without confirmation. Changed bytes, stale requests, wrong locations and expired receipts fail closed. Dispatch uses the exact staged URL. | Passed with mocked storage and a mocked Threads adapter. |
| Reporting | Owner reports leave no pending calendar item, retain an explicit independent verification hold and cannot create a verified post. | Passed in a disposable database. |
| Editing | Playback stays visible while editing. Drafts survive navigation. A rendered revision preserves the original and requires fresh review. | Passed Chrome and FFmpeg checks. |
| Responsive layout | No page-level horizontal overflow, console exceptions or failed HTTP responses in the 13-route smoke check. Review controls clear the landscape player. | Passed at 375 and 1390 pixels, with landscape at 844 × 390. |
| Profile concurrency | Separate profile selections remain isolated. Five profiles can progress through four slots and finish 50 synthetic renders in the separate capacity exercise. | Passed both offline drills and tab isolation tests. |
| Recovery | Restore a populated backup, rehearse schema changes both ways and verify all prior application rows, integrity and foreign keys. | Passed on 136 rows across 35 prior tables. |

Use the [README](../README.md) for isolated test and build commands. The decision and storage fixtures are in `backend/tests/test_autopilot_readiness_integration.py`. Browser checks use `frontend/tests/workspace-smoke.mjs` with local Chrome and two playable pending clips with editable captions. Avoid any external writes during this suite.

## Production evidence still needed

| Check | Acceptance condition | Current evidence |
| --- | --- | --- |
| Real editorial quality | Evaluate authorized originals with multiple speakers, music, quiet passages and varied layouts. Record human acceptance, caption errors and framing errors against the prior build on identical material. | Unverified. The tests cover mechanics and synthetic fixtures. |
| Provider delivery and recovery | For every intended destination, use an explicitly authorized test account and independently verify media, account, receipt, interruption recovery, duplicate prevention and measured analytics. | Unverified. No external provider trial was run. |
| Sustained operation | Run a continuous 24-hour representative workload across profiles, including interruptions and a large library. Track queue wait, failures, memory, disk, profile fairness and recovery. | Unverified. The short concurrency drill cannot establish endurance. |

Operating evidence is separate from these build checks. Keep real rights gaps, unresolved delivery, missing audience observations and idle workers visible. A release requires a review of outstanding evidence. No checklist grants permission to spend, publish, stage media or delete files.
