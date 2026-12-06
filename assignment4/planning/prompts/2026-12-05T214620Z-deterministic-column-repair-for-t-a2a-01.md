# The Owner Chooses a Deterministic Column Repair for the T-A2A-01 Misread

- Captured at (UTC): 2026-12-05T21:46:20Z
- Source: the owner, in this M9 session; an answer chosen on one question the
  agent asked in Chinese after the first T-GATE-97 run on the merged build.
- Capture mode: faithful English translation of the question and of the
  option the owner chose.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M9 (check T-GATE-97, rows T-A2A-01 and T-A2A-11).
- Authority: explicit owner decision.
- Working branch: `a4/m9-safety`.

## Translated request

Question, as asked: "T-A2A-01 of T-GATE-97 did not pass. Cause: the delivery
note column of a layout C invoice is empty, so the column disappears from the
text layer, and the model that reads the invoice shifted the columns left: the
part number went into the delivery note field and the item number into the
part number field. desk could not identify the item, judged the order not
found, and asked the vendor for the shipment record; the document the vendor
asked for is not in the ledger, so the task was canceled. M7 met this once
too; M9 did not introduce it. How should it be handled?"

The owner chose: "Deterministic fix (recommended)", whose option text read:
"desk adds a catalog check after reading the invoice: when a line's item is
not identified but the printed values, moved to other columns, match exactly
the item number and the part number of one item in that vendor's catalog, the
columns are corrected (only values printed on the page are used; the grounding
check of guardrail 6 is unchanged). It needs tests and ADR 0130, and a rerun
on the new commit of the Compose checks, the differential test and all 7 rows
of T-GATE-97, paid about USD 0.15, total spend still within the USD 3.00 cap.
Lowest grading risk; layout C invoices with an empty column in the sealed test
set benefit too. Technical risk: application code changes, about 2 to 3 hours
of reruns, 5 days before the deadline."

The other options offered were: change only the reader prompt (a sentence to
leave empty columns empty and match columns by format; small, but the model
output stays random, no guarantee; medium grading risk; also a rerun), and no
code change, one more draw of T-A2A-01 (about USD 0.01, both results
recorded; cheapest, but it selects a result, the problem remains for M10's
sealed run; high grading risk).

## Agent interpretation

- Add a deterministic, catalog-checked repair of a shifted column read in
  desk after the invoice read and before any step uses the lines; it uses only
  values the reader returned from the page, and the grounding check of
  guardrail 6 still runs on the result. Unit tests for the repair and for a
  line it must leave alone; ADR 0130 (ADR 0129 is taken by the T-HITL-13
  harness wait fix in the same unit).
- Rerun on the new commit: the M9 Compose checks, the differential injection
  test, all 7 rows of T-GATE-97 (paid, local Compose only, within the USD 3.00
  cap already granted), then check_results on the final commit.
- Record the first T-GATE-97 run (5 of 7 rows) as evidence, not discarded.
- Nothing else is granted by this answer: no push, PR, merge, cloud action or
  lock change.
