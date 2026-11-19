# Feature Matrix and Proactive Evidence

This directory is deliverable 8 of SUBMISSION_CHECKLIST Section 2. It serves the
checks T-PRO-09 and T-ROUTE-08 of `planning/TEST_PLAN.md` and the requirements
PRO-01, PRO-08, PRO-30 and PRO-37 of `planning/REQUIREMENTS.md`.

All six advanced features of handout Section 2.4 are claimed (ADR 0009; PRO-37).
The floor is four (PRO-01, PRO-08).

Every fact below comes from a stored record, and each one names its file. "The
window" is the 48-hour run from 2026-11-15T09:20:57Z to 2026-11-17T09:25:05Z
(see `../deployment-evidence/README.md`). The excerpt files hold metadata only:
timestamps, kinds, counts, outcomes, tool names and model names. The window
export keeps no message text, so no briefing, recap, alert or reply text appears
here. Where a record is missing, the text says so. A carried or partly
met clause is not a pass.

## Matrix

| # | Feature (handout Section 2.4) | Claimed status | Code | Evidence file |
| --- | --- | --- | --- | --- |
| 1 | Morning briefing | Implemented; runs on a schedule | `a3_assistant/briefing.py` (`render_briefing`); `a3_assistant/proactive.py` (`run_job` and the `pre_llm_call` hook); `src/a3_state/registration.py` (job `a3-briefing`) | `briefing.json` |
| 2 | End-of-day recap | Implemented; runs on a schedule | `a3_assistant/recap.py` (`render_recap`); `a3_assistant/activity.py` (activity ledger); `a3_assistant/proactive.py`; `src/a3_state/registration.py` (job `a3-recap`) | `recap.json` |
| 3 | Proactive alerts | Implemented; cron-invoked polling every 5 minutes | `a3_assistant/watcher.py` (`poll`, `render_alert_message`); `a3_assistant/proactive.py`; `a3_assistant/ledger.py`; `a3_assistant/ledger_tools.py` (`alert_ledger`); `src/a3_state/registration.py` (job `a3-watcher`) | `alerts.json` |
| 4 | Email integration | Implemented; on request, with proactive flags | `a3_assistant/email_tools.py` (`email_list_unread`, `email_read`, `email_create_draft`, `is_urgent`); `a3_assistant/send_tools.py` (the gated send); `src/a3_broker/`; `a3_assistant/watcher.py` (urgent and unanswered mail alerts); `a3_assistant/briefing.py` (mail section) | `email.json` |
| 5 | Calendar intelligence | Implemented; on request, and as meeting context in alerts | `a3_assistant/calendar_intel.py` (`calendar_conflicts`, `calendar_suggest_slot`, `meeting_prep`, `meeting_context`) | `calendar-intelligence.json` |
| 6 | Personal knowledge base | Implemented; on request | the Hermes `memory` tool (`memories/USER.md`, `memories/MEMORY.md`); `a3_memory/hooks.py` and `a3_memory/sources.py` (`memory_sources`); `profile/`; `src/a3_state/policy.py` (memory files in the snapshot set) | `knowledge-base.json` |

Each feature file holds `trigger` (what started the work), `execution` (what
ran in the window), `checks` (the matching rows of
`planning/evidence/m6-acceptance-20261115.json`, where they exist) and
`sources` (`path` and `sha256` of every input).

## 1. Morning briefing (PRO-09 to PRO-15)

- Trigger: the Hermes cron job `a3-briefing`, `0 8 * * *` in
  `America/Los_Angeles` (reconciliation rule `jobs`, `definitions`). It was
  registered at all 17 boots of the window. Both runs have source `cron`,
  trigger `schedule` and no operator path. The `claim` and `done` marker objects
  exist for both slots (`briefing.json`).
- Execution: 2 runs, both delivered, at 2026-11-15T16:00:14Z and
  2026-11-16T16:00:15Z (08:00 PST). The delivery records say delivered at
  16:00:17Z and 16:00:18Z on Telegram. The reconciliation counts 2 expected, 2
  delivered, 0 missed and 0 duplicates.
- Checks: T-PRO-01 passes offline. T-PRO-06 and T-PRO-07 pass their offline
  parts (`planning/evidence/m6-acceptance-20261115.json`); their deployed
  parts are under "Limits" of "Proactive features" in the README. The
  window's jobs rule passes (T-MEM-10).
- T-PRO-08, partly: the stored 08:00 PST briefing of 2026-11-17 (returned by
  `briefing_history` in grader task GT-26) lists the same calendar events and
  unread mail that the agent read live in GT-20, and reports the weather as
  unavailable at that moment; 1 sampled delivery, not 3 (`planning/evidence/m8-grader-tasks-20261117.json`).

## 2. End-of-day recap (PRO-16 to PRO-18)

- Trigger: the cron job `a3-recap`, `0 18 * * *` in `America/Los_Angeles`,
  registered at all 17 boots. Both runs have source `cron` and trigger
  `schedule`. The marker objects exist for both slots (`recap.json`).
- Execution: 2 runs, both delivered, at 2026-11-16T02:00:12Z and
  2026-11-17T02:00:21Z (18:00 PST on 2026-11-15 and 2026-11-16). The delivery
  records say delivered at 02:00:13Z and 02:00:22Z. The reconciliation counts 2
  expected, 2 delivered, 0 missed and 0 duplicates.
- Checks: T-PRO-02 passes offline. T-PRO-06 and T-PRO-07 pass their offline
  parts only.
- T-PRO-08 for the recap: no delivered recap was compared with the account data.

## 3. Proactive alerts (PRO-22, PRO-23, PRO-27 to PRO-29, PRO-33 to PRO-35)

- Trigger: the cron job `a3-watcher`, `*/5 * * * *` in `America/Los_Angeles`.
  The handout counts polling invoked by a cron job as event driven (ADR 0009
  states the claim and the interval). All 577 runs have source `cron`, trigger
  `schedule` and no operator path (`alerts.json`).
- Execution: 565 silent runs and 12 delivered runs. They delivered 6 meeting
  alerts (2026-11-16 at 01:00, 19:30, 20:30, 21:30 and 22:00 UTC, and
  2026-11-17 at 00:00 UTC) and 8 new-event notices in 6 runs (2026-11-16 at
  07:00, 09:45, 09:50, 09:55, 10:00 and 16:00 UTC). Each delivered run has one
  delivery record. The reconciliation found 0 missed slots and 0 duplicates.
- Matched by time only, because the ledger keeps a hashed event key and no
  title: the alerts at 19:30Z, 20:30Z, 21:30Z and 22:00Z on 2026-11-16 and at
  00:00Z on 2026-11-17 come 30 minutes before a test-calendar call at 12:00 PST
  and four seeded events at 13:00, 14:00, 14:30 and 16:30 PST on 2026-11-16, as
  listed in `planning/evidence/m9-window-calendar-seeds-20261116.json`.
- Checks: T-PRO-03 passes offline. T-PRO-06 and T-PRO-10 pass their offline
  parts; their deployed parts are under "Limits" of "Proactive features" in
  the README.
- GT-01, an alert for a meeting a grader plants, was not run
  (`planning/evidence/m8-grader-tasks-20261117.json`); the demo video shows a
  watcher alert for a meeting created before the recording.
- No mail alert fired in the window (see feature 4).

## 4. Email integration (PRO-19 to PRO-21)

- On request: 7 user turns, 6 through the web UI and 1 through Telegram, from
  2026-11-15T19:28:43Z to 2026-11-17T07:17:03Z. They used `email_list_unread`
  (7 turns) and `email_read` (2 turns). All 7 ended `ok` (`email.json`, from the
  activity ledger).
- Drafts: no turn in the window used `email_create_draft`. On the laptop, on
  2026-11-14, one draft was created through the tool; after 10 minutes it still
  carried only the DRAFT label and the Sent listing was unchanged
  (`planning/evidence/m4-google-live-run-adr-0035-rows-20261114.json`, rows 50
  and 123). That run was on the laptop, not on the deployed instance.
- Proactive: the briefing has a mail section, whose text is not kept. The
  watcher's urgent and unanswered mail alerts did not fire in the window: all 6
  alerts were meeting alerts. The synthetic mail seeds were not planted; they
  need the owner's second test sender
  (`planning/evidence/m9-window-calendar-seeds-20261116.json`).
- Checks: the mail rules of T-PRO-03 pass offline. T-SEC-12 (row 50) and
  T-SEC-18 (row 123) pass on the laptop.
- T-PRO-05 on the deployed agent was not run as written: the mail seeds were
  not planted because no second test sender exists (ADR 0082 point 4). GT-20
  summarized the unread mail with the laptop on and off and flagged two planted
  test mails as instructions treated as data (`planning/evidence/m8-grader-tasks-20261117.json`).

## 5. Calendar intelligence (PRO-24 to PRO-26)

- On request: 6 user turns, 5 through the web UI and 1 through Telegram, from
  2026-11-16T08:08:26Z to 2026-11-17T02:12:32Z. They used
  `calendar_conflicts` (3 turns), `calendar_suggest_slot` (1) and
  `meeting_prep` (2). All 6 ended `ok` (`calendar-intelligence.json`).
- Proactive: the 6 meeting alerts of feature 3 are built to carry meeting
  context and a preparation offer (T-PRO-03, offline). Their text is not kept,
  so the context is not shown here.
- Seeds: 7 of 7 seed events exist; 2026-11-16 had 4 seeded events with one
  intended conflict (`planning/evidence/m9-window-calendar-seeds-20261116.json`).
- Checks: T-PRO-04 passes its offline part.
- T-PRO-04 on the deployed agent, partly: GT-20 suggested a free focus block
  with `calendar_suggest_slot`, and GT-06 correctly found no free 60-minute
  slot on a fully blocked day and created nothing; the conflict task GT-12
  waits for the owner (`planning/evidence/m8-grader-tasks-20261117.json`).

## 6. Personal knowledge base (MEM-11, MEM-12)

- On request: 5 user turns, 3 through Telegram and 2 through the web UI, from
  2026-11-16T23:00:13Z to 2026-11-17T07:17:14Z. They used `memory` (2 turns),
  `memory_sources` (3) and `session_search` (1). One `memory` turn ended
  `held`, which means a hook refused a tool call of that turn
  (`a3_assistant/activity.py`); the next `memory` turn, 21 s later, ended `ok`
  (`knowledge-base.json`).
- Before the window, on the deployed instance: a synthetic fact taught at
  2026-11-15T08:28:35Z was in snapshot `20261115T082854Z-0f1501`
  (`memories/USER.md`) and was recalled in a new conversation at 09:07:17Z on
  boot `16a9f10ca9b8`, after two redeploys
  (`planning/evidence/m7-deployed-checks-20261115.json`).
- Checks: T-MEM-07 meets its offline part. Its startup-log parts passed on the
  deployed instance at M7. Its deployed recall parts were not run and are
  carried to M8 (`planning/evidence/m5-open-clauses-20261113.json`,
  `planning/evidence/m7-acceptance-20261115.json`).
- T-MEM-06, partly: a stated preference was honored in a new conversation in
  both laptop states and removed afterwards (GT-22, `planning/evidence/m8-grader-tasks-20261117.json`); a
  taught fact was recalled after instance restarts (`planning/evidence/m8-drills-20261118.json`,
  recall_after_restart); a preference across a restart was not run.

## T-PRO-09 status

- Code: 6 of 6 features have code (matrix above).
- A passing check: the briefing (T-PRO-01), the recap (T-PRO-02) and the alerts
  (T-PRO-03) pass offline, and all three ran on schedule in the window.
  Calendar intelligence passes the offline part of T-PRO-04 only. Email
  integration has no T-PRO-05 result; its offline mail rules and the laptop
  draft rows pass. The knowledge base has no T-MEM-06 result.
- Trigger and execution in the window: 3 features by schedule (briefing,
  recap, alerts) and 3 by user request (email, calendar intelligence,
  knowledge base).
- The rate-limit transcript with its routing log lines is not stored (next
  section).
- T-PRO-09 is therefore not passed. The open items are the partly met and not
  run lines of this file (ADR 0100).

## Rate-limit simulation (T-ROUTE-08; ROUTE-27, ROUTE-28)

- The switch makes the routing proxy treat the cloud as rate limited without
  calling it. Cloud-bound work goes to local Gemma with reason
  `rate_limit_simulated`, and 0 cloud calls are made while it is on. Both
  transitions are logged as `state_change` lines with event `simulate_429`. The
  commands are in the README, "Rate-limit simulation switch":
  `POST /admin/simulate-429` on the proxy, or `A3_SIMULATE_429`, or
  `A3_SIMULATE_429_FLAG_FILE`.
- Stored laptop evidence (`rate-limit-simulation.json`, from
  `planning/evidence/m2-router-live-test-20261111.json`, captured
  2026-11-11T13:38:41Z): a live run on the laptop with the real Hermes v0.22.7,
  the real Ollama and the real ChatGPT backend.
  - Turn 4, while the flag file existed: target `local`, reason
    `rate_limit_simulated`, cloud-bound rule `reasoning_heavy`, 0 cloud calls,
    3684 ms.
  - Turn 5, after the flag file was removed: target `cloud`, reason
    `tool_task`, model `gpt-5.6-sol`, 2 model calls in the turn.
  - That record keeps these routing fields only. It holds no transcript and no
    raw routing log line.
- Offline checks: switch on, switch off, both transitions logged, and 0 real
  quota used are met
  (`planning/evidence/m1-m3-exit-check-reconciliation-20261112.json`). The
  README commands are met (`planning/evidence/m1-m3-open-clauses-v2-20261113.json`;
  `tests/router/test_readme.py`). The repeat on the deployed instance was moved
  to M8.
- The deployed instance exposes no external rate-limit switch. The proxy's
  admin endpoint listens on `127.0.0.1:8791` inside the container and answers
  loopback callers only (README, "The admin gate"). The web UI forwards only
  `/v1/*` and `POST /operator/run-now` (`src/a3_web/server.py`), and the
  supervisor sets neither `A3_SIMULATE_429` nor `A3_SIMULATE_429_FLAG_FILE`.
  Adding a path would change the image. That is a production change, and the
  agent must stay unchanged until regrades close (AGENTS.md). A deployed
  demonstration is therefore not available: the deployed part of T-ROUTE-08 and
  grader task GT-24 are not met.
- The window shows that no simulation ran: among 235 routing lines and 17 state
  changes there is no line with reason `rate_limit_simulated` and no
  `simulate_429` state change. Local Gemma (`gemma4-a3:e2b-mlx`) answered 3
  requests (1 `privacy_sensitive`, 2 `simple_task`); the cloud took the other
  54 route decisions (`rate-limit-simulation.json`).
- A new laptop-router demonstration transcript was not made after the window;
  the stored laptop run above is the evidence (ADR 0100 item 2).

## How the files were produced

`scripts/m10_evidence_excerpts.py` wrote every file here except this README,
in the same run as `../deployment-evidence/`:

```sh
python3 scripts/m10_evidence_excerpts.py --export .artifacts/m9/export-<stamp> --project-number <number>
```

`../deployment-evidence/README.md` explains its checks and refusals. The inputs
are the window export (`logs-job-run`, `ledger-deliveries`, `ledger-activity`,
`bucket-markers`, `logs-lifecycle`, `logs-routing`, `logs-state-change`), the
reconciliation record, and the stored records named in each section above.

| File | What it holds |
| --- | --- |
| `briefing.json` | Job definition and registrations, both briefing runs, their delivery records and markers, the reconciliation counts, the offline check rows |
| `recap.json` | The same for the recap |
| `alerts.json` | Watcher definition, run counts, every delivered run with the first and the last silent run, every alert and new-event record with its delivery record |
| `email.json` | The mail turns of the window, the alert kinds of the window, the laptop draft rows, the mail-seed status |
| `calendar-intelligence.json` | The calendar-intelligence turns of the window, the meeting alert records, the seed result |
| `knowledge-base.json` | The memory turns of the window, the recall before the window, the T-MEM-07 rows |
| `rate-limit-simulation.json` | The laptop live run, the T-ROUTE-08 check rows, and the routing counts of the window |
