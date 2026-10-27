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
    fake_settings,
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
async def test_http_client_logging_would_leak_without_quieting() -> None:
    """Shows the guard matters: httpx logs request URLs at INFO when its logger is on.
    A private handler without the redaction filter stands in for an unguarded setup."""
    import io

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("httpx")
    logger.addHandler(handler)
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    url = f"{FAKE_MCP_URL}?tavilyApiKey={SENTINEL}"
    try:
        logger.setLevel(logging.INFO)
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(url)
        assert SENTINEL in stream.getvalue()
        quiet_http_loggers()
        stream.truncate(0)
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get(url)
        assert SENTINEL not in stream.getvalue()
    finally:
        logger.removeHandler(handler)
        quiet_http_loggers()


def test_tracer_redacts_payloads_and_stream_items() -> None:
    """Review finding R11: secrets and key-bearing URLs never leave a real Tracer."""
    from src.telemetry import Tracer

    sent: list[dict[str, Any]] = []
    tracer = Tracer("t", Redactor([SENTINEL]), sink=sent.append)
    url = f"https://mcp.tavily.com/mcp/?tavilyApiKey={SENTINEL}"
    tracer.emit("notice", text=f"key {SENTINEL}", endpoint=url, nested={"a": [url]})
    tracer.stream("token", text=f"oops {SENTINEL}")
    tracer.stream("citation", url=url, title="t")
    dumped = json.dumps(sent) + json.dumps(tracer.events)
    assert SENTINEL not in dumped and "tavilyApiKey" not in dumped
    assert sent[0]["endpoint"] == "https://mcp.tavily.com/mcp/"


def test_tracer_rejects_payload_keys_that_would_hide_the_envelope() -> None:
    from src.telemetry import Tracer

    tracer = Tracer("t", sink=lambda item: None)
    with pytest.raises(ValueError, match="reserved"):
        tracer.emit("notice", kind="x")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["payload_401", "server_error", "rate_limit", "hang"])
async def test_sentinel_never_leaks_on_call_time_failures(
    tmp_path: Path, mode: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Discovery succeeds, then the call fails (auth inside the result, 5xx, 429, hang)."""
    caplog.set_level(logging.DEBUG)
    settings = fake_settings(tavily_call_timeout_seconds=0.3)
    world = make_world(tmp_path, web_scenario(), settings=settings)
    async with world.running():
        await world.deps.tools.tavily.discover()
        world.server.mode, world.server.hang_seconds = mode, 2.0
        result = await world.turn("python news?")
    text = everything(result, world, caplog)
    assert SENTINEL not in text and "tavilyApiKey=" not in text
    assert result.of_type("mcp_tool_call")[0]["status"] != "ok"
    assert all(SENTINEL in url for url in world.server.request_urls)


def test_redactor_keeps_ordinary_query_parameters() -> None:
    redactor = Redactor()
    kept = "https://peps.python.org/search?author=guido&keyword=pep&tokenize=1"
    assert redactor.text(kept) == kept
    assert redactor.text("https://x.org/?Token=1&q=2") == "https://x.org/"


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
