# ADR 0076: Relayed Owner Decisions, State of the Window Plan, Fixed Normal-Use Script, First CI Run, Record Corrections

- Captured at (UTC): 2026-11-15T10:08:14Z (clock).
- Status: accepted. Point 1 is the owner's decision in words
  (`planning/prompts/2026-11-15T100211Z-owner-fork-carries-6-hour-gate-and-approves-window-plan.md`,
  message 1). Points 2 to 6 are agent proposals adopted under the owner's
  general approvals (ADR 0072; the prompt record of 2026-11-15T08:58:14Z) and
  under message 3 of the relayed record, which sent the fork's plan to this
  session.
- Relevant milestones: M7, M8, M9.
- Source: the prompt record above; ADRs 0074 and 0075; the first CI run on
  the M7 code (runs 43701375825 and 43701401075 on 9f12538).
- Decision ID: ADR-0076. Adds to ADR 0075; changes no pass criterion.

## Context

Three owner messages typed in a forked session between 08:32Z and 08:39Z,
with the fork's plan for starting the window, reached this session at about
10:00Z. The window had started at 09:20:57Z on the frozen candidate, so part
of the plan had been done another way and part could no longer be done
without voiding the window. The first CI run on the M7 code failed two tests.
While recording these, the agent found that several M7 record times were
estimates, two of them later than the clock.

## Decision

1. Owner decision. The 6-hour CPU and memory parts of T-DEP-01 (M7 part)
   and the 6-hour run of T-REL-12 are carried to M8 and M9. This replaces the
   target of the T-DEP-01 CPU clause in ADR 0075 point 3 and in the
   acceptance record: carried to M8 and M9. The build has no CPU counter, so
   the CPU figure stays unmeasured unless a source outside the container gives
   it. The memory figure comes from the window's resources lines.
2. State of the relayed plan.
   - Step 1 (deploy the deadline-store image): superseded; the frozen image
     (built from ea440a9) contains that fix (bc74b55).
   - Step 2 (heartbeat): built as a log line and a create-only bucket object
     every 60 s (ADR 0074), so the fork's D3 (log line only, re-decide the
     bucket object) is not needed and is not adopted. The heartbeat carries
     the local-model status every 60 s. Its Google token age field is empty
     on this build (`googleTokenCreated` null), so the instance logs no
     token-age report. The broker logs every Google call (all HTTP 200 since
     the start), which shows the token works but not its age. How the daily
     token-age report of T-REL-08 (M9 part) is produced is left to M9; it is
     not a void condition.
   - Step 3 (T-REL-05 before the start): not done. The window started first,
     with the planned-restart gap limit set from one planned-restart sample
     (57.4 s + 120 s = 177 s). The two in-window planned restarts so far left
     gaps of 58 s and 116 s. T-REL-05 runs after the window. A stop and start
     takes longer than the in-container restart (M1: about 100 s), so its
     95th percentile plus 120 s is expected above 177 s; the limit in use is
     the stricter one.
   - Step 4 (freeze, normal-use script, probe, switch, start): done, except
     the fixed normal-use script, which is written now:
     `planning/evidence/m7-window-normal-use-script-20261115.md` (4 Telegram
     and 4 web UI turns per window day, every skill covered).
   - D1, D2 and D4 match ADRs 0074 and 0075 and the acceptance record. The
     owner reminders (Telegram messages each day; seeds planted before the
     08:00 Pacific briefing) are passed on in the hand-over.
3. First CI run on the M7 code (9f12538): 2 of 2990 tests failed.
   - The value-scan evidence copy named a secret role without the
     `csci599-a3-` prefix, which the attribution test reserves for
     instructor example identifiers. The copy now lists the full names and
     says it was edited after the run.
   - Fault cell F08 (PR run only; the push run passed it): on the slower
     runner the supervisor polled after its 20-s start grace, while the fake
     gateway's detail was not readable yet. It logged a transient Telegram
     "unknown" line before the "degraded" line, and the test counted both.
     The test now counts the line with the injected failure state; a
     repeated or flapping failure still shows twice. Product observation:
     the real gateway needs 60 to 80 s to be ready, so each boot on the
     instance logs one transient Telegram "unknown" line before "ok". The
     grace is in the image and is not changed during the window.
4. Record times. ADR 0073 states a capture time later than its first commit;
   ADR 0075 and the acceptance record state times later than the clock when
   they were written. The other round-minute times of M7 are approximations.
   `planning/evidence/m7-record-time-corrections-20261115.json` gives the
   true bounds from commit and event times and supersedes those fields. The
   hashed records stay unchanged. From now on every capture time is read
   from the clock.
5. The input-handling defects of `deploy/owner-secrets.sh` that the owner met
   while running it (answers kept with typed spaces, `hermes` not found
   without `--hermes`, `~` not expanded in typed paths) are fixed after the
   M7 merge, on a separate branch. The script does not enter the image, and
   all nine secrets already have an enabled version.
6. M7 is marked complete after CI passes on a pull-request head that holds
   the two test fixes, as ADR 0075 point 1 says.

## Alternatives

- Stop the window, run T-REL-05 and start again: not chosen. It costs a new
  48 hours and goes against the owner's rule that the window must not need a
  re-run.
- Lengthen the supervisor's start grace so the transient line disappears:
  not chosen. It changes the image and voids the window.

## Consequences

- Grading risk: T-REL-05 and its 95th percentile come after the window, so
  the planned-restart gap limit rests on one sample (and two in-window
  restarts) until then. Each boot logs one transient Telegram "unknown" line.
  Several time fields are corrected by a later record rather than in place.
  The window has no Google token-age line from the instance.
- Technical risk: a planned restart slower than 177 s would void the window.
  The margin observed so far is 61 s or more.
- Cost: none.
