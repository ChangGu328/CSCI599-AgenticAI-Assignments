# ADR 0078: Plan for the Rest of the Assignment While the Window Runs

- Captured at (UTC): 2026-11-15T18:28:32Z (clock).
- Status: accepted as agent proposals adopted under the owner's general
  pre-approval of all operations and adoption of the agent's recommendations
  (`planning/prompts/2026-11-15T085814Z-owner-window-first-and-no-rerun.md`;
  `planning/prompts/2026-11-15T181721Z-owner-keep-window-and-finish-remaining-work.md`).
  The owner did not confirm the individual points and may veto any of them.
  Logging this plan grants no permission for owner-only actions.
- Relevant milestones: M8, M9, M10.
- Source: the owner instruction of 18:17:21Z; the window check
  (`planning/evidence/m7-window-check-20261115T1805Z.json`); TEST_PLAN
  Sections 13, 14 and 16; ADR 0081 (proposed, on the unmerged branch
  `a3/m8-deployed-acceptance`) questions Q11, Q14 and Q20; ADRs 0018 and 0074
  to 0077.
- Decision ID: ADR-0078. Changes no pass criterion.

## Context

The window runs on the frozen build from 2026-11-15T09:20:57Z until at least
2026-11-17T09:20:57Z. Any production change voids it, and the agent stays
unchanged until regrades close. The working due time is 2026-11-18T07:59Z
(ADR 0026: Pacific Time; 23:59 assumed), with one grace day. The M8 tools
exist on the unmerged branch `a3/m8-deployed-acceptance` (ADR 0080); the M8
owner questions (ADR 0081) are open. The window check found that the chat
platforms (Telegram, web UI) expose Hermes' `skill_manage` through the
toolset `skills`, and that no chat platform has the cron toolset.

## Decision

1. During the window (until its recorded end):
   - a. Normal use follows the fixed script
     (`planning/evidence/m7-window-normal-use-script-20261115.md`). Telegram
     turns: the owner. Web UI turns W1 to W8: the agent sends them through
     the public URL, the same path the web page uses, with the grader key
     held in memory only (as the M7 chat probe did), one conversation per
     window day, at least one minute apart. This amends only the "Who" of
     the web UI turns; the script file stays unchanged.
   - b. Seeds (T-PRO-13): the agent plants the calendar events of
     `deploy/seeds/calendar-events.json` through web UI chat turns, which is
     normal use. The synthetic mail of `deploy/seeds/messages.json` must come
     from a second dedicated test sender, which only the owner can create
     and use (ADR 0081 Q11 (a) and (c)).
   - c. Grader tasks run as grader use when they change nothing the window
     protects: every task except GT-08, which needs an operator restart and
     uses the next planned restart of the window instead (ADR 0081 Q20
     variant), and GT-24, whose rate-limit switch is an operator action and
     waits for the window end. A laptop-off run means Ollama quit on the
     laptop, logged as an offline period.
   - d. The M9 tooling (window end, export, reconciliation, incident list) is
     built and tested offline, and the M10 documents are drafted.
   - e. Nothing stops or updates the instance, changes a secret version or an
     IAM binding, sends a run-now, or flips any switch except the restart
     switch.
2. The sealed held-out suite (T-SUB-09) runs after the window, once with the
   laptop on and once with it off. Its content cannot be screened before the
   run, and a task that makes the agent create or edit a skill through
   `skill_manage` would change installed skill content.
3. The window end is read from the clock (`date -u`) at or after
   2026-11-17T09:20:57Z by the M9 tool, which refuses an earlier end, and the
   export starts within 60 minutes after the recorded end. A scheduled local
   run at about 09:25Z records the end and starts the export while the laptop
   is awake; if it cannot run, the first agent or owner action after that
   does, and the window simply ends later (Section 13 sets a minimum length,
   not a maximum).
4. Right after the export starts, the restart switch is paused (an allowed
   operation; ADR 0018: paused before the video and through grading and
   regrades).
5. After the window, in this order: the held-out runs; GT-24; the fault
   drills and restart drills with restore (ADR 0081 Q20 (b)), F07 as the
   Google renewal and the destructive drills last; the T-PRO-12 run-now
   triggers; the timed video dry run; the video (owner); the freeze record
   (image digest and instance description identical to the window start);
   the final rubric audit; the ZIP and release manifest; the upload (owner).
   A drill that finds a defect is disclosed; no fix is deployed.
6. The window check's findings are disclosed in the README known defects and
   the security audit, not fixed: `job_run` lines at severity ERROR, the
   ledger's route label for locally served turns, the hourly Telegram path
   re-walk, the transient Telegram "unknown" line at each boot, the
   Tailscale node state that is not snapshotted, and the missing CPU counter.

## Alternatives

- The owner also sends the web UI turns: kept as the fallback; the agent
  sending them removes one daily owner task.
- The held-out suite during the window: rejected (point 2).
- Ending the window by hand at exactly 48 hours, at night: replaced by
  point 3.

## Consequences

- Grading risk: the drill and held-out evidence comes after the window, so a
  defect found there cannot be fixed; GT-08 relies on a planned restart; the
  second cloud model is not built (ADR 0081 Q17), so F03, F04 and F06 fail as
  things stand and are disclosed; briefings and recaps stay thin until the
  mail seeds arrive.
- Technical risk: the post-window work (export, held-out runs, drills,
  video, ZIP) must fit in about 22 hours before the working due time; a
  failed restore of a destructive drill needs the owner at once; the
  scheduled end run needs the laptop awake.
- Cost: no new resource; model calls under the existing sign-ins and free
  tiers.
