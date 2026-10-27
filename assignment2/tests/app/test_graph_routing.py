"""T-ORCH-04: routing is driven by state, and different queries take different routes
(ORCH-04, ORCH-08); ORCH-09's unknown-route default."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.graph import ROUTE_MAP, route_from_state


class RecordingState(dict[str, Any]):
    """A state mapping that records which keys a function reads."""

    def __init__(self, values: dict[str, Any]) -> None:
        super().__init__(values)
        self.read: list[str] = []

    def __getitem__(self, key: str) -> Any:
        self.read.append(key)
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:
        self.read.append(key)
        return super().get(key, default)

    def __iter__(self) -> Iterator[str]:
        self.read.append("<iter>")
        return super().__iter__()


FULL_STATE = {
    "next_agent": "data",
    "routing_reason": "r",
    "subtask": "s",
    "hop_count": 1,
    "query": "q",
    "agent_results": [{"agent": "research"}],
}


def test_conditional_edge_reads_only_next_agent() -> None:
    for value, target in [
        ("research", "research"),
        ("summary", "summary"),
        ("data", "data"),
        ("finish", "finalize"),
    ]:
        state = RecordingState({**FULL_STATE, "next_agent": value})
        assert route_from_state(state) == target  # type: ignore[arg-type]
        assert state.read == ["next_agent"]
        assert ROUTE_MAP[target] == target


def test_unknown_route_falls_back_to_finalize() -> None:
    for value in ("", "code", "RESEARCH", "finish_now"):
        assert route_from_state({**FULL_STATE, "next_agent": value}) == "finalize"  # type: ignore[arg-type]


def agent_answer(role: str) -> list[Any]:
    tools = {
        "research": tool_call("search_corpus", query="wheel archive"),
        "summary": tool_call("get_document", pep_number=3),
        "data": tool_call("run_sql", sql="SELECT COUNT(*) FROM peps"),
    }
    return [AIMessage(content="", tool_calls=[tools[role]]), f"{role} answer [S1]."]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "plan"),
    [
        ("What is in a wheel archive?", ["research"]),
        ("Summarize PEP 3", ["summary"]),
        ("How many PEPs exist?", ["data"]),
        ("Count PEPs, then summarize PEP 3", ["data", "summary"]),
        ("Summarize PEP 3 and research wheels", ["summary", "research"]),
        ("hello", []),
    ],
)
async def test_different_queries_take_different_routes(
    tmp_path: Path, query: str, plan: list[str]
) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [*(route(agent, f"do {agent}") for agent in plan), route("finish")],
            "research": agent_answer("research"),
            "summary": agent_answer("summary"),
            "data": agent_answer("data"),
            "finalize": ["final answer"],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn(query)
    routes = [e["next_agent"] for e in result.of_type("agent_route")]
    assert routes == [*plan, "finish"]
    assert [r["agent"] for r in result.state["agent_results"]] == plan
    assert [d["next_agent"] for d in result.state["route_history"]] == routes
    for event in result.of_type("agent_route"):
        assert event["routing_reason"] and event["source"] == "llm"
    assert result.state["next_agent"] == "finish"
    assert result.state["routing_reason"]


@pytest.mark.asyncio
async def test_supervisor_sees_earlier_results_before_deciding(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "count"), route("finish")],
            "data": agent_answer("data"),
            "finalize": ["done"],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("How many PEPs?")
    second_prompt = str(scenario.seen["supervisor"][1][1].content)
    assert "Data Agent (ok)" in second_prompt
    assert "data answer" in second_prompt
