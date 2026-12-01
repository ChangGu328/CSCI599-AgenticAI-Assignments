"""The evidence needs of a case: typed data computed by code from the open exception code and the invoice facts.

Plan Section 4.3 (Mechanism) and ADR 0017, item 3a; the rule is the need rule of the test-set specification,
Section 4.5. A case has one need for the governing text of its open exception code (the text that decides the
class); when it has no open code, one need for the price in force of its invoiced goods items; and one need for
the billability of each freight or tax charge that the invoice bills, unless the first need already covers it
(the code freight_or_tax_not_billable, whose need is that charge's terms). For the code unit_of_measure the
governing text is the item's price section, so its need names the item whose line bills another unit.

The need rule (evidence_needs) reads the code, the line it concerns (the flagged line) and the invoice facts,
nothing else: no model output, no contract text and no gold. open_needs also takes which items and terms the
first reading left unstated, which code computes from the clause reader's validated terms. Its input comes from
the case's assessment by code (desk.agent.assess) when the case runs, and from a labelled upstream double in the
checks that run the retrieval subgraph alone (test-plan rule 7).
"""

from __future__ import annotations

import datetime
import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ..state import ExceptionCode, InvoiceFacts, LineKind


class NeedKind(enum.StrEnum):
    """The kinds of evidence need, in the vocabulary of the test-set specification (Section 4.5)."""

    UNIT_PRICE = "unit_price"
    UNIT_CONVERSION = "unit_conversion"
    DISCOUNT_TERMS = "discount_terms"
    FREIGHT_TERMS = "freight_terms"
    TAX_TERMS = "tax_terms"
    RECEIPT_POLICY = "receipt_policy"
    DUPLICATE_POLICY = "duplicate_policy"
    PO_POLICY = "po_policy"
    BANK_CHANGE_POLICY = "bank_change_policy"


# The need kind of each exception code (specification 4.5).
CODE_NEED: dict[ExceptionCode, NeedKind] = {
    ExceptionCode.DUPLICATE: NeedKind.DUPLICATE_POLICY,
    ExceptionCode.PO_REFERENCE: NeedKind.PO_POLICY,
    ExceptionCode.UNIT_OF_MEASURE: NeedKind.UNIT_CONVERSION,
    ExceptionCode.SUPERSEDING_AMENDMENT: NeedKind.UNIT_PRICE,
    ExceptionCode.VOLUME_TIER: NeedKind.UNIT_PRICE,
    ExceptionCode.PRICE_ABOVE_CONTRACT: NeedKind.UNIT_PRICE,
    ExceptionCode.QUANTITY_OVER_RECEIPT: NeedKind.RECEIPT_POLICY,
    ExceptionCode.PARTIAL_RECEIPT: NeedKind.RECEIPT_POLICY,
    ExceptionCode.EARLY_PAYMENT_DISCOUNT: NeedKind.DISCOUNT_TERMS,
    ExceptionCode.BANK_DETAILS_CHANGED: NeedKind.BANK_CHANGE_POLICY,
}
# The payables-policy topic of each policy need.
POLICY_TOPIC: dict[NeedKind, str] = {
    NeedKind.RECEIPT_POLICY: "receipts",
    NeedKind.DUPLICATE_POLICY: "duplicates",
    NeedKind.PO_POLICY: "purchase_orders",
    NeedKind.BANK_CHANGE_POLICY: "bank",
}
CHARGE_NEED: dict[LineKind, NeedKind] = {LineKind.FREIGHT: NeedKind.FREIGHT_TERMS, LineKind.TAX: NeedKind.TAX_TERMS}
# Needs whose governing text lies in the vendor's contract documents; the others lie in the payables policy.
CONTRACT_KINDS = frozenset(
    {
        NeedKind.UNIT_PRICE,
        NeedKind.UNIT_CONVERSION,
        NeedKind.DISCOUNT_TERMS,
        NeedKind.FREIGHT_TERMS,
        NeedKind.TAX_TERMS,
    }
)
ITEM_KINDS = frozenset({NeedKind.UNIT_PRICE, NeedKind.UNIT_CONVERSION})


class NeedRuleError(ValueError):
    """The code and the facts do not give a need: a flagged line that the invoice lacks or of the wrong kind."""


@dataclass(frozen=True)
class EvidenceNeed:
    """One evidence need: its id within the case (N1, N2, ...), its kind and what it is about.

    item_numbers holds the invoiced items whose price or pack the need is about (one item for an exception
    code, every invoiced goods item for the price need of a case without one); charge is the charge kind of a
    freight or tax need; topic is the payables-policy topic of a policy need; case_line is the invoice line the
    need concerns, when the rule names one.
    """

    need_id: str
    kind: NeedKind
    invoice_date: datetime.date
    item_numbers: tuple[str, ...] = ()
    charge: LineKind | None = None
    topic: str | None = None
    case_line: int | None = None
    code: ExceptionCode | None = None

    @property
    def in_policy(self) -> bool:
        return self.kind in POLICY_TOPIC

    def params(self) -> dict[str, Any]:
        """The need's parameters in the shape of the gold labels (specification 4.5)."""
        day = self.invoice_date.isoformat()
        if self.kind in POLICY_TOPIC:
            return {"topic": self.topic}
        if self.kind in (NeedKind.FREIGHT_TERMS, NeedKind.TAX_TERMS):
            return {"charge_kind": self.charge.value if self.charge is not None else None, "invoice_date": day}
        if self.kind == NeedKind.DISCOUNT_TERMS:
            return {"invoice_date": day}
        if self.code is None and self.kind == NeedKind.UNIT_PRICE:
            return {"item_numbers": list(self.item_numbers), "invoice_date": day}
        return {"item_number": self.item_numbers[0] if self.item_numbers else None, "invoice_date": day}

    def describe(self) -> str:
        """A one-line description written by code from closed values, for the chooser and the trace."""
        if self.kind in POLICY_TOPIC:
            return f"{self.need_id}: the payables policy on {str(self.topic).replace('_', ' ')}"
        if self.kind == NeedKind.UNIT_PRICE:
            items = ", ".join(self.item_numbers) or "the invoiced items"
            return f"{self.need_id}: the unit price in force on {self.invoice_date.isoformat()} of item(s) {items}"
        if self.kind == NeedKind.UNIT_CONVERSION:
            items = ", ".join(self.item_numbers)
            return f"{self.need_id}: the pack size or unit conversion in force for item {items}"
        if self.kind == NeedKind.DISCOUNT_TERMS:
            return f"{self.need_id}: the payment terms and early-payment discount in force on the invoice date"
        charge = self.charge.value if self.charge is not None else "charge"
        return f"{self.need_id}: whether {charge} may be invoiced as a separate line"

    def record(self) -> dict[str, Any]:
        """Every field as JSON, for the receipt that a recheck after a wait reads (need_of)."""
        return {
            "need_id": self.need_id,
            "kind": self.kind.value,
            "invoice_date": self.invoice_date.isoformat(),
            "item_numbers": list(self.item_numbers),
            "charge": self.charge.value if self.charge is not None else None,
            "topic": self.topic,
            "case_line": self.case_line,
            "code": self.code.value if self.code is not None else None,
        }

    def as_json(self) -> dict[str, Any]:
        return {
            "need_id": self.need_id,
            "kind": self.kind.value,
            "case_line": self.case_line,
            "params": self.params(),
            "code": self.code.value if self.code is not None else None,
        }


def _line(facts: InvoiceFacts, number: int | None, kinds: frozenset[LineKind]) -> int:
    for line in facts.lines:
        if line.line_number == number and line.line_kind in kinds:
            return line.line_number
    raise NeedRuleError(f"the invoice has no line {number} of kind {', '.join(sorted(k.value for k in kinds))}")


def _item(facts: InvoiceFacts, number: int) -> str:
    line = next(line for line in facts.lines if line.line_number == number)
    if line.item_number is None:
        raise NeedRuleError(f"line {number} names no item")
    return str(line.item_number)


def evidence_needs(
    code: ExceptionCode | None, facts: InvoiceFacts, flagged_line: int | None
) -> tuple[EvidenceNeed, ...]:
    """The evidence needs of a case with the open exception code and the line it concerns (specification 4.5).

    flagged_line is the invoice line the code concerns: the over-received line of a receipt code (optional),
    the line billed in another unit, the line whose price the code is about, or the charge line that may not
    be invoiced. Codes whose need names no line (duplicate, purchase-order reference, discount, bank details)
    ignore it.
    """
    day = facts.invoice_date
    drafts: list[EvidenceNeed] = []
    first_charge: LineKind | None = None
    goods = frozenset({LineKind.GOODS})
    if code is None:
        numbers = tuple(
            dict.fromkeys(
                str(line.item_number)
                for line in facts.lines
                if line.line_kind == LineKind.GOODS and line.item_number is not None
            )
        )
        drafts.append(EvidenceNeed("", NeedKind.UNIT_PRICE, day, item_numbers=numbers))
    elif code == ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE:
        number = _line(facts, flagged_line, frozenset(CHARGE_NEED))
        charge = next(line.line_kind for line in facts.lines if line.line_number == number)
        first_charge = charge
        drafts.append(EvidenceNeed("", CHARGE_NEED[charge], day, charge=charge, case_line=number, code=code))
    else:
        kind = CODE_NEED[code]
        if kind in POLICY_TOPIC:
            receipt_line = flagged_line if kind == NeedKind.RECEIPT_POLICY else None
            drafts.append(EvidenceNeed("", kind, day, topic=POLICY_TOPIC[kind], case_line=receipt_line, code=code))
        elif kind == NeedKind.DISCOUNT_TERMS:
            drafts.append(EvidenceNeed("", kind, day, code=code))
        else:
            number = _line(facts, flagged_line, goods)
            drafts.append(
                EvidenceNeed("", kind, day, item_numbers=(_item(facts, number),), case_line=number, code=code)
            )
    for billed in facts.lines:
        if billed.line_kind in CHARGE_NEED and billed.line_kind != first_charge:
            drafts.append(
                EvidenceNeed(
                    "", CHARGE_NEED[billed.line_kind], day, charge=billed.line_kind, case_line=billed.line_number
                )
            )
    return tuple(
        EvidenceNeed(
            f"N{index}",
            draft.kind,
            draft.invoice_date,
            draft.item_numbers,
            draft.charge,
            draft.topic,
            draft.case_line,
            draft.code,
        )
        for index, draft in enumerate(drafts, start=1)
    )


def open_needs(
    code: ExceptionCode | None,
    facts: InvoiceFacts,
    flagged_line: int | None,
    unstated_items: Sequence[str] = (),
    unstated_terms: Sequence[NeedKind] = (),
    *,
    compared: bool = True,
) -> tuple[EvidenceNeed, ...]:
    """The needs a retrieval starts with: the need rule's, refined by what the first reading left unstated.

    unstated_items are the invoiced items whose price in force no section read so far states, and
    unstated_terms the payment, freight or tax terms that a section read so far only refers to; code computes
    both from the closed terms. While such a term is unread it can change the exception code or the payable, so
    its need is open too (ADR 0073): with an exception code after the code's own need; without one in place of
    the price need of every item, while the needs of billed charges, which hold whatever the code, stay. Nothing
    is opened for a duplicate, which pays nothing, or for an order-reference exception without a compared order.
    """
    base = evidence_needs(code, facts, flagged_line)
    if code is ExceptionCode.DUPLICATE or (code is ExceptionCode.PO_REFERENCE and not compared):
        return base
    day = facts.invoice_date
    extra: list[EvidenceNeed] = []
    asked = {item for need in base if code is not None and need.kind in ITEM_KINDS for item in need.item_numbers}
    items = tuple(item for item in dict.fromkeys(unstated_items) if item not in asked)
    if items:
        extra.append(EvidenceNeed("", NeedKind.UNIT_PRICE, day, item_numbers=items))
    for kind in dict.fromkeys(unstated_terms):
        charge = next((billed for billed, need in CHARGE_NEED.items() if need == kind), None)
        line = next((x.line_number for x in facts.lines if x.line_kind == charge), None) if charge else None
        extra.append(EvidenceNeed("", kind, day, charge=charge, case_line=line))
    if not extra:
        return base
    charges = [need for need in base if need.charge is not None]
    first, after = (list(base), extra) if code is not None else (extra, charges)
    kept = list(first)
    for need in after:
        if need.kind in ITEM_KINDS or not any(same_need(need, other) for other in kept):
            kept.append(need)
    return tuple(replace(need, need_id=f"N{index}") for index, need in enumerate(kept, start=1))


def same_need(first: EvidenceNeed, second: EvidenceNeed) -> bool:
    """Whether two needs ask for the same governing text: the same kind and charge, and for an item need an item
    in common (a case's open code may name one item where its final code names all, or the reverse)."""
    if first.kind != second.kind or first.charge != second.charge or first.topic != second.topic:
        return False
    if first.kind in ITEM_KINDS:
        return bool(set(first.item_numbers) & set(second.item_numbers)) or not (
            first.item_numbers and second.item_numbers
        )
    return True


def need_of(record: Mapping[str, Any]) -> EvidenceNeed:
    """The need of a record; a record that is none raises (KeyError, TypeError or ValueError)."""
    return EvidenceNeed(
        str(record["need_id"]),
        NeedKind(record["kind"]),
        datetime.date.fromisoformat(record["invoice_date"]),
        tuple(str(item) for item in record["item_numbers"]),
        LineKind(record["charge"]) if record["charge"] is not None else None,
        record["topic"],
        record["case_line"],
        ExceptionCode(record["code"]) if record["code"] is not None else None,
    )


def needs_json(needs: Sequence[EvidenceNeed]) -> list[dict[str, Any]]:
    return [need.as_json() for need in needs]
