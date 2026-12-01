# ADR 0096: M7 on the Planner of M4

- Captured at (UTC): 2026-12-01T05:35:52Z
- Status: accepted. The owner's instruction to implement M7 on the merged M4
  (prompt record 2026-12-01T05:31:34Z); the items below are the agent's choices.
- Milestone: M7 (A2A-01, T-A2A-01, T-A2A-07, T-A2A-11, T-A2A-14).
- Source: [owner's instruction](../prompts/2026-12-01T053134Z-owner-says-m4-is-merged-use-current-code.md);
  the [six M7 decisions](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md);
  ADR 0092 items 6 and 7; ADR 0094.

## Context

M4 merged on 2026-12-01. Its reviser chooses among alternatives that code
offers, and a vendor dispute is one of them after the mismatches that the
vendor's records can settle. M7 had a labelled stand-in for that choice.

## Decision

1. The stand-in that inserted the dispute step is removed. The Compose checks
   run M4's planner; only the reviser's model call is answered by the labelled
   model double, by a scripted preference for the vendor dispute.
2. One test-only wiring stays, for the off-template question of check T-A2A-07:
   `A4_PLANNER_DOUBLE=credit-memo-topic` replaces the topic of a dispute that
   the revision opened with `credit_memo`, a topic no alternative is about.
3. M4's planning code no longer writes or offers `vendor_id` in the dispute
   step (ADR 0094): the vendor is in neither the schema nor the step.
4. After an accepted shipment record, `find_purchase_order` takes the one of
   several covering orders that the vendor named. M4's search finds only a
   single covering order, so without this the reply could not end the search
   that opened the dispute.
5. M4's recheck after a wait also reads the vendor facts again.

## Alternatives

- Keep the stand-in: the checks would not exercise the merged planner.
- Let the reviser choose the named order itself: the reply would reach the
  planner's input, which ADR 0091 keeps it out of.

## Consequences

- M7's Compose checks exercise M4's draft, check and replan code.
- `case_services` keeps M4's two parameters; the redactor of the captured frames
  moves to `DeskPorts`.
- The checks recorded from runs with the old stand-in are run again.
- Grading risk: the live reviser may prefer another alternative to the dispute;
  T-A2A-01 then fails on that case and is reported as it is.
- Technical risk: low; the recheck after a wait is M4's, and the vendor facts
  are read from the same rows.
