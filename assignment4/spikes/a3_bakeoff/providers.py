"""The two candidate routes behind one interface: the Gemini API (route 3) and the Claude API (route 4).

ADR 0036 sets the routes: every route authenticates with an API key, NVIDIA NIM is excluded, the
Claude API is preferred as the primary and the Gemini API is measured as the fallback. A
ModelClient sends a provider-neutral ModelRequest and returns a ModelReply, or raises ProviderError
with a failure kind when no answer arrived. Neither client retries, and both SDK clients are built
with their own retries off, so the harness alone decides the attempts (at most 2 per case, ADR
0006) and sees every rate-limit answer. Hidden reasoning is never read: the Gemini client skips
thought parts and the Claude client skips thinking blocks.

Each client holds its SDK client object for its whole candidate run (from_sdk), the case phase and the
sustained-rate measurement's worker threads alike, and close() closes it; the command line closes it when
the candidate is done. Holding only a bound method of an SDK resource is not enough: google-genai 3.3.0
closes the HTTP client that its resources share when the Client object itself is collected
(Client.__del__), which the live run of 2026-11-21 met as "Cannot send a request, as the client has been
closed." on every Gemini request.

An answer that arrived is always returned, never raised: a reply that the SDK could not read, or
whose fields are missing or of the wrong type, comes back with its problems listed, and the grader
fails that attempt with them as the reason. Both clients read the reason a reply stopped before any
content, and read the content only of a reply that finished its turn: a Claude stop_reason end_turn
or tool_use, a Gemini finish reason STOP. Every other stop comes back as a Halt, which fails its
attempt, and its content is not read: a Claude refusal as refusal, a reply cut at the output bound
(Claude max_tokens, Gemini MAX_TOKENS or CONTINUATION) as max_tokens, and any other stop (a Gemini
safety stop or blocked prompt among them) as unexpected_stop. A rate-limit answer (HTTP 429, from the
Claude API also 529 overloaded and from the Gemini API also 503 UNAVAILABLE, the model overloaded)
carries the provider's Retry-After and what it names as exhausted, so that the harness can wait as
asked. A Claude answer that the account cannot pay for any further request (the spend limit reached,
a billing error, a credit balance too low) is a billing stop instead, on which the whole run stops at
once (claude_billing_stop). An answer that refuses the key, its permission or the model rather than
the request's content, or that redirects the request elsewhere, is an access error (access_error,
is_access_refusal): it is no measurement of the model, and the harness ends the candidate's phase at once
without charging it. The Gemini client never follows a redirect, so that its key, which google-genai sends
in the x-goog-api-key header, never leaves the Gemini API's host (httpx2 drops only Authorization on a
redirect to another host; the Claude client sends its key in Authorization).

How an exception that a client's SDK call raises is classified (both SDKs' exception hierarchies):

- a provider API error, an HTTP answer with an error status: anthropic.APIStatusError, and
  google.genai.errors.APIError (ClientError, ServerError); its kind follows its status;
- a transport or timeout error of the SDK's HTTP stack (timeout, transport_error): httpx.RequestError and
  httpx2.RequestError (TransportError with TimeoutException, NetworkError, ProtocolError, ProxyError and
  UnsupportedProtocol, DecodingError, TooManyRedirects), the built-in TimeoutError and ConnectionError,
  and anthropic.APIConnectionError (APITimeoutError included) whose cause is one of those or which has no
  cause; the anthropic SDK raises APIConnectionError for any exception that escapes httpx2's send;
- an answer that arrived but could not be read (a malformed reply, never raised, charged at its bound):
  any other exception raised after an HTTP answer arrived for the call, which a response hook on the
  SDK's httpx2 client notes (AnswerLog) on both routes. The SDKs parse a body after its answer arrived,
  outside what they wrap: a body that is not UTF-8 (UnicodeDecodeError), JSON nested too deep
  (RecursionError) or an integer too long (ValueError) escape raw, as do pydantic's ValidationError,
  json.JSONDecodeError, google.genai.errors.UnknownApiResponseError and
  anthropic.APIResponseValidationError. A client built without an AnswerLog (test doubles of the SDK
  calls) counts only those four as answers that could not be read. An error answer (a status other than
  2xx) is classified by its status even when its body could not be read: google-genai 3.3.0 catches only
  json.JSONDecodeError around the body of an error answer, so a body that is not UTF-8 escapes raw, and the
  Gemini client then reads the status of the answer that the AnswerLog noted last (gemini_error_answer);
- anything else is a local error (local_error): the client failed before any answer arrived, so the
  provider measured nothing and billed nothing. A closed client (httpx2 raises RuntimeError, which the
  anthropic SDK wraps in APIConnectionError), a TypeError or ValueError while the SDK builds the request
  and an OSError such as a missing file are local errors. The harness never charges one, and it ends
  the candidate's phase at once.
"""

import copy
import email.utils
import json
import math
import os
import re
import threading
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
from google.genai import client as genai_client
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from .config import (
    CLAUDE_API_BASE_URL,
    GEMINI_API_BASE_URL,
    GEMINI_API_VERSION,
    Candidate,
    ClaudeCandidate,
    ConfigError,
    GeminiCandidate,
    describe,
)
from .keys import Redactor, Secret
from .schemas import ToolDefinition

FailureKind = Literal[
    "rate_limited",
    "billing_stop",
    "access_error",
    "server_error",
    "client_error",
    "timeout",
    "transport_error",
    "local_error",
]
HaltOutcome = Literal["refusal", "max_tokens", "unexpected_stop"]
DETAIL_LIMIT = 300
QUOTA_NAME_LIMIT = 120
# Fields of google-genai 3.3.0's GenerateContentConfig that the request_options of a Gemini candidate may not set:
# those the harness sets itself (the instructions, the output bound, the temperature, the tools, the response
# schema, automatic function calling and automatic continuation); those that would undo a pin of gemini_sdk_client or
# change what a call returns (http_options can carry another base URL, headers or retry options;
# should_return_http_response); those that would break the worst-case bound or the price basis (candidate_count
# above 1, service_tier, cached_content, response_modalities, speech_config and image_config); those that could let
# another model answer (routing_config, model_selection_config); continuation_token, which resumes another reply;
# and generation_output_config, which writes the output elsewhere.
GEMINI_RESERVED_FIELDS = frozenset(
    {
        "system_instruction",
        "max_output_tokens",
        "temperature",
        "tools",
        "tool_config",
        "automatic_function_calling",
        "automatic_continuation",
        "response_mime_type",
        "response_json_schema",
        "response_schema",
        "http_options",
        "should_return_http_response",
        "candidate_count",
        "service_tier",
        "cached_content",
        "response_modalities",
        "speech_config",
        "image_config",
        "routing_config",
        "model_selection_config",
        "continuation_token",
        "generation_output_config",
    }
)
# HTTP statuses that refuse the key, its permission or the model on either API, never the request's content.
ACCESS_HTTP_STATUSES = frozenset({401, 403, 404})
# A redirect (3xx), which neither API is documented to send: the request did not reach the model. The Gemini client
# never follows one (gemini_sdk_client), so it comes back as an error answer of the SDK.
REDIRECT_STATUSES = range(300, 400)
# The google.rpc statuses of a Gemini error that do the same (the Gemini API troubleshooting page): UNAUTHENTICATED,
# PERMISSION_DENIED, NOT_FOUND (no such model), and FAILED_PRECONDITION, the 400 that the API answers when its free
# tier is not available in the caller's country and billing is off.
GEMINI_ACCESS_STATUSES = frozenset({"UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND", "FAILED_PRECONDITION"})
# A Gemini 400 INVALID_ARGUMENT whose google.rpc.ErrorInfo reason starts so names the API key (API_KEY_INVALID).
GEMINI_KEY_REASON_PREFIX = "API_KEY_"
# The HTTP statuses and google.rpc statuses of a Gemini error that are rate-limit answers: too many requests
# (RESOURCE_EXHAUSTED), and the model overloaded (503 UNAVAILABLE), which the Claude API answers as 529.
GEMINI_RATE_LIMIT_STATUSES = frozenset({429, 503})
GEMINI_RATE_LIMIT_CODES = frozenset({"RESOURCE_EXHAUSTED", "UNAVAILABLE"})
# The finish reason of a Gemini reply whose content is read, and those of a reply cut at the output bound.
GEMINI_FINISHED = "STOP"
GEMINI_CUT_AT_BOUND = frozenset({"MAX_TOKENS", "CONTINUATION"})
# Errors of the HTTP stack under both SDKs: the request could not be sent whole, or its answer did not arrive whole.
HTTP_STACK_ERRORS: tuple[type[BaseException], ...] = (httpx.RequestError, httpx2.RequestError, ConnectionError)
# What the SDKs raise for an answer that arrived but could not be read, by their own types; the AnswerLog of a client
# also catches what escapes raw after an answer arrived (answer_arrived).
UNREADABLE_ANSWER_ERRORS: tuple[type[BaseException], ...] = (
    ValidationError,
    json.JSONDecodeError,
    genai_errors.UnknownApiResponseError,
    anthropic.APIResponseValidationError,
)
# google-genai 3.3.0 reads this variable to choose the HTTP library of its clients: httpx2 (the default) or httpx.
GEMINI_HTTP_CLIENT_VARIABLE = "GOOGLE_GENAI_HTTP_CLIENT"
GEMINI_HTTP_CLIENT_ALLOWED = frozenset({"", "auto", "httpx2"})
# The proxy variables that httpx2 reads (urllib's getproxies, schemes http, https and all), in any letter case.
PROXY_VARIABLES = ("http_proxy", "https_proxy", "all_proxy")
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


class RefusedEnvironmentError(ConfigError):
    """An environment variable that would change what the route's requests do and that no pinned setting can
    neutralize: ANTHROPIC_CUSTOM_HEADERS on the Claude route, a GOOGLE_GENAI_HTTP_CLIENT other than httpx2 or a proxy
    variable on the Gemini route. It is raised before any SDK client exists, so nothing was sent; the command line
    refuses the candidate before its marker, so that it can run into the same directory once the variable is unset.
    """


class ProviderError(Exception):
    """A request that ended without an answer. The detail is redacted and at most DETAIL_LIMIT characters.

    For a rate-limit answer, retry_after_seconds is the wait the provider asked for, if it said, and
    quota names what the answer reported as exhausted: the quotas of a Gemini error, or the
    error_code of a Claude error such as ramp_limit_exceeded. For a billing stop, the detail starts
    with why the account cannot pay (claude_billing_stop). An access_error is an answer that refused the
    key, its permission or the model (is_access_refusal), and a local_error a failure of the client
    before any answer arrived (the module docstring defines it); neither is a measurement of the model.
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


def close_client(client: object) -> None:
    """Close a client that has a close method (both route clients; test doubles may have none), best effort."""
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # a client that cannot be closed changes nothing that the run records
            return


def kind_for_status(status: int) -> FailureKind:
    if status == 429:
        return "rate_limited"
    return "server_error" if status >= 500 else "client_error"


def is_timeout(error: BaseException) -> bool:
    """True for a timeout of the HTTP stack: google-genai lets the timeout of httpx2 (or httpx) through."""
    return isinstance(error, TimeoutError | httpx.TimeoutException | httpx2.TimeoutException)


def is_transport_error(error: BaseException) -> bool:
    """True for an error of the HTTP stack that is not a timeout (HTTP_STACK_ERRORS)."""
    return isinstance(error, HTTP_STACK_ERRORS) and not is_timeout(error)


def _detail(error: BaseException, redact: Redactor) -> str:
    """The error for a record: key values redacted and no local path (Redactor.describe), at most DETAIL_LIMIT."""
    return redact.describe(error)[:DETAIL_LIMIT]


def failure_without_answer(error: BaseException, redact: Redactor) -> ProviderError:
    """An exception that is neither an API error nor an unreadable answer: a timeout or a transport error of the
    HTTP stack, else a local error (the module docstring defines the three)."""
    if is_timeout(error):
        return ProviderError("timeout", _detail(error, redact))
    if is_transport_error(error):
        return ProviderError("transport_error", _detail(error, redact))
    return ProviderError("local_error", _detail(error, redact))


def _claude_connection_failure(error: anthropic.APIConnectionError, redact: Redactor) -> ProviderError:
    """An APIConnectionError of the anthropic SDK, which wraps whatever escaped httpx2's send.

    APITimeoutError is a timeout. A cause that is a timeout or a transport error of the HTTP stack, or no
    cause at all, makes a transport error, recorded as before with the SDK's own message. Any other cause,
    such as the RuntimeError of a client that is closed already, was raised before any request left: a
    local error, recorded with the cause's own text.
    """
    if isinstance(error, anthropic.APITimeoutError):
        return ProviderError("timeout", _detail(error, redact))
    cause = error.__cause__
    if cause is None or is_transport_error(cause):
        return ProviderError("transport_error", _detail(error, redact))
    if is_timeout(cause):
        return ProviderError("timeout", _detail(error, redact))
    return ProviderError("local_error", _detail(cause, redact))


class AnswerLog:
    """Counts, per thread, the HTTP answers that reached an SDK client, and keeps the last one: a response hook of its
    httpx2 client.

    A call of either route that fails with an exception that is neither an API error nor an error of the HTTP
    stack is a local error only when no answer arrived during the call; an exception raised after an answer
    arrived is an answer that could not be read, which may have been billed, unless that answer was an error
    answer, which the Gemini client classifies by its status (gemini_error_answer). The hook only counts and keeps
    a reference, so nothing that is sent changes. Each worker of the sustained-rate measurement sends from a thread
    of its own, so the count and the last answer are kept per thread.
    """

    def __init__(self) -> None:
        self._local = threading.local()

    def note(self, response: object) -> None:
        """The response hook: one more answer arrived in this thread, and it is the last one."""
        self._local.count = self.count() + 1
        self._local.last = response

    def count(self) -> int:
        """How many answers have arrived in this thread so far."""
        count: int = getattr(self._local, "count", 0)
        return count

    def last(self) -> object | None:
        """The last answer that arrived in this thread, None before the first."""
        return getattr(self._local, "last", None)


def install_answer_log(http_client: httpx2.Client, answers: AnswerLog) -> None:
    """Add answers.note to the response hooks of an httpx2 client, after any it has; its request hooks stay."""
    hooks = http_client.event_hooks
    http_client.event_hooks = {
        "request": list(hooks.get("request", [])),
        "response": [*hooks.get("response", []), answers.note],
    }


def _seen(answers: AnswerLog | None) -> int:
    """The answers that arrived in this thread so far, 0 without an AnswerLog."""
    return 0 if answers is None else answers.count()


def answer_arrived(error: BaseException, answers: AnswerLog | None, before: int) -> bool:
    """Whether an exception that is not an API error stands for an answer that arrived but could not be read.

    A timeout or a transport error of the HTTP stack never does: it stays a failure without an answer, charged
    at its bound. Anything else does when an answer arrived during the call: with an AnswerLog, when its count
    grew since before; without one (test doubles of the SDK calls), when it is one of the SDKs' own reading
    errors (UNREADABLE_ANSWER_ERRORS).
    """
    if is_timeout(error) or is_transport_error(error):
        return False
    if answers is not None:
        return answers.count() > before
    return isinstance(error, UNREADABLE_ANSWER_ERRORS)


def is_access_refusal(error: BaseException, status: int | None) -> bool:
    """Whether an API error refuses the key, its permission or the model rather than the request's content.

    On either API an HTTP 401, 403 or 404, and a redirect (3xx, REDIRECT_STATUSES), which did not reach the model
    either. A Gemini error also when its google.rpc status is UNAUTHENTICATED, PERMISSION_DENIED, NOT_FOUND or
    FAILED_PRECONDITION, or when it is a 400 whose ErrorInfo reason names the API key, such as API_KEY_INVALID (the
    answer to a key that is not valid). Any other 400 stays a client error: a request that the API refuses for its
    content, such as a schema, is a measured failure of the attempt.
    """
    if status in ACCESS_HTTP_STATUSES or (status is not None and status in REDIRECT_STATUSES):
        return True
    if not isinstance(error, genai_errors.APIError):
        return False
    if rpc_status(error) in GEMINI_ACCESS_STATUSES:
        return True
    for item in _error_details(error.details):
        info = _of_type(item, "google.rpc.ErrorInfo")
        if info is not None and str(info.get("reason", "")).startswith(GEMINI_KEY_REASON_PREFIX):
            return True
    return False


def rpc_status(error: genai_errors.APIError) -> str | None:
    """The google.rpc status of a Gemini error answer, such as RESOURCE_EXHAUSTED, or None when the answer gives none.

    google-genai passes the body's status field through unchanged; a value that is not a string (an object or a
    list, which the Gemini API does not send) counts as no status, so the answer is classified by its HTTP status
    alone and never raises a TypeError in a set-membership test.
    """
    value = error.status
    return value if isinstance(value, str) else None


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


def gemini_error_answer(
    error: BaseException, answers: AnswerLog | None, redact: Redactor
) -> genai_errors.APIError | None:
    """The APIError that an error answer of the Gemini API stands for when google-genai could not read its body.

    google-genai 3.3.0 reads the body of every answer but a 200 with response.json() and catches only
    json.JSONDecodeError (APIError.raise_for_response), so a body that is not UTF-8, such as a Latin-1 page of an
    intermediary, escapes raw as a UnicodeDecodeError after the AnswerLog noted the answer. Such an answer is
    classified by its status, as one whose body could be read (_gemini_failure): a 429 or 503 is a rate-limit
    answer, a 401, 403, 404 or 3xx an access error, another 4xx a client error and a 5xx a server error, none of
    them charged. It is called only after an answer arrived during the call (answer_arrived), so the AnswerLog's
    last answer is this call's. None without an AnswerLog or for a 2xx answer, which stays an answer that could not
    be read, charged at its bound.
    """
    response: Any = None if answers is None else answers.last()
    status: object = getattr(response, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool) or 200 <= status < 300:
        return None
    body = {"message": f"the body of the error answer could not be read ({_detail(error, redact)})", "status": None}
    if 400 <= status < 500:
        return genai_errors.ClientError(status, body, response)
    if 500 <= status < 600:
        return genai_errors.ServerError(status, body, response)
    return genai_errors.APIError(status, body, response)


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
    key: Secret,
    timeout_seconds: float,
    *,
    http_client: httpx2.Client | None = None,
    answers: AnswerLog | None = None,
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

    answers, when given, is installed as a response hook of the httpx2 client that the SDK sends with (its own
    default client, built as the SDK builds it, or http_client), after the SDK is built, so that nothing that
    is sent changes (ClaudeClient's AnswerLog).
    """
    if os.environ.get(CLAUDE_HEADERS_VARIABLE, "").strip():
        raise RefusedEnvironmentError(
            f"{CLAUDE_HEADERS_VARIABLE} is set; the SDK would add its headers to every request, where they could "
            "carry another credential or a beta header: unset it to run the Claude candidates"
        )
    sdk = anthropic.Anthropic(
        api_key=key.reveal(),
        base_url=CLAUDE_API_BASE_URL,
        timeout=timeout_seconds,
        max_retries=0,
        http_client=http_client,
    )
    if answers is not None:
        install_answer_log(sdk._client, answers)
    return sdk


class ClaudeClient:
    """Route 4. create is the messages.create call and retrieve the models.retrieve call of a claude_sdk_client.

    sdk is that anthropic client itself (from_sdk): this client holds it for the whole candidate run and
    close() closes it. A client built from test doubles of the calls has none, and close() does nothing.
    answers is the AnswerLog of the SDK's httpx2 client, which tells a local error from an answer that could
    not be read; without it only the SDK's own reading errors count as answers that could not be read.
    """

    def __init__(
        self,
        create: Callable[..., object],
        candidate: ClaudeCandidate,
        redact: Redactor,
        retrieve: Callable[[str], object] | None = None,
        *,
        sdk: anthropic.Anthropic | None = None,
        answers: AnswerLog | None = None,
    ) -> None:
        self._create = create
        self._retrieve = retrieve
        self._candidate = candidate
        self._redact = redact
        self._sdk = sdk
        self._answers = answers

    @classmethod
    def from_sdk(
        cls, sdk: anthropic.Anthropic, candidate: ClaudeCandidate, redact: Redactor, answers: AnswerLog | None = None
    ) -> "ClaudeClient":
        """The client of a candidate over an anthropic client, which it holds until close()."""
        return cls(sdk.messages.create, candidate, redact, sdk.models.retrieve, sdk=sdk, answers=answers)

    def close(self) -> None:
        """Close the anthropic client and its HTTP client; nothing is sent afterwards. Closing twice is harmless."""
        if self._sdk is not None:
            self._sdk.close()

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
        """One request; an API error, a timeout, a transport error or a local error is raised as a ProviderError.

        An exception that is neither an API error nor an error of the HTTP stack is an answer that could not be
        read when an answer arrived during the call (answer_arrived), returned and charged at its bound, and a
        local error otherwise: the SDK parses a body outside what it wraps, so a body that is not UTF-8 or JSON
        nested too deep escapes raw after its answer arrived.
        """
        arguments = self.arguments(request)
        before = _seen(self._answers)
        try:
            message = self._create(**arguments)
        except anthropic.APIStatusError as error:
            raise _claude_failure(error, self._redact) from None
        except anthropic.APIConnectionError as error:  # APITimeoutError included
            failure = _claude_connection_failure(error, self._redact)
            cause = error.__cause__ or error
            if failure.kind == "local_error" and answer_arrived(cause, self._answers, before):
                return unreadable_reply(cause, self._redact)
            raise failure from None
        except Exception as error:
            if answer_arrived(error, self._answers, before):
                return unreadable_reply(error, self._redact)  # an answer arrived that the SDK could not read
            raise failure_without_answer(error, self._redact) from None  # no answer arrived: a local error
        try:
            return parse_claude_message(message)
        except Exception as error:  # a reply the parser cannot read fails its attempt, never the run
            return unreadable_reply(error, self._redact)

    def model_identity(self) -> dict[str, str | None]:
        """The candidate's model as the Models API describes it: the id it resolves to, its name and its release time.

        Claude model ids carry no date suffix, so a live run records created_at to show which model
        answered. The command line calls this once per candidate before its cases, never in preregister;
        a failure raises ProviderError, a billing stop, an access error and a local error among them.
        """
        if self._retrieve is None:
            raise ProviderError("client_error", "this client was built without the Models API")
        before = _seen(self._answers)
        try:
            info = self._retrieve(self._candidate.model)
        except anthropic.APIStatusError as error:
            raise _claude_failure(error, self._redact) from None
        except anthropic.APIConnectionError as error:
            failure = _claude_connection_failure(error, self._redact)
            cause = error.__cause__ or error
            if failure.kind == "local_error" and answer_arrived(cause, self._answers, before):
                raise _unreadable_identity(cause, self._redact) from None
            raise failure from None
        except Exception as error:  # the identity stays unread
            if answer_arrived(error, self._answers, before):
                raise _unreadable_identity(error, self._redact) from None
            raise failure_without_answer(error, self._redact) from None
        if not isinstance(info, ModelInfo):
            raise ProviderError("client_error", f"the Models API answered with {_kind(info)}, not a model")
        fields = {name: _field(info, name) for name in ("id", "display_name", "lifecycle")}
        return {
            "requested_model": self._candidate.model,
            **{name: None if value is None else render(value) for name, value in fields.items()},
            "created_at": _utc_text(_field(info, "created_at")),
        }


def _unreadable_identity(error: BaseException, redact: Redactor) -> ProviderError:
    """A Models API answer that arrived but could not be read: the identity stays unread."""
    detail = f"the Models API answer could not be read ({_detail(error, redact)})"
    return ProviderError("client_error", detail[:DETAIL_LIMIT])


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
    run. Otherwise 429 and 529 (overloaded) are rate-limit answers, with their Retry-After, and 401
    (authentication_error), 403 (permission_error) and 404 (not_found_error, such as a model that does
    not exist) are access errors (is_access_refusal).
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
    if is_access_refusal(error, status):
        return ProviderError("access_error", _detail(error, redact), status)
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
    """Route 3. generate is the generate_content call and retrieve the models.get call of a gemini_sdk_client.

    sdk is that google-genai client itself (from_sdk): this client holds it for the whole candidate run, the
    sustained-rate measurement's worker threads included, and close() closes it. answers is the AnswerLog
    of its httpx2 client, which tells a local error from an answer that could not be read; without it (test
    doubles of the calls) only the SDK's own reading errors count as answers that could not be read.
    """

    def __init__(
        self,
        generate: Callable[..., genai_types.GenerateContentResponse],
        candidate: GeminiCandidate,
        redact: Redactor,
        retrieve: Callable[..., object] | None = None,
        *,
        sdk: genai.Client | None = None,
        answers: AnswerLog | None = None,
    ) -> None:
        check_request_options(candidate)
        self._generate = generate
        self._retrieve = retrieve
        self._candidate = candidate
        self._redact = redact
        self._sdk = sdk
        self._answers = answers

    @classmethod
    def from_sdk(
        cls, sdk: genai.Client, candidate: GeminiCandidate, redact: Redactor, answers: AnswerLog | None
    ) -> "GeminiClient":
        """The client of a candidate over a google-genai client, which it holds until close()."""
        return cls(sdk.models.generate_content, candidate, redact, sdk.models.get, sdk=sdk, answers=answers)

    def close(self) -> None:
        """Close the google-genai client and the HTTP client it owns; nothing is sent afterwards. Closing twice is
        harmless."""
        if self._sdk is not None:
            self._sdk.close()

    def config(self, request: ModelRequest) -> genai_types.GenerateContentConfig:
        """The generation config for one request: the candidate's options and the harness's fields.

        Automatic function calling and automatic continuation are off, so that one call of the SDK sends one
        request: google-genai 3.3.0 would otherwise follow a reply that stops with finish reason CONTINUATION by
        further requests of its own and merge them, which no attempt, reservation or latency of the harness
        would see. Neither field is sent to the API. Such a reply now halts its attempt as one cut at the output
        bound (parse_generate_content).
        """
        candidate = self._candidate
        fields: dict[str, Any] = {
            **candidate.request_options,
            "system_instruction": request.system,
            "max_output_tokens": request.max_output_tokens or candidate.max_output_tokens,
            "automatic_continuation": False,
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
        """One request; an API error, a timeout, a transport error or a local error is raised as a ProviderError.

        An exception that is neither an API error nor an error of the HTTP stack is an answer that could not be
        read when an answer arrived during the call (answer_arrived), returned and charged at its bound, and a
        local error otherwise. An error answer whose body could not be read is raised by its status instead
        (gemini_error_answer).
        """
        config = self.config(request)
        before = _seen(self._answers)
        try:
            response = self._generate(model=self._candidate.model, contents=request.user, config=config)
        except genai_errors.APIError as error:
            raise _gemini_failure(error, self._redact) from None
        except Exception as error:
            if answer_arrived(error, self._answers, before):
                unread = gemini_error_answer(error, self._answers, self._redact)
                if unread is not None:  # an error answer: its status says what it is, as if its body were read
                    raise _gemini_failure(unread, self._redact) from None
                return unreadable_reply(error, self._redact)  # an answer arrived that the SDK could not read
            raise failure_without_answer(error, self._redact) from None  # no answer arrived: a local error
        try:
            return parse_generate_content(response)
        except Exception as error:  # a reply the parser cannot read fails its attempt, never the run
            return unreadable_reply(error, self._redact)

    def model_identity(self) -> dict[str, str | None]:
        """The candidate's model as the Gemini API's models.get describes it: its name, version and display name.

        models.get is free. The command line calls this once per candidate before its cases, never in preregister;
        a failure raises ProviderError, an access error and a local error among them; an error answer whose body
        could not be read is raised by its status (gemini_error_answer).
        """
        if self._retrieve is None:
            raise ProviderError("client_error", "this client was built without the Models API")
        before = _seen(self._answers)
        try:
            info = self._retrieve(model=self._candidate.model)
        except genai_errors.APIError as error:
            raise _gemini_failure(error, self._redact) from None
        except Exception as error:
            if answer_arrived(error, self._answers, before):
                unread = gemini_error_answer(error, self._answers, self._redact)
                if unread is not None:
                    raise _gemini_failure(unread, self._redact) from None
                raise _unreadable_identity(error, self._redact) from None
            raise failure_without_answer(error, self._redact) from None
        if not isinstance(info, genai_types.Model):
            raise ProviderError("client_error", f"the Models API answered with {_kind(info)}, not a model")
        fields = {name: getattr(info, name, None) for name in ("name", "version", "display_name")}
        return {
            "requested_model": self._candidate.model,
            **{name: None if value is None else render(value) for name, value in fields.items()},
        }


def _gemini_failure(error: genai_errors.APIError, redact: Redactor) -> ProviderError:
    """A failed answer of the Gemini API.

    429 (RESOURCE_EXHAUSTED) and 503 (UNAVAILABLE, the model overloaded) are rate-limit answers, with their
    Retry-After or retryDelay and the quotas they name, as the Claude API's 429 and 529 are; an answer that
    refuses the key, its permission or the model, or a redirect, is an access error (is_access_refusal).
    """
    status = error.code if isinstance(error.code, int) and not isinstance(error.code, bool) else None
    if status in GEMINI_RATE_LIMIT_STATUSES or rpc_status(error) in GEMINI_RATE_LIMIT_CODES:
        headers = getattr(error.response, "headers", None)
        wait = retry_after_from_headers(headers)
        return ProviderError(
            "rate_limited",
            _detail(error, redact),
            status,
            retry_after_seconds=wait if wait is not None else retry_delay_from_body(error.details),
            quota=quota_names(error.details),
        )
    if is_access_refusal(error, status):
        return ProviderError("access_error", _detail(error, redact), status)
    kind: FailureKind = kind_for_status(status) if status is not None else "transport_error"
    return ProviderError(kind, _detail(error, redact), status)


def parse_generate_content(response: object) -> ModelReply:
    """Read a response that google-genai validated, its finish reason first.

    Only a reply whose finish reason is STOP has its content read: each function call becomes a tool call (one
    without a name is a problem) and the text parts that are not thoughts the text. A reply cut at the output
    bound (MAX_TOKENS, or CONTINUATION, which the SDK's automatic continuation would otherwise follow), any other
    finish reason, a missing one and a blocked prompt come back as a Halt with no tool call and no text, as a
    Claude reply that ends no finished turn does (_gemini_halt). The usage is read in every case.
    """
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
    finish_reason = _finish_reason(response)
    problems: list[str] = []
    candidate = response.candidates[0] if response.candidates else None
    halt = _gemini_halt(response, candidate, problems)
    if halt is not None or candidate is None:
        return ModelReply((), None, finish_reason, response.model_version, usage, tuple(problems), halt)
    content = candidate.content
    parts = content.parts if content is not None and content.parts is not None else []
    calls: list[ToolCall] = []
    for index, call in enumerate((part.function_call for part in parts if part.function_call is not None), 1):
        if not call.name:
            problems.append(f"function call {index} has no name")
        calls.append(ToolCall(call.name or "", json.dumps(call.args or {})))
    texts = [part.text for part in parts if part.text is not None and not part.thought]
    text = "".join(texts) if texts else None
    return ModelReply(tuple(calls), text, finish_reason, response.model_version, usage, tuple(problems))


def _gemini_halt(
    response: genai_types.GenerateContentResponse, candidate: genai_types.Candidate | None, problems: list[str]
) -> Halt | None:
    """The Halt of a Gemini reply that finished no turn, or None for a reply whose content is read (STOP).

    A reply without a candidate is a blocked prompt when its promptFeedback names a block reason, and malformed
    otherwise (a problem, no halt). A candidate without a finish reason is malformed and halted, as a Claude reply
    without a stop reason is.
    """
    if candidate is None:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            blocked = render(getattr(feedback.block_reason, "value", feedback.block_reason))
            return Halt(
                "unexpected_stop", f"the prompt was blocked (block reason {blocked}) and no candidate came back"
            )
        problems.append("the reply holds no candidate")
        return None
    reason: object = candidate.finish_reason
    if reason is None:
        problems.append("the reply holds no finish reason")
    name = None if reason is None else render(getattr(reason, "value", reason))
    if name == GEMINI_FINISHED:
        return None
    if name in GEMINI_CUT_AT_BOUND:
        return Halt(
            "max_tokens",
            f"the reply stopped at the output bound (finish reason {name}) before it was complete; its content was "
            "not read",
        )
    return Halt(
        "unexpected_stop",
        f"the reply stopped with finish reason {name or 'none'}, which ends no finished turn; its content was not read",
    )


def _finish_reason(response: genai_types.GenerateContentResponse) -> str | None:
    if response.candidates and response.candidates[0].finish_reason is not None:
        return str(response.candidates[0].finish_reason.value)
    feedback = response.prompt_feedback
    if feedback is not None and feedback.block_reason is not None:
        return f"PROMPT_BLOCKED_{feedback.block_reason.value}"
    return None


def check_gemini_environment() -> None:
    """Refuse the environment variables that would change what a Gemini request does and that a pinned setting of
    gemini_sdk_client cannot neutralize: a GOOGLE_GENAI_HTTP_CLIENT that selects another HTTP library than httpx2,
    and a proxy variable (HTTP_PROXY, HTTPS_PROXY or ALL_PROXY in any letter case), which the client would
    otherwise bypass without a word. On a machine that reaches the Gemini API only through a proxy, the free
    Models API lookup, which comes before any paid request, fails with a transport error and refuses the
    candidate (cli.look_up_identity), so no paid request is charged for a connection that was never made."""
    backend = os.environ.get(GEMINI_HTTP_CLIENT_VARIABLE, "").lower().strip()
    if backend not in GEMINI_HTTP_CLIENT_ALLOWED:
        raise RefusedEnvironmentError(
            f"{GEMINI_HTTP_CLIENT_VARIABLE} selects another HTTP library than httpx2, which would change how every "
            "Gemini request is sent: unset it to run the Gemini candidates"
        )
    proxies = sorted(
        {name.upper() for name, value in os.environ.items() if name.lower() in PROXY_VARIABLES and value.strip()}
    )
    if proxies:
        raise RefusedEnvironmentError(
            f"{', '.join(proxies)} is set; the Gemini client ignores proxy settings and connects to "
            f"{GEMINI_API_BASE_URL} directly, so that no proxy can change its requests: unset it to run the Gemini "
            "candidates"
        )


def gemini_sdk_client(
    key: Secret,
    timeout_seconds: float,
    *,
    answers: AnswerLog | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> genai.Client:
    """The google-genai client of a Gemini candidate: every setting that the environment could change is pinned.

    The key goes explicitly with vertexai=False, so the SDK reads neither GOOGLE_API_KEY nor GEMINI_API_KEY nor
    GOOGLE_GENAI_USE_VERTEXAI or GOOGLE_GENAI_USE_ENTERPRISE; GOOGLE_CLOUD_PROJECT and GOOGLE_CLOUD_LOCATION are
    read into the client but used only on the Vertex AI path, and so are application default credentials and
    the mutual-TLS variables of google-auth. The base URL and the API version are passed (GOOGLE_GEMINI_BASE_URL,
    GOOGLE_VERTEX_BASE_URL and GOOGLE_GENAI_API_VERSION would change them), and so is a debug configuration
    without a client mode (GOOGLE_GENAI_CLIENT_MODE, GOOGLE_GENAI_REPLAYS_DIRECTORY and GOOGLE_GENAI_REPLAY_ID
    would record or replay requests). Both of its httpx2 clients get trust_env=False, which ignores the proxy
    settings of the environment and of the system, an explicit TLS context with the default trust store, so
    that SSL_CERT_FILE and SSL_CERT_DIR change nothing, and follow_redirects=False, which google-genai would
    otherwise set to True: httpx2 drops only the Authorization header on a redirect to another host, so the
    x-goog-api-key header would follow it; a redirect comes back as an access error instead (is_access_refusal).
    GOOGLE_GENAI_API_KEY, GOOGLE_GENAI_ACCESS_TOKEN, GOOGLE_GENAI_DEFAULT_HEADERS, GOOGLE_GENAI_USER_PROJECT and
    GOOGLE_GENAI_DEBUG are read only by the generated client that google-genai builds on first use of its newer
    surfaces (interactions, webhooks, agents and the like, Client._nextgen_client), which the harness never
    calls. check_gemini_environment refuses what cannot be pinned. No retry options are given, so the SDK sends
    each request once.

    answers, when given, is installed as a response hook of the sync httpx2 client (GeminiClient's AnswerLog).
    transport is for tests: the supported way of google-genai 3.3.0 to put a transport under the httpx2 client
    that the SDK builds and owns (HttpOptions.client_args), so that closing the Client closes that client too.
    """
    check_gemini_environment()
    trust = httpx2.create_ssl_context(trust_env=False)
    client_args: dict[str, Any] = {"trust_env": False, "verify": trust, "follow_redirects": False}
    if answers is not None:
        client_args["event_hooks"] = {"response": [answers.note]}
    if transport is not None:
        client_args["transport"] = transport
    return genai.Client(
        api_key=key.reveal(),
        vertexai=False,
        debug_config=genai_client.DebugConfig(client_mode=None, replays_directory=None, replay_id=None),
        http_options=genai_types.HttpOptions(
            base_url=GEMINI_API_BASE_URL,
            api_version=GEMINI_API_VERSION,
            timeout=round(timeout_seconds * 1000),
            client_args=client_args,
            async_client_args={"trust_env": False, "verify": trust, "ssl": trust, "follow_redirects": False},
        ),
    )


def build_client(candidate: Candidate, key: Secret, timeout_seconds: float, redact: Redactor) -> ModelClient:
    """A client for the candidate's route, with the SDK's own retries off and the key passed explicitly.

    The route client holds its SDK client object (from_sdk) until it is closed, so that no SDK client can be
    collected, and close its HTTP client, while the candidate still runs. Each SDK client's httpx2 client gets
    the route client's AnswerLog, which tells an answer that could not be read (charged at its bound) from a
    local error (never charged).
    """
    answers = AnswerLog()
    if isinstance(candidate, ClaudeCandidate):
        claude = claude_sdk_client(key, timeout_seconds, answers=answers)
        return ClaudeClient.from_sdk(claude, candidate, redact, answers)
    gemini = gemini_sdk_client(key, timeout_seconds, answers=answers)
    return GeminiClient.from_sdk(gemini, candidate, redact, answers)
