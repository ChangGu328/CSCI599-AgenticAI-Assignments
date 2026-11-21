"""The task plan: which tasks a world holds, their drawn parameters, vendors, batches and sequences.

Serves test-set specification (SPEC) 6.0 (quotas: 42 variants, 10 tasks per
class; C01-c takes 5 distinct near-miss kinds of the 8), 5.1 (total bands,
line counts dealt 30/45/25 percent, invoice dates spread over the months,
contract references printed in exactly half the tasks and half the sequence
cases, delivery notes printed in about half except C09-c, layouts), 5.4
(cover notes exactly 60/25/15 percent in each population, clerk
instructions), P19 (each vendor hosts exactly 3 tasks
of 3 different classes), P31 (3 batches of 40 tasks with 40 distinct vendors
each, an order within each batch) and 7.1 and P35 (30 vendor-disjoint
sequences: 22 S-POS, 4 S-OTHER with two vendors each, 4 S-STALE; 34 vendors).

The planner takes no class code: it reads each variant's VariantNeeds (what it
needs from its vendor: exclusive contract features, amendments, line counts,
a second product group, whether it can sit near an effective date) through
the needs callback, and assigns tasks to vendors so that no two tasks of a
vendor claim one feature and no vendor holds more than 3 registered
amendments. Task and sequence ids are assigned in a shuffled order, so an id
says nothing about a class (rule H3). Every draw comes from a stream of the
master seed with a fixed label; the development set is the same plan drawn
with the development seed (SPEC P02).
"""

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS
from evals.world.contracts import MAX_AMENDMENTS
from evals.world.ids import vendor_code
from evals.world.rng import Stream
from evals.world.spec_tables import (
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
    SEQUENCE_TABLE,
    TASK_COUNT,
    TASKS_PER_VENDOR,
    VARIANT_TABLE,
    SequenceRow,
)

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
    boundary: the variant can place its invoice date within 3 days of the
    effective date of a document that governs it (SPEC 5.1, Dates).
    """

    claims: frozenset[str] = frozenset()
    amendments: int = 0
    lines: tuple[int, int] = (1, 6)
    second_group: bool = False
    boundary: bool = False

    def __post_init__(self) -> None:
        if not self.claims <= CLAIMS:
            raise PlanError(f"unknown claims {sorted(self.claims - CLAIMS)}")
        if not 0 <= self.amendments <= MAX_AMENDMENTS or not 1 <= self.lines[0] <= self.lines[1] <= 6:
            raise PlanError("a variant adds 0 to 3 amendments and bills 1 to 6 lines")


type NeedsOf = Callable[[str, str, str | None], VariantNeeds]
type SequenceNeedsOf = Callable[[str, int], VariantNeeds]


@dataclass(frozen=True)
class CaseParameters:
    """The parameters of one invoice case drawn independently of its class (SPEC 5.1, 5.4)."""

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
            "line_count": self.line_count,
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
    """One single-session task of the plan: class, variant, near miss, case parameters, batch and position."""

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
    """One two-session sequence: its kind, its vendors and the case parameters of both sessions."""

    sequence_id: str
    kind: str
    vendors: tuple[str, ...]
    sessions: tuple[CaseParameters, CaseParameters]


@dataclass(frozen=True)
class VendorPlan:
    """What the plan asks of one vendor's contract: the features its tasks claim and a second product group."""

    vendor_code: str
    claims: tuple[str, ...]
    amendments: int
    second_group: bool


@dataclass(frozen=True)
class Plan:
    """The whole plan of a world."""

    profile: str
    set_label: str
    master_seed: int
    tasks: tuple[PlannedTask, ...]
    sequences: tuple[PlannedSequence, ...]
    batches: tuple[tuple[str, ...], ...]
    vendors: tuple[VendorPlan, ...]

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


@dataclass
class _VendorState:
    classes: set[str] = field(default_factory=set)
    claims: set[str] = field(default_factory=set)
    amendments: int = 0
    load: int = 0
    second_group: bool = False

    def admits(self, class_id: str, needs: VariantNeeds) -> bool:
        return (
            self.load < TASKS_PER_VENDOR
            and class_id not in self.classes
            and not self.claims & needs.claims
            and self.amendments + needs.amendments <= MAX_AMENDMENTS
        )

    def take(self, needs: VariantNeeds, class_id: str | None) -> None:
        if class_id is not None:
            self.classes.add(class_id)
            self.load += 1
        self.claims |= needs.claims
        self.amendments += needs.amendments
        self.second_group = self.second_group or needs.second_group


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
    return slots


def _assign(
    stream: Stream, slots: Sequence[_Slot], sequence_needs: Sequence[Sequence[VariantNeeds]]
) -> tuple[list[tuple[str, ...]], dict[str, _VendorState]]:
    """Vendors for the sequences and the task slots: 3 tasks of 3 classes per vendor, claims apart, <= 3 amendments."""
    vendors = [vendor_code(slot) for slot in range(1, VENDOR_SLOTS + 1)]
    for attempt in range(ASSIGNMENT_ATTEMPTS):
        trial = stream.child(f"attempt/{attempt}")
        states = {code: _VendorState() for code in vendors}
        pool = trial.sample(vendors, sum(len(needs) for needs in sequence_needs))
        sequence_vendors: list[tuple[str, ...]] = []
        failed = False
        for needs in sequence_needs:
            chosen = tuple(pool[: len(needs)])
            pool = pool[len(needs) :]
            for code, need in zip(chosen, needs, strict=True):
                if not states[code].admits("", need):
                    failed = True
                states[code].take(need, None)
            sequence_vendors.append(chosen)
        order = trial.shuffled(list(range(len(slots))))
        order.sort(key=lambda index: -(len(slots[index].needs.claims) * 4 + slots[index].needs.amendments))
        for index in order:
            if failed:
                break
            slot = slots[index]
            candidates = [code for code in vendors if states[code].admits(slot.class_id, slot.needs)]
            if not candidates:
                failed = True
                break
            lightest = min(states[code].load for code in candidates)
            slot.vendor = trial.choice([code for code in candidates if states[code].load == lightest])
            states[slot.vendor].take(slot.needs, slot.class_id)
        if not failed and all(state.load == TASKS_PER_VENDOR for state in states.values()):
            return sequence_vendors, states
    raise PlanError(f"no vendor assignment meets every task's needs after {ASSIGNMENT_ATTEMPTS} attempts")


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


def draw_plan(
    profile: str,
    master_seed: int,
    needs_of: NeedsOf,
    sequence_needs_of: SequenceNeedsOf,
) -> Plan:
    """The 120-task plan of a development, sealed or rerun world, with its 30 sequences.

    A rerun set is drawn exactly as the sealed set is: its own world, 120
    tasks and 30 sequences (SPEC 13.8, P45).
    """
    if profile not in ("dev", "sealed", "rerun"):
        raise PlanError(f"profile {profile} has no drawn plan")
    root = Stream(master_seed, f"plan/{profile}")
    slots = _slots(root.child("slots"), needs_of)
    kinds = [row for row in SEQUENCE_TABLE for _ in range(row.count)]
    kinds = root.child("sequence-order").shuffled(kinds)
    sequence_needs = [[sequence_needs_of(row.kind, role) for role in range(row.vendors)] for row in kinds]
    sequence_vendors, states = _assign(root.child("vendors"), slots, sequence_needs)
    vendors = tuple(
        VendorPlan(code, tuple(sorted(state.claims)), state.amendments, state.second_group)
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
        )
        for slot, case in zip(ordered, cases, strict=True)
    )
    sequences = _sequences(root.child("sequences"), profile, kinds, sequence_vendors)
    batch_plan = tuple(tuple(ids) for ids in batches)
    return Plan(profile, vocab.SET_LABELS[profile], master_seed, tasks, sequences, batch_plan, vendors)


def _sequences(
    stream: Stream, profile: str, kinds: Sequence[SequenceRow], vendors: Sequence[tuple[str, ...]]
) -> tuple[PlannedSequence, ...]:
    """The sequences' ids and the case parameters of their sessions; session 2 follows session 1's case date.

    The 60 session cases form one population for the shares of SPEC 5.1 and
    5.4 (contract references printed in exactly half, cover notes 36, 15 and
    9), drawn independently of the kind and the session.
    """
    if not kinds:
        return ()
    lines, bands, gaps = stream.child("lines"), stream.child("bands"), stream.child("gaps")
    numbers = range(1, len(kinds) + 1)
    session_bands = [bands.choice(vocab.TOTAL_BANDS) for _ in kinds]
    ids = [f"{profile}-s{number:02d}-{session}" for session in (1, 2) for number in numbers]
    slots = [
        (chosen[0 if session == 1 else -1], band, _line_count(lines, (1, 4)), True)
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
    return tuple(
        PlannedSequence(f"{profile}-s{number:02d}", kind.kind, chosen, (one, two))
        for number, kind, chosen, one, two in zip(numbers, kinds, vendors, first, second, strict=True)
    )


def demo_plan(master_seed: int, constraints: JsonObject, needs_of: NeedsOf) -> Plan:
    """The demo plan: the cases the recorded constraints list, each with its pinned values (SPEC D5).

    A case entry names task_id, class and variant and may pin vendor_code,
    total_band, line_count, invoice_date, case_offset_days and layout; every
    other key is passed to the class module as the task's constraints.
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
        stream = root.child(task_id)
        band = _pinned_text(entry, "total_band") if "total_band" in entry else stream.choice(vocab.TOTAL_BANDS)
        vendor = _pinned_text(entry, "vendor_code") if "vendor_code" in entry else vendor_code(number)
        pinned_lines = entry.get("line_count")
        lines = (
            pinned_lines
            if isinstance(pinned_lines, int)
            else _line_count(stream, needs_of(class_id, variant, None).lines)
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
                near_miss=None,
                case=case,
                near_effective_date=False,
                hop=None,
                batch=1,
                position=number,
                constraints={key: value for key, value in entry.items() if key not in _DEMO_PINNED},
            )
        )
    claims: dict[str, set[str]] = {}
    groups: set[str] = set()
    for task in tasks:
        needs = needs_of(task.class_id, task.variant, None)
        claims.setdefault(task.vendor_code, set()).update(needs.claims)
        if needs.second_group:
            groups.add(task.vendor_code)
    vendors = tuple(
        VendorPlan(code, tuple(sorted(claims.get(code, set()))), 0, code in groups)
        for code in (vendor_code(slot) for slot in range(1, VENDOR_SLOTS + 1))
    )
    batch = (tuple(task.task_id for task in tasks),)
    return Plan("demo", vocab.SET_LABELS["demo"], master_seed, tuple(tasks), (), batch, vendors)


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
    }
)


def _pinned_text(entry: Mapping[str, JsonValue], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        raise PlanError(f"the demo case value {key} is not text")
    return value
