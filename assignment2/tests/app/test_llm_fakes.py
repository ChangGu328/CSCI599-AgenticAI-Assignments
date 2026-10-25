"""LABELED TEST DOUBLES shared by the router tests.

`ScriptedChatModel` is a fake chat model that plays back a scripted outcome per
call: streamed text, an exception, a delay, refusal metadata, usage, or JSON for
structured output. It is not a provider, never runs in production, and its
results are never provider evidence. The tests at the bottom check the double
itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, ConfigDict, Field

from src.config import Settings
from src.llm import CallSite, LLMExecutor, RouteDecision, RouteSignals, Timeouts

DEFAULT_USAGE: dict[str, Any] = {"input_tokens": 12, "output_tokens": 8, "total_tokens": 20}


@dataclass
class Script:
    """One scripted outcome for one call of the test double."""

    text: str = "scripted answer"
    error: Exception | None = None
    error_after_chunks: int | None = None
    first_delay: float = 0.0
    final_metadata: dict[str, Any] = field(default_factory=dict)
    additional_kwargs: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] | None = field(default_factory=lambda: dict(DEFAULT_USAGE))


class ScriptedChatModel(BaseChatModel):
    """LABELED TEST DOUBLE: a fake chat model with scripted outcomes."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    label: str = "test-double"
    scripts: list[Any] = Field(default_factory=list)
    log: list[str] = Field(default_factory=list)
    calls: int = 0
    bound_tools: list[Any] = Field(default_factory=list)
    structured_methods: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-test-double"

    def _next(self) -> Script:
        script = self.scripts[min(self.calls, len(self.scripts) - 1)] if self.scripts else Script()
        self.calls += 1
        self.log.append(f"call:{self.label}")
        return script

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("The test double is async only.")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        script = self._next()
        if script.first_delay:
            await asyncio.sleep(script.first_delay)
        if script.error is not None:
            raise script.error
        message = AIMessage(
            content=script.text,
            usage_metadata=script.usage,  # type: ignore[arg-type]
            response_metadata=dict(script.final_metadata),
            additional_kwargs=dict(script.additional_kwargs),
        )
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        script = self._next()
        if script.first_delay:
            await asyncio.sleep(script.first_delay)
        if script.error is not None and script.error_after_chunks is None:
            raise script.error
        words = script.text.split(" ") if script.text else []
        for index, word in enumerate(words):
            if script.error is not None and index == script.error_after_chunks:
                raise script.error
            piece = word if index == len(words) - 1 else f"{word} "
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content="",
                usage_metadata=script.usage,  # type: ignore[arg-type]
                response_metadata=dict(script.final_metadata),
                additional_kwargs=dict(script.additional_kwargs),
            )
        )

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:  # type: ignore[override]
        self.bound_tools.append(tools)
        return self

    def with_structured_output(  # type: ignore[override]
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Any:
        self.structured_methods.append(kwargs.get("method"))

        async def run(messages: Any) -> dict[str, Any]:
            raw = await self.ainvoke(messages)
            try:
                parsed = schema.model_validate_json(str(raw.text))
                error = None
            except Exception as exc:  # noqa: BLE001 - mirrors LangChain's include_raw
                parsed, error = None, exc
            return {"raw": raw, "parsed": parsed, "parsing_error": error}

        return RunnableLambda(run)


def scripted(label: str, *scripts: Script, log: list[str] | None = None) -> ScriptedChatModel:
    model = ScriptedChatModel(label=label, scripts=list(scripts))
    if log is not None:
        model.log = log  # share one ordered log between models and listeners
    return model


def blank_settings() -> Settings:
    """Defaults only: no environment, no .env file, no credentials."""
    return Settings.model_construct()


def make_executor(
    fakes: dict[str, ScriptedChatModel],
    *,
    configured: dict[str, bool] | None = None,
    timeouts: Timeouts | None = None,
    clock: Callable[[], float] | None = None,
    **kwargs: Any,
) -> LLMExecutor:
    flags = configured or {"openai": True, "anthropic": True, "google": True}
    options: dict[str, Any] = dict(kwargs)
    if clock is not None:
        options["clock"] = clock
    return LLMExecutor(
        blank_settings(),
        model_factory=lambda provider: fakes[provider],
        configured=flags,  # type: ignore[arg-type]
        timeouts=timeouts or Timeouts(first_output_seconds=0.5, call_seconds=1.0),
        **options,
    )


def route_logger(log: list[str]) -> Callable[[RouteDecision], None]:
    def listener(decision: RouteDecision) -> None:
        log.append(f"route:{decision.provider}:{decision.attempt}")

    return listener


class Answer(BaseModel):
    answer: str


# ------------------------------------------------------------ self-tests of the double


@pytest.mark.asyncio
async def test_double_streams_scripted_words_and_usage() -> None:
    model = scripted("google", Script(text="one two three"))
    chunks = [chunk async for chunk in model.astream([HumanMessage(content="hi")])]
    assert "".join(str(c.text) for c in chunks) == "one two three"
    total = chunks[0]
    for chunk in chunks[1:]:
        total = total + chunk
    assert total.usage_metadata == DEFAULT_USAGE
    assert model.calls == 1


@pytest.mark.asyncio
async def test_double_raises_scripted_errors() -> None:
    model = scripted("openai", Script(error=RuntimeError("scripted")))
    with pytest.raises(RuntimeError):
        await model.ainvoke([HumanMessage(content="hi")])


@pytest.mark.asyncio
async def test_executor_helper_uses_only_the_doubles() -> None:
    fakes = {p: scripted(p) for p in ("openai", "anthropic", "google")}
    executor = make_executor(fakes)
    result = await executor.ainvoke(
        CallSite.SUPERVISOR, RouteSignals(), [HumanMessage(content="hi")]
    )
    assert result.route.provider == "google"
    assert fakes["google"].calls == 1
