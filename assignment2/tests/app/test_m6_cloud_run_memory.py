"""Rubric audit G74 (ADR 0044): in-process memory on Cloud Run is reported degraded.

A Cloud Run revision deployed without STATE_BACKEND=firestore used to keep
conversations in process memory while /health called conversation memory "ok", so
the claimed durable multi-turn state would silently be in-process only.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from test_graph_doubles import Scenario, make_world

from src.api.app import create_app
from src.api.runtime import LoadedSettings, Runtime, memory_status


def _health(tmp_path: Path) -> dict:  # type: ignore[type-arg]
    world = make_world(tmp_path, Scenario(scripts={}))
    runtime = Runtime(world.deps, world.graph, memory_status(world.settings))
    app = create_app(
        loaded=LoadedSettings(world.settings), runtime_factory=lambda _: runtime, warm_up=False
    )
    app.state.holder.get()  # the lifespan builds it; the ASGI transport runs no lifespan
    transport = httpx.ASGITransport(app=app)

    async def get() -> dict:  # type: ignore[type-arg]
        async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
            return (await client.get("/health")).json()

    import asyncio

    return asyncio.run(get())


def test_memory_backend_on_cloud_run_is_degraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K_SERVICE", "csci599-a2")
    body = _health(tmp_path)
    memory = body["components"]["conversation_memory"]
    assert memory["backend"] == "memory"
    assert memory["durable"] is False
    assert memory["status"] == "degraded"
    assert "STATE_BACKEND=firestore" in memory["note"]
    assert body["status"] == "degraded"


def test_memory_backend_locally_stays_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("K_SERVICE", raising=False)
    memory = _health(tmp_path)["components"]["conversation_memory"]
    assert memory["status"] == "ok"
    assert "note" not in memory


def test_firestore_backend_on_cloud_run_is_not_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K_SERVICE", "csci599-a2")
    world = make_world(tmp_path, Scenario(scripts={}))
    settings = world.settings.model_copy(update={"state_backend": "firestore"})
    part = memory_status(settings)
    assert part["status"] == "ok"
    assert part["durable"] is True
