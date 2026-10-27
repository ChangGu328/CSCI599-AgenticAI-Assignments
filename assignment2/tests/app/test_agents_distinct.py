"""T-ORCH-03: the three agents have pairwise-distinct tool sets and prompts that differ in
role, output contract, and refusal rule (ORCH-03, ORCH-07). Also checks that each agent's
model is bound to exactly its own tools at run time."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import AGENTS, TOOLS
from src.llm.signals import CallSite

SECTIONS = ("Role:", "Output contract:", "Refusal rule:")


def section(prompt: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}(.*?)(?:\n\n|\Z)", prompt, re.MULTILINE | re.DOTALL)
    assert match, f"{name} missing"
    return " ".join(match.group(1).split())


def test_at_least_three_specialized_agents() -> None:
    assert set(AGENTS) == {"research", "summary", "data"}
    assert len({spec.call_site for spec in AGENTS.values()}) == 3
    assert {spec.call_site for spec in AGENTS.values()} == {
        CallSite.RESEARCH,
        CallSite.SUMMARY,
        CallSite.DATA_SQL,
    }


def test_tool_sets_are_pairwise_different() -> None:
    for left, right in itertools.combinations(AGENTS.values(), 2):
        assert set(left.tool_names) != set(right.tool_names), (left.name, right.name)
    for spec in AGENTS.values():
        unique = set(spec.tool_names) - set().union(
            *(set(o.tool_names) for o in AGENTS.values() if o is not spec)
        )
        assert unique, f"{spec.name} has no tool of its own"
        assert all(name in TOOLS for name in spec.tool_names)


def test_prompts_differ_in_role_output_contract_and_refusal_rule() -> None:
    for name in SECTIONS:
        texts = {spec.name: section(spec.system_prompt, name) for spec in AGENTS.values()}
        assert len(set(texts.values())) == len(texts), name
        for text in texts.values():
            assert len(text) > 40, name


def test_each_prompt_names_only_its_own_tools() -> None:
    for spec in AGENTS.values():
        tools_section = spec.system_prompt.split("Tools:", 1)[1].split("Output contract:", 1)[0]
        mentioned = {name for name in TOOLS if re.search(rf"\b{name}\b", tools_section)}
        assert mentioned == set(spec.tool_names), spec.name


@pytest.mark.asyncio
async def test_each_agent_model_is_bound_to_exactly_its_tools(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [
                route("research", "r"),
                route("summary", "s"),
                route("data", "d"),
                route("finish"),
            ],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="x")]),
                "r [S1]",
            ],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("get_document", pep_number=1)]),
                "s [S2]",
            ],
            "data": [AIMessage(content="", tool_calls=[tool_call("run_sql", sql="SELECT 1")]), "d"],
            "finalize": ["done"],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("everything")
    for name, spec in AGENTS.items():
        bound = scenario.bound[name]
        assert bound, name
        assert all(sorted(tools) == sorted(spec.tool_names) for tools in bound), name
    # The supervisor and finalize steps have no tools.
    assert "supervisor" not in scenario.bound and "finalize" not in scenario.bound


@pytest.mark.asyncio
async def test_a_tool_of_another_agent_is_never_executed(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "d"), route("finish")],
            "data": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="leak")]),
                "No web access here.",
            ],
            "finalize": ["done"],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("count")
    rejected = [e for e in result.of_type("tool_call") if e["status"] == "rejected"]
    assert rejected and rejected[0]["tool"] == "tavily_search"
    assert world.server.calls == []
    assert not result.of_type("mcp_tool_call")
