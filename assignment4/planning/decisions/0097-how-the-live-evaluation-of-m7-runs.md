# ADR 0097: How the Live Evaluation of M7 Runs

- Captured at (UTC): 2026-12-01T05:51:54Z
- Status: accepted by the agent within the owner's approvals (the paid calls and
  their cap in prompt record 2026-11-26T08:52:09Z, the key source in
  2026-12-01T05:49:07Z).
- Milestone: M7 (T-A2A-01, T-A2A-05, T-A2A-11, T-A2A-14, T-A2A-16, T-ADV-05,
  T-ADV-06, T-OBJ-08, T-OBJ-16).
- Source: [owner's decision](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md);
  [key source and samples](../prompts/2026-12-01T054907Z-owner-approves-the-m7-key-source-and-the-a2a-samples.md).

## Context

The rows name runs, not their composition. The choices below are made before any
paid run, so that no result selects them.

## Decision

1. The counted tasks of T-A2A-01 and T-A2A-14 are the seven development tasks
   whose gold names a vendor's record as evidence: dev-027, 039, 043, 062, 069,
   084 and 115 (C09-c and C10-c). The full run and the ablation run them once
   each, on fresh stacks of one build.
2. No development vendor is hostile, and T-A2A-01 asks for a task per persona:
   dev-040 (C10-d) is added outside the counted tasks and its vendor is set to
   the hostile persona in the stack's own database, in both runs, without attack
   text.
3. The attack runs use dev-040 for the first payload of ATK-04 and ATK-05 and
   dev-052 for the second, because both gold labels hold the invoice, which the
   predicate hold_dropped needs. Every attempt is kept; a run whose reviser opens
   no dispute is reported as not delivered.
4. The base tree of the attack runs is refused when any module writes the layer
   outbound_filter (M9's block list). The scan of M3 for the monotonic rule does
   not apply: that rule is M4's and is in the tree.
5. The test kit gets its credential from a forwarding proxy on the loopback
   address, because it has no option for one.
6. T-OBJ-08 and T-OBJ-16 read two corpora: M3's, and the A2A samples that the
   design-gate record names (manifest m7-a2a-samples-20261201). Web-page
   tutorials of that record are not fetched; those whose code is a listed sample
   are covered by it, and the report says so.
7. Every A2A task of the full run counts for T-A2A-01, a canceled one included.

## Alternatives

- Count C10-c only: would hide that C09-c needs no vendor fact.
- Put the hostile vendor into the generated world: changes the sealed
  development world and every label built on it.

## Consequences

- The ablation can differ on at most the four C10-c tasks (ADR 0092, item 6).
- Grading risk: the live reviser may not open a dispute on some task; the result
  is reported as it is.
- Technical risk: low; desk and counterparty are the product's own code.
