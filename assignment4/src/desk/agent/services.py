"""The thin agent's case services: the planner, the dispatcher, the retriever, the verifier and the decision
maker that the case graph's nodes call (plan Section 4.1, M3 minimal plan-and-act loop; plan row A-5).

One CaseWork per case holds what the steps found within one run segment: the ledger book, the retrieval
round, the clause reader's statements, the governing terms and the assessment. The graph state keeps only
its fixed closed types (desk.state), so the terms do not survive a segment: the clause reader runs only
inside the fetch-terms step, and a segment that finds no read terms (the one after a controller asked for
more evidence, or after a restart) revises the plan to run again from that step, with all its checks.

- draft: one planner call (desk.agent.planner) whose input the closed-type allowlist builds.
- dispatch: each ledger step runs in code as a typed operation through the tool policy (default deny,
  argument models, budgets, a tool-call event per request); a successful ledger step makes no model call.
- retrieval (the fetch-terms step): one-shot retrieval and one clause reader call, then M5's iterative loop
  (desk.retrieval.loop) with its own reading where it is wired. The terms are kept only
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
model-token and tool-call budgets count the case's telemetry rows, so they hold across segments.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from servicekit.trace import TraceUnavailableError, TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..baseline import FREIGHT as FREIGHT_TOPIC
from ..baseline import POLICY_TOPICS, Citations
from ..baseline import TAXES as TAX_TOPIC
from ..baseline_ledger import LedgerBook, PurchaseOrder, Section
from ..model_factory import ModelFactory
from ..ports import Budget, CaseServices
from ..safety.tool_policy import (
    BudgetExhaustedError,
    BudgetMeter,
    CaseBudget,
    ToolDeniedError,
    ToolPolicy,
    ToolRegistry,
    ToolSpec,
)
from ..state import (
    ApprovalRoute,
    BudgetUse,
    CaseState,
    Citation,
    CodeText,
    DecisionProposal,
    ExceptionCode,
    LedgerCode,
    LineKind,
    MismatchRecord,
    ParkReason,
    PlanStep,
    PlanVersion,
    Predicate,
    ProposedDecision,
    StepOutcome,
    Verification,
)
from .assess import Assessment, CaseDates, CaseInputs, ContractRules, NeedSection, NeedTopic, default_payment_run
from .citations import CitationCheck, CitationVerifier
from .clause_reader import ClauseReader, ClauseReadError, ClauseReading
from .planner import DraftResult, PlanningFacts, ThinPlanner, order_ref, vendor_ref
from .retrieval import RetrievalRound, need_codes, needs_of, one_shot
from .source import AgentSource, CaseUsage, HistoryLine, PostgresAgentSource
from .terms import GoverningTerms, NeedKind, governing_terms

AGENT_LABEL = "thin agent (M3): planner call, typed ledger steps, one-shot retrieval, clause reader"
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
RULE_BUDGET = "a case that reaches a per-case budget is parked"


def stop_reason(error: BaseException) -> ParkReason:
    """The park reason of a failure that stops a case: the trace, a budget, the tool policy, or a dependency
    (the database, a model route or another service)."""
    if isinstance(error, TraceUnavailableError):
        return ParkReason.TRACE_UNAVAILABLE
    if isinstance(error, BudgetExhaustedError):
        return ParkReason.BUDGET_EXHAUSTED
    if isinstance(error, ToolDeniedError):
        return ParkReason.TOOL_DENIED
    return ParkReason.DEPENDENCY_UNAVAILABLE


class _Arguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class OrderNumberArguments(_Arguments):
    po_number: str = Field(pattern=r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}")


class VendorArguments(_Arguments):
    vendor_id: uuid.UUID


class InvoiceArguments(_Arguments):
    invoice_id: uuid.UUID


class OrderLoaded(_Arguments):
    found: bool
    open: bool
    lines: int = Field(ge=0)


class ReceiptsLoaded(_Arguments):
    lines_compared: int = Field(ge=0)
    lines_covered: int = Field(ge=0)


class PayableComputed(_Arguments):
    computed: bool
    decision: ProposedDecision | None = None
    payable_cents: int | None = Field(default=None, ge=0)
    exception_codes: tuple[str, ...] = ()


@dataclass
class CaseWork:
    """What the steps of one case found in this run segment (process memory only)."""

    case_id: uuid.UUID
    meter: BudgetMeter | None = None
    model_calls: int = 0
    book: LedgerBook | None = None
    planning: PlanningFacts | None = None
    found: RetrievalRound | None = None
    read_attempted: bool = False
    reading: ClauseReading | None = None
    terms: GoverningTerms | None = None
    quarantined: GoverningTerms | None = None
    gaps: list[str] = field(default_factory=list)
    assessment: Assessment | None = None
    checks: list[CitationCheck] = field(default_factory=list)
    uncited_needs: int = 0
    proposal: DecisionProposal | None = None
    draft: DraftResult | None = None
    dates: CaseDates | None = None
    history: tuple[HistoryLine, ...] | None = None
    groups: dict[uuid.UUID, str] | None = None
    park: ParkReason | None = None
    park_detail: str | None = None
    # M5: the iterative retrieval's citations of an assessment's final evidence needs and the needs left without
    # one, with the reason (desk.retrieval.loop); None while the loop has not finished.
    citations_for: Callable[[Assessment], tuple[tuple[Citation, ...], dict[str, str]]] | None = None
    retrieval: Any = None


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


def price_stand_ins(facts_items: Sequence[str], terms: GoverningTerms) -> list[str]:
    """The invoiced items whose price in force no candidate section states."""
    return [item for item in facts_items if item not in terms.prices and item not in terms.tiers]


class AgentContext:
    """The shared state of one CaseServices instance: the reads, the model calls and each case's work."""

    def __init__(
        self, source: AgentSource, models: ModelFactory | None, trace: TraceWriter, budget: Budget | None = None
    ) -> None:
        self.source = source
        self.models = models
        self.trace = trace
        self.budget = budget or Budget()
        self.case_budget = CaseBudget()
        self.reader = ClauseReader(models) if models is not None else None
        self.planner = ThinPlanner(models, trace)
        self._work: dict[uuid.UUID, CaseWork] = {}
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
        """The case's tool and token meter, started from its telemetry rows so the budgets span segments."""
        work = self.work(state)
        if work.meter is None:
            usage = self.source.case_usage(work.case_id) if state.get("case_id") is not None else CaseUsage()
            steps = (state.get("budget_use") or BudgetUse()).steps
            work.meter = BudgetMeter(
                self.case_budget, steps=steps, tool_calls=usage.tool_calls, model_tokens=usage.model_tokens
            )
            work.model_calls = usage.model_calls
        return work.meter

    def admit_model_call(self, state: CaseState) -> None:
        """Raises BudgetExhaustedError when the case has spent its model calls or model tokens."""
        meter = self.meter(state)
        work = self.work(state)
        if work.model_calls >= self.budget.max_model_calls:
            raise BudgetExhaustedError("model-call budget exhausted")
        if meter.model_tokens >= min(self.budget.max_model_tokens, self.case_budget.max_model_tokens):
            raise BudgetExhaustedError("model-token budget exhausted")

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
        )
        return ContractRules(inputs)

    def planning(self, state: CaseState) -> PlanningFacts:
        work = self.work(state)
        if work.planning is None:
            facts = state["facts"]
            rules = self.rules(state)
            cited = rules.rules.cited_order()
            compared, _ = rules.compared_order()
            work.planning = PlanningFacts(
                vendor=vendor_ref(str(facts.vendor_code), state["vendor_id"]),
                invoice_id=work.case_id,
                cited_order=order_ref(cited.po_number, cited.po_id) if cited is not None else None,
                cited_order_matches=cited is not None and rules.rules.matches(cited),
                compared_order_code=LedgerCode(compared.po_number) if compared is not None else None,
                needs=need_codes(needs_of(facts)),
            )
        return work.planning

    def planning_without_ledger(self, state: CaseState) -> PlanningFacts:
        """The planning facts that need no ledger read, for a case whose ledger cannot be read."""
        facts = state["facts"]
        return PlanningFacts(
            vendor=vendor_ref(str(facts.vendor_code), state["vendor_id"]),
            invoice_id=self.work(state).case_id,
            cited_order=None,
            cited_order_matches=False,
            compared_order_code=None,
            needs=need_codes(needs_of(facts)),
        )

    # The fetch-terms step.
    def fetch_terms(self, state: CaseState, step_index: int | None) -> CaseWork:
        """The one-shot screen (one round, one clause reader call), once per segment and only from the fetch-terms
        step, then M5's loop (after_screen); the terms are kept only when they pass every check, and the case parks
        otherwise."""
        work = self.work(state)
        if work.read_attempted or work.park is not None:
            return work
        work.read_attempted = True
        facts = state["facts"]
        try:
            book = self.book(state)
            found = one_shot(self.source, book, state["vendor_id"], facts)
            self.groups(state)
            self._record_injection(state, found)
        except Exception as error:
            self.stop(state, stop_reason(error), f"retrieval stopped: {type(error).__name__}")
            return work
        self.read_round(state, found, step_index)
        if self.after_screen is not None and work.park is None and work.terms is not None:
            self.after_screen(self, state, step_index)
        return work

    def read_round(self, state: CaseState, found: RetrievalRound, step_index: int | None) -> None:
        """One clause reader call over a round's candidate sections; work.terms is set only when the terms pass
        every check, and the case parks otherwise (the one-shot screen, and M5's reading of the sections its
        loop cited)."""
        work = self.work(state)
        facts = state["facts"]
        book = self.book(state)
        groups = self.groups(state)
        work.found = found
        if self.reader is None:
            self.stop(state, ParkReason.DEPENDENCY_UNAVAILABLE, "no model factory is configured")
            return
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
            return
        except Exception as error:  # a model route, the trace, the database or the model budget
            reason = stop_reason(error)
            self.stop(state, reason, f"the clause reader did not answer: {type(error).__name__}")
            if reason is ParkReason.BUDGET_EXHAUSTED:
                self.guard(
                    state, "retrieval", GuardrailLayer.TOOL_POLICY, GuardrailAction.PARKED, RULE_BUDGET, str(error)
                )
            return
        work.reading = reading
        self.charge_model(state, reading.model_calls, reading.input_tokens + reading.output_tokens)
        statements = reading.statements
        if statements.drops:
            counts = Counter(reason.value for reason in statements.drops)
            detail = ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))
            self.guard(
                state, "retrieval", GuardrailLayer.RETRIEVAL_AUTHORITY, GuardrailAction.BLOCKED, RULE_DROPPED, detail
            )
        ranks = {candidate.section.section_id: candidate.rank() for candidate in found.candidates}
        numbers = {item.item_id: item.item_number for item in book.items}
        item_groups = {numbers[item_id]: group for item_id, group in groups.items() if item_id in numbers}
        terms = governing_terms(statements, ranks, item_groups)
        try:
            unverified = self.unverified_sections(state, terms)
        except Exception as error:
            self.stop(state, stop_reason(error), f"the citation verifier could not read: {type(error).__name__}")
            return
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
            return
        gaps = [f"no governing statement for {need.value}" for need in coverage_gaps(found, terms)]
        if statements.drops:
            gaps.append(f"{statements.dropped} statement(s) dropped by validation")
        if gaps:
            work.gaps = gaps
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
        work.terms = terms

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
        work = self.work(state)
        if work.assessment is None and work.terms is not None and work.park is None:
            work.assessment = self.rules(state, work.terms).assess()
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


def _failed_outcome(step: PlanStep, plan_version: int) -> StepOutcome:
    observed = tuple((condition.predicate, False) for condition in step.expects)
    return StepOutcome(plan_version=plan_version, step_index=step.index, held=False, observed=observed)


class AgentPlanner:
    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def draft(self, state: CaseState) -> PlanVersion:
        context = self._context
        work = context.work(state)
        withheld: str | None = None
        try:
            facts = context.planning(state)
        except Exception as error:
            context.stop(state, stop_reason(error), f"the ledger could not be read: {type(error).__name__}")
            facts = context.planning_without_ledger(state)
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
        work.draft = context.planner.draft(state, facts, withheld=withheld)
        context.charge_model(state, work.draft.model_calls, work.draft.model_tokens)
        return work.draft.plan

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
        context = self._context
        work = context.work(state)
        refetch = work.terms is None and not work.read_attempted and work.park is None
        try:
            facts: PlanningFacts | None = context.planning(state)
        except Exception as error:
            context.stop(state, stop_reason(error), f"the ledger could not be read: {type(error).__name__}")
            facts = None
        return ThinPlanner.revise(state, mismatch, facts, refetch_terms=refetch)

    def park_reason(self, state: CaseState) -> ParkReason | None:
        """The reason the case must park now, or None (desk.planning.nodes.requested_park)."""
        return self._context.work(state).park


class AgentDispatcher:
    """Runs each ledger step in code as a typed operation through the tool policy."""

    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def _registry(self, state: CaseState) -> ToolRegistry:
        context = self._context

        def order_of(number: str) -> PurchaseOrder | None:
            rules = context.rules(state).rules
            wanted = rules.normalized(number)
            orders = rules.book.purchase_orders
            return next((order for order in orders if wanted and rules.normalized(order.po_number) == wanted), None)

        def load_order(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, OrderNumberArguments)
            order = order_of(arguments.po_number)
            rules = context.rules(state).rules
            matches = order is not None and all(
                item is not None and item.item_id in {line.item_id for line in order.lines}
                for item in (rules.item_of(line) for line in rules.goods_lines())
            )
            return OrderLoaded(
                found=matches, open=order is not None and order.status == "open", lines=len(order.lines) if order else 0
            )

        def find_order(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, VendorArguments)
            order, _ = context.rules(state).compared_order()
            return OrderLoaded(found=order is not None, open=order is not None, lines=len(order.lines) if order else 0)

        def load_receipts(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, OrderNumberArguments)
            order = order_of(arguments.po_number)
            if order is None:
                return ReceiptsLoaded(lines_compared=0, lines_covered=0)
            rules = context.rules(state, context.work(state).terms)
            lines = rules.compare(order)
            covered = sum(1 for line in lines if not line.unresolved and not line.over_receipt)
            return ReceiptsLoaded(lines_compared=len(lines), lines_covered=covered)

        def compute(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, InvoiceArguments)
            assessment = context.assessment(state)
            if assessment is None:
                return PayableComputed(computed=False)
            return PayableComputed(
                computed=True,
                decision=assessment.decision,
                payable_cents=assessment.payable_cents,
                exception_codes=(assessment.code.value,) if assessment.code is not None else (),
            )

        registry = ToolRegistry()
        registry.register(ToolSpec("load_purchase_order", "ledger_read", OrderNumberArguments, load_order))
        registry.register(ToolSpec("find_purchase_order", "ledger_read", VendorArguments, find_order))
        registry.register(ToolSpec("load_receipts", "ledger_read", OrderNumberArguments, load_receipts))
        registry.register(ToolSpec("compute_payable", "ledger_compute", InvoiceArguments, compute))
        return registry

    def run(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        context = self._context
        work = context.work(state)
        if work.park is not None:
            return _failed_outcome(step, plan_version)
        arguments = step.action.model_dump(mode="json", exclude={"kind"})
        if step.action.kind == "compute_payable":
            arguments = {"invoice_id": arguments["invoice_id"]}
        try:
            meter = context.meter(state)
            result = ToolPolicy(self._registry(state), context.trace).invoke(
                step.action.kind,
                arguments,
                meter,
                case_id=state.get("case_id"),
                run_id=state.get("run_id"),
                node="dispatch",
            )
        except Exception as error:  # classified: trace, budget, tool policy, or a dependency such as the database
            reason = stop_reason(error)
            context.stop(state, reason, f"step {step.index} ({step.action.kind}) stopped: {type(error).__name__}")
            if reason in (ParkReason.BUDGET_EXHAUSTED, ParkReason.TOOL_DENIED):
                context.guard(
                    state,
                    "dispatch",
                    GuardrailLayer.TOOL_POLICY,
                    GuardrailAction.PARKED,
                    RULE_BUDGET if reason is ParkReason.BUDGET_EXHAUSTED else "a denied tool request parks the case",
                    f"{step.action.kind}: {error}",
                )
            return _failed_outcome(step, plan_version)
        meter.steps += 1
        values: dict[Predicate, bool] = {}
        if isinstance(result, OrderLoaded):
            values = {Predicate.PURCHASE_ORDER_FOUND: result.found, Predicate.PURCHASE_ORDER_OPEN: result.open}
        elif isinstance(result, ReceiptsLoaded):
            values = {
                Predicate.RECEIPTS_COVER_INVOICED_QUANTITY: result.lines_compared > 0
                and result.lines_covered == result.lines_compared
            }
        elif isinstance(result, PayableComputed):
            values = {Predicate.PAYABLE_COMPUTED: result.computed}
        observed = tuple((condition.predicate, values.get(condition.predicate, False)) for condition in step.expects)
        held = all(value == condition.expected for (_, value), condition in zip(observed, step.expects, strict=True))
        return StepOutcome(plan_version=plan_version, step_index=step.index, held=held, observed=observed)


class AgentRetriever:
    """The fetch-terms step: one-shot retrieval and one clause reader call, with every check of the terms."""

    label = AGENT_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def retrieve(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        work = self._context.fetch_terms(state, step.index)
        verified = work.terms is not None and work.park is None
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
        if work.terms is None:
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
                context.stop(state, ParkReason.EVIDENCE_GAP, NEED_UNCITED)
            paying = proposal.decision in (ProposedDecision.PAY_IN_FULL, ProposedDecision.PAY_IN_PART)
            if paying and work.gaps:
                failed.append(GAP_BLOCKS_PAYMENT)
                context.stop(state, ParkReason.EVIDENCE_GAP, GAP_BLOCKS_PAYMENT)
                context.guard(
                    state,
                    "verify",
                    GuardrailLayer.RETRIEVAL_AUTHORITY,
                    GuardrailAction.PARKED,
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


def agent_services(
    services: CaseServices,
    source: AgentSource,
    trace: TraceWriter,
    models: ModelFactory | None,
    after_screen: Callable[[AgentContext, CaseState, int | None], None] | None = None,
) -> CaseServices:
    """The case services of the agent wiring, on top of the given services' approval store and case recorder.

    after_screen is M5's iterative retrieval, run after the one-shot screen of the fetch-terms step."""
    budget = Budget()
    context = AgentContext(source, models, trace, budget)
    context.after_screen = after_screen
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
) -> CaseServices:
    """The agent wiring over desk's database, with the service's own model factory (None without keys)."""
    return agent_services(services, PostgresAgentSource(database), trace, models, after_screen)


__all__ = [
    "AGENT_LABEL",
    "AgentContext",
    "agent_services",
    "database_agent_services",
    "stop_reason",
]
