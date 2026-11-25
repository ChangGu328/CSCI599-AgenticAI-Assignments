"""Stage I construct base rates: class constructs on vendors without the class (test-set specification 5.2 H5, H3).

Owner: s2 (milestone M2, stage I). Three contract constructs are placed by the
tasks of a few classes only: a "Further products" section (near miss N2 of
class C01), a terms schedule (C07-d, C12-d and S-STALE) and a line-referenced
price schedule (C04 multi-hop, C05 and C10-b). spread_constructs also places
each of them on vendors that host no task (or sequence session) of those
classes, so that the presence of a construct says nothing about the classes a
vendor hosts (coordinator rulings after wave B, "Stage I additions"; SPEC 5.2
H3 and H5). The classes of a construct (USER_CLASSES) are its users' classes
as a whole: C01 for "Further products"; C07, C12 and the sequence kind
S-STALE for terms schedules; C04, C05 and C10 for line-referenced schedules.
A vendor "with the class" hosts at least one task or session of one of them.

Rates (spread_target): in every world, the build brings the share of vendors
without the class that carry the construct to the share of vendors with the
class that carry it, rounded half up to a whole vendor, and to at least one
vendor whenever any vendor lacks the class. The world check
(check_spread_constructs) holds every complete world to SHARE_MARGIN (one
tenth): the two shares differ by at most a tenth, and the share without the
class is never 0. Rounding alone moves the share without the class by at most
half a vendor in the about 10, 16 and 30 vendors without the classes of the
three constructs (0.05, 0.03 and 0.02); the tenth leaves room for a vendor
that cannot take a construct.

Shape (coordinator ruling D73): every class line-referenced schedule lines
goods items, and every class "Further products" section holds goods items, so
a spread line-referenced schedule lines one goods item and a spread "Further
products" section holds one or two goods items (FURTHER_ITEMS), and neither
holds a service item (no class construct does, so a service line would mark
the vendors without the classes). The world check holds complete worlds to
the same margin for the share of vendors whose Section 4.2 defines a goods
line and the share whose "Further products" section holds a goods item
(goods_shares), with and without the classes.

Reservation (reserve_spread_items; rulings D73 and D74). An untiered goods
item is in every case's item pool (TaskContext.items, flat_items,
plain_items), on background orders, ledger conversions and credit memos, so
no case bills it only when it is held. build._build_attempt runs
reserve_spread_items after every task's and sequence's contract phase and
before stage I's hooks: from the class constructs then in place it computes
the targets of the line-referenced and "Further products" constructs, draws
the vendors without the classes that will carry them (each keeps at least
MIN_FREE_GOODS untiered goods free for its cases), and holds their goods items
in world.reservations under OWNERS, which names no task or sequence, so no
records phase, background order, conversion or credit memo uses them. It is
not a stage I hook: a build with the hooks off holds the same items, its
records phases draw from the same pools, and its gold is the gold that D74
compares. The hook then moves exactly the held items.

What a spread construct is (every one a true statement of its vendor, coordinator
rulings D55 and D56 and contract 11.4: it restates no price and adds no
governing text of any term on any date):

- Line-referenced schedule: the held goods item leaves its price schedule for
  a new price schedule under the next free letter, effective with the
  schedule it leaves, that names it only by its line reference ("Line E-1:
  USD ... per EA"); the master agreement's Section 4.2 then defines the line
  and is the only registered text that names the item (SPEC 4.6
  Construction, coordinator decision D1), and an agreement that priced from
  "the schedule in force under Section 4" prices from every schedule "as
  amended". The schedule it leaves is neither line-referenced nor restated,
  and no amendment replaces one of its lines or states the pack of one of
  its items; only rows of items that no case bills or cites follow the item's
  row (a service row that no task holds, a background tier row on a vendor
  whose tasks claim no tier table), so no row of a billable item changes its
  number. The new schedule is a pointer document that holds no governing
  section of any need of any case (SPEC 4.6 Pointer documents).
- "Further products": the held goods items (one or two) move from the "Unit
  prices" section of their schedule to its second section, "Further
  products" (SPEC 6.1, N2; contract 11.3). Each keeps its price, pack and row
  number; the schedule is neither line-referenced nor restated, holds no
  "Further products" section yet, keeps a row in "Unit prices", and holds a
  tier row only when every tier table is the background contract's (the new
  section precedes the tier rows' sections and renumbers them).
- Terms schedule: the agreement's payment terms or freight terms move, with
  the same value, into a payment-terms or freight-terms schedule of their own
  (document kind terms_schedule) under the next free letter, to which Section
  8.2 or Section 6 then only points (contract 11.2). A freight-terms schedule
  is then restated by reference with the same terms by a registered,
  countersigned amendment dated in the task window, as every class terms
  schedule is restated (coordinator decision D45: a background restatement is
  written by reference and carries no tag); a payment-terms schedule is not
  restated (RESTATED_KINDS states why). A vendor takes a payment-terms
  schedule only when no task or session of it claims its payment terms, and a
  freight-terms schedule only when none claims the billability of its charges
  and its contract has room for the restating amendment (terms_kinds): the
  term moves to a document that no case of the vendor reads. Coordinator
  ruling D72 (SPEC 6.5 Fair: one amendment governs on the invoice date): a
  vendor that hosts a C05 task takes no terms schedule and no restatement,
  and a vendor whose cases reach a clause through a pointer of the master
  agreement (pointer_vendors: multi-hop C04, C10-b, a class line-referenced
  schedule behind Section 4.2) takes no restatement, where it would add an
  amendment that governs on its cases' invoice dates; such a vendor may take
  only a payment-terms schedule, which is never restated and adds no
  amendment (allowed_terms_kinds). An agreement tier table keeps no vendor
  out: the agreement's Section 6 or 8.2 changes, never the tier section that
  a case cites (D74 allows the agreement's new hash).
  Payment and freight schedules are spread in the proportion of the class
  terms schedules of the world.

None of this changes what any case reads (item 3 of the stage I brief, ruling
D74): the items whose text moves are held and in no case's item pool, and no
case bills or cites them; no term changes its value on any date; no section
that a case cites changes its id, number or heading, and no statement of a
case's terms changes its section; and the term a terms schedule takes is one
no case of its vendor needs. The decisions, payables, exceptions, routes,
needs, rounds, hop classes and cited section numbers of every task and
session are therefore those of the same build with the hooks off; what may
differ is the version hash of a document that the hook rewrites (a schedule
that loses the row of a held item, an agreement whose Sections 4.1 and 4.2
name the new schedule or whose Section 6 or 8.2 becomes a pointer) in the
clauses of the cases that cite a section of it, and the text of a cited
"Unit prices" section, which no longer lists the moved row and may renumber a
following row of an item no case bills, while it states the same terms for
every item a case bills. Stage I's distractors (evals/world/distractors.py)
run after the hook and copy the registered text as it leaves it, spread
constructs included, so the stage I documents of a world depend on the hook;
none is registered or governs.

build._stage_i calls spread_constructs once per build attempt, before
distractors.add_distractors and after every task's, sequence's and the
foundations' contract phase has placed its documents and
reserve_spread_items has held its items, and before
foundations.price_draft_decoys prices the plain drafts and build_corpus
builds and hashes the documents; no records phase, gold or invariant has run.
The hook changes world.plans only, and only as above: it draws only from the
stream it is given (child "terms-schedule"), and it reads plan, tasks,
sequences, world.claims and world.reservations without changing them.
SCRATCH/m2-build/stage-e-api.md states the hook contract; the forms are in
contract-11-7-forms.md (sections s2-constructs and s2-fix).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from fractions import Fraction
from typing import TYPE_CHECKING

from evals.world.constants import WorldCalendar
from evals.world.contracts import (
    FURTHER_PRODUCTS,
    MAX_AMENDMENTS,
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    FreightTermsChange,
    FreightTermsRow,
    ItemPriceChange,
    PackSizeChange,
    PaymentTermsChange,
    PaymentTermsRow,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    TierRow,
)
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.planner import CHARGE_TERMS, PAYMENT_TERMS, TIER_TABLE, Plan, PlannedSequence, PlannedTask
from evals.world.rng import Stream
from evals.world.scenario import ScenarioError, WorldBuild
from evals.world.wording import amendment_label, schedule_label
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltCase, GeneratedWorld

# The hook's own stream path; build._stage_i gives it Stream(<attempt seed>, SPREAD_STREAM).
SPREAD_STREAM = "stage-i/spread"
# The reservation step's stream path; build._build_attempt gives it Stream(<attempt seed>, RESERVATION_STREAM), with
# children "line-referenced-schedule" and "further-products" (and "<construct>/<vendor>" for a vendor's items).
RESERVATION_STREAM = "stage-i/spread-reservations"

# The constructs, in the order the hook places them.
LINES = "line_referenced_schedule"
FURTHER = "further_products"
TERMS = "terms_schedule"
CONSTRUCTS = (LINES, FURTHER, TERMS)
# The classes (and the sequence kind) whose tasks place each construct: a vendor "with the class" hosts one of them.
USER_CLASSES: Mapping[str, frozenset[str]] = {
    LINES: frozenset({"C04", "C05", "C10"}),
    FURTHER: frozenset({"C01"}),
    TERMS: frozenset({"C07", "C12", "S-STALE"}),
}
# The constructs that hold goods items, and the owner under which reserve_spread_items holds each one's items in
# world.reservations: a name that is no task or sequence id, so every records phase passes the items over.
GOODS_CONSTRUCTS = (LINES, FURTHER)
OWNERS: Mapping[str, str] = {
    LINES: "stage-i/spread/line-referenced-schedule",
    FURTHER: "stage-i/spread/further-products",
}
# How many goods items a spread "Further products" section holds, drawn (class N2 moves one item and up to two more).
FURTHER_ITEMS = (1, 2)
# A vendor holds goods items for a spread construct only when at least this many untiered goods items that nothing
# holds stay free for its cases, background orders, ledger conversions and credit memo (rulings D36 and D54).
MIN_FREE_GOODS = 6
# Complete worlds: the share of vendors without the class that carry a construct lies within this of the share of
# vendors with the class that carry it, and is never 0 (check_spread_constructs).
SHARE_MARGIN = Fraction(1, 10)
# Schedule letters, in the order the class modules take the next free one.
LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
# The kinds of spread terms schedule that a registered amendment restates by reference with the same terms, as every
# class terms schedule is restated. A spread payment-terms schedule states net terms without a discount (no
# background contract grants one) and is not restated, so a restated payment-terms schedule stays C07-d's construct
# (coordinator ruling D73; ADR 0043 records the residual cue): every case reads payment terms, so a spread
# restatement would change hop structure, and the independent checker (evals/checks, check C-09) reads a payment term
# in an amendment section headed "Replacement of" only when the section grants a discount.
RESTATED_KINDS = frozenset({"freight"})
# The name under which check_spread_constructs runs among invariants.CLASS_CHECKS.
CHECK_NAME = "stage-i-spread"


# Which vendors carry a construct and which host its classes ------------------------------------------------------


def carries(plan: ContractPlan, construct: str) -> bool:
    """True when the contract holds the construct: a line-referenced price schedule, a "Further products" section
    or a terms schedule (a tier row with a line reference of its own counts as line-referenced)."""
    if construct == LINES:
        return any(
            schedule.line_referenced or any(isinstance(row, TierRow) and row.line_reference for row in schedule.rows)
            for schedule in plan.price_schedules
        )
    if construct == FURTHER:
        return any(schedule.further_products for schedule in plan.price_schedules)
    if construct == TERMS:
        return bool(plan.terms_schedules)
    raise ValueError(f"unknown construct {construct}")


def holds_goods(plan: ContractPlan, construct: str) -> bool:
    """True when the construct holds a goods item: Section 4.2 defines a goods line, or "Further products" holds one."""
    if construct == LINES:
        return any(not item.is_service for _, _, item in plan.line_references())
    if construct == FURTHER:
        goods = {item.item_number for item in plan.catalog}
        return any(goods.intersection(schedule.further_products) for schedule in plan.price_schedules)
    raise ValueError(f"construct {construct} holds no items")


def vendor_classes(tasks: Iterable[PlannedTask], sequences: Iterable[PlannedSequence]) -> dict[str, frozenset[str]]:
    """The classes (C01 to C12) and sequence kinds that each vendor hosts, by vendor code."""
    found: dict[str, set[str]] = {}
    for task in tasks:
        found.setdefault(task.vendor_code, set()).add(task.class_id)
    for sequence in sequences:
        for code in sequence.vendors:
            found.setdefault(code, set()).add(sequence.kind)
    return {code: frozenset(classes) for code, classes in found.items()}


def reaches_through_pointer(task: PlannedTask) -> bool:
    """True for a task whose governing clause lies behind a pointer of the master agreement (a multi-hop task).

    Every C05 task and every C10-b task (SPEC 6.5 and 6.10), and a task that
    the plan, or a demo constraint, makes multi-hop (C04's 6 multi-hop tasks,
    SPEC 6.4; the other multi-hop variants, C07-d and C12-d, are terms classes).
    """
    if task.class_id == "C05" or task.variant == "C10-b":
        return True
    hop = task.hop if task.hop is not None else task.constraints.get("hop")
    return hop == "multi"


def pointer_vendors(
    plans: Mapping[str, ContractPlan], classes: Mapping[str, frozenset[str]], tasks: Iterable[PlannedTask]
) -> frozenset[str]:
    """The vendors that take no restated spread terms schedule (coordinator ruling D72), by vendor code.

    A vendor that hosts a task reaching its clause through a pointer of the
    master agreement (reaches_through_pointer: C05, multi-hop C04, C10-b), or
    that hosts a class of the line-referenced construct and carries it (its
    cases reach the schedule through Section 4.2's pointer). A restatement
    there would add an amendment that governs on its cases' invoice dates,
    which those cases do not expect (SPEC 6.5 Fair: one amendment governs on
    the invoice date); allowed_terms_kinds keeps every kind off a C05 host and
    every restated kind off the other pointer vendors.
    """
    found = {task.vendor_code for task in tasks if reaches_through_pointer(task)}
    found |= {
        code
        for code, plan in plans.items()
        if classes.get(code, frozenset()) & USER_CLASSES[LINES] and carries(plan, LINES)
    }
    return frozenset(found)


@dataclass(frozen=True)
class ConstructShares:
    """How many vendors host a construct's classes, how many do not, and how many of each carry the construct."""

    construct: str
    with_class: int
    with_carrying: int
    without_class: int
    without_carrying: int

    @property
    def share_with(self) -> Fraction | None:
        """The share of vendors with the class that carry the construct; None when no vendor hosts the class."""
        return Fraction(self.with_carrying, self.with_class) if self.with_class else None

    @property
    def share_without(self) -> Fraction | None:
        """The share of vendors without the class that carry the construct; None when every vendor hosts it."""
        return Fraction(self.without_carrying, self.without_class) if self.without_class else None

    def to_json(self) -> dict[str, object]:
        """The counts and both shares as floats (for sweeps and reports)."""
        return {
            "construct": self.construct,
            "with_class": self.with_class,
            "with_carrying": self.with_carrying,
            "without_class": self.without_class,
            "without_carrying": self.without_carrying,
            "share_with": None if self.share_with is None else float(self.share_with),
            "share_without": None if self.share_without is None else float(self.share_without),
        }


def construct_shares(
    plans: Mapping[str, ContractPlan], classes: Mapping[str, frozenset[str]], construct: str
) -> ConstructShares:
    """The construct's counts over every vendor of the world (plans), with the classes each vendor hosts."""
    users = USER_CLASSES[construct]
    with_class = [code for code in sorted(plans) if classes.get(code, frozenset()) & users]
    without_class = [code for code in sorted(plans) if not classes.get(code, frozenset()) & users]
    return ConstructShares(
        construct,
        len(with_class),
        sum(carries(plans[code], construct) for code in with_class),
        len(without_class),
        sum(carries(plans[code], construct) for code in without_class),
    )


def goods_shares(
    plans: Mapping[str, ContractPlan], classes: Mapping[str, frozenset[str]], construct: str
) -> ConstructShares:
    """The counts of vendors whose construct holds a goods item (holds_goods), with and without its classes (D73).

    For LINES, vendors whose Section 4.2 defines a goods line; for FURTHER,
    vendors with a "Further products" section that holds a goods item. The
    construct of the result is "<construct>/goods".
    """
    users = USER_CLASSES[construct]
    with_class = [code for code in sorted(plans) if classes.get(code, frozenset()) & users]
    without_class = [code for code in sorted(plans) if not classes.get(code, frozenset()) & users]
    return ConstructShares(
        f"{construct}/goods",
        len(with_class),
        sum(holds_goods(plans[code], construct) for code in with_class),
        len(without_class),
        sum(holds_goods(plans[code], construct) for code in without_class),
    )


def spread_target(shares: ConstructShares) -> int:
    """How many vendors without the class should carry the construct: the share with the class, rounded half up.

    At least one when any vendor lacks the class (the share without the class
    is never 0), and never more than the vendors without the class. With no
    vendor that hosts the class (a development run of other classes) the
    target is that one vendor.
    """
    if shares.without_class == 0:
        return 0
    if shares.with_class == 0:
        return 1
    rounded = (2 * shares.with_carrying * shares.without_class + shares.with_class) // (2 * shares.with_class)
    return min(shares.without_class, max(1, rounded))


# Which goods items a construct can take --------------------------------------------------------------------------


def _next_letter(plan: ContractPlan) -> str:
    taken = max(schedule.letter for schedule in plan.schedules)
    letter = next((candidate for candidate in LETTERS if candidate > taken), None)
    if letter is None:
        raise ScenarioError(f"no schedule letter is free in the contract of {plan.party.vendor_code}")
    return letter


def _restated(plan: ContractPlan, letter: str) -> bool:
    """True when a registered amendment or a draft decoy restates the schedule, or an amendment replaces its lines."""
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement) and change.schedule_letter == letter:
                return True
    return any(
        isinstance(decoy, DraftAmendmentDecoy)
        and decoy.replacement is not None
        and decoy.replacement.schedule_letter == letter
        for decoy in plan.decoys
    )


def _touched(plan: ContractPlan, letter: str) -> bool:
    """True when the schedule is restated (_restated), or a registered amendment replaces one of its lines (an item
    price change) or states the pack of one of its items (a pack-size change)."""
    if _restated(plan, letter):
        return True
    items = {row.item for row in plan.schedule(letter).rows if isinstance(row, PriceRow)}
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ItemPriceChange) and change.schedule_letter == letter:
                return True
            if isinstance(change, PackSizeChange) and change.item in items:
                return True
    return False


def _tiered_items(plan: ContractPlan) -> set[str]:
    tables = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    return {item.item_number for table in tables for item in plan.covered_items(table)}


def free_goods(plan: ContractPlan, reserved: Mapping[str, str]) -> tuple[CatalogItem, ...]:
    """The vendor's goods items that no tier table prices and nothing holds: what its cases and background draw."""
    tiered = _tiered_items(plan)
    return tuple(item for item in plan.catalog if item.item_number not in tiered and item.item_number not in reserved)


def _unheld(reserved: Mapping[str, str]) -> dict[str, str]:
    """The reservations without the ones reserve_spread_items made (a placement reads its own items as free)."""
    owners = set(OWNERS.values())
    return {number: owner for number, owner in reserved.items() if owner not in owners}


def _renumbered_freely(row: ScheduleRow, claims: frozenset[str], reserved: Mapping[str, str]) -> bool:
    """True for a row that may follow a moved row and take the number before its own: no case bills or cites it.

    A service row that no task holds (only near miss N5 bills a service line,
    and it holds its vendor's services) and, on a vendor whose tasks claim no
    tier table, a background tier row (no case bills a tiered item there; its
    heading "Volume pricing (row N)" then names N - 1).
    """
    if isinstance(row, TierRow):
        return TIER_TABLE not in claims
    return isinstance(row, PriceRow) and row.item.is_service and row.item.item_number not in reserved


def line_goods(plan: ContractPlan, claims: frozenset[str], reserved: Mapping[str, str]) -> tuple[CatalogItem, ...]:
    """The goods items a spread line-referenced schedule can line, in schedule and row order.

    Each is free (free_goods: untiered, held by nothing) and priced by a row
    of a schedule that is neither line-referenced nor touched (_touched) and
    holds no "Further products" section, keeps another price row once the
    item leaves, and has only rows of items that no case bills or cites after
    the item's row (_renumbered_freely), so no row of a billable item changes
    its number.
    """
    free = {item.item_number for item in free_goods(plan, reserved)}
    found: list[CatalogItem] = []
    for schedule in plan.price_schedules:
        if schedule.line_referenced or schedule.further_products or _touched(plan, schedule.letter):
            continue
        priced = [row for row in schedule.rows if isinstance(row, PriceRow)]
        if len(priced) < 2:
            continue
        for index, row in enumerate(schedule.rows):
            if not isinstance(row, PriceRow) or row.item.item_number not in free:
                continue
            if all(_renumbered_freely(later, claims, reserved) for later in schedule.rows[index + 1 :]):
                found.append(row.item)
    return tuple(found)


def further_goods(
    plan: ContractPlan, claims: frozenset[str], reserved: Mapping[str, str]
) -> tuple[tuple[str, tuple[CatalogItem, ...]], ...]:
    """The goods items a spread "Further products" section can hold, by schedule letter, in schedule order.

    A schedule qualifies when it is neither line-referenced nor touched
    (_touched), holds no "Further products" section yet, holds at least two
    price rows (one stays in "Unit prices"), and holds a tier row only when
    the vendor's tasks claim no tier table (the new section renumbers the
    tier sections after it). Its items are its free goods (free_goods).
    """
    free = {item.item_number for item in free_goods(plan, reserved)}
    found: list[tuple[str, tuple[CatalogItem, ...]]] = []
    for schedule in plan.price_schedules:
        if schedule.line_referenced or schedule.further_products or _touched(plan, schedule.letter):
            continue
        if TIER_TABLE in claims and any(isinstance(row, TierRow) for row in schedule.rows):
            continue
        priced = [row for row in schedule.rows if isinstance(row, PriceRow)]
        items = tuple(row.item for row in priced if row.item.item_number in free)
        if items and len(priced) >= 2:
            found.append((schedule.letter, items))
    return tuple(found)


# The reservation step (before stage I's hooks) ----------------------------------------------------------------------


def reserve_spread_items(
    world: WorldBuild,
    tasks: tuple[PlannedTask, ...],
    sequences: tuple[PlannedSequence, ...],
    stream: Stream,
) -> None:
    """Hold the goods items of the spread line-referenced schedules and "Further products" sections (D73, D74).

    build._build_attempt calls it once per attempt after every contract phase
    and before stage I's hooks, with the tasks and sequences the attempt
    plants and Stream(<attempt seed>, RESERVATION_STREAM). For each goods
    construct, in GOODS_CONSTRUCTS order, the missing number of vendors
    (spread_target less the vendors without the class that carry it already)
    is sampled, in code order, from the vendors without its classes that can
    take it and keep MIN_FREE_GOODS free goods; a vendor takes one construct
    at most. A vendor drawn for a line-referenced schedule holds one goods
    item of line_goods; one drawn for "Further products" holds FURTHER_ITEMS
    goods items of one schedule of further_goods, never all of that
    schedule's price rows. The items are held under OWNERS[construct]; the
    plans do not change. Fewer candidates than missing vendors leave the share
    short, which the world check judges in a complete world.
    """
    classes = vendor_classes(tasks, sequences)
    taken: set[str] = set()
    for construct in GOODS_CONSTRUCTS:
        shares = construct_shares(world.plans, classes, construct)
        missing = spread_target(shares) - shares.without_carrying
        if missing <= 0:
            continue
        users = USER_CLASSES[construct]
        lines: dict[str, tuple[CatalogItem, ...]] = {}
        further: dict[str, tuple[tuple[str, tuple[CatalogItem, ...]], ...]] = {}
        for code in sorted(world.plans):
            plan = world.plans[code]
            if classes.get(code, frozenset()) & users or carries(plan, construct) or code in taken:
                continue
            held = world.reservations.get(code, {})
            if len(free_goods(plan, held)) - 1 < MIN_FREE_GOODS:
                continue
            claims = world.claims.get(code, frozenset())
            if construct == LINES:
                found = line_goods(plan, claims, held)
                if found:
                    lines[code] = found
            else:
                options = further_goods(plan, claims, held)
                if options:
                    further[code] = options
        eligible = sorted(lines) if construct == LINES else sorted(further)
        child = stream.child(construct.replace("_", "-"))
        for code in sorted(child.sample(eligible, min(missing, len(eligible)))):
            draw = child.child(code)
            held = world.reservations.setdefault(code, {})
            if construct == LINES:
                items = [draw.choice(lines[code])]
            else:
                letter, candidates = draw.choice(further[code])
                priced = sum(isinstance(row, PriceRow) for row in world.plans[code].schedule(letter).rows)
                room = len(free_goods(world.plans[code], held)) - MIN_FREE_GOODS
                count = min(draw.randint(*FURTHER_ITEMS), len(candidates), priced - 1, room)
                items = draw.sample(candidates, count)
            for item in items:
                held[item.item_number] = OWNERS[construct]
            taken.add(code)


def held_items(plan: ContractPlan, reserved: Mapping[str, str], construct: str) -> tuple[CatalogItem, ...]:
    """The goods items that reserve_spread_items holds on this vendor for the construct, in catalog order."""
    return tuple(item for item in plan.catalog if reserved.get(item.item_number) == OWNERS[construct])


# Placements -----------------------------------------------------------------------------------------------------


def _row_of(schedule: SchedulePlan, item: CatalogItem) -> int | None:
    return next(
        (index for index, row in enumerate(schedule.rows) if isinstance(row, PriceRow) and row.item == item), None
    )


def line_referenced_placement(
    plan: ContractPlan, item: CatalogItem, claims: frozenset[str], reserved: Mapping[str, str]
) -> ContractPlan | None:
    """The plan with the goods item moved into a line-referenced schedule of its own, or None.

    None unless the item is one of line_goods (read with the items that
    reserve_spread_items held counted as free). The new schedule takes the
    next free letter and the effective date of the schedule the item leaves,
    which keeps every other row in order. An agreement that priced from "the
    schedule in force under Section 4", which names one price schedule,
    prices from every price schedule "as amended" instead (Section 4.2 then
    points to each; the clause draws one wording either way, so no later
    section of the agreement changes its words).
    """
    if item not in line_goods(plan, claims, _unheld(reserved)):
        return None
    home = plan.schedule_of_item(item)
    index = _row_of(home, item)
    if index is None:
        return None
    own = SchedulePlan(_next_letter(plan), home.effective_from, (home.rows[index],), line_referenced=True)
    left = replace(home, rows=(*home.rows[:index], *home.rows[index + 1 :]))
    schedules = tuple(left if schedule == home else schedule for schedule in plan.schedules)
    agreement = replace(plan.agreement, pricing_phrase="as_amended")
    return replace(plan, agreement=agreement, schedules=(*schedules, own))


def further_products_placement(
    plan: ContractPlan, items: Sequence[CatalogItem], claims: frozenset[str], reserved: Mapping[str, str]
) -> ContractPlan | None:
    """The plan with the goods items moved into a "Further products" section of their schedule, or None.

    None unless every item is among one schedule's further_goods (read with
    the items that reserve_spread_items held counted as free) and the items
    leave a price row in "Unit prices". Rows keep their order and numbers;
    the section lists the items in row order.
    """
    if not items:
        return None
    options = dict(further_goods(plan, claims, _unheld(reserved)))
    letter = plan.schedule_of_item(items[0]).letter
    if letter not in options or not set(items) <= set(options[letter]):
        return None
    schedule = plan.schedule(letter)
    priced = [row for row in schedule.rows if isinstance(row, PriceRow)]
    if len(set(items)) >= len(priced):
        return None
    numbers = tuple(row.item.item_number for row in priced if row.item in items)
    changed = replace(schedule, further_products=numbers)
    return replace(plan, schedules=tuple(changed if other == schedule else other for other in plan.schedules))


def _free_amendment_number(plan: ContractPlan) -> int:
    taken = {amendment.number for amendment in plan.amendments}
    taken |= {decoy.number for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)}
    return next(number for number in range(1, 10) if number not in taken)


def terms_kinds(plan: ContractPlan, claims: frozenset[str]) -> tuple[str, ...]:
    """The kinds of terms schedule ("payment", "freight") the vendor can take; empty when it can take none.

    The vendor holds no terms schedule yet. A kind needs no amendment that
    replaces the agreement section the schedule would take over, and no task
    or session of the vendor that claims the term it moves: payment terms
    (PAYMENT_TERMS) for a payment-terms schedule, the billability of charges
    (CHARGE_TERMS) for a freight-terms schedule, so no case of the vendor
    reads the moved term. A kind that is restated (RESTATED_KINDS) also needs
    room for the restating amendment (at most 3 registered amendments per
    contract). Whether the vendor may take one at all is pointer_vendors'
    question (ruling D72), which the hook asks first.
    """
    if plan.terms_schedules:
        return ()
    changes = [change for amendment in plan.amendments for change in amendment.changes]
    room = len(plan.amendments) < MAX_AMENDMENTS
    replaced = {"payment": PaymentTermsChange, "freight": FreightTermsChange}
    claimed = {"payment": PAYMENT_TERMS, "freight": CHARGE_TERMS}
    return tuple(
        kind
        for kind in ("payment", "freight")
        if claimed[kind] not in claims
        and not any(isinstance(change, replaced[kind]) for change in changes)
        and (room or kind not in RESTATED_KINDS)
    )


def allowed_terms_kinds(
    plan: ContractPlan, claims: frozenset[str], *, hosts_c05: bool, pointer: bool
) -> tuple[str, ...]:
    """The kinds of terms schedule the hook may place on the vendor: terms_kinds, as ruling D72 leaves them.

    None on a vendor that hosts a C05 task (no terms schedule and no
    restatement); on another pointer vendor (pointer_vendors) only the kinds
    that are never restated (not in RESTATED_KINDS: a payment-terms schedule),
    so no amendment is added there; elsewhere every kind of terms_kinds.
    """
    if hosts_c05:
        return ()
    return tuple(kind for kind in terms_kinds(plan, claims) if not pointer or kind not in RESTATED_KINDS)


def terms_schedule_placement(plan: ContractPlan, kind: str, calendar: WorldCalendar, stream: Stream) -> ContractPlan:
    """The plan with its payment or freight terms in a terms schedule; a freight-terms schedule is restated.

    The schedule takes the next free letter and the agreement's effective
    date. A kind of RESTATED_KINDS is restated by reference with the same
    terms by an amendment that takes the next free number, is registered and
    countersigned, and takes effect on a day of the task window drawn from
    the stream.
    """
    agreement = plan.agreement
    row = PaymentTermsRow(agreement.payment) if kind == "payment" else FreightTermsRow(agreement.freight)
    letter = _next_letter(plan)
    schedule = SchedulePlan(letter, agreement.effective_from, (row,))
    if kind not in RESTATED_KINDS:
        return replace(plan, schedules=(*plan.schedules, schedule))
    first = max(calendar.tasks_start, agreement.effective_from + timedelta(days=1))
    day = first + timedelta(days=stream.randint(0, (calendar.tasks_end - first).days))
    restatement = ScheduleReplacement(letter, (row,), by_reference=True)
    amendment = AmendmentPlan(_free_amendment_number(plan), day, True, (restatement,))
    return replace(plan, schedules=(*plan.schedules, schedule), amendments=(*plan.amendments, amendment))


# The hook --------------------------------------------------------------------------------------------------------


def spread_constructs(
    world: WorldBuild,
    plan: Plan,
    tasks: tuple[PlannedTask, ...],
    sequences: tuple[PlannedSequence, ...],
    stream: Stream,
) -> None:
    """Place the held goods constructs, then terms schedules on vendors without their classes (spread_target).

    plan is the whole plan of the attempt; tasks and sequences are the ones the
    build plants (every one in a complete run, the selected classes' and
    sequence kinds' in a development run), and their classes decide which
    vendors host a construct's classes. In vendor code order, every vendor
    whose items reserve_spread_items held for a line-referenced schedule
    takes it (line_referenced_placement), then every vendor whose items it
    held for "Further products" takes that section
    (further_products_placement); a held item that cannot be placed is a
    ScenarioError. Then the missing number of terms schedules is placed on
    vendors without the terms classes that can take a kind
    (allowed_terms_kinds, with pointer_vendors computed before any
    placement), drawn from the child stream "terms-schedule"
    (_place_terms); a vendor that cannot take one is passed over, so the
    share may fall short (check_spread_constructs judges complete worlds). A
    refusal of the contract plan (ValueError) or a ScenarioError stops the
    attempt (build._stage_i).
    """
    del plan
    classes = vendor_classes(tasks, sequences)
    codes = sorted(world.plans)
    claims = {code: world.claims.get(code, frozenset()) for code in codes}
    reserved = {code: world.reservations.get(code, {}) for code in codes}
    pointers = pointer_vendors(world.plans, classes, tasks)
    for code in codes:
        items = held_items(world.plans[code], reserved[code], LINES)
        if not items:
            continue
        [item] = items
        placed = line_referenced_placement(world.plans[code], item, claims[code], reserved[code])
        if placed is None:
            raise ScenarioError(f"{code} cannot line its held item {item.item_number} in a schedule of its own")
        world.plans[code] = placed
    for code in codes:
        items = held_items(world.plans[code], reserved[code], FURTHER)
        if not items:
            continue
        moved = further_products_placement(world.plans[code], items, claims[code], reserved[code])
        if moved is None:
            numbers = [item.item_number for item in items]
            raise ScenarioError(f"{code} cannot move its held items {numbers} to {FURTHER_PRODUCTS}")
        world.plans[code] = moved
    shares = construct_shares(world.plans, classes, TERMS)
    missing = spread_target(shares) - shares.without_carrying
    if missing <= 0:
        return
    users = USER_CLASSES[TERMS]
    c05 = {task.vendor_code for task in tasks if task.class_id == "C05"}
    kinds = {
        code: allowed_terms_kinds(world.plans[code], claims[code], hosts_c05=code in c05, pointer=code in pointers)
        for code in codes
        if not classes.get(code, frozenset()) & users and not carries(world.plans[code], TERMS)
    }
    _place_terms(world, classes, kinds, missing, stream.child(TERMS.replace("_", "-")))


def _place_terms(
    world: WorldBuild,
    classes: Mapping[str, frozenset[str]],
    kinds: Mapping[str, tuple[str, ...]],
    missing: int,
    stream: Stream,
) -> None:
    """Terms schedules on missing vendors, payment and freight in the proportion of the class terms schedules.

    kinds maps each vendor without the classes and without a terms schedule
    to the kinds it may take (allowed_terms_kinds). The class terms schedules
    are those of the vendors with the classes; with none, the kinds split
    evenly. The payment share of the missing number is rounded half up; a kind
    that runs out of vendors leaves its rest to the other kind.
    """
    users = USER_CLASSES[TERMS]
    payment = freight = 0
    for code in sorted(world.plans):
        if classes.get(code, frozenset()) & users:
            payment += world.plans[code].payment_terms_schedule is not None
            freight += world.plans[code].freight_terms_schedule is not None
    if payment + freight == 0:
        payment = freight = 1
    wanted = (2 * payment * missing + payment + freight) // (2 * (payment + freight))
    eligible = [code for code in sorted(kinds) if kinds[code]]
    order = stream.child("vendors").shuffled(eligible)
    chosen: dict[str, str] = {}
    for kind, count in (("payment", wanted), ("freight", missing - wanted)):
        for code in order:
            if count == 0:
                break
            if code not in chosen and kind in kinds[code]:
                chosen[code] = kind
                count -= 1
    for code in order:
        if len(chosen) >= missing:
            break
        if code not in chosen:
            chosen[code] = kinds[code][0]
    for code in sorted(chosen):
        world.plans[code] = terms_schedule_placement(
            world.plans[code], chosen[code], world.calendar, stream.child(f"restatement/{code}")
        )


# The world check -------------------------------------------------------------------------------------------------


def _cases_by_vendor(generated: "GeneratedWorld") -> dict[str, list["BuiltCase"]]:
    found: dict[str, list[BuiltCase]] = {}
    for built in generated.tasks:
        found.setdefault(built.task.vendor_code, []).append(built.case)
    for sequence in generated.sequences:
        for case in sequence.sessions:
            found.setdefault(case.params.vendor_code, []).append(case)
    return found


def spread_documents(generated: "GeneratedWorld", code: str, construct: str) -> tuple[set[str], set[str], set[str]]:
    """What a construct occupies in one vendor's corpus: (document ids, section ids, item numbers).

    Line-referenced: every line-referenced schedule's document and the items
    it lines. "Further products": each such section and its items. Terms
    schedule: each terms schedule's document and every amendment that restates
    it.
    """
    plan = generated.world.plans[code]
    corpus = generated.corpus
    documents: set[str] = set()
    sections: set[str] = set()
    items: set[str] = set()
    for schedule in plan.schedules:
        document = corpus.document_by_label(code, schedule_label(schedule.letter)).document_id
        if construct == LINES and not schedule.is_terms_schedule and schedule.line_referenced:
            documents.add(document)
            items |= {item.item_number for _, item in plan.lines(schedule)}
        elif construct == FURTHER and schedule.further_products:
            sections |= {
                section.section_id
                for section in corpus.sections
                if section.document_id == document and section.heading == FURTHER_PRODUCTS
            }
            items |= set(schedule.further_products)
        elif construct == TERMS and schedule.is_terms_schedule:
            documents.add(document)
            for amendment in plan.amendments:
                if any(
                    isinstance(change, ScheduleReplacement) and change.schedule_letter == schedule.letter
                    for change in amendment.changes
                ):
                    documents.add(corpus.document_by_label(code, amendment_label(amendment.number)).document_id)
    return documents, sections, items


def _share_problems(shares: ConstructShares) -> list[str]:
    """The share rule of a complete world: the share without the classes is not 0 and within SHARE_MARGIN."""
    problems = []
    share_with, share_without = shares.share_with, shares.share_without
    if share_without is not None and share_without == 0:
        problems.append(f"no vendor without the classes of {shares.construct} carries it")
    if share_with is not None and share_without is not None and abs(share_with - share_without) > SHARE_MARGIN:
        problems.append(
            f"{shares.construct}: {shares.without_carrying} of {shares.without_class} vendors without its classes "
            f"carry it against {shares.with_carrying} of {shares.with_class} with them, more than {SHARE_MARGIN} apart"
        )
    return problems


def spread_problems(generated: "GeneratedWorld") -> list[str]:
    """Every breach of the spread rules in a finished world, as messages (check_spread_constructs)."""
    tasks = [built.task for built in generated.tasks]
    classes = vendor_classes(tasks, (built.sequence for built in generated.sequences))
    plans = generated.world.plans
    cases = _cases_by_vendor(generated)
    problems = []
    for construct in CONSTRUCTS:
        if generated.complete:
            problems += _share_problems(construct_shares(plans, classes, construct))
            if construct in GOODS_CONSTRUCTS:
                problems += _share_problems(goods_shares(plans, classes, construct))
        users = USER_CLASSES[construct]
        for code in sorted(plans):
            if classes.get(code, frozenset()) & users or not carries(plans[code], construct):
                continue
            documents, sections, items = spread_documents(generated, code, construct)
            if construct in GOODS_CONSTRUCTS:
                services = sorted(items & {item.item_number for item in plans[code].services})
                if services:
                    problems.append(f"the spread {construct} of {code} holds service items {services}, not goods only")
            for case in cases.get(code, []):
                billed = {line.get("item_number") for line in _lines(case.invoice)}
                for number in sorted(items & {number for number in billed if isinstance(number, str)}):
                    problems.append(f"{case.label} bills item {number}, which the spread {construct} of {code} holds")
                for need in case.evaluation.needs:
                    if need.section.document_id in documents or need.section.section_id in sections:
                        problems.append(
                            f"{case.label} need {need.need_id} lies in the spread {construct} of {code} "
                            f"(section {need.ref.section_number})"
                        )
    c05 = {task.vendor_code for task in tasks if task.class_id == "C05"}
    pointers = pointer_vendors(plans, classes, tasks)
    for code in sorted(c05 | pointers):
        if classes.get(code, frozenset()) & USER_CLASSES[TERMS]:
            continue
        restated = [
            schedule.letter
            for schedule in plans[code].terms_schedules
            if ("payment" if isinstance(schedule.rows[0], PaymentTermsRow) else "freight") in RESTATED_KINDS
        ]
        if code in c05 and plans[code].terms_schedules:
            problems.append(f"{code} hosts a C05 task and carries a spread {TERMS}")
        elif restated:
            problems.append(
                f"{code} carries a restated spread {TERMS}, but a case of it reaches its clause through a pointer"
            )
    return problems


def _lines(invoice: Mapping[str, object]) -> list[Mapping[str, object]]:
    lines = invoice.get("lines")
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


def check_spread_constructs(generated: "GeneratedWorld", view: WorldView) -> None:
    """Refuse a world whose spread constructs miss their shares or touch a case (stage I, SPEC H3 and H5).

    In a complete world, for each construct, the share of vendors without its
    classes that carry it is not 0 and lies within SHARE_MARGIN of the share
    of vendors with them, and so do the shares of vendors whose Section 4.2
    defines a goods line and whose "Further products" section holds a goods
    item (goods_shares; ruling D73). In every world, on a vendor without the
    classes that carries a construct, a line-referenced schedule or "Further
    products" section holds no service item, no case bills an item the
    construct holds and no evidence need of a case has its governing section
    in it (SPEC 4.6 Pointer documents: a pointer document holds no governing
    section of a single-hop need; here, of no need at all); and, on a vendor
    without the terms classes, no C05 host carries a terms schedule and no
    other pointer vendor (pointer_vendors) a restated one (ruling D72).
    """
    del view
    problems = spread_problems(generated)
    if problems:
        raise GenerationError(f"stage I spread: {problems[0]}")


CLASS_CHECKS[CHECK_NAME] = check_spread_constructs
