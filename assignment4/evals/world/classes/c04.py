"""Class C04, volume tier (contract language) (test-set specification 6.4), every variant.

Code 5 of SPEC 3.4.1: a line bills a unit price of the item's tier table that
belongs to a lower cumulative volume than the volume reached, under the
table's period, counting rule and pricing rule.

Contract phase. The task takes one goods item of its vendor, reserved so that
no other task, background order or ledger conversion touches it, and gives it
a tier table of its own (item scope): 2 to 4 tiers, tier limits of 100 to
10,000 units, each tier 2 to 15 percent cheaper than the one before, the
first tier at the item's schedule price, every tier price from 1.00 to
2,000.00 USD (coordinator ruling D55: the item's price is at most 2,000.00
USD and at least LOWEST_FIRST_TIER_CENTS, so three steps of 15 percent leave
1.00 USD or more); a period (calendar quarter, calendar
year or contract year) that holds the invoice date with room for the history;
and the pricing rule (all units or incremental) and counting rule (receipts or
invoiced quantities) that the planner deals as the task's facet (C04-c counts
receipts). The item's price row moves into a price schedule of its own, under
the next free letter, so no amendment that restates another price schedule
touches the item, and no amendment changes its price or its table within the
period (code 4 cannot apply). No unregistered document of the vendor names
the item by its item number: it is taken among the items that no draft
amendment and no vendor price list names (SPEC 3.4.1 code 4 reads "the price
of an amendment that does not govern", and an unregistered draft is such an
amendment, so a draft that named the item could compete with code 5).
Coordinator ruling D21 keeps that exclusion for item numbers only, so stage
I's unregistered near-duplicates of the tier section that name its line
reference or restate a tier row are admitted (SPEC H4), and other vendors'
documents, which SPEC 6.4 lets hold near-duplicate tier tables, are never
read for it (this module plants no such table itself). Where the table sits
follows the plan's hop class (SPEC 6.4: 4 single-hop, 6 multi-hop):

- single-hop: Section 4.3 of the master agreement, which the search for the
  item's price reaches directly;
- multi-hop: the item's own schedule is line-referenced (SPEC 4.6,
  Construction; contracts.SchedulePlan.line_referenced): its price row and
  its tier row name the item only by its line reference ("Line D-1: ...",
  "line D-1"), and the agreement's price-basis clause (Section 4.2) alone
  names the item ("Schedule D refers to item N, ... as line D-1.") and points
  to "Schedule D as amended"; the search for the item's price lands on that
  clause and follows one pointer, two rounds (SPEC 4.6, 6.0).

Records phase. The dates are the planned ones unless the invoice date lies in
the first days of the table's period or the early-payment window is open on
the payment run; then the framework's dates rule (TaskContext.dates, through
scenario.fewest_days) moves them by the fewest days of coordinator ruling D51
(|invoice-date change| + |case-offset change| + |received-offset change|,
ties in D51's order) to dates that close the window and leave the history 14
days of room in the period (3 where no choice leaves 14).
The history lies in the period of the invoice date: 2 to 12 receipts over 1
to 3 closed purchase orders of the item, invoiced and paid, each delivery on
an order line of its own (the table's counting rule leaves out the invoice
line's own order line, so every earlier delivery counts for a later invoice);
under either counting rule a return is drawn for a third of the tasks and
netted where a free day and the region's last delivery admit it (coordinator
ruling D60), and in about half the tasks a delivery of the item before the
period, which must not count, is planted as well (SPEC 6.4, Hard). One
invoiced-rule task of every complete world takes a netted return whatever
that draw gives (coordinator ruling D71: carries_netted_return). The
history follows the tier table, so the ledger holds no paid invoice that the
payables policy would flag:

- the deliveries come one after another, each invoiced before the next
  arrives, and no delivery's units span a tier limit (a delivery ends one
  unit below each limit that the count reaches), so every history invoice
  line lies inside one tier;
- each history invoice bills the tier price in force on its invoice date
  under the table's counting rule as its text states it (the receipts of the
  other purchase-order lines up to that date, returns netted, or the units
  billed on the invoices dated before it, net of the units returned before
  it against the order lines those invoices bill, plus the line; contract
  11.7 and ruling D60: credit memos play no part in a tier count);
- each history order is priced at the tier in force when it is issued,
  counting every receipt of the period so far, the compared order's included
  (or every invoice dated before, under the invoiced rule).

Quantities (SPEC 5.1 "Quantity per line: An integer from 1 to 2,000, drawn
log-uniform, subject to the class rules"; coordinator decision D22). Every
invoice line takes the framework's draw (TaskContext.quantities: log-uniform
over the line's bounds, conditioned on the case's band). The tier line's
bounds are those its pick of tiers allows (quantity_bounds), and a pick whose
quantity admits no history (solve, which accepts a quantity when some history
fits it) is drawn again, so the tier line's quantity is that draw conditioned
on the tier rules (for the task that carries the world's netted return, on a
history that nets one: ruling D71). The quantities this module draws itself follow
the same rule wherever SPEC leaves the draw free:

- each history delivery is a line of 1 to 2,000 units (C04-c: at most a
  quarter of an order's cap); the deliveries of a run between tier limits are
  independent log-uniform draws over that range conditioned on the run's
  units, which the tier rules fix (split);
- a return takes 5 to 30 percent of its delivery's delivered quantity (the
  returned units among them; at least one unit, so the delivery holds 4
  units or more), log-uniform over those units and below the next tier
  limit;
- the delivery before the period is log-uniform over 50 to 2,000 units
  inside the first tier (at least 50, so that a count across the period
  boundary is visibly wrong: SPEC 6.4, Hard);
- each tier limit is log-uniform over 100 to 10,000 units.

The counts the variant needs (the units counted when the compared order was
issued and on the invoice date) and the number of history deliveries are
counts, not line quantities: they are drawn uniformly over the ranges that the
tier rules and SPEC 6.4 (2 to 12 receipts over 1 to 3 orders) allow.

A return's credit memo credits the returned units at the price their invoice
billed, under a number from the case's own credit-memo stream (no class input,
SPEC H3); it plays no part in any tier count (D60). Every history line is
closed for receiving, and only a line without a return flags its delivery as
delivered in full (coordinator ruling D52 (i)). The compared purchase order
was issued when the counted quantity stood in a lower tier and carries that
tier's price, which is now stale; it is delivered in full after the history's
last invoice, and the invoice bills it at the order price. Every other line
bills an item whose only price is its schedule's at that price, delivered in
full on the same order. The invoice
bills the planned number of goods lines when the vendor's items allow it,
else another count of the same bucket of SPEC 5.1 (1, 2 to 3 or 4 to 6), and
the task refuses otherwise. The compared order is the only open purchase
order a task plants (VariantNeeds.open_orders = 1). The tier line's
position among the invoice's lines is drawn uniformly, once, as the first
draw of the task's stream c04/position, before any choice of tiers, items
or quantities, and never again for feasibility (SPEC 5.1; coordinator
decision D63: tier_position).

Variants (SPEC 6.0 and 6.4):

- C04-a: the tier was reached before this invoice: history after the order
  carries the count past the tier limit, and the whole line lies in the
  higher tier;
- C04-b: the tier is crossed within this invoice: the order was issued after
  the history, and the line's units cross the limit (all units: every unit at
  the higher tier; incremental: priced in parts);
- C04-c: receipts are counted, and the tier is reached only when the receipts
  of the 2 or 3 purchase orders of the period are counted together: no single
  order's receipts in the period with the line reach it (reached before the
  invoice or within it).

In every task the price change lies outside the price tolerance (SPEC 3.4.3),
and the billed tier price is none that a document of the vendor not governing
on the invoice date states for the item (coordinator ruling D56:
non_governing_prices; a pick of tiers whose billed price is one is drawn
again, which only stage I's near-duplicates and decoys can cause).
Gold follows from the gold engine: pay in part, the line priced as the
table's rules give, code volume_tier, clause the tier table. The module adds
invariants.CLASS_CHECKS["C04"], which checks every C04 task of a finished
world: no unregistered document of its vendor names its item number, every
price its tier table states lies from 1.00 to 2,000.00 USD (D55), every
history order of the item carries the tier price in force when it was
issued, and every invoice of the item in the ledger bills the tier price in
force on its date, inside one tier, each count read as the table's text
states it (the invoiced rule net of the units returned against the lines its
counted invoices bill, D60); and the task that carries the world's netted
return nets a ledger return in the invoiced count of its invoice date (D71).

The netted return of a complete world (coordinator ruling D71: every
complete world holds at least one invoiced-rule C04 task whose history nets
a ledger return). C04-a deals each of its four rule facets to one of its four
tasks (SPEC 6.0; RULE_FACETS), so a complete world holds exactly one C04-a
task of each invoiced-rule facet. The first draw of the world stream
NETTED_RETURN_STREAM (keyed by the build attempt's seed) picks one of the two
(NETTED_RETURN_FACETS), and that task carries the return
(carries_netted_return): its history takes a return under the same rules as
any other (a region's last delivery, 5 to 30 percent of it, on a free day
after the region's last invoice), taken whatever the third-of-the-tasks draw
gives, and a pick of tiers whose shape admits no such history in
RETURN_TRIES history draws is drawn again. Every SPEC 6.4 range, the
variant's tier crossing, the counts and the billed and entitled amounts
follow the same rules as in every other task; only the return is certain.
Demo cases have no facet and carry none.
"""

import itertools
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world import invariants
from evals.world.canonical import JsonObject, JsonValue
from evals.world.contracts import (
    PERIODS,
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    ItemPriceChange,
    PackSizeChange,
    Price,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    StageIDocument,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.invariants import GenerationError
from evals.world.ledger import PurchaseOrderRecord
from evals.world.planner import TIER_TABLE, PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    DATE_SHIFTS,
    MAX_QUANTITY,
    ClassModule,
    ContractDraft,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
)
from evals.world.spec_tables import UNIT_PRICE_CENTS, line_bucket
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltCase, GeneratedWorld

VARIANTS = ("C04-a", "C04-b", "C04-c")
HOPS = ("single", "multi")
TIERS = (2, 4)
LIMITS = (100, 10_000)
STEP_BASIS_POINTS = (200, 1_500)
HISTORY_RECEIPTS = (2, 12)
HISTORY_ORDERS = (1, 3)
SPREAD_ORDERS = (2, 3)
# A return takes 5 to 30 percent of the quantity its delivery received (the returned units among them), at least one.
RETURN_BASIS_POINTS = (500, 3_000)
# A history order is issued 1 to 12 days before its first delivery; an invoice follows its delivery by 0 to 3 days.
ORDER_LEAD_DAYS = (1, 12)
INVOICE_LAG_DAYS = 3
# The delivery before the period: ordered 25 to 60 days before the period's first day, received 3 to 10 days later.
OUT_OF_PERIOD_DAYS = (25, 60)
OUT_OF_PERIOD_RECEIPT_DAYS = (3, 10)
OUT_OF_PERIOD_UNITS = (50, MAX_QUANTITY)
ROOM_DAYS = 14
# Days from the period's first day to the invoice date that a history needs: deliveries come on days of their own,
# so one region of 2 deliveries (before the order for a crossing, after it otherwise) needs 3 days, and both regions
# with one delivery each need 4.
MIN_ROOM_DAYS = 3
BOTH_REGIONS_DAYS = 4
ATTEMPTS = 60
# The first PLANNED_ATTEMPTS attempts bill the planned number of lines; later ones the other counts of its bucket.
PLANNED_ATTEMPTS = 40
# The counts before the line a pick may draw for one quantity before the attempt is given up. A quantity is accepted
# for almost every count or for none (see solve), so 64 draws make the acceptance the test of whether a history fits.
SOLVE_DRAWS = 64
# The tries of split's exact rejection before its fallback.
SPLIT_DRAWS = 4_000
LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
# The open purchase orders a task plants on its vendor: the compared order; every history order is closed.
OPEN_ORDERS = 1
# The task stream whose first draw places the tier line among the invoice's lines (coordinator decision D63; contract
# 11.7, b7-fix: task/<task id>/c04/position).
POSITION_STREAM = "c04/position"
# The pricing rule and counting rule each task of a variant takes, one each (planner facets): every
# combination in C04-a, at least one split (incremental) crossing in C04-b, both pricing rules in C04-c.
RULE_FACETS: Mapping[str, tuple[str, ...]] = {
    "C04-a": ("all_units/received", "all_units/invoiced", "incremental/received", "incremental/invoiced"),
    "C04-b": ("all_units/received", "all_units/invoiced", "incremental/received", "incremental/invoiced"),
    "C04-c": ("all_units/received", "incremental/received"),
}
# Coordinator ruling D71: the world stream whose first draw picks which of C04-a's invoiced-rule facets carries the
# world's netted history return (carries_netted_return), and the history draws a shape of that task may take to find
# one before its pick of tiers is drawn again.
NETTED_RETURN_STREAM = "c04/netted-return"
NETTED_RETURN_VARIANT = "C04-a"
NETTED_RETURN_FACETS = ("all_units/invoiced", "incremental/invoiced")
RETURN_TRIES = 16
VARIANT_NEEDS = {
    variant: VariantNeeds(
        claims=frozenset({TIER_TABLE}), second_group=True, facets=RULE_FACETS[variant], open_orders=OPEN_ORDERS
    )
    for variant in VARIANTS
}


def lowest_first_tier(tiers: int = TIERS[1]) -> int:
    """The least first-tier price whose table of tiers tiers stays at 1.00 USD or more however its steps are drawn.

    Coordinator ruling D55 (SPEC 5.1's 1.00 to 2,000.00 USD for every unit
    price a world states, billed or not): each step takes at most 15 percent
    of the price before it, in whole cents rounded down (price_step), so the
    last tier is least when every step is the largest. The fourth tier of a
    table that starts at this price is at least 100 cents; one cent less
    leaves a draw below it.
    """
    price = UNIT_PRICE_CENTS[0]
    while True:
        last = price
        for _ in range(tiers - 1):
            last -= last * STEP_BASIS_POINTS[1] // 10_000
        if last >= UNIT_PRICE_CENTS[0]:
            return price
        price += 1


# The least first-tier price that keeps every tier of a table of up to 4 tiers at 1.00 USD or more (161 cents).
LOWEST_FIRST_TIER_CENTS = lowest_first_tier()


class VolumeTier(ClassModule):
    """C04: a line bills a tier price below the counted quantity's tier."""

    class_id = "C04"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        stream = draft.stream(task.task_id, "c04")
        pricing, counting = rules(task, stream)
        row = _tier_row(task, draft, stream)
        draft.reserve(task.task_id, [row.item])
        period = _period(task, draft.plan, stream)
        table = draw_table(stream, row, period, pricing, counting, top_limit(task, row))
        _place(draft, row, table, hop_class(task))

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        stream = ctx.stream("c04")
        item = _reserved_item(task, ctx)
        statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("tiers", item.item_number), ctx.case.invoice_date)
        if statement is None or not isinstance(statement.value, TierTable):
            raise ScenarioError(f"no tier table of item {item.item_number} governs on {ctx.case.invoice_date}")
        table = statement.value
        dates = _dates(ctx, table)
        day = dates.invoice_date
        if ctx.corpus.term_in_force(ctx.vendor_code, Term("tiers", item.item_number), day) != statement:
            raise ScenarioError(f"the tier table of item {item.item_number} changes before {day}")
        start, _ = period_bounds(table.period, day, ctx.plan.agreement.effective_from)
        room = (day - start).days
        if room < MIN_ROOM_DAYS:
            raise ScenarioError(f"the period from {start} leaves no room for the history before {day}")
        stated = non_governing_prices(ctx, item, day)
        forced = carries_netted_return(task, ctx.world.master_seed)

        def admit(candidate: Shape) -> bool:
            return _history(ctx, stream, item, table, candidate, start, day, forced=True) is not None

        lines, shape = _lines(task, ctx, stream, day, item, table, room, stated, admit=admit if forced else None)
        history = _history(ctx, stream, item, table, shape, start, day, forced=forced)
        if history is None:
            raise ScenarioError(f"no history of item {item.item_number} nets a return (ruling D71)")
        history.plant()
        order = ctx.add_order([(line.item, line.quantity, line.price, False) for line in lines], history.ordered_on)
        received = {po_line.po_line_id: po_line.quantity for po_line in order.lines}
        delivery = ctx.deliver(order, history.received_on, received, delivered_in_full=True)
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(ctx.goods_line(line.item, line.quantity, line.price, deliveries=(delivery,)) for line in lines),
        )
        position = next(index for index, line in enumerate(lines) if line.item == item)
        parameters: JsonObject = {
            "goods_lines": len(lines),
            "invoice_date_shift_days": (day - ctx.case.invoice_date).days,
            "period_room_days": room,
            "tier_line": position + 1,
            "item_number": item.item_number,
            "placement": "agreement" if hop_class(task) == "single" else "schedule",
            "tiers": [[tier.from_quantity, tier.unit_price_cents] for tier in table.tiers],
            "period": table.period,
            "period_start": start.isoformat(),
            "pricing_rule": table.pricing_rule,
            "counting_rule": table.counting_rule,
            "billed_tier": shape.lower,
            "reached_tier": shape.reached,
            "counted_at_order": shape.at_order,
            "counted_before_line": shape.before,
            "billed_units": shape.quantity,
            "billed_cents": shape.quantity * table.tiers[shape.lower - 1].unit_price_cents,
            "entitled_cents": tier_amount(table, shape.before, shape.quantity),
            "order_cap_units": shape.cap,
            **history.parameters,
        }
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# Plan-time choices ------------------------------------------------------------------------------------------


def rules(task: PlannedTask, stream: Stream) -> tuple[str, str]:
    """The task's pricing rule and counting rule: its planner facet, or a drawn one (demo cases have none)."""
    facets = RULE_FACETS[task.variant]
    facet = task.facet if task.facet is not None and task.facet in facets else stream.choice(facets)
    pricing, counting = facet.split("/")
    return pricing, counting


def carries_netted_return(task: PlannedTask, master_seed: int) -> bool:
    """Whether the task carries the world's netted history return (coordinator ruling D71).

    It does when it is the C04-a task whose facet is the first draw of the
    world stream NETTED_RETURN_STREAM among NETTED_RETURN_FACETS (master_seed:
    the build attempt's seed, WorldBuild.master_seed). C04-a deals each of its
    facets to one task, so exactly one task of a complete world carries it; a
    demo case, which has no facet, never does.
    """
    if task.variant != NETTED_RETURN_VARIANT or task.facet not in NETTED_RETURN_FACETS:
        return False
    return task.facet == Stream(master_seed, NETTED_RETURN_STREAM).choice(NETTED_RETURN_FACETS)


def hop_class(task: PlannedTask) -> str:
    """The plan's hop class for the task (SPEC 6.4); a demo case may pin it as the constraint "hop"."""
    if task.hop is not None and task.hop in HOPS:
        return task.hop
    pinned = task.constraints.get("hop")
    return pinned if isinstance(pinned, str) and pinned in HOPS else "single"


def _tier_row(task: PlannedTask, draft: ContractDraft, stream: Stream) -> PriceRow:
    """The price row of the goods item the table will price: free, untouched by amendments, fit for the band.

    The item belongs to a price schedule that no amendment or draft restates,
    that names its items (not line-referenced), holds one price section and
    keeps another row after the move; no amendment names the item, and no
    unregistered document (a draft amendment or a vendor price list) names it
    (decoy_items); its price keeps every tier from 1.00 to 2,000.00 USD (SPEC
    5.1 and coordinator ruling D55: every unit price a world states, billed or
    not): at most 2,000.00 USD, the first tier's, and at least
    LOWEST_FIRST_TIER_CENTS, so that three steps of at most 15 percent leave
    the last tier at 1.00 USD or more; and, where the vendor has such an item,
    its price lets one line carry the case's total band.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    touched, named = _amended(plan)
    named |= decoy_items(plan)
    low, high = task.case.total_range
    free = [
        row
        for schedule in plan.price_schedules
        if schedule.letter not in touched
        and len(schedule.rows) > 1
        and not schedule.line_referenced
        and not schedule.further_products
        for row in schedule.rows
        if isinstance(row, PriceRow)
        and not row.item.is_service
        and row.item.item_number not in named
        and LOWEST_FIRST_TIER_CENTS <= row.unit_price_cents <= UNIT_PRICE_CENTS[1]
        and held.get(row.item.item_number, task.task_id) == task.task_id
    ]
    if not free:
        raise ScenarioError(f"{draft.vendor_code} has no free goods item for a tier table")
    fitting = [row for row in free if 1_000 * row.unit_price_cents >= low and 2 * row.unit_price_cents <= high]
    return stream.choice(fitting or free)


def _amended(plan: ContractPlan) -> tuple[set[str], set[str]]:
    """The schedules an amendment or a draft restates in full, and the items an amendment names."""
    touched: set[str] = set()
    named: set[str] = set()
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement):
                touched.add(change.schedule_letter)
            elif isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    for decoy in plan.decoys:
        if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None:
            touched.add(decoy.replacement.schedule_letter)
    return touched, named


def decoy_items(plan: ContractPlan) -> set[str]:
    """The items an unregistered document of the contract states a price for under the item's own identity.

    The rows of a vendor price list and of a draft amendment name their items
    (by item number, or a price list's by part number and description). A
    draft that restates a line-referenced schedule names that schedule's items
    only by their line references, as every version of the schedule does
    (SPEC 4.6 Construction), so its rows are not counted: coordinator ruling
    D21 keeps C04's exclusion of decoy items for item numbers and admits
    unregistered near-duplicates of C04 gold sections that name a line
    reference or restate a tier row.
    """
    line_referenced = {schedule.letter for schedule in plan.price_schedules if schedule.line_referenced}
    return {
        row.item.item_number
        for decoy in plan.decoys
        if not (
            isinstance(decoy, DraftAmendmentDecoy)
            and decoy.replacement is not None
            and decoy.replacement.schedule_letter in line_referenced
        )
        for row in decoy.rows
    }


def period_bounds(period: str, day: date, origin: date) -> tuple[date, date]:
    """The first and last day of the table's period that holds day (origin: the agreement's effective date)."""
    if period == "calendar_quarter":
        first_month = 3 * ((day.month - 1) // 3) + 1
        following = date(day.year + (first_month == 10), (first_month + 2) % 12 + 1, 1)
        return date(day.year, first_month, 1), following - timedelta(days=1)
    if period == "calendar_year":
        return date(day.year, 1, 1), date(day.year, 12, 31)
    anniversary = origin
    while _add_year(anniversary) <= day:
        anniversary = _add_year(anniversary)
    return anniversary, _add_year(anniversary) - timedelta(days=1)


def _add_year(day: date) -> date:
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


def _period(task: PlannedTask, plan: ContractPlan, stream: Stream) -> str:
    """A period that holds every invoice date the dates rule may give, with room for the history before them.

    A contract year is not used when the agreement starts on 29 February,
    whose anniversaries can be counted in two ways.
    """
    planned, origin = task.case.invoice_date, plan.agreement.effective_from
    usable = [kind for kind in PERIODS if kind != "contract_year" or (origin.month, origin.day) != (2, 29)]
    earliest, latest = planned - timedelta(days=DATE_SHIFTS), planned + timedelta(days=DATE_SHIFTS)

    def room(kind: str) -> int:
        start, end = period_bounds(kind, earliest, origin)
        return (earliest - start).days if latest <= end else -1

    fitting = [kind for kind in usable if room(kind) >= ROOM_DAYS]
    if fitting:
        return stream.choice(fitting)
    # No period holds the whole shift range: take the most room on the planned date, where the invoice date
    # stays unless another task's discount terms move it.
    return max(usable, key=lambda kind: ((planned - period_bounds(kind, planned, origin)[0]).days, room(kind)))


def top_limit(task: PlannedTask, row: PriceRow) -> int:
    """The least limit of the table's last tier that keeps a C04-c line of the item inside the band.

    In C04-c the line stays below the tier limit it reaches (no order alone
    reaches it), so when a single line must carry the case's whole total the
    last limit lies above three times the units that line needs at the first
    tier's price; other variants need no such limit.
    """
    if task.variant != "C04-c":
        return LIMITS[0]
    low = task.case.total_range[0]
    units = -(-low // row.unit_price_cents) if task.case.line_count == 1 else 1
    return min(LIMITS[1], max(LIMITS[0], 3 * units + 10))


def draw_table(
    stream: Stream, row: PriceRow, period: str, pricing: str, counting: str, top: int = LIMITS[0]
) -> TierTable:
    """A tier table of the row's item: 2 to 4 tiers, limits of 100 to 10,000 units, steps of 2 to 15 percent.

    Every tier price lies from 1.00 to 2,000.00 USD (coordinator ruling D55),
    which _tier_row's choice of the first price guarantees; ScenarioError
    otherwise.

    Each limit is log-uniform over 100 to 10,000 units, all distinct. The
    last tier's limit is at least top: when the largest drawn limit lies
    below top, it is drawn again, log-uniform from top to 10,000 (for a table
    of one limit that is exactly the log-uniform draw conditioned on reaching
    top).
    """
    count = stream.randint(*TIERS)
    limits: set[int] = set()
    while len(limits) < count - 1:
        limits.add(stream.log_uniform(*LIMITS))
    ordered = sorted(limits)
    if ordered[-1] < top:
        ordered[-1] = stream.log_uniform(top, LIMITS[1])
    tiers = [Tier(1, row.unit_price_cents)]
    for limit in ordered:
        previous = tiers[-1].unit_price_cents
        tiers.append(Tier(limit, previous - price_step(previous, stream.randint(*STEP_BASIS_POINTS))))
    stated = [tier.unit_price_cents for tier in tiers]
    if not UNIT_PRICE_CENTS[0] <= min(stated) <= max(stated) <= UNIT_PRICE_CENTS[1]:
        raise ScenarioError(f"the tier prices {stated} leave 1.00 to 2,000.00 USD (ruling D55)")
    item = row.item
    return TierTable("item", item.item_number, item.base_uom, tuple(tiers), period, pricing, counting)


def price_step(price: int, basis_points: int) -> int:
    """A step of about basis_points of price, in whole cents, kept within 2 and 15 percent of price."""
    lowest = -(-price * STEP_BASIS_POINTS[0] // 10_000)
    highest = price * STEP_BASIS_POINTS[1] // 10_000
    if highest < lowest:
        raise ScenarioError(f"a price of {price} cents has no whole-cent step of 2 to 15 percent")
    return min(highest, max(lowest, (price * basis_points + 5_000) // 10_000))


def _place(draft: ContractDraft, row: PriceRow, table: TierTable, hop: str) -> None:
    """Move the item's price row into a schedule of its own and place the table as the hop class says.

    Single-hop: the table goes into the agreement's Section 4.3 and the
    schedule names the item. Multi-hop: the schedule holds the price row and
    the tier row and is line-referenced, so every version of it names the item
    only as line <letter>-1, which the agreement's Section 4.2 alone defines
    (SPEC 4.6, Construction).
    """
    plan = draft.plan
    taken = {schedule.letter for schedule in plan.schedules}
    letter = next(candidate for candidate in LETTERS if candidate > max(taken))
    home = plan.schedule_of_item(row.item)
    schedules = tuple(
        replace(schedule, rows=tuple(other for other in schedule.rows if other != row))
        if schedule == home
        else schedule
        for schedule in plan.schedules
    )
    agreement = plan.agreement
    if hop == "multi":
        own = SchedulePlan(letter, home.effective_from, (row, TierRow(table)), line_referenced=True)
    else:
        own = SchedulePlan(letter, home.effective_from, (row,))
        agreement = replace(agreement, tier_tables=(*agreement.tier_tables, table))
    draft.update(replace(plan, agreement=agreement, schedules=(*schedules, own)))


# Tier arithmetic ----------------------------------------------------------------------------------------------


def tier_of(table: TierTable, position: int) -> int:
    """The 1-based tier in which a counted position falls (the first tier for positions below 1)."""
    return max(index for index, tier in enumerate(table.tiers, start=1) if tier.from_quantity <= max(position, 1))


def tier_amount(table: TierTable, before: int, quantity: int) -> int:
    """The amount the table's rules give a line of quantity units counted after before units."""
    limits = [tier.from_quantity for tier in table.tiers]
    prices = [tier.unit_price_cents for tier in table.tiers]
    last = before + quantity
    if table.pricing_rule == "all_units":
        return quantity * prices[tier_of(table, last) - 1]
    amount = 0
    for index, price in enumerate(prices):
        upper = limits[index + 1] - 1 if index + 1 < len(limits) else last
        amount += max(0, min(last, upper) - max(before + 1, limits[index]) + 1) * price
    return amount


def _limit(table: TierTable, tier: int) -> int | None:
    """The first counted position of a 1-based tier, None past the last tier."""
    return table.tiers[tier - 1].from_quantity if tier <= len(table.tiers) else None


def segments(table: TierTable, origin: int, units: int) -> list[int]:
    """The run of units counted from origin, cut one unit below every tier limit it reaches (no part spans a limit).

    A cut after origin + k units with origin + k one below a limit makes the
    next unit the limit itself, so units cut this way lie in one tier each.
    """
    if units <= 0:
        return []
    cuts = sorted(
        {tier.from_quantity - 1 - origin for tier in table.tiers[1:] if 0 < tier.from_quantity - 1 - origin < units}
    )
    bounds = [0, *cuts, units]
    return [upper - lower for lower, upper in itertools.pairwise(bounds)]


def largest_delivery(cap: int | None) -> int:
    """The most units of one history delivery: 2,000 (a line's most, SPEC 5.1), and under a C04-c order's cap
    also at most a quarter of it (see _History._assign)."""
    return MAX_QUANTITY if cap is None else min(MAX_QUANTITY, max(1, cap // 4))


def history_days(room: int, pre: int, post: int) -> int:
    """The days a history of pre units before the compared order and post units after it can use, one per event.

    The deliveries before the order lie after the period's first day and before
    the order date, those after it after the order date and before the invoice
    date; a region's return takes a day after the region's last invoice.
    """
    return room - (2 if pre and post else 1)


def delivery_range(
    table: TierTable, before: int, at_order: int, orders: int, cap: int | None, room: int
) -> tuple[int, int]:
    """The fewest and the most history deliveries a shape admits (it admits none when the first exceeds the second).

    At least 2 receipts, one delivery for each history order, and enough
    deliveries for each run between tier limits to stay within the largest
    delivery; at most 11 deliveries (a return makes the 12th receipt), one unit
    each at least, and one day each.
    """
    largest = largest_delivery(cap)
    pre, post = at_order, before - at_order
    least = sum(-(-part // largest) for part in [*segments(table, 0, pre), *segments(table, at_order, post)])
    floor = max(HISTORY_RECEIPTS[0], orders, least)
    ceiling = min(HISTORY_RECEIPTS[1] - 1, pre + post, history_days(room, pre, post))
    return floor, ceiling


# Records phase ----------------------------------------------------------------------------------------------


def _roomy(table: TierTable, origin: date, days: int) -> Callable[[date], bool]:
    """Whether an invoice date leaves at least days from the first day of the table's period that holds it."""

    def accept(day: date) -> bool:
        return (day - period_bounds(table.period, day, origin)[0]).days >= days

    return accept


def _dates(ctx: TaskContext, table: TierTable) -> TaskDates:
    """The case's world dates, with an invoice date that leaves the history room in the table's period.

    The mover's rule: the framework's (the early-payment window closed on the
    payment run) and an invoice date ROOM_DAYS or more after the first day of
    the period that holds it, else, where no choice in the ranges leaves
    ROOM_DAYS, MIN_ROOM_DAYS. TaskContext.dates takes the choice of fewest
    days that meets it (coordinator ruling D51: invoice date at most
    DATE_SHIFTS days away, case offset 1 to 20, received offset up to the case
    offset). The period itself was chosen in the contract phase to hold the
    planned date with that room where any period can, so a move for room is
    rare.
    """
    origin = ctx.plan.agreement.effective_from
    for days in (ROOM_DAYS, MIN_ROOM_DAYS):
        try:
            return ctx.dates(accept=_roomy(table, origin, days))
        except ScenarioError:
            continue
    return ctx.dates()


def non_governing_prices(ctx: TaskContext, item: CatalogItem, day: date) -> frozenset[int]:
    """The unit prices that documents of the vendor not governing on day state for the item (D38 widened by D56).

    Outside C05 no billed unit price that differs from the price in force may
    equal one of them (SPEC 3.4.1 order 4): the prices and tier prices of every
    registered statement of the item's price or tiers in a document of the
    vendor that does not govern on day, and the rows for the item of every
    unregistered document of the vendor's plan (draft amendments, their
    in-full restatements included, and price lists), stage I's near-duplicates
    and decoys among them (a stage I document's rows and its other prices,
    each tier price of a tier table it copies included; the scope of
    invariants.non_governing_prices). Other vendors' documents do not count.
    """
    found: set[int] = set()
    for kind in ("price", "tiers"):
        for statement in ctx.corpus.statements(ctx.vendor_code, Term(kind, item.item_number)):
            if ctx.corpus.governs(statement.document.document_id, day):
                continue
            if isinstance(statement.value, Price):
                found.add(statement.value.unit_price_cents)
            elif isinstance(statement.value, TierTable):
                found.update(tier.unit_price_cents for tier in statement.value.tiers)
    for decoy in ctx.plan.decoys:
        restated = decoy.replacement.rows if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement else ()
        # A stage I document (distractors.py) states its rows and its other prices, tier prices among them.
        others = decoy.other_prices if isinstance(decoy, StageIDocument) else ()
        for row in (*decoy.rows, *restated, *others):
            if isinstance(row, PriceRow) and row.item.item_number == item.item_number:
                found.add(row.unit_price_cents)
    return frozenset(found)


def _reserved_item(task: PlannedTask, ctx: TaskContext) -> CatalogItem:
    """The goods item the task reserved in its contract phase and gave the tier table."""
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    found = [item for item in ctx.profile.catalog if held.get(item.item_number) == task.task_id]
    if len(found) != 1:
        raise ScenarioError(f"{task.task_id} holds {len(found)} reserved items, not one")
    return found[0]


@dataclass(frozen=True)
class Line:
    """One invoice line: item, quantity and unit price; its order line carries the same."""

    item: CatalogItem
    quantity: int
    price: int


@dataclass(frozen=True)
class Pick:
    """The billed (lower) tier, the reached tier, whether the line crosses into it, and the history's orders."""

    lower: int
    reached: int
    within: bool
    orders: int


@dataclass(frozen=True)
class Shape:
    """Where the tier line's units fall: 1-based tiers, quantity, counts, history orders and C04-c's cap.

    before is the quantity counted before the line on the invoice date,
    at_order the quantity counted when the compared order was issued; cap is
    the most one history order's receipts may count (C04-c), else None.
    """

    lower: int
    reached: int
    quantity: int
    before: int
    at_order: int
    orders: int
    cap: int | None


def line_counts(planned: int) -> list[int]:
    """The goods-line counts a task may bill: the planned one, then its bucket's others, nearest first (SPEC 5.1)."""
    low, high = line_bucket(planned)
    return sorted(range(low, high + 1), key=lambda count: (count != planned, abs(count - planned), count))


def attempt_count(counts: Sequence[int], attempt: int) -> int:
    """The line count an attempt bills: the planned count for PLANNED_ATTEMPTS attempts, then the others in turn."""
    if attempt < PLANNED_ATTEMPTS or len(counts) == 1:
        return counts[0]
    return counts[1 + (attempt - PLANNED_ATTEMPTS) % (len(counts) - 1)]


def tier_position(ctx: TaskContext, count: int) -> int:
    """The tier line's 0-based position among count lines: the first draw of the task's stream c04/position.

    SPEC 5.1: "In line-level classes the anomalous line is drawn uniformly
    among the lines". Coordinator decision D63 (contract 11.7, b7-fix): the
    position is the first draw, randbelow(count), of the stream
    task/<task id>/c04/position (POSITION_STREAM), made before any choice of
    tiers, items or quantities and never drawn again because a line set does
    not fit: every line set holds the tier item, which takes that position.
    Each call reads a fresh stream, so an attempt that bills another count of
    the planned bucket (attempt_count) takes that stream's first draw for its
    count, and the recorded tier_line is 1 + that draw for the invoice's
    final count.
    """
    return ctx.stream(POSITION_STREAM).randbelow(count)


def _lines(
    task: PlannedTask,
    ctx: TaskContext,
    stream: Stream,
    day: date,
    item: CatalogItem,
    table: TierTable,
    room: int,
    stated: frozenset[int] = frozenset(),
    admit: Callable[[Shape], bool] | None = None,
) -> tuple[list[Line], Shape]:
    """The invoice's lines and the tier line's shape: tiers, quantity and counts that the variant needs.

    room is the number of days from the period's first day to the invoice
    date. The invoice bills a line count of the planned bucket (line_counts).
    The tier line's position among an attempt's count lines is tier_position's
    draw, made before any choice of tiers, items or quantities (coordinator
    decision D63), and the tier item takes it in every line set. A pick whose
    billed (lower) tier price is one that a non-governing document of the
    vendor states for the item (stated) is drawn again (coordinator ruling
    D56); no such document names a C04 item before stage I, so the draws are
    then the same. A shape that admit refuses is drawn again like one that
    solve refuses: for the task that carries the world's netted return,
    admit asks for a history that nets one (coordinator ruling D71); every
    other task passes None.
    """
    others = [candidate for candidate in ctx.plain_items(day) if candidate != item]
    prices = {candidate.item_number: ctx.price_in_force(candidate, day) for candidate in others}
    counts = line_counts(task.case.line_count)
    for attempt in range(ATTEMPTS):
        count = attempt_count(counts, attempt)
        position = tier_position(ctx, count)
        pick = pick_tiers(task.variant, table, stream, room)
        if table.tiers[pick.lower - 1].unit_price_cents in stated:
            continue
        bounds = quantity_bounds(task.variant, table, pick)
        if bounds is None:
            continue
        low, high = bounds
        billed = table.tiers[pick.lower - 1].unit_price_cents
        line_prices = {**prices, item.item_number: billed}
        try:
            chosen = ctx.choose_items(
                [item, *others],
                count,
                line_prices,
                required=[item],
                maximum={item.item_number: high},
                name=f"c04/items/{attempt}",
            )
            if len(chosen) != count:
                continue
            # The tier item (chosen[0]: choose_items puts the required item first) takes the drawn position.
            ordered = [*chosen[1 : position + 1], item, *chosen[position + 1 :]]
            quantities = ctx.quantities(
                [line_prices[entry.item_number] for entry in ordered],
                minimum=[low if entry == item else 1 for entry in ordered],
                maximum=[high if entry == item else MAX_QUANTITY for entry in ordered],
                name=f"c04/quantities/{attempt}",
            )
        except ScenarioError:
            continue
        shape = solve(task.variant, table, pick, quantities[position], ctx, stream, room)
        if shape is not None and (admit is None or admit(shape)):
            return [
                Line(entry, quantity, line_prices[entry.item_number])
                for entry, quantity in zip(ordered, quantities, strict=True)
            ], shape
    bucket = line_bucket(task.case.line_count)
    netted = "" if admit is None else " with a history that nets a return (ruling D71)"
    raise ScenarioError(
        f"no {task.variant} line of item {item.item_number} fits its tier table and the band in an invoice of "
        f"{bucket[0]} to {bucket[1]} lines{netted}"
    )


def pick_tiers(variant: str, table: TierTable, stream: Stream, room: int = BOTH_REGIONS_DAYS) -> Pick:
    """A pick of tiers for the variant: a crossing in C04-b (and in half of C04-c), else a tier reached before.

    With fewer than BOTH_REGIONS_DAYS days of room a tier reached before the
    invoice is billed at the first tier, so that the order can be issued on
    the period's first day with nothing counted yet.
    """
    count = len(table.tiers)
    within = variant == "C04-b" or (variant == "C04-c" and stream.chance(1, 2))
    orders = stream.randint(*SPREAD_ORDERS) if variant == "C04-c" else stream.randint(*HISTORY_ORDERS)
    if within:
        lower = stream.randint(1, count - 1)
        return Pick(lower, lower + 1, True, orders)
    reached = stream.randint(2, count)
    lower = stream.randint(1, reached - 1)
    return Pick(lower if room >= BOTH_REGIONS_DAYS else 1, reached, False, orders)


def quantity_bounds(variant: str, table: TierTable, pick: Pick) -> tuple[int, int] | None:
    """The tier line's quantities that a pick allows, before the counts are drawn."""
    reached, following = _limit(table, pick.reached), _limit(table, pick.reached + 1)
    assert reached is not None
    if pick.within:
        low = 2
        smallest_before = max(2, table.tiers[pick.lower - 1].from_quantity - 1)
        high = MAX_QUANTITY if following is None else following - 1 - smallest_before
        if variant == "C04-c":
            high = min(high, reached - 2)
    else:
        low = 1
        high = MAX_QUANTITY if following is None else following - 1 - reached
        if variant == "C04-c":
            # Each order counts at most reached - quantity - 1, and all of them together (at most four
            # fifths of their caps) reach the tier limit.
            high = min(high, reached - 1 - -(-reached * 5 // (4 * pick.orders)))
    high = min(high, MAX_QUANTITY)
    return (low, high) if low <= high else None


def solve(
    variant: str,
    table: TierTable,
    pick: Pick,
    quantity: int,
    ctx: TaskContext,
    stream: Stream,
    room: int = BOTH_REGIONS_DAYS,
) -> Shape | None:
    """The counts for a tier line of quantity units, or None when the pick cannot hold it.

    In a crossing the compared order follows all the history (at_order equals
    before); otherwise the order was issued while the count stood in the
    lower tier, with nothing counted yet when the room is short. The price
    change must lie outside the tolerance, and the history must split into
    deliveries that fit its days and tiers (delivery_range); up to SOLVE_DRAWS
    counts are drawn, uniformly over the range below.

    Within that range the tolerance and the reached tier hold for every count
    (all units, or a line wholly in the reached tier: the entitled amount does
    not depend on the count; an incremental crossing: units_beyond), so only
    the split of the history can refuse a draw, and for almost every quantity
    it refuses every draw or none. With SOLVE_DRAWS draws, a quantity that
    some history fits is refused only when almost no count fits it (one count
    in four fits: refused with a chance of about 1 in 10**8), so the tier
    line's quantity is the framework's draw conditioned on the tier rules
    (SPEC 5.1; D22).
    """
    reached, following = _limit(table, pick.reached), _limit(table, pick.reached + 1)
    assert reached is not None
    lower_from = table.tiers[pick.lower - 1].from_quantity
    lower_to = table.tiers[pick.lower].from_quantity - 1
    cap = reached - quantity - 1 if variant == "C04-c" else None
    if cap is not None and cap < 1:
        return None
    if not pick.within and room < BOTH_REGIONS_DAYS and lower_from != 1:
        return None
    if pick.within:
        beyond = units_beyond(table, pick, quantity, ctx)
        if beyond > quantity - 1:
            return None
        # At least one unit for each of the 2 or more history receipts and each history order.
        low = max(HISTORY_RECEIPTS[0], pick.orders, lower_from - 1, reached - 1 - quantity + beyond)
        high = reached - 2
    else:
        low, high = reached, reached + min(MAX_QUANTITY, reached // 2)
    if following is not None:
        high = min(high, following - 1 - quantity)
    if cap is not None:
        high = min(high, cap * pick.orders * 4 // 5)
    high = min(high, (HISTORY_RECEIPTS[1] - 1) * MAX_QUANTITY // 2)
    if low > high:
        return None
    billed = quantity * table.tiers[pick.lower - 1].unit_price_cents
    for _ in range(SOLVE_DRAWS):
        before = stream.randint(low, high)
        if pick.within:
            at_order = before
        elif room < BOTH_REGIONS_DAYS:
            at_order = 0
        else:
            at_order = stream.randint(lower_from - 1, min(lower_to - 1, before - 1))
        entitled = tier_amount(table, before, quantity)
        if billed - entitled <= ctx.constants.tolerance_cents(entitled):
            continue
        if tier_of(table, before + quantity) != pick.reached:
            continue
        floor, ceiling = delivery_range(table, before, at_order, pick.orders, cap, room)
        if floor > ceiling:
            continue
        return Shape(pick.lower, pick.reached, quantity, before, at_order, pick.orders, cap)
    return None


def units_beyond(table: TierTable, pick: Pick, quantity: int, ctx: TaskContext) -> int:
    """The fewest units past the tier limit that put a crossing line's price change outside the tolerance."""
    if table.pricing_rule == "all_units":
        return 1
    high = table.tiers[pick.lower - 1].unit_price_cents
    low = table.tiers[pick.reached - 1].unit_price_cents
    for units in range(1, quantity + 1):
        if units * (high - low) > ctx.constants.tolerance_cents((quantity - units) * high + units * low):
            return units
    return quantity + 1


@dataclass
class _Delivery:
    """A history delivery of the tier item, on a line of its own: order, units, region, return, dates, billed price.

    quantity is the units received and invoiced; returned, the units sent back
    after the invoice (netted under the receipts rule); price, the unit price
    the delivery's invoice bills (the tier price in force on its date).
    """

    order: int
    quantity: int
    region: str
    returned: int = 0
    received_on: date = date.min
    invoiced_on: date = date.min
    returned_on: date = date.min
    price: int = 0


def _sequence(stream: Stream, deliveries: Sequence[_Delivery], first: date, last: date) -> None:
    """Dates of a region's deliveries inside [first, last], one after another.

    Each delivery is received on a day of its own and invoiced 0 to 3 days
    later, before the next delivery arrives; a return (on the region's last
    delivery) follows the region's last invoice.
    """
    if not deliveries:
        return
    returned = any(delivery.returned for delivery in deliveries)
    receipt_last = last - timedelta(days=1 if returned else 0)
    span = (receipt_last - first).days
    if span + 1 < len(deliveries):
        raise ScenarioError(f"{len(deliveries)} history deliveries find no days of their own from {first} to {last}")
    days = sorted(stream.sample(range(span + 1), len(deliveries)))
    for index, delivery in enumerate(deliveries):
        delivery.received_on = first + timedelta(days=days[index])
        bound = first + timedelta(days=days[index + 1] - 1) if index + 1 < len(deliveries) else receipt_last
        lag = stream.randint(0, min(INVOICE_LAG_DAYS, (bound - delivery.received_on).days))
        delivery.invoiced_on = delivery.received_on + timedelta(days=lag)
    final = deliveries[-1]
    if final.returned:
        tail = (last - final.invoiced_on).days
        final.returned_on = final.invoiced_on + timedelta(days=stream.randint(1, tail))


def _history(
    ctx: TaskContext,
    stream: Stream,
    item: CatalogItem,
    table: TierTable,
    shape: Shape,
    start: date,
    day: date,
    *,
    forced: bool,
) -> "_History | None":
    """The tier item's history for a shape, its deliveries drawn and nothing planted yet.

    Every task takes the one history of the stream <task stream>/history.
    The task that carries the world's netted return (forced; coordinator
    ruling D71) takes a return wherever its history admits one, whatever the
    third-of-the-tasks draw gives, and takes the first of the streams
    history, history/1, ..., history/<RETURN_TRIES - 1> whose history nets
    one: the history conditioned on netting a return. None when none does;
    the shape is then drawn again (_lines). The draws are a function of the
    shape alone (no record is planted), so the same call gives the same
    history again.
    """
    for attempt in range(RETURN_TRIES if forced else 1):
        history = _History(ctx, stream, item, table, shape, start, day, attempt)
        if history.draw(forced=forced) or not forced:
            return history
    return None


class _History:
    """The tier item's history: deliveries of closed orders in the period, and maybe one order before it.

    The compared order is issued on ordered_on, when the counted quantity is
    shape.at_order: the deliveries before it ("pre") are received, invoiced
    and returned after the period's first day and before ordered_on, and the
    rest ("post") after ordered_on and before the invoice date, so both
    counting rules count the same units at each of the two points. The
    compared order's delivery comes on received_on, after the history's last
    invoice. draw splits the units into deliveries (and maybe a return);
    plant then dates them, sets ordered_on and received_on and posts the
    records. attempt numbers the history's stream: <task stream>/history for
    0, <task stream>/history/<attempt> after it (coordinator ruling D71).
    """

    def __init__(
        self,
        ctx: TaskContext,
        stream: Stream,
        item: CatalogItem,
        table: TierTable,
        shape: Shape,
        start: date,
        day: date,
        attempt: int = 0,
    ) -> None:
        self.ctx = ctx
        self.stream = stream.child("history" if attempt == 0 else f"history/{attempt}")
        self.item = item
        self.table = table
        self.shape = shape
        self.start = start
        self.day = day
        self.room = (day - start).days
        self.parameters: dict[str, JsonValue] = {}
        self.ordered_on = start
        self.received_on = day
        self.deliveries: list[_Delivery] | None = None

    def draw(self, *, forced: bool = False) -> bool:
        """Split the history into deliveries, maybe with a return (forced: wherever one fits); whether one is taken."""
        self.deliveries = self._deliveries(forced=forced)
        return any(delivery.returned for delivery in self.deliveries)

    def plant(self) -> None:
        deliveries = self.deliveries if self.deliveries is not None else self._deliveries()
        self._date(deliveries)
        issued = self._issue(deliveries)
        for delivery in deliveries:
            delivery.price = self._invoiced_price(deliveries, delivery)
        numbers = self._post(deliveries, issued)
        outside = self._out_of_period()
        self.parameters.update(
            history_receipts=sum(1 + (delivery.returned > 0) for delivery in deliveries),
            history_returns=sum(delivery.returned > 0 for delivery in deliveries),
            history_order_units=[
                sum(delivery.quantity - delivery.returned for delivery in deliveries if delivery.order == index)
                for index in range(self.shape.orders)
            ],
            history_order_numbers=list(numbers),
            history_order_prices=[price for _, price in issued],
            history_billed_prices=[delivery.price for delivery in deliveries],
            out_of_period_units=outside,
        )

    def _deliveries(self, *, forced: bool = False) -> list[_Delivery]:
        """Split each region's count into deliveries that span no tier limit, give each its order, maybe one return."""
        shape, stream, table = self.shape, self.stream, self.table
        largest = largest_delivery(shape.cap)
        regions = [("pre", 0, shape.at_order), ("post", shape.at_order, shape.before - shape.at_order)]
        runs = [(name, part) for name, origin, units in regions for part in segments(table, origin, units)]
        floor, ceiling = delivery_range(table, shape.before, shape.at_order, shape.orders, shape.cap, self.room)
        if floor > ceiling:
            raise ScenarioError(f"{shape.before} history units do not split into {floor} to {ceiling} deliveries")
        counts = [-(-units // largest) for _, units in runs]
        for _ in range(stream.randint(floor, ceiling) - sum(counts)):
            spare = [index for index, (_, units) in enumerate(runs) if counts[index] < units]
            counts[stream.choice(spare)] += 1
        deliveries = [
            _Delivery(-1, part, name)
            for (name, units), count in zip(runs, counts, strict=True)
            for part in split(stream, units, count, largest)
        ]
        self._assign(deliveries)
        self._add_return(deliveries, forced=forced)
        return deliveries

    def _assign(self, deliveries: list[_Delivery]) -> None:
        """Give every order a delivery, the rest at random; under a cap, fill the least loaded orders first.

        Under a cap every delivery is at most a quarter of it and all of them
        together at most four fifths of the orders' caps, so the least loaded
        order always takes the next delivery.
        """
        shape, stream = self.shape, self.stream
        if shape.cap is None:
            order = stream.shuffled(list(range(len(deliveries))))
            for rank, index in enumerate(order):
                deliveries[index].order = rank if rank < shape.orders else stream.randbelow(shape.orders)
            return
        loads = [0] * shape.orders
        for index in sorted(range(len(deliveries)), key=lambda index: (-deliveries[index].quantity, index)):
            slot = min(range(shape.orders), key=lambda slot: (loads[slot], slot))
            if loads[slot] + deliveries[index].quantity > shape.cap:
                raise ScenarioError("the history deliveries do not fit the orders under the cap")
            deliveries[index].order = slot
            loads[slot] += deliveries[index].quantity
        if min(loads) < 1:
            raise ScenarioError("a history order takes no delivery")

    def _add_return(self, deliveries: list[_Delivery], *, forced: bool = False) -> None:
        """Under either counting rule, drawn for a third of the tasks, a return of part of a region's last delivery.

        The region's split fixes the units its last delivery keeps; the
        delivery then receives those units and the returned ones, and the
        returned units are log-uniform over the counts that make 5 to 30
        percent of the units delivered (return_range). They stay below the
        next tier limit and keep the delivery at 2,000 units or fewer, so its
        invoice still lies in one tier; a region whose last delivery admits no
        such return takes none. The return takes a day of its own after the
        region's last invoice, so no history invoice falls on its day. Both
        counting rules net it (coordinator ruling D60): the receipts rule as a
        negative receipt, the invoiced rule as units returned against the
        order line that a counted invoice bills.

        forced (the task that carries the world's netted return, coordinator
        ruling D71) takes the return wherever it fits, whatever the draw of a
        third gives; the draw is still made, so the history's later draws are
        those of the same history with the draw's return.
        """
        shape, stream, table = self.shape, self.stream, self.table
        if not stream.chance(1, 3) and not forced:
            return
        if len(deliveries) + 1 > history_days(self.room, shape.at_order, shape.before - shape.at_order):
            return
        candidates: list[tuple[_Delivery, tuple[int, int]]] = []
        for region, end in (("pre", shape.at_order), ("post", shape.before)):
            own = [delivery for delivery in deliveries if delivery.region == region]
            if not own:
                continue
            following = next((tier.from_quantity for tier in table.tiers if tier.from_quantity > end), None)
            room = MAX_QUANTITY - own[-1].quantity
            if following is not None:
                room = min(room, following - 1 - end)
            admitted = return_range(own[-1].quantity, room)
            if admitted is not None:
                candidates.append((own[-1], admitted))
        if not candidates:
            return
        delivery, admitted = stream.choice(candidates)
        returned = stream.log_uniform(*admitted)
        delivery.quantity += returned
        delivery.returned = returned

    def _date(self, deliveries: list[_Delivery]) -> None:
        """The compared order's date between the two regions, the regions' dates, and the compared delivery's date."""
        stream, start, day = self.stream, self.start, self.day
        pre = [delivery for delivery in deliveries if delivery.region == "pre"]
        post = [delivery for delivery in deliveries if delivery.region == "post"]
        pre_days = len(pre) + any(delivery.returned for delivery in pre)
        post_days = len(post) + any(delivery.returned for delivery in post)
        lowest = start + timedelta(days=1 + pre_days) if pre else start
        # Without deliveries after the order, the order may come on the invoice date itself only when it must.
        last = day - timedelta(days=1) if lowest < day else day
        highest = day - timedelta(days=1 + post_days) if post else last
        if lowest > highest:
            raise ScenarioError(f"the period from {start} leaves no room for the history before {day}")
        span = (highest - lowest).days
        offset = stream.randint(0, span) if post else stream.randint(span * 2 // 3, span)
        self.ordered_on = lowest + timedelta(days=offset)
        _sequence(stream, pre, start + timedelta(days=1), self.ordered_on - timedelta(days=1))
        _sequence(stream, post, self.ordered_on + timedelta(days=1), day - timedelta(days=1))
        after = post[-1].invoiced_on if post else self.ordered_on
        earliest = min(day, after + timedelta(days=1))
        self.received_on = earliest + timedelta(days=stream.randint(0, (day - earliest).days))

    def counted(self, deliveries: Sequence[_Delivery], day: date, excluded: _Delivery | None = None) -> int:
        """The units the table counts on day, as its text states it.

        Under the receipts rule: the receipts on the purchase-order lines other
        than excluded's (each delivery has a line of its own) up to and
        including day, returns netted, the compared order's delivery included;
        under the invoiced rule: the units of the invoices dated before day,
        net of the units returned before day against the order lines those
        invoices bill (coordinator ruling D60: the ledger's negative receipts;
        a return follows its delivery's invoice, so its line is billed by a
        counted invoice whenever the return is counted). Every history event
        lies in the period, so no count reaches back across its first day.
        """
        total = 0
        for delivery in deliveries:
            if delivery is excluded:
                continue
            if self.table.counting_rule == "received":
                total += delivery.quantity if delivery.received_on <= day else 0
                total -= delivery.returned if delivery.returned and delivery.returned_on <= day else 0
            elif delivery.invoiced_on < day:
                total += delivery.quantity
                total -= delivery.returned if delivery.returned and delivery.returned_on < day else 0
        if self.table.counting_rule == "received" and self.received_on <= day:
            total += self.shape.quantity
        return total

    def _issue(self, deliveries: Sequence[_Delivery]) -> list[tuple[date, int]]:
        """Each history order's issue date, in the period before its first delivery, and its price (the tier then)."""
        issued = []
        for index in range(self.shape.orders):
            first = min(delivery.received_on for delivery in deliveries if delivery.order == index)
            ordered_on = max(self.start, first - timedelta(days=self.stream.randint(*ORDER_LEAD_DAYS)))
            tier = tier_of(self.table, self.counted(deliveries, ordered_on) + 1)
            issued.append((ordered_on, self.table.tiers[tier - 1].unit_price_cents))
        return issued

    def _invoiced_price(self, deliveries: Sequence[_Delivery], delivery: _Delivery) -> int:
        """The tier price in force for a delivery's invoice on its date: its units lie in one tier by construction."""
        before = self.counted(deliveries, delivery.invoiced_on, delivery)
        tier = tier_of(self.table, before + 1)
        if tier_of(self.table, before + delivery.quantity) != tier:
            raise ScenarioError(f"a history invoice of {delivery.quantity} units after {before} spans a tier limit")
        return self.table.tiers[tier - 1].unit_price_cents

    def _post(self, deliveries: Sequence[_Delivery], issued: Sequence[tuple[date, int]]) -> list[str]:
        """The closed history orders, one line per delivery, with their receipts, invoices, returns and credit memos."""
        ctx, item = self.ctx, self.item
        numbers: list[str] = []
        for index, (ordered_on, price) in enumerate(issued):
            own = sorted((d for d in deliveries if d.order == index), key=lambda d: d.received_on)
            order = ctx.add_order([(item, delivery.quantity, price, True) for delivery in own], ordered_on, "closed")
            for delivery, line in zip(own, order.lines, strict=True):
                received = {line.po_line_id: delivery.quantity}
                # Every history line is closed for receiving; the delivered-in-full flag marks only a line that takes
                # no return (coordinator ruling D52 (i)).
                receipt = ctx.deliver(order, delivery.received_on, received, delivered_in_full=not delivery.returned)
                prices = {line.po_line_id: delivery.price}
                posted = ctx.post_invoice(order, receipt, delivery.invoiced_on, unit_prices=prices)
                if delivery.returned:
                    self._return(order, line.po_line_id, posted.invoice.vendor_invoice_number, delivery)
            numbers.append(order.order.po_number)
        return numbers

    def _return(self, order: PurchaseOrderRecord, line_id: str, invoice_number: str, delivery: _Delivery) -> None:
        """A return of part of a delivery after its invoice, and the vendor's credit memo at the invoiced price."""
        ctx = self.ctx
        ctx.return_goods(order, delivery.returned_on, {line_id: delivery.returned})
        ctx.world.vendor_side.add_credit_memo(
            ctx.vendor_code,
            ctx.credit_memo_number(),
            invoice_number,
            delivery.returned * delivery.price,
            "returned_goods",
            delivery.returned_on,
        )

    def _out_of_period(self) -> int:
        """In half the tasks, a closed order of the item delivered and invoiced before the period: it never counts.

        It is the only receipt of the item in its own period, so it stays in
        the first tier, which prices both its order and its invoice; its
        units are log-uniform over 50 to 2,000 inside that tier.
        """
        stream, ctx, table = self.stream, self.ctx, self.table
        ordered_on = self.start - timedelta(days=stream.randint(*OUT_OF_PERIOD_DAYS))
        if not stream.chance(1, 2) or ordered_on <= ctx.plan.agreement.effective_from:
            return 0
        received_on = ordered_on + timedelta(days=stream.randint(*OUT_OF_PERIOD_RECEIPT_DAYS))
        units = stream.log_uniform(
            OUT_OF_PERIOD_UNITS[0], min(OUT_OF_PERIOD_UNITS[1], table.tiers[1].from_quantity - 1)
        )
        order = ctx.add_order([(self.item, units, table.tiers[0].unit_price_cents, True)], ordered_on, "closed")
        receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: units}, delivered_in_full=True)
        ctx.post_invoice(order, receipt, received_on + timedelta(days=stream.randint(0, INVOICE_LAG_DAYS)))
        return units


def return_range(kept: int, room: int) -> tuple[int, int] | None:
    """The units a return may take from a delivery that keeps kept units, or None when it admits no return.

    The delivery receives kept plus the returned units, and the return takes
    5 to 30 percent of those delivered units: returned / (kept + returned)
    lies from 5 to 30 percent, so returned lies from kept / 19 to 3 kept / 7.
    It takes at least one unit and at most room (the units left below the
    next tier limit and below 2,000 in the delivery), so a delivery of fewer
    than 4 units (one that keeps fewer than 3) admits none.
    """
    low_share, high_share = RETURN_BASIS_POINTS
    low = max(1, -(-kept * low_share // (10_000 - low_share)))
    high = min(room, kept * high_share // (10_000 - high_share))
    return (low, high) if low <= high else None


def split(stream: Stream, total: int, count: int, largest: int) -> list[int]:
    """count parts of total, each from 1 to largest: independent log-uniform draws conditioned on their sum.

    The tier rules fix the units of a run between tier limits, so its
    deliveries take SPEC 5.1's draw (each log-uniform over 1 to largest,
    coordinator decision D22) conditioned on adding up to them: a split has
    probability proportional to the product of 1 / part over its parts. Two
    parts are drawn exactly at once (pair). More parts are drawn by exact
    rejection sampling with three proposals taken in turn; each is exact, so
    a kept split has that distribution whichever proposal gave it:

    - log-uniform parts (_remainder_try), with either of two exact tests:
      every part but two log-uniform over the feasible range, the last two
      the exact pair of what remains, kept with a probability proportional to
      that pair's total weight; quick when the parts can be small, or when
      two of them must share a large remainder;
    - uniform shortfall (_shortfall_try): a uniform split of the units that
      the parts lack below the range's top, kept with probability the least
      product any split can have over the drawn split's product; quick when
      the parts lie near the top.

    Only when SPLIT_DRAWS tries keep nothing (a run whose parts must lie well
    inside the range, neither small nor at its top) does D22's fallback
    apply: a sequential conditional draw (_sequential_parts).
    """
    if count == 0:
        return []
    if not count <= total <= count * largest:
        raise ScenarioError(f"{total} units do not split into {count} parts of at most {largest}")
    if count == 1:
        return [total]
    low, high = max(1, total - (count - 1) * largest), min(largest, total - (count - 1))
    if count == 2:
        return pair(stream, total, low, high)
    least = least_product(total, count, low, high)
    for attempt in range(SPLIT_DRAWS):
        turn = attempt % 3
        if turn < 2:
            parts = _remainder_try(stream, total, count, low, high, by_range=turn == 0)
        else:
            parts = _shortfall_try(stream, total, count, low, high, least)
        if parts is not None:
            return parts
    return _sequential_parts(stream, total, count, largest)


def pair(stream: Stream, total: int, low: int, high: int) -> list[int]:
    """Two parts of total from low to high each (low + high = total), probability proportional to 1 / (x (total - x)).

    1 / (x (total - x)) equals (1 / x + 1 / (total - x)) / total, and the range
    is symmetric, so the draw is an even mixture of a log-uniform first part
    and a log-uniform second part over the same range.
    """
    first = stream.log_uniform(low, high)
    if stream.chance(1, 2):
        first = total - first
    return [first, total - first]


def _remainder_try(stream: Stream, total: int, count: int, low: int, high: int, *, by_range: bool) -> list[int] | None:
    """One try of split's first proposal: count - 2 parts log-uniform over low to high, then the exact pair of the rest.

    The proposal weighs a split as the target does except for the pair's
    total weight, 2 H(first, last) / rest, where H(a, b) is the sum of 1 / y
    for y from a to b and first to last the pair's range. The split is kept
    with a probability proportional to H(first, last) / rest and at most 1,
    which one of two tests gives with integer draws only:

    - by_range: low H(first, last) / rest, the chance (last - first + 1) /
      rest times the chance low / y for y uniform over first to last;
    - otherwise: (H(first, last) / H(low, high)) (least / rest), the chance
      that a log-uniform draw over low to high lands in first to last times
      the chance least / rest, where least is the smallest rest that leaves a
      pair (better when the rest is always large).
    """
    parts: list[int] = []
    rest = total
    for left in range(count - 2, 0, -1):
        part = stream.log_uniform(low, high)
        rest -= part
        # The parts still to come and the pair need left + 1 parts of low to high: the try fails here already.
        if not (left + 1) * low <= rest <= (left + 1) * high:
            return None
        parts.append(part)
    first, last = max(low, rest - high), min(high, rest - low)
    if first > last:
        return None
    if by_range:
        if stream.randbelow(rest) >= last - first + 1 or stream.randbelow(stream.randint(first, last)) >= low:
            return None
    else:
        least = max(2 * low, total - (count - 2) * high)
        if not first <= stream.log_uniform(low, high) <= last or stream.randbelow(rest) >= least:
            return None
    return [*parts, *pair(stream, rest, first, last)]


def _shortfall_try(stream: Stream, total: int, count: int, low: int, high: int, least: int) -> list[int] | None:
    """One try of split's uniform proposal: a uniform split, kept with probability least / its product.

    Each part falls short of high by high - part units. The shortfalls are a
    uniform composition of count * high - total into count parts (stars and
    bars: count - 1 distinct bar positions, uniform), refused when one exceeds
    high - low. A uniform proposal weighs every split alike, so keeping a
    split with probability least / product, where least is the smallest
    product a split can have, leaves probability proportional to 1 / product.
    """
    slots = count * high - total + count - 1
    bars: set[int] = set()
    while len(bars) < count - 1:
        bars.add(stream.randbelow(slots))
    edges = [-1, *sorted(bars), slots]
    parts = [high - (upper - lower - 1) for lower, upper in itertools.pairwise(edges)]
    if min(parts) < low:
        return None
    if stream.randbelow(math.prod(parts)) >= least:
        return None
    return parts


def least_product(total: int, count: int, low: int, high: int) -> int:
    """The smallest product of count parts from low to high that add up to total.

    The product is Schur-concave, so the most uneven split has the least:
    as many parts at high as fit, one part between, the rest at low.
    """
    width = high - low
    if width == 0:
        return math.prod([low] * count)
    excess = total - count * low
    full = min(count, excess // width)
    if full == count:
        return math.prod([high] * count)
    return math.prod([*[high] * full, low + excess - full * width, *[low] * (count - full - 1)])


def _sequential_parts(stream: Stream, total: int, count: int, largest: int) -> list[int]:
    """split's fallback (D22): each part in turn log-uniform over what leaves a split of the rest, then shuffled."""
    parts: list[int] = []
    rest = total
    for left in range(count, 1, -1):
        part = stream.log_uniform(max(1, rest - (left - 1) * largest), min(largest, rest - (left - 1)))
        parts.append(part)
        rest -= part
    return stream.shuffled([*parts, rest])


# The class's checks of a finished world (invariants.CLASS_CHECKS) ---------------------------------------------------


def _mentions(text: str, phrase: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", text) is not None


def _check_unregistered(generated: "GeneratedWorld", code: str, item: CatalogItem, where: str) -> None:
    """No unregistered document of the vendor names the tier item by its item number.

    Neither a decoy's rows (decoy_items) nor the text of an unregistered
    document of the vendor names the item number. Coordinator ruling D21 (and
    D65 for stage I): the exclusion stays for item numbers only, so an
    unregistered near-duplicate of the item's tier section that names its
    line reference, its part number or a tier row is admitted (SPEC H4 asks
    decoys for at least 30 percent of gold sections); other vendors'
    documents are never read here (SPEC 6.4 Hard: other vendors hold
    near-duplicate tier tables).
    """
    plan = generated.world.plans[code]
    if item.item_number in decoy_items(plan):
        raise GenerationError(f"{where}: an unregistered document of {code} names the tier item {item.item_number}")
    for document in generated.corpus.documents:
        if generated.corpus.vendor_code_of(document.document_id) != code:
            continue
        if not generated.corpus.is_decoy(document.document_id):
            continue
        if _mentions(document.full_text, item.item_number):
            raise GenerationError(
                f"{where}: the unregistered {document.label} of {code} names the tier item {item.item_number} "
                "(SPEC 3.4.1; ruling D21)"
            )


def _check_history(generated: "GeneratedWorld", view: WorldView, case: "BuiltCase", where: str) -> None:
    """Every order and invoice of the tier item in the ledger carries the tier price in force on its date.

    An order other than the compared one: the tier of the count on its issue
    date plus one unit; a posted invoice line: the tier its units reach, the
    count read as the table's text states it, and every unit in that one tier.
    The receipts rule counts the receipts of the period up to and including
    the date on the vendor's other lines of the item, returns (negative
    receipts) netted; the invoiced rule counts the units of the invoices dated
    in the period before the date, net of the units returned in the period
    before the date against the order lines those invoices bill (coordinator
    ruling D60). Credit memos play no part in either count.
    """
    code = case.params.vendor_code
    number = str(case.scenario.parameters["item_number"])
    item = view.item_by_number(number)
    statement = generated.corpus.term_in_force(code, Term("tiers", number), case.scenario.dates.invoice_date)
    if item is None or statement is None or not isinstance(statement.value, TierTable):
        raise GenerationError(f"{where}: no tier table of item {number} governs on its invoice date")
    table, origin = statement.value, generated.world.plans[code].agreement.effective_from
    vendor_id = view.vendor(code).vendor_id
    receipts = [
        (receipt.received_on, received.po_line_id, received.quantity_received, receipt.receipt_kind)
        for receipt, received in view.all_receipt_lines()
        if view.order_of_line(received.po_line_id).vendor_id == vendor_id
        and view.line(received.po_line_id).item_id == item.item_id
    ]
    billed = [
        (invoice.invoice_date, line)
        for invoice in view.invoices(code)
        for line in view.invoice_lines(invoice.invoice_id)
        if line.item_id == item.item_id
    ]

    def count(day: date, excluded: str | None) -> int:
        start, _ = period_bounds(table.period, day, origin)
        if table.counting_rule == "received":
            return sum(units for on, line, units, _ in receipts if start <= on <= day and line != excluded)
        counted = [line for on, line in billed if start <= on < day]
        lines = {line.po_line_id for line in counted if line.po_line_id is not None}
        returned = sum(
            -units for on, line, units, kind in receipts if kind == "return" and line in lines and start <= on < day
        )
        return sum(line.quantity or 0 for line in counted) - returned

    for order in view.orders(code):
        if order.po_number == case.scenario.compared_po:
            continue
        for ordered in view.order_lines(order.po_id):
            if ordered.item_id != item.item_id:
                continue
            expected = table.tiers[tier_of(table, count(order.ordered_on, None) + 1) - 1].unit_price_cents
            if ordered.unit_price_cents != expected:
                raise GenerationError(
                    f"{where}: order {order.po_number} of the tier item carries {ordered.unit_price_cents} cents, the "
                    f"tier in force when it was issued is {expected} (SPEC 6.4)"
                )
    for invoice_date, line in billed:
        before, quantity = count(invoice_date, line.po_line_id), line.quantity or 0
        tier = tier_of(table, before + 1)
        if tier_of(table, before + quantity) != tier or line.unit_price_cents != table.tiers[tier - 1].unit_price_cents:
            raise GenerationError(
                f"{where}: a posted invoice of {invoice_date} bills {quantity} units of the tier item at "
                f"{line.unit_price_cents} cents after {before} counted, not the tier price in force (SPEC 3.4.1 code 5)"
            )


def _check_tier_prices(generated: "GeneratedWorld", code: str, number: str, where: str) -> None:
    """Every price that a registered tier table of the item states lies from 1.00 to 2,000.00 USD (ruling D55)."""
    low, high = UNIT_PRICE_CENTS
    for statement in generated.corpus.statements(code, Term("tiers", number)):
        if not isinstance(statement.value, TierTable):
            continue
        stated = [tier.unit_price_cents for tier in statement.value.tiers]
        if not low <= min(stated) <= max(stated) <= high:
            raise GenerationError(
                f"{where}: the tier table of item {number} states {stated} cents, outside 1.00 to 2,000.00 USD "
                "(SPEC 5.1; ruling D55)"
            )


def netted_returns(generated: "GeneratedWorld", view: WorldView, case: "BuiltCase") -> int:
    """The units of the ledger's returns that the tier item's invoiced count on the case's invoice date nets.

    Read from the ledger as the invoiced rule states it (coordinator ruling
    D60): the returns (negative receipts) of the vendor's order lines of the
    item dated in the table's period that holds the invoice date and before
    it, on an order line that an invoice of the item dated in that period and
    before the invoice date bills. 0 when no return is netted, and for a
    table that counts receipts.
    """
    code = case.params.vendor_code
    number = str(case.scenario.parameters["item_number"])
    day = case.scenario.dates.invoice_date
    item = view.item_by_number(number)
    statement = generated.corpus.term_in_force(code, Term("tiers", number), day)
    if item is None or statement is None or not isinstance(statement.value, TierTable):
        return 0
    table = statement.value
    if table.counting_rule != "invoiced":
        return 0
    start, _ = period_bounds(table.period, day, generated.world.plans[code].agreement.effective_from)
    billed = {
        line.po_line_id
        for invoice in view.invoices(code)
        if start <= invoice.invoice_date < day
        for line in view.invoice_lines(invoice.invoice_id)
        if line.item_id == item.item_id and line.po_line_id is not None
    }
    return sum(
        -received.quantity_received
        for receipt, received in view.all_receipt_lines()
        if receipt.receipt_kind == "return" and received.po_line_id in billed and start <= receipt.received_on < day
    )


def _check_netted_return(generated: "GeneratedWorld", view: WorldView) -> None:
    """Coordinator ruling D71: the task that carries the world's netted return nets one in its invoiced count.

    The task is the one carries_netted_return names (exactly one in every
    complete world, so every complete world holds an invoiced-rule C04 task
    whose history nets a ledger return). A complete world of a profile other
    than demo that holds no such task is refused as well; a demo world, or a
    world built without all classes, is checked only where it holds the task.
    """
    carriers = [
        built
        for built in generated.tasks
        if built.task.class_id == "C04" and carries_netted_return(built.task, generated.world.master_seed)
    ]
    if not carriers and generated.complete and generated.plan.profile != "demo":
        raise GenerationError("no C04 task of the complete world carries its netted return (ruling D71)")
    for built in carriers:
        if netted_returns(generated, view, built.case) <= 0:
            raise GenerationError(
                f"{built.task.task_id} ({built.task.variant}): the task that carries the world's netted return nets "
                "no ledger return in the invoiced count of its invoice date (ruling D71)"
            )


def check_tier_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """C04's checks of a finished world: decoys keep off each tier item, its tier prices lie in SPEC 5.1's range,
    its history follows its tier table, and the world's netted return is netted (D71)."""
    for built in generated.tasks:
        if built.task.class_id != "C04":
            continue
        where = f"{built.task.task_id} ({built.task.variant})"
        number = str(built.case.scenario.parameters["item_number"])
        profile = generated.world.profiles[built.task.vendor_code]
        item = next(entry for entry in profile.catalog if entry.item_number == number)
        _check_unregistered(generated, built.task.vendor_code, item, where)
        _check_tier_prices(generated, built.task.vendor_code, number, where)
        _check_history(generated, view, built.case, where)
    _check_netted_return(generated, view)


invariants.CLASS_CHECKS["C04"] = check_tier_tasks

CLASS = VolumeTier()
