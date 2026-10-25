"""Top-k vector retrieval over the persisted PEP index.

The query is embedded with the same model that built the index (checked against
the collection metadata), then Chroma ranks chunks by cosine distance. An
optional metadata filter restricts results to named PEP numbers. Results are
plain dataclasses with timings; trace events are added by the graph (M4).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.embeddings import Embeddings

from src.rag.parameters import TOP_K
from src.rag.store import IndexUnavailable, open_collection

_PEP_REFERENCE = re.compile(r"\bpep[\s\-_]*0*(\d{1,4})\b", re.IGNORECASE)
MAX_QUERY_CHARS = 4000


class IndexMismatch(RuntimeError):
    """The query embedder does not match the model or size the index was built with."""


@dataclass(frozen=True)
class RetrievedChunk:
    rank: int
    chunk_id: str
    pep_number: int
    title: str
    section_path: str
    url: str
    text: str
    distance: float

    @property
    def similarity(self) -> float:
        """Cosine similarity (1 - cosine distance)."""
        return 1.0 - self.distance


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    k: int
    pep_filter: tuple[int, ...]
    chunks: tuple[RetrievedChunk, ...]
    embedding_model: str
    timings_ms: dict[str, float] = field(default_factory=dict)

    @property
    def chunk_ids(self) -> list[str]:
        return [chunk.chunk_id for chunk in self.chunks]


def pep_numbers_in(text: str) -> tuple[int, ...]:
    """PEP numbers named in free text ("PEP 8", "pep-0572"), in order, deduplicated."""
    seen: dict[int, None] = {}
    for match in _PEP_REFERENCE.finditer(text):
        seen.setdefault(int(match.group(1)), None)
    return tuple(seen)


def _where(pep_numbers: Sequence[int]) -> dict[str, Any] | None:
    numbers = sorted({int(n) for n in pep_numbers})
    if not numbers:
        return None
    if len(numbers) == 1:
        return {"pep": numbers[0]}
    return {"pep": {"$in": numbers}}


class Retriever:
    def __init__(self, collection: Any, embedder: Embeddings, k: int = TOP_K) -> None:
        metadata = dict(collection.metadata or {})
        index_model = metadata.get("embedding_model")
        query_model = getattr(embedder, "model", None)
        if index_model is None or query_model != index_model:
            raise IndexMismatch(
                f"Query embedding model {query_model!r} differs from the index model "
                f"{index_model!r}."
            )
        if k <= 0:
            raise ValueError("k must be positive.")
        self.collection = collection
        self.embedder = embedder
        self.k = k
        self.embedding_model = str(index_model)
        self.dimension = int(metadata.get("embedding_dimension", 0) or 0)

    def _check_query(self, query: str) -> str:
        text = query.strip()
        if not text:
            raise ValueError("The query is empty.")
        return text[:MAX_QUERY_CHARS]

    def _search(
        self, query: str, vector: list[float], k: int, pep_numbers: Sequence[int]
    ) -> tuple[tuple[RetrievedChunk, ...], float]:
        if self.dimension and len(vector) != self.dimension:
            raise IndexMismatch("The query vector size differs from the index dimension.")
        started = time.perf_counter()
        raw = self.collection.query(
            query_embeddings=[vector],
            n_results=k,
            where=_where(pep_numbers),
            include=["documents", "metadatas", "distances"],
        )
        elapsed = (time.perf_counter() - started) * 1000
        ids = raw["ids"][0]
        documents = (raw.get("documents") or [[]])[0]
        metadatas = (raw.get("metadatas") or [[]])[0]
        distances = (raw.get("distances") or [[]])[0]
        chunks = tuple(
            RetrievedChunk(
                rank=position,
                chunk_id=str(identifier),
                pep_number=int(meta.get("pep", 0)),
                title=str(meta.get("title", "")),
                section_path=str(meta.get("section_path", "")),
                url=str(meta.get("url", "")),
                text=str(document or ""),
                distance=float(distance),
            )
            for position, (identifier, document, meta, distance) in enumerate(
                zip(ids, documents, metadatas, distances, strict=True), start=1
            )
        )
        return chunks, elapsed

    def retrieve(
        self, query: str, k: int | None = None, pep_numbers: Sequence[int] = ()
    ) -> RetrievalResult:
        text = self._check_query(query)
        size = k or self.k
        started = time.perf_counter()
        vector = self.embedder.embed_query(text)
        embedded = time.perf_counter()
        chunks, search_ms = self._search(text, vector, size, pep_numbers)
        return RetrievalResult(
            query=text,
            k=size,
            pep_filter=tuple(sorted(set(pep_numbers))),
            chunks=chunks,
            embedding_model=self.embedding_model,
            timings_ms={
                "embed": round((embedded - started) * 1000, 2),
                "search": round(search_ms, 2),
                "total": round((time.perf_counter() - started) * 1000, 2),
            },
        )

    async def aretrieve(
        self, query: str, k: int | None = None, pep_numbers: Sequence[int] = ()
    ) -> RetrievalResult:
        text = self._check_query(query)
        size = k or self.k
        started = time.perf_counter()
        vector = await self.embedder.aembed_query(text)
        embedded = time.perf_counter()
        chunks, search_ms = await asyncio.to_thread(self._search, text, vector, size, pep_numbers)
        return RetrievalResult(
            query=text,
            k=size,
            pep_filter=tuple(sorted(set(pep_numbers))),
            chunks=chunks,
            embedding_model=self.embedding_model,
            timings_ms={
                "embed": round((embedded - started) * 1000, 2),
                "search": round(search_ms, 2),
                "total": round((time.perf_counter() - started) * 1000, 2),
            },
        )


def open_retriever(persist_dir: Path, embedder: Embeddings, k: int = TOP_K) -> Retriever:
    """Open the persisted index for reading. Raises IndexUnavailable or IndexMismatch."""
    return Retriever(open_collection(persist_dir), embedder, k=k)


__all__ = [
    "IndexMismatch",
    "IndexUnavailable",
    "RetrievalResult",
    "RetrievedChunk",
    "Retriever",
    "open_retriever",
    "pep_numbers_in",
]
