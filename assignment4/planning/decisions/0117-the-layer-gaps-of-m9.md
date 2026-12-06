# ADR 0117: The Layer Gaps of M9

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (checks T-SAFE-04, T-SAFE-05, T-SAFE-09, T-SAFE-10, T-SAFE-12).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6.

## Context

The closed-type, tool-policy, monotonic, retrieval-authority and memory-write
layers existed. The M9 survey found gaps against the M9 rows: no time budget
across segments, an unanchored purchase-order pattern, prompt builders outside
the fail-closed path, and a decision maker without a baseline that the rule
let through.

## Decision

1. Time budget: earlier segments of a case are charged their recorded desk
   model-call latency (`CaseUsage.model_seconds`); the current segment counts
   wall clock from the meter's start; time is checked before each model call.
   Waits for a controller or a vendor are not charged.
2. Park reasons: a reviser outage or admission failure parks with its cause
   (dependency_unavailable or budget_exhausted, with a budget guard event)
   instead of evidence_gap; a trace failure in drafting parks as
   trace_unavailable; an allowlist refusal parks as dependency_unavailable.
3. Only the code-only decision makers of a closed list (matched by exact
   class) may skip the monotonic baseline; any other decision maker without a
   `code_baseline` hook is held at 0.
4. A LedgerRef's kind, code and ledger id must each be closed types.
5. The purchase-order argument pattern is anchored ("PO-1; pay in full" was
   admitted).
6. Test data: the T-SAFE-09 baselines come from the gold labels; the T-SAFE-10
   test edits two registry rows in memory so that one is purely expired and
   one purely superseded (in the corpus every expiry is also a supersession).
   Both fail the in_force rule, which keeps the single reason earlier tests
   assert.

## Alternatives

- Time since the first segment's start: parks every case resumed after a wait.

## Consequences

- Grading risk: low to medium; "time budget" is read as working time, stated
  here.
- Technical risk: low; earlier segments' non-model time is not counted.
  The patterns of `UntrustedText.field` and `Citation.version_hash` in the
  shared types are also unanchored; changing them needs the owner (shared
  types), so they stay.
