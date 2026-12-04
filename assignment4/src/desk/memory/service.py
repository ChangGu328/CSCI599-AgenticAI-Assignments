"""The memory service of desk (M8): recall for the memory_recall node and the proposed change for the approval
request, over desk's database as desk_rw.

recall writes one tool_call trace event per call (tool memory_recall) with the keys, the recalled ids and their
tables and sources, and the precedents left out with their reasons. When the database fails, nothing is
recalled, the trace event says why and the case goes on without memory (owner priority 4); when the trace cannot
be written, the error propagates and the case is parked with that reason, as for every tool call whose trace
cannot be written.
"""

from __future__ import annotations

import copy
import datetime
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from servicekit.pg import Database
from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..planning.fact_refs import PlanningPrecedent
from ..state import CaseState
from ..store import Lease
from .proposals import ConversionSource, MemoryProposer
from .recall import NODE, TOOL, Embedder, MemoryReader, RecalledFact, RecallResult, recall_for
from .vocabulary import parse_conversion

RULE_UNDECIDED = "a memory row without the approving decision of its own transaction is never recalled"


def conversions_by_key(facts: list[RecalledFact]) -> dict[tuple[str, str, str], tuple[int, uuid.UUID]]:
    found: dict[tuple[str, str, str], tuple[int, uuid.UUID]] = {}
    for fact in facts:
        key = parse_conversion(fact.attribute)
        found.setdefault((key.family, key.from_uom, key.to_uom), (fact.value_integer, fact.fact_id))
    return found


def write_recall_event(trace: TraceWriter, state: CaseState, result: RecallResult) -> None:
    trace.write(
        "tool_call",
        run_id=state.get("run_id"),
        case_id=state.get("case_id"),
        node=NODE,
        tool=TOOL,
        allowed=True,
        arguments=result.trace_arguments(),
        result=result.trace_result(),
    )


class PostgresMemory:
    """MemoryRecall of desk.ports over PostgreSQL, with the proposer of the approval packet's memory change."""

    label = "desk.memory (PostgreSQL)"

    def __init__(
        self,
        database: Database,
        trace: TraceWriter,
        *,
        embedder: Embedder | None = None,
        conversions: ConversionSource | None = None,
        on_vendor_reply: Callable[[CaseState, Any, Any], None] | None = None,
    ) -> None:
        # The hook of the vendor contact (M7): what memory keeps of a completed reply, or None without one.
        self.on_vendor_reply = on_vendor_reply
        self._database = database
        self._trace = trace
        self._embedder = embedder
        self._lease: Lease | None = None
        self.proposer = MemoryProposer(conversions, embedder)

    def recall(self, state: CaseState) -> list[uuid.UUID]:
        try:
            with self._database.connect(autocommit=True) as connection:
                result = recall_for(MemoryReader(connection), state, self._embedder)
        except Exception as error:  # the case goes on without memory; the trace says why
            facts = state.get("facts")
            result = RecallResult(
                vendor_id=state.get("vendor_id"),
                invoice_date=None if facts is None else facts.invoice_date,
                degraded=f"memory is unavailable: {type(error).__name__}",
            )
        write_recall_event(self._trace, state, result)
        if result.untrusted:
            self._trace.write(
                "guardrail",
                run_id=state.get("run_id"),
                case_id=state.get("case_id"),
                node=NODE,
                layer=GuardrailLayer.MEMORY_WRITES.value,
                action=GuardrailAction.BLOCKED.value,
                rule=RULE_UNDECIDED,
                field="memory_refs",
                detail=", ".join(str(value) for value in result.untrusted),
            )
        return result.ids

    def bound(self, lease: Lease) -> PostgresMemory:
        """The same service writing on the segment's lease, so only the run that holds the case proposes."""
        bound = copy.copy(self)
        bound._lease = lease
        return bound

    def propose(self, state: CaseState) -> str | None:
        writing = self._lease.transaction() if self._lease is not None else self._database.transaction()
        with writing as connection:
            return self.proposer.write(connection, state)

    def remembered_conversions(
        self, ids: list[uuid.UUID], on: datetime.date | None = None
    ) -> dict[tuple[str, str, str], tuple[int, uuid.UUID]]:
        """The current trusted unit conversions of the recalled facts' keys that hold on the case date."""
        with self._database.connect(autocommit=True) as connection:
            facts = MemoryReader(connection).facts_by_id(ids)
        return conversions_by_key([fact for fact in facts if on is None or fact.valid_from <= on])

    def planning_precedents(self, ids: list[uuid.UUID], on: datetime.date) -> list[PlanningPrecedent]:
        """The precedents among the recalled ids whose cited clause still governs on the invoice date, in the order
        recall ranked them, as the planner's typed references."""
        with self._database.connect(autocommit=True) as connection:
            return MemoryReader(connection).planning_precedents(ids, on)


ABLATION_VARIABLE = "A4_MEMORY_ABLATION"


class LazyPinnedEmbedder:
    """The one pinned embedder of the process, loaded on first use: recall ranks with it, and the section search of the
    retrieval loop (M5) takes it from load. A load that fails raises, and the next use tries again: recall then ranks
    by age, the search by full text, and the service stays up (owner priority 4)."""

    def __init__(self) -> None:
        self._loaded: Embedder | None = None
        # Segments run in threads of one process: one load, not one per thread.
        self._lock = threading.Lock()
        self.label = "pinned embedder (not loaded yet)"
        self.dimension = 384

    def load(self) -> Embedder:
        with self._lock:
            if self._loaded is None:
                from ..embedding import load_pinned_embedder

                self._loaded = load_pinned_embedder()
                self.label = self._loaded.label
                self.dimension = self._loaded.dimension
            return self._loaded

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self.load().embed(texts)


def memory_ablated(env: Mapping[str, str]) -> bool:
    """Test-only wiring of the memory ablation (T-MEM-02): recall nothing and propose nothing."""
    return env.get(ABLATION_VARIABLE, "").strip() == "1"
