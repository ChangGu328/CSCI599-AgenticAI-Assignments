"""Rubric audit G84 (owner decision 2026-10-27T23:45:48Z, ADR 0044): lenient usage
limits on the public chat route, checked as part of T-REL-03 (bounds).

A per-client turn rate and a daily spend ceiling refuse a new turn with HTTP 429,
a `Retry-After` header, and a plain message before any stream opens, so no model is
called and nothing hangs; `/health` reports the ceiling when near or reached. Before
the fix there was no limit of any kind. Labeled test doubles only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, corpus_scenario
from test_graph_doubles import fake_settings

from src.api.sse import parse


def client_for(app: Any) -> httpx.AsyncClient:
    app.state.holder.get()
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test")


async def ask(client: httpx.AsyncClient, session: str, **headers: str) -> httpx.Response:
    return await client.post(
        "/api/chat",
        json={"query": "How are functions named?", "session_id": session},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_the_turn_rate_refuses_with_429_before_any_model_call(tmp_path: Path) -> None:
    api = api_world(
        tmp_path, corpus_scenario(), settings=fake_settings(rate_limit_turns_per_hour=2)
    )
    async with client_for(api.app) as client:
        first = await ask(client, "limits-session-1")
        second = await ask(client, "limits-session-2")
        calls = len(api.scenario.calls)
        third = await ask(client, "limits-session-3")
    assert first.status_code == second.status_code == 200
    assert parse(second.text)[-1][0] == "done"
    assert third.status_code == 429
    assert third.headers["content-type"].startswith("application/json")
    retry = int(third.headers["retry-after"])
    assert 3000 < retry <= 3600
    body = third.json()
    assert body["error"] == "rate_limited"
    assert body["retry_after_seconds"] == retry
    assert "2 conversation turns in the last hour" in body["message"]
    assert len(api.scenario.calls) == calls, "a refused turn calls no model"


@pytest.mark.asyncio
async def test_a_spoofed_forwarded_hop_does_not_reset_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Cloud Run the client is the rightmost X-Forwarded-For hop, which Google's
    front end appends; hops a client sends sit to its left (coordinator, ADR 0044)."""
    monkeypatch.setenv("K_SERVICE", "csci599-a2")
    settings = fake_settings(rate_limit_turns_per_hour=1)
    api = api_world(tmp_path, corpus_scenario(), settings=settings)
    real = "203.0.113.9"
    async with client_for(api.app) as client:
        first = await ask(client, "limits-session-a", **{"x-forwarded-for": real})
        # The same client sends a made-up first hop: the front end still appends its
        # real address at the right-hand end.
        spoofed = await ask(
            client, "limits-session-b", **{"x-forwarded-for": f"198.51.100.7, {real}"}
        )
        other = await ask(client, "limits-session-c", **{"x-forwarded-for": "198.51.100.7"})
    assert (first.status_code, spoofed.status_code, other.status_code) == (200, 429, 200)


def test_the_client_hop_setting() -> None:
    from src.api.limits import client_address

    cloud = {"K_SERVICE": "csci599-a2"}
    header = {"x-forwarded-for": "198.51.100.7, 203.0.113.9, 192.0.2.1"}
    assert client_address(header, "10.0.0.2", cloud) == "192.0.2.1"
    assert client_address(header, "10.0.0.2", cloud, "rightmost") == "192.0.2.1"
    # Behind a load balancer that appends one more hop, the client is second from right.
    assert client_address(header, "10.0.0.2", cloud, "2") == "203.0.113.9"
    # Fewer hops than the setting names, or no header: the socket peer.
    assert client_address(header, "10.0.0.2", cloud, "4") == "10.0.0.2"
    assert client_address({}, "10.0.0.2", cloud) == "10.0.0.2"
    # Off Cloud Run the header is never read.
    assert client_address(header, "10.0.0.2", {}) == "10.0.0.2"


def test_an_invalid_client_hop_setting_falls_back_to_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api.runtime import load_settings

    monkeypatch.setenv("RATE_LIMIT_CLIENT_HOP", "leftmost")
    loaded = load_settings()
    assert loaded.settings.rate_limit_client_hop == "rightmost"
    assert "rate_limit_client_hop" in loaded.rejected


@pytest.mark.asyncio
async def test_the_daily_spend_ceiling_refuses_and_health_reports_it(tmp_path: Path) -> None:
    api = api_world(
        tmp_path, corpus_scenario(), settings=fake_settings(daily_spend_limit_usd=0.000001)
    )
    async with client_for(api.app) as client:
        first = await ask(client, "spend-session-1")
        health = (await client.get("/health")).json()
        second = await ask(client, "spend-session-2")
    assert first.status_code == 200
    costs = [
        d.get("total_cost_usd")
        for e, d in parse(first.text)
        if e == "trace" and d.get("type") == "llm_call"
    ]
    assert costs and sum(float(c or 0) for c in costs) > 0.000001
    part = health["components"]["usage_limits"]
    assert part["status"] == "degraded" and part["state"] == "limit_reached"
    assert part["spent_today_usd"] > 0 and part["scope"] == "this instance"
    assert health["status"] == "degraded"
    assert second.status_code == 429
    body = second.json()
    assert body["error"] == "spend_limit_reached"
    assert "daily model spending limit (USD 0.00)" in body["message"]
    assert "00:00 UTC" in body["message"]
    assert int(second.headers["retry-after"]) == body["retry_after_seconds"] > 0


@pytest.mark.asyncio
async def test_default_limits_are_lenient_and_reported_ok(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    async with client_for(api.app) as client:
        responses = [await ask(client, f"default-session-{i}") for i in range(3)]
        health = (await client.get("/health")).json()
    assert [r.status_code for r in responses] == [200, 200, 200]
    part = health["components"]["usage_limits"]
    assert part["status"] == "ok" and part["state"] == "ok"
    assert part["turns_per_hour_per_client"] == 60
    assert part["daily_spend_limit_usd"] == 5.0


def test_the_ceiling_resets_at_utc_midnight_and_reports_near() -> None:
    from src.api.limits import UsageLimits

    moment = [datetime(2026, 10, 28, 23, 30, tzinfo=UTC)]
    limits = UsageLimits(0, 1.0, now=lambda: moment[0])
    limits.add_cost(0.85)
    assert limits.status()["state"] == "near_limit" and limits.status()["status"] == "ok"
    assert limits.check("client") is None
    limits.add_cost(0.20)
    refusal = limits.check("client")
    assert refusal is not None and refusal.code == "spend_limit_reached"
    assert refusal.retry_after_seconds == 1800 and "about 30 minutes" in refusal.message
    moment[0] += timedelta(hours=1)
    assert limits.check("client") is None
    assert limits.status()["spent_today_usd"] == 0


def test_zero_turns_a_limit_off() -> None:
    from src.api.limits import UsageLimits

    limits = UsageLimits(0, 0)
    for _ in range(500):
        limits.record_turn("one-client")
    limits.add_cost(1_000.0)
    assert limits.check("one-client") is None
    assert limits.status()["state"] == "ok"


def test_the_rate_message_uses_the_right_number() -> None:
    """Found in the M6 browser recheck after the page merge: a limit of 1 read
    "1 conversation turns"."""
    from src.api.limits import UsageLimits

    for limit, phrase in ((1, "1 conversation turn in"), (60, "60 conversation turns in")):
        limits = UsageLimits(limit, 0)
        for _ in range(limit):
            limits.record_turn("client")
        refusal = limits.check("client")
        assert refusal is not None and phrase in refusal.message, refusal
