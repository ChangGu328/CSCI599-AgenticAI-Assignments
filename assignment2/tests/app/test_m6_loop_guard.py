"""Rubric audit G1/G68 (owner decision 2026-10-27T23:45:48Z, ADR 0044): using every
tool round is not a failure.

Before the fix, an agent that used all 3 tool rounds and then answered got a
loop-guard notice, a Notes line naming AGENT_MAX_TOOL_ROUNDS, and answer_status
"partial"; the page's own real-time example ended that way in both M5 live runs. Now
the answer round keeps the tools bound but runs nothing it asks for: an agent that
simply answers ends "answered" with no loop-guard Notes, and only a request the guard
really cuts is disclosed (ADR 0025).

Acceptance check with labeled doubles that use all 3 rounds and then answer: the
page's real-time example and ordinary corpus, summary, and data queries.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

REALTIME_EXAMPLE = "What is new in the latest Python release?"


def three_rounds_then_answer(agent: str, tool: str, answer: str, **args: Any) -> Scenario:
    calls = [
        AIMessage(content="", tool_calls=[tool_call(tool, f"{tool}-{n}", **args)]) for n in range(3)
    ]
    return Scenario(
        scripts={
            "supervisor": [route(agent, "the task"), route("finish")],
            agent: [*calls, answer],
            "finalize": [answer],
        }
    )


CASES = {
    "realtime-example": (
        three_rounds_then_answer("research", "tavily_search", "Python news [W1].", query="py"),
        REALTIME_EXAMPLE,
        "research",
    ),
    "corpus": (
        three_rounds_then_answer("research", "search_corpus", "Use snake_case [S1].", query="n"),
        "How are functions named?",
        "research",
    ),
    "summary": (
        three_rounds_then_answer("summary", "get_document", "PEP 1 is a guide [S1].", pep_number=1),
        "Summarize PEP 1.",
        "summary",
    ),
    "data": (
        three_rounds_then_answer(
            "data", "run_sql", "There are 3 PEPs.", sql="SELECT COUNT(*) FROM peps"
        ),
        "How many PEPs are there?",
        "data",
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(CASES))
async def test_using_every_round_then_answering_is_an_ordinary_answer(
    tmp_path: Path, case: str
) -> None:
    scenario, query, agent = CASES[case]
    world = make_world(tmp_path, scenario)
    async with world.running():
        result = await world.turn(query)
    [agent_result] = result.state["agent_results"]
    assert agent_result["rounds"] == 4  # three tool rounds, then the answer round
    assert agent_result["status"] == "ok", agent_result
    assert result.state["answer_status"] == "answered"
    assert "Notes:" not in result.answer
    assert not [e for e in result.of_type("notice") if "AGENT_MAX_TOOL_ROUNDS" in e["text"]]
    assert not [e for e in result.of_type("tool_call") if e.get("status") == "not_run"]
    # The answer round still had the agent's tools bound.
    assert scenario.bound[agent][-1] == scenario.bound[agent][0]


@pytest.mark.asyncio
async def test_a_tool_call_in_the_answer_round_is_not_run_and_is_disclosed(
    tmp_path: Path,
) -> None:
    search = AIMessage(content="", tool_calls=[tool_call("search_corpus", "s", query="naming")])
    late = AIMessage(
        content="Use snake_case [S1].",
        tool_calls=[tool_call("search_corpus", "late", query="more naming")],
    )
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [search, search, search, late, "Use snake_case [S1]."],
            "finalize": ["Use snake_case [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How are functions named?")
    retrievals = result.of_type("rag_retrieval")
    assert {e["round"] for e in retrievals} == {1, 2, 3}, "nothing ran in the answer round"
    cut = [e for e in result.of_type("tool_call") if e.get("status") == "not_run"]
    assert [(e["tool"], e["round"]) for e in cut] == [("search_corpus", 4)]
    # The answer round's text came with a tool call, so it is dropped and one last
    # call without tools writes the answer (review finding B5).
    assert scenario.roles().count("research") == 5
    assert len(scenario.bound["research"]) == 4, "the last call had no tools bound"
    assert result.state["answer_status"] == "partial"
    assert "reached its limit of 3 tool rounds (AGENT_MAX_TOOL_ROUNDS)" in result.answer
