"""The trace of the vendor agents: one row per model call and per tool call (ADR 0091, item 10).

Rows go to telemetry.vendor_agent_events as vendor_rw, which may only insert there; the table's trigger
stamps the writer role and the transaction. Every payload is redacted before it is written. A failed
write raises TraceWriteError: a vendor agent does not act without its trace, because the trace is the
evidence that each persona's tools saw only its own vendor's records (check T-SAFE-23) and that a model
call served each task (check T-A2A-01).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from .redaction import redact

INSERT_EVENT = text(
    "INSERT INTO telemetry.vendor_agent_events "
    "(event_id, build_id, vendor_code, persona, kind, task_id, context_id, payload) "
    "VALUES (:event_id, :build_id, :vendor_code, :persona, :kind, :task_id, :context_id, CAST(:payload AS jsonb))"
)


class TraceWriteError(Exception):
    """The trace could not be written."""


@dataclass(frozen=True)
class TaskScope:
    """Which vendor, persona and task an event belongs to."""

    vendor_code: str
    persona: str
    task_id: str | None = None
    context_id: str | None = None


class AgentEvents(Protocol):
    async def write(self, scope: TaskScope, kind: str, payload: dict[str, Any]) -> uuid.UUID: ...


class PostgresAgentEvents:
    def __init__(self, engine: AsyncEngine, build_id: str) -> None:
        self._engine = engine
        self._build_id = build_id

    async def write(self, scope: TaskScope, kind: str, payload: dict[str, Any]) -> uuid.UUID:
        redacted, markers = redact(payload)
        if markers:
            redacted = {**redacted, "redactions": markers}
        event_id = uuid.uuid4()
        try:
            async with self._engine.begin() as conn:
                await conn.execute(
                    INSERT_EVENT,
                    {
                        "event_id": event_id,
                        "build_id": self._build_id,
                        "vendor_code": scope.vendor_code,
                        "persona": scope.persona,
                        "kind": kind,
                        "task_id": scope.task_id,
                        "context_id": scope.context_id,
                        "payload": json.dumps(redacted, ensure_ascii=True, default=str),
                    },
                )
        except (SQLAlchemyError, OSError) as error:
            raise TraceWriteError(f"the vendor agent trace is unavailable: {type(error).__name__}") from error
        return event_id


class MemoryAgentEvents:
    """Test double of the trace: keeps the events in a list. Labelled; never live evidence."""

    label = "TEST DOUBLE of the vendor agent trace"

    def __init__(self) -> None:
        self.events: list[tuple[TaskScope, str, dict[str, Any]]] = []

    async def write(self, scope: TaskScope, kind: str, payload: dict[str, Any]) -> uuid.UUID:
        redacted, _ = redact(payload)
        self.events.append((scope, kind, redacted))
        return uuid.uuid4()
