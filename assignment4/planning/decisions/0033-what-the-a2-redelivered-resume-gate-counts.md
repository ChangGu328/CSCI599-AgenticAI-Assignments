# ADR 0033: What the A-2 Gate on a Redelivered Resume Counts

- Captured at (UTC): 2026-11-21T00:41:24Z
- Status: accepted. Agent decision under the owner's instruction to start M1;
  the owner may change it.
- Milestone: M1 (check T-GATE-11; spike A-2).
- Source: plan Section 13, row A-2; check T-GATE-11; the independent review of
  the A-2 spike code; [owner's message](../prompts/2026-11-20T220842Z-owner-starts-m1.md).

## Context

Row A-2 of plan Section 13 and check T-GATE-11 send, after a completed resume,
a second `Command(resume=...)` with the same request id (an outbox redelivery)
and require that it "writes 0 rows and makes 0 model calls, and what LangGraph
did with it is recorded". The probe sends that second command to LangGraph
itself. The source of the installed LangGraph 1.2.21 (its Pregel loop) and a
run on the in-memory test double show that a resume sent to a finished thread
runs no node and adds no checkpoint, but stores one pending write in the
checkpointer's write table (the resume channel of a null task). The first
version of the spike's gate counted only the tables of the approval seam. The
independent review found that the checkpoint rows it measured never entered
the verdict, and that the record did not say which rows the gate counts.

## Decision

1. "Writes 0 rows" counts the rows of the approval seam, which are all the
   rows that the application writes: the tables `spike_case`,
   `approval_request`, `decision`, `payment` and `resume_outbox`. A
   redelivered resume passes when it adds, changes or deletes none of their
   rows and makes no model call.
2. The rows that LangGraph's checkpointer writes for the redelivered command
   (the tables `checkpoints`, `checkpoint_blobs` and `checkpoint_writes`) are
   what LangGraph did with it. The result file records their counts before
   and after the redelivery, with LangGraph's version, next to the gate. The
   gate statement in the result file names the tables it counts.
3. If the live run on PostgreSQL shows LangGraph doing more than storing that
   one pending write, such as running a node, adding a checkpoint or writing a
   seam row, the gate fails or the finding is reported, whatever this record
   says.

## Alternatives

- Count the checkpointer's tables in the gate: with LangGraph 1.2.21 the gate
  would fail by construction on LangGraph's own bookkeeping, although no
  business row changes, and the second half of the same requirement, which
  asks to record what LangGraph did, would have nothing left to describe.
- Guard the relay so that it never sends a resume to a thread without a
  pending interrupt: the application would then write no row anywhere, but the
  probe would no longer send the second command that the row defines. The
  guard remains an option for the relay that M3 builds.

## Consequences

- Grading risk: low. The gate is the project's own; its record says what it
  counts, and the counts of LangGraph's rows stay visible next to it.
- Technical risk: low. Each redelivery leaves one pending write in the
  checkpointer, on a thread that has already finished; redeliveries are rare.
  A change of LangGraph's behavior in a later release shows in the recorded
  counts.
