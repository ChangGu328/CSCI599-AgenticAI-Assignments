"""T-RAG-07 (offline part): a rebuild from the same source gives the same chunk
IDs, chunk texts, and manifest bytes. The live part re-fetches the pinned
archive with `python -m src.rag.corpus verify --refresh`."""

from __future__ import annotations

import hashlib

from test_rag_doubles import make_archive, sample_peps

from src.rag.chunking import chunk_documents, ids_digest, texts_digest
from src.rag.corpus import (
    admitted_documents,
    build_manifest,
    dump_manifest,
    parse_files,
    read_pep_files,
    verify_chunks,
)


def rebuild(archive: bytes) -> tuple[str, list[str]]:
    files = read_pep_files(archive)
    documents = parse_files(files)
    chunks = chunk_documents(admitted_documents(documents))
    manifest = build_manifest(files, documents, chunks, hashlib.sha256(archive).hexdigest())
    manifest["archive_sha256_observed"] = "not compared"  # archives may be regenerated
    assert verify_chunks(chunks, manifest) == []
    return dump_manifest(manifest), [chunk.chunk_id for chunk in chunks]


def test_rebuild_from_same_source_is_identical() -> None:
    peps = sample_peps()
    first_manifest, first_ids = rebuild(make_archive(peps))
    reordered = dict(reversed(list(peps.items())))
    second_manifest, second_ids = rebuild(make_archive(reordered))
    assert first_ids == second_ids
    assert first_manifest == second_manifest


def test_changed_source_changes_the_digests() -> None:
    peps = sample_peps()
    original = chunk_documents(admitted_documents(parse_files(read_pep_files(make_archive(peps)))))
    peps[1] = peps[1].replace("four spaces", "eight spaces")
    changed = chunk_documents(admitted_documents(parse_files(read_pep_files(make_archive(peps)))))
    assert ids_digest(original) == ids_digest(changed)  # same structure, same IDs
    assert texts_digest(original) != texts_digest(changed)  # but the text changed
