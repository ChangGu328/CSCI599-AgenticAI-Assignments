"""Review finding F3 (review of 52d0e8f): a provider outage does not use up the daily
spend ceiling.

The B10 fix charged every attempt without reported usage its estimated prompt. That
included attempts the provider rejected or never received (HTTP 429, a refused
connection, an auth or server error), which are not billed. During an outage, every
turn then charged several estimated prompts while nothing was spent, and within an
hour or two DAILY_SPEND_LIMIT_USD was reached: every chat got 429
spend_limit_reached until 00:00 UTC, after the providers had recovered. Now an
attempt is charged only when it reached billing. Labeled doubles: scripted chat
models that raise, and the production executor, limits, and chat route.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.exceptions import ModelAPIError, ModelRateLimitError
from langchain_core.messages import HumanMessage
from test_api_doubles import api_world, corpus_scenario
from test_graph_doubles import ScenarioChatModel, fake_settings
from test_llm_fakes import Script, make_executor, scripted

from src.llm import CallSite, LLMCallFailed, LLMExecutor, RouteSignals, Timeouts
from src.llm.executor import spend_meter

PROVIDERS = ("openai", "anthropic", "google")
PROMPT = [HumanMessage(content="How are functions named? " * 2_000)]
REJECTIONS = {
    "rate-limit": ModelRateLimitError("scripted 429"),
    "connection-refused": ConnectionRefusedError("scripted: connection refused"),
    "server-error": ModelAPIError("scripted 503"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(REJECTIONS))
async def test_rejected_attempts_are_not_charged(kind: str) -> None:
    charges: list[float] = []
    executor = make_executor({p: scripted(p, Script(error=REJECTIONS[kind])) for p in PROVIDERS})
    with spend_meter(charges.append):
        with pytest.raises(LLMCallFailed):
            await executor.ainvoke(CallSite.SUPERVISOR, RouteSignals(), PROMPT)
        with pytest.raises(LLMCallFailed):
            async for _ in executor.astream(CallSite.SUPERVISOR, RouteSignals(), PROMPT):
                pass
    assert charges == []


class DownModel(ScenarioChatModel):
    """LABELED TEST DOUBLE: every call fails as an unreachable provider would."""

    async def _agenerate(self, *args: Any, **kwargs: Any) -> Any:
        raise ConnectionRefusedError("scripted outage: connection refused")

    async def _astream(self, *args: Any, **kwargs: Any) -> Any:
        raise ConnectionRefusedError("scripted outage: connection refused")
        yield  # pragma: no cover - makes this an async generator


@pytest.mark.asyncio
async def test_an_outage_leaves_the_ceiling_untouched_and_chat_open(tmp_path: Path) -> None:
    # A ceiling the first estimated prompt of a rejected attempt would already pass.
    settings = fake_settings(daily_spend_limit_usd=0.000001)
    scenario = corpus_scenario()
    api = api_world(tmp_path, scenario, settings=settings)
    down = {p: DownModel(provider=p, scenario=scenario) for p in PROVIDERS}
    api.world.deps.executor = LLMExecutor(
        settings,
        model_factory=lambda provider: down[provider],
        configured={p: True for p in PROVIDERS},  # type: ignore[misc]
        timeouts=Timeouts(first_output_seconds=5, call_seconds=10),
    )
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        statuses = []
        for number in range(3):
            body = {"query": "How are functions named?", "session_id": f"outage-{number}"}
            statuses.append((await client.post("/api/chat", json=body)).status_code)
        part = (await client.get("/health")).json()["components"]["usage_limits"]
    assert statuses == [200, 200, 200], "no turn was refused for spend"
    assert part["spent_today_usd"] == 0 and part["state"] == "ok", part
