"""Rubric audit G4 (ADR 0044): the supervisor and finalize steps catch their own errors.

Before the fix only their model calls were protected. An exception elsewhere in the
supervisor (building its prompt, the repeat check) ended the turn with "The turn
failed unexpectedly" and dropped the Data Agent's finished answer; an exception in
finalize's post-processing came after the answer had streamed, so the user saw an
answer that the conversation never stored (the audit's probes
test_supervisor_internal_error and test_finalize_internal_error_then_follow_up).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_graph_doubles import Scenario, make_world, route, tool_call

import src.graph.finalize as finalize_module
import src.graph.supervisor as supervisor_module


def data_turn() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("data", "count the PEPs"), route("finish")],
            "data": [
                AIMessage(
                    content="",
                    tool_calls=[tool_call("run_sql", "d1", sql="SELECT COUNT(*) FROM peps")],
                ),
                "There are 3 PEPs.",
            ],
            "finalize": ["There are 3 PEPs."],
        }
    )


@pytest.mark.asyncio
async def test_supervisor_error_after_an_agent_keeps_its_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = supervisor_module._results_text

    def failing(state: Any) -> str:
        if state.get("agent_results"):
            raise TypeError("scripted supervisor failure")
        return real(state)

    monkeypatch.setattr(supervisor_module, "_results_text", failing)
    world = make_world(tmp_path, data_turn())
    result = await world.turn("How many PEPs are there?")
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert not [i for i in result.items if i.get("kind") == "error"]
    assert result.answer.startswith("There are 3 PEPs.")
    kinds = [(e["agent"], e["error_kind"]) for e in result.state["agent_errors"]]
    assert kinds == [("supervisor", "supervisor_exception")]
    assert result.state["route_history"][-1]["source"] == "default"
    assert "The supervisor could not finish its work" in result.answer


@pytest.mark.asyncio
async def test_finalize_error_stores_what_the_user_saw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(*args: Any, **kwargs: Any) -> list[str]:
        raise TypeError("scripted finalize failure")

    monkeypatch.setattr(finalize_module, "agent_markers", failing)
    scenario = data_turn()
    scenario.scripts["supervisor"] += [route("finish")]
    world = make_world(tmp_path, scenario, checkpointer=InMemorySaver())
    first = await world.turn("How many PEPs are there?", session="g4-session")
    assert first.of_type("turn_end")[0]["status"] == "completed"
    assert not [i for i in first.items if i.get("kind") == "error"]
    assert first.state["answer_status"] == "fallback"
    # What streamed (after the reset) is exactly what the turn stored.
    assert first.tokens == first.answer
    assert "There are 3 PEPs." in first.answer
    assert "The final answer step could not finish its work" in first.answer
    monkeypatch.undo()
    stored = (await world.graph.aget_state({"configurable": {"thread_id": "g4-session"}})).values
    assert [type(m).__name__ for m in stored["messages"]] == ["HumanMessage", "AIMessage"]
    assert stored["messages"][-1].content == first.answer
