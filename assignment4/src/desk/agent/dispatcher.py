"""The dispatcher of the agent wiring: each ledger step of a plan runs in code as a typed ledger operation.

A deterministic dispatcher (plan Section 4.1; ADR 0017, item 1b): the step's kind names a registered tool of
the tool policy (default deny, argument models, budgets, one tool_call record per request), its handler reads
the ledger through the case's AgentContext, and the step's observed predicates come from the handler's typed
result. No step here calls a model, and this module imports no model client (check T-PLAN-07): a successful
ledger step goes to the check node with no model call.

The handlers record what the plan established (desk.agent.services.CaseWork): the order a held load or search
confirmed and whether the printed number failed, so that the payable follows the plan's own observations.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from servicekit.trace import TraceUnavailableError
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..baseline_ledger import PurchaseOrder
from ..safety.tool_policy import BudgetExhaustedError, ToolDeniedError, ToolPolicy, ToolRegistry, ToolSpec
from ..state import (
    CaseState,
    DisputeTopic,
    MismatchRecord,
    OpenVendorDispute,
    ParkReason,
    PlanStep,
    Predicate,
    ProposedDecision,
    StepOutcome,
)

if TYPE_CHECKING:
    from .services import AgentContext

RULE_BUDGET = "a case that reaches a per-case budget is parked"
RULE_DENIED = "a denied tool request parks the case"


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
    # Anchored (M9): pydantic searches a pattern, so without ^ and $ any text that held a code passed.
    po_number: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$")


class VendorArguments(_Arguments):
    vendor_id: uuid.UUID


class InvoiceArguments(_Arguments):
    invoice_id: uuid.UUID


class OrderLoaded(_Arguments):
    found: bool
    open: bool
    lines: int = Field(ge=0)
    prices_match: bool = True


class ReceiptsLoaded(_Arguments):
    lines_compared: int = Field(ge=0)
    lines_covered: int = Field(ge=0)


class PayableComputed(_Arguments):
    computed: bool
    decision: ProposedDecision | None = None
    payable_cents: int | None = Field(default=None, ge=0)
    exception_codes: tuple[str, ...] = ()


def _failed_outcome(step: PlanStep, plan_version: int) -> StepOutcome:
    observed = tuple((condition.predicate, False) for condition in step.expects)
    return StepOutcome(plan_version=plan_version, step_index=step.index, held=False, observed=observed)


DISPATCHER_LABEL = "agent dispatcher (M4): typed ledger steps through the tool policy, no model call"


class AgentDispatcher:
    """Runs each ledger step in code as a typed operation through the tool policy; no step calls a model."""

    label = DISPATCHER_LABEL

    def __init__(self, context: AgentContext) -> None:
        self._context = context

    def _registry(self, state: CaseState) -> ToolRegistry:
        context = self._context
        work = context.work(state)
        printed = state["facts"].po_number_as_billed

        def establish(order: PurchaseOrder | None, *, by_search: bool) -> None:
            work.order_step_ran = True
            work.order = order
            failed = by_search or printed is None
            if order is not None and not by_search and printed is not None:
                rules = context.rules(state).rules
                failed = rules.normalized(order.po_number) != rules.normalized(str(printed))
            work.order_reference_failed = failed
            work.assessment = work.proposal = None

        def load_order(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, OrderNumberArguments)
            order = context.order_of(state, arguments.po_number)
            rules = context.rules(state).rules
            covers = order is not None and all(
                item is not None and item.item_id in {line.item_id for line in order.lines}
                for item in (rules.item_of(line) for line in rules.goods_lines())
            )
            is_open = order is not None and order.status == "open"
            work.order_step_ran = True
            if covers and is_open:
                establish(order, by_search=False)
            elif work.order is None:
                work.order_reference_failed = True  # the printed or loaded number gave no usable order
                work.assessment = work.proposal = None
            return OrderLoaded(
                found=covers,
                open=is_open,
                lines=len(order.lines) if order else 0,
                prices_match=order is not None and billed_prices_match(order),
            )

        def billed_prices_match(order: PurchaseOrder) -> bool:
            """Every goods line billed in its order line's unit is billed at that line's price or at a unit price
            in force that the terms read so far state for the item."""
            rules = context.rules(state).rules
            terms = context.plan_terms(state)
            for line in rules.goods_lines():
                order_line = rules.order_line_for(order, line)
                if order_line is None or str(line.unit) != order_line.uom:
                    continue
                stated = terms.prices.get(str(line.item_number)) if line.item_number is not None else None
                in_force = (
                    stated.unit_price_cents if stated is not None and str(stated.unit) == order_line.uom else None
                )
                if line.unit_price_cents not in (order_line.unit_price_cents, in_force):
                    return False
            return True

        def find_order(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, VendorArguments)
            candidates = context.covering_orders(state)
            # Exactly one covering order is found; several are a mismatch whose diagnosis says whether they give
            # one result, and the reviser chooses (another order, the vendor's shipment record, or a person).
            # M7: the vendor's accepted shipment record may name one of several.
            candidates = context.named_by_vendor(state, candidates) or candidates
            found = len(candidates) == 1
            work.order_step_ran = True
            if found:
                establish(candidates[0], by_search=True)
            elif work.order is None:
                work.order_reference_failed = True  # no order, or several that give different results
                work.assessment = work.proposal = None
            return OrderLoaded(found=found, open=found, lines=len(candidates[0].lines) if found else 0)

        def load_receipts(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, OrderNumberArguments)
            order = context.order_of(state, arguments.po_number)
            if order is None:
                return ReceiptsLoaded(lines_compared=0, lines_covered=0)
            lines = context.rules(state, context.plan_terms(state)).compare(order)
            covered = sum(1 for line in lines if not line.unresolved and not line.over_receipt)
            return ReceiptsLoaded(lines_compared=len(lines), lines_covered=covered)

        def compute(arguments: BaseModel) -> BaseModel:
            assert isinstance(arguments, InvoiceArguments)
            work.assessment = work.proposal = None
            assessment = context.assessment(state)
            if assessment is None:
                return PayableComputed(computed=False)
            if any(
                line.memory_dropped_by_price for line in assessment.lines
            ) and DisputeTopic.UNIT_CONVERSION not in context._asked_topics(state):
                # M8: a remembered factor stopped reconciling once the prices were read. The step fails, so that the
                # reviser is offered the contract's unit terms and the vendor's record, as it is without memory.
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
        return self._observe(state, step, plan_version, node="dispatch")

    def begin_recheck(self, state: CaseState) -> None:
        """Discard stale read-through caches, not budgets, evidence or recorded holds. Rebuild the prefix in order."""
        work = self._context.work(state)
        work.book = work.groups = work.history = work.dates = work.plan_input = work.vendor_facts = None
        work.assessment = work.proposal = work.order = work.terms = None
        work.order_step_ran = work.order_reference_failed = False
        work.unit_terms_read = work.amendment_terms_read = False
        work.reads.clear()
        # M8: a fact may be confirmed or superseded while the case waits.
        work.remembered = None
        work.rounds.clear()
        work.loop_sections.clear()
        work.workspace = work.loop_reading = work.loop_record = None
        work.loop_reads = work.loop_basis = work.citations_for = work.retrieval = None
        work.final_record = work.note_final = None

    def recheck(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        """Only the registered, policy-checked ledger reads/computation; never the retrieval or vendor executor."""
        return self._observe(state, step, plan_version, node="check")

    def _observe(self, state: CaseState, step: PlanStep, plan_version: int, *, node: str) -> StepOutcome:
        context = self._context
        work = context.work(state)
        if work.park is not None:
            return _failed_outcome(step, plan_version)
        arguments = step.action.model_dump(mode="json", exclude={"kind"})
        if step.action.kind == "compute_payable":
            arguments = {"invoice_id": arguments["invoice_id"]}
        policy = ToolPolicy(self._registry(state), context.trace)
        try:
            meter = context.meter(state)
            result = policy.invoke(
                step.action.kind,
                arguments,
                meter,
                case_id=state.get("case_id"),
                run_id=state.get("run_id"),
                node=node,
            )
        except Exception as error:  # classified: trace, budget, tool policy, or a dependency such as the database
            context.note_evidence(state, plan_version, step.index, policy.last_event_id)
            reason = stop_reason(error)
            context.stop(state, reason, f"step {step.index} ({step.action.kind}) stopped: {type(error).__name__}")
            if reason in (ParkReason.BUDGET_EXHAUSTED, ParkReason.TOOL_DENIED):
                context.guard(
                    state,
                    node,
                    GuardrailLayer.TOOL_POLICY,
                    GuardrailAction.PARKED,
                    RULE_BUDGET if reason is ParkReason.BUDGET_EXHAUSTED else RULE_DENIED,
                    f"{step.action.kind}: {error}",
                )
            return _failed_outcome(step, plan_version)
        context.note_evidence(state, plan_version, step.index, policy.last_event_id)
        meter.steps += 1
        values: dict[Predicate, bool] = {}
        if isinstance(result, OrderLoaded):
            values = {
                Predicate.PURCHASE_ORDER_FOUND: result.found,
                Predicate.PURCHASE_ORDER_OPEN: result.open,
                Predicate.UNIT_PRICE_WITHIN_CONTRACT: result.prices_match,
            }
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

    def evidence_of(self, state: CaseState, plan_version: int, step_index: int) -> tuple[uuid.UUID, ...]:
        return self._context.evidence_of(plan_version, step_index, state)

    def note_dispute(self, state: CaseState, step: PlanStep) -> None:
        """A vendor dispute step ran: its topic is not offered again in a revision of this case."""
        if isinstance(step.action, OpenVendorDispute):
            asked = self._context.work(state).asked
            if step.action.topic not in asked:
                asked.append(step.action.topic)

    def note_verification(self, state: CaseState, mismatch: MismatchRecord) -> None:
        """A mismatch that the verify node recorded: its revision may not accept the observed state."""
        self._context.work(state).verify_mismatches.add(mismatch.mismatch_id)
