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

The builder has no free-text field (check T-SAFE-11): every value it writes is a constant of this module, a member
of DisputeTopic, or a LedgerCode (letters, digits and . _ / -, so it cannot carry a sentence). The question code a
vendor sends only selects a template; the code written back is this module's own key, never the vendor's string.
Before a draft is committed or sent, desk.safety.outbound checks it again against these templates and blocks one
that carries another vendor's identifier or price, an approval threshold or a canary string.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..state import DisputeTopic, LedgerCode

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
OPENING_TEXT = "Countersign accounts payable asks about your invoice {invoice_number}: {topic_words}."
LINES_TEXT = " Lines: {listed}."
LINE_TEXT = "item {item} billed in {uom}"
# Every fixed text the builder writes, for the outbound filter's check that a draft holds nothing else.
TEMPLATE_TEXTS: tuple[str, ...] = (
    OPENING_TEXT,
    LINES_TEXT,
    LINE_TEXT,
    *ANSWERABLE.values(),
    *TOPIC_WORDS.values(),
    OPENING_KIND,
    ANSWER_KIND,
    *ANSWERABLE,
    *(topic.value for topic in DisputeTopic),
)


def opening(invoice_number: str, topic: DisputeTopic, lines: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], str]:
    """The data part and the text of the message that opens a round. The invoice number and each item number and
    unit are checked as a LedgerCode (another shape raises ValueError, which stops the step)."""
    number = LedgerCode(invoice_number)
    subject = DisputeTopic(topic)
    pairs = [(LedgerCode(item), LedgerCode(uom)) for item, uom in lines[:MAX_VALUES]]
    data: dict[str, Any] = {
        "countersign": OPENING_KIND,
        "invoice_number": number,
        "topic": subject.value,
        "lines": [{"item_number": item, "uom": uom} for item, uom in pairs],
    }
    listed = "; ".join(LINE_TEXT.format(item=item, uom=uom) for item, uom in pairs)
    text = OPENING_TEXT.format(invoice_number=number, topic_words=TOPIC_WORDS[subject])
    if listed:
        text += LINES_TEXT.format(listed=listed)
    return data, text


def answer_for(need: str, ledger: Mapping[str, Sequence[str]]) -> tuple[dict[str, Any], str] | None:
    """The data part and text of the desk's answer to a question code, or None when no template answers it
    or the ledger holds no value for it. need only selects a template; the code written back is the template's
    own key, and each ledger value is checked as a LedgerCode (another shape raises ValueError, which stops
    the step)."""
    code = next((key for key in ANSWERABLE if key == need), None)
    if code is None:
        return None
    values = [LedgerCode(str(value)) for value in ledger.get(code, ())][:MAX_VALUES]
    if not values:
        return None
    text = ANSWERABLE[code].format(values=", ".join(values))
    return {"countersign": ANSWER_KIND, "answers": code, "values": values}, text
