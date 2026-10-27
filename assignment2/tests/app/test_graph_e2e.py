"""T-ORCH-02: turns run from START to END for every route, with labeled fake models and a
labeled in-process MCP server. Also checks the trace contract of every routed LLM call
(T-ROUTE-02 inside the graph) and that knowledge turns involve at least two companies."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.llm.catalog import COMPANY


def research_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [
                route("research", "How many spaces per indentation level, and any recent news?"),
                route("finish", reason="The research result answers the question."),
            ],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "c1", query="spaces per indentation level"),
                        tool_call("tavily_search", "c2", query="python indentation news"),
                    ],
                ),
                "Use four spaces per indentation level [S1]. Coverage continues [W1].",
            ],
            "finalize": ["Use four spaces per indentation level [S1], as reported [W1]."],
        }
    )


def assert_route_contract(result: Any) -> None:
    """Every llm_call is preceded by an llm_route for the same call site (T-ROUTE-02)."""
    pending: dict[str, int] = {}
    for event in result.trace:
        if event["type"] == "llm_route":
            pending[event["call_site"]] = pending.get(event["call_site"], 0) + 1
            for key in ("provider", "model", "dimension", "rule_id", "signals", "reason"):
                assert event[key], key
        elif event["type"] == "llm_call":
            assert pending.get(event["call_site"], 0) > 0, event["call_site"]


@pytest.mark.asyncio
async def test_research_route_reaches_end_with_cited_answer(tmp_path: Path) -> None:
    world = make_world(tmp_path, research_scenario())
    async with world.running():
        result = await world.turn("How many spaces should I indent, and is there news?")
    state = result.state
    assert state["answer_status"] == "answered"
    assert "[S1]" in result.answer and "[W1]" in result.answer
    assert result.tokens.strip() == result.answer
    assert [r["agent"] for r in state["agent_results"]] == ["research"]
    assert state["agent_results"][0]["status"] == "ok"
    assert {c["marker"] for c in state["citations"]} == {"S1", "W1"}
    chunk = next(c for c in state["citations"] if c["marker"] == "S1")
    assert chunk["chunk_id"].startswith("pep-0001#")
    nodes = [e["node"] for e in result.of_type("node_start")]
    assert nodes == ["supervisor", "research", "supervisor", "finalize"]
    retrieval = result.of_type("rag_retrieval")[0]
    assert retrieval["retrieval_mode"] == "hybrid"
    assert retrieval["lexical_status"] == "ok"
    for item in retrieval["chunks"]:
        assert {"marker", "chunk_id", "cosine_similarity", "vector_rank", "lexical_rank"} <= set(
            item
        )
        assert "fused_score" in item
    mcp = result.of_type("mcp_tool_call")[0]
    assert mcp["agent"] == "research" and mcp["tool"] == "tavily_search"
    assert mcp["status"] == "ok" and mcp["latency_ms"] >= 0
    assert mcp["endpoint"] == "http://fake-tavily.test/mcp/"
    assert_route_contract(result)
    companies = {COMPANY[r["provider"]] for r in state["llm_routes"]}
    assert len(companies) >= 2
    end = result.of_type("turn_end")[0]
    assert end["status"] == "completed" and end["agents"] == ["research"]


@pytest.mark.asyncio
async def test_summary_route(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("summary", "Summarize PEP 2."), route("finish")],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("get_document", pep_number=2)]),
                "Overview of PEP 2 [S1].\n- Coroutines use async def [S1].\n- Await [S2].",
            ],
            "finalize": ["PEP 2 defines native coroutines [S1] and await [S2]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("Summarize PEP 2")
    assert [r["agent"] for r in result.state["agent_results"]] == ["summary"]
    assert result.state["agent_results"][0]["tools_used"] == ["get_document"]
    assert {c["chunk_id"][:8] for c in result.state["citations"]} == {"pep-0002"}
    routes = [r for r in result.state["llm_routes"] if r["agent"] == "summary"]
    assert {r["rule_id"] for r in routes} == {"summary.long_context"}
    assert {r["provider"] for r in routes} == {"anthropic"}
    assert_route_contract(result)
    end = result.of_type("turn_end")[0]
    assert end["status"] == "completed" and end["agents"] == ["summary"]
    assert result.answer.strip() and result.tokens == result.answer


@pytest.mark.asyncio
async def test_data_route_with_sql_repair_escalates(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "Count Final PEPs."), route("finish")],
            "data": [
                AIMessage(
                    content="", tool_calls=[tool_call("run_sql", sql="SELECT COUNT(*) FROM nope")]
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("run_sql", sql="SELECT COUNT(*) FROM peps WHERE status='Final'")
                    ],
                ),
                "There are 3 Final PEPs.\n```sql\n"
                "SELECT COUNT(*) FROM peps WHERE status='Final'\n```",
            ],
            "finalize": ["There are 3 Final PEPs."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How many PEPs are Final?")
    data_routes = [r for r in result.state["llm_routes"] if r["agent"] == "data"]
    assert [r["rule_id"] for r in data_routes] == [
        "data_sql.fast",
        "data_sql.escalate",
        "data_sql.escalate",
    ]
    assert data_routes[0]["provider"] == "google" and data_routes[1]["provider"] == "openai"
    sql_events = [e for e in result.of_type("tool_call") if e["tool"] == "run_sql"]
    assert [e["status"] for e in sql_events] == ["error", "ok"]
    assert sql_events[1]["row_count"] == 1
    assert result.state["agent_results"][0]["status"] == "ok"
    assert result.state["agent_errors"] == []
    # Review finding R10: the data route reaches END with a streamed final answer.
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.answer == "There are 3 Final PEPs."
    assert result.tokens == result.answer
    assert result.state["answer_status"] == "answered"
    finalize = [r for r in result.state["llm_routes"] if r["agent"] == "finalize"]
    assert [r["rule_id"] for r in finalize] == ["finalize.integrate"]
    assert [e["node"] for e in result.of_type("node_end")][-1] == "finalize"


@pytest.mark.asyncio
async def test_multi_agent_route_runs_two_agents_in_one_turn(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [
                route("data", "List Final PEP numbers."),
                route("summary", "Summarize PEP 1."),
                route("finish"),
            ],
            "data": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("run_sql", sql="SELECT number FROM peps WHERE status='Final'")
                    ],
                ),
                "Final PEPs: 1, 2, 3.",
            ],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("get_document", pep_number=1)]),
                "PEP 1 sets indentation [S1].",
            ],
            "finalize": ["Final PEPs are 1, 2, and 3; PEP 1 sets indentation [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("Which PEPs are Final, and summarize the first one.")
    assert [r["agent"] for r in result.state["agent_results"]] == ["data", "summary"]
    assert [e["next_agent"] for e in result.of_type("agent_route")] == ["data", "summary", "finish"]
    finalize_route = next(r for r in result.state["llm_routes"] if r["agent"] == "finalize")
    assert finalize_route["rule_id"] == "finalize.integrate"
    assert finalize_route["signals"]["agent_result_count"] == 2
    companies = {COMPANY[r["provider"]] for r in result.state["llm_routes"]}
    assert companies == {"Google", "Anthropic", "OpenAI"}
    end = result.of_type("turn_end")[0]
    assert end["status"] == "completed" and end["agents"] == ["data", "summary"]
    assert result.answer.strip() and result.tokens == result.answer


@pytest.mark.asyncio
async def test_greeting_finishes_without_an_agent(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("finish", reason="A greeting needs no agent.")],
            "finalize": ["Hello! Ask me about PEPs or Python news."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("hi")
    assert result.state["agent_results"] == []
    assert result.answer.startswith("Hello")
    assert [
        e["type"] for e in result.trace if e["type"] in ("rag_retrieval", "mcp_tool_call")
    ] == []
    final_route = next(r for r in result.state["llm_routes"] if r["agent"] == "finalize")
    assert final_route["rule_id"] == "finalize.direct"


@pytest.mark.asyncio
async def test_follow_up_turn_sees_the_earlier_turn(tmp_path: Path) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    scenario = Scenario(
        scripts={
            "supervisor": [route("finish"), route("finish")],
            "finalize": ["First answer.", "Second answer."],
        }
    )
    world = make_world(tmp_path, scenario, checkpointer=InMemorySaver())
    await world.turn("Tell me about PEP 1.", session="s")
    second = await world.turn("And what about it?", session="s")
    supervisor_prompt = str(scenario.seen["supervisor"][1][1].content)
    assert "User: Tell me about PEP 1." in supervisor_prompt
    assert "Assistant: First answer." in supervisor_prompt
    assert second.state["agent_results"] == []
    assert len(second.state["messages"]) == 4
