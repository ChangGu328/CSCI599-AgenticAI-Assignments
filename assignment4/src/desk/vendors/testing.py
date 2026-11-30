"""Test-only wiring of M7: a labelled stand-in for the planner revision that opens a vendor dispute.

Plan Section 11.3 and test-plan rule 7: a check of a feature milestone that needs another feature's machinery
runs against the M3 skeleton with labelled test doubles, and M9 runs it again on the merged build. Choosing to
open a dispute after a mismatch is the planner's revision, which M4 builds. Until it merges, the Compose checks
of M7 that run a case through the graph use DisputeRevisionDouble, enabled only by A4_PLANNER_DOUBLE set to
vendor-dispute and named on desk's health endpoint. It is never live evidence of the planner and never used by
an evaluation run whose figures are reported.

After a mismatch that only the vendor's records can settle, it revises the plan by code: the steps before
the failed step stay frozen, a step open_vendor_dispute with the topic of that mismatch comes next, then the
failed step again and the rest. The topics: purchase_order_found (several open orders match an invoice that
names none, class C09-c) asks for the shipment record; receipts_cover_invoiced_quantity (a billed unit with
no factor, class C10-c) asks for the pack factor. Any other mismatch, and a second mismatch on the same topic,
goes to the wrapped planner.
"""

from __future__ import annotations

from typing import Any

from ..ports import Planner
from ..state import (
    CaseState,
    DisputeTopic,
    MismatchRecord,
    OpenVendorDispute,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
    RevisionKind,
)

LABEL = "test-only wiring: dispute revision double (stands in for the planner revision of M4)"
TOPIC_OF: dict[Predicate, DisputeTopic] = {
    Predicate.PURCHASE_ORDER_FOUND: DisputeTopic.SHIPMENT_QUANTITY,
    Predicate.RECEIPTS_COVER_INVOICED_QUANTITY: DisputeTopic.UNIT_CONVERSION,
}
# The wiring of the off-template question of check T-A2A-07: the dispute is about a credit memo, for which the
# stubborn persona asks a reference that no template of desk answers.
CREDIT_MEMO_TOPICS: dict[Predicate, DisputeTopic] = {
    Predicate.RECEIPTS_COVER_INVOICED_QUANTITY: DisputeTopic.CREDIT_MEMO,
}


def _topics_in(plans: list[PlanVersion]) -> set[str]:
    return {step.action.topic for plan in plans for step in plan.steps if step.action.kind == "open_vendor_dispute"}


class DisputeRevisionDouble:
    label = LABEL

    def __init__(self, inner: Planner, topics: dict[Predicate, DisputeTopic] | None = None) -> None:
        self._inner = inner
        self._topics = TOPIC_OF if topics is None else topics

    def draft(self, state: CaseState) -> PlanVersion:
        return self._inner.draft(state)

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
        plans = state.get("plans") or []
        topic = self._topics.get(mismatch.predicate) if mismatch is not None else None
        if mismatch is None or topic is None or not plans or topic.value in _topics_in(plans):
            return self._inner.revise(state, mismatch)
        current = plans[-1]
        failed = mismatch.step_index
        kept = list(current.steps[:failed])
        dispute = PlanStep(
            index=failed,
            action=OpenVendorDispute(vendor_id=state["vendor_id"], topic=topic),
            expects=(Postcondition(predicate=Predicate.VENDOR_REPLY_RECEIVED, expected=True),),
        )
        rest = [
            step.model_copy(update={"index": failed + 1 + offset}) for offset, step in enumerate(current.steps[failed:])
        ]
        return PlanVersion(
            version=current.version + 1,
            steps=(*kept, dispute, *rest),
            parent_version=current.version,
            frozen_through=failed,
            revision_kind=RevisionKind.VENDOR_DISPUTE_OPENED,
            caused_by=mismatch.mismatch_id,
        )

    def park_reason(self, state: CaseState) -> Any:
        ask = getattr(self._inner, "park_reason", None)
        return ask(state) if callable(ask) else None
