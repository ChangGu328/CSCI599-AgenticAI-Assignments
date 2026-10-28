"""Review finding B5 (faf028b review): a preamble sent with tool calls in the answer
round is not the agent's answer.

The answer round (G1, ADR 0044) keeps the tools bound but runs none of them. A model
that still asks for a tool there usually sends a short preamble with the call ("Let
me check one more source..."), as Claude does before a tool_use block. At faf028b
that preamble became the agent's answer. Now the round's text is discarded whenever
it asked for tools, and one last call without tools writes the answer from the
evidence gathered so far. Labeled doubles only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

PREAMBLE = "Let me check one more source before answering."
ANSWER = "Functions use snake_case [S1]."


def preamble_scenario(agent: str, tool: str, **args: object) -> Scenario:
    calls = [
        AIMessage(content="", tool_calls=[tool_call(tool, f"{tool}-{n}", **args)]) for n in range(3)
    ]
    late = AIMessage(content=PREAMBLE, tool_calls=[tool_call(tool, "late", **args)])
    return Scenario(
        scripts={
            "supervisor": [route(agent, "the task"), route("finish")],
            agent: [*calls, late, ANSWER],
            "finalize": [ANSWER],
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent", "tool", "args"),
    [
        ("research", "search_corpus", {"query": "naming"}),
        ("summary", "get_document", {"pep_number": 8}),
    ],
)
async def test_a_preamble_with_tool_calls_is_not_the_answer(
    tmp_path: Path, agent: str, tool: str, args: dict[str, object]
) -> None:
    scenario = preamble_scenario(agent, tool, **args)
    world = make_world(tmp_path, scenario)
    result = await world.turn("How are functions named?")
    [agent_result] = result.state["agent_results"]
    assert PREAMBLE not in str(agent_result["answer"])
    assert agent_result["answer"].startswith("Functions use snake_case")
    # Three tool rounds, the answer round (its tool call not run), then one last call
    # without tools that wrote the answer.
    assert scenario.roles().count(agent) == 5
    # The double records the tools bound to a call; only the first four had any.
    assert len(scenario.bound[agent]) == 4, "the last call had no tools bound"
    cut = [e for e in result.of_type("tool_call") if e.get("status") == "not_run"]
    assert [e["round"] for e in cut] == [4]
    assert result.state["answer_status"] == "partial"
