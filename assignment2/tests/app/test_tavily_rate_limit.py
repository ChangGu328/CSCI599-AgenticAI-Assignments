"""The bounded Tavily HTTP 429 retry (ADR 0030), supporting T-MCP-04 (M4 part),
MCP-07, and T-SEC-03.

A `tools/call` that gets HTTP 429, as an HTTP status or inside a successful tool
result, is retried once after Retry-After or a short backoff, never past the call
limit or the tool call's deadline. A call counts once toward the breaker. No other
status is retried, and the retry path never shows the key.

Uses the labeled in-process MCP server from `test_graph_doubles.py`; waits go
through a recording fake sleep unless a test says otherwise.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError
from test_graph_doubles import (
    SENTINEL,
    FakeTavilyServer,
    Scenario,
    fake_settings,
    make_world,
    route,
    tool_call,
)

from src.config import Settings
from src.graph import dependency_status
from src.mcp import TavilyMCP
from src.mcp.tavily import (
    MIN_RETRY_SECONDS,
    RATE_LIMIT_BACKOFF_SECONDS,
    TOOL_CALL_DEADLINE,
    TRANSIENT_FAILURE_THRESHOLD,
    retry_after_seconds,
)


class Sleeps:
    """LABELED TEST DOUBLE: records waits instead of sleeping."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


async def ready_client(server: FakeTavilyServer, **settings: Any) -> tuple[TavilyMCP, Sleeps]:
    sleeps = Sleeps()
    client = TavilyMCP(
        fake_settings(**settings), http_client_factory=server.client_factory, sleep=sleeps
    )
    await client.discover()
    return client, sleeps


@pytest.mark.asyncio
@pytest.mark.parametrize(("header", "wait"), [("1", 1.0), (None, RATE_LIMIT_BACKOFF_SECONDS)])
async def test_an_http_429_then_success_is_retried_once(header: str | None, wait: float) -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server)
        server.http_429_left, server.retry_after_header = 1, header
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "ok" and outcome.results
    assert outcome.attempts == 2 and outcome.waited_seconds == wait
    assert sleeps.waits == [wait]
    # A 429 retried successfully counts as no failure.
    assert client.status()["state"] == "available"
    assert client.status()["consecutive_failures"] == 0


@pytest.mark.asyncio
async def test_a_429_inside_a_successful_result_is_retried() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server)
        server.payload_errors_left, server.payload_retry_after = 1, 2
        outcome = await client.call("tavily_search", {"query": "a"})
        assert outcome.status == "ok" and outcome.attempts == 2 and sleeps.waits == [2.0]
        server.payload_errors_left = 2
        twice = await client.call("tavily_search", {"query": "b"})
    assert twice.status == "error" and twice.error_kind == "rate_limit" and twice.attempts == 2
    assert client.status()["consecutive_failures"] == 1


@pytest.mark.asyncio
async def test_two_429s_are_one_failure_toward_the_breaker() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server)
        server.http_429_left = 2 * TRANSIENT_FAILURE_THRESHOLD
        states = []
        for n in range(TRANSIENT_FAILURE_THRESHOLD):
            outcome = await client.call("tavily_search", {"query": f"q{n}"})
            assert outcome.status == "error" and outcome.error_kind == "rate_limit"
            assert outcome.attempts == 2
            states.append((client.status()["state"], client.status()["consecutive_failures"]))
    assert states == [("degraded", 1), ("degraded", 2), ("unavailable", 3)]
    assert len(sleeps.waits) == TRANSIENT_FAILURE_THRESHOLD


@pytest.mark.asyncio
async def test_no_wait_past_the_tool_call_deadline() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server, tavily_call_timeout_seconds=30.0)
        server.http_429_left, server.retry_after_header = 1, "5"
        token = TOOL_CALL_DEADLINE.set(time.monotonic() + 3.0)
        try:
            outcome = await client.call("tavily_search", {"query": "a"})
        finally:
            TOOL_CALL_DEADLINE.reset(token)
    assert outcome.status == "error" and outcome.error_kind == "rate_limit"
    assert outcome.attempts == 1 and outcome.waited_seconds == 0.0
    assert sleeps.waits == []


HTTP_DATE_FIVE_MINUTES_AHEAD = "http-date-five-minutes-ahead"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header", "settings"),
    [
        # Longer than the call limit leaves for a retry (5 s limit in the test settings).
        ("4", {}),
        # Longer than TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS.
        ("12", {"tavily_call_timeout_seconds": 30.0}),
        # An HTTP date further away than the maximum wait. It is written when the test
        # runs, not at collection: a slow run once reached this case more than five
        # minutes after collection, when that date had passed.
        (HTTP_DATE_FIVE_MINUTES_AHEAD, {"tavily_call_timeout_seconds": 30.0}),
    ],
)
async def test_a_retry_after_that_does_not_fit_is_not_waited(
    header: str, settings: dict[str, Any]
) -> None:
    if header == HTTP_DATE_FIVE_MINUTES_AHEAD:
        header = format_datetime(datetime.now(UTC) + timedelta(minutes=5), usegmt=True)
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server, **settings)
        server.http_429_left, server.retry_after_header = 1, header
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "error" and outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "script",
    [
        {"mode": "server_error"},
        {"mode": "payload_401"},
        {"payload_errors_left": 1, "payload_status": 432},
        {"payload_errors_left": 1, "payload_status": 503},
    ],
)
async def test_no_other_status_is_retried(script: dict[str, Any]) -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server)
        for name, value in script.items():
            setattr(server, name, value)
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "error" and outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
async def test_retries_can_be_turned_off() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, sleeps = await ready_client(server, tavily_rate_limit_retries=0)
        server.http_429_left = 1
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "error" and outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
async def test_an_open_breaker_reports_no_attempt() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client, _ = await ready_client(server)
        server.mode = "payload_401"
        await client.call("tavily_search", {"query": "a"})
        blocked = await client.call("tavily_search", {"query": "b"})
    assert blocked.status == "unavailable" and blocked.attempts == 0


def test_retry_after_values() -> None:
    assert retry_after_seconds("3") == 3.0
    assert retry_after_seconds(2) == 2.0
    assert retry_after_seconds("-4") == 0.0
    assert retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    future = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 25.0 < (retry_after_seconds(future) or 0.0) <= 30.0
    for value in ("soon", True, None, [3]):
        assert retry_after_seconds(value) is None


def test_settings_bound_the_retry() -> None:
    defaults = Settings.model_construct()
    assert defaults.tavily_rate_limit_retries == 1
    assert defaults.tavily_rate_limit_max_wait_seconds < defaults.tavily_call_timeout_seconds
    with pytest.raises(ValidationError):
        Settings(_env_file=None, tavily_rate_limit_retries=2)  # type: ignore[call-arg]
    # A configuration that was valid before ADR 0030 stays valid; the wait is capped at
    # run time instead, so the retry still fits in the call timeout (ADR 0031).
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, tavily_call_timeout_seconds=5, tavily_rate_limit_max_wait_seconds=10
    )
    assert TavilyMCP(settings)._max_wait() == 5 - MIN_RETRY_SECONDS


@pytest.mark.asyncio
async def test_a_graph_turn_retries_a_429_and_never_shows_the_key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "latest Python release"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[tool_call("tavily_search", "w", query="latest Python release")],
                ),
                "Python 3.15 is the newest release [W1].",
            ],
            "finalize": ["Python 3.15 is the newest release [W1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    caplog.set_level(logging.DEBUG)
    async with world.running():
        await world.deps.tools.tavily.discover()
        world.server.http_429_left, world.server.retry_after_header = 1, "0.1"
        result = await world.turn("What is the newest Python release?")
    [call] = result.of_type("mcp_tool_call")
    assert call["status"] == "ok" and call["attempts"] == 2 and call["waited_seconds"] == 0.1
    assert result.state["agent_errors"] == []
    assert "Notes:" not in result.answer
    assert result.of_type("turn_end")[0]["status"] == "completed"
    # The key appears only in the request URLs the fake server saw, never in output.
    assert any(SENTINEL in url for url in world.server.request_urls)
    for text in (
        json.dumps(result.items, default=str),
        json.dumps(result.state, default=str),
        json.dumps(dependency_status(world.deps), default=str),
        caplog.text,
    ):
        assert SENTINEL not in text
