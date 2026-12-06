"""Structured JSON log lines for desk and gate (check T-DEP-04; the redaction of check T-SAFE-06 stays first).

Cloud Run collects what a container writes to standard output and standard error, and Cloud Logging reads a line
that is one JSON object as a structured entry: "severity" becomes the entry's severity, "time" its timestamp,
"message" its text, and the other fields stay in jsonPayload. install_json_logs gives every handler of the
process that exists once uvicorn has configured its loggers (the root logger's and uvicorn's, see
redaction.REDACTED_LOGGERS, and logging.lastResort) JsonLogFormatter, so each line is

    {"severity": "INFO", "message": "...", "time": "2026-12-05T10:00:00.000000Z", "logger": "uvicorn.access",
     "service": "desk", "build_id": "...", "revision": "..."}

written with json.dumps(ensure_ascii=True), so a line is ASCII and never holds a raw newline: a traceback is part
of the message, its line breaks escaped. The root logger gets a handler of its own on standard error (where
logging.lastResort wrote before), with the root's level left as it was (WARNING by default), so the records that
reach it are the ones that were written before, now as JSON: the handler of unexpected errors
(redaction.ERROR_LOGGER) and warnings of libraries; uvicorn's error log stays on standard error and its access log
on standard output. Python's warnings are routed through logging (logging.captureWarnings), so they are JSON lines
as well.

Redaction comes first: every handler keeps redaction.LOG_FILTER, which runs before the formatter, and the formatter
redacts the record itself again (redaction.redact_log_record is idempotent) and the assembled message with
redact_process_text, so a handler that missed the filter still writes no registered secret, credential shape or
unmasked bank number. The service, build id and revision are those of servicekit.buildinfo, the values /health
shows.

Usage: servicekit.serving.serve calls install_json_logs(build_of(app)) right after uvicorn.Config has configured
logging; uninstall_json_logs undoes it for tests. Known limit: that Cloud Run parses these lines into jsonPayload
with the severity is a property of the platform, confirmed only by a live read (evals/release/incident_drill.py).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any, ClassVar

from .buildinfo import UNKNOWN, BuildInfo
from .redaction import LOG_FILTER, REDACTED_LOGGERS, install_log_redaction, redact_log_record, redact_process_text

FIELDS = ("severity", "message", "time", "logger", "service", "build_id", "revision")
_SEVERITIES = ((logging.CRITICAL, "CRITICAL"), (logging.ERROR, "ERROR"), (logging.WARNING, "WARNING"))
_LOWER_SEVERITIES = ((logging.INFO, "INFO"), (logging.DEBUG, "DEBUG"))


def severity_of(level: int) -> str:
    """Cloud Logging's severity name for a logging level; a level below DEBUG is DEFAULT."""
    for floor, name in (*_SEVERITIES, *_LOWER_SEVERITIES):
        if level >= floor:
            return name
    return "DEFAULT"


def rfc3339(created: float) -> str:
    """A record's creation time as RFC 3339 in UTC with microseconds."""
    return datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class JsonLogFormatter(logging.Formatter):
    """Formats a record as one JSON object in Cloud Logging's structured form (see the module docstring)."""

    def __init__(self, build: BuildInfo) -> None:
        super().__init__()
        self.identity = {"service": build.service, "build_id": build.build_id, "revision": build.revision}

    def format(self, record: logging.LogRecord) -> str:
        redact_log_record(record)
        message = record.getMessage()
        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        extra = [text for text in (record.exc_text, self.formatStack(record.stack_info or "")) if text]
        line: dict[str, Any] = {
            "severity": severity_of(record.levelno),
            "message": redact_process_text("\n".join([message, *extra])),
            "time": rfc3339(record.created),
            "logger": record.name,
            **self.identity,
        }
        return json.dumps(line, ensure_ascii=True, separators=(",", ":"))


class _State:
    root_handler: logging.Handler | None = None
    # The formatter each handler had before install_json_logs, by handler identity, restored by uninstall.
    previous: ClassVar[dict[int, logging.Formatter | None]] = {}


def _handlers() -> list[logging.Handler]:
    found = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    if logging.lastResort is not None:
        found.append(logging.lastResort)
    unique: list[logging.Handler] = []
    for handler in found:
        if all(handler is not seen for seen in unique):
            unique.append(handler)
    return unique


def build_of(app: Any, env: dict[str, str] | None = None) -> BuildInfo:
    """The build of a served application (app.state.runtime.config.build), or one read from the environment with
    the service unknown when the application carries none (a test application)."""
    runtime = getattr(getattr(app, "state", None), "runtime", None)
    build = getattr(getattr(runtime, "config", None), "build", None)
    if isinstance(build, BuildInfo):
        return build
    return BuildInfo.from_env(UNKNOWN, dict(os.environ) if env is None else env)


def install_json_logs(build: BuildInfo) -> None:
    """Gives every handler of the root and uvicorn loggers, and logging.lastResort, the redacting filter and
    JsonLogFormatter; adds a standard-error handler to the root logger when it has none. Call it after uvicorn
    configured logging; calling it again replaces the formatter with one of the given build."""
    root = logging.getLogger()
    if not root.handlers and _State.root_handler is None:
        added = logging.StreamHandler(sys.stderr)
        root.addHandler(added)
        _State.root_handler = added
    # Python's warnings go through the py.warnings logger, so they are JSON lines too.
    logging.captureWarnings(True)
    install_log_redaction()
    formatter = JsonLogFormatter(build)
    for handler in _handlers():
        if LOG_FILTER not in handler.filters:
            handler.addFilter(LOG_FILTER)
        if not isinstance(handler.formatter, JsonLogFormatter):
            _State.previous[id(handler)] = handler.formatter
        handler.setFormatter(formatter)


def uninstall_json_logs() -> None:
    """Undoes install_json_logs (the formatters it replaced come back, its root handler goes), for tests."""
    for handler in _handlers():
        if isinstance(handler.formatter, JsonLogFormatter):
            handler.setFormatter(_State.previous.get(id(handler)))
    if _State.root_handler is not None:
        logging.getLogger().removeHandler(_State.root_handler)
        _State.root_handler = None
    _State.previous.clear()
    logging.captureWarnings(False)
