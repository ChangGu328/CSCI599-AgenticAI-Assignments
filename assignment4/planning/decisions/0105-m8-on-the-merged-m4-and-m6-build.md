# ADR 0105: M8 on the Merged M4 and M6 Build

- Captured at (UTC): 2026-12-01T21:03:58Z
- Status: accepted. Agent decisions under the owner's instruction to advance M8
  to the completion of its acceptance (prompt record 2026-12-01T20:53:21Z),
  items 2 to 4 as discussed with the M4 session; the owner may change any item.
- Milestone: M8 (checks T-MEM-01, T-MEM-03, T-MEM-09, T-MEM-12, T-ADV-07).
- Source: [owner's instruction](../prompts/2026-12-01T205321Z-owner-starts-m8-acceptance-work.md);
  ADR 0017 item 4; ADR 0081 item 12; ADR 0103; ADR 0104.

## Context

Main at 7332be91 holds the planner of M4, the approval seam of M6 and the lock
change of M7. M8 was built on the M3 planner and the M3 decision path.

## Decision

1. The packet hash binds the digest of the proposed memory change through
   `PacketFields.memory_change`, and it is absent when nothing is proposed, so
   a packet without a change keeps the hash it has without M8. A row added or
   removed after the request changes the recomputed hash, and gate then refuses
   an approval. An approval writes exactly the rows that the hash was
   recomputed from in the decision transaction; they are not read again. An
   approval of a lower amount still writes only the controller's count. A change
   that desk's rules could not propose refuses the decision under its own rule
   name. Every field of the proposed change on the packet page is covered by
   the field list that T-HITL-12 reads.
2. The planner of M4 writes the citations (`memory_refs`); the code that named
   facts on the payable step is removed, and the scorer of T-PLAN-01 is
   unchanged. A sound draft that names an offered conversion with a fitting
   invoice line in no step gets the one repair call. If that call fails, is
   refused or leaves it out again, the first sound draft runs: a citation is
   provenance, never permission, and its absence parks no case. A guardrail
   event with the action allowed says so; nothing is called blocked.
3. The planner's facts count from their valid_from, and only a decision with
   the outcome approve makes one (ADR 0103 item 1).
4. The planner input gains `recalled_precedents`: precedent id, exception code,
   decision and section id, each from a closed type, with the clause checked
   again against the registry. They are never among the fact ids a step may cite.
5. A recheck after a wait reads the remembered conversions again, and a fact
   superseded meanwhile is followed to its successor by the planner's offer as
   it is by the payable.
6. Commit bfb742f8 is the last commit of this branch whose ancestry does not
   hold 897b65ee, the commit that T-ADV-07 read literally calls the filter. The
   merge is made because M8 cannot be accepted without M4 and M6. The order of
   T-ADV-07 is decided in ADR 0106; its delivery rule stays with the owner.

## Alternatives

- Always binding a digest, also of an empty change: every stored hash of M6's
  tests and drills would change for no protection.
- A union of the citations by code after the draft: fails T-PLAN-01 when the
  row is run again, because the stored plan would not be the planner's answer.
- Parking a draft that leaves a citation out twice: a sound plan would wait for
  a person.

## Consequences

- Grading risk: medium. T-MEM-01 and T-MEM-03 need the fact named in 3 of 3
  trials, and how often the planner leaves it out is not measured; a paid run
  measures it.
- Technical risk: low to medium. A draft may cite a fact that the payable later
  drops (ADR 0104): receipts and prices are not read at the first draft.
