"""The live T-MCP-04 fault tool (src/eval/mcp_faults.py), offline: its fault proxy in
front of the LABELED fake Tavily MCP server (as the upstream), with a graph turn over
labeled doubles whose Tavily client talks to the proxy over a real loopback socket.
Never Tavily evidence; the live run is the evidence.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage
from pydantic import SecretStr
from test_graph_doubles import SENTINEL, Scenario, fake_settings, make_world, route, tool_call

from src.eval import mcp_faults
from src.graph import dependency_status


def real_client(headers: Any = None, timeout: Any = None, auth: Any = None) -> httpx.AsyncClient:
    """A plain httpx client, so the Tavily client really goes through the proxy."""
    return httpx.AsyncClient(headers=headers, timeout=timeout, auth=auth)


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "news"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("tavily_search", query="python news")]),
                "No web results could be read.",
            ],
            "finalize": ["No web results could be read."],
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "kind"), [("call_502", "server_error"), ("call_dropped", None)])
async def test_the_proxy_fails_tools_call_after_a_real_discovery(
    tmp_path: Path, mode: str, kind: str | None
) -> None:
    world = make_world(tmp_path, web_scenario())
    upstream = httpx.ASGITransport(app=world.server.asgi)
    proxy = mcp_faults.FaultProxy("http://fake-tavily.test/mcp/", mode, transport=upstream)
    async with world.running(), mcp_faults.serving(proxy) as url:
        settings = fake_settings(tavily_mcp_url=url, tavily_api_key=SecretStr(SENTINEL))
        case_world = make_world(
            tmp_path / "case", web_scenario(), settings=settings, http_factory=real_client
        )
        result = await case_world.turn("Python news?")
    assert "initialize" in proxy.methods and "tools/list" in proxy.methods
    assert "tools/call" in proxy.methods
    discovery = [e for e in result.of_type("mcp_discovery")]
    assert discovery and discovery[0]["status"] == "ok"
    calls = result.of_type("mcp_tool_call")
    # A cut response reaches the MCP client as a call that never completes, so it
    # ends at the call timeout; a 502 is a server error.
    assert calls and calls[0]["status"] in ("error", "unavailable", "timeout")
    if kind:
        assert calls[0]["error_kind"] == kind
    else:
        assert proxy.forwarded_calls >= 1
    assert "Live web search" in result.answer and "Notes:" in result.answer
    tavily = dependency_status(case_world.deps)["components"]["tavily_mcp"]
    assert tavily["status"] == "degraded"
    record: dict[str, Any] = {
        "turn_status": result.of_type("turn_end")[0]["status"],
        "answer": result.answer,
        "notes_name_the_web_failure": True,
        "tavily_dependency_status": {"status": tavily["status"]},
        "tool_events": [
            {"type": e["type"], "status": e["status"]}
            for e in result.trace
            if e["type"] in ("mcp_discovery", "mcp_tool_call")
        ],
    }
    assert mcp_faults._passed(mode, record)


def test_the_plan_makes_no_call(capsys: pytest.CaptureFixture[str]) -> None:
    assert mcp_faults.main(["--plan"]) == 0
    assert "call_502" in capsys.readouterr().out
