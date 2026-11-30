# ADR 0086: A Thread Whose Step Holds Writes but No Checkpoint Is Still Open

- Captured at (UTC): 2026-11-30T22:41:31Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z); the
  third fix of a failure that the M6 crash drill found. It adds to ADR 0084.
- Milestone: M6 (checks T-HITL-06 and T-HITL-07; T-DEP-03 of M3 uses the same
  functions).
- Source: plan Section 5; `src/desk/casework.py`;
  `planning/evidence/m6-t-hitl-07-crash-attempt-e9ad9e90-20261130.json`.

## Context

With the drill of ADR 0085 desk was killed while the database held the write of
the request node's results, the request row being committed. Both paying trials
failed: one decision and one payment, as before, but two requests and a case
that stayed at waiting_approval. The database had committed the node's writes,
and the step's checkpoint was missing. The library's state snapshot leaves a
node out of `next` once its writes are stored, so desk read a thread that ended:
its tick started the case again from the upload on the same thread, with plan
version 2 and a second request. The window is the time between the two writes,
after every node.

## Decision

1. `desk.casework.open_nodes` names the nodes of the step the thread stands at
   from the snapshot's tasks, which hold such a node too. The tick and the
   resume continue the thread from there: the stored writes are applied and
   the node does not run again.
2. A test stores the writes and refuses the checkpoint; it failed before the
   change on both paths, the tick and the resume.
3. The drill was stopped by hand after the second failed trial; its log so far
   is kept as an attempt. Every M6 check that drives the services runs again on
   the fixed build. The ablation on `52008bd9` stays valid as ADR 0084, item 4,
   says.

## Alternatives

- Refuse a start on a thread that has a checkpoint: it would also refuse the
  restart of a parked case, which is meant to start again.

## Consequences

- Grading risk: low; a fault that would have left a paid case open is fixed and
  measured.
- Technical risk: low. A thread that ended has no tasks, so the two readings
  differ in this window only.
