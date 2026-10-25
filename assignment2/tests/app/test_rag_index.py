"""T-RAG-02 (offline part): the stored index matches its manifests.

Vectors come from the labeled `KeywordEmbeddings` test double. The real index is
checked by `python -m src.rag.verify_index` after the paid build.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_rag_doubles import DIMENSIONS, KeywordEmbeddings, build_sample_index, sample_peps

from src.data.metadata_db import build_metadata_db
from src.rag.chunking import ids_digest, texts_digest
from src.rag.pep import parse_pep
from src.rag.store import IndexUnavailable, build_index, collection_facts, open_collection
from src.rag.verify_index import verify


def write_manifests(tmp_path: Path, chunks: list, digest: str | None = None) -> tuple[Path, Path]:  # type: ignore[type-arg]
    tracked = tmp_path / "tracked.json"
    tracked.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "chunking": {
                    "chunk_size": 1200,
                    "chunk_overlap": 150,
                    "chunk_count": len(chunks),
                    "chunk_ids_sha256": digest or ids_digest(chunks),
                    "chunk_texts_sha256": texts_digest(chunks),
                },
            }
        )
    )
    built = tmp_path / "index_manifest.json"
    built.write_text(
        json.dumps(
            {
                "chunk_count": len(chunks),
                "chunk_ids_sha256": ids_digest(chunks),
                "chunk_texts_sha256": texts_digest(chunks),
            }
        )
    )
    return tracked, built


def build_db(tmp_path: Path, chunks: list) -> Path:  # type: ignore[type-arg]
    path = tmp_path / "peps.sqlite"
    documents = [parse_pep(text) for text in sample_peps().values()]
    build_metadata_db(path, documents, chunks, {"corpus_commit": "test-fixture"})
    return path


def test_stored_index_matches_chunks(tmp_path: Path) -> None:
    chunks = build_sample_index(tmp_path / "chroma_index")
    facts = collection_facts(open_collection(tmp_path / "chroma_index"))
    assert facts["count"] == len(chunks)
    assert sorted(facts["ids"]) == sorted(c.chunk_id for c in chunks)
    assert len(set(facts["ids"])) == len(facts["ids"])
    assert facts["dimension"] == DIMENSIONS
    assert facts["space"] == "cosine"
    assert facts["metadata"]["embedding_model"] == KeywordEmbeddings.model
    assert facts["metadata"]["embedding_dimension"] == DIMENSIONS


def test_verifier_passes_and_detects_mismatches(tmp_path: Path) -> None:
    chunks = build_sample_index(tmp_path / "chroma_index")
    db = build_db(tmp_path, chunks)
    tracked, built = write_manifests(tmp_path, chunks)
    good = verify(tmp_path / "chroma_index", db, built, KeywordEmbeddings.model, tracked)
    assert good["passed"], good["issues"]
    assert good["facts"]["metadata_db_peps"] == 4
    assert good["facts"]["metadata_db_peps_in_text_corpus"] == 3

    wrong_model = verify(tmp_path / "chroma_index", db, built, "another-model", tracked)
    assert not wrong_model["passed"]
    assert "query_model_equals_index_model" in wrong_model["issues"]

    other = tmp_path / "other"
    other.mkdir()
    tampered, _ = write_manifests(other, chunks, digest="0" * 64)
    bad = verify(tmp_path / "chroma_index", db, built, KeywordEmbeddings.model, tampered)
    assert "ids_digest_matches_tracked_manifest" in bad["issues"]


def test_missing_index_is_reported_and_not_created(tmp_path: Path) -> None:
    target = tmp_path / "absent"
    with pytest.raises(IndexUnavailable):
        open_collection(target)
    assert not target.exists()
    result = verify(target, tmp_path / "db", tmp_path / "m.json", "m", tmp_path / "t.json")
    assert result["passed"] is False


def test_failed_rebuild_keeps_the_previous_index(tmp_path: Path) -> None:
    target = tmp_path / "chroma_index"
    chunks = build_sample_index(target)
    vectors = KeywordEmbeddings().embed_documents([c.text for c in chunks])
    vectors[-1] = vectors[-1][:-1]  # one vector of the wrong size
    with pytest.raises(Exception):  # noqa: B017 - any store error must abort the swap
        build_index(target, chunks, vectors, {"embedding_model": "x"})
    with pytest.raises(ValueError):
        build_index(target, chunks, vectors[:-1], {"embedding_model": "x"})
    assert collection_facts(open_collection(target))["count"] == len(chunks)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["chroma_index"]
