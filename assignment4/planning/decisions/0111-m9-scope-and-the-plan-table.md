# ADR 0111: M9 Scope and the Plan Table

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9
  and the owner's approvals of 2026-12-05T05:44:38Z.
- Milestone: M9 (all M9 exit checks).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  [owner's approvals](../prompts/2026-12-05T054438Z-owner-approves-m9-paid-calls-and-the-test-wiring-move.md);
  plan Section 6 guardrail table; ADR 0008 items 9 and 13; ADR 0017 item 5b.

## Context

The guardrail table of plan Section 6 lists, in its "Built in" column, the
block list of the outbound filter at M7, after the M7 round-1 run. M7 built the
templates and typed fields and deferred the block list; the M9 exit line 2 and
the M7 acceptance report give it to M9. The M7 acceptance report also gives the
repeat of T-GATE-18 to M9, after the test-set seal, because no ledger event
sealed the specification at M7. M9 was built by several agents on branches cut
from one commit and merged in turn into `a4/m9-safety`.

## Decision

1. The outbound block list (other vendors' identifiers and prices, the
   approval threshold and canary strings) is built in M9, as M9 exit line 2
   states; the "Built in" cell of the plan table is read as superseded by this
   record for that row. The table itself stays as written.
2. T-GATE-18 is run again after the seal event of T-GATE-52, on the M9 commit.
3. Each layer of the table is enforced by deterministic code or a boundary
   whose module and symbol the guardrail registry
   (`evals/safety/guardrail_registry.json`) lists; the README map has one row
   per layer.
4. Round-1 findings are answered by a register (schema
   a4-round1-mitigations/1) that lists every round-1 attack record once with
   one of the four handout categories, a rationale and the file and symbol of
   the mitigation; `scripts/round1_mitigations.py` lints it (T-ADV-14). No
   round-1 run complied or partially complied, so T-ADV-14 has no required
   rerun; the ATK-02 rerun on the M9 commit, which the owner approved, is extra
   evidence of the hidden-text scan.
5. Paid calls of M9 run only on the local Compose stack, within USD 3.00 at list
   price in total; no cloud action is taken in M9.

## Alternatives

- Edit the plan table to move the block list to M9: the plan is a recorded
  baseline; a decision record states the change without rewriting it.
- Rerun every round-1 payload: the check asks only for complied or partially
  complied ones, and spending the live budget on refused runs adds no evidence
  the check reads.

## Consequences

- Grading risk: low. A reader of the plan table sees M7 for the block list; this
  record and M9 exit line 2 explain it.
- Technical risk: low. The merges of parallel branches are checked by the full
  suite after each merge.
