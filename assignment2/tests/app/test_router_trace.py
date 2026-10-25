"""T-ROUTE-02: every LLM call is explained by a preceding `llm_route` decision.

Models are the LABELED TEST DOUBLE `ScriptedChatModel`. A shared ordered log
records each route decision (from the listener) and each model call (from the
double), so the tests prove the order, not just the presence, of the events.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from langchain_core.exceptions import ModelAPIError
from langchain_core.messages import HumanMessage
from test_llm_fakes import Answer, Script, make_executor, route_logger, scripted

from src.llm import (
    CallSite,
    RouteDecision,
    RouteEvent,
    RouteSignals,
    TokenEvent,
    all_healthy,
    finalize_signals,
    research_signals,
    route,
    summary_signals,
)

PROMPT = [HumanMessage(content="question")]
PROVIDERS = ("openai", "anthropic", "google")
REQUIRED_FIELDS = {
    "type",
    "call_site",
    "attempt",
    "provider",
    "company",
    "model",
    "tier",
    "dimension",
    "rule_id",
    "matched_rule_id",
    "signals",
    "candidates",
    "reason",
    "fallback_from",
    "previous_failure",
}
EXACT_MODELS = {
    "openai": "gpt-6-sol",
    "anthropic": "claude-sonnet-5-5",
    "google": "gemini-3.8-flash",
}


def logged_fakes(log: list[str], **scripts: Script) -> dict[str, Any]:
    return {p: scripted(p, scripts.get(p, Script(text=f"from {p}")), log=log) for p in PROVIDERS}


def assert_each_call_preceded_by_its_route(log: list[str]) -> None:
    assert log, "nothing was logged"
    assert len(log) % 2 == 0, log
    for index in range(0, len(log), 2):
        route_entry, call_entry = log[index], log[index + 1]
        assert route_entry.startswith("route:"), log
        assert call_entry == f"call:{route_entry.split(':')[1]}", log


@pytest.mark.asyncio
async def test_invoke_routes_before_every_attempt_including_fallback() -> None:
    log: list[str] = []
    models = logged_fakes(log, google=Script(error=ModelAPIError("scripted")))
    result = await make_executor(models).ainvoke(
        CallSite.SUPERVISOR, RouteSignals(), PROMPT, on_route=route_logger(log)
    )
    assert log == ["route:google:1", "call:google", "route:openai:2", "call:openai"]
    assert_each_call_preceded_by_its_route(log)
    assert len(result.routes) == len(result.attempts) == 2


@pytest.mark.asyncio
async def test_structured_call_routes_before_the_call() -> None:
    log: list[str] = []
    models = logged_fakes(log, google=Script(text='{"answer": "ok"}'))
    await make_executor(models).astructured(
        CallSite.SUPERVISOR, RouteSignals(), PROMPT, Answer, on_route=route_logger(log)
    )
    assert log == ["route:google:1", "call:google"]


@pytest.mark.asyncio
async def test_stream_yields_the_route_event_before_any_token() -> None:
    log: list[str] = []
    models = logged_fakes(log, anthropic=Script(error=ModelAPIError("scripted")))
    events = []
    async for event in make_executor(models).astream(
        CallSite.SUMMARY, summary_signals("doc"), PROMPT, on_route=route_logger(log)
    ):
        events.append(event)
    assert_each_call_preceded_by_its_route(log)
    first_token = next(i for i, e in enumerate(events) if isinstance(e, TokenEvent))
    route_indexes = [i for i, e in enumerate(events) if isinstance(e, RouteEvent)]
    assert route_indexes and route_indexes[-1] < first_token
    token_providers = {e.provider for e in events if isinstance(e, TokenEvent)}
    assert token_providers == {events[route_indexes[-1]].decision.provider}


@pytest.mark.asyncio
async def test_async_listener_is_awaited() -> None:
    seen: list[str] = []

    async def listener(decision: RouteDecision) -> None:
        seen.append(decision.rule_id)

    await make_executor(logged_fakes([])).ainvoke(
        CallSite.FINALIZE, finalize_signals(["a", "b"]), PROMPT, on_route=listener
    )
    assert seen == ["finalize.integrate"]


def sample_decisions() -> list[RouteDecision]:
    healthy = all_healthy()
    return [
        route(CallSite.SUPERVISOR, RouteSignals(), healthy),
        route(
            CallSite.RESEARCH, research_signals("Compare PEP 8 and PEP 257", ["x" * 400]), healthy
        ),
        route(CallSite.SUMMARY, summary_signals("y" * 400), healthy),
    ]


def test_payload_has_every_required_field_and_is_json() -> None:
    for decision in sample_decisions():
        payload = decision.to_trace_payload()
        assert set(payload) == REQUIRED_FIELDS
        assert payload["type"] == "llm_route"
        assert payload["model"] == EXACT_MODELS[payload["provider"]]
        assert payload["dimension"] in {"cost", "capability", "hybrid", "fallback"}
        assert payload["signals"]["token_estimate"] == "chars/4"
        assert {c["provider"] for c in payload["candidates"]} == set(PROVIDERS)
        assert json.loads(json.dumps(payload)) == payload


def test_reason_is_plain_language_without_code() -> None:
    for decision in sample_decisions():
        reason = decision.reason
        assert reason.isascii()
        assert decision.rule_id in reason
        assert decision.model in reason
        assert not re.search(r"[{}<>]|Traceback|Exception", reason)
        assert 60 <= len(reason) <= 600


@pytest.mark.asyncio
async def test_payloads_and_summaries_hold_no_secrets() -> None:
    from src.config import Settings

    sentinel = "-".join(["sk", "SENTINEL", "0123456789abcdefghij"])
    settings = Settings.model_construct(
        openai_api_key=sentinel, anthropic_api_key=sentinel, google_api_key=sentinel
    )
    models = logged_fakes([])
    from src.llm import LLMExecutor, Timeouts

    executor = LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        timeouts=Timeouts(first_output_seconds=1, call_seconds=1),
    )
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert sentinel not in json.dumps(result.summary())
    assert "from google" not in json.dumps(result.summary())  # no message text either


@pytest.mark.asyncio
async def test_usage_including_reasoning_and_cost_are_recorded_per_attempt() -> None:
    usage = {
        "input_tokens": 1_000,
        "output_tokens": 1_000,
        "total_tokens": 2_000,
        "output_token_details": {"reasoning": 900},
    }
    models = logged_fakes([], google=Script(text="short", usage=usage))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    attempt = result.attempts[0]
    assert attempt.usage.reasoning_tokens == 900
    assert attempt.usage.visible_output_tokens == 100
    # Gemini 3.8 Flash in 2026: $0.75 input and $3.75 output per 1M tokens.
    assert attempt.cost_usd == pytest.approx((1_000 * 0.75 + 1_000 * 3.75) / 1_000_000)
    assert attempt.price_entry_id == "google-gemini-3-8-flash-standard-2026"


@pytest.mark.asyncio
async def test_executor_fills_the_prompt_size_signal_from_messages() -> None:
    log: list[str] = []
    seen: list[RouteDecision] = []
    messages = [HumanMessage(content="z" * 4_000)]
    await make_executor(logged_fakes(log)).ainvoke(
        CallSite.SUPERVISOR, RouteSignals(), messages, on_route=seen.append
    )
    assert seen[0].signals["input_tokens"] == 1_000
