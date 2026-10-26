"""Offline retrieval behavior with the labeled `KeywordEmbeddings` test double.

The live vector-similarity acceptance (T-RAG-06) is `src.rag.retrieval_check`.
These tests cover ranking by the query embedding, the PEP filter, the
model-mismatch guard (RAG-09), and input validation.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from test_rag_doubles import KeywordEmbeddings, build_sample_index

from src.rag.retriever import IndexMismatch, Retriever, open_retriever, pep_numbers_in
from src.rag.store import open_collection


@pytest.fixture()
def retriever(tmp_path: Path) -> Retriever:
    build_sample_index(tmp_path / "chroma_index")
    return open_retriever(tmp_path / "chroma_index", KeywordEmbeddings(), k=3)


def test_query_embedding_ranks_the_matching_section_first(retriever: Retriever) -> None:
    result = retriever.retrieve("How many spaces for each indentation level?")
    assert result.chunks[0].chunk_id.startswith("pep-0001#")
    assert result.chunks[0].section_path == "Indentation"
    assert [c.rank for c in result.chunks] == [1, 2, 3]
    assert result.chunks[0].distance <= result.chunks[-1].distance
    assert result.embedding_model == KeywordEmbeddings.model
    assert set(result.timings_ms) == {"embed", "search", "total"}


def test_query_uses_the_embedder(retriever: Retriever) -> None:
    embedder = retriever.embedder
    assert isinstance(embedder, KeywordEmbeddings)
    before = embedder.calls
    retriever.retrieve("wheel archive layout")
    assert embedder.calls == before + 1


def test_pep_filter_restricts_results(retriever: Retriever) -> None:
    result = retriever.retrieve("spaces", pep_numbers=[2])
    assert result.chunks and all(c.pep_number == 2 for c in result.chunks)
    assert result.pep_filter == (2,)
    both = retriever.retrieve("spaces", k=5, pep_numbers=[2, 3])
    assert {c.pep_number for c in both.chunks} <= {2, 3}


def test_async_retrieval_matches_sync(retriever: Retriever) -> None:
    sync = retriever.retrieve("await expression coroutine")
    asynchronous = asyncio.run(retriever.aretrieve("await expression coroutine"))
    assert sync.chunk_ids == asynchronous.chunk_ids


def test_mismatched_embedding_model_is_refused(tmp_path: Path) -> None:
    build_sample_index(tmp_path / "chroma_index")

    class OtherModel(KeywordEmbeddings):
        model = "some-other-embedding-model"

    with pytest.raises(IndexMismatch):
        Retriever(open_collection(tmp_path / "chroma_index"), OtherModel())


def test_invalid_queries_are_rejected(retriever: Retriever) -> None:
    with pytest.raises(ValueError):
        retriever.retrieve("   ")
    with pytest.raises(ValueError):
        Retriever(retriever.collection, retriever.embedder, k=0)


def test_pep_numbers_are_detected_in_text() -> None:
    assert pep_numbers_in("Compare PEP 8, pep-0257 and PEP8 with pep_484.") == (8, 257, 484)
    assert pep_numbers_in("no numbers here, peppers 12") == ()


def test_label_validation_reads_metadata_only(tmp_path: Path) -> None:
    from src.rag.retrieval_check import validate_labels

    build_sample_index(tmp_path / "chroma_index")
    collection = open_collection(tmp_path / "chroma_index")
    good = [
        {"id": "Q1", "targets": [{"pep": 1, "section": "indentation"}, {"pep": 2, "section": ""}]}
    ]
    assert validate_labels(collection, good) == []
    bad = [
        {"id": "Q2", "targets": [{"pep": 1, "section": "No Such Heading"}]},
        {"id": "Q3", "targets": [{"pep": 4, "section": ""}]},  # license-excluded PEP
        {"id": "Q4", "targets": [{"pep": 1, "section": ""}], "pep_filter": [99]},
    ]
    problems = validate_labels(collection, bad)
    assert [problem.split(":")[0] for problem in problems] == ["Q2", "Q3", "Q4"]
