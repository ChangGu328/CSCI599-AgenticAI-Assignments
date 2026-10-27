"""T-ROUTE-05: injected provider errors, timeouts, and refusals fall back.

Every model here is the LABELED TEST DOUBLE `ScriptedChatModel`; no provider is
called. The alternate provider must be used, and its decision must carry the
`fallback` dimension with a reason naming the failure.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.exceptions import (
    ModelAPIError,
    ModelInvalidRequestError,
    ModelRateLimitError,
    ModelTimeoutError,
)
from langchain_core.messages import HumanMessage
from test_llm_fakes import Answer, Script, make_executor, scripted

from src.llm import (
    CallSite,
    CircuitBreaker,
    CompletedEvent,
    LLMCallFailed,
    ResetEvent,
    RouteEvent,
    RouteSignals,
    Timeouts,
    TokenEvent,
    data_sql_signals,
    summary_signals,
)

PROMPT = [HumanMessage(content="question")]
PROVIDERS = ("openai", "anthropic", "google")


def fakes(**scripts: Script | list[Script]) -> dict[str, Any]:
    result = {}
    for provider in PROVIDERS:
        value = scripts.get(provider, Script(text=f"answer from {provider}"))
        result[provider] = scripted(provider, *(value if isinstance(value, list) else [value]))
    return result


async def collect(stream: Any) -> list[Any]:
    return [event async for event in stream]


@pytest.mark.asyncio
async def test_provider_error_falls_back_to_the_next_provider_in_tier_order() -> None:
    models = fakes(google=Script(error=ModelAPIError("scripted 503")))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.text == "answer from openai"
    first, second = result.routes
    assert (first.provider, first.dimension, first.rule_id) == ("google", "cost", "supervisor.fast")
    assert (second.provider, second.dimension, second.rule_id) == (
        "openai",
        "fallback",
        "fallback.next_healthy",
    )
    assert second.matched_rule_id == "supervisor.fast"
    assert second.fallback_from == "google"
    assert second.previous_failure == "server_error"
    assert "reported a server error" in second.reason
    assert [a.outcome for a in result.attempts] == ["failed", "success"]
    assert result.attempts[0].failure_kind == "server_error"
    assert models["anthropic"].calls == 0


@pytest.mark.asyncio
async def test_timeout_before_first_output_falls_back_while_streaming() -> None:
    models = fakes(google=Script(first_delay=2.0))
    executor = make_executor(models, timeouts=Timeouts(first_output_seconds=0.05, call_seconds=1.0))
    events = await collect(executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT))
    routes = [e.decision for e in events if isinstance(e, RouteEvent)]
    assert [d.provider for d in routes] == ["google", "openai"]
    assert routes[1].dimension == "fallback"
    assert routes[1].previous_failure == "timeout"
    assert "timed out" in routes[1].reason and "before the first output" in routes[1].reason
    text = "".join(e.text for e in events if isinstance(e, TokenEvent))
    assert text == "answer from openai"
    completed = events[-1]
    assert isinstance(completed, CompletedEvent)
    assert completed.result.attempts[0].failure_kind == "timeout"


@pytest.mark.asyncio
async def test_call_timeout_falls_back_without_streaming() -> None:
    models = fakes(openai=Script(first_delay=2.0))
    executor = make_executor(models, timeouts=Timeouts(first_output_seconds=0.05, call_seconds=0.1))
    result = await executor.ainvoke(CallSite.DATA_SQL, data_sql_signals("schema", 1), PROMPT)
    assert [d.provider for d in result.routes] == ["openai", "anthropic"]
    assert result.attempts[0].failure_kind == "timeout"
    assert result.route.dimension == "fallback"


@pytest.mark.asyncio
async def test_provider_client_timeout_error_is_a_timeout() -> None:
    models = fakes(google=Script(error=ModelTimeoutError("scripted client timeout")))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.attempts[0].failure_kind == "timeout"
    assert result.route.provider == "openai"


@pytest.mark.asyncio
async def test_anthropic_refusal_after_partial_text_resets_and_falls_back() -> None:
    refusal = {
        "stop_reason": "refusal",
        "stop_details": {"type": "refusal", "category": "cyber", "explanation": "Declined text."},
    }
    models = fakes(anthropic=Script(text="partial words", final_metadata=refusal))
    executor = make_executor(models)
    events = await collect(executor.astream(CallSite.SUMMARY, summary_signals("doc"), PROMPT))
    kinds = [type(e).__name__ for e in events]
    assert kinds[0] == "RouteEvent" and kinds[-1] == "CompletedEvent"
    resets = [e for e in events if isinstance(e, ResetEvent)]
    assert len(resets) == 1
    assert resets[0].provider == "anthropic"
    assert resets[0].failure.kind == "refusal"
    assert resets[0].discarded_chars == len("partial words")
    after_reset = events[events.index(resets[0]) + 1 :]
    assert isinstance(after_reset[0], RouteEvent)
    assert after_reset[0].decision.provider == "openai"
    assert after_reset[0].decision.dimension == "fallback"
    assert "refused the request" in after_reset[0].decision.reason
    final = events[-1].result
    assert final.text == "answer from openai"
    # A refusal is about the request, not provider health: the circuit stays closed.
    assert executor.breaker.consecutive_failures("anthropic") == 0
    assert executor.breaker.state("anthropic") == "closed"
    # The refusal explanation text is never copied into records or payloads.
    assert "Declined text." not in str(final.summary())


@pytest.mark.asyncio
async def test_anthropic_refusal_without_streaming_falls_back() -> None:
    models = fakes(anthropic=Script(text="", final_metadata={"stop_reason": "refusal"}))
    result = await make_executor(models).ainvoke(CallSite.SUMMARY, summary_signals("d"), PROMPT)
    assert result.attempts[0].failure_kind == "refusal"
    assert result.route.provider == "openai"


@pytest.mark.asyncio
async def test_openai_structured_refusal_falls_back() -> None:
    models = fakes(
        openai=Script(text="", additional_kwargs={"refusal": "I cannot help."}),
        anthropic=Script(text='{"answer": "SELECT 1"}'),
    )
    result = await make_executor(models).astructured(
        CallSite.DATA_SQL, data_sql_signals("schema", 1), PROMPT, Answer
    )
    assert result.attempts[0].failure_kind == "refusal"
    assert result.parsed == Answer(answer="SELECT 1")
    assert result.route.provider == "anthropic"


@pytest.mark.asyncio
async def test_gemini_safety_block_falls_back() -> None:
    models = fakes(google=Script(text="", final_metadata={"finish_reason": "SAFETY"}))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.attempts[0].failure_kind == "refusal"
    assert result.route.provider == "openai"


@pytest.mark.asyncio
async def test_invalid_structured_output_falls_back_and_uses_json_schema() -> None:
    models = fakes(google=Script(text="not json"), openai=Script(text='{"answer": "data"}'))
    result = await make_executor(models).astructured(
        CallSite.SUPERVISOR, RouteSignals(), PROMPT, Answer
    )
    assert result.attempts[0].failure_kind == "invalid_output"
    assert result.parsed == Answer(answer="data")
    assert models["google"].structured_methods == ["json_schema"]
    assert models["openai"].structured_methods == ["json_schema"]


@pytest.mark.asyncio
async def test_empty_response_falls_back() -> None:
    models = fakes(google=Script(text=""))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.attempts[0].failure_kind == "empty_response"
    assert result.route.provider == "openai"


@pytest.mark.asyncio
async def test_mid_stream_error_resets_partial_text() -> None:
    models = fakes(
        google=Script(text="one two three", error=ModelAPIError("drop"), error_after_chunks=2)
    )
    events = await collect(
        make_executor(models).astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    )
    reset = next(e for e in events if isinstance(e, ResetEvent))
    assert reset.discarded_chars == len("one two ")
    assert events[-1].result.text == "answer from openai"


@pytest.mark.asyncio
async def test_circuit_opens_after_three_failures_and_the_router_skips_the_provider() -> None:
    models = fakes(google=Script(error=ModelRateLimitError("scripted 429")))
    executor = make_executor(models)
    for _ in range(3):
        result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
        assert result.route.provider == "openai"
    assert executor.breaker.state("google") == "open"
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert models["google"].calls == 3  # skipped, not called, on the fourth request
    decision = result.routes[0]
    assert (decision.provider, decision.attempt, decision.dimension) == ("openai", 1, "fallback")
    assert decision.candidates[0].status == "skipped"
    assert "circuit open" in decision.reason


@pytest.mark.asyncio
async def test_half_open_trial_success_closes_the_circuit() -> None:
    now = [100.0]
    breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=30.0, clock=lambda: now[0])
    models = fakes(google=[Script(error=ModelAPIError("scripted")), Script(text="recovered")])
    executor = make_executor(models, breaker=breaker, clock=lambda: now[0])
    await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert breaker.state("google") == "open"
    now[0] += 31.0
    assert breaker.state("google") == "half_open"
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.route.provider == "google" and result.text == "recovered"
    assert breaker.state("google") == "closed"


def test_half_open_trial_failure_reopens_at_once() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=10.0, clock=lambda: now[0])
    for _ in range(3):
        breaker.record_failure("openai")
    now[0] = 11.0
    assert breaker.state("openai") == "half_open"
    breaker.record_failure("openai")
    assert breaker.state("openai") == "open"


@pytest.mark.asyncio
async def test_request_specific_failures_do_not_open_the_circuit() -> None:
    models = fakes(google=Script(error=ModelInvalidRequestError("scripted 400")))
    executor = make_executor(models)
    for _ in range(5):
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert executor.breaker.state("google") == "closed"
    assert models["google"].calls == 5


@pytest.mark.asyncio
async def test_missing_credential_is_skipped_and_reported() -> None:
    models = fakes()
    executor = make_executor(
        models, configured={"google": False, "openai": True, "anthropic": True}
    )
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.route.provider == "openai"
    assert result.route.dimension == "fallback"
    assert "not configured" in result.route.reason
    assert models["google"].calls == 0


@pytest.mark.asyncio
async def test_every_provider_failing_raises_with_all_attempts() -> None:
    models = fakes(
        google=Script(error=ModelAPIError("a")),
        openai=Script(error=ModelAPIError("b")),
        anthropic=Script(error=ModelAPIError("c")),
    )
    with pytest.raises(LLMCallFailed) as caught:
        await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    failure = caught.value
    assert [a.provider for a in failure.attempts] == ["google", "openai", "anthropic"]
    assert [d.attempt for d in failure.routes] == [1, 2, 3]
    assert all(m.calls == 1 for m in models.values())  # no provider is retried in one call


@pytest.mark.asyncio
async def test_no_configured_provider_fails_cleanly() -> None:
    executor = make_executor(fakes(), configured=dict.fromkeys(PROVIDERS, False))
    with pytest.raises(LLMCallFailed, match="no provider is configured"):
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)


@pytest.mark.asyncio
async def test_turn_deadline_stops_new_attempts() -> None:
    now = [50.0]
    models = fakes()
    executor = make_executor(models, clock=lambda: now[0])
    with pytest.raises(LLMCallFailed, match="turn deadline"):
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT, deadline=49.0)
    assert all(m.calls == 0 for m in models.values())


@pytest.mark.asyncio
async def test_provider_error_text_never_reaches_records() -> None:
    sentinel = "-".join(["sk", "SENTINEL", "abcdefghijklmnopqrstuvwxyz"])
    models = fakes(google=Script(error=ModelAPIError(f"Incorrect API key provided: {sentinel}")))
    result = await make_executor(models).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert sentinel not in str(result.summary())
    others = fakes(**{p: Script(error=ModelAPIError(sentinel)) for p in PROVIDERS})
    with pytest.raises(LLMCallFailed) as caught:
        await make_executor(others).ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert sentinel not in str(caught.value)


@pytest.mark.asyncio
async def test_turn_deadline_shortens_the_attempt_and_blocks_further_fallback() -> None:
    import time

    models = fakes(google=Script(first_delay=2.0))
    executor = make_executor(models, timeouts=Timeouts(first_output_seconds=5.0, call_seconds=5.0))
    deadline = time.monotonic() + 0.1
    with pytest.raises(LLMCallFailed, match="turn deadline") as caught:
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT, deadline=deadline)
    # ADR 0025 (review finding R6): an attempt cut short by the turn deadline is a
    # "deadline" failure, which never counts toward the provider's circuit.
    assert [a.failure_kind for a in caught.value.attempts] == ["deadline"]
    assert caught.value.attempts[0].seconds < 1.0
    assert models["openai"].calls == 0
    assert executor.breaker.consecutive_failures("google") == 0


@pytest.mark.asyncio
async def test_stalled_non_streaming_attempt_falls_back_within_its_bound() -> None:
    """ADR 0025 (review finding R5): a provider that never answers a structured or
    tool-calling call is abandoned after the attempt bound, so a fallback still has
    time inside the turn."""
    import time

    for call in ("structured", "invoke"):
        models = fakes(google=Script(first_delay=5.0), openai=Script(text='{"answer": "ok"}'))
        executor = make_executor(
            models,
            timeouts=Timeouts(first_output_seconds=60.0, call_seconds=180.0, attempt_seconds=0.2),
        )
        started = time.monotonic()
        deadline = started + 3.0
        if call == "structured":
            result = await executor.astructured(
                CallSite.SUPERVISOR, RouteSignals(), PROMPT, Answer, deadline=deadline
            )
        else:
            result = await executor.ainvoke(
                CallSite.DATA_SQL, RouteSignals(), PROMPT, deadline=deadline
            )
        assert time.monotonic() - started < 1.5
        assert [a.provider for a in result.attempts] == ["google", "openai"]
        assert result.attempts[0].failure_kind == "timeout"
        assert result.routes[1].dimension == "fallback"


def test_attempt_bounds_must_fit_the_turn() -> None:
    from pydantic import ValidationError

    from src.config import Settings

    Settings(_env_file=None, llm_attempt_timeout_seconds=60, turn_deadline_seconds=240)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_attempt_timeout_seconds=61, turn_deadline_seconds=240)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        Settings(_env_file=None, finalize_reserve_seconds=300, turn_deadline_seconds=240)  # type: ignore[call-arg]
