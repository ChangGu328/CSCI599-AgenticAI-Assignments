"""Review finding B10 (faf028b review): the daily spend ceiling counts the model calls
of a turn the client left.

At faf028b the ceiling added only the cost in `llm_call` trace events, which a call
emits when it completes. A turn the client left (or the server stopped) cancels its
running call, and that call, usually the final answer, the largest one, was never
counted, so a client that closes each connection once tokens start could overspend
DAILY_SPEND_LIMIT_USD several times over. Now every model attempt is charged when it
ends, by reported usage or, when none was reported, by its estimated prompt and the
text it streamed. Labeled doubles: scripted models that stream slowly, served with
uvicorn on 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from serve_slow_stream_doubles import executor as slow_executor
from serve_slow_stream_doubles import scenario as slow_scenario
from test_api_doubles import api_world, live_server
from test_graph_doubles import fake_settings


@pytest.mark.asyncio
async def test_a_turn_the_client_left_is_charged_for_its_cut_call(tmp_path: Path) -> None:
    script = slow_scenario()
    settings = fake_settings(daily_spend_limit_usd=100.0)
    api = api_world(tmp_path, script, settings=settings)
    api.world.deps.executor = slow_executor(script, settings, 0.0)
    completed_costs: list[float] = []
    tokens = 0
    async with live_server(api.app) as base, httpx.AsyncClient(base_url=base, timeout=30) as http:
        body = {"query": "How are functions named?", "session_id": "spend-leave-1"}
        async with http.stream("POST", "/api/chat", json=body) as response:
            event = ""
            async for line in response.aiter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:])
                    if event == "trace" and data.get("type") == "llm_call":
                        completed_costs.append(float(data.get("total_cost_usd") or 0.0))
                    if event == "token":
                        tokens += 1
                        if tokens == 3:
                            break  # the client leaves while the final answer streams
        # The server cancels the turn once it sees the connection close.
        deadline = time.monotonic() + 10
        spent = 0.0
        while time.monotonic() < deadline:
            health: dict[str, Any] = (await http.get("/health")).json()
            spent = health["components"]["usage_limits"]["spent_today_usd"]
            if spent > round(sum(completed_costs), 6):
                break
            await asyncio.sleep(0.1)
    assert completed_costs, "the supervisor and the agent completed before the client left"
    assert spent > round(sum(completed_costs), 6), (spent, completed_costs)
