"""Hybrid retrieval (ADR 0015): vector search plus FTS5 BM25, fused by RRF.

Uses the labeled `KeywordEmbeddings` test double. The vector path is required;
the lexical path is optional and falls back to vector-only with a notice.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from test_rag_doubles import KeywordEmbeddings, build_sample_db, build_sample_index

from src.rag.lexical import LexicalHit, LexicalIndex, match_expression, query_terms
from src.rag.retriever import (
    MODE_HYBRID,
    MODE_VECTOR,
    FusionSettings,
    Retriever,
    fuse,
    open_retriever,
)

QUERY = "await expression suspends the coroutine"


@pytest.fixture()
def paths(tmp_path: Path) -> tuple[Path, Path]:
    chunks = build_sample_index(tmp_path / "chroma_index")
    db = build_sample_db(tmp_path / "peps.sqlite", chunks)
    return tmp_path / "chroma_index", db


def test_reciprocal_rank_fusion_math_and_tie_break() -> None:
    settings = FusionSettings(candidates=20, rrf_k=60, vector_weight=1.0, lexical_weight=1.0)
    fused = fuse(["a", "b", "c"], ["c", "d"], 3, settings)
    assert [f.chunk_id for f in fused] == ["c", "a", "b"]  # b and d tie; vector rank wins
    assert fused[0].score == pytest.approx(1 / 63 + 1 / 61)
    assert (fused[0].vector_rank, fused[0].lexical_rank) == (3, 1)
    vector_only = fuse(["a", "b"], ["z"], 3, FusionSettings(lexical_weight=0.0))
    assert [f.chunk_id for f in vector_only][:2] == ["a", "b"]
    capped = fuse(["a", "b", "c"], ["d", "e"], 5, FusionSettings(candidates=1))
    assert {f.chunk_id for f in capped} == {"a", "d"}


def test_query_terms_are_quoted_literals() -> None:
    assert query_terms("What is the Walrus operator, and the walrus?") == ["walrus", "operator"]
    assert match_expression(['a"b', "c"]) == '"a""b" OR "c"'
    assert query_terms("the of and") == []


def test_hybrid_mode_adds_keyword_candidates_with_cosine_similarity(
    paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    chroma, db = paths
    retriever = open_retriever(
        chroma, KeywordEmbeddings(), k=3, lexical_db=db, fusion=FusionSettings(candidates=1)
    )
    assert retriever.mode == MODE_HYBRID and retriever.lexical_status == "ok"
    everything = retriever.retrieve(QUERY, k=10, mode=MODE_VECTOR)
    top, last = everything.chunks[0], everything.chunks[-1]
    assert retriever.lexical is not None
    monkeypatch.setattr(
        retriever.lexical,
        "search",
        lambda *a, **k: [
            LexicalHit(rank=1, chunk_id=last.chunk_id, pep_number=last.pep_number, bm25=-1.0)
        ],
    )
    result = retriever.retrieve(QUERY, k=3)
    assert result.mode == MODE_HYBRID and result.notice is None
    assert result.fusion["candidates"] == 1
    ids = result.chunk_ids
    assert top.chunk_id in ids and last.chunk_id in ids
    added = next(c for c in result.chunks if c.chunk_id == last.chunk_id)
    assert (added.vector_rank, added.lexical_rank) == (None, 1)
    assert added.similarity == pytest.approx(last.similarity, abs=1e-6)  # cosine from stored vector
    assert all(c.fused_score is not None for c in result.chunks)
    assert [c.rank for c in result.chunks] == list(range(1, len(result.chunks) + 1))
    assert {"embed", "search", "lexical", "fuse", "total"} <= set(result.timings_ms)


def test_real_bm25_hits_are_fused(paths: tuple[Path, Path]) -> None:
    chroma, db = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=3, lexical_db=db)
    result = retriever.retrieve("wheel archive dist info directory")
    assert result.mode == MODE_HYBRID
    assert result.chunks[0].pep_number == 3
    assert result.chunks[0].lexical_rank == 1 and result.chunks[0].vector_rank is not None


def test_vector_path_is_required(paths: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    chroma, db = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=3, lexical_db=db)

    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("vector store down")

    monkeypatch.setattr(retriever.collection, "query", broken)
    with pytest.raises(RuntimeError, match="vector store down"):
        retriever.retrieve(QUERY)


def test_missing_lexical_index_falls_back_with_a_notice(paths: tuple[Path, Path]) -> None:
    chroma, _ = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=3, lexical_db=chroma / "absent.db")
    assert retriever.mode == MODE_VECTOR
    assert retriever.lexical_status.startswith("unavailable")
    result = retriever.retrieve(QUERY, mode=MODE_HYBRID)
    assert result.mode == MODE_VECTOR
    assert result.notice and "vector similarity only" in result.notice
    assert result.chunks and all(c.lexical_rank is None for c in result.chunks)


def test_stale_lexical_index_is_never_fused(tmp_path: Path) -> None:
    chunks = build_sample_index(tmp_path / "chroma_index")
    db = build_sample_db(tmp_path / "peps.sqlite", chunks, digest="0" * 64)
    assert "different vector index" in LexicalIndex(db).status("1" * 64)
    retriever = open_retriever(tmp_path / "chroma_index", KeywordEmbeddings(), lexical_db=db)
    assert retriever.mode == MODE_VECTOR
    assert "different vector index" in retriever.lexical_status


def test_lexical_failure_during_a_query_falls_back(paths: tuple[Path, Path]) -> None:
    chroma, db = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=3, lexical_db=db)
    db.unlink()
    result = retriever.retrieve(QUERY)
    assert result.mode == MODE_VECTOR and result.notice and "failed" in result.notice
    assert result.chunks


def test_filter_applies_to_both_paths_and_vector_mode_override(paths: tuple[Path, Path]) -> None:
    chroma, db = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=5, lexical_db=db)
    filtered = retriever.retrieve("spaces wheel coroutine", pep_numbers=[2])
    assert filtered.chunks and all(c.pep_number == 2 for c in filtered.chunks)
    plain = retriever.retrieve(QUERY, mode=MODE_VECTOR)
    assert plain.mode == MODE_VECTOR and plain.notice is None and plain.fusion == {}


def test_async_hybrid_matches_sync(paths: tuple[Path, Path]) -> None:
    chroma, db = paths
    retriever = open_retriever(chroma, KeywordEmbeddings(), k=3, lexical_db=db)
    assert asyncio.run(retriever.aretrieve(QUERY)).chunk_ids == retriever.retrieve(QUERY).chunk_ids


def test_retriever_without_lexical_index_is_vector_only(paths: tuple[Path, Path]) -> None:
    chroma, _ = paths
    from src.rag.store import open_collection

    retriever = Retriever(open_collection(chroma), KeywordEmbeddings())
    assert retriever.mode == MODE_VECTOR and retriever.lexical_status == "disabled"
