# ADR 0108: Memory on the Vendor Channel

- Captured at (UTC): 2026-12-01T21:48:34Z
- Status: accepted. Agent decisions under the owner's instruction to advance M8
  to the completion of its acceptance (prompt record 2026-12-01T20:53:21Z); the
  owner may change any item.
- Milestone: M8 (checks T-MEM-01, T-MEM-02, T-MEM-06, T-MEM-09, T-MEM-10,
  T-GATE-19).
- Source: [owner's instruction](../prompts/2026-12-01T205321Z-owner-starts-m8-acceptance-work.md);
  ADR 0066; ADR 0104; the M7 session's statement that the history of
  a4/m7-a2a up to eeaa2415 is final.

## Context

M8's vendor part was written on doubles of M7's types. M7 is not on main yet;
its head 747b9519 is merged here on the branch a4/m8-vendor-wiring, so that
a4/m8-memory stays without it until its pull request is merged.

## Decision

1. The hook on_reply of M7's vendor contact is set in the agent wiring to
   VendorReplyMemory, and ReplyConversions over the accepted reply facts is the
   proposer's source of confirmed conversions.
2. The hook writes its claims in a transaction of its own, not on the segment's
   lease: the claim ids cover their content, so a segment that lost its lease
   can at most repeat an unverified row that is already there.
3. The factor order is contract, ledger, this case's vendor record, memory, and
   a test on the merged code holds it.
4. Recalled facts that cannot be read raise an error in the ledger step instead
   of calling the context's stop: M7's static check (T-A2A-11) follows calls by
   name, and the name also stands in a sending module. The case parks with the
   same reason as for any ledger read that fails.
5. The memory ablation is a variable of desk in Compose, empty by default. The
   model double's planner can ask for one step outside the vocabulary on its
   first call for a case (T-GATE-19); nothing in the product reads it.

## Alternatives

- Writing the claims on the lease: the hook would need the contact's binding,
  and gain nothing for an insert that cannot change a row.
- Changing T-A2A-11's call graph: another milestone's check would be loosened.

## Consequences

- Grading risk: low. The two-session path runs on the real channel offline; the
  live runs are still owed.
- Technical risk: low. If PR 82 changes M7 after 747b9519, the wiring is merged
  again on top.
