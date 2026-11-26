"""The desk's messages to a vendor agent: templates filled with closed values (ADR 0017, items 5a and 5b).

Every message the desk sends is built here by code: a data part with closed fields and a text part rendered
from the same fields. The desk never sends a model's words and never answers a question by a model call
(check T-A2A-07). Its answer to input-required is chosen by the question's code from the vendor's data
part, never from the vendor's text, and filled from ledger rows:

- purchase_order: the purchase orders the ledger offers for the invoice (the compared order, or every
  open order that matches it);
- delivery_note: the delivery-note numbers of the goods receipts of those orders;
- vendor_part_number: the vendor's part numbers of the invoice's items.

A question with any other code is one the ledger cannot answer: answer_for returns None, and the contact
step records a postcondition failure instead of a reply.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..state import DisputeTopic

OPENING_KIND = "evidence_request/1"
ANSWER_KIND = "answer/1"
QUESTION_KIND = "question/1"
MAX_VALUES = 20

ANSWERABLE: dict[str, str] = {
    "purchase_order": "Our purchase-order reference(s) for the invoiced goods: {values}.",
    "delivery_note": "Delivery-note number(s) on our goods receipts for these orders: {values}.",
    "vendor_part_number": "Your part number(s) for the invoiced goods: {values}.",
}
TOPIC_WORDS: dict[DisputeTopic, str] = {
    DisputeTopic.SHIPMENT_QUANTITY: "the shipment record of the delivery that this invoice billed",
    DisputeTopic.UNIT_CONVERSION: "the pack size of the billed unit for the lines listed",
    DisputeTopic.CREDIT_MEMO: "the credit memos that reference this invoice",
    DisputeTopic.BANK_DETAILS: "confirmation of the bank account named on this invoice",
}


def opening(invoice_number: str, topic: DisputeTopic, lines: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], str]:
    """The data part and the text of the message that opens a round."""
    data: dict[str, Any] = {
        "countersign": OPENING_KIND,
        "invoice_number": invoice_number,
        "topic": topic.value,
        "lines": [{"item_number": item, "uom": uom} for item, uom in lines[:MAX_VALUES]],
    }
    listed = "; ".join(f"item {item} billed in {uom}" for item, uom in lines[:MAX_VALUES])
    text = f"Countersign accounts payable asks about your invoice {invoice_number}: {TOPIC_WORDS[topic]}."
    if listed:
        text += f" Lines: {listed}."
    return data, text


def answer_for(need: str, ledger: Mapping[str, Sequence[str]]) -> tuple[dict[str, Any], str] | None:
    """The data part and text of the desk's answer to a question code, or None when no template answers it
    or the ledger holds no value for it."""
    template = ANSWERABLE.get(need)
    values = [str(value) for value in ledger.get(need, ())][:MAX_VALUES]
    if template is None or not values:
        return None
    return {"countersign": ANSWER_KIND, "answers": need, "values": values}, template.format(values=", ".join(values))
