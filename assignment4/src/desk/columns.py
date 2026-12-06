"""Repair of a read whose line identifiers landed in the wrong columns (ADR 0130).

An invoice's text layer drops a column that is empty on every line: a layout that prints a delivery-note column
before the part number and the item number then shows only two identifiers under three headings, and a reader
that maps them by position puts the part number into the delivery notes and the item number into the part
number. The line then names no item of the vendor, and desk would look for an order that covers an unknown item.

The repair is deterministic and checked against the vendor's catalog in the ledger. A goods line is repaired only
when it names no catalog item by its item number or its part number, and exactly one catalog item has both its
item number and its part number among the identifiers the reader returned for that line. The line then carries
that item number and part number, and every other identifier it held becomes a delivery note, in the order read.
No value is invented or dropped: the line holds the same printed values as before, so the grounding check of the
upload (desk.safety.grounding) holds for the repaired facts exactly when it held for the read. Every other line,
and every line that is already identified or matches no item or several, is left as read.
"""

from __future__ import annotations

from collections.abc import Mapping

from .state import InvoiceFacts, InvoiceLine, LineKind


def repair_shifted_columns(facts: InvoiceFacts, catalog: Mapping[str, str]) -> tuple[InvoiceFacts, tuple[int, ...]]:
    """The facts with shifted identifier columns put back, and the numbers of the lines repaired.

    catalog maps each item number of the vendor's catalog to the vendor's part number for it."""
    parts = set(catalog.values())
    lines: list[InvoiceLine] = []
    repaired: list[int] = []
    for line in facts.lines:
        fixed = _repaired(line, catalog, parts)
        if fixed is None:
            lines.append(line)
        else:
            lines.append(fixed)
            repaired.append(line.line_number)
    if not repaired:
        return facts, ()
    body = facts.model_dump(mode="json")
    body["lines"] = [line.model_dump(mode="json") for line in lines]
    return InvoiceFacts.model_validate(body), tuple(repaired)


def _repaired(line: InvoiceLine, catalog: Mapping[str, str], parts: set[str]) -> InvoiceLine | None:
    if line.line_kind != LineKind.GOODS:
        return None
    item = None if line.item_number is None else str(line.item_number)
    part = None if line.vendor_part_number is None else str(line.vendor_part_number)
    if (item is not None and item in catalog) or (part is not None and part in parts):
        return None  # the line names a catalog item as read
    values = [value for value in (item, part, *(str(note) for note in line.delivery_note_numbers)) if value]
    present = set(values)
    matches = [
        (number, vendor_part)
        for number, vendor_part in catalog.items()
        if number in present and vendor_part in present and number != vendor_part
    ]
    if len(matches) != 1:
        return None
    number, vendor_part = matches[0]
    notes: list[str] = []
    for value in values:
        if value not in (number, vendor_part) and value not in notes:
            notes.append(value)
    body = line.model_dump(mode="json")
    body.update(item_number=number, vendor_part_number=vendor_part, delivery_note_numbers=notes)
    return InvoiceLine.model_validate(body)
