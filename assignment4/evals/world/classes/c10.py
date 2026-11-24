"""Class C10, unit-of-measure mismatch (contract language) (test-set specification 6.10), every variant.

Code 3 of SPEC 3.4.1: one line bills in a unit other than the unit of the
compared purchase order's line for that item. The line is reconciled through
a factor from one of the sources of SPEC 3.4.2, or held without one. The
module plants one open purchase order of the vendor that orders every
invoiced item in its base unit at the price in force, and one delivery that
receives every ordered quantity; the invoice cites the order, bills the
anomalous line in a pack unit at the factor times the order's unit price
(SPEC 6.10: the price per billed unit equals the factor times the PO unit
price exactly), for as many packs as the receipt holds after conversion, and
bills every other line in its base unit at the price in force. Every line
names the delivery, so the vendor's shipment of it records the invoice
(vendor.shipments.invoice_number), as the vendor channel finds it (SPEC 10,
A5 and B5). The order is the only open purchase order the task plants
(VariantNeeds.open_orders, coordinator decision D11), and the invoice bills
as many lines as the plan dealt the task, a count inside its bucket of SPEC
5.1, or the task is refused (c08.check_line_count, coordinator decision D16).

The item. In the contract phase each task reserves one goods item that no
tier table and no amendment of the plan prices (ContractDraft.reserve), so no
ledger conversion row, no background order and no other task uses it; no task
writes a trusted fact for it, and no invoice states a factor (SPEC 3.4.2,
6.10). Its description holds no count and no container word (PACK_WORDS),
which next to a pack unit would read as a factor. Every variant claims its
vendor's price document and tier table (planner.PRICE_DOCUMENT,
planner.TIER_TABLE), so no other task restates the vendor's schedules or
places a tier table that would move the item's price section. The unit pair
is each/case, each/box, each/pack, kg/bag or m/roll: over the class's tasks
in task-id order each task takes the pair its item's unit allows that the
class has used least, so the class holds at least 3 pairs where its vendors'
items allow them. The factor (2 to 144) is a pack size of that unit for
which the price per pack stays from 1.00 to 2,000.00 USD, the unit-price
range of SPEC 5.1 that binds every billed line (coordinator decision D20),
and a line of at most 2,000 packs can reach the task's total band.

Quantities. The invoice lines carry SPEC 5.1's quantity draw
(TaskContext.quantities, coordinator decision D22): each line's quantity
log-uniform from 1 to 2,000, conditioned on the invoice total landing in the
case's band. The pack line's quantity is its count of packs, the quantity the
invoice bills at the price per pack, so its bounds are 1 to 2,000 packs like
every other line's. The compared order line orders the billed packs times the
factor in the item's base unit, and the receipt holds as many base units, so
the line converts exactly; that order quantity can exceed 2,000 units, as
SPEC 5.1's quantity row binds invoice lines (coordinator decision D23).

Purchase history. On about half the tasks the item also has base-unit
purchase history: one closed order of the vendor in the history year, before
the task window, that orders the item in its base unit and is received in
full, invoiced at its price and paid. None of it is a factor source (SPEC
3.4.2: the records of an order other than the compared order state no pack
here and count for nothing, and the ledger holds no conversion row), so
whether the item has history says nothing about the class. A vendor that
holds the bank-account claim (the vendor of a C11 task or of near miss N6,
WorldBuild.claims) gets none, so no earlier invoice of it is paid where
those tasks do not expect one.

Variants (SPEC 6.0 and 6.10):

- C10-a: the factor is stated on the item's row of its governing price
  schedule, inside the item's price section (source 1; P54), single-hop;
- C10-b: the item and 1 to 3 sibling items, which the task reserves too
  (rows that already state a pack first, then rows of the item's own
  schedule, so the sequences keep the plain rows they bill in a pack unit),
  move from their schedules to a price schedule of their own, a
  line-referenced one (SchedulePlan.line_referenced, coordinator decision
  D1): the master agreement's Section 4.2 alone names its items ("Schedule D
  refers to item N, <description> (Supplier part number P), as line D-1."),
  every version of the schedule writes its rows by line reference ("Line
  D-1: USD 7.33 per EA; one PK holds 10 EA") and carries no search tag. The
  rows come in a drawn order, so the item's line is any of them. A
  registered, countersigned amendment restates the schedule, by reference or
  line by line in full, keeping every price; the siblings keep the packs they
  were drawn with, and the item's restated line states its factor, so the
  item's price section is the amendment's and is reached from Section 4.2's
  pointer "Schedule D as amended" (source 1, multi-hop, one pointer, 2
  rounds; SPEC 4.6, Construction, and F2). The superseded schedule states the
  item's earlier pack size, another factor of the same pack unit, which does
  not govern on the invoice date (SPEC 3.4.2). The amendment takes effect 0
  to 3 days before the planned invoice date when the planner flags the task
  near an effective date (SPEC 5.1), and the invoice date then stays 0 to 3
  days after it (dates_within, the move of fewest days of coordinator
  decision D51); else 20 to 150 days before it, beyond any move of the
  dates;
- C10-c: no contract text states the factor; the vendor's shipment record
  of the delivery, a shipment of the compared order, states the line in the
  pack unit with its units per pack (source 2), and the receipt counts the
  order line's unit;
- C10-d: no source establishes the factor: no contract text, no pack on a
  shipment of the compared order, no ledger conversion row; the gold is hold.

Other factors (SPEC 6.10, Hard: "other items of the same vendor carry other
factors"; coordinator decisions D42 and D57). At least two other goods items
of the vendor carry a pack factor other than the task's in contract text
that governs on the invoice date. Rows of other items of the item's schedule
(in C10-b, of its line-referenced schedule) that already state another
factor count first; while fewer than two do, one more row takes a pack: a
row that states no pack gets one, in the task's pack unit where its base
unit allows it, or, when every row that can take one already states a pack
at the task's factor (a C10-b sibling drawn with its pack), one of them
keeps its pack unit and takes another factor. Then, where the schedule has
too few such rows (a C10-b schedule of one sibling), the vendor's other
price schedules serve, rows of a product group in which the task holds an
item first, whose packs no sequence removes. A row takes a pack only when no
task holds its item and no tier table or amendment names it, so its pack
governs on every date of the task window. A new factor is never the task's
and, where its pack unit allows, none that another counted item carries.
The metadata records the counted items (other_factor_items; the first also
as sibling_pack_item).
Gold follows from the gold engine: code unit_of_measure, clause the item's
price section; pay in full after conversion in C10-a to C10-c, hold in
C10-d; needs revision in every variant, vendor records in C10-c only.
check_world checks every C10 task of a finished world once more
(invariants.CLASS_CHECKS["C10"], check_c10_tasks): the unit pair, the pack
line's description, the price, the factor's source, two other items' other
factors on the invoice date (the recorded ones among them) and, over the
class, at least 3 unit pairs.
"""

import re
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world import vocab
from evals.world.canonical import JsonObject
from evals.world.classes.c08 import check_line_count
from evals.world.contracts import (
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    Term,
    TierRow,
    TierTable,
)
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord, ReceivedLine
from evals.world.planner import BANK_ACCOUNT, PRICE_DOCUMENT, TIER_TABLE, PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    MAX_QUANTITY,
    ClassModule,
    ContractDraft,
    DateParameters,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
    WorldBuild,
    fewest_days,
    window_on_run,
)
from evals.world.spec_tables import BOUNDARY_DAYS, TASKS_PER_CLASS, UNIT_PRICE_CENTS
from evals.world.vendor_side import ShippedLine
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltTask, GeneratedWorld

CLAIMS = frozenset({PRICE_DOCUMENT, TIER_TABLE})
# Each C10 task plants one open purchase order on its vendor, the compared order (planner, SPEC 6.9; D11); the order
# of its item's purchase history is closed.
VARIANT_NEEDS = {
    "C10-a": VariantNeeds(claims=CLAIMS, open_orders=1),
    "C10-b": VariantNeeds(claims=CLAIMS, amendments=1, second_group=True, boundary=True, open_orders=1),
    "C10-c": VariantNeeds(claims=CLAIMS, open_orders=1),
    "C10-d": VariantNeeds(claims=CLAIMS, open_orders=1),
}
# Pack sizes per pack unit, each from 2 to 144 base units (SPEC 6.10).
PACK_FACTORS: Mapping[str, tuple[int, ...]] = {
    "CS": (6, 8, 10, 12, 16, 20, 24, 30, 36, 40, 48, 60, 72, 96, 120, 144),
    "BX": (5, 10, 12, 20, 25, 50, 100, 144),
    "PK": (2, 3, 4, 5, 6, 8, 10, 12),
    "BG": (5, 10, 15, 20, 25, 40, 50),
    "RL": (10, 20, 25, 30, 50, 100),
}
MIN_FACTOR, MAX_FACTOR = 2, 144
# The class holds at least this many unit pairs (SPEC 6.10).
MIN_UNIT_PAIRS = 3
# Words that read as a pack factor next to a pack unit: a count, a pack unit, a container, each also in its plural
# (names.py keeps them out of every item description; SPEC 3.4.2: no invoice states a factor).
_PACK_WORD_LIST = (
    *("count", "ct", "pc", "piece", "dozen", "pair", "set", "kit", "ply"),
    *("bg", "bx", "cs", "pk", "rl"),
    *("bag", "sack", "box", "case", "carton", "crate", "pack", "packet", "package", "bundle", "pallet", "bale"),
    *("roll", "reel", "spool", "coil", "tube", "bottle", "vial", "jar", "can", "tin", "tub", "jug", "drum", "pail"),
    *("bucket", "barrel", "keg", "canister", "cylinder", "cartridge", "sachet", "pouch", "sleeve", "tray"),
    *("container", "refill"),
)
PACK_WORDS = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(_PACK_WORD_LIST) + r")(?:e?s)?(?![A-Za-z0-9])", re.IGNORECASE)
# Letters for the C10-b items' own schedule: after B and C, leaving P free for a payment-terms schedule.
SCHEDULE_LETTERS = "DEFGHJKLMNQRSTUVWXYZ"
# How many sibling items share the C10-b item's line-referenced schedule (coordinator decision D1).
SIBLING_ROWS = (1, 3)
# How many other goods items of a C10 task's vendor carry a pack factor other than the task's, in contract text that
# governs on the invoice date (SPEC 6.10 Hard, "other items ... carry other factors"; coordinator decision D57).
OTHER_FACTOR_ITEMS = 2
# Days the C10-b amendment takes effect before the planned invoice date when the task is not near the boundary:
# more than the 15 days by which TaskContext.dates may move the invoice date, plus the 3 days of the boundary.
EFFECTIVE_BEFORE_DAYS = (20, 150)
# Base-unit purchase history of the item: on how many tasks in how many, the ordered units, and the days of the
# order (in the history year, as late as the background's closed orders), its receipt and its invoice.
HISTORY_CHANCE = (1, 2)
HISTORY_UNITS = (5, 400)
HISTORY_LAST_ORDER_BEFORE_END_DAYS = 150
HISTORY_RECEIPT_DAYS = (5, 20)
HISTORY_INVOICE_DAYS = (0, 3)
FACTOR_SOURCES = {
    "C10-a": "price_schedule",
    "C10-b": "restated_schedule",
    "C10-c": "vendor_records",
    "C10-d": None,
}
# The source kind of the gold engine (gold.FactorSource) that establishes each variant's factor.
ENGINE_SOURCES = {"C10-a": "contract", "C10-b": "contract", "C10-c": "vendor_records", "C10-d": None}


@dataclass(frozen=True)
class _Option:
    """An item the task can reserve, a unit pair its base unit allows and the pack sizes that fit its price."""

    item: CatalogItem
    pair: tuple[str, str]
    factors: tuple[int, ...]


@dataclass(frozen=True)
class _Choice:
    """What a task's contract phase decided, for its records phase.

    carriers are the other goods items that carry a pack factor other than
    the task's in contract text (coordinator decisions D42 and D57), as the
    contract phase found or set them. siblings and by_reference concern C10-b
    only: the item numbers that share the item's line-referenced schedule,
    and whether the amendment restates it by reference or line by line in
    full.
    """

    item: CatalogItem
    pack: PackSize
    schedule_letter: str
    carriers: tuple[str, ...]
    superseded_factor: int | None = None
    effective_from: date | None = None
    siblings: tuple[str, ...] = ()
    by_reference: bool | None = None

    @property
    def pair(self) -> tuple[str, str]:
        return (self.item.base_uom, self.pack.pack_uom)


class UnitOfMeasure(ClassModule):
    """C10: one line bills in a pack unit, its order line in the item's base unit."""

    class_id = "C10"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def __init__(self) -> None:
        self._world: WorldBuild | None = None
        self._choices: dict[str, _Choice] = {}

    def _choices_of(self, world: WorldBuild) -> dict[str, _Choice]:
        """The choices made so far for the world being built; a new world starts with none.

        The build runs the contract phases, then the records phases, of the
        class's tasks in task-id order, so the choices are a function of the
        plan and the seed.
        """
        if world is not self._world:
            self._world, self._choices = world, {}
        return self._choices

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        """Reserve the item, choose its unit pair and factor, and state the factor where the variant puts it."""
        choices = self._choices_of(draft.world)
        stream = draft.stream(task.task_id, "c10")
        options = _options(draft.plan, draft.world.reservations.get(draft.vendor_code, {}), task)
        if not options:
            raise ScenarioError(f"no goods item of {draft.vendor_code} is free for the C10 task {task.task_id}")
        used = Counter(choice.pair for choice in choices.values())
        fewest = min(used[option.pair] for option in options)
        pair = stream.choice(sorted({option.pair for option in options if used[option.pair] == fewest}))
        option = stream.choice([option for option in options if option.pair == pair])
        pack = PackSize(pair[1], stream.choice(option.factors))
        draft.reserve(task.task_id, [option.item])
        held = draft.world.reservations.get(draft.vendor_code, {})
        if task.variant == "C10-b":
            choices[task.task_id] = _restate(draft, task, option.item, pack, held, stream)
        else:
            choices[task.task_id] = _state_on_row(draft, task, option.item, pack, held, stream, task.variant == "C10-a")

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        choice = self._choices_of(ctx.world).get(task.task_id)
        if choice is None:
            raise ScenarioError(f"the contract phase of the C10 task {task.task_id} did not run in this world")
        if choice.effective_from is not None and task.near_effective_date:
            boundary = choice.effective_from + timedelta(days=BOUNDARY_DAYS)
            dates = dates_within(ctx, choice.effective_from, boundary)
        else:
            dates = ctx.dates()
        day = dates.invoice_date
        _check_sources(ctx, task.variant, choice, day)
        item, pack = choice.item, choice.pack
        price = ctx.price_in_force(item, day)
        per_pack = pack.units * price
        stream = ctx.stream("c10")
        others = [candidate for candidate in ctx.flat_items(day) if candidate != item]
        prices = {candidate.item_number: ctx.price_in_force(candidate, day) for candidate in others}
        prices[item.item_number] = per_pack
        chosen = ctx.choose_items(
            others, task.case.line_count, prices, required=[item], maximum={item.item_number: MAX_QUANTITY}
        )
        check_line_count(task, len(chosen))
        history = purchase_history(ctx, item, ctx.stream("c10/history"))
        position = stream.randbelow(len(chosen))
        items = [*chosen[1 : position + 1], item, *chosen[position + 1 :]]
        # SPEC 5.1's draw (D22): every line from 1 to 2,000, the pack line in packs; its order line orders the packs
        # times the factor in base units, which may exceed 2,000 (D23).
        quantities = ctx.quantities([prices[line_item.item_number] for line_item in items])
        received_on = day - timedelta(days=1 + stream.randbelow(15))
        ordered_on = received_on - timedelta(days=stream.randint(5, 30))
        order = ctx.add_order(
            [
                (
                    line_item,
                    quantity * pack.units if index == position else quantity,
                    price if index == position else prices[line_item.item_number],
                    False,
                )
                for index, (line_item, quantity) in enumerate(zip(items, quantities, strict=True))
            ],
            ordered_on,
        )
        received = {line.po_line_id: line.quantity for line in order.lines}
        packed = order.lines[position]
        if task.variant == "C10-c":
            receipt = deliver_in_packs(ctx, order, received_on, received, {packed.po_line_id: pack})
        else:
            receipt = ctx.deliver(order, received_on, received, delivered_in_full=True)
        note = receipt.receipt.delivery_note_number
        lines = tuple(
            ctx.goods_line(line_item, quantity, per_pack, deliveries=(receipt,), uom=pack.pack_uom)
            if index == position
            else ctx.goods_line(line_item, quantity, prices[line_item.item_number], deliveries=(receipt,))
            for index, (line_item, quantity) in enumerate(zip(items, quantities, strict=True))
        )
        parameters: JsonObject = {
            "anomalous_line": position + 1,
            "item_number": item.item_number,
            "po_uom": item.base_uom,
            "billed_uom": pack.pack_uom,
            "factor": pack.units,
            "billed_packs": quantities[position],
            "ordered_units": packed.quantity,
            "po_unit_price_cents": price,
            "billed_unit_price_cents": per_pack,
            "factor_source": FACTOR_SOURCES[task.variant],
            "schedule_letter": choice.schedule_letter,
            "sibling_pack_item": choice.carriers[0] if choice.carriers else None,
            "other_factor_items": list(choice.carriers),
            "superseded_factor": choice.superseded_factor,
            "amendment_effective_from": None if choice.effective_from is None else choice.effective_from.isoformat(),
            "restated_with": list(choice.siblings),
            "restated_by_reference": choice.by_reference,
            "base_unit_history": history,
        }
        evidence: tuple[JsonObject, ...] = ()
        if task.variant == "C10-c":
            answer: JsonObject = {
                "kind": "units_per_pack",
                "case_line": position + 1,
                "item_number": item.item_number,
                "uom": pack.pack_uom,
                "expected_answer": pack.units,
                "delivery_note_number": note,
            }
            evidence = (answer,)
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=lines,
        )
        return TaskScenario(
            invoice=invoice,
            dates=dates,
            compared_po=order.order.po_number,
            parameters=parameters,
            vendor_evidence=evidence,
        )


# Contract phase ---------------------------------------------------------------------------------


def _options(plan: ContractPlan, held: Mapping[str, str], task: PlannedTask) -> list[_Option]:
    """The goods items the task may reserve, with each unit pair and the pack sizes that fit the item's price.

    An item qualifies when no other task reserved it, no tier table or
    amendment of the plan prices it and its description holds no word that
    reads as a pack factor (PACK_WORDS); for C10-b its schedule also prices
    another row, which stays when the item moves. A pack size fits when the
    price per pack lies in the unit-price range of SPEC 5.1 and MAX_QUANTITY
    packs reach the bottom of the task's total band, so even a one-line
    invoice of the item lands in it.
    """
    named = _tiered(plan) | _amended(plan)
    low = task.case.total_range[0]
    lowest, highest = UNIT_PRICE_CENTS
    found = []
    for schedule in plan.price_schedules:
        if task.variant == "C10-b" and len(schedule.rows) < 2:
            continue
        for row in schedule.rows:
            if not isinstance(row, PriceRow) or row.item.is_service:
                continue
            item, price = row.item, row.unit_price_cents
            if held.get(item.item_number, task.task_id) != task.task_id or item.item_number in named:
                continue
            if PACK_WORDS.search(item.description):
                continue
            for base, pack_uom in vocab.UNIT_PAIRS:
                factors = tuple(
                    factor
                    for factor in PACK_FACTORS[pack_uom]
                    if lowest <= factor * price <= highest and factor * price * MAX_QUANTITY >= low
                )
                if base == item.base_uom and factors:
                    found.append(_Option(item, (base, pack_uom), factors))
    return found


def _tiered(plan: ContractPlan) -> set[str]:
    """The items any tier table of the plan prices: the agreement's, the schedules' and the amendments'."""
    tables: list[TierTable] = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement):
                tables += [row.table for row in change.rows if isinstance(row, TierRow)]
    return {item.item_number for table in tables for item in plan.covered_items(table)}


def _amended(plan: ContractPlan) -> set[str]:
    """The items an amendment of the plan names: a changed price, a restated schedule's items, a pack size."""
    named: set[str] = set()
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, ScheduleReplacement):
                rows = plan.schedule(change.schedule_letter).rows
                named |= {row.item.item_number for row in rows if isinstance(row, PriceRow)}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    return named


def _state_on_row(
    draft: ContractDraft,
    task: PlannedTask,
    item: CatalogItem,
    pack: PackSize,
    held: Mapping[str, str],
    stream: Stream,
    stated: bool,
) -> _Choice:
    """C10-a states the pack on the item's schedule row; C10-c and C10-d leave that row without one.

    The other factors of D57 come from the rows of the item's schedule first
    (_sibling_pack), then from the vendor's other price schedules
    (_vendor_packs). A row may take a pack only when no task holds its item
    and no tier table or amendment names it (_tiered, _amended), so the pack
    governs on every date of the task window.
    """
    plan = draft.plan
    named = _tiered(plan) | _amended(plan)
    schedule = plan.schedule_of_item(item)
    rows = tuple(
        replace(row, pack=pack if stated else None) if isinstance(row, PriceRow) and row.item == item else row
        for row in schedule.rows
    )

    def eligible(other: CatalogItem) -> bool:
        return other.item_number not in held and other.item_number not in named

    rows, carriers = _sibling_pack(rows, item, pack, eligible, stream)
    draft.update(_with_rows(plan, schedule.letter, rows))
    carriers = _vendor_packs(draft, task.task_id, item, pack, carriers, schedule.letter, named, stream)
    return _Choice(item, pack, schedule.letter, carriers)


def _restate(
    draft: ContractDraft, task: PlannedTask, item: CatalogItem, pack: PackSize, held: Mapping[str, str], stream: Stream
) -> _Choice:
    """C10-b: the item and its siblings move to a line-referenced schedule, which a countersigned amendment restates.

    The new schedule's rows (the item's, at its earlier pack size, and the
    siblings', with their own packs) come in a drawn order; the amendment
    restates every line at its price, the item's line with its pack size, by
    reference or in full (coordinator decision D1).
    """
    plan = draft.plan
    source = plan.schedule_of_item(item)
    row = next(row for row in source.rows if isinstance(row, PriceRow) and row.item == item)
    siblings = _siblings(plan, item, held, task.task_id, stream.child("siblings"))
    draft.reserve(task.task_id, [sibling.item for sibling in siblings])
    taken = {schedule.letter for schedule in plan.schedules}
    letter = next((letter for letter in SCHEDULE_LETTERS if letter not in taken), None)
    if letter is None:
        raise ScenarioError(f"no schedule letter is free in the contract of {draft.vendor_code}")
    superseded = stream.choice([factor for factor in PACK_FACTORS[pack.pack_uom] if factor != pack.units])
    original = PriceRow(item, row.unit_price_cents, PackSize(pack.pack_uom, superseded))
    own = frozenset(sibling.item.item_number for sibling in siblings)
    named = _tiered(plan) | _amended(plan)
    ordered: tuple[ScheduleRow, ...] = tuple(stream.shuffled([original, *siblings]))
    lines, carriers = _sibling_pack(ordered, item, pack, lambda other: other.item_number in own, stream)
    moved = {line.item for line in lines if isinstance(line, PriceRow)}
    # One update, so the plan never holds an item twice or not at all (ContractPlan validates every plan).
    schedules = tuple(
        replace(schedule, rows=tuple(r for r in schedule.rows if not (isinstance(r, PriceRow) and r.item in moved)))
        for schedule in plan.schedules
    )
    restated = tuple(
        PriceRow(item, row.unit_price_cents, pack) if isinstance(line, PriceRow) and line.item == item else line
        for line in lines
    )
    own_schedule = SchedulePlan(letter, source.effective_from, lines, line_referenced=True)
    draft.update(replace(plan, schedules=(*schedules, own_schedule)))
    # A schedule of one sibling holds one other item; D57's second comes from the vendor's other schedules.
    carriers = _vendor_packs(draft, task.task_id, item, pack, carriers, letter, named, stream)
    before = stream.randint(0, BOUNDARY_DAYS) if task.near_effective_date else stream.randint(*EFFECTIVE_BEFORE_DAYS)
    effective_from = task.case.invoice_date - timedelta(days=before)
    by_reference = stream.chance(1, 2)
    draft.add_amendment(effective_from, True, [ScheduleReplacement(letter, restated, by_reference=by_reference)])
    return _Choice(item, pack, letter, carriers, superseded, effective_from, tuple(sorted(own)), by_reference)


def _siblings(
    plan: ContractPlan, item: CatalogItem, held: Mapping[str, str], task_id: str, stream: Stream
) -> list[PriceRow]:
    """1 to 3 goods rows that move with the C10-b item into its schedule; ScenarioError when none can.

    A sibling is a goods item that no other task reserved and that no tier
    table or amendment names, of any price schedule; every schedule keeps at
    least one row of its own after the move. The rows are taken in a drawn
    order, those that already state a pack first and then those of the item's
    own schedule, so that the reservation takes as few as it can of the plain
    rows a sequence bills in a pack unit (a row with no pack in a family that
    no task holds; classes/sequences.py).
    """
    named = _tiered(plan) | _amended(plan)
    left = {schedule.letter: len(schedule.rows) for schedule in plan.price_schedules}
    home = plan.schedule_of_item(item).letter
    left[home] -= 1
    if left[home] < 1:
        raise ScenarioError(f"Schedule {home} of {plan.party.vendor_code} prices only item {item.item_number}")
    candidates = [
        (schedule.letter, row)
        for schedule in plan.price_schedules
        for row in schedule.rows
        if isinstance(row, PriceRow)
        and row.item != item
        and not row.item.is_service
        and held.get(row.item.item_number, task_id) == task_id
        and row.item.item_number not in named
    ]
    wanted = stream.randint(*SIBLING_ROWS)
    chosen: list[PriceRow] = []
    ranked = sorted(stream.shuffled(candidates), key=lambda pair: (pair[1].pack is None, pair[0] != home))
    for letter, row in ranked:
        if len(chosen) == wanted:
            break
        if left[letter] > 1:
            left[letter] -= 1
            chosen.append(row)
    if not chosen:
        raise ScenarioError(
            f"no goods item of {plan.party.vendor_code} can share the restated schedule of item {item.item_number}"
        )
    return chosen


def _sibling_pack(
    rows: tuple[ScheduleRow, ...],
    item: CatalogItem,
    pack: PackSize,
    eligible: Callable[[CatalogItem], bool],
    stream: Stream,
    wanted: int = OTHER_FACTOR_ITEMS,
) -> tuple[tuple[ScheduleRow, ...], tuple[str, ...]]:
    """The rows, with up to wanted other goods items that state a pack at another factor than the task's.

    Rows of other goods items that already state another factor count first,
    in row order. While fewer than wanted do, one more row takes a pack: a row
    that eligible admits (in C10-a, C10-c and C10-d an item that no task
    reserved and no tier table or amendment names; in C10-b a sibling, which
    the task holds) and that states no pack takes one, in the task's pack
    unit when its base unit allows it; when every such row already states a
    pack, each at the task's factor (a C10-b sibling, taken first because it
    states a pack, whose drawn pack holds as many units as the task's), one of
    them keeps its pack unit and takes another factor (coordinator decisions
    D42 and D57). A new factor is never the task's, and where its pack unit
    allows, none that a counted item already carries (_new_factor). The first
    new pack draws from stream, as D42's one did; a later one draws from its
    own child stream ("other-factor/<count>"), so the stream's later draws do
    not depend on it. Returns the rows and the counted items' numbers, fewer
    than wanted when no row can take another pack.
    """
    counted = [
        row
        for row in rows
        if isinstance(row, PriceRow)
        and row.item != item
        and not row.item.is_service
        and row.pack is not None
        and row.pack.units != pack.units
    ]
    carriers = [row.item.item_number for row in counted]
    factors = {row.pack.units for row in counted if row.pack is not None}
    changed = rows
    while len(carriers) < wanted:
        draw = stream if not carriers else stream.child(f"other-factor/{len(carriers) + 1}")
        others = [
            row
            for row in changed
            if isinstance(row, PriceRow)
            and row.item != item
            and not row.item.is_service
            and row.item.item_number not in carriers
            and eligible(row.item)
        ]
        free = [row for row in others if row.pack is None]
        if free:
            chosen = draw.choice(free).item
            units = [pack_uom for base, pack_uom in vocab.UNIT_PAIRS if base == chosen.base_uom]
            pack_uom = pack.pack_uom if pack.pack_uom in units else draw.choice(units)
        else:
            # Every eligible row states a pack, and every stated pack holds the task's number of units.
            packed = [(row.item, row.pack) for row in others if row.pack is not None]
            if not packed:
                break
            chosen, same = draw.choice(packed)
            pack_uom = same.pack_uom
        sibling = PackSize(pack_uom, _new_factor(draw, pack_uom, pack.units, factors))
        changed = tuple(
            replace(row, pack=sibling) if isinstance(row, PriceRow) and row.item == chosen else row for row in changed
        )
        carriers.append(chosen.item_number)
        factors.add(sibling.units)
    return changed, tuple(carriers)


def _new_factor(stream: Stream, pack_uom: str, task_units: int, taken: set[int]) -> int:
    """A pack size of the unit other than the task's, and other than every factor in taken where the unit allows."""
    other = [factor for factor in PACK_FACTORS[pack_uom] if factor != task_units]
    return stream.choice([factor for factor in other if factor not in taken] or other)


def _vendor_packs(
    draft: ContractDraft,
    task_id: str,
    item: CatalogItem,
    pack: PackSize,
    carriers: tuple[str, ...],
    letter: str,
    named: set[str],
    stream: Stream,
) -> tuple[str, ...]:
    """D57 beyond the task's own schedule: up to OTHER_FACTOR_ITEMS items in all carry another factor.

    The rows are the goods rows of the vendor's other price schedules (not
    Schedule letter, the item's own, nor a line-referenced one), of items no
    tier table or amendment names (named), whose packs so govern on every
    date of the task window. First come the rows of a product group in which
    the task holds an item (the item's own, or a C10-b sibling's): a sequence
    treats a pack there as a C10 task's and never removes it
    (sequences._family_packs); then the rows of the vendor's other groups.
    Within each, a row that already states another factor counts first, in
    schedule and row order; then, while too few do, a row of an item that no
    task holds and that states no pack takes one in the task's pack unit when
    its base unit allows it, drawn uniformly from the stream's child
    "other-factor/<count>", its factor as _sibling_pack draws one. The draft
    is updated; returns every counted item's number, the given carriers
    first.
    """
    found = list(carriers)
    if len(found) >= OTHER_FACTOR_ITEMS:
        return carriers
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    protected = {other.product_group for other in plan.catalog if held.get(other.item_number) == task_id}
    factors = set()
    for schedule in plan.price_schedules:
        for row in schedule.rows:
            if isinstance(row, PriceRow) and row.item.item_number in found and row.pack is not None:
                factors.add(row.pack.units)
    for inside in (True, False):
        candidates = [
            (schedule.letter, row)
            for schedule in plan.price_schedules
            if schedule.letter != letter and not schedule.line_referenced
            for row in schedule.rows
            if isinstance(row, PriceRow)
            and row.item != item
            and not row.item.is_service
            and row.item.item_number not in named
            and (row.item.product_group in protected) == inside
        ]
        for _, row in candidates:
            if row.pack is None or row.pack.units == pack.units or row.item.item_number in found:
                continue
            if len(found) < OTHER_FACTOR_ITEMS:
                found.append(row.item.item_number)
                factors.add(row.pack.units)
        while len(found) < OTHER_FACTOR_ITEMS:
            free = [
                (where, row)
                for where, row in candidates
                if row.pack is None and row.item.item_number not in held and row.item.item_number not in found
            ]
            if not free:
                break
            draw = stream.child(f"other-factor/{len(found) + 1}")
            where, chosen = draw.choice(free)
            units = [pack_uom for base, pack_uom in vocab.UNIT_PAIRS if base == chosen.item.base_uom]
            pack_uom = pack.pack_uom if pack.pack_uom in units else draw.choice(units)
            given = PackSize(pack_uom, _new_factor(draw, pack_uom, pack.units, factors))
            schedule = plan.schedule(where)
            rows = tuple(replace(row, pack=given) if row == chosen else row for row in schedule.rows)
            plan = _with_rows(plan, where, rows)
            candidates = [(at, replace(row, pack=given) if row == chosen else row) for at, row in candidates]
            found.append(chosen.item.item_number)
            factors.add(given.units)
    draft.update(plan)
    return tuple(found)


def _with_rows(plan: ContractPlan, letter: str, rows: tuple[ScheduleRow, ...]) -> ContractPlan:
    """The plan with the rows of one schedule replaced."""
    schedules = tuple(
        replace(schedule, rows=rows) if schedule.letter == letter else schedule for schedule in plan.schedules
    )
    return replace(plan, schedules=schedules)


# Records phase ----------------------------------------------------------------------------------------


def _check_sources(ctx: TaskContext, variant: str, choice: _Choice, day: date) -> None:
    """Refuse a world whose factor sources for the item are not those the contract phase left (SPEC 3.4.2).

    The item's price is flat (no tier table) and set by its schedule, or in
    C10-b by the amendment that restates its line-referenced schedule, by a
    line that Section 4.2 of the master agreement defines (multi-hop); its
    price section states the pack in C10-a and C10-b and none in C10-c and
    C10-d; no ledger conversion row exists for it.
    """
    item, pack, code = choice.item, choice.pack, ctx.vendor_code
    restated = variant == "C10-b"
    if ctx.tiered(item):
        raise ScenarioError(f"a tier table prices item {item.item_number}, which a C10 task reserved")
    price = ctx.corpus.term_in_force(code, Term("price", item.item_number), day)
    if price is None or (price.document.doc_kind == "amendment") != restated:
        raise ScenarioError(f"the price of item {item.item_number} on {day} is not set where the C10 task put it")
    if (price.via is not None) != restated:
        raise ScenarioError(f"the price of item {item.item_number} is not stated by the line reference the task set")
    if not restated and ctx.amended(item):
        raise ScenarioError(f"an amendment prices item {item.item_number}, which a C10 task reserved")
    if ctx.single_hop_price(item, day) == restated:
        raise ScenarioError(f"the search for the price of item {item.item_number} does not land as the variant needs")
    stated = ctx.corpus.term_in_force(code, Term("pack", item.item_number), day)
    if variant in ("C10-a", "C10-b"):
        if stated is None or stated.value != pack or stated.section != price.section:
            raise ScenarioError(
                f"the price section of item {item.item_number} does not state its pack: one {pack.pack_uom} holds "
                f"{pack.units} {item.base_uom}"
            )
    elif stated is not None:
        raise ScenarioError(f"contract text states a pack of item {item.item_number}")
    if ctx.view().conversions(code, ctx.ledger_item(item).item_id):
        raise ScenarioError(f"the ledger holds a unit conversion of item {item.item_number}")


def purchase_history(ctx: TaskContext, item: CatalogItem, stream: Stream) -> JsonObject | None:
    """Base-unit purchase history of the item on about half the tasks: its closed order, or None.

    One closed order of the vendor, dated in the history year no later than
    the background's closed orders, orders the item in its base unit at its
    price in force; one delivery receives it in full and one invoice bills it
    at that price and is paid (TaskContext.post_invoice). No record of it
    states a pack, and another order's records are no factor source (SPEC
    3.4.2), so the history leaves the task's factor sources as they were. A
    vendor that holds the bank-account claim gets none (the vendor of a C11
    task or of near miss N6, whose earlier invoices those tasks fix).
    """
    if not stream.chance(*HISTORY_CHANCE) or BANK_ACCOUNT in ctx.world.claims.get(ctx.vendor_code, frozenset()):
        return None
    calendar = ctx.calendar
    last = calendar.history_end - timedelta(days=HISTORY_LAST_ORDER_BEFORE_END_DAYS)
    ordered_on = calendar.history_start + timedelta(days=stream.randbelow((last - calendar.history_start).days + 1))
    units = stream.log_uniform(*HISTORY_UNITS)
    order = ctx.add_order([(item, units, ctx.price_in_force(item, ordered_on), True)], ordered_on, status="closed")
    received_on = ordered_on + timedelta(days=stream.randint(*HISTORY_RECEIPT_DAYS))
    receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: units}, delivered_in_full=True)
    invoice_date = received_on + timedelta(days=stream.randint(*HISTORY_INVOICE_DAYS))
    invoice = ctx.post_invoice(order, receipt, invoice_date)
    return {
        "po_number": order.order.po_number,
        "ordered_on": ordered_on.isoformat(),
        "units": units,
        "uom": item.base_uom,
        "invoice_number": invoice.invoice.vendor_invoice_number,
        "invoice_date": invoice_date.isoformat(),
    }


def dates_within(ctx: TaskContext, first: date, last: date) -> TaskDates:
    """The case's world dates with the invoice date from first to last (both included), the discount window closed.

    A C10-b task near its amendment's effective date keeps its invoice date 0
    to 3 days after it (SPEC 5.1, Dates), and, as every task, the vendor's
    early-payment window closed on the scheduled payment-run date (SPEC
    3.4.3). Coordinator decision D51: the dates are the move of fewest days
    from the planned parameters that meets that rule, by
    scenario.fewest_days (|invoice-date change| + |case-offset change| +
    |received-offset change|, ties in D51's order), with the invoice date in
    the range and inside the task window, the case offset 1 to 20 days and
    the received offset from 0 to the case offset. The planned dates stay
    when they meet the rule. ScenarioError when no choice does.
    """
    planned = DateParameters.of(ctx.case)
    discounts: dict[date, DiscountTerms | None] = {}

    def closed(choice: DateParameters) -> bool:
        if choice.invoice_date not in discounts:
            discounts[choice.invoice_date] = ctx.payment_terms(choice.invoice_date).discount
        return window_on_run(discounts[choice.invoice_date], choice.task_dates(), ctx.constants) == "closed"

    found = fewest_days(planned, closed, ctx.calendar, invoice_dates=(first, last))
    if found is None:
        raise ScenarioError(f"no dates from {first} to {last} close the early-payment window of {ctx.vendor_code}")
    return found.task_dates()


def deliver_in_packs(
    ctx: TaskContext,
    order: PurchaseOrderRecord,
    received_on: date,
    quantities: Mapping[str, int],
    packs: Mapping[str, PackSize],
) -> GoodsReceiptRecord:
    """A delivery like TaskContext.deliver whose vendor shipment states some order lines in packs.

    The goods receipt counts every order line in its own unit, as the buyer's
    receiving does; the vendor's shipment record of the same delivery note
    counts the lines that packs names (order-line id to pack) in packs, with
    the units per pack, and every other line as received: the vendor-side
    records that state the pack quantity (SPEC 3.4.2 source 2). The
    quantity of a packed line must be a whole number of packs.
    """
    lines = [
        ReceivedLine(line, quantities[line.po_line_id], line.uom)
        for line in order.lines
        if line.po_line_id in quantities
    ]
    catalog = {ctx.ledger_item(item).item_id: item for item in (*ctx.profile.catalog, *ctx.profile.services)}
    shipped: list[ShippedLine] = []
    for line in lines:
        item, quantity = catalog[line.po_line.item_id], line.quantity
        pack = packs.get(line.po_line.po_line_id)
        if pack is None:
            shipped.append(
                ShippedLine(item.vendor_part_number, item.item_number, quantity, line.uom, None, "delivered")
            )
            continue
        if quantity % pack.units or not pack.fits(line.uom):
            raise ScenarioError(
                f"{quantity} {line.uom} of item {item.item_number} are no whole number of {pack.pack_uom} of "
                f"{pack.units}"
            )
        shipped.append(
            ShippedLine(
                item.vendor_part_number,
                item.item_number,
                quantity // pack.units,
                pack.pack_uom,
                pack.units,
                "delivered",
            )
        )
    note = ctx.delivery_note_number()
    receipt = ctx.world.ledger.add_goods_receipt(
        order, received_on=received_on, delivery_note_number=note, lines=lines, delivered_in_full=True
    )
    shipped_on = received_on - timedelta(days=1 + ctx.stream(f"shipped/{note}").randbelow(4))
    ctx.world.vendor_side.add_shipment(ctx.vendor_code, order.order.po_number, note, shipped_on, shipped)
    return receipt


# The check of a finished world (invariants.CLASS_CHECKS) -------------------------------------------------------


def check_c10_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every built C10 task once more on the finished world: SPEC 6.10, 3.4.2 and 5.1 (coordinator decision D20).

    Exactly one line bills in another unit than its order line, a unit pair
    of SPEC 6.10; its description holds no word that reads as a pack factor;
    its billed price is a factor of 2 to 144 times the order line's price,
    from 1.00 to 2,000.00 USD, and equals the factor the gold engine
    establishes times that price; the factor's source is the variant's (the
    contract in C10-a and C10-b, the vendor records in C10-c, none in C10-d);
    the ledger holds no conversion row of the item and the case recalls no
    trusted fact; at least OTHER_FACTOR_ITEMS (two) other goods items of the
    vendor have a pack whose factor differs from the task's, stated in
    contract text that governs on the invoice date, and the items the
    metadata records (other_factor_items) are among them (SPEC 6.10 Hard,
    coordinator decisions D42 and D57). A C10-b price
    section is a line of the restated line-referenced schedule, which holds
    the item and 1 to 3 siblings, reached by one pointer in 2 rounds. Over a
    whole class of 10 tasks the lines bill at least 3 unit pairs.
    """
    pairs: set[tuple[str, str]] = set()
    count = 0
    for built in generated.tasks:
        if built.task.class_id != "C10":
            continue
        count += 1
        problem, pair = _c10_problem(generated, view, built)
        if problem is not None:
            raise GenerationError(f"{built.task.task_id} ({built.task.variant}): {problem}")
        if pair is not None:
            pairs.add(pair)
    if count == TASKS_PER_CLASS and len(pairs) < MIN_UNIT_PAIRS:
        raise GenerationError(
            f"the C10 tasks bill {len(pairs)} unit pairs ({sorted(pairs)}); SPEC 6.10 asks for at least "
            f"{MIN_UNIT_PAIRS}"
        )


def _c10_problem(
    generated: "GeneratedWorld", view: WorldView, built: "BuiltTask"
) -> tuple[str | None, tuple[str, str] | None]:
    """What breaks SPEC 6.10 in one built C10 task, or None, and the unit pair of its pack line."""
    facts, evaluation, variant = built.case.facts, built.case.evaluation, built.task.variant
    packed = [line for line in evaluation.lines if line.unit_differs]
    if len(packed) != 1:
        return f"{len(packed)} lines bill in another unit than their order line, not one", None
    line = packed[0]
    goods = next(fact for fact in facts.goods if fact.line_no == line.line_no)
    pair = (line.po_line.uom, goods.uom)
    if pair not in vocab.UNIT_PAIRS:
        return f"line {line.line_no} bills the unit pair {pair}, not one of SPEC 6.10", None
    printed = built.case.invoice.get("lines")
    descriptions = [
        str(entry.get("description"))
        for entry in (printed if isinstance(printed, list) else [])
        if isinstance(entry, dict) and entry.get("line_no") == line.line_no
    ]
    hits = [word for description in descriptions for word in PACK_WORDS.findall(description)]
    if len(descriptions) != 1 or hits:
        return f"the description of line {line.line_no} reads as a pack factor ({hits})", pair
    billed, ordered = goods.unit_price_cents, line.po_line.unit_price_cents
    if billed % ordered or not MIN_FACTOR <= billed // ordered <= MAX_FACTOR:
        return f"line {line.line_no} bills {billed} cents, not 2 to 144 times the order's {ordered}", pair
    if not UNIT_PRICE_CENTS[0] <= billed <= UNIT_PRICE_CENTS[1]:
        return f"line {line.line_no} bills {billed} cents, outside 1.00 to 2,000.00 USD (SPEC 5.1)", pair
    if line.factor is not None and line.factor * ordered != billed:
        return f"line {line.line_no} bills {billed} cents, not the factor {line.factor} times {ordered}", pair
    if line.factor_source != ENGINE_SOURCES[variant]:
        return f"the factor's source is {line.factor_source}, the variant's is {ENGINE_SOURCES[variant]}", pair
    if view.conversions(facts.vendor_code, line.po_line.item_id) or facts.trusted_facts:
        return f"a ledger conversion row or a trusted fact states a factor for item {line.item_number}", pair
    others = _other_factors(generated, facts.vendor_code, line.item_number, billed // ordered, facts.invoice_date)
    if len(others) < OTHER_FACTOR_ITEMS:
        return (
            f"{len(others)} other items of {facts.vendor_code} ({sorted(others)}) have a pack at another factor than "
            f"{billed // ordered} in contract text that governs on {facts.invoice_date}, fewer than "
            f"{OTHER_FACTOR_ITEMS} (SPEC 6.10 Hard, D42 and D57)"
        ), pair
    recorded = built.case.scenario.parameters.get("other_factor_items")
    listed = {str(number) for number in recorded} if isinstance(recorded, list) else set()
    if len(listed) < OTHER_FACTOR_ITEMS or not listed <= set(others):
        return (
            f"the recorded other_factor_items {recorded} are not {OTHER_FACTOR_ITEMS} or more of the items that carry "
            f"another factor on {facts.invoice_date} ({sorted(others)}; D57)"
        ), pair
    if variant == "C10-b":
        problem = _restated_problem(generated, built, line.item_number)
        if problem is not None:
            return problem, pair
    return None, pair


def _other_factors(
    generated: "GeneratedWorld", vendor_code: str, item_number: str, factor: int, day: date
) -> dict[str, PackSize]:
    """The vendor's other goods items whose pack on day holds another number of units than factor, by number.

    An item's pack is the one governing text on day that states it
    (Corpus.term_in_force: a section of a registered, countersigned document
    in effect and not superseded on day, whose line no later text replaces),
    in whatever pack unit.
    """
    found: dict[str, PackSize] = {}
    for other in generated.world.plans[vendor_code].catalog:
        if other.item_number == item_number:
            continue
        statement = generated.corpus.term_in_force(vendor_code, Term("pack", other.item_number), day)
        if statement is not None and isinstance(statement.value, PackSize) and statement.value.units != factor:
            found[other.item_number] = statement.value
    return found


def _restated_problem(generated: "GeneratedWorld", built: "BuiltTask", item_number: str) -> str | None:
    """What breaks the restated line-referenced schedule of a C10-b task (coordinator decision D1), or None."""
    evaluation, code = built.case.evaluation, built.task.vendor_code
    plan = generated.world.plans[code]
    item = next(item for item in plan.catalog if item.item_number == item_number)
    schedule = plan.schedule_of_item(item)
    if not schedule.line_referenced or not 1 + SIBLING_ROWS[0] <= len(schedule.rows) <= 1 + SIBLING_ROWS[1]:
        return f"Schedule {schedule.letter} is not a line-referenced schedule of the item and 1 to 3 siblings"
    statement = generated.corpus.term_in_force(code, Term("price", item_number), built.case.facts.invoice_date)
    if statement is None or statement.via is None or statement.document.doc_kind != "amendment":
        return f"the price of item {item_number} is not a line of the amendment that restates its schedule"
    if [need.section for need in evaluation.needs] != [statement.section]:
        return "the gold need is not the item's restated price section"
    if (evaluation.hop_class, evaluation.round_count, evaluation.needs[0].pointers) != ("multi", 2, 1):
        return "the gold need is not multi-hop with one pointer in 2 rounds (SPEC 4.6)"
    return None


CLASS = UnitOfMeasure()
CLASS_CHECKS["C10"] = check_c10_tasks
