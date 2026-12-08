"""Runs desk or gate under uvicorn with a drain on SIGTERM (check T-GATE-39; plan Section 5, shutdown).

On SIGTERM the server stops accepting connections and waits for the running requests, at most the graceful
timeout. Before that, the service's draining flag is set (ServiceRuntime.draining), so that a request whose
work runs in a worker thread answers within the drain grace instead of being cut, which would answer 500.
Once the server has stopped, the process leaves at once with exit code 0: a worker thread that a drained
request left running is not waited for, because its case is durable in the database and is picked up again
by the next tick (plan row A-9), while waiting for it could hold the process past the platform's stop time.

uvicorn's own run() goes through asyncio.run, which joins every worker thread of the loop's default executor
before it returns; a worker blocked on a hung dependency would then hold the process for that dependency's
whole timeout. So the loop is run here without that join, and a watchdog leaves the process shortly after
the graceful timeout whatever still runs.

Redaction (check T-SAFE-06; plan Section 6, redaction layer). Before it serves, harden() installs the log
redaction for the whole process with the service's redactor (every record of every logger, uvicorn's
access and error loggers included, is redacted when it is created, and the handlers that uvicorn configures
get the redacting filter), adds the handler of unexpected errors (HTTP 500 with a fixed text; the error is
logged, redacted) and wraps the application so that the body of every text response passes through the
redactor before it leaves.

Structured logs (check T-DEP-04). Once uvicorn has configured its loggers, serve() gives every handler the
redacting filter and then servicekit.logjson's JSON formatter, so each line on standard output and standard error
is one JSON object with severity, message, time, logger, service, build id and revision, which Cloud Logging reads
as a structured entry; the redaction still runs before the formatter.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from types import FrameType
from typing import Any

import uvicorn
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse

from .logjson import build_of, install_json_logs
from .redaction import ERROR_LOGGER, ASGIApp, RedactedResponses, Redactor, install_log_redaction

GRACEFUL_SECONDS = 8
SERVER_ERROR_TEXT = "the request failed with an unexpected error; it is logged with secrets and bank numbers removed"
SERVER_ERROR_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Unexpected error</title></head>'
    f"<body><h1>Unexpected error</h1><p>{SERVER_ERROR_TEXT}.</p></body></html>"
)
# After SIGTERM the process leaves at the latest this long after the graceful timeout.
WATCHDOG_MARGIN_SECONDS = 1.0


def leave(code: int) -> None:
    """Flushes the logs and leaves the process without joining worker threads."""
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


class DrainingServer(uvicorn.Server):
    """A uvicorn server that sets the service's draining flag when it is asked to stop."""

    def __init__(self, config: uvicorn.Config, draining: threading.Event) -> None:
        super().__init__(config)
        self._draining = draining
        self._watchdog: threading.Timer | None = None

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        self._draining.set()
        if self._watchdog is None:
            self._watchdog = threading.Timer(GRACEFUL_SECONDS + WATCHDOG_MARGIN_SECONDS, leave, args=(0,))
            self._watchdog.daemon = True
            self._watchdog.start()
        super().handle_exit(sig, frame)
        # uvicorn re-raises a captured signal once it has served, which would end the process by the signal
        # (outside a container, where the process is not PID 1) instead of by exit code 0 after the drain.
        self._captured_signals.clear()


async def server_error(request: Request, error: Exception) -> HTMLResponse | JSONResponse:
    """HTTP 500 for an error no handler caught: a fixed text, never the error's own text, which goes to the
    redacted log (uvicorn also logs the traceback, redacted, once this answer is sent)."""
    logging.getLogger(ERROR_LOGGER).error(
        "unexpected error in %s %s: %s: %s", request.method, request.url.path, type(error).__name__, error
    )
    if "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(SERVER_ERROR_PAGE, status_code=500)
    return JSONResponse({"error": "unexpected error", "reason": SERVER_ERROR_TEXT}, status_code=500)


def harden(app: Any) -> ASGIApp:
    """The application as it is served: log redaction installed for the process, the handler of unexpected
    errors added and every text response redacted (check T-SAFE-06). The redactor is the service's own
    (app.state.runtime.redactor), which holds its registered secrets; without one, the credential and bank
    shapes are still removed."""
    runtime = getattr(app.state, "runtime", None)
    redactor = getattr(runtime, "redactor", None)
    redactor = redactor if isinstance(redactor, Redactor) else Redactor()
    install_log_redaction(redactor)
    app.add_exception_handler(Exception, server_error)
    return RedactedResponses(app, redactor)


def serve(app: Any, port: int) -> None:
    """Serves the app on 0.0.0.0 and the port, then leaves the process without joining worker threads."""
    config = uvicorn.Config(
        harden(app), host="0.0.0.0", port=port, timeout_graceful_shutdown=GRACEFUL_SECONDS, log_level="info"
    )
    # uvicorn configured its loggers' handlers just now; they get the redacting filter too, then the JSON formatter.
    install_log_redaction()
    install_json_logs(build_of(app))
    server = DrainingServer(config, app.state.runtime.draining)
    factory = config.get_loop_factory()
    loop = factory() if factory is not None else asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    code = 0
    try:
        loop.run_until_complete(server.serve())
    except SystemExit as stop:  # uvicorn exits this way when it cannot start
        code = stop.code if isinstance(stop.code, int) else 1
    leave(code)
