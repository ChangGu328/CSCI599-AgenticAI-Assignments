"""Start the run-now operator endpoint on loopback: ``python -m a3_operator``.

A setting that cannot be used is reported on standard error and replaced by its
default. A missing operator key does not stop the start: the endpoint then
answers HTTP 503 until the key is set.
"""

from __future__ import annotations

import os
import signal
import sys
import threading

from a3_operator.run_now import (
    HERMES_KEY_VARIABLE,
    MIN_OPERATOR_KEY_CHARS,
    OPERATOR_KEY_VARIABLE,
    load_settings,
)
from a3_operator.server import build_server


def main() -> int:
    settings = load_settings()
    for problem in settings.problems:
        print(f"a3-operator: configuration: {problem}", file=sys.stderr, flush=True)
    # Presence only; a key value is never printed.
    if len(os.environ.get(OPERATOR_KEY_VARIABLE) or "") < MIN_OPERATOR_KEY_CHARS:
        print(
            f"a3-operator: {OPERATOR_KEY_VARIABLE} is not set or is shorter than "
            f"{MIN_OPERATOR_KEY_CHARS} characters; every request gets HTTP 503",
            file=sys.stderr,
            flush=True,
        )
    if not os.environ.get(HERMES_KEY_VARIABLE):
        print(
            f"a3-operator: {HERMES_KEY_VARIABLE} is not set; no job can be forwarded",
            file=sys.stderr,
            flush=True,
        )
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
