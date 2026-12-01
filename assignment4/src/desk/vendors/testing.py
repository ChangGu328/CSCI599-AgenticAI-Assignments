"""Test-only wiring of M7: a dispute about a credit memo, a topic that the reviser of M4 never offers.

The planner revision that opens a vendor dispute is M4's (desk.planning.revision): the Compose checks of M7 use
it as it is, with a labelled model double for the reviser's call. Check T-A2A-07 needs one wiring more: an
off-template question. Only the stubborn persona asks one, and only in a dispute about a credit memo, which no
alternative of the reviser is about. CreditMemoTopicDouble, enabled only by A4_PLANNER_DOUBLE set to
credit-memo-topic and named on desk's health endpoint, replaces the topic of the dispute step that the wrapped
planner's revision added with credit_memo, notes the replaced topic as asked (so that the same question is not
offered a second time, as after any dispute), and changes nothing else. It is never live evidence of the planner
and never used by an evaluation run whose figures are reported.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ..state import CaseState, DisputeTopic, MismatchRecord, OpenVendorDispute

LABEL = "test-only wiring: the topic of a vendor dispute is replaced with credit_memo (check T-A2A-07)"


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
