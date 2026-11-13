"""Start the routing proxy: ``python -m a3_router``.

Reads settings from the environment, starts the local health probe and serves
until SIGTERM or SIGINT. A setting that cannot be used is reported on standard
error and replaced by its default; it never stops the start.
"""

from __future__ import annotations

import signal
import sys
import threading
from collections.abc import Callable

from a3_router.config import Settings, load_settings
from a3_router.server import build_server
from a3_router.state import HealthProber, RouterState
from a3_router.upstreams import probe_local


def build_prober(
    settings: Settings,
    state: RouterState,
    probe: Callable[[], bool] | None = None,
    wait: Callable[[float], bool] | None = None,
) -> HealthProber:
    """The health prober exactly as the running process uses it.

    Every number comes from the settings. ``probe`` and ``wait`` exist so that a
    test can time this same object on a fake clock.
    """
    return HealthProber(
        state,
        probe if probe is not None else (lambda: probe_local(settings)),
        settings.probe_interval_seconds,
        settings.probe_failure_threshold,
        settings.probe_retry_seconds,
        wait,
    )


def main() -> int:
    settings = load_settings()
    for problem in settings.problems:
        print(f"a3-router: configuration: {problem}", file=sys.stderr, flush=True)
    try:
        server = build_server(settings)
    except OSError as error:
        print(
            f"a3-router: cannot listen on {settings.host}:{settings.port} "
            f"({type(error).__name__}, errno {error.errno})",
            file=sys.stderr,
            flush=True,
        )
        return 1

    prober = build_prober(settings, server.service.state)
    prober.start()

    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    serving = threading.Thread(target=server.serve_forever, name="a3-router-http", daemon=True)
    serving.start()
    port = server.server_address[1]
    print(
        f"a3-router: listening on {settings.host}:{port} build {settings.build_id}",
        file=sys.stderr,
    )
    sys.stderr.flush()

    # A timed wait, repeated: an untimed wait is left only when the signal lands
    # on this thread, and the kernel may hand it to another one. Then the handler
    # never runs and the process ignores SIGTERM until it is killed.
    while not stop.wait(0.5):
        pass
    prober.stop(wait=False)
    server.shutdown()
    # Closing the server also writes the flush line of every turn still open.
    server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
