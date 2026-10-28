"""Review findings B10 and F3: each model attempt is charged once, when it ends, to the
running turn's spend meter, and only when it reached billing.

Completed attempts are charged their reported usage, exactly what their `llm_call`
event shows. An attempt that ends without reported usage is charged its estimated
prompt and the text it streamed only when the provider answered: it streamed output
(a stream the client left, or a time limit cut, after its first tokens), or it
returned a response that failed (output that failed the schema keeps the usage it
reported). An attempt cancelled or timed out before any output is charged nothing
(F3; the provider rejection cases are in test_m6_spend_outage.py). Labeled doubles:
scripted chat models (`test_llm_fakes`).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from test_llm_fakes import Answer, Script, ScriptedChatModel, make_executor, scripted

from src.llm import CallSite, LLMCallFailed, RouteSignals, Timeouts
from src.llm.executor import spend_meter

PROMPT = [HumanMessage(content="How are functions named? " * 200)]


def fakes(*scripts: Script) -> dict[str, Any]:
    return {p: scripted(p, *scripts) for p in ("openai", "anthropic", "google")}


class StallingStream(ScriptedChatModel):
    """LABELED TEST DOUBLE: streams two words, then stalls (no usage is ever sent)."""

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        self.calls += 1
        for word in ("Functions ", "use "):
            yield ChatGenerationChunk(message=AIMessageChunk(content=word))
        await asyncio.sleep(30)


async def cancel_while_streaming(executor: Any, charges: list[float]) -> None:
    async def consume() -> None:
        with spend_meter(charges.append):
            async for _ in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT):
                pass

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_completed_calls_are_charged_their_reported_cost_once() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="Use snake_case.")))
    with spend_meter(charges.append):
        result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
        events = [e async for e in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT)]
    streamed = events[-1].result
    assert charges == [result.total_cost_usd, streamed.total_cost_usd]
    assert all(charge > 0 for charge in charges)


@pytest.mark.asyncio
async def test_a_stream_cancelled_after_its_first_tokens_is_charged_its_prompt() -> None:
    charges: list[float] = []
    stalling = {p: StallingStream(label=p) for p in ("openai", "anthropic", "google")}
    executor = make_executor(stalling, timeouts=Timeouts(first_output_seconds=5, call_seconds=60))
    await cancel_while_streaming(executor, charges)
    assert len(charges) == 1 and charges[0] > 0, charges


@pytest.mark.asyncio
async def test_a_stream_cancelled_before_any_output_is_not_charged() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="never sent", first_delay=30.0)))
    await cancel_while_streaming(executor, charges)
    assert charges == []


@pytest.mark.asyncio
async def test_a_call_cut_by_its_time_limit_after_output_is_charged() -> None:
    charges: list[float] = []
    stalling = {p: StallingStream(label=p) for p in ("openai", "anthropic", "google")}
    executor = make_executor(
        stalling, timeouts=Timeouts(first_output_seconds=0.5, call_seconds=0.3)
    )
    with spend_meter(charges.append), pytest.raises(LLMCallFailed) as failed:
        async for _ in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT):
            pass
    attempts = failed.value.attempts
    assert attempts and all(a.failure_kind == "timeout" for a in attempts), attempts
    assert len(charges) == len(attempts) and all(charge > 0 for charge in charges), charges


@pytest.mark.asyncio
async def test_attempts_timed_out_before_any_output_are_not_charged() -> None:
    charges: list[float] = []
    executor = make_executor(
        fakes(Script(text="late", first_delay=5.0)),
        timeouts=Timeouts(first_output_seconds=0.1, call_seconds=0.2),
    )
    with spend_meter(charges.append), pytest.raises(LLMCallFailed) as failed:
        await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert failed.value.attempts, "every provider was tried"
    assert charges == []


@pytest.mark.asyncio
async def test_a_rejected_structured_output_keeps_its_reported_usage() -> None:
    charges: list[float] = []
    executor = make_executor(fakes(Script(text="not json")))
    with spend_meter(charges.append), pytest.raises(LLMCallFailed) as failed:
        await executor.astructured(CallSite.SUPERVISOR, RouteSignals(), PROMPT, Answer)
    attempts = failed.value.attempts
    assert charges == [a.cost_usd for a in attempts], (charges, attempts)
    assert all(charge > 0 for charge in charges)


@pytest.mark.asyncio
async def test_without_a_meter_nothing_is_charged_and_nothing_fails() -> None:
    executor = make_executor(fakes(Script(text="Use snake_case.")))
    result = await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
    assert result.text == "Use snake_case."
