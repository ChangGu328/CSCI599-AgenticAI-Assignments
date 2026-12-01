# ADR 0107: Memory on the Merged Payable, and the Seam Audit

- Captured at (UTC): 2026-12-01T21:18:49Z
- Status: accepted. Agent decisions under the owner's instruction to advance M8
  to the completion of its acceptance (prompt record 2026-12-01T20:53:21Z); the
  owner may change any item.
- Milestone: M8 (checks T-MEM-01, T-MEM-02, T-MEM-09 to T-MEM-12, T-HITL-12).
- Source: [owner's instruction](../prompts/2026-12-01T205321Z-owner-starts-m8-acceptance-work.md);
  [seam audit](../evidence/m8-merge-seam-audit-20261201.json); ADR 0104; ADR 0105.

## Context

Four agents audited the uncommitted merge of M4 and M6 into M8 by reading, and
four more tried to refute each of the 30 findings; 24 stood. The most serious:
a remembered factor could override the pack size of the contract, because M4
reads unit terms only after a line without a factor; a sound draft was thrown
away when its citation repair failed; the tests of gate's memory rules passed
on the new hash guard and no longer reached those rules.

## Decision

1. When a recalled conversion fits an invoice line, the planner's needs hold
   unit_of_measure, so a plan reads the unit terms of the contract before the
   payable. The contract's factor and the ledger's stay before memory's.
2. This refines ADR 0104: before the price terms are read, a remembered factor
   is judged on receipts alone. When it stops reconciling afterwards, the
   payable step fails once, as long as the vendor was not asked, so the
   reviser is offered the unit terms or the vendor's record.
3. When the controller asks for more evidence, a line whose factor comes from
   memory counts as a line without a known factor, so the unit terms and the
   vendor's record are offered.
4. Recall finds a line's item by the vendor's part number too. Precedents are
   advisory: a failed read of them leaves them out, with a guardrail event.
5. The embedding model is loaded once per process, under a lock, and recall
   loads it only when two or more precedents have the keys.
6. The count of lowered amounts is read under its lock. The precedents on a
   packet are data fields that T-HITL-12 reads, and their heading says that
   desk named them. Health says "not wired" when no memory is wired.
7. The two-session harness sends the cover note, names the planning provider
   and the world, obeys the spend ceiling and keeps a run before scoring it.

## Alternatives

- Keeping the unit terms unread on a memory hit: shorter, and wrong when the
  contract changed.
- Asking the vendor although memory reconciles: memory would save nothing.

## Consequences

- Grading risk: low to medium. With the unit terms read, a session-2 plan
  differs from the first-session plan in more than the reference; the live runs
  must show it.
- Technical risk: medium. One embedding model takes about 90 MB of weights, and
  M5 loads its own in desk: the two must share one load at the merge, and the
  512 MiB of the deployed desk is not shown to be enough (T-MEM-03).
