"""Bounded local metadata logs; no conversation text or raw session identifiers."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
from datetime import UTC, datetime
from io import BufferedWriter, FileIO, TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.run_metrics import TurnMetrics
from app.settings import ROOT


class PrivateRotatingHandler(RotatingFileHandler):
    """Keep each new log file private after rollover as well as initial creation."""

    def _open(self) -> TextIOWrapper:
        descriptor = os.open(
            self.baseFilename, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        return TextIOWrapper(BufferedWriter(FileIO(descriptor, mode="a")), encoding="ascii")


class Telemetry:
    """One rotating writer per process; file data is explicitly allowlisted."""

    def __init__(self, instance_id: str, model: str, directory: Path | None = None) -> None:
        self.instance_id = instance_id
        self.model = model
        self._salt = secrets.token_bytes(32)
        self._handler: RotatingFileHandler | None = None
        self._logger = logging.Logger("assignment1.metadata", level=logging.INFO)
        self._logger.propagate = False
        directory = ROOT / ".artifacts/runtime-logs" if directory is None else directory
        for path in (directory, *directory.parents):
            if path.is_symlink():
                raise ValueError("Runtime log paths must not contain symbolic links.")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = directory / "events.jsonl"
        for path in (destination, directory / "events.jsonl.1", directory / "events.jsonl.2"):
            if path.is_symlink():
                raise ValueError("Runtime logs must not be symbolic links.")
        descriptor = os.open(
            destination, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        os.close(descriptor)
        os.chmod(destination, 0o600)
        self._handler = PrivateRotatingHandler(
            destination, maxBytes=2_000_000, backupCount=2, encoding="ascii"
        )
        self._handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(self._handler)

    def request(
        self,
        *,
        request_id: str,
        session_id: str | None,
        status_code: int,
        error_code: str | None,
        duration_ms: int,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        metrics: TurnMetrics | None = None,
    ) -> None:
        session_tag = None
        if session_id is not None:
            session_tag = hmac.new(self._salt, session_id.encode(), hashlib.sha256).hexdigest()[:16]
        record = {
            "event": "request_finished",
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "instance_id": self.instance_id,
            "request_id": request_id,
            "model": self.model,
            "session_tag": session_tag,
            "status_code": status_code,
            "error_code": error_code,
            "duration_ms": duration_ms,
            "input_tokens": metrics.input_tokens if metrics else input_tokens,
            "output_tokens": metrics.output_tokens if metrics else output_tokens,
            "model_calls": metrics.model_calls if metrics else 0,
            "tool_calls": len(metrics.tool_events) if metrics else 0,
            "tool_names": metrics.tool_names if metrics else [],
            "tool_events": metrics.tool_events if metrics else [],
        }
        self._logger.info(json.dumps(record, ensure_ascii=True, separators=(",", ":")))

    def close(self) -> None:
        if self._handler is not None:
            self._handler.close()
            self._logger.removeHandler(self._handler)
            self._handler = None
