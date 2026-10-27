"""T-ORCH-05: failures are captured in state, traced, and disclosed; the graph always
completes (ORCH-05, ORCH-09). Covers a provider error, an MCP error, a retrieval error,
a timeout, malformed model output, an exception in each worker, and a failed finalize."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, fake_settings, make_world, route, tool_call

from src.agents.agent import AgentLoop
from src.rag.store import IndexUnavailable

PROVIDERS = ("openai", "anthropic", "google")


def research_turn(**extra: Any) -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "spaces per indentation"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "a", query="spaces per indentation"),
                        tool_call("tavily_search", "b", query="indentation news"),
                    ],
                ),
                "Use four spaces [S1].",
            ],
            "finalize": ["Use four spaces [S1]."],
        },
        **extra,
    )


def assert_completed_and_disclosed(result: Any, fragment: str) -> None:
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert not [i for i in result.items if i.get("kind") == "error"]
    assert result.state["final_answer"]
    assert "Notes:" in result.answer, result.answer
    assert fragment in result.answer, result.answer
    assert result.of_type("agent_error")
    assert result.state["agent_errors"]


@pytest.mark.asyncio
async def test_provider_error_on_every_provider(tmp_path: Path) -> None:
    error = RuntimeError("provider down")
    scenario = research_turn(failures={(p, "research"): error for p in PROVIDERS})
    world = make_world(tmp_path, scenario)
    result = await world.turn("indentation?")
    research = result.state["agent_results"][0]
    assert research["status"] == "failed"
    assert research["error"]["error_kind"] == "llm_error"
    attempts = [e for e in result.of_type("llm_route") if e["call_site"] == "research_synthesis"]
    assert [e["provider"] for e in attempts] == ["openai", "anthropic", "google"]
    assert [e["dimension"] for e in attempts] == ["capability", "fallback", "fallback"]
    assert_completed_and_disclosed(result, "Research Agent could not finish its work")


@pytest.mark.asyncio
async def test_mcp_error_degrades_to_corpus_and_discloses(tmp_path: Path) -> None:
    world = make_world(tmp_path, research_turn())
    world.server.mode = "server_error"
    async with world.running():
        result = await world.turn("indentation?")
    research = result.state["agent_results"][0]
    assert research["status"] == "partial"
    assert research["answer"] == "Use four spaces [S1]."
    mcp = result.of_type("mcp_tool_call")[0]
    assert mcp["status"] == "unavailable" and mcp["error_kind"] == "server_error"
    error = result.state["agent_errors"][0]
    assert error["error_kind"] == "mcp_error" and error["tool"] == "tavily_search"
    assert_completed_and_disclosed(result, "Live web search (tavily_search) failed")


@pytest.mark.asyncio
async def test_retrieval_error_degrades_and_discloses(tmp_path: Path) -> None:
    def broken() -> Any:
        raise IndexUnavailable("No index at the configured path.")

    scenario = research_turn()
    scenario.scripts["research"][1] = "The corpus could not be searched; web says X [W1]."
    world = make_world(tmp_path, scenario, retriever=broken)
    async with world.running():
        result = await world.turn("indentation?")
    retrieval = result.of_type("rag_retrieval")[0]
    assert retrieval["status"] == "error"
    assert result.state["agent_errors"][0]["error_kind"] == "retrieval_error"
    assert_completed_and_disclosed(result, "search_corpus tool failed")


@pytest.mark.asyncio
async def test_timeout_is_captured_and_the_turn_still_answers(tmp_path: Path) -> None:
    scenario = research_turn(delays={"research": 3.0})
    settings = fake_settings(turn_deadline_seconds=2.5, finalize_reserve_seconds=1.5)
    world = make_world(tmp_path, scenario, settings=settings)
    result = await world.turn("indentation?")
    research = result.state["agent_results"][0]
    assert research["status"] == "failed"
    assert research["error"]["error_kind"] in ("timeout", "llm_error")
    routes = result.of_type("agent_route")
    assert routes[-1]["next_agent"] == "finish"
    assert result.state["answer_status"] in ("partial", "answered")
    assert_completed_and_disclosed(result, "Research Agent could not finish its work")


@pytest.mark.asyncio
async def test_malformed_supervisor_output_takes_the_default_route(tmp_path: Path) -> None:
    scenario = research_turn()
    scenario.scripts["supervisor"] = ["not json", "{}", '{"next_agent": "code"}', route("finish")]
    world = make_world(tmp_path, scenario)
    async with world.running():
        result = await world.turn("indentation?")
    first = result.of_type("agent_route")[0]
    assert first["source"] == "default" and first["next_agent"] == "research"
    assert result.state["agent_results"][0]["agent"] == "research"
    supervisor_routes = [r for r in result.state["llm_routes"] if r["agent"] == "supervisor"]
    assert [r["provider"] for r in supervisor_routes[:3]] == ["google", "openai", "anthropic"]
    assert_completed_and_disclosed(result, "supervisor model call failed")


@pytest.mark.asyncio
async def test_malformed_tool_arguments_are_rejected_not_run(tmp_path: Path) -> None:
    scenario = research_turn()
    scenario.scripts["research"][0] = AIMessage(
        content="", tool_calls=[tool_call("search_corpus", pep_numbers="eight")]
    )
    scenario.scripts["research"][1] = "The retrieved PEP sources do not answer this question."
    world = make_world(tmp_path, scenario)
    result = await world.turn("indentation?")
    rejected = [e for e in result.of_type("tool_call") if e["status"] == "rejected"]
    assert rejected and "Invalid arguments" in rejected[0]["detail"]
    assert result.state["agent_results"][0]["citation_status"] == "not_in_sources"
    assert result.of_type("turn_end")[0]["status"] == "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("agent", ["research", "summary", "data"])
async def test_exception_in_each_worker_is_captured(
    tmp_path: Path, agent: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = AgentLoop.answer

    async def explode(self: AgentLoop) -> Any:
        if self.spec.name == agent:
            raise RuntimeError("scripted worker crash")
        return await original(self)

    monkeypatch.setattr(AgentLoop, "answer", explode)
    scenario = Scenario(
        scripts={
            "supervisor": [route(agent, "work"), route("finish")],
            "finalize": ["Sorry, that part failed."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("anything")
    record = result.state["agent_results"][0]
    assert record["agent"] == agent and record["status"] == "failed"
    assert record["error"]["error_kind"] == "agent_exception"
    assert "RuntimeError" in record["error"]["detail"]
    assert "scripted worker crash" not in str(result.state["agent_errors"])
    assert_completed_and_disclosed(result, "could not finish its work")


@pytest.mark.asyncio
async def test_failed_finalize_falls_back_to_agent_results(tmp_path: Path) -> None:
    scenario = research_turn(failures={(p, "finalize"): RuntimeError("down") for p in PROVIDERS})
    world = make_world(tmp_path, scenario)
    result = await world.turn("indentation?")
    assert result.state["answer_status"] == "fallback"
    assert "The final answer step was unavailable" in result.answer
    assert "Use four spaces [S1]." in result.answer
    assert result.state["citations"][0]["marker"] == "S1"
    assert_completed_and_disclosed(result, "final answer model call failed")
