"""Start the Google broker: ``python -m a3_broker``.

Reads its settings from the environment, listens on loopback and serves until
SIGTERM or SIGINT. A missing key, owner, allowlist or credential file never
stops the start: the broker listens anyway and answers ``not_configured`` (or
the refusal that fits) per call, so the agent keeps running and can say what
is missing.

It writes one JSON line per call to standard output: operation name, outcome,
error code, HTTP status and latency. Never an argument and never a value.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, TextIO

from a3_assistant.common import Transport, urllib_transport
from a3_broker import COMPONENT
from a3_broker.server import make_server
from a3_broker.service import CLIENT_FILE_ENV, TOKEN_FILE_ENV, build_broker

PORT_ENV = "A3_BROKER_PORT"
DEFAULT_PORT = 8765
HOST = "127.0.0.1"


class _JsonLines:
    """Writes one JSON object per line. A failing stream never raises to the caller."""

    def __init__(self, out: TextIO) -> None:
        self._out = out
        self._lock = threading.Lock()

    def write(self, event: str, fields: Mapping[str, Any]) -> None:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "component": COMPONENT,
            "event": event,
            **fields,
        }
        try:
            line = json.dumps(record, ensure_ascii=True, sort_keys=True)
            with self._lock:
                self._out.write(line + "\n")
                self._out.flush()
        except (OSError, TypeError, ValueError):
            return


def read_port(env: Mapping[str, str]) -> tuple[int, bool]:
    """The port to listen on and whether the configured value was usable."""
    raw = env.get(PORT_ENV, "")
    raw = raw.strip() if isinstance(raw, str) else ""
    if not raw:
        return DEFAULT_PORT, True
    # isdecimal alone would accept digits of other scripts; int() takes them too.
    if raw.isascii() and raw.isdecimal() and int(raw) <= 65535:
        return int(raw), True
    return DEFAULT_PORT, False


def serve(
    env: Mapping[str, str],
    *,
    out: TextIO,
    stop: threading.Event,
    ready: Callable[[int], None] | None = None,
    transport: Transport = urllib_transport,
) -> int:
    """Run the broker until ``stop`` is set. Returns the process exit status."""
    log = _JsonLines(out)
    port, port_ok = read_port(env)
    if not port_ok:
        # The name of the variable only, never what it held.
        log.write("config_problem", {"variable": PORT_ENV, "using_default": True})
    broker = build_broker(env, transport=transport)
    try:
        server = make_server(broker, HOST, port, log=lambda record: log.write("call", record))
    except OSError as error:
        log.write("cannot_listen", {"port": port, "error": type(error).__name__})
        return 1
    log.write(
        "start",
        {
            "port": server.server_address[1],
            "key_configured": broker.config.key_configured,
            "owner_configured": bool(broker.config.owner_user_id),
            # True when approvals must come from one chat (by default the
            # owner's private chat). A flag only, never the identifier.
            "owner_chat_checked": bool(broker.config.owner_chat_id),
            "allowlist_size": len(broker.config.allowlist),
            "allowlist_ignored_entries": broker.config.allowlist.ignored_entries,
            "google_files_named": all(
                isinstance(env.get(name), str) and str(env.get(name)).strip()
                for name in (CLIENT_FILE_ENV, TOKEN_FILE_ENV)
            ),
        },
    )
    # A short poll interval keeps a stop request from waiting half a second.
    serving = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.1},
        name="a3-broker-http",
        daemon=True,
    )
    serving.start()
    try:
        if ready is not None:
            ready(int(server.server_address[1]))
        stop.wait()
    finally:
        server.shutdown()
        server.server_close()
        serving.join(timeout=5.0)
        log.write("stop", {})
    return 0


def main() -> int:
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    return serve(os.environ, out=sys.stdout, stop=stop)


if __name__ == "__main__":
    raise SystemExit(main())
