"""A segment that continues a plan which another segment began (ADR 0064).

What the steps of a plan establish (the governing terms and their gaps, the order, the read proofs) lives in the
memory of the process that runs the segment; the checkpoint holds the plan, its observations and the next step. A
segment that died between two nodes leaves a thread whose completed steps are counted as done and whose results are
gone. The nodes that read those results are therefore run inside a guard, which knows the steps that ran in this
segment:

- a completed step that did not run here is established again before the node runs, with every step before it, in
  order: the ledger is read again, the terms are checked from the receipt of their own read, and no model, reader or
  vendor is called (desk.planning.wait). Each step must give what it gave when it ran;
- a step that ran and was not checked yet runs again, since nothing of it was accepted. A vendor question is never
  put again;
- a step that now gives something else is a world-change mismatch, and the plan is revised from it;
- when the steps cannot be established again, the case parks; desk's tick starts a case again that parked for a
  dependency, with a new plan and new reads. Nothing is proposed from a part of what the plan established.

The guard does nothing while one segment runs the whole plan, and nothing for a dispatcher that cannot observe a step
again.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import Callable
from typing import Any, cast

from servicekit.trace import TraceUnavailableError
from servicekit.trace_schema import CasePhase

from ..casetrace import case_event
from ..ports import CaseServices
from ..state import (
    CaseState,
    CaseStatus,
    CodeText,
    MismatchRecord,
    MismatchSource,
    ParkReason,
    PlanStep,
    PlanVersion,
    StepOutcome,
    Verification,
)
from .nodes import _mismatch_event, current_step, needs_replan, open_mismatch, record_mismatch, requested_park
from .revision import asked_by_controller
from .vocabulary import LEDGER_KINDS
from .wait import RecheckUnavailableError, WaitJournal, revalidate

Node = Callable[[CaseState], dict[str, Any]]
GUARDED_NODES = (
    "dispatch",
    "retrieval",
    "vendor_contact_and_wait",
    "check",
    "replan",
    "verify",
    "decide",
    "approval_request",
)
CHANGED = "what the plan established has changed"
NOT_VERIFIED = "what the plan established does not pass verification again"


class Continuation:
    """The steps that ran, or were established again, in the segments of one compiled graph."""

    def __init__(self, services: CaseServices) -> None:
        self.services = services
        self.journal = WaitJournal(services)
        self._held: dict[tuple[uuid.UUID | None, str | None], set[tuple[int, int]]] = {}

    def guarded(self, name: str, action: Node) -> Node:
        """The node inside its guard; the node's own code is unchanged."""
        guard = {
            "dispatch": self._dispatch,
            "retrieval": self._dispatch,
            "check": self._check,
            "replan": self._replan,
            "verify": self._verify,
            "decide": self._decide,
            "vendor_contact_and_wait": self._vendor,
            "approval_request": self._approval_request,
        }[name]

        def node(state: CaseState) -> dict[str, Any]:
            if not callable(getattr(self.services.dispatcher, "recheck", None)) or not state.get("plans"):
                return action(state)
            if state.get("status") == CaseStatus.PARKED:  # the guard of the node before parked the case
                return {}
            return guard(name, action, state)

        return node

    # What this segment holds.
    def _steps(self, state: CaseState) -> set[tuple[int, int]]:
        return self._held.setdefault((state.get("case_id"), state.get("run_id")), set())

    def _note(self, name: str, state: CaseState, result: dict[str, Any]) -> None:
        plan = state["plans"][-1]
        step = current_step(state)
        if step is None:
            return
        if name in ("dispatch", "retrieval") and result.get("outcomes"):
            self._steps(state).add((plan.version, step.index))
        elif (
            name == "check"
            and step.action.kind == "open_vendor_dispute"
            and result
            and result.get("status") != CaseStatus.PARKED
        ):
            # The check of a vendor step observed every step before it again.
            self._steps(state).update((plan.version, index) for index in range(step.index + 1))

    def _holds(self, state: CaseState, plan: PlanVersion, step: PlanStep) -> bool:
        """Whether the step ran here, under this version or under the one that its frozen prefix comes from."""
        versions = {known.version: known for known in state["plans"]}
        held = self._steps(state)
        seen: PlanVersion | None = plan
        while seen is not None:
            if (seen.version, step.index) in held:
                return True
            parent = seen.parent_version if step.index < seen.frozen_through else None
            seen = versions.get(parent) if parent is not None else None
        return False

    def _lost(self, state: CaseState, upto: int) -> bool:
        plan = state["plans"][-1]
        return any(not self._holds(state, plan, step) for step in plan.steps[:upto])

    # Establishing again.
    def _establish(self, node: str, state: CaseState, upto: int, *, keep: bool = True) -> dict[str, Any]:
        """The state's new outcomes, with a world-change mismatch or a park when there is one. Without keep only the
        memory is established: the outcomes stay as the steps observed them, and a change is left to the node's own
        check."""
        services, plan = self.services, state["plans"][-1]
        try:
            observed, changed = revalidate(services, state, plan, upto, self.journal, node=node, continued=True)
        except Exception as error:
            return self._parked(node, state, error)
        self._steps(state).update((plan.version, index) for index in range(upto))
        if not keep:
            return {}
        values: dict[str, Any] = {"outcomes": [*(state.get("outcomes") or []), *observed]}
        if changed is not None:
            record_mismatch(services, state, changed, "recheck")
            _mismatch_event(services, state, node, changed)
            values["mismatches"] = [*(state.get("mismatches") or []), changed]
        return values

    def _parked(self, node: str, state: CaseState, error: Exception) -> dict[str, Any]:
        """A park that says what stopped the case. Lost work is a failed dependency, which the tick takes up."""
        reason, detail = ParkReason.DEPENDENCY_UNAVAILABLE, type(error).__name__
        if isinstance(error, TraceUnavailableError):
            reason = ParkReason.TRACE_UNAVAILABLE
        elif isinstance(error, RecheckUnavailableError):
            detail = str(error)
            if error.reason is not ParkReason.EVIDENCE_GAP:  # the reason of a missing or invalid receipt
                reason = error.reason
        return self._park(node, state, reason, f"cannot establish the completed steps again: {detail}")

    def _park(self, node: str, state: CaseState, reason: ParkReason, detail: str) -> dict[str, Any]:
        with contextlib.suppress(TraceUnavailableError):
            case_event(
                self.services,
                state,
                node,
                CasePhase.CASE_PARKED,
                detail[:500],
                plan_version=state["plans"][-1].version,
                data={"park_reason": reason.value},
            )
        return {"status": CaseStatus.PARKED, "park_reason": reason}

    # The guards of the nodes.
    def _run(self, name: str, action: Node, state: CaseState, values: dict[str, Any]) -> dict[str, Any]:
        """The node on the state with the values that its guard found."""
        current = cast(CaseState, {**state, **values})
        result = action(current)
        self._note(name, current, result)
        return {**values, **result}

    def _dispatch(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        if needs_replan(state):  # found by the guard of the node before; check routes it to replan
            return {}
        values: dict[str, Any] = {}
        upto = state.get("next_step", 0)
        if self._lost(state, upto):
            values = self._establish(name, state, upto)
            if "mismatches" in values or "status" in values:
                return values
        return self._run(name, action, state, values)

    def _vendor(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        """The vendor contact asks about the lines that the plan's terms and order leave open, so what the steps before
        it established stands first. A change during the wait is found by the check after the reply (T-PLAN-11),
        which observes those steps again; the vendor is never asked again here."""
        step = current_step(state)
        upto = step.index if step is not None else 0
        values: dict[str, Any] = {}
        if self._lost(state, upto):
            values = self._establish(name, state, upto, keep=False)
            if "status" in values:
                return values
        return self._run(name, action, state, values)

    def _check(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        if needs_replan(state):
            return {}
        step, version = current_step(state), state["plans"][-1].version
        outcomes = state.get("outcomes") or []
        if (
            step is not None
            and step.action.kind != "open_vendor_dispute"
            and (version, step.index) not in self._steps(state)
        ):
            # The step ran in a segment that ended before its check: nothing was accepted, so it runs again.
            kept = [o for o in outcomes if (o.plan_version, o.step_index) != (version, step.index)]
            if len(kept) != len(outcomes):
                return {"outcomes": kept}
        return self._run(name, action, state, {})

    def _replan(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        mismatch, plan = open_mismatch(state), state["plans"][-1]
        if mismatch is None or not needs_replan(state) or asked_by_controller(state, mismatch):
            return self._run(name, action, state, {})  # a controller's request runs the whole plan again (ADR 0090)
        verified = state.get("next_step", 0) >= len(plan.steps) and mismatch.source is not MismatchSource.WORLD_CHANGE
        upto = len(plan.steps) if verified else mismatch.step_index
        values: dict[str, Any] = {}
        if self._lost(state, upto):
            values = self._establish(name, state, upto)
            if "status" in values:
                return values
            if verified and "mismatches" not in values:
                # The verification that failed found the reason to park, or forbade to accept what it saw.
                self.services.verifier.verify(cast(CaseState, {**state, **values}))
                note = getattr(self.services.dispatcher, "note_verification", None)
                if callable(note):
                    note(state, mismatch)
        if not verified and "mismatches" not in values:
            self._observe_failed(state, plan, mismatch)
        return self._run(name, action, state, values)

    def _observe_failed(self, state: CaseState, plan: PlanVersion, mismatch: MismatchRecord) -> None:
        """The diagnosis rests on what the failed ledger step saw. A revision can keep the step as observed; when it
        sees something else now, it stays unestablished and the next guard finds the change."""
        step = next((s for s in plan.steps if s.index == mismatch.step_index), None)
        if step is None or step.action.kind not in LEDGER_KINDS or self._holds(state, plan, step):
            return
        seen: StepOutcome | None = next(
            (
                o
                for o in reversed(state.get("outcomes") or [])
                if (o.plan_version, o.step_index) == (plan.version, step.index)
            ),
            None,
        )
        again = self.services.dispatcher.recheck(state, step, plan.version)  # type: ignore[attr-defined]
        if seen is not None and again.observed == seen.observed:
            self._steps(state).add((plan.version, step.index))

    def _verify(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        values: dict[str, Any] = {}
        upto = len(state["plans"][-1].steps)
        if self._lost(state, upto):
            values = self._establish(name, state, upto)
            if "mismatches" in values or "status" in values:
                return {**values, "verification": Verification(passed=False, failed_invariants=(CodeText(CHANGED),))}
        return self._run(name, action, state, values)

    def _decide(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        """decide proposes what verify verified. It leads to the approval request only, so a proposal that cannot be
        made again parks the case here and the tick starts it again."""
        values: dict[str, Any] = {}
        upto = len(state["plans"][-1].steps)
        if self._lost(state, upto):
            values = self._establish(name, state, upto)
            if "status" in values:
                return values
            if "mismatches" in values:
                return {**values, **self._park(name, state, ParkReason.DEPENDENCY_UNAVAILABLE, CHANGED)}
            result = self.services.verifier.verify(cast(CaseState, {**state, **values}))
            if not result.passed:
                reason = requested_park(self.services, state) or ParkReason.DEPENDENCY_UNAVAILABLE
                return {**values, "verification": result, **self._park(name, state, reason, NOT_VERIFIED)}
        return self._run(name, action, state, values)

    def _approval_request(self, name: str, action: Node, state: CaseState) -> dict[str, Any]:
        """The request is written from the proposal in the state, and what M8 proposes to remember comes from the
        assessment it rests on; a segment that continues here establishes that assessment again or parks."""
        values: dict[str, Any] = {}
        upto = len(state["plans"][-1].steps)
        if self._lost(state, upto):
            values = self._establish(name, state, upto)
            if "status" in values:
                return values
            if "mismatches" in values:
                return {**values, **self._park(name, state, ParkReason.DEPENDENCY_UNAVAILABLE, CHANGED)}
        return self._run(name, action, state, values)
