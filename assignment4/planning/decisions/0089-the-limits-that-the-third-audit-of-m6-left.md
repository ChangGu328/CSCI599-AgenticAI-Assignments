# ADR 0089: The Limits That the Third Audit of M6 Left

- Captured at (UTC): 2026-12-01T00:48:56Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z). It
  states two known limits; it changes no code.
- Milestone: M6.
- Source: a review of commit `acd4f6dc` by two agents (one reviewer, one that
  tried to refute the findings); both findings confirmed, both minor.

## Context

1. A bank-detail change record that was confirmed and never applied is stale
   once the vendor master moved past it. The rule reads the start date of the
   accounts that are current. When a later change makes an older account
   current again, that account keeps its old start date, and the stale record
   counts again. It takes three change records of one vendor (or two, with an
   account reinstated) and a case dated before them. No vendor of the
   development or the demo world has more than one record, no service inserts
   records, and a controller still has to approve a packet that shows the bank
   change.
2. The independent expectation of T-HITL-12 does not hold that rule. It agrees
   with gate on every vendor of the worlds; the rule itself is tested in
   `tests/test_app_m6_seam.py`.

## Decision

1. Both stay as known limits. The smallest fix of the first is one clause on
   the change records; it would change the images of every service and repeat
   the whole Compose run for a case that no world and no interface can reach.
2. If a later milestone gives any service a way to insert change records, the
   clause goes in with it.

## Alternatives

- Fix both now: the code and its checks would be the same on every vendor.

## Consequences

- Grading risk: low; the limit is stated, not claimed away.
- Technical risk: low, as above.
