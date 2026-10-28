"""Review finding B7 (faf028b review): the stored-state scrub runs inside the guarded
write.

At faf028b GuardedSaver scrubbed a checkpoint before its guarded write began, so an
exception in the scrub escaped LangGraph's exit write: a fully streamed answer ended
with an error frame, the conversation was not saved, `state_save` said "empty", and
`/health` still said ok. Now a scrub failure is a failed write like any other: it is
recorded, the turn completes, and `state_save` reports "failed". Labeled doubles: a
scrub that raises, an in-memory store, and scripted models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from test_graph_doubles import Scenario, make_world, route

from src.graph import build_graph
from src.state.guard import GuardedSaver, turn_scope


class ScrubFailure(ValueError):
    """TEST DOUBLE: raised by the labeled scrub below."""


def failing_scrub(value: Any) -> Any:
    raise ScrubFailure("scripted scrub failure")


def guarded(scrub: Any = failing_scrub) -> GuardedSaver:
    return GuardedSaver(
        lambda: InMemorySaver(), backend="test", durable=True, name="TestStore", scrub=scrub
    )


@pytest.mark.asyncio
async def test_a_scrub_failure_is_a_recorded_write_failure() -> None:
    saver = guarded()
    config: Any = {"configurable": {"thread_id": "t1", "checkpoint_ns": ""}}
    checkpoint: Any = {
        "v": 1,
        "id": "1",
        "ts": "2026-10-28T00:00:00+00:00",
        "channel_values": {"messages": []},
        "channel_versions": {},
        "versions_seen": {},
    }
    with turn_scope() as writes:
        returned = await saver.aput(config, checkpoint, {}, {})
        await saver.aput_writes(config, [("messages", ["x"])], "task-1")
    assert returned["configurable"]["checkpoint_id"] == "1"
    assert (writes.attempted, writes.failed, writes.error_kind) == (2, 2, "ScrubFailure")
    status = saver.status()
    assert status["status"] == "degraded" and status["failing"] == ["write"]
    assert status["last"]["write"]["error_kind"] == "ScrubFailure"


@pytest.mark.asyncio
async def test_a_turn_whose_scrub_fails_still_completes(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("finish", reason="direct reply")],
            "finalize": ["Hello! Ask me about PEPs."],
        }
    )
    world = make_world(tmp_path, scenario)
    saver = guarded()
    world.graph = build_graph(world.deps, checkpointer=saver)
    result = await world.turn("Hello", session="scrub-guard-1")
    assert [i for i in result.items if i.get("kind") == "error"] == []
    assert result.tokens == "Hello! Ask me about PEPs."
    assert result.of_type("turn_end")[0]["status"] == "completed"
    save = result.of_type("state_save")[0]
    assert (save["status"], save["error_kind"]) == ("failed", "ScrubFailure")
    assert saver.status()["failing"] == ["write"]
