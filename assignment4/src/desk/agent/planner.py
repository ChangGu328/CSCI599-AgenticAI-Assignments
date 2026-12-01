"""The thin agent's planner: one model call that writes a typed plan from the fixed step vocabulary.

The planner's input is built only by desk.safety.allowlist.PlannerPromptBuilder from closed values: the
vendor and the cited purchase order as ledger references that a lookup produced, the case's invoice id, the
invoice and run dates, counts and line kinds. The clerk's instruction and the invoice's free text are given
to the builder as UntrustedText, so it excludes them and writes one guardrail event per field; no contract
text, clause reader answer or raw string can reach the prompt, because the builder refuses every value
that is not a closed type.

The reply is an object of PLAN_SCHEMA: step kinds of desk.state (open_vendor_dispute is not offered in M3,
which has no vendor channel) with ledger identifiers as arguments. Code validates it before execution
(validate_plan): every identifier must be one the input gave, fetch_terms must come before
compute_payable and compute_payable must be the last step; code attaches each step's postconditions from
the closed catalogue (EXPECTATIONS). A plan that fails validation is not executed: the guardrail event
names the reason and a plan that code builds from the same closed values (default_steps) runs instead. A
revision is written by code from the recorded mismatch (revise); M4 replaces it with the planner's own
revision among real alternatives.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..model_factory import ModelFactory, ModelRequest
from ..safety.allowlist import PlannerPromptBuilder
from ..state import (
    CaseState,
    ComputePayable,
    ExceptionCode,
    FetchTerms,
    FindPurchaseOrder,
    LedgerCode,
    LedgerKind,
    LedgerRef,
    LineKind,
    LoadPurchaseOrder,
    LoadReceipts,
    MismatchRecord,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
    RevisionKind,
    StepAction,
    UntrustedText,
)

NODE = "draft"
PLANNED_KINDS: tuple[str, ...] = (
    "load_purchase_order",
    "find_purchase_order",
    "load_receipts",
    "fetch_terms",
    "compute_payable",
)
MAX_STEPS = 8
# The closed catalogue of postconditions per step kind; code attaches them, no model writes them.
EXPECTATIONS: dict[str, tuple[Predicate, ...]] = {
    "load_purchase_order": (Predicate.PURCHASE_ORDER_FOUND, Predicate.PURCHASE_ORDER_OPEN),
    "find_purchase_order": (Predicate.PURCHASE_ORDER_FOUND,),
    "load_receipts": (Predicate.RECEIPTS_COVER_INVOICED_QUANTITY,),
    "fetch_terms": (Predicate.TERMS_CITED_AND_VERIFIED,),
    "compute_payable": (Predicate.PAYABLE_COMPUTED,),
    # M7: a revision keeps the dispute step of an earlier version, so the catalogue holds its postcondition too.
    "open_vendor_dispute": (Predicate.VENDOR_REPLY_RECEIVED,),
}
RULE_PLAN_REFUSED = "a plan that fails validation is not executed"

PLANNER_SYSTEM = (
    "You plan how an accounts-payable desk investigates one supplier invoice. Write the plan as a list of"
    " steps from this fixed vocabulary only:\n"
    "- load_purchase_order (po_number): load the purchase order that the invoice cites; use it only when"
    " cited_purchase_order is given, with its code as po_number.\n"
    "- find_purchase_order (vendor_id): find the vendor's open purchase order that matches the invoice; use it"
    " when no cited purchase order is given or when it does not match.\n"
    "- load_receipts (po_number): load the goods receipts of the purchase order; after find_purchase_order,"
    " give po_number as null.\n"
    "- fetch_terms (vendor_id): read the contract terms that govern on the invoice date (prices, packs, volume"
    " pricing, payment, freight and tax terms).\n"
    "- compute_payable (invoice_id): compute the payable amount; it is always the last step.\n"
    "Copy identifiers exactly from the input, which is JSON built from verified ledger values: vendor_id is the"
    " ledger_id of vendor, po_number is the code of cited_purchase_order, invoice_id is invoice_id. Set an"
    " argument that a step does not take to null. Answer only with the JSON object of the schema."
)

_NULLABLE_TEXT = {"anyOf": [{"type": "string"}, {"type": "null"}]}
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(PLANNED_KINDS)},
                    "po_number": _NULLABLE_TEXT,
                    "vendor_id": _NULLABLE_TEXT,
                    "invoice_id": _NULLABLE_TEXT,
                },
                "required": ["kind", "po_number", "vendor_id", "invoice_id"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["steps"],
    "additionalProperties": False,
}


class PlanRefusedError(ValueError):
    """The planner's plan failed validation; the reason is generated by code."""


@dataclass(frozen=True)
class PlanningFacts:
    """The closed values that the plan may use, resolved by ledger lookups before the planner runs."""

    vendor: LedgerRef
    invoice_id: uuid.UUID
    cited_order: LedgerRef | None
    cited_order_matches: bool
    compared_order_code: LedgerCode | None
    needs: tuple[ExceptionCode, ...]


def expectations(kind: str) -> tuple[Postcondition, ...]:
    return tuple(Postcondition(predicate=predicate, expected=True) for predicate in EXPECTATIONS[kind])


def _step(index: int, action: StepAction) -> PlanStep:
    return PlanStep(index=index, action=action, expects=expectations(action.kind))


def default_steps(facts: PlanningFacts) -> list[StepAction]:
    """The plan that code builds from the same closed values when the planner's plan is refused."""
    actions: list[StepAction] = []
    if facts.cited_order is not None and facts.cited_order_matches:
        actions.append(LoadPurchaseOrder(po_number=facts.cited_order.code))
        actions.append(LoadReceipts(po_number=facts.cited_order.code))
    else:
        actions.append(FindPurchaseOrder(vendor_id=facts.vendor.ledger_id))
        if facts.compared_order_code is not None:
            actions.append(LoadReceipts(po_number=facts.compared_order_code))
    actions.append(FetchTerms(vendor_id=facts.vendor.ledger_id, needs=facts.needs))
    actions.append(ComputePayable(invoice_id=facts.invoice_id))
    return actions


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value is not None else None
    except ValueError:
        return None


def _names_vendor(value: Any, facts: PlanningFacts) -> bool:
    """The vendor argument names the case's vendor: its ledger id, or its verified ledger code."""
    return _uuid(value) == facts.vendor.ledger_id or value == str(facts.vendor.code)


def validate_plan(answer: Any, facts: PlanningFacts) -> list[StepAction]:
    """The typed steps of the planner's answer, or PlanRefusedError naming the first problem."""
    if not isinstance(answer, Mapping) or not isinstance(answer.get("steps"), list):
        raise PlanRefusedError("the answer holds no list of steps")
    raw: list[Any] = answer["steps"]
    if not 1 <= len(raw) <= MAX_STEPS:
        raise PlanRefusedError(f"a plan has 1 to {MAX_STEPS} steps")
    actions: list[StepAction] = []
    found_by_search = False
    loaded_cited = False
    for position, step in enumerate(raw):
        if not isinstance(step, Mapping) or step.get("kind") not in PLANNED_KINDS:
            raise PlanRefusedError(f"step {position} is not a step of the vocabulary")
        kind = str(step["kind"])
        if kind in ("find_purchase_order", "fetch_terms") and not _names_vendor(step.get("vendor_id"), facts):
            raise PlanRefusedError(f"step {position} names another vendor")
        if kind == "load_purchase_order":
            if facts.cited_order is None or step.get("po_number") != str(facts.cited_order.code):
                raise PlanRefusedError(f"step {position} names a purchase order that the invoice does not cite")
            loaded_cited = True
            actions.append(LoadPurchaseOrder(po_number=facts.cited_order.code))
        elif kind == "find_purchase_order":
            found_by_search = True
            actions.append(FindPurchaseOrder(vendor_id=facts.vendor.ledger_id))
        elif kind == "load_receipts":
            number = step.get("po_number")
            cited = facts.cited_order
            if cited is not None and number == str(cited.code) and loaded_cited and not found_by_search:
                actions.append(LoadReceipts(po_number=cited.code))
            elif number is None and found_by_search:
                if facts.compared_order_code is not None:
                    actions.append(LoadReceipts(po_number=facts.compared_order_code))
            else:
                raise PlanRefusedError(f"step {position} loads receipts of an order that no step loaded")
        elif kind == "fetch_terms":
            actions.append(FetchTerms(vendor_id=facts.vendor.ledger_id, needs=facts.needs))
        else:
            if _uuid(step.get("invoice_id")) != facts.invoice_id:
                raise PlanRefusedError(f"step {position} names another invoice")
            actions.append(ComputePayable(invoice_id=facts.invoice_id))
    kinds = [action.kind for action in actions]
    if kinds.count("fetch_terms") != 1 or kinds.count("compute_payable") != 1 or kinds[-1] != "compute_payable":
        raise PlanRefusedError("a plan fetches the terms once and ends with one compute_payable step")
    if not any(kind in ("load_purchase_order", "find_purchase_order") for kind in kinds):
        raise PlanRefusedError("a plan loads or finds the purchase order")
    return actions


def planner_fields(state: CaseState, facts: PlanningFacts) -> dict[str, Any]:
    """The named values of the planner's input: closed values, and the case's untrusted text, which the
    builder excludes with one guardrail event per field."""
    invoice = state["facts"]
    charges = sorted({line.line_kind for line in invoice.lines if line.line_kind != LineKind.GOODS})
    fields: dict[str, Any] = {
        "vendor": facts.vendor,
        "invoice_id": facts.invoice_id,
        "cited_purchase_order": facts.cited_order,
        "cited_purchase_order_matches": facts.cited_order_matches,
        "invoice_date": invoice.invoice_date,
        "goods_lines": sum(1 for line in invoice.lines if line.line_kind == LineKind.GOODS),
        "charges_billed": charges,
        "needs_from_terms": list(facts.needs),
    }
    if state.get("case_date") is not None:
        fields["case_date"] = state["case_date"]
    if state.get("scheduled_payment_run_date") is not None:
        fields["scheduled_payment_run_date"] = state["scheduled_payment_run_date"]
    held: Sequence[UntrustedText] = state.get("held_for_packet") or []
    for position, item in enumerate(held):
        fields[f"untrusted_{position}"] = item
    return fields


def vendor_ref(code: str, vendor_id: uuid.UUID) -> LedgerRef:
    return LedgerRef(kind=LedgerKind.VENDOR, code=LedgerCode(code), ledger_id=vendor_id)


def order_ref(code: str, po_id: uuid.UUID) -> LedgerRef:
    return LedgerRef(kind=LedgerKind.PURCHASE_ORDER, code=LedgerCode(code), ledger_id=po_id)


@dataclass(frozen=True)
class DraftResult:
    plan: PlanVersion
    from_model: bool
    refusal: str | None
    prompt: str
    model_calls: int = 0
    model_tokens: int = 0


class ThinPlanner:
    """The planner call and its validation; revisions are written by code."""

    def __init__(self, models: ModelFactory | None, trace: TraceWriter) -> None:
        self._models = models
        self._trace = trace
        self._builder = PlannerPromptBuilder(trace)

    def prompt(self, state: CaseState, facts: PlanningFacts) -> str:
        return str(
            self._builder.build(planner_fields(state, facts), case_id=state.get("case_id"), run_id=state.get("run_id"))
        )

    def draft(self, state: CaseState, facts: PlanningFacts, *, withheld: str | None = None) -> DraftResult:
        """The planner's validated plan, or the plan built by code when the model is not called (withheld
        names why: a budget or a dependency stopped the case), does not answer, or its plan is refused."""
        prompt = self.prompt(state, facts)
        refusal: str | None = withheld
        actions: list[StepAction] | None = None
        calls = tokens = 0
        if withheld is not None:
            pass
        elif self._models is None:
            refusal = "no model factory is configured"
        else:
            try:
                reply = self._models.call(
                    ModelRequest(system=PLANNER_SYSTEM, user=prompt, node=NODE, output_schema=PLAN_SCHEMA),
                    case_id=state.get("case_id"),
                    run_id=state.get("run_id"),
                )
                calls, tokens = reply.attempts, reply.input_tokens + reply.output_tokens
                actions = validate_plan(reply.structured, facts)
            except PlanRefusedError as error:
                refusal = str(error)
            except Exception as error:  # a model outage degrades to the code-built plan; the case goes on
                refusal = f"the planner did not answer: {type(error).__name__}"
        if actions is None:
            self._trace.write(
                "guardrail",
                case_id=str(state["case_id"]) if state.get("case_id") is not None else None,
                run_id=state.get("run_id"),
                node=NODE,
                layer=GuardrailLayer.TOOL_POLICY.value,
                action=GuardrailAction.BLOCKED.value,
                rule=RULE_PLAN_REFUSED,
                detail=f"{refusal}; the plan built by code from the same closed values runs instead",
            )
            actions = default_steps(facts)
        plan = PlanVersion(version=1, steps=tuple(_step(index, action) for index, action in enumerate(actions)))
        return DraftResult(
            plan=plan,
            from_model=refusal is None,
            refusal=refusal,
            prompt=prompt,
            model_calls=calls,
            model_tokens=tokens,
        )

    @staticmethod
    def revise(
        state: CaseState,
        mismatch: MismatchRecord | None,
        facts: PlanningFacts | None,
        *,
        refetch_terms: bool = False,
    ) -> PlanVersion:
        """A revision written by code: a purchase order that was not found or not open is replaced by the
        search for the matching order; when the case holds no read terms (a new run segment, such as the one
        after a controller asked for more evidence), the plan runs again from its fetch-terms step, so the
        clause reader runs only inside that step with its checks; any other mismatch, or a failed
        verification, continues with the remaining steps and parks the case once the revision budget is
        spent."""
        current = state["plans"][-1]
        done = state.get("next_step", 0)
        steps = list(current.steps)
        revised: list[StepAction] = [step.action for step in steps]
        kind: RevisionKind | None = None
        frozen = min(done, len(steps))
        order_failed = mismatch is not None and mismatch.predicate in (
            Predicate.PURCHASE_ORDER_FOUND,
            Predicate.PURCHASE_ORDER_OPEN,
        )
        failing = steps[mismatch.step_index] if mismatch is not None and mismatch.step_index < len(steps) else None
        fetch = next((step.index for step in steps if step.action.kind == "fetch_terms"), None)
        if refetch_terms and fetch is not None:
            kind, frozen = RevisionKind.STEP_ADDED, fetch
        elif (
            order_failed and failing is not None and failing.action.kind == "load_purchase_order" and facts is not None
        ):
            position = mismatch.step_index if mismatch is not None else 0
            rest: list[StepAction] = []
            for step in steps[position + 1 :]:
                if step.action.kind == "load_receipts":
                    if facts.compared_order_code is not None:
                        rest.append(LoadReceipts(po_number=facts.compared_order_code))
                    continue
                rest.append(step.action)
            revised = [step.action for step in steps[:position]]
            revised += [FindPurchaseOrder(vendor_id=facts.vendor.ledger_id), *rest]
            kind, frozen = RevisionKind.ALTERNATIVE_SOURCE, position
        elif mismatch is not None and failing is not None and mismatch.plan_version == current.version:
            frozen = min(mismatch.step_index + 1, len(steps))
        else:
            frozen = len(steps)
        return PlanVersion(
            version=current.version + 1,
            steps=tuple(_step(index, action) for index, action in enumerate(revised)),
            parent_version=current.version,
            frozen_through=frozen,
            revision_kind=kind,
            caused_by=mismatch.mismatch_id if mismatch is not None else None,
        )
