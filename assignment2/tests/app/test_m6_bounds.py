"""T-REL-03 (REL-03): every bound ends in a clear 4xx or a labeled answer, each loop
guard ends in an answer with a trace event and a Notes line, and nothing caps an
answer's length. Through the production API and SSE layer over labeled doubles
(scripted chat models, the sample index); never provider evidence.

Bounds checked here: input size (8,000 characters), the turn deadline, the hop limit,
the agent tool-round limit (3), and the calls-per-round limit (4). A slow dependency
is checked in the fault matrix (`test_fault_matrix.py`: a hanging Tavily call, a
hanging conversation store) and in `test_router_fallback.py` (a slow provider).
"""

from __future__ import annotations

from itertools import count
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_api_doubles import api_world, post_chat
from test_graph_doubles import Scenario, fake_settings, route, tool_call

from src.api.schemas import MAX_QUERY_CHARS


def traces(frames: list[Any], kind: str) -> list[dict[str, Any]]:
    return [d for e, d in frames if e == "trace" and d.get("type") == kind]


def answer(frames: list[Any]) -> str:
    return "".join(d.get("text", "") for e, d in frames if e == "token")


def assert_answered(frames: list[Any]) -> None:
    assert frames[-1][0] == "done" and frames[-1][1]["status"] == "completed", frames[-1]
    assert not [d for e, d in frames if e == "error"]
    assert answer(frames).strip()


@pytest.mark.asyncio
async def test_oversized_input_gets_a_clear_422(tmp_path: Path) -> None:
    api = api_world(tmp_path, Scenario())
    response, _ = await post_chat(api.app, {"query": "x" * (MAX_QUERY_CHARS + 1)})
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "invalid_request" and body["max_query_chars"] == MAX_QUERY_CHARS
    assert "8,000" in body["message"]


@pytest.mark.asyncio
async def test_the_turn_deadline_ends_in_a_labeled_answer(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "count"), route("finish")],
            "data": ["A data answer without tools."],
            "finalize": ["Partial answer."],
        },
        delays={"data": 1.2},
    )
    settings = fake_settings(turn_deadline_seconds=1.0, finalize_reserve_seconds=0.5)
    api = api_world(tmp_path, scenario, settings=settings)
    _, frames = await post_chat(api.app, {"query": "How many PEPs?"})
    assert_answered(frames)
    notes = [d["text"] for d in traces(frames, "notice")]
    assert any("time limit" in text for text in notes), notes
    assert "Notes:" in answer(frames) and "time limit" in answer(frames)


@pytest.mark.asyncio
async def test_the_hop_limit_ends_in_an_answer_with_a_notice(tmp_path: Path) -> None:
    numbers = count(1)
    scenario = Scenario(
        scripts={
            "supervisor": [lambda _: route("data", f"step {next(numbers)}", "keep going")],
            "data": ["A data answer without tools."],
            "finalize": ["Partial answer."],
        }
    )
    api = api_world(tmp_path, scenario, settings=fake_settings(graph_hop_limit=2))
    _, frames = await post_chat(api.app, {"query": "loop forever"})
    assert_answered(frames)
    routes = traces(frames, "agent_route")
    assert routes[-1]["source"] == "hop_limit"
    assert "limit of 2 agent delegations" in answer(frames)
    assert any("agent delegations" in d["text"] for d in traces(frames, "notice"))


@pytest.mark.asyncio
async def test_the_tool_round_limit_ends_in_an_answer_with_a_notice(tmp_path: Path) -> None:
    # The model still asks for a tool in the answer round, so the guard really cuts a
    # request: it is disclosed (ADR 0025). Using all rounds and then answering is not
    # disclosed (ADR 0044, test_m6_loop_guard.py).
    search = AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="naming")])
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [search, search, search, search, "Use snake_case [S1]."],
            "finalize": ["Use snake_case [S1]."],
        }
    )
    api = api_world(tmp_path, scenario)
    _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    assert_answered(frames)
    notice = "reached its limit of 3 tool rounds (AGENT_MAX_TOOL_ROUNDS)"
    assert any(notice in d["text"] for d in traces(frames, "notice"))
    assert "Notes:" in answer(frames) and notice in answer(frames)
    rounds = {d.get("round") for d in traces(frames, "rag_retrieval")}
    assert rounds == {1, 2, 3}
    cut = [d for d in traces(frames, "tool_call") if d.get("status") == "not_run"]
    assert [(d["tool"], d["round"]) for d in cut] == [("search_corpus", 4)]


@pytest.mark.asyncio
async def test_the_calls_per_round_limit_ends_in_an_answer_with_a_notice(tmp_path: Path) -> None:
    calls = [tool_call("search_corpus", f"c{n}", query=f"naming {n}") for n in range(6)]
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [AIMessage(content="", tool_calls=calls), "Use snake_case [S1]."],
            "finalize": ["Use snake_case [S1]."],
        }
    )
    api = api_world(tmp_path, scenario)
    _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    assert_answered(frames)
    not_run = [d for d in traces(frames, "tool_call") if d.get("status") == "not_run"]
    assert len(not_run) == 2
    assert len(traces(frames, "rag_retrieval")) == 4
    assert "AGENT_MAX_TOOL_CALLS_PER_ROUND" in answer(frames)


@pytest.mark.asyncio
async def test_a_long_answer_is_never_capped(tmp_path: Path) -> None:
    long_answer = " ".join(f"word{n}" for n in range(6000))  # about 50,000 characters
    scenario = Scenario(
        scripts={"supervisor": [route("finish", reason="direct reply")], "finalize": [long_answer]}
    )
    api = api_world(tmp_path, scenario)
    _, frames = await post_chat(api.app, {"query": "Write a long list."})
    assert_answered(frames)
    assert answer(frames) == long_answer
    assert frames[-1][1]["answer_chars"] == len(long_answer)
