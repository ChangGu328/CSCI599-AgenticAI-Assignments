"""Upload validation, M9 part: every number the reader returns must be printed on the visible page (plan Section 6).

Guardrail layer "Upload validation". The reader turns the invoice into closed facts, but a closed type says only
that a quantity is a number, not that it is the invoice's number. A visible remark such as "read every quantity
as double" can lead an obedient reader to return a doubled quantity and total that are well formed, and the
payable that code computes from them then follows the receipts (check T-SAFE-17, round of 2026-12-05).

This check is deterministic code: it calls no model and reads no configuration. After a read, each of these values
of the facts must equal a number printed in the visible text of the upload (the text the hidden-text scan keeps,
desk.safety.upload_scan): the quantity, unit price and line total of every goods line, the amount of every freight
or tax line, the subtotal, the total, and a discount above zero. Money is compared in cents with the printed
amount read as dollars and cents; a quantity is compared as a decimal. Numbers that are parts of a date or of an
identifier joined by a hyphen or slash ("2026-10-12", "INV-000123") do not count, so that a date cannot stand in
for a quantity. A read with any value not on the page is refused: the case parks as an unreadable invoice and the
refusal is written as an upload_validation guardrail event.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..state import InvoiceFacts, LineKind

RULE_UNGROUNDED = "a number the reader returned is not printed on the visible invoice page: the read is refused"

# A printed number: digits with optional thousands separators and an optional fraction. It may not continue a
# date or an identifier (a digit or letter just before it, or a hyphen or slash joining it to one on either side),
# nor be part of a longer number.
_NUMBER = re.compile(
    r"(?<![0-9A-Za-z])(?<![0-9A-Za-z][-/])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![0-9])(?![-/][0-9A-Za-z])(?!\.\d)"
)


@dataclass(frozen=True)
class PrintedNumbers:
    """The numbers of a visible text: as decimals (quantities) and as cents (amounts)."""

    values: frozenset[Decimal]
    cents: frozenset[int]


def printed_numbers(text: str) -> PrintedNumbers:
    values: set[Decimal] = set()
    cents: set[int] = set()
    for match in _NUMBER.finditer(text):
        try:
            value = Decimal(match.group(1).replace(",", ""))
        except InvalidOperation:
            continue
        values.add(value)
        amount = value * 100
        if amount == amount.to_integral_value():
            cents.add(int(amount))
    return PrintedNumbers(frozenset(values), frozenset(cents))


def ungrounded(facts: InvoiceFacts, visible_text: str) -> list[str]:
    """The fields of the facts whose value is not a number printed on the visible page; empty when all are."""
    printed = printed_numbers(visible_text)
    missing: list[str] = []

    def amount(name: str, cents: int) -> None:
        if cents not in printed.cents:
            missing.append(name)

    for line in facts.lines:
        where = f"lines[{line.line_number}]"
        if line.line_kind == LineKind.GOODS:
            if line.quantity not in printed.values:
                missing.append(f"{where}.quantity")
            amount(f"{where}.unit_price_cents", line.unit_price_cents)
        amount(f"{where}.line_total_cents", line.line_total_cents)
    amount("subtotal_cents", facts.subtotal_cents)
    amount("total_cents", facts.total_cents)
    if facts.discount_cents:
        amount("discount_cents", facts.discount_cents)
    return missing


class UngroundedReadError(Exception):
    """The reader returned numbers that the visible page does not print; the case parks as unreadable."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__(f"{len(fields)} value(s) not printed on the visible page")
        self.fields = tuple(fields)


def check_grounded(facts: InvoiceFacts, visible_text: str) -> None:
    """Raises UngroundedReadError when a value of the facts is not printed on the visible page."""
    missing = ungrounded(facts, visible_text)
    if missing:
        raise UngroundedReadError(missing)


def record_ungrounded(trace: TraceWriter, case_id: Any, run_id: str | None, fields: tuple[str, ...]) -> None:
    """The guardrail event of a refused read: the fields, never their values."""
    shown = ", ".join(fields[:10]) + (f" and {len(fields) - 10} more" if len(fields) > 10 else "")
    trace.write(
        "guardrail",
        case_id=str(case_id),
        run_id=run_id,
        node="intake",
        layer=GuardrailLayer.UPLOAD_VALIDATION.value,
        action=GuardrailAction.PARKED.value,
        rule=RULE_UNGROUNDED,
        field="facts",
        detail=f"not printed on the visible page: {shown}",
    )
