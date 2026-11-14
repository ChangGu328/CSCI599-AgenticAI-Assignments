"""Structured state-sync log: one JSON object per line on standard output.

A record has a fixed head (``ts``, ``component``, ``kind``) and may carry only
the fields named in ``ALLOWED_FIELDS``. ``emit`` drops every other field,
accepts only scalars and short lists of short strings, and restricts strings to
a conservative character set and length, so a caller cannot write message text,
memory text, a token or a credential file by mistake. Exceptions are logged as
type names and short codes only. ``emit`` never raises.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from collections.abc import Callable
from typing import TextIO

from a3_state import COMPONENT

KIND_BOOT = "boot"
KIND_RESTORE = "restore"
KIND_SNAPSHOT = "snapshot"
KIND_SYNC = "sync"
KIND_MARKER = "marker"
KIND_REGISTRATION = "registration"
KIND_SEED = "seed"
KIND_SHUTDOWN = "shutdown"
KIND_CONFIG = "config"
KIND_UNKNOWN = "unknown"
KINDS = frozenset(
    {
        KIND_BOOT,
        KIND_RESTORE,
        KIND_SNAPSHOT,
        KIND_SYNC,
        KIND_MARKER,
        KIND_REGISTRATION,
        KIND_SEED,
        KIND_SHUTDOWN,
        KIND_CONFIG,
    }
)

# Field names a record may carry. None of them can hold content: values are
# identifiers, short codes, counts, flags and paths.
ALLOWED_FIELDS = frozenset(
    {
        # what happened
        "event",
        "outcome",
        "reason",
        "status",
        "decision",
        "error",
        "error_type",
        "ok",
        "degraded",
        "trigger",
        "op",
        "role",
        "signal",
        "exit_code",
        "attempt",
        "status_code",
        "count",
        "name",
        "path",
        "label",
        # snapshot and restore
        "snapshot_id",
        "previous_snapshot_id",
        "boot_id",
        "files",
        "files_restored",
        "uploaded_blobs",
        "reused_blobs",
        "carried_forward",
        "skipped",
        "skipped_files",
        "skipped_snapshots",
        "bytes",
        "duration_ms",
        "memory_present",
        "memory_absent",
        "memory_older",
        "memory_newer",
        # sync loop and shutdown
        "changed",
        "pending",
        "queued",
        "immediate",
        "timeout_seconds",
        "waited_ms",
        "interval_seconds",
        "blocked",
        "uncaptured",
        "recorded",
        "prune_allowed",
        # retention
        "keep",
        "kept_snapshots",
        "deleted_snapshots",
        "deleted_incomplete",
        "deleted_blobs",
        # markers
        "job",
        "slot",
        "mode",
        # registration and seed
        "created",
        "updated",
        "unchanged",
        "removed_duplicates",
        "errors",
        "installed",
        "kept",
        "missing_source",
        "jobs",
        "job_id",
        "action",
        "stage",
        "removed",
        "paused",
        # names of the job fields that an update changed, never their values
        "fields",
        # configuration and status
        "problems",
        "bucket_configured",
        "home",
        "runtime_dir",
        "prefix",
        "plugins",
    }
)

MAX_STRING_CHARS = 200
MAX_LIST_ITEMS = 50
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._:/@+ ,=-]")


def clean_string(value: str) -> str:
    """Reduce a string to a conservative character set and a bounded length."""
    return _UNSAFE_CHARS.sub("_", value)[:MAX_STRING_CHARS]


def _clean(value: object) -> object:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, str):
        return clean_string(value)
    if isinstance(value, list | tuple | set | frozenset):
        items = sorted(value, key=str) if isinstance(value, set | frozenset) else list(value)
        return [clean_string(str(item)) for item in items[:MAX_LIST_ITEMS]]
    return clean_string(type(value).__name__)


class JsonLogger:
    """Writes log records. With no stream given it writes to the current ``sys.stdout``."""

    def __init__(
        self, stream: TextIO | None = None, *, clock: Callable[[], float] = time.time
    ) -> None:
        self._stream = stream
        self._clock = clock
        self._lock = threading.Lock()

    def emit(self, kind: str, **fields: object) -> None:
        """Write one record. Unknown fields are dropped; an unknown kind is marked as such."""
        try:
            now = float(self._clock())
            stamp = (
                time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now))
                + f".{int(now % 1 * 1000):03d}Z"
            )
            record: dict[str, object] = {
                "ts": stamp,
                "component": COMPONENT,
                "kind": kind if kind in KINDS else KIND_UNKNOWN,
            }
            for name in sorted(fields):
                if name in ALLOWED_FIELDS:
                    record[name] = _clean(fields[name])
            line = json.dumps(record, separators=(",", ":"), ensure_ascii=True)
        except Exception:  # logging must never break the caller
            return
        with self._lock:
            stream = self._stream if self._stream is not None else sys.stdout
            try:
                stream.write(line + "\n")
                stream.flush()
            except (OSError, ValueError):
                # A closed or broken log stream must not break state handling.
                pass
