"""Structured routing log: one JSON object per line on standard output.

The record type has a fixed set of fields and none of them can hold message
text, tool arguments, instructions, header values or tokens. ``emit`` drops any
field that is not in the schema, accepts only scalars and short lists of short
strings, and restricts strings to a conservative character set, so a caller
cannot leak content by mistake. Exceptions are logged as type names and status
codes only.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
from typing import TextIO

from a3_router import COMPONENT

KIND_ROUTE_DECISION = "route_decision"
KIND_MODEL_CALL = "model_call"
KIND_ROUTE_RESULT = "route_result"
KIND_STATE_CHANGE = "state_change"
KINDS = frozenset({KIND_ROUTE_DECISION, KIND_MODEL_CALL, KIND_ROUTE_RESULT, KIND_STATE_CHANGE})

# Present on every record (None when not applicable).
BASE_FIELDS: tuple[str, ...] = (
    "requestId",
    "source",
    "target",
    "servedModel",
    "reason",
    "succeeded",
    "latencyMs",
)
# The task properties and state that drove a decision (route_decision).
DECISION_FIELDS: tuple[str, ...] = (
    "estPromptTokens",
    "privacy",
    "privacyInHistory",
    "reasoningHeavy",
    "toolTask",
    "simple",
    "auxiliary",
    "localAvailable",
    "cloudCooldown",
    "simulated429",
    "pinned",
    "turnContinuation",
    "cloudBoundRule",
    "model",
    "sourceBy",
    "helperTask",
)
# Details of an upstream attempt or of a finished request.
RESULT_FIELDS: tuple[str, ...] = (
    "attempt",
    "callIndex",
    "errorKind",
    "errorType",
    "failover",
    "skipped",
    "statusCode",
    "stream",
    "ttfbMs",
    "turnFinal",
)
# State changes (probe result, cooldown, simulation switch).
STATE_FIELDS: tuple[str, ...] = (
    "event",
    "available",
    "active",
    "on",
    "cause",
    "seconds",
    "sources",
)
ALLOWED_FIELDS = frozenset(BASE_FIELDS + DECISION_FIELDS + RESULT_FIELDS + STATE_FIELDS)

MAX_STRING_CHARS = 120
MAX_LIST_ITEMS = 8
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._:/@+-]")


def clean_string(value: str) -> str:
    """Reduce a string to identifier characters and a bounded length."""
    return _UNSAFE_CHARS.sub("_", value)[:MAX_STRING_CHARS]


def _clean(value: object) -> object:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, str):
        return clean_string(value)
    if isinstance(value, list | tuple):
        return [clean_string(str(item)) for item in value[:MAX_LIST_ITEMS]]
    return clean_string(type(value).__name__)


class JsonLogger:
    """Writes log records. With no stream given it writes to the current ``sys.stdout``."""

    def __init__(self, stream: TextIO | None = None) -> None:
        self._stream = stream
        self._lock = threading.Lock()

    def emit(self, kind: str, **fields: object) -> None:
        """Write one record. Unknown fields are dropped, never written."""
        if kind not in KINDS:
            raise ValueError("unknown log kind")
        now = time.time()
        stamp = (
            time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"
        )
        record: dict[str, object] = {"ts": stamp, "component": COMPONENT, "kind": kind}
        for name in BASE_FIELDS:
            record[name] = _clean(fields.get(name))
        for name in sorted(fields):
            if name in ALLOWED_FIELDS and name not in record:
                record[name] = _clean(fields[name])
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=True)
        with self._lock:
            stream = self._stream if self._stream is not None else sys.stdout
            try:
                stream.write(line + "\n")
                stream.flush()
            except (OSError, ValueError):
                # A closed or broken log stream must not break request handling.
                pass
