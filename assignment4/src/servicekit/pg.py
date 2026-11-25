"""PostgreSQL access of desk and gate: connections, the append-only trace store and the user directories.

Every call opens a connection as the service's own role with a short connect timeout, so a refused or
hung database fails the call within seconds and the caller degrades (plan Section 5). The calls are
synchronous; an async handler runs them in a worker thread.

The trace store writes each event kind to its table (ADR 0054, item 4): model calls, tool calls and
guardrail events to the M2 telemetry tables, case events and injection-point events to
telemetry.trace_events. The payload is the event as the trace event schema dumps it; the tables
accept inserts only.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from .config import DatabaseSettings
from .trace_schema import TRACE_EVENT_ADAPTER, TraceEvent

CONNECT_TIMEOUT_SECONDS = 3
STATEMENT_TIMEOUT_MS = 15_000
# TCP keepalives for a connection held open for long (a run segment's lease): the client notices a dead
# server, and the server notices a dead or unreachable client and ends the session, releasing its locks,
# within about 30 s instead of the operating system's hours.
KEEPALIVE_CLIENT = {"keepalives": 1, "keepalives_idle": 10, "keepalives_interval": 5, "keepalives_count": 3}
KEEPALIVE_SERVER = "-c tcp_keepalives_idle=10 -c tcp_keepalives_interval=5 -c tcp_keepalives_count=3"

# The table and the id column of each event kind.
TRACE_TABLES: dict[str, tuple[str, str]] = {
    "model_call": ("telemetry.model_calls", "call_id"),
    "model_call_started": ("telemetry.trace_events", "event_id"),
    "tool_call": ("telemetry.tool_calls", "call_id"),
    "guardrail": ("telemetry.guardrail_events", "event_id"),
    "case_event": ("telemetry.trace_events", "event_id"),
    "injection_point": ("telemetry.trace_events", "event_id"),
}


class Database:
    """Connections as one role; each with a connect timeout and a statement timeout."""

    def __init__(self, settings: DatabaseSettings) -> None:
        self.settings = settings

    @contextmanager
    def connect(self, *, autocommit: bool = False, keepalive: bool = False) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        options = f"-c statement_timeout={STATEMENT_TIMEOUT_MS}"
        extra: dict[str, Any] = {}
        if keepalive:
            options += f" {KEEPALIVE_SERVER}"
            extra = dict(KEEPALIVE_CLIENT)
        connection = psycopg.connect(
            self.settings.conninfo(connect_timeout=CONNECT_TIMEOUT_SECONDS),
            password=self.settings.password.reveal(),
            autocommit=autocommit,
            row_factory=dict_row,
            options=options,
            **extra,
        )
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """One transaction: committed when the block ends, rolled back when it raises."""
        with self.connect() as connection, connection.transaction():
            yield connection


def _json(value: Any) -> Any:
    from psycopg.types.json import Jsonb

    return Jsonb(value)


class PostgresTraceSink:
    """Appends each trace event to its telemetry table; it never updates or deletes."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def append(self, event: TraceEvent) -> None:
        table, id_column = TRACE_TABLES[event.kind]
        payload = TRACE_EVENT_ADAPTER.dump_python(event, mode="json")
        columns = [id_column, "occurred_at", "build_id", "run_id", "case_id", "payload"]
        values: list[Any] = [
            event.event_id,
            event.occurred_at,
            event.build_id,
            event.run_id,
            event.case_id,
            _json(payload),
        ]
        if table == "telemetry.trace_events":
            columns.insert(5, "kind")
            values.insert(5, event.kind)
        placeholders = ", ".join(["%s"] * len(values))
        with self._database.connect(autocommit=True) as connection:
            connection.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})", values)


class PostgresTraceReader:
    """Reads one case's trace events in the order they occurred, from every trace table."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def events_for(self, case_id: UUID) -> Sequence[TraceEvent]:
        tables = sorted({table for table, _ in TRACE_TABLES.values()})
        union = " UNION ALL ".join(f"SELECT occurred_at, payload FROM {table} WHERE case_id = %s" for table in tables)
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(f"{union} ORDER BY occurred_at", [case_id] * len(tables)).fetchall()
        return [TRACE_EVENT_ADAPTER.validate_python(_loaded(row["payload"])) for row in rows]


def _loaded(payload: Any) -> Any:
    return json.loads(payload) if isinstance(payload, str) else payload


class PostgresUserDirectory:
    """The password hashes of one service's active users (cases.clerk_users or approvals.controller_users)."""

    TABLES = frozenset({"cases.clerk_users", "approvals.controller_users"})

    def __init__(self, database: Database, table: str) -> None:
        if table not in self.TABLES:
            raise ValueError(f"not a user table: {table}")
        self._database = database
        self._table = table

    def password_hash(self, username: str) -> str | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                f"SELECT password_hash FROM {self._table} WHERE username = %s AND active", [username]
            ).fetchone()
        return None if row is None else str(row["password_hash"])
