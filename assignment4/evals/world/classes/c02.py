"""Class C02, quantity over receipt (test-set specification 6.2), every variant.

Code 7 of SPEC 3.4.1: one line bills more units than its received quantity,
and receiving for that line is complete. The module plants one purchase order
of the vendor that orders every invoiced item at the price in force, receipts
that cover every line in full except the anomalous one, and the completeness
signal of SPEC 3.4.3 for that line: the order line is closed for receiving,
or its last delivery note is flagged as delivered in full; no scheduled
delivery is open. The invoice cites the order and bills every line at the
price in force, so the price in force of every line is its invoiced price.

The completeness signal (coordinator decision D52): a line that has a return
and bills more than its received quantity, the anomalous line of every C02-c
task, is closed for receiving, and no delivery of it is flagged; the
delivered-in-full flag is used only on lines without a return. C02-a and
C02-b declare both signals as planner facets (VariantNeeds.facets), so the
planner deals each signal to at least one task of each variant and both
signals occur among the C02 tasks of every complete world (completeness_signal).

Variants (SPEC 6.0):

- C02-a: one receipt;
- C02-b: 2 to 4 receipts whose quantities for the anomalous line sum to less
  than billed;
- C02-c: 1 to 3 deliveries, then one return of 5 to 50 percent of one of them
  that reduces the received quantity below billed: the deliveries cover the
  billed quantity and the return takes the received quantity below it
  (coordinator decision D44), delivered >= billed > delivered - returned.

Parameters (SPEC 6.2, read literally): the excess (billed minus received) is
drawn from 1 unit to 50 percent of the received quantity (2 x excess <=
received, so at least 2 units are received and at least 3 billed); the billed
quantity does not exceed the line's ordered quantity, and neither do the units
delivered before a return; 1 to 4 receipts of the anomalous line, each with a
delivery-note number. The billed quantity is drawn first (D22: the anomalous
line bills SMALLEST_BILLED to 2,000 units in every variant, log-uniform and
conditioned on the band), then the excess, then the receipts: in C02-c the
returned delivery keeps at least the excess, and the return takes at least
the excess back, so that the deliveries cover the billed quantity
(receipt_plan). The order line orders the larger of the billed and the
delivered quantity plus 0 to a fifth of the billed quantity; a purchase-order
line may order more than 2,000 units (coordinator decision D23), so C02-c
deliveries and order lines can exceed 2,000 (D52). Every billed unit price
lies in SPEC 5.1's range, every billed quantity is at most 2,000, and the
task bills a count of lines inside the bucket of SPEC 5.1 that the
plan dealt it, the planned count when its vendor's items allow it
(choose_lines). In half the tasks a receipt of the same item on another order
line of the vendor, a closed order received in full and paid, is planted as a
distractor that must not count (SPEC 6.2, Hard); on a vendor with a payment
fence (near miss N6) its dates are drawn so that the fence can pay its
invoice. Each task plants one open purchase order on its vendor, its compared
order (VariantNeeds.open_orders). Gold follows from the gold engine: pay in
part, the anomalous line for its received quantity, code
quantity_over_receipt, clause the receipt rule of the payables policy.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import ClassVar

from evals.world.canonical import JsonObject
from evals.world.contracts import CatalogItem
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    QUANTITY_ATTEMPTS,
    ClassModule,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
)
from evals.world.spec_tables import UNIT_PRICE_CENTS, line_bucket

CLOSED_FOR_RECEIVING = "closed_for_receiving"
DELIVERED_IN_FULL = "delivered_in_full"
SIGNALS = (CLOSED_FOR_RECEIVING, DELIVERED_IN_FULL)
RETURN_SHARE_BASIS_POINTS = (500, 5_000)
# The anomalous line bills at least 2 received units plus 1 unit of excess (SPEC 6.2: 2 x excess <= received).
SMALLEST_BILLED = 3
# Each variant plants one open purchase order on its vendor: the compared order (the distractor order is closed).
# C02-a and C02-b take the completeness signal as their planner facet, so the planner deals both signals to each
# variant's tasks (D52); C02-c, whose anomalous line has a return, is always closed for receiving.
VARIANT_NEEDS = {
    "C02-a": VariantNeeds(open_orders=1, facets=SIGNALS),
    "C02-b": VariantNeeds(open_orders=1, facets=SIGNALS),
    "C02-c": VariantNeeds(open_orders=1),
}
# The distractor's dates are drawn again, at most this many times, while its vendor's payment fence could not pay
# its invoice (_payable).
DISTRACTOR_DRAWS = 20


class QuantityOverReceipt(ClassModule):
    """C02: the anomalous line bills more than its received quantity, and receiving is complete."""

    class_id = "C02"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c02")
        flat = ctx.flat_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in flat}
        candidates = [item for item in flat if in_unit_price_range(prices[item.item_number])]
        items = choose_lines(
            ctx.stream("c02/items"),
            candidates,
            task.case.line_count,
            [prices[item.item_number] for item in candidates],
            ctx.case.total_range,
            smallest=SMALLEST_BILLED,
            largest=MAX_QUANTITY,
        )
        if items is None:
            low, high = line_bucket(task.case.line_count)
            raise ScenarioError(
                f"no {low} to {high} items of {ctx.vendor_code} reach the band {ctx.case.total_range} with "
                f"{SMALLEST_BILLED} or more units of any line"
            )
        chosen = [candidates[index] for index in items]
        line_prices = [prices[item.item_number] for item in chosen]
        anomalous = stream.randbelow(len(chosen))
        billed = ctx.quantities(
            line_prices,
            minimum=[SMALLEST_BILLED if index == anomalous else 1 for index in range(len(chosen))],
        )
        excess = stream.randint(1, billed[anomalous] // 3)
        received = billed[anomalous] - excess
        plan = receipt_plan(task.variant, stream, received, excess)
        base = max(billed[anomalous], sum(plan.deliveries))
        ordered = base + stream.randbelow(billed[anomalous] // 5 + 1)
        signal = completeness_signal(task, plan, stream.choice(SIGNALS))
        lines = [
            (
                item,
                ordered if index == anomalous else billed[index],
                line_prices[index],
                index == anomalous and signal == CLOSED_FOR_RECEIVING,
            )
            for index, item in enumerate(chosen)
        ]
        count = plan.receipts
        last_receipt = day - timedelta(days=1 + stream.randbelow(10))
        ordered_on = last_receipt - timedelta(days=10 * count + stream.randint(5, 25))
        order = ctx.add_order(lines, ordered_on)
        days = _receipt_days(stream, ordered_on, last_receipt, count)
        receipts = _Receipts(order, billed, anomalous, signal == DELIVERED_IN_FULL)
        billed_deliveries = receipts.plant(ctx, plan, days)
        parameters: JsonObject = {
            "anomalous_line": anomalous + 1,
            "billed_units": billed[anomalous],
            "received_units": received,
            "excess_units": excess,
            "ordered_units": ordered,
            "completeness_signal": signal,
            "receipts": count,
            "receipt_units": list(plan.deliveries),
        }
        if plan.returned:
            parameters["delivered_units"] = sum(plan.deliveries)
            parameters["returned_units"] = plan.returned
            parameters["returned_from_receipt"] = plan.returned_from + 1
        distractor = stream.chance(1, 2)
        if distractor:
            _distractor(ctx, stream, chosen[anomalous], ordered_on)
        parameters["distractor_receipt"] = distractor
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, billed[index], line_prices[index], deliveries=billed_deliveries[index])
                for index, item in enumerate(chosen)
            ),
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# Lines and their count (SPEC 5.1) -------------------------------------------------------------------------------


def in_unit_price_range(cents: int) -> bool:
    """True for a unit price that SPEC 5.1 lets an invoice bill: 1.00 to 2,000.00 USD."""
    return UNIT_PRICE_CENTS[0] <= cents <= UNIT_PRICE_CENTS[1]


def bucket_counts(planned: int) -> list[int]:
    """The line counts a task may bill: the planned count first, then the rest of its SPEC 5.1 bucket, nearest first."""
    low, high = line_bucket(planned)
    return sorted(range(low, high + 1), key=lambda count: (abs(count - planned), count))


def choose_lines(
    stream: Stream,
    candidates: Sequence[CatalogItem],
    planned: int,
    prices: Sequence[int],
    band: tuple[int, int],
    *,
    smallest: int,
    largest: int,
) -> list[int] | None:
    """Positions of distinct candidates for the lines of a task, or None when no count of the bucket fits.

    The planned count of lines comes first, then the other counts of its
    bucket of SPEC 5.1 (bucket_counts); a count outside the bucket is never
    taken. A set fits when its lines can reach the case's total band whichever
    of them is the anomalous line, which bills smallest to largest units while
    every other line bills 1 to 2,000: the sum of the prices plus smallest - 1
    times the largest price is at most the band's top, and 2,000 units of each
    line, the largest-priced one at largest units, reach the band's bottom.
    """
    low, high = band
    positions = list(range(len(candidates)))
    for count in bucket_counts(planned):
        if count > len(positions):
            continue
        for _ in range(QUANTITY_ATTEMPTS):
            chosen = stream.sample(positions, count)
            chosen_prices = [prices[index] for index in chosen]
            top = max(chosen_prices)
            least = sum(chosen_prices) + (smallest - 1) * top
            most = MAX_QUANTITY * sum(chosen_prices) - (MAX_QUANTITY - largest) * top
            if least <= high and most >= low:
                return chosen
    return None


# Receipts of the anomalous line (SPEC 6.2) ------------------------------------------------------------------------


@dataclass(frozen=True)
class ReceiptPlan:
    """The anomalous line's deliveries in date order, and in C02-c the one return, which follows them.

    returned is 0 or the units of the return, which takes 5 to 50 percent of
    the delivery at position returned_from back; the received quantity is the
    sum of the deliveries less the return.
    """

    deliveries: tuple[int, ...]
    returned: int = 0
    returned_from: int = 0

    @property
    def receipts(self) -> int:
        """The receipts posted against the line: every delivery, and the return."""
        return len(self.deliveries) + (self.returned > 0)


def receipt_plan(variant: str, stream: Stream, received: int, excess: int) -> ReceiptPlan:
    """The anomalous line's receipts for a received quantity and an excess of 1 unit to half of it (SPEC 6.0, 6.2).

    C02-a: one delivery. C02-b: 2 to 4 deliveries. C02-c: 1 to 3 deliveries
    and one return of 5 to 50 percent of one of them, after which the
    received quantity (the deliveries less the return) lies excess units
    below the billed quantity, received + excess, while the deliveries before
    the return cover it (coordinator decision D44): delivered >= billed >
    delivered - returned, that is, returned >= excess. A return of at most 50
    percent of its delivery takes back at most the units that delivery keeps,
    so the returned delivery keeps at least excess units: the count of
    deliveries and the returned one's position are drawn uniformly, and the
    received quantity is split into that many positive parts uniformly among
    the splits whose returned part is at least excess (a uniform split of
    received - excess + 1 units, the returned part then raised by excess - 1).
    The return share is drawn in basis points, uniformly from the smallest
    share whose return takes back at least excess units (least_return_share)
    to 50 percent; the delivered quantity is rounded up so that the share
    stays in range.
    """
    if received < 2 or not 1 <= excess <= received // 2:
        raise ScenarioError(
            f"{received} units received and an excess of {excess}; SPEC 6.2 needs 1 <= 2 x excess <= received"
        )
    if variant == "C02-a":
        return ReceiptPlan((received,))
    if variant == "C02-b":
        return ReceiptPlan(tuple(_split(stream, received, stream.randint(2, min(4, received)))))
    count = stream.randint(1, min(3, received))
    position = stream.randbelow(count)
    parts = _split(stream, received - excess + 1, count)
    parts[position] += excess - 1
    low, high = RETURN_SHARE_BASIS_POINTS
    kept = parts[position]
    share = stream.randint(max(low, least_return_share(kept, excess)), high)
    delivered = -(-kept * 10_000 // (10_000 - share))
    returned = delivered - kept
    if not (returned >= excess and low * delivered <= 10_000 * returned <= high * delivered):
        raise ScenarioError(
            f"a return of {returned} of {delivered} units is not 5 to 50 percent of the delivery or less than the "
            f"excess of {excess}"
        )
    parts[position] = delivered
    return ReceiptPlan(tuple(parts), returned, position)


def least_return_share(kept: int, excess: int) -> int:
    """The smallest share in basis points whose return, from a delivery that keeps kept units, is excess units or more.

    A share s gives the delivery ceil(10,000 x kept / (10,000 - s)) units and
    the return that delivery less kept; that is excess or more exactly when
    s > 10,000 x (excess - 1) / (kept + excess - 1). With kept >= excess the
    result is at most 5,000 (50 percent), whose return is kept units.
    """
    return 10_000 * (excess - 1) // (kept + excess - 1) + 1


def completeness_signal(task: PlannedTask, plan: ReceiptPlan, drawn: str) -> str:
    """The completeness signal of the anomalous line (SPEC 6.2, coordinator decision D52).

    A line with a return bills more than its received quantity (C02-c), so it
    is closed for receiving: the delivered-in-full flag is used only on lines
    without a return. Otherwise the task's planner facet gives the signal
    (C02-a and C02-b deal both, VariantNeeds.facets); a task without one, a
    demo case, takes drawn, the signal drawn from its own stream. The caller
    draws drawn in every case, so the stream's later draws do not depend on
    the variant or the facet.
    """
    if plan.returned:
        return CLOSED_FOR_RECEIVING
    if task.facet is not None and task.facet in SIGNALS:
        return task.facet
    return drawn


class _Receipts:
    """The receipts of one C02 order: every other line in full on the first delivery, the anomalous one as planned."""

    def __init__(self, order: PurchaseOrderRecord, billed: list[int], anomalous: int, in_full: bool) -> None:
        line_ids = [line.po_line_id for line in order.lines]
        self.order = order
        self.anomalous = anomalous
        self.anomalous_id = line_ids[anomalous]
        self.others = {line_id: billed[index] for index, line_id in enumerate(line_ids) if index != anomalous}
        self.in_full = in_full
        self.count = len(line_ids)

    def plant(self, ctx: TaskContext, plan: ReceiptPlan, days: list[date]) -> list[tuple[GoodsReceiptRecord, ...]]:
        """Post the planned receipts on the given days; return the deliveries each invoice line bills.

        The last delivery carries the delivered-in-full flag when that is the
        completeness signal; the return, a receipt of its own with its own
        delivery-note number, follows every delivery. The anomalous line bills
        every one of its deliveries, and so names all of them (coordinator
        decision D35); the return is not a delivery and is never named. Every
        other line bills the first delivery, which received it in full.
        """
        deliveries: list[GoodsReceiptRecord] = []
        for index, units in enumerate(plan.deliveries):
            quantities = {self.anomalous_id: units, **(self.others if index == 0 else {})}
            last = index == len(plan.deliveries) - 1
            deliveries.append(ctx.deliver(self.order, days[index], quantities, delivered_in_full=self.in_full and last))
        if plan.returned:
            ctx.return_goods(self.order, days[len(plan.deliveries)], {self.anomalous_id: plan.returned})
        return [tuple(deliveries if index == self.anomalous else deliveries[:1]) for index in range(self.count)]


def _distractor(ctx: TaskContext, stream: Stream, item: CatalogItem, before: date) -> None:
    """Another closed order of the same item, received in full and paid: its receipt must not count.

    The order is dated 90 to 200 days before the task's order, the receipt 5
    to 15 days after it and the paid invoice 0 to 3 days after that. A vendor
    with a payment fence (near miss N6 of SPEC 6.1, foundations.PaymentFence)
    pays every invoice dated before the fence's invoice before its
    bank-detail change, and TaskContext.post_invoice refuses one that no
    payment run before the change can pay. Such dates are drawn again, up to
    DISTRACTOR_DRAWS times, so that the distractor does not stop the build;
    the first draw is kept whenever the fence can pay it, as on every vendor
    without a fence.
    """
    ordered_on = before - timedelta(days=stream.randint(90, 200))
    quantity = stream.log_uniform(5, 400)
    received_on = ordered_on + timedelta(days=stream.randint(5, 15))
    invoiced_on = received_on + timedelta(days=stream.randint(0, 3))
    for _ in range(DISTRACTOR_DRAWS):
        if _payable(ctx, invoiced_on):
            break
        ordered_on = before - timedelta(days=stream.randint(90, 200))
        received_on = ordered_on + timedelta(days=stream.randint(5, 15))
        invoiced_on = received_on + timedelta(days=stream.randint(0, 3))
    order = ctx.add_order([(item, quantity, ctx.price_in_force(item, ordered_on), True)], ordered_on, status="closed")
    receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: quantity}, delivered_in_full=True)
    ctx.post_invoice(order, receipt, invoiced_on)


def _payable(ctx: TaskContext, invoice_date: date) -> bool:
    """True when TaskContext.post_invoice can pay a paid invoice of this date under the vendor's payment fence.

    As post_invoice computes it: the invoice is posted the day after its date
    and paid on the first payment run on or after its due date, unless the
    fence binds it (foundations.PaymentFence.payment_date), which moves the
    payment before the bank-detail change or finds no day for it.
    """
    fence = ctx.profile.payment_fence
    if fence is None:
        return True
    paid_on = ctx.constants.next_payment_run(ctx.due_date(invoice_date))
    return fence.payment_date(ctx.constants, invoice_date, invoice_date + timedelta(days=1), paid_on) is not None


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
