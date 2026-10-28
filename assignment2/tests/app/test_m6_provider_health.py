"""One provider down shows in /health (ADR 0040 P14): `providers` is degraded and
names the provider, while the answer still streams from the others. Over labeled
doubles: scripted chat models, one of which always fails to connect.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_graph_doubles import Scenario, fake_settings, make_world, route

from src.graph import dependency_status
from src.llm import LLMExecutor, Timeouts

ROLES = ("supervisor", "research", "summary", "data", "finalize", "unknown")


class ScriptedProviderConnectionError(Exception):
    """LABELED TEST DOUBLE failure: what a provider SDK raises when unreachable."""


def scenario() -> Scenario:
    return Scenario(
        scripts={"supervisor": [route("finish", reason="direct")], "finalize": ["Hello there."]}
    )


@pytest.mark.parametrize("down", ["openai", "anthropic", "google"])
def test_an_open_circuit_degrades_providers_and_names_it(tmp_path: Path, down: str) -> None:
    world = make_world(tmp_path, scenario())
    breaker = world.deps.executor.breaker
    for _ in range(breaker.failure_threshold):
        breaker.record_failure(down)  # type: ignore[arg-type]
    assert world.deps.executor.health()[down].circuit == "open"
    providers = dependency_status(world.deps)["components"]["providers"]
    assert providers["status"] == "degraded"
    assert providers.get("degraded_providers") == [down]
    assert providers["detail"][down].get("status") == "degraded"


@pytest.mark.asyncio
async def test_a_turn_with_one_provider_down_still_answers_and_is_reported(
    tmp_path: Path,
) -> None:
    script = scenario()
    error = ScriptedProviderConnectionError("scripted outage")
    script.failures = {("google", role): error for role in ROLES}
    world = make_world(tmp_path, script, settings=fake_settings(llm_circuit_failure_threshold=1))
    result = await world.turn("Hello")
    assert result.answer  # another provider answered
    providers = dependency_status(world.deps)["components"]["providers"]
    assert providers["status"] == "degraded"
    assert providers.get("degraded_providers") == ["google"]


def test_a_missing_key_degrades_providers(tmp_path: Path) -> None:
    script = scenario()
    world = make_world(tmp_path, script)
    from test_graph_doubles import ScenarioChatModel

    models = {
        p: ScenarioChatModel(provider=p, scenario=script) for p in ("openai", "anthropic", "google")
    }
    world.deps.executor = LLMExecutor(
        world.settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": False, "google": True},
        timeouts=Timeouts(first_output_seconds=5.0, call_seconds=10.0),
    )
    providers = dependency_status(world.deps)["components"]["providers"]
    assert providers["status"] == "degraded"
    assert providers.get("degraded_providers") == ["anthropic"]


def test_all_providers_healthy_reads_ok(tmp_path: Path) -> None:
    world = make_world(tmp_path, scenario())
    providers = dependency_status(world.deps)["components"]["providers"]
    assert providers["status"] == "ok"
