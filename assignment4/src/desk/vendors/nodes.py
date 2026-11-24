"""The vendor contact node of the case graph (M3 skeleton; M7 replaces the stub it calls)."""

from __future__ import annotations

from typing import Any

from ..planning.nodes import current_step
from ..ports import CaseServices
from ..state import CaseState


def make_vendor_contact_and_wait(services: CaseServices) -> Any:
    def vendor_contact_and_wait(state: CaseState) -> dict[str, Any]:
        step = current_step(state)
        if step is None:
            return {}
        outcome = services.vendors.contact_and_wait(state, step, state["plans"][-1].version)
        return {"outcomes": [*(state.get("outcomes") or []), outcome]}

    return vendor_contact_and_wait
