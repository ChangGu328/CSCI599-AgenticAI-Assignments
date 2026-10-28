"""Rubric audit G60 (owner decision 2026-10-27T23:45:48Z, ADR 0044): a page reload
continues the session.

`GET /api/sessions/{session_id}/messages` returns the stored conversation, with each
answer's citations, so the page can show it again after a reload, and the next turn
on the same session uses the earlier turns. Before the fix there was no such route
(every page load started a new, empty session). Labeled test doubles only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, corpus_scenario
from test_graph_doubles import SENTINEL

from src.api.sse import parse

SESSION = "reload-session-0001"


async def chat(client: httpx.AsyncClient, query: str, session: str) -> list[Any]:
    response = await client.post("/api/chat", json={"query": query, "session_id": session})
    assert response.status_code == 200
    return parse(response.text)


def answer_of(frames: list[Any]) -> str:
    text = ""
    for event, data in frames:
        if event == "token":
            text = "" if data.get("reset") else text + str(data.get("text", ""))
    return text


def client_for(app: Any) -> httpx.AsyncClient:
    app.state.holder.get()  # the lifespan builds it; the ASGI transport runs no lifespan
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test")


@pytest.mark.asyncio
async def test_reload_restores_the_conversation_with_its_citations(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with client_for(api.app) as client:
        frames = await chat(client, "How are functions named?", SESSION)
        response = await client.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "ok" and body["session_id"] == SESSION
    assert body["memory"] == {"backend": "memory", "durable": False}
    assert body["busy"] is False and body["truncated"] is False
    user, assistant = body["messages"]
    turn_id = frames[-1][1]["turn_id"]
    assert user == {"role": "user", "turn_id": turn_id, "text": "How are functions named?"}
    assert assistant["role"] == "assistant" and assistant["turn_id"] == turn_id
    # Exactly the answer the user saw, and the same citations as the live frames.
    assert assistant["text"] == answer_of(frames)
    live = [
        {k: v for k, v in data.items() if k not in ("turn_id", "seq")}
        for event, data in frames
        if event == "citation"
    ]
    assert live and assistant["citations"] == live


@pytest.mark.asyncio
async def test_after_a_reload_the_follow_up_uses_the_earlier_turn(tmp_path: Path) -> None:
    """The T-STATE-01/T-UI-07 reload check: reload (read the history), then ask a
    follow-up on the same session; the turn reads the earlier messages."""
    api = api_world(tmp_path, corpus_scenario())
    async with client_for(api.app) as client:
        await chat(client, "How are functions named?", SESSION)
        restored = (await client.get(f"/api/sessions/{SESSION}/messages")).json()
        frames = await chat(client, "And what about classes?", SESSION)
    assert restored["status"] == "ok" and len(restored["messages"]) == 2
    [load] = [d for e, d in frames if e == "trace" and d.get("type") == "state_load"]
    assert load["status"] == "ok" and load["messages"] == 2
    prompts = api.scenario.seen["finalize"][-1]
    assert "User: How are functions named?" in str(prompts[-1].content)


@pytest.mark.asyncio
async def test_unknown_and_reset_sessions_are_empty(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with client_for(api.app) as client:
        await chat(client, "How are functions named?", SESSION)
        # Reset gives the page a new ID: it restores nothing of the old session.
        fresh = (await client.get("/api/sessions/reset-session-0002/messages")).json()
    assert fresh["status"] == "empty" and fresh["messages"] == []
    assert fresh["stored_messages"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["short", "has space here", "x" * 65, "semi;colon-id"])
async def test_a_malformed_id_is_rejected(tmp_path: Path, bad: str) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with client_for(api.app) as client:
        response = await client.get(f"/api/sessions/{bad}/messages")
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"


@pytest.mark.asyncio
async def test_an_unreadable_store_is_reported(tmp_path: Path) -> None:
    from langgraph.checkpoint.memory import InMemorySaver

    class FailingReads(InMemorySaver):
        """LABELED TEST DOUBLE: every read raises."""

        async def aget_tuple(self, config: Any) -> Any:
            raise ConnectionError("scripted store outage")

    from src.state.guard import GuardedSaver

    store = GuardedSaver(FailingReads, backend="firestore", durable=True, read_seconds=0.5)
    api = api_world(tmp_path, corpus_scenario())
    api.world.graph.checkpointer = store
    async with client_for(api.app) as client:
        response = await client.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "memory_unavailable"
    assert "ConnectionError" in body["message"]


@pytest.mark.asyncio
async def test_texts_are_bounded_and_redacted(tmp_path: Path) -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    api = api_world(tmp_path, corpus_scenario())
    long_text = "word " * 5_000 + SENTINEL
    await api.world.graph.aupdate_state(
        {"configurable": {"thread_id": SESSION}},
        {
            "messages": [
                HumanMessage(content=f"my key is {SENTINEL}", id="t1-user"),
                AIMessage(content=long_text, id="t1-assistant"),
            ]
        },
        as_node="finalize",
    )
    async with client_for(api.app) as client:
        response = await client.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 200
    assert SENTINEL not in response.text
    body = response.json()
    assert body["truncated"] is True
    assert body["messages"][1]["text"].endswith(" [...]")
    assert len(body["messages"][1]["text"]) <= 20_000
    assert body["messages"][1]["citations"] == []
