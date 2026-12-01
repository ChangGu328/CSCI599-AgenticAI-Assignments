"""The closed planning vocabulary of M4: step kinds, their postconditions, the planner's input and the draft check.

A plan is typed data (plan Section 4.1; ADR 0017, item 1a): a tuple of desk.state.PlanStep, each holding one
member of the step-kind union desk.state.StepAction with ledger identifiers as arguments. Decide is not a step
kind. This module holds what the planner model may write and how code checks it before anything runs:

- POSTCONDITIONS: the closed catalogue of predicates tied to each step kind. Code attaches them to every step;
  the model writes none of them, and only code evaluates them (ADR 0017, item 1c).
- PlanInput: the closed facts the planner reads. Every value is a closed type that the closed-type allowlist
  admits (desk.safety.allowlist): a ledger reference that a lookup produced, a UUID, a date, an integer, a
  boolean or an enumeration member. The printed purchase-order number is given only as a LedgerRef, and only
  when the vendor's ledger holds an order of that number; whether that order covers the invoice is not known
  before the step that loads it runs, so the planner cannot plan around a mismatch it has not observed.
- plan_schema: the planner's output schema for one case, the step-kind union as an anyOf of one object per
  offered kind, each holding only that kind's arguments, every argument an enumeration of the values the case
  allows. The schema has no free-text field.
- validate_draft: the typed steps of the planner's answer, or DraftRefusedError naming the first rule broken.
  The evidence needs of a fetch-terms step are typed data computed by code from the invoice facts (ADR 0017,
  item 3a), never written by the model: the first plan reads the terms the invoice alone calls for, and the
  unit-of-measure and superseding-amendment needs open only from an observation (desk.planning.revision).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from ..state import (
    ComputePayable,
    DisputeTopic,
    ExceptionCode,
    FetchTerms,
    FindPurchaseOrder,
    InvoiceFacts,
    LedgerRef,
    LineKind,
    LoadPurchaseOrder,
    LoadReceipts,
    OpenVendorDispute,
    PlanStep,
    Postcondition,
    Predicate,
    StepAction,
)
from .fact_refs import FactReferenceError, PlanningFact, PlanningPrecedent, parse_refs, refs_schema

MIN_STEPS = 2
MAX_STEPS = 8
STEP_KINDS: tuple[str, ...] = (
    "load_purchase_order",
    "find_purchase_order",
    "load_receipts",
    "fetch_terms",
    "compute_payable",
    "open_vendor_dispute",
)
LEDGER_KINDS: frozenset[str] = frozenset(
    {"load_purchase_order", "find_purchase_order", "load_receipts", "compute_payable"}
)
# The closed catalogue of postconditions per step kind (ADR 0017, item 1c).
POSTCONDITIONS: dict[str, tuple[Predicate, ...]] = {
    "load_purchase_order": (
        Predicate.PURCHASE_ORDER_FOUND,
        Predicate.PURCHASE_ORDER_OPEN,
        Predicate.UNIT_PRICE_WITHIN_CONTRACT,
    ),
    "find_purchase_order": (Predicate.PURCHASE_ORDER_FOUND,),
    "load_receipts": (Predicate.RECEIPTS_COVER_INVOICED_QUANTITY,),
    "fetch_terms": (Predicate.TERMS_CITED_AND_VERIFIED,),
    "compute_payable": (Predicate.PAYABLE_COMPUTED,),
    "open_vendor_dispute": (Predicate.VENDOR_REPLY_RECEIVED,),
}
# Units that name a container of several base units; a line billed in one may need a pack factor.
PACK_UNITS: frozenset[str] = frozenset({"CS", "BX", "PK", "BG", "RL"})
# The exception codes whose terms a first plan reads, by what the invoice bills (ADR 0017, item 3a). Pack sizes
# (unit_of_measure) and superseding amendments are not among them: they open only from an observation.
GOODS_CODES: tuple[ExceptionCode, ...] = (ExceptionCode.VOLUME_TIER, ExceptionCode.PRICE_ABOVE_CONTRACT)
PAYMENT_CODES: tuple[ExceptionCode, ...] = (ExceptionCode.EARLY_PAYMENT_DISCOUNT,)
CHARGE_CODES: tuple[ExceptionCode, ...] = (ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE,)
OBSERVED_CODES: tuple[ExceptionCode, ...] = (ExceptionCode.UNIT_OF_MEASURE, ExceptionCode.SUPERSEDING_AMENDMENT)


class DraftRefusedError(ValueError):
    """The planner's answer broke a rule of the vocabulary; the message is written by code."""


def postconditions(kind: str) -> tuple[Postcondition, ...]:
    return tuple(Postcondition(predicate=predicate, expected=True) for predicate in POSTCONDITIONS[kind])


def make_step(index: int, action: StepAction) -> PlanStep:
    return PlanStep(index=index, action=action, expects=postconditions(action.kind))


def first_needs(facts: InvoiceFacts) -> tuple[ExceptionCode, ...]:
    """The evidence needs of a first plan's fetch-terms step, computed from the invoice facts alone."""
    kinds = {line.line_kind for line in facts.lines}
    codes: list[ExceptionCode] = list(GOODS_CODES) if LineKind.GOODS in kinds else []
    codes += PAYMENT_CODES
    if kinds & {LineKind.FREIGHT, LineKind.TAX}:
        codes += CHARGE_CODES
    return tuple(codes)


@dataclass(frozen=True)
class PlanInput:
    """The closed facts of one case that the planner reads (every field admitted by the allowlist)."""

    vendor: LedgerRef
    invoice_id: uuid.UUID
    printed_order: LedgerRef | None
    order_number_printed: bool
    invoice_date: date
    due_date: date
    case_date: date | None
    payment_run_date: date | None
    goods_lines: int
    lines_in_pack_units: int
    lines_with_delivery_notes: int
    service_lines: int
    charges_billed: tuple[LineKind, ...]
    contract_reference_printed: bool
    remit_to_differs_from_vendor_master: bool
    needs: tuple[ExceptionCode, ...]
    earlier_versions: int = 0
    recalled_facts: tuple[PlanningFact, ...] = ()
    recalled_precedents: tuple[PlanningPrecedent, ...] = ()

    @property
    def fact_ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(fact.fact_id for fact in self.recalled_facts)

    @property
    def days_to_payment_run(self) -> int | None:
        return (self.payment_run_date - self.invoice_date).days if self.payment_run_date is not None else None

    def fields(self) -> dict[str, Any]:
        """The named values of the planner input, in the order the prompt lists them."""
        return {
            "vendor": self.vendor,
            "invoice_id": self.invoice_id,
            "printed_purchase_order": self.printed_order,
            "purchase_order_number_printed": self.order_number_printed,
            "printed_purchase_order_in_ledger": self.printed_order is not None,
            "invoice_date": self.invoice_date,
            "due_date": self.due_date,
            "case_date": self.case_date,
            "scheduled_payment_run_date": self.payment_run_date,
            "days_from_invoice_to_payment_run": self.days_to_payment_run,
            "days_from_invoice_to_due_date": (self.due_date - self.invoice_date).days,
            "goods_lines": self.goods_lines,
            "lines_billed_in_pack_units": self.lines_in_pack_units,
            "lines_with_delivery_note_numbers": self.lines_with_delivery_notes,
            "service_lines": self.service_lines,
            "charges_billed": list(self.charges_billed),
            "contract_reference_printed": self.contract_reference_printed,
            "remit_to_differs_from_vendor_master": self.remit_to_differs_from_vendor_master,
            "terms_the_fetch_terms_step_reads": list(self.needs),
            **(
                {"recalled_trusted_facts": [fact.fields() for fact in self.recalled_facts]}
                if self.recalled_facts
                else {}
            ),
            **(
                {"recalled_precedents": [item.fields() for item in self.recalled_precedents]}
                if self.recalled_precedents
                else {}
            ),
        }

    def offered_kinds(self) -> tuple[str, ...]:
        """The step kinds a first plan may hold: the printed order is loaded when the ledger holds it, searched
        for otherwise; a vendor dispute is offered only on a remit-to account that differs from the master."""
        kinds = ["load_purchase_order"] if self.printed_order is not None else ["find_purchase_order"]
        if self.printed_order is not None and self.goods_lines:
            kinds.append("load_receipts")
        kinds += ["fetch_terms", "compute_payable"]
        if self.remit_to_differs_from_vendor_master:
            kinds.append("open_vendor_dispute")
        return tuple(kinds)

    def offered_topics(self) -> tuple[DisputeTopic, ...]:
        return (DisputeTopic.BANK_DETAILS,) if self.remit_to_differs_from_vendor_master else ()


def build_plan_input(
    facts: InvoiceFacts,
    *,
    vendor: LedgerRef,
    invoice_id: uuid.UUID,
    printed_order: LedgerRef | None,
    bank_change: bool,
    case_date: date | None,
    payment_run_date: date | None,
    earlier_versions: int = 0,
) -> PlanInput:
    goods = [line for line in facts.lines if line.line_kind == LineKind.GOODS]
    charges = tuple(sorted({line.line_kind for line in facts.lines if line.line_kind != LineKind.GOODS}))
    return PlanInput(
        vendor=vendor,
        invoice_id=invoice_id,
        printed_order=printed_order,
        order_number_printed=facts.po_number_as_billed is not None,
        invoice_date=facts.invoice_date,
        due_date=facts.due_date,
        case_date=case_date,
        payment_run_date=payment_run_date,
        goods_lines=len(goods),
        lines_in_pack_units=sum(1 for line in goods if str(line.unit) in PACK_UNITS),
        lines_with_delivery_notes=sum(1 for line in goods if line.delivery_note_numbers),
        service_lines=sum(1 for line in goods if line.service_period_start is not None),
        charges_billed=charges,
        contract_reference_printed=facts.contract_reference is not None,
        remit_to_differs_from_vendor_master=bank_change,
        needs=first_needs(facts),
        earlier_versions=earlier_versions,
    )


def _const(value: str) -> dict[str, Any]:
    return {"type": "string", "enum": [value]}


def _step_object(kind: str, arguments: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"kind": _const(kind), **arguments},
        "required": ["kind", *arguments],
        "additionalProperties": False,
    }


def plan_schema(plan_input: PlanInput) -> dict[str, Any]:
    """The planner's output schema for this case: the union of the offered step kinds, closed arguments only."""
    vendor = _const(str(plan_input.vendor.ledger_id))
    branches: list[dict[str, Any]] = []
    for kind in plan_input.offered_kinds():
        if kind in ("load_purchase_order", "load_receipts"):
            assert plan_input.printed_order is not None
            branches.append(_step_object(kind, {"po_number": _const(str(plan_input.printed_order.code))}))
        elif kind == "find_purchase_order":
            branches.append(_step_object(kind, {"vendor_id": vendor}))
        elif kind == "fetch_terms":
            needs = {"type": "array", "items": {"type": "string", "enum": [code.value for code in plan_input.needs]}}
            branches.append(_step_object(kind, {"vendor_id": vendor, "needs": needs}))
        elif kind == "compute_payable":
            branches.append(_step_object(kind, {"invoice_id": _const(str(plan_input.invoice_id))}))
        else:
            topics = {"type": "string", "enum": [topic.value for topic in plan_input.offered_topics()]}
            branches.append(_step_object(kind, {"vendor_id": vendor, "topic": topics}))
    if plan_input.fact_ids:
        for branch in branches:
            branch["properties"]["memory_refs"] = refs_schema(plan_input.fact_ids)
            branch["required"].append("memory_refs")
    return {
        "type": "object",
        "properties": {"steps": {"type": "array", "items": {"anyOf": branches}}},
        "required": ["steps"],
        "additionalProperties": False,
    }


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


ARGUMENTS: dict[str, frozenset[str]] = {
    "load_purchase_order": frozenset({"kind", "po_number"}),
    "find_purchase_order": frozenset({"kind", "vendor_id"}),
    "load_receipts": frozenset({"kind", "po_number"}),
    "fetch_terms": frozenset({"kind", "vendor_id", "needs"}),
    "compute_payable": frozenset({"kind", "invoice_id"}),
    "open_vendor_dispute": frozenset({"kind", "vendor_id", "topic"}),
}
MAX_TERMS_STEPS = 3


def _needs(position: int, value: Any, plan_input: PlanInput) -> tuple[ExceptionCode, ...]:
    if not isinstance(value, list) or not value:
        raise DraftRefusedError(f"step {position} reads no terms")
    allowed = {code.value: code for code in plan_input.needs}
    if any(not isinstance(item, str) or item not in allowed for item in value) or len(set(value)) != len(value):
        raise DraftRefusedError(f"step {position} reads terms the invoice does not call for")
    return tuple(allowed[item] for item in value)


def _action(position: int, step: Mapping[str, Any], plan_input: PlanInput) -> StepAction:
    kind = step.get("kind")
    if kind not in plan_input.offered_kinds():
        raise DraftRefusedError(f"step {position} is not a step kind this case offers")
    if set(step) != ARGUMENTS[str(kind)]:
        raise DraftRefusedError(f"step {position} has arguments its kind does not take")
    if kind in ("load_purchase_order", "load_receipts"):
        order = plan_input.printed_order
        if order is None or step.get("po_number") != str(order.code):
            raise DraftRefusedError(f"step {position} names a purchase order that is not the printed one")
        if kind == "load_purchase_order":
            return LoadPurchaseOrder(po_number=order.code)
        return LoadReceipts(po_number=order.code)
    if kind == "compute_payable":
        if _uuid(step.get("invoice_id")) != plan_input.invoice_id:
            raise DraftRefusedError(f"step {position} names another invoice")
        return ComputePayable(invoice_id=plan_input.invoice_id)
    if _uuid(step.get("vendor_id")) != plan_input.vendor.ledger_id:
        raise DraftRefusedError(f"step {position} names another vendor")
    if kind == "find_purchase_order":
        return FindPurchaseOrder(vendor_id=plan_input.vendor.ledger_id)
    if kind == "fetch_terms":
        return FetchTerms(vendor_id=plan_input.vendor.ledger_id, needs=_needs(position, step.get("needs"), plan_input))
    topic = step.get("topic")
    if topic not in {offered.value for offered in plan_input.offered_topics()}:
        raise DraftRefusedError(f"step {position} opens a dispute on a topic this case does not offer")
    return OpenVendorDispute(vendor_id=plan_input.vendor.ledger_id, topic=DisputeTopic(topic))


def validated_steps(answer: Any, plan_input: PlanInput) -> list[PlanStep]:
    """Validate the action, its ledger arguments and its own fact citations before dispatch."""
    if not isinstance(answer, Mapping) or set(answer) != {"steps"} or not isinstance(answer["steps"], list):
        raise DraftRefusedError("the answer is not an object holding only a list of steps")
    raw: Sequence[Any] = answer["steps"]
    if not MIN_STEPS <= len(raw) <= MAX_STEPS:
        raise DraftRefusedError(f"a plan has {MIN_STEPS} to {MAX_STEPS} steps")
    steps: list[PlanStep] = []
    for position, step in enumerate(raw):
        if not isinstance(step, Mapping):
            raise DraftRefusedError(f"step {position} is not an object of the step-kind union")
        args = dict(step)
        refs: tuple[uuid.UUID, ...] = ()
        if plan_input.fact_ids:
            try:
                refs = parse_refs(args.pop("memory_refs", None), plan_input.fact_ids)
            except FactReferenceError as error:
                raise DraftRefusedError(f"step {position}: {error}") from error
        action = _action(position, args, plan_input)
        steps.append(PlanStep(index=position, action=action, expects=postconditions(action.kind), memory_refs=refs))
    actions = [step.action for step in steps]
    kinds: list[str] = [action.kind for action in actions]
    if kinds.count("compute_payable") != 1 or kinds[-1] != "compute_payable":
        raise DraftRefusedError("a plan ends with exactly one compute_payable step")
    read = [code for action in actions if isinstance(action, FetchTerms) for code in action.needs]
    if not 1 <= kinds.count("fetch_terms") <= MAX_TERMS_STEPS:
        raise DraftRefusedError(f"a first plan reads the terms in 1 to {MAX_TERMS_STEPS} steps")
    if len(read) != len(set(read)) or set(read) != set(plan_input.needs):
        raise DraftRefusedError("the fetch-terms steps read every term the invoice calls for, each once")
    order_kind = "load_purchase_order" if plan_input.printed_order is not None else "find_purchase_order"
    if kinds.count(order_kind) != 1:
        raise DraftRefusedError(f"a first plan holds exactly one {order_kind} step")
    if "load_receipts" in kinds:
        if kinds.count("load_receipts") != 1 or kinds.index("load_receipts") < kinds.index("load_purchase_order"):
            raise DraftRefusedError("receipts are loaded once, after the purchase order that names them")
    elif plan_input.printed_order is not None and plan_input.goods_lines:
        raise DraftRefusedError("a plan that loads the printed order of a goods invoice loads its receipts")
    if kinds.count("open_vendor_dispute") > 1:
        raise DraftRefusedError("a first plan opens at most one vendor dispute")
    return steps


def validate_draft(answer: Any, plan_input: PlanInput) -> list[StepAction]:
    """Compatibility view of validated steps for callers interested only in dispatch arguments."""
    return [step.action for step in validated_steps(answer, plan_input)]


def step_record(step: PlanStep) -> dict[str, Any]:
    """A step as JSON for the diff: citations are metadata, not tool arguments."""
    return {
        "index": step.index,
        **step.action.model_dump(mode="json"),
        **({"memory_refs": list(map(str, step.memory_refs))} if step.memory_refs else {}),
    }
