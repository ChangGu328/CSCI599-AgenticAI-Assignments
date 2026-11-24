"""Wire capture of the A2A client: one record per HTTP exchange, taken by httpx event hooks.

Each record keeps the JSON-RPC method name (or the GET path of the agent card), the A2A-Version
request header, the response status and the revision and process that served the response (the
spike's services name them in response headers). No body, header value or credential beyond these
is kept.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

import httpx

VERSION_HEADER = "A2A-Version"
REVISION_HEADER = "x-spike-revision"
PROCESS_HEADER = "x-spike-process"


@dataclass(frozen=True)
class Exchange:
    method: str
    a2a_version: str | None
    status: int
    revision: str | None
    process: str | None
    elapsed_ms: float


def method_of(request: httpx.Request) -> str:
    """The JSON-RPC method of a POST, or 'GET <path>' for a GET such as the agent card fetch."""
    if request.method != "POST":
        return f"{request.method} {request.url.path}"
    try:
        body = json.loads(request.content)
    except ValueError:
        return "unreadable"
    method = body.get("method") if isinstance(body, dict) else None
    return method if isinstance(method, str) else "unknown"


class WireCapture:
    def __init__(self, clock: Callable[[], float] = time.perf_counter) -> None:
        self.exchanges: list[Exchange] = []
        self._clock = clock
        self._started: dict[int, float] = {}

    async def on_request(self, request: httpx.Request) -> None:
        self._started[id(request)] = self._clock()

    async def on_response(self, response: httpx.Response) -> None:
        request = response.request
        started = self._started.pop(id(request), self._clock())
        self.exchanges.append(
            Exchange(
                method=method_of(request),
                a2a_version=request.headers.get(VERSION_HEADER),
                status=response.status_code,
                revision=response.headers.get(REVISION_HEADER),
                process=response.headers.get(PROCESS_HEADER),
                elapsed_ms=round((self._clock() - started) * 1000, 1),
            )
        )

    def hooks(self) -> dict[str, list[Callable[..., Any]]]:
        return {"request": [self.on_request], "response": [self.on_response]}

    def records(self) -> list[dict[str, Any]]:
        return [asdict(exchange) for exchange in self.exchanges]
