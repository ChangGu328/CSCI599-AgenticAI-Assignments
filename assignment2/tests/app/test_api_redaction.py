"""T-SEC-03 for SSE frames (ADR 0025): a sentinel Tavily key never appears in any SSE
frame, response header, `/health` or chunk response, or log record of the API, and
the Tavily URL is shown without its query string. M4's `test_sec_redaction.py`
covers logs, trace events, and stream items inside the graph.

The fake MCP server (a LABELED TEST DOUBLE) proves the key was really sent as the
`tavilyApiKey` query parameter, so the absence checks are not vacuous. Two turns
also push the sentinel at the API layer on purpose: an exception whose message holds
the key and a full Tavily URL, and stream items that carry them.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_api_doubles import (
    api_world,
    no_network,  # noqa: F401 - autouse guard
)
from test_graph_doubles import FAKE_MCP_URL, SENTINEL, Scenario, route, tool_call

LEAKY_URL = f"{FAKE_MCP_URL}?tavilyApiKey={SENTINEL}"


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [
                route("research", "news"),
                route("summary", "coverage"),
                route("finish"),
            ],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="python news")]),
                "News [W1].",
            ],
            "summary": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="coverage")]),
                "Coverage [W1].",
            ],
            "finalize": ["News [W1]."],
        }
    )


async def raw_chat(app: Any, query: str) -> str:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        response = await client.post("/api/chat", json={"query": query})
    headers = "\n".join(f"{k}: {v}" for k, v in response.headers.items())
    return f"{headers}\n\n{response.text}"


def assert_clean(text: str) -> None:
    assert SENTINEL not in text
    assert "tavilyApiKey" not in text
    assert "tavilyapikey" not in text.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["ok", "auth", "payload_401", "server_error"])
async def test_sse_frames_never_carry_the_tavily_key(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    caplog.set_level(logging.DEBUG)
    api = api_world(tmp_path, web_scenario())
    api.world.server.mode = mode
    async with api.running():
        raw = await raw_chat(api.app, "What is the latest Python news?")
    # The key really went to the (fake) server, as the query parameter.
    assert any(SENTINEL in url for url in api.world.server.request_urls)
    assert "event: done" in raw
    assert_clean(raw)
    # The endpoint is shown, without its query string.
    assert '"endpoint":"http://fake-tavily.test/mcp/"' in raw
    assert_clean(caplog.text + "\n".join(r.getMessage() for r in caplog.records))


@pytest.mark.asyncio
async def test_a_key_in_an_exception_message_never_reaches_a_frame(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    class Leaky:
        async def astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            yield ("custom", {"kind": "trace", "type": "node_start", "seq": 2})
            raise RuntimeError(f"request to {LEAKY_URL} failed with key {SENTINEL}")

    api = api_world(tmp_path, web_scenario(), graph=Leaky())
    raw = await raw_chat(api.app, "Anything")
    assert "event: error" in raw and raw.rstrip().splitlines()[-2] == "event: done"
    assert_clean(raw)
    assert_clean(caplog.text)


@pytest.mark.asyncio
async def test_stream_items_that_carry_the_key_are_redacted_at_the_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def leaking_stream_turn(*args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        yield {
            "kind": "trace",
            "type": "mcp_tool_call",
            "seq": 1,
            "endpoint": LEAKY_URL,
            "detail": {"nested": [f"key={SENTINEL}", LEAKY_URL]},
        }
        yield {"kind": "token", "text": f"echo {SENTINEL} and {LEAKY_URL}"}
        yield {"kind": "citation", "marker": "W1", "url": LEAKY_URL, "title": SENTINEL}
        yield {"kind": "error", "message": f"failed: {LEAKY_URL}"}
        yield {"kind": "result", "state": {"final_answer": SENTINEL}}

    monkeypatch.setattr("src.api.chat.stream_turn", leaking_stream_turn)
    api = api_world(tmp_path, web_scenario())
    raw = await raw_chat(api.app, "Anything")
    assert raw.count("event: ") == 5
    assert_clean(raw)
    # The URL survives without its query string, so the source stays inspectable.
    assert "http://fake-tavily.test/mcp/" in raw


def test_health_and_chunk_responses_never_carry_the_key(tmp_path: Path) -> None:
    api = api_world(tmp_path, web_scenario())
    with TestClient(api.app) as client:
        health = client.get("/health")
        chunk = client.get("/api/chunks/pep-0001%23s01-c01")
    for response in (health, chunk):
        assert_clean(json.dumps(dict(response.headers)) + response.text)
    assert health.json()["components"]["tavily_mcp"]["endpoint"] == "http://fake-tavily.test/mcp/"
