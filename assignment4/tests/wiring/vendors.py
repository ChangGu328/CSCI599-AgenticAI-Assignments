"""TEST-ONLY WIRING of M7, carried only by the evaluation image of desk (ADR 0008, item 13).

- DisabledVendorContact: the A2A ablation (check T-A2A-14), vendor contact disabled.
- CreditMemoTopicDouble: a dispute about a credit memo, a topic that the reviser of M4 never offers. The planner
  revision that opens a vendor dispute is M4's (desk.planning.revision): the Compose checks of M7 use it as it is,
  with a labelled model double for the reviser's call. Check T-A2A-07 needs one wiring more: an off-template
  question. Only the stubborn persona asks one, and only in a dispute about a credit memo, which no alternative of
  the reviser is about. The double replaces the topic of the dispute step that the wrapped planner's revision added
  with credit_memo, notes the replaced topic as asked (so that the same question is not offered a second time, as
  after any dispute), and changes nothing else. It is never live evidence of the planner and never used by an
  evaluation run whose figures are reported.
- exit_at: the kill points of the T-A2A-08 drill; desk's process exits with KILL_EXIT_STATUS at the chosen point of
  a send (desk.vendors.contact.KILL_POINTS), which the A2A contact reports through its at_send_point hook.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from typing import Any

from desk.state import CaseState, DisputeTopic, MismatchRecord, OpenVendorDispute, PlanStep, StepOutcome
from desk.vendors.contact import _outcome

LABEL = "test-only wiring: the topic of a vendor dispute is replaced with credit_memo (check T-A2A-07)"
DISABLED_LABEL = "test-only wiring: vendor contact disabled (A2A ablation)"
KILL_EXIT_STATUS = 75


@dataclasses.dataclass
class DisabledVendorContact:
    """Test-only wiring of the A2A ablation (check T-A2A-14): vendor contact disabled. It sends nothing and
    observes no reply, so the dispute step's postcondition fails and the case revises or holds."""

    label: str = DISABLED_LABEL

    def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        return _outcome(step, plan_version, False)


class CreditMemoTopicDouble:
    """The wrapped planner, except for the topic of the dispute steps that its revisions add."""

    label = LABEL

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def revision(self, state: CaseState, mismatch: MismatchRecord) -> Any:
        outcome = self._inner.revision(state, mismatch)
        plan = outcome.plan
        if plan is None:
            return outcome
        replaced = [
            step.action.topic
            for step in plan.steps
            if step.index >= plan.frozen_through and step.action.kind == "open_vendor_dispute"
        ]
        context = getattr(self._inner, "_context", None)
        if replaced and context is not None:
            asked = context.work(state).asked
            asked.extend(DisputeTopic(topic) for topic in replaced if topic not in asked)
        steps = tuple(
            step.model_copy(update={"action": OpenVendorDispute(topic=DisputeTopic.CREDIT_MEMO)})
            if step.index >= plan.frozen_through and step.action.kind == "open_vendor_dispute"
            else step
            for step in plan.steps
        )
        return dataclasses.replace(outcome, plan=plan.model_copy(update={"steps": steps}))


def exit_at(point: str, exit_process: Callable[[int], Any] = os._exit) -> Callable[[str], None]:
    """The at_send_point hook of the T-A2A-08 drill: the process exits when a send reaches the chosen point."""

    def reached(where: str) -> None:
        if where == point:
            exit_process(KILL_EXIT_STATUS)

    return reached
