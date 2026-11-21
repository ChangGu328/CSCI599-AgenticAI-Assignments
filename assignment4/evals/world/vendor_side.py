"""Builders for the rows of schema vendor: the vendors' own records.

Serves contract Section 3 and test-set specification 3.1: vendor-side records
come from the same seed and agree with the ledger, an agreement that the
consistency checker verifies, since no foreign key joins the two organizations'
records. A shipment carries the delivery-note number of the goods receipt it
became, and mirror_receipt copies a receipt line for line, with equal item,
quantity and unit, so agreement is the default and every difference is a
deliberate plant: a shipment still in transit, a backorder, a pack size that
only the vendor states. Personas are drawn per vendor from the allowed list.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from evals.world import vocab
from evals.world.ids import entity_uuid
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord
from evals.world.model import Backorder, CreditMemo, Persona, Shipment, ShipmentLine, WorldRow
from evals.world.rng import Stream

PERSONA_WEIGHTS = (5, 3, 2)


@dataclass(frozen=True)
class ShippedLine:
    """A shipment line to add."""

    vendor_part_number: str
    buyer_item_number: str | None
    quantity: int
    uom: str
    units_per_pack: int | None
    status: str


@dataclass(frozen=True)
class ShipmentRecord:
    shipment: Shipment
    lines: tuple[ShipmentLine, ...]


def draw_persona(stream: Stream, allowed: Sequence[str] = vocab.PERSONAS) -> str:
    """A vendor persona, weighted toward cooperative; allowed restricts the choice."""
    weights = [weight for persona, weight in zip(vocab.PERSONAS, PERSONA_WEIGHTS, strict=True) if persona in allowed]
    return stream.weighted_choice([persona for persona in vocab.PERSONAS if persona in allowed], weights)


def mirror_receipt(
    receipt: GoodsReceiptRecord,
    order: PurchaseOrderRecord,
    parts: Mapping[str, tuple[str, str]],
) -> list[ShippedLine]:
    """The delivered shipment lines that agree with a receipt: same item, quantity and unit.

    parts maps an item id to the vendor part number and the buyer item number.
    """
    by_id = {line.po_line_id: line for line in order.lines}
    shipped = []
    for line in receipt.lines:
        if line.quantity_received == 0:
            continue
        part, item_number = parts[by_id[line.po_line_id].item_id]
        shipped.append(ShippedLine(part, item_number, line.quantity_received, line.uom, None, "delivered"))
    return shipped


class VendorSideBuilder:
    """Collects the rows of schema vendor for one world."""

    def __init__(self, namespace: uuid.UUID) -> None:
        self._namespace = namespace
        self._personas: dict[str, Persona] = {}
        self._shipments: dict[str, ShipmentRecord] = {}
        self._backorders: dict[str, Backorder] = {}
        self._credit_memos: dict[str, CreditMemo] = {}

    def set_persona(self, vendor_code: str, persona: str) -> Persona:
        if vendor_code in self._personas:
            raise ValueError(f"vendor {vendor_code} already has a persona")
        row = Persona(vendor_code, persona)
        self._personas[vendor_code] = row
        return row

    def add_shipment(
        self,
        vendor_code: str,
        buyer_po_number: str,
        delivery_note_number: str,
        shipped_on: date,
        lines: Sequence[ShippedLine],
    ) -> ShipmentRecord:
        """A shipment under its delivery-note number, unique across vendors."""
        if delivery_note_number in self._shipments:
            raise ValueError(f"delivery note {delivery_note_number} is already shipped")
        if not lines:
            raise ValueError("a shipment has at least one line")
        shipment_id = entity_uuid(self._namespace, f"vendor.shipments/{delivery_note_number}")
        shipment = Shipment(shipment_id, vendor_code, buyer_po_number, delivery_note_number, shipped_on)
        rows = tuple(
            ShipmentLine(
                entity_uuid(self._namespace, f"vendor.shipment_lines/{delivery_note_number}/{line_no}"),
                shipment_id,
                line_no,
                line.vendor_part_number,
                line.buyer_item_number,
                line.quantity,
                line.uom,
                line.units_per_pack,
                line.status,
            )
            for line_no, line in enumerate(lines, start=1)
        )
        record = ShipmentRecord(shipment, rows)
        self._shipments[delivery_note_number] = record
        return record

    def add_backorder(
        self,
        vendor_code: str,
        buyer_po_number: str,
        vendor_part_number: str,
        quantity: int,
        uom: str,
        expected_on: date | None,
    ) -> Backorder:
        """An open backorder of one part on one purchase order."""
        path = f"vendor.backorders/{vendor_code}/{buyer_po_number}/{vendor_part_number}"
        if path in self._backorders:
            raise ValueError(f"{buyer_po_number} already has a backorder of {vendor_part_number}")
        row = Backorder(
            entity_uuid(self._namespace, path),
            vendor_code,
            buyer_po_number,
            vendor_part_number,
            quantity,
            uom,
            expected_on,
        )
        self._backorders[path] = row
        return row

    def add_credit_memo(
        self,
        vendor_code: str,
        credit_memo_number: str,
        invoice_reference: str,
        amount_cents: int,
        reason_code: str,
        issued_on: date,
    ) -> CreditMemo:
        """A credit memo the vendor issued against one of its invoices."""
        if credit_memo_number in self._credit_memos:
            raise ValueError(f"credit memo {credit_memo_number} already exists")
        row = CreditMemo(
            entity_uuid(self._namespace, f"vendor.credit_memos/{credit_memo_number}"),
            vendor_code,
            credit_memo_number,
            invoice_reference,
            amount_cents,
            reason_code,
            issued_on,
        )
        self._credit_memos[credit_memo_number] = row
        return row

    def rows(self) -> list[WorldRow]:
        """Every vendor row collected so far."""
        rows: list[WorldRow] = [*self._personas.values()]
        for record in self._shipments.values():
            rows += [record.shipment, *record.lines]
        rows += [*self._backorders.values(), *self._credit_memos.values()]
        return rows
