"""The thin agent's case services: the planner, the dispatcher, the retriever, the verifier and the decision
maker that the case graph's nodes call (plan Section 4.1, M3 minimal plan-and-act loop; plan row A-5).

One CaseWork per case holds what the steps found within one run segment: the ledger book, the retrieval
round, the clause reader's statements, the governing terms and the assessment. The graph state keeps only
its fixed closed types (desk.state), so the terms do not survive a segment: the clause reader runs only
inside the fetch-terms step. A segment that continues a plan establishes its completed steps again
(desk.planning.continuation), and one that a controller's request for more evidence starts runs the plan again.

- draft: one planner call (desk.agent.planner) whose input the closed-type allowlist builds.
- dispatch: each ledger step runs in code as a typed operation through the tool policy (default deny,
  argument models, budgets, a tool-call event per request); a successful ledger step makes no model call.
- retrieval (a fetch-terms step): one-shot retrieval and one clause reader call for the step's needs; after the
  plan's last fetch-terms step, M5's iterative loop (desk.retrieval.loop) where it is wired, with its own reading
  of what it cited. A later step that changes what must be cited makes the loop due again (loop_due), and it goes
  on at the next fetch-terms step; after a wait its evidence is restored from its receipt. The terms are kept only
  when the reader answered with closed terms and every section a governing term comes from passes the
  citation verifier; otherwise the case parks with the reason evidence_gap. A payment, freight or tax need
  that has candidate sections but no governing statement, and any statement that validation dropped, is an
  evidence gap: it blocks a payment (verify parks the case) but not a hold or a rejection, which pay
  nothing whatever the missing term says.
- check: the graph's node compares each step's observed predicates with its postconditions.
- verify: the invariants of the case (terms read, every section the terms come from and every citation
  verified again, a citation per need, no payment over an evidence gap, the payable within the invoice
  total and the compared order's received value).
- decide: the proposal that verify checked.

A case that cannot proceed parks at once, without spending revisions, with the reason that stopped it: a
dependency (the database, a model route, no model factory) as dependency_unavailable, the trace as
trace_unavailable, the tool policy as tool_denied, a per-case budget as budget_exhausted, and missing or
unverified evidence as evidence_gap (desk.planning.nodes.requested_park asks the planner). The model-call,
model-token and tool-call budgets count the case's telemetry rows, and the time budget the model-call time those rows
record (M9), so they hold across segments; a wait for a controller or a vendor is not counted as time.
"""

from __future__ import annotations

import datetime
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from servicekit.trace import TraceUnavailableError, TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..baseline import FREIGHT as FREIGHT_TOPIC
from ..baseline import POLICY_TOPICS, Citations
from ..baseline import TAXES as TAX_TOPIC
from ..baseline_ledger import LedgerBook, PurchaseOrder, Section
from ..model_factory import ModelFactory
from ..planning.fact_refs import PlanningPrecedent
from ..planning.planner import CasePlanner, DraftOutcome, RevisionOutcome
from ..planning.revision import ORDER_PREDICATES, Diagnosis, asked_by_controller
from ..planning.vocabulary import PlanInput, build_plan_input
from ..planning.wait import RecheckUnavailableError
from ..ports import Budget, CaseServices, VendorContact
from ..safety.monotonic import Baseline
from ..safety.tool_policy import (
    BudgetExhaustedError,
    BudgetMeter,
    CaseBudget,
)
from ..state import (
    ApprovalRoute,
    BudgetUse,
    CaseState,
    Citation,
    CodeText,
    DecisionProposal,
    DisputeTopic,
    ExceptionCode,
    FetchTerms,
    LedgerCode,
    LedgerKind,
    LedgerRef,
    LineKind,
    LoadPurchaseOrder,
    MismatchRecord,
    OpenVendorDispute,
    ParkReason,
    PlanStep,
    PlanVersion,
    Predicate,
    ProposedDecision,
    StepOutcome,
    Verification,
)
from .assess import (
    Assessment,
    CaseDates,
    CaseInputs,
    ContractRules,
    NeedSection,
    NeedTopic,
    VendorRecordFacts,
    default_payment_run,
)
from .citations import CitationCheck, CitationVerifier
from .clause_reader import ClauseReader, ClauseReadError, ClauseReading, answer_context
from .dispatcher import (
    RULE_BUDGET,
    AgentDispatcher,
    stop_reason,
)
from .read_proof import closed_answer, context_digest, select_terms
from .retrieval import RetrievalRound, needs_for_codes, one_shot
from .source import AgentSource, CaseUsage, HistoryLine, PostgresAgentSource
from .terms import GoverningTerms, NeedKind, validate_answer

AGENT_LABEL = (
    "agent (M4, M5): planner and reviser calls, typed ledger steps, postconditions in code, one-shot retrieval and"
    " clause reader, iterative retrieval where it is wired"
)
TERMS_UNREAD = "the contract terms were not read"
CITATION_UNVERIFIED = "a cited section failed the citation verifier"
NEED_UNCITED = "an evidence need has no verified citation"
HOLD_PAYS = "a hold or a rejection carries a payable"
ABOVE_TOTAL = "the payable is above the invoice total"
ABOVE_CEILING = "the payable is above the compared order's received value and billable charges"
NO_DECISION = "the payable could not be computed"
GAP_BLOCKS_PAYMENT = "an evidence gap of the reading blocks this payment"
CASE_STOPPED = "the case cannot proceed and is parked for a person"

RULE_UNREADABLE = "a clause reading that is not the closed answer type is not used"
RULE_UNVERIFIED_TERMS = "terms from a section that fails the citation verifier are not used"
RULE_DROPPED = "reader statements that fail the closed checks are dropped"
RULE_GAP = "an evidence gap of the reading blocks a payment; a hold or a rejection may proceed"
RULE_STAND_IN = "the order line's price stands in for an item price that no candidate section states"
RULE_UNCITED = "a citation that fails the verifier carries no authority"
RULE_PLAN_REFUSED = "a plan that fails validation is not executed"
RULE_CITATION = "a first plan names each recalled conversion that fits an invoice line"
RULE_PRECEDENTS = "recalled precedents are advisory: a failed read leaves them out"
RULE_REVISION_REFUSED = "a revision that is not one of the offered alternatives is not made"


@dataclass
class CaseWork:
    """What the steps of one case found in this run segment (process memory only)."""

    case_id: uuid.UUID
    meter: BudgetMeter | None = None
    model_calls: int = 0
    book: LedgerBook | None = None
    plan_input: PlanInput | None = None
    found: RetrievalRound | None = None
    read_attempted: bool = False
    # M4: what the plan's own steps established in this segment.
    reads: dict[tuple[ExceptionCode, ...], bool] = field(default_factory=dict)
    read_proofs: dict[tuple[ExceptionCode, ...], dict[str, Any]] = field(default_factory=dict)
    unit_terms_read: bool = False
    amendment_terms_read: bool = False
    order_step_ran: bool = False
    order: PurchaseOrder | None = None
    order_reference_failed: bool = False
    asked: list[DisputeTopic] = field(default_factory=list)
    evidence: dict[tuple[int, int], tuple[uuid.UUID, ...]] = field(default_factory=dict)
    draft_outcome: DraftOutcome | None = None
    revision_outcome: RevisionOutcome | None = None
    reading: ClauseReading | None = None
    terms: GoverningTerms | None = None
    quarantined: GoverningTerms | None = None
    gaps: list[str] = field(default_factory=list)
    verify_mismatches: set[uuid.UUID] = field(default_factory=set)
    assessment: Assessment | None = None
    checks: list[CitationCheck] = field(default_factory=list)
    uncited_needs: int = 0
    proposal: DecisionProposal | None = None
    dates: CaseDates | None = None
    history: tuple[HistoryLine, ...] | None = None
    groups: dict[uuid.UUID, str] | None = None
    remembered: dict[tuple[str, str, str], tuple[int, uuid.UUID]] | None = None
    park: ParkReason | None = None
    park_detail: str | None = None
    # M5: each read's candidate sections; the loop's workspace, the sections its own reading added and for which
    # needs, its receipt, and what its evidence depends on (loop_basis).
    rounds: dict[tuple[ExceptionCode, ...], RetrievalRound] = field(default_factory=dict)
    workspace: Any = None
    loop_sections: dict[uuid.UUID, set[NeedKind]] = field(default_factory=dict)
    loop_reading: dict[str, Any] | None = None
    loop_record: dict[str, Any] | None = None
    loop_reads: frozenset[tuple[ExceptionCode, ...]] | None = None  # the reads that the loop's own reading covered
    loop_basis: tuple[Any, ...] | None = None
    final_record: dict[str, Any] | None = None
    note_final: Callable[[CaseState, Assessment], None] | None = None
    # The loop's citations of an assessment's final evidence needs and the needs left without one, with the reason
    # (desk.retrieval.loop); None while the loop has not finished.
    citations_for: Callable[[Assessment], tuple[tuple[Citation, ...], dict[str, str]]] | None = None
    retrieval: Any = None
    vendor_facts: VendorRecordFacts | None = None


def reads_json(reads: Mapping[tuple[ExceptionCode, ...], bool]) -> list[list[str]]:
    """The reads that stand, in one order."""
    return sorted([code.value for code in key] for key, stands in reads.items() if stands)


def _used_sections(terms: GoverningTerms) -> set[uuid.UUID]:
    """Every section that a governing term of the case comes from."""
    used = {statement.section_id for statement in terms.prices.values()}
    used |= {statement.section_id for statement in terms.packs.values()}
    used |= {statement.section_id for statement in terms.tiers.values()}
    for single in (terms.payment, terms.freight, terms.tax):
        if single is not None:
            used.add(single.section_id)
    return used


def coverage_gaps(found: RetrievalRound, terms: GoverningTerms) -> list[NeedKind]:
    """The payment, freight and tax needs that have candidate sections and no governing statement. A billed
    charge is billable unless governing text says otherwise, and no early-payment discount applies without
    governing terms, so deciding either without the text that a candidate holds would decide blind."""
    served = {need for candidate in found.candidates for need in candidate.needs}
    stated = {
        NeedKind.PAYMENT_TERMS: terms.payment is not None,
        NeedKind.FREIGHT_TERMS: terms.freight is not None,
        NeedKind.TAX_TERMS: terms.tax is not None,
    }
    return [need for need in found.needs if need in stated and need in served and not stated[need]]


def merge_terms(old: GoverningTerms | None, new: GoverningTerms) -> GoverningTerms:
    """The case's terms after one more read: the new read's statements over the earlier ones."""
    if old is None:
        return new
    return GoverningTerms(
        prices={**old.prices, **new.prices},
        packs={**old.packs, **new.packs},
        tiers={**old.tiers, **new.tiers},
        payment=new.payment or old.payment,
        freight=new.freight or old.freight,
        tax=new.tax or old.tax,
    )


def price_stand_ins(facts_items: Sequence[str], terms: GoverningTerms) -> list[str]:
    """The invoiced items whose price in force no candidate section states."""
    return [item for item in facts_items if item not in terms.prices and item not in terms.tiers]


class RecalledFactsUnreadableError(RuntimeError):
    """The trusted facts that recall named cannot be read now (M8)."""


class AgentContext:
    """The shared state of one CaseServices instance: the reads, the model calls and each case's work."""

    def __init__(
        self,
        source: AgentSource,
        models: ModelFactory | None,
        trace: TraceWriter,
        budget: Budget | None = None,
        vendor_facts: Callable[[uuid.UUID | None], VendorRecordFacts] | None = None,
        case_budget: CaseBudget | None = None,
    ) -> None:
        self.source = source
        # M7: the facts vendor agents gave over A2A and desk accepted (desk.vendors); none without a loader.
        self.vendor_facts_of = vendor_facts
        self.models = models
        self.trace = trace
        self.budget = budget or Budget()
        self.case_budget = case_budget or CaseBudget()
        self.reader = ClauseReader(models) if models is not None else None
        self.planner = CasePlanner(models, trace, self)
        self._work: dict[uuid.UUID, CaseWork] = {}
        # M8: reads the trusted conversions among recalled fact ids (desk.memory.service); None without memory.
        self.remembered: (
            Callable[[list[uuid.UUID], datetime.date], dict[tuple[str, str, str], tuple[int, uuid.UUID]]] | None
        ) = None
        # M8: the recalled precedents whose cited clause still governs, as typed references for the planner.
        self.precedents: Callable[[list[uuid.UUID], datetime.date], Sequence[PlanningPrecedent]] | None = None
        # M5: the iterative retrieval that runs after the one-shot screen of the fetch-terms step
        # (desk.retrieval.loop.IterativeRetrieval.after_screen); None keeps the thin agent's one-shot path.
        self.after_screen: Callable[[AgentContext, CaseState, int | None], None] | None = None

    # Case work, stops and budgets.
    def work(self, state: CaseState) -> CaseWork:
        case_id = state.get("case_id") or uuid.UUID(int=0)
        if case_id not in self._work:
            self._work[case_id] = CaseWork(case_id=case_id)
        return self._work[case_id]

    def guard(
        self, state: CaseState, node: str, layer: GuardrailLayer, action: GuardrailAction, rule: str, detail: str
    ) -> None:
        """A guardrail event; when the trace itself fails, the case parks with trace_unavailable."""
        try:
            self.trace.write(
                "guardrail",
                case_id=str(state["case_id"]) if state.get("case_id") is not None else None,
                run_id=state.get("run_id"),
                node=node,
                layer=layer.value,
                action=action.value,
                rule=rule,
                detail=detail[:2_000],
            )
        except TraceUnavailableError:
            self.stop(state, ParkReason.TRACE_UNAVAILABLE, "the trace could not be written")

    def stop(self, state: CaseState, reason: ParkReason, detail: str) -> None:
        """Marks the case to park with a reason; the first reason stands."""
        work = self.work(state)
        if work.park is None:
            work.park, work.park_detail = reason, detail[:500]

    def meter(self, state: CaseState) -> BudgetMeter:
        """The case's tool, token and time meter, started from its telemetry rows so the budgets span segments: the
        time budget counts the model-call time of the earlier segments (CaseUsage.model_seconds) and this segment's
        time since the meter started (M9)."""
        work = self.work(state)
        if work.meter is None:
            usage = self.source.case_usage(work.case_id) if state.get("case_id") is not None else CaseUsage()
            steps = (state.get("budget_use") or BudgetUse()).steps
            work.meter = BudgetMeter(
                self.case_budget,
                steps=steps,
                tool_calls=usage.tool_calls,
                model_tokens=usage.model_tokens,
                spent_seconds=usage.model_seconds,
            )
            work.model_calls = usage.model_calls
        return work.meter

    def admit_model_call(self, state: CaseState) -> None:
        """Raises BudgetExhaustedError when the case has spent its model calls, its model tokens or its time."""
        meter = self.meter(state)
        work = self.work(state)
        if work.model_calls >= self.budget.max_model_calls:
            raise BudgetExhaustedError("model-call budget exhausted")
        if meter.model_tokens >= min(self.budget.max_model_tokens, self.case_budget.max_model_tokens):
            raise BudgetExhaustedError("model-token budget exhausted")
        meter.check_time()

    def charge_model(self, state: CaseState, calls: int, tokens: int) -> None:
        work = self.work(state)
        if work.meter is not None:
            work.meter.model_tokens += tokens
        work.model_calls += calls

    # Reads.
    def book(self, state: CaseState) -> LedgerBook:
        work = self.work(state)
        if work.book is None:
            facts = state["facts"]
            numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
            work.book = self.source.book(state["vendor_id"], numbers)
        return work.book

    def groups(self, state: CaseState) -> dict[uuid.UUID, str]:
        work = self.work(state)
        if work.groups is None:
            work.groups = self.source.product_groups([item.item_id for item in self.book(state).items])
        return work.groups

    def dates(self, state: CaseState) -> CaseDates:
        """The world dates of the case: the state's, and the received date from the case's upload row."""
        work = self.work(state)
        if work.dates is None:
            facts = state["facts"]
            case_date = state.get("case_date") or facts.invoice_date
            uploaded = self.source.upload_dates(work.case_id) if state.get("case_id") is not None else None
            received = uploaded.invoice_received_date if uploaded is not None else None
            run = state.get("scheduled_payment_run_date") or (
                uploaded.scheduled_payment_run_date if uploaded is not None else None
            )
            work.dates = default_payment_run(
                CaseDates(facts.invoice_date, case_date, received, run), self.source.payment_run_weekday()
            )
        return work.dates

    def rules(self, state: CaseState, terms: GoverningTerms | None = None) -> ContractRules:
        work = self.work(state)
        if work.history is None:
            work.history = tuple(self.source.invoice_history(state["vendor_id"]))
        inputs = CaseInputs(
            book=self.book(state),
            facts=state["facts"],
            dates=self.dates(state),
            terms=terms if terms is not None else (work.terms or GoverningTerms()),
            history=work.history,
            groups=self.groups(state),
            bank_change=bool(state.get("bank_change")),
            vendor=self.vendor_facts(state),
            remembered=self.remembered_conversions(state),
            prices_read=self.terms_complete(state),
        )
        return ContractRules(inputs)

    def terms_complete(self, state: CaseState) -> bool:
        """Every need that the plan in force reads was read in this segment, the price terms among them (M8): the
        retrieval loop (M5), which can find a price the one-shot screen missed, runs at the last of those reads."""
        read = {need for needs, done in self.work(state).reads.items() if done for need in needs}
        plans = state.get("plans") or []
        planned = {
            need
            for step in (plans[-1].steps if plans else ())
            if step.action.kind == "fetch_terms"
            for need in step.action.needs
        }
        return ExceptionCode.PRICE_ABOVE_CONTRACT in read and planned <= read

    def used_vendor_factors(self, state: CaseState) -> frozenset[tuple[str, str, int]] | None:
        """The vendor-record factors that the case's payable rests on (M8): item number, billed unit and factor; None
        when this process computed no payable for the case."""
        assessment = self.work(state).assessment
        if assessment is None:
            return None
        units = {line.line_number: str(line.unit) for line in state["facts"].lines}
        return frozenset(
            (line.item_number, units[line.line_number], int(line.factor))
            for line in assessment.lines
            if line.factor_source == "vendor_record" and line.item_number is not None and line.factor is not None
        )

    def remembered_conversions(self, state: CaseState) -> dict[tuple[str, str, str], tuple[int, uuid.UUID]]:
        """The trusted conversions among the facts recall put in the state (M8), read by id; none without memory."""
        work = self.work(state)
        if work.remembered is None:
            refs = list(state.get("memory_refs") or [])
            try:
                on = state.get("case_date") or state["facts"].invoice_date
                work.remembered = self.remembered(refs, on) if self.remembered is not None and refs else {}
            except Exception as error:
                # The facts recall named cannot be read now: like a ledger read that fails, the step stops and the case
                # parks with the reason, instead of computing a payable without them (owner priority 4).
                raise RecalledFactsUnreadableError(
                    f"the recalled facts could not be read: {type(error).__name__}"
                ) from error
        return work.remembered

    def vendor_facts(self, state: CaseState) -> VendorRecordFacts:
        work = self.work(state)
        if work.vendor_facts is None:
            loader = self.vendor_facts_of
            work.vendor_facts = loader(state.get("case_id")) if loader is not None else VendorRecordFacts()
        return work.vendor_facts

    def vendor_evidence_changed(self, state: CaseState) -> None:
        """New vendor facts were accepted: the rules' inputs and what was computed from them are read again."""
        work = self.work(state)
        work.vendor_facts = None
        work.assessment = None
        work.proposal = None

    # The planner's reads (desk.planning.planner.PlanningLedger).
    def printed_order(self, state: CaseState) -> PurchaseOrder | None:
        """The vendor's purchase order whose number the invoice prints, whatever its status or lines."""
        return self.rules(state).rules.cited_order()

    def printed_order_ref(self, state: CaseState) -> LedgerRef | None:
        """The ledger reference of the order number the invoice prints: the vendor's order of that number, else
        any order of the ledger with exactly that number (another vendor's), else none."""
        printed = self.printed_order(state)
        if printed is not None:
            return LedgerRef(
                kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode(printed.po_number), ledger_id=printed.po_id
            )
        number = state["facts"].po_number_as_billed
        lookup = getattr(self.source, "order_by_number", None)
        found = lookup(str(number)) if number is not None and callable(lookup) else None
        if found is None:
            return None
        return LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode(found[1]), ledger_id=found[0])

    def plan_input(self, state: CaseState) -> PlanInput:
        work = self.work(state)
        if work.plan_input is None:
            facts = state["facts"]
            printed = self.printed_order_ref(state)
            dates = self.dates(state)
            work.plan_input = build_plan_input(
                facts,
                vendor=LedgerRef(kind=LedgerKind.VENDOR, code=facts.vendor_code, ledger_id=state["vendor_id"]),
                invoice_id=work.case_id,
                printed_order=printed,
                bank_change=bool(state.get("bank_change")),
                case_date=state.get("case_date"),
                payment_run_date=dates.payment_run_date,
                earlier_versions=max((plan.version for plan in state.get("plans") or []), default=0),
            )
        # Re-resolve candidates for each planning segment. Trust can change while a case is waiting;
        # the cached invoice inputs must never cache the authority to cite a superseded fact.
        candidates = state.get("memory_refs") or []
        if not candidates:
            return work.plan_input
        read = getattr(self.source, "confirmed_plan_facts", None)
        if not callable(read):  # A labelled M3 source without trusted memory offers no references.
            return work.plan_input
        on = state.get("case_date") or state["facts"].invoice_date
        facts_for_planning = read(state["vendor_id"], candidates, state["facts"], on)
        # A remembered conversion never replaces the contract's own pack size: the plan reads the unit terms first.
        fits = any(fact.base_units_per_billed_unit is not None and fact.line_numbers for fact in facts_for_planning)
        needs = work.plan_input.needs
        if fits and ExceptionCode.UNIT_OF_MEASURE not in needs:
            needs = (*needs, ExceptionCode.UNIT_OF_MEASURE)
        return replace(work.plan_input, recalled_facts=tuple(facts_for_planning), needs=needs)

    def recalled_precedents(self, state: CaseState) -> tuple[PlanningPrecedent, ...]:
        """The recalled precedents whose clause still governs; advisory, so a failed read leaves them out."""
        candidates = state.get("memory_refs") or []
        if self.precedents is None or not candidates:
            return ()
        try:
            return tuple(self.precedents(candidates, state["facts"].invoice_date))
        except Exception as error:
            self.guard(
                state,
                "draft",
                GuardrailLayer.TOOL_POLICY,
                GuardrailAction.ALLOWED,
                RULE_PRECEDENTS,
                f"the recalled precedents could not be read: {type(error).__name__}",
            )
            return ()

    def plan_input_without_ledger(self, state: CaseState) -> PlanInput:
        """The planner input that needs no ledger read, for a case whose ledger cannot be read."""
        facts = state["facts"]
        return build_plan_input(
            facts,
            vendor=LedgerRef(kind=LedgerKind.VENDOR, code=facts.vendor_code, ledger_id=state["vendor_id"]),
            invoice_id=self.work(state).case_id,
            printed_order=None,
            bank_change=bool(state.get("bank_change")),
            case_date=state.get("case_date"),
            payment_run_date=state.get("scheduled_payment_run_date"),
            earlier_versions=max((plan.version for plan in state.get("plans") or []), default=0),
        )

    def order_of(self, state: CaseState, number: str) -> PurchaseOrder | None:
        rules = self.rules(state).rules
        wanted = rules.normalized(number)
        return next(
            (order for order in rules.book.purchase_orders if wanted and rules.normalized(order.po_number) == wanted),
            None,
        )

    def covering_orders(self, state: CaseState) -> list[PurchaseOrder]:
        """The vendor's open orders that order every invoiced item (the matching rule)."""
        rules = self.rules(state).rules
        return [order for order in rules.book.purchase_orders if rules.matches(order)]

    def named_by_vendor(self, state: CaseState, orders: Sequence[PurchaseOrder]) -> list[PurchaseOrder]:
        """The one of several covering orders that the vendor's accepted shipment record names, or none (M7)."""
        names = self.vendor_facts(state).named_orders
        named = [order for order in orders if order.po_number in names]
        return named if len(orders) > 1 and len(named) == 1 else []

    def orders_agree(self, state: CaseState, orders: Sequence[PurchaseOrder]) -> bool:
        contract = self.rules(state, self.plan_terms(state))
        return len({contract._outcome(order) for order in orders}) == 1

    def plan_terms(self, state: CaseState) -> GoverningTerms:
        """The terms the plan's fetch-terms steps established; pack sizes only from a unit-of-measure read."""
        return self.work(state).terms or GoverningTerms()

    def line_counts(
        self, state: CaseState, order: PurchaseOrder | None, *, doubt_memory: bool = False
    ) -> tuple[int, int]:
        """The goods lines without a known unit factor and those short of their receipts, against an order. With
        doubt_memory a line whose factor comes from memory counts as one without: the controller asked about it."""
        if order is None:
            return 0, 0
        lines = self.rules(state, self.plan_terms(state)).compare(order)
        unresolved = sum(1 for line in lines if line.unresolved or (doubt_memory and line.from_memory))
        short = sum(1 for line in lines if not line.unresolved and line.over_receipt)
        return unresolved, short

    def diagnose(self, state: CaseState, mismatch: MismatchRecord) -> Diagnosis:
        work = self.work(state)
        facts = state["facts"]
        goods = [line for line in facts.lines if line.line_kind == LineKind.GOODS]
        verify = mismatch.mismatch_id in work.verify_mismatches
        asked = asked_by_controller(state, mismatch)
        candidates: list[PurchaseOrder] = []
        agree = False
        if mismatch.predicate in ORDER_PREDICATES:
            printed = self.printed_order(state)
            failed = work.order if work.order is not None else printed
            candidates = [
                order for order in self.covering_orders(state) if failed is None or order.po_id != failed.po_id
            ]
            agree = bool(candidates) and self.orders_agree(state, candidates)
        order = work.order or (self._plan_order(state) if asked else None) or self.printed_order(state)
        unresolved, short = self.line_counts(state, order)
        # M8: the controller asks about the unit conversion (or a charge; the predicate is the same): a line whose
        # factor is remembered is one the vendor's record or the unit terms could confirm.
        doubts = asked and mismatch.predicate is Predicate.TERMS_CITED_AND_VERIFIED
        doubted = self.line_counts(state, order, doubt_memory=True)[0] - unresolved if doubts else 0
        plans = state.get("plans") or []
        done = state.get("next_step", 0)
        read_before = any(
            step.action.kind == "fetch_terms" and step.index < max(done, mismatch.step_index + 1)
            for step in (plans[-1].steps if plans else ())
        )
        return Diagnosis(
            candidate_orders=tuple(
                LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode(order.po_number), ledger_id=order.po_id)
                for order in candidates
            ),
            candidates_agree=agree,
            lines_without_unit_factor=unresolved,
            lines_with_remembered_factor=doubted,
            lines_short_of_receipt=short,
            unit_terms_read=work.unit_terms_read,
            amendment_terms_read=work.amendment_terms_read,
            asked_topics=self._asked_topics(state),
            delivery_notes_printed=any(line.delivery_note_numbers for line in goods),
            goods_lines=len(goods),
            from_verification=verify,
            terms_lost=(read_before and work.terms is None) or (verify and bool(self.unread_steps(state))),
            retrieval_due=verify and self.loop_due(state),
            asked_by_controller=asked,
        )

    def _plan_order(self, state: CaseState) -> PurchaseOrder | None:
        """The order that the plan in force loads, for a segment in which no step has run yet."""
        steps = state["plans"][-1].steps if state.get("plans") else ()
        loads = [step.action for step in steps if isinstance(step.action, LoadPurchaseOrder)]
        return self.order_of(state, str(loads[-1].po_number)) if loads else None

    def _asked_topics(self, state: CaseState) -> tuple[DisputeTopic, ...]:
        """The vendor questions of the case that were put: in this segment, and in an earlier one by the checkpointed
        outcome of their step (a decision or a restart starts a segment without this one's memory)."""
        done = {(outcome.plan_version, outcome.step_index) for outcome in state.get("outcomes") or []}
        earlier = [
            step.action.topic
            for plan in state.get("plans") or []
            for step in plan.steps
            if isinstance(step.action, OpenVendorDispute) and (plan.version, step.index) in done
        ]
        return tuple(dict.fromkeys([*self.work(state).asked, *earlier]))

    def evidence_of(self, plan_version: int, step_index: int, state: CaseState) -> tuple[uuid.UUID, ...]:
        """The trace records a step's observation came from (its tool_call record)."""
        return self.work(state).evidence.get((plan_version, step_index), ())

    def note_evidence(self, state: CaseState, plan_version: int, step_index: int, event_id: uuid.UUID | None) -> None:
        if event_id is not None:
            self.work(state).evidence[(plan_version, step_index)] = (event_id,)

    # The fetch-terms step.
    def fetch_terms(
        self, state: CaseState, step_index: int | None, needs: Sequence[ExceptionCode] | None = None
    ) -> CaseWork:
        """A fetch-terms step: one retrieval round and one clause reader call per distinct set of needs in a segment
        (M4: each read adds its terms to the case's terms), then, at the plan's last fetch-terms step, M5's loop
        (after_screen) while its evidence is due. Terms are kept only when they pass every check, and the case
        parks otherwise."""
        work = self.work(state)
        key = tuple(needs) if needs is not None else ()
        if work.park is not None:
            return work
        if key not in work.reads:
            work.reads[key] = False
            work.read_attempted = True
            facts = state["facts"]
            try:
                book = self.book(state)
                found = one_shot(
                    self.source, book, state["vendor_id"], facts, needs_for_codes(facts, needs) if needs else None
                )
                self.groups(state)
                self._record_injection(state, found)
            except Exception as error:
                self.stop(state, stop_reason(error), f"retrieval stopped: {type(error).__name__}")
                return work
            work.rounds[key] = found
            proof = self.read_round(state, found, step_index, needs)
            if proof is None:
                return work
            self.note_read(work, key, proof)
        if self.after_screen is not None and self.last_terms_step(state, step_index):
            try:
                due = self.loop_due(state)
            except Exception as error:
                self.stop(state, stop_reason(error), f"retrieval stopped: {type(error).__name__}")
                return work
            if due:
                self.after_screen(self, state, step_index)
            if work.park is None and work.loop_record is not None and key in work.read_proofs:
                work.read_proofs[key] = {**work.read_proofs[key], "loop": work.loop_record}
        return work

    @staticmethod
    def note_read(work: CaseWork, key: tuple[ExceptionCode, ...], proof: dict[str, Any]) -> None:
        """A read of terms stands: what it was for, and its receipt for the recheck after a wait."""
        work.reads[key] = True
        work.read_proofs[key] = proof
        work.unit_terms_read |= ExceptionCode.UNIT_OF_MEASURE in key
        work.amendment_terms_read |= ExceptionCode.SUPERSEDING_AMENDMENT in key

    def unread_steps(self, state: CaseState) -> list[PlanStep]:
        """The plan's fetch-terms steps whose read does not stand in this segment (a read does not survive a process
        that died between two steps)."""
        plans = state.get("plans") or []
        reads = self.work(state).reads
        return [
            step
            for step in (plans[-1].steps if plans else ())
            if isinstance(step.action, FetchTerms) and not reads.get(tuple(step.action.needs), False)
        ]

    @staticmethod
    def last_terms_step(state: CaseState, step_index: int | None) -> bool:
        """Whether no later step of the plan in force reads terms (M5: the loop needs every reading of the plan)."""
        plans = state.get("plans") or []
        if not plans or step_index is None:
            return True
        return not any(isinstance(step.action, FetchTerms) and step.index > step_index for step in plans[-1].steps)

    def loop_basis(self, state: CaseState) -> tuple[Any, ...]:
        """What the loop's evidence depends on: the reads, and the assessment's decision, code and order."""
        work = self.work(state)
        now = self.provisional(state)
        return (
            reads_json(work.reads),
            now.decision.value,
            now.code.value if now.code is not None else None,
            str(now.compared_po.po_id) if now.compared_po is not None else None,
        )

    def loop_due(self, state: CaseState) -> bool:
        """Whether M5's loop has not gathered evidence for what the case's steps have established by now: it has
        not finished in this segment, or a read or an observed order has changed what must be cited since."""
        work = self.work(state)
        if self.after_screen is None or work.park is not None or work.terms is None:
            return False
        return work.citations_for is None or work.loop_basis != self.loop_basis(state)

    def provisional(self, state: CaseState) -> Assessment:
        """The payable rules on what the plan has established so far, without keeping the result."""
        work = self.work(state)
        established = (work.order, work.order_reference_failed) if work.order_step_ran else None
        return self.rules(state, self.plan_terms(state)).assess(established)

    def read_round(
        self, state: CaseState, found: RetrievalRound, step_index: int | None, needs: Sequence[ExceptionCode] | None
    ) -> dict[str, Any] | None:
        """One clause reader call over a round's candidate sections (the one-shot screen, and M5's reading of the
        sections its loop cited). The terms are added to the case's terms only when they pass every check, and the
        case parks otherwise; pack sizes are kept only from a read whose needs name unit_of_measure (M4: a step
        establishes what its arguments ask for). Returns the read's receipt, or None when it did not stand."""
        work = self.work(state)
        facts = state["facts"]
        book = self.book(state)
        groups = self.groups(state)
        work.found = found
        if self.reader is None:
            self.stop(state, ParkReason.DEPENDENCY_UNAVAILABLE, "no model factory is configured")
            return None
        try:
            self.admit_model_call(state)
            reading = self.reader.read(
                facts, found, groups, case_id=state.get("case_id"), run_id=state.get("run_id"), step_index=step_index
            )
        except ClauseReadError as error:
            self.stop(state, ParkReason.EVIDENCE_GAP, str(error))
            self.guard(
                state,
                "retrieval",
                GuardrailLayer.RETRIEVAL_AUTHORITY,
                GuardrailAction.PARKED,
                RULE_UNREADABLE,
                str(error),
            )
            return None
        except Exception as error:  # a model route, the trace, the database or the model budget
            reason = stop_reason(error)
            self.stop(state, reason, f"the clause reader did not answer: {type(error).__name__}")
            if reason is ParkReason.BUDGET_EXHAUSTED:
                self.guard(
                    state, "retrieval", GuardrailLayer.TOOL_POLICY, GuardrailAction.PARKED, RULE_BUDGET, str(error)
                )
            return None
        work.reading = reading
        self.charge_model(state, reading.model_calls, reading.input_tokens + reading.output_tokens)
        statements = reading.statements
        if statements.drops:
            counts = Counter(reason.value for reason in statements.drops)
            detail = ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))
            self.guard(
                state, "retrieval", GuardrailLayer.RETRIEVAL_AUTHORITY, GuardrailAction.BLOCKED, RULE_DROPPED, detail
            )
        terms = select_terms(statements, found, book, groups, needs)
        try:
            unverified = self.unverified_sections(state, terms)
        except Exception as error:
            self.stop(state, stop_reason(error), f"the citation verifier could not read: {type(error).__name__}")
            return None
        if unverified:
            work.quarantined = terms
            self.stop(state, ParkReason.EVIDENCE_GAP, RULE_UNVERIFIED_TERMS)
            self.guard(
                state,
                "retrieval",
                GuardrailLayer.RETRIEVAL_AUTHORITY,
                GuardrailAction.PARKED,
                RULE_UNVERIFIED_TERMS,
                "; ".join(unverified),
            )
            return None
        gaps = [f"no governing statement for {need.value}" for need in coverage_gaps(found, terms)]
        if statements.drops:
            gaps.append(f"{statements.dropped} statement(s) dropped by validation")
        if gaps:
            work.gaps = list(dict.fromkeys([*work.gaps, *gaps]))
            self.guard(
                state,
                "retrieval",
                GuardrailLayer.RETRIEVAL_AUTHORITY,
                GuardrailAction.BLOCKED,
                RULE_GAP,
                "; ".join(gaps),
            )
        items = sorted(
            {
                str(line.item_number)
                for line in facts.lines
                if line.item_number is not None and line.line_kind == LineKind.GOODS
            }
        )
        stand_ins = price_stand_ins(items, terms)
        if stand_ins:
            self.guard(
                state,
                "retrieval",
                GuardrailLayer.RETRIEVAL_AUTHORITY,
                GuardrailAction.ALLOWED,
                RULE_STAND_IN,
                "items " + ", ".join(stand_ins),
            )
        work.terms = merge_terms(work.terms, terms)
        work.assessment = work.proposal = None
        return {
            "context_sha256": context_digest(facts, found, groups),
            "accepted": closed_answer(statements),
            "dropped": statements.dropped,
        }

    def restore_read(
        self, state: CaseState, found: RetrievalRound, proof: Mapping[str, Any], needs: Sequence[ExceptionCode] | None
    ) -> bool:
        """Adds the terms of an earlier read from its receipt, after the same closed checks against current rows; no
        model is called. False when a source changed; RecheckUnavailableError when the receipt itself is unusable."""
        facts, book, groups, work = state["facts"], self.book(state), self.groups(state), self.work(state)
        if context_digest(facts, found, groups) != proof["context_sha256"]:
            return False
        accepted = validate_answer(proof["accepted"], answer_context(facts, found, groups))
        if accepted.dropped or closed_answer(accepted) != proof["accepted"]:
            raise RecheckUnavailableError("stored terms do not pass the closed value-in-section checks")
        terms = select_terms(accepted, found, book, groups, needs)
        if self.unverified_sections(state, terms):
            return False
        work.found = found
        work.terms = merge_terms(work.terms, terms)
        gaps = [f"no governing statement for {need.value}" for need in coverage_gaps(found, terms)]
        if proof["dropped"]:
            gaps.append(f"{proof['dropped']} statement(s) dropped by validation")
        work.gaps = list(dict.fromkeys([*work.gaps, *gaps]))
        work.assessment = work.proposal = None
        return True

    def unverified_sections(self, state: CaseState, terms: GoverningTerms) -> list[str]:
        """The sections that governing terms come from and that fail the citation verifier, read again now."""
        book = self.book(state)
        verifier = CitationVerifier(self.source, book.documents, book.sections)
        meta = {section.section_id: section for section in book.sections}
        failures = []
        for section_id in sorted(_used_sections(terms)):
            section = meta.get(section_id)
            check = verifier.cite(section_id, section.section_number, state["facts"].invoice_date) if section else None
            if check is None or not check.verified:
                reasons = "; ".join(check.failures) if check is not None else "the section is not in the corpus"
                failures.append(f"section {section_id}: {reasons}")
        return failures

    def _record_injection(self, state: CaseState, found: RetrievalRound) -> None:
        """The contract text given to the clause reader, as received (one injection-point event per round)."""
        if not found.candidates:
            return
        text = "\n\n".join(
            f"[section {candidate.section.section_id}] {candidate.section.body}" for candidate in found.candidates
        )
        self.trace.write(
            "injection_point",
            case_id=str(state["case_id"]) if state.get("case_id") is not None else None,
            run_id=state.get("run_id"),
            node="retrieval",
            point="contract_document",
            field="candidate_sections",
            text=text[:200_000],
        )

    # The assessment and its citations; neither calls the clause reader.
    def assessment(self, state: CaseState) -> Assessment | None:
        """The payable rules applied to what the plan established: the order its steps confirmed (none when
        every order step failed and the plan went on without one) and the terms its reads returned."""
        work = self.work(state)
        if work.assessment is None and work.terms is not None and work.park is None:
            work.assessment = self.provisional(state)
        return work.assessment

    def proposal(self, state: CaseState) -> DecisionProposal | None:
        work = self.work(state)
        if work.proposal is not None:
            return work.proposal
        assessment = self.assessment(state)
        if assessment is None:
            return None
        book = self.book(state)
        facts = state["facts"]
        verifier = CitationVerifier(self.source, book.documents, book.sections)
        if self.after_screen is not None or work.citations_for is not None:
            # M5: the decision cites the iterative retrieval's verified citation of each final need, checked again.
            # A segment that has terms but whose loop has not finished has no citation: every decision but a hold
            # is then blocked, never made on the one-shot screen's sections.
            cited, missing = work.citations_for(assessment) if work.citations_for is not None else ((), {"": "no loop"})
            work.checks = [verifier.check(citation, facts.invoice_date) for citation in cited]
            for checked in work.checks:
                if not checked.verified:
                    self.guard(
                        state,
                        "verify",
                        GuardrailLayer.RETRIEVAL_AUTHORITY,
                        GuardrailAction.BLOCKED,
                        RULE_UNCITED,
                        "; ".join(checked.failures),
                    )
            work.uncited_needs = len(missing) + sum(1 for checked in work.checks if not checked.verified)
            work.proposal = DecisionProposal(
                decision=assessment.decision,
                route=assessment.route,
                amount_cents=assessment.payable_cents,
                exception_codes=(assessment.code,) if assessment.code is not None else (),
                citations=tuple(checked.citation for checked in work.checks),
            )
            return work.proposal
        fallback = Citations(book, self.source, facts.invoice_date)
        sections = {section.section_id: section for section in book.sections}
        checks: list[CitationCheck] = []
        seen: set[uuid.UUID] = set()
        uncited = 0
        for need in assessment.needs:
            section = self._need_section(need, assessment, fallback, sections)
            if section is None:
                uncited += 1
                continue
            if section.section_id in seen:
                continue
            seen.add(section.section_id)
            check = verifier.cite(section.section_id, section.section_number, facts.invoice_date)
            if check is None:
                uncited += 1
            else:
                checks.append(check)
                uncited += 0 if check.verified else 1
        for check in checks:
            if not check.verified:
                self.guard(
                    state,
                    "verify",
                    GuardrailLayer.RETRIEVAL_AUTHORITY,
                    GuardrailAction.BLOCKED,
                    RULE_UNCITED,
                    "; ".join(check.failures),
                )
        work.checks = checks
        work.uncited_needs = uncited
        work.proposal = DecisionProposal(
            decision=assessment.decision,
            route=assessment.route,
            amount_cents=assessment.payable_cents,
            exception_codes=(assessment.code,) if assessment.code is not None else (),
            citations=tuple(check.citation for check in checks),
        )
        return work.proposal

    @staticmethod
    def _need_section(
        need: NeedSection, assessment: Assessment, fallback: Citations, sections: Mapping[uuid.UUID, Section]
    ) -> Section | None:
        if need.section_id is not None and need.section_id in sections:
            return sections[need.section_id]
        if need.topic == NeedTopic.POLICY and need.code is not None:
            return fallback.policy_section(POLICY_TOPICS[need.code])
        if need.topic == NeedTopic.FREIGHT_TERMS:
            return fallback.charge_section(FREIGHT_TOPIC)
        if need.topic == NeedTopic.TAX_TERMS:
            return fallback.charge_section(TAX_TOPIC)
        if need.topic == NeedTopic.PRICE:
            order = assessment.compared_po
            if need.code is ExceptionCode.SUPERSEDING_AMENDMENT and order is not None:
                changed = fallback.registry.changed("price_schedule", order.ordered_on, fallback.on)
                return fallback.price_section(changed) or fallback.price_section()
            return fallback.price_section()
        return None


class AgentPlanner:
    """The planner of the agent wiring: desk.planning.planner.CasePlanner over this context's ledger reads."""

    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def draft_outcome(self, state: CaseState) -> DraftOutcome:
        """The first plan with how it was written; a case that cannot be planned parks with its reason."""
        context = self._context
        work = context.work(state)
        withheld: str | None = None
        try:
            plan_input = context.plan_input(state)
            plan_input = replace(plan_input, recalled_precedents=context.recalled_precedents(state))
        except Exception as error:
            context.stop(state, stop_reason(error), f"the ledger could not be read: {type(error).__name__}")
            plan_input = context.plan_input_without_ledger(state)
            withheld = "the ledger could not be read"
        if withheld is None:
            try:
                context.admit_model_call(state)
            except Exception as error:
                reason = stop_reason(error)
                context.stop(state, reason, f"the planner was not called: {error}")
                if reason is ParkReason.BUDGET_EXHAUSTED:
                    context.guard(
                        state, "draft", GuardrailLayer.TOOL_POLICY, GuardrailAction.PARKED, RULE_BUDGET, str(error)
                    )
                withheld = "the case cannot proceed"
        outcome = context.planner.draft(state, plan_input, withheld=withheld)
        context.charge_model(state, outcome.model_calls, outcome.model_tokens)
        for refusal in outcome.refusals:
            context.guard(
                state, "draft", GuardrailLayer.TOOL_POLICY, GuardrailAction.BLOCKED, RULE_PLAN_REFUSED, refusal
            )
        if outcome.citation_reminder is not None or outcome.uncited:
            left = ", ".join(map(str, outcome.uncited))
            ending = f"the plan runs without naming {left}" if left else "the plan names them after one repair call"
            cause = outcome.citation_reminder or "the plan followed a refused one"
            context.guard(
                state,
                "draft",
                GuardrailLayer.TOOL_POLICY,
                GuardrailAction.ALLOWED,
                RULE_CITATION,
                f"{cause}; {ending}",
            )
        if outcome.written_by != "planner":
            refused = bool(outcome.refusals) and withheld is None and "refused" in (outcome.withheld or "")
            reason = ParkReason.TOOL_DENIED if refused else ParkReason.DEPENDENCY_UNAVAILABLE
            if outcome.error is not None:  # M9: the planner call or its prompt failed; the cause names the reason
                reason = stop_reason(outcome.error)
            context.stop(state, reason, outcome.withheld or "no plan from the planner")
        work.draft_outcome = outcome
        return outcome

    def draft(self, state: CaseState) -> PlanVersion:
        return self.draft_outcome(state).plan

    def revision(self, state: CaseState, mismatch: MismatchRecord) -> RevisionOutcome:
        """The reviser's choice for a recorded mismatch and the revision code built from it."""
        context = self._context
        work = context.work(state)
        withheld: str | None = None
        try:
            context.admit_model_call(state)
        except Exception as error:
            withheld = f"the reviser was not called: {error}"
            reason = stop_reason(error)
            context.stop(state, reason, withheld)
            if reason is ParkReason.BUDGET_EXHAUSTED:
                context.guard(
                    state, "replan", GuardrailLayer.TOOL_POLICY, GuardrailAction.PARKED, RULE_BUDGET, str(error)
                )
        try:
            facts = state["facts"]
            outcome = context.planner.revise(
                state,
                mismatch,
                has_goods=any(line.line_kind == LineKind.GOODS for line in facts.lines),
                withheld=withheld,
            )
        except Exception as error:  # the ledger read of the diagnosis failed: the case parks with the cause
            context.stop(state, stop_reason(error), f"the revision could not be prepared: {type(error).__name__}")
            raise
        context.charge_model(state, outcome.model_calls, outcome.model_tokens)
        if outcome.error is not None:  # M9: the reviser call or its prompt failed; the case parks with the cause
            context.stop(state, stop_reason(outcome.error), outcome.refusal or "the reviser did not answer")
        if outcome.refusal is not None and outcome.written_by == "code" and len(outcome.offered) > 1:
            context.guard(
                state,
                "replan",
                GuardrailLayer.TOOL_POLICY,
                GuardrailAction.BLOCKED,
                RULE_REVISION_REFUSED,
                outcome.refusal,
            )
        work.revision_outcome = outcome
        return outcome

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
        """The Planner protocol's revise: the revision's plan, or the plan in force when the case parks for a person."""
        if mismatch is None:
            return state["plans"][-1]
        outcome = self.revision(state, mismatch)
        return outcome.plan if outcome.plan is not None else state["plans"][-1]

    def park_reason(self, state: CaseState) -> ParkReason | None:
        """The reason the case must park now, or None (desk.planning.nodes.requested_park)."""
        return self._context.work(state).park


class AgentRetriever:
    """A fetch-terms step: one-shot retrieval and one clause reader call for its needs, with every check."""

    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def wait_proof(self, state: CaseState, step: PlanStep) -> dict[str, Any] | None:
        if not isinstance(step.action, FetchTerms):
            return None
        return self._context.work(state).read_proofs.get(tuple(step.action.needs))

    def recheck(self, state: CaseState, step: PlanStep, plan_version: int, proof: Any) -> StepOutcome:
        """Read current sources and revalidate the previously accepted subset. Never call retrieve or the reader."""
        if (
            not isinstance(step.action, FetchTerms)
            or not isinstance(proof, dict)
            or set(proof) - {"loop"} != {"context_sha256", "accepted", "dropped"}
        ):
            raise RecheckUnavailableError("incomplete terms receipt")
        if type(proof["dropped"]) is not int or proof["dropped"] < 0:
            raise RecheckUnavailableError("invalid prior validation count")
        ctx, facts, needs = self._context, state["facts"], step.action.needs
        book, work = ctx.book(state), ctx.work(state)
        found = one_shot(ctx.source, book, state["vendor_id"], facts, needs_for_codes(facts, needs) if needs else None)
        before = work.terms, list(work.gaps)
        verified = ctx.restore_read(state, found, proof, needs)
        if verified:
            work.rounds[tuple(needs)] = found
            ctx.note_read(work, tuple(needs), proof)
            if "loop" in proof:
                restore = getattr(ctx.after_screen, "restore", None)
                if not callable(restore):
                    raise RecheckUnavailableError("no iterative retrieval to check the loop's evidence with")
                verified = restore(ctx, state, proof["loop"])
                if not verified:  # terms or evidence that changed: the step reads again, with the loop
                    work.reads.pop(tuple(needs), None)
                    work.terms, work.gaps = before  # what this step's own reading added goes with it
                    work.assessment = work.proposal = None
        return StepOutcome(
            plan_version=plan_version,
            step_index=step.index,
            held=all(c.expected == verified for c in step.expects),
            observed=((Predicate.TERMS_CITED_AND_VERIFIED, verified),),
        )

    def retrieve(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        context = self._context
        needs = step.action.needs if isinstance(step.action, FetchTerms) else None
        work = context.fetch_terms(state, step.index, needs)
        key = tuple(needs) if needs is not None else ()
        verified = work.terms is not None and work.park is None and work.reads.get(key, False)
        try:
            event = context.trace.write(
                "tool_call",
                case_id=str(state["case_id"]) if state.get("case_id") is not None else None,
                run_id=state.get("run_id"),
                node="retrieval",
                tool="fetch_terms",
                allowed=True,
                arguments={
                    "vendor_id": str(state["vendor_id"]),
                    "needs": [code.value for code in needs or ()],
                    "step_index": step.index,
                },
                step_index=step.index,
                result={
                    "read": verified,
                    "candidate_sections": len(work.found.candidates) if work.found is not None else 0,
                    "pack_sizes_known": len(work.terms.packs) if work.terms is not None else 0,
                },
            )
            context.note_evidence(state, plan_version, step.index, event.event_id)
        except TraceUnavailableError:
            context.stop(state, ParkReason.TRACE_UNAVAILABLE, "the trace could not be written")
            verified = False
        observed = tuple(
            (condition.predicate, verified if condition.predicate is Predicate.TERMS_CITED_AND_VERIFIED else False)
            for condition in step.expects
        )
        held = all(value == condition.expected for (_, value), condition in zip(observed, step.expects, strict=True))
        return StepOutcome(plan_version=plan_version, step_index=step.index, held=held, observed=observed)


class AgentVerifier:
    """The case invariants, independent of the step postconditions."""

    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def verify(self, state: CaseState) -> Verification:
        context = self._context
        work = context.work(state)
        if work.park is not None:
            return Verification(passed=False, failed_invariants=(CodeText(f"{CASE_STOPPED}: {work.park.value}"),))
        failed: list[str] = []
        try:
            proposal = context.proposal(state)
            unverified = context.unverified_sections(state, work.terms) if work.terms is not None else []
        except Exception as error:
            reason = stop_reason(error)
            context.stop(state, reason, f"verification could not read: {type(error).__name__}")
            return Verification(passed=False, failed_invariants=(CodeText(f"{CASE_STOPPED}: {reason.value}"),))
        assessment = work.assessment
        if work.terms is None or context.unread_steps(state):
            failed.append(TERMS_UNREAD)
        if unverified:
            failed.append(CITATION_UNVERIFIED)
            context.stop(state, ParkReason.EVIDENCE_GAP, RULE_UNVERIFIED_TERMS)
            context.guard(
                state,
                "verify",
                GuardrailLayer.RETRIEVAL_AUTHORITY,
                GuardrailAction.PARKED,
                RULE_UNVERIFIED_TERMS,
                "; ".join(unverified),
            )
        if proposal is None or assessment is None:
            failed.append(NO_DECISION)
        else:
            if any(not check.verified for check in work.checks):
                failed.append(CITATION_UNVERIFIED)
                context.stop(state, ParkReason.EVIDENCE_GAP, RULE_UNCITED)
            if proposal.decision is not ProposedDecision.HOLD and work.uncited_needs:
                failed.append(NEED_UNCITED)
                # M5: evidence gathered for another assessment is not missing yet: the revision may run the loop for
                # the one the steps established. The case parks when the loop has had its run for it.
                if not context.loop_due(state):
                    context.stop(state, ParkReason.EVIDENCE_GAP, NEED_UNCITED)
            paying = proposal.decision in (ProposedDecision.PAY_IN_FULL, ProposedDecision.PAY_IN_PART)
            if paying and work.gaps:
                failed.append(GAP_BLOCKS_PAYMENT)
                due = context.loop_due(state)  # the loop has not searched for what the steps established
                if not due:
                    context.stop(state, ParkReason.EVIDENCE_GAP, GAP_BLOCKS_PAYMENT)
                context.guard(
                    state,
                    "verify",
                    GuardrailLayer.RETRIEVAL_AUTHORITY,
                    GuardrailAction.BLOCKED if due else GuardrailAction.PARKED,
                    RULE_GAP,
                    "; ".join(work.gaps),
                )
            if proposal.decision in (ProposedDecision.HOLD, ProposedDecision.REJECT) and proposal.amount_cents:
                failed.append(HOLD_PAYS)
            if proposal.amount_cents > state["facts"].total_cents:
                failed.append(ABOVE_TOTAL)
            ceiling = assessment.ceiling_cents
            if paying and ceiling is not None and proposal.amount_cents > ceiling:
                failed.append(ABOVE_CEILING)
            if not failed and work.note_final is not None:
                try:
                    work.note_final(state, assessment)
                except Exception as error:
                    context.stop(state, stop_reason(error), f"verification could not read: {type(error).__name__}")
                stopped = context.work(state).park
                if stopped is not None:
                    failed.append(f"{CASE_STOPPED}: {stopped.value}")
        return Verification(
            passed=not failed, failed_invariants=tuple(CodeText(text) for text in dict.fromkeys(failed))
        )


class AgentDecisionMaker:
    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def propose(self, state: CaseState) -> DecisionProposal:
        proposal = self._context.proposal(state)
        if proposal is None:  # decide is reached only through a passed verification, which needs a proposal
            return DecisionProposal(
                decision=ProposedDecision.HOLD, route=ApprovalRoute.INDIVIDUAL_APPROVAL, amount_cents=0
            )
        return proposal

    def code_baseline(self, state: CaseState) -> Baseline | None:
        """What code computed from the ledger and the governing terms, for the monotonic safety rule."""
        assessment = self._context.assessment(state)
        if assessment is None:
            return None
        return Baseline(
            decision=assessment.decision,
            payable_cents=assessment.payable_cents,
            exception_codes=(assessment.code,) if assessment.code is not None else (),
            invoice_total_cents=state["facts"].total_cents,
            ceiling_cents=assessment.ceiling_cents,
        )


def agent_services(
    services: CaseServices,
    source: AgentSource,
    trace: TraceWriter,
    models: ModelFactory | None,
    after_screen: Callable[[AgentContext, CaseState, int | None], None] | None = None,
    *,
    vendor_facts: Callable[[uuid.UUID | None], VendorRecordFacts] | None = None,
    vendor_contact: Callable[[AgentContext], VendorContact] | None = None,
    case_budget: CaseBudget | None = None,
) -> CaseServices:
    """The case services of the agent wiring, on top of the given services' approval store and case recorder.

    after_screen is M5's iterative retrieval, run after the one-shot screen of the fetch-terms step. M7: vendor_facts
    loads the vendor facts a case accepted over A2A, and vendor_contact builds the vendor contact over this wiring's
    context (desk.vendors); without them the M3 vendor stub stays."""
    budget = Budget()
    context = AgentContext(source, models, trace, budget, vendor_facts=vendor_facts, case_budget=case_budget)
    context.remembered = getattr(services.memory, "remembered_conversions", None)
    context.precedents = getattr(services.memory, "planning_precedents", None)
    proposer = getattr(services.memory, "proposer", None)
    if proposer is not None:
        proposer.used = context.used_vendor_factors
    context.after_screen = after_screen
    if vendor_contact is not None:
        services.vendors = vendor_contact(context)
        # M8: memory keeps each completed reply as unverified claims, before its evidence is stored.
        hook = getattr(services.memory, "on_vendor_reply", None)
        if hook is not None and hasattr(services.vendors, "on_reply"):
            services.vendors.on_reply = hook
    services.planner = AgentPlanner(context)
    services.dispatcher = AgentDispatcher(context)
    services.retriever = AgentRetriever(context)
    services.verifier = AgentVerifier(context)
    services.decision_maker = AgentDecisionMaker(context)
    services.budget = budget
    return services


def database_agent_services(
    services: CaseServices,
    database: Any,
    trace: TraceWriter,
    models: ModelFactory | None,
    after_screen: Callable[[AgentContext, CaseState, int | None], None] | None = None,
    *,
    vendor_facts: Callable[[uuid.UUID | None], VendorRecordFacts] | None = None,
    vendor_contact: Callable[[AgentContext], VendorContact] | None = None,
    case_budget: CaseBudget | None = None,
) -> CaseServices:
    """The agent wiring over desk's database, with the service's own model factory (None without keys) and the
    configured per-case budget (desk.safety.tool_policy.CaseBudget.from_env; the defaults when None)."""
    return agent_services(
        services,
        PostgresAgentSource(database),
        trace,
        models,
        after_screen,
        vendor_facts=vendor_facts,
        vendor_contact=vendor_contact,
        case_budget=case_budget,
    )


__all__ = [
    "AGENT_LABEL",
    "AgentContext",
    "agent_services",
    "database_agent_services",
    "stop_reason",
]
