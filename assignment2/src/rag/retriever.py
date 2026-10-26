"""Top-k retrieval over the persisted PEP index: vector, or hybrid with BM25.

Every retrieval embeds the query with the model that built the index (checked
against the collection metadata) and runs Chroma's cosine search. This vector
path is required: if it fails, retrieval fails (RAG-08).

In hybrid mode (ADR 0015) the top `N` vector candidates and the top `N` BM25
candidates from the SQLite FTS5 index are combined by weighted reciprocal rank
fusion. Each returned chunk keeps its cosine similarity to the query (computed
from the stored embedding when only BM25 found it), its vector rank, its
lexical rank, and its fused score. If the lexical index is missing, stale, or
fails, results are vector-only and `notice` says so.

An optional metadata filter restricts both paths to named PEP numbers. Results
are plain dataclasses with timings; trace events are added by the graph (M4).
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from langchain_core.embeddings import Embeddings

from src.rag.lexical import LexicalIndex, LexicalUnavailable
from src.rag.parameters import (
    FUSION_CANDIDATES,
    LEXICAL_WEIGHT,
    RRF_K,
    TOP_K,
    VECTOR_WEIGHT,
)
from src.rag.store import IndexUnavailable, open_collection

_PEP_REFERENCE = re.compile(r"\bpep[\s\-_]*0*(\d{1,4})\b", re.IGNORECASE)
MAX_QUERY_CHARS = 4000
MODE_HYBRID = "hybrid"
MODE_VECTOR = "vector"
LEXICAL_OK = "ok"
LEXICAL_DISABLED = "disabled"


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
    vector_rank: int | None = None
    lexical_rank: int | None = None
    fused_score: float | None = None

    @property
    def similarity(self) -> float:
        """Cosine similarity to the query (1 - cosine distance)."""
        return 1.0 - self.distance


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    k: int
    pep_filter: tuple[int, ...]
    chunks: tuple[RetrievedChunk, ...]
    embedding_model: str
    timings_ms: dict[str, float] = field(default_factory=dict)
    mode: str = MODE_VECTOR
    lexical_status: str = LEXICAL_DISABLED
    notice: str | None = None
    fusion: dict[str, float | int] = field(default_factory=dict)

    @property
    def chunk_ids(self) -> list[str]:
        return [chunk.chunk_id for chunk in self.chunks]


@dataclass(frozen=True)
class FusionSettings:
    candidates: int = FUSION_CANDIDATES
    rrf_k: int = RRF_K
    vector_weight: float = VECTOR_WEIGHT
    lexical_weight: float = LEXICAL_WEIGHT

    def as_dict(self) -> dict[str, float | int]:
        return {
            "candidates": self.candidates,
            "rrf_k": self.rrf_k,
            "vector_weight": self.vector_weight,
            "lexical_weight": self.lexical_weight,
        }


@dataclass(frozen=True)
class Fused:
    chunk_id: str
    score: float
    vector_rank: int | None
    lexical_rank: int | None


def fuse(
    vector_ids: Sequence[str], lexical_ids: Sequence[str], k: int, settings: FusionSettings
) -> list[Fused]:
    """Weighted reciprocal rank fusion of two ranked ID lists (ADR 0015)."""
    vector_ranks = {cid: n for n, cid in enumerate(vector_ids[: settings.candidates], start=1)}
    lexical_ranks = {cid: n for n, cid in enumerate(lexical_ids[: settings.candidates], start=1)}
    fused = []
    for cid in set(vector_ranks) | set(lexical_ranks):
        score = 0.0
        if cid in vector_ranks:
            score += settings.vector_weight / (settings.rrf_k + vector_ranks[cid])
        if cid in lexical_ranks:
            score += settings.lexical_weight / (settings.rrf_k + lexical_ranks[cid])
        fused.append(Fused(cid, score, vector_ranks.get(cid), lexical_ranks.get(cid)))
    fused.sort(key=lambda f: (-f.score, f.vector_rank or math.inf, f.chunk_id))
    return fused[:k]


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


def _cosine_distance(left: Sequence[float], right: Sequence[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return 1.0 - (dot / norm if norm else 0.0)


def _chunk(identifier: Any, document: Any, meta: Any, distance: float) -> RetrievedChunk:
    meta = meta or {}
    return RetrievedChunk(
        rank=0,
        chunk_id=str(identifier),
        pep_number=int(meta.get("pep", 0)),
        title=str(meta.get("title", "")),
        section_path=str(meta.get("section_path", "")),
        url=str(meta.get("url", "")),
        text=str(document or ""),
        distance=float(distance),
    )


class Retriever:
    def __init__(
        self,
        collection: Any,
        embedder: Embeddings,
        k: int = TOP_K,
        lexical: LexicalIndex | None = None,
        fusion: FusionSettings | None = None,
    ) -> None:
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
        self.fusion = fusion or FusionSettings()
        self.lexical = lexical
        if lexical is None:
            self.lexical_status = LEXICAL_DISABLED
        else:
            expected = metadata.get("chunk_ids_sha256")
            self.lexical_status = lexical.status(str(expected) if expected else None)
        self.mode = MODE_HYBRID if self.lexical_status == LEXICAL_OK else MODE_VECTOR

    def _check_query(self, query: str) -> str:
        text = query.strip()
        if not text:
            raise ValueError("The query is empty.")
        return text[:MAX_QUERY_CHARS]

    def _search(
        self, query: str, vector: list[float], k: int, pep_numbers: Sequence[int]
    ) -> tuple[tuple[RetrievedChunk, ...], float]:
        """Vector search (required path). Ranks are 1-based in distance order."""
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
        rows = zip(
            raw["ids"][0],
            (raw.get("documents") or [[]])[0],
            (raw.get("metadatas") or [[]])[0],
            (raw.get("distances") or [[]])[0],
            strict=True,
        )
        chunks = tuple(
            replace(_chunk(i, d, m, dist), rank=n, vector_rank=n)
            for n, (i, d, m, dist) in enumerate(rows, start=1)
        )
        return chunks, elapsed

    def _fetch(self, ids: list[str], vector: list[float]) -> dict[str, RetrievedChunk]:
        """Load chunks that only BM25 found, with cosine distance from stored vectors."""
        if not ids:
            return {}
        raw = self.collection.get(ids=ids, include=["documents", "metadatas", "embeddings"])
        found = {}
        for identifier, document, meta, embedding in zip(
            raw["ids"], raw["documents"], raw["metadatas"], raw["embeddings"], strict=True
        ):
            distance = _cosine_distance(vector, list(embedding))
            found[str(identifier)] = _chunk(identifier, document, meta, distance)
        return found

    def _rank(
        self,
        text: str,
        vector: list[float],
        size: int,
        pep_numbers: Sequence[int],
        mode: str,
        started: float,
        embedded: float,
    ) -> RetrievalResult:
        hybrid = mode == MODE_HYBRID and self.lexical is not None
        status = self.lexical_status
        notice = None
        if mode == MODE_HYBRID and status != LEXICAL_OK:
            hybrid = False
            notice = (
                f"Keyword ranking is unavailable ({status}); results use vector similarity only."
            )
        timings: dict[str, float] = {"embed": round((embedded - started) * 1000, 2)}
        width = max(size, self.fusion.candidates) if hybrid else size
        vector_chunks, search_ms = self._search(text, vector, width, pep_numbers)
        timings["search"] = round(search_ms, 2)
        chunks: tuple[RetrievedChunk, ...] = vector_chunks[:size]
        if hybrid and self.lexical is not None:
            lexical_started = time.perf_counter()
            try:
                hits = self.lexical.search(text, self.fusion.candidates, pep_numbers)
            except LexicalUnavailable as error:
                hits, hybrid = [], False
                status = f"unavailable: {error}"
                notice = f"Keyword ranking failed ({error}); results use vector similarity only."
            timings["lexical"] = round((time.perf_counter() - lexical_started) * 1000, 2)
            if hybrid:
                fuse_started = time.perf_counter()
                fused = fuse(
                    [c.chunk_id for c in vector_chunks],
                    [h.chunk_id for h in hits],
                    size,
                    self.fusion,
                )
                known = {c.chunk_id: c for c in vector_chunks}
                extra = self._fetch([f.chunk_id for f in fused if f.chunk_id not in known], vector)
                ordered: list[RetrievedChunk] = []
                for f in fused:
                    base = known.get(f.chunk_id) or extra.get(f.chunk_id)
                    if base is None:
                        continue  # a lexical ID absent from the vector index is never returned
                    ordered.append(
                        replace(
                            base,
                            rank=len(ordered) + 1,
                            vector_rank=f.vector_rank,
                            lexical_rank=f.lexical_rank,
                            fused_score=round(f.score, 6),
                        )
                    )
                chunks = tuple(ordered)
                timings["fuse"] = round((time.perf_counter() - fuse_started) * 1000, 2)
        timings["total"] = round((time.perf_counter() - started) * 1000, 2)
        return RetrievalResult(
            query=text,
            k=size,
            pep_filter=tuple(sorted({int(n) for n in pep_numbers})),
            chunks=chunks,
            embedding_model=self.embedding_model,
            timings_ms=timings,
            mode=MODE_HYBRID if hybrid else MODE_VECTOR,
            lexical_status=status,
            notice=notice,
            fusion=self.fusion.as_dict() if hybrid else {},
        )

    def retrieve(
        self,
        query: str,
        k: int | None = None,
        pep_numbers: Sequence[int] = (),
        mode: str | None = None,
    ) -> RetrievalResult:
        text = self._check_query(query)
        started = time.perf_counter()
        vector = self.embedder.embed_query(text)
        embedded = time.perf_counter()
        return self._rank(
            text, vector, k or self.k, pep_numbers, mode or self.mode, started, embedded
        )

    async def aretrieve(
        self,
        query: str,
        k: int | None = None,
        pep_numbers: Sequence[int] = (),
        mode: str | None = None,
    ) -> RetrievalResult:
        text = self._check_query(query)
        started = time.perf_counter()
        vector = await self.embedder.aembed_query(text)
        embedded = time.perf_counter()
        return await asyncio.to_thread(
            self._rank, text, vector, k or self.k, pep_numbers, mode or self.mode, started, embedded
        )


def open_retriever(
    persist_dir: Path,
    embedder: Embeddings,
    k: int = TOP_K,
    lexical_db: Path | None = None,
    fusion: FusionSettings | None = None,
) -> Retriever:
    """Open the persisted index for reading. Raises IndexUnavailable or IndexMismatch.

    With `lexical_db` the retriever runs in hybrid mode when that database holds a
    lexical index built for this exact vector index; otherwise it is vector-only.
    """
    lexical = LexicalIndex(lexical_db) if lexical_db is not None else None
    return Retriever(open_collection(persist_dir), embedder, k=k, lexical=lexical, fusion=fusion)


__all__ = [
    "FusionSettings",
    "IndexMismatch",
    "IndexUnavailable",
    "RetrievalResult",
    "RetrievedChunk",
    "Retriever",
    "fuse",
    "open_retriever",
    "pep_numbers_in",
]
