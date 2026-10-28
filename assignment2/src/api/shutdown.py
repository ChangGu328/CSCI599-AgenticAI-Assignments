"""Tell open chat streams that the server is shutting down (K8, ADR 0046).

On SIGTERM (Cloud Run scale-in, a revision rollout) uvicorn stops accepting
connections, waits for open responses, cancels them once
`--timeout-graceful-shutdown` has passed, and only then runs the lifespan
shutdown. An open chat stream would therefore just end, with no `error` and no
`done` frame. `ShutdownNotice` is set as soon as the signal arrives: its handler is
chained in front of the server's own handler (uvicorn's, which it then calls), so
the server still shuts down exactly as before. Each open stream then cancels its
turn (at most `cancel_seconds`, the `SHUTDOWN_CANCEL_SECONDS` setting, 3 s by
default) and ends with `error` (`server_shutting_down`) then `done`, with no further
wait, so the frames leave within about `cancel_seconds` of the signal: inside a 4 s
graceful-shutdown timeout at the default (ADR 0047). A new chat request gets HTTP
503 with the same code. The lifespan shutdown sets the notice too, as a fallback.

Signal handlers can be set only from the main thread, and only a handler the server
installed (a callable) is chained; otherwise nothing is installed and the signal
keeps its own behavior.
"""

from __future__ import annotations

import asyncio
import signal
import threading
from collections.abc import Callable
from types import FrameType
from typing import Any, Final

SHUTDOWN_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)
# Default longest wait for a stream's turn to stop before its `error` and `done` go
# out (the SHUTDOWN_CANCEL_SECONDS setting); with the frames it fits inside a 4 s
# graceful-shutdown timeout (Cloud Run allows 10 s after SIGTERM).
SHUTDOWN_CANCEL_SECONDS: Final = 3.0
SHUTDOWN_CODE: Final = "server_shutting_down"
SHUTDOWN_MESSAGE: Final = (
    "The server is restarting, so this answer was stopped. Please ask again in a moment."
)
SHUTDOWN_RETRY_AFTER_SECONDS: Final = 5


class ShutdownNotice:
    """Set once, when the server begins to shut down. Safe to set from a signal
    handler or another thread."""

    def __init__(self, cancel_seconds: float = SHUTDOWN_CANCEL_SECONDS) -> None:
        self.cancel_seconds = cancel_seconds
        self._set = False
        self._event: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.reason: str | None = None

    @property
    def is_set(self) -> bool:
        return self._set

    def _mark(self) -> None:
        if self._event is not None:
            self._event.set()

    def begin(self, reason: str) -> None:
        if self._set:
            return
        self._set, self.reason = True, reason
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._mark)

    async def wait(self) -> None:
        """Return once the notice is set."""
        if self._event is None:
            self._loop = asyncio.get_running_loop()
            self._event = asyncio.Event()
            if self._set:
                self._event.set()
        await self._event.wait()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """The loop that waiters run in (called at startup)."""
        self._loop = loop
        if self._event is None:
            self._event = asyncio.Event()
            if self._set:
                self._event.set()

    def install(self) -> Callable[[], None]:
        """Chain a handler in front of the server's SIGTERM and SIGINT handlers.
        Returns a function that restores them (if ours is still installed)."""
        if threading.current_thread() is not threading.main_thread():
            return lambda: None
        installed: dict[signal.Signals, Any] = {}
        for sig in SHUTDOWN_SIGNALS:
            previous = signal.getsignal(sig)
            if not callable(previous):
                continue  # no server handler to chain (default or ignored): leave it

            def handler(signum: int, frame: FrameType | None, _previous: Any = previous) -> None:
                self.begin(f"signal {signal.Signals(signum).name}")
                _previous(signum, frame)

            signal.signal(sig, handler)
            installed[sig] = (previous, handler)

        def restore() -> None:
            for sig, (previous, handler) in installed.items():
                if signal.getsignal(sig) is handler:
                    signal.signal(sig, previous)

        return restore
