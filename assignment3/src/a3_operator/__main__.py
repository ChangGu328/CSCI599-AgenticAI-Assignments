"""Start the run-now operator endpoint on loopback: ``python -m a3_operator``.

A setting that cannot be used is reported on standard error and replaced by its
default. A missing operator key, or one equal to the Hermes API key, is
reported and does not stop the start: until the key is set, every request that
reaches the key check is answered HTTP 503. An operator key with white space
around it is reported in one line, without the key, and is used without the
white space. On SIGTERM or SIGINT the count of refusals that were not written
as log lines is written before the process ends.
"""

from __future__ import annotations

import signal
import sys
import threading

from a3_operator.run_now import key_problems, load_settings
from a3_operator.server import build_server


def main() -> int:
    settings = load_settings()
    for problem in settings.problems:
        print(f"a3-operator: configuration: {problem}", file=sys.stderr, flush=True)
    # Presence, shape and equality only; a key value is never printed.
    for problem in key_problems():
        print(f"a3-operator: {problem}", file=sys.stderr, flush=True)
    if not settings.jobs:
        print("a3-operator: the job allow-list is empty", file=sys.stderr, flush=True)
    try:
        server = build_server(settings)
    except OSError as error:
        print(
            f"a3-operator: cannot listen on {settings.host}:{settings.port} "
            f"({type(error).__name__}, errno {error.errno})",
            file=sys.stderr,
            flush=True,
        )
        return 1

    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    serving = threading.Thread(target=server.serve_forever, name="a3-operator-http", daemon=True)
    serving.start()
    print(
        f"a3-operator: listening on {settings.host}:{server.server_address[1]} "
        f"with {len(settings.jobs)} job name(s) allowed",
        file=sys.stderr,
        flush=True,
    )
    # A timed wait, repeated, so that a signal handled on another thread is seen.
    while not stop.wait(0.5):
        pass
    server.shutdown()
    server.server_close()
    # The count of refusals that were not written as lines, if one is held.
    server.endpoint.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
