"""Bounded local metadata logs; no conversation text or raw session identifiers."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import stat
import sys
from datetime import UTC, datetime
from io import BufferedWriter, FileIO, TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.run_metrics import TurnMetrics
from app.settings import ROOT


def _log_descriptor(path: str | Path, *, create: bool) -> int:
    """Validate the opened object before writing or changing its permissions."""
    descriptor: int | None = None
    try:
        flags = os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT
        descriptor = os.open(path, flags, 0o600)
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("Runtime logs must be regular files with one link.")
        os.fchmod(descriptor, 0o600)
        return descriptor
    except (OSError, ValueError):
        if descriptor is not None:
            os.close(descriptor)
        raise ValueError("Runtime log files could not be opened safely.") from None


def _validate_log_targets(filename: str, backup_count: int) -> None:
    """Refuse special files and aliases before rotation can rename or remove them."""
    for path in [
        Path(filename),
        *(Path(f"{filename}.{number}") for number in range(1, backup_count + 1)),
    ]:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise ValueError("Runtime log files could not be inspected safely.") from None
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError("Runtime logs must be regular files with one link.")
        descriptor = _log_descriptor(path, create=False)
        os.close(descriptor)


class PrivateRotatingHandler(RotatingFileHandler):
    """Keep current and rotated logs private; reject aliases and special files."""

    def __init__(
        self,
        filename: str | Path,
        mode: str = "a",
        maxBytes: int = 0,
        backupCount: int = 0,
        encoding: str | None = None,
        delay: bool = False,
        errors: str | None = None,
    ) -> None:
        # FileHandler calls _open before RotatingFileHandler sets this attribute.
        self.backupCount = backupCount
        super().__init__(filename, mode, maxBytes, backupCount, encoding, delay, errors)

    def _open(self) -> TextIOWrapper:
        _validate_log_targets(self.baseFilename, self.backupCount)
        descriptor = _log_descriptor(self.baseFilename, create=True)
        return TextIOWrapper(BufferedWriter(FileIO(descriptor, mode="a")), encoding="ascii")

    def doRollover(self) -> None:
        _validate_log_targets(self.baseFilename, self.backupCount)
        super().doRollover()


class Telemetry:
    """One writer per process; records are explicitly allowlisted metadata.

    ``file`` keeps private rotating local logs. ``stdout`` emits the same JSON lines
    for a platform log collector such as Cloud Logging and creates no files.
    """

    def __init__(
        self,
        instance_id: str,
        model: str,
        directory: Path | None = None,
        *,
        destination: str = "file",
    ) -> None:
        self.instance_id = instance_id
        self.model = model
        self._salt = secrets.token_bytes(32)
        self._handler: logging.Handler | None = None
        self._logger = logging.Logger("assignment1.metadata", level=logging.INFO)
        self._logger.propagate = False
        if destination == "stdout":
            self._handler = logging.StreamHandler(sys.stdout)
            self._handler.setFormatter(logging.Formatter("%(message)s"))
            self._logger.addHandler(self._handler)
            return
        if destination != "file":
            raise ValueError("The telemetry destination must be file or stdout.")
        directory = ROOT / ".artifacts/runtime-logs" if directory is None else directory
        for path in (directory, *directory.parents):
            if path.is_symlink():
                raise ValueError("Runtime log paths must not contain symbolic links.")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        log_file = directory / "events.jsonl"
        _validate_log_targets(str(log_file), 2)
        self._handler = PrivateRotatingHandler(
            log_file, maxBytes=2_000_000, backupCount=2, encoding="ascii"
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
            "output_truncated": metrics.output_truncated if metrics else False,
            "quotation_unverified": metrics.quotation_unverified if metrics else False,
            "tool_names": metrics.tool_names if metrics else [],
            "tool_events": metrics.tool_events if metrics else [],
        }
        self._logger.info(json.dumps(record, ensure_ascii=True, separators=(",", ":")))

    def close(self) -> None:
        if self._handler is not None:
            self._handler.close()
            self._logger.removeHandler(self._handler)
            self._handler = None
