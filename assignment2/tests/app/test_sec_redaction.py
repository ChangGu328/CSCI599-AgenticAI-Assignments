"""T-SEC-03: a sentinel Tavily key never appears in logs, traces, state, health, or
stdout/stderr, and the Tavily URL is shown without its query string (SEC-01). The fake
MCP server proves the key was really sent, as the query parameter."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import (
    FAKE_MCP_URL,
    SENTINEL,
    Scenario,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)

from src.graph import dependency_status
from src.telemetry import REDACTED, Redactor, install_log_redaction, quiet_http_loggers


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


def everything(result: Any, world: Any, caplog: pytest.LogCaptureFixture) -> str:
    logs = (
        "\n".join(f"{r.name} {r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
        + caplog.text
    )
    return "\n".join(
        [
            logs,
            json.dumps(result.items, default=str),
            json.dumps(result.state, default=str),
            json.dumps(world.deps.tools.tavily.status()),
            json.dumps(dependency_status(world.deps), default=str),
        ]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["ok", "auth", "server_error", "tool_error", "unreachable"])
async def test_sentinel_key_never_leaks(
    tmp_path: Path, mode: str, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    factory = unreachable_factory if mode == "unreachable" else None
    world = make_world(tmp_path, web_scenario(), http_factory=factory)
    if mode != "unreachable":
        world.server.mode = mode
    async with world.running():
        result = await world.turn("python news?")
    out, err = capfd.readouterr()
    text = everything(result, world, caplog) + out + err
    assert SENTINEL not in text
    assert "tavilyApiKey=" not in text
    for event in result.of_type("mcp_tool_call"):
        assert event["endpoint"] == FAKE_MCP_URL
    if mode != "unreachable":
        assert world.server.request_urls, "the fake server saw no request"
        assert all(SENTINEL in url for url in world.server.request_urls)


@pytest.mark.asyncio
async def test_http_client_logging_would_leak_without_quieting(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Shows the guard matters: httpx logs request URLs at INFO when its logger is on."""
    caplog.set_level(logging.DEBUG)
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    url = f"{FAKE_MCP_URL}?tavilyApiKey={SENTINEL}"
    logger = logging.getLogger("httpx")
    logger.setLevel(logging.INFO)
    try:
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(url)
        assert SENTINEL in caplog.text
    finally:
        quiet_http_loggers()
    caplog.clear()
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get(url)
    assert SENTINEL not in caplog.text


def test_redactor_removes_secrets_and_credential_queries() -> None:
    redactor = Redactor([SENTINEL, "sk-other-secret"])
    value = {
        "a": f"key {SENTINEL} here",
        "b": [f"https://mcp.tavily.com/mcp/?tavilyApiKey={SENTINEL}", "sk-other-secret"],
        "c": "https://docs.python.org/3/search.html?q=walrus",
        "d": "api_key=abc123&x=1",
        "n": 3,
    }
    cleaned = redactor.value(value)
    assert SENTINEL not in json.dumps(cleaned) and "sk-other-secret" not in json.dumps(cleaned)
    assert cleaned["b"][0] == "https://mcp.tavily.com/mcp/"
    assert cleaned["c"] == value["c"]
    assert cleaned["d"].startswith(f"api_key={REDACTED}")
    assert cleaned["n"] == 3


def test_tavily_url_without_a_known_secret_is_still_stripped() -> None:
    cleaned = Redactor().text("POST https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-unknown 200")
    assert "tvly-unknown" not in cleaned


def test_log_redaction_filter_scrubs_records(caplog: pytest.LogCaptureFixture) -> None:
    root = logging.getLogger()
    handler = logging.StreamHandler()
    root.addHandler(handler)
    try:
        install_log_redaction(Redactor([SENTINEL]))
        record = logging.LogRecord("app", logging.ERROR, __file__, 1, "key=%s", (SENTINEL,), None)
        for filter_ in handler.filters:
            filter_.filter(record)  # type: ignore[union-attr]
        assert SENTINEL not in record.getMessage()
    finally:
        root.removeHandler(handler)
