# Ending the 48-hour window (M9)

`scripts/m9_window.py` records the end of the 48-hour window, exports the
window's evidence read-only and reconciles the export against
`planning/TEST_PLAN.md` Section 13 (T-MEM-10, T-MEM-12, T-MEM-14, T-ROUTE-21,
T-SKILL-05, T-DOC-07). It runs on the owner's machine with the system
`python3` (3.13 or newer) and the standard library only.

The window started at 2026-11-15T09:20:57Z
(`planning/evidence/m7-freeze-and-window-start-20261115.json`), so the
earliest end is 2026-11-17T09:20:57Z.

## What it never does

- Change production. Every cloud command is one of a fixed read-only set, and
  the tool refuses any other command before it runs: `gcloud logging read`,
  `gcloud storage ls`, `gcloud storage cat` (a snapshot manifest, and only the
  ledger day files that the manifest names), `gcloud config get-value project`
  and `gcloud beta run instances describe` with a conditions-only format.
  Every one carries `--quiet`. Nothing is written to the bucket, the
  instance, its configuration, IAM or a secret, and no chat turn is made.
- Read a secret, an auth file or any other state blob. The manifest also names
  the sign-in state; its blob is never requested.
- Print or write the project id, the project number, the instance host, mail
  addresses, principals, request hosts, queries or client addresses, or any
  message text. The sanitizer turns them into `<project>`, `<number>`,
  `<host>`, `<email>`, `<ip>` and `<id>`, and every output is checked (ASCII,
  the secret shapes of `scripts/workflow.py`, no identifier left) before the
  first file is written.
- Record events. The coordinating session links the outputs with
  `scripts/workflow.py record` after reviewing them.

## Steps at the end of the window

1. At or after 2026-11-17T09:20:57Z, check, then record the end once:

   ```sh
   python3 scripts/m9_window.py end --dry-run
   python3 scripts/m9_window.py end
   ```

   The end is read from `date -u '+%Y-%m-%dT%H:%M:%SZ'` at that moment and
   written at once to `planning/evidence/m9-window-end-<stamp>.json`. Before
   start plus 48 hours the command refuses and writes nothing (exit 3). The
   end is a minimum and is never recreated: a second `end` refuses (exit 3)
   and leaves the first record as it is.

2. Within 60 minutes after the end (T-MEM-12), export with the recorded bounds:

   ```sh
   export A3_STATE_BUCKET="$(gcloud storage buckets list --quiet --format='value(name)' | grep '^csci599-a3-state-')"
   python3 scripts/m9_window.py export --since 2026-11-15T09:20:57Z --until <end_utc of the end record>
   ```

   An unset or empty `A3_STATE_BUCKET`, or a name that is not
   `csci599-a3-state-<number>`, is refused before any path is built (exit 3).
   The raw files go to `.artifacts/m9/export-<stamp>/` (git-ignored), one JSONL
   file per kind; the summary (bounds, start and finish times, counts, time
   spans and the SHA-256 of each file) goes to `export.json` there and to
   `planning/evidence/m9-window-export-<stamp>.json`. Exit 5 means that a
   source could not be read; the summary names it.

3. Reconcile the export:

   ```sh
   python3 scripts/m9_window.py reconcile --export .artifacts/m9/export-<stamp>
   ```

   It checks every file against the digests of `export.json` and writes
   `planning/evidence/m9-window-reconciliation-<stamp>.json`. The limits are
   `--planned-limit 177` (the measured planned-restart duration plus 120 s,
   from the M7 record) and `--normal-limit 180`.

4. Review the reconciliation, then stage the three evidence files by name.

A dry run before the end passes `--evidence-dir .artifacts/m9/<name>` to
`export` and `reconcile`, so that nothing is written under `planning/`.

## The rules of the reconciliation

| Rule | Verdict |
| --- | --- |
| `window_length` | the recorded end (or, before it exists, the export's `--until`) minus the recorded start is at least 48 h 0 min 0 s |
| `heartbeat_gaps` | from the log lines and from the bucket objects, with the window edges: a gap that holds a `planned_restart` line, or a boot change after a boot that logged one, is a planned slot (limit 177 s); every other gap has the normal limit (180 s); the 10 largest and every gap over a limit are listed |
| `production_unchanged` | one image digest and one build id in every heartbeat, equal to the M7 freeze record; every Cloud Run audit line is a `system_event` `Instances.ReplaceInstance` without a principal (a line with a principal is an operator action and is flagged) |
| `jobs` | definitions read from `src/a3_state/registration.py` (America/Los_Angeles, briefing 08:00, recap 18:00, watcher `*/5 * * * *`, grace 120 min) and compared with the deployed `jobs_registered` lines; expected and actual briefings and recaps per slot; each delivered run paired with exactly one `delivery` record; no duplicate delivery; the watcher on its five-minute grid (see below) |
| `incidents` | maintenance pause and resume pairs, shutdowns without a `planned_restart` line (platform replacements), `/health` answers other than 2xx outside restart gaps, gaps over a limit, operator actions, helper exits outside a shutdown and local-model outages, each with UTC times; only a gap over a limit and an operator action are void conditions |
| `local_reachability` | T-ROUTE-21: a `local_model` status in the heartbeats at least every 5 minutes, every change into or out of a failure state with a line, the unavailable periods listed |
| `skills` | T-SKILL-05: tool uses per skill in the window's turns (calendar, email, web search, weather, and the custom deadline radar at least 2); the ledger keeps the distinct tools of a turn, so a count is a lower bound |
| `normal_use` | at least 6 turns per 24-hour window day, at least 3 through Telegram and 3 through the web UI |
| `export` | the export used the recorded bounds, started within 60 minutes after the end, holds the 6 kinds (lifecycle, heartbeat, routing, job, alert, backup or restore), read every source and passed the sanitizer |

The watcher rule: every five-minute slot from the first slot at or after the
start has exactly one scheduled run that started inside it. A slot without one
inside a restart gap is expected-missed and passes when the first run after the
boot started within 300 s of `boot_complete` (the catch-up). The finish-to-finish
intervals of consecutive runs are reported as well: a run starts a few seconds
after its slot, so on the instance most intervals between normal runs are 300.0
to 303 s, which is no missed slot.

Verdicts are `pass`, `fail`, `open` (the export ends before the rule can be
met) and `not_shown`. Exit status: 0 every verdict passed; 4 a verdict is
false; 5 none is false and one is open or not shown; 3 refused (a file does not
match its digest); 2 usage.
