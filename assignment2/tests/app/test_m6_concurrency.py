"""T-REL-02 offline (REL-04): ten concurrent chat streams against one process.

Test doubles: scripted chat models (`test_graph_doubles`), each model call delayed so
that the ten turns overlap, and the sample index. The app is the production
`create_app` served by uvicorn on 127.0.0.1 (one process, one event loop), and the ten
clients stream at the same time over real loopback sockets. Never provider evidence;
T-REL-02 live is an M8 check.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_api_doubles import api_world, live_server
from test_graph_doubles import Scenario, route

from src.api.sse import parse

STREAMS = 10
DELAY_SECONDS = 0.3


def overlapping_scenario() -> Scenario:
    def supervisor(messages: list[Any]) -> str:
        first = "(hop 0 of" in str(messages[-1].content)
        return route("research", "naming") if first else route("finish")

    return Scenario(
        scripts={
            "supervisor": [supervisor],
            "research": ["Functions use lowercase names with underscores."],
            "finalize": ["Functions use lowercase names, with words separated by underscores."],
        },
        delays={"supervisor": DELAY_SECONDS, "research": DELAY_SECONDS, "finalize": DELAY_SECONDS},
    )


@pytest.mark.asyncio
async def test_ten_concurrent_streams_on_one_process_all_complete(tmp_path: Path) -> None:
    api = api_world(tmp_path, overlapping_scenario())

    async def one(client: httpx.AsyncClient, index: int) -> tuple[str, list[Any], float]:
        body = {
            "query": f"How are functions named? ({index})",
            "session_id": f"session-rel02-{index:02d}",
        }
        started = time.monotonic()
        async with client.stream("POST", "/api/chat", json=body) as response:
            assert response.status_code == 200
            text = "".join([chunk async for chunk in response.aiter_text()])
        return body["session_id"], parse(text), time.monotonic() - started

    async with api.running(), live_server(api.app) as base:
        limits = httpx.Limits(max_connections=STREAMS)
        async with httpx.AsyncClient(base_url=base, timeout=60, limits=limits) as client:
            started = time.monotonic()
            results = await asyncio.gather(*(one(client, i) for i in range(STREAMS)))
            wall = time.monotonic() - started
        for _ in range(100):
            if not any(session in api.app.state.gate for session, _, _ in results):
                break
            await asyncio.sleep(0.05)
    for session, frames, _ in results:
        events = [event for event, _ in frames]
        assert events[-1] == "done" and events.count("done") == 1, session
        done = frames[-1][1]
        assert done["status"] == "completed" and done["session_id"] == session
        assert "error" not in events, session
        tokens = "".join(d.get("text", "") for e, d in frames if e == "token")
        assert "lowercase names" in tokens, session
        agents = [d for e, d in frames if e == "trace" and d["type"] == "turn_end"][0]["agents"]
        assert agents == ["research"], session
    # One turn takes at least four delayed model calls; ten in sequence would take
    # ten times as long. The streams overlapped.
    slowest = max(seconds for _, _, seconds in results)
    assert wall < STREAMS * 4 * DELAY_SECONDS / 2, (wall, slowest)
    assert not any(session in api.app.state.gate for session, _, _ in results)
