# ADR 0062: Owner Accepts ADR 0061 and Pre-Approves the M6 Acceptance Steps

- Captured at (UTC): 2026-11-15T05:13:38Z
- Status: accepted; owner decision. Points 1 and 2 are the owner's words as
  translated; the list of kept checks in point 3 is the agent's reading of
  "the most necessary simple verification".
- Relevant milestone: M6.
- Source: [owner accepts ADR 0061 and pre-approves the M6 acceptance](../prompts/2026-11-15T051320Z-owner-accepts-adr-0061-and-pre-approves-m6-acceptance.md);
  [ADR 0061](0061-m6-readings-for-the-owner.md); [ADR 0060](0060-m6-proactive-design.md).
- Decision ID: D62.

## Context

ADR 0061 put twelve readings to the owner. The owner wants M6 accepted as soon
as possible, with only the most necessary verification.

## Decision

1. Every proposal of ADR 0061 is accepted as written:
   1. M6 judges T-PRO-04, T-PRO-06, T-PRO-07 and T-PRO-10 on their offline
      part; the deployed part of each stays an exit check of M8, unchanged.
   2. "0 sleep-loop polling constructs in our code" (T-PRO-06) is read for the
      proactive triggers; the infrastructure waiting loops stay in the printed
      table of `tests/test_no_sleep_polling.py`, each with its reason.
   3. T-SKILL-04's M6 clause is met by the deadline-radar skill's use in the
      briefing, the recap and the watcher.
   4. "Exactly once" is read as ADR 0061 point 4 states; the loss window
      between the `done` marker and the Hermes delivery is accepted as a limit
      of ADR 0050, so the carried M5 rows 15 and 99 are judged on a death
      before the hand-off.
   5. The run of `scripts/m6_cron_check.py` on the pinned Hermes scheduler
      counts as the run of 3 consecutive change polls owed by
      `IMPLEMENTATION_PLAN.md` section 3.6 for M6.
   6. A message that is both urgent and unanswered gets one alert.
   7. Run-now through the operator endpoint also resumes a paused job; the
      README says so.
   8. The router `trigger` field on `cron` lines is closed as not applicable;
      the trigger evidence is the plugin's log line and the activity record.
   9. Planting the seeds is a live step of M8 that needs the owner's approval
      at the time.
   10. The deliveries stay composed by code (PRO-05 risk accepted).
   11. When the hook does not run, the jobs have no tools and the model gives
       the fixed notice.
   12. The allow-list additions of ADR 0060 point 15 are confirmed, among them
       `pending_count` for the recap.
2. The owner pre-approves the M6 steps as the agent recommended: commits on
   `a3/m6-proactive`, the push of that branch only, a pull request, marking M6
   complete after CI passes on the pull-request head, and the merge with a
   merge commit after CI passes on the exact final head.
3. Verification is cut to what a merge or a mark needs and what alone tests a
   change on Hermes: the T-DOC-03 commands under the project interpreter, the
   `workflow.py` status and check, Gitleaks before the push, CI on the
   pull-request head, one run of the existing real-Hermes check on the final
   tree, and a read of the tool lists Hermes stored for the jobs. The second
   review round was stopped before it reported, and its half-made edit of
   `scripts/m6_cron_check.py` was replaced by the last complete version.

## Alternatives

- Finish the second review round, with verification and fixes of its findings
  (about two more hours). Not chosen by the owner: time.
- Mark M6 before CI has passed. Not chosen: T-DOC-03 asks for a passing CI run
  on the exact pull-request head.

## Consequences

- Grading risk: the round-1 fixes (the sweep of missed daily slots, the
  run-now slot take-over, `supersedes`, the approvals count, the redaction of
  every read, the free time from the next quarter hour) and the empty tool
  lists were not reviewed by a second agent; they rest on their regression
  tests, the unit suites and one real-Hermes run. The PRO-05 template risk and
  the fallback trade of ADR 0061 points 10 and 11 are accepted. The deployed
  clauses stay open until M8.
- Technical risk: a defect in those fixes would show first in the M8 drills on
  the deployed instance (restart, kill and restore, real Telegram delivery).
