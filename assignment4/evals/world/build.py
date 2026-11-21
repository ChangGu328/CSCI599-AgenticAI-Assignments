"""The world build: plan, contracts, corpus, ledger, task records and gold, in that order.

Serves test-set specification (SPEC) 3, 4.1 and 4.8 and contract Section 2,
rule 7: the generator is a pure function of the profile, the master seed, the
constraints and the generator version. The phases:

1. Plan (planner.py): the 120 tasks and 30 sequences (or the demo cases),
   vendors and batches, from the class modules' declared needs.
2. Contracts: each vendor's background contract (foundations.py), adjusted to
   the plan (no background tier table where a task claims one, no background
   discount or amendment), then each task's and sequence's contract phase in
   id order.
3. Corpus: the payables policy and every contract built into documents,
   sections, chunks and the registry.
4. Ledger: vendor master, ledger conversions and background history, none of
   which touches an item a task reserved; then each task's and sequence's
   records phase.
5. Gold: every case evaluated by the gold engine against the finished world,
   checked by check_one_answer, against the compared order its scenario
   planted and against its row of SPEC 6.0 or 7.1. A case whose gold is not
   one well-defined answer stops the build with GenerationError.

classes limits a development run to some classes: the plan stays whole, only
those tasks are built, and the sequences are built only in a complete run.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace

from evals.world import vocab
from evals.world.canonical import JsonObject
from evals.world.classes import CLASSES, SEQUENCES, needs_of, sequence_needs_of
from evals.world.constants import CALENDAR, CONSTANTS, VENDOR_SLOTS
from evals.world.corpus import Corpus
from evals.world.foundations import (
    ContractFeatures,
    HistoryContext,
    add_background_history,
    add_ledger_conversions,
    add_vendor_master,
    build_corpus,
    deal_contract_features,
    draw_banks,
    draw_contract_plan,
    draw_vendor_profiles,
)
from evals.world.gold import CaseFacts, Evaluation, GoldError, case_from_invoice, check_one_answer, evaluate
from evals.world.ids import IdentifierRegistry, world_namespace
from evals.world.ledger import LedgerBuilder
from evals.world.model import WorldRow
from evals.world.planner import TIER_TABLE, CaseParameters, Plan, PlannedSequence, PlannedTask, demo_plan, draw_plan
from evals.world.rng import Stream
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
from evals.world.vendor_side import VendorSideBuilder
from evals.world.worldview import WorldView


class GenerationError(Exception):
    """The world cannot be generated: a class module or the gold engine refused a case."""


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
    """A finished world: its plan, rows, corpus, built tasks and built sequences."""

    plan: Plan
    classes: tuple[str, ...] | None
    rows: tuple[WorldRow, ...]
    corpus: Corpus
    world: WorldBuild
    tasks: tuple[BuiltTask, ...]
    sequences: tuple[BuiltSequence, ...]

    @property
    def complete(self) -> bool:
        return self.classes is None


@dataclass(frozen=True)
class _Planted:
    """A planted case before gold: its parameters, what its module returned, its invoice spec and cover note."""

    params: CaseParameters
    scenario: TaskScenario
    invoice: JsonObject
    cover_note: str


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
    """Build the world of a profile and seed; classes limits a development run to some classes."""
    if profile == "demo":
        if constraints is None:
            raise GenerationError("the demo profile needs its recorded constraints")
        plan = demo_plan(master_seed, constraints, needs_of)
    else:
        plan = draw_plan(profile, master_seed, needs_of, sequence_needs_of)
    selected = tuple(task for task in plan.tasks if classes is None or task.class_id in classes)
    sequences = plan.sequences if classes is None else ()
    world = _contracts(plan, master_seed)
    for task in selected:
        CLASSES[task.class_id].contract(task, ContractDraft(world, task.vendor_code))
    for sequence in sequences:
        SEQUENCES.contract(sequence, [ContractDraft(world, code) for code in sequence.vendors])
    plans = tuple(world.plans[code] for code in sorted(world.plans))
    world.corpus = build_corpus(master_seed, CONSTANTS, CALENDAR, plans)
    _ledger(world)
    planted_tasks = [(task, _plant_task(world, task)) for task in selected]
    planted_sequences = [_plant_sequence(world, sequence) for sequence in sequences]
    rows = (*world.ledger.rows(), *world.corpus.rows(), *world.vendor_side.rows())
    view = WorldView(rows, world.corpus, CONSTANTS)
    tasks = tuple(BuiltTask(task, _task_gold(view, task, planted)) for task, planted in planted_tasks)
    built_sequences = tuple(_sequence_gold(view, *planted) for planted in planted_sequences)
    return GeneratedWorld(plan, classes, rows, world.corpus, world, tasks, built_sequences)


def _contracts(plan: Plan, master_seed: int) -> WorldBuild:
    """Banks, vendor profiles, vendor master and each vendor's background contract plan."""
    numbers = IdentifierRegistry()
    banks = draw_banks(master_seed, numbers)
    deck = deal_contract_features(master_seed, VENDOR_SLOTS)
    vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
    codes = sorted(vendors)
    two_groups = frozenset(index for index, code in enumerate(codes) if vendors[code].second_group)
    profiles = draw_vendor_profiles(master_seed, numbers, banks, CALENDAR, two_groups)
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
    )


def _ledger(world: WorldBuild) -> None:
    """Ledger conversions and background history, none of them on an item a task reserved."""
    corpus = world.built_corpus()
    profiles = tuple(world.profiles[code] for code in sorted(world.profiles))
    reserved = frozenset(item for held in world.reservations.values() for item in held)
    add_ledger_conversions(world.ledger, corpus, profiles, world.master_seed, reserved)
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
        )
        add_background_history(history, Stream(world.master_seed, f"history/{code}"))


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
    """A task's gold, checked against its row of SPEC 6.0."""
    where = f"{task.task_id} ({task.variant})"
    case = _evaluate(view, planted, vocab.CLASS_CODES[task.class_id], where)
    row = VARIANT_ROWS[task.variant]
    route = row.route if row.route != BY_BAND else _route_by_band(task.case)
    hop = task.hop if row.hop == BY_TASK else row.hop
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
