"""Review finding B4 (faf028b review): the history route waits as long as the guarded
store's own read bound.

At faf028b the route bounded its read at 5 s while the guard bounds every store read
at 8 s. A read of 5 to 8 s (a slow but working store, such as the first call after a
cold start) answered 503 memory_unavailable although the next turn used the earlier
turns, and the guard never recorded a failure, so `/health` said ok. Now the route
waits for the guard's bound plus a margin: a slow read that the guard accepts is
shown, and one the guard times out is a recorded read failure. The production gap
(5 s against 8 s) is scaled down here by setting the route's plain bound to 0.2 s.
Labeled doubles only.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from test_api_doubles import api_world, corpus_scenario

from src.api import history
from src.state.guard import GuardedSaver

SESSION = "history-bound-0001"


class SlowReads(InMemorySaver):
    """LABELED TEST DOUBLE: in-process checkpoints whose reads take `delay` seconds."""

    delay = 0.0

    async def aget_tuple(self, config: Any) -> Any:
        await asyncio.sleep(self.delay)
        return await super().aget_tuple(config)


async def stored_session(
    tmp_path: Path, read_seconds: float
) -> tuple[Any, SlowReads, GuardedSaver]:
    inner = SlowReads()
    store = GuardedSaver(
        lambda: inner, backend="firestore", durable=True, read_seconds=read_seconds
    )
    api = api_world(tmp_path, corpus_scenario())
    api.world.graph.checkpointer = store
    api.app.state.holder.get()  # the lifespan builds it; the ASGI transport runs none
    async with client(api.app) as http:
        response = await http.post(
            "/api/chat", json={"query": "How are functions named?", "session_id": SESSION}
        )
        assert response.status_code == 200
    return api, inner, store


def client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test")


@pytest.mark.asyncio
async def test_a_slow_read_within_the_guard_bound_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "HISTORY_READ_SECONDS", 0.2)
    api, inner, store = await stored_session(tmp_path, read_seconds=1.0)
    inner.delay = 0.5  # slower than the plain bound, within the guard's
    async with client(api.app) as http:
        response = await http.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok" and len(body["messages"]) == 2
    assert store.status()["failing"] == []


@pytest.mark.asyncio
async def test_a_read_past_the_guard_bound_is_a_recorded_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(history, "HISTORY_READ_SECONDS", 0.2)
    api, inner, store = await stored_session(tmp_path, read_seconds=0.5)
    inner.delay = 3.0
    async with client(api.app) as http:
        response = await http.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 503
    assert response.json()["error"] == "memory_unavailable"
    assert "TimeoutError" in response.json()["message"]
    # The guard's own timeout fired, so /health's store status agrees with the 503.
    assert store.status()["failing"] == ["read"]
    assert store.status()["last"]["read"]["error_kind"] == "TimeoutError"


@pytest.mark.asyncio
async def test_a_cold_store_slow_to_connect_and_to_read_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review finding F4: the first request on a new instance builds the store's client
    (within one read bound) and then reads (within another); the route waits for both.
    Scaled down: a 2.0 s guard bound, a 1.6 s client build, and 1.6 s reads."""
    import time

    api, inner, _ = await stored_session(tmp_path, read_seconds=2.0)

    def slow_factory() -> SlowReads:
        time.sleep(1.6)
        return inner

    cold = GuardedSaver(slow_factory, backend="firestore", durable=True, read_seconds=2.0)
    api.world.graph.checkpointer = cold  # a new instance: nothing built yet
    inner.delay = 1.6
    async with client(api.app) as http:
        response = await http.get(f"/api/sessions/{SESSION}/messages")
    assert response.status_code == 200, response.text
    assert len(response.json()["messages"]) == 2
    assert cold.status()["failing"] == []
