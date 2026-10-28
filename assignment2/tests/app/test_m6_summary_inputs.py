"""Rubric audit G70/G78 (owner decision 2026-10-27T23:45:48Z, ADR 0044): the Summary
Agent summarizes a web page the user gives and text the user pastes.

Before the fix the Summary Agent had no `tavily_extract` (only the Research Agent
did), and its prompt barred summarizing anything not read with a tool, so "Summarize
this page: <URL>" and "Summarize the following text: ..." had no tool path. Now the
Summary Agent reads the page through the same shared Tavily MCP client (discovery,
redaction, breaker, `mcp_tool_call` tracing) and cites it as [W#]; pasted text is
summarized without a tool and attributed to the user's text. The supervisor's
routing rule 2 names both cases. Labeled test doubles only; real routing is checked
in the M6 local live run (run 2, GT-16 and GT-17).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents.agent import AGENTS
from src.agents.prompts import SUMMARY_PROMPT
from src.graph.supervisor import SUPERVISOR_PROMPT

PAGE = "https://docs.example.org/tutorial/venv.html"
PASTED = (
    "Summarize the following text: Our team reviews every change before it merges. "
    "Reviews look at tests first, then naming, then documentation. A change with no "
    "test is sent back."
)


def test_the_summary_agent_has_the_extract_tool_and_both_rules() -> None:
    assert "tavily_extract" in AGENTS["summary"].tool_names
    assert "tavily_extract" in SUMMARY_PROMPT
    assert "text the user pasted into this message" in SUMMARY_PROMPT
    assert "(your text)" in SUMMARY_PROMPT
    assert "a web page the user gives by URL, text the user pastes" in SUPERVISOR_PROMPT


@pytest.mark.asyncio
async def test_a_given_url_is_read_and_cited_as_a_web_source(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", f"summarize the page {PAGE}"), route("finish")],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("tavily_extract", "x", urls=[PAGE])]),
                "The page explains virtual environments [W1].",
            ],
            "finalize": ["The page explains virtual environments [W1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    async with world.running():
        result = await world.turn(f"Summarize this page: {PAGE}")
    [call] = [e for e in result.of_type("mcp_tool_call") if e["tool"] == "tavily_extract"]
    assert call["agent"] == "summary" and call["status"] == "ok"
    assert call["server"] == "tavily" and call["endpoint"] == "http://fake-tavily.test/mcp/"
    assert ("tavily_extract", {"urls": [PAGE]}) in world.server.calls
    assert [(c["marker"], c["url"], c["agent"]) for c in result.state["citations"]] == [
        ("W1", PAGE, "summary")
    ]
    [summary] = result.state["agent_results"]
    assert summary["status"] == "ok"
    assert result.state["answer_status"] == "answered"


@pytest.mark.asyncio
async def test_pasted_text_is_summarized_and_attributed_to_the_user(tmp_path: Path) -> None:
    answer = (
        "The text describes a review process.\n"
        "- Every change is reviewed before it merges (your text).\n"
        "- A change without a test is sent back (your text)."
    )
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", "summarize the pasted text"), route("finish")],
            "summary": [answer],
            "finalize": [answer],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn(PASTED)
    [summary] = result.state["agent_results"]
    assert summary["status"] == "ok", summary
    assert summary["tools_used"] == []
    assert result.state["answer_status"] == "answered"
    assert "Notes:" not in result.answer
    assert "(your text)" in result.answer
    # The pasted text reached the agent in its prompt.
    assert "A change with no test is sent back." in str(scenario.seen["summary"][0][-1].content)
