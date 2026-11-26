"""The planning nodes of the case graph (M4): draft, dispatch, check, replan, verify and decide.

The routing between them is fixed by desk.graph (plan Section 4.1): decide is reached only through verify,
and replan only from check, verify or the decision read. These nodes add what M4 needs on that routing:

- draft stores the first plan as an immutable plan-version row with its writer (the planner model call, or
  code when no plan came from the model) and the telemetry id of that call;
- check evaluates the step's postconditions in code; a mismatch is a stored row with the step, the predicate,
  the expected and observed values, its source and the evidence ids it was observed on. After a vendor
  dispute step (a wait for the vendor), check runs every completed ledger step again; a predicate that changed
  meanwhile is a world-change mismatch (ADR 0017, item 1f);
- replan runs only on a recorded mismatch that no version has answered yet; otherwise it refuses, writes no
  version and parks the case (item 1d). Its revision budget is counted in the checkpointed state (item 1g);
- verify checks the case invariants, which are independent of the step postconditions; a failed invariant is
  recorded as a mismatch and re-enters replan (item 1e).

No node here calls a model: the planner and the reviser are called through services.planner, and a step's
outcome comes from services.dispatcher, services.retriever or services.vendors.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from servicekit.trace import TraceUnavailableError
from servicekit.trace_schema import CasePhase, GuardrailAction, GuardrailLayer

from ..casetrace import case_event
from ..ports import CaseServices
from ..state import (
    BudgetUse,
    CaseState,
    CaseStatus,
    MismatchRecord,
    MismatchSource,
    ParkReason,
    PlanStep,
    PlanVersion,
    Predicate,
    StepOutcome,
)
from .revision import plan_diff
from .vocabulary import LEDGER_KINDS

RULE_NO_MISMATCH = "the replan node runs only on a recorded mismatch"
RECHECKED_KINDS = LEDGER_KINDS - {"compute_payable"}
# Words of an invariant of the verify node that point at the evidence, not at the ledger.
EVIDENCE_WORDS = ("terms", "citation", "cited", "evidence")


@runtime_checkable
class PlanRecorder(Protocol):
    """Where plan versions and mismatches are stored (desk.store.CaseStore, bound to the segment's lease)."""

    def record_plan_version(
        self,
        case_id: uuid.UUID,
        plan: PlanVersion,
        *,
        written_by: str,
        model_call_id: uuid.UUID | None,
        diff: dict[str, Any],
    ) -> None: ...

    def record_mismatch(self, case_id: uuid.UUID, mismatch: MismatchRecord, *, detected_by: str) -> None: ...


def current_step(state: CaseState) -> PlanStep | None:
    plans = state.get("plans") or []
    if not plans:
        return None
    steps = plans[-1].steps
    index = state.get("next_step", 0)
    return steps[index] if index < len(steps) else None


def _budget(state: CaseState) -> BudgetUse:
    return state.get("budget_use") or BudgetUse()


def _recorder(services: CaseServices) -> PlanRecorder | None:
    return services.cases if isinstance(services.cases, PlanRecorder) else None


def _hook(services: CaseServices, owner: str, name: str) -> Callable[..., Any] | None:
    found = getattr(getattr(services, owner), name, None)
    return found if callable(found) else None


def record_version(
    services: CaseServices,
    state: CaseState,
    plan: PlanVersion,
    parent: PlanVersion | None,
    written_by: str,
    model_call_id: uuid.UUID | None,
) -> None:
    recorder, case_id = _recorder(services), state.get("case_id")
    if recorder is not None and case_id is not None:
        recorder.record_plan_version(
            case_id, plan, written_by=written_by, model_call_id=model_call_id, diff=plan_diff(parent, plan)
        )


def record_mismatch(services: CaseServices, state: CaseState, mismatch: MismatchRecord, detected_by: str) -> None:
    recorder, case_id = _recorder(services), state.get("case_id")
    if recorder is not None and case_id is not None:
        recorder.record_mismatch(case_id, mismatch, detected_by=detected_by)


def _evidence(services: CaseServices, state: CaseState, plan_version: int, step_index: int) -> tuple[uuid.UUID, ...]:
    evidence_of = _hook(services, "dispatcher", "evidence_of")
    found = evidence_of(state, plan_version, step_index) if evidence_of is not None else ()
    return tuple(found)


def make_draft(services: CaseServices) -> Any:
    def draft(state: CaseState) -> dict[str, Any]:
        draft_outcome = _hook(services, "planner", "draft_outcome")
        if draft_outcome is not None:
            outcome = draft_outcome(state)
            plan, written_by, call_id = outcome.plan, outcome.written_by, outcome.model_call_id
        else:  # a planner without outcomes (the M3 stub): its versions continue after earlier ones
            plan, written_by, call_id = services.planner.draft(state), "code", None
            earlier = max((done.version for done in state.get("plans") or []), default=0)
            if earlier:
                plan = plan.model_copy(update={"version": earlier + plan.version})
        record_version(services, state, plan, None, written_by, call_id)
        kinds = ", ".join(step.action.kind for step in plan.steps)
        case_event(
            services,
            state,
            "draft",
            CasePhase.PLAN_CREATED,
            f"plan version {plan.version} written by {written_by}: {kinds}",
            plan_version=plan.version,
        )
        for step in plan.steps:
            expected = ", ".join(f"{c.predicate.value} = {c.expected}" for c in step.expects)
            case_event(
                services,
                state,
                "draft",
                CasePhase.EXPECTATION_SET,
                f"step {step.index}: {expected}",
                plan_version=plan.version,
                step_index=step.index,
            )
        return {"plans": [plan], "next_step": 0, "outcomes": [], "mismatches": [], "status": CaseStatus.OPEN}

    return draft


def make_dispatch(services: CaseServices) -> Any:
    def dispatch(state: CaseState) -> dict[str, Any]:
        step = current_step(state)
        use = _budget(state)
        if step is None:
            return {}
        if step.action.kind in ("fetch_terms", "open_vendor_dispute"):
            note = _hook(services, "dispatcher", "note_dispute")
            if note is not None and step.action.kind == "open_vendor_dispute":
                note(state, step)
            return {"budget_use": use.model_copy(update={"steps": use.steps + 1})}
        outcome = services.dispatcher.run(state, step, state["plans"][-1].version)
        return {
            "outcomes": [*(state.get("outcomes") or []), outcome],
            "budget_use": use.model_copy(update={"steps": use.steps + 1}),
        }

    return dispatch


def route_after_dispatch(state: CaseState) -> str:
    step = current_step(state)
    if step is not None and step.action.kind == "fetch_terms":
        return "retrieval"
    if step is not None and step.action.kind == "open_vendor_dispute":
        return "vendor_contact_and_wait"
    return "check"


def _mismatch_event(services: CaseServices, state: CaseState, node: str, mismatch: MismatchRecord) -> None:
    case_event(
        services,
        state,
        node,
        CasePhase.MISMATCH_RECORDED,
        f"step {mismatch.step_index}: {mismatch.predicate.value} expected {mismatch.expected}, observed"
        f" {mismatch.observed} ({mismatch.source.value})",
        plan_version=mismatch.plan_version,
        step_index=mismatch.step_index,
    )


def _latest_outcome(outcomes: list[StepOutcome], index: int) -> StepOutcome | None:
    return next((outcome for outcome in reversed(outcomes) if outcome.step_index == index), None)


def recheck_after_wait(
    services: CaseServices, state: CaseState, plan: PlanVersion, upto: int
) -> tuple[list[StepOutcome], MismatchRecord | None]:
    """Runs every completed ledger step before index upto again; the first predicate that changed from its
    expected value since the step held is a world-change mismatch (ADR 0017, item 1f)."""
    outcomes: list[StepOutcome] = state.get("outcomes") or []
    rechecked: list[StepOutcome] = []
    for step in plan.steps:
        if step.index >= upto or step.action.kind not in RECHECKED_KINDS:
            continue
        before = _latest_outcome(outcomes, step.index)
        if before is None or not before.held:
            continue
        again = services.dispatcher.run(state, step, plan.version)
        rechecked.append(again)
        observed = dict(again.observed)
        for condition in step.expects:
            if observed.get(condition.predicate) != condition.expected:
                mismatch = MismatchRecord(
                    mismatch_id=uuid.uuid4(),
                    plan_version=plan.version,
                    step_index=step.index,
                    predicate=condition.predicate,
                    expected=condition.expected,
                    observed=observed.get(condition.predicate),
                    source=MismatchSource.WORLD_CHANGE,
                    evidence_ids=_evidence(services, state, plan.version, step.index),
                )
                return rechecked, mismatch
        case_event(
            services,
            state,
            "check",
            CasePhase.POSTCONDITION_HELD,
            f"step {step.index}: rechecked after the vendor wait, postconditions still hold",
            plan_version=plan.version,
            step_index=step.index,
        )
    return rechecked, None


def make_check(services: CaseServices) -> Any:
    def check(state: CaseState) -> dict[str, Any]:
        step = current_step(state)
        plan = state["plans"][-1]
        outcomes: list[StepOutcome] = state.get("outcomes") or []
        outcome = next(
            (
                o
                for o in reversed(outcomes)
                if step is not None and o.step_index == step.index and o.plan_version == plan.version
            ),
            None,
        )
        if step is None or outcome is None:
            return {}
        observed = dict(outcome.observed)
        for condition in step.expects:
            actual = observed.get(condition.predicate)
            if actual != condition.expected:
                mismatch = MismatchRecord(
                    mismatch_id=uuid.uuid4(),
                    plan_version=plan.version,
                    step_index=step.index,
                    predicate=condition.predicate,
                    expected=condition.expected,
                    observed=actual,
                    source=MismatchSource.LEDGER_STATE,
                    evidence_ids=_evidence(services, state, plan.version, step.index),
                )
                record_mismatch(services, state, mismatch, "check")
                _mismatch_event(services, state, "check", mismatch)
                return {"mismatches": [*(state.get("mismatches") or []), mismatch]}
        case_event(
            services,
            state,
            "check",
            CasePhase.POSTCONDITION_HELD,
            f"step {step.index}: postconditions held",
            plan_version=plan.version,
            step_index=step.index,
        )
        if step.action.kind == "open_vendor_dispute":
            rechecked, changed = recheck_after_wait(services, state, plan, step.index)
            if changed is not None:
                record_mismatch(services, state, changed, "recheck")
                _mismatch_event(services, state, "check", changed)
                return {
                    "outcomes": [*outcomes, *rechecked],
                    "mismatches": [*(state.get("mismatches") or []), changed],
                }
            if rechecked:
                return {"outcomes": [*outcomes, *rechecked], "next_step": state.get("next_step", 0) + 1}
        return {"next_step": state.get("next_step", 0) + 1}

    return check


def route_after_check(state: CaseState) -> str:
    plan = state["plans"][-1]
    mismatches = state.get("mismatches") or []
    if mismatches and mismatches[-1].plan_version == plan.version and not _revised_after(state, mismatches[-1]):
        return "replan"
    return "dispatch" if current_step(state) is not None else "verify"


def _revised_after(state: CaseState, mismatch: MismatchRecord) -> bool:
    return any(plan.caused_by == mismatch.mismatch_id for plan in state.get("plans") or [])


def open_mismatch(state: CaseState) -> MismatchRecord | None:
    """The latest mismatch, when no plan version answered it yet."""
    mismatches = state.get("mismatches") or []
    if not mismatches or _revised_after(state, mismatches[-1]):
        return None
    return mismatches[-1]


def controller_request(state: CaseState) -> MismatchRecord | None:
    """The controller's request for more evidence as an evidence-gap mismatch at the first fetch-terms step,
    when the decision read routed here and no mismatch is open (desk.approvals records its own from M6 on)."""
    seen = state.get("decision_seen")
    plans = state.get("plans") or []
    if seen is None or seen.outcome != "more_evidence" or not plans:
        return None
    plan = plans[-1]
    fetches = [step for step in plan.steps if step.action.kind == "fetch_terms"] or list(plan.steps[:1])
    return MismatchRecord(
        mismatch_id=uuid.uuid4(),
        plan_version=plan.version,
        step_index=fetches[0].index,
        predicate=Predicate.TERMS_CITED_AND_VERIFIED,
        expected=True,
        observed=False,
        source=MismatchSource.EVIDENCE_GAP,
        evidence_ids=(seen.request_id,),
    )


def requested_park(services: CaseServices, state: CaseState) -> ParkReason | None:
    """A park that the planner asks for because the case cannot proceed (a dependency or the trace failed, the
    evidence has a gap, a budget or the tool policy stopped it); planners without the question ask for none."""
    ask = getattr(services.planner, "park_reason", None)
    reason = ask(state) if callable(ask) else None
    return reason if isinstance(reason, ParkReason) else None


def _park(services: CaseServices, state: CaseState, reason: ParkReason, detail: str) -> dict[str, Any]:
    case_event(services, state, "replan", CasePhase.CASE_PARKED, detail)
    return {"status": CaseStatus.PARKED, "park_reason": reason, "mismatches": list(state.get("mismatches") or [])}


def make_replan(services: CaseServices) -> Any:
    def replan(state: CaseState) -> dict[str, Any]:
        use = _budget(state)
        mismatch = open_mismatch(state)
        added: list[MismatchRecord] = []
        if mismatch is None:
            mismatch = controller_request(state)
            if mismatch is not None:
                record_mismatch(services, state, mismatch, "controller")
                _mismatch_event(services, state, "replan", mismatch)
                added = [mismatch]
                state = {**state, "mismatches": [*(state.get("mismatches") or []), mismatch]}
        history = len(state.get("mismatches") or [])
        if mismatch is None:
            with contextlib.suppress(TraceUnavailableError):
                services.trace.write(
                    "guardrail",
                    case_id=str(state["case_id"]) if state.get("case_id") is not None else None,
                    run_id=state.get("run_id"),
                    node="replan",
                    layer=GuardrailLayer.TOOL_POLICY.value,
                    action=GuardrailAction.PARKED.value,
                    rule=RULE_NO_MISMATCH,
                    detail="no recorded mismatch is open; no plan version is written",
                )
            return _park(services, state, ParkReason.TOOL_DENIED, "replan refused: no recorded mismatch")
        park = requested_park(services, state)
        if park is not None:
            return _park(services, state, park, f"parked for a person: {park.value}")
        if use.revisions >= services.budget.max_revisions or use.steps >= services.budget.max_steps:
            return _park(
                services,
                state,
                ParkReason.BUDGET_EXHAUSTED,
                f"revision budget exhausted after {use.revisions} revision(s); {history} mismatch(es) for a person",
            )
        parent = state["plans"][-1]
        revision = _hook(services, "planner", "revision")
        if revision is not None:
            outcome = revision(state, mismatch)
            if outcome.plan is None:
                park = requested_park(services, state) or ParkReason.EVIDENCE_GAP
                return _park(
                    services,
                    state,
                    park,
                    f"escalated to a person ({outcome.choice.kind.value}); {history} mismatch(es) recorded",
                )
            plan, written_by, call_id, chose = outcome.plan, outcome.written_by, outcome.model_call_id, outcome.choice
            summary = f"plan version {plan.version} from version {plan.parent_version}: {chose.kind.value}"
        else:
            plan, written_by, call_id = services.planner.revise(state, mismatch), "code", None
            summary = f"plan version {plan.version} from version {plan.parent_version}"
        record_version(services, state, plan, parent, written_by, call_id)
        case_event(
            services,
            state,
            "replan",
            CasePhase.PLAN_REVISED,
            f"{summary} after {mismatch.predicate.value} at step {mismatch.step_index}",
            plan_version=plan.version,
        )
        update: dict[str, Any] = {
            "plans": [*state["plans"], plan],
            "next_step": plan.frozen_through,
            "budget_use": use.model_copy(update={"revisions": use.revisions + 1}),
        }
        if added:
            update["mismatches"] = list(state.get("mismatches") or [])
        return update

    return replan


def route_after_replan(state: CaseState) -> str:
    return "finalize" if state.get("status") == CaseStatus.PARKED else "dispatch"


def invariant_mismatch(services: CaseServices, state: CaseState, failed: tuple[str, ...]) -> MismatchRecord:
    """A failed invariant as a mismatch: an evidence gap at the last fetch-terms step, or a ledger-state
    mismatch of the payable at the payable step."""
    plan = state["plans"][-1]
    evidence = any(word in text.lower() for text in failed for word in EVIDENCE_WORDS)
    kind = "fetch_terms" if evidence else "compute_payable"
    steps = [step for step in plan.steps if step.action.kind == kind] or list(plan.steps[-1:])
    step = steps[-1]
    return MismatchRecord(
        mismatch_id=uuid.uuid4(),
        plan_version=plan.version,
        step_index=step.index,
        predicate=Predicate.TERMS_CITED_AND_VERIFIED if evidence else Predicate.PAYABLE_COMPUTED,
        expected=True,
        observed=False,
        source=MismatchSource.EVIDENCE_GAP if evidence else MismatchSource.LEDGER_STATE,
        evidence_ids=_evidence(services, state, plan.version, step.index),
    )


def make_verify(services: CaseServices) -> Any:
    def verify(state: CaseState) -> dict[str, Any]:
        result = services.verifier.verify(state)
        version = state["plans"][-1].version
        if result.passed:
            case_event(services, state, "verify", CasePhase.CASE_VERIFIED, "case verified", plan_version=version)
            return {"verification": result}
        failed = tuple(str(text) for text in result.failed_invariants)
        case_event(
            services,
            state,
            "verify",
            CasePhase.VERIFICATION_FAILED,
            "verification failed: " + ("; ".join(failed) or "an invariant failed"),
            plan_version=version,
        )
        mismatch = invariant_mismatch(services, state, failed)
        note = _hook(services, "dispatcher", "note_verification")
        if note is not None:
            note(state, mismatch)
        record_mismatch(services, state, mismatch, "verify")
        _mismatch_event(services, state, "verify", mismatch)
        return {"verification": result, "mismatches": [*(state.get("mismatches") or []), mismatch]}

    return verify


def route_after_verify(state: CaseState) -> str:
    verification = state.get("verification")
    return "decide" if verification is not None and verification.passed else "replan"


def make_decide(services: CaseServices) -> Any:
    def decide(state: CaseState) -> dict[str, Any]:
        proposal = services.decision_maker.propose(state)
        case_id = state.get("case_id")
        if case_id is not None and proposal.exception_codes:
            services.cases.record_exceptions(case_id, list(proposal.exception_codes), "code")
        if case_id is not None and proposal.citations:
            services.cases.record_citations(case_id, list(proposal.citations))
        return {"proposal": proposal}

    return decide
