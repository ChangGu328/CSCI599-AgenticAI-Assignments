"""Embedded Chroma storage for the chunk index.

Only the embedded `PersistentClient` is used: no Chroma server, telemetry off,
cosine distance, and no Chroma embedding function (the project supplies its own
vectors). A rebuild writes a new directory and swaps it in at the end, so a
failed ingestion never leaves a half-written index in place.

Chroma 1.5.9's `PersistentClient` writes to `chroma.sqlite3` even when it only
reads. If the index directory or any of its files is not writable (a read-only
mount, or an image whose index belongs to another user), `open_collection` copies
the index once into a private temporary directory and opens the copy, so retrieval
keeps working; `read_only_copy()` reports it for `/health` (ADR 0036; coordinator
audit of M5 head 92fb7f5, finding 3). M7 should still make the index writable by the
runtime user, because the copy costs disk (memory on Cloud Run) and start time.
"""

from __future__ import annotations

import atexit
import errno
import os
import shutil
import tempfile
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.rag.chunking import Chunk
from src.rag.parameters import COLLECTION_NAME, DISTANCE_SPACE

INDEX_MARKER = "chroma.sqlite3"
# Index directory -> the writable copy opened instead, for read-only indexes.
_READ_ONLY_COPIES: dict[Path, Path] = {}
# Index directory -> why its copy failed, so a failed copy is not retried.
_COPY_FAILURES: dict[Path, str] = {}
_COPY_LOCK = threading.Lock()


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


def index_is_writable(path: Path) -> bool:
    """True when the index directory, its subdirectories, and its files are writable."""
    for root, _, files in os.walk(path):
        if not os.access(root, os.W_OK):
            return False
        if any(not os.access(os.path.join(root, name), os.W_OK) for name in files):
            return False
    return True


def read_only_copy(path: Path) -> Path | None:
    """The temporary copy opened for a read-only index directory, if any."""
    return _READ_ONLY_COPIES.get(path.resolve())


def _writable_again(function: Any, path: str, error: BaseException) -> None:
    """rmtree's error hook: make the entry and its parent writable, then retry once."""
    for target in (os.path.dirname(path), path):
        try:
            os.chmod(target, 0o700, follow_symlinks=False)
        except (OSError, NotImplementedError):
            pass
    try:
        function(path)
    except OSError:
        pass


def _remove_copy(holder: Path) -> None:
    """Remove a copy even if part of it is read-only (best effort, never raises)."""
    try:
        shutil.rmtree(holder, onexc=_writable_again)
    except OSError:
        pass


def _copy_contents(source: Path, target: Path) -> None:
    """Copy file contents only, never the source's modes or flags, so the copy is
    private, writable, and removable even when the source is read-only (R8)."""
    os.makedirs(target, mode=0o700)
    for root, dirs, files in os.walk(source):
        here = target / os.path.relpath(root, source)
        for name in dirs:
            os.makedirs(here / name, mode=0o700, exist_ok=True)
        for name in files:
            destination = here / name
            shutil.copyfile(os.path.join(root, name), destination)
            os.chmod(destination, 0o600)


def _writable_copy(path: Path) -> Path:
    """Copy a read-only index once per process into a private temporary directory.

    A failed copy is removed at once and its failure is remembered, so later opens
    report it without copying again; a successful copy is removed at process exit
    (and by `remove_read_only_copies`, which the app calls at shutdown). On Cloud Run
    /tmp is memory, so the copy costs about the index size in memory (ADR 0039)."""
    key = path.resolve()
    with _COPY_LOCK:
        existing = _READ_ONLY_COPIES.get(key)
        if existing is not None:
            return existing
        failed = _COPY_FAILURES.get(key)
        if failed is not None:
            raise IndexUnavailable(failed)
        holder: Path | None = None
        try:
            # Inside the try: a missing or unwritable temp dir is remembered and
            # reported like any other copy failure (R10).
            holder = Path(tempfile.mkdtemp(prefix="a2-index-"))
            target = holder / path.name
            _copy_contents(path, target)
        except OSError as error:
            if holder is not None:
                _remove_copy(holder)
            cause = errno.errorcode.get(error.errno or 0, type(error).__name__)
            _COPY_FAILURES[key] = (
                "The index directory is read-only and could not be copied to a temporary "
                f"directory: {cause}"
            )
            raise IndexUnavailable(_COPY_FAILURES[key]) from None
        _READ_ONLY_COPIES[key] = target
        atexit.register(_remove_copy, holder)
        return target


def remove_read_only_copies() -> None:
    """Delete every temporary index copy of this process (best effort)."""
    with _COPY_LOCK:
        for target in _READ_ONLY_COPIES.values():
            _remove_copy(target.parent)
        _READ_ONLY_COPIES.clear()


def open_collection(path: Path, name: str = COLLECTION_NAME) -> Any:
    """Open an existing collection for reading. Never creates a new index.

    A read-only index directory is opened through a temporary writable copy."""
    if not (path / INDEX_MARKER).is_file():
        raise IndexUnavailable(f"No index at the configured path ({path.name}).")
    source = read_only_copy(path) or path
    if source == path and not index_is_writable(path):
        source = _writable_copy(path)
    try:
        return _client(source).get_collection(name, embedding_function=None)
    except Exception as error:  # noqa: BLE001 - any store failure degrades the same way
        readonly = "readonly" in str(error).lower() or "read-only" in str(error).lower()
        if readonly and source == path:
            # The check above can miss a read-only mount that reports W_OK.
            try:
                return _client(_writable_copy(path)).get_collection(name, embedding_function=None)
            except IndexUnavailable:
                raise
            except Exception as retry:  # noqa: BLE001 - degrade the same way
                error = retry
        cause = " (the index directory is read-only)" if readonly else ""
        raise IndexUnavailable(
            f"The index could not be opened: {type(error).__name__}{cause}"
        ) from None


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
