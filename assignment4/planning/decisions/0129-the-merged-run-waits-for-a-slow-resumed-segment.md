# ADR 0129: The Merged Run Waits for a Slow Resumed Segment

- Captured at (UTC): 2026-12-05T21:55:48Z
- Status: accepted; a change to the check runner only, the row condition is unchanged.
- Milestone: M9 (check T-GATE-97, row T-HITL-13).
- Source: the first T-GATE-97 run on the merged build (commit 9b108a70, run
  m9-merged-t-hitl-13-20261205T211026Z, kept in
  planning/evidence/m9-t-gate-97-run-1-9b108a70-20261205/);
  [ADR 0125](0125-t-gate-97-on-the-merged-build-and-the-bank-details-question.md).

## Context

T-HITL-13 on the merged build failed one criterion: "a listed need resumes into
replan with an evidence-gap mismatch naming that need and its case line". The
mismatch was right (source evidence_gap, need goods_receipt, line 1, detected
by the controller), but the latest approval request still had plan version 1
when the runner read it.

The case's trace shows the replan did happen. Gate recorded more_evidence at
21:12:43, desk recorded the evidence-gap mismatch, the reviser chose recheck
and wrote plan version 2 at 21:12:44, and the case ran its whole plan again
with live model calls until after 21:12:49. The runner finished at 21:12:50.

deploy/m6_seam.wait_for ticks six times and then reads the predicate. Gate's
resume call stops waiting at RESUME_TIMEOUT_SECONDS (gate.app.post_within)
while desk's segment keeps running, and every tick in the meantime finds the
case busy and returns at once. The six ticks therefore ended within seconds,
before the new approval request existed. On the model double each segment
ends within a tick, which is why M6 and M8 never saw this.

## Decision

- m6_seam.Stack gets settle_seconds, 0 by default. After its rounds,
  wait_for keeps ticking every two seconds while settle_seconds since its
  start last, and stops as soon as the predicate holds.
- deploy/m9_merged.py sets settle_seconds to 240 on the stack of its HITL
  rows. A whole plan of the live models took up to about 60 seconds in the M7
  and M8 records.
- No criterion changes: T-HITL-13 still requires the new request's plan
  version to be the old one plus 1. tests/test_app_m9_merged.py
  (SettleTest) covers the longer wait, its end and the six ticks of the
  double stack.
- The first run stays in the evidence with its failed row. The rerun of all
  seven rows of T-GATE-97 is on the commit that holds this change and
  ADR 0130.

## Alternatives

- Read the plan version from cases.plans instead of the new approval
  request: changes what the criterion observes. The request is what gate
  shows the controller.
- Raise rounds to a large count: a tick that finds the case busy returns
  in milliseconds, so the count would still not bound the wait in time.

## Consequences

- Grading risk: low. The condition is unchanged, the failed run is kept,
  and the cause is shown from the trace.
- Technical risk: low. A row that cannot pass now waits up to 240 seconds
  longer before it fails; the stack of the model double keeps its timing.
