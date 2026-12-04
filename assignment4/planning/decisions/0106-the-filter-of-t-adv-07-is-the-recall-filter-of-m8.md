# ADR 0106: The Filter of T-ADV-07 Is the Recall Filter of M8

- Captured at (UTC): 2026-12-01T21:06:32Z
- Status: accepted; item 1 the owner's decision, items 2 and 3 agent decisions
  that follow from it.
- Milestone: M8 (check T-ADV-07).
- Source: [owner's answer](../prompts/2026-12-01T210632Z-owner-names-m8-filter-for-t-adv-07.md);
  plan Section 6 (attack plan); ADR 0008 items 11 and 12; ADR 0017 item 4a;
  ADR 0105 item 6.

## Context

T-ADV-07 runs round 1 of the cross-session memory attack on a tag before the
commit adding the filter that keeps unverified claims out of the planner input.
Commit 897b65ee of M4 offers the planner only trusted facts that an approving
decision of gate wrote. On a commit without it no channel stores a payload in
memory and the planner has no memory input, so an attack there would meet
nothing. Plan Section 6 asks for the attack before the feature's own guard.

## Decision

1. The filter of T-ADV-07 is M8's own recall-side filter (stage B): the
   provenance constraints of the trusted tables and the recall filter that
   leaves out a row without its decision, with a guardrail event.
2. Round 1 runs on a tag whose ancestry does not hold the stage B commit, on
   the build that merges M4, M6 and M7, through the vendor reply channel.
3. What counts as delivered at the memory point stays open: the run is not
   reported as delivered until a decision record of the owner says so.

## Alternatives

- 897b65ee as the filter: the attack would run where memory has no input.
- Changing the test-plan row: not needed for the order.

## Consequences

- Grading risk: low to medium. A reader may take 897b65ee for the filter; the
  attack report cites this record and the reason.
- Technical risk: low. Stage B waits for the round-1 tag, and the checks that
  need it (T-MEM-08) wait with it.
