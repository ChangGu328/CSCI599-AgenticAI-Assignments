"""The memory recall node of the case graph (M3 skeleton; M8 replaces the stub it calls)."""

from __future__ import annotations

from typing import Any

from ..ports import CaseServices
from ..state import CaseState


def make_memory_recall(services: CaseServices) -> Any:
    def memory_recall(state: CaseState) -> dict[str, Any]:
        return {"memory_refs": services.memory.recall(state)}

    return memory_recall
