# ADR 0102: PlanStep Gains the Optional Field memory_refs

- Captured at (UTC): 2026-11-26T09:11:17Z
- Status: accepted. The owner's decision (option A, prompt record
  2026-11-26T09:11:17Z); the exact field text and the regeneration rule are
  the coordinating session's terms for every branch; item 4 is an agent
  decision. Answers item 9 of ADR 0101.
- Milestone: M8 (checks T-MEM-01, T-MEM-02, T-MEM-03, T-GATE-19, T-GATE-12).
- Source: [owner's answer](../prompts/2026-11-26T091117Z-owner-approves-planstep-memory-refs.md);
  ADR 0101 item 9; plan Sections 4.4 and 11.3; the design-gate record
  ("a hit puts a fact identifier into a typed plan step").

## Context

Three exit checks of M8 read "its plan names the session-1 fact id in a
step", and T-GATE-19 that no later plan references a claim's id. The M3 state
schema, fixed for the parallel milestones (plan Section 11.3), gives a plan
step its index, its action and its postconditions, and no place for a memory
reference. The owner chose to add one (option A) over a side table
(option B).

## Decision

1. `class PlanStep` in `src/desk/state.py` gains, as its last field after
   `expects`, `memory_refs: tuple[UUID, ...] = ()`: the ids of the trusted
   memory rows that the step uses. The default is empty, so no existing
   constructor changes.
2. The fixed schema files `src/desk/schemas/case_state.schema.json` and
   `src/desk/schemas/fixed.json` are regenerated with
   `scripts/fixed_schemas.py` (check T-GATE-12). Nothing else of the shared
   schema, the trace event schema or the node list changes.
3. Effects on the other milestones. M4: its planner fills the field from the
   recalled facts, keeps it through revisions and shows it in the
   plan-version table and the diff view. M5, M6 and M7: no code change; a
   branch that merges after this change regenerates the two fixed files with
   the generator after merging origin/main and reruns T-GATE-12, never by
   hand. M7's removal of vendor_id from OpenVendorDispute touches the same two
   files under the same rule. M9 reruns the checks on the merged build.
4. Until M4 merges, desk's thin planner on this branch attaches by code the
   ids of the recalled trusted vendor facts to the compute_payable step of a
   drafted or revised plan; recall reads only the trusted tables, so a claim
   id cannot reach a step. At the merge M4's planner takes this over.

## Alternatives

- Option B, a side table cases.plan_step_memory_refs keyed by case, plan
  version and step index: no shared-schema change, but the plan itself would
  not name the fact, against a literal reading of the three checks; rejected
  by the owner.
- A new step kind that applies a fact: a larger change of the closed action
  vocabulary that M4 owns.

## Consequences

- Grading risk: low. The plan step names the fact as the checks read it, and
  the plan diff of the video shows it.
- Technical risk: low. The change is one defaulted field; the only expected
  conflicts are in the two generated fixed files, which the branch that
  merges later regenerates.
