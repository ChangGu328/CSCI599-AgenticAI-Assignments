"""Rubric audit G40 (ADR 0044): a failed warm-up discovery does not block web search.

On a new Cloud Run instance the background warm-up's Tavily discovery can run out of
time while CPU is throttled between requests. Before the fix that timeout opened the
60 s Tavily-unavailable window, so the grader's first web question got
status=unavailable with attempts=0 and no new discovery (the audit's probe A). Now the
warm-up only marks Tavily degraded, and the first request discovers again at once.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from test_graph_doubles import Scenario, fake_settings, make_world

from src.api.app import _warm_up
from src.api.runtime import Runtime, memory_status
from src.graph import dependency_status


def slow_first_discovery(world: Any) -> list[str]:
    """The first discovery outlasts the discovery timeout; later ones are normal."""
    tavily = world.deps.tools.tavily
    real = tavily._load
    seen: list[str] = []

    async def load() -> Any:
        seen.append("load")
        if len(seen) == 1:
            await asyncio.sleep(5)
        return await real()

    tavily._load = load
    return seen


@pytest.mark.asyncio
async def test_warm_up_timeout_leaves_the_first_request_free_to_discover(tmp_path: Path) -> None:
    settings = fake_settings(tavily_discovery_timeout_seconds=0.2)
    world = make_world(tmp_path, Scenario(scripts={}), settings=settings)
    loads = slow_first_discovery(world)
    runtime = Runtime(world.deps, world.graph, memory_status(settings))
    status: dict[str, Any] = {}
    async with world.running():
        await _warm_up(runtime, status)
        assert status["tavily_mcp"].startswith("failed")
        tavily = dependency_status(world.deps)["components"]["tavily_mcp"]
        assert tavily["status"] == "degraded"
        assert tavily["retry_in_seconds"] == 0
        outcome = await world.deps.tools.tavily.call("tavily_search", {"query": "python"})
    assert outcome.status == "ok", (outcome.status, outcome.error_kind, outcome.attempts)
    assert len(loads) == 2
    after = dependency_status(world.deps)["components"]["tavily_mcp"]
    assert after["state"] == "available"


@pytest.mark.asyncio
async def test_a_request_discovery_timeout_still_opens_the_window(tmp_path: Path) -> None:
    settings = fake_settings(tavily_discovery_timeout_seconds=0.2)
    world = make_world(tmp_path, Scenario(scripts={}), settings=settings)
    loads = slow_first_discovery(world)
    async with world.running():
        first = await world.deps.tools.tavily.call("tavily_search", {"query": "python"})
        second = await world.deps.tools.tavily.call("tavily_search", {"query": "python"})
    assert first.status == "unavailable" and first.error_kind == "timeout"
    # ADR 0034 section 8: a request's failed discovery waits out the retry window.
    assert second.status == "unavailable" and second.attempts == 0
    assert len(loads) == 1
