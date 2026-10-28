"""Text a provider cannot encode never reaches it from tool output (ADR 0039 input;
ADR 0040 P10).

Test doubles: the labeled fake Tavily MCP server returns a web result with a lone
UTF-16 surrogate (as a JSON escape in real MCP output would decode), and scripted chat
models record every message they receive. A real provider SDK fails to encode such
text, and the failure would count against that provider's circuit.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import tools as agent_tools

LONE = "\ud800"


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "news"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="python news")]),
                "News [W1].",
            ],
            "finalize": ["News [W1]."],
        }
    )


def encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@pytest.mark.asyncio
async def test_a_lone_surrogate_in_a_web_result_is_replaced_before_any_model_call(
    tmp_path: Path,
) -> None:
    scenario = web_scenario()
    world = make_world(tmp_path, scenario)
    tavily = world.deps.tools.tavily
    real_call = tavily.call

    async def call_with_surrogate(tool: str, arguments: Any) -> Any:
        # As if a JSON escape for a lone surrogate arrived in the real Tavily result:
        # the MCP client decodes it into the text (the fake server cannot send one).
        outcome = await real_call(tool, arguments)
        results = [
            dataclasses.replace(r, content=r.content.replace("Recent", "Recent " + LONE))
            for r in outcome.results
        ]
        return dataclasses.replace(outcome, results=results)

    tavily.call = call_with_surrogate  # type: ignore[method-assign]
    async with world.running():
        result = await world.turn("Python news?")
    assert world.server.calls, "the web tool really ran"
    seen = [str(m.content) for call in scenario.seen["research"] for m in call]
    seen += [str(m.content) for call in scenario.seen["finalize"] for m in call]
    assert all(encodable(text) for text in seen)
    assert any("Recent \ufffd coverage" in text for text in seen)
    assert result.answer and result.state["answer_status"] != "fallback"


def test_every_text_of_a_tool_output_becomes_encodable() -> None:
    encodable_output = getattr(agent_tools, "encodable_output", None)
    assert encodable_output is not None, "no encodable_output at this revision"
    from src.mcp.tavily import WebResult

    out = agent_tools.ToolOutput(
        tool="tavily_search",
        status="ok",
        summary="a " + LONE,
        web=[WebResult(url="https://x.test/" + LONE, title=LONE, content="c" + LONE)],
        notices=[LONE],
        trace={"query": LONE, "nested": [LONE]},
    )
    clean = encodable_output(out)
    texts = [clean.summary, clean.notices[0], clean.trace["query"], clean.trace["nested"][0]]
    texts += [clean.web[0].url, clean.web[0].title, clean.web[0].content]
    assert all(encodable(text) for text in texts)
    assert out.summary == "a " + LONE  # the original is not changed
