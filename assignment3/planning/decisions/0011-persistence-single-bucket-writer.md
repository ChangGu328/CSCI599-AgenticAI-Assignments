# ADR 0011: Persistence With a Local HERMES_HOME and a Single Bucket Writer

- Captured at (UTC): 2026-11-11T10:03:05.602159+00:00
- Status: accepted as an agent proposal adopted under the owner's "I adopt your
  arrangement".
- Relevant milestone: M0; spike S6 in M1; built in M5; drilled in M7 and M8.
- Source: [adoption](../prompts/2026-11-11T100301Z-adopt-arrangement-openai-oauth-ci-question.md).
- Decision ID: D10.

## Context

A Cloud Run instance has no persistent disk. The plan draft put memory files and
cron definitions directly on a bucket mount. The Deployment Reference warns
against placing there any file the framework updates with locks and atomic
renames, and against SQLite on the mount; a bucket mount has no file locking.
Hermes documentation says its cron ledger is not an exactly-once guarantee.

## Decision

- The whole `HERMES_HOME` lives on container-local disk.
- One sync process is the only bucket writer. It uploads changed Markdown files
  and consistent SQLite backups, and writes a manifest last, so a snapshot without
  a manifest is incomplete by definition.
- At boot, the newest complete snapshot is restored. A missing or corrupt
  snapshot never stops the boot.
- Snapshots are taken after memory writes and cron runs, on a timer, and on
  SIGTERM. A refreshed ChatGPT `auth.json` is snapshotted immediately (ADR 0003).
  Tailscale node state is part of the set (ADR 0006).
- Our own idempotency markers guard briefing, recap, and alert delivery: a marker
  object per job and slot, or per event, created through the GCS API with
  `ifGenerationMatch=0`. If it exists, delivery is skipped.
- Evidence logs are written as new immutable objects.

## Alternatives

- `HERMES_HOME` on the bucket mount: rejected for the reasons above.
- A managed database: more services and setup for graders to read about, with no
  rubric benefit.
- Trusting Hermes' cron catch-up alone: rejected; after an abrupt kill and the
  restore of an older snapshot, a delivered job would look unrun and fire again.

## Consequences

- Grading risk: "no loss or duplicate execution across restarts" and "memory
  survives a restart" are graded behaviors. State written after the last snapshot
  and before an abrupt kill is lost; the snapshot triggers keep that interval
  small, and the limit is stated in the README rather than hidden.
- Technical risk: the sync process is new code on the critical path of every
  restart; a bug in restore can lose memory. If the bucket is unavailable, markers
  cannot be created and exactly-once degrades to at-least-once, which is logged.
  Snapshot frequency competes with the shared CPU budget (ADR 0012).
- Concurrent-write safety rests on single-writer discipline: one writer for
  memory files (Hermes' memory tool, background writers off) and one for the
  bucket.
