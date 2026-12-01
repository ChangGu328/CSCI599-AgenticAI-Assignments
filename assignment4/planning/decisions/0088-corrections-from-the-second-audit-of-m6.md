# ADR 0088: Corrections From the Second Audit of M6

- Captured at (UTC): 2026-12-01T00:38:11Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z). They
  complete ADR 0087, items 1, 2, 4, 5, 8, 9 and 11.
- Milestone: M6.
- Source: a review of commit `5c366597` by four agents (two reviewers, two that
  tried to refute each finding); 11 of 12 findings confirmed. The Compose run
  on that commit was stopped; its crash part had passed and is kept as an
  attempt.

## Context

The corrections of ADR 0087 left some of the same gaps open in narrower cases,
and some checks still passed on a product that did less than their rows ask.

## Decision

Product:

1. A change record that was confirmed and never applied confirms nothing once
   the vendor master holds a current account that starts later.
2. An approval to a retired account passes only when the invoice prints that
   very account. ADR 0087 item 4 says so; the code had let an invoice that
   prints another account through.
3. Lines that state half a service period count as goods lines, and the
   confirmation of a service period is worth nothing to a line without that
   period, so that repeated lines raise nothing in the remaining cases too.
4. An invoice number that normalizes to nothing equals every other such number
   of the vendor: the guard refuses instead of letting both through.
5. The packet says that an approval is refused only for a proposal that pays; a
   duplicate correctly proposed as a reject is approved as such.

Callers of gate's forms:

6. The M3 drills and the deployed end-to-end check post the packet hash, as the
   rendered forms do. Without it gate refuses them since ADR 0081 item 4. They
   are fixed and their offline tests pass; the drills and the live check
   themselves belong to M3 and are not run again here.
7. The scripted controller logs a refused payment-run request as refused and
   the others of the same click as decided, and ticks a refused one once.

Checks:

8. T-HITL-06 asks that both ticks answered with their work done, and that the
   approval ran the interrupt node once more and ended the thread.
9. A double submit passes only with one accepted and one refused answer.
10. T-HITL-10 asks that the case finalized and that a resume sent again is
    answered as already applied and runs nothing.
11. The crash drill compares the account and the vendor of a proposal too.

## Alternatives

- Leave items 1 to 4 as known limits: each is a way to pay wrongly that a short
  rule closes.

## Consequences

- Grading risk: low.
- Technical risk: low. The rules refuse nothing on the development set: no
  payment of the stored auto-approve run is refused by them.
