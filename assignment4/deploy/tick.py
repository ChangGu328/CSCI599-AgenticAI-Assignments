"""The Compose tick driver: the local stand-in for the two Cloud Scheduler jobs (plan Section 5).

On an interval it sends POST /internal/tick to each target, desk and gate, with the tick edge's
shared secret as a bearer token (ADR 0014: a shared secret stands in for the scheduler's identity
token under Docker Compose). It logs one JSON line per call, with the target, the status and the
time taken, never the secret. A failed call is logged and tried again at the next interval; the
driver never stops on one.

The image of the tick container carries this file as src/tick/__main__.py (deploy/build_context.py)
and runs it with python -m tick. It uses the standard library only and imports nothing from the
deploy package, so that it runs alone in its image.

Environment:
    A4_TICK_TARGETS            comma-separated base URLs, such as http://desk:8080,http://gate:8080
    A4_TICK_INTERVAL_SECONDS   seconds between rounds, 5 to 3600 (default 60)
    A4_EDGE_SECRET_TICK        the tick edge's shared secret
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import FrameType

TICK_PATH = "/internal/tick"
# The header of the shared edge secret that servicekit.identity checks under Compose (EDGE_TOKEN_HEADER there).
EDGE_TOKEN_HEADER = "x-a4-edge-token"
DEFAULT_INTERVAL = 60
MIN_INTERVAL = 5
MAX_INTERVAL = 3600
TIMEOUT_SECONDS = 30.0

# (url, headers, body) -> HTTP status; raises OSError (urllib's errors included) when no answer came.
Sender = Callable[[str, Mapping[str, str], bytes], int]


@dataclass(frozen=True)
class TickSettings:
    targets: tuple[str, ...]
    interval: int
    secret: str
    problems: tuple[str, ...]


def read_settings(env: Mapping[str, str]) -> TickSettings:
    problems: list[str] = []
    targets = tuple(item.strip().rstrip("/") for item in env.get("A4_TICK_TARGETS", "").split(",") if item.strip())
    good = tuple(target for target in targets if target.startswith(("http://", "https://")))
    if len(good) != len(targets) or not good:
        problems.append("A4_TICK_TARGETS must list one or more http or https base URLs")
    raw = env.get("A4_TICK_INTERVAL_SECONDS", "").strip()
    interval = DEFAULT_INTERVAL
    if raw:
        try:
            interval = min(max(int(raw), MIN_INTERVAL), MAX_INTERVAL)
        except ValueError:
            problems.append(f"A4_TICK_INTERVAL_SECONDS is not an integer; using {DEFAULT_INTERVAL}")
    secret = env.get("A4_EDGE_SECRET_TICK", "")
    if not secret:
        problems.append("A4_EDGE_SECRET_TICK is absent; the ticks are sent without a token and will be refused")
    return TickSettings(good, interval, secret, tuple(problems))


def urllib_sender(url: str, headers: Mapping[str, str], body: bytes) -> int:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:  # an answer with an error status is still an answer
        return int(error.code)


def tick_once(settings: TickSettings, send: Sender = urllib_sender) -> list[dict[str, object]]:
    """One round: one POST per target. Returns one log record per call, without the secret."""
    headers = {"Content-Type": "application/json"}
    if settings.secret:
        headers[EDGE_TOKEN_HEADER] = settings.secret
    records: list[dict[str, object]] = []
    for target in settings.targets:
        url = target + TICK_PATH
        started = time.monotonic()
        record: dict[str, object] = {"event": "tick", "target": url}
        try:
            record["status"] = send(url, headers, b"{}")
        except OSError as error:
            record["status"] = None
            record["error"] = type(error).__name__
        record["ms"] = round((time.monotonic() - started) * 1000)
        record["at_utc"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        records.append(record)
    return records


def run(settings: TickSettings, stop: threading.Event, send: Sender = urllib_sender) -> None:
    for problem in settings.problems:
        print(json.dumps({"event": "tick-config", "problem": problem}), flush=True)
    while not stop.is_set():
        for record in tick_once(settings, send):
            print(json.dumps(record), flush=True)
        stop.wait(settings.interval)


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    settings = read_settings(os.environ)
    stop = threading.Event()

    def on_signal(signum: int, frame: FrameType | None) -> None:
        del signum, frame
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    if not settings.targets:
        print(json.dumps({"event": "tick-config", "problem": "no target; nothing to tick"}), flush=True)
        stop.wait()
        return 0
    run(settings, stop)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
