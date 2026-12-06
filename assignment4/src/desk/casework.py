"""Running a case's graph: start it after intake, resume it after the controller's decision (ADR 0054).

Each run opens its own connection for the PostgreSQL checkpointer, whose tables are in the schema
`checkpoint`, compiles the graph on it, runs one segment and closes the connection. A segment ends at
the interrupt of the approval request, at a park or at finalize, inside the one request that started
it (plan row A-9). desk_rw never runs the checkpointer's setup: the migration role created its tables.

The production image runs one wiring of the case services, the agent (PRODUCTION_WIRING: the M4 planner and
reviser over the typed ledger steps, desk.agent and desk.planning, with long-term memory and the A2A vendor
contact), and no configuration selects another (ADR 0008, item 13; check T-SAFE-15). The alternatives that exist
for evaluation only (the M3 skeleton, the rules-only baseline, the no-replan ablation, the layout reader, the
memory and vendor-contact ablations, the planner double and the kill points of a send) are selected and composed
by the test-tree package tests/wiring, which deploy/build_context.py stages into the evaluation image of desk and
never into the production image. select_wiring looks for that package; where it is absent, the variables of
TEST_ONLY_VARIABLES select nothing, and one set to anything but the production value is reported on the health
endpoint as ignored.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any, Literal, Protocol

from langgraph.types import Command

from servicekit.pg import Database
from servicekit.settings import Problems

from .checkpoint import checkpoint_serializer
from .graph import compile_case_graph, thread_config
from .ports import CaseServices
from .state import CaseState, CaseStatus
from .store import Lease

# The one wiring of the production image (ADR 0008, item 13; check T-SAFE-15).
PRODUCTION_WIRING = "agent"
# The test-tree package (tests/wiring) that only the evaluation image of desk carries (deploy/build_context.py).
EVALUATION_PACKAGE = "wiring.desk"
# The variables of the test-only wiring, each with the value that names what the production image runs anyway. desk
# itself never selects anything by them; without the evaluation package one set to another value is reported.
TEST_ONLY_VARIABLES: Mapping[str, str] = {
    "A4_CASE_WIRING": PRODUCTION_WIRING,
    "A4_READER": "model",
    "A4_VENDOR_CONTACT": "a2a",
    "A4_PLANNER_DOUBLE": "",
    "A4_A2A_KILL_POINT": "",
    "A4_MEMORY_ABLATION": "",
}
IGNORED = "ignored: test-only wiring is not in this image"


class EvaluationWiring(Protocol):
    """What the test-only wiring of the evaluation image gives desk (tests/wiring/desk.py, TestWiring)."""

    @property
    def name(self) -> str | None:
        """The case wiring that the health endpoint shows; None refuses intake."""

    @property
    def agent(self) -> bool:
        """Whether the case services are the agent's."""

    @property
    def without_replan(self) -> bool: ...

    @property
    def reader(self) -> Any:
        """The invoice reader it chose, or None for the model reader."""

    @property
    def memory_label(self) -> str | None:
        """What the health endpoint says of memory when it differs from "on"."""

    @property
    def contacts_vendors(self) -> bool:
        """Whether the vendor contact is the A2A contact, whose open rounds the tick advances."""

    def vendor_problems(self, directory_problems: list[str]) -> list[str]: ...

    def compose(self, ports: Any, trace: Any, services: CaseServices) -> CaseServices: ...

    def health(self) -> dict[str, Any]: ...


def evaluation_package() -> Any | None:
    """The test-only wiring package, or None in the production image, which does not carry it."""
    try:
        return importlib.import_module(EVALUATION_PACKAGE)
    except ModuleNotFoundError as error:
        if error.name in (EVALUATION_PACKAGE.split(".", 1)[0], EVALUATION_PACKAGE):
            return None
        raise


def select_wiring(env: Mapping[str, str], problems: Problems) -> EvaluationWiring | None:
    """The test-only wiring that the evaluation image's configuration names, or None for the production wiring.

    In the production image no variable is read to select anything: each of TEST_ONLY_VARIABLES that is set to a
    value other than the production one is only reported as ignored."""
    package = evaluation_package()
    if package is not None:
        selected: EvaluationWiring = package.select(env, problems)
        return selected
    for name, production in TEST_ONLY_VARIABLES.items():
        value = env.get(name, "").strip()
        if value and value != production:
            problems.add(f"{name}: {IGNORED}")
    return None


def image_wiring() -> str:
    """What the health endpoint says of the test-only wiring: the evaluation image carries it, the production image
    does not."""
    return "absent: production image" if evaluation_package() is None else "present: evaluation image"


def bind_to_lease(services: CaseServices, lease: Lease) -> CaseServices:
    """The case services with the case and approval stores, the vendor contact (M7) and the memory (M8) bound to the
    segment's lease, so that the nodes' state-changing writes (finalize, park, the approval request, a dispute round,
    the proposed memory change) run on the session that holds the case."""
    for name in ("cases", "approvals", "vendors", "memory"):
        bound = getattr(getattr(services, name), "bound", None)
        if callable(bound):
            setattr(services, name, bound(lease))
    return services


def leased_saver(connection: Any, lease: Lease) -> Any:
    """The PostgreSQL checkpointer, checking the segment's lease before each checkpoint write, so that a segment
    that lost its case to another run stops at its next step."""
    from langgraph.checkpoint.postgres import PostgresSaver

    class LeasedSaver(PostgresSaver):
        def put(self, *args: Any, **kwargs: Any) -> Any:
            lease.check()
            return super().put(*args, **kwargs)

        def put_writes(self, *args: Any, **kwargs: Any) -> None:
            lease.check()
            super().put_writes(*args, **kwargs)

    return LeasedSaver(connection, serde=checkpoint_serializer())


# Each step's checkpoint is stored before the next step starts, as in spike A-2. With the library's default the
# checkpoints are written behind the running graph, so the approval request row could be committed, and decided, while
# the thread held no checkpoint yet (ADR 0084).
DURABILITY: Literal["sync"] = "sync"


def open_nodes(snapshot: Any) -> tuple[str, ...]:
    """The nodes of the step a thread stands at, also when every one of them stored its writes and the step's own
    checkpoint is missing (a segment died between the two). The library's snapshot.next leaves those nodes out, so a
    thread that still has a step to take would look like one that ended (ADR 0086)."""
    return tuple(task.name for task in snapshot.tasks)


class CaseRunner:
    def __init__(
        self, database: Database, services: Callable[[], CaseServices], *, without_replan: bool = False
    ) -> None:
        self._database = database
        self._services = services
        self._without_replan = without_replan

    @contextmanager
    def _graph(self, lease: Lease | None = None) -> Iterator[Any]:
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
            if lease is None:
                saver = PostgresSaver(connection, serde=checkpoint_serializer())
                services = self._services()
            else:
                saver = leased_saver(connection, lease)
                services = bind_to_lease(self._services(), lease)
            yield compile_case_graph(services, saver, without_replan=self._without_replan)
        finally:
            connection.close()

    def start(self, state: CaseState, lease: Lease | None = None) -> dict[str, Any]:
        """Runs a new case until its approval request, a park or finalize; returns the state after the segment."""
        with self._graph(lease) as graph:
            result: dict[str, Any] = graph.invoke(state, thread_config(str(state["case_id"])), durability=DURABILITY)
        return result

    def pending(self, case_id: uuid.UUID) -> tuple[str, ...]:
        """The nodes of the step the case's thread stands at; empty when it has no checkpoint or ended."""
        with self._graph() as graph:
            snapshot = graph.get_state(thread_config(str(case_id)))
        return open_nodes(snapshot)

    def waiting_on(self, case_id: uuid.UUID) -> tuple[uuid.UUID | None, tuple[str, ...]]:
        """The approval request the case's thread waits on at its interrupt (None when it waits on none), and the
        nodes of the step it stands at."""
        with self._graph() as graph:
            snapshot = graph.get_state(thread_config(str(case_id)))
        request: uuid.UUID | None = None
        for pending in snapshot.interrupts:
            value = getattr(pending, "value", None)
            if isinstance(value, dict) and value.get("request_id"):
                request = uuid.UUID(str(value["request_id"]))
        return request, open_nodes(snapshot)

    def proceed(self, case_id: uuid.UUID, lease: Lease | None = None) -> dict[str, Any]:
        """Continues a case's thread from its last checkpoint (a segment that died with its instance)."""
        with self._graph(lease) as graph:
            result: dict[str, Any] = graph.invoke(None, thread_config(str(case_id)), durability=DURABILITY)
        return result

    def resume(self, case_id: uuid.UUID, request_id: uuid.UUID, lease: Lease | None = None) -> dict[str, Any]:
        """Resumes a case after gate's decision; the resume value carries the request id only."""
        with self._graph(lease) as graph:
            result: dict[str, Any] = graph.invoke(
                Command(resume={"request_id": str(request_id)}), thread_config(str(case_id)), durability=DURABILITY
            )
        return result


def segment_status(result: dict[str, Any]) -> str:
    """The status a segment ended in: waiting_approval at an interrupt, or the state's own status."""
    if result.get("__interrupt__"):
        return CaseStatus.WAITING_APPROVAL.value
    status = result.get("status")
    return status.value if isinstance(status, CaseStatus) else str(status or "open")
