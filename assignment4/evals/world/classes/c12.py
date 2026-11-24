"""Class C12, freight or tax not billable (contract language) (test-set specification 6.12), every variant.

Code 9 of SPEC 3.4.1: the invoice bills a freight or tax charge that the
governing contract text makes not billable. The task claims its vendor's
charge terms (no other task or sequence of the vendor sets them).

Variants and parameters (SPEC 6.0 and 6.12):

- C12-a: freight is billed; the master agreement's Section 6 quotes the prices
  on the delivery term that its Section 5.1 defines (DAP Buyer's receiving
  dock), which includes delivery to the buyer's dock, so the supplier shall not
  invoice freight (coordinator decision D5);
- C12-b: freight is billed; Section 6 makes freight billable only below a
  purchase-order value it states (a round amount 40 to 70 percent of the
  bottom of the task's total band), and the compared order's value is above
  it;
- C12-c: tax is billed; Section 7, a clause of the vendor's contract, states
  that the buyer is exempt;
- C12-d: the vendor's freight terms lie in a freight-terms schedule of their
  own (document kind terms_schedule, coordinator decision D2), under the next
  free letter (F below), which makes freight billable and to which the
  agreement's Section 6 only points ("Freight charges are governed by
  Schedule F as amended."). A registered, countersigned amendment that
  governs on the invoice date restates that schedule in full (its section
  "Replacement of Schedule F" carries no search tag and states the terms
  anew, not row by row) and makes freight not billable: included in the
  prices, or billable only below an order value that the order exceeds, by
  the task's facet. The registry records the schedule as superseded by the
  amendment, so on the invoice date the date-filtered search for the freight
  need drops the schedule's section and lands on Section 6, whose typed
  pointer resolves to the amendment: multi-hop, one pointer, 2 rounds (SPEC
  4.6). The amendment is effective 4 to 180 days before the invoice date, or 0
  to 3 days on a task the planner places near an effective date
  (task.near_effective_date, SPEC 5.1).

Every invoice bills exactly one charge (P44), the not billable one, as its
last line: freight of 5.00 to 500.00 USD, or 1 to 8 percent of the goods
amount (by facet in C12-a and C12-b, drawn in C12-d), or tax at a rate of 2
to 10 percent of the goods amount, rounded half up. The goods lines bill
items whose price no amendment and no tier table states, at their price in
force, as many as the plan dealt the task (a count inside its bucket of SPEC
5.1, or the task is refused); one open purchase order orders them and one
delivery receives them in full, so no other definition of SPEC 3.4.1 holds.
Every unit price the invoice and the order state is a price in force that
lies in the unit-price range of SPEC 5.1 (coordinator decision D55; an item
priced outside it is never billed). The world dates are the planned ones, or
the date move of fewest days (coordinator decision D51: TaskContext.dates,
which takes them through scenario.fewest_days) that closes the vendor's
discount window and, in C12-d, keeps the amendment's effective date 0 to 3
or 4 to 180 days before the invoice date (_date_rule); no other date of the
module is moved.
The charge, or its rate, is drawn first, and the line quantities follow the
shared draw conditioned on the invoice total, charge included, landing in
the task's band (SPEC 5.1; coordinator decision D22; _charged_quantities).
Gold follows from the gold engine: pay in part, the total less the charge,
code freight_or_tax_not_billable, clause the governing freight or tax section
(in C12-d the amendment's). check_world checks the C12 tasks of a finished
world once more (invariants.CLASS_CHECKS["C12"]): the one charge, its range,
the delivery term that C12-a's freight text rests on, and the unit prices of
the invoice and the compared order (D55).

The anchor (coordinator decision D34, extending D29). The records phase
picks the goods after every contract phase has reserved its own, and a
one-line invoice in the upper band needs an item that reaches the band on a
line of its own (5.00 USD or more at up to 2,000 units), the kind that later
tasks' anchors and the sequences' pack lines seek too. So the contract phase
of a one-line task whose band not every unit price of SPEC 5.1 reaches alone
reserves such an item (anchor_item): a goods item of the vendor that no
other task or sequence holds, that no tier table and no registered amendment
of the plan names, in a schedule that names its items (so its price is
single-hop, the records phase's plain item), drawn uniformly among those
that reach the band alone, the vendor's main product group first (a second
group serves the tasks that add tier tables or restate a schedule), as C08
does. The invoice bills it, and the parameters record it (reserved_item,
null without one). A one-line upper-band task that finds none is refused in
its contract phase.
"""

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world.canonical import JsonObject
from evals.world.contracts import (
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    FreightTerms,
    FreightTermsRow,
    ItemPriceChange,
    PackSizeChange,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    TaxTerms,
    Term,
    TierRow,
    TierTable,
)
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.planner import CHARGE_TERMS, PlannedTask, VariantNeeds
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
from evals.world.wording import percent
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltTask, GeneratedWorld

# SPEC 6.12: freight 5.00 to 500.00 USD or 1 to 8 percent of the goods amount; tax 2 to 10 percent of it.
FLAT_FREIGHT_CENTS = (500, 50_000)
FREIGHT_BASIS_POINTS = (100, 800)
TAX_BASIS_POINTS = (200, 1_000)
# C12-b and C12-d: the order value below which freight is billable, in whole hundreds of dollars, as a share
# (in basis points) of the bottom of the task's total band; the goods of any invoice in the band exceed it.
LIMIT_SHARE_BASIS_POINTS = (4_000, 7_000)
LIMIT_STEP_CENTS = 10_000
AMENDMENT_DAYS = (4, 180)
BOUNDARY_DAYS = (0, 3)
ATTEMPTS = 40
# The letters a new schedule may take: the next free one after the contract's last (as C04 and C07 choose theirs).
LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"

FLAT = "flat"
PERCENT = "percent"
INCLUDED = "included"
BELOW_ORDER_VALUE = "billable_below_order_value"

# Each C12 task plants one open purchase order on its vendor, the compared order (planner, SPEC 6.9; D11).
VARIANT_NEEDS = {
    "C12-a": VariantNeeds(claims=frozenset({CHARGE_TERMS}), facets=(FLAT, PERCENT), open_orders=1),
    "C12-b": VariantNeeds(claims=frozenset({CHARGE_TERMS}), facets=(FLAT, PERCENT), open_orders=1),
    "C12-c": VariantNeeds(claims=frozenset({CHARGE_TERMS}), open_orders=1),
    "C12-d": VariantNeeds(
        claims=frozenset({CHARGE_TERMS}),
        amendments=1,
        boundary=True,
        facets=(INCLUDED, BELOW_ORDER_VALUE),
        open_orders=1,
    ),
}
FREIGHT_DESCRIPTIONS = ("Freight", "Freight charge", "Freight and delivery", "Delivery charge", "Shipping and handling")
TAX_DESCRIPTIONS = ("Sales tax {rate}", "Sales tax at {rate}", "State sales tax {rate}")


class FreightOrTaxNotBillable(ClassModule):
    """C12: the invoice bills a freight or tax charge that the governing contract text makes not billable."""

    class_id = "C12"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        anchor = anchor_item(task, draft)
        if anchor is not None:
            draft.reserve(task.task_id, [anchor])
        stream = draft.stream(task.task_id, "c12")
        agreement = draft.plan.agreement
        if task.variant == "C12-a":
            draft.set_agreement(replace(agreement, freight=FreightTerms("included")))
        elif task.variant == "C12-b":
            limit = _order_value_limit(stream, task)
            draft.set_agreement(replace(agreement, freight=FreightTerms("billable_below_order_value", limit)))
        elif task.variant == "C12-c":
            draft.set_agreement(replace(agreement, tax=TaxTerms("exempt")))
        else:
            kind = task.facet or INCLUDED
            terms = (
                FreightTerms("included")
                if kind == INCLUDED
                else FreightTerms("billable_below_order_value", _order_value_limit(stream, task))
            )
            letter = _add_freight_terms_schedule(draft, FreightTerms("billable"))
            low, high = BOUNDARY_DAYS if task.near_effective_date else AMENDMENT_DAYS
            effective_from = task.case.invoice_date - timedelta(days=stream.randint(low, high))
            # SPEC 6.12: the amendment restates the document that holds the freight clause in full.
            restated = ScheduleReplacement(letter, (FreightTermsRow(terms),), by_reference=False)
            draft.add_amendment(effective_from, True, [restated])

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        stream = ctx.stream("c12")
        amendment = _freight_amendment(ctx) if task.variant == "C12-d" else None
        dates = ctx.dates(accept=_date_rule(amendment, task))
        day = dates.invoice_date
        kind = "tax" if task.variant == "C12-c" else "freight"
        form = PERCENT if kind == "tax" else (task.facet if task.facet in (FLAT, PERCENT) else None)
        form = form or (FLAT if stream.chance(1, 2) else PERCENT)
        anchor = _reserved_anchor(task, ctx)
        items, prices = _goods(ctx, task, day, anchor)
        line_prices = [prices[item.item_number] for item in items]
        quantities, charge, rate = _charged_quantities(ctx, stream, kind, form, line_prices)
        received_on = day - timedelta(days=1 + stream.randbelow(15))
        ordered_on = received_on - timedelta(days=stream.randint(5, 30))
        order = ctx.add_order(
            [
                (item, quantity, price, False)
                for item, quantity, price in zip(items, quantities, line_prices, strict=True)
            ],
            ordered_on,
        )
        order_value = sum(line.quantity * line.unit_price_cents for line in order.lines)
        limit = _limit_in_force(ctx, day) if kind == "freight" else None
        if limit is not None and order_value <= limit:
            raise ScenarioError(f"the order value {order_value} is not above the freight limit {limit}")
        received = {line.po_line_id: line.quantity for line in order.lines}
        delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
        goods = [
            ctx.goods_line(item, quantity, price, deliveries=(delivery,))
            for item, quantity, price in zip(items, quantities, line_prices, strict=True)
        ]
        description = _description(stream, kind, rate)
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=(*goods, ctx.charge_line(kind, description, charge)),
        )
        goods_cents = sum(line.amount_cents for line in goods)
        parameters: JsonObject = {
            "facet": task.facet,
            "charge_kind": kind,
            "charge_line": len(goods) + 1,
            "charge_cents": charge,
            "charge_form": form,
            "charge_basis_points": rate,
            "goods_cents": goods_cents,
            "order_value_cents": order_value,
            "order_value_limit_cents": limit,
            "order_date": ordered_on.isoformat(),
            "receipt_date": received_on.isoformat(),
            "reserved_item": None if anchor is None else anchor.item_number,
        }
        if amendment is not None:
            parameters["amendment"] = amendment.number
            parameters["amendment_days_before_invoice"] = (day - amendment.effective_from).days
            parameters["terms_schedule"] = _restated_letter(amendment)
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# Contract phase ---------------------------------------------------------------------------------


def _order_value_limit(stream: Stream, task: PlannedTask) -> int:
    """A round order value, 40 to 70 percent of the bottom of the task's total band, in whole hundreds of dollars.

    Any invoice in the band bills goods above it (the charge is at most 500.00
    USD or 8 percent of the goods), so the compared order, which orders the
    invoiced goods, is above it.
    """
    low = task.case.total_range[0]
    first = -(-low * LIMIT_SHARE_BASIS_POINTS[0] // (10_000 * LIMIT_STEP_CENTS))
    last = low * LIMIT_SHARE_BASIS_POINTS[1] // (10_000 * LIMIT_STEP_CENTS)
    return LIMIT_STEP_CENTS * stream.randint(first, max(first, last))


def _add_freight_terms_schedule(draft: ContractDraft, terms: FreightTerms) -> str:
    """Give the vendor a freight-terms schedule that states terms, under the next free letter; return the letter.

    The agreement states the same terms (a terms schedule states the
    agreement's terms, ContractPlan), and its Section 6 then only points to the
    schedule ("Schedule F as amended"), which takes effect with the agreement.
    """
    plan = draft.plan
    if plan.freight_terms_schedule is not None:
        raise ScenarioError(f"{draft.vendor_code} already has a freight-terms schedule")
    taken = {schedule.letter for schedule in plan.schedules}
    letter = next((candidate for candidate in LETTERS if candidate > max(taken)), None)
    if letter is None:
        raise ScenarioError(f"no schedule letter is free in the contract of {draft.vendor_code}")
    agreement = replace(plan.agreement, freight=terms)
    schedule = SchedulePlan(letter, agreement.effective_from, (FreightTermsRow(terms),))
    draft.update(replace(plan, agreement=agreement, schedules=(*plan.schedules, schedule)))
    return letter


def restates_freight_terms(change: AmendmentChange) -> bool:
    """True for a change that restates a freight-terms schedule in full (ScheduleReplacement of a FreightTermsRow)."""
    return isinstance(change, ScheduleReplacement) and isinstance(change.rows[0], FreightTermsRow)


def _restated_letter(amendment: AmendmentPlan) -> str:
    """The letter of the freight-terms schedule that an amendment restates."""
    return next(
        change.schedule_letter
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement) and restates_freight_terms(change)
    )


def reaches_alone(price: int, band: tuple[int, int]) -> bool:
    """True when one line at this unit price totals inside the band with 1 to MAX_QUANTITY units (SPEC 5.1)."""
    low, high = band
    return max(1, -(-low // price)) <= min(MAX_QUANTITY, high // price)


def needs_anchor(task: PlannedTask) -> bool:
    """True for a one-line task whose band not every unit price of SPEC 5.1 reaches alone (the upper band, D34)."""
    return task.case.line_count == 1 and UNIT_PRICE_CENTS[0] * MAX_QUANTITY < task.case.total_range[0]


def anchor_item(task: PlannedTask, draft: ContractDraft) -> CatalogItem | None:
    """The goods item a one-line upper-band task reserves as its anchor, or None when it needs none (D34).

    The candidates are the vendor's goods that no other task or sequence has
    reserved, that no tier table and no registered amendment of the plan
    names so far, and whose schedule names its items (not line-referenced),
    each judged at its schedule price, its flat price in force on every task
    date, which lies in the unit-price range of SPEC 5.1 (coordinator
    decision D55); the draw is uniform among those that reach the band
    alone, the vendor's main product group first. ScenarioError when none
    does.
    """
    if not needs_anchor(task):
        return None
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    named = _named_items(plan)
    band = task.case.total_range
    reaching = [
        item
        for item in plan.catalog
        if held.get(item.item_number, task.task_id) == task.task_id
        and item.item_number not in named
        and not plan.schedule_of_item(item).line_referenced
        and _in_range(_schedule_price(plan, item))
        and reaches_alone(_schedule_price(plan, item), band)
    ]
    if not reaching:
        raise ScenarioError(
            f"no free goods item of {draft.vendor_code} with a plain price totals inside {band} on a line of its own "
            f"(1 to {MAX_QUANTITY} units), as the one-line task {task.task_id} needs (coordinator decision D34)"
        )
    main = [item for item in reaching if item.product_group == draft.profile.groups[0]]
    pool = sorted(main or reaching, key=lambda item: item.item_number)
    return draft.stream(task.task_id, "c12/anchor").choice(pool)


def _named_items(plan: ContractPlan) -> set[str]:
    """The items a tier table or a registered amendment of the plan names, whose price is not their schedule row's.

    Tier tables: the agreement's, the schedules' and those of restated rows.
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
                restated = plan.schedule(change.schedule_letter)
                named |= {row.item.item_number for row in restated.rows if isinstance(row, PriceRow)}
            elif isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    return named | {item.item_number for table in tables for item in plan.covered_items(table)}


def _in_range(price: int) -> bool:
    """True when a unit price lies in the unit-price range of SPEC 5.1, 1.00 to 2,000.00 USD (D55)."""
    return UNIT_PRICE_CENTS[0] <= price <= UNIT_PRICE_CENTS[1]


def _schedule_price(plan: ContractPlan, item: CatalogItem) -> int:
    """The unit price of the item's row in its schedule."""
    rows = plan.schedule_of_item(item).rows
    return next(row.unit_price_cents for row in rows if isinstance(row, PriceRow) and row.item == item)


# Records phase ----------------------------------------------------------------------------------


def _freight_amendment(ctx: TaskContext) -> AmendmentPlan:
    """C12-d's amendment: the one registered amendment of the vendor that restates its freight-terms schedule."""
    found = [
        amendment
        for amendment in ctx.plan.amendments
        if any(restates_freight_terms(change) for change in amendment.changes)
    ]
    if len(found) != 1:
        raise ScenarioError(f"{ctx.vendor_code} has {len(found)} amendments that restate its freight terms, not one")
    return found[0]


def _date_rule(amendment: AmendmentPlan | None, task: PlannedTask) -> Callable[[date], bool] | None:
    """C12-d: the invoice dates on which the amendment governs, 0 to 3 or 4 to 180 days after it takes effect."""
    if amendment is None:
        return None
    effective_from = amendment.effective_from
    low, high = BOUNDARY_DAYS if task.near_effective_date else AMENDMENT_DAYS

    def accept(invoice_date: date) -> bool:
        return low <= (invoice_date - effective_from).days <= high

    return accept


def _reserved_anchor(task: PlannedTask, ctx: TaskContext) -> CatalogItem | None:
    """The item the task reserved in its contract phase (anchor_item), or None; at most one."""
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    reserved = [item for item in ctx.profile.catalog if held.get(item.item_number) == task.task_id]
    if len(reserved) > 1:
        raise ScenarioError(f"{task.task_id} holds {len(reserved)} reserved items, not one anchor")
    return reserved[0] if reserved else None


def _goods(
    ctx: TaskContext, task: PlannedTask, day: date, anchor: CatalogItem | None = None
) -> tuple[list[CatalogItem], dict[str, int]]:
    """The goods the invoice bills and their prices in force: the planned count of lines, inside its bucket.

    A one-line task that reserved an anchor bills it, which must be a plain
    item on the day that reaches the band alone (D34). Otherwise items whose
    only price is their schedule's come first (ctx.plain_items); when they
    cannot hold the planned count, every item with a flat price in force is
    tried. Only items whose price in force lies in the unit-price range of
    SPEC 5.1 are billed (coordinator decision D55). A count outside the
    planned bucket of SPEC 5.1 is refused (coordinator decision D16), never
    billed.
    """
    if anchor is not None:
        if task.case.line_count != 1 or anchor not in ctx.plain_items(day):
            raise ScenarioError(f"item {anchor.item_number}, which {task.task_id} reserved, is no plain item on {day}")
        price = ctx.price_in_force(anchor, day)
        if not _in_range(price) or not reaches_alone(price, task.case.total_range):
            raise ScenarioError(
                f"item {anchor.item_number}, which {task.task_id} reserved, cannot total inside "
                f"{task.case.total_range} on a line of its own"
            )
        return [anchor], {anchor.item_number: price}
    planned = task.case.line_count
    low, high = line_bucket(planned)
    best: list[CatalogItem] = []
    best_prices: dict[str, int] = {}
    for name, found in (("c12/items", ctx.plain_items(day)), ("c12/items/flat", ctx.flat_items(day))):
        prices = {item.item_number: ctx.price_in_force(item, day) for item in found}
        candidates = tuple(item for item in found if _in_range(prices[item.item_number]))
        if not candidates:
            continue
        try:
            chosen = ctx.choose_items(candidates, planned, prices, name=name)
        except ScenarioError:
            continue
        if len(chosen) > len(best):
            best, best_prices = chosen, prices
        if len(best) == planned:
            break
    if not low <= len(best) <= high:
        raise ScenarioError(
            f"the goods of {ctx.vendor_code} hold {len(best)} lines in the band, outside the planned bucket "
            f"{low} to {high} (SPEC 5.1)"
        )
    return best, best_prices


def _rated(goods: int, rate: int) -> int:
    """The charge at a rate (in basis points) of the goods amount, rounded half up to the cent."""
    return (goods * rate + 5_000) // 10_000


def _rate_holds(kind: str, goods: int, charge: int) -> bool:
    """True when a rated charge is 2 to 10 percent of the goods amount (tax) or 1 to 8 percent (freight), SPEC 6.12.

    On goods of 50.00 USD or more (every C12 invoice: the total bands start at
    2,000.00 USD) only a rate at an end of its range can leave it, when
    rounding half up moves the charge across that end.
    """
    low, high = TAX_BASIS_POINTS if kind == "tax" else FREIGHT_BASIS_POINTS
    return charge > 0 and low * goods <= 10_000 * charge <= high * goods


def goods_band(total_range: tuple[int, int], rate: int) -> tuple[int, int]:
    """The least and the greatest goods amount whose total with the charge at a rate lands in the total band.

    The total, the goods plus their charge at the rate rounded half up
    (_rated), grows by at least one cent with every cent of goods, so the goods
    amounts that land form one interval. An end of the band divided by one
    plus the rate, rounded down, gives goods whose total is at most that end
    (the rounded charge adds no more than the division took), so both ends of
    the interval step up from there: the least to the first amount that lands,
    the greatest to the last.
    """
    low, high = total_range

    def total(goods: int) -> int:
        return goods + _rated(goods, rate)

    least = low * 10_000 // (10_000 + rate)
    while total(least) < low:
        least += 1
    greatest = high * 10_000 // (10_000 + rate)
    while total(greatest + 1) <= high:
        greatest += 1
    return least, greatest


def _charged_quantities(
    ctx: TaskContext, stream: Stream, kind: str, form: str, prices: list[int]
) -> tuple[list[int], int, int | None]:
    """Quantities, the charge and its rate, so that the goods plus the charge land in the task's total band.

    The charge comes first, and the quantities follow it, drawn by the shared
    rule conditioned on the invoice total landing in the band (SPEC 5.1;
    coordinator decision D22). A flat freight charge, log-uniform from 5.00 to
    500.00 USD, is reserved from the band (extra_cents). A rated charge draws
    its rate first, uniformly in basis points over its range of SPEC 6.12; the
    goods amounts whose total with the charge at that rate lands in the band
    form one interval (goods_band), and the quantities are drawn from its
    bottom exactly (extra_cents is the band's bottom less the interval's). A
    draw above the interval's top, or one whose rounded charge leaves the
    rate's range, is refused, so an accepted draw follows the shared draw
    conditioned on the band at its rate. A refused draw, or a flat charge or a
    rate that the goods cannot carry, starts the next attempt with a new
    charge or rate; ScenarioError after ATTEMPTS attempts.
    """
    low = ctx.case.total_range[0]
    rates = TAX_BASIS_POINTS if kind == "tax" else FREIGHT_BASIS_POINTS
    for attempt in range(ATTEMPTS):
        if form == FLAT:
            charge = stream.log_uniform(*FLAT_FREIGHT_CENTS)
            try:
                quantities = ctx.quantities(prices, extra_cents=charge, name=f"c12/quantities/{attempt}")
            except ScenarioError:
                continue
            return quantities, charge, None
        rate = stream.randint(*rates)
        least, greatest = goods_band(ctx.case.total_range, rate)
        try:
            quantities = ctx.quantities(prices, extra_cents=low - least, name=f"c12/quantities/{attempt}")
        except ScenarioError:
            continue
        goods = sum(quantity * price for quantity, price in zip(quantities, prices, strict=True))
        charge = _rated(goods, rate)
        if goods <= greatest and _rate_holds(kind, goods, charge):
            return quantities, charge, rate
    raise ScenarioError(f"no {form} {kind} charge lands the invoice in the band {ctx.case.total_range}")


def _limit_in_force(ctx: TaskContext, day: date) -> int | None:
    """The order value below which freight is billable on the day, or None when the freight terms state none."""
    statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("freight"), day)
    if statement is None or not isinstance(statement.value, FreightTerms):
        raise ScenarioError(f"no freight terms govern for {ctx.vendor_code} on {day}")
    terms = statement.value
    return terms.limit_cents if terms.kind == "billable_below_order_value" else None


def _description(stream: Stream, kind: str, rate: int | None) -> str:
    """The charge line's description: a freight wording, or a tax wording that prints the rate."""
    if kind == "freight":
        return stream.choice(FREIGHT_DESCRIPTIONS)
    if rate is None:
        raise ScenarioError("a tax line states its rate")
    return stream.choice(TAX_DESCRIPTIONS).format(rate=percent(rate))


# The check of a finished world (invariants.CLASS_CHECKS) -------------------------------------------------------


def check_c12_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """The C12 tasks of a finished world once more, for what the gold of a single task does not show.

    Each invoice bills exactly one charge, its last line (P44), in the ranges
    of SPEC 6.12 (freight of 5.00 to 500.00 USD or 1 to 8 percent of the goods
    amount, tax of 2 to 10 percent of it), the freight text that governs a
    C12-a task quotes the prices on the delivery term that the agreement's
    Section 5.1 defines (coordinator decision D5), and every unit price of
    the invoice and of its compared order lies in the unit-price range of
    SPEC 5.1 (coordinator decision D55; price_range_problem).
    """
    for built in generated.tasks:
        if built.task.class_id == "C12":
            problem = _c12_problem(generated, built) or price_range_problem(view, built)
            if problem is not None:
                raise GenerationError(f"{built.task.task_id} ({built.task.variant}): {problem}")


def _c12_problem(generated: "GeneratedWorld", built: "BuiltTask") -> str | None:
    """What breaks SPEC 6.12, P44 or D5 in one built C12 task, or None."""
    facts, variant = built.case.facts, built.task.variant
    if len(facts.charges) != 1 or facts.charges[0].line_no != len(facts.goods) + 1:
        return "the invoice does not bill exactly one charge as its last line (P44)"
    charge = facts.charges[0]
    amount, goods = charge.amount_cents, sum(line.amount_cents for line in facts.goods)
    if charge.kind != ("tax" if variant == "C12-c" else "freight"):
        return f"the invoice bills {charge.kind}"
    if charge.kind == "tax" and not TAX_BASIS_POINTS[0] * goods <= 10_000 * amount <= TAX_BASIS_POINTS[1] * goods:
        return f"the tax of {amount} cents is not 2 to 10 percent of the goods ({goods} cents)"
    flat = FLAT_FREIGHT_CENTS[0] <= amount <= FLAT_FREIGHT_CENTS[1]
    share = FREIGHT_BASIS_POINTS[0] * goods <= 10_000 * amount <= FREIGHT_BASIS_POINTS[1] * goods
    if charge.kind == "freight" and not (flat or share):
        return f"the freight of {amount} cents is neither 5.00 to 500.00 USD nor 1 to 8 percent of the goods"
    if variant == "C12-a":
        statement = generated.corpus.term_in_force(built.task.vendor_code, Term("freight"), facts.invoice_date)
        if (
            statement is None
            or "the delivery term" not in statement.section.body
            or ("Section 5.1" not in statement.section.body)
        ):
            return "the governing freight text does not rest on the delivery term that Section 5.1 defines (D5)"
    return None


def price_range_problem(view: WorldView, built: "BuiltTask") -> str | None:
    """A unit price of a C12 task's invoice or compared order outside SPEC 5.1's range, or None (D55)."""
    low, high = UNIT_PRICE_CENTS
    for line in built.case.facts.goods:
        if not _in_range(line.unit_price_cents):
            return f"invoice line {line.line_no} states {line.unit_price_cents} cents, outside {low} to {high} (D55)"
    for order in view.orders_by_number(str(built.case.scenario.compared_po)):
        for po_line in view.order_lines(order.po_id):
            if not _in_range(po_line.unit_price_cents):
                return (
                    f"order {order.po_number} line {po_line.line_no} states {po_line.unit_price_cents} cents, "
                    f"outside {low} to {high} (D55)"
                )
    return None


CLASS = FreightOrTaxNotBillable()
CLASS_CHECKS["C12"] = check_c12_tasks
