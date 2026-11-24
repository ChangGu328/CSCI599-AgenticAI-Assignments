"""Class C03, price above contract (test-set specification 6.3), every variant.

Code 6 of SPEC 3.4.1: one line bills a unit price above the price in force on
the invoice date, outside the price tolerance of SPEC 3.4.3. The anomalous
line's item is one whose only price is its schedule's: no registered
amendment states its price and no tier table prices it, so codes 4 and 5
cannot apply, and the search for its price lands on that schedule
(single-hop). An unregistered document may name the item; the line never
bills a price that any document of the vendor states for it (decisions D38
and D56, below).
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

Every billed unit price lies in SPEC 5.1's range, 1.00 to 2,000.00 USD. The
anomalous item is one whose price in force admits the variant's whole range
there (every deviation of 2 to 25 percent; every quantity and excess that the
C03-c rule allows), so the deviation and the excess are drawn from their whole
ranges and never cut to fit. Quantities follow SPEC 5.1 and coordinator
decision D22: each line's quantity is drawn log-uniform within its class rule,
conditioned on the invoice total landing in the case's band. In C03-a and
C03-b every line bills 1 to 2,000 units (TaskContext.quantities). In C03-c
the anomalous line's quantity is drawn log-uniform among the quantities the
excess rule allows and its step uniformly within the rule's range for that
quantity, the other lines bill 1 to 2,000 units, and the draw of all lines is
conditioned on the band: the anomalous line is drawn from its share of that
law (excess_line), then the other lines given it (TaskContext.quantities with
the anomalous line fixed), which together is the law exactly. The task bills
a count of lines inside its planned bucket of SPEC 5.1, the planned count
when the vendor's items allow it. Each task plants one open purchase order on
its vendor, its compared order (VariantNeeds.open_orders).

C03-c reserves its anomalous item in its contract phase (coordinator decision
D34, which extends D29), so that no later contract phase of another task or
sequence takes it: an item of the vendor's goods that no other task holds, no
tier table or registered amendment names so far, whose schedule price lies in
SPEC 5.1's range and admits the variant's whole range, and with which a count
of the task's bucket can reach its band (reserved_item); among such items one
of the vendor's main product group is drawn uniformly, else one of the
others (a second product group serves the tasks that add tier tables or
restate a schedule). The records phase bills that item as the anomalous one and
refuses the task when it is no longer plainly priced or fits no line. The class
parameters record it (reserved_item, null in C03-a and C03-b), as C08, N2 and
C12 record theirs.

Order-4 ambiguity (coordinator decisions D38 and D56, SPEC 3.4.1 order 4 and
4.8 F1): the anomalous line bills a price that differs from the price in
force, and it never bills a unit price that a document of the vendor that
does not govern on the invoice date states for its item, since such a price
could read as code 4 (the price of a superseded document or of an amendment
that does not govern). The prices avoided (stated_prices) are every price
that any document of the vendor states for the item: its registered
statements of the item's price or tiers (the agreement, every schedule
revision and restatement, amendments countersigned or not, governing on the
invoice date or not, stage-I texts included) and the rows of its
unregistered documents (draft amendments, near-duplicate restatements, price
lists and stage-I decoys) that name it. The one governing statement among
them states the price in force, which the anomalous line never bills, so
every other price of the set is one of a text that does not govern. Other
vendors' documents do not count (C03-b's Hard line puts the invoiced price in
other vendors' schedules on purpose). A C03-a or C03-b deviation that lands on
one is drawn again; a C03-c draw that lands on one is refused and drawn again
within the law (excess_line, _draw_excess). The records phase runs after the
corpus is built and every draft and decoy is priced
(foundations.price_draft_decoys), so the set is final when the price is drawn.

The anomalous position (SPEC 5.1, "drawn uniformly among the lines";
coordinator decision D63): for a count of n lines, the anomalous line sits at
1 + the first draw randbelow(n) of the task's stream task/<task id>/c03/position
(anomalous_position, POSITION_STREAM; contract 11.7, section b7-fix). It is
drawn once the count is set and before any item or quantity is drawn, and it
is the same for every candidate item and every attempt of the other items: a
line set that cannot carry the anomaly changes the other items or the
quantities, never the position. Only when no attempt of the planned count
fits does the task bill another count of its bucket, and the position is then
the first draw for that count.

Gold follows from the gold engine: pay in part, the anomalous line at the
price in force for its billed quantity, code price_above_contract, clause the
governing price section of the anomalous item.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import ClassVar

from evals.world.canonical import JsonObject
from evals.world.classes.c02 import bucket_counts, in_unit_price_range
from evals.world.constants import WorldConstants
from evals.world.contracts import (
    CatalogItem,
    ContractPlan,
    DecoyPlan,
    ItemPriceChange,
    PackSizeChange,
    Price,
    PriceRow,
    ScheduleReplacement,
    StageIDocument,
    Term,
    TierRow,
    TierTable,
)
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    QUANTITY_ATTEMPTS,
    QUANTITY_DRAWS,
    ClassModule,
    ContractDraft,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
)
from evals.world.spec_tables import UNIT_PRICE_CENTS

DEVIATION_BASIS_POINTS = (200, 2_500)
# A C03-a or C03-b deviation whose price a document of the vendor states for the item is drawn again, at most this
# many times (D38, D56); every item admits at least 23 distinct deviated prices, and a vendor's documents state a few
# prices for one item at most.
DEVIATION_DRAWS = 50
# Each variant plants one open purchase order on its vendor: the compared order.
VARIANT_NEEDS = {variant: VariantNeeds(open_orders=1) for variant in ("C03-a", "C03-b", "C03-c")}
# The task stream whose first draw places the anomalous line (coordinator decision D63; contract 11.7, b7-fix).
POSITION_STREAM = "c03/position"


@dataclass(frozen=True)
class ExcessSteps:
    """For one billed quantity of a C03-c line, the price steps above the price in force that SPEC 6.3 allows.

    A step s makes the excess s times quantity; it exceeds the tolerance by
    1 cent to the larger of 1 cent and 0.2 percent of the line's amount at
    the price in force exactly when lowest <= s <= highest.
    """

    quantity: int
    lowest: int
    highest: int


@dataclass(frozen=True)
class _Found:
    """The lines a C03 task bills: items, the anomalous position, quantities and the anomalous billed price."""

    items: list[CatalogItem]
    position: int
    quantities: list[int]
    billed_price: int


class PriceAboveContract(ClassModule):
    """C03: one line bills above the price in force, outside the tolerance."""

    class_id = "C03"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        """C03-c reserves its anomalous item (coordinator decision D34; reserved_item)."""
        if task.variant == "C03-c":
            draft.reserve(task.task_id, [reserved_item(task, draft)])

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c03")
        flat = ctx.flat_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in flat}
        pool = [item for item in flat if in_unit_price_range(prices[item.item_number])]
        candidates = [
            item
            for item in ctx.plain_items(day)
            if item in pool and admits_whole_range(task.variant, ctx.constants, prices[item.item_number])
        ]
        if task.variant == "C03-c":
            candidates = [_held_item(task, ctx, candidates)]
        found = None
        for candidate in stream.shuffled(candidates):
            others = [item for item in pool if item != candidate]
            forbidden = stated_prices(ctx, candidate)
            found = _lines(ctx, stream, task, candidate, others, prices, forbidden=forbidden)
            if found is not None:
                break
        if found is None:
            raise ScenarioError(
                f"no item of {ctx.vendor_code} priced only by its schedule fits a {task.variant} line among "
                f"{len(candidates)} whose price in force admits the variant's whole range"
            )
        items, anomalous, quantities = found.items, found.position, found.quantities
        in_force = prices[items[anomalous].item_number]
        line_prices = [
            found.billed_price if index == anomalous else prices[item.item_number] for index, item in enumerate(items)
        ]
        order_prices = [
            found.billed_price if index == anomalous and task.variant == "C03-b" else prices[item.item_number]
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
        delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
        excess = (found.billed_price - in_force) * quantities[anomalous]
        tolerance = ctx.constants.tolerance_cents(in_force * quantities[anomalous])
        parameters: JsonObject = {
            "anomalous_line": anomalous + 1,
            "price_in_force_cents": in_force,
            "billed_price_cents": found.billed_price,
            "order_price_cents": order_prices[anomalous],
            "deviation_basis_points": (found.billed_price - in_force) * 10_000 // in_force,
            "excess_cents": excess,
            "tolerance_cents": tolerance,
            "excess_over_tolerance_cents": excess - tolerance,
            # The item C03-c reserved in its contract phase (D34), as C08, N2 and C12 record theirs; null otherwise.
            "reserved_item": items[anomalous].item_number if task.variant == "C03-c" else None,
        }
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, quantity, price, deliveries=(delivery,))
                for item, quantity, price in zip(items, quantities, line_prices, strict=True)
            ),
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# The anomaly: deviation (C03-a, C03-b) or excess just above the tolerance (C03-c) -------------------------------


def deviated(price: int, basis_points: int) -> int:
    """A price 2 to 25 percent above price, close to the drawn deviation, in whole cents."""
    lowest = -(-price * (10_000 + DEVIATION_BASIS_POINTS[0]) // 10_000)
    highest = price * (10_000 + DEVIATION_BASIS_POINTS[1]) // 10_000
    return min(highest, max(lowest, -(-price * (10_000 + basis_points) // 10_000)))


def excess_steps(constants: WorldConstants, price: int) -> list[ExcessSteps]:
    """Every billed quantity of 1 to 2,000 whose excess can lie just above the tolerance (SPEC 6.3), with its steps.

    With a step s above the price in force, the excess is s times the
    quantity; it must exceed the tolerance by at least 1 cent and at most the
    larger of 1 cent and 0.2 percent of the line's amount at the price in
    force (1,000 times the overshoot at most the larger of 1,000 and twice the
    amount).
    """
    found: list[ExcessSteps] = []
    for quantity in range(1, MAX_QUANTITY + 1):
        amount = price * quantity
        tolerance = constants.tolerance_cents(amount)
        lowest = tolerance // quantity + 1
        highest = (1_000 * tolerance + max(1_000, 2 * amount)) // (1_000 * quantity)
        if lowest <= highest:
            found.append(ExcessSteps(quantity, lowest, highest))
    return found


def admits_whole_range(variant: str, constants: WorldConstants, price: int) -> bool:
    """True when every price the variant may bill for an item priced price lies in SPEC 5.1's range.

    C03-a and C03-b: the price 25 percent above price in force; C03-c: the
    price in force plus the highest step of every quantity the excess rule
    allows. A billed price is never cut to fit the range: an item that does
    not admit the whole range is not the anomalous item.
    """
    low, high = UNIT_PRICE_CENTS
    if not low <= price <= high:
        return False
    if variant == "C03-c":
        steps = excess_steps(constants, price)
        return bool(steps) and max(price + step.highest for step in steps) <= high
    return deviated(price, DEVIATION_BASIS_POINTS[1]) <= high


def _lines(
    ctx: TaskContext,
    stream: Stream,
    task: PlannedTask,
    candidate: CatalogItem,
    pool: Sequence[CatalogItem],
    prices: Mapping[str, int],
    *,
    forbidden: Collection[int] = frozenset(),
) -> _Found | None:
    """The invoice's lines with candidate as the anomalous item, or None when no count of the bucket fits.

    The planned count of lines comes first, then the other counts of its
    bucket of SPEC 5.1. For each count, up to QUANTITY_ATTEMPTS draws of the
    other items are tried, each kept only when its lines can reach the band:
    C03-a and C03-b keep one drawn deviation; C03-c draws its anomalous
    line's quantity and step (excess_line). Every other quantity is then
    drawn with TaskContext.quantities, the C03-c anomalous line held at its
    drawn quantity. No anomalous price lies in forbidden, the prices that the
    vendor's documents state for the candidate (stated_prices, D38 and D56): a
    C03-a or C03-b deviation that lands there is drawn again
    (deviation_price), and C03-c draws only outside them.

    The anomalous position for a count is anomalous_position's (D63), drawn
    before the count's attempts and kept through all of them: an attempt
    that does not fit draws other items and quantities, never another
    position.
    """
    in_force = prices[candidate.item_number]
    low, high = ctx.case.total_range
    name = f"c03/{candidate.item_number}"
    steps = excess_steps(ctx.constants, in_force) if task.variant == "C03-c" else []
    billed = 0
    if task.variant != "C03-c":
        drawn_price = deviation_price(stream, in_force, forbidden)
        if drawn_price is None:
            return None
        billed = drawn_price
    picks = ctx.stream(f"{name}/items")
    for count in bucket_counts(task.case.line_count):
        if count - 1 > len(pool):
            continue
        position = anomalous_position(ctx, count)
        for attempt in range(QUANTITY_ATTEMPTS):
            others = picks.sample(list(pool), count - 1)
            least = sum(prices[item.item_number] for item in others)
            most = MAX_QUANTITY * least
            if task.variant == "C03-c":
                if not fitting_steps(steps, in_force, low - most, high - least):
                    continue
            elif billed + least > high or MAX_QUANTITY * billed + most < low:
                continue
            items = [*others[:position], candidate, *others[position:]]
            draws = f"{name}/quantities/{count}/{attempt}"
            fixed: int | None = None
            if task.variant == "C03-c":
                plain = [prices[item.item_number] for item in items]
                drawn = excess_line(
                    ctx.stream(f"{draws}/excess"), steps, in_force, plain, position, (low, high), forbidden=forbidden
                )
                if drawn is None:
                    continue
                fixed, billed = drawn
            line_prices = [
                billed if index == position else prices[item.item_number] for index, item in enumerate(items)
            ]
            lows = [fixed if index == position and fixed else 1 for index in range(count)]
            highs = [fixed if index == position and fixed else MAX_QUANTITY for index in range(count)]
            try:
                quantities = ctx.quantities(line_prices, minimum=lows, maximum=highs, name=draws)
            except ScenarioError:
                continue
            return _Found(items, position, quantities, billed)
    return None


def anomalous_position(ctx: TaskContext, count: int) -> int:
    """The anomalous line's index among count lines: the first draw randbelow(count) of POSITION_STREAM (D63).

    The task's stream task/<task id>/c03/position is opened afresh, so the
    index depends on the attempt seed, the task and the count only: never on
    the candidate item, the other items or an attempt that did not fit.
    """
    return ctx.stream(POSITION_STREAM).randbelow(count)


def excess_line(
    stream: Stream,
    steps: Sequence[ExcessSteps],
    in_force: int,
    prices: Sequence[int],
    position: int,
    band: tuple[int, int],
    *,
    forbidden: Collection[int] = frozenset(),
) -> tuple[int, int] | None:
    """A C03-c invoice's anomalous line: its quantity and billed price, or None when no draw can land in the band.

    The law of the invoice's quantities (SPEC 5.1 and 6.3, coordinator
    decision D22): the anomalous line, at position, takes its quantity
    log-uniform among the quantities that the excess rule allows (steps,
    from excess_steps) and its step above the price in force uniformly
    within the rule's range for that quantity; every other line bills 1 to
    2,000 units at its price in prices, drawn log-uniform (prices[position]
    is not read); all conditioned on the total landing in the band.

    The anomalous line is drawn from its share (marginal) of that law, as
    scenario.band_quantities draws: every line drawn independently and the
    first draw whose total lands kept (rejection sampling, exact), for up to
    QUANTITY_DRAWS draws, and its anomalous line returned. The anomalous
    quantity is proposed only among the quantities with a step that lets the
    band be reached at all, which leaves the law unchanged, and its step over
    the rule's whole range for that quantity. The caller draws the other
    lines afresh given the anomalous line (TaskContext.quantities with that
    line fixed): their conditional law, so that all the quantities follow the
    law exactly. Only when no draw lands (fallback): the anomalous line of
    the sequential draw of _sequential_excess, lines in a drawn order.

    A billed price in forbidden (stated_prices, D38 and D56) is refused like a
    total outside the band, so that the law is also conditioned on billing
    no such price; the fallback draws only outside them as well.
    """
    low, high = band
    rest = sum(price for index, price in enumerate(prices) if index != position)
    fitting = fitting_steps(steps, in_force, low - MAX_QUANTITY * rest, high - rest)
    if not fitting:
        return None
    rule = {step.quantity: step for step in steps}
    proposed = frozenset(step.quantity for step in fitting)
    for _ in range(QUANTITY_DRAWS):
        quantity = log_uniform_among(stream, proposed)
        step = rule[quantity]
        billed = in_force + stream.randint(step.lowest, step.highest)
        drawn = [quantity if index == position else stream.log_uniform(1, MAX_QUANTITY) for index in range(len(prices))]
        total = sum(units * (billed if index == position else prices[index]) for index, units in enumerate(drawn))
        if low <= total <= high and billed not in forbidden:
            return quantity, billed
    found = _sequential_excess(stream, steps, in_force, prices, position, band, forbidden)
    return None if found is None else (found[0][position], found[1])


def fitting_steps(steps: Sequence[ExcessSteps], in_force: int, floor: int, ceiling: int) -> list[ExcessSteps]:
    """The steps of the excess rule whose line amount, quantity times (in_force + step), lies from floor to ceiling."""
    fitting = []
    for step in steps:
        lowest = max(step.lowest, -(-floor // step.quantity) - in_force)
        highest = min(step.highest, ceiling // step.quantity - in_force)
        if lowest <= highest:
            fitting.append(ExcessSteps(step.quantity, lowest, highest))
    return fitting


def log_uniform_among(stream: Stream, quantities: Collection[int]) -> int:
    """One of quantities, with probability proportional to 1 / quantity, exactly.

    rng.Stream.log_uniform draws from the smallest to the largest of them, and
    a draw outside the collection is refused and drawn again (rejection).
    """
    smallest, largest = min(quantities), max(quantities)
    while True:
        quantity = stream.log_uniform(smallest, largest)
        if quantity in quantities:
            return quantity


def _sequential_excess(
    stream: Stream,
    steps: Sequence[ExcessSteps],
    in_force: int,
    prices: Sequence[int],
    position: int,
    band: tuple[int, int],
    forbidden: Collection[int] = frozenset(),
) -> tuple[list[int], int] | None:
    """The fallback of excess_line: every line in a drawn order, each over what keeps the band reachable.

    A goods line draws its quantity log-uniform over the quantities that
    still let the remaining lines land; the anomalous line draws its
    quantity and step with _draw_excess over the amounts that do. None when
    a line finds no such quantity.
    """
    low, high = band
    # Each line's smallest and largest amount: the anomalous line's under the excess rule, every other line's at 1
    # and at 2,000 units.
    least = min(step.quantity * (in_force + step.lowest) for step in steps)
    most = max(step.quantity * (in_force + step.highest) for step in steps)
    lows = [least if index == position else price for index, price in enumerate(prices)]
    highs = [most if index == position else MAX_QUANTITY * price for index, price in enumerate(prices)]
    rest_low, rest_high = sum(lows), sum(highs)
    drawn, billed, placed = [0] * len(prices), in_force, 0
    for index in stream.shuffled(range(len(prices))):
        rest_low -= lows[index]
        rest_high -= highs[index]
        # The lines after this one add rest_low to rest_high, so this line's amount must leave the total able to land.
        floor, ceiling = low - placed - rest_high, high - placed - rest_low
        if index == position:
            found = _draw_excess(stream, steps, in_force, floor, ceiling, forbidden)
            if found is None:
                return None
            drawn[index], billed = found
            placed += drawn[index] * billed
            continue
        price = prices[index]
        smallest, largest = max(1, -(-floor // price)), min(MAX_QUANTITY, ceiling // price)
        if smallest > largest:
            return None
        drawn[index] = stream.log_uniform(smallest, largest)
        placed += drawn[index] * price
    return drawn, billed


def _draw_excess(
    stream: Stream,
    steps: Sequence[ExcessSteps],
    in_force: int,
    floor: int,
    ceiling: int,
    forbidden: Collection[int] = frozenset(),
) -> tuple[int, int] | None:
    """A C03-c line's (quantity, billed price) whose amount lies from floor to ceiling, or None when none does.

    The quantity is drawn log-uniform among the quantities with a step that
    fits and whose billed price lies outside forbidden (log_uniform_among),
    and the step uniformly among that quantity's steps that fit, a step whose
    price lies in forbidden drawn again; every such step lies in the excess
    rule's range (excess_steps).
    """
    fitting = fitting_steps(steps, in_force, floor, ceiling)
    by_quantity = {
        step.quantity: step
        for step in fitting
        if step.highest - step.lowest + 1 > sum(step.lowest <= price - in_force <= step.highest for price in forbidden)
    }
    if not by_quantity:
        return None
    chosen = by_quantity[log_uniform_among(stream, by_quantity.keys())]
    billed = in_force + stream.randint(chosen.lowest, chosen.highest)
    while billed in forbidden:
        billed = in_force + stream.randint(chosen.lowest, chosen.highest)
    return chosen.quantity, billed


# Order-4 ambiguity (coordinator decisions D38 and D56) -------------------------------------------------------------


def stated_prices(ctx: TaskContext, item: CatalogItem) -> frozenset[int]:
    """Every unit price that a document of the vendor states for the item, registered or not (D38, D56).

    Registered documents: every statement of the item's price or tiers in
    the corpus, in any document (the agreement, schedule revisions and their
    restatements, amendments countersigned or not, stage-I texts), governing
    on the invoice date or not, a line term included through its line
    definition; a tier table gives each of its prices. Unregistered ones: the
    price rows of the plan's decoys that name the item (decoy_rows: draft
    amendments, a near-duplicate restatement included, vendor price lists,
    and stage-I documents with their other prices, each tier price of a
    tier table copied onto the item among them). A billed price that differs
    from the price in force and equals one of them could read as code 4 (SPEC
    3.4.1, order 4); the price in force itself is among them, and the
    anomalous line never bills it, since it bills above it.
    """
    found: set[int] = set()
    for kind in ("price", "tiers"):
        for statement in ctx.corpus.statements(ctx.vendor_code, Term(kind, item.item_number)):
            if isinstance(statement.value, Price):
                found.add(statement.value.unit_price_cents)
            elif isinstance(statement.value, TierTable):
                found |= {tier.unit_price_cents for tier in statement.value.tiers}
    for decoy in ctx.plan.decoys:
        found |= {row.unit_price_cents for row in decoy_rows(decoy) if row.item.item_number == item.item_number}
    return frozenset(found)


def decoy_rows(decoy: DecoyPlan) -> tuple[PriceRow, ...]:
    """Every price row an unregistered document of the plan states (D56), whatever item it names.

    A draft amendment or a vendor price list: its rows (a draft that restates
    a schedule has exactly the restatement's rows, contracts.DraftAmendmentDecoy);
    a stage-I document (distractors.py): its rows, its own vendor's items, and
    its other prices, other vendors' items and one row for each tier price of
    a tier table it states (contracts.StageIDocument).
    """
    if isinstance(decoy, StageIDocument):
        return (*decoy.rows, *decoy.other_prices)
    return decoy.rows


def deviation_price(stream: Stream, in_force: int, forbidden: Collection[int]) -> int | None:
    """A C03-a or C03-b billed price 2 to 25 percent above in_force that lies outside forbidden (D38, D56), or None.

    The deviation is drawn in basis points (deviated); a price in forbidden is
    drawn again, up to DEVIATION_DRAWS draws in all, so that a draw that lands
    outside forbidden at once leaves the stream as it was.
    """
    for _ in range(DEVIATION_DRAWS):
        billed = deviated(in_force, stream.randint(*DEVIATION_BASIS_POINTS))
        if billed not in forbidden:
            return billed
    return None


# The anomalous item of C03-c, reserved in the contract phase (coordinator decision D34) ---------------------------


def reserved_item(task: PlannedTask, draft: ContractDraft) -> CatalogItem:
    """The goods item a C03-c task reserves as its anomalous item (module docstring); ScenarioError when none fits.

    A candidate is a goods item of the vendor that no other task or sequence
    holds and that no tier table and no registered amendment of the plan
    names so far (_named_items), judged at its schedule price: the price lies
    in SPEC 5.1's range, admits C03-c's whole range (admits_whole_range), and
    with the vendor's other such goods at 1 to 2,000 units a count of the
    task's bucket can reach its band (_can_reach). The draw is uniform, among
    the main product group's candidates first.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    named = _named_items(plan)
    free = {
        item: price
        for item in plan.catalog
        if held.get(item.item_number, task.task_id) == task.task_id and item.item_number not in named
        if (price := _schedule_price(plan, item)) is not None and in_unit_price_range(price)
    }
    constants = draft.world.constants
    fitting = [
        item
        for item, price in free.items()
        if admits_whole_range(task.variant, constants, price)
        and _can_reach(task, constants, price, [other for candidate, other in free.items() if candidate != item])
    ]
    if not fitting:
        raise ScenarioError(
            f"no free goods item of {draft.vendor_code} admits a {task.variant} line that can reach "
            f"{task.case.total_range} (coordinator decision D34)"
        )
    main = [item for item in fitting if item.product_group == draft.profile.groups[0]]
    pool = sorted(main or fitting, key=lambda item: item.item_number)
    return draft.stream(task.task_id, "c03/anomalous").choice(pool)


def _can_reach(task: PlannedTask, constants: WorldConstants, price: int, others: Sequence[int]) -> bool:
    """True when some count of the task's bucket can reach its band with a C03-c line at price and other lines.

    The other lines bill 1 to 2,000 units at the given prices: for a count of
    lines, the cheapest count - 1 of them at one unit each bound the total
    from below and the dearest at 2,000 units each from above, and the
    anomalous line's amount under the excess rule must fit between.
    """
    low, high = task.case.total_range
    steps = excess_steps(constants, price)
    ordered = sorted(others)
    for count in bucket_counts(task.case.line_count):
        rest = count - 1
        if rest > len(ordered):
            continue
        least = sum(ordered[:rest])
        most = MAX_QUANTITY * sum(ordered[len(ordered) - rest :]) if rest else 0
        if fitting_steps(steps, price, low - most, high - least):
            return True
    return False


def _named_items(plan: ContractPlan) -> set[str]:
    """The items a tier table or a registered amendment of the plan names: their price is not only their schedule's.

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
                named |= {
                    item.item_number
                    for item in plan.catalog
                    if plan.schedule_of_item(item).letter == change.schedule_letter
                }
            elif isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    return named | {item.item_number for table in tables for item in plan.covered_items(table)}


def _schedule_price(plan: ContractPlan, item: CatalogItem) -> int | None:
    """The unit price of the item's row in its schedule."""
    rows = plan.schedule_of_item(item).rows
    return next((row.unit_price_cents for row in rows if isinstance(row, PriceRow) and row.item == item), None)


def _held_item(task: PlannedTask, ctx: TaskContext, candidates: Sequence[CatalogItem]) -> CatalogItem:
    """The item a C03-c task reserved in its contract phase, which must still be among the plain candidates."""
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    reserved = [item for item in ctx.plan.catalog if held.get(item.item_number) == task.task_id]
    if len(reserved) != 1:
        raise ScenarioError(f"{task.task_id} holds {len(reserved)} reserved items, not its one anomalous item (D34)")
    if reserved[0] not in candidates:
        raise ScenarioError(
            f"item {reserved[0].item_number}, which {task.task_id} reserved, is no longer priced only by its schedule "
            "within the variant's whole range"
        )
    return reserved[0]


CLASS = PriceAboveContract()
