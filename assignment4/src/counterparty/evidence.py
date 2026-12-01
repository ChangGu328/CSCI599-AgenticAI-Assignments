"""The structured facts of a vendor's answer, filled by code from the vendor's own records (ADR 0091, item 5).

The test-set specification (item A6) requires that the record facts gold rests on reach the desk in a
structured artifact filled by counterparty code, never written by the persona's model; the model words
the text part from these facts. The facts are keyed on the invoice the desk named (item A5): the
shipments that invoice billed, and nothing about another purchase order or another vendor.

- shipment_quantity: each shipment billed by the invoice, with its purchase order, delivery note and lines;
- unit_conversion: for each requested line (buyer item number and unit), the pack factor that the vendor's
  shipment line for that item and unit states; the stubborn persona answers one line per task and names
  the rest as unanswered, so the desk opens another round (check T-A2A-12);
- credit_memo: the credit memos that reference the invoice;
- bank_details: the vendor side holds no bank record here, so the answer says found false.
"""

from __future__ import annotations

from typing import Any

from .records import VendorRecords
from .rules import EvidenceRequest

EVIDENCE_KIND = "evidence/1"
ARTIFACT_NAME = "vendor-evidence"


async def build_facts(records: VendorRecords, request: EvidenceRequest, persona: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "countersign": EVIDENCE_KIND,
        "invoice_number": request.invoice_number,
        "topic": request.topic,
        "vendor_code": records.bound_vendor,
    }
    if request.topic == "shipment_quantity":
        shipments = await records.shipments_billed_by(request.invoice_number)
        return {**base, "found": bool(shipments), "shipments": [shipment.as_dict() for shipment in shipments]}
    if request.topic == "unit_conversion":
        shipments = await records.shipments_billed_by(request.invoice_number)
        asked = list(request.lines)
        answered_now = asked[:1] if persona == "stubborn" else asked
        conversions = []
        for line in answered_now:
            factor = next(
                (
                    shipment_line.units_per_pack
                    for shipment in shipments
                    for shipment_line in shipment.lines
                    if shipment_line.buyer_item_number == line.item_number
                    and shipment_line.uom == line.uom
                    and shipment_line.units_per_pack is not None
                ),
                None,
            )
            delivery_note = next(
                (
                    shipment.delivery_note_number
                    for shipment in shipments
                    for shipment_line in shipment.lines
                    if shipment_line.buyer_item_number == line.item_number and shipment_line.uom == line.uom
                ),
                None,
            )
            conversions.append(
                {
                    "item_number": line.item_number,
                    "uom": line.uom,
                    "units_per_pack": factor,
                    "delivery_note_number": delivery_note,
                }
            )
        unanswered = [{"item_number": line.item_number, "uom": line.uom} for line in asked[len(answered_now) :]]
        return {
            **base,
            "found": any(item["units_per_pack"] is not None for item in conversions),
            "conversions": conversions,
            "unanswered": unanswered,
        }
    if request.topic == "credit_memo":
        memos = await records.credit_memos_for(request.invoice_number)
        return {**base, "found": bool(memos), "credit_memos": [memo.as_dict() for memo in memos]}
    return {**base, "found": False}
