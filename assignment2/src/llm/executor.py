"""Execution wrapper: route a call, run it, fall back on failure, and account for it.

For every attempt the executor first decides (`route` or `reroute`), then hands the
`RouteDecision` to the caller's `on_route` listener (and, when streaming, yields a
`RouteEvent`) before the provider is called. So each LLM call is preceded by its
`llm_route` payload (T-ROUTE-02). A provider error, a timeout, a refusal, or an
empty or invalid response moves to the next healthy provider in the tier's fixed
order (T-ROUTE-05). No provider is tried twice in one call.

Every attempt is charged once, when it ends, to the spend meter of the running turn
(`SPEND_METER`, set by the chat route for the daily spend ceiling, ADR 0044), but only
when it reached billing (review findings B10 and F3):
- reported usage is charged as reported;
- an attempt without reported usage whose provider answered (it streamed output, or
  returned a refusal, an empty response, or output that failed the schema) is charged
  its estimated prompt plus the text it streamed, for example a stream the client
  left or a time limit cut after its first tokens;
- an attempt the provider rejected or never received (a rate limit, a refused
  connection, an auth or server error, a bad request) and one cancelled or timed out
  before any output are charged nothing, so an outage cannot use up the ceiling.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import math
import time
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterator,
    Mapping,
    Sequence,
)
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Final, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, message_chunk_to_message
from pydantic import BaseModel, ConfigDict

from src.config import Provider, Settings, get_settings
from src.llm.catalog import PROVIDERS
from src.llm.failures import (
    AttemptFailure,
    AttemptTimeout,
    EmptyResponse,
    InvalidStructuredOutput,
    ProviderRefusal,
    classify_exception,
    refusal_marker,
)
from src.llm.health import CircuitBreaker, ProviderHealth
from src.llm.pricing import estimate_cost
from src.llm.providers import STRUCTURED_OUTPUT_METHOD, build_chat_model
from src.llm.router import NoProviderAvailable, RouteDecision, reroute, route
from src.llm.signals import CallSite, RouteSignals, estimate_messages
from src.llm.usage import TokenUsage, normalize_usage

ModelFactory = Callable[[Provider], BaseChatModel]
RouteListener = Callable[[RouteDecision], Awaitable[None] | None]
SpendMeter = Callable[[float], None]
# Failures in which the provider returned a response, so the request was billed even
# when no usage came back (F3); every other failure kind is a rejection or no answer.
ANSWERED_KINDS: Final = frozenset({"refusal", "invalid_output", "empty_response"})
# The running turn's spend meter; tasks the turn starts inherit it.
SPEND_METER: ContextVar[SpendMeter | None] = ContextVar("a2_spend_meter", default=None)


@contextlib.contextmanager
def spend_meter(meter: SpendMeter | None) -> Iterator[None]:
    """Charge every attempt made in this context (and the tasks it starts) to `meter`."""
    token = SPEND_METER.set(meter)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):  # closed from another context
            SPEND_METER.reset(token)


class Timeouts(BaseModel):
    """Per-attempt time limits. They bound waiting; they never cap output.

    `attempt_seconds` bounds one non-streaming attempt (`ainvoke`, `astructured`),
    which has no separate first-output signal, so a stalled provider falls back in
    time (ADR 0025). None means `call_seconds`.
    """

    model_config = ConfigDict(frozen=True)

    first_output_seconds: float
    call_seconds: float
    attempt_seconds: float | None = None


class AttemptRecord(BaseModel):
    """What happened in one attempt: provider, outcome, timing, usage, and cost."""

    model_config = ConfigDict(frozen=True)

    attempt: int
    provider: Provider
    model: str
    outcome: Literal["success", "failed"]
    failure_kind: str | None = None
    failure: str | None = None
    error_type: str | None = None
    status_code: int | None = None
    first_output_seconds: float | None = None
    first_text_seconds: float | None = None
    seconds: float
    usage: TokenUsage
    cost_usd: float | None = None
    price_entry_id: str | None = None


class LLMCallFailed(Exception):
    """Every eligible provider failed, or the turn deadline was reached."""

    def __init__(
        self,
        call_site: CallSite,
        routes: list[RouteDecision],
        attempts: list[AttemptRecord],
        cause: str,
    ) -> None:
        tried = "; ".join(f"{a.provider} {a.failure}" for a in attempts) or "no attempt ran"
        super().__init__(f"The {call_site.value} call failed: {cause} ({tried}).")
        self.call_site = call_site
        self.routes = routes
        self.attempts = attempts
        self.cause = cause


@dataclass
class LLMResult:
    """A completed call: the message plus every route decision and attempt."""

    message: AIMessage
    routes: list[RouteDecision]
    attempts: list[AttemptRecord]

    @property
    def route(self) -> RouteDecision:
        return self.routes[-1]

    @property
    def text(self) -> str:
        return str(self.message.text)

    @property
    def usage(self) -> TokenUsage:
        return self.attempts[-1].usage

    @property
    def total_cost_usd(self) -> float:
        return round(sum(a.cost_usd or 0.0 for a in self.attempts), 8)

    def summary(self) -> dict[str, Any]:
        """A JSON-serializable record without message text."""
        return {
            "call_site": self.route.call_site.value,
            "provider": self.route.provider,
            "model": self.route.model,
            "routes": [d.to_trace_payload() for d in self.routes],
            "attempts": [a.model_dump(mode="json") for a in self.attempts],
            "total_cost_usd": self.total_cost_usd,
        }


@dataclass
class StructuredResult[SchemaT: BaseModel](LLMResult):
    parsed: SchemaT | None = None


@dataclass(frozen=True)
class RouteEvent:
    decision: RouteDecision


@dataclass(frozen=True)
class TokenEvent:
    text: str
    provider: Provider
    attempt: int


@dataclass(frozen=True)
class ResetEvent:
    """Partial output of a failed attempt must be discarded; a fallback follows."""

    attempt: int
    provider: Provider
    failure: AttemptFailure
    discarded_chars: int


@dataclass(frozen=True)
class CompletedEvent:
    result: LLMResult


StreamEvent = RouteEvent | TokenEvent | ResetEvent | CompletedEvent


@dataclass
class _AttemptState:
    started: float
    aggregate: AIMessageChunk | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    first_output_at: float | None = None
    first_text_at: float | None = None
    emitted_chars: int = 0

    def add(self, chunk: AIMessageChunk) -> None:
        self.aggregate = chunk if self.aggregate is None else self.aggregate + chunk
        self.usage = normalize_usage(self.aggregate.usage_metadata)


async def _notify(listener: RouteListener | None, decision: RouteDecision) -> None:
    if listener is None:
        return
    result = listener(decision)
    if inspect.isawaitable(result):
        await result


async def _within[ResultT](coroutine: Coroutine[Any, Any, ResultT], seconds: float) -> ResultT:
    limit = asyncio.timeout(seconds)
    try:
        async with limit:
            return await coroutine
    except TimeoutError:
        if limit.expired():
            raise AttemptTimeout("call", seconds) from None
        raise


def _has_output(chunk: AIMessageChunk) -> bool:
    return bool(chunk.content) or bool(chunk.tool_call_chunks)


class LLMExecutor:
    """Routes and runs LLM calls with fallback and a per-provider circuit breaker."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        model_factory: ModelFactory | None = None,
        breaker: CircuitBreaker | None = None,
        timeouts: Timeouts | None = None,
        configured: Mapping[Provider, bool] | None = None,
        models: Mapping[Provider, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.models: dict[Provider, str] = {
            p: (models or {}).get(p) or self.settings.provider_model(p) for p in PROVIDERS
        }
        self.configured: dict[Provider, bool] = {
            p: bool(
                configured[p]
                if configured is not None and p in configured
                else self.settings.provider_key(p) is not None
            )
            for p in PROVIDERS
        }
        self.timeouts = timeouts or Timeouts(
            first_output_seconds=self.settings.llm_first_output_timeout_seconds,
            call_seconds=self.settings.llm_call_timeout_seconds,
            attempt_seconds=self.settings.llm_attempt_timeout_seconds,
        )
        self.breaker = breaker or CircuitBreaker(
            self.settings.llm_circuit_failure_threshold,
            self.settings.llm_circuit_cooldown_seconds,
            clock,
        )
        self._factory = model_factory or self._default_factory
        self._cache: dict[Provider, BaseChatModel] = {}
        self._clock = clock
        self._today = today or (lambda: datetime.now(UTC).date())

    # ------------------------------------------------------------ routing

    def _default_factory(self, provider: Provider) -> BaseChatModel:
        return build_chat_model(
            self.settings,
            provider,
            model=self.models[provider],
            timeout_seconds=self.timeouts.call_seconds,
        )

    def _model(self, provider: Provider) -> BaseChatModel:
        if provider not in self._cache:
            self._cache[provider] = self._factory(provider)
        return self._cache[provider]

    def health(self) -> dict[Provider, ProviderHealth]:
        return self.breaker.snapshot(self.configured)

    def prepare(self, signals: RouteSignals, messages: Sequence[BaseMessage]) -> RouteSignals:
        """Fill the estimated prompt size from the actual messages when not given."""
        if signals.input_tokens:
            return signals
        return signals.with_input_tokens(estimate_messages(messages))

    def decide(self, call_site: CallSite, signals: RouteSignals) -> RouteDecision:
        """Route the first attempt of a call without calling any provider."""
        return route(call_site, signals, self.health(), models=self.models, today=self._today())

    def _first(self, call_site: CallSite, signals: RouteSignals) -> RouteDecision:
        try:
            return self.decide(call_site, signals)
        except NoProviderAvailable as exc:
            raise LLMCallFailed(call_site, [], [], "no provider is configured") from exc

    def _next(
        self,
        decision: RouteDecision,
        failed: Mapping[Provider, AttemptFailure],
        signals: RouteSignals,
        routes: list[RouteDecision],
        attempts: list[AttemptRecord],
    ) -> RouteDecision:
        try:
            return reroute(
                decision, failed, signals, self.health(), models=self.models, today=self._today()
            )
        except NoProviderAvailable:
            raise LLMCallFailed(
                decision.call_site, routes, attempts, "every eligible provider failed"
            ) from None

    def _attempt_timeouts(
        self, deadline: float | None, *, streaming: bool
    ) -> tuple[Timeouts, bool] | None:
        """Limits for the next attempt, and whether the turn deadline shortened them.

        A non-streaming attempt is bounded by `attempt_seconds`; a streamed one by
        the first-output and call limits. Either is cut to the time left.
        """
        call = self.timeouts.call_seconds
        if not streaming and self.timeouts.attempt_seconds is not None:
            call = min(call, self.timeouts.attempt_seconds)
        first = min(self.timeouts.first_output_seconds, call)
        if deadline is None:
            return Timeouts(first_output_seconds=first, call_seconds=call), False
        remaining = deadline - self._clock()
        if remaining <= 0:
            return None
        cut = remaining < (first if streaming else call)
        return (
            Timeouts(first_output_seconds=min(first, remaining), call_seconds=min(call, remaining)),
            cut,
        )

    @staticmethod
    def _classify(exc: BaseException, cut_by_deadline: bool) -> AttemptFailure:
        """A timeout caused by the turn deadline is `deadline`, which never opens a
        healthy provider's circuit (ADR 0025)."""
        if cut_by_deadline and isinstance(exc, AttemptTimeout):
            return AttemptFailure(
                "deadline", type(exc).__name__, None, f"{exc.seconds:g} s were left in the turn"
            )
        return classify_exception(exc)

    # ------------------------------------------------------------ accounting

    def _record(
        self,
        decision: RouteDecision,
        state: _AttemptState,
        failure: AttemptFailure | None,
    ) -> AttemptRecord:
        cost = estimate_cost(decision.provider, decision.model, state.usage, self._today())

        def since(moment: float | None) -> float | None:
            return None if moment is None else round(moment - state.started, 3)

        return AttemptRecord(
            attempt=decision.attempt,
            provider=decision.provider,
            model=decision.model,
            outcome="failed" if failure else "success",
            failure_kind=failure.kind if failure else None,
            failure=failure.describe() if failure else None,
            error_type=failure.error_type if failure else None,
            status_code=failure.status_code if failure else None,
            first_output_seconds=since(state.first_output_at),
            first_text_seconds=since(state.first_text_at),
            seconds=round(self._clock() - state.started, 3),
            usage=state.usage,
            cost_usd=cost.usd if cost else None,
            price_entry_id=cost.price_entry_id if cost else None,
        )

    def _settle(self, decision: RouteDecision, failure: AttemptFailure | None) -> None:
        if failure is None:
            self.breaker.record_success(decision.provider)
        elif failure.counts_toward_circuit:
            self.breaker.record_failure(decision.provider)

    def _charge(
        self,
        decision: RouteDecision,
        state: _AttemptState,
        signals: RouteSignals,
        *,
        answered: bool,
    ) -> None:
        """Charge one finished attempt to the turn's spend meter; never raises.

        `answered` says the provider returned a response; an attempt that streamed
        output answered too. Without reported usage, only an answered attempt is
        charged, by its estimated prompt and streamed text (F3)."""
        meter = SPEND_METER.get()
        if meter is None:
            return
        try:
            usage = state.usage
            if not usage.reported:
                if not (answered or state.first_output_at is not None or state.emitted_chars):
                    return  # rejected, unreachable, or cut before any output: not billed
                usage = TokenUsage(
                    input_tokens=signals.input_tokens,
                    output_tokens=math.ceil(state.emitted_chars / 4),
                )
            cost = estimate_cost(decision.provider, decision.model, usage, self._today())
            if cost is not None and cost.usd > 0:
                meter(cost.usd)
        except Exception:  # noqa: BLE001 - accounting never fails a model call
            return

    # ------------------------------------------------------------ non-streaming

    async def _run(
        self,
        call_site: CallSite,
        signals: RouteSignals,
        messages: Sequence[BaseMessage],
        attempt: Callable[
            [BaseChatModel, RouteDecision, Timeouts, _AttemptState],
            Awaitable[tuple[Any, AIMessage]],
        ],
        on_route: RouteListener | None,
        deadline: float | None,
    ) -> tuple[Any, AIMessage, list[RouteDecision], list[AttemptRecord]]:
        signals = self.prepare(signals, messages)
        routes: list[RouteDecision] = []
        attempts: list[AttemptRecord] = []
        failed: dict[Provider, AttemptFailure] = {}
        decision = self._first(call_site, signals)
        while True:
            bounded = self._attempt_timeouts(deadline, streaming=False)
            if bounded is None:
                raise LLMCallFailed(call_site, routes, attempts, "the turn deadline was reached")
            limits, cut = bounded
            routes.append(decision)
            await _notify(on_route, decision)
            state = _AttemptState(started=self._clock())
            try:
                value, message = await attempt(
                    self._model(decision.provider), decision, limits, state
                )
            except asyncio.CancelledError:
                self._charge(decision, state, signals, answered=False)
                raise
            except Exception as exc:  # noqa: BLE001 - every provider failure falls back
                failure = self._classify(exc, cut)
                attempts.append(self._record(decision, state, failure))
                self._charge(decision, state, signals, answered=failure.kind in ANSWERED_KINDS)
                self._settle(decision, failure)
                failed[decision.provider] = failure
                decision = self._next(decision, failed, signals, routes, attempts)
                continue
            attempts.append(self._record(decision, state, None))
            self._charge(decision, state, signals, answered=True)
            self._settle(decision, None)
            return value, message, routes, attempts

    async def ainvoke(
        self,
        call_site: CallSite,
        signals: RouteSignals,
        messages: Sequence[BaseMessage],
        *,
        tools: Sequence[Any] | None = None,
        on_route: RouteListener | None = None,
        deadline: float | None = None,
    ) -> LLMResult:
        """Run one routed call and return the complete message (tool calls allowed)."""

        async def attempt(
            model: BaseChatModel, decision: RouteDecision, limits: Timeouts, state: _AttemptState
        ) -> tuple[Any, AIMessage]:
            runnable = model.bind_tools(tools) if tools else model
            message = await _within(runnable.ainvoke(list(messages)), limits.call_seconds)
            if not isinstance(message, AIMessage):
                raise EmptyResponse()
            state.usage = normalize_usage(message.usage_metadata)
            marker = refusal_marker(decision.provider, message)
            if marker:
                raise ProviderRefusal(marker)
            if not message.text and not message.tool_calls:
                raise EmptyResponse()
            return message, message

        _, message, routes, attempts = await self._run(
            call_site, signals, messages, attempt, on_route, deadline
        )
        return LLMResult(message=message, routes=routes, attempts=attempts)

    async def astructured[SchemaT: BaseModel](
        self,
        call_site: CallSite,
        signals: RouteSignals,
        messages: Sequence[BaseMessage],
        schema: type[SchemaT],
        *,
        on_route: RouteListener | None = None,
        deadline: float | None = None,
    ) -> StructuredResult[SchemaT]:
        """Run one routed call with `json_schema` structured output into `schema`."""

        async def attempt(
            model: BaseChatModel, decision: RouteDecision, limits: Timeouts, state: _AttemptState
        ) -> tuple[Any, AIMessage]:
            runnable = model.with_structured_output(
                schema, method=STRUCTURED_OUTPUT_METHOD, include_raw=True
            )
            output = await _within(runnable.ainvoke(list(messages)), limits.call_seconds)
            if not isinstance(output, dict):
                raise InvalidStructuredOutput("Structured output did not include the raw message.")
            raw = output.get("raw")
            if not isinstance(raw, AIMessage):
                raise InvalidStructuredOutput("Structured output did not include the raw message.")
            state.usage = normalize_usage(raw.usage_metadata)
            marker = refusal_marker(decision.provider, raw)
            if marker:
                raise ProviderRefusal(marker)
            error = output.get("parsing_error")
            if isinstance(error, BaseException):
                raise error
            parsed = output.get("parsed")
            if not isinstance(parsed, schema):
                raise InvalidStructuredOutput("Structured output did not match the schema.")
            return parsed, raw

        parsed, raw, routes, attempts = await self._run(
            call_site, signals, messages, attempt, on_route, deadline
        )
        return StructuredResult(message=raw, routes=routes, attempts=attempts, parsed=parsed)

    # ------------------------------------------------------------ streaming

    async def _stream_attempt(
        self,
        decision: RouteDecision,
        messages: Sequence[BaseMessage],
        tools: Sequence[Any] | None,
        limits: Timeouts,
        state: _AttemptState,
    ) -> AsyncGenerator[str]:
        model = self._model(decision.provider)
        runnable = model.bind_tools(tools) if tools else model
        first_limit = state.started + limits.first_output_seconds
        call_limit = state.started + limits.call_seconds
        stream = runnable.astream(list(messages))
        iterator = aiter(stream)
        try:
            while True:
                waiting_first = state.first_output_at is None and first_limit < call_limit
                limit_at = first_limit if waiting_first else call_limit
                phase: Literal["first_output", "call"] = "first_output" if waiting_first else "call"
                seconds = limits.first_output_seconds if waiting_first else limits.call_seconds
                remaining = limit_at - self._clock()
                if remaining <= 0:
                    raise AttemptTimeout(phase, seconds)
                limit = asyncio.timeout(remaining)
                try:
                    async with limit:
                        chunk = await anext(iterator)
                except StopAsyncIteration:
                    break
                except TimeoutError:
                    if limit.expired():
                        raise AttemptTimeout(phase, seconds) from None
                    raise
                if not isinstance(chunk, AIMessageChunk):
                    continue
                state.add(chunk)
                marker = refusal_marker(decision.provider, chunk)
                if marker:
                    raise ProviderRefusal(marker)
                if state.first_output_at is None and _has_output(chunk):
                    state.first_output_at = self._clock()
                text = str(chunk.text)
                if text:
                    if state.first_text_at is None:
                        state.first_text_at = self._clock()
                    state.emitted_chars += len(text)
                    yield text
        finally:
            close = getattr(stream, "aclose", None)
            if close is not None:
                await close()

    async def astream(
        self,
        call_site: CallSite,
        signals: RouteSignals,
        messages: Sequence[BaseMessage],
        *,
        tools: Sequence[Any] | None = None,
        on_route: RouteListener | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream one routed call as route, token, reset, and completed events."""
        signals = self.prepare(signals, messages)
        routes: list[RouteDecision] = []
        attempts: list[AttemptRecord] = []
        failed: dict[Provider, AttemptFailure] = {}
        decision = self._first(call_site, signals)
        while True:
            bounded = self._attempt_timeouts(deadline, streaming=True)
            if bounded is None:
                raise LLMCallFailed(call_site, routes, attempts, "the turn deadline was reached")
            limits, cut = bounded
            routes.append(decision)
            await _notify(on_route, decision)
            yield RouteEvent(decision)
            state = _AttemptState(started=self._clock())
            chunks = self._stream_attempt(decision, messages, tools, limits, state)
            try:
                try:
                    async for text in chunks:
                        yield TokenEvent(
                            text=text, provider=decision.provider, attempt=decision.attempt
                        )
                finally:
                    await chunks.aclose()
                if state.aggregate is None:
                    raise EmptyResponse()
                message = message_chunk_to_message(state.aggregate)
                if not isinstance(message, AIMessage) or (
                    not message.text and not message.tool_calls
                ):
                    raise EmptyResponse()
            except (asyncio.CancelledError, GeneratorExit):
                # The client left or the server stopped: charged if output had streamed.
                self._charge(decision, state, signals, answered=False)
                raise
            except Exception as exc:  # noqa: BLE001 - every provider failure falls back
                failure = self._classify(exc, cut)
                attempts.append(self._record(decision, state, failure))
                self._charge(decision, state, signals, answered=failure.kind in ANSWERED_KINDS)
                self._settle(decision, failure)
                if state.emitted_chars:
                    yield ResetEvent(
                        attempt=decision.attempt,
                        provider=decision.provider,
                        failure=failure,
                        discarded_chars=state.emitted_chars,
                    )
                failed[decision.provider] = failure
                decision = self._next(decision, failed, signals, routes, attempts)
                continue
            attempts.append(self._record(decision, state, None))
            self._charge(decision, state, signals, answered=True)
            self._settle(decision, None)
            yield CompletedEvent(LLMResult(message=message, routes=routes, attempts=attempts))
            return
