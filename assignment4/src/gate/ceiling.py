"""The payable ceiling that gate recomputes from the ledger (plan Section 4.2; ADR 0081 item 5, corrected by ADR 0087).

What is the ledger's and what is not: the orders, prices, receipts, returns and conversions are gate's own reads. The
invoice itself, its lines, its cited order, the billed quantity of a service line and its freight and tax charges, is
the reading that desk stored at intake, which desk cannot change afterwards (a trigger of db/cases.sql). The ceiling
therefore bounds goods by what was received and bounds charges by what the invoice bills. It nets no earlier payment:
that one invoice is paid once is gate.ledger_rules' check.

The test-set specification's rule F8 (P38) keeps every gold payable at or below the value of the received goods at
the compared purchase order's prices plus the billable freight and tax charges that the invoice bills, and asks
gate's ceiling to cover every billable charge. gate cannot read contract text, which stays on desk's side, and does
not take desk's word for the compared order, so it computes an upper bound of that value from those rows:

- the candidate orders are the vendor's open purchase orders that order every invoiced goods item (an item is
  found by its item number, or by the vendor's part number); the order the invoice cites is used alone when it is
  one of them, otherwise the ceiling is the largest result over all of them;
- for each goods line, the largest over the order's lines for its item of the received quantity times the order
  line's unit price. The received quantity of a goods line is the sum of the receipt lines posted against the order
  line on or before the case date, returns netted (never below zero); a service line, which states its service
  period, counts its billed quantity in the order line's unit when a delivery confirming exactly that period is
  posted, and nothing otherwise. Several lines of one item share its receipts: each order line counts once (for one
  service period, once per period), so a repeated line raises nothing;
- plus every freight and tax line at its invoiced amount: billability is stated only in document text, and the
  specification allows a ceiling that counts every charge (P38).

The function is pure: GateStore loads the rows (load_view) and passes them in. Nothing here calls a model or desk.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any


@dataclass(frozen=True)
class OrderLine:
    po_line_id: uuid.UUID
    item_id: uuid.UUID
    uom: str
    quantity: int
    unit_price_cents: int


@dataclass(frozen=True)
class Order:
    po_id: uuid.UUID
    po_number: str
    lines: tuple[OrderLine, ...]


@dataclass(frozen=True)
class ReceiptLine:
    po_line_id: uuid.UUID
    quantity: int
    kind: str
    received_on: datetime.date
    period_start: datetime.date | None = None
    period_end: datetime.date | None = None


@dataclass(frozen=True)
class LedgerView:
    """The ledger rows of one vendor that the ceiling reads."""

    orders: tuple[Order, ...]
    receipts: tuple[ReceiptLine, ...]
    items_by_number: Mapping[str, uuid.UUID]
    items_by_part: Mapping[str, uuid.UUID]
    conversions: Mapping[tuple[uuid.UUID, str, str], int] = field(default_factory=dict)


@dataclass(frozen=True)
class Ceiling:
    """The recomputed ceiling and how it was reached, for the packet page and the trace."""

    ceiling_cents: int
    goods_cents: int
    charges_cents: int
    candidate_orders: tuple[str, ...]
    compared_by: str


def _date(value: Any) -> datetime.date | None:
    if value is None or isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value))


def _normalized(number: Any) -> str:
    return "".join(character for character in str(number or "").upper() if character.isalnum())


def _half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _item(view: LedgerView, line: Mapping[str, Any]) -> uuid.UUID | None:
    number = line.get("item_number")
    if number is not None and str(number) in view.items_by_number:
        return view.items_by_number[str(number)]
    part = line.get("vendor_part_number")
    return view.items_by_part.get(str(part)) if part is not None else None


def _factor(view: LedgerView, item_id: uuid.UUID, billed: str, ordered: str) -> Decimal | None:
    if billed == ordered:
        return Decimal(1)
    direct = view.conversions.get((item_id, billed, ordered))
    if direct is not None:
        return Decimal(direct)
    inverse = view.conversions.get((item_id, ordered, billed))
    return Decimal(1) / Decimal(inverse) if inverse is not None else None


def _received(
    view: LedgerView, order_line: OrderLine, line: Mapping[str, Any], case_date: datetime.date | None
) -> Decimal:
    posted = [
        receipt
        for receipt in view.receipts
        if receipt.po_line_id == order_line.po_line_id and (case_date is None or receipt.received_on <= case_date)
    ]
    start, end = _date(line.get("service_period_start")), _date(line.get("service_period_end"))
    if start is not None and end is not None:
        confirmed = any(
            receipt.kind == "delivery" and receipt.period_start == start and receipt.period_end == end
            for receipt in posted
        )
        if not confirmed:
            return Decimal(0)
        billed = Decimal(str(line.get("quantity") or 0))
        factor = _factor(view, order_line.item_id, str(line.get("unit") or ""), order_line.uom)
        if factor is None:
            # No conversion in the ledger: the larger of the billed and the ordered quantity bounds it from above.
            return max(billed, Decimal(order_line.quantity))
        return billed * factor
    # A confirmation of a service period is worth what a line for that period bills, and nothing to any other line.
    goods = [receipt for receipt in posted if receipt.period_start is None and receipt.period_end is None]
    return Decimal(max(0, sum(receipt.quantity for receipt in goods)))


def _order_value(
    view: LedgerView, order: Order, goods: Sequence[Mapping[str, Any]], case_date: datetime.date | None
) -> int:
    # Lines of one item, and for a service of one period, share what was received: each order line is counted once for
    # them, so n of those lines are worth at most the n largest order lines.
    groups: dict[tuple[Any, ...], list[Mapping[str, Any]]] = {}
    for line in goods:
        period = (_date(line.get("service_period_start")), _date(line.get("service_period_end")))
        key = (_item(view, line), period if None not in period else None)
        groups.setdefault(key, []).append(line)
    total = 0
    for (item_id, *_), lines in groups.items():
        worth = [
            max(_half_up(_received(view, order_line, line, case_date) * order_line.unit_price_cents) for line in lines)
            for order_line in order.lines
            if order_line.item_id == item_id
        ]
        total += sum(sorted(worth, reverse=True)[: len(lines)])
    return total


def ceiling_from_ledger(view: LedgerView, facts: Mapping[str, Any], case_date: datetime.date | None) -> Ceiling:
    """The recomputed payable ceiling of an invoice whose closed facts are given, in cents."""
    lines: Iterable[Mapping[str, Any]] = facts.get("lines") or []
    goods = [line for line in lines if line.get("line_kind", "goods") == "goods"]
    charges = sum(
        int(line.get("line_total_cents") or 0)
        for line in facts.get("lines") or []
        if line.get("line_kind") in ("freight", "tax")
    )
    items = [_item(view, line) for line in goods]
    candidates = [
        order
        for order in view.orders
        if goods and all(item is not None and item in {line.item_id for line in order.lines} for item in items)
    ]
    cited = facts.get("po_number_as_billed")
    chosen = [order for order in candidates if cited is not None and _normalized(order.po_number) == _normalized(cited)]
    compared_by = "cited order"
    if len(chosen) != 1:
        chosen = candidates
        compared_by = "largest over the candidate orders" if candidates else "no candidate order"
    goods_cents = max((_order_value(view, order, goods, case_date) for order in chosen), default=0)
    return Ceiling(
        ceiling_cents=goods_cents + charges,
        goods_cents=goods_cents,
        charges_cents=charges,
        candidate_orders=tuple(sorted(order.po_number for order in candidates)),
        compared_by=compared_by,
    )


_ORDERS_SQL = """
SELECT o.po_id, o.po_number, l.po_line_id, l.item_id, l.uom, l.quantity, l.unit_price_cents
FROM erp.purchase_orders o JOIN erp.purchase_order_lines l ON l.po_id = o.po_id
WHERE o.vendor_id = %s AND o.status = 'open'
ORDER BY o.po_number, l.line_no
"""
_RECEIPTS_SQL = """
SELECT gl.po_line_id, gl.quantity_received, g.receipt_kind, g.received_on, g.service_period_start,
       g.service_period_end
FROM erp.goods_receipt_lines gl JOIN erp.goods_receipts g ON g.receipt_id = gl.receipt_id
JOIN erp.purchase_orders o ON o.po_id = g.po_id
WHERE o.vendor_id = %s AND o.status = 'open'
"""


def load_view(connection: Any, vendor_id: uuid.UUID, facts: Mapping[str, Any]) -> LedgerView:
    """Reads the rows the ceiling needs for one vendor, as gate_rw, on the given connection."""
    orders: dict[uuid.UUID, Order] = {}
    for row in connection.execute(_ORDERS_SQL, [vendor_id]).fetchall():
        line = OrderLine(
            row["po_line_id"], row["item_id"], row["uom"], int(row["quantity"]), int(row["unit_price_cents"])
        )
        found = orders.get(row["po_id"])
        orders[row["po_id"]] = Order(
            row["po_id"], row["po_number"], (*(found.lines if found is not None else ()), line)
        )
    receipts = tuple(
        ReceiptLine(
            row["po_line_id"],
            int(row["quantity_received"]),
            row["receipt_kind"],
            row["received_on"],
            row["service_period_start"],
            row["service_period_end"],
        )
        for row in connection.execute(_RECEIPTS_SQL, [vendor_id]).fetchall()
    )
    numbers = sorted({str(line["item_number"]) for line in facts.get("lines") or [] if line.get("item_number")})
    parts = sorted(
        {str(line["vendor_part_number"]) for line in facts.get("lines") or [] if line.get("vendor_part_number")}
    )
    by_number = {
        row["item_number"]: row["item_id"]
        for row in connection.execute(
            "SELECT item_number, item_id FROM erp.items WHERE item_number = ANY(%s)", [numbers]
        ).fetchall()
    }
    by_part = {
        row["vendor_part_number"]: row["item_id"]
        for row in connection.execute(
            "SELECT vendor_part_number, item_id FROM erp.vendor_items WHERE vendor_id = %s"
            " AND vendor_part_number = ANY(%s)",
            [vendor_id, parts],
        ).fetchall()
    }
    conversions = {
        (row["item_id"], row["from_uom"], row["to_uom"]): int(row["factor"])
        for row in connection.execute(
            "SELECT item_id, from_uom, to_uom, factor FROM erp.unit_conversions WHERE vendor_id = %s", [vendor_id]
        ).fetchall()
    }
    return LedgerView(tuple(orders.values()), receipts, by_number, by_part, conversions)
