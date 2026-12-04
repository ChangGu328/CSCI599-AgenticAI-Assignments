# ADR 0104: A Remembered Factor Counts Only While the Line Reconciles

- Captured at (UTC): 2026-11-30T22:57:34Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  M4 to M8 each in its own session (prompt record 2026-11-26T07:34:08Z); the
  owner may change any item.
- Milestone: M8 (checks T-MEM-01, T-MEM-02, T-MEM-09, T-MEM-10, T-GATE-19).
- Source: [owner's instruction](../prompts/2026-11-26T073408Z-owner-starts-feature-milestones-m4-to-m8-m8-session.md);
  plan Section 4.4; ADR 0101 item 7; ADR 0103; messages of the M7 session
  (8e2e77ea, 8453fe7b on a4/m7-a2a).

## Context

M4 offers the unit-conversion dispute only for lines without a known factor
(read in its revision.py), so a remembered factor that has become stale would
open no dispute and stay current. M7 agreed the factor order contract, ledger,
this case's vendor record, memory, and has no trigger of its own.

## Decision

1. A factor from memory counts only while the line reconciles with it. When
   the line then bills more than was received or is priced above the price in
   force, the line is judged as if memory held nothing: unresolved. M4's
   existing trigger then offers the dispute, and the vendor's record comes
   before memory. A factor of any other source is judged as before.
2. Of a completed vendor reply memory keeps, as unverified claims, each
   assertion, each read factor of an item and unit the invoice bills, and
   each accepted factor of the vendor's record. Only accepted factors are
   proposed as facts. The target unit is the item's base unit, which is the
   unit of all 1166 order lines of the development world; the hook of M7 is
   wired at the merge.

## Alternatives

- A dispute trigger in M4's reviser for remembered factors: another milestone
  would have to know where a factor came from.
- Superseding a fact when it does not reconcile: no decision would stand
  behind the change (ADR 0017 item 4).

## Consequences

- Grading risk: low. Memory no longer hides a contradiction, and the newer
  confirmed fact of plan 4.4 can arise through the real channel.
- Technical risk: low to medium. A real over-billing on a remembered unit asks
  the vendor once more before it is judged. The rule, the source order and a
  replaced stale fact are untested on a merged build; offline tests use
  doubles of M7's types.
