"""Review finding B2 (faf028b review): LangGraph's own state read cannot fail a turn
whose memory was already read.

The runner reads the session's state before the turn (`state_load`), and the degrade
path (ADR 0040 P1) runs a turn without memory when that read fails. At faf028b
LangGraph then read the same checkpoint again when the run started; a store that
failed or timed out between the two reads (an intermittent fault, or one read at 7.9 s
and the next at 8.1 s) ended the turn with `turn_failed` and no answer. Now the
guarded store keeps the turn's pre-turn read for that second read, so the store is
read once per turn. Labeled doubles: a store that fails only LangGraph's in-run read
(found from the call stack), behind the production `GuardedSaver`, and scripted models.
"""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from test_graph_doubles import Scenario, make_world, route

from src.graph import build_graph
from src.state.guard import GuardedSaver


def in_run_read() -> bool:
    """True when LangGraph's run loop is making this read (its `__aenter__`)."""
    return any(
        frame.function == "__aenter__" and "pregel" in frame.filename for frame in inspect.stack(0)
    )


class InRunReadFailingStore(InMemorySaver):
    """LABELED TEST DOUBLE: an in-memory store whose in-run read fails or stalls; every
    other read and write works. `reads` counts the reads that reached it."""

    def __init__(self, mode: str) -> None:
        super().__init__()
        self.mode = mode
        self.reads = 0
        self.in_run_reads = 0

    async def aget_tuple(self, config: Any) -> Any:
        self.reads += 1
        if in_run_read():
            self.in_run_reads += 1
            if self.mode == "error":
                raise ConnectionError("scripted intermittent store fault")
            await asyncio.sleep(3600)
        return await super().aget_tuple(config)


def echo_scenario() -> Scenario:
    def echo(messages: list[Any]) -> str:
        prompt = str(messages[-1].content)
        return "Earlier: " + ("yes" if "User:" in prompt else "none") + "."

    return Scenario(
        scripts={"supervisor": [route("finish", reason="direct reply")], "finalize": [echo]}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["error", "stall"])
async def test_a_failing_in_run_read_does_not_fail_the_turn(tmp_path: Path, mode: str) -> None:
    inner = InRunReadFailingStore(mode)
    store = GuardedSaver(
        lambda: inner, backend="test", durable=True, name="TestStore", read_seconds=0.3
    )
    world = make_world(tmp_path, echo_scenario())
    world.graph = build_graph(world.deps, checkpointer=store)
    for number in (1, 2):
        result = await world.turn(f"Question {number}", session="in-run-read-1")
        assert [i for i in result.items if i.get("kind") == "error"] == [], number
        assert result.of_type("turn_end")[0]["status"] == "completed"
        assert result.of_type("state_save")[0]["status"] == "ok"
    # The second turn used memory: its pre-turn read found turn 1's two messages.
    load = result.of_type("state_load")[0]
    assert (load["status"], load["messages"]) == ("ok", 2)
    assert result.tokens == "Earlier: yes."
    assert inner.in_run_reads == 0, "LangGraph's in-run read made no store call"
    assert store.status()["failing"] == []


@pytest.mark.asyncio
async def test_the_held_read_is_used_once_and_never_after_a_write(tmp_path: Path) -> None:
    inner = InRunReadFailingStore("error")
    store = GuardedSaver(lambda: inner, backend="test", durable=True, name="TestStore")
    world = make_world(tmp_path, echo_scenario())
    world.graph = build_graph(world.deps, checkpointer=store)
    await world.turn("Question 1", session="in-run-read-2")
    # Per turn: the pre-turn read and the read-back after the write reach the store;
    # LangGraph's in-run read is served from the held one.
    assert inner.reads == 2
    await world.turn("Question 2", session="in-run-read-2")
    assert inner.reads == 4
    # Outside a turn, every read goes to the store.
    config: Any = {"configurable": {"thread_id": "in-run-read-2"}}
    assert await store.aget_tuple(config) is not None
    assert await store.aget_tuple(config) is not None
    assert inner.reads == 6
