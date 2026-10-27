"""T-MCP-01 and T-MCP-02: the same Tavily MCP tool, `tavily_search`, is bound to the
Research and Summary agents, and both call it in one graph turn with their own
arguments. The MCP server is a labeled in-process double speaking real Streamable HTTP."""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import AGENTS
from src.mcp import SEARCH_TOOL


def test_tavily_search_is_bound_to_research_and_summary() -> None:
    bound = {name for name, spec in AGENTS.items() if SEARCH_TOOL in spec.tool_names}
    assert bound == {"research", "summary"}
    assert "tavily_extract" in AGENTS["research"].tool_names
    assert not {"tavily_search", "tavily_extract"} & set(AGENTS["data"].tool_names)


def shared_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [
                route("research", "When was Python 3.14 released, per PEP 745 and the web?"),
                route("summary", "Summarize this week's news coverage of Python 3.14."),
                route("finish"),
            ],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "r1", query="Python 3.14 release schedule"),
                        tool_call("tavily_search", "r2", query="Python 3.14 release date"),
                    ],
                ),
                "Python 3.14 shipped in October [W1].",
            ],
            "summary": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call(
                            "tavily_search",
                            "s1",
                            query="Python 3.14 news coverage",
                            topic="news",
                            time_range="week",
                        )
                    ],
                ),
                "Overview: coverage is positive [W3].\n- Free threading is highlighted [W2].",
            ],
            "finalize": ["Released in October [W1]; coverage is positive [W3][W2]."],
        }
    )


@pytest.mark.asyncio
async def test_both_agents_call_tavily_search_in_different_contexts(tmp_path: Path) -> None:
    world = make_world(tmp_path, shared_scenario())
    async with world.running():
        result = await world.turn("When did 3.14 come out, and what does the news say?")
    calls = result.of_type("mcp_tool_call")
    by_agent = {event["agent"]: event for event in calls}
    assert set(by_agent) == {"research", "summary"}
    assert {event["tool"] for event in calls} == {"tavily_search"}
    assert by_agent["research"]["arguments"] == {"query": "Python 3.14 release date"}
    assert by_agent["summary"]["arguments"] == {
        "query": "Python 3.14 news coverage",
        "topic": "news",
        "time_range": "week",
    }
    assert all(event["status"] == "ok" and event["server"] == "tavily" for event in calls)
    # The server really received both calls, each with its own arguments.
    assert [(tool, args["query"]) for tool, args in world.server.calls] == [
        ("tavily_search", "Python 3.14 release date"),
        ("tavily_search", "Python 3.14 news coverage"),
    ]
    # One discovery serves both agents.
    assert world.deps.tools.tavily.discovery_count == 1
    web = [s for s in result.state["sources"] if s["kind"] == "web"]
    # The page both searches returned keeps the marker it got first (W2).
    assert [(s["marker"], s["agent"], s["url"]) for s in web] == [
        ("W1", "research", "https://news.example.org/1"),
        ("W2", "research", "https://blog.example.org/post"),
        ("W3", "summary", "https://news.example.org/2"),
    ]
    assert {c["marker"] for c in result.state["citations"]} == {"W1", "W2", "W3"}
    summary = next(r for r in result.state["agent_results"] if r["agent"] == "summary")
    assert summary["markers"] == ["W3", "W2"] and summary["invalid_markers"] == []
