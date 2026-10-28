"""Review finding B10 (faf028b review): each model attempt is charged once, when it
ends, to the running turn's spend meter.

Completed attempts are charged their reported usage, exactly what their `llm_call`
event shows. An attempt that ends without reported usage (cancelled, or cut by a time
limit) is charged its estimated prompt and the text it streamed, because the provider
still billed the input. An attempt whose structured output failed to parse keeps the
usage it reported. Labeled doubles: scripted chat models (`test_llm_fakes`).
"""

from __future__ import annotations

import asyncio

import pytest
from langchain_core.messages import HumanMessage
from test_llm_fakes import Answer, Script, make_executor, scripted

from src.llm import CallSite, LLMCallFailed, RouteSignals, Timeouts
from src.llm.executor import spend_meter

PROMPT = [HumanMessage(content="How are functions named? " * 200)]


def fakes(*scripts: Script) -> dict[str, object]:
    return {p: scripted(p, *scripts) for p in ("openai", "anthropic", "google")}


@pytest.mark.asyncio
async def test_completed_calls_are_charged_their_reported_cost_once() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="Use snake_case.")))  # type: ignore[arg-type]
    with spend_meter(charges.append):
        result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
        events = [e async for e in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT)]
    streamed = events[-1].result  # type: ignore[attr-defined]
    assert charges == [result.total_cost_usd, streamed.total_cost_usd]
    assert all(charge > 0 for charge in charges)


@pytest.mark.asyncio
async def test_a_cancelled_streaming_attempt_is_charged_its_prompt() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="never sent", first_delay=30.0)))  # type: ignore[arg-type]

    async def consume() -> None:
        with spend_meter(charges.append):
            async for _ in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT):
                pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(charges) == 1 and charges[0] > 0, charges


@pytest.mark.asyncio
async def test_timed_out_attempts_are_each_charged() -> None:
    charges: list[float] = []
    executor = make_executor(
        fakes(Script(text="late", first_delay=5.0)),  # type: ignore[arg-type]
        timeouts=Timeouts(first_output_seconds=0.1, call_seconds=0.2),
    )
    with spend_meter(charges.append), pytest.raises(LLMCallFailed) as failed:
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    attempts = failed.value.attempts
    assert attempts and all(a.cost_usd in (None, 0.0) for a in attempts), "no usage was reported"
    assert len(charges) == len(attempts) and all(charge > 0 for charge in charges), charges


@pytest.mark.asyncio
async def test_a_rejected_structured_output_keeps_its_reported_usage() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="not json")))  # type: ignore[arg-type]
    with spend_meter(charges.append), pytest.raises(LLMCallFailed) as failed:
        await executor.astructured(CallSite.SUPERVISOR, RouteSignals(), PROMPT, Answer)
    attempts = failed.value.attempts
    assert charges == [a.cost_usd for a in attempts], (charges, attempts)
    assert all(charge > 0 for charge in charges)


@pytest.mark.asyncio
async def test_without_a_meter_nothing_is_charged_and_nothing_fails() -> None:
    executor = make_executor(fakes(Script(text="Use snake_case.")))  # type: ignore[arg-type]
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.text == "Use snake_case."
