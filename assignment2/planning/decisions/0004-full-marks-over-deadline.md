# ADR 0004: Full Marks Take Priority Over the Deadline

- Captured at (UTC): 2026-10-25T10:06:55.485746+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: all.
- Source: [owner instruction](../prompts/2026-10-25T100655Z-full-marks-over-deadline.md).
- Supersedes, in part: [ADR 0003](0003-confirmed-decisions-and-deadline.md) on
  deadline handling, and the D12, D13, and D14 proposals in the implementation
  plan. All other ADR 0003 decisions stand.

## Decision

1. The goal is full marks on every rubric criterion. The due date
   (2026-10-27 23:59, assumed US Pacific) is recorded but never justifies:
   - narrowing scope;
   - skipping or weakening a check;
   - merging or reordering milestones;
   - lightening the evidence process.
2. D12 (walking-skeleton deploy) and D13 (process compression) are rejected. The
   milestone definitions in `milestones.json` and the exit checks in
   `MILESTONES.md` stay as defined in M0.
3. D14 (grace days) and the time-boxed schedule are withdrawn.
4. D8 (a throwaway Cloud Run SSE spike in M1, deleted afterwards) is restored as
   originally proposed. It addresses a technical risk, not the deadline. It is
   accepted by non-objection and needs reconfirmation before the cloud action.
5. The full Assignment 1 process applies:
   - an ADR wherever a material decision arises;
   - a local held-out run in M6 and a fresh live held-out run in M8;
   - all live and browser checks.

## Alternatives considered

- Compressed process (D13): rejected by the owner.
- Early incremental deploys (D12): rejected by the owner.

## Consequences

- Each milestone runs to its full exit gate before the next one depends on it.
  Independent work (M2 and M3) may still run in parallel with separate file
  ownership, as planned in M0. That is part of the original plan, not a deadline
  measure.
- If work is unfinished at the recorded due time, the agent reports the exact
  state of each milestone and check. It does not cut scope to finish. How and
  when to submit remains the owner's decision.
