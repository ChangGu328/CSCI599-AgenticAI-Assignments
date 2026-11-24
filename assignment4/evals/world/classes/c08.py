"""Class C08, partial receipt (test-set specification 6.8), every variant.

Code 8 of SPEC 3.4.1: a line bills more units than its received quantity,
and receiving for that line is open (SPEC 3.4.3): a scheduled delivery for
the line is open and dated after the case date. The module plants one open
purchase order of the vendor that orders every invoiced item at the price in
force, with exactly one partial line: its receipts cover 20 to 90 percent of
its billed quantity, and the rest of its ordered quantity is one or two open
scheduled deliveries dated after the case date. Every other line is received
in full. The invoice cites the order and bills every line at the price in
force in the order line's unit, so no unit, price or quantity-over-receipt
definition applies, and the partial line is in exactly one receiving state:
open. The order is the only open purchase order the task plants
(VariantNeeds.open_orders, coordinator decision D11), and the invoice bills
as many lines as the plan dealt the task, a count inside its bucket of SPEC
5.1, or the task is refused (check_line_count, coordinator decision D16).

Variants (SPEC 6.0 and 6.8):

- C08-a: one receipt posted and one scheduled delivery open; the invoice
  bills the partial line's full ordered quantity;
- C08-b: 2 or 3 receipts of the partial line posted, the remainder of the
  order line open in one or two scheduled deliveries;
- C08-c: several lines (2 to 6); only the partial line is open, and every
  other line is complete under SPEC 3.4.3: either its order line is closed
  for receiving, or its latest delivery, a receipt of those lines alone, is
  flagged as delivered in full.

Parameters (SPEC 6.8): the received share of the partial line is 20 to 90
percent of its billed quantity; 1 to 3 receipts are posted, each with a
delivery-note number and dated before the invoice date, so no receiving
record of the order is dated after the case date (gold.check_receiving_dates);
at least one scheduled delivery is open, dated 1 to 45 days after the case
date. The partial line's position is drawn once, uniformly among all the
invoice's lines (SPEC 5.1), as the first draw of the task's stream, before
feasibility and never again because of it (coordinator decision D63); an
item that leaves the total in its band with the smallest billed quantity
the variant needs is then placed there, the drawn one when it can, else one
drawn uniformly among those that can (draw_partial_line). In half the
tasks each receipt of the partial line also has a closed scheduled delivery
on its own date, which must not count as open (SPEC 6.8, Hard: the decision
turns on the receiving status alone).
Every line names every receipt posted against its order line, the partial
line all of its 1 to 3 (coordinator decision D35, contract 11.6), so the
vendor's shipments of those deliveries record the invoice. Gold follows from
the gold engine: hold, payable 0, code partial_receipt, clause the receipt
rule of the payables policy, with the partial line as the need's case line.
check_world checks the three parameters once more on the finished world,
complete worlds included (invariants.CLASS_CHECKS["C08"], check_c08_tasks).

Quantities. The billed quantities are SPEC 5.1's shared draw
(TaskContext.quantities, coordinator decision D22): each line log-uniform up
to 2,000 units, the partial line from the variant's smallest billed quantity
(MINIMUM_BILLED) and every other line from 1, conditioned on the total
landing in the band. The partial line's received share is drawn uniformly
from 20 to 90 percent of its billed quantity (SPEC 6.8 gives the range), and
in C08-b and C08-c its order adds up to a fifth of the billed quantity to the
open remainder, so that order line may order more than 2,000 units: SPEC
5.1's quantity row binds invoice lines (coordinator decision D23).

The anchor (coordinator decision D29). The records phase picks the items,
after every contract phase has reserved its own; a task whose total band
needs an item that reaches the band on a line of its own (reaches_alone: some
billed quantity of the variant's smallest to MAX_QUANTITY units totals inside
the band at the item's price) could then find every such item taken by a
later task or sequence. So the contract phase reserves such an item, the
anchor, where the band needs one (anchor_item), and the invoice bills it:

- a one-line task always reserves its line's item (D29). In the upper band
  that is an item of 5.00 USD or more; in the lower band every unit price of
  SPEC 5.1 (1.00 to 2,000.00 USD) reaches the band alone, so the draw ranges
  over all the free goods and only secures the item;
- a task of several lines in the upper band reserves one only when the free
  goods that do not reach the band alone cannot carry it together in a count
  of the task's bucket of lines, that is, when its band rests on an item that
  reaches it alone, the kind that other tasks' one-line anchors and the
  sequences' pack lines seek too; any count of its bucket of the other goods
  then completes an invoice in the band (SPEC 5.1);
- a task of several lines in the lower band reserves none: any count of its
  bucket of lines (2 or more) reaches the band's bottom at the lowest unit
  price of SPEC 5.1.

An anchor is a goods item of the vendor that no other task or sequence has
reserved and that no tier table and no registered amendment of the plan
names, so its schedule price is its flat price in force on the task's dates
(the records phase checks it); it is drawn uniformly among such items that
reach the band alone, those of the vendor's main product group first (a
second group serves the tasks that add tier tables or restate a schedule),
and the invoice bills it at a drawn line position. A task that needs an
anchor and finds none is refused in its contract phase (one line), or in its
records phase when its items cannot reach the band (several lines). The
parameters record the reserved item (reserved_item, null without one).
"""

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world.canonical import JsonObject, JsonValue
from evals.world.contracts import (
    CatalogItem,
    ContractPlan,
    ItemPriceChange,
    PackSizeChange,
    PriceRow,
    ScheduleReplacement,
    TierRow,
    TierTable,
)
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.ledger import GoodsReceiptRecord
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    ClassModule,
    ContractDraft,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
)
from evals.world.spec_tables import UNIT_PRICE_CENTS, line_bucket
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltTask, GeneratedWorld

CLOSED_FOR_RECEIVING = "closed_for_receiving"
DELIVERED_IN_FULL = "delivered_in_full"
COMPLETENESS_SIGNALS = (CLOSED_FOR_RECEIVING, DELIVERED_IN_FULL)
# The received share of the partial line, in percent of its billed quantity (SPEC 6.8).
RECEIVED_SHARE_PERCENT = (20, 90)
# The receipts posted against the compared order (SPEC 6.8).
RECEIPTS_POSTED = (1, 3)
# The smallest billed quantity of the partial line: room for a received share of 20 to 90 percent below it,
# received by at least two receipts in C08-b.
MINIMUM_BILLED = {"C08-a": 2, "C08-b": 3, "C08-c": 2}
ITEM_ATTEMPTS = 20
# How many days after the case date an open scheduled delivery falls.
OPEN_AFTER_CASE_DATE_DAYS = (1, 45)
# Each C08 task plants one open purchase order on its vendor, the compared order (planner, SPEC 6.9; D11).
VARIANT_NEEDS = {
    "C08-a": VariantNeeds(open_orders=1),
    "C08-b": VariantNeeds(open_orders=1),
    "C08-c": VariantNeeds(lines=(2, 6), open_orders=1),
}

# One planned receipt: the quantity per order-line id, and whether its delivery note is flagged delivered in full.
type PlannedReceipt = tuple[dict[str, int], bool]


class PartialReceipt(ClassModule):
    """C08: one line bills more than its received quantity while a scheduled delivery for it is open."""

    class_id = "C08"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        """Reserve the task's anchor where its band needs one (coordinator decision D29; anchor_item)."""
        anchor = anchor_item(task, draft)
        if anchor is not None:
            draft.reserve(task.task_id, [anchor])

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c08")
        candidates = ctx.flat_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        smallest = MINIMUM_BILLED[task.variant]
        anchor = _reserved_anchor(task, ctx, candidates, day)
        if task.case.line_count == 1:
            items = [_one_line_item(task, anchor, prices, smallest)]
        else:
            items = _lines(ctx, task, candidates, prices, smallest, anchor)
        items, partial = draw_partial_line(stream, items, prices, smallest, task.case.total_range[1])
        billed = ctx.quantities(
            [prices[item.item_number] for item in items],
            minimum=[smallest if index == partial else 1 for index in range(len(items))],
        )
        units = billed[partial]
        low, high = RECEIVED_SHARE_PERCENT
        fewest_receipts = 2 if task.variant == "C08-b" else 1
        received = stream.randint(max(fewest_receipts, -(-units * low // 100)), units * high // 100)
        ordered = units if task.variant == "C08-a" else units + stream.randbelow(units // 5 + 1)
        signal = stream.choice(COMPLETENESS_SIGNALS) if task.variant == "C08-c" else None
        parts = _split(stream, received, _partial_receipts(stream, task.variant, signal, received))
        count = len(parts) + (1 if signal == DELIVERED_IN_FULL else 0)
        last = day - timedelta(days=1 + stream.randbelow(10))
        ordered_on = last - timedelta(days=10 * count + stream.randint(5, 25))
        order = ctx.add_order(
            [
                (
                    item,
                    ordered if index == partial else billed[index],
                    prices[item.item_number],
                    signal == CLOSED_FOR_RECEIVING and index != partial,
                )
                for index, item in enumerate(items)
            ],
            ordered_on,
        )
        line_ids = [line.po_line_id for line in order.lines]
        partial_line = order.lines[partial]
        others = {line_id: billed[index] for index, line_id in enumerate(line_ids) if index != partial}
        receipts: list[PlannedReceipt] = [({partial_line.po_line_id: part}, False) for part in parts]
        if signal == DELIVERED_IN_FULL:
            receipts.insert(stream.randbelow(len(receipts) + 1), (others, True))
        else:
            receipts[0] = ({**others, **receipts[0][0]}, False)
        billed_by: dict[str, list[GoodsReceiptRecord]] = {line_id: [] for line_id in line_ids}
        closed = stream.chance(1, 2)
        for received_on, (quantities, in_full) in zip(
            _receipt_days(stream, ordered_on, last, count), receipts, strict=True
        ):
            delivery = ctx.deliver(order, received_on, quantities, delivered_in_full=in_full)
            for line_id in quantities:
                billed_by[line_id].append(delivery)
            if closed and partial_line.po_line_id in quantities:
                ctx.schedule_delivery(partial_line, quantities[partial_line.po_line_id], received_on, status="closed")
        remainder = ordered - received
        open_count = 2 if task.variant != "C08-a" and remainder >= 2 and stream.chance(1, 3) else 1
        offsets = sorted(
            stream.sample(range(OPEN_AFTER_CASE_DATE_DAYS[0], OPEN_AFTER_CASE_DATE_DAYS[1] + 1), open_count)
        )
        open_parts = _split(stream, remainder, open_count)
        scheduled: list[JsonValue] = []
        for offset, quantity in zip(offsets, open_parts, strict=True):
            scheduled_on = dates.case_date + timedelta(days=offset)
            ctx.schedule_delivery(partial_line, quantity, scheduled_on)
            scheduled.append({"quantity": quantity, "scheduled_on": scheduled_on.isoformat()})
        parameters: JsonObject = {
            "partial_line": partial + 1,
            "billed_units": units,
            "received_units": received,
            "received_share_basis_points": received * 10_000 // units,
            "ordered_units": ordered,
            "receipts": count,
            "partial_receipt_units": list(parts),
            "open_scheduled_deliveries": scheduled,
            "closed_scheduled_deliveries": closed,
            "completeness_signal": signal,
            "reserved_item": None if anchor is None else anchor.item_number,
        }
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, billed[index], prices[item.item_number], deliveries=billed_by[line_ids[index]])
                for index, item in enumerate(items)
            ),
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def check_line_count(task: PlannedTask, count: int) -> None:
    """Refuse an invoice whose count of goods lines lies outside the bucket the plan dealt the task.

    SPEC 5.1 deals the 120 tasks 1, 2 to 3 and 4 to 6 lines in shares of 30,
    45 and 25 percent; a task keeps the bucket of its planned count
    (coordinator decision D16), so a module refuses the scenario rather than
    bill another count silently.
    """
    low, high = line_bucket(task.case.line_count)
    if not low <= count <= high:
        raise ScenarioError(
            f"the invoice can bill {count} lines, outside the planned bucket of {low} to {high} lines (SPEC 5.1)"
        )


def reaches_alone(price: int, band: tuple[int, int], smallest: int = 1) -> bool:
    """True when one line at this unit price totals inside the band with smallest to MAX_QUANTITY units (SPEC 5.1)."""
    low, high = band
    return max(smallest, -(-low // price)) <= min(MAX_QUANTITY, high // price)


# The contract phase: the anchor (coordinator decision D29) -------------------------------------------------------


def anchor_item(task: PlannedTask, draft: ContractDraft) -> CatalogItem | None:
    """The goods item the task reserves as its anchor, or None when its band needs none (module docstring).

    The candidates are the vendor's goods that no other task or sequence has
    reserved and that no tier table and no registered amendment of the plan
    names so far; each is judged at its schedule price, its flat price in
    force on every task date. A one-line task takes one that reaches its band
    alone and is refused when there is none (D29); a task of several lines
    takes one only when the band rests on such an item (_band_needs_anchor),
    and otherwise, or when there is none, reserves nothing. The draw is
    uniform, among the vendor's main product group first.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    named = _named_items(plan)
    band = task.case.total_range
    smallest = MINIMUM_BILLED[task.variant]
    free = {
        item: _schedule_price(plan, item)
        for item in plan.catalog
        if held.get(item.item_number, task.task_id) == task.task_id and item.item_number not in named
    }
    reaching = [item for item, price in free.items() if reaches_alone(price, band, smallest)]
    if task.case.line_count != 1:
        others = [price for item, price in free.items() if item not in reaching]
        if not reaching or not _band_needs_anchor(task, others):
            return None
    elif not reaching:
        raise ScenarioError(
            f"no free goods item of {draft.vendor_code} totals inside {band} on a line of its own ({smallest} to "
            f"{MAX_QUANTITY} units), as the one-line task {task.task_id} needs (coordinator decision D29)"
        )
    main = [item for item in reaching if item.product_group == draft.profile.groups[0]]
    pool = sorted(main or reaching, key=lambda item: item.item_number)
    return draft.stream(task.task_id, "c08/anchor").choice(pool)


def _band_needs_anchor(task: PlannedTask, others: Sequence[int]) -> bool:
    """True when a task of several lines cannot reach its band's bottom without an item that reaches the band alone.

    others are the unit prices of the free goods that do not reach the band
    alone. When the task's fewest lines reach the band's bottom at the lowest
    unit price of SPEC 5.1 (the lower band), no item is needed; otherwise the
    dearest of others, as many as the bucket allows and at least its fewest,
    must reach it at MAX_QUANTITY units each, or the task needs one.
    """
    low = task.case.total_range[0]
    fewest, most = line_bucket(task.case.line_count)
    if fewest * UNIT_PRICE_CENTS[0] * MAX_QUANTITY >= low:
        return False
    count = min(most, len(others))
    return count < fewest or sum(sorted(others)[len(others) - count :]) * MAX_QUANTITY < low


def _named_items(plan: ContractPlan) -> set[str]:
    """The items a tier table or a registered amendment of the plan names, whose price is not their schedule row's.

    Tier tables: the agreement's, the schedules' and the restated rows'.
    Amendments: a changed line, every item of a restated schedule, a pack
    size change.
    """
    tables: list[TierTable] = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    named: set[str] = set()
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement):
                tables += [row.table for row in change.rows if isinstance(row, TierRow)]
                letter = change.schedule_letter
                named |= {item.item_number for item in plan.catalog if plan.schedule_of_item(item).letter == letter}
            elif isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    return named | {item.item_number for table in tables for item in plan.covered_items(table)}


def _schedule_price(plan: ContractPlan, item: CatalogItem) -> int:
    """The unit price of the item's row in its schedule."""
    rows = plan.schedule_of_item(item).rows
    return next(row.unit_price_cents for row in rows if isinstance(row, PriceRow) and row.item == item)


# The records phase: the items -------------------------------------------------------------------------------------


def _reserved_anchor(
    task: PlannedTask, ctx: TaskContext, candidates: Sequence[CatalogItem], day: date
) -> CatalogItem | None:
    """The item the task reserved in its contract phase, or None; it must have a flat price in force on the day."""
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    reserved = [item for item in ctx.profile.catalog if held.get(item.item_number) == task.task_id]
    if len(reserved) > 1:
        raise ScenarioError(f"{task.task_id} holds {len(reserved)} reserved items, not one anchor")
    if not reserved:
        return None
    if reserved[0] not in candidates:
        raise ScenarioError(
            f"item {reserved[0].item_number}, which {task.task_id} reserved, has no flat price on {day}"
        )
    return reserved[0]


def _one_line_item(
    task: PlannedTask, anchor: CatalogItem | None, prices: Mapping[str, int], smallest: int
) -> CatalogItem:
    """A one-line invoice's item: the anchor the task reserved, which must reach the band alone (D29)."""
    if anchor is None:
        raise ScenarioError(f"the one-line task {task.task_id} reserved no item in its contract phase (D29)")
    if not reaches_alone(prices[anchor.item_number], task.case.total_range, smallest):
        raise ScenarioError(
            f"item {anchor.item_number}, which {task.task_id} reserved, cannot total inside {task.case.total_range} "
            "on a line of its own"
        )
    return anchor


def _lines(
    ctx: TaskContext,
    task: PlannedTask,
    candidates: Sequence[CatalogItem],
    prices: Mapping[str, int],
    smallest: int,
    anchor: CatalogItem | None = None,
) -> list[CatalogItem]:
    """The invoice's items, in a drawn order, of which at least one can carry the partial line.

    An item can carry it when the invoice still fits its total band with
    smallest units on that item's line and one unit on every other (SPEC 5.1;
    _fitting). The items keep the planned bucket of lines (check_line_count),
    and C08-c bills at least two lines; the task is refused when no draw of
    items holds all three. The anchor, when the task reserved one, is among
    the items, at a drawn position. The partial line's position is drawn
    afterwards, among all the lines (draw_partial_line).
    """
    high = task.case.total_range[1]
    required: tuple[CatalogItem, ...] = () if anchor is None else (anchor,)
    for attempt in range(ITEM_ATTEMPTS):
        items = ctx.choose_items(
            candidates, task.case.line_count, prices, required=required, name=f"c08/items/{attempt}"
        )
        if anchor is not None:
            items = ctx.stream(f"c08/order/{attempt}").shuffled(items)
        low_lines, high_lines = line_bucket(task.case.line_count)
        in_bucket = low_lines <= len(items) <= high_lines
        if _fitting(items, prices, smallest, high) and in_bucket and (task.variant != "C08-c" or len(items) >= 2):
            return items
    raise ScenarioError(
        f"no items of {ctx.vendor_code} make a {task.variant} invoice of {task.case.line_count} lines (bucket "
        f"{line_bucket(task.case.line_count)}) inside {task.case.total_range}"
    )


def _fitting(items: Sequence[CatalogItem], prices: Mapping[str, int], smallest: int, high: int) -> list[int]:
    """The positions whose item keeps the invoice within high with smallest units on its line and one on every other."""
    total = sum(prices[item.item_number] for item in items)
    return [index for index, item in enumerate(items) if total + (smallest - 1) * prices[item.item_number] <= high]


def draw_partial_line(
    stream: Stream, items: Sequence[CatalogItem], prices: Mapping[str, int], smallest: int, high: int
) -> tuple[list[CatalogItem], int]:
    """The items and the position of the partial line, drawn once and uniformly among all the lines (D63).

    SPEC 5.1: in line-level classes the anomalous line is drawn uniformly
    among the lines. Coordinator decision D63: the position is the first draw
    of the task's stream task/<task id>/c08, randbelow(number of lines), made
    before feasibility and never drawn again because of it. When the item at
    that position cannot carry the variant's smallest billed quantity within
    the band's top (_fitting), it trades places with an item that can, drawn
    uniformly among those from the child stream task/<task id>/c08/fitting;
    the item on the partial line is so uniform among the items that can carry
    it, and the position stays the first draw. ScenarioError when no item
    can (_lines draws items that leave at least one).
    """
    position = stream.randbelow(len(items))
    fitting = _fitting(items, prices, smallest, high)
    if not fitting:
        raise ScenarioError(f"no line can bill {smallest} units within {high} cents")
    ordered = list(items)
    if position not in fitting:
        other = stream.child("fitting").choice(fitting)
        ordered[position], ordered[other] = ordered[other], ordered[position]
    return ordered, position


def _partial_receipts(stream: Stream, variant: str, signal: str | None, received: int) -> int:
    """How many receipts of the partial line: one (C08-a), two or three (C08-b), one to three in all (C08-c).

    In C08-c with the delivered-in-full signal the other lines arrive on a
    receipt of their own, so the partial line has at most two.
    """
    if variant == "C08-a":
        return 1
    if variant == "C08-b":
        return stream.randint(2, min(3, received))
    return stream.randint(1, min(2 if signal == DELIVERED_IN_FULL else 3, received))


def _split(stream: Stream, total: int, count: int) -> list[int]:
    """count positive parts of total, in a drawn order."""
    cuts = sorted(stream.sample(range(1, total), count - 1))
    return [upper - lower for lower, upper in zip([0, *cuts], [*cuts, total], strict=True)]


def _receipt_days(stream: Stream, ordered_on: date, last: date, count: int) -> list[date]:
    """count distinct receipt dates after the order date, the last one on last."""
    span = (last - ordered_on).days - 1
    if span < count:
        raise ScenarioError("too few days between the order and its last receipt")
    offsets = sorted(stream.sample(range(1, span + 1), count - 1))
    return [ordered_on + timedelta(days=offset) for offset in offsets] + [last]


# The check of a finished world (invariants.CLASS_CHECKS) -------------------------------------------------------


def check_c08_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every built C08 task once more on the finished world: the parameters of SPEC 6.8.

    Read from the ledger on the case date, as SPEC 3.4.3 counts: every line
    that bills more than its received quantity has received 20 to 90 percent
    of its billed quantity and has an open scheduled delivery dated after the
    case date, at least one line does, and 1 to 3 receipts are posted against
    the compared order by the case date.
    """
    for built in generated.tasks:
        if built.task.class_id == "C08":
            problem = _c08_problem(view, built)
            if problem is not None:
                raise GenerationError(f"{built.task.task_id} ({built.task.variant}): {problem} (SPEC 6.8)")


def _c08_problem(view: WorldView, built: "BuiltTask") -> str | None:
    """What breaks SPEC 6.8 in one built C08 task, or None."""
    facts, order = built.case.facts, built.case.evaluation.compared_po
    if order is None:
        return "the matching rule selects no compared order"
    case_date = facts.case_date
    lines = {view.item(line.item_id).item_number: line for line in view.order_lines(order.po_id)}
    receipts: set[str] = set()
    for line in lines.values():
        posted = view.receipts(line.po_line_id)
        receipts |= {receipt.receipt_id for receipt, _ in posted if receipt.received_on <= case_date}
    if not RECEIPTS_POSTED[0] <= len(receipts) <= RECEIPTS_POSTED[1]:
        return f"{len(receipts)} receipts are posted against the compared order {order.po_number}"
    low, high = RECEIVED_SHARE_PERCENT
    partial = 0
    for goods in facts.goods:
        ordered = lines.get(goods.item_number)
        if ordered is None:
            return f"the compared order does not order item {goods.item_number}"
        received = sum(
            row.quantity_received
            for receipt, row in view.receipts(ordered.po_line_id)
            if receipt.received_on <= case_date
        )
        if goods.quantity <= received:
            continue
        partial += 1
        if not low * goods.quantity <= 100 * received <= high * goods.quantity:
            return f"line {goods.line_no} has received {received} of the {goods.quantity} units it bills"
        if not any(row.status == "open" and row.scheduled_on > case_date for row in view.scheduled(ordered.po_line_id)):
            return f"line {goods.line_no} has no open scheduled delivery dated after the case date {case_date}"
    if not partial:
        return "no line bills more than its received quantity"
    return None


CLASS = PartialReceipt()
CLASS_CHECKS["C08"] = check_c08_tasks
