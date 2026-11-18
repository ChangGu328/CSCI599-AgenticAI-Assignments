# Deployment Evidence

This directory is deliverable 2 of SUBMISSION_CHECKLIST Section 2. It serves the
checks T-MEM-10, T-MEM-12, T-MEM-14, T-SUB-05 and T-DOC-07 of
`planning/TEST_PLAN.md`.

Every fact below comes from a stored record. Each one names its file. The
excerpt files hold metadata only: timestamps, kinds, counts, boot ids, reasons,
outcomes and model names. They hold no message text, no mail subject, no key,
no address and no account name. Where a record is missing, the text says
so.

## The deployed agent

- The agent runs as one Google Cloud Run instance named `csci599-a3` in
  `us-west2` (kind `Instance`, not a service). The public HTTPS URL is given in
  the Brightspace Comments. It is not written here.
- The frozen build is image `sha256:bbbe34dfee93183b88a413bfb7e89f8fd1788c130ef3f39910e20819aa4dbcaa`
  with build id `ea440a929c8f`, built from repository commit `ea440a9`
  (`planning/evidence/m7-freeze-and-window-start-20261115.json`).
- State lives in the bucket `csci599-a3-state-<number>`. The project id is
  written as `<project>` and the project number as `<number>` everywhere.

## The window at a glance

| Item | Value | Record |
| --- | --- | --- |
| Start | 2026-11-15T09:20:57Z | `planning/evidence/m7-freeze-and-window-start-20261115.json` |
| End | 2026-11-17T09:25:05Z, read from `date -u` at the moment | `planning/evidence/m9-window-end-20261117T092505Z.json` |
| Length | 48 h 4 min 8 s (173048 s; at least 172800 s required) | the same file |
| Export | started 2026-11-17T09:25:09Z, 4 s after the end; finished 09:26:11Z; complete; 0 source errors | `planning/evidence/m9-window-export-20261117T092509Z.json` |
| Reconciliation | 2026-11-17T09:26:11Z; 9 of 9 rules pass; no void condition seen | `planning/evidence/m9-window-reconciliation-20261117T092611Z.json` |

The nine verdicts of the reconciliation, each `pass`: `window_length`,
`heartbeat_gaps`, `production_unchanged`, `jobs`, `incidents`,
`local_reachability`, `skills`, `normal_use` and `export`. `window.json` holds
each verdict with the numbers it rests on.

## Files

| File | What it holds | Taken from |
| --- | --- | --- |
| `window.json` | Window bounds, export start and summary, the 9 verdicts with their numbers | the window-end, export and reconciliation records |
| `coverage.json` | Heartbeat lines, heartbeat objects and snapshot lines per UTC hour (49 hours); every gap above 70 s with its cause; dependency and process states over all heartbeats | export: `logs-heartbeat`, `bucket-heartbeat`, `logs-sync`, `logs-lifecycle` |
| `heartbeat-hourly.jsonl` | The first heartbeat of every UTC hour from start to end (49 lines): boot id, build id, image digest, status, every dependency and process state | export: `logs-heartbeat` |
| `heartbeat-objects-hourly.jsonl` | The first heartbeat object in the state bucket for every UTC hour (49 lines) | export: `bucket-heartbeat` |
| `restarts.jsonl` | One line per restart (17): slot, stop, exit status, final snapshot, new boot, restore, boot complete and the heartbeat gap, each checked against the reconciliation | export: `logs-lifecycle`, `logs-heartbeat`, `logs-sync` |
| `restart-lifecycle.jsonl` | The supervisor lifecycle lines of the window (153): planned restart, shutdown, startup, restore, job registration, gateway start, boot complete, restart switch, Tailscale recovery | export: `logs-lifecycle` |
| `restores.jsonl` | The restore line of every boot that started in the window (17) | export: `logs-lifecycle` |
| `snapshot-objects.jsonl` | The snapshot listing of the state bucket at export time (20 objects and the newest manifest) | export: `bucket-snapshots` |
| `snapshot-log-hourly.jsonl` | The first snapshot line of every UTC hour (49 lines) | export: `logs-sync` |
| `final-snapshots.jsonl` | The final snapshot of every boot that stopped in the window (17) | export: `logs-sync` |
| `persistence.json` | The value-free instance description excerpt with its volume, the state bucket, the bucket IAM binding, the instance conditions at export time, and the restore of the boot that was running at the start | `m7-freeze-and-window-start-20261115.json`, `m7-deployed-checks-20261115.json`, export: `instance-conditions` |
| `jobs.json` | Job runs by job, outcome and trigger; every delivered run; the jobs rule of the reconciliation | export: `logs-job-run`, `logs-lifecycle`, `ledger-activity` |
| `incidents.json` | The 6 incidents with their log lines, every restart, the uptime-check answers that were not 2xx, gaps over a limit, missed slots and laptop offline periods | export and reconciliation |
| `restart-switch.json` | The restart switch at the start, during the window, and its pause after the window | `m7-freeze-and-window-start-20261115.json`, reconciliation, `m9-restart-switch-pause-20261117.json` |
| `platform.jsonl` | The Cloud Run system lines of the window (37) | export: `logs-platform` |
| `audit.jsonl` | The Cloud Run audit lines of the window (17), without principals | export: `logs-audit` |
| `dependency-state.jsonl` | Every dependency state change the supervisor logged (66) | export: `logs-dependency-state` |
| `iam-and-health-20261117.json` | The state bucket's IAM binding (raw policy, project values redacted), a dated `/health` reading of the public URL (HTTP 200) and the persona-file check, all read after the window | read-only reads at 2026-11-17T23:04:35Z |

Every `.json` file lists its sources as `path` and `sha256` pairs.

## How the files were produced

The M9 window tool exported the window read-only, with the recorded bounds, into
a git-ignored directory `.artifacts/m9/export-<stamp>/`. Its summary is
`planning/evidence/m9-window-export-20261117T092509Z.json`.

`scripts/m10_evidence_excerpts.py` (standard library only) then wrote every
file here except this README:

```sh
python3 scripts/m10_evidence_excerpts.py --export .artifacts/m9/export-<stamp> --project-number <number>
```

- It checks every export file against the SHA-256 and the record count in the
  export summary. It finds the one reconciliation record whose export digest is
  that summary, and checks that the recorded bounds are the export's.
- It keeps fixed fields only and drops every other field.
- It writes the state bucket as `csci599-a3-state-<number>`.
- It refuses the whole run, and writes nothing, when any output line holds the
  project number, the project id (with `--project-id`), an at sign, the
  domain of Cloud Run URLs, a 100.x.y.z address, `Bearer`, `BEGIN`, `PRIVATE KEY`, a
  key-shaped token, a number of 10 or more digits, a URL with a host, a
  non-ASCII character, or (in a `.json` file) the name of a tool under
  `scripts/`.
- The output is deterministic. A second run with the same inputs gives the
  same bytes.
- `--dry-run` checks everything and writes nothing.
- Tests: `tests/test_m10_evidence_excerpts.py` (synthetic input only).

## Continuous operation (T-MEM-10, T-SUB-05)

- Heartbeats: 2854 log lines and 2854 bucket objects, from 2026-11-15T09:21:01Z
  to 2026-11-17T09:24:45Z. At one per 60 s the window would hold 2884; the
  restart gaps account for the difference (`coverage.json`).
- Every full UTC hour holds 58 to 60 heartbeat lines. The two partial hours at
  the ends hold 38 and 25 (`coverage.json`, `per_hour`).
- Largest gaps between heartbeat lines: 140.1 s inside a planned-restart slot
  (limit 177 s), 93.8 s at the platform replacement (limit 180 s) and 63.2 s
  anywhere else. All 17 gaps above 70 s fall on a restart. No gap is over its
  limit (`coverage.json`; reconciliation rule `heartbeat_gaps`).
- The image digest and the build id are the same in all 2854 heartbeats and
  equal the freeze record (`coverage.json`; reconciliation rule
  `production_unchanged`).
- Every heartbeat says `status: degraded`. The reason is the second cloud model
  (NVIDIA NIM), which is not built: its entry `cloud_fallback: not_built`
  counts as failing (`planning/evidence/m7-deployed-checks-20261115.json`,
  `health_status_note`). Every other dependency is `ok` in every heartbeat,
  except right after a boot: chat was unavailable in 23 heartbeats over 17
  boots, and Telegram was not `ok` in 31 heartbeats over 17 boots, each at most
  61 s after the first heartbeat of its boot. `local_model` and `tailscale`
  were `starting` in one heartbeat each (`coverage.json`,
  `not_ok_after_boot`).
- Every helper process (`broker`, `gateway`, `operator`, `router`, `sync`,
  `tailscaled`) is `running` in every heartbeat.
- Restarts: 16 planned restarts at the 3-hour slots (xx:37 UTC) and 1
  platform replacement. Each one stopped cleanly with exit status 0, restored
  its state and logged boot complete. Stop to boot complete took 22.6 to
  80.1 s. All 17 lines agree with the reconciliation (`restarts.jsonl`).
- Jobs: 2 briefings, 2 recaps and 577 watcher runs (565 silent, 12 delivered).
  Each of the 16 delivered runs has exactly one delivery record. There were 0
  duplicate deliveries, 0 missed slots and 0 runs other than by schedule
  (`jobs.json`; reconciliation rule `jobs`).
- The watcher slot of 2026-11-17T09:25:00Z was still open when the export ran.
  The activity ledger holds a silent watcher run at 09:25:16Z, 11 s after the
  recorded end (`jobs.json`).
- Reading: the 565 silent watcher runs each have a completion line and no
  delivery record, because they had nothing to deliver. The reconciliation
  pairs delivered runs only. T-MEM-12 asks for one completion and delivery
  record per scheduled run; this is how that clause was read.

## Cloud Storage persistence (T-SUB-05)

- Design: the durable part of the Hermes home is copied to the state bucket as
  snapshots by the state sync daemon (`src/a3_state`, the single writer),
  restored at every boot, and saved once more at shutdown (README, "State
  persistence"; ADR 0050, which refines ADR 0011).
- Instance description excerpt, value-free, recorded at the freeze and captured
  2026-11-15T09:22Z: one volume `a3-evidence` of type `cloud-storage`, read
  only, mounted at `/mnt/a3-evidence`; service account `csci599-a3-runtime`;
  CPU 1, memory 2Gi, restart policy `Always` (`persistence.json`, from
  `m7-freeze-and-window-start-20261115.json`). `deploy/deploy.sh` declares this
  volume on the state bucket, read only.
- Bucket IAM binding: the runtime service account `csci599-a3-runtime` holds
  `roles/storage.objectUser` on the state bucket. Its only project role is
  `roles/logging.logWriter`. It has 0 user-managed keys
  (`persistence.json`, from `m7-deployed-checks-20261115.json`, recorded
  2026-11-15T09:45:00Z).
- Snapshot listing: at export time the bucket held 20 snapshot objects, from
  2026-11-17T09:21:01Z to 09:25:53Z, and the newest manifest (21 files, 5 ledger
  files verified). Four of these objects, 09:25:06Z to 09:25:53Z, were made
  after the recorded end (`snapshot-objects.jsonl`). The bucket keeps only the
  newest 20 snapshots: that is the default of `A3_STATE_KEEP_SNAPSHOTS` in
  `src/a3_state/config.py`, and neither the instance environment names nor the
  supervisor set it.
- Snapshots across the window: the sync log holds 11025 snapshot lines and 17
  final-snapshot lines from 2026-11-15T09:21:01Z to 2026-11-17T09:24:51Z, 97 to
  238 per hour (`snapshot-log-hourly.jsonl`, `final-snapshots.jsonl`,
  `coverage.json`). The bucket also holds the 2854 heartbeat objects of the
  window, at least 25 per hour (`heartbeat-objects-hourly.jsonl`).
- Restore lines: each of the 17 boots that started in the window logged one
  restore line, outcome `restored`, 16 to 20 files, 0 files skipped
  (`restores.jsonl`). In 16 of 17 restarts the new boot restored the final
  snapshot of the old one. At the planned restart of 2026-11-15T21:37Z nothing
  had changed, so the final snapshot was `unchanged` and the new boot restored
  the newest complete one (`restarts.jsonl`).
- The boot running at the start, `c33ecb670cae`, started before the window, at
  2026-11-15T09:19:25Z. It restored snapshot `20261115T091905Z-033657` (16
  files, 0 skipped) (`persistence.json`, from
  `m7-deployed-checks-20261115.json`).

## Production unchanged (T-MEM-14)

- One image digest and one build id in all 2854 heartbeats, equal to the freeze
  record.
- 17 Cloud Run audit lines, all system events `Instances.ReplaceInstance` with
  no principal: one per restart. There were no operator actions and no
  secrets-changed lines (`audit.jsonl`; reconciliation rule
  `production_unchanged`).
- The cron definitions were registered identically at all 17 boots:
  `a3-briefing` `0 8 * * *`, `a3-recap` `0 18 * * *` and `a3-watcher`
  `*/5 * * * *`, all in `America/Los_Angeles`, with no tools (`jobs.json`).
- Limit (ADR 0090 point 2): during the window the instance description was read
  as conditions only. Environment values and secret references were not read
  again. The identity of the configuration rests on the image digest, the build
  id and the audit lines.

## Incidents (T-DOC-07)

The reconciliation lists 6 incidents. Times are UTC. None of them is a void
condition: each has `void: false`, and the reconciliation saw no void condition
(`incidents.json`).

| # | Kind | Start (UTC) | End (UTC) | What happened |
| --- | --- | --- | --- | --- |
| 1 | Maintenance pause | 2026-11-15T16:27:37.258753Z | 16:28:01.928083Z | Cloud Run paused and resumed the task for scheduled maintenance (24.7 s) |
| 2 | Uptime check not 2xx | 2026-11-15T16:27:42.353857Z | - | HTTP 499 on `/health`, during pause 1 |
| 3 | Maintenance pause | 2026-11-15T17:10:16.271913Z | 17:10:40.992005Z | Cloud Run paused and resumed the task for scheduled maintenance (24.7 s) |
| 4 | Uptime check not 2xx | 2026-11-15T17:10:20.535447Z | - | HTTP 499 on `/health`, during pause 3 |
| 5 | Uptime check not 2xx | 2026-11-15T17:10:42.308460Z | - | HTTP 500 on `/health`, recorded as during pause 3 |
| 6 | Platform replacement | 2026-11-15T17:13:26.849820Z | 17:14:01.001603Z | SIGTERM without a planned restart; clean stop in 6.6 s, restore, boot complete; recovered by the platform with no operator action; heartbeat gap 93.8 s |

Also in the logs of the window, and not void conditions:

- 16 planned restarts, listed with their times in `restarts.jsonl`.
- 6 uptime-check answers that were not 2xx, each inside a planned-restart gap
  while the container was down: 2026-11-15T12:37:53Z (500), 12:37:54Z (500),
  18:37:36Z (503), 2026-11-16T00:37:20Z (503), 09:37:59Z (500) and 15:37:59Z
  (500).
- Other answers that were not 2xx: 7 chat requests answered 401 (no key or a
  wrong key), 13 icon requests answered 404, 2 platform stop requests answered
  503 and 1 request for `/api/jobs` answered 404.
- One Tailscale self-recovery at boot, 2026-11-15T15:38:05Z: the backend needed
  a login, and the supervisor ran `tailscale up` itself. The local model went
  from `ok` to `starting` and back to `ok` between 15:36:42Z and 15:39:05Z.
- Heartbeat gaps over a limit: none. Missed job slots: none. Laptop offline
  periods: none.

## Restart switch (ADR 0018)

- At the start the switch object `control/restart-cadence.json` in the state
  bucket said enabled, every 180 minutes, offset 37 minutes. It was written at
  2026-11-15T09:20:45Z (`restart-switch.json`).
- During the window it was `enabled` in all 2854 heartbeats and in all 17
  `restart_switch` lines.
- It was paused after the window. The write ran from 2026-11-17T20:19:50Z to
  20:19:52Z. The supervisor logged the state `paused` at
  2026-11-17T20:20:36.871562Z on boot `678bf7be7549`. A heartbeat after it, at
  20:21:36.988572Z, carried build id `ea440a929c8f`
  (`planning/evidence/m9-restart-switch-pause-20261117.json`).
- ADR 0078 point 4 asked for the pause right after the export started. The
  scheduled run did not pause it, by design, so the switch stayed enabled for
  10 h 55 min more. Four planned restarts, on 2026-11-17 at 09:37, 12:37, 15:37
  and 18:37 UTC, fell after the recorded end and outside the reconciled export.
- Pausing the switch is an allowed operation. The switch lives outside the image
  and the instance configuration, so it is not a production change.

## Not shown here

- The public URL answered `/health` with HTTP 200 at 2026-11-17T23:04:35Z
  (`iam-and-health-20261117.json`); the URL itself is given in the Brightspace
  Comments, not stored here.
- A snapshot object listing that spans the whole window does not exist any
  more: the bucket keeps only the newest 20 snapshots. Snapshots across the
  window are shown by the hourly snapshot log lines (`snapshot-log-hourly.jsonl`),
  the final snapshot of every boot (`final-snapshots.jsonl`) and the hourly
  heartbeat objects (`heartbeat-objects-hourly.jsonl`).
- The bucket IAM binding is in `iam-and-health-20261117.json` as the raw policy
  with project values redacted. Besides the runtime identity, the M1 spike
  service account still holds `roles/storage.objectUser` on the bucket; this
  residual access is disclosed in `SECURITY_AUDIT.md`.
- Token health (TEST_PLAN Section 13 row, T-REL-08) is not one of the
  nine reconciliation rules. `googleTokenCreated` is null in every heartbeat,
  so the instance gave no token-age report.
- The planned-restart gap limit of 177 s rests on one measured planned
  restart (57.4 s plus 120 s; `m7-freeze-and-window-start-20261115.json`,
  `limits`). The T-REL-05 drill after the window measured stop-and-start
  restarts of 40.0 s and 73.3 s from the start command to boot complete
  (`planning/evidence/m8-drills-20261118.json`), which are not planned
  restarts. All 16 planned gaps of the window, at most 140.1 s, are below
  177 s.
- The persona file `SOUL.md` of the running Hermes home (restored from the
  snapshot chain at every boot, seeded from the image only where absent) is
  byte-identical to `profile/SOUL.md` at the freeze commit 6905023 after the
  window (`iam-and-health-20261117.json`, `persona_check`).
