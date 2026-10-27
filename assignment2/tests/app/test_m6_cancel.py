"""Stop during a Tavily call over a stateful MCP session (final-review R7, ADR 0040
P5), and the bound on the closing DELETE of a stateful session (M4 input, P6).

Test doubles: the labeled in-process FakeTavilyServer in stateful mode (session IDs,
so the client sends a closing DELETE) and scripted chat models. The tool handler
hangs, as a slow web search would; the turn is cancelled while it runs, as a Stop or
a dropped connection does.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import FakeTavilyServer, Scenario, make_world, route, tool_call

from src.mcp.tavily import CLOSE_SECONDS

HANG_SECONDS = 6.0


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "news"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="python news")]),
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="more news")]),
                "News [W1].",
            ],
            "finalize": ["News [W1]."],
        }
    )


@pytest.mark.asyncio
async def test_stop_during_a_stateful_tool_call_starts_no_more_work_and_ends_quickly(
    tmp_path: Path,
) -> None:
    server = FakeTavilyServer(stateful=True)
    scenario = web_scenario()
    world = make_world(tmp_path, scenario, http_factory=server.client_factory)
    world.server = server
    started = asyncio.Event()
    original = server._answer

    async def hanging(tool: Any, args: Any) -> Any:
        started.set()
        await asyncio.sleep(HANG_SECONDS)
        return await original(tool, args)

    server._answer = hanging  # type: ignore[method-assign]
    async with world.running():
        turn = asyncio.create_task(world.turn("Python news?", session="session-cancel-1"))
        await asyncio.wait_for(started.wait(), 10)
        research_calls = scenario.roles().count("research")
        left = time.monotonic()
        turn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await turn
        stopped_after = time.monotonic() - left
        # Give an absorbed cancellation time to show itself (the old behavior started
        # the next model call once the hung call and its DELETE finished).
        await asyncio.sleep(HANG_SECONDS - stopped_after + 0.5)
    assert scenario.roles().count("research") == research_calls  # R7: no new model call
    assert stopped_after < 5.0  # the turn stops within the session's cancel bound


@pytest.mark.asyncio
async def test_a_slow_closing_delete_is_bounded_over_a_real_socket() -> None:
    """The closing DELETE of a stateful session answers after 8 s; over a real loopback
    socket (where httpx timeouts apply) the call ends within the close bound (P6)."""
    import uvicorn
    from pydantic import SecretStr
    from test_api_doubles import free_port
    from test_graph_doubles import SENTINEL, fake_settings

    from src.mcp.tavily import SEARCH_TOOL, TavilyMCP

    server = FakeTavilyServer(stateful=True)

    async def slow_delete(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope.get("method") == "DELETE":
            await asyncio.sleep(8.0)
        await server.asgi(scope, receive, send)

    port = free_port()
    config = uvicorn.Config(
        slow_delete, host="127.0.0.1", port=port, lifespan="off", log_level="warning"
    )
    web = uvicorn.Server(config)
    settings = fake_settings(
        tavily_api_key=SecretStr(SENTINEL),
        tavily_mcp_url=f"http://127.0.0.1:{port}/mcp/",
        tavily_call_timeout_seconds=6.0,
    )
    tavily = TavilyMCP(settings)
    async with server.running():
        task = asyncio.create_task(web.serve())
        try:
            while not web.started:
                await asyncio.sleep(0.02)
            await tavily.discover()
            started = time.monotonic()
            outcome = await tavily.call(SEARCH_TOOL, {"query": "python news"})
            elapsed = time.monotonic() - started
        finally:
            web.should_exit = True
            await task
    assert outcome.status == "ok"
    assert elapsed < CLOSE_SECONDS + 1.5, elapsed
