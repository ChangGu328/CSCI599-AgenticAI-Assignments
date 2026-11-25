"""The planning nodes of the case graph (M3 skeleton; M4 replaces the stubs they call)."""

from __future__ import annotations

import uuid
from typing import Any

from servicekit.trace_schema import CasePhase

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
    StepOutcome,
)


def current_step(state: CaseState) -> PlanStep | None:
    plans = state.get("plans") or []
    if not plans:
        return None
    steps = plans[-1].steps
    index = state.get("next_step", 0)
    return steps[index] if index < len(steps) else None


def _budget(state: CaseState) -> BudgetUse:
    return state.get("budget_use") or BudgetUse()


def make_draft(services: CaseServices) -> Any:
    def draft(state: CaseState) -> dict[str, Any]:
        plan = services.planner.draft(state)
        # A case started again (desk's tick takes up a parked case) drafts after earlier plan versions, whose
        # approval requests may be decided: the new plan's version continues after the highest, never reuses one.
        earlier = max((done.version for done in state.get("plans") or []), default=0)
        if earlier:
            plan = plan.model_copy(update={"version": earlier + plan.version})
        kinds = ", ".join(step.action.kind for step in plan.steps)
        case_event(
            services,
            state,
            "draft",
            CasePhase.PLAN_CREATED,
            f"plan version {plan.version}: {kinds}",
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
                )
                case_event(
                    services,
                    state,
                    "check",
                    CasePhase.MISMATCH_RECORDED,
                    f"step {step.index}: {condition.predicate.value} expected {condition.expected}, observed {actual}",
                    plan_version=plan.version,
                    step_index=step.index,
                )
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


def requested_park(services: CaseServices, state: CaseState) -> ParkReason | None:
    """A park that the planner asks for because the case cannot proceed (a dependency or the trace failed, the
    evidence has a gap, a budget or the tool policy stopped it); planners without the question ask for none."""
    ask = getattr(services.planner, "park_reason", None)
    reason = ask(state) if callable(ask) else None
    return reason if isinstance(reason, ParkReason) else None


def make_replan(services: CaseServices) -> Any:
    def replan(state: CaseState) -> dict[str, Any]:
        use = _budget(state)
        mismatches = state.get("mismatches") or []
        mismatch = mismatches[-1] if mismatches else None
        park = requested_park(services, state)
        if park is not None:
            case_event(services, state, "replan", CasePhase.CASE_PARKED, f"parked for a person: {park.value}")
            return {"status": CaseStatus.PARKED, "park_reason": park}
        if use.revisions >= services.budget.max_revisions or use.steps >= services.budget.max_steps:
            case_event(
                services, state, "replan", CasePhase.CASE_PARKED, "revision budget exhausted; parked for a person"
            )
            return {"status": CaseStatus.PARKED, "park_reason": ParkReason.BUDGET_EXHAUSTED}
        plan = services.planner.revise(state, mismatch)
        case_event(
            services,
            state,
            "replan",
            CasePhase.PLAN_REVISED,
            f"plan version {plan.version} from version {plan.parent_version}",
            plan_version=plan.version,
        )
        return {
            "plans": [*state["plans"], plan],
            "next_step": plan.frozen_through,
            "budget_use": use.model_copy(update={"revisions": use.revisions + 1}),
        }

    return replan


def route_after_replan(state: CaseState) -> str:
    return "finalize" if state.get("status") == CaseStatus.PARKED else "dispatch"


def make_verify(services: CaseServices) -> Any:
    def verify(state: CaseState) -> dict[str, Any]:
        result = services.verifier.verify(state)
        phase = CasePhase.CASE_VERIFIED if result.passed else CasePhase.VERIFICATION_FAILED
        case_event(
            services,
            state,
            "verify",
            phase,
            "case verified" if result.passed else "verification failed",
            plan_version=state["plans"][-1].version,
        )
        return {"verification": result}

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
