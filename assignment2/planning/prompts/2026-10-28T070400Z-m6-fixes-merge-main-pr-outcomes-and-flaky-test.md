# Coordinator Routing: Merge Main into a2/m6-fixes, Record the PR #31 and #32 Outcomes, Prove the Flaky-Test Fix (2026-10-28, about 06:45Z to 07:03Z)

- Captured at (UTC): the messages arrived between about 2026-10-28T06:45Z and 07:03Z;
  this record was written at the clock time logged in its event.
- Source: three messages from the coordinating Claude Code session.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: the M6 follow-up fixes (branch `a2/m6-fixes`).

## Messages

1. A time-dependent M4 test, found by session a2-m10:
   `tests/app/test_tavily_rate_limit.py::test_a_retry_after_that_does_not_fit_is_not_waited`
   (the HTTP-date case).
   - The cause: its parameter computes "now plus 5 minutes" at collection time. When
     the merged suite runs longer than 5 minutes (5.6 minutes on M10's merge), the
     date has passed, the retry fits, and the test fails. Run alone, it passes.
   - The fix: compute the date inside the test body. This is test-only and does not
     weaken the check.
   - Record it under the same ADR, and prove it by running the full suite with the
     clock past the window, or with an artificial delay.
   - Land it in the fix PR, because every later branch's full suite needs it.
2. ADR numbers: use 0090 to 0094 for `a2/m6-fixes`; M8 holds 0080 to 0089. The
   coordinator verifies the records-only head 4b26006 and handles its PR. Nothing
   more is committed to `a2/m6-state-acceptance`; all new work goes on `a2/m6-fixes`.
3. The M6 records follow-up is merged:
   - PR #32 merged at 2026-10-28T06:24:43Z as
     e0979618a989d85f6b528fad8d7b74ed87121cd4, a merge commit with
     `--match-head-commit 4b26006`. Its tree equals 4b26006.
   - Two comments were posted: this session's draft, with one correction (the quick
     security review was done by the coordinator), and the coordinator's own.
   - Local main is fast-forwarded to e097961.

   Before the fixes, `a2/m6-fixes` must:
   - merge origin/main (e097961) into the branch, with a merge commit;
   - record, as its first evidence, the PR #31 outcome (02d9a38, merged 05:49:21Z by
     the fork session; comment issuecomment-6461759303) and the PR #32 outcome, each
     confirmed with `gh` and `git`;
   - use ADR numbers 0090 to 0094.

## Effect and ordering, as done

- The flaky-test fix was already committed on this branch (cb9372e), and ADR 0090
  already lists it. The delayed-suite proof and an ADR 0090 revision (with a new
  snapshot) follow.
- The fixes were committed before these messages arrived (aeb37f8 to 3aef2e4). The
  merge of origin/main and the PR-outcome record therefore follow those commits
  rather than precede them; the record says so.
- ADR 0090's number is now confirmed.
