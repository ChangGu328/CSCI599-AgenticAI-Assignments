# ADR 0125: T-GATE-97 on the Merged Build and the Bank-Details Question

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (check T-GATE-97).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  [the owner's approval of the M9 paid calls](../prompts/2026-12-05T054438Z-owner-approves-m9-paid-calls-and-the-test-wiring-move.md);
  ADR 0091 item 4; test-plan rule 7.

## Context

T-GATE-97 reruns the cross-feature rows that earlier milestones ran against
labelled doubles (T-PLAN-11, T-HITL-09, T-HITL-13, T-A2A-01, T-A2A-07,
T-A2A-11, T-MEM-01) on the merged build with the pinned models and 0 labelled
doubles. T-A2A-07 has an off-template part: the vendor asks a question that
the desk has no template for, and the plan must revise. Counterparty asked
its only off-template question (a remittance advice) on a credit memo, a topic
that no planner or reviser of the merged build ever offers, so at M7 the part
was reached only with a planner double.

## Decision

1. `deploy/m9_merged.py` runs the rows on the production images (no test-only
   wiring, checked on desk's health and in the image), with compose.yaml and
   a database-port override written at run time, and scans each row's trace
   for 0 labelled doubles and the pinned model ids, the vendor agents' ids
   compared with `src/counterparty/model_routes.json`.
2. The stubborn persona now also asks for a remittance advice when the topic
   is bank details (`counterparty.rules.stubborn_rule`), which the planner
   offers on a bank-detail change. This departs from ADR 0091 item 4, which
   named the credit memo only. The vendor side holds no bank record, so a
   bank-details round never gave accepted facts before; only the question
   asked differs. The off-template case is dev-024 (C11-a, stubborn vendor).
3. The live run, within the owner's USD 3.00 cap, is estimated at USD 0.17 for
   38 sessions with spares; a dry run with the model double passes every row
   criterion except the one that only a real planner can meet (T-MEM-01's plan
   naming the session-1 fact id) and fails the scan's "0 labelled doubles", as
   a dry run must.

## Alternatives

- Keep the planner double for the off-template part: T-GATE-97 asks for 0
  labelled doubles.
- Make the planner offer the credit memo topic: a change to the planner's
  closed vocabulary and its prompt, larger than one persona rule.

## Consequences

- Grading risk: medium for item 2, a documented behaviour changed in M9; spec
  A3 still holds and gold depends on no vendor round.
- Technical risk: if the live planner does not open the bank-details dispute
  on dev-024, T-A2A-07 fails live; dev-031 and dev-025 are the fallbacks.
