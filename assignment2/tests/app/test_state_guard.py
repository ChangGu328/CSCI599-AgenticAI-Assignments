"""The checkpointer guard (T-STATE-01 offline part, REL-01, REL-02; ADR 0040).

Test doubles: `FailingSaver` and `HangingSaver` are labeled fakes around LangGraph's
`InMemorySaver`; they stand in for a store that errors or stalls. The Firestore saver
itself, with the same guard, is checked on the emulator by
`scripts/verify_firestore_saver.py` (paused and stopped store included).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph

from src.state.guard import GuardedSaver, StateStoreError, turn_scope


class FailingSaver(InMemorySaver):
    """TEST DOUBLE: an in-memory saver whose chosen calls raise ConnectionError."""

    def __init__(self, *, reads: bool = False, writes: bool = False) -> None:
        super().__init__()
        self.fail_reads = reads
        self.fail_writes = writes
        self.put_calls = 0

    async def aget_tuple(self, config: Any) -> Any:
        if self.fail_reads:
            raise ConnectionError("store down")
        return await super().aget_tuple(config)

    async def aput(self, *args: Any, **kwargs: Any) -> Any:
        self.put_calls += 1
        if self.fail_writes:
            raise ConnectionError("store down")
        return await super().aput(*args, **kwargs)


class HangingSaver(InMemorySaver):
    """TEST DOUBLE: an in-memory saver whose reads and writes never answer."""

    async def aget_tuple(self, config: Any) -> Any:
        await asyncio.sleep(3600)

    async def aput(self, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(3600)


def counting_graph(checkpointer: Any) -> Any:
    def count(state: MessagesState) -> dict[str, Any]:
        seen = sum(isinstance(m, HumanMessage) for m in state["messages"])
        return {"messages": [AIMessage(content=f"turns={seen}")]}

    graph = StateGraph(MessagesState)
    graph.add_node("count", count)
    graph.add_edge(START, "count")
    graph.add_edge("count", END)
    return graph.compile(checkpointer=checkpointer)


async def turn(app: Any, thread: str, durability: str = "exit") -> str:
    result = await app.ainvoke(
        {"messages": [HumanMessage(content="hi")]},
        {"configurable": {"thread_id": thread}},
        durability=durability,
    )
    return str(result["messages"][-1].content)


def guard_of(saver: Any, **bounds: float) -> GuardedSaver:
    return GuardedSaver(lambda: saver, backend="memory", durable=False, **bounds)


CONFIG = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}


@pytest.mark.asyncio
async def test_the_inner_saver_is_built_on_first_use_not_at_construction() -> None:
    built: list[int] = []

    def factory() -> InMemorySaver:
        built.append(1)
        return InMemorySaver()

    guard = GuardedSaver(factory, backend="memory", durable=False)
    assert built == [] and guard.inner is None
    assert guard.status()["status"] == "not_used_yet"
    assert await guard.aget_tuple(CONFIG) is None
    assert built == [1] and guard.status()["status"] == "ok"


@pytest.mark.asyncio
async def test_a_failed_build_is_reported_and_retried_after_the_delay() -> None:
    attempts: list[int] = []

    def factory() -> InMemorySaver:
        attempts.append(1)
        if len(attempts) == 1:
            raise PermissionError("no credentials")
        return InMemorySaver()

    guard = GuardedSaver(factory, backend="firestore", durable=True, retry_after_seconds=0.2)
    with pytest.raises(StateStoreError) as first:
        await guard.aget_tuple(CONFIG)
    assert (first.value.operation, first.value.kind) == ("connect", "PermissionError")
    with pytest.raises(StateStoreError):
        await guard.aget_tuple(CONFIG)  # within the retry delay: not rebuilt
    assert len(attempts) == 1
    assert guard.status()["status"] == "degraded" and guard.status()["failing"] == ["connect"]
    await asyncio.sleep(0.25)
    assert await guard.aget_tuple(CONFIG) is None
    assert len(attempts) == 2 and guard.status()["status"] == "ok"


@pytest.mark.asyncio
async def test_a_failed_read_raises_a_typed_error_with_the_class_name_only() -> None:
    guard = guard_of(FailingSaver(reads=True))
    with pytest.raises(StateStoreError) as caught:
        await guard.aget_tuple(CONFIG)
    assert (caught.value.operation, caught.value.kind) == ("read", "ConnectionError")
    assert "store down" not in str(caught.value)
    assert guard.status()["failing"] == ["read"]


@pytest.mark.asyncio
async def test_a_hanging_read_is_bounded() -> None:
    guard = guard_of(HangingSaver(), read_seconds=0.2)
    started = time.monotonic()
    with pytest.raises(StateStoreError) as caught:
        await guard.aget_tuple(CONFIG)
    assert caught.value.kind == "TimeoutError"
    assert time.monotonic() - started < 1.0


@pytest.mark.asyncio
async def test_a_failed_write_is_recorded_never_raised() -> None:
    inner = FailingSaver(writes=True)
    guard = guard_of(inner)
    checkpoint = empty_checkpoint()
    with turn_scope() as writes:
        returned = await guard.aput(CONFIG, checkpoint, {"source": "loop", "step": 1}, {})
    assert returned["configurable"]["checkpoint_id"] == checkpoint["id"]
    assert (writes.status, writes.error_kind, writes.failed) == ("failed", "ConnectionError", 1)
    assert guard.status()["failing"] == ["write"]


@pytest.mark.asyncio
async def test_a_hanging_write_is_bounded_and_reported() -> None:
    guard = guard_of(HangingSaver(), write_seconds=0.2)
    started = time.monotonic()
    with turn_scope() as writes:
        await guard.aput(CONFIG, empty_checkpoint(), {"source": "loop", "step": 1}, {})
    assert time.monotonic() - started < 1.0
    assert (writes.status, writes.error_kind) == ("failed", "TimeoutError")


@pytest.mark.asyncio
async def test_an_abandoned_turn_writes_nothing() -> None:
    inner = FailingSaver()
    guard = guard_of(inner)
    with turn_scope() as writes:
        writes.abandoned = True
        await guard.aput(CONFIG, empty_checkpoint(), {"source": "loop", "step": 1}, {})
    assert inner.put_calls == 0
    assert (writes.status, writes.skipped) == ("skipped", 1)


@pytest.mark.asyncio
async def test_a_graph_through_the_guard_keeps_its_conversation_and_reports_writes() -> None:
    guard = guard_of(InMemorySaver())
    app = counting_graph(guard)
    with turn_scope() as first:
        assert await turn(app, "alice") == "turns=1"
    with turn_scope() as second:
        assert await turn(app, "alice") == "turns=2"
    assert await turn(app, "bob") == "turns=1"
    # LangGraph's own write tasks see the turn's scope (a context variable).
    assert first.status == "ok" and first.attempted >= 1
    assert second.status == "ok"
    # durability="exit" stores one checkpoint per turn.
    stored = [item async for item in guard.alist({"configurable": {"thread_id": "alice"}})]
    assert len(stored) == 2


@pytest.mark.asyncio
async def test_a_turn_whose_end_write_fails_still_answers() -> None:
    inner = FailingSaver()
    guard = guard_of(inner)
    app = counting_graph(guard)
    assert await turn(app, "alice") == "turns=1"
    inner.fail_writes = True
    with turn_scope() as writes:
        assert await turn(app, "alice") == "turns=2"
    assert writes.status == "failed"
    inner.fail_writes = False
    # The store kept the conversation as it was before the failed turn.
    assert await turn(app, "alice") == "turns=2"


def test_versions_increase_like_the_wrapped_savers() -> None:
    guard = guard_of(InMemorySaver())
    first = guard.get_next_version(None, None)
    second = guard.get_next_version(first, None)
    assert first.startswith("0" * 31 + "1.") and second > first
    assert InMemorySaver().get_next_version(first, None).split(".")[0] == second.split(".")[0]
