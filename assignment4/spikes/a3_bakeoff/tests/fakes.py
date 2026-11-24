"""Test doubles and fixtures for the bake-off tests. No test opens a socket, calls a provider or reads a key.

Every double here says in its docstring that it is one. FakeModelClient, CannedClient and
PacedClient answer ModelRequests; FakeClock and PerThreadClock stand in for the clock; FakeCreate
and FakeGenerate stand in for the SDK calls and return real SDK response objects built from
dictionaries; scripted_transport and answering_transport stand in for the network under the real SDK
clients, so that the SDKs' own request building and parsing run on canned HTTP answers. Every real
SDK client is built by the harness's own builder (claude_sdk_client, gemini_sdk_client) in an
environment that holds none of that SDK's variables except those a test sets. The sentinel values
stand in for keys: they match no secret pattern, and the tests assert that they never reach a record,
an output or an error message.
"""

import contextlib
import json
import os
import re
import socket
import threading
import unittest
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from typing import Any
from unittest import mock

import anthropic
import httpx2
from anthropic.types import Message
from google import genai
from google.genai import types as genai_types

from ..config import GeminiCandidate
from ..harness import Runtime
from ..keys import Redactor, Secret
from ..providers import (
    PROXY_VARIABLES,
    AnswerLog,
    GeminiClient,
    ModelReply,
    ModelRequest,
    ProviderError,
    ToolCall,
    Usage,
    claude_sdk_client,
    gemini_sdk_client,
)

SENTINEL_ANTHROPIC = "sentinel-sentinel-anthropic-value"
SENTINEL_GEMINI = "sentinel-sentinel-gemini-value"
FIXED_NOW = datetime(2026, 11, 20, 12, 0, 0, tzinfo=UTC)
CLAUDE_URL = "https://api.anthropic.com"
Answer = Callable[[], httpx2.Response]
# How a Claude-style request names the tool to call (cases.tool_steer).
NAMED_TOOL = re.compile(r"Use the ([a-z_]+) tool\.")

# One schema-valid example per tool and per response schema; test_grading checks every one of them.
VALID_TOOL_ARGUMENTS: dict[str, dict[str, Any]] = {
    "search_contracts": {
        "vendor_id": "V-0042",
        "query": "unit price of SKU-10442",
        "document_type": "price_schedule",
        "in_force_on": "2026-10-14",
    },
    "open_section": {"document_id": "DOC-0312", "section": "2"},
    "list_amendments": {"document_id": "DOC-0311"},
    "stop_retrieval": {"reason": "budget_exhausted", "uncovered_need_ids": ["NEED-02"]},
    "load_purchase_order": {"po_number": "PO-104233"},
    "find_purchase_order": {"vendor_id": "V-0042", "invoice_id": "INV-561004", "amount_cents": 1290000},
    "load_goods_receipts": {"po_number": "PO-104233"},
    "fetch_contract_terms": {"vendor_id": "V-0017", "topic": "unit_price", "as_of": "2026-10-16"},
    "compute_payable": {"invoice_id": "INV-561090", "po_number": "PO-104412", "accepted_receipt_ids": ["GR-331010"]},
    "open_vendor_dispute": {
        "vendor_id": "V-0019",
        "invoice_id": "INV-561198",
        "reason": "quantity_short",
        "requested_document": "shipment_record",
    },
}
VALID_OUTPUTS: dict[str, dict[str, Any]] = {
    "invoice_reading": {
        "vendor_invoice_number": "77-1042",
        "vendor_id": "V-0042",
        "po_reference": "PO-104233",
        "invoice_date": "2026-10-14",
        "currency": "USD",
        "lines": [{"line": 1, "sku": "SKU-10442", "quantity": "120", "unit": "each", "unit_price_cents": 2150}],
        "freight_cents": 0,
        "tax_cents": 20640,
        "total_cents": 278640,
        "remit_to_account_last4": "4821",
        "payment_terms": "net_30",
    },
    "case_plan": {
        "plan_version": 1,
        "steps": [
            {"kind": "load_purchase_order", "po_number": "PO-104233", "expect": "po_open"},
            {"kind": "load_goods_receipts", "po_number": "PO-104233", "expect": "receipts_cover_invoice_quantity"},
            {
                "kind": "compute_payable",
                "invoice_id": "INV-561021",
                "po_number": "PO-104233",
                "expect": "payable_within_ceiling",
            },
        ],
    },
    "citation_proposals": {
        "proposals": [
            {
                "need_id": "NEED-01",
                "document_id": "DOC-0312",
                "section": "2",
                "quoted_span": "the unit price of SKU-20918 is 1875 cents per each",
            }
        ],
        "next_action": "fetch_again",
    },
    "decision_proposal": {
        "decision": "pay_in_part",
        "payable_cents": 99000,
        "exception_codes": ["price_above_contract"],
        "citations": [{"document_id": "DOC-0312", "section": "2"}],
        "summary": "Pay the contract price of 1980 cents for each of the 50 units received.",
    },
    "vendor_reply_reading": {
        "vendor_id": "V-0019",
        "invoice_id": "INV-561198",
        "position": "offers_credit_memo",
        "credit_memo_cents": 168000,
        "delivery_note_reference": "DN-778120",
        "claims_to_record": [],
    },
}


class OfflineTestCase(unittest.TestCase):
    """Fails any test that tries to resolve a name or open a network connection.

    The guard raises at the attempt, and it also fails the test afterwards, so that a test still fails when the
    code under test catches the guard's error: an SDK wraps it in its own connection error, which the harness
    then records as an outcome.
    """

    def setUp(self) -> None:
        super().setUp()
        self.network_attempts: list[str] = []
        lock = threading.Lock()

        def refuse(*arguments: object, **__: object) -> None:
            with lock:
                self.network_attempts.append(repr(arguments[:2])[:200])
            raise AssertionError("a bake-off test tried to use the network")

        self.addCleanup(self.fail_on_network_attempts)
        for patcher in (
            mock.patch.object(socket.socket, "connect", side_effect=refuse),
            mock.patch.object(socket.socket, "connect_ex", side_effect=refuse),
            mock.patch.object(socket, "getaddrinfo", side_effect=refuse),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fail_on_network_attempts(self) -> None:
        if self.network_attempts:
            self.fail(
                f"the test tried to use the network {len(self.network_attempts)} time(s), even if the code under test "
                f"caught the guard's error: {'; '.join(self.network_attempts[:3])}"
            )


class FakeClock:
    """Test double of the clock: time moves only when a test, a pause or a fake client advances it."""

    def __init__(self) -> None:
        self._now = 0.0
        self._lock = threading.Lock()
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)

    def runtime(self) -> Runtime:
        return Runtime(monotonic=self.monotonic, sleep=self.sleep, now=lambda: FIXED_NOW)


class PerThreadClock:
    """Test double of the clock for concurrent workers: every thread keeps a time of its own, which starts at zero and
    moves only when that thread pauses or a fake client advances it, so each worker of a measurement runs alone."""

    def __init__(self) -> None:
        self._local = threading.local()

    def monotonic(self) -> float:
        now: float = getattr(self._local, "now", 0.0)
        return now

    def advance(self, seconds: float) -> None:
        self._local.now = self.monotonic() + seconds

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def runtime(self) -> Runtime:
        return Runtime(monotonic=self.monotonic, sleep=self.sleep, now=lambda: FIXED_NOW)


class PacedClient:
    """Test double of a ModelClient for the sustained-rate measurement: each reply is a valid call of the named tool
    and takes latency seconds on the calling worker's own clock. The first request of each worker waits until every
    worker has sent one, so that every worker runs in a thread of its own."""

    def __init__(self, clock: PerThreadClock, latency: float, workers: int) -> None:
        self._clock = clock
        self._latency = latency
        self._barrier = threading.Barrier(workers, timeout=10)
        self._started = threading.local()

    def send(self, request: ModelRequest) -> ModelReply:
        if not getattr(self._started, "done", False):
            self._started.done = True
            self._barrier.wait()
        self._clock.advance(self._latency)
        named = NAMED_TOOL.search(request.user)
        name = named.group(1) if named is not None else request.tools[0].name
        return tool_reply(name, json.dumps(VALID_TOOL_ARGUMENTS[name]))


def usage(input_tokens: int = 100, output_tokens: int = 20) -> Usage:
    return Usage(input_tokens, output_tokens, None)


def tool_reply(name: str, arguments: str, reply_usage: Usage | None = None) -> ModelReply:
    return ModelReply((ToolCall(name, arguments),), None, "tool_use", "fake-model-1", reply_usage or usage())


def text_reply(text: str | None, reply_usage: Usage | None = None) -> ModelReply:
    return ModelReply((), text, "end_turn", "fake-model-1", reply_usage or usage())


class FakeModelClient:
    """Test double of a ModelClient: answers each request with the next scripted item; the last one repeats."""

    def __init__(self, *script: ModelReply | ProviderError | BaseException, clock: FakeClock | None = None) -> None:
        self.requests: list[ModelRequest] = []
        self._script = list(script)
        self._clock = clock
        self._lock = threading.Lock()

    def send(self, request: ModelRequest) -> ModelReply:
        with self._lock:
            self.requests.append(request)
            item = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if self._clock is not None:
            self._clock.advance(1.0)
        if isinstance(item, BaseException):
            raise item
        return item


class CannedClient:
    """Test double of a ModelClient: a valid call of the tool the request names, else of the first offered tool, or a
    valid document for the response schema."""

    def __init__(self, clock: FakeClock, seconds_per_request: float = 2.0, query: str | None = None) -> None:
        self._clock = clock
        self._seconds = seconds_per_request
        self._query = query
        self.requests = 0
        self.received: list[ModelRequest] = []
        self._lock = threading.Lock()

    def send(self, request: ModelRequest) -> ModelReply:
        with self._lock:
            self.requests += 1
            self.received.append(request)
        self._clock.advance(self._seconds)
        if request.tools:
            named = NAMED_TOOL.search(request.user)
            name = named.group(1) if named is not None else request.tools[0].name
            arguments = dict(VALID_TOOL_ARGUMENTS[name])
            if self._query is not None and name == "search_contracts":
                arguments["query"] = self._query
            return tool_reply(name, json.dumps(arguments))
        assert request.output_name is not None
        return text_reply(json.dumps(VALID_OUTPUTS[request.output_name]))


class FakeCreate:
    """Test double of client.messages.create: records its keyword arguments, returns or raises the next item."""

    def __init__(self, *results: object) -> None:
        self.calls: list[dict[str, Any]] = []
        self._results = list(results)

    def __call__(self, **arguments: Any) -> object:
        self.calls.append(arguments)
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class FakeGenerate:
    """Test double of client.models.generate_content: records its arguments, returns or raises the next item."""

    def __init__(self, *results: genai_types.GenerateContentResponse | BaseException) -> None:
        self.calls: list[dict[str, Any]] = []
        self._results = list(results)

    def __call__(self, **arguments: Any) -> genai_types.GenerateContentResponse:
        self.calls.append(arguments)
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


def json_answer(body: object, status: int = 200, headers: dict[str, str] | None = None) -> Answer:
    """A canned HTTP answer with a JSON body, built anew for every request that gets it."""
    return lambda: httpx2.Response(status, json=body, headers=headers)


def raw_answer(content: bytes, content_type: str) -> Answer:
    """A canned HTTP answer with a body that may not be JSON at all."""
    return lambda: httpx2.Response(200, content=content, headers={"content-type": content_type})


def scripted_transport(*answers: Answer, seen: list[httpx2.Request] | None = None) -> httpx2.MockTransport:
    """Test double of the network: answers each request with the next canned answer; the last one repeats.

    seen, when given, receives every request as the SDK built it, its body read.
    """
    script = list(answers)
    lock = threading.Lock()

    def handle(request: httpx2.Request) -> httpx2.Response:
        request.read()
        with lock:
            if seen is not None:
                seen.append(request)
            answer = script.pop(0) if len(script) > 1 else script[0]
        return answer()

    return httpx2.MockTransport(handle)


@contextlib.contextmanager
def anthropic_environment(variables: Mapping[str, str] | None = None) -> Iterator[None]:
    """The process environment without any ANTHROPIC_ variable except the given ones, while an SDK client is built.

    So that no variable of the machine that runs the tests, and no real key, can reach a client.
    """
    kept = {name: value for name, value in os.environ.items() if not name.startswith("ANTHROPIC_")}
    with mock.patch.dict(os.environ, {**kept, **(variables or {})}, clear=True):
        yield


def real_claude_sdk(*answers: Answer, seen: list[httpx2.Request] | None = None) -> anthropic.Anthropic:
    """A client from claude_sdk_client, the harness's own builder, over scripted_transport (a test double)."""
    with anthropic_environment():
        return claude_sdk_client(
            Secret(SENTINEL_ANTHROPIC),
            60.0,
            http_client=httpx2.Client(transport=scripted_transport(*answers, seen=seen)),
        )


def answering_transport(
    answer: Callable[[httpx2.Request], httpx2.Response], seen: list[httpx2.Request] | None = None
) -> httpx2.MockTransport:
    """Test double of the network: answers each request with what answer makes of it, from any thread.

    seen, when given, receives every request as the SDK built it, its body read.
    """
    lock = threading.Lock()

    def handle(request: httpx2.Request) -> httpx2.Response:
        request.read()
        if seen is not None:
            with lock:
                seen.append(request)
        return answer(request)

    return httpx2.MockTransport(handle)


def is_google_variable(name: str) -> bool:
    """Whether a variable of the environment can reach a google-genai client: its own, a proxy or a TLS setting."""
    return name.startswith(("GOOGLE_", "GEMINI_", "SSL_CERT_")) or name.lower() in (*PROXY_VARIABLES, "no_proxy")


@contextlib.contextmanager
def gemini_environment(variables: Mapping[str, str] | None = None) -> Iterator[None]:
    """The process environment without any variable that can reach a google-genai client except the given ones.

    So that no variable of the machine that runs the tests, and no real key, can reach a client.
    """
    kept = {name: value for name, value in os.environ.items() if not is_google_variable(name)}
    with mock.patch.dict(os.environ, {**kept, **(variables or {})}, clear=True):
        yield


def real_gemini_sdk(
    transport: httpx2.BaseTransport, answers: AnswerLog | None = None, timeout_seconds: float = 60.0
) -> genai.Client:
    """A client from gemini_sdk_client, the harness's own builder, over a transport that is a test double."""
    with gemini_environment():
        return gemini_sdk_client(Secret(SENTINEL_GEMINI), timeout_seconds, answers=answers, transport=transport)


def real_gemini_client(
    *answers: Answer, candidate: GeminiCandidate, redact: Redactor, seen: list[httpx2.Request] | None = None
) -> GeminiClient:
    """A GeminiClient over real_gemini_sdk with scripted_transport (a test double), as build_client makes one."""
    log = AnswerLog()
    sdk = real_gemini_sdk(scripted_transport(*answers, seen=seen), log)
    return GeminiClient.from_sdk(sdk, candidate, redact, log)


def message_body(
    *,
    tool_uses: list[tuple[str, object]] | None = None,
    text: str | None = None,
    thinking: str | None = None,
    stop_reason: str | None = None,
    stop_details: dict[str, Any] | None = None,
    usage_body: dict[str, Any] | None = None,
    model: str = "claude-fake-model",
) -> dict[str, Any]:
    """The JSON body of a Claude message, as the Messages API could send it; a thinking block comes first."""
    content: list[dict[str, Any]] = []
    if thinking is not None:
        content.append({"type": "thinking", "thinking": thinking, "signature": "signature-of-the-test"})
    if text is not None:
        content.append({"type": "text", "text": text})
    for index, (name, arguments) in enumerate(tool_uses or []):
        content.append({"type": "tool_use", "id": f"toolu_test_{index}", "name": name, "input": arguments})
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason or ("tool_use" if tool_uses else "end_turn"),
        "stop_details": stop_details,
        "usage": usage_body if usage_body is not None else {"input_tokens": 120, "output_tokens": 30},
    }


def claude_message(**fields: Any) -> Message:
    """A real anthropic Message object, as messages.create would return it, built without any request."""
    return Message.model_validate(message_body(**fields))


def gemini_response(
    *,
    function_calls: list[tuple[str, dict[str, Any]]] | None = None,
    text: str | None = None,
    thought: str | None = None,
    thoughts_tokens: int | None = None,
) -> genai_types.GenerateContentResponse:
    """A real GenerateContentResponse object, as the Gemini API would return it, built without any request."""
    parts: list[dict[str, Any]] = []
    if thought is not None:
        parts.append({"text": thought, "thought": True})
    if text is not None:
        parts.append({"text": text})
    for name, arguments in function_calls or []:
        parts.append({"function_call": {"name": name, "args": arguments}})
    metadata: dict[str, Any] = {"prompt_token_count": 110, "candidates_token_count": 25}
    if thoughts_tokens is not None:
        metadata["thoughts_token_count"] = thoughts_tokens
    return genai_types.GenerateContentResponse.model_validate(
        {
            "candidates": [{"content": {"role": "model", "parts": parts}, "finish_reason": "STOP"}],
            "model_version": "gemini-fake-001",
            "usage_metadata": metadata,
        }
    )
