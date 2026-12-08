"""Runs the counterparty service: `python -m counterparty` (PYTHONPATH=src), on 0.0.0.0 and the port in PORT.

Before it serves, the log redaction is installed for the process and the pages and error answers are redacted
(counterparty.redaction.harden; check T-SAFE-06); the handlers that uvicorn configures get the redacting filter
once they exist.

Structured logs (check T-DEP-04): then every handler of the root and uvicorn loggers, and logging.lastResort,
gets JsonLogFormatter, so each line on standard output and standard error is one JSON object in Cloud Logging's
structured form: severity, message (a traceback included, its line breaks escaped), time (RFC 3339 UTC), logger,
service, build_id and revision, the last three as /health shows them (counterparty.app.BuildIdentity). Lines are
written with json.dumps(ensure_ascii=True). The root logger gets a standard-error handler when it has none, with
its level left as it was, so the records written before (the handler of unexpected errors, library warnings) are
the ones written now; Python's warnings go through logging (logging.captureWarnings). Redaction stays first: the
redacting filter runs before the formatter, and the formatter redacts the record and the assembled message again.
serve() is the launcher's whole sequence, so a test can run it with an application of its own. This code is
counterparty's own: it shares none with desk, gate or servicekit (check T-A2A-02), so servicekit.logjson is not
imported. That Cloud Run parses the lines into jsonPayload with the severity is confirmed only by a live read
(evals/release/incident_drill.py).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import uvicorn

from .app import SERVICE, BuildIdentity, create_app
from .redaction import (
    LOG_FILTER,
    REDACTED_LOGGERS,
    harden,
    install_log_redaction,
    redact_log_record,
    redact_process_text,
)

_LEVELS = (
    (logging.CRITICAL, "CRITICAL"),
    (logging.ERROR, "ERROR"),
    (logging.WARNING, "WARNING"),
    (logging.INFO, "INFO"),
    (logging.DEBUG, "DEBUG"),
)


def severity(level: int) -> str:
    """Cloud Logging's severity name for a logging level; below DEBUG it is DEFAULT."""
    return next((name for floor, name in _LEVELS if level >= floor), "DEFAULT")


class JsonLogFormatter(logging.Formatter):
    """One JSON object per record: severity, message, time, logger, service, build_id and revision."""

    def __init__(self, identity: BuildIdentity) -> None:
        super().__init__()
        self.identity = {"service": SERVICE, "build_id": identity.build_id, "revision": identity.revision}

    def format(self, record: logging.LogRecord) -> str:
        redact_log_record(record)
        if record.exc_info and not record.exc_text:
            record.exc_text = self.formatException(record.exc_info)
        parts = [record.getMessage(), record.exc_text or "", self.formatStack(record.stack_info or "")]
        line: dict[str, Any] = {
            "severity": severity(record.levelno),
            "message": redact_process_text("\n".join(part for part in parts if part)),
            "time": datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            "logger": record.name,
            **self.identity,
        }
        return json.dumps(line, ensure_ascii=True, separators=(",", ":"))


def install_json_logs(env: Mapping[str, str], started_at: datetime | None = None) -> logging.Handler | None:
    """Gives every handler of the root and uvicorn loggers, and logging.lastResort, the redacting filter and the
    JSON formatter of the build in env; returns the standard-error handler it added to the root logger, if any."""
    added: logging.Handler | None = None
    root = logging.getLogger()
    if not root.handlers:
        added = logging.StreamHandler(sys.stderr)
        root.addHandler(added)
    # Python's warnings go through the py.warnings logger, so they are JSON lines too.
    logging.captureWarnings(True)
    install_log_redaction(env)
    formatter = JsonLogFormatter(BuildIdentity.from_env(env, started_at or datetime.now(UTC)))
    handlers = [handler for name in REDACTED_LOGGERS for handler in logging.getLogger(name).handlers]
    for handler in [*handlers, *([logging.lastResort] if logging.lastResort is not None else [])]:
        if LOG_FILTER not in handler.filters:
            handler.addFilter(LOG_FILTER)
        handler.setFormatter(formatter)
    return added


def serve(app: Any, port: int, env: Mapping[str, str]) -> None:
    """Serves the app, hardened, on 0.0.0.0 and the port with redacted JSON logs; exits with code 3 when the server
    cannot start (uvicorn.run's exit code then)."""
    # uvicorn stops on SIGTERM after in-flight requests finish, within the graceful timeout.
    config = uvicorn.Config(harden(app, env), host="0.0.0.0", port=port, timeout_graceful_shutdown=8, log_level="info")
    install_log_redaction(env)
    install_json_logs(env)
    server = uvicorn.Server(config)
    server.run()
    if not server.started:
        sys.exit(3)


if __name__ == "__main__":
    raw = os.environ.get("PORT", "8080")
    serve(create_app(), int(raw) if raw.isdigit() else 8080, os.environ)
