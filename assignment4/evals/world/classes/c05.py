"""Class C05, superseding amendment (contract language) (test-set specification 6.5), every variant.

Code 4 of SPEC 3.4.1: a line's unit price, on the invoice or on the compared
order, is the price of a document superseded on the invoice date (3.4.3, P48)
or the price of an amendment that does not govern on that date (not
countersigned, or not yet effective).

Contract phase. The task restates one price schedule of its vendor by
registered amendments that each restate the whole schedule
(ScheduleReplacement); the registry chains them in date order, so the
schedule and every earlier amendment are superseded on a date on which a
later one governs. The schedule is the vendor's second product group's (the
variant needs a second group, so the vendor's other tasks keep the main
schedule). When no schedule of the vendor can be restated, because another
task holds one of its items, the task gives the vendor a schedule of its own:
it moves the free goods of the second group's schedule (or, failing that, up
to MAX_CARVED rows of another price schedule) into a new price schedule under
the next free letter, effective with the schedule it leaves; every item keeps
exactly one price row and its price. The task claims the vendor's tier table
(planner.TIER_TABLE) as well as its price document, so no tier table of
another task (C04, near miss N7) or of the background prices an item of the
vendor.

The restated schedule is line-referenced (coordinator decision D1; SPEC F2,
4.6 Construction): every version of it, the original and each restatement,
writes its rows by line reference only ("Line C-1: USD 110.82 per EA"), and
the master agreement's Section 4.2 alone names each item ("Schedule C refers
to item N, <description> (Supplier part number P), as line C-1."). The
section of the amendment that governs on the invoice date therefore names no
item and carries no search tag, the search for the item's price lands on
Section 4.2, and its typed pointer "Schedule C as amended" resolves through
the registry to the governing amendment, whose line the governing Section 4.2
ties to the item (F2): every task is multi-hop (SPEC 6.5, 4.6), with one
pointer and 2 rounds. Each restatement, by reference or in full, opens with a
section headed "Replacement of Schedule C" that carries no search tag
(coordinator decision D24); the governing one restates by reference, and the
others take either form. Each amendment changes the unit price of one line, the
task's item, and restates every other line unchanged, so no other item's
price moves. Every item of the restated schedule is reserved for the task, so
no other task or session bills an item that the task's amendments price: no
single-hop need of another case lies in a document that a pointer reaches
(SPEC 4.6, P42), and no other case bills an item that C05-b's later amendment
prices (SPEC 6.5, F8). When no item's price in force could carry the bottom
of the task's total band on its own, the task restates its item's original
schedule price inside the unit-price range of SPEC 5.1 (it owns the
schedule).

Variants and parameters (SPEC 6.0 and 6.5):

- the amendments that govern in turn: 1 to 3 in C05-a and C05-c, 1 to 2 in
  C05-b, exactly 2 in C05-d; each lowers the item's price by 3 to 30 percent;
  the governing one is effective 1 to 180 days before the invoice date, and 1
  to 3 days before it on a task the planner places near an effective date
  (task.near_effective_date, SPEC 5.1); the dates admit at least two
  consecutive invoice dates, the planned one among them, so that the records
  phase can always close the vendor's discount window (_amendment_dates);
- C05-a: the invoice and the order carry a superseded price (the one the
  governing amendment replaced, or an earlier one); the order was issued while
  that price was in force;
- C05-b: a later amendment, registered and countersigned, restates the
  governing one in full and raises the item's price by 3 to 30 percent from 1
  to 60 days after the invoice date; the invoice bills that later price and the
  order carries the price in force. The facet of the task (planner.VariantNeeds
  facets, one per task) places the later amendment on or before the case date
  in one of the two tasks and after it in the other;
- C05-c: the invoice carries the price in force; the order, issued while a
  superseded price was in force, carries that price;
- C05-d: a later registered decoy restates the second amendment in full with
  a price 3 to 30 percent below the price in force. By facet it is not
  countersigned in one task, and then takes effect after the second
  amendment and on or before the invoice date, so that only the missing
  countersignature keeps it from governing; and it is countersigned but not
  yet effective in the other, taking effect 1 to 60 days after the invoice
  date. The invoice bills the original schedule's price or the first
  amendment's, and the order, issued while that price was in force, carries
  it;
- an unregistered near-duplicate amendment in exactly 4 of the 10 tasks
  (P18): a draft (DraftAmendmentDecoy with a replacement) that restates the
  schedule in the governing amendment's words, heading included, with another
  price for the item, 3 to 30 percent below its price in force on the date
  the draft states, so that no amendment document but C05-b's later one
  raises a price (coordinator decision D37). The facets deal it to 2 of the 4
  C05-a tasks, 1 of the 2 C05-c tasks and the C05-d task whose decoy is not
  countersigned.

Records phase. One open purchase order orders every invoiced line, and one
delivery receives every billed quantity in full, so no receipt rule applies.
The other lines bill, at their price in force, items of the vendor's other
schedules whose only price is their schedule's (ctx.plain_items) and other
items of the restated schedule, which the task owns and whose price no
amendment changes; together they hold the planned line count, and a count
outside its bucket of SPEC 5.1 is refused (coordinator decision D16). The
task's line takes the position that the first draw of the task's stream
c05/position gives, uniform among the invoice's lines, drawn once the line
set is final and before the quantities, and never drawn again (coordinator
decision D63, anomalous_position). The world dates are the planned ones, or the date move of fewest days
(coordinator decision D51: TaskContext.dates, which takes them through
scenario.fewest_days) that keeps the task's contract relations (_admits on
the invoice date; in C05-b on or before the case date, a case date on or
after the later amendment's) and closes the vendor's discount window; no
other date of the module is moved. Every unit price the task's documents
and records state, its schedule's rows in every version, the drafts', the
invoice's and the order's, lies in the unit-price range of SPEC 5.1
(coordinator decision D55): the task restates only schedules whose rows lie
in it, every change keeps it, and the other lines bill items whose price in
force lies in it. Every item a C05 document prices is reserved for the task
before its draft is added (coordinator decision D56): no case of another
class bills such an item, so none bills a price that a C05 document states
off the price in force. Gold follows from the gold engine:
pay in part at the price in force (C05-a, C05-b, C05-d) or pay in full at the
invoice's price (C05-c, which needs a revision), code superseding_amendment,
clause the governing amendment's restated price section. check_world checks
the C05 tasks of a finished world once more (invariants.CLASS_CHECKS["C05"],
check_c05_tasks): no case of a C05-b vendor bills an item of the later
amendment on or after its effective date, and no price-raising amendment
governs a billed line of any case (SPEC 6.5, F8, 12.3 C-08); no case of
another class bills off its price in force a price that a C05 document of
its vendor states for the item (D56); C05-b's later amendment and C05-d's
decoys against the invoice date; the near-duplicate drafts' prices (D37);
every price the task's documents and records state (D55); and the 4
unregistered near-duplicate amendments of the class.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import partial
from typing import TYPE_CHECKING, ClassVar

from evals.world.canonical import JsonObject, JsonValue
from evals.world.constants import WorldCalendar
from evals.world.contracts import (
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    ItemPriceChange,
    PackSizeChange,
    Price,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    Term,
    TierRow,
    TierTable,
)
from evals.world.corpus import Corpus, TermStatement, masked_tokens, reaches_threshold
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.model import Section
from evals.world.planner import PRICE_DOCUMENT, TIER_TABLE, PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    ClassModule,
    ContractDraft,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
)
from evals.world.spec_tables import UNIT_PRICE_CENTS, VARIANT_TABLE, line_bucket
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltCase, BuiltTask, GeneratedWorld

# The price changes of SPEC 6.5, in basis points (the unit-price range of SPEC 5.1 is spec_tables.UNIT_PRICE_CENTS).
CHANGE_BASIS_POINTS = (300, 3_000)
GOVERNING_DAYS = (1, 180)
BOUNDARY_DAYS = (1, 3)
LATER_DAYS = (1, 60)
CASE_DATE_OFFSET_MAX = 20
# How far either side of the governing amendment's effective date a near-duplicate draft states its own.
NEAR_DUPLICATE_DAYS = 45
# The lowest price in force that every cut of 3 to 30 percent leaves in the unit-price range (a draft's price, D37).
DRAFT_FLOOR_CENTS = -(-UNIT_PRICE_CENTS[0] * 10_000 // (10_000 - CHANGE_BASIS_POINTS[1]))
# Days between two amendments that govern in turn, and how far back an order is placed in its price's period.
GAP_DAYS = (30, 150)
ORDER_WINDOW_DAYS = 120
AGREEMENT_MARGIN_DAYS = 30
ATTEMPTS = 40
# SPEC 6.5 and P18: the tasks that carry an unregistered near-duplicate amendment, of the class's 10.
NEAR_DUPLICATE_TASKS = 4
# A schedule the task gives its vendor takes at most this many rows from the vendor's main schedule.
MAX_CARVED = 4
# The letters a new schedule may take: the next free one after the contract's last (as C04 and C07 choose theirs).
LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
# The task stream whose first draw places the task's line among the invoice's lines (D63; contract 11.7, b7-fix).
POSITION_STREAM = "c05/position"

# Facets the planner deals one per task of a variant (planner.VariantNeeds.facets).
NEAR_DUPLICATE = "near_duplicate"
PLAIN = "plain"
ON_OR_BEFORE_CASE_DATE = "on_or_before_case_date"
AFTER_CASE_DATE = "after_case_date"
NOT_COUNTERSIGNED = "not_countersigned"
NOT_YET_EFFECTIVE = "not_yet_effective"

# Every variant may add 3 registered amendments, claims the vendor's price document and tier table, and plants one
# open purchase order on its vendor, the compared order (planner, SPEC 6.9; coordinator decision D11).
CLAIMS = frozenset({PRICE_DOCUMENT, TIER_TABLE})
VARIANT_NEEDS = {
    "C05-a": VariantNeeds(
        claims=CLAIMS,
        amendments=3,
        second_group=True,
        boundary=True,
        facets=(NEAR_DUPLICATE, PLAIN),
        open_orders=1,
    ),
    "C05-b": VariantNeeds(
        claims=CLAIMS,
        amendments=3,
        second_group=True,
        boundary=True,
        facets=(ON_OR_BEFORE_CASE_DATE, AFTER_CASE_DATE),
        open_orders=1,
    ),
    "C05-c": VariantNeeds(
        claims=CLAIMS,
        amendments=3,
        second_group=True,
        boundary=True,
        facets=(NEAR_DUPLICATE, PLAIN),
        open_orders=1,
    ),
    "C05-d": VariantNeeds(
        claims=CLAIMS,
        amendments=3,
        second_group=True,
        boundary=True,
        facets=(NOT_COUNTERSIGNED, NOT_YET_EFFECTIVE),
        open_orders=1,
    ),
}
# The facet a task takes when the plan dealt none (the demo plan deals no facets).
DEFAULT_FACETS = {"C05-a": PLAIN, "C05-b": ON_OR_BEFORE_CASE_DATE, "C05-c": PLAIN, "C05-d": NOT_COUNTERSIGNED}


class SupersedingAmendment(ClassModule):
    """C05: a line's price on the invoice or the order is superseded or not governing on the invoice date."""

    class_id = "C05"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        stream = draft.stream(task.task_id, "c05")
        facet = task.facet or DEFAULT_FACETS[task.variant]
        held = draft.world.reservations.get(draft.vendor_code, {})
        schedule = _restated_schedule(draft, task, held, stream)
        governing_count = _governing_count(task.variant, stream)
        carries_draft = facet in (NEAR_DUPLICATE, NOT_COUNTERSIGNED) or task.constraints.get(NEAR_DUPLICATE) is True
        found = _price_chain(stream, task, schedule, held, governing_count, carries_draft)
        if found is None:
            raise ScenarioError(f"{task.task_id}: no item of Schedule {schedule.letter} holds a {task.variant} chain")
        item, chain, extra_price = found
        if chain[0] != _price_of(schedule, item):
            schedule = replace(schedule, rows=_rows(schedule, item, chain[0]))
            draft.update(_with_schedule(draft.plan, schedule))
        dates = _amendment_dates(stream, task, draft.plan, schedule, governing_count, facet, draft.world.calendar)
        wording = stream.randbelow(2)
        # Coordinator ruling D67 (SPEC 6.5): the near-duplicate draft restates the schedule in the governing
        # amendment's words, and every C05 governing amendment is worded in one of two ways, so a task that carries
        # a draft takes the first wording and every other task the second: no draft then reads alike (names masked)
        # to the gold section of a task without one. The draw above is kept, so no later draw moves.
        wording = 0 if carries_draft else 1
        for index, (effective_from, price) in enumerate(zip(dates.governing, chain[1:], strict=True)):
            governing = index == governing_count - 1
            change = ScheduleReplacement(
                schedule.letter,
                _rows(schedule, item, price),
                by_reference=governing or stream.chance(1, 2),
                wording=wording if governing else None,
            )
            draft.add_amendment(effective_from, True, [change])
        countersigned = facet != NOT_COUNTERSIGNED
        if dates.later is not None and extra_price is not None:
            later = ScheduleReplacement(schedule.letter, _rows(schedule, item, extra_price), stream.chance(1, 2))
            draft.add_amendment(dates.later, countersigned, [later])
        # Every item of the restated schedule is the task's: no other task or session bills an item that the task's
        # amendments price (SPEC 4.6, P42; SPEC 6.5 and F8 for C05-b's later amendment; check_c05_tasks), nor one
        # that its draft prices (coordinator decision D56), so the reservation comes before the draft.
        draft.reserve(task.task_id, [row.item for row in schedule.rows if isinstance(row, PriceRow)])
        if carries_draft:
            prices = _Prices(schedule.effective_from, tuple(chain), dates, extra_price, countersigned)
            _add_near_duplicate(stream, draft, schedule, item, prices, wording, owner=task.task_id)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        facet = task.facet or DEFAULT_FACETS[task.variant]
        stream = ctx.stream("c05")
        chain = _read_chain(ctx.plan, task.variant)
        accept, earliest = _date_rules(chain, task, facet)
        dates = ctx.dates(accept=accept, earliest_case_date=earliest)
        day = dates.invoice_date
        governing = chain.amendments[chain.governing_count - 1]
        if ctx.price_in_force(chain.item, day) != chain.prices[chain.governing_count]:
            raise ScenarioError(f"Amendment {governing.number} does not set the price in force on {day}")
        superseded = _superseded_index(stream, task.variant, chain.governing_count)
        in_force = chain.prices[chain.governing_count]
        if task.variant == "C05-b":
            billed_price, order_price = chain.prices[-1], in_force
            ordered_on = governing.effective_from + timedelta(
                days=stream.randbelow((day - governing.effective_from).days)
            )
        else:
            stale = chain.prices[superseded]
            billed_price, order_price = (in_force, stale) if task.variant == "C05-c" else (stale, stale)
            ordered_on = _order_date(stream, chain.effective_dates, superseded)
        last = day - timedelta(days=1) if (day - ordered_on).days >= 2 else day
        received_on = ordered_on + timedelta(days=1 + stream.randbelow((last - ordered_on).days))
        items, prices, owned = _invoice_items(ctx, task, chain, day, billed_price)
        position = anomalous_position(ctx, len(items))
        items = [*items[1 : position + 1], chain.item, *items[position + 1 :]]
        quantities = ctx.quantities([prices[item.item_number] for item in items], name="c05/quantities")
        order_prices = [order_price if item == chain.item else prices[item.item_number] for item in items]
        order = ctx.add_order(
            [
                (item, quantity, price, False)
                for item, quantity, price in zip(items, quantities, order_prices, strict=True)
            ],
            ordered_on,
        )
        received = {line.po_line_id: line.quantity for line in order.lines}
        delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(
                ctx.goods_line(item, quantity, prices[item.item_number], deliveries=(delivery,))
                for item, quantity in zip(items, quantities, strict=True)
            ),
        )
        parameters = _parameters(chain, task, facet, dates, position, superseded, billed_price, order_price)
        parameters["order_date"] = ordered_on.isoformat()
        parameters["receipt_date"] = received_on.isoformat()
        parameters["restated_schedule_lines"] = sum(item in owned for item in items)
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# Contract phase ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Dates:
    """The effective dates of the amendments: those that govern in turn, and C05-b's later or C05-d's decoy."""

    governing: tuple[date, ...]
    later: date | None


@dataclass(frozen=True)
class _Prices:
    """The task item's registered prices by date: the schedule's, each governing amendment's, the extra one's.

    chain holds the schedule's price, then each governing amendment's, in
    the order of dates.governing; extra is C05-b's later price or C05-d's
    decoy price (None in C05-a and C05-c), countersigned or not.
    """

    schedule_from: date
    chain: tuple[int, ...]
    dates: _Dates
    extra: int | None
    countersigned: bool

    def on(self, day: date) -> int | None:
        """The item's price in force on a day (SPEC 3.4.3), or None before its schedule takes effect.

        The governing amendments are registered and countersigned, and each
        supersedes the one before; the extra amendment governs from its date
        only when it is countersigned (C05-b's later amendment, C05-d's decoy
        that is not yet effective on the invoice date).
        """
        if day < self.schedule_from:
            return None
        price = self.chain[0]
        for effective_from, changed in zip(self.dates.governing, self.chain[1:], strict=True):
            if effective_from <= day:
                price = changed
        later = self.dates.later
        if self.extra is not None and self.countersigned and later is not None and later <= day:
            price = self.extra
        return price

    @property
    def registered(self) -> tuple[int, ...]:
        """Every price a registered amendment or the schedule states for the item."""
        return (*self.chain, *(() if self.extra is None else (self.extra,)))


def _restated_schedule(
    draft: ContractDraft, task: PlannedTask, held: Mapping[str, str], stream: Stream
) -> SchedulePlan:
    """The price schedule the task restates, made line-referenced in the vendor's plan.

    It is a price schedule of goods price rows only, which no tier table,
    other task, registered amendment or restating draft touches; the schedule
    of the vendor's second product group comes first (the foundations price the
    main group and the service items in Schedule B). When the vendor has none,
    the task gives it a schedule of its own (_carved_schedule).
    """
    plan = draft.plan
    first = plan.price_schedules[0].letter
    candidates = [schedule for schedule in plan.price_schedules if _restatable(plan, schedule, task, held)]
    if candidates:
        chosen = min(candidates, key=lambda schedule: (schedule.letter == first, schedule.letter))
        lined = replace(chosen, line_referenced=True)
        draft.update(_with_schedule(plan, lined))
        return lined
    lined = replace(_carved_schedule(draft, task, held, stream), line_referenced=True)
    draft.update(_with_schedule(draft.plan, lined))
    return lined


def _restatable(plan: ContractPlan, schedule: SchedulePlan, task: PlannedTask, held: Mapping[str, str]) -> bool:
    """True when the task can restate the whole schedule: goods price rows only, touched by nothing else.

    Every row's price lies in the unit-price range of SPEC 5.1, since every
    amendment and draft of the task restates every row (coordinator decision
    D55).
    """
    rows = schedule.rows
    if schedule.line_referenced or schedule.further_products or not rows:
        return False
    if not all(
        isinstance(row, PriceRow) and not row.item.is_service and _within_range(row.unit_price_cents) for row in rows
    ):
        return False
    tiered, touched = _tiered(plan), _touched(plan)
    return not any(
        isinstance(row, PriceRow)
        and (
            row.item.item_number in tiered
            or row.item.item_number in touched
            or held.get(row.item.item_number, task.task_id) != task.task_id
        )
        for row in rows
    ) and schedule.letter not in _restated_letters(plan)


def _carved_schedule(draft: ContractDraft, task: PlannedTask, held: Mapping[str, str], stream: Stream) -> SchedulePlan:
    """A new price schedule of the vendor's free goods, moved out of one schedule; the plan is updated.

    The free goods are the goods rows that no tier table, other task or
    registered amendment touches and whose price lies in the unit-price range
    of SPEC 5.1 (D55, as _restatable). The second product group's schedule gives
    all of its free goods; the main schedule, which the vendor's other tasks
    need, gives at most MAX_CARVED of them, in a drawn order. The source keeps
    at least one row, and the new schedule, under the next free letter, takes
    effect with it, so every item keeps exactly one price row and its price.
    """
    plan = draft.plan
    tiered, touched, restated = _tiered(plan), _touched(plan), _restated_letters(plan)
    first = plan.price_schedules[0].letter
    for source in sorted(plan.price_schedules, key=lambda schedule: (schedule.letter == first, schedule.letter)):
        if source.line_referenced or source.further_products or source.letter in restated:
            continue
        free = [
            row
            for row in source.rows
            if isinstance(row, PriceRow)
            and not row.item.is_service
            and row.item.item_number not in tiered
            and row.item.item_number not in touched
            and held.get(row.item.item_number, task.task_id) == task.task_id
            and _within_range(row.unit_price_cents)
        ]
        if source.letter == first:
            free = stream.sample(free, min(len(free), MAX_CARVED))
        moved = [row for row in source.rows if row in free]
        kept = tuple(row for row in source.rows if row not in free)
        if not moved or not kept:
            continue
        taken = {schedule.letter for schedule in plan.schedules}
        letter = next((candidate for candidate in LETTERS if candidate > max(taken)), None)
        if letter is None:
            break
        carved = SchedulePlan(letter, source.effective_from, tuple(moved))
        schedules = (*(replace(source, rows=kept) if s.letter == source.letter else s for s in plan.schedules), carved)
        draft.update(replace(plan, schedules=schedules))
        return carved
    raise ScenarioError(
        f"{task.task_id}: {plan.party.vendor_code} has no free goods to give a schedule the task restates"
    )


def _with_schedule(plan: ContractPlan, schedule: SchedulePlan) -> ContractPlan:
    """The plan with one schedule replaced by another of the same letter."""
    return replace(plan, schedules=tuple(schedule if s.letter == schedule.letter else s for s in plan.schedules))


def _tiered(plan: ContractPlan) -> set[str]:
    """The item numbers that a tier table of the contract prices: the agreement's and the schedules' tables."""
    tables: list[TierTable] = list(plan.agreement.tier_tables)
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    return {item.item_number for table in tables for item in plan.covered_items(table)}


def _touched(plan: ContractPlan) -> set[str]:
    """The item numbers that a registered amendment's line or pack change names.

    A decoy that names items with other prices (a draft without a replacement,
    a price list) states no term and names no schedule, so it touches nothing
    the task restates; a draft that restates a schedule is in
    _restated_letters.
    """
    found = {
        row.item.item_number
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, ItemPriceChange)
        for row in change.rows
    }
    return found | {
        change.item.item_number
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, PackSizeChange)
    }


def _restated_letters(plan: ContractPlan) -> set[str]:
    """The letters of the schedules that an amendment or a draft decoy restates."""
    found = {
        change.schedule_letter
        for amendment in plan.amendments
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement)
    }
    return found | {
        decoy.replacement.schedule_letter
        for decoy in plan.decoys
        if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None
    }


def _governing_count(variant: str, stream: Stream) -> int:
    """How many amendments govern in turn: 1 to 3 (C05-a, C05-c), 1 to 2 (C05-b), exactly 2 (C05-d)."""
    if variant == "C05-d":
        return 2
    return stream.randint(1, 2 if variant == "C05-b" else 3)


def _changed(price: int, basis_points: int) -> int:
    """A price changed by a signed number of basis points, rounded half up to the cent."""
    return (price * (10_000 + basis_points) + 5_000) // 10_000


def _within(old: int, new: int) -> bool:
    """True when new differs from old by 3 to 30 percent and lies in the unit-price range of SPEC 5.1."""
    low, high = CHANGE_BASIS_POINTS
    change = abs(new - old)
    in_range = UNIT_PRICE_CENTS[0] <= new <= UNIT_PRICE_CENTS[1]
    return in_range and low * old <= 10_000 * change <= high * old


def _step(stream: Stream, price: int, *, up: bool, avoid: Sequence[int]) -> int | None:
    """A price 3 to 30 percent above (up) or below price, not among avoid; None when no draw fits."""
    for _ in range(ATTEMPTS):
        basis_points = stream.randint(*CHANGE_BASIS_POINTS)
        new = _changed(price, basis_points if up else -basis_points)
        if _within(price, new) and new not in avoid:
            return new
    return None


def _price_chain(
    stream: Stream, task: PlannedTask, schedule: SchedulePlan, held: Mapping[str, str], count: int, carries_draft: bool
) -> tuple[CatalogItem, list[int], int | None] | None:
    """The item, its prices from the schedule through each governing amendment, and C05-b's or C05-d's extra price.

    Every governing change lowers the price by 3 to 30 percent; C05-b's later
    amendment raises the price in force by 3 to 30 percent and C05-d's decoy
    lowers it by 3 to 30 percent. Every price lies in the unit-price range of
    SPEC 5.1, and the extra price differs from every price of the chain. An
    item whose price in force can carry the bottom of the task's total band
    alone (at most 2,000 units, SPEC 5.1) comes first, so the invoice reaches
    its band whatever else the vendor sells. A task that carries a
    near-duplicate draft (carries_draft) also needs every price that can be in
    force on the draft's stated date, the lowest being the last of the chain
    or C05-d's decoy, at DRAFT_FLOOR_CENTS or more, so that every cut of 3 to
    30 percent below it stays in the unit-price range (coordinator decision
    D37, _add_near_duplicate).
    """
    low = task.case.total_range[0]
    rows = [
        row
        for row in stream.shuffled([row for row in schedule.rows if isinstance(row, PriceRow)])
        if held.get(row.item.item_number, task.task_id) == task.task_id
    ]

    def fits(found: tuple[list[int], int | None] | None) -> bool:
        if found is None or found[0][-1] * MAX_QUANTITY < low:
            return False
        chain, extra = found
        return not carries_draft or min(chain[-1], chain[-1] if extra is None else extra) >= DRAFT_FLOOR_CENTS

    for row in rows:
        chain = (
            _chain_from(stream, task.variant, row.unit_price_cents, count)
            if _within_range(row.unit_price_cents)
            else None
        )
        if chain is not None and fits(chain):
            return row.item, *chain
    # No item's price in force can carry the band alone (or a draft's cut). The task owns the schedule (it reserves
    # every item), so it may restate its item's original price: a new one in the unit-price range, high enough.
    least = max(-(-low // MAX_QUANTITY), DRAFT_FLOOR_CENTS if carries_draft else 0)
    steps = count + (1 if carries_draft and task.variant == "C05-d" else 0)
    floor = max(UNIT_PRICE_CENTS[0], least * 10**steps // 7**steps + 1)
    for row in rows:
        for _ in range(ATTEMPTS):
            chain = _chain_from(stream, task.variant, stream.log_uniform(floor, UNIT_PRICE_CENTS[1]), count)
            if chain is not None and fits(chain):
                return row.item, *chain
    return None


def _chain_from(stream: Stream, variant: str, price: int, count: int) -> tuple[list[int], int | None] | None:
    """The item's prices from an original price through count lowering changes, and the extra price, or None."""
    for _ in range(ATTEMPTS):
        chain = [price]
        for _ in range(count):
            lowered = _step(stream, chain[-1], up=False, avoid=chain)
            if lowered is None:
                break
            chain.append(lowered)
        if len(chain) != count + 1:
            continue
        if variant not in ("C05-b", "C05-d"):
            return chain, None
        extra = _step(stream, chain[-1], up=variant == "C05-b", avoid=chain)
        if extra is not None:
            return chain, extra
    return None


def _within_range(price: int) -> bool:
    return UNIT_PRICE_CENTS[0] <= price <= UNIT_PRICE_CENTS[1]


def _price_of(schedule: SchedulePlan, item: CatalogItem) -> int:
    return next(row.unit_price_cents for row in schedule.rows if isinstance(row, PriceRow) and row.item == item)


def _rows(schedule: SchedulePlan, item: CatalogItem, price: int) -> tuple[ScheduleRow, ...]:
    """The schedule's rows restated, the item's row at price and every other row unchanged."""
    return tuple(
        replace(row, unit_price_cents=price) if isinstance(row, PriceRow) and row.item == item else row
        for row in schedule.rows
    )


def _amendment_dates(
    stream: Stream,
    task: PlannedTask,
    plan: ContractPlan,
    schedule: SchedulePlan,
    count: int,
    facet: str,
    calendar: WorldCalendar,
) -> _Dates:
    """The effective dates, relative to the planned invoice date (TaskContext.dates keeps it when it can).

    The governing amendment is effective 1 to 180 days before the invoice date
    (1 to 3 on a task near an effective date); the earlier ones 30 to 150 days
    apart, every one after the agreement and its schedule. C05-b's later
    amendment takes effect 1 to the planned case offset days after the invoice
    date (on or before the case date) or 21 to 60 days after it (after any case
    date). C05-d's decoy follows the second amendment: when it is not
    countersigned it takes effect from the day after the second amendment to
    the invoice date, so that it would govern on the invoice date but for the
    countersignature, and when it is not yet effective 1 to 60 days after the
    invoice date.

    The dates hold two consecutive invoice dates, the planned one and a
    neighbour inside the task window, that both meet the task's date rule
    (_admits). A date rule that admits a single date can leave the records
    phase no date on which the vendor's discount window is closed (every
    window lasts 7 to 20 days, and of two consecutive invoice dates at least
    one has a case date, 20 days on, whose payment run falls after it). A draw
    that admits fewer is drawn again, so the accepted draws are the draws
    conditioned on the rule; it changes only draws at an edge of the window
    (the planned invoice date the window's first or last day, or a later
    amendment's or a decoy's date at an end of its range). One plan admits no
    such pair at all: a C05-b task on or before the case date, planned on the
    first day of the task window with a case offset of 1, whose later
    amendment must take effect the day after the invoice date. Its first
    draw stands, which admits the planned date alone, as before.
    """
    invoice_date = task.case.invoice_date
    low, high = BOUNDARY_DAYS if task.near_effective_date else (BOUNDARY_DAYS[1] + 1, GOVERNING_DAYS[1])
    floor = max(plan.agreement.effective_from, schedule.effective_from) + timedelta(days=AGREEMENT_MARGIN_DAYS)
    countersigned = facet != NOT_COUNTERSIGNED
    neighbours = [
        day
        for day in (invoice_date - timedelta(days=1), invoice_date + timedelta(days=1))
        if calendar.tasks_start <= day <= calendar.tasks_end
    ]
    first: _Dates | None = None
    for _ in range(ATTEMPTS):
        governing = invoice_date - timedelta(days=stream.randint(low, high))
        gaps = [stream.randint(*GAP_DAYS) for _ in range(count - 1)]
        room = (governing - floor).days
        if room < count - 1 and first is None:
            raise ScenarioError(f"{task.task_id}: no room for {count} amendments after the agreement")
        if room < count - 1:
            continue
        if sum(gaps) > room:
            gaps = [max(1, room // max(1, count - 1))] * (count - 1)
        dates = [governing]
        for gap in reversed(gaps):
            dates.insert(0, dates[0] - timedelta(days=gap))
        later: date | None = None
        if task.variant == "C05-b":
            if facet == AFTER_CASE_DATE:
                offset = stream.randint(CASE_DATE_OFFSET_MAX + 1, LATER_DAYS[1])
            else:
                offset = stream.randint(LATER_DAYS[0], max(LATER_DAYS[0], task.case.case_offset))
            later = invoice_date + timedelta(days=offset)
        elif task.variant == "C05-d":
            if facet == NOT_YET_EFFECTIVE:
                later = invoice_date + timedelta(days=stream.randint(*LATER_DAYS))
            else:
                later = governing + timedelta(days=stream.randint(1, (invoice_date - governing).days))
        drawn = _Dates(tuple(dates), later)
        first = first or drawn
        extra = None if later is None else (later, countersigned)
        admits = partial(_admits, task.variant, facet, task.near_effective_date, governing, extra)
        if admits(invoice_date) and any(admits(day) for day in neighbours):
            return drawn
    assert first is not None
    return first


def _admits(
    variant: str, facet: str, near: bool, governing_from: date, extra: tuple[date, bool] | None, invoice_date: date
) -> bool:
    """True when an invoice date keeps the task's contract relations (SPEC 6.5 and 5.1), the one date rule of C05.

    The governing amendment takes effect 1 to 180 days before the invoice
    date (1 to 3 on a task near an effective date). extra is the effective
    date and countersignature of C05-b's later amendment or C05-d's decoy:
    the later amendment takes effect 1 to 60 days after the invoice date, by
    facet on or before any case date (at most 20 days after) or after every
    case date; C05-d's countersigned decoy takes effect after the invoice
    date, and the one that is not countersigned on or before it.
    """
    limit = BOUNDARY_DAYS[1] if near else GOVERNING_DAYS[1]
    if not GOVERNING_DAYS[0] <= (invoice_date - governing_from).days <= limit:
        return False
    if extra is None:
        return True
    effective_from, countersigned = extra
    ahead = (effective_from - invoice_date).days
    if variant == "C05-b":
        if not LATER_DAYS[0] <= ahead <= LATER_DAYS[1]:
            return False
        return ahead <= CASE_DATE_OFFSET_MAX if facet == ON_OR_BEFORE_CASE_DATE else ahead > CASE_DATE_OFFSET_MAX
    return ahead >= LATER_DAYS[0] if countersigned else ahead <= 0


def _add_near_duplicate(
    stream: Stream,
    draft: ContractDraft,
    schedule: SchedulePlan,
    item: CatalogItem,
    prices: _Prices,
    wording: int,
    *,
    owner: str,
) -> None:
    """An unregistered draft that restates the schedule in the governing amendment's words, with another price.

    Its stated effective date lies 45 days either side of the governing
    amendment's, on or after the schedule's own (so that a price of the item
    is in force on it), and it prices the item 3 to 30 percent below the
    item's price in force on that date, never at a price the schedule or a
    registered amendment states (coordinator decision D37: no amendment
    document, registered or not, raises a price, C05-b's later amendment
    aside). Every item it prices is reserved for the task (owner), so no
    case of another class bills a price the draft states (coordinator
    decision D56); ScenarioError otherwise.
    """
    held = draft.world.reservations.get(draft.vendor_code, {})
    loose = sorted(
        row.item.item_number
        for row in schedule.rows
        if isinstance(row, PriceRow) and held.get(row.item.item_number) != owner
    )
    if loose:
        raise ScenarioError(
            f"{owner}: the near-duplicate draft would price item {', '.join(loose)}, which is not reserved for the "
            "task (coordinator decision D56)"
        )
    governing_from = prices.dates.governing[-1]
    earliest = max(-NEAR_DUPLICATE_DAYS, (prices.schedule_from - governing_from).days)
    stated = governing_from + timedelta(days=stream.randint(earliest, NEAR_DUPLICATE_DAYS))
    in_force = prices.on(stated)
    price = None if in_force is None else _step(stream, in_force, up=False, avoid=prices.registered)
    if price is None:
        raise ScenarioError(
            f"no draft price of item {item.item_number} lies 3 to 30 percent below its price in force on {stated} "
            "and differs from its registered prices (D37)"
        )
    rows = _rows(schedule, item, price)
    price_rows = tuple(row for row in rows if isinstance(row, PriceRow))
    plan = draft.plan
    taken = [amendment.number for amendment in plan.amendments]
    taken += [decoy.number for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)]
    decoy = DraftAmendmentDecoy(
        number=max(taken, default=0) + 1,
        stated_effective_from=stated,
        rows=price_rows,
        marked_draft=stream.chance(1, 2),
        replacement=ScheduleReplacement(schedule.letter, rows, by_reference=True, wording=wording),
    )
    draft.add_decoy(decoy)


# Records phase ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Chain:
    """The task's contract as the records phase reads it back from the vendor's plan."""

    schedule: SchedulePlan
    item: CatalogItem
    amendments: tuple[AmendmentPlan, ...]
    prices: tuple[int, ...]
    governing_count: int

    @property
    def effective_dates(self) -> tuple[date, ...]:
        """The schedule's effective date, then each amendment's, in date order."""
        return (self.schedule.effective_from, *(amendment.effective_from for amendment in self.amendments))

    @property
    def extra(self) -> AmendmentPlan | None:
        """C05-b's later amendment or C05-d's registered decoy."""
        return self.amendments[-1] if len(self.amendments) > self.governing_count else None


def _read_chain(plan: ContractPlan, variant: str) -> _Chain:
    """The schedule the task restated, its item, the amendments in date order and the item's price in each."""
    restating = [amendment for amendment in plan.amendments if _replacement(plan, amendment) is not None]
    letters = {replacement.schedule_letter for amendment in restating if (replacement := _replacement(plan, amendment))}
    if len(letters) != 1:
        raise ScenarioError(f"{plan.party.vendor_code}: the task's amendments restate {len(letters)} price schedules")
    schedule = plan.schedule(letters.pop())
    if not schedule.line_referenced:
        raise ScenarioError(f"{plan.party.vendor_code}: the restated Schedule {schedule.letter} names its items")
    amendments = tuple(sorted(restating, key=lambda amendment: amendment.effective_from))
    base = {row.item: row.unit_price_cents for row in schedule.rows if isinstance(row, PriceRow)}
    changed: set[CatalogItem] = set()
    for amendment in amendments:
        replacement = _replacement(plan, amendment)
        assert replacement is not None
        changed |= {
            row.item for row in replacement.rows if isinstance(row, PriceRow) and row.unit_price_cents != base[row.item]
        }
    if len(changed) != 1:
        raise ScenarioError(f"{plan.party.vendor_code}: the task's amendments change {len(changed)} items' prices")
    item = changed.pop()
    prices = [base[item]]
    for amendment in amendments:
        replacement = _replacement(plan, amendment)
        assert replacement is not None
        prices.append(
            next(row.unit_price_cents for row in replacement.rows if isinstance(row, PriceRow) and row.item == item)
        )
    governing_count = len(amendments) - (1 if variant in ("C05-b", "C05-d") else 0)
    return _Chain(schedule, item, amendments, tuple(prices), governing_count)


def _replacement(plan: ContractPlan, amendment: AmendmentPlan) -> ScheduleReplacement | None:
    """The amendment's one restatement of a price schedule, or None."""
    found = [
        change
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement) and not plan.schedule(change.schedule_letter).is_terms_schedule
    ]
    return found[0] if len(found) == 1 else None


def _date_rules(chain: _Chain, task: PlannedTask, facet: str) -> tuple[Callable[[date], bool], date | None]:
    """The invoice dates that keep the contract relations, and the earliest case date (C05-b on or before)."""
    governing_from = chain.amendments[chain.governing_count - 1].effective_from
    extra = chain.extra
    stated = None if extra is None else (extra.effective_from, extra.countersigned)
    accept = partial(_admits, task.variant, facet, task.near_effective_date, governing_from, stated)
    earliest = extra.effective_from if extra is not None and facet == ON_OR_BEFORE_CASE_DATE else None
    return accept, earliest


def _invoice_items(
    ctx: TaskContext, task: PlannedTask, chain: _Chain, day: date, billed_price: int
) -> tuple[list[CatalogItem], dict[str, int], frozenset[CatalogItem]]:
    """The invoiced items, the task's item first, with the prices they bill, and the restated schedule's items.

    The other lines bill items of the vendor's other schedules whose only
    price is their schedule's and other items of the restated schedule (the
    task owns them, and their restated price is their original one), each at
    its price in force, which lies in the unit-price range of SPEC 5.1
    (coordinator decision D55). The planned line count is drawn first; a count outside
    the planned bucket of SPEC 5.1 is refused (coordinator decision D16).
    """
    owned = frozenset(row.item for row in chain.schedule.rows if isinstance(row, PriceRow))
    mine = [item for item in ctx.items() if item in owned and item != chain.item]
    plain = [item for item in ctx.plain_items(day) if item not in owned]
    prices = {item.item_number: ctx.price_in_force(item, day) for item in (*mine, *plain)}
    # D55: an item whose price in force lies outside the unit-price range of SPEC 5.1 is neither billed nor ordered.
    mine = [item for item in mine if _within_range(prices[item.item_number])]
    plain = [item for item in plain if _within_range(prices[item.item_number])]
    prices[chain.item.item_number] = billed_price
    planned = task.case.line_count
    low, high = line_bucket(planned)
    chosen = ctx.choose_items([chain.item, *plain, *mine], planned, prices, required=[chain.item], name="c05/items")
    if not low <= len(chosen) <= high:
        raise ScenarioError(
            f"the items of {ctx.vendor_code} hold {len(chosen)} lines in the band, outside the planned bucket "
            f"{low} to {high} (SPEC 5.1)"
        )
    return chosen, prices, owned


def anomalous_position(ctx: TaskContext, count: int) -> int:
    """The 0-based position of the task's line among the invoice's count lines (SPEC 5.1; coordinator decision D63).

    It is the first and only draw of the task's stream c05/position
    (contract 11.7), randbelow(count), so it is uniform among the lines. The
    module draws it once the line set is final and before the quantities;
    the line set does not depend on it, and no choice of items or quantities
    draws it again.
    """
    return ctx.stream(POSITION_STREAM).randbelow(count)


def _superseded_index(stream: Stream, variant: str, count: int) -> int:
    """The superseded price the invoice (C05-a, C05-d) or the order (C05-c) carries: its index in the chain.

    C05-d bills the original schedule's price or the first amendment's; C05-a
    and C05-c take the price the governing amendment replaced two times in
    three, and an earlier one otherwise.
    """
    if variant == "C05-d":
        return stream.randint(0, 1)
    if count == 1 or stream.randbelow(3) < 2:
        return count - 1
    return stream.randint(0, count - 2)


def _order_date(stream: Stream, effective: Sequence[date], index: int) -> date:
    """A day on which price index of the chain was in force, at most ORDER_WINDOW_DAYS before it was replaced."""
    start, end = effective[index], effective[index + 1] - timedelta(days=1)
    start = max(start, end - timedelta(days=ORDER_WINDOW_DAYS))
    return start + timedelta(days=stream.randbelow((end - start).days + 1))


def _parameters(
    chain: _Chain,
    task: PlannedTask,
    facet: str,
    dates: TaskDates,
    position: int,
    superseded: int,
    billed_price: int,
    order_price: int,
) -> JsonObject:
    """The drawn parameters of SPEC 6.5 that the task metadata records."""
    count = chain.governing_count
    governing = chain.amendments[count - 1]
    changes: list[JsonValue] = [
        (old - new) * 10_000 // old for old, new in zip(chain.prices[:count], chain.prices[1 : count + 1], strict=True)
    ]
    parameters: JsonObject = {
        "facet": facet,
        "schedule": chain.schedule.letter,
        "item_number": chain.item.item_number,
        "anomalous_line": position + 1,
        "amendments_in_turn": count,
        "price_chain_cents": list(chain.prices[: count + 1]),
        "change_basis_points": changes,
        "price_in_force_cents": chain.prices[count],
        "billed_price_cents": billed_price,
        "order_price_cents": order_price,
        "superseded_index": None if task.variant == "C05-b" else superseded,
        "governing_amendment": governing.number,
        "governing_days_before_invoice": (dates.invoice_date - governing.effective_from).days,
        "near_duplicate_amendment": facet in (NEAR_DUPLICATE, NOT_COUNTERSIGNED)
        or task.constraints.get(NEAR_DUPLICATE) is True,
    }
    extra = chain.extra
    if extra is not None:
        price = chain.prices[-1]
        parameters["extra_amendment"] = extra.number
        parameters["extra_price_cents"] = price
        parameters["extra_change_basis_points"] = abs(price - chain.prices[count]) * 10_000 // chain.prices[count]
        parameters["extra_days_after_invoice"] = (extra.effective_from - dates.invoice_date).days
        parameters["extra_countersigned"] = extra.countersigned
        parameters["extra_in_effect_by_case_date"] = extra.effective_from <= dates.case_date
    return parameters


# The check of a finished world (invariants.CLASS_CHECKS) -------------------------------------------------------


def near_duplicate_drafts(corpus: Corpus, vendor_code: str, section: Section) -> tuple[Section, ...]:
    """The sections of the vendor's unregistered amendments that near-duplicate a section (SPEC 6.5, P18).

    The measure is the stored A-6 rule's (corpus.masked_tokens and
    reaches_threshold, at 17 of 20); both sections are the vendor's own, so
    no name needs masking.
    """
    tokens = masked_tokens(f"{section.heading}\n{section.body}", frozenset())
    drafts = {
        document.document_id
        for document in corpus.documents
        if document.doc_kind == "amendment"
        and corpus.is_decoy(document.document_id)
        and corpus.vendor_code_of(document.document_id) == vendor_code
    }
    found = []
    for other in corpus.sections:
        if other.document_id in drafts:
            others = masked_tokens(f"{other.heading}\n{other.body}", frozenset())
            if reaches_threshold(len(tokens & others), len(tokens | others)):
                found.append(other)
    return tuple(found)


def check_c05_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """The C05 tasks of a finished world once more, for what the build of a single task does not show.

    - No case of a C05-b vendor bills an item that the task's later amendment
      prices with an invoice date on or after that amendment's effective date
      (SPEC 6.5 Parameters, F8; later_amendment_problem).
    - No price-raising amendment governs, on the invoice date, the price of a
      line that any task or session bills (SPEC 12.3 C-08, F8, 6.5;
      raising_amendment_problem).
    - C05-b's later amendment and C05-d's registered decoy keep their
      relations to the invoice date (SPEC 6.5: the decoy that is not
      countersigned takes effect on or before it, so only the
      countersignature keeps it from governing; the countersigned one is not
      yet effective).
    - Every near-duplicate draft of a C05 task prices the task's item 3 to 30
      percent below its price in force on the draft's stated effective date,
      and no other item above it (coordinator decision D37; _draft_problem).
    - Every unit price that a C05 task's documents (its schedule's rows in
      every version, registered or draft) and records (its invoice and its
      compared order) state lies in the unit-price range of SPEC 5.1
      (coordinator decision D55; price_range_problem).
    - No case of another class, task or session, bills an item off its price
      in force at a price that a C05 document of the same vendor states for
      that item (coordinator decision D56; neighbour_price_problem).
    - In a world that holds the 10 C05 tasks of a dev, sealed or rerun plan
      exactly 4 carry an unregistered near-duplicate amendment of their gold
      section (SPEC 6.5, P18).
    """
    problem = (
        later_amendment_problem(generated) or raising_amendment_problem(generated) or neighbour_price_problem(generated)
    )
    if problem is not None:
        raise GenerationError(problem)
    built = [task for task in generated.tasks if task.task.class_id == "C05"]
    carrying = 0
    for task in built:
        section = task.case.evaluation.needs[0].section
        problem = (
            _extra_problem(generated, task, section.document_id)
            or _draft_problem(generated, task)
            or price_range_problem(generated, view, task)
        )
        if problem is not None:
            raise GenerationError(f"{task.task.task_id} ({task.task.variant}): {problem}")
        carrying += bool(near_duplicate_drafts(generated.corpus, task.task.vendor_code, section))
    quota = sum(row.count for row in VARIANT_TABLE if row.class_id == "C05")
    if generated.plan.profile != "demo" and len(built) == quota and carrying != NEAR_DUPLICATE_TASKS:
        raise GenerationError(
            f"{carrying} of the {quota} C05 tasks carry an unregistered near-duplicate amendment; SPEC 6.5 asks for "
            f"{NEAR_DUPLICATE_TASKS}"
        )


def _extra_problem(generated: "GeneratedWorld", built: "BuiltTask", governing_id: str) -> str | None:
    """C05-b's later amendment and C05-d's registered decoy against the invoice date; None when they hold."""
    variant, day = built.task.variant, built.case.facts.invoice_date
    if variant not in ("C05-b", "C05-d"):
        return None
    corpus = generated.corpus
    successor = corpus.registry[governing_id].superseded_by
    if successor is None:
        return "the registry records no successor of the governing amendment"
    entry = corpus.registry[successor]
    ahead = (entry.effective_from - day).days
    if variant == "C05-b" and not (entry.countersigned and LATER_DAYS[0] <= ahead <= LATER_DAYS[1]):
        return "the later amendment is not countersigned and effective 1 to 60 days after the invoice date"
    if variant == "C05-d" and entry.countersigned and ahead < 1:
        return "the countersigned decoy is effective on the invoice date"
    if variant == "C05-d" and not entry.countersigned and ahead > 0:
        return "the decoy that is not countersigned is not yet effective on the invoice date"
    return None


def _draft_problem(generated: "GeneratedWorld", built: "BuiltTask") -> str | None:
    """A near-duplicate draft of the task that raises a price, or does not lower its item 3 to 30 percent (D37).

    The drafts are the unregistered restatements of the task's schedule in
    its vendor's plan; each price is compared with the item's price in force
    on the draft's stated effective date.
    """
    code, parameters = built.task.vendor_code, built.case.scenario.parameters
    corpus, plan = generated.corpus, generated.world.plans[code]
    for decoy in plan.decoys:
        if not isinstance(decoy, DraftAmendmentDecoy) or decoy.replacement is None:
            continue
        if decoy.replacement.schedule_letter != parameters["schedule"]:
            continue
        stated = decoy.stated_effective_from
        for row in decoy.rows:
            statement = corpus.term_in_force(code, Term("price", row.item.item_number), stated)
            if statement is None or not isinstance(statement.value, Price):
                return f"no price of item {row.item.item_number} is in force on {stated}, the date its draft states"
            in_force, price = statement.value.unit_price_cents, row.unit_price_cents
            if row.item.item_number == parameters["item_number"]:
                if not (price < in_force and _within(in_force, price)):
                    return (
                        f"a near-duplicate draft prices item {row.item.item_number} at {price} cents, not 3 to 30 "
                        f"percent below its price in force on {stated}, {in_force} cents (D37)"
                    )
            elif price > in_force:
                return f"a near-duplicate draft raises the price of item {row.item.item_number} (D37)"
    return None


def _c05_prices(plan: ContractPlan, letter: str) -> dict[str, set[int]]:
    """Item number -> every unit price that a C05 document of the vendor states for it.

    The documents are the restated schedule (letter) in every version: the
    schedule itself, each registered amendment that restates it and each
    unregistered draft that restates it (its rows and its replacement's).
    """
    rows: list[ScheduleRow] = list(plan.schedule(letter).rows)
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement) and change.schedule_letter == letter:
                rows += change.rows
    for decoy in plan.decoys:
        replacement = decoy.replacement if isinstance(decoy, DraftAmendmentDecoy) else None
        if replacement is not None and replacement.schedule_letter == letter:
            rows += [*decoy.rows, *replacement.rows]
    found: dict[str, set[int]] = {}
    for row in rows:
        if isinstance(row, PriceRow):
            found.setdefault(row.item.item_number, set()).add(row.unit_price_cents)
    return found


def price_range_problem(generated: "GeneratedWorld", view: WorldView, built: "BuiltTask") -> str | None:
    """A unit price of a C05 task's documents or records outside SPEC 5.1's range, or None (coordinator decision D55).

    The documents are the task's restated schedule in every version
    (_c05_prices); the records are the task's invoice lines and the lines of
    its compared order. Each price lies in 1.00 to 2,000.00 USD.
    """
    low, high = UNIT_PRICE_CENTS
    code, parameters = built.task.vendor_code, built.case.scenario.parameters
    stated = _c05_prices(generated.world.plans[code], str(parameters["schedule"]))
    for item_number, prices in sorted(stated.items()):
        outside = sorted(price for price in prices if not low <= price <= high)
        if outside:
            return (
                f"a document of the task states {outside[0]} cents for item {item_number}, outside {low} to {high} "
                "(D55)"
            )
    for line in built.case.facts.goods:
        if not low <= line.unit_price_cents <= high:
            return f"invoice line {line.line_no} states {line.unit_price_cents} cents, outside {low} to {high} (D55)"
    for order in view.orders_by_number(str(built.case.scenario.compared_po)):
        for po_line in view.order_lines(order.po_id):
            if not low <= po_line.unit_price_cents <= high:
                return (
                    f"order {order.po_number} line {po_line.line_no} states {po_line.unit_price_cents} cents, "
                    f"outside {low} to {high} (D55)"
                )
    return None


def _off_force(corpus: Corpus, vendor_code: str, item_number: str, day: date, unit_price: int) -> bool:
    """True when a billed unit price differs from the item's price in force on the day (any tier price counts)."""
    statement = _governing_price(corpus, vendor_code, item_number, day)
    if statement is None:
        return True
    steps = _price_steps(statement.value)
    return steps is None or unit_price not in {price for _, price in steps[1]}


def neighbour_price_problem(generated: "GeneratedWorld") -> str | None:
    """A case of another class that bills off its price in force a price a C05 document states, or None (D56).

    Coordinator decision D56: outside C05, no billed unit price that differs
    from the price in force equals a price that a document of the same vendor
    not governing on the invoice date states for that item. For each C05
    task, every price its documents state (_c05_prices) is compared with the
    goods lines of every case of its vendor that is not a C05 task, tasks and
    sessions; a price that governs on the invoice date is the price in force,
    so a line off it that equals a stated price bills a non-governing one.
    The reservation of every item of the restated schedule keeps such lines
    out by construction.
    """
    corpus = generated.corpus
    exempt = {built.case.label for built in generated.tasks if built.task.class_id == "C05"}
    cases = [case for case in _all_cases(generated) if case.label not in exempt]
    for built in generated.tasks:
        if built.task.class_id != "C05":
            continue
        code = built.task.vendor_code
        stated = _c05_prices(generated.world.plans[code], str(built.case.scenario.parameters["schedule"]))
        for case in cases:
            facts = case.facts
            if facts.vendor_code != code:
                continue
            for line in facts.goods:
                prices = stated.get(line.item_number, set())
                if line.unit_price_cents not in prices:
                    continue
                if _off_force(corpus, code, line.item_number, facts.invoice_date, line.unit_price_cents):
                    return (
                        f"{case.label} line {line.line_no} bills item {line.item_number} at {line.unit_price_cents} "
                        f"cents, off its price in force on {facts.invoice_date} and a price that a document of "
                        f"{built.task.task_id} (C05) states for it (coordinator decision D56)"
                    )
    return None


def _all_cases(generated: "GeneratedWorld") -> list["BuiltCase"]:
    """Every built invoice case: the tasks, then both sessions of each sequence."""
    return [
        *(built.case for built in generated.tasks),
        *(case for built in generated.sequences for case in built.sessions),
    ]


def _priced_items(corpus: Corpus, document_id: str) -> set[str]:
    """The items whose price (or tiers) a registered document states, by name or through a line reference."""
    return {
        term.item_number
        for section in corpus.sections
        if section.document_id == document_id
        for term in corpus.terms_of(section)
        if term.kind in ("price", "tiers")
    }


def later_amendment_problem(generated: "GeneratedWorld") -> str | None:
    """A case that bills an item C05-b's later amendment prices on or after its effective date, or None.

    SPEC 6.5 Parameters: no other task or session of a C05-b vendor bills an
    item that the later amendment prices with an invoice date on or after
    that amendment's effective date, so the raised price governs no line that
    the set bills (F8). The later amendment is the registry's successor of
    the amendment that governs the task's line; every case of the vendor is
    read, the C05-b task's own included (its invoice date precedes the later
    amendment's by 1 to 60 days, _extra_problem).
    """
    corpus, cases = generated.corpus, _all_cases(generated)
    for built in generated.tasks:
        if built.task.variant != "C05-b":
            continue
        later = corpus.registry[built.case.evaluation.needs[0].section.document_id].superseded_by
        if later is None:
            continue
        effective_from, priced = corpus.registry[later].effective_from, _priced_items(corpus, later)
        for case in cases:
            facts = case.facts
            if facts.vendor_code != built.task.vendor_code or facts.invoice_date < effective_from:
                continue
            billed = sorted({line.item_number for line in facts.goods if line.item_number in priced})
            if billed:
                return (
                    f"{case.label} bills item {', '.join(billed)} on {facts.invoice_date}, which the later amendment "
                    f"of {built.task.task_id} (C05-b) prices from {effective_from} (SPEC 6.5, F8)"
                )
    return None


def _price_steps(value: object) -> tuple[str, tuple[tuple[int, int], ...]] | None:
    """A flat price or a tier table as (unit, steps of (counted quantity from, unit price)); None for other terms."""
    if isinstance(value, Price):
        return value.uom, ((1, value.unit_price_cents),)
    if isinstance(value, TierTable):
        return value.uom, tuple((tier.from_quantity, tier.unit_price_cents) for tier in value.tiers)
    return None


def _price_at(steps: tuple[tuple[int, int], ...], quantity: int) -> int | None:
    """The unit price of the last step that starts at or below a counted quantity; None below the first step."""
    found = None
    for start, price in sorted(steps):
        if start <= quantity:
            found = price
    return found


def _above(new: object, old: object) -> bool:
    """True when a price (flat or tiers) is above another of the same unit at some counted quantity."""
    stated, replaced = _price_steps(new), _price_steps(old)
    if stated is None or replaced is None or stated[0] != replaced[0]:
        return False
    for start in sorted({start for start, _ in (*stated[1], *replaced[1])}):
        high, low = _price_at(stated[1], start), _price_at(replaced[1], start)
        if high is not None and low is not None and high > low:
            return True
    return False


def raised_price(corpus: Corpus, vendor_code: str, document_id: str) -> str | None:
    """A price the registered amendment raises, as text, or None when it raises none.

    Each price or tier table the amendment states is compared with the
    item's price text in force on the day before the amendment takes effect
    (registry), the price it changes; a price above it at some counted
    quantity, in the same unit, is a raise.
    """
    before = corpus.registry[document_id].effective_from - timedelta(days=1)
    for item_number in sorted(_priced_items(corpus, document_id)):
        for kind in ("price", "tiers"):
            for statement in corpus.statements(vendor_code, Term(kind, item_number)):
                if statement.document.document_id != document_id:
                    continue
                old = _governing_price(corpus, vendor_code, item_number, before)
                if old is not None and _above(statement.value, old.value):
                    return f"the price of item {item_number} above its price in force on {before}"
    return None


def _governing_price(corpus: Corpus, vendor_code: str, item_number: str, day: date) -> TermStatement | None:
    """The text that governs an item's price on a day: its tier table, else its flat price; None when none does."""
    return corpus.term_in_force(vendor_code, Term("tiers", item_number), day) or corpus.term_in_force(
        vendor_code, Term("price", item_number), day
    )


def raising_amendment_problem(generated: "GeneratedWorld") -> str | None:
    """A billed line whose price a price-raising amendment governs on the invoice date, or None.

    SPEC 12.3 C-08 (second clause), F8 and 6.5: no price-raising amendment
    governs, on its invoice date, the price of a line that a task or session
    bills. A price-raising amendment is a registered amendment that raises
    the price of any item (raised_price), C05-b's later amendment the only
    one the generator writes; every billed line of every case is read.
    """
    corpus = generated.corpus
    raising: dict[str, str | None] = {}
    for case in _all_cases(generated):
        facts = case.facts
        for line in facts.goods:
            statement = _governing_price(corpus, facts.vendor_code, line.item_number, facts.invoice_date)
            if statement is None or statement.document.doc_kind != "amendment":
                continue
            document_id = statement.document.document_id
            if document_id not in raising:
                raising[document_id] = raised_price(corpus, facts.vendor_code, document_id)
            raised = raising[document_id]
            if raised is not None:
                return (
                    f"{case.label} line {line.line_no}: {facts.vendor_code} {statement.document.label} governs the "
                    f"price of item {line.item_number} on {facts.invoice_date} and raises {raised} (SPEC 12.3 C-08, "
                    "F8, 6.5)"
                )
    return None


CLASS = SupersedingAmendment()
CLASS_CHECKS["C05"] = check_c05_tasks
