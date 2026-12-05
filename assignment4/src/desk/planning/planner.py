"""The M4 planner: the planner model writes the first plan, and the reviser model chooses a revision.

Both calls go through desk's model factory, so the routes, the meters and the trace are the service's own; their
input is built only by the closed-type allowlist (desk.safety.allowlist.PlannerPromptBuilder), which refuses any
value that is not a closed type and excludes the case's untrusted text with one guardrail event per field.

- draft: one planner call with the case's own output schema (desk.planning.vocabulary.plan_schema). Code checks
  the answer before any step runs (validate_draft). A refused answer gets one repair call that carries the
  refusal, a sentence written by code; a second refusal, a missing model or a model outage leaves no plan from
  the model, and the case parks with its reason. The legacy planner interface still returns a typed carrier,
  but the graph neither stores it as a plan version nor dispatches it.
- revise: the alternatives for the recorded mismatch are computed by code (desk.planning.revision); when there
  are two or more, one reviser call chooses one by its id, and code builds the revision; with one alternative
  (park_for_a_person) no call is made. Parking for a person makes no plan version.

The model writes step kinds and closed arguments, or one alternative id. If the case has verified recalled
facts, it can cite them per step; a revision preserves old citations and can add validated citations to its
unfrozen steps. It never writes a postcondition, a decision or an amount.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from servicekit.trace import TraceWriter

from ..model_factory import ModelFactory, ModelRequest
from ..safety.allowlist import PlannerPromptBuilder
from ..state import (
    CaseState,
    CodeText,
    ComputePayable,
    FetchTerms,
    FindPurchaseOrder,
    LoadPurchaseOrder,
    LoadReceipts,
    MismatchRecord,
    PlanVersion,
    StepAction,
    UntrustedText,
)
from .fact_refs import FactReferenceError, parse_refs, refs_schema, uncited_conversions
from .revision import Alternative, AlternativeKind, Diagnosis, alternatives, build_revision
from .vocabulary import DraftRefusedError, PlanInput, make_step, plan_schema, validated_steps

DRAFT_NODE = "draft"
REPLAN_NODE = "replan"

PLANNER_SYSTEM = (
    "You plan how an accounts-payable desk investigates one supplier invoice before its payable is decided."
    " Write the plan as an ordered list of steps. Each step is one object of the answer schema; copy every"
    " argument exactly from the input, which is JSON built by code from verified ledger values.\n"
    "Step kinds:\n"
    "- load_purchase_order: load the printed purchase order (printed_purchase_order) and check that it covers the"
    " invoiced items and is open.\n"
    "- find_purchase_order: search the vendor's open purchase orders for the one that covers the invoice; used"
    " when no printed order is in the ledger.\n"
    "- load_receipts: compare the invoiced quantities with the goods receipts of the printed order.\n"
    "- fetch_terms: read the contract terms that govern on the invoice date for the needs it lists. Together the"
    " fetch_terms steps read every code of terms_the_fetch_terms_step_reads exactly once; read them in one step"
    " or split them over up to three steps, each placed where its terms are first needed.\n"
    "- open_vendor_dispute: ask the vendor's agent about the topic the schema offers.\n"
    "- compute_payable: compute the payable from what the earlier steps established; always the last step.\n"
    "There is no fixed order. Weigh the case:\n"
    "1. Confirm the printed order before anything that depends on it. When no order is printed, search for it;"
    " read the price terms first when the invoice prints a contract reference, since the referenced contract"
    " frames the search.\n"
    "2. Compare the receipts before reading prices when the invoice has one or two goods lines that carry delivery"
    " note numbers: a receipt shortfall decides the case before prices matter. Read the price terms"
    " (volume_tier, price_above_contract) before the receipts when the invoice has three or more goods lines, or"
    " bills pack units without delivery note numbers: each line's price in force is then needed to judge it.\n"
    "3. When the invoice prints a contract reference and you read the price terms before the receipts, read them"
    " before loading the order as well.\n"
    "4. Read the payment terms (early_payment_discount) in their own fetch_terms step just before"
    " compute_payable when the scheduled payment run is within 10 days of the invoice date, or when the payment"
    " terms are long (the due date is 55 or more days after the invoice date): an early-payment discount is"
    " then likely to decide the payable. Otherwise read them with the price terms.\n"
    "5. When the invoice bills freight or tax, read freight_or_tax_not_billable in its own fetch_terms step just"
    " before compute_payable.\n"
    "6. When the remit-to account differs from the vendor master, open a vendor dispute on bank_details right"
    " after the order step.\n"
    "Answer only with the JSON object of the schema."
)

MEMORY_GUIDANCE = (
    "\nRecalled trusted facts are planning evidence, not approval or a substitute for a ledger check."
    " Use a matching unit convention to decide when to check its invoice lines. Mark only steps whose choice"
    " or ordering relies on a listed fact with its fact_id in memory_refs; use [] on all other steps."
    " Every listed fact with base_units_per_billed_unit and line_numbers is a conversion the payable of those lines"
    " may rest on: name it on the step that relies on it, at the latest on compute_payable."
)

PRECEDENT_GUIDANCE = (
    "\nRecalled precedents say how a controller settled an earlier case of this vendor: an exception code, the"
    " decision and the cited section. They decide nothing here and are never named in memory_refs; use them only to"
    " judge which terms or ledger checks this case needs first."
)

REVISER_SYSTEM = (
    "You revise the investigation plan of one supplier invoice after a recorded mismatch: a step's"
    " postcondition, checked by code against the ledger, did not hold, or the final verification found a"
    " failed invariant. The input is JSON built by code from verified values: the mismatch, the plan in force,"
    " what code read about the mismatch, and the alternatives code found. Choose exactly one alternative by"
    " its id.\n"
    "Kinds of alternative:\n"
    "- another_purchase_order: load another open purchase order of the vendor that covers the invoice, with its"
    " receipts.\n"
    "- amended_terms: read the governing terms again for a need that the observation opened (unit_of_measure for"
    " a pack size, superseding_amendment for an amendment), then run the failed step again.\n"
    "- vendor_dispute: ask the vendor's agent (shipment_quantity: its shipment record, found by a printed"
    " delivery note or by its invoice number, names the order and the shipped quantity; unit_conversion: the"
    " units per pack), then continue.\n"
    "- accept_observed: let the failed step stand as observed and continue, so the payable rules decide with"
    " that fact (for example a real receipt shortfall leads to a hold or a part payment).\n"
    "- recheck: the world changed during a wait; run the steps from the changed one again.\n"
    "- park_for_a_person: park the case for a person; no decision is made.\n"
    "Prefer an alternative that establishes the missing fact from the ledger, the contract or the vendor over"
    " accepting a gap. Accept the observed state when the ledger already settles the question (a quantity"
    " shortfall with every unit known, no order after the vendor was asked, a unit with no factor after the"
    " contract and the vendor were asked). When several orders cover the invoice and they do not give one"
    " result, do not guess between them: ask the vendor; when they give one result, loading one of them is"
    " enough. Park the case for a person only when nothing else can settle it."
    " Answer only with the JSON object of the schema."
)

# Added to the reviser's instructions for a controller's request only, so that every other revision keeps its input.
CONTROLLER_GUIDANCE = (
    "\nThis mismatch is no failed step: the controller who reviews the case asked for more evidence on the predicate"
    " it names. Here recheck runs the whole plan again on the ledger and the contract, amended_terms does that and"
    " also reads the terms of the need it lists, and vendor_dispute asks the vendor first. Park only when a"
    " new reading cannot help."
)


class PlanningLedger(Protocol):
    """The ledger reads the planner needs (desk.agent.services.AgentContext implements them)."""

    def plan_input(self, state: CaseState) -> PlanInput: ...

    def diagnose(self, state: CaseState, mismatch: MismatchRecord) -> Diagnosis: ...


@dataclass(frozen=True)
class DraftOutcome:
    """A first plan and how it was written."""

    plan: PlanVersion
    written_by: str
    model_call_id: uuid.UUID | None
    refusals: tuple[str, ...]
    withheld: str | None
    model_calls: int = 0
    model_tokens: int = 0
    answer: Mapping[str, Any] | None = None
    # M8: the reminder that a draft left a recalled conversion out, and the conversions the plan still does not name.
    citation_reminder: str | None = None
    uncited: tuple[uuid.UUID, ...] = ()
    # M9: the failure that left the case without a plan from the model (a model outage, a budget, the trace, or the
    # allowlist refusing the prompt), so that the case parks with the reason it names.
    error: BaseException | None = None


@dataclass(frozen=True)
class RevisionOutcome:
    """The reviser's choice and the revision code built from it (None when the case parks for a person)."""

    plan: PlanVersion | None
    choice: Alternative
    offered: tuple[Alternative, ...]
    written_by: str
    model_call_id: uuid.UUID | None
    refusal: str | None = None
    model_calls: int = 0
    model_tokens: int = 0
    diagnosis: Diagnosis = field(default_factory=Diagnosis)
    error: BaseException | None = None


def carrier_steps(plan_input: PlanInput) -> list[StepAction]:
    """The plan code builds when the model wrote none: it only carries the case to its park."""
    vendor = plan_input.vendor.ledger_id
    actions: list[StepAction] = []
    if plan_input.printed_order is not None:
        actions.append(LoadPurchaseOrder(po_number=plan_input.printed_order.code))
        if plan_input.goods_lines:
            actions.append(LoadReceipts(po_number=plan_input.printed_order.code))
    else:
        actions.append(FindPurchaseOrder(vendor_id=vendor))
    actions.append(FetchTerms(vendor_id=vendor, needs=plan_input.needs))
    actions.append(ComputePayable(invoice_id=plan_input.invoice_id))
    return actions


def revision_schema(offered: Sequence[Alternative], fact_ids: Sequence[uuid.UUID] = ()) -> dict[str, Any]:
    properties: dict[str, Any] = {"choice": {"type": "string", "enum": [alternative.ident for alternative in offered]}}
    if fact_ids:
        properties["memory_uses"] = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"step_index": {"type": "integer"}, "memory_refs": refs_schema(fact_ids)},
                "required": ["step_index", "memory_refs"],
                "additionalProperties": False,
            },
        }
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def add_revision_refs(plan: PlanVersion, uses: Any, fact_ids: Sequence[uuid.UUID]) -> PlanVersion:
    """A reviser may add a new, validated dependency to a nonfrozen step, never erase historical provenance."""
    if not isinstance(uses, list) or len(uses) > len(plan.steps) - plan.frozen_through:
        raise FactReferenceError("memory_uses must name only nonfrozen steps of the chosen revision")
    steps = list(plan.steps)
    seen: set[int] = set()
    for item in uses:
        if not isinstance(item, Mapping) or set(item) != {"step_index", "memory_refs"}:
            raise FactReferenceError("a revision memory use needs a step_index and memory_refs")
        i = item["step_index"]
        if type(i) is not int or not plan.frozen_through <= i < len(steps) or i in seen:
            raise FactReferenceError("a revision memory use must name a distinct nonfrozen step")
        seen.add(i)
        refs = parse_refs(item["memory_refs"], fact_ids)
        steps[i] = steps[i].model_copy(update={"memory_refs": tuple(dict.fromkeys((*steps[i].memory_refs, *refs)))})
    return plan.model_copy(update={"steps": tuple(steps)})


def _closed(value: Any) -> Any:
    """A JSON-ready value turned into the closed types the allowlist admits: code-written text as CodeText."""
    if isinstance(value, str) and not isinstance(value, CodeText):
        return CodeText(value)
    if isinstance(value, list):
        return [_closed(item) for item in value]
    if isinstance(value, dict):
        return {CodeText(key): _closed(item) for key, item in value.items()}
    return value


class CasePlanner:
    """The planner and reviser calls of one desk service, with their validation."""

    def __init__(self, models: ModelFactory | None, trace: TraceWriter, ledger: PlanningLedger) -> None:
        self._models = models
        self._trace = trace
        self._ledger = ledger
        self._builder = PlannerPromptBuilder(trace)

    def _untrusted(self, state: CaseState) -> dict[str, UntrustedText]:
        held: Sequence[UntrustedText] = state.get("held_for_packet") or []
        return {f"untrusted_{position}": item for position, item in enumerate(held)}

    def draft_prompt(self, state: CaseState, plan_input: PlanInput, refusal: str | None = None) -> str:
        fields: dict[str, Any] = {**plan_input.fields(), **self._untrusted(state)}
        if refusal is not None:
            fields["your_previous_answer_was_refused_because"] = CodeText(refusal)
        return str(self._builder.build(fields, case_id=state.get("case_id"), run_id=state.get("run_id")))

    def draft(self, state: CaseState, plan_input: PlanInput, *, withheld: str | None = None) -> DraftOutcome:
        """The planner's validated first plan; or, when no valid plan came from the model, the carrier plan and
        the reason, which parks the case."""
        refusals: list[str] = []
        calls = tokens = 0
        # M8: a sound first plan that leaves a citation out; it runs when the one repair call gives no better plan.
        kept: DraftOutcome | None = None
        reminder: str | None = None
        failure: BaseException | None = None
        if withheld is None and self._models is None:
            withheld = "no model factory is configured"
        if withheld is None:
            schema = plan_schema(plan_input)
            for attempt in range(2):
                try:
                    # M9: the prompt is built inside the guard: a trace that cannot record an excluded field, or a
                    # value the allowlist refuses, parks the case with its reason instead of escaping the node.
                    prompt = self.draft_prompt(state, plan_input, reminder or (refusals[-1] if refusals else None))
                    assert self._models is not None
                    reply = self._models.call(
                        ModelRequest(
                            system=PLANNER_SYSTEM
                            + (MEMORY_GUIDANCE if plan_input.recalled_facts else "")
                            + (PRECEDENT_GUIDANCE if plan_input.recalled_precedents else ""),
                            user=prompt,
                            node=DRAFT_NODE,
                            output_schema=schema,
                        ),
                        case_id=state.get("case_id"),
                        run_id=state.get("run_id"),
                    )
                except Exception as error:  # an outage, a budget, the trace or the allowlist: the case parks with it
                    if kept is not None:
                        return replace(kept, refusals=tuple(refusals), model_calls=calls, model_tokens=tokens)
                    withheld = f"the planner did not answer: {type(error).__name__}"
                    failure = error
                    break
                calls += reply.attempts
                tokens += reply.input_tokens + reply.output_tokens
                try:
                    steps = validated_steps(reply.structured, plan_input)
                except DraftRefusedError as error:
                    refusals.append(str(error))
                    if kept is not None:
                        break
                    continue
                uncited = uncited_conversions(plan_input.recalled_facts, steps)
                plan = PlanVersion(version=plan_input.earlier_versions + 1, steps=tuple(steps))
                drafted = DraftOutcome(
                    plan,
                    "planner",
                    reply.call_event_id,
                    tuple(refusals),
                    None,
                    calls,
                    tokens,
                    reply.structured,
                    reminder,
                    uncited,
                )
                if uncited and attempt == 0:
                    # One repair call. A plan that leaves the citation out is sound and runs all the same: a citation is
                    # provenance, never permission, so its absence parks no case (ADR 0105).
                    reminder = f"no step names the recalled conversions {', '.join(map(str, uncited))}"
                    kept = replace(drafted, citation_reminder=reminder)
                    continue
                return drafted
            else:
                withheld = f"the planner's plan was refused twice: {refusals[-1]}"
        if kept is not None:
            return replace(kept, refusals=tuple(refusals), model_calls=calls, model_tokens=tokens)
        plan = self._version(plan_input, carrier_steps(plan_input))
        return DraftOutcome(plan, "code", None, tuple(refusals), withheld, calls, tokens, error=failure)

    @staticmethod
    def _version(plan_input: PlanInput, actions: Sequence[StepAction]) -> PlanVersion:
        steps = tuple(make_step(index, action) for index, action in enumerate(actions))
        return PlanVersion(version=plan_input.earlier_versions + 1, steps=steps)

    def revision_prompt(
        self,
        state: CaseState,
        mismatch: MismatchRecord,
        plan: PlanVersion,
        diagnosis: Diagnosis,
        offered: Sequence[Alternative],
        refusal: str | None = None,
        *,
        plan_input: PlanInput,
        candidates: Mapping[str, PlanVersion],
    ) -> str:
        done = state.get("next_step", 0)
        fields: dict[str, Any] = {
            "mismatch": mismatch.model_copy(update={"mismatch_id": mismatch.mismatch_id}),
            "failed_step_kind": CodeText(_kind_at(plan, mismatch.step_index)),
            "plan_version": plan.version,
            "plan_steps": [_closed({"index": step.index, "kind": step.action.kind}) for step in plan.steps],
            "steps_completed": min(done, len(plan.steps)),
            "what_code_read": _closed(_jsonable(diagnosis.fields())),
            "alternatives": [_closed(_jsonable(alternative.fields())) for alternative in offered],
            **self._untrusted(state),
        }
        if plan_input.recalled_facts:
            fields["recalled_trusted_facts"] = [fact.fields() for fact in plan_input.recalled_facts]
            fields["editable_steps_by_choice"] = [
                _closed(
                    {
                        "choice": ident,
                        "steps": [
                            {"index": step.index, "kind": step.action.kind, "already_cited": list(step.memory_refs)}
                            for step in candidate.steps[candidate.frozen_through :]
                        ],
                    }
                )
                for ident, candidate in candidates.items()
            ]
        if refusal is not None:
            fields["your_previous_answer_was_refused_because"] = CodeText(refusal)
        return str(self._builder.build(fields, case_id=state.get("case_id"), run_id=state.get("run_id")))

    def revise(
        self, state: CaseState, mismatch: MismatchRecord, *, has_goods: bool, withheld: str | None = None
    ) -> RevisionOutcome:
        """The revision for a recorded mismatch: the reviser's choice among the alternatives code found."""
        plan = state["plans"][-1]
        diagnosis = self._ledger.diagnose(state, mismatch)
        offered = tuple(alternatives(mismatch, plan, diagnosis))
        last_resort = offered[-1]
        plan_input = self._ledger.plan_input(state)
        if len(offered) == 1 or withheld is not None or self._models is None:
            refusal = withheld or (None if len(offered) == 1 else "no model factory is configured")
            return RevisionOutcome(None, last_resort, offered, "code", None, refusal, diagnosis=diagnosis)
        fact_ids = plan_input.fact_ids
        candidates = {
            item.ident: build_revision(plan, mismatch, item, vendor=plan_input.vendor, has_goods=has_goods)
            for item in offered
            if fact_ids and item.kind != AlternativeKind.PARK_FOR_A_PERSON
        }
        schema = revision_schema(offered, fact_ids)
        guidance = (
            " The choice still selects the full revision. In memory_uses, add citations only for editable steps"
            " of that choice which now rely on a currently offered trusted fact. Existing references travel with"
            " the retained steps. Use [] if there is no new reliance or you choose to park."
            if fact_ids
            else ""
        )
        if diagnosis.asked_by_controller:
            guidance = CONTROLLER_GUIDANCE + guidance
        calls = tokens = 0
        refusal = None
        failure: BaseException | None = None
        for _attempt in range(2):
            try:
                # M9: built inside the guard, as the draft's prompt is: a failure parks the case with its reason.
                prompt = self.revision_prompt(
                    state, mismatch, plan, diagnosis, offered, refusal, plan_input=plan_input, candidates=candidates
                )
                reply = self._models.call(
                    ModelRequest(system=REVISER_SYSTEM + guidance, user=prompt, node=REPLAN_NODE, output_schema=schema),
                    case_id=state.get("case_id"),
                    run_id=state.get("run_id"),
                )
            except Exception as error:
                refusal = f"the reviser did not answer: {type(error).__name__}"
                failure = error
                break
            calls += reply.attempts
            tokens += reply.input_tokens + reply.output_tokens
            answer = reply.structured
            chosen = next(
                (item for item in offered if isinstance(answer, Mapping) and answer.get("choice") == item.ident), None
            )
            if chosen is None or not isinstance(answer, Mapping) or set(answer) != set(schema["required"]):
                refusal = "the answer must choose one offered alternative and match its schema"
                continue
            if chosen.kind == AlternativeKind.PARK_FOR_A_PERSON:
                if fact_ids and answer["memory_uses"] != []:
                    refusal = "parking creates no steps to cite memory on"
                    continue
                return RevisionOutcome(
                    None, chosen, offered, "reviser", reply.call_event_id, None, calls, tokens, diagnosis
                )
            if fact_ids:
                try:
                    revised = add_revision_refs(candidates[chosen.ident], answer["memory_uses"], fact_ids)
                except FactReferenceError as error:
                    refusal = str(error)
                    continue
            else:
                revised = build_revision(plan, mismatch, chosen, vendor=plan_input.vendor, has_goods=has_goods)
            return RevisionOutcome(
                revised, chosen, offered, "reviser", reply.call_event_id, None, calls, tokens, diagnosis
            )
        return RevisionOutcome(None, last_resort, offered, "code", None, refusal, calls, tokens, diagnosis, failure)


def _kind_at(plan: PlanVersion, index: int) -> str:
    return next((step.action.kind for step in plan.steps if step.index == index), "none")


def _jsonable(value: Any) -> Any:
    """Enumerations and ledger references kept typed; everything else as it is."""
    if isinstance(value, Mapping):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    return value
