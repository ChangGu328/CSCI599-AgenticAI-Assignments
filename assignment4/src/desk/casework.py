"""Running a case's graph: start it after intake, resume it after the controller's decision (ADR 0054).

Each run opens its own connection for the PostgreSQL checkpointer, whose tables are in the schema
`checkpoint`, compiles the graph on it, runs one segment and closes the connection. A segment ends at
the interrupt of the approval request, at a park or at finalize, inside the one request that started
it (plan row A-9). desk_rw never runs the checkpointer's setup: the migration role created its tables.

The wiring of the case services is chosen by A4_CASE_WIRING and shown on the health endpoint:
"skeleton" (the M3 stubs), "baseline" (the rules-only baseline, test-only wiring that makes no model
call; ADR 0054, item 7). The thin agent's wiring arrives with spike A-5.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.types import Command

from servicekit.pg import Database

from .checkpoint import checkpoint_serializer
from .graph import compile_case_graph, thread_config
from .ports import CaseServices
from .state import CaseState, CaseStatus

WIRINGS = ("skeleton", "baseline")


class CaseRunner:
    def __init__(self, database: Database, services: Callable[[], CaseServices]) -> None:
        self._database = database
        self._services = services

    @contextmanager
    def _graph(self) -> Iterator[Any]:
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row

        settings = self._database.settings
        connection = psycopg.connect(
            settings.conninfo(connect_timeout=3),
            password=settings.password.reveal(),
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
            options="-c search_path=checkpoint -c statement_timeout=15000",
        )
        try:
            saver = PostgresSaver(connection, serde=checkpoint_serializer())
            yield compile_case_graph(self._services(), saver)
        finally:
            connection.close()

    def start(self, state: CaseState) -> dict[str, Any]:
        """Runs a new case until its approval request, a park or finalize; returns the state after the segment."""
        with self._graph() as graph:
            result: dict[str, Any] = graph.invoke(state, thread_config(str(state["case_id"])))
        return result

    def resume(self, case_id: uuid.UUID, request_id: uuid.UUID) -> dict[str, Any]:
        """Resumes a case after gate's decision; the resume value carries the request id only."""
        with self._graph() as graph:
            result: dict[str, Any] = graph.invoke(
                Command(resume={"request_id": str(request_id)}), thread_config(str(case_id))
            )
        return result


def segment_status(result: dict[str, Any]) -> str:
    """The status a segment ended in: waiting_approval at an interrupt, or the state's own status."""
    if result.get("__interrupt__"):
        return CaseStatus.WAITING_APPROVAL.value
    status = result.get("status")
    return status.value if isinstance(status, CaseStatus) else str(status or "open")
