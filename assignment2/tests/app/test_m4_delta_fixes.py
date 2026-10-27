"""Fixes from the PR #29 delta audit (ADR 0031), other than the marker patterns.

- Loop guards (REL-03; ADR 0025, ADR 0029, ADR 0031): a tool call whose arguments are
  not valid JSON gets a `not_run` event, an agent error, and a Notes line, and its
  round counts as a tool round (M1).
- T-MCP-04 (M4 part) and MCP-07:
  - a 429 whose status the MCP client loses (on `notifications/initialized`) is
    detected and retried;
  - a retry that waited is not sent once Tavily became unavailable;
  - unparseable sizes and deep nesting never raise out of `call()`;
  - the wait is capped at run time;
  - full graph turns degrade with a notice under a persistent 429 and under a
    transport drop after discovery.
- T-ORCH-05: a worker failure while assembling its result reports once and keeps the
  errors the agent already recorded.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import (
    FakeTavilyServer,
    Scenario,
    fake_settings,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)

from src.graph import dependency_status
from src.mcp import TavilyMCP
from src.mcp.tavily import UNREADABLE_RESULT


class Sleeps:
    """LABELED TEST DOUBLE: records waits instead of sleeping; can run a hook while waiting."""

    def __init__(self, during: Any = None) -> None:
        self.waits: list[float] = []
        self.during = during

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self.during is not None:
            self.during()


async def ready(
    server: FakeTavilyServer, sleeps: Sleeps | None = None, **settings: Any
) -> TavilyMCP:
    client = TavilyMCP(
        fake_settings(**settings),
        http_client_factory=server.client_factory,
        sleep=sleeps or Sleeps(),
    )
    await client.discover()
    return client


# ------------------------------------------------------------------ M1


@pytest.mark.asyncio
async def test_a_tool_call_that_is_not_valid_json_is_a_not_run_error(tmp_path: Path) -> None:
    # A message whose only calls are malformed has no text and no valid call, so the M3
    # executor treats it as an empty response and falls back to the next provider; the
    # agent loop sees malformed calls when they come with valid ones or with text.
    mixed = AIMessage(
        content="",
        tool_calls=[tool_call("search_corpus", "good", query="indentation")],
        invalid_tool_calls=[
            {
                "name": "search_corpus",
                "args": '{"query": "zz-malformed',
                "id": "bad-1",
                "error": "not valid JSON",
                "type": "invalid_tool_call",
            }
        ],
    )
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [mixed, "Use four spaces [S1]."],
            "finalize": ["Use four spaces [S1]."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    [not_run] = [e for e in result.of_type("tool_call") if e["status"] == "not_run"]
    assert not_run["tool"] == "search_corpus" and not_run["round"] == 1
    assert not_run["detail"] == "invalid arguments: not valid JSON."
    [error] = [e for e in result.state["agent_errors"] if e["error_kind"] == "tool_not_run"]
    assert error["tool"] == "search_corpus" and error["retryable"] is False
    assert (
        "The Research Agent did not run a search_corpus call: invalid arguments: not valid JSON."
        in result.answer
    )
    record = result.state["agent_results"][0]
    assert record["rounds"] == 2 and record["tools_used"] == ["search_corpus"]
    assert record["status"] == "partial"
    assert "zz-malformed" not in json.dumps(result.items)


@pytest.mark.asyncio
async def test_a_round_of_only_malformed_calls_is_still_a_tool_round() -> None:
    from src.agents.agent import AGENTS, AgentLoop, AgentRun
    from src.agents.sources import SourceRegistry
    from src.telemetry.trace import Tracer

    class OneShot:
        """LABELED TEST DOUBLE: the loop's model call, returning scripted messages."""

        def __init__(self, messages: list[AIMessage]) -> None:
            self.messages = messages

        async def __call__(self, round_no: int, allow_tools: bool, extra: str) -> AIMessage:
            return self.messages.pop(0)

    malformed = AIMessage(
        content="",
        invalid_tool_calls=[
            {
                "name": "search_corpus",
                "args": "{",
                "id": "b",
                "error": "x",
                "type": "invalid_tool_call",
            }
        ],
    )
    events: list[dict[str, Any]] = []
    tracer = Tracer("turn-1", sink=events.append)
    run = AgentRun("research", 1, "s", "q", "", SourceRegistry(), tracer)
    loop = AgentLoop(AGENTS["research"], run, None, None, max_rounds=3, max_calls_per_round=4)  # type: ignore[arg-type]
    loop._call_model = OneShot([malformed, AIMessage(content="Answer.")])  # type: ignore[method-assign]
    outcome = await loop.answer()
    assert outcome.answer == "Answer." and run.rounds == 2
    assert [e["error_kind"] for e in run.errors] == ["tool_not_run"]


# ------------------------------------------------------------------ Tavily


@pytest.mark.asyncio
async def test_a_429_on_the_initialized_notification_is_detected_and_retried() -> None:
    server = FakeTavilyServer()
    async with server.running():
        sleeps = Sleeps()
        client = await ready(server, sleeps)
        server.retry_after_header = "1"
        server.http_429_methods = {"notifications/initialized": 1}
        outcome = await client.call("tavily_search", {"query": "a"})
        assert outcome.status == "ok" and outcome.attempts == 2 and sleeps.waits == [1.0]
        server.http_429_methods = {"notifications/initialized": 2}
        twice = await client.call("tavily_search", {"query": "b"})
    assert twice.status == "error" and twice.error_kind == "rate_limit" and twice.attempts == 2


@pytest.mark.asyncio
async def test_a_429_lost_during_discovery_is_classified_as_a_rate_limit() -> None:
    server = FakeTavilyServer()
    server.http_429_methods = {"notifications/initialized": 1}
    async with server.running():
        client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
        outcome = await client.call("tavily_search", {"query": "a"})
    assert outcome.status == "unavailable" and outcome.error_kind == "rate_limit"
    assert client.last_discovery is not None
    assert client.last_discovery["error_kind"] == "rate_limit"


@pytest.mark.asyncio
async def test_a_waiting_retry_is_not_sent_once_tavily_is_unavailable() -> None:
    server = FakeTavilyServer()
    async with server.running():
        holder: dict[str, TavilyMCP] = {}
        sleeps = Sleeps(during=lambda: holder["client"]._record_failure("auth", "auth failed"))
        client = await ready(server, sleeps)
        holder["client"] = client
        server.http_429_left = 1
        before = len(server.request_urls)
        outcome = await client.call("tavily_search", {"query": "a"})
        sent = len(server.request_urls) - before
    assert outcome.status == "unavailable" and outcome.attempts == 1 and sleeps.waits
    # Only the first attempt's request(s) reached the server; the 429 of this call
    # counted no failure of its own (only the auth failure recorded while it waited).
    assert sent == 1
    assert client.status()["consecutive_failures"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ({"error": "Rate limited", "status": 429, "retry_after": 10**400}, "rate_limit"),
        ({"error": "Rate limited", "status": 429, "retry_after": "nan"}, "ok-after-retry"),
        ({"error": "Bad", "status": "9" * 5000}, "tool_error"),
        ({"error": "Bad", "status": 10**400}, "tool_error"),
        ({"error": "Bad", "status": True}, "tool_error"),
    ],
)
async def test_unparseable_payload_values_never_raise(body: dict[str, Any], kind: str) -> None:
    server = FakeTavilyServer()
    async with server.running():
        sleeps = Sleeps()
        client = await ready(server, sleeps)
        original = server._answer
        calls = {"n": 0}

        async def scripted(tool: str, args: dict[str, Any]) -> str:
            calls["n"] += 1
            return json.dumps(body) if calls["n"] == 1 else await original(tool, args)

        server._answer = scripted  # type: ignore[method-assign]
        outcome = await client.call("tavily_search", {"query": "a"})
    if kind == "ok-after-retry":
        assert outcome.status == "ok" and outcome.attempts == 2
    else:
        assert outcome.status == "error" and outcome.error_kind == kind
        assert outcome.attempts == 1 and sleeps.waits == []


@pytest.mark.asyncio
async def test_an_unreadable_result_is_a_tool_error() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client = await ready(server)

        async def deep(tool: str, args: dict[str, Any]) -> str:
            return "[" * 100_000 + "]" * 100_000

        async def huge_score(tool: str, args: dict[str, Any]) -> str:
            return json.dumps({"results": [{"url": "https://a.example", "score": 10**400}]})

        server._answer = deep  # type: ignore[method-assign]
        nested = await client.call("tavily_search", {"query": "a"})
        server._answer = huge_score  # type: ignore[method-assign]
        scored = await client.call("tavily_search", {"query": "b"})
    assert nested.status == "error" and nested.error_kind == "tool_error"
    assert nested.detail == UNREADABLE_RESULT
    assert scored.status == "ok" and scored.results[0].url == "https://a.example"


@pytest.mark.asyncio
async def test_the_wait_is_capped_at_run_time() -> None:
    server = FakeTavilyServer()
    async with server.running():
        sleeps = Sleeps()
        # Call timeout 5 s (test settings), maximum wait 10 s: the cap is 5 - 2 = 3 s.
        client = await ready(server, sleeps, tavily_rate_limit_max_wait_seconds=10.0)
        server.http_429_left, server.retry_after_header = 1, "2.5"
        fits = await client.call("tavily_search", {"query": "a"})
        server.http_429_left, server.retry_after_header = 1, "3.5"
        too_long = await client.call("tavily_search", {"query": "b"})
    assert fits.status == "ok" and fits.waited_seconds == 2.5
    assert too_long.status == "error" and too_long.attempts == 1
    assert sleeps.waits == [2.5]


# ------------------------------------------------------------------ full graph turns


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("research", "latest Python release"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("tavily_search", "w", query="latest Python release"),
                        tool_call("search_corpus", "c", query="release schedule"),
                    ],
                ),
                "From the corpus only: see the release PEPs [S1].",
            ],
            "finalize": ["From the corpus only: see the release PEPs [S1]."],
        }
    )


def assert_degraded_turn(world: Any, result: Any, kind: str, state: str) -> None:
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.answer.startswith("From the corpus only")
    assert "Live web search (tavily_search) failed for the Research Agent" in result.answer
    [call] = result.of_type("mcp_tool_call")
    assert call["status"] == "error" and call["error_kind"] == kind
    health = dependency_status(world.deps)["components"]["tavily_mcp"]
    assert health["status"] == "degraded" and health["state"] == state


@pytest.mark.asyncio
async def test_a_persistent_429_degrades_a_full_turn(tmp_path: Path) -> None:
    world = make_world(tmp_path, web_scenario())
    async with world.running():
        await world.deps.tools.tavily.discover()
        world.server.http_429_left, world.server.retry_after_header = 50, "0.05"
        result = await world.turn("What is the latest Python release?")
    assert_degraded_turn(world, result, "rate_limit", "degraded")
    [call] = result.of_type("mcp_tool_call")
    assert call["attempts"] == 2 and call["waited_seconds"] == 0.05


@pytest.mark.asyncio
async def test_a_transport_drop_after_discovery_degrades_a_full_turn(tmp_path: Path) -> None:
    dropped = {"on": False}
    holder: dict[str, FakeTavilyServer] = {}

    def factory(headers: Any = None, timeout: Any = None, auth: Any = None) -> httpx.AsyncClient:
        if dropped["on"]:
            return unreachable_factory(headers, timeout, auth)
        return holder["server"].client_factory(headers, timeout, auth)

    world = make_world(tmp_path, web_scenario(), http_factory=factory)
    holder["server"] = world.server
    async with world.running():
        await world.deps.tools.tavily.discover()
        dropped["on"] = True
        result = await world.turn("What is the latest Python release?")
    assert_degraded_turn(world, result, "connection", "degraded")
    assert result.of_type("mcp_discovery") == []  # discovery had already succeeded


# ------------------------------------------------------------------ worker guard


@pytest.mark.asyncio
async def test_a_failure_while_assembling_the_result_keeps_recorded_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.graph.workers as workers

    def crash(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("scripted assembly crash")

    monkeypatch.setattr(workers, "agent_result", crash)
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("run_sql", "x", sql="SELECT 1")]),
                "Nothing to cite.",
            ],
            "finalize": ["Nothing to cite."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    kinds = [e["error_kind"] for e in result.state["agent_errors"] if e["agent"] == "research"]
    assert kinds == ["tool_not_run", "agent_exception"]
    ends = [e for e in result.of_type("node_end") if e["node"] == "research"]
    assert [e["status"] for e in ends] == ["failed"]
    assert result.of_type("turn_end")[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_a_failed_node_end_emit_keeps_the_agent_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.telemetry.trace import Tracer

    original = Tracer.emit

    def emit(self: Tracer, event_type: str, **payload: Any) -> Any:
        if event_type == "node_end" and payload.get("node") == "research":
            raise RuntimeError("scripted trace failure")
        return original(self, event_type, **payload)

    monkeypatch.setattr(Tracer, "emit", emit)
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("run_sql", "x", sql="SELECT 1")]),
                "Use four spaces.",
            ],
            "finalize": ["Use four spaces."],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    record = result.state["agent_results"][0]
    assert record["status"] == "partial" and record["answer"] == "Use four spaces."
    kinds = [e["error_kind"] for e in result.state["agent_errors"] if e["agent"] == "research"]
    assert kinds == ["tool_not_run"]
    assert result.of_type("turn_end")[0]["status"] == "completed"
