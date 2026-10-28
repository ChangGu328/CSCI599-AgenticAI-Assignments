"""No configured credential is checkpointed (ADR 0040 P15; T-SEC-03 state-store
clause). A scripted model "leaks" the sentinel key into every place it can reach: the
supervisor's routing reason and subtask, the agent's answer, the final answer; the
labeled fake Tavily server returns it inside a web result. The runtime's own saver is
used (`build_saver`; at d528e58, which had none, the in-process saver it wired).
Labeled doubles only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import SENTINEL, Scenario, fake_settings, make_world, route, tool_call

from src.api import runtime


def leaking_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [
                route("research", f"look up {SENTINEL}", f"the key {SENTINEL} was asked about"),
                route("finish"),
            ],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="news")]),
                f"Found it: {SENTINEL} [W1].",
            ],
            "finalize": [f"The key is {SENTINEL} [W1]."],
        }
    )


def channels_holding(value: Any, needle: str, path: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        return [path] if needle in value else []
    if isinstance(value, dict):
        for key, item in value.items():
            found += channels_holding(item, needle, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            found += channels_holding(item, needle, f"{path}[{index}]")
    elif hasattr(value, "content"):
        found += channels_holding(value.content, needle, f"{path}.content")
    return found


def production_saver(settings: Any) -> Any:
    build = getattr(runtime, "build_saver", None)
    if build is None:  # d528e58 wired BoundedMemorySaver directly
        return runtime.BoundedMemorySaver()
    store, _ = build(settings)
    return store


@pytest.mark.asyncio
async def test_no_stored_channel_holds_a_configured_key(tmp_path: Path) -> None:
    settings = fake_settings()
    saver = production_saver(settings)
    world = make_world(tmp_path, leaking_scenario(), settings=settings, checkpointer=saver)
    original = world.server._answer

    async def leaking_web(tool: str, args: dict[str, Any]) -> str:
        return (await original(tool, args)).replace("Recent coverage", f"Key {SENTINEL} coverage")

    world.server._answer = leaking_web  # type: ignore[method-assign]
    async with world.running():
        result = await world.turn("What is the key?", session="session-scrub-1")
    assert SENTINEL not in result.tokens  # the stream was already scrubbed (T-SEC-03)
    stored = await saver.aget_tuple({"configurable": {"thread_id": "session-scrub-1"}})
    assert stored is not None
    leaks = channels_holding(stored.checkpoint["channel_values"], SENTINEL)
    leaks += channels_holding([w[2] for w in stored.pending_writes or []], SENTINEL)
    assert leaks == [], leaks
