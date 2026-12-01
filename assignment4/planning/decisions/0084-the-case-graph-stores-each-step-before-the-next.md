# ADR 0084: The Case Graph Stores Each Step Before the Next One Starts

- Captured at (UTC): 2026-11-30T21:52:44Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z); the
  second fix of the failure that the M6 crash drill found. It adds to ADR 0083
  and corrects its account of the cause.
- Milestone: M6 (checks T-HITL-06 and T-HITL-07).
- Source: plan Section 5; spike A-2 (`spikes/a2_approval_seam/README.md`);
  `planning/evidence/m6-t-hitl-07-crash-attempt-122abf07-20261130.json`.

## Context

The drill on the images of `122abf07`, which hold the fix of ADR 0083, failed
at the same boundary. The state of the case showed the cause. desk ran its graph
with the library's default durability, which writes checkpoints behind the
running graph. The request row was committed, and decided by a controller,
while the thread held no checkpoint at all; desk answered gate's resume as
already applied, since the thread waited on nothing, and gate marked the outbox
row delivered. desk's tick then ran the open case from the start: it found the
payment of its own invoice, proposed a reject as a duplicate and stopped at the
interrupt of the decided request. The payment was right, the case was not
finalized, and a wrong exception code was recorded. Spike A-2 had measured the
seam with durability `sync`; the M3 runner did not set it.

## Decision

1. `desk.casework.CaseRunner` runs every segment with durability `sync`: each
   step's checkpoint is stored before the next step starts, so the request row
   never exists before the checkpoint that leads to it.
2. `desk.segments.run_resume` refuses, as busy, a resume for an open case whose
   thread holds nothing. Gate keeps the outbox row and sends it again after
   desk's tick took the case up. It is never answered as applied.
3. The resume of ADR 0083 stays; with item 1 it is the path that the drill's
   boundary takes.
4. The failed attempt is kept. Every M6 check that drives the services runs
   again on the fixed build. The ablation on `52008bd9` stays valid for what
   its row compares, two runs of one build with no crash in either.

## Alternatives

- Item 2 alone: the case would finalize, but the rerun from the start would
  still record a wrong exception.
- A request row that carries the checkpoint id: a change of a shared table for
  what the runner's setting gives.

## Consequences

- Grading risk: low. The claim that a pending approval survives a crash at each
  step boundary now rests on the setting the spike measured.
- Technical risk: low to medium. The setting applies to every feature's nodes;
  each step waits for its checkpoint write, a few milliseconds. The sibling
  sessions are told in the shared notes.
