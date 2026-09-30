"""Offline doubles exercise overlapping tool turns through the real native graph."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from app.agent import ConversationAgent
from app.mcp_gateway import ToolOutcome
from app.run_metrics import TurnMetrics

PUBLIC_CANDIDATES = {
    "first": {"name": "Los Angeles", "latitude": 34.0, "longitude": -118.2},
    "second": {"name": "New York", "latitude": 40.7, "longitude": -74.0},
}


class ConcurrentModelDouble:
    """Synchronize both first model calls so the test guarantees overlap."""

    def __init__(self) -> None:
        self.both_started = asyncio.Event()
        self.started = 0
        self.histories: dict[str, list[list[BaseMessage]]] = {"first": [], "second": []}

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        query = str([item.content for item in messages if isinstance(item, HumanMessage)][-1])
        self.histories[query].append(messages)
        tokens = 11 if query == "first" else 23
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(
                content=f"Final answer for {query}.",
                usage_metadata={
                    "input_tokens": tokens,
                    "output_tokens": 2,
                    "total_tokens": tokens + 2,
                },
            )
        self.started += 1
        if self.started == 2:
            self.both_started.set()
        await self.both_started.wait()
        return AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "weather_geocode_location",
                    "args": {"name": PUBLIC_CANDIDATES[query]["name"]},
                    "id": f"call_{query}",
                }
            ],
            usage_metadata={
                "input_tokens": tokens,
                "output_tokens": 3,
                "total_tokens": tokens + 3,
            },
        )


class ConcurrentGatewayDouble:
    """Public synthetic results distinguish tool transcripts between requests."""

    tools = [SimpleNamespace(name="weather_geocode_location")]

    def __init__(self) -> None:
        self.both_started = asyncio.Event()
        self.started = 0

    async def invoke(self, name: str, arguments: dict[str, object]) -> ToolOutcome:
        self.started += 1
        if self.started == 2:
            self.both_started.set()
        await self.both_started.wait()
        marker = "first" if arguments["name"] == "Los Angeles" else "second"
        return ToolOutcome(
            text=json.dumps({"results": [PUBLIC_CANDIDATES[marker]]}),
            server="open_meteo",
            name=name,
            success=True,
            error_code=None,
            duration_ms=0,
        )


@pytest.mark.asyncio
async def test_overlapping_tool_turns_isolate_metrics_and_native_messages() -> None:
    model = ConcurrentModelDouble()
    gateway = ConcurrentGatewayDouble()
    agent = ConversationAgent(model, gateway=gateway)
    first_metrics, second_metrics = TurnMetrics(), TurnMetrics()

    async with asyncio.timeout(5):
        first, second = await asyncio.gather(
            agent.reply("first", "session-a", metrics=first_metrics),
            agent.reply("second", "session-b", metrics=second_metrics),
        )

    assert model.started == gateway.started == 2
    assert first.input_tokens == 22 and second.input_tokens == 46
    for answer, metrics in [(first, first_metrics), (second, second_metrics)]:
        assert answer.output_tokens == 5
        assert answer.model_calls == metrics.model_calls == 2
        assert answer.turns == 1
        assert answer.tool_names == ("weather_geocode_location",)
        assert len(metrics.tool_events) == 1
        assert metrics.tool_events[0]["success"] is True
        assert metrics.tool_events[0]["server"] == "open_meteo"
    assert first_metrics.tool_events is not second_metrics.tool_events
    assert first_metrics.tool_events[0] is not second_metrics.tool_events[0]

    for marker, session in [("first", "session-a"), ("second", "session-b")]:
        snapshot = await agent.graph.aget_state({"configurable": {"thread_id": session}})
        messages = snapshot.values["messages"]
        assert [message.content for message in messages if isinstance(message, HumanMessage)] == [
            marker
        ]
        tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
        assert len(tool_messages) == 1
        assert tool_messages[0].content == json.dumps({"results": [PUBLIC_CANDIDATES[marker]]})
        assert tool_messages[0].tool_call_id == f"call_{marker}"
        assert messages[-1].content == f"Final answer for {marker}."
        assert len(model.histories[marker]) == 2
        assert model.histories[marker][-1][-1].content == tool_messages[0].content
