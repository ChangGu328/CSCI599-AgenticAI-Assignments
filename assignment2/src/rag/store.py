"""Embedded Chroma storage for the chunk index.

Only the embedded `PersistentClient` is used: no Chroma server, telemetry off,
cosine distance, and no Chroma embedding function (the project supplies its own
vectors). A rebuild writes a new directory and swaps it in at the end, so a
failed ingestion never leaves a half-written index in place.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.rag.chunking import Chunk
from src.rag.parameters import COLLECTION_NAME, DISTANCE_SPACE

INDEX_MARKER = "chroma.sqlite3"


class IndexUnavailable(RuntimeError):
    """The persisted index is missing or unreadable. Callers degrade and report."""


def _client(path: Path) -> Any:
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    return chromadb.PersistentClient(
        path=str(path), settings=ChromaSettings(anonymized_telemetry=False, allow_reset=False)
    )


def _release(client: Any) -> None:
    """Drop Chroma's per-path client cache so the directory can be moved or reopened."""
    try:
        client.clear_system_cache()
    except Exception:  # noqa: BLE001 - best effort; a stale cache only costs memory
        pass


def open_collection(path: Path, name: str = COLLECTION_NAME) -> Any:
    """Open an existing collection for reading. Never creates a new index."""
    if not (path / INDEX_MARKER).is_file():
        raise IndexUnavailable(f"No index at the configured path ({path.name}).")
    try:
        return _client(path).get_collection(name, embedding_function=None)
    except Exception as error:  # noqa: BLE001 - any store failure degrades the same way
        raise IndexUnavailable(f"The index could not be opened: {type(error).__name__}") from None


def build_index(
    path: Path,
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
    metadata: dict[str, str | int | float | bool],
    name: str = COLLECTION_NAME,
) -> None:
    """Write a fresh collection beside `path`, then swap it into place."""
    if len(chunks) != len(vectors):
        raise ValueError("Each chunk needs exactly one vector.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # The staging directory reuses the target's name inside a hidden holder, so
    # ignore rules written for the target name also cover a leftover build.
    holder = path.with_name(f".{path.name}.staging-{uuid4().hex[:8]}")
    staging = holder / path.name
    client = _client(staging)
    try:
        collection = client.create_collection(
            name,
            embedding_function=None,
            configuration={"hnsw": {"space": DISTANCE_SPACE}},
            metadata=metadata,
        )
        step = max(1, min(int(client.get_max_batch_size()), 5000))
        for start in range(0, len(chunks), step):
            batch = chunks[start : start + step]
            collection.add(
                ids=[chunk.chunk_id for chunk in batch],
                embeddings=[list(vector) for vector in vectors[start : start + step]],
                documents=[chunk.text for chunk in batch],
                metadatas=[chunk.metadata() for chunk in batch],
            )
        if collection.count() != len(chunks):
            raise RuntimeError("The new index does not hold every chunk.")
    except BaseException:
        _release(client)
        shutil.rmtree(holder, ignore_errors=True)
        raise
    _release(client)
    try:
        swap_directory(staging, path)
    finally:
        shutil.rmtree(holder, ignore_errors=True)


def swap_directory(staging: Path, target: Path) -> None:
    """Replace `target` with `staging`, keeping the old copy until the move succeeds."""
    holder = target.with_name(f".{target.name}.previous-{uuid4().hex[:8]}")
    backup = holder / target.name
    if target.exists():
        holder.mkdir()
        target.rename(backup)
    try:
        staging.rename(target)
    finally:
        # Restore the previous index if the new one could not be moved in.
        if not target.exists() and backup.exists():
            backup.rename(target)
    shutil.rmtree(holder, ignore_errors=True)


def collection_facts(collection: Any) -> dict[str, Any]:
    """Read what the index holds: count, IDs, metadata, distance space, vector size."""
    ids: list[str] = []
    total = int(collection.count())
    step = 5000
    for offset in range(0, total, step):
        ids.extend(collection.get(limit=step, offset=offset, include=[])["ids"])
    sample = collection.get(limit=1, include=["embeddings"])
    embeddings = sample.get("embeddings")
    dimension = len(embeddings[0]) if embeddings is not None and len(embeddings) else 0
    configuration = collection.configuration_json or {}
    return {
        "count": total,
        "ids": ids,
        "metadata": dict(collection.metadata or {}),
        "space": (configuration.get("hnsw") or {}).get("space"),
        "dimension": dimension,
    }
