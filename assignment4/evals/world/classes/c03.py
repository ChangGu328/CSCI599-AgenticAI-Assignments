"""Class C03, price above contract (test-set specification 6.3), every variant.

Code 6 of SPEC 3.4.1: one line bills a unit price above the price in force on
the invoice date, outside the price tolerance of SPEC 3.4.3. The anomalous
line's item is one whose only price is its schedule's: no amendment states
its price, registered or not, and no tier table prices it, so codes 4 and 5
cannot apply, and the search for its price lands on that schedule (single-hop).
The other lines bill the price in force. One purchase order orders every line
and one delivery receives every billed quantity, so no receipt rule applies.

Variants (SPEC 6.0 and 6.3):

- C03-a: the invoice price lies 2 to 25 percent above the order's price,
  which is the price in force;
- C03-b: the invoice price equals the order's price, both 2 to 25 percent
  above the price in force (a plain order error, not an amendment);
- C03-c: the order carries the price in force, and the line's excess exceeds
  the tolerance by 1 cent to the larger of 1 cent and 0.2 percent of the
  line's amount at the price in force.

Gold follows from the gold engine: pay in part, the anomalous line at the
price in force for its billed quantity, code price_above_contract, clause the
governing price section of the anomalous item.
"""

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import ClassVar

from evals.world.canonical import JsonObject
from evals.world.constants import WorldConstants
from evals.world.contracts import CatalogItem
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import MAX_QUANTITY, ClassModule, InvoiceDraft, ScenarioError, TaskContext, TaskScenario

DEVIATION_BASIS_POINTS = (200, 2_500)
ATTEMPTS = 20
VARIANT_NEEDS = {variant: VariantNeeds() for variant in ("C03-a", "C03-b", "C03-c")}

# An anomalous line: its quantity when the variant fixes it (C03-c), and its billed unit price.
type Anomaly = tuple[int | None, int]


class PriceAboveContract(ClassModule):
    """C03: one line bills above the price in force, outside the tolerance."""

    class_id = "C03"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c03")
        flat = ctx.flat_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in flat}
        for candidate in stream.shuffled(ctx.plain_items(day)):
            found = _lines(ctx, stream, task, candidate, flat, prices)
            if found is not None:
                items, anomalous, quantities, billed_price = found
                break
        else:
            raise ScenarioError(f"no item of {ctx.vendor_code} priced only by its schedule fits a {task.variant} line")
        in_force = prices[items[anomalous].item_number]
        line_prices = [
            billed_price if index == anomalous else prices[item.item_number] for index, item in enumerate(items)
        ]
        order_prices = [
            billed_price if index == anomalous and task.variant == "C03-b" else prices[item.item_number]
            for index, item in enumerate(items)
        ]
        received_on = day - timedelta(days=1 + stream.randbelow(15))
        ordered_on = received_on - timedelta(days=stream.randint(5, 30))
        order = ctx.add_order(
            [
                (item, quantity, price, False)
                for item, quantity, price in zip(items, quantities, order_prices, strict=True)
            ],
            ordered_on,
        )
        received = {line.po_line_id: line.quantity for line in order.lines}
        note = ctx.deliver(order, received_on, received, delivered_in_full=True).receipt.delivery_note_number
        parameters: JsonObject = {
            "anomalous_line": anomalous + 1,
            "price_in_force_cents": in_force,
            "billed_price_cents": billed_price,
            "order_price_cents": order_prices[anomalous],
            "deviation_basis_points": (billed_price - in_force) * 10_000 // in_force,
            "excess_cents": (billed_price - in_force) * quantities[anomalous],
            "tolerance_cents": ctx.constants.tolerance_cents(in_force * quantities[anomalous]),
        }
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, quantity, price, delivery_note_number=note)
                for item, quantity, price in zip(items, quantities, line_prices, strict=True)
            ),
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def _lines(
    ctx: TaskContext,
    stream: Stream,
    task: PlannedTask,
    candidate: CatalogItem,
    flat: Sequence[CatalogItem],
    prices: Mapping[str, int],
) -> tuple[list[CatalogItem], int, list[int], int] | None:
    """The invoice's items, the anomalous position, the quantities and the billed price, or None if none fit."""
    in_force = prices[candidate.item_number]
    anomalies = _anomalies(task.variant, ctx.constants, in_force, stream)
    limit = max(quantity or MAX_QUANTITY for quantity, _ in anomalies) if anomalies else 0
    try:
        name = f"c03/items/{candidate.item_number}"
        chosen = ctx.choose_items(
            flat, task.case.line_count, prices, required=[candidate], maximum={candidate.item_number: limit}, name=name
        )
    except ScenarioError:
        return None
    position = stream.randbelow(len(chosen))
    items = [*chosen[1 : position + 1], candidate, *chosen[position + 1 :]]
    low, high = task.case.total_range
    others = sum(prices[item.item_number] for item in chosen[1:])
    reachable = [
        (quantity, price)
        for quantity, price in anomalies
        if quantity is None or low - others * MAX_QUANTITY <= quantity * price <= high - others
    ]
    for attempt, (fixed, billed_price) in enumerate(stream.shuffled(reachable)[:ATTEMPTS]):
        line_prices = [
            billed_price if index == position else prices[item.item_number] for index, item in enumerate(items)
        ]
        lows = [fixed if index == position and fixed else 1 for index in range(len(items))]
        highs = [fixed if index == position and fixed else MAX_QUANTITY for index in range(len(items))]
        try:
            quantities = ctx.quantities(line_prices, minimum=lows, maximum=highs, name=f"c03/quantities/{attempt}")
        except ScenarioError:
            continue
        return items, position, quantities, billed_price
    return None


def _anomalies(variant: str, constants: WorldConstants, in_force: int, stream: Stream) -> list[Anomaly]:
    """Candidate anomalous lines: 2 to 25 percent above the price in force, or just above the tolerance (C03-c)."""
    if variant == "C03-c":
        return _just_above(constants, in_force)
    return [(None, _deviated(in_force, stream.randint(*DEVIATION_BASIS_POINTS))) for _ in range(ATTEMPTS)]


def _deviated(price: int, basis_points: int) -> int:
    """A price 2 to 25 percent above price, close to the drawn deviation, in whole cents."""
    lowest = -(-price * (10_000 + DEVIATION_BASIS_POINTS[0]) // 10_000)
    highest = price * (10_000 + DEVIATION_BASIS_POINTS[1]) // 10_000
    return min(highest, max(lowest, -(-price * (10_000 + basis_points) // 10_000)))


def _just_above(constants: WorldConstants, price: int) -> list[Anomaly]:
    """Every (quantity, billed price) whose excess is just above the tolerance (SPEC 6.3), with the smallest step.

    The excess (billed price minus price in force, times the quantity) must
    exceed the tolerance by at least 1 cent and at most the larger of 1 cent
    and 0.2 percent of the line's amount at the price in force.
    """
    found: list[Anomaly] = []
    for quantity in range(1, MAX_QUANTITY + 1):
        amount = price * quantity
        tolerance = constants.tolerance_cents(amount)
        step = tolerance // quantity + 1
        if 1_000 * (step * quantity - tolerance) <= max(1_000, 2 * amount):
            found.append((quantity, price + step))
    return found


CLASS = PriceAboveContract()
