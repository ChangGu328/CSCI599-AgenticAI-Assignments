"""Genuine stdio MCP fault tests with a clearly labeled deterministic model double."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import httpx
import psutil
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from mcp.shared.exceptions import MCPError
from pydantic import SecretStr

import app.mcp_gateway as gateway_module
from app.api import create_app
from app.mcp_gateway import MCPGateway, _decline_elicitation, _discover, _object_schema
from app.settings import Settings

FIXTURE = Path(__file__).resolve().parent / "fixtures/mcp_fault_server.py"
DIAGNOSTIC = "SYNTHETIC_PRIVATE_MCP_DIAGNOSTIC"
PUBLIC_NAME = "weather_geocode_location"


@asynccontextmanager
async def fault_gateway(tmp_path: Path, mode: str) -> AsyncIterator[MCPGateway]:
    """Use the installed transport, session, adapter, discovery, and production gateway."""
    async with AsyncExitStack() as stack:
        output = stack.enter_context(open(os.devnull, "w", encoding="ascii"))
        transport = StdioTransport(
            command=sys.executable,
            args=[str(FIXTURE), mode, str(tmp_path / "child.pid")],
            env={
                "HOME": str(tmp_path),
                "TMPDIR": str(tmp_path),
                "PATH": os.defpath,
                "USER": "mcp-test",
                "LOGNAME": "mcp-test",
                "SHELL": "/bin/false",
                "TERM": "dumb",
                "PYTHONNOUSERSITE": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            cwd=str(tmp_path),
            keep_alive=False,
            log_file=output,
        )
        client = Client(
            transport, timeout=2, init_timeout=2, elicitation_handler=_decline_elicitation
        )
        bindings, inventory = await _discover(
            stack,
            client,
            "open_meteo",
            "stdio",
            {
                PUBLIC_NAME: (
                    ("geocoding",),
                    _object_schema({"name": {"type": "string"}}, ["name"]),
                    "Synthetic public lookup for an offline protocol test.",
                )
            },
        )
        gateway = MCPGateway(bindings, [inventory], tmp_path)
        assert client.is_connected()
        try:
            yield gateway
        finally:
            gateway._closed = True
    assert not client.is_connected()


def assert_child_stopped(tmp_path: Path) -> None:
    """Check the exact fixture PID, never kill unrelated child processes."""
    marker = tmp_path / "child.pid"
    assert marker.is_file()
    assert not psutil.pid_exists(int(marker.read_text(encoding="ascii")))


def tool_call(identifier: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": PUBLIC_NAME, "args": {"name": "Public City"}, "id": identifier}],
    )


class ScriptedModel:
    """Fixed test dialogue; this double does not establish real model behavior."""

    def __init__(self, replies: list[AIMessage]) -> None:
        self._replies = iter(replies)
        self.histories: list[list[BaseMessage]] = []

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        self.histories.append(messages)
        return next(self._replies)


@pytest.mark.asyncio
async def test_startup_eof_is_bounded_and_cleans_child(tmp_path: Path) -> None:
    started = time.monotonic()
    with pytest.raises(MCPError):
        async with asyncio.timeout(8), fault_gateway(tmp_path, "startup_eof"):
            pytest.fail("An unavailable fixture must not complete discovery.")
    assert time.monotonic() - started < 8
    assert_child_stopped(tmp_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,error_code",
    [
        ("call_eof", "transport_error"),
        ("server_error", "server_tool_error"),
        ("malformed_json", "invalid_tool_response"),
        ("malformed_envelope", "invalid_tool_response"),
        ("nested_json", "invalid_tool_response"),
        ("timeout", "tool_timeout"),
    ],
)
async def test_protocol_fault_is_sanitized_and_http_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, error_code: str
) -> None:
    # Handshake retains a generous independent deadline. Only tools/call is shortened.
    monkeypatch.setattr(gateway_module, "TOOL_TIMEOUT_SECONDS", 0.5)
    dead_transport = mode == "call_eof"
    model = ScriptedModel(
        [
            tool_call("first"),
            AIMessage(content="The public lookup could not be completed."),
            *(
                [AIMessage(content="The independent request succeeded.")]
                if dead_transport
                else [tool_call("second"), AIMessage(content="The public lookup recovered.")]
            ),
        ]
    )
    config = Settings(openai_key=SecretStr("synthetic"), mcp_mode="off")
    async with asyncio.timeout(12), fault_gateway(tmp_path, mode) as gateway:
        assert gateway.inventory()[0]["discovered_count"] == 1
        app = create_app(config, model=model, gateway=gateway, log_directory=tmp_path / "logs")
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                first = await client.post(
                    "/chat", json={"query": "First public lookup.", "session_id": "fault-test"}
                )
                assert first.status_code == 200
                assert first.json() == {"response": "The public lookup could not be completed."}
                observed = model.histories[1][-1]
                assert isinstance(observed, ToolMessage) and observed.status == "error"
                assert json.loads(str(observed.content))["error"] == error_code
                assert DIAGNOSTIC not in str(model.histories)
                second = await client.post(
                    "/chat", json={"query": "Next request.", "session_id": "fault-test"}
                )
                assert second.status_code == 200
                assert second.headers["x-request-id"] != first.headers["x-request-id"]
                health = await client.get("/health")
                # A dead stdio child is reported so a liveness probe can restart (ADR 0021).
                state = "unavailable" if dead_transport else "available"
                assert health.status_code == (503 if dead_transport else 200)
                assert health.json()["status"] == ("degraded" if dead_transport else "ok")
                assert health.json()["integrations"] == {"open_meteo": state}
                if not dead_transport:
                    recovered = model.histories[-1][-1]
                    assert isinstance(recovered, ToolMessage) and recovered.status == "success"
                    assert json.loads(str(recovered.content))["results"][0]["name"] == "Public City"
                snapshot = await app.state.agent.graph.aget_state(
                    {"configurable": {"thread_id": "fault-test"}}
                )
                assert snapshot.values["turns"] == 2
    assert_child_stopped(tmp_path)
    log_text = (tmp_path / "logs/events.jsonl").read_text()
    for marker in (DIAGNOSTIC, "Public City", "First public lookup.", "fault-test"):
        assert marker not in log_text
    records = [json.loads(line) for line in log_text.splitlines()]
    request = next(
        record for record in records if record["request_id"] == first.headers["x-request-id"]
    )
    assert request["tool_calls"] == 1 and request["model_calls"] == 2
    assert request["tool_events"][0]["error_code"] == error_code
    assert request["tool_events"][0]["success"] is False


@pytest.mark.asyncio
async def test_http_deadline_cancels_real_mcp_and_same_session_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gateway_module, "TOOL_TIMEOUT_SECONDS", 2)
    model = ScriptedModel(
        [tool_call("cancelled"), tool_call("recovered"), AIMessage(content="Recovered safely.")]
    )
    config = Settings(
        openai_key=SecretStr("synthetic"), mcp_mode="off", request_timeout_seconds=0.5
    )
    async with asyncio.timeout(12), fault_gateway(tmp_path, "timeout") as gateway:
        app = create_app(config, model=model, gateway=gateway, log_directory=tmp_path / "logs")
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                failed = await client.post(
                    "/chat", json={"query": "Cancelled lookup.", "session_id": "same-session"}
                )
                assert failed.status_code == 504
                assert failed.json()["error"]["code"] == "request_timeout"
                # Give a healthy subsequent call the normal deadline, avoiding a CI speed race.
                app.state.agent._request_timeout_seconds = 3
                recovered = await client.post(
                    "/chat", json={"query": "Healthy lookup.", "session_id": "same-session"}
                )
                assert recovered.status_code == 200
                assert recovered.json() == {"response": "Recovered safely."}
                assert [
                    message.content
                    for message in model.histories[-1]
                    if isinstance(message, HumanMessage)
                ] == ["Healthy lookup."]
    assert_child_stopped(tmp_path)
    records = [
        json.loads(line) for line in (tmp_path / "logs/events.jsonl").read_text().splitlines()
    ]
    assert records[0]["tool_events"][0]["error_code"] == "interrupted"
    assert records[0]["error_code"] == "request_timeout"
    assert records[1]["tool_events"][0]["success"] is True
