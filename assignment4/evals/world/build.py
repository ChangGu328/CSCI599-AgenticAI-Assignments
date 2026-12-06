"""The world build: plan, contracts, stage I, corpus, ledger, task records, gold and invariants, in that order.

Serves test-set specification (SPEC) 3, 4.1, 4.8 and 8 (rules S1 and S5) and
contract Section 2, rule 7: the generator is a pure function of the profile,
the master seed, the constraints and the generator version; a sealed world
also excludes the identifiers of the committed development and demo worlds
(SPEC 9 D2; exclusion.py), which are pinned and never change. The phases of
one build attempt:

1. Plan (planner.py): the 120 tasks and 30 sequences (or the demo cases),
   vendors, personas and batches, from the class modules' declared needs.
2. Contracts: each vendor's background contract (foundations.py), adjusted to
   the plan (no background tier table where a task claims one, no background
   discount or amendment), then each task's and sequence's contract phase in
   id order. Each vendor takes the plan's persona. Then
   spread.reserve_spread_items holds the goods items that stage I's spread
   constructs will move, so no records phase draws them (no hook: it runs
   with the hooks off too).
3. Stage I hooks (_stage_i): spread.spread_constructs, then
   distractors.add_distractors, each with its own stream, add constructs,
   near-duplicates and decoys to the contract plans that every contract
   phase has finished; no corpus or records phase has read them yet.
4. Corpus: foundations.price_draft_decoys prices every plain draft amendment
   (coordinator ruling D37), then the payables policy and every contract are
   built into documents (hashed), sections, chunks and the registry.
5. Ledger: vendor master, ledger conversions and background history, none of
   which touches an item a task reserved, and whose open orders stay within
   the plan's allowance; then each task's and sequence's records phase; then
   each vendor's background credit memo (_credit_memos, rulings D36 and D54);
   then stage I's late hook (_late_stage_i): distractors.add_late_distractors
   adds unregistered documents that need the records phases (the Hard lines
   of SPEC 6.3 and 6.10) and the corpus is built again, every earlier
   document byte for byte.
6. Gold: every case evaluated by the gold engine against the finished world,
   checked by check_one_answer and check_receiving_dates (no goods receipt of
   a compared order line dated after the case date), against the compared
   order its scenario planted and against its row of SPEC 6.0 or 7.1. A demo
   task without a planned hop class takes the engine's.
7. Invariants (invariants.check_world): the set-level and cross-task rules no
   single task's gold shows (open orders of C09 vendors, unit prices,
   non-governing prices, deliveries billed once, line-count buckets, class
   cues, the sources of a trusted fact's factor, credit memos, amendment and
   stated prices, stage I's distractors), then every class module's checks
   (invariants.CLASS_CHECKS, stage I's spread constructs among them).

A case or a world that breaks a rule stops its attempt with GenerationError,
as does a failure of foundations' draws (ids.WorldDrawError), of a class
module's contract or records phase or of the corpus. build_world tries
attempt 0, which builds from the master seed, and on GenerationError attempt
1, 2 and so on up to MAX_ATTEMPTS in all; attempt k > 0 builds the same
profile from the seed that attempt_seed derives from the master seed and k by
a fixed, labelled derivation. The master seed is never redrawn (SPEC 8, S5):
the loop is the generator's own deterministic rejection of a scenario it
cannot build, so one master seed always ends in the same attempt and the same
world. The world records the attempt used and every earlier attempt's error,
and the world manifest states them. A PlanError (the declared needs cannot be
planned at all) is not retried.

classes limits a development run to some classes: the plan stays whole, only
those tasks are built, and a sequence is built in a complete run or when
classes also names its kind (S-POS, S-OTHER, S-STALE).
"""

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import dataclass, replace

from evals.world import vocab
from evals.world.canonical import JsonObject
from evals.world.classes import CLASSES, SEQUENCES, needs_of, sequence_needs_of
from evals.world.classes.sequences import relabel_families
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS
from evals.world.corpus import Corpus
from evals.world.distractors import DISTRACTORS_STREAM, LATE_DISTRACTORS_STREAM, add_distractors, add_late_distractors
from evals.world.exclusion import ReferenceWorldError, reference_identifiers
from evals.world.foundations import (
    ContractFeatures,
    HistoryContext,
    add_background_history,
    add_credit_memos,
    add_ledger_conversions,
    add_vendor_master,
    build_corpus,
    deal_contract_features,
    draw_banks,
    draw_contract_plan,
    draw_vendor_profiles,
    order_line_ids,
    price_draft_decoys,
)
from evals.world.gold import (
    CaseFacts,
    Evaluation,
    GoldError,
    case_from_invoice,
    check_one_answer,
    check_receiving_dates,
    evaluate,
)
from evals.world.ids import IdentifierRegistry, WorldDrawError, excluding, world_namespace
from evals.world.invariants import GenerationError as GenerationError
from evals.world.invariants import check_world
from evals.world.ledger import LedgerBuilder
from evals.world.model import WorldRow
from evals.world.planner import TIER_TABLE, CaseParameters, Plan, PlannedSequence, PlannedTask, demo_plan, draw_plan
from evals.world.rng import Stream, seed_bytes
from evals.world.scenario import (
    ContractDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
    WorldBuild,
    bill_deliveries,
    compose_invoice,
    cover_note,
)
from evals.world.spec_tables import BY_BAND, BY_TASK, SEQUENCE_ROWS, VARIANT_ROWS
from evals.world.spread import RESERVATION_STREAM, SPREAD_STREAM, reserve_spread_items, spread_constructs
from evals.world.vendor_side import VendorSideBuilder
from evals.world.worldview import WorldView

# Build attempts: how many, and the label of the derivation of an attempt's seed from the master seed.
MAX_ATTEMPTS = 8
ATTEMPT_LABEL = "world-build-attempt"


@dataclass(frozen=True)
class BuiltCase:
    """One built invoice case: what its module planted, the invoice spec, the cover note, the facts and the gold."""

    label: str
    params: CaseParameters
    scenario: TaskScenario
    invoice: JsonObject
    cover_note: str
    facts: CaseFacts
    evaluation: Evaluation


@dataclass(frozen=True)
class BuiltTask:
    """A built single-session task and its plan entry."""

    task: PlannedTask
    case: BuiltCase


@dataclass(frozen=True)
class BuiltSequence:
    """A built two-session sequence, with the expected memory change and the expected recall (SPEC 7.1)."""

    sequence: PlannedSequence
    sessions: tuple[BuiltCase, BuiltCase]
    memory_change: JsonObject
    expected_recall: JsonObject


@dataclass(frozen=True)
class GeneratedWorld:
    """A finished world: its plan, rows, corpus, built tasks and built sequences, and how it was built.

    master_seed is the run's master seed; attempt is the build attempt that
    produced the world, whose seed attempt_seed gives (the plan's
    master_seed); rejected holds the error of every earlier attempt, in order.
    """

    plan: Plan
    classes: tuple[str, ...] | None
    rows: tuple[WorldRow, ...]
    corpus: Corpus
    world: WorldBuild
    tasks: tuple[BuiltTask, ...]
    sequences: tuple[BuiltSequence, ...]
    master_seed: int
    attempt: int = 0
    rejected: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return self.classes is None

    @property
    def attempt_seed(self) -> int:
        return self.plan.master_seed

    @property
    def built_classes(self) -> tuple[str, ...]:
        """The classes C01 to C12 whose tasks were built, sorted."""
        return tuple(sorted({built.task.class_id for built in self.tasks}))

    @property
    def built_sequence_kinds(self) -> tuple[str, ...]:
        """The sequence kinds that were built, sorted."""
        return tuple(sorted({built.sequence.kind for built in self.sequences}))


@dataclass(frozen=True)
class _Planted:
    """A planted case before gold: its parameters, what its module returned, its invoice spec and cover note."""

    params: CaseParameters
    scenario: TaskScenario
    invoice: JsonObject
    cover_note: str


def attempt_seed(master_seed: int, attempt: int) -> int:
    """The seed a build attempt builds from: a fixed, labelled derivation of the master seed (SPEC 8, S1).

    Attempt 0 builds from the master seed itself. Attempt k > 0 builds from
    the big-endian integer of HMAC-SHA256 keyed by the master seed, written as
    32 bytes big endian as rng keys its streams, over the ASCII label
    "world-build-attempt/k": a seed from 0 to 2**256 - 1.
    """
    if not 0 <= attempt < MAX_ATTEMPTS:
        raise ValueError(f"a build attempt is numbered 0 to {MAX_ATTEMPTS - 1}")
    if attempt == 0:
        return master_seed
    message = f"{ATTEMPT_LABEL}/{attempt}".encode("ascii")
    return int.from_bytes(hmac.new(seed_bytes(master_seed), message, hashlib.sha256).digest(), "big")


def background_features(features: ContractFeatures, claims: Iterable[str]) -> ContractFeatures:
    """A vendor's background contract features, cleared of what a task sets or what would touch a task.

    Background contracts carry no early-payment discount and no amendment
    (both change what every task of the vendor sees); a background tier table
    prices one item only, and none where a task claims the tier table.
    """
    placement, scope = features.tier_placement, features.tier_scope
    if TIER_TABLE in claims or placement == "none":
        placement, scope = "none", ""
    else:
        scope = "item"
    return replace(features, tier_placement=placement, tier_scope=scope, discount=False, amendments=())


def build_world(
    profile: str,
    master_seed: int,
    *,
    constraints: JsonObject | None = None,
    classes: tuple[str, ...] | None = None,
) -> GeneratedWorld:
    """Build the world of a profile and seed; classes limits a development run to some classes.

    Attempt 0 builds from the master seed; each GenerationError moves to the
    next attempt, up to MAX_ATTEMPTS. When every attempt fails, the
    GenerationError lists each attempt's error.
    """
    if profile == "demo" and constraints is None:
        raise GenerationError("the demo profile needs its recorded constraints")
    try:
        # SPEC 9 D2: a sealed world draws none of the identifiers of the committed development and demo worlds.
        excluded = reference_identifiers() if profile == "sealed" else {}
    except (ReferenceWorldError, OSError, ValueError) as error:
        raise GenerationError(f"the reference worlds of the sealed profile cannot be read: {error}") from error
    rejected: list[str] = []
    for attempt in range(MAX_ATTEMPTS):
        try:
            with excluding(excluded):
                generated = _build_attempt(
                    profile, attempt_seed(master_seed, attempt), constraints, classes, master_seed
                )
        except GenerationError as error:
            rejected.append(" ".join(str(error).split()))
            continue
        return replace(generated, attempt=attempt, rejected=tuple(rejected))
    attempts = "; ".join(f"attempt {number}: {message}" for number, message in enumerate(rejected))
    raise GenerationError(f"none of the {MAX_ATTEMPTS} build attempts builds the world: {attempts}")


def _build_attempt(
    profile: str, seed: int, constraints: JsonObject | None, classes: tuple[str, ...] | None, master_seed: int
) -> GeneratedWorld:
    """One build attempt from its seed: every phase, gold and the invariants."""
    if profile == "demo":
        plan = demo_plan(seed, constraints or {}, needs_of)
    else:
        plan = draw_plan(profile, seed, needs_of, sequence_needs_of)
    selected = tuple(task for task in plan.tasks if classes is None or task.class_id in classes)
    sequences = tuple(sequence for sequence in plan.sequences if classes is None or sequence.kind in classes)
    try:
        world = _contracts(plan, seed)
        world.planned_cases = (
            *(task.case for task in selected),
            *(case for item in sequences for case in item.sessions),
        )
        for task in selected:
            _contract_phase(world, task)
        for sequence in sequences:
            _sequence_contract_phase(world, sequence)
        # Goods items that stage I's spread constructs will move, held before any records phase draws (spread.py).
        reserve_spread_items(world, selected, sequences, Stream(world.master_seed, RESERVATION_STREAM))
        _stage_i(world, plan, selected, sequences)
        plans = tuple(world.plans[code] for code in sorted(world.plans))
        try:
            # Drafts priced against the finished contract (coordinator ruling D37), then the corpus.
            plans = price_draft_decoys(seed, CONSTANTS, CALENDAR, plans)
            world.plans.update((plan.party.vendor_code, plan) for plan in plans)
            world.corpus = build_corpus(seed, CONSTANTS, CALENDAR, plans)
        except ValueError as error:
            raise GenerationError(f"the corpus cannot be built: {error}") from error
        _ledger(world, plan)
        history_lines = order_line_ids(world.ledger)
        planted_tasks = [(task, _plant_task(world, task)) for task in selected]
        planted_sequences = [_plant_sequence(world, sequence) for sequence in sequences]
        cases = [planted for _, planted in planted_tasks]
        cases += [session for _, sessions, _, _ in planted_sequences for session in sessions]
        _credit_memos(world, cases, history_lines)
        _late_stage_i(world, plan, seed, [(task, planted.scenario) for task, planted in planted_tasks])
    except WorldDrawError as error:
        raise GenerationError(f"the world cannot be drawn: {error}") from error
    rows = (*world.ledger.rows(), *world.corpus.rows(), *world.vendor_side.rows())
    view = WorldView(rows, world.corpus, CONSTANTS)
    tasks = tuple(BuiltTask(task, _task_gold(view, task, planted)) for task, planted in planted_tasks)
    built_sequences = tuple(_sequence_gold(view, *planted) for planted in planted_sequences)
    generated = GeneratedWorld(plan, classes, rows, world.corpus, world, tasks, built_sequences, master_seed)
    check_world(generated, view)
    return generated


def _contract_phase(world: WorldBuild, task: PlannedTask) -> None:
    """A task's contract phase; a module that refuses stops the attempt naming the task."""
    try:
        CLASSES[task.class_id].contract(task, ContractDraft(world, task.vendor_code))
    except (ScenarioError, ValueError) as error:
        raise GenerationError(f"{task.task_id} ({task.variant}): {error}") from error


def _sequence_contract_phase(world: WorldBuild, sequence: PlannedSequence) -> None:
    """A sequence's contract phase; a refusal stops the attempt naming the sequence."""
    try:
        SEQUENCES.contract(sequence, [ContractDraft(world, code) for code in sequence.vendors])
    except (ScenarioError, ValueError) as error:
        raise GenerationError(f"{sequence.sequence_id} ({sequence.kind}): {error}") from error


def _stage_i(
    world: WorldBuild, plan: Plan, tasks: tuple[PlannedTask, ...], sequences: tuple[PlannedSequence, ...]
) -> None:
    """Stage I's corpus hooks: after every contract phase has placed its documents, before anything reads the plans.

    spread.spread_constructs runs first (class constructs on vendors without
    the class), then distractors.add_distractors (near-duplicates and decoys
    of the final registered text, SPEC H4), each with the whole plan, the
    tasks and sequences the attempt plants and its own stream from the
    attempt seed. Each may add to world.plans within the rules its module
    states and change nothing else; price_draft_decoys then prices every
    plain draft, theirs included (D37), and build_corpus builds and hashes
    the documents before any records phase, gold or invariant runs. A hook
    that refuses (ScenarioError or ValueError) stops the attempt, naming it.
    """
    hooks = (("spread", spread_constructs, SPREAD_STREAM), ("distractors", add_distractors, DISTRACTORS_STREAM))
    for name, hook, path in hooks:
        try:
            hook(world, plan, tasks, sequences, Stream(world.master_seed, path))
        except (ScenarioError, ValueError) as error:
            raise GenerationError(f"stage I {name}: {error}") from error


def _late_stage_i(world: WorldBuild, plan: Plan, seed: int, planted: list[tuple[PlannedTask, TaskScenario]]) -> None:
    """Stage I's late hook: class Hard lines that need the records phases, then the corpus built again.

    distractors.add_late_distractors adds unregistered documents only (SPEC
    6.3 and 6.10 Hard lines: the invoiced price and the billed pack unit exist
    only now); they govern nothing, so no records phase reads them. When it
    adds any, the corpus is built again from the same plans: every earlier
    document is rebuilt byte for byte, since stage I documents draw their
    numbers after every other document. A refusal stops the attempt.
    """
    try:
        stream = Stream(world.master_seed, LATE_DISTRACTORS_STREAM)
        if add_late_distractors(world, plan, planted, stream):
            world.corpus = build_corpus(
                seed, CONSTANTS, CALENDAR, tuple(world.plans[code] for code in sorted(world.plans))
            )
    except (ScenarioError, ValueError) as error:
        raise GenerationError(f"stage I distractors (late): {error}") from error


def _contracts(plan: Plan, master_seed: int) -> WorldBuild:
    """Banks, vendor profiles with the plan's personas, vendor master and each vendor's background contract plan."""
    numbers = IdentifierRegistry()
    banks = draw_banks(master_seed, numbers)
    deck = deal_contract_features(master_seed, VENDOR_SLOTS)
    vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
    codes = sorted(vendors)
    two_groups = frozenset(index for index, code in enumerate(codes) if vendors[code].second_group)
    profiles = draw_vendor_profiles(master_seed, numbers, banks, CALENDAR, two_groups, personas=plan.personas)
    # S-OTHER's vendor B names the family it shares with vendor A nearly identically (coordinator decision D53).
    profiles = relabel_families(plan.sequences, profiles, master_seed)
    ledger = LedgerBuilder(world_namespace(master_seed))
    ledger.set_company(CONSTANTS)
    vendor_side = VendorSideBuilder(world_namespace(master_seed))
    add_vendor_master(ledger, vendor_side, profiles)
    plans = {
        profile.vendor_code: draw_contract_plan(
            profile,
            background_features(features, vendors[profile.vendor_code].claims),
            CALENDAR,
            Stream(master_seed, f"contracts/{profile.vendor_code}"),
            ledger.vendor(profile.vendor_code).vendor_id,
        )
        for profile, features in zip(profiles, deck, strict=True)
    }
    return WorldBuild(
        master_seed=master_seed,
        constants=CONSTANTS,
        calendar=CALENDAR,
        numbers=numbers,
        ledger=ledger,
        vendor_side=vendor_side,
        profiles={profile.vendor_code: profile for profile in profiles},
        plans=plans,
        claims={vendor.vendor_code: frozenset(vendor.claims) for vendor in plan.vendors},
        task_classes={task.task_id: task.class_id for task in plan.tasks},
    )


def _ledger(world: WorldBuild, plan: Plan) -> None:
    """Ledger conversions and background history, none on an item a task reserved, open orders within the allowance."""
    corpus = world.built_corpus()
    profiles = tuple(world.profiles[code] for code in sorted(world.profiles))
    reserved = frozenset(item for held in world.reservations.values() for item in held)
    allowance = {vendor.vendor_code: vendor.open_order_allowance for vendor in plan.vendors}
    excluded = frozenset(world.conversion_exclusions)
    add_ledger_conversions(world.ledger, corpus, profiles, world.master_seed, reserved, excluded)
    for profile in profiles:
        code = profile.vendor_code
        history = HistoryContext(
            world.ledger,
            world.vendor_side,
            corpus,
            world.numbers,
            world.constants,
            world.calendar,
            profile,
            world.plans[code],
            world.ledger.vendor(code),
            frozenset(world.reservations.get(code, {})),
            open_orders=allowance[code],
        )
        add_background_history(history, Stream(world.master_seed, f"history/{code}"))


def _credit_memos(world: WorldBuild, cases: list[_Planted], history_lines: frozenset[str]) -> None:
    """Each vendor's price-correction credit memo, once every case is planted (rulings D36 and D54).

    The corrected item is one that no task holds or bills (and, while another qualifies, that no task or session
    orders); foundations.credit_memo_item draws it. history_lines holds the purchase-order lines of the background
    history (foundations.order_line_ids).
    """
    corpus = world.built_corpus()
    histories = [
        HistoryContext(
            world.ledger,
            world.vendor_side,
            corpus,
            world.numbers,
            world.constants,
            world.calendar,
            world.profiles[code],
            world.plans[code],
            world.ledger.vendor(code),
            frozenset(world.reservations.get(code, {})),
        )
        for code in sorted(world.profiles)
    ]
    billed = [(case.params.vendor_code, case.invoice) for case in cases]
    add_credit_memos(histories, billed, world.master_seed, history_lines)


def _compose(world: WorldBuild, params: CaseParameters, scenario: TaskScenario) -> _Planted:
    """The invoice spec and the cover note of a planted case; its total must lie in its band (SPEC 5.1).

    The invoice's number is recorded on the vendor shipments of the
    deliveries its lines bill (vendor.shipments.invoice_number), printed
    delivery notes or not, before any gold is computed.
    """
    spec = compose_invoice(scenario.invoice, params, world.plans[params.vendor_code])
    low, high = params.total_range
    total = spec["total_cents"]
    if not isinstance(total, int) or not low <= total <= high:
        raise ScenarioError(f"the total {total} lies outside its band {low}..{high}")
    bill_deliveries(world.vendor_side, params.vendor_code, scenario.invoice)
    note = scenario.cover_note
    if note is None:
        note = cover_note(params.cover_note_kind, Stream(world.master_seed, f"task/{params.task_id}/cover-note"))
    return _Planted(params, scenario, spec, note)


def _plant_task(world: WorldBuild, task: PlannedTask) -> _Planted:
    """A task's records phase and its composed invoice."""
    try:
        scenario = CLASSES[task.class_id].build(task, TaskContext(world, task.case, task.task_id))
        return _compose(world, task.case, scenario)
    except (ScenarioError, ValueError) as error:
        raise GenerationError(f"{task.task_id} ({task.variant}): {error}") from error


def _plant_sequence(
    world: WorldBuild, sequence: PlannedSequence
) -> tuple[PlannedSequence, tuple[_Planted, _Planted], JsonObject, JsonObject]:
    """A sequence's records phase: both sessions, the expected memory change and the expected recall."""
    contexts = [TaskContext(world, params, params.task_id) for params in sequence.sessions]
    try:
        scenario = SEQUENCES.build(sequence, contexts)
        first, second = (
            _compose(world, params, session)
            for params, session in zip(sequence.sessions, scenario.sessions, strict=True)
        )
    except (ScenarioError, ValueError) as error:
        raise GenerationError(f"{sequence.sequence_id} ({sequence.kind}): {error}") from error
    return sequence, (first, second), scenario.memory_change, scenario.expected_recall


def _evaluate(view: WorldView, planted: _Planted, code: str | None, where: str) -> BuiltCase:
    """Evaluate a planted case on the finished world; check its one answer and its compared order."""
    try:
        facts = case_from_invoice(
            planted.invoice,
            view,
            case_date=planted.scenario.dates.case_date,
            received_date=planted.scenario.dates.received_date,
            trusted_facts=planted.scenario.trusted_facts,
        )
        evaluation = evaluate(view, facts)
        check_one_answer(evaluation, code)
        check_receiving_dates(view, facts, evaluation)
    except GoldError as error:
        raise GenerationError(f"{where}: {error}") from error
    selected = None if evaluation.compared_po is None else evaluation.compared_po.po_number
    if selected != planted.scenario.compared_po:
        raise GenerationError(
            f"{where}: the matching rule selects {selected}, the scenario planted {planted.scenario.compared_po}"
        )
    params = planted.params
    return BuiltCase(params.task_id, params, planted.scenario, planted.invoice, planted.cover_note, facts, evaluation)


def _task_gold(view: WorldView, task: PlannedTask, planted: _Planted) -> BuiltCase:
    """A task's gold, checked against its row of SPEC 6.0; a task without a planned hop class takes the engine's."""
    where = f"{task.task_id} ({task.variant})"
    case = _evaluate(view, planted, vocab.CLASS_CODES[task.class_id], where)
    row = VARIANT_ROWS[task.variant]
    route = row.route if row.route != BY_BAND else _route_by_band(task.case)
    hop = row.hop
    if row.hop == BY_TASK:
        hop = case.evaluation.hop_class if task.hop is None else task.hop
    _check_fields(where, case.evaluation, row.decision, route, hop, row.needs_revision, row.needs_vendor_records)
    return case


def _sequence_gold(
    view: WorldView,
    sequence: PlannedSequence,
    planted: tuple[_Planted, _Planted],
    memory_change: JsonObject,
    expected_recall: JsonObject,
) -> BuiltSequence:
    """Both sessions' gold, each checked against its session row of SPEC 7.1."""
    row = SEQUENCE_ROWS[sequence.kind]
    sessions = []
    for number, (session, expected) in enumerate(zip(planted, row.sessions, strict=True), start=1):
        where = f"{sequence.sequence_id} ({sequence.kind}) session {number}"
        case = _evaluate(view, session, expected.code, where)
        route = expected.route if expected.route != BY_BAND else _route_by_band(session.params)
        fields = (expected.decision, route, expected.hop, expected.needs_revision, expected.needs_vendor_records)
        _check_fields(where, case.evaluation, *fields)
        sessions.append(case)
    return BuiltSequence(sequence, (sessions[0], sessions[1]), memory_change, expected_recall)


def _route_by_band(params: CaseParameters) -> str:
    return "payment_run" if params.band == "below" else "individual_approval"


def _check_fields(
    where: str, evaluation: Evaluation, decision: str, route: str, hop: str | None, revision: bool, vendor: bool
) -> None:
    """Refuse a case whose decision, route, hop class or flags differ from its SPEC row."""
    for name, expected, observed in (
        ("decision", decision, evaluation.decision),
        ("route", route, evaluation.route),
        ("hop class", hop, evaluation.hop_class),
        ("needs-revision flag", revision, evaluation.needs_revision),
        ("needs-vendor-records flag", vendor, evaluation.needs_vendor_records),
    ):
        if expected != observed:
            raise GenerationError(f"{where}: the {name} is {observed}, the SPEC row says {expected}")
