"""Each tool round tells the agent where it is in the loop (ADR 0040 P11): how many
rounds remain, the calls allowed per round, and that the last tool round is the last.
The limits themselves (3 rounds, 4 calls; ADR 0025) are unchanged.

Test doubles: scripted chat models record the prompts each round receives.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call


def round_prompts(scenario: Scenario) -> list[str]:
    return [str(call[-1].content) for call in scenario.seen["research"]]


@pytest.mark.asyncio
async def test_every_round_states_the_rounds_left_and_the_last_round_says_so(
    tmp_path: Path,
) -> None:
    search = AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="naming")])
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [search, search, search, "Use snake_case [S1]."],
            "finalize": ["Use snake_case [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("How are functions named?")
    prompts = round_prompts(scenario)
    assert len(prompts) == 4  # three tool rounds, then the answer round
    assert "Round 1 of at most 3 tool rounds (2 more after this one)" in prompts[0]
    assert "at most 4 tool calls per round" in prompts[0]
    assert "Round 2 of at most 3 tool rounds (1 more after this one)" in prompts[1]
    assert "Round 3 of 3: this is your last tool round" in prompts[2]
    assert "after this round you must answer" in prompts[2]
    # The answer round keeps the tools bound, but says nothing more will run (ADR 0044).
    assert "The 3 tool rounds are used" in prompts[3]
    assert "a tool call made now will not run" in prompts[3]
