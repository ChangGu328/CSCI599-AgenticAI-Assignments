"""T-MCP-04 (offline part): Tavily with a bad key, an unreachable host, a server error,
and a failure in the middle of a request. The graph builds without any network call,
health reports Tavily degraded, and the turn answers with a notice (MCP-07, REL-01)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import (
    Scenario,
    fake_settings,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)

from src.graph import dependency_status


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
    assert health["status"] == "degraded"
    assert health["components"]["tavily_mcp"]["status"] == "degraded"
    assert health["components"]["tavily_mcp"]["state"] == "unavailable"


@pytest.mark.asyncio
async def test_graph_and_health_build_without_network(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn(), http_factory=unreachable_factory)
    status = dependency_status(world.deps)
    assert status["components"]["tavily_mcp"]["state"] == "not_checked"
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
async def test_failure_in_the_middle_of_a_request(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_turn())
    world.server.mode = "tool_error"
    result = await run(world)
    event = result.of_type("mcp_tool_call")[0]
    assert event["status"] == "error" and event["error_kind"] == "tool_error"
    assert world.deps.tools.tavily.discovery_count == 1  # discovery itself succeeded
    assert "Live web search (tavily_search) failed" in result.answer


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
