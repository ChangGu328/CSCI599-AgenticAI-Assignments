# The Owner Approves the Optional memory_refs Field of PlanStep (Option A)

- Captured at (UTC): 2026-11-26T09:11:17Z
- Source: project owner, a button answer in the coordinating session,
  relayed to this M8 session by that session.
- Capture mode: verbatim; the owner chose a button whose label is English.
- Capture note: the coordinating session's clock read 2026-11-26T07:41:27Z
  when the answer arrived, shortly after it arrived; this record was written
  later, at this session's own clock reading above, after the relay reached
  this session.
- Milestone: M8 (checks T-MEM-01, T-MEM-02, T-MEM-03, T-GATE-19); the change
  touches the fixed state schema of M3 (check T-GATE-12) shared by M4 to M7.
- Authority: explicit owner decision.
- Working branch: `a4/m8-memory`.

## Translated request

The question the coordinating session asked: "Add the optional memory_refs
field to PlanStep (option A)?" The buttons were "Yes, option A" and "Option B,
side table". The owner's answer, verbatim: "Yes, option A".

## Agent interpretation

Explicit in the owner's answer:

- Option A: the shared type PlanStep of the fixed state schema gains the
  optional field memory_refs, so that a plan step names the memory facts it
  uses.

From the coordinating session's relay, not the owner's words (the
implementation terms it set for every branch):

- The field is written exactly as `memory_refs: tuple[UUID, ...] = ()`, the
  last field of `class PlanStep` in `src/desk/state.py`, after `expects`, so
  that other branches can add the identical line and merge without conflict.
- `src/desk/schemas/case_state.schema.json` and `src/desk/schemas/fixed.json`
  are regenerated with `scripts/fixed_schemas.py` (T-GATE-12). Nothing else
  of the shared schema changes.
- The M4 planner fills the field, keeps it through revisions and shows it in
  the plan-version table and diff view; M5, M6 and M7 regenerate the two
  fixed files when they merge after this change, and M7, which removes the
  field vendor_id from OpenVendorDispute, regenerates them if it merges
  second. A decision record in this session's range 0101 to 0110 states the
  change and its effects.

Agent reading:

- Until M4 merges, desk's thin planner on this branch attaches by code the
  ids of the recalled trusted vendor facts to the compute_payable step;
  recall returns only trusted rows, so no claim id can reach a plan step.

Not granted: any other change of the state schema, the trace event schema or
the node list; any push, pull request, merge, paid call or cloud action.
