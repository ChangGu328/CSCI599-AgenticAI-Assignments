"""The memory service of desk (M8): recall for the memory_recall node and the proposed change for the approval
request, over desk's database as desk_rw.

recall writes one tool_call trace event per call (tool memory_recall) with the keys, the recalled ids and their
tables and sources, and the precedents left out with their reasons. When the database fails, nothing is
recalled, the trace event says why and the case goes on without memory (owner priority 4); when the trace cannot
be written, the error propagates and the case is parked with that reason, as for every tool call whose trace
cannot be written.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from servicekit.memory_change import memory_change_digest
from servicekit.pg import Database
from servicekit.trace import TraceWriter

from ..state import CaseState
from .proposals import ConversionSource, MemoryProposer
from .recall import NODE, TOOL, Embedder, MemoryReader, RecalledFact, RecallResult, recall_for
from .vocabulary import parse_conversion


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
    ) -> None:
        self._database = database
        self._trace = trace
        self._embedder = embedder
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
        return result.ids

    def propose(self, state: CaseState) -> str:
        with self._database.transaction() as connection:
            return self.proposer.write(connection, state)

    def remembered_conversions(self, ids: list[uuid.UUID]) -> dict[tuple[str, str, str], tuple[int, uuid.UUID]]:
        """The current trusted unit conversions among the given recalled ids, keyed by family and unit pair."""
        with self._database.connect(autocommit=True) as connection:
            return conversions_by_key(MemoryReader(connection).facts_by_id(ids))


class MemoryOnConnection:
    """The same service on one open connection; for tests and tools that already hold a transaction."""

    def __init__(
        self,
        connection: Any,
        trace: TraceWriter,
        *,
        embedder: Embedder | None = None,
        conversions: ConversionSource | None = None,
    ) -> None:
        self._connection = connection
        self._trace = trace
        self._embedder = embedder
        self.proposer = MemoryProposer(conversions, embedder)

    def recall(self, state: CaseState) -> list[uuid.UUID]:
        result = recall_for(MemoryReader(self._connection), state, self._embedder)
        write_recall_event(self._trace, state, result)
        return result.ids

    def propose(self, state: CaseState) -> str:
        return self.proposer.write(self._connection, state)


EMPTY_CHANGE_DIGEST = memory_change_digest([])
ABLATION_VARIABLE = "A4_MEMORY_ABLATION"


class LazyPinnedEmbedder:
    """The pinned embedder, loaded on first use; a load that fails is remembered and raised again, so recall
    ranks by age instead and the service stays up (owner priority 4)."""

    def __init__(self) -> None:
        self._loaded: Embedder | None = None
        self._failure: Exception | None = None
        self.label = "pinned embedder (not loaded yet)"
        self.dimension = 384

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._loaded is None:
            if self._failure is not None:
                raise self._failure
            from ..embedding import EmbeddingUnavailableError, load_pinned_embedder

            try:
                self._loaded = load_pinned_embedder()
            except EmbeddingUnavailableError as error:
                self._failure = error
                raise
            self.label = self._loaded.label
            self.dimension = self._loaded.dimension
        return self._loaded.embed(texts)


def memory_ablated(env: Mapping[str, str]) -> bool:
    """Test-only wiring of the memory ablation (T-MEM-02): recall nothing and propose nothing."""
    return env.get(ABLATION_VARIABLE, "").strip() == "1"
