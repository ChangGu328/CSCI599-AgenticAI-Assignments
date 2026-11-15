# ADR 0060: M6 Proactive Design - Deliveries Rendered by Code Through a Hermes Hook

- Captured at (UTC): 2026-11-15T01:05:00Z
- Revised at (UTC): 2026-11-15T05:14:02Z, after the integration, two review
  rounds and the runs on the pinned Hermes.
- Status: accepted as an agent design under the owner's instruction to carry
  out M6. No pass criterion is changed. The readings that need the owner are
  in ADR 0061, among them point 1's fallback (ADR 0061 point 11) and the
  allow-list additions of point 15 (ADR 0061 point 12); the owner accepted all
  of them in ADR 0062.
- Relevant milestone: M6; the deployed parts belong to M7 and M8.
- Source: [owner resumes M6](../prompts/2026-11-14T222409Z-owner-resumes-m6-after-m4-merge.md);
  the pinned Hermes v0.22.7 source, read on 2026-11-14 and 2026-11-15 (files
  named below); the M6 exit list in `planning/milestones.json`; the six M5 rows
  carried to M6 in `planning/evidence/m5-open-clauses-20261113.json` (rows 10,
  15, 17, 28, 56 and 99).
- Decision ID: D60.

## Context

M6 builds the morning briefing, the evening recap, the alert watcher, the
calendar intelligence tools and the two ledgers. Four earlier facts shape the
design:

- M4 forbids cron scripts (`APPROVED_CRON_SCRIPTS` is empty), `no_agent` jobs
  and any new send path. The scheduler rule 1 of `IMPLEMENTATION_PLAN.md`
  section 3.6 was written as "a script decides whether anything changed".
- T-PRO-06 asks for 0 model calls on a poll with no change, and T-PRO-07 for
  one job function behind both the schedule and run-now.
- An unattended run in which a model reads untrusted mail with tools is the
  widest prompt-injection surface of the assistant.
- M5 left two gaps for M6: no delivery code used the marker service, and a
  kill between the marker claim and the delivery lost the slot (rows 10, 15,
  99).

## Decision

1. Code renders every proactive text. The plugin `a3_assistant` registers a
   `pre_llm_call` hook. In a cron run whose job name is `a3-briefing`,
   `a3-recap` or `a3-watcher`, the hook runs the job and returns a block
   action that carries the text. Hermes keeps the block message, the first
   veto wins, and the turn ends with that text and no inference
   (`agent/turn_context.py` 849-895 and 1236, `agent/conversation_loop.py`
   1611-1618, `agent/turn_finalizer.py` 629; the vetoed turn is not failed and
   makes 0 API calls). The scheduler delivers the text as the job's reply
   (`cron/scheduler.py` 2945-2946). A watcher poll with nothing new returns a
   sentence that starts with `[SILENT]`, which Hermes records as a successful
   run with no delivery (`gateway/response_filters.py`,
   `is_autonomous_silence_response`; `cron/scheduler.py` 3105-3110).
   - The hook knows a cron run by `ctx.current_cron_execution()`
     (`hermes_cli/plugins.py` 411-414, `cron/execution_identity.py` 51-54), a
     context variable bound at the cron fire and copied into the bounded hook
     worker (`hermes_cli/plugins_dispatch.py` 388 and 405). Outside such a run
     the hook returns nothing, so a chat turn is never a proactive run.
   - This meets scheduler rule 1 in substance: code decides whether anything
     changed, and a poll without a change makes no model call. It does so
     without a cron script, which M4 forbids. The wording of rule 1 is
     superseded by this point.
   - Every job is registered with an empty tool list, `enabled_toolsets: []`.
     Hermes keeps an explicit empty list on create and update
     (`cron/jobs.py` 1697-1703, 1761 and 1773) and gives such a job no toolset at all,
     with no MCP server merged in (`cron/scheduler.py` 465-487). The hook needs
     no tool. When the hook did not run (Hermes skipped it after its time
     limit, or the plugin is not loaded), the model that answers instead has no
     tool and reads no account data; its prompt asks for one fixed notice: "Morning
     briefing unavailable: ..." and "Evening recap unavailable: ...", both
     delivered, and a silent `[SILENT]` sentence for the watcher, which differs
     from the plugin's own no-change sentence. ADR 0061 point 11 puts this
     trade to the owner.
2. One job function, `run_job` in `a3_assistant/proactive.py`, serves the
   scheduled runs and the run-now runs. The trigger comes from the Hermes
   execution identity: no scheduled instant means `run_now` (a manual fire,
   `cron/jobs.py` 2751-2752), otherwise `schedule` (catch-up fires carry their
   instant, `cron/jobs.py` 3224). Run-now is the operator endpoint of ADR 0034
   item D8: it asks the Hermes API server to run the named job
   (`POST /api/jobs/{id}/run`, then `trigger_job` and the next scheduler
   tick), so the run takes the same path, the same hook, the same function and
   the same delivery target as a scheduled run. It is never a chat prompt.
   - The log field and activity field `operator_path` is `api_jobs_run` for a
     run that Hermes `trigger_job` queued for the next tick (source `builtin`,
     no scheduled instant). The operator endpoint and `hermes cron run` both
     start a run this way, so the evidence joins each such run to the
     operator's own `run_now` log line by job and time. `direct` is a run that
     Hermes started outside the tick. It is empty for a scheduled run.
3. Jobs. The three names are fixed (ADR 0050 point 14). Schedules: the
   briefing at `A3_BRIEFING_TIME` (08:00) and the recap at `A3_RECAP_TIME`
   (18:00), both with a 120-minute grace; the watcher every 5 minutes. Each
   job carries the time zone explicitly and has `catch_up` on and no tools
   (point 1). The delivery target is the owner's Telegram chat when
   `A3_OWNER_TELEGRAM_CHAT_ID` is set, else the Telegram home channel. The
   Hermes baseline sets the top-level `timezone` key, `cron.wrap_response:
   false` (the delivered text equals the ledger text;
   `cron/scheduler_delivery.py` 1818-1838) and `plugins.hook_callback_timeout:
   30` (point 14); the isolation check reports a baseline without them.
   Registration stays idempotent, and `python -m a3_state register
   --print-run-now-env` prints the `A3_RUN_NOW_JOBS=` line that the operator
   endpoint reads.
4. Exactly once, with the M5 marker service. Before rendering, the job claims
   a marker for its delivery slot: the daily slot of the briefing or recap,
   `run-now|<execution id>` for a run-now run, and `alert|<kind>|<event key>`
   for each watcher item, except that the two lead alerts of an event (meeting
   and catch-up) share `alert|lead|<event key>`, because which of the two a
   poll gives depends only on the watcher state; the record keeps the kind. The
   order is claim, render, deliveries-ledger record, confirm `done`, return the
   text. `done` means handed to Hermes delivery.
   - A claim found without `done` means an earlier attempt died before the
     hand-off. The slot is delivered again once, starting with "(Catch-up) ",
     and the record names the record of the dead attempt (`supersedes`). An
     alert is caught up by the next watcher poll. A briefing or recap is caught
     up by the watcher's sweep of missed daily slots, because Hermes never runs
     such an occurrence again: its tick saves the move to the next occurrence
     before the run (`cron/scheduler_tick.py` 62-67, `cron/jobs.py` 2781-2789),
     and its recovery marks an abandoned run unknown without a retry
     (`cron/scheduler.py` 4298, `cron/executions.py` 490). The sweep acts on a slot 3 minutes to 12
     hours past, whose claim an earlier poll saw without `done` at least 2
     minutes before (notes in `daily-sweep.json`, read with the marker
     service's read-only `peek`), and whose run Hermes did not complete. Every
     catch-up of a daily slot first claims `catch-up|<job>|<slot>` without
     redelivery, so a later run of the job and the sweep never both deliver.
   - A run-now that Hermes lets take the place of a due, unclaimed occurrence
     (within 120 minutes of today's slot) also claims and confirms that day's
     slot, and its log line names the slot (`takenSlot`).
   - This replaces the M5 behaviour for a death before the hand-off (rows 15
     and 99; offline: briefing kill-and-restore trials, watcher trials and
     sweep tests, all with the real M5 marker service). A death after the
     `done` marker and before Hermes delivers still loses that delivery (at
     most once, ADR 0050); rows 15 and 99 stay partly open for that window
     until the owner accepts it (ADR 0061 point 4).
   - With no reachable marker daemon the job delivers once and flags the
     record `deliver_degraded` (ADR 0050 point 11).
   - Delivery outcomes are read later from the Hermes `cron/deliveries.db` and
     `cron/executions.db` (read only) and appended to the ledger, under a lock
     so that two overlapping runs write one outcome per record. The execution
     ledger's `failed` counts only when the delivery queue was read and holds
     neither a row nor a tombstone for that run (Hermes writes `failed` there
     for a send it fenced as unknown, `cron/delivery_outcome.py` 22-25); an
     unreadable queue leaves the record pending. Only an explicit `failed`
     outcome is resent, at most 3 times per record, counted from the ledger,
     only on the local day of the first try, starting with "(Resent, first
     try HH:MM) "; a resent lead alert has its "(in N min)" computed again, and
     a meeting or catch-up alert is not resent once its meeting began more
     than 1 hour ago. An unknown outcome is not resent: a delivery may have
     happened, and at most once is preferred to at least once.
5. Ledgers under `$HERMES_HOME/plugin-data/a3_assistant/` (in the M5 snapshot
   set). Two append-only streams of JSON lines, one file per local day, with
   private file modes, an advisory lock, no symbolic link followed, and every
   field checked again on read.
   - Deliveries: every briefing, recap, alert and new-event record, with the
     delivered text (redacted), trigger, trigger time, marker, catch-up flag,
     `shown` (false for an item the message only counts to stay within 1,500
     characters) and `supersedes`; new-event records carry `channel` and
     `text` too. Delivery outcomes are later records that refer to them; new
     events get the outcome of the watcher message that listed them, and are
     never resent.
   - Activity: one record per user turn (channel, a short label built from tool
     categories, tools, route, outcome) and per job run (source `cron`,
     trigger, operator path), plus drafts created and approvals requested. It
     holds no message text (ADR 0009).
   - Tools: `alert_ledger` and `briefing_history` return stored delivered text
     and are tainting; `activity_ledger` returns labels and counts only. The
     readers skip a record that a catch-up replaced.
6. Watcher rules. State holds keys, times and counters only, never external
   text, and is saved through a temporary file, a full write, `fsync` and an
   atomic rename, after the confirms. A meeting alert opens 30 minutes before
   the start (`A3_WATCHER_LEAD_MINUTES`) and stays open while the meeting
   lasts, so an outage or a skipped slot delays an alert and never drops it. An
   event created inside the window gets a catch-up alert; any new event gets a
   "new event detected" record. Urgent mail and unanswered time-sensitive mail
   (older than `A3_WATCHER_UNANSWERED_HOURS`, 4) alert once per message;
   deadline-radar items alert once per item and local date. Three failed reads
   of one part give one notice per outage. The first start alerts on what it
   finds instead of silently taking it as known. A meeting alert carries
   context when it exists (a related message by the shared-word rule of
   `mail_match`, a person of the profile, a conflict) and offers meeting
   preparation.
7. Briefing: today's events and the free blocks of 30 minutes or more inside
   working hours (a briefing made later in the day offers only what is left,
   from the next quarter hour, and the header names the next event; after
   working hours it says none is left), the forecast for `A3_DEFAULT_LOCATION`
   with wind above 30 km/h (the profile town is invented), up to 5 unread or
   starred messages with one-line summaries and a "+N more" line (a message
   from an earlier day shows its age, and a relative word such as "today" in an
   old subject no longer makes it urgent), deadlines from the deadline-radar
   skill (on by default) and news (off by default; a headline without a source
   ends with "(source unknown)"). A failed source is named in place. At most
   1,500 characters.
8. Recap: built from the ledgers: requests by channel, tasks by label, held
   or failed turns, drafts pending in the mailbox and send approvals pending in
   the broker's state, briefings and alerts delivered, background checks
   counted apart and never as user actions, and tomorrow's early meetings and
   deadlines. A scheduled recap covers the local day of its scheduled instant,
   also when Hermes starts it after midnight. A ledger that cannot be read is
   named, never shown as an empty day.
   - The send approvals are counted through `send_tools.pending_count`, which
     calls the broker's existing read-only `send.pending` listing (the one the
     owner's `/approve-send` shows) and only counts its rows. The plugin entry
     point passes it to the proactive hooks, so `proactive.py` never names the
     send module. A failed read is shown as "send approvals not available - the
     list of send approvals could not be read (<reason>)".
9. Calendar intelligence tools: `calendar_conflicts`, `calendar_suggest_slot`
   (the profile's working hours, the weekday deep-work block, no calls or
   meetings before 10:00 or on Friday afternoons) and `meeting_prep`.
10. Synthetic seeds for the test mailbox and calendar are written in
    `deploy/seeds/` and checked by `tests/test_seeds.py` and the
    synthetic-data scan (rows 28 and 56). Planting them in the accounts is a
    live step of M8.
11. `scripts/m6_cron_check.py` runs the jobs on the pinned Hermes in a
    throwaway home, loopback only and sandboxed, with a dummy model that
    counts requests and a fake Google service behind the real broker. It shows
    the hook path on Hermes itself: model requests per run, triggers, the
    shared job function, three consecutive change polls, the silent poll, the
    run-now latency, registration idempotence on the real store, the jobs'
    empty tool lists, and a probe job outside the three names whose model
    request carries no tool.
12. `tests/test_no_sleep_polling.py` scans the code for sleep-based polling.
    The proactive code has no finding and no exemption. Waiting loops of the
    infrastructure are listed in a printed table, each with its reason and
    exact call count; the reading of T-PRO-06 behind that table is a proposal
    in ADR 0061.
13. Delivered text is plain text for Telegram. Every external field (mail,
    events, deadlines, news, forecast, failure reasons) is redacted with the
    guard's secret list right after the reads, so that a cut cannot split a
    secret, and the finished text is redacted again. `telegram_plain` then
    neutralizes what the pinned Telegram formatter acts on
    (`plugins/platforms/telegram/adapter.py` 5636-5735 and 1331-1347): it
    breaks link openings `](` and `[[`, collapses runs of `|`, `~` and `$`,
    turns a backtick into an apostrophe and an asterisk into the look-alike
    asterisk operator U+2217 (built with `chr(0x2217)`), and writes `MEDIA:` as
    `MEDIA :`, so external text can make no link, spoiler, rich block or
    attachment (`gateway/platforms/base.py` 1220-1225). A text that Hermes
    would read as a silence marker gets the closing line "(end of message)".
14. Time budget. Hermes abandons a `pre_llm_call` hook after
    `plugins.hook_callback_timeout` seconds (default 30;
    `hermes_cli/plugins_dispatch.py` 42-46, 183-184 and 421-433) and the turn
    then goes to a model without the hook's answer. A run therefore keeps to a
    budget of 24 s inside the hook: the upstream reads run in parallel for at
    most 14 s, and each marker request takes at most 6 s and never more than
    what is left. A run that overruns its budget confirms no marker and saves
    no watcher state, so its items come again as catch-ups.
15. Changes outside the new modules, each made for M6 and tested:
    - Allow-list additions in `tests/security/test_only_send_path.py`, each
      with its reason and no rule removed: `SEND_MODULE_USERS` of the plugin
      entry gains `pending_count` (outside `REACHING_NAMES`, with a test that
      it reaches no send function); the marker `op` writer
      `a3_assistant/proactive.py: _Run.peek` (the read-only `peek` of the
      marker protocol); `NOT_HOSTS` gains the file names `deliveries.db`,
      `executions.db`, `watcher-state.json` and `daily-sweep.json`;
      `CAPABLE_MODULES` gains `fcntl` for the ledgers and `sqlite3` (read-only
      URI) for the outcome reads; the developer tool `scripts/m6_cron_check.py`
      gets its exemption rows; `REVIEWED_REACH_SINCE` makes the check that a
      reviewed reach of `pathlib.Path` still happens apply from Python 3.14,
      where the library makes it (a reach on any version must still be
      reviewed).
    - `tests/test_no_sleep_polling.py` lists the waiting call of
      `scripts/m6_cron_check.py` with its reason.
    - `common.int_arg` refuses `Infinity` and `NaN` with the code
      `bad_argument` instead of an internal error.
    - The deadline tools give the skill the assistant's clock in
      `A3_TIMEZONE`, the clock the jobs use; `DEADLINE_RADAR_NOW` still fixes
      it.
    - The weather tool also asks for the daily maximum wind in km/h.
    - `isolation.py` reports a baseline without the keys of point 3.
    - Test doubles: the security harness gives its fake Hermes its own
      `A3_PROACTIVE_DATA_DIR`, so the activity hooks write nothing into a real
      home; the fake context of `tests/test_send_tools.py` keeps the first
      callback per hook name (the guard's), since the proactive hooks are now
      registered after it.

## Alternatives

- Let the model write each delivery from tool results, the Hermes default.
  Rejected: a model call on every poll (T-PRO-06), untrusted mail read by a
  model in an unattended run, text that cannot be tested offline, and the
  latency of the local model.
- Keep the tools of the `cron` platform for the jobs, so that a model could
  write the briefing itself when the hook did not run. Rejected for the
  fallback: the model would read untrusted mail in an unattended run, its text
  would not be in the ledger and would bypass the markers. Put to the owner in
  ADR 0061 point 11.
- A delivered notice from the watcher's fallback. Rejected: one notice every 5
  minutes.
- Gate the watcher with a Hermes cron script. Rejected: M4 approves no cron
  script, and a script runs outside the plugin guard.
- A separate scheduler process or a sleep loop. Rejected by T-PRO-06 and the
  plan.
- Confirm `done` only after Hermes reports the delivery. Rejected for the
  main path: the hook returns before the delivery happens, and a second run to
  confirm it would risk duplicates. The Hermes delivery records are used for
  reconciliation and the sweep only.
- Rely on the job's own next run for a daily catch-up. Rejected: Hermes never
  runs a claimed occurrence again (point 4).

## Consequences

- Grading risk: the deliveries read as structured text, not model prose, and a
  grader could call that template output (PRO-05; ADR 0061 point 10). The
  content is computed from the live account data and changes with it; the
  README explains the choice (cost, injection, testable text). Proactive runs
  make no model call, so the routing proxy writes no `cron` line for them; the
  per-run trigger evidence is the plugin's JSON log line and the activity
  record, and the plan's router `trigger` field stays unbuilt (ADR 0061).
  Run-now waits for the next scheduler tick, up to about 60 s plus the run
  (measured offline: 3.8 s and 60.3 s), inside the 120 s of T-PRO-07 but
  tight for the video steps (T-VID-01). If the hook does not run, the owner
  gets a fixed "unavailable" notice instead of a briefing or recap. The
  deployed clauses stay open until M8.
- Technical risk: the design depends on Hermes internals pinned at v0.22.7
  (the block action of `pre_llm_call`, the cron execution identity, the hook
  time limit, the per-job tool list, the cron databases); the real-Hermes
  check must be run again after any Hermes change. A crash after `done` and
  before Hermes delivers loses that delivery; the outcome then reads as
  unknown and is not resent. The sweep can still deliver twice in narrow
  cases: a confirm that failed after Hermes delivered together with a lost
  ledger record, Hermes delivering and dying before it marks the run
  completed, or a run-now that took the slot dying between its two confirms;
  it does nothing while the marker daemon is down. Resends stop at local
  midnight, so a recap that fails at 23:55 is not resent. Hermes resolves the
  model provider before the hook runs, so a provider that cannot be resolved
  fails the cron run before the plugin answers (an M7 check). The deployment
  must set `HERMES_HOME`, put `src` on the gateway's `PYTHONPATH` and share
  `A3_STATE_RUNTIME_DIR` with the state sync daemon, or every run is degraded.
  Every poll writes a `job_run` record, so the plugin data changes every 5
  minutes and the state sync uploads a snapshot as often (ADR 0050). U+2217
  has not been seen in a real Telegram client (M8).
