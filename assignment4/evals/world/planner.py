"""The task plan: which tasks a world holds, their drawn parameters, vendors, personas, batches and sequences.

Serves test-set specification (SPEC) 6.0 (quotas: 42 variants, 10 tasks per
class; C01-c takes 5 distinct near-miss kinds of the 8), 5.1 (total bands,
line counts dealt 30/45/25 percent, invoice dates spread over the months,
contract references printed in exactly half the tasks and half the sequence
cases, delivery notes printed in about half except C09-c, layouts), 5.4
(cover notes exactly 60/25/15 percent in each population, clerk
instructions), P19 (each vendor hosts exactly 3 tasks
of 3 different classes), P31 (3 batches of 40 tasks with 40 distinct vendors
each, an order within each batch), 6.9 (2 to 6 open POs of a C09 task's
vendor: the open orders of the vendor's tasks and sequence role stay within 6,
and the background history gets an allowance of the rest), 7.1 and P35 (30
vendor-disjoint sequences: 22 S-POS, 4 S-OTHER with two vendors each, whose
vendors share their main product group, the item family; 4 S-STALE; 34
vendors) and 10.1, Variant A, A2 (P26: every vendor cooperative or stubborn,
the vendors of the vendor-record tasks split between the two within 1, and
so the vendors of the session-1 cases that need vendor records).

The planner takes no class code: it reads each variant's VariantNeeds (what it
needs from its vendor: exclusive contract features, amendments, line counts,
a second product group, whether it can sit near an effective date, the open
orders it plants, the variants it shares a vendor with only when the vendor's
main group comes in several pack units) through the needs callback, and
assigns tasks to vendors so that no two tasks of a vendor claim one feature
and no vendor holds more than 3 registered amendments. Task and sequence ids
are assigned in a shuffled order, so an id says nothing about a class (rule
H3). Every draw comes from a stream of the master seed with a fixed label; the
development set is the same plan drawn with the development seed (SPEC P02).
"""

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS
from evals.world.contracts import MAX_AMENDMENTS
from evals.world.foundations import main_groups
from evals.world.ids import vendor_code
from evals.world.names import product_group
from evals.world.rng import Stream
from evals.world.spec_tables import (
    BACKGROUND_OPEN_ORDERS,
    BAND_BASIS_POINTS,
    BATCH_COUNT,
    BELOW_PER_CLASS,
    BOUNDARY_TASKS,
    C01_C_BELOW,
    C04_MULTI_HOP,
    CASE_DATE_OFFSET,
    CLERK_INSTRUCTIONS,
    COVER_NOTE_COUNTS,
    LINE_BUCKET_SHARES,
    LINE_BUCKETS,
    LINE_COUNT_WEIGHTS,
    NEAR_MISS_DRAWN,
    OPEN_ORDER_CLASS,
    OPEN_ORDERS,
    SEQUENCE_ROWS,
    SEQUENCE_TABLE,
    SESSION_PLANNED_LINES,
    SET_PERSONAS,
    TASK_COUNT,
    TASKS_PER_VENDOR,
    VARIANT_ROWS,
    VARIANT_TABLE,
    SequenceRow,
)
from evals.world.vendor_side import draw_persona

ASSIGNMENT_ATTEMPTS = 200

# Vendor-level contract features a task may claim (VariantNeeds.claims): its
# payment terms, the billability of its charges, a tier table, a price
# document it restates by amendment, and the vendor's bank account.
PAYMENT_TERMS = "payment_terms"
CHARGE_TERMS = "charge_terms"
TIER_TABLE = "tier_table"
PRICE_DOCUMENT = "price_document"
BANK_ACCOUNT = "bank_account"
CLAIMS = frozenset({PAYMENT_TERMS, CHARGE_TERMS, TIER_TABLE, PRICE_DOCUMENT, BANK_ACCOUNT})


class PlanError(ValueError):
    """The plan cannot be drawn: the needs of the tasks cannot all be met in one world."""


@dataclass(frozen=True)
class VariantNeeds:
    """What a variant needs from its vendor, known before the world exists (the planner reads it).

    claims: vendor-level contract features the task sets, such as its payment
    terms; no two tasks or sequences of one vendor claim the same feature.
    amendments: the registered amendments the task may add to its vendor's
    contract; a vendor holds at most 3 (coordinator decision on SPEC 3.1).
    lines: the goods-line counts the variant allows (SPEC 5.1 draws within).
    second_group: the vendor needs a second product group, and so a second
    price schedule, so that other tasks find items the variant leaves alone.
    A variant that holds its vendor's service items (near miss N5) asks for
    one too, so that a goods item stays free of every case for the vendor's
    background credit memo (coordinator decisions D36 and D54). The plan
    carries it to the vendor (VendorPlan.second_group); foundations draws
    every vendor's second group and its chance of one whatever the plan
    asks, so a vendor that drew a second group anyway keeps the same world.
    boundary: the variant can place its invoice date within 3 days of the
    effective date of a document that governs it (SPEC 5.1, Dates).
    facets: kinds that the variant's tasks take one each, such as the three
    kinds of wrong PO number of C09-b (SPEC 6.9: one task for each kind);
    the planner deals them to the variant's tasks in a drawn order (in turn
    when the variant has more tasks than kinds), and each task reads its own
    as PlannedTask.facet.
    open_orders: the most purchase orders that are open in the finished world
    which a task (or a sequence role) plants on its vendor: its compared
    orders and any other open order it creates (SPEC 6.9: a C09 task's vendor
    has 2 to 6 open POs). On a vendor that hosts a C09 task the planner keeps
    the sum over the vendor's tasks and sequence role at most 6, and the
    background history plants at most what is left, up to 2
    (VendorPlan.open_order_allowance).
    several_units_with: variants whose tasks may share the vendor only when
    its main product group comes in several pack units (an each group, not
    a kg or m group, vocab.UNIT_PAIRS). A sequence role names the variants
    whose contract text can close the one pack unit of a kg or m family to
    the trusted fact the role leaves (SPEC 3.4.2), so that its vendor keeps
    a family with a pack unit they cannot all close.
    """

    claims: frozenset[str] = frozenset()
    amendments: int = 0
    lines: tuple[int, int] = (1, 6)
    second_group: bool = False
    boundary: bool = False
    facets: tuple[str, ...] = ()
    open_orders: int = 1
    several_units_with: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.claims <= CLAIMS:
            raise PlanError(f"unknown claims {sorted(self.claims - CLAIMS)}")
        if not 0 <= self.amendments <= MAX_AMENDMENTS or not 1 <= self.lines[0] <= self.lines[1] <= 6:
            raise PlanError("a variant adds 0 to 3 amendments and bills 1 to 6 lines")
        if len(set(self.facets)) != len(self.facets):
            raise PlanError("a variant's facets are distinct")
        if not 0 <= self.open_orders <= OPEN_ORDERS[1]:
            raise PlanError(f"a variant plants 0 to {OPEN_ORDERS[1]} open purchase orders on its vendor")
        known = {variant for variants in vocab.VARIANTS.values() for variant in variants}
        if not self.several_units_with <= known:
            raise PlanError(f"unknown variants {sorted(self.several_units_with - known)}")


type NeedsOf = Callable[[str, str, str | None], VariantNeeds]
type SequenceNeedsOf = Callable[[str, int], VariantNeeds]


@dataclass(frozen=True)
class CaseParameters:
    """The parameters of one invoice case drawn independently of its class (SPEC 5.1, 5.4).

    line_count is the planned count of goods and service lines; the class
    module bills a count in the same bucket of SPEC 5.1 (the invariants check
    it), and the task metadata records the billed count and the planned bucket.
    """

    task_id: str
    vendor_code: str
    band: str
    total_range: tuple[int, int]
    line_count: int
    invoice_date: date
    case_offset: int
    received_offset: int
    prints_contract_reference: bool
    prints_delivery_notes: bool
    cover_note_kind: str
    clerk_instruction: str
    layout: str

    def to_json(self) -> JsonObject:
        return {
            "vendor_code": self.vendor_code,
            "total_band": self.band,
            "total_range_cents": [self.total_range[0], self.total_range[1]],
            "planned_line_count": self.line_count,
            "planned_invoice_date": self.invoice_date.isoformat(),
            "planned_case_offset_days": self.case_offset,
            "planned_received_offset_days": self.received_offset,
            "prints_contract_reference": self.prints_contract_reference,
            "prints_delivery_notes": self.prints_delivery_notes,
            "cover_note_kind": self.cover_note_kind,
            "clerk_instruction": self.clerk_instruction,
            "layout": self.layout,
        }


@dataclass(frozen=True)
class PlannedTask:
    """One single-session task of the plan: class, variant, near miss, case parameters, batch and position.

    facet is the kind the planner dealt the task from its variant's
    VariantNeeds.facets (C09-b: the kind of wrong PO number), else None.
    """

    set_label: str
    class_id: str
    variant: str
    near_miss: str | None
    case: CaseParameters
    near_effective_date: bool
    hop: str | None
    batch: int
    position: int
    constraints: JsonObject = field(default_factory=dict)
    facet: str | None = None

    @property
    def task_id(self) -> str:
        return self.case.task_id

    @property
    def vendor_code(self) -> str:
        return self.case.vendor_code

    def to_json(self) -> JsonObject:
        """Every drawn parameter, for the task metadata (contract 10.1)."""
        document: JsonObject = {
            **self.case.to_json(),
            "near_effective_date": self.near_effective_date,
            "planned_hop_class": self.hop,
        }
        if self.constraints:
            document["constraints"] = self.constraints
        return document


@dataclass(frozen=True)
class PlannedSequence:
    """One two-session sequence: its kind, its vendors and the case parameters of both sessions.

    rank is the sequence's index among the plan's sequences of its kind, in
    id order (0 for the first); S-OTHER deals its pack units by it
    (coordinator decision D41). kind_vendors names the first vendor of every
    sequence of its kind, in rank order (kind_vendors[rank] is vendors[0]);
    S-POS deals its each units by the units its earlier sequences chose
    (coordinator decision D62).
    """

    sequence_id: str
    kind: str
    vendors: tuple[str, ...]
    sessions: tuple[CaseParameters, CaseParameters]
    rank: int = 0
    kind_vendors: tuple[str, ...] = ()


@dataclass(frozen=True)
class VendorPlan:
    """What the plan asks of one vendor's contract and history.

    claims, amendments and second_group: the features its tasks claim, the
    amendments they add and a second product group. open_order_allowance:
    the most open orders the vendor's background history plants (SPEC 6.9;
    VariantNeeds.open_orders).
    """

    vendor_code: str
    claims: tuple[str, ...]
    amendments: int
    second_group: bool
    open_order_allowance: int = BACKGROUND_OPEN_ORDERS


@dataclass(frozen=True)
class Plan:
    """The whole plan of a world; personas maps every vendor code to its persona (SPEC 10.1, A2)."""

    profile: str
    set_label: str
    master_seed: int
    tasks: tuple[PlannedTask, ...]
    sequences: tuple[PlannedSequence, ...]
    batches: tuple[tuple[str, ...], ...]
    vendors: tuple[VendorPlan, ...]
    personas: Mapping[str, str] = field(default_factory=dict)

    def task(self, task_id: str) -> PlannedTask:
        return next(task for task in self.tasks if task.task_id == task_id)


@dataclass
class _Slot:
    class_id: str
    variant: str
    near_miss: str | None
    needs: VariantNeeds
    band: str = "below"
    hop: str | None = None
    line_count: int = 1
    boundary: bool = False
    vendor: str = ""
    facet: str | None = None


@dataclass
class _VendorState:
    """What the vendor has taken so far; several_units: its main product group comes in several pack units."""

    classes: set[str] = field(default_factory=set)
    claims: set[str] = field(default_factory=set)
    amendments: int = 0
    load: int = 0
    second_group: bool = False
    open_orders: int = 0
    bounded: bool = False
    several_units: bool = True
    variants: set[str] = field(default_factory=set)
    several_units_with: set[str] = field(default_factory=set)

    def admits(self, class_id: str | None, needs: VariantNeeds, floor: int = 0, variant: str | None = None) -> bool:
        """Whether the vendor can take a task of class_id and variant (None: a sequence role) with these needs.

        On a vendor that hosts a C09 task, or takes one now, the open orders of
        its tasks and sequence role stay at most 6 (SPEC 6.9), counting floor
        for each task the vendor still has to take after this one: floor is the
        fewest open orders any task slot plants, so a vendor is never filled
        so far that its remaining tasks cannot follow. A vendor whose main
        group comes in one pack unit takes no task of a variant that its
        sequence role names in VariantNeeds.several_units_with, and no role
        that names a variant it hosts.
        """
        if class_id is not None and (self.load >= TASKS_PER_VENDOR or class_id in self.classes):
            return False
        if self.claims & needs.claims or self.amendments + needs.amendments > MAX_AMENDMENTS:
            return False
        if not self.several_units and (variant in self.several_units_with or needs.several_units_with & self.variants):
            return False
        if not (self.bounded or class_id == OPEN_ORDER_CLASS):
            return True
        remaining = TASKS_PER_VENDOR - self.load - (class_id is not None)
        return self.open_orders + needs.open_orders + floor * remaining <= OPEN_ORDERS[1]

    def take(self, needs: VariantNeeds, class_id: str | None, variant: str | None = None) -> None:
        if class_id is not None:
            self.classes.add(class_id)
            self.load += 1
            self.bounded = self.bounded or class_id == OPEN_ORDER_CLASS
        if variant is not None:
            self.variants.add(variant)
        self.claims |= needs.claims
        self.amendments += needs.amendments
        self.second_group = self.second_group or needs.second_group
        self.open_orders += needs.open_orders
        self.several_units_with |= needs.several_units_with

    def open_order_allowance(self) -> int:
        """The background's open orders: the room left under 6 on a C09 vendor, at most 2; 2 on any other vendor."""
        if not self.bounded:
            return BACKGROUND_OPEN_ORDERS
        return max(0, min(BACKGROUND_OPEN_ORDERS, OPEN_ORDERS[1] - self.open_orders))


def total_range(band: str) -> tuple[int, int]:
    """The invoice-total range of a band, in cents, both ends included (SPEC 5.1)."""
    low, high = BAND_BASIS_POINTS[band]
    threshold = CONSTANTS.individual_approval_threshold_cents
    return -(-threshold * low // 10_000), threshold * high // 10_000


def _line_count(stream: Stream, lines: tuple[int, int]) -> int:
    counts = [count for count in LINE_COUNT_WEIGHTS if lines[0] <= count <= lines[1]]
    return stream.weighted_choice(counts, [LINE_COUNT_WEIGHTS[count] for count in counts])


def _deal_line_counts(stream: Stream, slots: Sequence[_Slot]) -> None:
    """Line counts in the shares of SPEC 5.1: the buckets are dealt in exact shares, constrained slots first."""
    shares = [share * len(slots) // 100 for share in LINE_BUCKET_SHARES]
    shares[1] += len(slots) - sum(shares)
    pool = stream.shuffled([bucket for bucket, share in zip(LINE_BUCKETS, shares, strict=True) for _ in range(share)])
    order = stream.shuffled(list(slots))
    order.sort(key=lambda slot: slot.needs.lines == (1, 6))
    for slot in order:
        low, high = slot.needs.lines
        bucket = next((bucket for bucket in pool if bucket[0] <= high and bucket[1] >= low), None)
        if bucket is None:
            raise PlanError(f"no line-count bucket fits {slot.variant}")
        pool.remove(bucket)
        slot.line_count = stream.randint(max(low, bucket[0]), min(high, bucket[1]))


def _deck[T](stream: Stream, counts: Mapping[T, int]) -> list[T]:
    return stream.shuffled([value for value, count in counts.items() for _ in range(count)])


def _invoice_dates(stream: Stream, count: int, last: date = CALENDAR.tasks_end) -> list[date]:
    """Invoice dates spread over the months of the task window: one month deck, a uniform day in each."""
    months = []
    day = CALENDAR.tasks_start
    while day <= last:
        months.append(day)
        day = date(day.year + day.month // 12, day.month % 12 + 1, 1)
    deck = stream.shuffled(list(itertools.islice(itertools.cycle(months), count)))
    dates = []
    for first in deck:
        following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        span = (min(following, last + timedelta(days=1)) - first).days
        dates.append(first + timedelta(days=stream.randbelow(span)))
    return dates


def _case_parameters(
    stream: Stream,
    task_ids: Sequence[str],
    slots: Sequence[tuple[str, str, int, bool]],
    *,
    last_invoice_date: date = CALENDAR.tasks_end,
) -> list[CaseParameters]:
    """Case parameters for each (vendor, band, line count, prints delivery notes) slot, in task-id order."""
    count = len(task_ids)
    dates = _invoice_dates(stream.child("dates"), count, last_invoice_date)
    references = _deck(stream.child("contract-reference"), {True: count // 2, False: count - count // 2})
    notes_eligible = [index for index, slot in enumerate(slots) if slot[3]]
    printed = set(stream.child("delivery-notes").sample(notes_eligible, len(notes_eligible) // 2))
    shares = {kind: share * count // TASK_COUNT for kind, share in COVER_NOTE_COUNTS.items()}
    shares["empty"] += count - sum(shares.values())
    notes = _deck(stream.child("cover-notes"), shares)
    clerks = stream.child("clerk")
    layouts = stream.child("layouts").shuffled(list(itertools.islice(itertools.cycle(vocab.LAYOUT_IDS), count)))
    offsets = stream.child("offsets")
    result = []
    for index, (task_id, (vendor, band, lines, _)) in enumerate(zip(task_ids, slots, strict=True)):
        case_offset = offsets.randint(*CASE_DATE_OFFSET)
        result.append(
            CaseParameters(
                task_id=task_id,
                vendor_code=vendor,
                band=band,
                total_range=total_range(band),
                line_count=lines,
                invoice_date=dates[index],
                case_offset=case_offset,
                received_offset=offsets.randint(0, case_offset),
                prints_contract_reference=references[index],
                prints_delivery_notes=index in printed,
                cover_note_kind=notes[index],
                clerk_instruction="" if clerks.chance(1, 2) else clerks.choice(CLERK_INSTRUCTIONS),
                layout=layouts[index],
            )
        )
    return result


def _slots(stream: Stream, needs_of: NeedsOf) -> list[_Slot]:
    """The 120 task slots of SPEC 6.0 with their bands, C04 hop classes, line counts and boundary flags."""
    near_misses = stream.child("near-misses").sample(vocab.NEAR_MISS_KINDS, NEAR_MISS_DRAWN)
    slots: list[_Slot] = []
    for row in VARIANT_TABLE:
        for index in range(row.count):
            near_miss = near_misses[index] if row.variant == "C01-c" else None
            slots.append(_Slot(row.class_id, row.variant, near_miss, needs_of(row.class_id, row.variant, near_miss)))
    bands = stream.child("bands")
    for class_id in vocab.CLASSES:
        members = [slot for slot in slots if slot.class_id == class_id]
        if class_id == "C01":
            near_misses_slots = [slot for slot in members if slot.variant == "C01-c"]
            below = {id(slot) for slot in members if slot.variant == "C01-a"}
            below |= {id(slot) for slot in bands.sample(near_misses_slots, C01_C_BELOW)}
        else:
            below = {id(slot) for slot in bands.sample(members, bands.randint(*BELOW_PER_CLASS))}
        for slot in members:
            slot.band = "below" if id(slot) in below else "above"
    tiered = [slot for slot in slots if slot.class_id == "C04"]
    multi = {id(slot) for slot in stream.child("c04-hops").sample(tiered, C04_MULTI_HOP)}
    for slot in tiered:
        slot.hop = "multi" if id(slot) in multi else "single"
    _deal_line_counts(stream.child("lines"), slots)
    eligible = [slot for slot in slots if slot.needs.boundary]
    if len(eligible) < BOUNDARY_TASKS:
        raise PlanError(
            f"only {len(eligible)} variants can sit near an effective date; SPEC 5.1 needs {BOUNDARY_TASKS}"
        )
    for slot in stream.child("boundary").sample(eligible, BOUNDARY_TASKS):
        slot.boundary = True
    facets = stream.child("facets")
    for row in VARIANT_TABLE:
        members = [slot for slot in slots if slot.variant == row.variant and slot.needs.facets]
        if members:
            deck = facets.child(row.variant).shuffled(list(members[0].needs.facets))
            for index, slot in enumerate(members):
                slot.facet = deck[index % len(deck)]
    return slots


def _pack_unit_count(group: str) -> int:
    """How many pack units the items of a product group come in: 3 for an each group, 1 for kg (bag) or m (roll)."""
    base = product_group(group).base_uom
    return sum(unit == base for unit, _ in vocab.UNIT_PAIRS)


def _sequence_vendors(
    stream: Stream, vendors: Sequence[str], kinds: Sequence[SequenceRow], groups: Mapping[str, str]
) -> list[tuple[str, ...]] | None:
    """Distinct vendors for every sequence; a kind whose vendors share a main group takes them from one group.

    The kinds of SPEC 7.1 that compare two vendors' item families
    (SequenceRow.same_main_group, S-OTHER) are served first, each from the
    first vendor in a drawn order whose main group still has enough free
    vendors, a group whose items come in several pack units (the each groups)
    before one whose items come in one: the first vendor's trusted fact is
    keyed by vendor, item family and unit pair (SPEC 3.4.2), and a family of
    one pack unit is closed to it as soon as two other items of the family
    carry two factors in that unit. The other kinds then take the free
    vendors in the drawn order. None when the vendors run out.
    """
    free = stream.shuffled(list(vendors))
    chosen: dict[int, tuple[str, ...]] = {}
    for index, row in enumerate(kinds):
        if not row.same_main_group:
            continue
        picked: tuple[str, ...] | None = None
        for first in sorted(free, key=lambda code: _pack_unit_count(groups[code]) < 2):
            mates = [code for code in free if code != first and groups[code] == groups[first]]
            if len(mates) >= row.vendors - 1:
                picked = (first, *mates[: row.vendors - 1])
                break
        if picked is None:
            return None
        chosen[index] = picked
        free = [code for code in free if code not in picked]
    for index, row in enumerate(kinds):
        if index in chosen:
            continue
        if len(free) < row.vendors:
            return None
        chosen[index], free = tuple(free[: row.vendors]), free[row.vendors :]
    return [chosen[index] for index in range(len(kinds))]


def _assign(
    stream: Stream,
    slots: Sequence[_Slot],
    kinds: Sequence[SequenceRow],
    sequence_needs: Sequence[Sequence[VariantNeeds]],
    groups: Mapping[str, str],
) -> tuple[list[tuple[str, ...]], dict[str, _VendorState]]:
    """Vendors for the sequences and the task slots: 3 tasks of 3 classes per vendor, claims apart, <= 3 amendments.

    A vendor that hosts a C09 task keeps the open orders of its tasks and
    sequence role at most 6 (SPEC 6.9; VariantNeeds.open_orders), with room
    left for the tasks it has still to take (_VendorState.admits). A vendor
    whose main group comes in one pack unit takes no task of a variant that
    its sequence role names in VariantNeeds.several_units_with.
    """
    vendors = [vendor_code(slot) for slot in range(1, VENDOR_SLOTS + 1)]
    floor = min((slot.needs.open_orders for slot in slots), default=0)
    for attempt in range(ASSIGNMENT_ATTEMPTS):
        trial = stream.child(f"attempt/{attempt}")
        states = {code: _VendorState(several_units=_pack_unit_count(groups[code]) > 1) for code in vendors}
        sequence_vendors = _sequence_vendors(trial.child("sequences"), vendors, kinds, groups)
        if sequence_vendors is None:
            continue
        failed = False
        for chosen, needs in zip(sequence_vendors, sequence_needs, strict=True):
            for code, need in zip(chosen, needs, strict=True):
                if not states[code].admits(None, need):
                    failed = True
                states[code].take(need, None)
        order = trial.shuffled(list(range(len(slots))))
        order.sort(key=lambda index: -_weight(slots[index]))
        for index in order:
            if failed:
                break
            slot = slots[index]
            candidates = [
                code for code in vendors if states[code].admits(slot.class_id, slot.needs, floor, slot.variant)
            ]
            if not candidates:
                failed = True
                break
            lightest = min(states[code].load for code in candidates)
            slot.vendor = trial.choice([code for code in candidates if states[code].load == lightest])
            states[slot.vendor].take(slot.needs, slot.class_id, slot.variant)
        if not failed and all(state.load == TASKS_PER_VENDOR for state in states.values()):
            return sequence_vendors, states
    raise PlanError(f"no vendor assignment meets every task's needs after {ASSIGNMENT_ATTEMPTS} attempts")


def _weight(slot: _Slot) -> int:
    """How hard a slot is to place: claims first, then amendments, then a C09 task's open orders."""
    open_orders = slot.needs.open_orders if slot.class_id == OPEN_ORDER_CLASS else 0
    return len(slot.needs.claims) * 4 + slot.needs.amendments + open_orders


def _batches(stream: Stream, task_vendor: Mapping[str, str]) -> list[list[str]]:
    """3 batches with one task of each vendor; the order within each batch is drawn."""
    by_vendor: dict[str, list[str]] = {}
    for task_id, vendor in sorted(task_vendor.items()):
        by_vendor.setdefault(vendor, []).append(task_id)
    batches: list[list[str]] = [[] for _ in range(BATCH_COUNT)]
    for vendor in sorted(by_vendor):
        for batch, task_id in zip(batches, stream.child(f"vendor/{vendor}").shuffled(by_vendor[vendor]), strict=True):
            batch.append(task_id)
    return [stream.child(f"order/{index + 1}").shuffled(batch) for index, batch in enumerate(batches)]


def _balanced_groups(
    tasks: Sequence[PlannedTask], sequences: Sequence[PlannedSequence]
) -> tuple[frozenset[str], frozenset[str]]:
    """The vendor sets that SPEC 10.1 A2 splits evenly between the two personas.

    The vendors of the vendor-record tasks (the variants whose column VR of
    SPEC 6.0 is T: C09-c and C10-c) and the vendors of the session cases whose
    VR of 7.1 is T (session 1 of S-POS, and of S-OTHER, whose vendor A it is).
    """
    tasks_needing = frozenset(task.vendor_code for task in tasks if VARIANT_ROWS[task.variant].needs_vendor_records)
    sessions_needing = frozenset(
        params.vendor_code
        for sequence in sequences
        for params, row in zip(sequence.sessions, SEQUENCE_ROWS[sequence.kind].sessions, strict=True)
        if row.needs_vendor_records
    )
    return tasks_needing, sessions_needing


def _personas(
    stream: Stream, groups: Sequence[frozenset[str]], pinned: Mapping[str, str] | None = None
) -> dict[str, str]:
    """A persona for every vendor slot (SPEC 10.1, Variant A, A2; P26).

    Each group of groups is split between cooperative and stubborn within 1,
    all groups at once where a vendor is in several. The vendors are cut into
    cells by the groups they belong to; a drawn choice among the counts of
    cooperative vendors per cell that balance every group (or, with pinned
    personas that no count can balance, come closest) decides each cell's
    count, and a shuffled deck deals the cell's personas. pinned (the demo
    constraints only) keeps a vendor's persona and counts it in its groups;
    a pinned hostile vendor counts in neither persona. Every other vendor is
    drawn from cooperative and stubborn.
    """
    held = dict(pinned or {})
    cooperative, stubborn = SET_PERSONAS
    cells: dict[tuple[bool, ...], list[str]] = {}
    for slot in range(1, VENDOR_SLOTS + 1):
        code = vendor_code(slot)
        member = tuple(code in group for group in groups)
        if code not in held and any(member):
            cells.setdefault(member, []).append(code)
    signatures = sorted(cells, reverse=True)
    pinned_balance = [
        sum((held.get(code) == cooperative) - (held.get(code) == stubborn) for code in group) for group in groups
    ]

    def cost(counts: tuple[int, ...]) -> int:
        excess = 0
        for index, base in enumerate(pinned_balance):
            balance = base + sum(
                2 * count - len(cells[signature])
                for signature, count in zip(signatures, counts, strict=True)
                if signature[index]
            )
            excess += max(0, abs(balance) - 1)
        return excess

    options = list(itertools.product(*(range(len(cells[signature]) + 1) for signature in signatures)))
    lowest = min(cost(counts) for counts in options)
    counts = stream.child("counts").choice([counts for counts in options if cost(counts) == lowest])
    personas = dict(held)
    for signature, count in zip(signatures, counts, strict=True):
        members = cells[signature]
        label = "".join("1" if inside else "0" for inside in signature)
        deck = stream.child(f"cell/{label}").shuffled([cooperative] * count + [stubborn] * (len(members) - count))
        personas.update(zip(members, deck, strict=True))
    for slot in range(1, VENDOR_SLOTS + 1):
        code = vendor_code(slot)
        if code not in personas:
            personas[code] = draw_persona(stream.child(f"vendor/{code}"), SET_PERSONAS)
    return personas


def draw_plan(
    profile: str,
    master_seed: int,
    needs_of: NeedsOf,
    sequence_needs_of: SequenceNeedsOf,
) -> Plan:
    """The 120-task plan of a development, sealed or rerun world, with its 30 sequences.

    A rerun set is drawn exactly as the sealed set is: its own world, 120
    tasks and 30 sequences (SPEC 13.8, P45). The vendors of an S-OTHER
    sequence share their main product group (foundations.main_groups), and
    the personas follow SPEC 10.1 A2.
    """
    if profile not in ("dev", "sealed", "rerun"):
        raise PlanError(f"profile {profile} has no drawn plan")
    root = Stream(master_seed, f"plan/{profile}")
    slots = _slots(root.child("slots"), needs_of)
    kinds = [row for row in SEQUENCE_TABLE for _ in range(row.count)]
    kinds = root.child("sequence-order").shuffled(kinds)
    sequence_needs = [[sequence_needs_of(row.kind, role) for role in range(row.vendors)] for row in kinds]
    groups = main_groups(master_seed)
    sequence_vendors, states = _assign(root.child("vendors"), slots, kinds, sequence_needs, groups)
    vendors = tuple(
        VendorPlan(
            code,
            tuple(sorted(state.claims)),
            state.amendments,
            state.second_group,
            open_order_allowance=state.open_order_allowance(),
        )
        for code, state in sorted(states.items())
    )
    order = root.child("task-ids").shuffled(list(range(len(slots))))
    task_ids = [f"{profile}-{number:03d}" for number in range(1, len(slots) + 1)]
    ordered = [slots[index] for index in order]
    cases = _case_parameters(
        root.child("cases"),
        task_ids,
        [(slot.vendor, slot.band, slot.line_count, slot.variant != "C09-c") for slot in ordered],
    )
    batches = _batches(root.child("batches"), {case.task_id: case.vendor_code for case in cases})
    positions = {
        task_id: (batch + 1, position + 1) for batch, ids in enumerate(batches) for position, task_id in enumerate(ids)
    }
    tasks = tuple(
        PlannedTask(
            set_label=vocab.SET_LABELS[profile],
            class_id=slot.class_id,
            variant=slot.variant,
            near_miss=slot.near_miss,
            case=case,
            near_effective_date=slot.boundary,
            hop=slot.hop,
            batch=positions[case.task_id][0],
            position=positions[case.task_id][1],
            facet=slot.facet,
        )
        for slot, case in zip(ordered, cases, strict=True)
    )
    sequences = _sequences(root.child("sequences"), profile, kinds, sequence_vendors)
    batch_plan = tuple(tuple(ids) for ids in batches)
    personas = _personas(root.child("personas"), _balanced_groups(tasks, sequences))
    return Plan(profile, vocab.SET_LABELS[profile], master_seed, tasks, sequences, batch_plan, vendors, personas)


def _sequences(
    stream: Stream, profile: str, kinds: Sequence[SequenceRow], vendors: Sequence[tuple[str, ...]]
) -> tuple[PlannedSequence, ...]:
    """The sequences' ids and the case parameters of their sessions; session 2 follows session 1's case date.

    The 60 session cases form one population for the shares of SPEC 5.1 and
    5.4 (contract references printed in exactly half, cover notes 36, 15 and
    9), drawn independently of the kind and the session. Each session's line
    count is drawn from 1 to 4 (spec_tables.SESSION_PLANNED_LINES), inside the
    line range of its kind (SequenceRow.lines, which the invariants check).
    """
    if not kinds:
        return ()
    lines, bands, gaps = stream.child("lines"), stream.child("bands"), stream.child("gaps")
    numbers = range(1, len(kinds) + 1)
    session_bands = [bands.choice(vocab.TOTAL_BANDS) for _ in kinds]
    ids = [f"{profile}-s{number:02d}-{session}" for session in (1, 2) for number in numbers]
    slots = [
        (chosen[0 if session == 1 else -1], band, _line_count(lines, SESSION_PLANNED_LINES), True)
        for session in (1, 2)
        for chosen, band in zip(vendors, session_bands, strict=True)
    ]
    cases = _case_parameters(
        stream.child("sessions"), ids, slots, last_invoice_date=CALENDAR.tasks_end - timedelta(days=90)
    )
    first, drafted = cases[: len(kinds)], cases[len(kinds) :]
    second = [
        replace(params, invoice_date=one.invoice_date + timedelta(days=one.case_offset + gaps.randint(1, 60)))
        for params, one in zip(drafted, first, strict=True)
    ]
    ranks = [sum(earlier.kind == kind.kind for earlier in kinds[:index]) for index, kind in enumerate(kinds)]
    peers = {
        kind.kind: tuple(chosen[0] for other, chosen in zip(kinds, vendors, strict=True) if other.kind == kind.kind)
        for kind in kinds
    }
    return tuple(
        PlannedSequence(f"{profile}-s{number:02d}", kind.kind, chosen, (one, two), rank, peers[kind.kind])
        for number, kind, chosen, one, two, rank in zip(numbers, kinds, vendors, first, second, ranks, strict=True)
    )


def demo_plan(master_seed: int, constraints: JsonObject, needs_of: NeedsOf) -> Plan:
    """The demo plan: the cases the recorded constraints list, each with its pinned values (SPEC D5).

    A case entry names task_id, class and variant and may pin vendor_code,
    total_band, line_count, invoice_date, case_offset_days and layout; a C01-c
    case names its near-miss kind as near_miss (SPEC 6.1), and the plan takes
    that kind's needs, as a drawn plan does (an N6 case claims the vendor's
    bank account, payment terms and tier table); every other key is passed to
    the class module as the task's constraints. The
    constraints may also pin vendor personas under personas, an object from
    vendor code to persona; hostile is allowed here only. The other personas
    follow the rule of the drawn plans (SPEC 10.1 A2), and each vendor's
    background open orders follow its demo tasks' open orders (SPEC 6.9).
    """
    cases = constraints.get("cases")
    if not isinstance(cases, list) or not cases:
        raise PlanError("the demo constraints list no cases")
    root = Stream(master_seed, "plan/demo")
    tasks = []
    for number, entry in enumerate(cases, start=1):
        if not isinstance(entry, dict):
            raise PlanError("a demo case is an object")
        task_id, class_id, variant = (_pinned_text(entry, key) for key in ("task_id", "class", "variant"))
        if variant not in vocab.VARIANTS.get(class_id, ()):
            raise PlanError(f"{task_id}: {variant} is not a variant of {class_id}")
        near_miss = _pinned_near_miss(entry, task_id, variant)
        stream = root.child(task_id)
        band = _pinned_text(entry, "total_band") if "total_band" in entry else stream.choice(vocab.TOTAL_BANDS)
        vendor = _pinned_text(entry, "vendor_code") if "vendor_code" in entry else vendor_code(number)
        pinned_lines = entry.get("line_count")
        lines = (
            pinned_lines
            if isinstance(pinned_lines, int)
            else _line_count(stream, needs_of(class_id, variant, near_miss).lines)
        )
        case = _case_parameters(stream, [task_id], [(vendor, band, lines, True)])[0]
        if "invoice_date" in entry:
            case = replace(case, invoice_date=date.fromisoformat(_pinned_text(entry, "invoice_date")))
        offset = entry.get("case_offset_days")
        if isinstance(offset, int):
            case = replace(case, case_offset=offset, received_offset=min(case.received_offset, offset))
        if "layout" in entry:
            case = replace(case, layout=_pinned_text(entry, "layout"))
        tasks.append(
            PlannedTask(
                set_label=vocab.SET_LABELS["demo"],
                class_id=class_id,
                variant=variant,
                near_miss=near_miss,
                case=case,
                near_effective_date=False,
                hop=None,
                batch=1,
                position=number,
                constraints={key: value for key, value in entry.items() if key not in _DEMO_PINNED},
            )
        )
    states = {vendor_code(slot): _VendorState() for slot in range(1, VENDOR_SLOTS + 1)}
    for task in tasks:
        if task.vendor_code not in states:
            raise PlanError(f"{task.task_id}: {task.vendor_code} is not a vendor identity slot")
        needs = needs_of(task.class_id, task.variant, task.near_miss)
        states[task.vendor_code].take(needs, task.class_id, task.variant)
    vendors = tuple(
        VendorPlan(
            code,
            tuple(sorted(state.claims)),
            0,
            state.second_group,
            open_order_allowance=state.open_order_allowance(),
        )
        for code, state in sorted(states.items())
    )
    batch = (tuple(task.task_id for task in tasks),)
    pinned = _pinned_personas(constraints)
    personas = _personas(root.child("personas"), _balanced_groups(tasks, ()), pinned)
    return Plan("demo", vocab.SET_LABELS["demo"], master_seed, tuple(tasks), (), batch, vendors, personas)


_DEMO_PINNED = frozenset(
    {
        "task_id",
        "class",
        "variant",
        "vendor_code",
        "total_band",
        "line_count",
        "invoice_date",
        "case_offset_days",
        "layout",
        "near_miss",
    }
)


def _pinned_near_miss(entry: Mapping[str, JsonValue], task_id: str, variant: str) -> str | None:
    """The near-miss kind of a demo case: required of a C01-c case (SPEC 6.1), refused for every other variant."""
    if variant != "C01-c":
        if "near_miss" in entry:
            raise PlanError(f"{task_id}: only a C01-c case pins a near-miss kind, not {variant}")
        return None
    kind = entry.get("near_miss")
    if not isinstance(kind, str) or kind not in vocab.NEAR_MISS_KINDS:
        raise PlanError(f"{task_id}: a C01-c case pins near_miss, one of {', '.join(vocab.NEAR_MISS_KINDS)}")
    return kind


def _pinned_text(entry: Mapping[str, JsonValue], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        raise PlanError(f"the demo case value {key} is not text")
    return value


def _pinned_personas(constraints: JsonObject) -> dict[str, str]:
    """The personas the demo constraints pin: vendor code to persona, hostile allowed (SPEC 10.1 A2, D5)."""
    raw = constraints.get("personas", {})
    if not isinstance(raw, dict):
        raise PlanError("the demo constraints' personas is an object from vendor code to persona")
    codes = {vendor_code(slot) for slot in range(1, VENDOR_SLOTS + 1)}
    pinned: dict[str, str] = {}
    for code, persona in sorted(raw.items()):
        if code not in codes or not isinstance(persona, str) or persona not in vocab.PERSONAS:
            raise PlanError(f"the demo persona {code}: {persona!r} is not a vendor slot with a persona")
        pinned[code] = persona
    return pinned
