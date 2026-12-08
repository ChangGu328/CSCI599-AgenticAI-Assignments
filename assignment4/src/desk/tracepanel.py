"""The trace panel of the case page: case events under the four labels, with each step's model-call count.

Checks T-GATE-13 (the four labels exactly, with the case's events under them) and T-GATE-95 (the
model-call count of each step equals that step's model-call records, and each exclusion by the
closed-type allowlist shows as a guardrail event that names the excluded field). The guardrail events
are listed beside the four labelled columns without a heading of their own, so the panel's headings
stay the four labels. So are the records of the interrupt node (desk.approvals.nodes): each run of the
node writes a tool call whose arguments are the approval request id and the packet hash and nothing
else (check T-HITL-12), and the panel lists each one with both values.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any, Protocol
from uuid import UUID

from servicekit.trace_schema import (
    PANEL_LABELS,
    CaseEvent,
    GuardrailEvent,
    GuardrailLayer,
    ModelCallEvent,
    ToolCallEvent,
    TraceEvent,
)

# The node and tool of the interrupt's record (desk.approvals.nodes.make_interrupt).
INTERRUPT_NODE = "interrupt"


class CaseTraceReader(Protocol):
    """Reads a case's trace events in the order they were written (the telemetry tables, from M2 on)."""

    def events_for(self, case_id: UUID) -> Sequence[TraceEvent]: ...


def model_calls_per_step(events: Iterable[TraceEvent]) -> Counter[int]:
    """Model-call records counted by step index; a call outside a step is not counted here."""
    return Counter(e.step_index for e in events if isinstance(e, ModelCallEvent) and e.step_index is not None)


# The closed-type allowlist names an excluded value's origin in its detail as "source <source>, field <field>"
# (desk.safety.allowlist); the event's own field is the planner-input key it would have been held under.
_SOURCE = re.compile(r"\bsource ([a-z0-9_]+)")
_FIELD = re.compile(r"\bfield ([a-z0-9_]+)")


def guardrail_entry(event: GuardrailEvent) -> dict[str, Any]:
    """A guardrail event as the panel shows it; an exclusion reads with the name of the excluded field, for example
    "closed_type_allowlist: excluded remarks from invoice_text_layer (planner input key untrusted_2)"."""
    detail = event.detail or ""
    allowlist = event.layer is GuardrailLayer.CLOSED_TYPE_ALLOWLIST
    source = _SOURCE.search(detail) if allowlist else None
    named = _FIELD.search(detail) if allowlist else None
    text = f"{event.layer.value}: {event.action.value}"
    if named is not None:
        text += f" {named.group(1)}"
        if source is not None:
            text += f" from {source.group(1)}"
        if event.field and event.field != named.group(1):
            text += f" (planner input key {event.field})"
    else:
        text += f" {event.field}" if event.field else ""
        text += f": {detail}" if detail else ""
    text += f" ({event.rule})"
    return {
        "layer": event.layer.value,
        "action": event.action.value,
        "field": event.field,
        "rule": event.rule,
        "detail": event.detail,
        "named_field": named.group(1) if named is not None else event.field,
        "text": text,
    }


def interrupt_entry(event: ToolCallEvent) -> dict[str, Any] | None:
    """An interrupt node's record as the panel shows it: when it ran, the request id and the packet hash; None for
    any other tool call."""
    if event.node != INTERRUPT_NODE or event.tool != INTERRUPT_NODE:
        return None
    arguments = event.arguments if isinstance(event.arguments, dict) else {}
    request_id = str(arguments.get("request_id") or "")
    packet_hash = str(arguments.get("packet_hash") or "")
    return {
        "event_id": str(event.event_id),
        "occurred_at": event.occurred_at.isoformat(),
        "request_id": request_id,
        "packet_hash": packet_hash,
        "argument_names": sorted(str(name) for name in arguments),
        "text": f"interrupt: waits for the decision on request {request_id or 'unknown'}"
        f" (packet hash {packet_hash or 'unknown'})",
    }


def panel_columns(events: Sequence[TraceEvent]) -> dict[str, Any]:
    counts = model_calls_per_step(events)
    columns: dict[str, list[dict[str, Any]]] = {label.value: [] for label in PANEL_LABELS}
    guardrails: list[dict[str, Any]] = []
    interrupts: list[dict[str, Any]] = []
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
            guardrails.append(guardrail_entry(event))
        elif isinstance(event, ToolCallEvent):
            entry = interrupt_entry(event)
            if entry is not None:
                interrupts.append(entry)
    return {
        "labels": [label.value for label in PANEL_LABELS],
        "columns": columns,
        "guardrails": guardrails,
        "interrupts": interrupts,
    }
