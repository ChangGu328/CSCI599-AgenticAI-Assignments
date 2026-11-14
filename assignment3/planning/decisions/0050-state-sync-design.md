# ADR 0050: State Sync Design: Snapshot Set, Restore Gate and Marker Arbiter

- Captured at (UTC): 2026-11-13T08:07:59Z
- Status: accepted as an agent design under the M5 brief. Nothing here was
  decided by the owner. The points marked OPEN need the owner or a later
  milestone.
- Relevant milestone: M5 (built), M6 (uses the markers and the registration),
  M7 (boot script, real bucket), M8 (deployed drills).
- Source: [M5 session brief](../prompts/2026-11-12T040232Z-m5-session-brief-from-coordinating-session.md);
  ADR 0011; `planning/evidence/m5-offline-checks-20261113.json`.
- Decision ID: D50. Refines ADR 0011. Changes no pass criterion.

## Context

ADR 0011 fixed the shape: `HERMES_HOME` on local disk, one sync process as the
only bucket writer, manifest last, restore of the newest complete snapshot at
boot, and create-only marker objects for exactly-once delivery. It left open
which files are in a snapshot, the object layout, how a job creates a marker
when only the sync process may write, and what happens when the bucket does
not answer at boot. An adversarial review of the first build confirmed 19
defects; the decisions below include their fixes.

## Decision

1. Package and commands. `src/a3_state`, standard library only. The boot order
   for M7 is `python -m a3_state restore`, then `seed`, then the `sync`
   daemon, then the gateway. No command exits non-zero because a bucket, a
   file or a setting is missing or wrong.
2. Object layout under the prefix (`A3_STATE_PREFIX`, default `state`):
   `blobs/<sha256>` created with `ifGenerationMatch=0`;
   `snapshots/<id>/begin.json` first and `snapshots/<id>/manifest.json` last;
   `markers/<job>/<slot>.claim` and `.done`. Only changed content is uploaded,
   because a blob that the previous manifest lists is reused. Before the
   manifest is written, one listing checks that every reused blob still
   exists and uploads a missing one again.
3. Snapshot set (allowlist, relative to the home): `SOUL.md`, `auth.json`,
   `memories/MEMORY.md`, `memories/USER.md`, `cron/jobs.json`,
   `sessions/sessions.json`, `channel_directory.json`,
   `channel_aliases.json`, `cron/admissions/*.json`, everything under
   `plugin-data/`, `pairing/`, `platforms/pairing/` and `pending/`, and the
   SQLite files `state.db`, `response_store.db`, `cron/executions.db`,
   `cron/deliveries.db`, `cron/notepad.db` and any `*.db` under
   `plugin-data/`. Extra files outside the home (the Tailscale node state)
   are named in `A3_STATE_EXTRA_FILES`.
   - Never in the set: `config.yaml`, `.env`, `plugins/`, `skills/`,
     `scripts/`, `hooks/`, `logs/`, `cron/output/`, caches, process and lock
     files, SQLite sidecars, temporary files, symbolic links.
   - `auth.json` is included only when it is a non-empty JSON object.
   - A file whose path is not ASCII or is longer than 1024 characters is left
     out and reported.
4. SQLite files are copied with the SQLite backup API from a read-only
   connection into a spool directory outside the home, then checked with
   `PRAGMA integrity_check`. The sync process writes nothing in the home. One
   stated exception: SQLite itself may create or touch the `-shm` and an
   empty `-wal` sidecar of a WAL-mode database when a reader attaches.
5. Triggers. The daemon polls a fingerprint of the set every
   `A3_STATE_POLL_SECONDS` (2). A change leads to a snapshot no sooner than
   `A3_STATE_MIN_INTERVAL_SECONDS` (15) after the last attempt; a change of
   `auth.json` or of an extra file is immediate. A memory-tool call and a cron
   run both change a file in the set, which is how "after each memory-tool
   call and each cron run" is met without a hook in Hermes. On SIGTERM one
   final snapshot runs, bounded by `A3_STATE_SHUTDOWN_TIMEOUT_SECONDS` (30).
   A file that could not be captured is retried; such a snapshot is reported
   as partial.
6. Restore. Newest snapshot first. The whole snapshot is downloaded into a
   staging directory and verified (manifest checksum, size and sha256 of
   every blob, integrity check of every SQLite file) before any file is
   installed by atomic rename with modes 600 and 700. A snapshot with no
   manifest, an invalid manifest, a missing blob or a checksum mismatch is
   skipped and the next older one is tried. A manifest path outside the
   allowlist is never installed. With nothing restorable the log line says
   `no snapshot restored` and the boot continues.
7. A bucket that does not answer is not a bad snapshot. Restore retries it
   for up to `A3_STATE_RESTORE_WAIT_SECONDS` (60). It writes its outcome to
   `restore-result.json` in the runtime directory.
8. Writer gate. The daemon writes a snapshot only when the home descends from
   the newest complete snapshot in the bucket: the restore of this boot
   installed it, or the bucket holds none. Otherwise the daemon is blocked:
   no snapshot, no pruning, no immediate credential upload; it logs
   `snapshot_blocked`, `python -m a3_state status` shows the state, and
   marker claims keep working. This closes the defect where a seeded home,
   written after a failed restore, became the newest snapshot and replaced
   the learned memory.
9. Retention keeps the newest `A3_STATE_KEEP_SNAPSHOTS` (20) complete
   snapshots, never deletes a blob younger than one hour, never deletes a
   marker, and deletes no blob in a round where it sees a snapshot of another
   writer.
10. Markers and the single writer. A job never writes to the bucket. It asks
    the sync daemon over a Unix socket in the runtime directory
    (`python -m a3_state marker claim --job J --slot S`); the daemon creates
    the object with `ifGenerationMatch=0`. Slots are derived by rounding to
    the schedule, so a late tick or a catch-up run maps to the same slot.
    This matters because a Hermes cron slot can fire up to 60 s late and can
    be skipped when the previous run crosses the next minute (M1 finding).
11. Local arbiter. Every claim first takes a create-only local file in the
    runtime directory. The attempt that created it is the holder and may
    claim in the bucket; a later attempt in the same container only reads the
    bucket state. Holder: created means deliver; done means skip; an existing
    claim without a done marker means skip by default; bucket or daemon not
    reachable means deliver once, flagged degraded. Follower: skip, unless
    `--on-unconfirmed redeliver` is set and the bucket shows a claim without
    a done marker. A done marker always wins, also when no claim object
    exists beside it.
12. The marker path has its own time budget: 2 attempts of 2 s per bucket
    call, 24.6 s per request, client timeout 29.6 s.
13. The runtime directory must be owned by the process user and private. An
    existing directory is never chmod-ed; a directory that is not private is
    refused and claims then run in degraded mode.
14. Job registration (`a3_state.registration`) matches jobs by name, updates
    authored fields in place so the job ID stays stable, and removes
    duplicates keeping the earliest. The three job names are fixed
    (`a3-briefing`, `a3-recap`, `a3-watcher`); their schedules and prompts in
    the code are provisional until M6.

## Alternatives

- Let each job write its marker to the bucket directly. Rejected: T-MEM-03
  says the sync process is the only bucket writer.
- A raw copy of the SQLite files. Rejected by ADR 0011 and by Hermes' own
  backup code: a copy without the WAL loses commits.
- Snapshot the whole home. Rejected: restoring plugin, skill or configuration
  files from the bucket would let an older snapshot or a changed bucket
  replace code shipped in the image.
- Let a blocked daemon restore over the running home. Rejected: it would
  replace files under a live gateway.

## Consequences

- Grading risk: a boot whose restore could not read the newest snapshot runs
  with older or seed state and saves nothing until the next restart. This is
  chosen over silently replacing the stored memory. It is visible in the log
  and in `status`; M7 must alert on it.
- Grading risk: the at-most-once window. A job killed after its claim and
  before the delivery is skipped after a restore: no duplicate, one missed
  delivery. T-MEM-04 asks for 0 duplicates and this design gives that. OPEN
  for M6: whether a briefing should use `redeliver` instead, which trades a
  possible duplicate for no miss.
- Grading risk: degraded mode protects only inside one container. With the
  bucket down across a restart the same slot can be delivered again. ADR
  0011 already accepts at-least-once in that case.
- Technical risk: every check ran against test doubles (an in-memory bucket
  and a loopback HTTP server that imitates the Cloud Storage JSON API). The
  real precondition behaviour, the metadata token and a Linux run are
  unverified until M7 and CI.
- Technical risk: state changed after the last snapshot and before an abrupt
  kill is lost (ADR 0011). With the defaults the window is about 15 to 17 s
  for memory and 2 s plus upload time for `auth.json`.
- Technical risk: `state.db` is read whole into memory for each upload, and a
  cron run changes it, so a five-minute poller causes an upload about every
  five minutes. Size and cost are unmeasured until M7.
- Technical risk: a cron gate can block for up to about 30 s while the bucket
  stalls. OPEN: 1 attempt instead of 2 would halve it.
- OPEN for M7: the image seeds `SOUL.md` only where absent, and the snapshot
  contains `SOUL.md`. A new persona in a new image does not replace a
  restored one, and a home that Hermes started once without the seed keeps
  Hermes' default persona. T-MEM-14 compares persona files across the window.
- OPEN: the transient pairing files are snapshotted with the approvals, as
  Hermes' own backup does.
- The background writers of Hermes are assumed off (assumption A-8, never run;
  T-SEC-17). If they write memory files, the test of T-MEM-03 still holds,
  because every writer goes through the same lock and atomic replace.
