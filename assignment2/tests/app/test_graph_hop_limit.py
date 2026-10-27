"""T-ORCH-06: a supervisor that never finishes stops at the hop limit with a notice, and
no recursion error reaches the caller (ORCH-09)."""

from __future__ import annotations

from itertools import count
from pathlib import Path
from typing import Any

import pytest
from test_graph_doubles import Scenario, fake_settings, make_world, route


def endless_supervisor() -> Any:
    numbers = count(1)

    def respond(messages: Any) -> str:
        return route("data", f"count step {next(numbers)}", "keep going")

    return respond


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [1, 3, 6])
async def test_hop_limit_finishes_gracefully(tmp_path: Path, limit: int) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [endless_supervisor()],
            "data": ["A data answer without tools."],
            "finalize": ["Partial answer."],
        }
    )
    world = make_world(tmp_path, scenario, settings=fake_settings(graph_hop_limit=limit))
    result = await world.turn("loop forever")
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert not [i for i in result.items if i.get("kind") == "error"]
    assert len(result.state["agent_results"]) == limit
    routes = result.of_type("agent_route")
    assert [e["next_agent"] for e in routes] == ["data"] * limit + ["finish"]
    assert routes[-1]["source"] == "hop_limit"
    assert result.state["hop_count"] == limit
    # The supervisor model is not called once the limit is reached.
    assert scenario.roles().count("supervisor") == limit
    assert f"limit of {limit} agent delegations" in result.answer
    assert result.state["answer_status"] == "partial"


@pytest.mark.asyncio
async def test_default_hop_limit_is_documented_value(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    assert world.settings.graph_hop_limit == 6
