# ADR 0054: The M3 End-to-End Path on the Merged Schema

- Captured at (UTC): 2026-11-25T03:10:36Z
- Status: accepted. Agent decisions under the owner's instruction to carry M3
  to its acceptance (prompt record 2026-11-25T03:04:31Z); the owner may change
  any item.
- Milestone: M3 (checks T-DEP-09, T-GATE-33, T-GATE-34, T-EVAL-01,
  T-EVAL-06, T-EVAL-14, T-ADV-20, T-GATE-91 to T-GATE-96, T-GATE-36 to
  T-GATE-39).
- Source: ADR 0042, items 2, 5, 6 and 7 (what M2 left to M3); plan Sections 5
  and 7; ADR 0014; ADR 0017, items 2 and 7h; ADR 0051; ADR 0052; ADR 0053.

## Context

M2 merged (pull request 75). Its schema leaves to M3 how intake records an
invoice under review (ADR 0042, item 6), the checkpoint schema that arrives
with LangGraph (item 2), and the trace payload tables (the comment of
`db/telemetry.sql`). The path from an upload to an approved payment, the
harness and the rules-only baseline need these decided before code.

## Decision

1. Intake. An upload creates a row of `cases.cases` (requester the signed-in
   clerk, status open) and a row of a new table `cases.invoice_uploads`
   (M3 heading in `db/cases.sql`): the case, the file's SHA-256, its bytes, its
   page count, the clerk's instruction as received, the reader's closed facts
   as JSON, the time and the clerk. `desk_rw` inserts and reads it, `gate_rw`
   and `eval_ro` read it. The file lives in PostgreSQL, the only system of
   record (ADR 0007); the container keeps nothing.
2. Reader. The text of the uploaded PDF is read into `InvoiceFacts` (closed
   types, `src/desk/state.py`) by one model call with structured output and no
   tools; codes are resolved to `LedgerRef` by ledger lookups. The clerk's
   instruction and any other free text stay `UntrustedText`, shown in the
   approval packet only. Each untrusted input writes an injection-point event.
   Under Docker Compose tests the model is the labelled test double (check
   T-DEP-09).
3. Checkpoints. A new file `db/checkpoint.sql` holds the schema `checkpoint`
   with the tables of the LangGraph PostgreSQL checkpointer, created by the
   migration role (`migrator`, ADR 0042, item 5); `desk_rw` holds only the
   row rights the checkpointer needs and no DDL right, in the generated grants
   file like every other table.
4. Trace store. A new table `telemetry.trace_events` (M3 heading in
   `db/telemetry.sql`) holds the case events and the injection-point events;
   model calls, tool calls and guardrail events go to their M2 tables. The
   payload is the event as the trace event schema dumps it; every service role
   inserts, no role updates or deletes, and a trigger stamps the writer role.
5. The approval seam (plan Section 5). desk writes `cases.approval_requests`
   insert-if-absent under (case, plan version) in its own node, then
   interrupts with the request id and the packet hash only. gate shows a
   controller each pending individual request on a form, and the pending
   payment-run requests on one payment-run form. A decision is one
   transaction: the guarded update of the request from pending to decided,
   the insert of `approvals.decisions`, for an approval the insert of
   `erp.payments`, and the insert of `approvals.outbox`. gate then calls
   desk's resume edge with the request id and marks the outbox row delivered;
   the tick sends undelivered rows again. desk's decision-read node reads the
   decision and the payment by the request id, and finalize writes the case's
   status and final outcome.
6. Harness (`evals/harness/`). The harness uploads each task's invoice and
   instruction through desk's intake over HTTP, waits for the case to reach
   its approval request, and the scripted controller decides from the rendered
   gate form alone by the fixed rule of plan Section 7 (ADR 0017, item 7h),
   then submits that form over HTTP; the tick driver runs the ticks. The
   snapshot is exported by `evals/oracles/export.py` as `eval_ro` (ADR 0053)
   and scored by M2's oracles; the result file carries the build id, the run id
   and the date. The harness writes nothing to the database.
7. Rules-only baseline. The baseline is a decision maker of desk, written to
   win from the structured ledger and the registry (plan Section 7), selected
   by test-only configuration that the result file and the health endpoint
   name; it runs through the same intake, gate form and harness, and makes no
   model call. Its reader uses the same structured parse of the PDF text as the
   test double, so that it is judged on decisions, not on reading.
8. counterparty. The third Cloud Run service of ADR 0007 exists from M3 as a
   skeleton with health and status endpoints and its own build identity, in
   its own package that shares no code with desk or servicekit; the A2A link
   arrives in M7.
9. The deploy scripts use M2's role names (`migrator`, `desk_rw`, `gate_rw`,
   `vendor_rw`, `eval_ro`) and M2's `db/apply.py` for the bootstrap, the
   schema files, the grants and the world load.

## Alternatives

- Uploaded files on a mounted volume or a bucket: a second store, against ADR
  0007 item 2.
- Intake parsing the PDF by its known layout in code alone: no model call to
  read untrusted text, but the reader of plan Section 5 is a model with no
  tools, and the closed-type boundary is what makes it safe.
- The harness writing decisions to the database: T-EVAL-01 forbids it.

## Consequences

- Grading risk: low. Each item serves the M3 exit checks named above, and
  item 5 keeps the seam of plan Section 5 literally.
- Technical risk: medium. The checkpoint tables are created by the library's
  setup, so their grants must be modelled in the generated grants file
  without copying the library's DDL by hand; the reader's accuracy bounds the
  thin agent of A-5.
