"""The provider-neutral model factory (ADR 0006 item 1, ADR 0036, ADR 0039; checks T-LLM-03 and T-EVAL-06).

The routes come from configuration (desk/model_routes.json, or the file A4_MODEL_ROUTES names): the
primary is claude-haiku-5-5 on the Claude API and the fallback gemini-3.5-flash-lite on the Gemini
API, with the request settings that spike A-3 measured. Keys are API keys only, read from the
environment or from the dotenv-format file that A4_MODEL_KEY_FILE names; a value is never logged. A key outside the
form of an API key (KEY_FORM) is listed as a configuration problem by its variable's name, and a malformed primary key
degrades the model provider on the health endpoint; the key is still used, so a call records the provider's own
answer. A routes file that cannot be read is named by its file name.

Every attempt of every call is metered and traced before the reply is used: provider, the model id
requested and the model id the reply reports, input and output tokens (thinking tokens count as
output), latency in milliseconds, list-price cost in USD, the build id and the run id, and the
redacted input and output (the trace writer redacts). A reply whose model id differs from the
route's is refused (the M1 review asked the factory to check and record the id of every reply).
A retryable failure (rate limit, server error, timeout, refused connection) is retried within the
route's attempts; then the fallback route is tried; when no route answers, ModelUnavailableError
tells the caller to park the case. A call is not made while the trace cannot be written. One call,
all its attempts and the fallback together, ends within CALL_DEADLINE_SECONDS: each attempt's
timeout is cut to what is left of it, with time kept for the fallback, so a provider that hangs
cannot hold a request past desk's request timeout. A run segment (intake, resume, a pickup) makes several
calls; segment_deadline gives the segment one end for all of them together, and each call's deadline is
cut to what is left of it.

This is the only module that imports a provider SDK (check T-LLM-03, import scan).
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol
from uuid import UUID

from servicekit.faults import FaultKind, FaultPlan
from servicekit.settings import Problems, Secret, read_env_file
from servicekit.trace import TraceUnavailableError, TraceWriter
from servicekit.trace_schema import ModelCallOutcome

ROUTES_FILE = Path(__file__).resolve().parent / "model_routes.json"
KEY_VARIABLES = {"claude_api": "ANTHROPIC_API_KEY", "gemini_api": "GEMINI_API_KEY"}
# The form of an API key: one token of 20 to 512 letters, digits, '.', '-' or '_'. The keys of both providers have it
# (a Gemini API key of the newer kind holds a '.', ADR 0166); a value outside it (a short word, a value with spaces or
# quotes left in) is reported by its variable's name.
KEY_FORM = re.compile(r"[A-Za-z0-9._-]{20,512}", re.ASCII)
KEY_FORM_TEXT = "is not in the form of an API key (one token of 20 to 512 letters, digits, '.', '-' or '_')"
MILLION = Decimal(1_000_000)
DEPENDENCY = "model_provider"
# The longest one call may take, all its attempts and the fallback together, so that one intake (one reader
# call and the rest of its segment) stays well under desk's request timeout on Cloud Run (--timeout=300 in
# deploy/cloud/commands.py, SERVICE_COST_FLAGS).
CALL_DEADLINE_SECONDS = 120.0
# Kept for the fallback route while the primary is tried, and the least time an attempt is started with.
FALLBACK_RESERVE_SECONDS = 30.0
MIN_ATTEMPT_SECONDS = 5.0
# The longest a run segment's model calls may take together, so that one segment, with every call of the agent
# wiring, ends well under desk's request timeout on Cloud Run (300 s).
SEGMENT_DEADLINE_SECONDS = 240.0
# When the current segment's model calls must have ended, on the factory's clock; carried with the request (a
# context variable, copied into the graph's worker threads), None outside a segment.
_SEGMENT_ENDS: ContextVar[float | None] = ContextVar("a4_segment_ends", default=None)


@contextmanager
def segment_deadline(
    seconds: float = SEGMENT_DEADLINE_SECONDS, clock: Callable[[], float] = time.monotonic
) -> Iterator[None]:
    """Gives the block one end for all its model calls; a nested block keeps the earlier end."""
    ends = clock() + seconds
    current = _SEGMENT_ENDS.get()
    token = _SEGMENT_ENDS.set(ends if current is None else min(current, ends))
    try:
        yield
    finally:
        _SEGMENT_ENDS.reset(token)


def segment_left(clock: Callable[[], float] = time.monotonic) -> float | None:
    """What is left of the current segment's deadline, or None outside a segment."""
    ends = _SEGMENT_ENDS.get()
    return None if ends is None else ends - clock()


ProviderName = Literal["claude_api", "gemini_api"]


@dataclass(frozen=True)
class Price:
    input_usd_per_mtok: Decimal
    output_usd_per_mtok: Decimal

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (input_tokens * self.input_usd_per_mtok + output_tokens * self.output_usd_per_mtok) / MILLION


@dataclass(frozen=True)
class Route:
    role: Literal["primary", "fallback"]
    provider: ProviderName
    model: str
    max_output_tokens: int
    timeout_seconds: float
    max_attempts: int
    price: Price
    effort: str | None = None


@dataclass(frozen=True)
class RouteConfig:
    primary: Route
    fallback: Route | None

    def routes(self) -> tuple[Route, ...]:
        return (self.primary,) if self.fallback is None else (self.primary, self.fallback)


def parse_routes(data: Mapping[str, Any]) -> RouteConfig:
    """The routes of a configuration mapping; raises ValueError naming the first problem."""

    def route(role: Literal["primary", "fallback"], item: Mapping[str, Any]) -> Route:
        provider = item.get("provider")
        if provider not in KEY_VARIABLES:
            raise ValueError(f"{role}: unknown provider")
        model = item.get("model")
        if not isinstance(model, str) or not model:
            raise ValueError(f"{role}: model is missing")
        price = item.get("price_usd_per_million_tokens") or {}
        return Route(
            role=role,
            provider=provider,
            model=model,
            max_output_tokens=_bounded_int(item, "max_output_tokens", 256, 32_768, role),
            timeout_seconds=float(_bounded_int(item, "timeout_seconds", 5, 600, role)),
            max_attempts=_bounded_int(item, "max_attempts", 1, 5, role),
            price=Price(Decimal(str(price["input"])), Decimal(str(price["output"]))),
            effort=item.get("effort"),
        )

    if "primary" not in data:
        raise ValueError("no primary route")
    fallback = data.get("fallback")
    return RouteConfig(route("primary", data["primary"]), route("fallback", fallback) if fallback else None)


def _bounded_int(item: Mapping[str, Any], name: str, low: int, high: int, role: str) -> int:
    value = item.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(f"{role}: {name} must be an integer from {low} to {high}")
    return value


def routes_path(env: Mapping[str, str]) -> Path:
    """The routes file: the one A4_MODEL_ROUTES names, else desk/model_routes.json."""
    return Path(env.get("A4_MODEL_ROUTES") or ROUTES_FILE)


def load_routes(env: Mapping[str, str], problems: Problems) -> RouteConfig | None:
    """The routes, or None with a problem that names the file (its name only, never its path or content)."""
    path = routes_path(env)
    try:
        return parse_routes(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as error:
        problems.add(f"the model routes cannot be read from {path.name}: {type(error).__name__}")
        return None


def malformed_keys(keys: Mapping[str, Secret]) -> frozenset[str]:
    """The providers whose key is outside KEY_FORM."""
    return frozenset(provider for provider, secret in keys.items() if not KEY_FORM.fullmatch(secret.reveal()))


def load_keys(env: Mapping[str, str], problems: Problems) -> dict[str, Secret]:
    """The API keys by provider, from A4_MODEL_KEY_FILE when it is set, else from the environment. A key outside
    KEY_FORM is kept and listed as a problem that names its variable, never its value."""
    wanted = set(KEY_VARIABLES.values())
    key_file = env.get("A4_MODEL_KEY_FILE", "")
    found = read_env_file(Path(key_file), wanted, problems) if key_file else {}
    keys: dict[str, Secret] = {}
    for provider, variable in KEY_VARIABLES.items():
        secret = found.get(variable) or (Secret(env[variable]) if env.get(variable) else None)
        if secret is not None:
            keys[provider] = secret
    for provider in sorted(malformed_keys(keys)):
        problems.add(f"{KEY_VARIABLES[provider]} {KEY_FORM_TEXT}")
    return keys


@dataclass(frozen=True)
class ToolOffer:
    name: str
    description: str
    parameters: Mapping[str, Any]


@dataclass(frozen=True)
class ModelRequest:
    """One model call. The system and user texts are built by code (the user text by the prompt builder)."""

    system: str
    user: str
    node: str
    tools: tuple[ToolOffer, ...] = ()
    output_schema: Mapping[str, Any] | None = None
    step_index: int | None = None

    def for_trace(self) -> dict[str, Any]:
        return {
            "system": self.system,
            "user": self.user,
            "tools": [tool.name for tool in self.tools],
            "output_schema": dict(self.output_schema) if self.output_schema is not None else None,
        }


@dataclass(frozen=True)
class ToolCallRequest:
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class ProviderReply:
    model_reported: str | None
    text: str | None
    tool_calls: tuple[ToolCallRequest, ...]
    input_tokens: int
    output_tokens: int
    stop: str | None


class ProviderFailureError(Exception):
    """A failed attempt; a reply that arrived but cannot be used carries its billed tokens and model id."""

    def __init__(
        self,
        outcome: ModelCallOutcome,
        detail: str,
        *,
        retryable: bool,
        input_tokens: int = 0,
        output_tokens: int = 0,
        model_reported: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.outcome = outcome
        self.detail = detail
        self.retryable = retryable
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.model_reported = model_reported


class ProviderAdapter(Protocol):
    provider: str

    def send(self, route: Route, request: ModelRequest) -> ProviderReply: ...


def _billed(
    outcome: ModelCallOutcome, detail: str, input_tokens: int, output_tokens: int, model_reported: str | None
) -> ProviderFailureError:
    """A reply that arrived and was billed but cannot be used; its tokens are metered (check T-EVAL-06)."""
    return ProviderFailureError(
        outcome,
        detail,
        retryable=False,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        model_reported=model_reported,
    )


def _status_failure(status: int, detail: str) -> ProviderFailureError:
    if status == 429:
        return ProviderFailureError(ModelCallOutcome.RATE_LIMITED, detail, retryable=True)
    if status >= 500:
        return ProviderFailureError(ModelCallOutcome.SERVER_ERROR, detail, retryable=True)
    return ProviderFailureError(ModelCallOutcome.CONFIGURATION, detail, retryable=False)


def claude_strict_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The copy of a schema that a Claude request carries: the SDK's own transform_schema.

    Claude's strict tool use and structured output need additionalProperties false on every object and
    accept a subset of keywords; transform_schema keeps types, enums, consts, anyOf (in place of oneOf),
    supported string formats and the required lists, sets additionalProperties false on every object, and
    moves every other keyword (pattern, lengths, bounds) into the description, which the model reads. The
    caller still validates the reply against its own full types; this copy never replaces that check.
    """
    import anthropic

    transformed: dict[str, Any] = anthropic.transform_schema(copy.deepcopy(dict(schema)))
    return transformed


class ClaudeAdapter:
    """Route 4, the Claude API, with the settings of ADR 0039 item 2."""

    provider = "claude_api"

    def __init__(self, key: Secret) -> None:
        self._key = key
        self._client: Any = None

    def _sdk(self, route: Route) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(api_key=self._key.reveal(), max_retries=0, timeout=route.timeout_seconds)
        return self._client

    def arguments(self, route: Route, request: ModelRequest) -> dict[str, Any]:
        output_config: dict[str, Any] = {"effort": route.effort} if route.effort else {}
        arguments: dict[str, Any] = {
            "model": route.model,
            "max_tokens": route.max_output_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "thinking": {"type": "adaptive"},
        }
        if request.tools:
            arguments["tools"] = [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": claude_strict_schema(t.parameters),
                    "strict": True,
                }
                for t in request.tools
            ]
            arguments["tool_choice"] = {"type": "auto"}
        if request.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": claude_strict_schema(request.output_schema)}
        if output_config:
            arguments["output_config"] = output_config
        return arguments

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        import anthropic

        try:
            message = self._sdk(route).messages.create(**self.arguments(route, request), timeout=route.timeout_seconds)
        except anthropic.APIStatusError as error:
            raise _status_failure(error.status_code, f"HTTP {error.status_code}") from None
        except anthropic.APITimeoutError:
            raise ProviderFailureError(ModelCallOutcome.TIMEOUT, "timeout", retryable=True) from None
        except anthropic.APIConnectionError:
            raise ProviderFailureError(ModelCallOutcome.UNREACHABLE, "connection failed", retryable=True) from None
        texts: list[str] = []
        calls: list[ToolCallRequest] = []
        for block in message.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCallRequest(block.name, dict(block.input)))
        usage = message.usage
        reply = ProviderReply(
            model_reported=message.model,
            text="".join(texts) or None,
            tool_calls=tuple(calls),
            input_tokens=int(usage.input_tokens or 0)
            + int(getattr(usage, "cache_read_input_tokens", 0) or 0)
            + int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            output_tokens=int(usage.output_tokens or 0),
            stop=message.stop_reason,
        )
        if message.stop_reason == "refusal":
            raise _billed(
                ModelCallOutcome.REFUSED,
                "the model refused",
                reply.input_tokens,
                reply.output_tokens,
                reply.model_reported,
            )
        if message.stop_reason == "max_tokens":
            raise _billed(
                ModelCallOutcome.CUT_AT_BOUND,
                "cut at max_tokens",
                reply.input_tokens,
                reply.output_tokens,
                reply.model_reported,
            )
        return reply


class GeminiAdapter:
    """Route 3, the Gemini API, one request per call (no automatic function calling or continuation)."""

    provider = "gemini_api"

    def __init__(self, key: Secret) -> None:
        self._key = key
        self._client: Any = None

    def _sdk(self, route: Route) -> Any:
        if self._client is None:
            from google import genai
            from google.genai import types

            options = types.HttpOptions(timeout=int(route.timeout_seconds * 1000))
            self._client = genai.Client(api_key=self._key.reveal(), http_options=options)
        return self._client

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        from google.genai import errors, types

        fields: dict[str, Any] = {
            "system_instruction": request.system,
            "max_output_tokens": route.max_output_tokens,
            "automatic_function_calling": {"disable": True},
        }
        if request.tools:
            declarations = [
                {"name": t.name, "description": t.description, "parameters_json_schema": dict(t.parameters)}
                for t in request.tools
            ]
            fields["tools"] = [{"function_declarations": declarations}]
        if request.output_schema is not None:
            fields["response_mime_type"] = "application/json"
            fields["response_json_schema"] = dict(request.output_schema)
        # This attempt's own timeout, which the factory cuts to what is left of the call's deadline.
        fields["http_options"] = {"timeout": int(route.timeout_seconds * 1000)}
        try:
            response = self._sdk(route).models.generate_content(
                model=route.model, contents=request.user, config=types.GenerateContentConfig.model_validate(fields)
            )
        except errors.APIError as error:
            raise _status_failure(int(error.code or 0), f"HTTP {error.code}") from None
        except Exception as error:  # the SDK's transport errors (timeouts, refused connections)
            timed_out = "timeout" in type(error).__name__.lower()
            outcome = ModelCallOutcome.TIMEOUT if timed_out else ModelCallOutcome.UNREACHABLE
            raise ProviderFailureError(outcome, type(error).__name__, retryable=True) from None
        usage = response.usage_metadata
        model_reported = (response.model_version or "").removeprefix("models/") or None
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
            getattr(usage, "thoughts_token_count", 0) or 0
        )
        feedback = getattr(response, "prompt_feedback", None)
        if feedback is not None and getattr(feedback, "block_reason", None):
            raise _billed(
                ModelCallOutcome.REFUSED, "the prompt was blocked", input_tokens, output_tokens, model_reported
            )
        candidates = response.candidates or []
        finish = str(getattr(candidates[0], "finish_reason", "") or "") if candidates else ""
        finish = finish.rsplit(".", 1)[-1]
        if finish == "MAX_TOKENS":
            raise _billed(
                ModelCallOutcome.CUT_AT_BOUND, "cut at the output bound", input_tokens, output_tokens, model_reported
            )
        if finish in GEMINI_REFUSALS:
            raise _billed(
                ModelCallOutcome.REFUSED, f"finished with {finish}", input_tokens, output_tokens, model_reported
            )
        calls = tuple(
            ToolCallRequest(call.name or "", dict(call.args or {})) for call in (response.function_calls or [])
        )
        return ProviderReply(
            model_reported=model_reported,
            text=response.text if not calls else None,
            tool_calls=calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            stop=finish or None,
        )


# Gemini finish reasons that end a reply without a usable answer.
GEMINI_REFUSALS = frozenset(
    {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "MALFORMED_FUNCTION_CALL"}
)


ADAPTER_CLASSES: dict[str, Callable[[Secret], ProviderAdapter]] = {
    "claude_api": ClaudeAdapter,
    "gemini_api": GeminiAdapter,
}


@dataclass(frozen=True)
class ModelReply:
    route: str
    provider: str
    model: str
    text: str | None
    tool_calls: tuple[ToolCallRequest, ...]
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd: Decimal
    attempts: int
    # The reply's JSON object when the request named an output schema and the text parses as one; the
    # caller validates it against its own closed types before using any value of it.
    structured: dict[str, Any] | None = None
    # The id of the trace's model_call record of the answered attempt, which a stored plan version cites.
    call_event_id: UUID | None = None


def structured_reply(text: str | None) -> dict[str, Any] | None:
    """The JSON object of a structured-output reply, or None when the text is not one."""
    if not text:
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


class ModelUnavailableError(Exception):
    """No route answered; the caller parks the case with the reason dependency_unavailable."""


@dataclass
class RouteHealth:
    """The outcome of the latest attempt per route, for the health endpoint (process memory only)."""

    last: dict[str, str] = field(default_factory=dict)


class ModelFactory:
    def __init__(
        self,
        routes: RouteConfig,
        adapters: Mapping[str, ProviderAdapter],
        trace: TraceWriter,
        faults: FaultPlan | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        deadline_seconds: float = CALL_DEADLINE_SECONDS,
        malformed: frozenset[str] = frozenset(),
    ) -> None:
        self.routes = routes
        # The providers whose key is outside KEY_FORM (load_keys); the health endpoint names a malformed primary key.
        self.malformed = malformed
        self._adapters = dict(adapters)
        self._trace = trace
        self._faults = faults or FaultPlan()
        self._clock = clock
        self._sleep = sleep
        self._deadline = deadline_seconds
        self.health = RouteHealth()

    @classmethod
    def from_env(
        cls, env: Mapping[str, str], trace: TraceWriter, faults: FaultPlan, problems: Problems
    ) -> ModelFactory | None:
        routes = load_routes(env, problems)
        if routes is None:
            return None
        keys = load_keys(env, problems)
        adapters: dict[str, ProviderAdapter] = {}
        for route in routes.routes():
            key = keys.get(route.provider)
            if key is None:
                problems.add(f"no API key for the {route.role} route ({KEY_VARIABLES[route.provider]})")
            else:
                adapters[route.provider] = ADAPTER_CLASSES[route.provider](key)
        return cls(routes, adapters, trace, faults, malformed=malformed_keys(keys))

    def evidence_origin(self, env: Mapping[str, str], *, custom_services: bool = False) -> dict[str, Any]:
        """Configuration evidence for the harness, not a provider receipt. Never return URLs or auth values."""
        routes = {r.role: {"provider": r.provider, "model": r.model} for r in self.routes.routes()}
        stock = {"claude_api": ClaudeAdapter, "gemini_api": GeminiAdapter}
        overrides = ("ANTHROPIC_BASE_URL", "ANTHROPIC_PROFILE", "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL")
        vertex = (env.get("GOOGLE_GENAI_USE_VERTEXAI") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "")).lower()
        if not self.has_key(self.routes.primary.provider):
            mode = "primary_unconfigured"
        elif (
            custom_services
            or type(self) is not ModelFactory
            or any(type(adapter) is not stock.get(name) for name, adapter in self._adapters.items())
        ):
            mode = "injected_services_or_adapter"
        elif self._faults.as_dict():
            mode = "fault_injection"
        elif vertex in ("1", "true") or any(env.get(name) or os.environ.get(name) for name in overrides):
            mode = "nondefault_provider_endpoint"
        else:
            mode = "default_provider_sdk"
        return {"mode": mode, "routes": routes}

    def has_key(self, provider: str) -> bool:
        return provider in self._adapters

    def call(self, request: ModelRequest, *, case_id: UUID | None = None, run_id: str | None = None) -> ModelReply:
        if not self._trace.available:
            raise TraceUnavailableError("no model call is made while the trace cannot be written")
        attempts = 0
        call_started = self._clock()
        deadline = self._deadline
        left_in_segment = segment_left(self._clock)
        if left_in_segment is not None:
            deadline = min(deadline, left_in_segment)
        routes = self.routes.routes()
        for index, route in enumerate(routes):
            later = any(self._adapters.get(other.provider) is not None for other in routes[index + 1 :])
            reserve = FALLBACK_RESERVE_SECONDS if later else 0.0
            adapter = self._adapters.get(route.provider)
            if adapter is None:
                self._record(
                    route,
                    request,
                    case_id,
                    run_id,
                    1,
                    ModelCallOutcome.CONFIGURATION,
                    None,
                    0,
                    0,
                    0,
                    None,
                    "no API key for this route",
                )
                continue
            for attempt in range(1, route.max_attempts + 1):
                left = deadline - (self._clock() - call_started)
                budget = min(route.timeout_seconds, left - reserve)
                if budget < MIN_ATTEMPT_SECONDS:
                    break  # the rest of the call's deadline belongs to the fallback, or is spent
                attempts += 1
                # Written before the request leaves: an attempt cut off with the process keeps this record.
                self._trace.write(
                    "model_call_started",
                    case_id=str(case_id) if case_id is not None else None,
                    run_id=run_id,
                    node=request.node,
                    step_index=request.step_index,
                    provider=route.provider,
                    route=route.role,
                    model_requested=route.model,
                    attempt=attempt,
                    timeout_seconds=budget,
                )
                started = self._clock()
                try:
                    reply = self._send(adapter, dataclasses.replace(route, timeout_seconds=budget), request)
                except ProviderFailureError as failure:
                    latency = self._elapsed_ms(started)
                    self._record(
                        route,
                        request,
                        case_id,
                        run_id,
                        attempt,
                        failure.outcome,
                        failure.model_reported,
                        failure.input_tokens,
                        failure.output_tokens,
                        latency,
                        None,
                        failure.detail,
                    )
                    if not failure.retryable:
                        break
                    if attempt < route.max_attempts:
                        left = deadline - (self._clock() - call_started)
                        self._sleep(max(0.0, min(2.0**attempt, 8.0, left - reserve - MIN_ATTEMPT_SECONDS)))
                    continue
                latency = self._elapsed_ms(started)
                if reply.model_reported != route.model:
                    self._record(
                        route,
                        request,
                        case_id,
                        run_id,
                        attempt,
                        ModelCallOutcome.MODEL_ID_MISMATCH,
                        reply.model_reported,
                        reply.input_tokens,
                        reply.output_tokens,
                        latency,
                        _output(reply),
                        "the reply names another model",
                    )
                    break
                cost, call_event_id = self._record(
                    route,
                    request,
                    case_id,
                    run_id,
                    attempt,
                    ModelCallOutcome.OK,
                    reply.model_reported,
                    reply.input_tokens,
                    reply.output_tokens,
                    latency,
                    _output(reply),
                    None,
                )
                return ModelReply(
                    route=route.role,
                    provider=route.provider,
                    model=route.model,
                    text=reply.text,
                    tool_calls=reply.tool_calls,
                    input_tokens=reply.input_tokens,
                    output_tokens=reply.output_tokens,
                    latency_ms=latency,
                    cost_usd=cost,
                    attempts=attempts,
                    structured=structured_reply(reply.text) if request.output_schema is not None else None,
                    call_event_id=call_event_id,
                )
        raise ModelUnavailableError("no model route answered")

    def _send(self, adapter: ProviderAdapter, route: Route, request: ModelRequest) -> ProviderReply:
        fault = self._faults.for_dependency(DEPENDENCY)
        if fault is FaultKind.HTTP_429:
            raise ProviderFailureError(ModelCallOutcome.RATE_LIMITED, "HTTP 429 (fault plan)", retryable=True)
        if fault is FaultKind.HTTP_5XX:
            raise ProviderFailureError(ModelCallOutcome.SERVER_ERROR, "HTTP 503 (fault plan)", retryable=True)
        if fault is FaultKind.REFUSE:
            raise ProviderFailureError(ModelCallOutcome.UNREACHABLE, "refused (fault plan)", retryable=True)
        if fault is FaultKind.HANG:
            raise ProviderFailureError(ModelCallOutcome.TIMEOUT, "timeout (fault plan)", retryable=True)
        return adapter.send(route, request)

    def _elapsed_ms(self, started: float) -> int:
        return max(0, round((self._clock() - started) * 1000))

    def _record(
        self,
        route: Route,
        request: ModelRequest,
        case_id: UUID | None,
        run_id: str | None,
        attempt: int,
        outcome: ModelCallOutcome,
        model_reported: str | None,
        input_tokens: int,
        output_tokens: int,
        latency_ms: int,
        output: Any,
        detail: str | None,
    ) -> tuple[Decimal, UUID]:
        cost = route.price.cost(input_tokens, output_tokens)
        self.health.last[route.role] = outcome.value
        event = self._trace.write(
            "model_call",
            case_id=str(case_id) if case_id is not None else None,
            run_id=run_id,
            node=request.node,
            step_index=request.step_index,
            provider=route.provider,
            route=route.role,
            model_requested=route.model,
            model_reported=model_reported,
            attempt=attempt,
            outcome=outcome.value,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            cost_usd=str(cost),
            input=request.for_trace(),
            output=output,
            detail=detail,
        )
        return cost, event.event_id


def _output(reply: ProviderReply) -> dict[str, Any]:
    return {
        "text": reply.text,
        "tool_calls": [{"name": call.name, "arguments": dict(call.arguments)} for call in reply.tool_calls],
        "stop": reply.stop,
    }
