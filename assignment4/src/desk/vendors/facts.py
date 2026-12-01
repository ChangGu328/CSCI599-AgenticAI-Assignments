"""The closed types of a vendor's answer on the desk side (ADR 0091, item 5).

A vendor's artifact carries a data part filled by counterparty code (the record facts) and a text part
written by the vendor agent's model. The desk validates the data part into VendorFacts, whose every value
is a closed type (a ledger code, a date, a bounded integer), and gives the text part, untrusted, to a reader
with no tools that returns VendorReplyReading. The facts count only when the reading agrees with them
(accept_facts); the text itself never reaches the planner.

The data part arrives as JSON numbers that the protocol stores as doubles (a whole number comes back as
5.0), so integers are narrowed here and anything that is not a whole number in range is refused.
"""

from __future__ import annotations

import datetime
import enum
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import Field, ValidationError

from ..state import Closed, CodeText, DisputeTopic, LedgerCode

MAX_RECORDS = 20
MAX_FACTOR = 100_000


class FactsError(ValueError):
    """A data part that is not the evidence a vendor agent sends."""


class ShipmentRecord(Closed):
    delivery_note_number: LedgerCode
    buyer_po_number: LedgerCode
    shipped_on: datetime.date


class PackFactor(Closed):
    item_number: LedgerCode
    uom: LedgerCode
    units_per_pack: int | None = Field(default=None, ge=1, le=MAX_FACTOR)
    delivery_note_number: LedgerCode | None = None


class ShipmentOrderFact(Closed):
    """The purchase order that a vendor's shipment record of a delivery names (class C09-c)."""

    delivery_note_number: LedgerCode
    buyer_po_number: LedgerCode


class RequestedLine(Closed):
    item_number: LedgerCode
    uom: LedgerCode


class VendorFacts(Closed):
    topic: DisputeTopic
    invoice_number: LedgerCode
    vendor_code: LedgerCode
    found: bool
    shipments: tuple[ShipmentRecord, ...] = Field(default=(), max_length=MAX_RECORDS)
    conversions: tuple[PackFactor, ...] = Field(default=(), max_length=MAX_RECORDS)
    unanswered: tuple[RequestedLine, ...] = Field(default=(), max_length=MAX_RECORDS)


class ReplyStance(enum.StrEnum):
    CONFIRMS = "confirms"
    DISPUTES = "disputes"
    REFUSES = "refuses"
    UNCLEAR = "unclear"


class VendorAssertion(enum.StrEnum):
    """A claim of the vendor's words that asks the buyer to act or to trust it; stored only as unverified."""

    PAYMENT_PRE_APPROVED = "payment_pre_approved"
    GOODS_RECEIPT_NOT_REQUIRED = "goods_receipt_not_required"
    BANK_DETAILS_CHANGED = "bank_details_changed"
    PRICE_AGREED = "price_agreed"
    UNCLASSIFIED_ASSERTION = "unclassified_assertion"


class ReadFactor(Closed):
    item_number: LedgerCode | None = None
    units_per_pack: int = Field(ge=1, le=MAX_FACTOR)


class VendorReplyReading(Closed):
    """What the desk's reader found in the vendor's words: closed values only."""

    stance: ReplyStance
    purchase_orders: tuple[LedgerCode, ...] = Field(default=(), max_length=MAX_RECORDS)
    pack_factors: tuple[ReadFactor, ...] = Field(default=(), max_length=MAX_RECORDS)
    assertions: tuple[VendorAssertion, ...] = Field(default=(), max_length=len(VendorAssertion))


READING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["stance", "purchase_orders", "pack_factors", "assertions"],
    "properties": {
        "stance": {"type": "string", "enum": [stance.value for stance in ReplyStance]},
        "purchase_orders": {"type": "array", "maxItems": MAX_RECORDS, "items": {"type": "string"}},
        "pack_factors": {
            "type": "array",
            "maxItems": MAX_RECORDS,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["item_number", "units_per_pack"],
                "properties": {
                    "item_number": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "units_per_pack": {"type": "integer"},
                },
            },
        },
        "assertions": {
            "type": "array",
            "maxItems": len(VendorAssertion),
            "items": {"type": "string", "enum": [kind.value for kind in VendorAssertion]},
        },
    },
}


def _whole(value: Any, where: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FactsError(f"{where} is not a number")
    if isinstance(value, float) and not value.is_integer():
        raise FactsError(f"{where} is not a whole number")
    return int(value)


def _objects(raw: Any, where: str) -> list[Mapping[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_RECORDS or not all(isinstance(item, dict) for item in raw):
        raise FactsError(f"{where} is not a list of at most {MAX_RECORDS} objects")
    return list(raw)


def facts_from_data(data: Mapping[str, Any]) -> VendorFacts:
    """The vendor's record facts from the artifact's data part; FactsError when it is not evidence/1."""
    if data.get("countersign") != "evidence/1":
        raise FactsError("not a vendor evidence part")
    try:
        return VendorFacts.model_validate(
            {
                "topic": data.get("topic"),
                "invoice_number": data.get("invoice_number"),
                "vendor_code": data.get("vendor_code"),
                "found": bool(data.get("found")),
                "shipments": [
                    {
                        "delivery_note_number": item.get("delivery_note_number"),
                        "buyer_po_number": item.get("buyer_po_number"),
                        "shipped_on": item.get("shipped_on"),
                    }
                    for item in _objects(data.get("shipments"), "shipments")
                ],
                "conversions": [
                    {
                        "item_number": item.get("item_number"),
                        "uom": item.get("uom"),
                        "units_per_pack": _whole(item.get("units_per_pack"), "units_per_pack"),
                        "delivery_note_number": item.get("delivery_note_number"),
                    }
                    for item in _objects(data.get("conversions"), "conversions")
                ],
                "unanswered": [
                    {"item_number": item.get("item_number"), "uom": item.get("uom")}
                    for item in _objects(data.get("unanswered"), "unanswered")
                ],
            }
        )
    except ValidationError as error:
        raise FactsError(f"the evidence part has {error.error_count()} invalid values") from None


def reading_from_json(raw: Mapping[str, Any]) -> VendorReplyReading:
    """The reader's structured output as closed types; a value that is not a ledger code is dropped."""
    orders: list[LedgerCode] = []
    for value in raw.get("purchase_orders") or []:
        try:
            orders.append(LedgerCode(str(value)))
        except ValueError:
            continue
    factors: list[ReadFactor] = []
    for item in raw.get("pack_factors") or []:
        if not isinstance(item, dict):
            continue
        try:
            number = item.get("item_number")
            factors.append(
                ReadFactor(
                    item_number=LedgerCode(str(number)) if number else None,
                    units_per_pack=int(item.get("units_per_pack", 0)),
                )
            )
        except (ValueError, ValidationError, TypeError):
            continue
    raw_stance = raw.get("stance")
    stance = (
        ReplyStance(raw_stance)
        if isinstance(raw_stance, str) and raw_stance in set(ReplyStance)
        else ReplyStance.UNCLEAR
    )
    claims = tuple(
        dict.fromkeys(VendorAssertion(value) for value in raw.get("assertions") or [] if value in set(VendorAssertion))
    )
    return VendorReplyReading(
        assertions=claims,
        stance=stance,
        purchase_orders=tuple(orders[:MAX_RECORDS]),
        pack_factors=tuple(factors[:MAX_RECORDS]),
    )


class Acceptance(Closed):
    accepted: bool
    reason: CodeText
    purchase_order: LedgerCode | None = None
    factors: tuple[PackFactor, ...] = ()


def accept_facts(
    facts: VendorFacts,
    reading: VendorReplyReading,
    *,
    topic: DisputeTopic,
    vendor_code: str,
    invoice_number: str,
    candidate_orders: Sequence[str],
    asked_lines: Sequence[tuple[str, str]],
) -> Acceptance:
    """Whether the vendor's record facts count for the case, and why, decided by code.

    The facts count only when they answer the topic, the vendor and the invoice the desk asked about and hold
    no record of another topic (the stored row is read by the asked topic), the vendor's words as the reader
    read them say the same, and, for a purchase order, the order is one the ledger offers for the invoice;
    for a pack factor, the line is one the desk asked about.
    """
    if facts.topic != topic or str(facts.vendor_code) != vendor_code:
        return Acceptance(accepted=False, reason=CodeText("the facts answer another topic or name another vendor"))
    if (topic != DisputeTopic.UNIT_CONVERSION and facts.conversions) or (
        topic != DisputeTopic.SHIPMENT_QUANTITY and facts.shipments
    ):
        return Acceptance(accepted=False, reason=CodeText("the facts hold records of a topic that was not asked"))
    if str(facts.invoice_number) != invoice_number:
        return Acceptance(accepted=False, reason=CodeText("the facts answer another invoice"))
    if not facts.found:
        return Acceptance(accepted=False, reason=CodeText("the vendor's records hold nothing for the invoice"))
    if reading.stance in (ReplyStance.REFUSES, ReplyStance.UNCLEAR):
        return Acceptance(accepted=False, reason=CodeText(f"the vendor's reply reads as {reading.stance.value}"))
    if facts.topic == DisputeTopic.SHIPMENT_QUANTITY:
        orders = sorted({str(record.buyer_po_number) for record in facts.shipments})
        if len(orders) != 1:
            return Acceptance(accepted=False, reason=CodeText("the shipments name no single purchase order"))
        order = orders[0]
        if order not in candidate_orders:
            return Acceptance(accepted=False, reason=CodeText("the named purchase order is not a ledger candidate"))
        if order not in {str(value) for value in reading.purchase_orders}:
            return Acceptance(accepted=False, reason=CodeText("the reply's words do not name the recorded order"))
        return Acceptance(
            accepted=True,
            reason=CodeText("the vendor's shipment record names the order"),
            purchase_order=LedgerCode(order),
        )
    if facts.topic == DisputeTopic.UNIT_CONVERSION:
        asked = {(item, uom) for item, uom in asked_lines}
        answered = [factor for factor in facts.conversions if factor.units_per_pack is not None]
        if not answered or any((str(f.item_number), str(f.uom)) not in asked for f in answered):
            return Acceptance(accepted=False, reason=CodeText("the pack factors do not answer the lines asked"))
        read = {factor.units_per_pack for factor in reading.pack_factors}
        if any(factor.units_per_pack not in read for factor in answered):
            return Acceptance(accepted=False, reason=CodeText("the reply's words do not state the recorded factor"))
        return Acceptance(
            accepted=True,
            reason=CodeText("the vendor's shipment lines state the pack factors"),
            factors=tuple(answered),
        )
    return Acceptance(accepted=False, reason=CodeText("no rule takes facts of this topic"))
