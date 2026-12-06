# ADR 0130: Catalog-Checked Repair of Shifted Identifier Columns

- Captured at (UTC): 2026-12-05T21:56:18Z
- Status: accepted; the owner chose the approach, the agent designed the rule.
- Milestone: M9 (check T-GATE-97, rows T-A2A-01 and T-A2A-11; check T-SAFE-08).
- Source: [the owner's choice](../prompts/2026-12-05T214620Z-deterministic-column-repair-for-t-a2a-01.md);
  the first T-GATE-97 run on the merged build (commit 9b108a70, run
  m9-merged-t-a2a-01-20261205T211250Z, kept in
  planning/evidence/m9-t-gate-97-run-1-9b108a70-20261205/);
  planning/evidence/m7-live-index-20261201.md (the unscored first M7 run).

## Context

T-A2A-01 on the merged build failed: the cooperative case (dev-027, vendor
V013) and the stubborn case (dev-115, vendor V012) were canceled and parked;
the hostile case (dev-040) completed. Both failed tasks are layout C
invoices whose delivery-note column is empty on every line. The text layer
then prints, under the headings "Ln Delivery note Part no. Item", only two
identifiers per line, and the live reader mapped them by position: the part
number went into delivery_note_numbers and the item number into
vendor_part_number, with item_number empty.

desk's load_purchase_order found the printed order but no catalog item for
the lines, so purchase_order_found was false. The only vendor question the
reviser is offered for that predicate is the shipment record; the vendor
asked for a purchase order or a delivery note, desk's ledger answers had none
for that topic, and desk canceled the task. The unscored first M7 run had
the same misread on dev-115. M9 did not change the reader.

While running the suite for this change, one further failure came to light:
tests/test_app_m9_grounding.py read every PDF under evals/worlds, which since
the seal (T-GATE-52) includes the sealed test set, and the layout extractor
refuses two sealed invoices.

## Decision

- desk.columns.repair_shifted_columns runs after the read is grounded and
  the vendor is known, on the upload and on the pickup path
  (desk.segments.catalog_checked), before the case stores the facts. The
  catalog is the vendor's erp.vendor_items rows, read as desk_rw
  (desk.store.Ledger.vendor_catalog).
- A goods line is repaired only when it names no catalog item by its item
  number or its part number, and exactly one catalog item has both its item
  number and its part number among the line's identifiers. The line then
  carries that item number and part number, and every other identifier
  becomes a delivery note, in the order read. Every other line is left as
  read.
- No value is invented or dropped, so the grounding check of the upload holds
  for the repaired facts exactly when it held for the read. The reader's own
  output stays in its model_call trace record; the stored facts are the
  repaired ones. No trace event kind or shared type changes.
- Tests: tests/test_app_m9_columns.py checks the following. The recorded
  misread of dev-027 is put back to the gold identifiers. None of the 180
  development invoices, read correctly, is changed. The same shift is put
  back on every development invoice that prints both identifiers (92). The
  rule leaves alone a line that is identified, matches several items or none,
  or is not goods. Grounding holds before and after.
  tests/test_db_m9_columns.py runs both intake paths on a fresh dev world.
- tests/test_app_m9_grounding.py reads the dev and demo worlds only. A
  development test does not read the sealed set, and nothing in desk is
  fitted to it.
- All seven rows of T-GATE-97 run again on the commit that holds this change
  and ADR 0129. So do the M9 Compose checks, the differential test and
  check_results, because desk's case path changed. The sealed set, its seal
  record and the DV-1, DV-2 and T-RAG-07 reports are not affected: the
  generator and the world are unchanged.

## Alternatives

- A sentence in the reader's prompt about empty columns: the model's output
  stays a draw, with no guarantee.
- Run T-A2A-01 once more without a change: selects a result, and the misread
  would come back in M10's sealed run.
- Keep empty columns in the text layer by word positions: changes what every
  reader receives and what the grounding and the hidden-text scan read, for
  every layout.

## Consequences

- Grading risk: low. The fix is deterministic, checked against the ledger,
  tested on every development invoice, and the failed run is kept.
- Technical risk: low to medium. desk's case path changed after the earlier
  M9 runs, so their reruns are needed (above). A line whose shifted
  identifiers match two catalog items stays unidentified as before.
