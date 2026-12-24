# ClipFlow AI engineering instructions

Read README.md and docs/V1.md first. The owner's frozen V1.0 decisions and master requirements PDF govern scope. Use the current tree, generated contracts and tests for implementation evidence. Record discrepancies. Preserve the existing application, caption engine, migrations, history and user edits. Link changes to R01–R13 and B00–B12. Put additions in V2 unless the owner changes scope. Report the audit before feature work.

- Follow frontend/AGENTS.md for Next.js. Keep UI state backed by real APIs. Never invent metrics, rights, scores or provider success.
- Keep loopback defaults, workspace boundaries and immutable job attempts. Use explicit Alembic revisions. Rehearse migrations and restore on disposable copies. Never reset or delete user data.
- Protect secrets, OAuth grants, media, models, logs and databases. Inspect staged paths and content before committing. Never print environment contents. No uploads, paid calls, live posts or destructive cleanup without explicit authorization.
- Fail closed on missing or stale evidence. Preserve human decisions and the 180-minute review ceiling. Revalidate rights, quality and policy before handoff. Scoring, content readiness, internal queueing and verified publication are separate states. Reconcile uncertain outcomes before retrying.
- Run the checks in README.md in isolation. Mock providers. Report exact counts, fixture dependencies and blocked checks. Refresh API and schema snapshots after contract changes. Record date, revision, requirement IDs, migration/config impact, evidence, limitations and next action in docs/V1.md after each milestone.
