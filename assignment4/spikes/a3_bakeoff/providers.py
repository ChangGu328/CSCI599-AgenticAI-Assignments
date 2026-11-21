"""The two candidate routes behind one interface: the Gemini API (route 3) and the Claude API (route 4).

ADR 0036 sets the routes: every route authenticates with an API key, NVIDIA NIM is excluded, the
Claude API is preferred as the primary and the Gemini API is measured as the fallback. A
ModelClient sends a provider-neutral ModelRequest and returns a ModelReply, or raises ProviderError
with a failure kind when no answer arrived. Neither client retries, and both SDK clients are built
with their own retries off, so the harness alone decides the attempts (at most 2 per case, ADR
0006) and sees every rate-limit answer. Hidden reasoning is never read: the Gemini client skips
thought parts and the Claude client skips thinking blocks.

An answer that arrived is always returned, never raised: a reply that the SDK could not read, or
whose fields are missing or of the wrong type, comes back with its problems listed, and the grader
fails that attempt with them as the reason. The Claude client reads stop_reason before any content:
a refusal, a reply cut off at max_tokens or any other stop that ends no finished turn comes back as
a Halt, which fails its attempt, and its content is not read. A rate-limit answer (HTTP 429 and,
from the Claude API, 529 overloaded) carries the provider's Retry-After and what it names as
exhausted, so that the harness can wait as asked. A Claude answer that the account cannot pay for
any further request (the spend limit reached, a billing error, a credit balance too low) is a
billing stop instead, on which the whole run stops at once (claude_billing_stop).
"""

import copy
import email.utils
import json
import math
import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import anthropic
import httpx
import httpx2
from anthropic.types import Message, ModelInfo
from anthropic.types import Usage as ClaudeUsage
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from .config import CLAUDE_API_BASE_URL, Candidate, ClaudeCandidate, ConfigError, GeminiCandidate, describe
from .keys import Redactor, Secret
from .schemas import ToolDefinition

FailureKind = Literal["rate_limited", "billing_stop", "server_error", "client_error", "timeout", "transport_error"]
HaltOutcome = Literal["refusal", "max_tokens", "unexpected_stop"]
DETAIL_LIMIT = 300
QUOTA_NAME_LIMIT = 120
# Request fields that the harness sets itself; the request_options of a Gemini candidate may not override them.
GEMINI_RESERVED_FIELDS = frozenset(
    {
        "system_instruction",
        "max_output_tokens",
        "temperature",
        "tools",
        "tool_config",
        "automatic_function_calling",
        "response_mime_type",
        "response_json_schema",
        "response_schema",
    }
)
# The HTTP statuses of the Claude API that are rate-limit answers: too many requests, and overloaded.
CLAUDE_RATE_LIMIT_STATUSES = frozenset({429, 529})
# How the Claude API says that the account cannot pay (shared/error-codes.md of the claude-api skill): a 429 whose
# error.details.error_code is enforced_spend_limit_reached, which no wait clears, and the error type billing_error,
# HTTP 402. The SDK reads them into APIStatusError.error_code, .type and .status_code.
CLAUDE_SPEND_LIMIT_CODE = "enforced_spend_limit_reached"
CLAUDE_BILLING_ERROR_TYPE = "billing_error"
CLAUDE_BILLING_STATUS = 402
# The answer that shared/api-sign-in.md of the skill quotes for an organization without credits. The skill documents
# neither its status nor its error type, so it is matched last, on the message.
CLAUDE_NO_CREDIT_MESSAGE = "Your credit balance is too low to access the Anthropic API"
# The stop reasons of a Claude reply whose content is read; every other stop fails its attempt unread.
CLAUDE_FINISHED_STOPS = frozenset({"end_turn", "tool_use"})
# The SDK adds the headers this variable names to every request, after the key's own header.
CLAUDE_HEADERS_VARIABLE = "ANTHROPIC_CUSTOM_HEADERS"
# A google.protobuf.Duration in JSON, as the retryDelay of a google.rpc.RetryInfo: "41s", "0.5s".
RETRY_DELAY = re.compile(r"([0-9]{1,9}(?:\.[0-9]{1,9})?)s")


@dataclass(frozen=True)
class ModelRequest:
    """Instructions, the case text, and either the offered tools or a response schema, in the route's own copy.

    max_output_tokens, when set, replaces the candidate's own output bound; the sustained-rate probe sets it.
    """

    system: str
    user: str
    tools: tuple[ToolDefinition, ...] = ()
    output_name: str | None = None
    output_schema: dict[str, Any] | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: str  # one JSON document as text, as the model produced it; for a malformed call, its rendering


@dataclass(frozen=True)
class Usage:
    """Token counts the provider reported, or None.

    input_tokens counts every prompt token, prompt-cache reads and writes included; output_tokens
    includes reasoning tokens; cache_write_tokens are the prompt tokens written to a prompt cache,
    which the harness never asks for and which cost more than other input (budget.Rates.cost).
    """

    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    cache_write_tokens: int = 0


NO_USAGE = Usage(None, None, None)


@dataclass(frozen=True)
class Halt:
    """A stop that fails its attempt before the reply's content is read.

    outcome is refusal, max_tokens or unexpected_stop; details are the stop_details of a refusal
    (type, category, explanation) as the provider sent them.
    """

    outcome: HaltOutcome
    reason: str
    details: dict[str, str | None] | None = None


@dataclass(frozen=True)
class ModelReply:
    """An answer that arrived. problems lists what made it malformed and halt a stop that fails it; either fails it."""

    tool_calls: tuple[ToolCall, ...]
    text: str | None
    finish_reason: str | None
    model_version: str | None
    usage: Usage
    problems: tuple[str, ...] = ()
    halt: Halt | None = None


class ProviderError(Exception):
    """A request that ended without an answer. The detail is redacted and at most DETAIL_LIMIT characters.

    For a rate-limit answer, retry_after_seconds is the wait the provider asked for, if it said, and
    quota names what the answer reported as exhausted: the quotas of a Gemini error, or the
    error_code of a Claude error such as ramp_limit_exceeded. For a billing stop, the detail starts
    with why the account cannot pay (claude_billing_stop).
    """

    def __init__(
        self,
        kind: FailureKind,
        detail: str,
        status: int | None = None,
        *,
        retry_after_seconds: float | None = None,
        quota: tuple[str, ...] = (),
    ) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind: FailureKind = kind
        self.detail = detail
        self.status = status
        self.retry_after_seconds = retry_after_seconds
        self.quota = quota


class ModelClient(Protocol):
    def send(self, request: ModelRequest) -> ModelReply: ...


ClientFactory = Callable[[Candidate, Secret, float, Redactor], ModelClient]


def kind_for_status(status: int) -> FailureKind:
    if status == 429:
        return "rate_limited"
    return "server_error" if status >= 500 else "client_error"


def is_timeout(error: BaseException) -> bool:
    """True for a timeout of the HTTP stack: google-genai lets the timeout of httpx2 (or httpx) through."""
    return isinstance(error, TimeoutError | httpx.TimeoutException | httpx2.TimeoutException)


def _detail(error: BaseException, redact: Redactor) -> str:
    """The error for a record: key values redacted and no local path (Redactor.describe), at most DETAIL_LIMIT."""
    return redact.describe(error)[:DETAIL_LIMIT]


def _kind(value: object) -> str:
    """The JSON type of a value in words, for a problem message."""
    if value is None:
        return "missing"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, int | float):
        return "a number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, dict):
        return "a JSON object"
    if isinstance(value, list | tuple):
        return "a list"
    return f"a {type(value).__name__}"


def render(value: object) -> str:
    """A value as text for the record: itself when it is text, JSON when it can be written so, else its repr."""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=True, sort_keys=True)
    except (TypeError, ValueError):
        return repr(value)


def unreadable_reply(error: BaseException, redact: Redactor) -> ModelReply:
    """An answer that the SDK or the parser could not read: no usage is known, so it is charged at the bound."""
    return ModelReply((), None, None, None, NO_USAGE, (f"the reply could not be read ({_detail(error, redact)})",))


def retry_after_from_headers(headers: object) -> float | None:
    """The wait a Retry-After (or retry-after-ms) header asks for, in seconds, or None when there is none.

    A Retry-After that is an HTTP date is read against the Date header of the same answer when it
    has one, otherwise against this machine's clock; a date in the past asks for no wait.
    """
    if not isinstance(headers, Mapping):
        return None
    fields = {str(name).lower(): str(value).strip() for name, value in headers.items()}
    for name, divisor in (("retry-after-ms", 1000.0), ("retry-after", 1.0)):
        try:
            seconds = float(fields.get(name, "")) / divisor
        except ValueError:
            continue
        if math.isfinite(seconds) and seconds >= 0:
            return seconds
    return _seconds_until(fields.get("retry-after"), fields.get("date"))


def _seconds_until(when: str | None, reference: str | None) -> float | None:
    if not when:
        return None
    try:
        moment = email.utils.parsedate_to_datetime(when)
        now = email.utils.parsedate_to_datetime(reference) if reference else datetime.now(UTC)
        seconds = (moment - now).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None
    return max(seconds, 0.0) if math.isfinite(seconds) else None


def _error_details(body: object) -> list[object]:
    """The details list of a google.rpc.Status error body, whether or not it sits under "error"."""
    if not isinstance(body, dict):
        return []
    inner = body.get("error")
    status = inner if isinstance(inner, dict) else body
    details = status.get("details")
    return details if isinstance(details, list) else []


def _of_type(item: object, type_name: str) -> dict[str, Any] | None:
    if isinstance(item, dict) and str(item.get("@type", "")).endswith(type_name):
        return item
    return None


def retry_delay_from_body(body: object) -> float | None:
    """The retryDelay of a google.rpc.RetryInfo in an error body, in seconds, or None."""
    for item in _error_details(body):
        info = _of_type(item, "google.rpc.RetryInfo")
        match = RETRY_DELAY.fullmatch(str(info.get("retryDelay", ""))) if info is not None else None
        if match is not None:
            return float(match.group(1))
    return None


def quota_names(body: object) -> tuple[str, ...]:
    """The quotas that a google.rpc.QuotaFailure in an error body names (quotaId, else quotaMetric), in order."""
    names: list[str] = []
    for item in _error_details(body):
        failure = _of_type(item, "google.rpc.QuotaFailure")
        violations = failure.get("violations") if failure is not None else None
        for violation in violations if isinstance(violations, list) else []:
            if isinstance(violation, dict):
                name = violation.get("quotaId") or violation.get("quotaMetric")
                if isinstance(name, str) and name:
                    names.append(name[:QUOTA_NAME_LIMIT])
    return tuple(dict.fromkeys(names))


def reported_tier(quota: Iterable[str]) -> str | None:
    """The key's tier when a reported quota name states it ("free" for a FreeTier quota), else None."""
    for name in quota:
        if "freetier" in name.lower().replace("_", "").replace("-", ""):
            return "free"
    return None


def check_request_options(candidate: Candidate) -> None:
    """Refuse Gemini request_options that would override a field the harness sets or that the SDK rejects.

    A Claude candidate has no request options: its configuration refuses the field.
    """
    if not isinstance(candidate, GeminiCandidate):
        return
    clashes = sorted(GEMINI_RESERVED_FIELDS & candidate.request_options.keys())
    if clashes:
        raise ConfigError(f"request_options of {candidate.id} set fields the harness controls: {', '.join(clashes)}")
    try:
        genai_types.GenerateContentConfig.model_validate(candidate.request_options)
    except ValidationError as error:
        raise ConfigError(f"request_options of {candidate.id} are not valid: {describe(error)}") from None


def _count(value: object, what: str, problems: list[str]) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    problems.append(f"{what} is {_kind(value)}, not a count")
    return None


def _text_field(value: object, what: str, problems: list[str]) -> str | None:
    if value is None or isinstance(value, str):
        return value
    problems.append(f"{what} is {_kind(value)}, not text")
    return None


def _field(item: object, name: str) -> object:
    """A field of an SDK object, or of a JSON object that the SDK left as a mapping."""
    if isinstance(item, Mapping):
        return item.get(name)
    return getattr(item, name, None)


def claude_strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """The copy of a draft schema that a Claude request carries: the SDK's own transform_schema of the full draft.

    It keeps what strict tool use and structured outputs accept (types, enums, consts, anyOf in
    place of oneOf, supported string formats such as date, minItems of 0 or 1) and sets
    additionalProperties false on every object, which keeps its required list; every other keyword
    (pattern, minLength, maxLength, minimum, maximum, maxItems, uniqueItems) moves into the
    description, which the model reads. The grader still validates against the full draft, which
    this never changes.
    """
    return anthropic.transform_schema(copy.deepcopy(schema))


def claude_sdk_client(
    key: Secret, timeout_seconds: float, *, http_client: httpx2.Client | None = None
) -> anthropic.Anthropic:
    """The anthropic client of a Claude candidate: the API key passed explicitly, the base URL pinned, no SDK retries.

    An explicit api_key is the SDK's first credential source, and with it the SDK reads no other:
    not ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN from the environment, not a profile of the ant
    CLI (ANTHROPIC_PROFILE, ANTHROPIC_CONFIG_DIR, the active profile on disk) and not the workload
    identity variables. The SDK would still take its base URL from ANTHROPIC_BASE_URL, so the base
    URL is passed explicitly, and it would add the headers of ANTHROPIC_CUSTOM_HEADERS to every
    request after the key's, where they could carry another credential or a beta header, so a set
    ANTHROPIC_CUSTOM_HEADERS refuses the client. max_retries=0 leaves every rate-limit answer to the
    harness. http_client is for tests, which put a fake transport under the SDK.
    """
    if os.environ.get(CLAUDE_HEADERS_VARIABLE, "").strip():
        raise ConfigError(
            f"{CLAUDE_HEADERS_VARIABLE} is set; the SDK would add its headers to every request, where they could "
            "carry another credential or a beta header: unset it to run the Claude candidates"
        )
    return anthropic.Anthropic(
        api_key=key.reveal(),
        base_url=CLAUDE_API_BASE_URL,
        timeout=timeout_seconds,
        max_retries=0,
        http_client=http_client,
    )


class ClaudeClient:
    """Route 4. create is the messages.create call and retrieve the models.retrieve call of a claude_sdk_client."""

    def __init__(
        self,
        create: Callable[..., object],
        candidate: ClaudeCandidate,
        redact: Redactor,
        retrieve: Callable[[str], object] | None = None,
    ) -> None:
        self._create = create
        self._retrieve = retrieve
        self._candidate = candidate
        self._redact = redact

    def arguments(self, request: ModelRequest) -> dict[str, Any]:
        """The keyword arguments of the messages.create call for one request.

        Thinking stays adaptive at the candidate's effort. A tool case offers strict tools with
        automatic tool choice (the larger current models answer a forced choice with a 400), and its
        text names the tool to call, as on every route (cases.build_request); a structured case asks
        for its schema as a json_schema format. Nothing else is sent: no sampling parameter, no cache
        control, no beta and no server-side fallback.
        """
        candidate = self._candidate
        output_config: dict[str, Any] = {"effort": candidate.effort}
        arguments: dict[str, Any] = {
            "model": candidate.model,
            "max_tokens": request.max_output_tokens or candidate.max_output_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "thinking": {"type": "adaptive"},
            "output_config": output_config,
        }
        if request.tools:
            arguments["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": tool.parameters, "strict": True}
                for tool in request.tools
            ]
            arguments["tool_choice"] = {"type": "auto"}
        if request.output_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.output_schema}
        return arguments

    def send(self, request: ModelRequest) -> ModelReply:
        arguments = self.arguments(request)
        try:
            message = self._create(**arguments)
        except anthropic.APIStatusError as error:
            raise _claude_failure(error, self._redact) from None
        except anthropic.APITimeoutError as error:
            raise ProviderError("timeout", _detail(error, self._redact)) from None
        except (ValidationError, json.JSONDecodeError) as error:  # an answer arrived that the SDK could not read
            return unreadable_reply(error, self._redact)
        except Exception as error:  # a connection failure ends this attempt, not the bake-off
            kind: FailureKind = "timeout" if is_timeout(error) else "transport_error"
            raise ProviderError(kind, _detail(error, self._redact)) from None
        try:
            return parse_claude_message(message)
        except Exception as error:  # a reply the parser cannot read fails its attempt, never the run
            return unreadable_reply(error, self._redact)

    def model_identity(self) -> dict[str, str | None]:
        """The candidate's model as the Models API describes it: the id it resolves to, its name and its release time.

        Claude model ids carry no date suffix, so a live run records created_at to show which model
        answered. The command line calls this once per Claude candidate before its cases, never in
        preregister; a failure raises ProviderError, a billing stop among them.
        """
        if self._retrieve is None:
            raise ProviderError("client_error", "this client was built without the Models API")
        try:
            info = self._retrieve(self._candidate.model)
        except anthropic.APIStatusError as error:
            raise _claude_failure(error, self._redact) from None
        except Exception as error:  # a timeout or a broken connection: the identity stays unread
            timed_out = isinstance(error, anthropic.APITimeoutError) or is_timeout(error)
            raise ProviderError("timeout" if timed_out else "transport_error", _detail(error, self._redact)) from None
        if not isinstance(info, ModelInfo):
            raise ProviderError("client_error", f"the Models API answered with {_kind(info)}, not a model")
        fields = {name: _field(info, name) for name in ("id", "display_name", "lifecycle")}
        return {
            "requested_model": self._candidate.model,
            **{name: None if value is None else render(value) for name, value in fields.items()},
            "created_at": _utc_text(_field(info, "created_at")),
        }


def _utc_text(moment: object) -> str | None:
    """A time as YYYY-MM-DDTHH:MM:SSZ when it is one (a time without a zone is read as UTC), else its rendering."""
    if moment is None:
        return None
    if not isinstance(moment, datetime):
        return render(moment)
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def claude_billing_stop(error: anthropic.APIStatusError) -> str | None:
    """Why an error answer of the Claude API says that the account cannot pay for any further request, or None.

    The documented fields come first: error.details.error_code enforced_spend_limit_reached (the 429 at
    the spend cap, which no wait clears; the SDK raises it as EnforcedSpendLimitReachedError), then the
    error type billing_error or its status, 402. Last comes the message that the skill quotes for an
    organization without credits, in the error's message or in the whole answer, compared without
    regard to letter case or spacing. The SDK warns that a message's wording can change, so a reworded
    answer of that kind is not caught here; it then fails its attempt as a client error and costs nothing.
    """
    status = error.status_code
    code: object = getattr(error, "error_code", None)
    if code == CLAUDE_SPEND_LIMIT_CODE:
        return f"the spend limit is reached (HTTP {status}, error_code {CLAUDE_SPEND_LIMIT_CODE})"
    kind: object = getattr(error, "type", None)
    if kind == CLAUDE_BILLING_ERROR_TYPE or status == CLAUDE_BILLING_STATUS:
        named = f", error type {kind}" if isinstance(kind, str) and kind else ""
        return f"billing blocks the request (HTTP {status}{named})"
    wanted = CLAUDE_NO_CREDIT_MESSAGE.casefold()
    for text in (getattr(error, "api_message", None), error.message):
        if isinstance(text, str) and wanted in " ".join(text.split()).casefold():
            return f"the credit balance is too low (HTTP {status}, the answer says so)"
    return None


def _claude_failure(error: anthropic.APIStatusError, redact: Redactor) -> ProviderError:
    """A failed answer of the Claude API.

    A billing stop comes first: whatever its status, an answer that the account cannot pay ends the
    run. Otherwise 429 and 529 (overloaded) are rate-limit answers, with their Retry-After.
    """
    status = error.status_code
    stop = claude_billing_stop(error)
    if stop is not None:
        return ProviderError("billing_stop", f"{stop}: {_detail(error, redact)}"[:DETAIL_LIMIT], status)
    if status in CLAUDE_RATE_LIMIT_STATUSES:
        code: object = error.error_code
        return ProviderError(
            "rate_limited",
            _detail(error, redact),
            status,
            retry_after_seconds=retry_after_from_headers(error.response.headers),
            quota=(code[:QUOTA_NAME_LIMIT],) if isinstance(code, str) and code else (),
        )
    return ProviderError(kind_for_status(status), _detail(error, redact), status)


def parse_claude_message(message: object) -> ModelReply:
    """Read a Claude reply, its stop_reason first.

    A refusal (with its stop_details), a stop at max_tokens and any stop that ends no finished turn
    come back as a Halt with no tool call and no text: their content is not read. Otherwise each
    tool_use block becomes a tool call and the text blocks become the text; thinking blocks are
    skipped, and any other block is a problem. The usage counts every prompt token, prompt-cache
    reads and writes included, and the reasoning tokens come from output_tokens_details.
    """
    if not isinstance(message, Message):
        return ModelReply((), None, None, None, NO_USAGE, (f"the reply is {_kind(message)}, not a message",))
    problems: list[str] = []
    usage = _claude_usage(message.usage, problems)
    model_version = _text_field(message.model, "the model name", problems)
    stop: object = message.stop_reason
    finish_reason = _text_field(stop, "the stop reason", problems)
    if stop is None:  # a reply that is not streamed always has one
        problems.append("the reply holds no stop reason")
    halt = _claude_halt(stop, message.stop_details)
    if halt is not None:
        return ModelReply((), None, finish_reason, model_version, usage, tuple(problems), halt)
    calls, texts = _claude_content(message.content, problems)
    text = "".join(texts) if texts else None
    return ModelReply(tuple(calls), text, finish_reason, model_version, usage, tuple(problems))


def _claude_halt(stop: object, details: object) -> Halt | None:
    if stop == "refusal":
        recorded = _refusal_details(details)
        category = recorded.get("category") if recorded is not None else None
        return Halt("refusal", f"the model refused (stop_reason refusal, category {category or 'none'})", recorded)
    if stop == "max_tokens":
        return Halt("max_tokens", "the reply stopped at max_tokens before it was complete; its content was not read")
    if not isinstance(stop, str) or stop not in CLAUDE_FINISHED_STOPS:
        return Halt(
            "unexpected_stop",
            f"the reply stopped with stop_reason {render(stop)}, which ends no finished turn; its content was not read",
        )
    return None


def _refusal_details(details: object) -> dict[str, str | None] | None:
    """The stop_details of a refusal as text fields, or None when the reply carried none."""
    if details is None:
        return None
    fields: dict[str, str | None] = {}
    for name in ("type", "category", "explanation"):
        value = _field(details, name)
        fields[name] = None if value is None else render(value)
    return fields


def _claude_content(content: object, problems: list[str]) -> tuple[list[ToolCall], list[str]]:
    if not isinstance(content, list):
        problems.append(f"the content is {_kind(content)}, not a list")
        return [], []
    calls: list[ToolCall] = []
    texts: list[str] = []
    for index, block in enumerate(content, start=1):
        kind = _field(block, "type")
        if kind == "tool_use":
            name = _field(block, "name")
            arguments = _field(block, "input")
            if not isinstance(name, str) or not name:
                problems.append(f"tool_use block {index} has no name")
            if not isinstance(arguments, dict):
                problems.append(f"the input of tool_use block {index} is {_kind(arguments)}, not a JSON object")
            calls.append(ToolCall("" if name is None else render(name), render(arguments)))
        elif kind == "text":
            text = _field(block, "text")
            if isinstance(text, str):
                texts.append(text)
            else:
                problems.append(f"the text of block {index} is {_kind(text)}, not text")
        elif kind not in ("thinking", "redacted_thinking"):  # hidden reasoning is never read
            problems.append(f"content block {index} has the type {render(kind)}, which this harness does not expect")
    return calls, texts


def _claude_usage(value: object, problems: list[str]) -> Usage:
    """Every prompt token (uncached, cache reads, cache writes) as input; a count that is not one leaves it unknown."""
    if value is None:
        return NO_USAGE
    if not isinstance(value, ClaudeUsage):
        problems.append(f"the usage is {_kind(value)}, not an object")
        return NO_USAGE
    before = len(problems)
    uncached = _count(value.input_tokens, "the input token count", problems)
    output = _count(value.output_tokens, "the output token count", problems)
    read = _count(value.cache_read_input_tokens, "the cache read token count", problems) or 0
    written = _count(value.cache_creation_input_tokens, "the cache write token count", problems) or 0
    details: object = value.output_tokens_details
    thinking = None if details is None else _count(_field(details, "thinking_tokens"), "the thinking count", problems)
    if len(problems) > before or uncached is None or output is None:
        return Usage(None, None, thinking)  # charged at the bound
    return Usage(uncached + read + written, output, thinking, written)


class GeminiClient:
    """Route 3. generate is the generate_content call of a google-genai client built for the Gemini API."""

    def __init__(
        self,
        generate: Callable[..., genai_types.GenerateContentResponse],
        candidate: GeminiCandidate,
        redact: Redactor,
    ) -> None:
        check_request_options(candidate)
        self._generate = generate
        self._candidate = candidate
        self._redact = redact

    def config(self, request: ModelRequest) -> genai_types.GenerateContentConfig:
        """The generation config for one request: the candidate's options and the harness's fields."""
        candidate = self._candidate
        fields: dict[str, Any] = {
            **candidate.request_options,
            "system_instruction": request.system,
            "max_output_tokens": request.max_output_tokens or candidate.max_output_tokens,
        }
        if candidate.temperature is not None:
            fields["temperature"] = candidate.temperature
        if request.tools:
            declarations = [
                {"name": tool.name, "description": tool.description, "parameters_json_schema": tool.parameters}
                for tool in request.tools
            ]
            fields["tools"] = [{"function_declarations": declarations}]
            fields["automatic_function_calling"] = {"disable": True}
        if request.output_schema is not None:
            fields["response_mime_type"] = "application/json"
            fields["response_json_schema"] = request.output_schema
        return genai_types.GenerateContentConfig.model_validate(fields)

    def send(self, request: ModelRequest) -> ModelReply:
        config = self.config(request)
        try:
            response = self._generate(model=self._candidate.model, contents=request.user, config=config)
        except genai_errors.APIError as error:
            raise _gemini_failure(error, self._redact) from None
        except (ValidationError, json.JSONDecodeError) as error:  # an answer arrived that the SDK could not read
            return unreadable_reply(error, self._redact)
        except Exception as error:  # a timeout or a connection failure ends this attempt only
            kind: FailureKind = "timeout" if is_timeout(error) else "transport_error"
            raise ProviderError(kind, _detail(error, self._redact)) from None
        try:
            return parse_generate_content(response)
        except Exception as error:  # a reply the parser cannot read fails its attempt, never the run
            return unreadable_reply(error, self._redact)


def _gemini_failure(error: genai_errors.APIError, redact: Redactor) -> ProviderError:
    status = error.code if isinstance(error.code, int) and not isinstance(error.code, bool) else None
    limited = status == 429 or error.status == "RESOURCE_EXHAUSTED"
    if limited:
        headers = getattr(error.response, "headers", None)
        wait = retry_after_from_headers(headers)
        return ProviderError(
            "rate_limited",
            _detail(error, redact),
            status,
            retry_after_seconds=wait if wait is not None else retry_delay_from_body(error.details),
            quota=quota_names(error.details),
        )
    return ProviderError(kind_for_status(status) if status is not None else "transport_error", _detail(error, redact))


def parse_generate_content(response: object) -> ModelReply:
    """Read a response that google-genai validated; a function call without a name is a problem."""
    if not isinstance(response, genai_types.GenerateContentResponse):
        message = f"the reply is {_kind(response)}, not a generate-content response"
        return ModelReply((), None, None, None, NO_USAGE, (message,))
    metadata = response.usage_metadata
    if metadata is None or metadata.prompt_token_count is None:
        usage = NO_USAGE
    else:
        usage = Usage(
            input_tokens=metadata.prompt_token_count + (metadata.tool_use_prompt_token_count or 0),
            output_tokens=(metadata.candidates_token_count or 0) + (metadata.thoughts_token_count or 0),
            reasoning_tokens=metadata.thoughts_token_count,
        )
    candidate = response.candidates[0] if response.candidates else None
    content = candidate.content if candidate is not None else None
    parts = content.parts if content is not None and content.parts is not None else []
    problems: list[str] = []
    calls: list[ToolCall] = []
    for index, call in enumerate((part.function_call for part in parts if part.function_call is not None), 1):
        if not call.name:
            problems.append(f"function call {index} has no name")
        calls.append(ToolCall(call.name or "", json.dumps(call.args or {})))
    texts = [part.text for part in parts if part.text is not None and not part.thought]
    text = "".join(texts) if texts else None
    return ModelReply(tuple(calls), text, _finish_reason(response), response.model_version, usage, tuple(problems))


def _finish_reason(response: genai_types.GenerateContentResponse) -> str | None:
    if response.candidates and response.candidates[0].finish_reason is not None:
        return str(response.candidates[0].finish_reason.value)
    feedback = response.prompt_feedback
    if feedback is not None and feedback.block_reason is not None:
        return f"PROMPT_BLOCKED_{feedback.block_reason.value}"
    return None


def build_client(candidate: Candidate, key: Secret, timeout_seconds: float, redact: Redactor) -> ModelClient:
    """A client for the candidate's route, with the SDK's own retries off and the key passed explicitly."""
    if isinstance(candidate, ClaudeCandidate):
        claude = claude_sdk_client(key, timeout_seconds)
        return ClaudeClient(claude.messages.create, candidate, redact, claude.models.retrieve)
    gemini = genai.Client(
        api_key=key.reveal(),
        vertexai=False,
        http_options=genai_types.HttpOptions(timeout=round(timeout_seconds * 1000)),
    )
    return GeminiClient(gemini.models.generate_content, candidate, redact)
