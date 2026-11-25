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

GRACEFUL_SECONDS = 8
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


def serve(app: Any, port: int) -> None:
    """Serves the app on 0.0.0.0 and the port, then leaves the process without joining worker threads."""
    config = uvicorn.Config(
        app, host="0.0.0.0", port=port, timeout_graceful_shutdown=GRACEFUL_SECONDS, log_level="info"
    )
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
