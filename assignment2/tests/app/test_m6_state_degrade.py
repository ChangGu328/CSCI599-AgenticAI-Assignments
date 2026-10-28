"""The conversation-state degrade path through the API (T-STATE-01 offline, REL-01,
REL-02, DEP-05; ADR 0040 P1 and P2; final-review R4, R5, R6).

Test doubles: scripted chat models (`test_graph_doubles`) and labeled savers that
fail or stall (`FailingSaver`, `HangingSaver` from `test_state_guard`) behind the
production `GuardedSaver`. The real Firestore saver with the same guard is checked on
the emulator by `scripts/verify_firestore_saver.py`.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_api_doubles import live_server, post_chat
from test_graph_doubles import Scenario, make_world, route
from test_state_guard import FailingSaver, HangingSaver

from src.api.app import create_app
from src.api.runtime import (
    BoundedMemorySaver,
    LoadedSettings,
    Runtime,
    build_saver,
    memory_status,
)
from src.graph import build_graph
from src.graph.state import STORED_MESSAGE_BYTES, STORED_MESSAGES, bounded_messages
from src.state.guard import GuardedSaver


def direct_scenario() -> Scenario:
    """A supervisor that answers directly and a finalize step that echoes the history."""

    def echo(messages: list[Any]) -> str:
        prompt = str(messages[-1].content)
        return "Earlier: " + ("yes" if "User:" in prompt else "none") + "."

    return Scenario(
        scripts={"supervisor": [route("finish", reason="direct reply")], "finalize": [echo]}
    )


def guarded(inner: Any, **bounds: float) -> GuardedSaver:
    return GuardedSaver(lambda: inner, backend="test", durable=True, name="TestStore", **bounds)


def app_with(
    tmp_path: Path,
    store: GuardedSaver,
    memory: BoundedMemorySaver | None = None,
    **settings: Any,
) -> Any:
    from test_graph_doubles import fake_settings

    world = make_world(tmp_path, direct_scenario(), settings=fake_settings(**settings))
    graph = build_graph(world.deps, checkpointer=store)
    runtime = Runtime(world.deps, graph, memory_status(world.settings), saver=memory, store=store)
    return create_app(
        loaded=LoadedSettings(world.settings), runtime_factory=lambda _: runtime, warm_up=False
    )


def trace(frames: list[Any], kind: str) -> dict[str, Any]:
    return next(d for e, d in frames if e == "trace" and d["type"] == kind)


def answer(frames: list[Any]) -> str:
    return "".join(d.get("text", "") for e, d in frames if e == "token")


async def health(app: Any) -> dict[str, Any]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        payload: dict[str, Any] = (await client.get("/health")).json()
    return payload


@pytest.mark.asyncio
async def test_an_unreadable_store_gives_an_answer_without_memory_and_says_so(
    tmp_path: Path,
) -> None:
    inner = FailingSaver()
    app = app_with(tmp_path, guarded(inner))
    session = {"session_id": "session-degrade-1"}
    _, first = await post_chat(app, {"query": "Remember the word kiwi.", **session})
    assert trace(first, "state_save")["status"] == "ok"
    inner.fail_reads = True
    _, frames = await post_chat(app, {"query": "Which word?", **session})
    load = trace(frames, "state_load")
    assert (load["status"], load["error_kind"]) == ("unavailable", "ConnectionError")
    assert trace(frames, "state_save")["status"] == "not_used"
    assert not [d for e, d in frames if e == "error"]
    assert frames[-1] == ("done", frames[-1][1]) and frames[-1][1]["status"] == "completed"
    text = answer(frames)
    assert "Earlier: none." in text and "Conversation memory could not be read" in text
    assert inner.put_calls == 1  # the degraded turn wrote nothing
    memory = (await health(app))["components"]["conversation_memory"]
    assert memory["status"] == "degraded" and memory["store"]["failing"] == ["read"]
    # The stored conversation was left as it was; once the store answers, it is used.
    inner.fail_reads = False
    _, after = await post_chat(app, {"query": "And now?", **session})
    assert trace(after, "state_load")["messages"] == 2
    assert "Earlier: yes." in answer(after)
    assert (await health(app))["components"]["conversation_memory"]["status"] == "ok"


@pytest.mark.asyncio
async def test_a_slow_store_read_is_bounded_and_reported_as_a_timeout(tmp_path: Path) -> None:
    app = app_with(tmp_path, guarded(HangingSaver(), read_seconds=0.3))
    started = time.monotonic()
    _, frames = await post_chat(app, {"query": "Hello", "session_id": "session-slow-1"})
    assert time.monotonic() - started < 5
    load = trace(frames, "state_load")
    assert (load["status"], load["error_kind"]) == ("unavailable", "TimeoutError")
    assert trace(frames, "state_save")["status"] == "not_used"
    assert frames[-1][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_a_failed_end_of_turn_write_is_reported_not_shown_as_saved(
    tmp_path: Path,
) -> None:
    inner = FailingSaver()
    app = app_with(tmp_path, guarded(inner))
    session = {"session_id": "session-write-1"}
    await post_chat(app, {"query": "First.", **session})
    inner.fail_writes = True
    _, frames = await post_chat(app, {"query": "Second.", **session})
    save = trace(frames, "state_save")
    assert (save["status"], save["error_kind"]) == ("failed", "ConnectionError")
    assert "messages" not in save  # R4: never a count for a turn that was not saved
    assert frames[-1][1]["status"] == "completed"
    assert (await health(app))["components"]["conversation_memory"]["store"]["failing"] == ["write"]
    inner.fail_writes = False
    _, after = await post_chat(app, {"query": "Third.", **session})
    assert trace(after, "state_load")["messages"] == 2  # the failed turn is not stored


@pytest.mark.asyncio
async def test_a_hanging_write_cannot_hold_an_answered_turn_open(tmp_path: Path) -> None:
    class HangingWrites(FailingSaver):
        async def aput(self, *args: Any, **kwargs: Any) -> Any:
            await asyncio.sleep(3600)

    app = app_with(tmp_path, guarded(HangingWrites(), write_seconds=0.3))
    started = time.monotonic()
    _, frames = await post_chat(app, {"query": "Hello", "session_id": "session-hang-1"})
    assert time.monotonic() - started < 5  # R6: not deadline + 20 s
    save = trace(frames, "state_save")
    assert (save["status"], save["error_kind"]) == ("failed", "TimeoutError")
    assert frames[-1][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_each_saved_turn_keeps_one_checkpoint(tmp_path: Path) -> None:
    memory = BoundedMemorySaver()
    store = guarded(memory)
    app = app_with(tmp_path, store, memory)
    session = {"session_id": "session-prune-1"}
    for text in ("One.", "Two.", "Three."):
        _, frames = await post_chat(app, {"query": text, **session})
        assert trace(frames, "state_save")["status"] == "ok"
    stored = [
        item async for item in store.alist({"configurable": {"thread_id": session["session_id"]}})
    ]
    assert len(stored) == 1
    assert len(stored[0].checkpoint["channel_values"]["messages"]) == 6
    assert trace(frames, "state_save")["messages"] == 6


@pytest.mark.asyncio
async def test_a_stopped_turn_is_not_saved(tmp_path: Path) -> None:
    scenario = direct_scenario()
    scenario.delays["finalize"] = 2.0
    world = make_world(tmp_path, scenario)
    memory = BoundedMemorySaver()
    store = guarded(memory)
    graph = build_graph(world.deps, checkpointer=store)
    runtime = Runtime(world.deps, graph, memory_status(world.settings), saver=memory, store=store)
    app = create_app(
        loaded=LoadedSettings(world.settings), runtime_factory=lambda _: runtime, warm_up=False
    )
    body = {"query": "Stop me.", "session_id": "session-stop-1"}
    async with live_server(app) as base, httpx.AsyncClient(base_url=base, timeout=30) as client:
        async with client.stream("POST", "/api/chat", json=body) as response:
            async for chunk in response.aiter_text():
                if '"node":"finalize"' in chunk:
                    break  # leave while the final answer is being written
        for _ in range(100):
            if "session-stop-1" not in app.state.gate:
                break
            await asyncio.sleep(0.05)
    assert await store.aget_tuple({"configurable": {"thread_id": "session-stop-1"}}) is None


def test_stored_history_is_bounded_by_count_and_size() -> None:
    many = [HumanMessage(content=f"m{i}", id=f"id{i}") for i in range(STORED_MESSAGES + 10)]
    kept = bounded_messages([], many)
    assert len(kept) == STORED_MESSAGES and kept[-1].id == f"id{STORED_MESSAGES + 9}"
    big = [AIMessage(content="x" * (STORED_MESSAGE_BYTES // 2), id=f"b{i}") for i in range(3)]
    kept = bounded_messages(big[:2], big[2:])
    assert [m.id for m in kept] == ["b1", "b2"]
    huge = AIMessage(content="y" * (STORED_MESSAGE_BYTES * 2), id="huge")
    assert [m.id for m in bounded_messages(big, [huge])] == ["huge"]  # the newest stays


def test_the_firestore_backend_is_built_lazily_without_contacting_anything() -> None:
    from test_graph_doubles import fake_settings

    store, memory = build_saver(fake_settings(state_backend="firestore"))
    assert memory is None and store.inner is None
    assert (store.backend, store.durable, store.name) == ("firestore", True, "AsyncFirestoreSaver")
    assert store.status()["status"] == "not_used_yet"
    status = memory_status(fake_settings(state_backend="firestore"))
    assert status["durable"] is True and status["status"] == "ok"


@pytest.mark.asyncio
async def test_a_slow_store_cannot_spend_a_short_turn(tmp_path: Path) -> None:
    """The reviewers' hang_read_first case with a 3 s turn deadline: the pre-turn read
    gets at most a tenth of the deadline, so the turn still answers in time."""
    app = app_with(tmp_path, guarded(HangingSaver(), read_seconds=30.0), turn_deadline_seconds=3.0)
    started = time.monotonic()
    _, frames = await post_chat(app, {"query": "Hello", "session_id": "session-short-1"})
    assert time.monotonic() - started < 3.0
    load = trace(frames, "state_load")
    assert (load["status"], load["error_kind"]) == ("unavailable", "TimeoutError")
    assert frames[-1][1]["status"] == "completed"
    assert frames[-1][1]["answer_status"] != "fallback"


@pytest.mark.asyncio
async def test_store_work_after_the_answer_ends_soon_after_the_deadline(tmp_path: Path) -> None:
    from src.graph.runner import AFTER_TURN_SECONDS

    class SlowReadBack(FailingSaver):
        reads = 0

        async def aget_tuple(self, config: Any) -> Any:
            SlowReadBack.reads += 1
            # The read-back after the turn is the second store read: LangGraph's own
            # read at the start of the run uses the pre-turn read (review finding B2).
            if SlowReadBack.reads > 1:
                await asyncio.sleep(3600)
            return await super().aget_tuple(config)

    deadline = 1.0
    app = app_with(
        tmp_path, guarded(SlowReadBack(), read_seconds=60.0), turn_deadline_seconds=deadline
    )
    started = time.monotonic()
    _, frames = await post_chat(app, {"query": "Hello", "session_id": "session-after-1"})
    elapsed = time.monotonic() - started
    assert elapsed < deadline + AFTER_TURN_SECONDS + 1.0, elapsed
    save = trace(frames, "state_save")
    assert (save["status"], save["error_kind"], save["write"]) == (
        "not_checked",
        "TimeoutError",
        "ok",
    )
    assert frames[-1][1]["status"] == "completed"
