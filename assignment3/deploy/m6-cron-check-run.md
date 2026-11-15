# Running the M6 cron check on the laptop

`scripts/m6_cron_check.py` runs the three proactive jobs (`a3-briefing`,
`a3-recap`, `a3-watcher`) on the real scheduler of the pinned Hermes (v0.22.7)
in a throwaway Hermes home. It shows on Hermes itself, not with test doubles of
Hermes, that:

- every proactive run is rendered by the plugin's `pre_llm_call` hook and makes
  no model request (the veto path of ADR 0060 point 1, T-PRO-06);
- a run-now request through the operator endpoint runs the same job through the
  same plugin job function as the schedule (T-PRO-07, T-PRO-12);
- three consecutive watcher polls with a change each fire in consecutive slots
  and deliver, and the next poll without a change is silent (the run owed by
  planning/IMPLEMENTATION_PLAN.md section 3.6; ADR 0061 point 5 proposes this
  run as that evidence, not accepted yet);
- registering the jobs twice against the real Hermes store changes nothing
  (carried M5 row 17).

It is offline: a dummy model, a fake Google behind the real broker, and every
connection on loopback. ADR 0060 point 11 describes it. It is not the deployed
check of M8.

## What it touches

- A new run directory, by default under the system temp directory. It holds the
  temporary Hermes home, the logs, the synthetic data and the result file.
  Nothing is written in the repository: `--workdir` and `--out` are resolved to
  real paths before anything is created, and a place inside the assignment
  directory, the Git work tree that holds it, the main checkout of a linked
  worktree, or a protected directory is refused (exit 3). The place check is
  the one of `scripts/m4_live_gate.py`, imported as a module.
- The pinned Hermes clone with its `.venv` (read and executed, not changed).
  `hermes --version`, `hermes gateway run` and the Hermes interpreter (for the
  registration and the jobs child) run from it.
- Git, read-only (`rev-parse`, `status`, with `--no-optional-locks`).

Protected directories, never read or written by the started processes:
`~/.hermes`, the inherited `HERMES_HOME`, the owner homes `hermes-home` and
`hermes-home-owner` beside the Hermes clone, and each `--protect` directory.

Started processes get an environment built from nothing (only `HOME`, `USER`,
`LOGNAME` and `TMPDIR` are inherited) and run under `sandbox-exec` with a
profile that refuses every outbound IP connection that is not loopback and
every access to the protected directories. Unix sockets stay allowed, so a host
name can still be resolved; the connection itself is refused. Hermes tries to
fetch a release note and a model catalog from the internet; under the sandbox
these fetches fail and the result lists the host names. The default is
`--sandbox on`: when the sandbox cannot be applied the check stops before
anything starts (exit 3). `--sandbox auto` goes on without it and says so in
the output and the result; such a run is not offline (the plugin's weather tool
has a fixed public address) and must not be filed.

## What it never does

- Read or write the owner's Hermes homes, call Google, Telegram, a model
  provider or any address that is not loopback.
- Make a chat turn: the only agent activity is the cron runs of the three jobs.
- Print or write a key. The API server key, the operator key and the broker key
  are made for the run, given to the processes in their environment only, and
  removed from the result file if one ever appears there.
- Change the deployed job definitions in the repository. The switch to local
  delivery and to an every-minute watcher is made in the throwaway home only.

## Before the run

1. The pinned Hermes clone has its virtual environment
   (`<hermes-root>/.venv/bin/hermes` and `.venv/bin/python`). The default place
   is `.artifacts/hermes-v0.22.7` in the assignment directory; pass
   `--hermes-root` when the clone is somewhere else (for example when running
   from a Git worktree).
2. The plugin is integrated: `a3_assistant/proactive.py` and the hook wiring of
   ADR 0060 are in the working tree. The check copies `a3_assistant/` as it is.
   When the hook does not render a run, Hermes asks the dummy model, the reply
   is the dummy text, and the veto verdicts are false.
3. No other heavy job is running: the watcher polls and the run-now latency are
   timed.

## The run

```sh
python3 scripts/m6_cron_check.py \
  --hermes-root <clone of v0.22.7 with its .venv> \
  --workdir <a directory outside the repository> \
  --out <a result file outside the repository>
```

Options:

- `--timezone ZONE`: the zone of the jobs and the plugin (`A3_TIMEZONE`, and
  `TZ` of the started processes). Default: the `timezone` key of the security
  baseline when it has one, else `America/Los_Angeles`.
- `--sandbox on|auto|off`: see above. Default `on`.
- `--protect DIR`: one more protected directory. Repeatable.
- `--start-timeout SECONDS`: wait for the API server's `/health` (default 120).
- `--max-minutes N`: bound of the whole run, cleanup included (default 15, at
  least 8). A typical run takes about 5 minutes.

Ctrl-C, SIGTERM or a closed terminal (SIGHUP) stops the run: every started
process is stopped and the result file is written with what was measured. A
second signal during that cleanup is ignored until the result file exists.

## What happens, in order

1. The Hermes home: `config.yaml` is the security baseline of
   `a3_assistant/hermes_config.py` plus the model keys (an OpenAI-compatible
   provider on loopback that points at the dummy model, built by the gate
   runner's `build_config`); the plugin is copied in; the synthetic profile is
   seeded with `python -m a3_state seed --profile-dir profile`.
2. Upstreams: the real broker (`a3_broker`) runs with the labeled fake Google
   of `tests/security/harness.py`. It serves a synthetic calendar and mailbox
   with invented names and example domains: an event of today, an event
   tomorrow, an urgent unread message and a plain one. The deadline-radar
   script of the repository runs with an empty store in the home. Weather and
   news have no network: the briefing is expected to name both as not
   available (`A3_BRIEFING_NEWS=on` so that the news line exists).
3. Jobs: `python -m a3_state register --print-run-now-env` runs twice under the
   Hermes interpreter, with `src` on `PYTHONPATH` and `A3_BRIEFING_TIME` set to
   the first whole minute at least 120 s ahead (so 2 to 3 minutes ahead). The
   system `python3` cannot run it: it has no Hermes, so the registration
   reports `RegistrationUnavailable` and prints an empty `A3_RUN_NOW_JOBS=`
   line. Then, for this run only, the three jobs are switched to the local
   delivery of Hermes and the watcher to every minute, through the cron store
   adapter of the registration (`HermesCronApi.update_job`, which calls
   `cron.jobs.update_job` of Hermes) in a child process, before the gateway
   starts, so that no run can start with a Telegram target.
4. The gateway starts with its API server on a free loopback port; the run-now
   operator endpoint (`python -m a3_operator`) starts with its own key and the
   `A3_RUN_NOW_JOBS` line of the first registration; the check posts run-now for
   the briefing to it at once. That request normally arrives before the
   scheduler of the gateway has started, so the run starts in the scheduler's
   first tick: the best case of the wait for a tick.
5. The check follows `cron/executions.db` until the two run-now runs, the
   scheduled briefing and four watcher polls have finished (each with a bound).
   The synthetic data changes before each of the first three polls: before the
   first, the base data of step 2 is written (the first poll reports the event
   of today when it is still ahead, the event tomorrow and the urgent message);
   before the second, an event whose 30-minute lead window opens between the
   second and the third poll is added; before the third, a new urgent message.
   The fourth poll sees no change. Right after the third poll has
   been claimed, the check posts run-now for the recap (between two of its
   waits, never from inside its waiting loop): the request waits almost a whole
   tick interval (about the worst case) and runs in the tick of the fourth
   poll, so the recap reads the ledger records of the runs before it.
6. Everything is read read-only (SQLite `mode=ro`): `cron/executions.db`,
   `cron/deliveries.db`, the output documents under `cron/output/<job id>/`,
   the plugin's JSON log lines (`"component": "a3-proactive"`) and the Hermes
   lines `agent returned [SILENT]` from the gateway log and `logs/agent.log`,
   the plugin ledgers under `plugin-data/a3_assistant/ledger/`, the dummy
   model's request list and the fake Google's counts.
7. The verdicts are computed and one JSON result file is written.

## Exit status

| Status | Meaning |
| --- | --- |
| 0 | Finished; every gating verdict passed. |
| 2 | Usage error. |
| 3 | Stopped before anything was created or started (preflight): a refused place, no Hermes clone, no sandbox with `--sandbox on`. |
| 4 | Finished, and at least one gating verdict is false. |
| 5 | Finished, no gating verdict is false, and at least one could not be shown (for example the gateway did not start, so no run exists). |
| 130, 143, 129 | Interrupted by SIGINT, SIGTERM or SIGHUP; the result holds what was measured. |
| 1 | Failed midway; the result holds what was measured. |

`exit_status` and `exit_reasons` are also in the result file. An interrupted or
failed run never ends with 0.

## Reading the result

The result file (`m6-cron-check-result.json` in the run directory, or `--out`)
holds `runs` (one row per run of the three jobs), `watcher.polls`, `run_now`,
`registration`, `run_settings`, `model`, `ledger`, `hermes_databases` and
`verdicts`. Each verdict has `pass` (true, false, or null for not shown),
`gating`, `rule` (the rule in words) and `detail`.

Gating verdicts:

- `registration_idempotent`: the first registration in the fresh home creates
  the three jobs; the second creates, updates and removes nothing, prints the
  same run-now line, and leaves every authored and scheduling field of the
  store (`next_run_at` included) as it was.
- `jobs_switched_for_the_run`: the three jobs deliver locally and the watcher
  runs every minute for this run; the deployed values (Telegram, every 5
  minutes) are in `run_settings.deployed`.
- `every_run_has_source_cron_and_matching_trigger`: every finished run has a
  plugin `job_run` log line and an activity `job_run` record with source `cron`
  and the trigger the Hermes execution implies (`run_now` when its
  `scheduled_instant` is empty, else `schedule`); a run-now record carries the
  operator path `api_jobs_run`.
- `same_job_function_for_both_triggers`: the plugin lines of the scheduled and
  the run-now runs name the same job function. The check reads the field
  `function` of the log line (also `jobFunction`, `job_function` or `handler`).
- `zero_model_calls_in_proactive_runs`: 0 inference requests (any POST) reached
  the dummy model inside each run's window (from 0.5 s before its claim to 1 s
  after its finish), and no reply is the dummy model's text. Metadata lookups
  (GET of the model list, which Hermes makes for the context length) are
  counted apart in `model_metadata_requests` and are no model call.
- `delivered_text_equals_ledger_text`: for every deliveries-ledger record of a
  run that delivered, a briefing or recap text equals the reply in the run's
  output document (white space at the ends aside: Hermes strips a hook's block
  message); an alert line or a new-event line is contained in the watcher
  message of its run (a record flagged `shown: false`, which the message only
  counted, needs the "not shown here" count line instead); every delivering run
  has a ledger record.
- `run_now_through_operator`: the operator answers 202 `enqueued` and logs a
  `run_now` line for each job; Hermes then runs that job exactly once with no
  scheduled instant, and the run delivers.
- `scheduled_briefing_fired`: the briefing runs once at the chosen slot and
  delivers.
- `first_poll_reports_existing_items`: the first poll of the fresh home reports
  the urgent message and the coming events; nothing is taken as known without
  a report.
- `three_consecutive_change_polls`: polls 1 to 3 each follow a data change made
  before the poll started, fire in consecutive slots (0 skipped, no `missed`
  row in `cron/executions.db`) and deliver a message whose ledger records name
  the added item.
- `no_change_poll_is_silent`: poll 4 runs in the next slot, Hermes logs that
  the reply was silent and skipped the delivery, nothing is queued in
  `cron/deliveries.db`, and no alert or new-event record is written.
- `zero_mail_sends`: the fake Google counted 0 requests to a mail send path.

Informational verdicts (they do not change the exit status):

- `run_now_latency_within_120s`: per job, the time from the run-now request to
  the claim, the start, the finish and the local delivery of its run, against
  the 120 s of T-PRO-07. The Hermes route waits for the next scheduler tick
  (`tick_wait_seconds`), so offline the time is up to about 60 s plus the run.
  Where each request fell in the tick cycle is in the row:
  `posted_before_the_scheduler_started` (the briefing's request, normally: it
  runs in the first tick, the best case) and `seconds_after_a_tick` (the
  recap's request, made right after the third poll was claimed: about the worst
  case). `scheduler_started_utc` is read from the gateway log.
- `lead_window_meeting_alert`: the event added before poll 2 is a new event at
  poll 2 and gets a meeting alert, not a catch-up, at poll 3.
- `weather_and_news_not_available`: every delivered briefing names weather and
  news as not available.

Each poll in `watcher.polls` has `slot_minute` (the scheduled instant),
`start_offset_seconds` (how long after that minute the run started),
`duration_seconds`, `slots_skipped_before`, `missed_rows_before`,
`change_made_before`, `change_written_before_start`, the items it was expected
to report with `found`, and its ledger records (kind, alert kind, event key,
title, never the text). Each row of `runs` has the Hermes times (claim, start,
finish), `local_delivery_utc` (the write time of its output document),
`hermes_delivery_outcome`, `deliveries_db_row`, the reply text (at most 4000
characters), `response_silent`, `hermes_logged_silent_skip`, `delivered`, the
model requests in its window, its plugin line and its activity record.
`ledger.delivery_outcomes` counts the outcomes that the plugin's reconciliation
recorded; with the local delivery of this run Hermes books every run as
`suppressed`, so that is the expected outcome here (see below).

`processes` shows how each started process stopped. The gateway ends with exit
code 1 after the check's SIGTERM by design: Hermes exits 1 after a
signal-initiated shutdown so that a service manager would revive it
(`gateway/run_shutdown.py` 47-58 of the pinned source); that is not a failure.

The result holds no key and no absolute path. The run directory also holds the
Hermes session database, the output documents and the logs, all with synthetic
data only; it stays outside the repository. Delete it when the result has been
filed.

## How Hermes behaves here

Read in the pinned source and seen in a run of this check (line numbers of
v0.22.7):

- The in-process scheduler ticks every 60 s from the moment its thread starts,
  not on the wall-clock minute, and the first tick runs at once: the gateway
  starts it with its profile list (`gateway/run_bootstrap.py` 407-438), which
  runs the loop at `cron/scheduler_provider.py` 597-684 (the single-profile
  loop at 489-537 keeps the same time). A run therefore starts some seconds
  after its slot minute, with the same offset at every tick. The gateway logs
  `cron scheduler started` when the ticker starts (`cron/scheduler_provider.py`
  450 and 559); in the runs of this check that line came about 1 s after the
  API server first answered `/health`.
- A run-now request (`POST /api/jobs/<id>/run`, `gateway/platforms/api_server.py`
  3435-3454) calls `trigger_job` (`cron/jobs.py` 2227-2250), which sets
  `next_run_at` to now; nothing wakes the ticker, so the run starts at the next
  tick. The run has source `builtin` and no scheduled instant in
  `cron/executions.db` (`cron/scheduler.py` 4301-4302); a scheduled run of the
  same ticker has the same source and its slot as the instant. The slot that
  `trigger_job` overwrote comes back when the run is claimed (`cron/jobs.py`
  2246-2248, `cron/extra_fire.py`): the scheduled briefing still runs at its
  slot after the run-now briefing.
- With the target `local`, Hermes writes the run's output document
  (`cron/output/<job id>/<local time>.md`, `cron/jobs.py` 3353-3364, with the
  reply framed by its length, `cron/scheduler.py` 2624-2628) and queues nothing:
  `_save_compose_deliver` returns before `cron/deliveries.db` for that target
  (`cron/scheduler.py` 3122-3128). `delivery_outcome` is `suppressed` for every
  local run, delivered or silent (`cron/scheduler_bookkeeping.py` 30-49); the
  output document and the line `agent returned [SILENT]` (`cron/scheduler.py`
  3109, logged when Hermes skips the delivery of a silent reply) tell the two
  apart.
- `cron/executions.db` table `executions`: `id`, `job_id`, `source`,
  `process_id`, `pid`, `process_started_at`, `status`, `handoff_pending`,
  `handoff_started_at`, `claimed_at`, `started_at`, `finished_at`, `error`,
  `delivery_outcome`, `scheduled_instant`, `progress_at` (`cron/executions.py`
  62-106). Times are ISO text in the profile zone; `scheduled_instant` is UTC.
- `cron/deliveries.db` table `deliveries`: `execution_id`, `job_json`,
  `content`, `for_failure`, `status`, `owner_process_id`, `owner_pid`,
  `owner_started_at`, `created_at`, `finished_at`, `error`
  (`cron/delivery_queue.py` 109-136). It does not exist after a run in which
  every job delivered locally.
- A job's delivery target and schedule can be changed without the command line
  of Hermes: `cron.jobs.update_job` takes `deliver` and `schedule` and
  recomputes `next_run_at` (`cron/jobs.py` 2119-2171); the REST route
  `PATCH /api/jobs/<id>` accepts the same fields (`api_server.py` 3280 and
  3393-3412).

## What it does not prove

- Telegram delivery, the deployed scheduler (Cloud Run, the 5-minute watcher,
  restarts) and real Google data: they belong to M8.
- The exactly-once markers: no state sync daemon runs, so the plugin's marker
  client finds none and delivers once (`deliver_degraded`, ADR 0050 point 11).
  The offline tests of the plugin cover the markers.
- The delivery outcomes of the Telegram target and the resend of a failed
  delivery: Hermes books every local delivery as `suppressed`, so the plugin's
  reconciliation records `suppressed` for every run here. The offline tests of
  the plugin cover `delivered`, `failed` and the resend.
- The content of the briefing and the recap: the check compares each text with
  the delivered reply and reads the weather and news lines, but does not judge
  the other lines; the render tests of the plugin do.
- The run-now latency of the deployed agent; the offline numbers show the path
  and the two ends of the wait for a tick.
- Weather and news content: they have no network here.

## Limits

- The watcher runs every minute for this run; the deployed schedule is every 5
  minutes. The poll timing on the deployed stack stays with M8 and T-VID-01.
- The data change before each poll is made by the check between two ticks; a
  poll that starts before its change was written is reported, not hidden
  (`change_written_before_start`).
- The model requests of two jobs that run in the same tick fall into both run
  windows; a request in the overlap counts for both.
- The silence rule of the check reads only the ASCII markers of Hermes; the
  Hermes log line is the evidence of what Hermes decided.
- The offline tests (`tests/test_m6_cron_check_script.py`) cover the pure parts
  with synthetic rows, log lines and documents; they start no Hermes.
