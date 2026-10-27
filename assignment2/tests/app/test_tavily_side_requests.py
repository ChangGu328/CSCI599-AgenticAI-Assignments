"""The Tavily client's side requests never change how a call failed (ADR 0032),
supporting T-MCP-04 (M4 part) and MCP-07.

A stateful MCP server issues session IDs, so the client also opens a GET event
stream and sends a DELETE when the session closes. A server may answer both with 405
or 429 without failing the call. Only a POST answered with 429 may fill in a status
that the MCP client lost (ADR 0031), so:

- a hang stays a timeout, and a dropped connection stays a connection failure, which
  clears the cached tools when the breaker opens (ADR 0026 rediscovery);
- a discovery timeout stays a timeout;
- a 429 on the GET stream never causes a retry;
- a 429 on a POST (here `notifications/initialized`) is still detected and retried.

Uses the labeled in-process MCP server from `test_graph_doubles.py` in stateful mode.
"""

from __future__ import annotations

from typing import Any

import pytest
from test_graph_doubles import FakeTavilyServer, fake_settings

from src.mcp import TavilyMCP


class Sleeps:
    """LABELED TEST DOUBLE: records waits instead of sleeping."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def stateful(side_status: int = 405) -> FakeTavilyServer:
    server = FakeTavilyServer(stateful=True)
    server.get_status = side_status
    server.delete_status = 405
    return server


async def ready(server: FakeTavilyServer, **settings: Any) -> tuple[TavilyMCP, Sleeps]:
    sleeps = Sleeps()
    client = TavilyMCP(
        fake_settings(**settings), http_client_factory=server.client_factory, sleep=sleeps
    )
    await client.discover()
    return client, sleeps


@pytest.mark.asyncio
@pytest.mark.parametrize("side_status", [405, 429])
async def test_a_hang_stays_a_timeout(side_status: int) -> None:
    server = stateful(side_status)
    async with server.running():
        client, sleeps = await ready(server, tavily_call_timeout_seconds=1.0)
        server.mode, server.hang_seconds = "hang", 3.0
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "timeout" and outcome.error_kind == "timeout"
    assert outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
async def test_a_dropped_connection_stays_a_connection_failure_and_clears_the_tools() -> None:
    server = stateful()
    now = {"t": 1000.0}
    async with server.running():
        sleeps = Sleeps()
        client = TavilyMCP(
            fake_settings(),
            http_client_factory=server.client_factory,
            sleep=sleeps,
            clock=lambda: now["t"],
        )
        await client.discover()
        server.read_error_methods = {"tools/call"}
        outcomes = [await client.call("tavily_search", {"query": f"q{n}"}) for n in range(3)]
        assert [(o.status, o.error_kind) for o in outcomes] == [("error", "connection")] * 3
        assert client.status()["state"] == "unavailable" and client._tools is None
        server.read_error_methods = set()
        now["t"] += fake_settings().tavily_retry_after_seconds + 1
        healed = await client.call("tavily_search", {"query": "healed"})
    assert healed.status == "ok" and client.discovery_count == 2 and sleeps.waits == []


@pytest.mark.asyncio
async def test_a_discovery_timeout_stays_a_timeout() -> None:
    server = stateful()
    server.hang_methods, server.hang_seconds = {"tools/list"}, 3.0
    async with server.running():
        client = TavilyMCP(
            fake_settings(tavily_discovery_timeout_seconds=0.5),
            http_client_factory=server.client_factory,
        )
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "unavailable" and outcome.error_kind == "timeout"
    assert client.last_discovery is not None
    assert client.last_discovery["error_kind"] == "timeout"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "status", "kind"), [("ok", "ok", None), ("tool_error", "error", "tool_error")]
)
async def test_a_429_on_the_get_stream_never_causes_a_retry(
    mode: str, status: str, kind: str | None
) -> None:
    server = stateful(429)
    async with server.running():
        client, sleeps = await ready(server)
        server.mode = mode
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == status and outcome.error_kind == kind
    assert outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
async def test_a_429_on_a_post_is_still_retried_on_a_stateful_server() -> None:
    server = stateful()
    async with server.running():
        client, sleeps = await ready(server)
        server.retry_after_header = "1"
        server.http_429_methods = {"notifications/initialized": 1}
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "ok" and outcome.attempts == 2 and sleeps.waits == [1.0]
