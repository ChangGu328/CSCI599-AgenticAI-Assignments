"""Ordered trace events for one turn.

A `Tracer` lives in the turn's runtime context. Every event gets a sequence
number, a UTC timestamp, and the milliseconds since the turn started, then passes
through the `Redactor` and goes to LangGraph's custom stream, which the API turns
into SSE `trace` frames (M5). The tracer also keeps the events it emitted, so a
caller without a stream consumer can still read them.

Event types and their main fields are listed in `docs/sections/orchestration.md`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final, Literal

from src.telemetry.redaction import Redactor

TraceType = Literal[
    "turn_start",
    "state_load",
    "node_start",
    "node_end",
    "agent_route",
    "llm_route",
    "llm_call",
    "tool_call",
    "rag_retrieval",
    "mcp_discovery",
    "mcp_tool_call",
    "agent_error",
    "citation_check",
    "notice",
    "state_save",
    "turn_end",
]
TRACE_TYPES: Final[tuple[str, ...]] = TraceType.__args__  # type: ignore[attr-defined]

# Stream items that are not trace events: answer tokens, a reset of streamed
# tokens after a provider fallback, and resolved citations.
STREAM_TYPES: Final = ("token", "token_reset", "citation")

Sink = Callable[[dict[str, Any]], None]
# Envelope keys set by the tracer. A payload may not reuse them.
RESERVED_KEYS: Final = frozenset({"kind", "type", "seq", "turn_id", "at", "elapsed_ms"})


def _check_payload(payload: dict[str, Any]) -> None:
    clash = RESERVED_KEYS.intersection(payload)
    if clash:
        raise ValueError(f"Trace payload uses reserved keys: {sorted(clash)}")


def _stream_writer() -> Sink | None:
    """LangGraph's custom-stream writer, or None outside a running graph node."""
    try:
        from langgraph.config import get_stream_writer

        return get_stream_writer()
    except RuntimeError:
        return None


class Tracer:
    """Emit sanitized, ordered events for one turn."""

    def __init__(
        self,
        turn_id: str,
        redactor: Redactor | None = None,
        *,
        sink: Sink | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.turn_id = turn_id
        self.redactor = redactor or Redactor()
        self.events: list[dict[str, Any]] = []
        self._sink = sink
        self._clock = clock
        self._started = clock()
        self._seq = 0

    def _send(self, item: dict[str, Any]) -> None:
        sink = self._sink or _stream_writer()
        if sink is not None:
            sink(item)

    def emit(self, event_type: TraceType, **payload: Any) -> dict[str, Any]:
        """Record and stream one trace event; returns the sanitized event."""
        _check_payload(payload)
        self._seq += 1
        event: dict[str, Any] = {
            "kind": "trace",
            "type": event_type,
            "seq": self._seq,
            "turn_id": self.turn_id,
            "at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "elapsed_ms": round((self._clock() - self._started) * 1000, 1),
            **self.redactor.value(payload),
        }
        self.events.append(event)
        self._send(event)
        return event

    def stream(
        self, item_type: Literal["token", "token_reset", "citation"], **payload: Any
    ) -> None:
        """Stream an answer item (a token, a reset, or a citation); not stored as a trace."""
        _check_payload(payload)
        self._send({"kind": item_type, "turn_id": self.turn_id, **self.redactor.value(payload)})

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event["type"] == event_type]
