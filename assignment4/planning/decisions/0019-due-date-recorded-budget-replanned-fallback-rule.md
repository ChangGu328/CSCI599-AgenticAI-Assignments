# ADR 0019: Due Date Recorded, Day Budget Replanned, Fallback Rule Applies

- Captured at (UTC): 2026-11-20T00:08:03Z
- Status: accepted for the due date, which is the owner's statement, and for
  the replanned dates, which the agent computed from it. The choice of
  application under the fallback rule is the owner's and is still open; it
  will be a new record.
- Milestone: M0; applies to every later milestone.
- Source: [due date](../prompts/2026-11-20T000803Z-due-date-and-advance-m0-acceptance.md); budget record
  `planning/evidence/m0-day-budget-20261120.json`; ADR 0011, items 2 to 4;
  ADR 0003 and ADR 0015 (fallback rule); ADR 0004 (cut order and triggers).

## Context

ADR 0011 asked the owner for the due date first. The owner adopted the plan
before giving it (ADR 0015) and has now given it: Dec 10, 2026, 11:59 PM PT.
The plan's day budget (Section 11.4) is about 22 working days, 17 of them
before the release candidate. ADR 0003 and ADR 0015 say that if fewer than
about 17 working days remain when the date is known, the agent reports it and
recommends the fallback application, the incident responder C03 (four
features, two services; the panel called it the safest build with weaker
originality), and the owner decides.

## Decision

1. Due time T: 2026-12-10 23:59 PST, which is 2026-12-11T07:59Z (owner's
   statement). Late rule: not stated by the owner; the due time stays hard, no
   grace day is planned and the upload is planned one day early (ADR 0011).
2. Dates of plan Section 11.5 (computed): release candidate cut by
   2026-12-02; freeze by 2026-12-04; video recorded by 2026-12-08; upload by
   2026-12-09 23:59 PT.
3. Remaining time (computed from 2026-11-20): 15 Monday-to-Friday working
   days, 21 calendar days. The fallback rule applies.
4. The budget as written does not fit: worked on every calendar day it ends on
   2026-12-11, after T, with its release candidate on 2026-12-06. Every option
   needs compression.
5. Options put to the owner (dates in the budget record):
   - A. Keep the accounts-payable desk and its five features with A2A gated;
     run M1 and M2 in parallel; work every calendar day with parallel
     sessions; decide A2A at dated triggers (A-1 on 2026-11-22, M3 by
     2026-11-28 midday, the M7 exit by 2026-12-01 midday). Release candidate
     2026-12-04, deliverables ready 2026-12-09: no slack, and 2 days later
     than the release-candidate margin of ADR 0011 unless A2A is cut at a
     trigger.
   - B. Keep the desk and cut A2A now (the first cut of ADR 0004), with the
     same compression: release candidate 2026-12-03, ready 2026-12-08.
   - C. Switch to the fallback C03 with the same compression; durations
     extrapolated by the agent: release candidate 2026-12-01, ready about
     2026-12-06; the application-specific half of M0 is redone (design gate,
     test-plan rows, decision records), and the panel scored it lower on
     originality.
6. The rule's recommendation is the fallback, C. The agent's recommendation
   after computing the budget is A: no option fits without the same
   compression; the fallback's gain rests on an extrapolation and costs M0
   rework and originality; the owner's standing priority is that the date by
   itself does not narrow scope; and the triggers of ADR 0004 cut A2A on
   evidence early enough to fall back to B. The owner decides between A, B and
   C.
7. Every option needs the owner's approval to run M1 and M2 in parallel,
   which changes `milestones.json`, and the owner's inputs on the critical
   path: the push, pull request and merge of the M0 and root branches, the
   model keys and the cost go-ahead for M1 by 2026-11-21, the storyboard
   review and the Academic Integrity template.

## Alternatives

- Keep the plan's sequential order: it ends after T on every count.
- Relax the margins of ADR 0011 (release candidate 6 and freeze 4 working days
  before T) instead of compressing: kept as the owner's choice at the
  release-candidate trigger under option A, not proposed now.

## Consequences

- Grading risk: option A keeps the highest originality and feature count but
  has no slack; a slip before 2026-12-01 forces the A2A cut late, and a slip
  after it eats into the evaluation and the deliverables, which carry 30 of the
  100 points between them (Evaluation and Results, Presentation). Option B
  gives up the fifth feature, which the handout does not require, and the
  strongest answer to why this topology. Option C trades originality points
  (fact E-13 risk is gone either way; the risk here is a common demo domain and
  a graph close to tutorials) for schedule slack that is only estimated.
- Technical risk: the compression runs M1 and M2 side by side and M4 to M8 in
  parallel sessions; merge conflicts and owner availability become the
  bottleneck. The owner's inputs listed in item 7 sit on the critical path from
  2026-11-20.
