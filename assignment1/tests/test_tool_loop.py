"""Offline model/tool doubles test orchestration; separate probes prove genuine MCP traffic."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from pydantic import SecretStr

from app.agent import ConversationAgent, answer_deadline
from app.api import create_app
from app.errors import ServiceError
from app.mcp_gateway import ToolOutcome
from app.run_metrics import TurnMetrics
from app.settings import Settings, load_settings, load_tavily_key

NAMES = (
    "filesystem_read_text_file",
    "weather_geocode_location",
    "weather_get_forecast",
    "tavily_search",
)


def response(text: str = "Done", *, name: str = "", identifier: str = "call_1") -> AIMessage:
    arguments: dict[str, object] = {"query": "PUBLIC_QUERY"}
    if name == "weather_geocode_location":
        arguments = {"name": "Los Angeles"}
    elif name == "weather_get_forecast":
        arguments = {"latitude": 34.0522, "longitude": -118.2437}
    calls = [{"name": name, "args": arguments, "id": identifier}] if name else []
    return AIMessage(
        content=text,
        tool_calls=calls,
        usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
    )


class ScriptedModel:
    def __init__(self, replies: list[AIMessage | Exception]) -> None:
        self.replies = iter(replies)
        self.histories: list[list[BaseMessage]] = []

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        self.histories.append(messages)
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


class DoubleGateway:
    def __init__(self, *, fail: bool = False, slow: bool = False) -> None:
        self.tools = [SimpleNamespace(name=name) for name in NAMES]
        self.calls: list[str] = []
        self.fail = fail
        self.slow = slow

    async def invoke(self, name: str, arguments: dict[str, object]) -> ToolOutcome:
        self.calls.append(name)
        if self.slow:
            await asyncio.sleep(1)
        text = '{"weather":"PUBLIC_RESULT"}'
        if name == "weather_geocode_location":
            text = json.dumps(
                {"results": [{"name": "Los Angeles", "latitude": 34.0522, "longitude": -118.2437}]}
            )
        return ToolOutcome(
            text='{"error":"invalid_arguments"}' if self.fail else text,
            server=name.split("_", 1)[0],
            name=name,
            success=not self.fail,
            error_code="invalid_arguments" if self.fail else None,
            duration_ms=2,
        )


@pytest.mark.asyncio
async def test_tool_results_feed_later_model_calls_and_native_history() -> None:
    model = ScriptedModel(
        [
            response("NOT_RETAINED_REASONING", name="weather_geocode_location"),
            response(name="weather_get_forecast", identifier="call_2"),
            response("A sourced final answer."),
            response("A follow-up answer."),
        ]
    )
    gateway = DoubleGateway()
    agent = ConversationAgent(model, gateway=gateway)
    metrics = TurnMetrics()
    answer = await agent.reply("Find a public place and its forecast.", "a", metrics=metrics)
    assert answer.input_tokens == 21 and answer.output_tokens == 9
    assert answer.model_calls == 3 and len(answer.tool_names) == 2
    assert gateway.calls == ["weather_geocode_location", "weather_get_forecast"]
    assert isinstance(model.histories[1][-1], ToolMessage)
    assert model.histories[1][-1].tool_call_id == "call_1"
    assert "PUBLIC_RESULT" in str(model.histories[2][-1].content)
    await agent.reply("Recall the forecast.", "a")
    saved = model.histories[-1]
    assert sum(isinstance(m, ToolMessage) for m in saved) == 2
    assert "NOT_RETAINED_REASONING" not in str(saved)
    assert all(not m.response_metadata for m in saved)


@pytest.mark.asyncio
async def test_available_tools_do_not_force_tool_use() -> None:
    gateway = DoubleGateway()
    answer = await ConversationAgent(ScriptedModel([response()]), gateway=gateway).reply("Hi", "a")
    assert answer.response == "Done" and answer.tool_names == () and answer.model_calls == 1
    assert gateway.calls == []


@pytest.mark.asyncio
async def test_failure_after_a_tool_does_not_commit_partial_turn() -> None:
    model = ScriptedModel(
        [
            response(name="weather_geocode_location"),
            RuntimeError("PRIVATE_PROVIDER_BODY"),
            response("Recovered"),
        ]
    )
    agent = ConversationAgent(model, gateway=DoubleGateway())
    metrics = TurnMetrics()
    with pytest.raises(ServiceError) as error:
        await agent.reply("Failed question", "a", metrics=metrics)
    assert "PRIVATE_PROVIDER_BODY" not in str(error.value)
    assert metrics.model_calls == 2 and metrics.input_tokens is None
    assert metrics.tool_names == ["weather_geocode_location"]
    await agent.reply("New question", "a")
    assert [str(m.content) for m in model.histories[-1] if isinstance(m, HumanMessage)] == [
        "New question"
    ]
    assert not any(isinstance(m, ToolMessage) for m in model.histories[-1])


@pytest.mark.asyncio
async def test_controlled_tool_error_is_visible_as_error_to_model() -> None:
    model = ScriptedModel(
        [response(name="weather_geocode_location"), response("The lookup failed.")]
    )
    metrics = TurnMetrics()
    result = await ConversationAgent(model, gateway=DoubleGateway(fail=True)).reply(
        "Find", "a", metrics=metrics
    )
    assert result.response == "The lookup failed."
    assert model.histories[1][-1].status == "error"
    assert metrics.tool_events[0]["success"] is False
    assert metrics.tool_events[0]["error_code"] == "invalid_arguments"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "second,expected",
    [
        (response(name="weather_geocode_location", identifier="call_2"), "tool_call_limit"),
        (response(name="weather_geocode_location", identifier="call_1"), "invalid_tool_call"),
        (response(name="PRIVATE_UNKNOWN_TOOL", identifier="call_2"), "invalid_tool_call"),
    ],
)
async def test_loop_guards_do_not_execute_forbidden_calls(second: AIMessage, expected: str) -> None:
    gateway = DoubleGateway()
    replies = [response(name="weather_geocode_location"), second]
    expected_calls = 1
    agent = ConversationAgent(
        ScriptedModel(replies),
        gateway=gateway,
        max_tool_calls=1 if expected == "tool_call_limit" else None,
    )
    metrics = TurnMetrics()
    with pytest.raises(ServiceError) as error:
        await agent.reply("Test limit", "a", metrics=metrics)
    assert error.value.code == expected
    assert len(gateway.calls) == len(metrics.tool_events) == expected_calls
    assert all(event["success"] for event in metrics.tool_events)
    assert "PRIVATE_UNKNOWN_TOOL" not in str(metrics)


@pytest.mark.asyncio
async def test_cancelled_tool_attempt_is_counted_without_sensitive_details() -> None:
    metrics = TurnMetrics()
    agent = ConversationAgent(
        ScriptedModel([response(name="weather_geocode_location")]),
        gateway=DoubleGateway(slow=True),
        request_timeout_seconds=0.02,
    )
    with pytest.raises(ServiceError) as error:
        await agent.reply("PRIVATE_QUERY", "a", metrics=metrics)
    assert error.value.code == "request_timeout"
    assert len(metrics.tool_events) == 1 and metrics.tool_events[0]["error_code"] == "interrupted"
    assert "PRIVATE_QUERY" not in str(metrics)


def test_http_tool_metrics_exclude_content_and_capture_failure(tmp_path: Path) -> None:
    model = ScriptedModel([response(name="weather_geocode_location"), RuntimeError("PRIVATE_BODY")])
    config = Settings(openai_key=SecretStr("synthetic"), mcp_mode="off")
    app = create_app(config, model=model, gateway=DoubleGateway(), log_directory=tmp_path)
    with TestClient(app) as client:
        assert client.get("/health").json()["tools"] == "enabled"
        reply = client.post(
            "/chat", json={"query": "PRIVATE_QUERY", "session_id": "PRIVATE_SESSION"}
        )
        assert reply.status_code == 502
        identifier = reply.headers["x-request-id"]
    text = (tmp_path / "events.jsonl").read_text()
    assert all(
        word not in text
        for word in [
            "PRIVATE_BODY",
            "PRIVATE_QUERY",
            "PRIVATE_SESSION",
            "PUBLIC_QUERY",
            "PUBLIC_RESULT",
            "Los Angeles",
            "34.0522",
        ]
    )
    event = next(
        json.loads(line)
        for line in text.splitlines()
        if json.loads(line)["request_id"] == identifier
    )
    assert event["tool_calls"] == 1 and event["model_calls"] == 2
    assert event["tool_names"] == ["weather_geocode_location"]
    assert event["input_tokens"] is None


def test_named_tavily_loader_and_mcp_settings(tmp_path: Path) -> None:
    assert load_tavily_key(tmp_path, {}) is None
    key = load_tavily_key(tmp_path, {"TAVILY_API_KEY": "synthetic-remote"})
    assert key is not None and key.get_secret_value() == "synthetic-remote"
    config = load_settings(
        tmp_path,
        {
            "OPENAI_API_KEY": "synthetic",
            "A1_MCP_MODE": "local",
            "A1_MAX_TOOL_CALLS": "2",
            "A1_MAX_MODEL_CALLS": "3",
        },
    )
    assert config.mcp_mode == "local" and config.max_tool_calls == 2 and config.max_model_calls == 3
    assert "synthetic" not in repr(config)


@pytest.mark.parametrize("searches,tool_budget", [(2, 3), (3, 3), (6, 6)])
def test_repeated_searches_complete_http_turn_and_preserve_history(
    tmp_path: Path, searches: int, tool_budget: int
) -> None:
    model = ScriptedModel(
        [
            *[
                response(name="tavily_search", identifier=f"search_{index}")
                for index in range(searches)
            ],
            response("Three sourced papers."),
            response(name="tavily_search", identifier="next_turn"),
            response("An additional source."),
        ]
    )
    gateway = DoubleGateway()
    config = Settings(
        openai_key=SecretStr("synthetic"),
        mcp_mode="off",
        max_tool_calls=tool_budget,
        max_model_calls=tool_budget + 1,
    )
    app = create_app(config, model=model, gateway=gateway, log_directory=tmp_path)
    with TestClient(app) as client:
        first = client.post(
            "/chat", json={"query": "Find three Transformer papers.", "session_id": "research"}
        )
        assert first.status_code == 200
        assert first.json() == {"response": "Three sourced papers."}
        later = client.post(
            "/chat", json={"query": "Find another source.", "session_id": "research"}
        )
        assert later.status_code == 200
    assert gateway.calls == ["tavily_search"] * (searches + 1)
    assert [
        message.tool_call_id
        for message in model.histories[searches]
        if isinstance(message, ToolMessage)
    ] == [f"search_{index}" for index in range(searches)]
    assert sum(isinstance(message, ToolMessage) for message in model.histories[-1]) == searches + 1
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    event = next(item for item in events if item["request_id"] == first.headers["x-request-id"])
    assert event["model_calls"] == searches + 1
    assert event["tool_calls"] == searches
    assert all(item["success"] for item in event["tool_events"])
    assert event["error_code"] is None


@pytest.mark.asyncio
async def test_search_batch_uses_shared_budget() -> None:
    calls = [
        response(name="tavily_search", identifier=f"search_{i}").tool_calls[0] for i in range(2)
    ]
    model = ScriptedModel([AIMessage(content="", tool_calls=calls), response("Two sources.")])
    gateway = DoubleGateway()
    result = await ConversationAgent(model, gateway=gateway).reply("Compare sources.", "a")
    assert result.response == "Two sources."
    assert gateway.calls == ["tavily_search", "tavily_search"]
    assert result.model_calls == 2
    assert len([m for m in model.histories[-1] if isinstance(m, ToolMessage)]) == 2


@pytest.mark.asyncio
async def test_explicit_budget_still_stops_searches_without_committing_turn() -> None:
    model = ScriptedModel(
        [
            *[response(name="tavily_search", identifier=f"search_{i}") for i in range(4)],
            response("Recovered."),
        ]
    )
    gateway = DoubleGateway()
    agent = ConversationAgent(model, gateway=gateway, max_tool_calls=3, max_model_calls=4)
    metrics = TurnMetrics()
    with pytest.raises(ServiceError) as error:
        await agent.reply("Keep searching.", "a", metrics=metrics)
    assert error.value.code == "tool_call_limit"
    assert gateway.calls == ["tavily_search"] * 3
    assert metrics.model_calls == 4 and len(metrics.tool_events) == 3
    await agent.reply("New question.", "a")
    assert [m.content for m in model.histories[-1] if isinstance(m, HumanMessage)] == [
        "New question."
    ]
    assert not any(isinstance(m, ToolMessage) for m in model.histories[-1])


@pytest.mark.asyncio
async def test_model_can_select_another_search_after_a_handled_tool_failure() -> None:
    model = ScriptedModel(
        [
            response(name="tavily_search", identifier="first"),
            response(name="tavily_search", identifier="second"),
            response("The searches failed; no sources were verified."),
        ]
    )
    gateway = DoubleGateway(fail=True)
    metrics = TurnMetrics()
    result = await ConversationAgent(model, gateway=gateway).reply(
        "Find sources.", "a", metrics=metrics
    )
    assert result.response == "The searches failed; no sources were verified."
    assert gateway.calls == ["tavily_search"] * 2
    assert [m.status for m in model.histories[-1] if isinstance(m, ToolMessage)] == [
        "error",
        "error",
    ]
    assert len(metrics.tool_events) == 2 and not any(
        event["success"] for event in metrics.tool_events
    )


@pytest.mark.asyncio
async def test_production_default_allows_long_tool_chains() -> None:
    searches = [response(name="tavily_search", identifier=f"search_{i}") for i in range(8)]
    model = ScriptedModel([*searches, response("Synthesized from eight searches.")])
    gateway = DoubleGateway()
    metrics = TurnMetrics()
    result = await ConversationAgent(model, gateway=gateway).reply(
        "Research.", "a", metrics=metrics
    )
    assert result.response == "Synthesized from eight searches."
    assert gateway.calls == ["tavily_search"] * 8 and metrics.model_calls == 9


class CityGateway(DoubleGateway):
    """Return distinct public coordinates for each geocoded city."""

    CITIES = {"San Francisco": (37.7749, -122.4194), "Seattle": (47.6062, -122.3321)}

    async def invoke(self, name: str, arguments: dict[str, object]) -> ToolOutcome:
        if name != "weather_geocode_location":
            return await super().invoke(name, arguments)
        self.calls.append(name)
        latitude, longitude = self.CITIES[str(arguments["name"])]
        text = json.dumps(
            {"results": [{"name": arguments["name"], "latitude": latitude, "longitude": longitude}]}
        )
        return ToolOutcome(text, "open_meteo", name, True, None, 2)


def city_call(tool: str, identifier: str, **arguments: object) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": tool, "args": arguments, "id": identifier}])


@pytest.mark.asyncio
async def test_multi_city_weather_uses_every_earlier_geocode() -> None:
    model = ScriptedModel(
        [
            city_call("weather_geocode_location", "g1", name="San Francisco"),
            city_call("weather_geocode_location", "g2", name="Seattle"),
            city_call("weather_get_forecast", "f1", latitude=37.7749, longitude=-122.4194),
            city_call("weather_get_forecast", "f2", latitude=47.6062, longitude=-122.3321),
            response("Both forecasts retrieved."),
        ]
    )
    gateway = CityGateway()
    metrics = TurnMetrics()
    result = await ConversationAgent(model, gateway=gateway).reply("Compare.", "a", metrics=metrics)
    assert result.response == "Both forecasts retrieved."
    assert gateway.calls == ["weather_geocode_location"] * 2 + ["weather_get_forecast"] * 2
    assert all(event["success"] for event in metrics.tool_events)


@pytest.mark.asyncio
async def test_forecast_for_ungeocoded_coordinates_is_still_denied() -> None:
    model = ScriptedModel(
        [
            city_call("weather_geocode_location", "g1", name="San Francisco"),
            city_call("weather_get_forecast", "f1", latitude=47.6062, longitude=-122.3321),
            response("Seattle was not looked up."),
        ]
    )
    gateway = CityGateway()
    metrics = TurnMetrics()
    await ConversationAgent(model, gateway=gateway).reply("Weather.", "a", metrics=metrics)
    assert gateway.calls == ["weather_geocode_location"]
    assert metrics.tool_events[-1]["error_code"] == "invalid_weather_dependency"


class EndlessToolModel:
    """Keep requesting searches so only the turn deadline can end the loop."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        self.calls += 1
        await asyncio.sleep(0.01)
        return response(name="tavily_search", identifier=f"endless_{self.calls}")


@pytest.mark.asyncio
async def test_deadline_stops_an_unbudgeted_tool_loop_without_committing() -> None:
    model = EndlessToolModel()
    gateway = DoubleGateway()
    agent = ConversationAgent(model, gateway=gateway, request_timeout_seconds=0.3)
    metrics = TurnMetrics()
    with pytest.raises(ServiceError) as error:
        await agent.reply("Keep researching.", "a", metrics=metrics)
    assert (error.value.code, error.value.status_code) == ("request_timeout", 504)
    assert model.calls > 3 and len(gateway.calls) > 3
    config: RunnableConfig = {"configurable": {"thread_id": "a"}}
    assert (await agent.graph.aget_state(config)).values.get("messages", []) == []


@pytest.mark.asyncio
async def test_earlier_turn_tool_transcripts_are_compacted_but_last_turn_is_kept() -> None:
    model = ScriptedModel(
        [
            response(name="tavily_search", identifier="first_search"),
            response("First answer."),
            response("Second answer from memory."),
            response(name="tavily_search", identifier="third_search"),
            response("Third answer."),
        ]
    )
    agent = ConversationAgent(model, gateway=DoubleGateway())
    config: RunnableConfig = {"configurable": {"thread_id": "a"}}

    async def saved() -> list[BaseMessage]:
        return (await agent.graph.aget_state(config)).values["messages"]

    await agent.reply("Search once.", "a")
    assert sum(isinstance(m, ToolMessage) for m in await saved()) == 1
    await agent.reply("Use the previous result.", "a")
    # The second turn still saw the first turn's tool result before compaction.
    assert any(isinstance(m, ToolMessage) for m in model.histories[2])
    after_second = await saved()
    assert not any(
        isinstance(m, ToolMessage) or getattr(m, "tool_calls", None) for m in after_second
    )
    assert [m.content for m in after_second if isinstance(m, HumanMessage)] == [
        "Search once.",
        "Use the previous result.",
    ]
    await agent.reply("Search again.", "a")
    tool_ids = [m.tool_call_id for m in await saved() if isinstance(m, ToolMessage)]
    assert tool_ids == ["third_search"]


@pytest.mark.asyncio
async def test_model_calls_see_the_soft_answer_deadline_of_their_turn() -> None:
    seen: list[float | None] = []

    class DeadlineModel:
        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            seen.append(answer_deadline())
            return response("Done.")

    agent = ConversationAgent(DeadlineModel(), request_timeout_seconds=40)
    started = time.monotonic()
    await agent.reply("Question.", "a")
    assert seen[0] is not None
    # Forty-second turn: the margin is min(5 s, 10 percent) = 4 s.
    assert started + 35.5 < seen[0] < time.monotonic() + 36.5
    assert answer_deadline() is None
