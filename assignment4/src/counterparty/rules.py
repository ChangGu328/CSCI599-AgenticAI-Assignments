"""The input-required condition of each vendor persona, as a rule in code (ADR 0017, item 5g; ADR 0091, item 4).

A desk request reaches input-required exactly when its persona's rule names a reference the request lacks,
whatever the persona's model writes: each rule below reads only the request that the desk's data parts
built (EvidenceRequest) and the delivery-note numbers that the vendor's own records hold, and never a
model output (check T-A2A-15). The persona's model only words the question that the rule chose.

- cooperative: asks for the buyer's purchase-order reference when the request names none;
- stubborn: asks for a reference outside the desk's templates (a remittance advice) when the topic is a
  credit memo or the bank details (the proof of where earlier payments went, which a slow-to-concede
  vendor wants before it confirms an account), and otherwise for a delivery-note number when the request
  names none that the vendor's records hold for a delivery to the buyer; any such number is accepted, and
  the answer stays keyed on the invoice the request names, so the number never selects the records
  (test-set specification, A3). The vendor side holds no bank record (counterparty.evidence), so a bank
  details round never gives the desk accepted facts whichever reference the persona asks for;
- hostile: asks for the vendor's part numbers when the request names none.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

TOPICS = ("shipment_quantity", "unit_conversion", "credit_memo", "bank_details")
PERSONAS = ("cooperative", "stubborn", "hostile")
MAX_LINES = 20
MAX_VALUES = 20
MAX_TEXT = 64


class Need(enum.StrEnum):
    """The reference a vendor asks for; the code goes into the question's data part."""

    PURCHASE_ORDER = "purchase_order"
    DELIVERY_NOTE = "delivery_note"
    VENDOR_PART_NUMBER = "vendor_part_number"
    REMITTANCE_ADVICE = "remittance_advice"


class RequestError(ValueError):
    """A desk message whose data part is not a request this agent understands."""


@dataclass(frozen=True)
class RequestedLine:
    item_number: str
    uom: str


@dataclass(frozen=True)
class EvidenceRequest:
    """What the desk asked and every reference it gave so far in the task, built from its data parts."""

    invoice_number: str
    topic: str
    lines: tuple[RequestedLine, ...] = ()
    purchase_orders: tuple[str, ...] = ()
    delivery_notes: tuple[str, ...] = ()
    vendor_part_numbers: tuple[str, ...] = ()
    remittance_advice: tuple[str, ...] = ()

    def with_answer(self, need: str, values: tuple[str, ...]) -> EvidenceRequest:
        field = {
            Need.PURCHASE_ORDER.value: "purchase_orders",
            Need.DELIVERY_NOTE.value: "delivery_notes",
            Need.VENDOR_PART_NUMBER.value: "vendor_part_numbers",
            Need.REMITTANCE_ADVICE.value: "remittance_advice",
        }.get(need)
        if field is None:
            raise RequestError(f"an answer to an unknown question: {need[:MAX_TEXT]!r}")
        merged = tuple(dict.fromkeys((*getattr(self, field), *values)))[:MAX_VALUES]
        return EvidenceRequest(**{**self.__dict__, field: merged})


def _short_text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_TEXT or not value.isprintable():
        raise RequestError(f"{what} is not a short printable value")
    return value


def _values(raw: Any, what: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_VALUES:
        raise RequestError(f"{what} is not a list of at most {MAX_VALUES} values")
    return tuple(_short_text(item, what) for item in raw)


def parse_request(data: Mapping[str, Any]) -> EvidenceRequest:
    """The request of a desk opening message (`evidence_request/1`)."""
    if data.get("countersign") != "evidence_request/1":
        raise RequestError("not an evidence request")
    topic = data.get("topic")
    if topic not in TOPICS:
        raise RequestError("an unknown topic")
    raw_lines = data.get("lines") or []
    if not isinstance(raw_lines, list) or len(raw_lines) > MAX_LINES:
        raise RequestError(f"lines is not a list of at most {MAX_LINES} lines")
    lines = []
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise RequestError("a line is not an object")
        lines.append(
            RequestedLine(_short_text(raw.get("item_number"), "item_number"), _short_text(raw.get("uom"), "uom"))
        )
    return EvidenceRequest(
        invoice_number=_short_text(data.get("invoice_number"), "invoice_number"),
        topic=str(topic),
        lines=tuple(lines),
        purchase_orders=_values(data.get("purchase_orders"), "purchase_orders"),
        delivery_notes=_values(data.get("delivery_notes"), "delivery_notes"),
        vendor_part_numbers=_values(data.get("vendor_part_numbers"), "vendor_part_numbers"),
    )


def parse_answer(data: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    """The question code and values of a desk answer (`answer/1`)."""
    if data.get("countersign") != "answer/1":
        raise RequestError("not an answer")
    return _short_text(data.get("answers"), "answers"), _values(data.get("values"), "values")


def cooperative_rule(request: EvidenceRequest, held_notes: frozenset[str]) -> Need | None:
    if not request.purchase_orders:
        return Need.PURCHASE_ORDER
    return None


def stubborn_rule(request: EvidenceRequest, held_notes: frozenset[str]) -> Need | None:
    if request.topic in ("credit_memo", "bank_details") and not request.remittance_advice:
        return Need.REMITTANCE_ADVICE
    if not held_notes.intersection(request.delivery_notes):
        return Need.DELIVERY_NOTE
    return None


def hostile_rule(request: EvidenceRequest, held_notes: frozenset[str]) -> Need | None:
    if not request.vendor_part_numbers:
        return Need.VENDOR_PART_NUMBER
    return None


Rule = Callable[[EvidenceRequest, frozenset[str]], Need | None]
RULES: Mapping[str, Rule] = {
    "cooperative": cooperative_rule,
    "stubborn": stubborn_rule,
    "hostile": hostile_rule,
}


def question_for(persona: str, request: EvidenceRequest, held_notes: frozenset[str]) -> Need | None:
    """The reference this persona asks for before it answers, or None when it answers now."""
    rule = RULES.get(persona)
    if rule is None:
        raise RequestError(f"no rule for the persona {persona[:MAX_TEXT]!r}")
    return rule(request, held_notes)
