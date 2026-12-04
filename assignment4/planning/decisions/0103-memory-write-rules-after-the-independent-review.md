# ADR 0103: Memory Write and Recall Rules after the Independent Review

- Captured at (UTC): 2026-11-30T21:56:52Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  M4 to M8 each in its own session (prompt record 2026-11-26T07:34:08Z); the
  owner may change any item. Replaces ADR 0101 in part: item 5 and item 8 as
  stated below, and the item scope and approve_lower parts of items 1 and 2.
- Milestone: M8 (checks T-MEM-01, T-MEM-06, T-MEM-08 to T-MEM-12, T-PLAN-15,
  T-ADV-07, T-GATE-19).
- Source: [owner's instruction](../prompts/2026-11-26T073408Z-owner-starts-feature-milestones-m4-to-m8-m8-session.md);
  ADR 0017 item 4; ADR 0101; the review record
  planning/evidence/m8-independent-review-20261130.json.

## Context

Eight model agents reviewed the branch at a03e57d1 on 2026-11-30: four looked
for defects (correctness, trust boundaries, tests, fit to the test plan) and
four tried to refute each finding. Of 39 findings 37 were confirmed, one was
uncertain and one was refuted. One confirmed defect stopped every paying case
whose precedent carried the pinned embedder's label; several let a value reach
a trusted table that the controller had not seen or had not approved.

## Decision

1. A lowered amount writes no trusted fact and no precedent. The controller
   did not approve the proposal as proposed, so only an approve decision
   writes memory; the count of lowered amounts is still recorded.
2. A memory change needs an individual approval, whose packet shows it. desk
   proposes none for a payment run, and gate refuses a decision on a
   payment-run request that carries one.
3. gate refuses a decision whose stored change desk's rules could not propose:
   a decision that does not pay, another vendor than the request's, a
   precedent that states another decision, or a fact whose claim is not of
   the same case, vendor, attribute and value. The packet shows a mismatch.
4. A vendor fact holds for every item of its family: item_id is NULL by CHECK
   in facts and proposals, and the vendor statement names no item.
5. A fact applies to cases on or after its valid_from, the rule of the gold's
   current_from. Newer is by valid_from, then by the decision. A fact
   superseded while a case waits is followed to the current row of its key.
6. Recall reads a conversion in both directions, and re-checks a precedent by
   the rule of desk.baseline.governs, countersignature included.
7. A claim's id covers its content, so another reading under the same key is
   another claim. No injection-point event is written when a claim is stored:
   it would not show that a later case met the payload. The wording stays in
   the event where the vendor's reply came in.
8. desk writes the proposed change on the segment's lease. Rows of a run that
   ended before its request are taken over only when they are this run's.
9. Pages take recall events only from desk's role and skip malformed ones; a
   fact shows every recall event; a packet lists only the precedents its case
   recalled; the plan comparison marks every differing argument but the
   case's own row ids.

## Alternatives

- Writing facts on a lowered amount when the controller ticks them: a form
  change in gate's packet, which M6 owns; possible later.
- Writing nothing, instead of refusing, for a payment run with a change: it
  would hide a row that only a desk outside its rules can have written.

## Consequences

- Grading risk: lower than before the review. Open: T-MEM-12 also needs the
  recalled precedent ids in the planner input, which M4's planner does not
  take yet; at the merge the code step that names used facts must stay, or
  T-MEM-01 and T-MEM-03 depend on the model's citation; T-ADV-07 still needs
  a rule for what counts as delivered at the memory point and an order
  against M4's filter.
- Technical risk: low to medium. At the merge with M7 a remembered factor
  must come after this case's vendor record, and a line priced from memory
  must still be open to a dispute, or a stale fact could not be replaced.
