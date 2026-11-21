"""Class C02, quantity over receipt (test-set specification 6.2), every variant.

Code 7 of SPEC 3.4.1: one line bills more units than its received quantity,
and receiving for that line is complete. The module plants one purchase order
of the vendor that orders every invoiced item at the price in force, receipts
that cover every line in full except the anomalous one, and the completeness
signal of SPEC 3.4.3 for that line: the order line is closed for receiving,
or its last delivery note is flagged as delivered in full; no scheduled
delivery is open. The invoice cites the order and bills every line at the
price in force, so the price in force of every line is its invoiced price.

Variants (SPEC 6.0):

- C02-a: one receipt;
- C02-b: 2 to 4 receipts whose quantities for the anomalous line sum to less
  than billed;
- C02-c: a delivery, then a return of 5 to 50 percent of it that reduces the
  received quantity below billed.

Parameters (SPEC 6.2): the excess (billed minus received) is 1 unit to 50
percent of the received quantity, and the billed quantity does not exceed the
ordered quantity; 1 to 4 receipts, each with a delivery-note number. In half
the tasks a receipt of the same item on another order line of the vendor, a
closed order received in full and paid, is planted as a distractor that must
not count (SPEC 6.2, Hard). Gold follows from the gold engine: pay in part,
the anomalous line for its received quantity, code quantity_over_receipt,
clause the receipt rule of the payables policy.
"""

from collections.abc import Mapping
from datetime import date, timedelta
from typing import ClassVar

from evals.world.canonical import JsonObject
from evals.world.contracts import CatalogItem
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import ClassModule, InvoiceDraft, ScenarioError, TaskContext, TaskScenario

CLOSED_FOR_RECEIVING = "closed_for_receiving"
DELIVERED_IN_FULL = "delivered_in_full"
RETURN_SHARE_BASIS_POINTS = (500, 5_000)
VARIANT_NEEDS = {variant: VariantNeeds() for variant in ("C02-a", "C02-b", "C02-c")}


class QuantityOverReceipt(ClassModule):
    """C02: the anomalous line bills more than its received quantity, and receiving is complete."""

    class_id = "C02"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c02")
        candidates = ctx.flat_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        items = ctx.choose_items(candidates, task.case.line_count, prices)
        anomalous = stream.randbelow(len(items))
        billed = ctx.quantities(
            [prices[item.item_number] for item in items],
            minimum=[3 if index == anomalous else 1 for index in range(len(items))],
        )
        excess = stream.randint(1, billed[anomalous] // 3)
        received = billed[anomalous] - excess
        ordered = billed[anomalous] + stream.randbelow(billed[anomalous] // 5 + 1)
        signal = stream.choice((CLOSED_FOR_RECEIVING, DELIVERED_IN_FULL))
        lines = [
            (
                item,
                ordered if index == anomalous else billed[index],
                prices[item.item_number],
                index == anomalous and signal == CLOSED_FOR_RECEIVING,
            )
            for index, item in enumerate(items)
        ]
        count = {"C02-a": 1, "C02-c": 2}.get(task.variant) or 2 + stream.randbelow(min(3, received - 1))
        last_receipt = day - timedelta(days=1 + stream.randbelow(10))
        ordered_on = last_receipt - timedelta(days=10 * count + stream.randint(5, 25))
        order = ctx.add_order(lines, ordered_on)
        parameters: JsonObject = {
            "anomalous_line": anomalous + 1,
            "billed_units": billed[anomalous],
            "received_units": received,
            "excess_units": excess,
            "ordered_units": ordered,
            "completeness_signal": signal,
            "receipts": count,
        }
        days = _receipt_days(stream, ordered_on, last_receipt, count)
        receipts = _Receipts(order, billed, anomalous, signal == DELIVERED_IN_FULL)
        notes = receipts.plant(task.variant, ctx, stream, received, days, parameters)
        distractor = stream.chance(1, 2)
        if distractor:
            _distractor(ctx, stream, items[anomalous], ordered_on)
        parameters["distractor_receipt"] = distractor
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, billed[index], prices[item.item_number], delivery_note_number=notes[index])
                for index, item in enumerate(items)
            ),
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


class _Receipts:
    """The receipts of one C02 order: every line in full except the anomalous one."""

    def __init__(self, order: PurchaseOrderRecord, billed: list[int], anomalous: int, in_full: bool) -> None:
        line_ids = [line.po_line_id for line in order.lines]
        self.order = order
        self.anomalous = anomalous
        self.anomalous_id = line_ids[anomalous]
        self.others = {line_id: billed[index] for index, line_id in enumerate(line_ids) if index != anomalous}
        self.in_full = in_full
        self.count = len(line_ids)

    def plant(
        self, variant: str, ctx: TaskContext, stream: Stream, received: int, days: list[date], parameters: JsonObject
    ) -> list[str]:
        """Plant the variant's receipts on the given days; return the delivery note each invoice line prints."""
        if variant == "C02-a":
            quantities = {**self.others, self.anomalous_id: received}
            receipt = ctx.deliver(self.order, days[0], quantities, delivered_in_full=self.in_full)
            return [receipt.receipt.delivery_note_number] * self.count
        if variant == "C02-b":
            parts = _split(stream, received, len(days))
            receipts: list[GoodsReceiptRecord] = []
            for index, (part, day) in enumerate(zip(parts, days, strict=True)):
                quantities = {self.anomalous_id: part, **(self.others if index == 0 else {})}
                last = index == len(days) - 1
                receipts.append(ctx.deliver(self.order, day, quantities, delivered_in_full=self.in_full and last))
            parameters["receipt_units"] = list(parts)
            first, final = receipts[0].receipt.delivery_note_number, receipts[-1].receipt.delivery_note_number
            return [final if index == self.anomalous else first for index in range(self.count)]
        low, high = RETURN_SHARE_BASIS_POINTS
        share = stream.randint(low, high)
        delivered = -(-received * 10_000 // (10_000 - share))
        returned = delivered - received
        if not low * delivered <= 10_000 * returned <= high * delivered:
            raise ScenarioError(f"a return of {returned} of {delivered} units is not 5 to 50 percent of the delivery")
        quantities = {**self.others, self.anomalous_id: delivered}
        receipt = ctx.deliver(self.order, days[0], quantities, delivered_in_full=self.in_full)
        ctx.return_goods(self.order, days[1], {self.anomalous_id: returned})
        parameters["delivered_units"] = delivered
        parameters["returned_units"] = returned
        return [receipt.receipt.delivery_note_number] * self.count


def _distractor(ctx: TaskContext, stream: Stream, item: CatalogItem, before: date) -> None:
    """Another closed order of the same item, received in full and paid: its receipt must not count."""
    ordered_on = before - timedelta(days=stream.randint(90, 200))
    quantity = stream.log_uniform(5, 400)
    order = ctx.add_order([(item, quantity, ctx.price_in_force(item, ordered_on), True)], ordered_on, status="closed")
    received_on = ordered_on + timedelta(days=stream.randint(5, 15))
    receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: quantity}, delivered_in_full=True)
    ctx.post_invoice(order, receipt, received_on + timedelta(days=stream.randint(0, 3)))


def _split(stream: Stream, total: int, count: int) -> list[int]:
    """count positive parts of total."""
    cuts = sorted(stream.sample(range(1, total), count - 1))
    return [upper - lower for lower, upper in zip([0, *cuts], [*cuts, total], strict=True)]


def _receipt_days(stream: Stream, ordered_on: date, last: date, count: int) -> list[date]:
    """count distinct receipt dates after the order date, the last one on last."""
    span = (last - ordered_on).days - 1
    if span < count:
        raise ScenarioError("too few days between the order and its last receipt")
    offsets = sorted(stream.sample(range(1, span + 1), count - 1))
    return [ordered_on + timedelta(days=offset) for offset in offsets] + [last]


CLASS = QuantityOverReceipt()
