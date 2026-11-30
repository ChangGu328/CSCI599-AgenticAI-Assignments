"""Memory in the plan (M8; ADR 0102): the recalled facts a plan step uses, named on the step by code.

A trusted unit conversion that recall returned is used by the step that computes the payable, so that step's
memory_refs names it. Only ids of rows read from the trusted tables reach this function (recall never reads an
unverified claim), the step's postcondition is still checked by code, and the controller still decides. A
revision keeps the references of the steps it carries over. The planner of M4 takes this over at the merge.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from ..state import PlanVersion

USING_KINDS = ("compute_payable",)


def with_fact_refs(plan: PlanVersion, fact_ids: Sequence[uuid.UUID]) -> PlanVersion:
    """The plan with each payable step naming the given facts, in a stable order, besides what it names already."""
    if not fact_ids:
        return plan
    steps = []
    for step in plan.steps:
        if step.action.kind in USING_KINDS:
            refs = tuple(dict.fromkeys([*step.memory_refs, *sorted(fact_ids, key=str)]))
            step = step.model_copy(update={"memory_refs": refs})
        steps.append(step)
    return plan.model_copy(update={"steps": tuple(steps)})
