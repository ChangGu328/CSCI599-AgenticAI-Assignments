"""Rubric audit G44 (ADR 0044): a Tavily call cut off by the agent's tool time limit
is traced as an MCP call.

Near the worker deadline the agent's tool bound drops below the Tavily call timeout,
so the agent's own `asyncio.timeout` can end a Tavily call first. Before the fix that
call was traced as a plain `tool_call` with no server or endpoint (the audit's probe
B), although the docs say every Tavily call emits `mcp_tool_call`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, fake_settings, make_world, route, tool_call


@pytest.mark.asyncio
async def test_a_tavily_call_cut_by_the_agent_limit_is_an_mcp_tool_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.agents.agent as agent_module

    # The agent's bound ends the call before the client's own 5 s call timeout.
    monkeypatch.setattr(agent_module, "TOOL_TIMEOUT_SECONDS", 0.5)
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", "recent coverage"), route("finish")],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", "w", query="python")]),
                "No web coverage could be read.",
            ],
            "finalize": ["No web coverage could be read."],
        }
    )
    world = make_world(tmp_path, scenario, settings=fake_settings())
    world.server.mode = "hang"
    world.server.hang_seconds = 3.0
    async with world.running():
        result = await world.turn("Summarize this week's Python news")
    plain = [e for e in result.of_type("tool_call") if e.get("tool") == "tavily_search"]
    assert plain == [], plain
    calls = [e for e in result.of_type("mcp_tool_call") if e.get("tool") == "tavily_search"]
    assert len(calls) == 1, result.trace
    event: dict[str, Any] = calls[0]
    assert event["agent"] == "summary"
    assert event["server"] == "tavily"
    assert event["endpoint"] == "http://fake-tavily.test/mcp/"
    assert event["status"] == "timeout"
    assert event["error_kind"] == "tool_timeout"
    assert "Live web search (tavily_search) failed for the Summary Agent" in result.answer
    assert result.of_type("turn_end")[0]["status"] == "completed"
