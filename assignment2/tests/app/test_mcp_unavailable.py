"""T-MCP-04 (offline part): Tavily with a bad key, an unreachable host, a server error,
and a failure in the middle of a request. The graph builds without any network call,
health reports Tavily degraded, and the turn answers with a notice (MCP-07, REL-01)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import (
    FakeTavilyServer,
    Scenario,
    fake_settings,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)

from src.graph import dependency_status
from src.mcp import TavilyMCP


def web_turn() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "latest Python release"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("tavily_search", "w", query="latest Python release"),
                        tool_call("search_corpus", "c", query="release schedule"),
                    ],
                ),
                "From the corpus only: see the release PEPs [S1].",
            ],
            "finalize": ["From the corpus only: see the release PEPs [S1]."],
        }
    )


async def run(world: Any) -> Any:
    async with world.running():
        return await world.turn("What is the latest Python release?")


def assert_degraded_answer(world: Any, result: Any, kind: str) -> None:
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.answer.startswith("From the corpus only")
    assert "Live web search (tavily_search) failed for the Research Agent" in result.answer
    event = result.of_type("mcp_tool_call")[0]
    assert event["status"] in ("unavailable", "error") and event["error_kind"] == kind
    health = dependency_status(world.deps)
    # The default test settings have no embedding key, so the overall status is degraded
    # anyway; test_m4_audit_fixes.py shows that Tavily alone makes it degraded.
    assert health["components"]["tavily_mcp"]["status"] == "degraded"
    assert health["components"]["tavily_mcp"]["state"] == "unavailable"


@pytest.mark.asyncio
async def test_graph_and_health_build_without_network(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn(), http_factory=unreachable_factory)
    status = dependency_status(world.deps)
    assert status["components"]["tavily_mcp"]["state"] == "not_checked"
    assert status["components"]["tavily_mcp"]["status"] == "unchecked"
    assert world.deps.tools.tavily.discovery_count == 0


@pytest.mark.asyncio
async def test_bad_key(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn())
    world.server.mode = "auth"
    result = await run(world)
    assert_degraded_answer(world, result, "auth")


@pytest.mark.asyncio
async def test_unreachable_host(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn(), http_factory=unreachable_factory)
    result = await run(world)
    assert_degraded_answer(world, result, "connection")


@pytest.mark.asyncio
async def test_server_error(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn())
    world.server.mode = "server_error"
    result = await run(world)
    assert_degraded_answer(world, result, "server_error")


@pytest.mark.asyncio
async def test_tool_error_result_after_discovery(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn())
    world.server.mode = "tool_error"
    result = await run(world)
    event = result.of_type("mcp_tool_call")[0]
    assert event["status"] == "error" and event["error_kind"] == "tool_error"
    assert world.deps.tools.tavily.discovery_count == 1  # discovery itself succeeded
    assert "Live web search (tavily_search) failed" in result.answer
    assert dependency_status(world.deps)["components"]["tavily_mcp"]["state"] == "degraded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "kind", "state"),
    [
        ("server_error", "server_error", "degraded"),
        ("rate_limit", "rate_limit", "degraded"),
        ("tool_error", "tool_error", "degraded"),
        ("payload_401", "auth", "unavailable"),
    ],
)
async def test_call_level_failures_after_a_successful_discovery(
    mode: str, kind: str, state: str
) -> None:
    """Review finding R2 and live failure F1: discovery succeeds, then tools/call fails."""
    server = FakeTavilyServer()
    async with server.running():
        client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
        await client.discover()
        assert client.status()["state"] == "available"
        server.mode = mode
        first = await client.call("tavily_search", {"query": "a"})
        assert first.status == "error" and first.error_kind == kind
        assert client.status()["state"] == state
        hits = len(server.request_urls)
        second = await client.call("tavily_search", {"query": "b"})
        if kind == "auth":
            # Auth failures open at once: no further request within the retry delay.
            assert second.status == "unavailable"
            assert len(server.request_urls) == hits
        else:
            # One transient blip does not disable web search; the breaker opens after
            # TRANSIENT_FAILURE_THRESHOLD failures in a row.
            assert second.status == "error"
            third = await client.call("tavily_search", {"query": "c"})
            assert third.status == "error" and client.status()["state"] == "unavailable"
            hits = len(server.request_urls)
            fourth = await client.call("tavily_search", {"query": "d"})
            assert fourth.status == "unavailable" and len(server.request_urls) == hits
        assert dependency_status_for(client) == "degraded"


@pytest.mark.asyncio
async def test_a_success_clears_the_degraded_state() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
        server.mode = "ok"
        await client.discover()
        server.mode = "server_error"
        await client.call("tavily_search", {"query": "a"})
        assert client.status()["state"] == "degraded"
        server.mode = "ok"
        outcome = await client.call("tavily_search", {"query": "b"})
        assert outcome.status == "ok"
        assert client.status()["state"] == "available"
        assert client.status()["consecutive_failures"] == 0


@pytest.mark.asyncio
async def test_hang_after_discovery_times_out_and_degrades() -> None:
    server = FakeTavilyServer()
    settings = fake_settings(tavily_call_timeout_seconds=0.3)
    async with server.running():
        client = TavilyMCP(settings, http_client_factory=server.client_factory)
        await client.discover()
        server.mode, server.hang_seconds = "hang", 2.0
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "timeout" and outcome.error_kind == "timeout"
    assert client.status()["state"] == "degraded"


def dependency_status_for(client: TavilyMCP) -> str:
    from src.graph.health import _tavily_status

    return _tavily_status(client.status()["state"])


def test_health_reports_unchecked_before_first_use() -> None:
    client = TavilyMCP(fake_settings())
    assert dependency_status_for(client) == "unchecked"


@pytest.mark.asyncio
async def test_hanging_call_times_out(tmp_path: Path) -> None:
    settings = fake_settings(tavily_call_timeout_seconds=0.3)
    world = make_world(tmp_path, web_turn(), settings=settings)
    world.server.mode = "hang"
    world.server.hang_seconds = 2.0
    result = await run(world)
    event = result.of_type("mcp_tool_call")[0]
    assert event["status"] == "timeout" and event["error_kind"] == "timeout"
    assert "Live web search" in result.answer


@pytest.mark.asyncio
async def test_missing_key_is_reported_not_configured(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn(), settings=fake_settings(tavily_api_key=None))
    result = await run(world)
    event = result.of_type("mcp_tool_call")[0]
    assert event["status"] == "unavailable" and event["error_kind"] == "configuration"
    assert world.server.request_urls == []
    status = dependency_status(world.deps)["components"]["tavily_mcp"]
    assert status["state"] == "not_configured" and status["status"] == "degraded"


@pytest.mark.asyncio
async def test_failed_discovery_is_not_retried_before_the_delay(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn(), http_factory=unreachable_factory)
    tavily = world.deps.tools.tavily
    first = await tavily.call("tavily_search", {"query": "a"})
    second = await tavily.call("tavily_search", {"query": "b"})
    assert first.status == second.status == "unavailable"
    assert tavily.discovery_count == 1
