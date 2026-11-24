"""The trace panel of the case page: case events under the four labels, with each step's model-call count.

Checks T-GATE-13 (the four labels exactly, with the case's events under them) and T-GATE-95 (the
model-call count of each step equals that step's model-call records, and each exclusion by the
closed-type allowlist shows as a guardrail event).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any, Protocol
from uuid import UUID

from servicekit.trace_schema import (
    PANEL_LABELS,
    CaseEvent,
    GuardrailEvent,
    ModelCallEvent,
    TraceEvent,
)


class CaseTraceReader(Protocol):
    """Reads a case's trace events in the order they were written (the telemetry tables, from M2 on)."""

    def events_for(self, case_id: UUID) -> Sequence[TraceEvent]: ...


def model_calls_per_step(events: Iterable[TraceEvent]) -> Counter[int]:
    """Model-call records counted by step index; a call outside a step is not counted here."""
    return Counter(e.step_index for e in events if isinstance(e, ModelCallEvent) and e.step_index is not None)


def panel_columns(events: Sequence[TraceEvent]) -> dict[str, Any]:
    counts = model_calls_per_step(events)
    columns: dict[str, list[dict[str, Any]]] = {label.value: [] for label in PANEL_LABELS}
    guardrails: list[dict[str, Any]] = []
    for event in events:
        if isinstance(event, CaseEvent):
            columns[event.label.value].append(
                {
                    "phase": event.phase.value,
                    "summary": event.summary,
                    "plan_version": event.plan_version,
                    "step_index": event.step_index,
                    "node": event.node,
                    "model_calls": counts.get(event.step_index, 0) if event.step_index is not None else None,
                }
            )
        elif isinstance(event, GuardrailEvent):
            guardrails.append(
                {"layer": event.layer.value, "action": event.action.value, "field": event.field, "rule": event.rule}
            )
    return {"labels": [label.value for label in PANEL_LABELS], "columns": columns, "guardrails": guardrails}
