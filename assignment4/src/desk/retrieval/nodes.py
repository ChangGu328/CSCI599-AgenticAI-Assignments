"""The retrieval node of the case graph (M3 skeleton; M5 replaces the stub retriever it calls)."""

from __future__ import annotations

from typing import Any

from ..planning.nodes import current_step
from ..ports import CaseServices
from ..state import CaseState


def make_retrieval(services: CaseServices) -> Any:
    def retrieval(state: CaseState) -> dict[str, Any]:
        step = current_step(state)
        if step is None:
            return {}
        outcome = services.retriever.retrieve(state, step, state["plans"][-1].version)
        return {"outcomes": [*(state.get("outcomes") or []), outcome]}

    return retrieval
