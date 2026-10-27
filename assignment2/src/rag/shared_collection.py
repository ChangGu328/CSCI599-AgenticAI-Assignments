"""One Chroma collection per index directory per process, opened safely from threads.

chromadb 1.5.9 caches one client system per path without a lock, so opening the
same persistent index from several threads at once fails on a cold start (review
finding R1, reproduced with four concurrent `get_document` calls). Every reader in
the service (document reads and retrieval) therefore shares one collection object
per index directory, opened once behind a lock with a double-checked cache. A
failed open is not cached, so the next use tries again, and the last status is kept
for health reports.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final, Literal

from src.rag.store import IndexUnavailable, open_collection

OpenState = Literal["not_opened", "ok", "failed"]


class SharedCollection:
    """The process-wide handle for one persisted index directory."""

    def __init__(self, path: Path, opener: Callable[[Path], Any] = open_collection) -> None:
        self.path = path
        self._opener = opener
        self._lock = threading.Lock()
        self._collection: Any = None
        self.state: OpenState = "not_opened"
        self.detail = ""

    def get(self) -> Any:
        """The opened collection. Raises the opener's error when the index is unusable."""
        collection = self._collection
        if collection is not None:
            return collection
        with self._lock:
            if self._collection is None:
                try:
                    self._collection = self._opener(self.path)
                except Exception as error:
                    # IndexUnavailable carries safe text of our own; others keep only the type.
                    safe = str(error) if isinstance(error, IndexUnavailable) else ""
                    self.state = "failed"
                    self.detail = (
                        f"{type(error).__name__}: {safe}" if safe else type(error).__name__
                    )
                    raise
                self.state, self.detail = "ok", ""
            return self._collection


_REGISTRY: Final[dict[Path, SharedCollection]] = {}
_REGISTRY_LOCK: Final = threading.Lock()


def shared_collection(path: Path) -> SharedCollection:
    """The single `SharedCollection` for this index directory in this process."""
    key = path.resolve()
    with _REGISTRY_LOCK:
        handle = _REGISTRY.get(key)
        if handle is None:
            handle = _REGISTRY[key] = SharedCollection(key)
        return handle
