"""JSON log lines of the supervisor, with a boot id and secret masking.

Every line is one JSON object on standard output, which Cloud Logging reads as a
structured entry: ``ts`` (UTC), ``severity``, ``component``, ``bootId`` and ``kind``.
Lines forwarded from a helper keep their own fields when they are JSON objects; other
lines are wrapped. Every value the supervisor loaded from Secret Manager is replaced by
``<redacted>`` in every line it writes, its own and forwarded ones alike.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from collections.abc import Mapping
from typing import Any, TextIO

from a3_supervisor import COMPONENT

REDACTED = "<redacted>"
# Values shorter than this are not masked: they would hide ordinary words and numbers.
MIN_MASK_LENGTH = 8
MAX_FORWARDED_CHARS = 4000


def utc_now(clock: float | None = None) -> str:
    moment = time.time() if clock is None else clock
    whole = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(moment))
    return f"{whole}.{int((moment % 1) * 1000):03d}Z"


class Masker:
    """Holds the secret values to hide. Thread-safe; values are never written anywhere."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._values: tuple[str, ...] = ()

    def __repr__(self) -> str:
        return f"Masker(<{len(self._values)} values>)"

    def add(self, value: str) -> None:
        candidates = {value, value.strip()}
        with self._lock:
            known = set(self._values)
            for item in candidates:
                if len(item) >= MIN_MASK_LENGTH:
                    known.add(item)
            # Longest first, so that a value that contains another is masked whole.
            self._values = tuple(sorted(known, key=len, reverse=True))

    def mask(self, text: str) -> str:
        with self._lock:
            values = self._values
        for value in values:
            if value in text:
                text = text.replace(value, REDACTED)
        return text


class Log:
    """Writes the supervisor's JSON lines. A failing stream never raises."""

    def __init__(self, out: TextIO | None = None, masker: Masker | None = None) -> None:
        self._out = out if out is not None else sys.stdout
        self.masker = masker if masker is not None else Masker()
        self.boot_id = uuid.uuid4().hex[:12]
        self._lock = threading.Lock()

    def emit(self, kind: str, severity: str = "INFO", **fields: Any) -> None:
        record: dict[str, Any] = {
            "ts": utc_now(),
            "severity": severity,
            "component": COMPONENT,
            "bootId": self.boot_id,
            "kind": kind,
        }
        record.update(fields)
        self._write(record)

    def forward(self, child: str, stream: str, line: str) -> None:
        """One line of a helper: kept as it is when it is a JSON object, else wrapped."""
        text = line.rstrip("\r\n")
        if not text.strip():
            return
        text = self.masker.mask(text)[:MAX_FORWARDED_CHARS]
        parsed: Any = None
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        if isinstance(parsed, dict):
            record: dict[str, Any] = dict(parsed)
            record.setdefault("component", child)
            record.setdefault("severity", "ERROR" if stream == "stderr" else "INFO")
            record["child"] = child
            record["bootId"] = self.boot_id
            record.setdefault("ts", utc_now())
        else:
            record = {
                "ts": utc_now(),
                "severity": _severity_of(text, stream),
                "component": child,
                "child": child,
                "bootId": self.boot_id,
                "kind": "child_output",
                "stream": stream,
                "message": text,
            }
        self._write(record)

    def _write(self, record: Mapping[str, Any]) -> None:
        try:
            line = json.dumps(record, ensure_ascii=True, default=str)
        except (TypeError, ValueError):
            line = json.dumps({"kind": "log_error", "component": COMPONENT})
        line = self.masker.mask(line)
        try:
            with self._lock:
                self._out.write(line + "\n")
                self._out.flush()
        except (OSError, ValueError):
            return


def _severity_of(text: str, stream: str) -> str:
    upper = text[:80].upper()
    for word in ("CRITICAL", "ERROR", "WARNING"):
        if word in upper:
            return word
    return "INFO" if stream == "stdout" else "WARNING"
