"""The approval seam of plan Section 5, as ADR 0017 item 2 refines it, built for spike A-2.

desk runs one LangGraph graph per case on a checkpointer:

    draft_packet -> record_request -> await_decision -> read_decision -> finalize_case
                                           ^                  |
                                           +-- no decision ---+

- draft_packet is the deterministic stand-in for the model. The spike calls no
  model; each entry of this node counts as one model call.
- record_request writes the approval request row insert-if-absent under the key
  (case, plan version), in its own node before the interrupt node.
- await_decision calls interrupt() with the request id and the packet hash only.
  LangGraph runs an interrupted node again from its first line on resume. This
  node writes nothing, so running it again changes no request row.
- read_decision reads the decision row by the request id held in the state, and
  the graph routes on that row, never on the resume value: without a decision
  row the graph routes back to await_decision, which interrupts again with the
  same request id and packet hash. LangGraph runs that entry as a new task, so
  the new pending interrupt can carry a new interrupt id; the runner records
  whether it does.
- finalize_case records the outcome on the case; run again, it updates nothing.

gate decides in one transaction (SeamStore.decide). Its relay resumes the case
with Command(resume=<request id>) and only then marks the outbox row delivered,
so a resume is delivered at least once (deliver_resumes).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal, Protocol, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

# Each step's checkpoint is stored before the next step starts, so a kill loses
# at most the step that was running.
DURABILITY: Literal["sync"] = "sync"

NODE_DRAFT = "draft_packet"
NODE_RECORD = "record_request"
NODE_AWAIT = "await_decision"
NODE_READ = "read_decision"
NODE_FINALIZE = "finalize_case"
# The node that stands in for the model: each of its entries is one model call.
MODEL_STAND_IN_NODE = NODE_DRAFT

APPROVE = "approve"
REJECT = "reject"


class SeamError(RuntimeError):
    """A state that the seam refuses to continue from."""


class Phase(StrEnum):
    """Why the case graph runs. Every traced node entry carries the phase of its run."""

    START = "start"  # desk starts the case
    RECOVER = "recover"  # desk continues a run that a kill stopped
    RESUME = "resume"  # the relay delivers the resume of an outbox row
    REDELIVERY = "redelivery"  # the same resume again, after the case was finalized
    FORGED = "forged"  # a resume that no decision row backs


class CrashPoint(StrEnum):
    """Where a worker stops for the runner to kill it: the step boundaries of plan Section 13, row A-2."""

    BEFORE_REQUEST_ROW = "desk.before_request_row"
    AFTER_REQUEST_ROW = "desk.after_request_row"
    AFTER_GATE_COMMIT = "gate.after_commit"
    BEFORE_RESUME_DELIVERY = "relay.before_resume_delivery"
    DURING_RESUME = "desk.during_resume"


class CaseState(TypedDict, total=False):
    """The graph state of one case: identifiers, facts and routing flags. Outcomes stay in the database."""

    case_id: str
    invoice_ref: str
    amount_cents: int
    plan_version: int
    packet_hash: str
    request_id: str
    resume_value: Any
    decided: bool
    finalized: bool


@dataclass(frozen=True)
class CaseFacts:
    """The invoice facts that start a case."""

    case_id: str
    invoice_ref: str
    amount_cents: int
    plan_version: int

    def as_state(self) -> CaseState:
        return {
            "case_id": self.case_id,
            "invoice_ref": self.invoice_ref,
            "amount_cents": self.amount_cents,
            "plan_version": self.plan_version,
        }


@dataclass(frozen=True)
class RequestRow:
    request_id: str
    case_id: str
    plan_version: int
    packet_hash: str
    status: str


@dataclass(frozen=True)
class Outcome:
    """A decision row and the payment it made, if any."""

    decision_id: str
    outcome: str
    payment_id: str | None


@dataclass(frozen=True)
class GateResult:
    """What the gate transaction did with one submission."""

    status: Literal["decided", "refused"]
    reason: str | None = None
    decision_id: str | None = None
    payment_id: str | None = None


@dataclass(frozen=True)
class OutboxRow:
    outbox_id: str
    request_id: str
    case_id: str


class SeamStore(Protocol):
    """The system of record of the seam. Each method commits before it returns."""

    def load_case(self, case_id: str) -> CaseFacts: ...

    def insert_request_if_absent(self, case_id: str, plan_version: int, packet_hash: str) -> RequestRow:
        """Insert the pending request unless the case and plan version have one; return the stored row."""
        ...

    def read_outcome(self, request_id: str) -> Outcome | None: ...

    def finalize_case(self, case_id: str, outcome: Outcome) -> int:
        """Record the outcome on an open case; return the number of rows updated (0 when already final)."""
        ...

    def decide(self, request_id: str, packet_hash: str, outcome: str) -> GateResult:
        """gate, in one transaction: pending to decided (refused unless pending), decision, payment, outbox."""
        ...

    def undelivered_resumes(self, case_id: str) -> list[OutboxRow]: ...

    def mark_delivered(self, outbox_id: str) -> int: ...


class Tracer(Protocol):
    """Records node entries; the caller sets the phase before it runs the graph."""

    phase: Phase

    def node_entered(self, node: str, case_id: str) -> None: ...


class CrashHook(Protocol):
    def reached(self, point: CrashPoint) -> None: ...


class NoCrash:
    """The crash hook of every run that injects no crash."""

    def reached(self, point: CrashPoint) -> None:
        return None


@dataclass(frozen=True)
class NodeEntry:
    node: str
    case_id: str
    phase: Phase
    pid: int

    def as_dict(self) -> dict[str, str | int]:
        return {"node": self.node, "case_id": self.case_id, "phase": self.phase.value, "pid": self.pid}


@dataclass
class ListTracer:
    """Keeps node entries in memory, for runs inside one process."""

    phase: Phase = Phase.START
    entries: list[NodeEntry] = field(default_factory=list)

    def node_entered(self, node: str, case_id: str) -> None:
        self.entries.append(NodeEntry(node, case_id, self.phase, os.getpid()))


def packet_hash(state: CaseState) -> str:
    """SHA-256 of the approval packet, the facts the controller approves; the request row holds it."""
    packet = {
        "case_id": state["case_id"],
        "invoice_ref": state["invoice_ref"],
        "amount_cents": state["amount_cents"],
        "plan_version": state["plan_version"],
    }
    canonical = json.dumps(packet, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def interrupt_payload(request: RequestRow) -> dict[str, str]:
    """The whole interrupt payload: the request id and the packet hash, nothing else (ADR 0017, item 2b)."""
    return {"request_id": request.request_id, "packet_hash": request.packet_hash}


CaseGraph = CompiledStateGraph[CaseState, None, CaseState, CaseState]


def build_case_graph(
    store: SeamStore, tracer: Tracer, crash: CrashHook, checkpointer: BaseCheckpointSaver[Any]
) -> CaseGraph:
    def draft_packet(state: CaseState) -> CaseState:
        tracer.node_entered(NODE_DRAFT, state["case_id"])
        return {"packet_hash": packet_hash(state)}

    def record_request(state: CaseState) -> CaseState:
        tracer.node_entered(NODE_RECORD, state["case_id"])
        crash.reached(CrashPoint.BEFORE_REQUEST_ROW)
        row = store.insert_request_if_absent(state["case_id"], state["plan_version"], state["packet_hash"])
        if row.packet_hash != state["packet_hash"]:
            raise SeamError(f"request {row.request_id} holds another packet for plan version {row.plan_version}")
        crash.reached(CrashPoint.AFTER_REQUEST_ROW)
        return {"request_id": row.request_id}

    def await_decision(state: CaseState) -> CaseState:
        tracer.node_entered(NODE_AWAIT, state["case_id"])
        resume_value = interrupt({"request_id": state["request_id"], "packet_hash": state["packet_hash"]})
        crash.reached(CrashPoint.DURING_RESUME)
        return {"resume_value": resume_value}

    def read_decision(state: CaseState) -> CaseState:
        tracer.node_entered(NODE_READ, state["case_id"])
        return {"decided": store.read_outcome(state["request_id"]) is not None}

    def finalize_case(state: CaseState) -> CaseState:
        tracer.node_entered(NODE_FINALIZE, state["case_id"])
        outcome = store.read_outcome(state["request_id"])
        if outcome is None:
            raise SeamError(f"case {state['case_id']} reached {NODE_FINALIZE} without a decision row")
        store.finalize_case(state["case_id"], outcome)
        return {"finalized": True}

    builder = StateGraph(CaseState)
    builder.add_node(NODE_DRAFT, draft_packet)
    builder.add_node(NODE_RECORD, record_request)
    builder.add_node(NODE_AWAIT, await_decision)
    builder.add_node(NODE_READ, read_decision)
    builder.add_node(NODE_FINALIZE, finalize_case)
    builder.add_edge(START, NODE_DRAFT)
    builder.add_edge(NODE_DRAFT, NODE_RECORD)
    builder.add_edge(NODE_RECORD, NODE_AWAIT)
    builder.add_edge(NODE_AWAIT, NODE_READ)
    builder.add_conditional_edges(NODE_READ, route_after_read, [NODE_FINALIZE, NODE_AWAIT])
    builder.add_edge(NODE_FINALIZE, END)
    return builder.compile(checkpointer=checkpointer)


def route_after_read(state: CaseState) -> str:
    """Route on the decision row that read_decision found, never on the resume value."""
    return NODE_FINALIZE if state.get("decided") else NODE_AWAIT


def thread_config(case_id: str, checkpoint_id: str | None = None) -> RunnableConfig:
    """The config of the case's thread; with a checkpoint id, a run starts from that checkpoint, not the latest."""
    configurable: dict[str, Any] = {"thread_id": case_id}
    if checkpoint_id is not None:
        configurable["checkpoint_id"] = checkpoint_id
    return {"configurable": configurable}


@dataclass
class Desk:
    """The desk side of the seam: starts, continues, resumes and inspects the run of a case."""

    graph: CaseGraph
    store: SeamStore
    tracer: Tracer

    def start(self, case_id: str) -> None:
        self.tracer.phase = Phase.START
        facts = self.store.load_case(case_id)
        self.graph.invoke(facts.as_state(), thread_config(case_id), durability=DURABILITY)

    def recover(self, case_id: str) -> str:
        """The restart path: continue a run that a kill stopped. Returns what it found or did."""
        snapshot = self.graph.get_state(thread_config(case_id))
        if snapshot.interrupts:
            return "pending"
        if not snapshot.next:
            return "idle"
        self.tracer.phase = Phase.RECOVER
        self.graph.invoke(None, thread_config(case_id), durability=DURABILITY)
        return "continued"

    def resume(
        self, case_id: str, resume_value: object, phase: Phase = Phase.RESUME, checkpoint_id: str | None = None
    ) -> None:
        """Send Command(resume=resume_value) to the thread's latest checkpoint, or to checkpoint_id when given."""
        self.tracer.phase = phase
        self.graph.invoke(Command(resume=resume_value), thread_config(case_id, checkpoint_id), durability=DURABILITY)

    def checkpoint_ids(self, case_id: str) -> list[str]:
        """The ids of the thread's checkpoints, the latest first: the one a run loads when its config names no id."""
        history = self.graph.get_state_history(thread_config(case_id))
        return [str(snapshot.config["configurable"]["checkpoint_id"]) for snapshot in history]

    def pending_interrupts(self, case_id: str) -> list[dict[str, Any]]:
        snapshot = self.graph.get_state(thread_config(case_id))
        return [{"id": item.id, "value": item.value} for item in snapshot.interrupts]

    def next_nodes(self, case_id: str) -> list[str]:
        return list(self.graph.get_state(thread_config(case_id)).next)


def build_desk(store: SeamStore, tracer: Tracer, crash: CrashHook, checkpointer: BaseCheckpointSaver[Any]) -> Desk:
    return Desk(build_case_graph(store, tracer, crash, checkpointer), store, tracer)


def submit_decision(
    store: SeamStore, crash: CrashHook, request_id: str, packet_hash: str, outcome: str = APPROVE
) -> GateResult:
    """gate: one controller submission, decided in one transaction."""
    result = store.decide(request_id, packet_hash, outcome)
    if result.status == "decided":
        crash.reached(CrashPoint.AFTER_GATE_COMMIT)
    return result


def deliver_resumes(store: SeamStore, desk: Desk, crash: CrashHook, case_id: str) -> list[OutboxRow]:
    """gate's outbox relay: resume the case for each undelivered row, then mark that row delivered.

    In the application the relay calls desk over an authenticated edge; here it
    calls desk in the same process, because the edge is spike A-8's subject.
    """
    delivered: list[OutboxRow] = []
    for row in store.undelivered_resumes(case_id):
        crash.reached(CrashPoint.BEFORE_RESUME_DELIVERY)
        desk.resume(row.case_id, row.request_id)
        store.mark_delivered(row.outbox_id)
        delivered.append(row)
    return delivered


@dataclass(frozen=True)
class TimedSubmission:
    result: GateResult
    started_ns: int
    finished_ns: int


def submit_together(
    stores: tuple[SeamStore, SeamStore], request_id: str, packet_hash: str, timeout_s: float = 60.0
) -> tuple[TimedSubmission, TimedSubmission]:
    """Two submissions of the same approval, each on its own store, released together by a barrier."""
    barrier = threading.Barrier(2, timeout=timeout_s)

    def submit(store: SeamStore) -> TimedSubmission:
        barrier.wait()
        started = time.monotonic_ns()
        result = store.decide(request_id, packet_hash, APPROVE)
        return TimedSubmission(result, started, time.monotonic_ns())

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(submit, stores[0])
        second = pool.submit(submit, stores[1])
        return first.result(timeout=timeout_s), second.result(timeout=timeout_s)


def overlapped(first: TimedSubmission, second: TimedSubmission) -> bool:
    """Whether the two submissions were in flight at the same time."""
    return max(first.started_ns, second.started_ns) < min(first.finished_ns, second.finished_ns)
