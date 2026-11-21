"""Test doubles for spike A-2. Nothing here is evidence of how PostgreSQL behaves.

FakeSeamStore keeps the seam tables in dictionaries under one lock and gives
every written row a new version number, as PostgreSQL gives a row a new xmin.
FakeProbe reads them like pg_store.PgProbe reads the database.

KillAt emulates a kill inside one test process. At its crash point it copies
what the in-memory checkpointer has stored, which with durability "sync" is what
a database would hold at that moment, and stops the run. World.restore then puts
that copy back in place, so every desk on the checkpointer sees what a restarted
process would read from the database. InProcessLauncher runs the worker's own
commands this way in place of runner.SubprocessLauncher.
"""

from __future__ import annotations

import copy
import itertools
import json
import signal
import threading
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import worker
from gates import RowVersions
from langgraph.checkpoint.memory import InMemorySaver
from pg_store import CaseCounts
from runner import WorkerRun
from seam import (
    APPROVE,
    CaseFacts,
    CrashHook,
    CrashPoint,
    Desk,
    GateResult,
    ListTracer,
    NoCrash,
    OutboxRow,
    Outcome,
    RequestRow,
    build_desk,
)

Row = dict[str, Any]
TEST_SCHEMA = "a2_spike_000000000000"


class FakeSeamStore:
    """Test double of pg_store.PgSeamStore with the same guarded gate transaction."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._versions = itertools.count(1)
        self.cases: dict[str, Row] = {}
        self.requests: dict[str, Row] = {}
        self.decisions: dict[str, Row] = {}  # by request id
        self.payments: dict[str, Row] = {}  # by invoice reference
        self.outbox: dict[str, Row] = {}

    def _write(self, table: dict[str, Row], row_id: str, row: Row) -> None:
        table[row_id] = {**row, "version": next(self._versions)}

    def create_case(self, invoice_ref: str, amount_cents: int) -> str:
        case_id = str(uuid.uuid4())
        with self._lock:
            row = {"invoice_ref": invoice_ref, "amount_cents": amount_cents, "plan_version": 1, "status": "open"}
            self._write(self.cases, case_id, row)
        return case_id

    def load_case(self, case_id: str) -> CaseFacts:
        row = self.cases[case_id]
        return CaseFacts(case_id, row["invoice_ref"], row["amount_cents"], row["plan_version"])

    def insert_request_if_absent(self, case_id: str, plan_version: int, packet_hash: str) -> RequestRow:
        with self._lock:
            if not self._request_ids(case_id, plan_version):
                row = {"case_id": case_id, "plan_version": plan_version, "packet_hash": packet_hash}
                self._write(self.requests, str(uuid.uuid4()), {**row, "status": "pending"})
            return self._request_row(self._request_ids(case_id, plan_version)[0])

    def _request_ids(self, case_id: str, plan_version: int) -> list[str]:
        return [
            request_id
            for request_id, row in self.requests.items()
            if row["case_id"] == case_id and row["plan_version"] == plan_version
        ]

    def _request_row(self, request_id: str) -> RequestRow:
        row = self.requests[request_id]
        return RequestRow(request_id, row["case_id"], row["plan_version"], row["packet_hash"], row["status"])

    def request_for_case(self, case_id: str) -> RequestRow:
        (request_id,) = self._request_ids(case_id, self.cases[case_id]["plan_version"])
        return self._request_row(request_id)

    def read_outcome(self, request_id: str) -> Outcome | None:
        decision = self.decisions.get(request_id)
        if decision is None:
            return None
        payment = next((row for row in self.payments.values() if row["request_id"] == request_id), None)
        return Outcome(decision["decision_id"], decision["outcome"], None if payment is None else payment["payment_id"])

    def finalize_case(self, case_id: str, outcome: Outcome) -> int:
        with self._lock:
            row = self.cases[case_id]
            if row["status"] != "open":
                return 0
            self._write(self.cases, case_id, {**row, "status": "finalized", "outcome": outcome.outcome})
            return 1

    def decide(self, request_id: str, packet_hash: str, outcome: str) -> GateResult:
        with self._lock:
            request = self.requests.get(request_id)
            if request is None:
                return GateResult("refused", "unknown_request")
            if request["packet_hash"] != packet_hash:
                return GateResult("refused", "packet_hash_mismatch")
            if request["status"] != "pending":
                return GateResult("refused", "not_pending")
            case = self.cases[request["case_id"]]
            self._write(self.requests, request_id, {**request, "status": "decided"})
            decision_id = str(uuid.uuid4())
            self._write(self.decisions, request_id, {"decision_id": decision_id, "outcome": outcome})
            payment_id = None
            if outcome == APPROVE:
                payment_id = str(uuid.uuid4())
                payment = {"payment_id": payment_id, "request_id": request_id, "amount_cents": case["amount_cents"]}
                self._write(self.payments, case["invoice_ref"], payment)
            self._write(self.outbox, str(uuid.uuid4()), {"request_id": request_id, "delivered": False})
            return GateResult("decided", None, decision_id, payment_id)

    def undelivered_resumes(self, case_id: str) -> list[OutboxRow]:
        return [
            OutboxRow(outbox_id, row["request_id"], case_id)
            for outbox_id, row in self.outbox.items()
            if not row["delivered"] and self.requests[row["request_id"]]["case_id"] == case_id
        ]

    def mark_delivered(self, outbox_id: str) -> int:
        with self._lock:
            row = self.outbox[outbox_id]
            if row["delivered"]:
                return 0
            self._write(self.outbox, outbox_id, {**row, "delivered": True})
            return 1

    def row_versions(self) -> RowVersions:
        """Every row with its version, by table, like pg_store.PgProbe.seam_row_versions."""
        tables = {
            "spike_case": self.cases,
            "approval_request": self.requests,
            "decision": self.decisions,
            "payment": self.payments,
            "resume_outbox": self.outbox,
        }
        return {
            name: {row_id: json.dumps(row, sort_keys=True) for row_id, row in table.items()}
            for name, table in tables.items()
        }

    def request_count(self, case_id: str) -> int:
        return len(self._request_ids(case_id, self.cases[case_id]["plan_version"]))

    def decision_count(self, case_id: str) -> int:
        return sum(1 for request_id in self.decisions if self.requests[request_id]["case_id"] == case_id)

    def payment_count(self, case_id: str) -> int:
        return 1 if self.cases[case_id]["invoice_ref"] in self.payments else 0

    def finalized(self, case_id: str) -> bool:
        return bool(self.cases[case_id]["status"] == "finalized")


class SimulatedKill(BaseException):
    """Stands for SIGKILL inside a test: it ends the run; the test restores the copy that KillAt kept."""


@dataclass
class KillAt:
    """A crash hook that, at its point, keeps a copy of the stored checkpoints and stops the run."""

    point: CrashPoint
    saver: InMemorySaver
    stored: InMemorySaver | None = None

    def reached(self, point: CrashPoint) -> None:
        if point != self.point or self.stored is not None:
            return
        self.stored = copy_saver(self.saver)
        raise SimulatedKill(point.value)


def copy_saver(saver: InMemorySaver) -> InMemorySaver:
    """A copy of what the checkpointer has stored: its checkpoint, pending-write and blob mappings."""
    copied = InMemorySaver()
    copied.storage.update(copy.deepcopy(dict(saver.storage)))
    copied.writes.update(copy.deepcopy(dict(saver.writes)))
    copied.blobs.update(copy.deepcopy(dict(saver.blobs)))
    return copied


@dataclass
class World:
    """The fake store, the tracer of the test's own desk, and the checkpointer that every desk shares."""

    store: FakeSeamStore = field(default_factory=FakeSeamStore)
    tracer: ListTracer = field(default_factory=ListTracer)
    saver: InMemorySaver = field(default_factory=InMemorySaver)

    def desk(self, crash: CrashHook | None = None) -> Desk:
        return build_desk(self.store, self.tracer, crash or NoCrash(), self.saver)

    def kill_at(self, point: CrashPoint) -> KillAt:
        return KillAt(point, self.saver)

    def restore(self, kill: KillAt) -> None:
        """Undo whatever the killed run stored after its crash point: the checkpointer holds the copy again."""
        if kill.stored is None:
            raise AssertionError(f"the run never reached {kill.point.value}")
        for name in ("storage", "writes", "blobs"):
            mapping = getattr(self.saver, name)
            mapping.clear()
            mapping.update(getattr(kill.stored, name))

    def restart(self, kill: KillAt) -> Desk:
        """A new process after the kill: a desk on what the checkpointer had stored when the kill came."""
        self.restore(kill)
        return self.desk()


@dataclass
class FakeProbe:
    """Test double of pg_store.PgProbe: the same reads on the fake store and the in-memory checkpointer."""

    world: World

    def database_facts(self) -> dict[str, Any]:
        return {"server_version": "test double"}

    def case_counts(self, case_id: str) -> CaseCounts:
        store = self.world.store
        outbox = [row for row in store.outbox.values() if store.requests[row["request_id"]]["case_id"] == case_id]
        return CaseCounts(
            store.request_count(case_id),
            store.decision_count(case_id),
            store.payment_count(case_id),
            len(outbox),
            sum(1 for row in outbox if row["delivered"]),
            store.finalized(case_id),
        )

    def cases_without_exactly_one_request(self) -> int:
        store = self.world.store
        return sum(1 for case_id in store.cases if store.request_count(case_id) != 1)

    def request_row_digest(self, request_id: str) -> str | None:
        row = self.world.store.requests.get(request_id)
        return None if row is None else json.dumps(row, sort_keys=True)

    def seam_row_versions(self) -> RowVersions:
        return self.world.store.row_versions()

    def checkpoint_row_versions(self, thread_id: str) -> RowVersions:
        """The stored checkpoint rows of one thread, named like pg_store.CHECKPOINT_ROW_NAMES names them."""
        saver = self.world.saver
        checkpoints = {
            f"checkpoint={namespace}/{checkpoint_id}": repr(stored)
            for namespace, by_id in saver.storage.get(thread_id, {}).items()
            for checkpoint_id, stored in by_id.items()
        }
        blobs = {
            f"channel={channel} version={version}": repr(stored)
            for (thread, _namespace, channel, version), stored in saver.blobs.items()
            if thread == thread_id
        }
        writes = {
            f"task={task} idx={index} channel={stored[1]} checkpoint={namespace}/{checkpoint_id}": repr(stored)
            for (thread, namespace, checkpoint_id), by_task in saver.writes.items()
            if thread == thread_id
            for (task, index), stored in by_task.items()
        }
        return {"checkpoints": checkpoints, "checkpoint_blobs": blobs, "checkpoint_writes": writes}

    def checkpoint_table_rows(self) -> dict[str, int]:
        """The stored checkpoints, blobs and pending writes of every thread, counted like PgProbe counts rows."""
        saver = self.world.saver
        return {
            "checkpoints": sum(
                len(by_id) for by_namespace in saver.storage.values() for by_id in by_namespace.values()
            ),
            "checkpoint_blobs": len(saver.blobs),
            "checkpoint_writes": sum(len(by_task) for by_task in saver.writes.values()),
        }


@dataclass
class InProcessLauncher:
    """Test double of runner.SubprocessLauncher: runs worker.run_command in this process.

    At the crash point it ends the run as KillAt does, restores the checkpointer
    to what it had stored then, and returns the run of a worker that SIGKILL
    ended at that point.
    """

    world: World
    pids: Iterator[int] = field(default_factory=lambda: itertools.count(1000))

    def __call__(self, command: str, options: Sequence[str], crash_at: CrashPoint | None) -> WorkerRun:
        kill = None if crash_at is None else self.world.kill_at(crash_at)
        crash_options = [] if crash_at is None else ["--crash-at", crash_at.value]
        args = worker.parse_args(["--schema", TEST_SCHEMA, *crash_options, command, *options])
        tracer = ListTracer()
        hook: CrashHook = NoCrash() if kill is None else kill
        desk = build_desk(self.world.store, tracer, hook, self.world.saver)
        killed_at: str | None = None
        try:
            outcome = [{"event": "result", "command": command, **worker.run_command(args, desk, hook)}]
        except SimulatedKill:
            if kill is None:
                raise
            self.world.restore(kill)
            killed_at = kill.point.value
            outcome = [{"event": "crash_point", "point": killed_at}]
        nodes: list[dict[str, Any]] = [{"event": "node", **entry.as_dict()} for entry in tracer.entries]
        exit_code = 0 if killed_at is None else -signal.SIGKILL
        return WorkerRun(command, next(self.pids), exit_code, killed_at, nodes + outcome, "")
