"""Both route clients: the request each sends, how replies and failures are read, and how SDK clients are built.

The SDK calls are replaced by FakeCreate and FakeGenerate, test doubles that return real SDK response
objects, or the real SDK clients run over scripted_transport, a test double of the network, so that
the SDKs' own request building and parsing meet canned HTTP answers. The SDK error objects are built
locally from httpx2 requests and responses that never travel. Every key is a sentinel, and every real
anthropic client is built where the environment holds no ANTHROPIC_ variable but those a test sets.
"""

import base64
import contextlib
import copy
import errno
import json
import ssl
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import anthropic
import httpx
import httpx2
from anthropic.types import ModelInfo
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from .. import providers
from ..cases import CLAUDE_STRICT, DEFAULT_CASES_PATH, build_request, load_cases
from ..config import ClaudeCandidate, ConfigError, GeminiCandidate
from ..grading import Grader
from ..keys import Redactor, Secret
from ..localpaths import LOCAL_PATH
from ..providers import (
    DETAIL_LIMIT,
    GEMINI_RESERVED_FIELDS,
    NO_USAGE,
    AnswerLog,
    ClaudeClient,
    GeminiClient,
    Halt,
    ModelReply,
    ModelRequest,
    ProviderError,
    RefusedEnvironmentError,
    ToolCall,
    Usage,
    build_client,
    check_request_options,
    claude_billing_stop,
    claude_sdk_client,
    claude_strict_schema,
    quota_names,
    reported_tier,
    retry_after_from_headers,
    retry_delay_from_body,
)
from ..schemas import OUTPUT_SCHEMAS, TOOL_SETS, portable
from .fakes import (
    CLAUDE_URL,
    SENTINEL_ANTHROPIC,
    SENTINEL_GEMINI,
    VALID_OUTPUTS,
    VALID_TOOL_ARGUMENTS,
    Answer,
    FakeCreate,
    FakeGenerate,
    OfflineTestCase,
    anthropic_environment,
    claude_message,
    gemini_environment,
    gemini_response,
    json_answer,
    message_body,
    raw_answer,
    real_claude_sdk,
    real_gemini_client,
    scripted_transport,
)

# Values that other credential sources of the anthropic SDK would hold; none may reach a request of the harness.
SENTINEL_FROM_ENVIRONMENT = "sentinel-sentinel-environment-value"
SENTINEL_BEARER = "sentinel-sentinel-bearer-value"
SENTINEL_PROFILE = "sentinel-sentinel-profile-value"
SENTINEL_IDENTITY = "sentinel-sentinel-identity-value"
SENTINEL_HEADER = "sentinel-sentinel-header-value"
SENTINEL_HOST = "sentinel-endpoint.invalid"
PROFILE_NAME = "sentinelprofile"
STRICT_MODE_UNSUPPORTED = frozenset(
    {"pattern", "minLength", "maxLength", "minimum", "maximum", "maxItems", "uniqueItems", "oneOf"}
)

GEMINI_QUOTA_ANSWER = {
    "error": {
        "code": 429,
        "message": "Resource has been exhausted.",
        "status": "RESOURCE_EXHAUSTED",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [
                    {
                        "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                        "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                        "quotaValue": "10",
                    }
                ],
            },
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "41s"},
        ],
    }
}


# The answer of the Gemini API to a key that is not valid (a 400 INVALID_ARGUMENT whose ErrorInfo names the key).
GEMINI_KEY_INVALID_ANSWER = {
    "error": {
        "code": 400,
        "message": "API key not valid. Please pass a valid API key.",
        "status": "INVALID_ARGUMENT",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": "API_KEY_INVALID",
                "domain": "googleapis.com",
                "metadata": {"service": "generativelanguage.googleapis.com"},
            },
            {
                "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
                "locale": "en-US",
                "message": "API key not valid. Please pass a valid API key.",
            },
        ],
    }
}


def google_error(code: int, status: str, message: str) -> dict[str, Any]:
    """The JSON body of an error answer of the Gemini API, a google.rpc.Status under "error"."""
    return {"error": {"code": code, "message": message, "status": status}}


# Answers of the Gemini API that refuse the key, its permission or the model (the troubleshooting page's table).
GEMINI_ACCESS_ANSWERS: tuple[tuple[str, int, dict[str, Any]], ...] = (
    ("400 API_KEY_INVALID", 400, GEMINI_KEY_INVALID_ANSWER),
    (
        "401 UNAUTHENTICATED",
        401,
        google_error(401, "UNAUTHENTICATED", "Request had invalid authentication credentials."),
    ),
    ("403 PERMISSION_DENIED", 403, google_error(403, "PERMISSION_DENIED", "The caller does not have permission.")),
    (
        "404 NOT_FOUND",
        404,
        google_error(404, "NOT_FOUND", "models/gemini-test is not found for API version v1."),
    ),
    (
        "400 FAILED_PRECONDITION",
        400,
        google_error(400, "FAILED_PRECONDITION", "User location is not supported for the API use."),
    ),
)
# An opaque value for a continuation of a Gemini reply, built at run time (base64 of plain words).
RESUME = base64.b64encode(b"resume-of-the-test").decode("ascii")
GEMINI_OVERLOADED_ANSWER = google_error(503, "UNAVAILABLE", "The model is overloaded. Please try again later.")


def claude_candidate(**changes: Any) -> ClaudeCandidate:
    fields: dict[str, Any] = {
        "id": "claude-test",
        "provider": "claude_api",
        "route": 4,
        "model": "claude-test-model",
        "key_variable": "ANTHROPIC_API_KEY",
        "base_url": CLAUDE_URL,
        "max_output_tokens": 512,
        "effort": "medium",
    }
    fields.update(changes)
    return ClaudeCandidate.model_validate(fields)


def gemini_candidate(**changes: Any) -> GeminiCandidate:
    fields: dict[str, Any] = {
        "id": "gemini-test",
        "provider": "gemini_api",
        "route": 3,
        "model": "gemini-test",
        "key_variable": "GEMINI_API_KEY",
        "max_output_tokens": 512,
    }
    fields.update(changes)
    return GeminiCandidate.model_validate(fields)


def schema_nodes(schema: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every subschema, following the keywords that nest schemas: properties, items, anyOf and allOf."""
    yield schema
    for subschema in schema.get("properties", {}).values():
        yield from schema_nodes(subschema)
    if isinstance(schema.get("items"), dict):
        yield from schema_nodes(schema["items"])
    for branch in schema.get("anyOf", []) + schema.get("allOf", []):
        yield from schema_nodes(branch)


def error_body(kind: str, message: str, code: str | None = None) -> dict[str, Any]:
    """The JSON body of an error answer of the Claude API."""
    error: dict[str, Any] = {"type": kind, "message": message}
    if code is not None:
        error["details"] = {"error_code": code}
    return {"type": "error", "error": error}


def raw_answer_with(status: int, content: bytes) -> Answer:
    """A canned HTTP error answer whose body is plain text, not JSON."""
    return lambda: httpx2.Response(status, content=content, headers={"content-type": "text/plain"})


OTHER_SENTINELS = (SENTINEL_FROM_ENVIRONMENT, SENTINEL_BEARER, SENTINEL_PROFILE, SENTINEL_IDENTITY, SENTINEL_HOST)


def other_credentials(config_dir: Path) -> dict[str, str]:
    """Every other credential source of the anthropic SDK, each with a sentinel; writes the profile into config_dir."""
    write_profile(config_dir, PROFILE_NAME, SENTINEL_PROFILE)
    return {
        "ANTHROPIC_API_KEY": SENTINEL_FROM_ENVIRONMENT,
        "ANTHROPIC_AUTH_TOKEN": SENTINEL_BEARER,
        "ANTHROPIC_PROFILE": PROFILE_NAME,
        "ANTHROPIC_CONFIG_DIR": str(config_dir),
        "ANTHROPIC_IDENTITY_TOKEN": SENTINEL_IDENTITY,
        "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_sentinel",
        "ANTHROPIC_ORGANIZATION_ID": "org-sentinel",
        "ANTHROPIC_BASE_URL": f"https://{SENTINEL_HOST}",
    }


def write_profile(config_dir: Path, name: str, access: str) -> None:
    """A profile of the ant CLI, as the SDK reads one, that hands out the given access token (a test fixture)."""
    (config_dir / "configs").mkdir()
    (config_dir / "credentials").mkdir(mode=0o700)
    (config_dir / "configs" / f"{name}.json").write_text(
        json.dumps({"authentication": {"type": "user_oauth"}}), encoding="utf-8"
    )
    held = config_dir / "credentials" / f"{name}.json"
    held.write_text(json.dumps({"access_token": access}), encoding="utf-8")
    held.chmod(0o600)


class ProviderTestCase(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)
        self.redact = Redactor([Secret(SENTINEL_ANTHROPIC), Secret(SENTINEL_GEMINI)])

    def claude_request(self, case_id: str, max_output_tokens: int | None = None) -> ModelRequest:
        return build_request(
            self.case_file, self.case_file.case(case_id), style=CLAUDE_STRICT, max_output_tokens=max_output_tokens
        )

    def through_sdk(self, *answers: Answer, case_id: str = "R03") -> ModelReply:
        """The reply that a ClaudeClient over a real SDK client and scripted_transport (a test double) reads."""
        sdk = real_claude_sdk(*answers)
        return ClaudeClient(sdk.messages.create, claude_candidate(), self.redact).send(self.claude_request(case_id))


class ClaudeRequestTest(ProviderTestCase):
    def send(self, case_id: str, reply: object, **changes: Any) -> tuple[dict[str, Any], ModelReply]:
        create = FakeCreate(reply)
        result = ClaudeClient(create, claude_candidate(**changes), self.redact).send(self.claude_request(case_id))
        return create.calls[0], result

    def test_a_tool_case_offers_strict_tools_with_automatic_choice_and_names_the_tool(self) -> None:
        arguments = VALID_TOOL_ARGUMENTS["search_contracts"]
        call, reply = self.send("R01", claude_message(tool_uses=[("search_contracts", arguments)]))
        fields = {"model", "max_tokens", "system", "messages", "thinking", "output_config", "tools", "tool_choice"}
        self.assertEqual(set(call), fields)
        self.assertEqual(
            (call["model"], call["max_tokens"], call["tool_choice"]), ("claude-test-model", 512, {"type": "auto"})
        )
        self.assertEqual([tool["name"] for tool in call["tools"]], [tool.name for tool in TOOL_SETS["retrieval"]])
        for tool, draft in zip(call["tools"], TOOL_SETS["retrieval"], strict=True):
            self.assertEqual(set(tool), {"name", "description", "input_schema", "strict"})
            self.assertIs(tool["strict"], True)
            self.assertEqual(tool["input_schema"], claude_strict_schema(draft.parameters))
        case = self.case_file.case("R01")
        self.assertEqual(
            call["messages"], [{"role": "user", "content": f"{case.prompt}\n\nUse the search_contracts tool."}]
        )
        self.assertIn(self.case_file.tool_instruction, call["system"])
        self.assertEqual(reply.tool_calls, (ToolCall("search_contracts", json.dumps(arguments, sort_keys=True)),))
        self.assertEqual(
            (reply.usage, reply.finish_reason, reply.model_version),
            (Usage(120, 30, None), "tool_use", "claude-fake-model"),
        )

    def test_every_strict_schema_closes_each_object_and_keeps_only_what_strict_mode_takes(self) -> None:
        drafts = [tool.parameters for tools in TOOL_SETS.values() for tool in tools] + list(OUTPUT_SCHEMAS.values())
        for draft in drafts:
            before = copy.deepcopy(draft)
            strict = claude_strict_schema(draft)
            self.assertEqual(draft, before)  # the full draft, which the grader validates against, is untouched
            for node in schema_nodes(strict):
                with self.subTest(node=json.dumps(node)[:80]):
                    self.assertFalse(STRICT_MODE_UNSUPPORTED & node.keys())
                    self.assertIn(node.get("minItems", 0), (0, 1))
                    if node.get("type") == "object":
                        self.assertIs(node["additionalProperties"], False)
                        self.assertLessEqual(set(node["required"]), set(node["properties"]))
        # What strict mode cannot enforce moves into the description, which the model reads.
        document_id = claude_strict_schema(TOOL_SETS["retrieval"][1].parameters)["properties"]["document_id"]
        self.assertIn("{pattern: ^DOC-[0-9]{4}$}", document_id["description"])

    def test_a_structured_case_asks_for_its_schema_as_a_json_schema_format(self) -> None:
        document = VALID_OUTPUTS["invoice_reading"]
        call, reply = self.send("S01", claude_message(text=json.dumps(document)))
        schema = claude_strict_schema(OUTPUT_SCHEMAS["invoice_reading"])
        self.assertEqual(
            call["output_config"], {"effort": "medium", "format": {"type": "json_schema", "schema": schema}}
        )
        self.assertNotIn("tools", call)
        self.assertNotIn("tool_choice", call)
        self.assertEqual(call["messages"][0]["content"], self.case_file.case("S01").prompt)  # no tool is named
        self.assertEqual(json.loads(reply.text or ""), document)
        self.assertTrue(Grader().grade(self.case_file.case("S01"), reply).passed)

    def test_thinking_stays_adaptive_at_the_effort_the_candidate_names(self) -> None:
        reply = claude_message(tool_uses=[("open_section", VALID_TOOL_ARGUMENTS["open_section"])])
        for effort in ("low", "medium", "high", "xhigh", "max"):
            with self.subTest(effort=effort):
                call, _ = self.send("R03", reply, effort=effort)
                self.assertEqual(call["thinking"], {"type": "adaptive"})
                self.assertEqual(call["output_config"], {"effort": effort})
                self.assertNotIn("budget_tokens", json.dumps(call))

    def test_a_claude_candidate_takes_an_effort_and_no_sampling_or_request_options(self) -> None:
        refused: tuple[dict[str, Any], ...] = (
            {"effort": None},
            {"effort": "extreme"},
            {"temperature": 0.0},
            {"request_options": {}},
        )
        for changes in refused:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                claude_candidate(**changes)
        with self.assertRaises(ValidationError):
            claude_candidate(base_url=f"https://{SENTINEL_HOST}")

    def test_the_probe_bound_replaces_the_candidates_max_tokens(self) -> None:
        create = FakeCreate(claude_message(tool_uses=[("search_contracts", VALID_TOOL_ARGUMENTS["search_contracts"])]))
        ClaudeClient(create, claude_candidate(), self.redact).send(self.claude_request("R05", max_output_tokens=64))
        self.assertEqual(create.calls[0]["max_tokens"], 64)


class ClaudeReplyTest(ProviderTestCase):
    def reply(self, **fields: Any) -> ModelReply:
        return ClaudeClient(FakeCreate(claude_message(**fields)), claude_candidate(), self.redact).send(
            self.claude_request("S01")
        )

    def test_a_refusal_fails_its_attempt_unread_with_its_stop_details(self) -> None:
        details: dict[str, str | None] = {
            "type": "refusal",
            "category": "cyber",
            "explanation": "The request was declined.",
        }
        reply = self.reply(
            text=json.dumps(VALID_OUTPUTS["invoice_reading"]), stop_reason="refusal", stop_details=details
        )
        self.assertEqual((reply.text, reply.tool_calls, reply.finish_reason), (None, (), "refusal"))
        self.assertEqual(
            reply.halt, Halt("refusal", "the model refused (stop_reason refusal, category cyber)", details)
        )
        verdict = Grader().grade(self.case_file.case("S01"), reply)
        self.assertEqual((verdict.passed, verdict.outcome), (False, "refusal"))

    def test_a_stop_at_max_tokens_fails_its_attempt_unread(self) -> None:
        valid = json.dumps(VALID_OUTPUTS["invoice_reading"])
        reply = self.reply(text=valid, stop_reason="max_tokens")
        self.assertEqual((reply.text, reply.halt.outcome if reply.halt else None), (None, "max_tokens"))
        self.assertIn("max_tokens", reply.halt.reason if reply.halt else "")
        self.assertEqual(Grader().grade(self.case_file.case("S01"), reply).outcome, "max_tokens")
        # The same content after a finished turn passes: only the stop reason failed the attempt above.
        self.assertTrue(Grader().grade(self.case_file.case("S01"), self.reply(text=valid)).passed)

    def test_a_halt_is_read_before_the_content_so_a_cut_off_tool_input_is_no_problem(self) -> None:
        """A stop at max_tokens or a refusal can leave a tool_use input unfinished: the halt decides, not content."""
        details = {"type": "refusal", "category": "cyber", "explanation": "The request was declined."}
        for stop, stop_details in (("max_tokens", None), ("refusal", details)):
            for unfinished in ('{"vendor_id": "V-00', ["V-0042", "unit price"]):
                with self.subTest(stop=stop, unfinished=type(unfinished).__name__):
                    body = message_body(
                        tool_uses=[("search_contracts", unfinished)], stop_reason=stop, stop_details=stop_details
                    )
                    reply = self.through_sdk(json_answer(body), case_id="R01")
                    self.assertEqual(reply.problems, ())
                    self.assertEqual((reply.halt.outcome if reply.halt else None, reply.tool_calls), (stop, ()))
                    verdict = Grader().grade(self.case_file.case("R01"), reply)
                    self.assertEqual((verdict.passed, verdict.outcome), (False, stop))
        # A control: the same unfinished input after a finished turn is read, and it is a malformed reply.
        body = message_body(tool_uses=[("search_contracts", '{"vendor_id": "V-00')], stop_reason="tool_use")
        reply = self.through_sdk(json_answer(body), case_id="R01")
        self.assertEqual(reply.problems, ("the input of tool_use block 1 is text, not a JSON object",))
        self.assertEqual(Grader().grade(self.case_file.case("R01"), reply).outcome, "malformed_reply")

    def test_any_other_stop_that_ends_no_finished_turn_fails_unread(self) -> None:
        for stop in ("pause_turn", "model_context_window_exceeded", "stop_sequence"):
            with self.subTest(stop=stop):
                reply = self.reply(text="{}", stop_reason=stop)
                self.assertEqual((reply.text, reply.halt.outcome if reply.halt else None), (None, "unexpected_stop"))

    def test_thinking_blocks_are_never_read(self) -> None:
        reply = self.reply(text="{}", thinking="a hidden chain of thought")
        self.assertEqual((reply.text, reply.problems, reply.halt), ("{}", (), None))

    def test_the_usage_counts_every_prompt_token_and_the_thinking_tokens(self) -> None:
        counts = {
            "input_tokens": 100,
            "cache_read_input_tokens": 20,
            "cache_creation_input_tokens": 5,
            "output_tokens": 40,
            "output_tokens_details": {"thinking_tokens": 12},
        }
        self.assertEqual(self.reply(text="{}", usage_body=counts).usage, Usage(125, 40, 12, 5))


class ClaudeFailureTest(ProviderTestCase):
    def test_failures_map_to_kinds_and_their_detail_is_redacted(self) -> None:
        request = httpx2.Request("POST", f"{CLAUDE_URL}/v1/messages")

        def answer(status: int, headers: dict[str, str] | None = None) -> httpx2.Response:
            return httpx2.Response(status, request=request, headers=headers)

        spend_limit = error_body("rate_limit_error", "limit", "enforced_spend_limit_reached")
        ramp_limit = error_body("rate_limit_error", "ramp", "ramp_limit_exceeded")
        failures: list[tuple[BaseException, str, int | None, float | None, tuple[str, ...]]] = [
            (
                anthropic.RateLimitError(
                    f"limit for {SENTINEL_ANTHROPIC}", response=answer(429, {"retry-after": "12"}), body=None
                ),
                "rate_limited",
                429,
                12.0,
                (),
            ),
            (
                anthropic.RateLimitError("limit", response=answer(429), body=spend_limit),
                "billing_stop",
                429,
                None,
                (),
            ),
            (
                anthropic.RateLimitError("ramp", response=answer(429, {"retry-after": "4"}), body=ramp_limit),
                "rate_limited",
                429,
                4.0,
                ("ramp_limit_exceeded",),
            ),
            (
                anthropic.OverloadedError("overloaded", response=answer(529, {"retry-after": "3"}), body=None),
                "rate_limited",
                529,
                3.0,
                (),
            ),
            (anthropic.InternalServerError("busy", response=answer(500), body=None), "server_error", 500, None, ()),
            (anthropic.BadRequestError("bad schema", response=answer(400), body=None), "client_error", 400, None, ()),
            (anthropic.NotFoundError("no such model", response=answer(404), body=None), "access_error", 404, None, ()),
            (anthropic.AuthenticationError("bad key", response=answer(401), body=None), "access_error", 401, None, ()),
            (
                anthropic.PermissionDeniedError("no access", response=answer(403), body=None),
                "access_error",
                403,
                None,
                (),
            ),
            (anthropic.APITimeoutError(request=request), "timeout", None, None, ()),
            (anthropic.APIConnectionError(request=request), "transport_error", None, None, ()),
        ]
        for failure, kind, status, wait, quota in failures:
            with self.subTest(failure=type(failure).__name__, status=status):
                client = ClaudeClient(FakeCreate(failure), claude_candidate(), self.redact)
                with self.assertRaises(ProviderError) as caught:
                    client.send(self.claude_request("R01"))
                error = caught.exception
                self.assertEqual(
                    (error.kind, error.status, error.retry_after_seconds, error.quota), (kind, status, wait, quota)
                )
                self.assertNotIn(SENTINEL_ANTHROPIC, error.detail)
                self.assertLessEqual(len(error.detail), DETAIL_LIMIT)

    def test_a_failure_that_names_a_local_file_is_recorded_without_its_place(self) -> None:
        """A missing file is a local error (no answer arrived and the HTTP stack raised nothing): its path is placed."""
        bundle = Path.home() / "certificates" / "bundle.pem"
        failure = FileNotFoundError(errno.ENOENT, "No such file or directory", str(bundle))
        with self.assertRaises(ProviderError) as caught:
            ClaudeClient(FakeCreate(failure), claude_candidate(), self.redact).send(self.claude_request("R01"))
        expected = f"FileNotFoundError: [Errno {errno.ENOENT}] No such file or directory: '{LOCAL_PATH}'"
        self.assertEqual((caught.exception.kind, caught.exception.detail), ("local_error", expected))

    def test_a_connection_error_is_a_transport_error_only_when_its_cause_is_one(self) -> None:
        """The anthropic SDK wraps whatever escapes httpx2's send in APIConnectionError; its cause decides."""
        request = httpx2.Request("POST", f"{CLAUDE_URL}/v1/messages")
        closed = RuntimeError("Cannot send a request, as the client has been closed.")
        causes: list[tuple[BaseException | None, str, str]] = [
            (None, "transport_error", "APIConnectionError: Connection error."),
            (httpx2.ConnectError("refused"), "transport_error", "APIConnectionError: Connection error."),
            (httpx2.RemoteProtocolError("closed early"), "transport_error", "APIConnectionError: Connection error."),
            (ConnectionResetError("reset"), "transport_error", "APIConnectionError: Connection error."),
            (TimeoutError("slow"), "timeout", "APIConnectionError: Connection error."),
            (closed, "local_error", f"RuntimeError: {closed}"),
            (TypeError("a bad argument"), "local_error", "TypeError: a bad argument"),
        ]
        for cause, kind, detail in causes:
            with self.subTest(cause=type(cause).__name__):
                failure = anthropic.APIConnectionError(request=request)
                failure.__cause__ = cause
                with self.assertRaises(ProviderError) as caught:
                    ClaudeClient(FakeCreate(failure), claude_candidate(), self.redact).send(self.claude_request("R01"))
                self.assertEqual((caught.exception.kind, caught.exception.detail), (kind, detail))

    def test_an_exception_raised_before_the_request_is_sent_is_a_local_error(self) -> None:
        for failure in (TypeError("unexpected keyword"), ValueError("bad value"), RuntimeError("no client")):
            with self.subTest(failure=type(failure).__name__):
                with self.assertRaises(ProviderError) as caught:
                    ClaudeClient(FakeCreate(failure), claude_candidate(), self.redact).send(self.claude_request("R01"))
                self.assertEqual(caught.exception.kind, "local_error")
        unreadable = anthropic.APIResponseValidationError(
            response=httpx2.Response(200, request=httpx2.Request("POST", f"{CLAUDE_URL}/v1/messages")), body={}
        )
        reply = ClaudeClient(FakeCreate(unreadable), claude_candidate(), self.redact).send(self.claude_request("R01"))
        self.assertTrue(reply.problems[0].startswith("the reply could not be read (APIResponseValidationError"))

    def test_the_sdk_sends_each_request_once_and_429_and_529_are_rate_limit_answers(self) -> None:
        answers = (
            (429, error_body("rate_limit_error", f"slow down {SENTINEL_ANTHROPIC}"), {"retry-after": "7"}, 7.0),
            (529, error_body("overloaded_error", "overloaded"), {"retry-after-ms": "2500"}, 2.5),
        )
        for status, body, headers, wait in answers:
            with self.subTest(status=status):
                seen: list[httpx2.Request] = []
                sdk = real_claude_sdk(
                    json_answer(body, status, headers), json_answer(message_body(text="{}")), seen=seen
                )
                client = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact)
                with self.assertRaises(ProviderError) as caught:
                    client.send(self.claude_request("S01"))
                error = caught.exception
                self.assertEqual((error.kind, error.status, error.retry_after_seconds), ("rate_limited", status, wait))
                self.assertEqual(len(seen), 1)  # the SDK sent it once: the harness sees and counts every answer
                self.assertNotIn(SENTINEL_ANTHROPIC, error.detail)

    def test_with_its_default_retries_the_sdk_would_hide_a_rate_limit_answer(self) -> None:
        """A control for max_retries=0: a client with the SDK's default retries answers a 429 by itself."""
        seen: list[httpx2.Request] = []
        busy = json_answer(error_body("rate_limit_error", "busy"), 429, {"retry-after-ms": "1"})
        transport = scripted_transport(busy, json_answer(message_body(text="{}")), seen=seen)
        with anthropic_environment():
            sdk = anthropic.Anthropic(
                api_key=SENTINEL_ANTHROPIC, base_url=CLAUDE_URL, http_client=httpx2.Client(transport=transport)
            )
        reply = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact).send(self.claude_request("S01"))
        self.assertEqual((len(seen), reply.text), (2, "{}"))

    def test_a_message_outside_the_contract_comes_back_with_its_problems(self) -> None:
        base = message_body(text="{}")
        server_tool = {"type": "server_tool_use", "id": "srvtoolu_test", "name": "web_search", "input": {}}
        cases: list[tuple[dict[str, Any], str]] = [
            ({**base, "content": {"a": 1}}, "the content is a JSON object, not a list"),
            (
                message_body(tool_uses=[("open_section", [1])]),
                "the input of tool_use block 1 is a list, not a JSON object",
            ),
            (message_body(tool_uses=[("", {})]), "tool_use block 1 has no name"),
            (
                {**base, "usage": {"input_tokens": "12", "output_tokens": 2}},
                "the input token count is text, not a count",
            ),
            (
                {**base, "content": [server_tool]},
                "content block 1 has the type server_tool_use, which this harness does not expect",
            ),
            (
                {**base, "content": [{"type": "novel_block"}]},
                "content block 1 has the type novel_block, which this harness does not expect",
            ),
            ({**base, "stop_reason": None}, "the reply holds no stop reason"),
        ]
        for body, problem in cases:
            with self.subTest(problem=problem):
                reply = self.through_sdk(json_answer(body))
                self.assertIn(problem, reply.problems)
                self.assertEqual(Grader().grade(self.case_file.case("R03"), reply).outcome, "malformed_reply")
        self.assertEqual(
            self.through_sdk(json_answer({**base, "usage": {"input_tokens": "12"}})).usage, Usage(None, None, None)
        )
        unreadable = self.through_sdk(raw_answer(b"{not json", "application/json"))
        self.assertTrue(unreadable.problems[0].startswith("the reply could not be read (JSONDecodeError"))
        self.assertEqual(
            self.through_sdk(raw_answer(b"<html>busy</html>", "text/html")).problems,
            ("the reply is text, not a message",),
        )


class ClaudeCredentialTest(ProviderTestCase):
    """Only the API key authenticates: every other credential source of the SDK holds a sentinel that must not apply."""

    def message_answer(self) -> Answer:
        return json_answer(message_body(text="{}"))

    def test_only_the_api_key_authenticates_whatever_else_the_environment_holds(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            seen: list[httpx2.Request] = []
            with anthropic_environment(other_credentials(Path(directory))):
                transport = scripted_transport(self.message_answer(), seen=seen)
                sdk = claude_sdk_client(
                    Secret(SENTINEL_ANTHROPIC), 60.0, http_client=httpx2.Client(transport=transport)
                )
                ClaudeClient(sdk.messages.create, claude_candidate(), self.redact).send(self.claude_request("S01"))
        self.assertEqual((sdk.api_key, sdk.auth_token, sdk.credentials), (SENTINEL_ANTHROPIC, None, None))
        request = seen[0]
        self.assertEqual((request.method, str(request.url)), ("POST", f"{CLAUDE_URL}/v1/messages"))
        self.assertEqual(request.headers.get("authorization"), f"Bearer {SENTINEL_ANTHROPIC}")
        self.assertNotIn("x-api-key", request.headers)
        self.assertNotIn("anthropic-beta", request.headers)
        wire = str(request.url) + json.dumps(dict(request.headers)) + request.content.decode()
        for other in OTHER_SENTINELS:
            self.assertNotIn(other, wire)

    def test_without_the_explicit_key_each_other_source_would_apply(self) -> None:
        """A control: given one at a time to a client built without an explicit key, each variable takes effect."""
        with tempfile.TemporaryDirectory() as directory:
            empty, profiles = Path(directory) / "empty", Path(directory) / "profiles"
            empty.mkdir()
            profiles.mkdir()
            write_profile(profiles, PROFILE_NAME, SENTINEL_PROFILE)
            sources = (
                ({"ANTHROPIC_API_KEY": SENTINEL_FROM_ENVIRONMENT}, empty, SENTINEL_FROM_ENVIRONMENT),
                ({"ANTHROPIC_AUTH_TOKEN": SENTINEL_BEARER}, empty, SENTINEL_BEARER),
                ({"ANTHROPIC_PROFILE": PROFILE_NAME}, profiles, SENTINEL_PROFILE),
            )
            for variables, config_dir, expected in sources:
                with self.subTest(source=next(iter(variables))):
                    seen: list[httpx2.Request] = []
                    with anthropic_environment({**variables, "ANTHROPIC_CONFIG_DIR": str(config_dir)}):
                        transport = scripted_transport(self.message_answer(), seen=seen)
                        sdk = anthropic.Anthropic(max_retries=0, http_client=httpx2.Client(transport=transport))
                        sdk.messages.create(
                            model="claude-test-model", max_tokens=16, messages=[{"role": "user", "content": "x"}]
                        )
                    self.assertEqual(seen[0].headers.get("authorization"), f"Bearer {expected}")
            federation = {
                "ANTHROPIC_IDENTITY_TOKEN": SENTINEL_IDENTITY,
                "ANTHROPIC_FEDERATION_RULE_ID": "fdrl_sentinel",
                "ANTHROPIC_ORGANIZATION_ID": "org-sentinel",
                "ANTHROPIC_CONFIG_DIR": str(empty),
            }
            with anthropic_environment(federation):
                federated = anthropic.Anthropic(
                    max_retries=0, http_client=httpx2.Client(transport=scripted_transport(self.message_answer()))
                )
            self.assertEqual((federated.api_key, federated.credentials is not None), (None, True))
            with anthropic_environment({"ANTHROPIC_BASE_URL": f"https://{SENTINEL_HOST}"}):
                elsewhere = anthropic.Anthropic(api_key=SENTINEL_ANTHROPIC, max_retries=0)
            self.assertEqual(elsewhere.base_url.host, SENTINEL_HOST)

    def test_custom_headers_in_the_environment_refuse_the_client(self) -> None:
        injected = {"ANTHROPIC_CUSTOM_HEADERS": f"X-Api-Key: {SENTINEL_HEADER}\nanthropic-beta: sentinel-beta"}
        with anthropic_environment(injected), self.assertRaises(RefusedEnvironmentError) as caught:
            claude_sdk_client(Secret(SENTINEL_ANTHROPIC), 60.0)
        self.assertIn("ANTHROPIC_CUSTOM_HEADERS is set", str(caught.exception))
        self.assertNotIn(SENTINEL_HEADER, str(caught.exception))
        # A control: a client built with the key but without that refusal sends the injected headers.
        seen: list[httpx2.Request] = []
        with anthropic_environment(injected):
            transport = scripted_transport(self.message_answer(), seen=seen)
            sdk = anthropic.Anthropic(
                api_key=SENTINEL_ANTHROPIC,
                base_url=CLAUDE_URL,
                max_retries=0,
                http_client=httpx2.Client(transport=transport),
            )
            sdk.messages.create(model="claude-test-model", max_tokens=16, messages=[{"role": "user", "content": "x"}])
        self.assertEqual(
            (seen[0].headers.get("x-api-key"), seen[0].headers.get("anthropic-beta")),
            (SENTINEL_HEADER, "sentinel-beta"),
        )

    def test_build_client_gives_the_sdk_the_key_the_pinned_base_url_and_no_retries(self) -> None:
        with anthropic_environment(), mock.patch("anthropic.Anthropic") as sdk:
            client = build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
        sdk.assert_called_once_with(
            api_key=SENTINEL_ANTHROPIC, base_url=CLAUDE_URL, timeout=300.0, max_retries=0, http_client=None
        )
        self.assertIsInstance(client, ClaudeClient)
        assert isinstance(client, ClaudeClient)
        client.close()  # the client holds the SDK client itself and closes it
        sdk.return_value.close.assert_called_once_with()


class ClaudeBuildClientTest(ProviderTestCase):
    """build_client as the live run calls it: through claude_sdk_client, the harness's own builder, whose SDK client
    runs over scripted_transport (a test double of the network)."""

    def through_transport(
        self, seen: list[httpx2.Request], *scripted: Answer
    ) -> contextlib.AbstractContextManager[Any]:
        """Patch the builder that build_client calls, so that the real one builds its client over scripted_transport."""
        real = providers.claude_sdk_client

        def build(key: Secret, timeout_seconds: float, *, answers: providers.AnswerLog | None = None, **_: Any) -> Any:
            transport = scripted_transport(*scripted, seen=seen)
            return real(key, timeout_seconds, http_client=httpx2.Client(transport=transport), answers=answers)

        return mock.patch.object(providers, "claude_sdk_client", side_effect=build)

    def test_the_live_client_sends_a_message_and_reads_the_model_identity_with_the_key_alone(self) -> None:
        info = {
            "type": "model",
            "id": "claude-test-model",
            "display_name": "Claude Test",
            "created_at": "2026-10-01T00:00:00Z",
            "lifecycle": "active",
        }
        seen: list[httpx2.Request] = []
        answers = (json_answer(message_body(text="{}")), json_answer(info))
        with (
            tempfile.TemporaryDirectory() as directory,
            anthropic_environment(other_credentials(Path(directory))),
            self.through_transport(seen, *answers) as builder,
        ):
            client = build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
            assert isinstance(client, ClaudeClient)
            reply = client.send(self.claude_request("S01"))
            identity = client.model_identity()
        builder.assert_called_once()
        self.assertEqual((builder.call_args.args[0].reveal(), builder.call_args.args[1]), (SENTINEL_ANTHROPIC, 300.0))
        self.assertEqual(
            (reply.text, identity["id"], identity["created_at"]), ("{}", "claude-test-model", info["created_at"])
        )
        self.assertEqual(
            [(request.method, request.url.path) for request in seen],
            [("POST", "/v1/messages"), ("GET", "/v1/models/claude-test-model")],
        )
        for request in seen:
            self.assertEqual(request.url.host, "api.anthropic.com")
            self.assertEqual(request.headers.get("authorization"), f"Bearer {SENTINEL_ANTHROPIC}")
            self.assertNotIn("x-api-key", request.headers)
            self.assertNotIn("anthropic-beta", request.headers)
            wire = str(request.url) + json.dumps(dict(request.headers)) + request.content.decode()
            for other in OTHER_SENTINELS:
                self.assertNotIn(other, wire)

    def test_custom_headers_in_the_environment_make_build_client_refuse_the_claude_client(self) -> None:
        injected = {"ANTHROPIC_CUSTOM_HEADERS": f"X-Api-Key: {SENTINEL_HEADER}\nanthropic-beta: sentinel-beta"}
        with anthropic_environment(injected), self.assertRaises(RefusedEnvironmentError) as caught:
            build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
        self.assertIn("ANTHROPIC_CUSTOM_HEADERS is set", str(caught.exception))
        self.assertNotIn(SENTINEL_HEADER, str(caught.exception))


class ClaudeBillingStopTest(ProviderTestCase):
    """An answer that the account cannot pay is a billing stop; every other rate-limit answer keeps its rule."""

    def failure(self, answer: Answer) -> ProviderError:
        sdk = real_claude_sdk(answer)
        with self.assertRaises(ProviderError) as caught:
            ClaudeClient(sdk.messages.create, claude_candidate(), self.redact).send(self.claude_request("S01"))
        return caught.exception

    def test_the_documented_fields_and_then_the_documented_message_make_a_billing_stop(self) -> None:
        no_credit = "Your credit balance is too low to access the Anthropic API. Please go to Plans and Billing."
        spend = error_body("rate_limit_error", f"over the limit {SENTINEL_ANTHROPIC}", "enforced_spend_limit_reached")
        stops: list[tuple[str, Answer, int, str]] = [
            ("spend limit", json_answer(spend, 429), 429, "the spend limit is reached (HTTP 429, error_code "),
            ("billing type", json_answer(error_body("billing_error", "x"), 402), 402, "billing blocks the request"),
            ("billing type, other status", json_answer(error_body("billing_error", "x"), 400), 400, "billing blocks"),
            (
                "status 402 alone",
                raw_answer_with(402, b"payment required"),
                402,
                "billing blocks the request (HTTP 402)",
            ),
            ("credit message", json_answer(error_body("invalid_request_error", no_credit), 400), 400, "the credit "),
            (
                "credit message, other spacing and case",
                raw_answer_with(400, b"your credit   balance\nis too low to access the anthropic api"),
                400,
                "the credit balance is too low (HTTP 400",
            ),
        ]
        for label, answer, status, cause in stops:
            with self.subTest(label):
                failure = self.failure(answer)
                self.assertEqual(
                    (failure.kind, failure.status, failure.retry_after_seconds), ("billing_stop", status, None)
                )
                self.assertTrue(failure.detail.startswith(cause), failure.detail)
                self.assertNotIn(SENTINEL_ANTHROPIC, failure.detail)
                self.assertLessEqual(len(failure.detail), DETAIL_LIMIT)

    def test_every_other_rate_limit_answer_and_client_error_keeps_its_rule(self) -> None:
        limits = (
            (429, error_body("rate_limit_error", "slow down"), {"retry-after": "7"}, ()),
            (
                429,
                error_body("rate_limit_error", "ramp", "ramp_limit_exceeded"),
                {"retry-after": "3"},
                ("ramp_limit_exceeded",),
            ),
            (529, error_body("overloaded_error", "overloaded"), None, ()),
        )
        for status, body, headers, quota in limits:
            with self.subTest(status=status, quota=quota):
                failure = self.failure(json_answer(body, status, headers))
                self.assertEqual((failure.kind, failure.status, failure.quota), ("rate_limited", status, quota))
        refused = self.failure(json_answer(error_body("invalid_request_error", "tools.0.input_schema: invalid"), 400))
        self.assertEqual((refused.kind, refused.status), ("client_error", 400))

    def test_the_sdk_raises_the_spend_limit_as_a_rate_limit_error_of_its_own_and_a_402_as_a_status_error(self) -> None:
        """How the answers arrive in anthropic 2.8.0: error_code and type read from the body, the class by status."""

        def send(answer: Answer) -> object:
            sdk = real_claude_sdk(answer)
            return sdk.messages.create(
                model="claude-test-model", max_tokens=16, messages=[{"role": "user", "content": "x"}]
            )

        spend = error_body("rate_limit_error", "over the limit", "enforced_spend_limit_reached")
        with self.assertRaises(anthropic.EnforcedSpendLimitReachedError) as spend_limit:
            send(json_answer(spend, 429))
        self.assertIsInstance(spend_limit.exception, anthropic.RateLimitError)
        self.assertEqual(spend_limit.exception.error_code, "enforced_spend_limit_reached")
        with self.assertRaises(anthropic.APIStatusError) as billing:
            send(json_answer(error_body("billing_error", "x"), 402))
        self.assertEqual((billing.exception.status_code, billing.exception.type), (402, "billing_error"))
        self.assertIsNotNone(claude_billing_stop(spend_limit.exception))
        self.assertIsNotNone(claude_billing_stop(billing.exception))

    def test_a_billing_stop_in_the_models_api_is_raised_as_one(self) -> None:
        sdk = real_claude_sdk(json_answer(error_body("billing_error", "x"), 402))
        client = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact, sdk.models.retrieve)
        with self.assertRaises(ProviderError) as caught:
            client.model_identity()
        self.assertEqual((caught.exception.kind, caught.exception.status), ("billing_stop", 402))


class ClaudeModelIdentityTest(ProviderTestCase):
    def test_the_models_api_gives_the_model_its_release_time_and_its_lifecycle(self) -> None:
        info = {
            "type": "model",
            "id": "claude-test-model",
            "display_name": "Claude Test",
            "created_at": "2026-10-01T00:00:00Z",
            "lifecycle": "active",
        }
        seen: list[httpx2.Request] = []
        sdk = real_claude_sdk(json_answer(info), seen=seen)
        identity = ClaudeClient(
            sdk.messages.create, claude_candidate(), self.redact, sdk.models.retrieve
        ).model_identity()
        expected = {
            "requested_model": "claude-test-model",
            "id": "claude-test-model",
            "display_name": "Claude Test",
            "lifecycle": "active",
            "created_at": "2026-10-01T00:00:00Z",
        }
        self.assertEqual(identity, expected)
        self.assertEqual((seen[0].method, seen[0].url.path), ("GET", "/v1/models/claude-test-model"))
        self.assertEqual(seen[0].headers.get("authorization"), f"Bearer {SENTINEL_ANTHROPIC}")

    def test_a_lookup_that_fails_raises_a_provider_error(self) -> None:
        missing = json_answer(error_body("not_found_error", "model: claude-test-model"), 404)
        sdk = real_claude_sdk(missing)
        client = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact, sdk.models.retrieve)
        with self.assertRaises(ProviderError) as caught:
            client.model_identity()
        self.assertEqual((caught.exception.kind, caught.exception.status), ("access_error", 404))
        with self.assertRaises(ProviderError):
            ClaudeClient(FakeCreate(), claude_candidate(), self.redact).model_identity()
        odd = ClaudeClient(FakeCreate(), claude_candidate(), self.redact, lambda model: {"id": model})
        with self.assertRaisesRegex(ProviderError, "not a model"):
            odd.model_identity()

    def test_a_release_time_without_a_zone_is_read_as_utc(self) -> None:
        info = ModelInfo.model_validate(
            {
                "type": "model",
                "id": "m",
                "display_name": "M",
                "created_at": "2026-10-01T08:30:00",
                "lifecycle": "active",
            }
        )
        identity = ClaudeClient(FakeCreate(), claude_candidate(), self.redact, lambda model: info).model_identity()
        self.assertEqual(identity["created_at"], "2026-10-01T08:30:00Z")


class RetryAfterTest(OfflineTestCase):
    def test_retry_after_headers_in_seconds_milliseconds_or_as_a_date(self) -> None:
        self.assertEqual(retry_after_from_headers(httpx2.Headers({"Retry-After": "7"})), 7.0)
        self.assertEqual(retry_after_from_headers(httpx2.Headers({"retry-after-ms": "1500"})), 1.5)
        dated = {"retry-after": "Fri, 20 Nov 2026 12:00:30 GMT", "date": "Fri, 20 Nov 2026 12:00:00 GMT"}
        self.assertEqual(retry_after_from_headers(httpx2.Headers(dated)), 30.0)
        past = {"retry-after": "Fri, 20 Nov 2026 11:59:00 GMT", "date": "Fri, 20 Nov 2026 12:00:00 GMT"}
        self.assertEqual(retry_after_from_headers(httpx2.Headers(past)), 0.0)
        for headers in (httpx2.Headers({}), httpx2.Headers({"retry-after": "soon"}), None):
            with self.subTest(headers=headers):
                self.assertIsNone(retry_after_from_headers(headers))
        self.assertIsNone(retry_after_from_headers(httpx2.Headers({"retry-after": "-3"})))

    def test_the_retry_delay_and_the_quota_names_of_a_google_error_body(self) -> None:
        self.assertEqual(retry_delay_from_body(GEMINI_QUOTA_ANSWER), 41.0)
        self.assertEqual(quota_names(GEMINI_QUOTA_ANSWER), ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier",))
        for body in ({}, {"error": {"details": "none"}}, ["not", "an", "object"], None):
            with self.subTest(body=body):
                self.assertIsNone(retry_delay_from_body(body))
                self.assertEqual(quota_names(body), ())

    def test_only_a_quota_name_that_states_a_tier_reports_one(self) -> None:
        self.assertEqual(reported_tier(["GenerateRequestsPerDayPerProjectPerModel-FreeTier"]), "free")
        self.assertEqual(reported_tier(["generate_content_free_tier_requests"]), "free")
        self.assertIsNone(reported_tier(["GenerateRequestsPerMinutePerProjectPerModel"]))
        self.assertIsNone(reported_tier(["enforced_spend_limit_reached"]))
        self.assertIsNone(reported_tier([]))


class GeminiClientTest(ProviderTestCase):
    def test_a_tool_request_declares_functions_with_json_schemas_and_names_the_tool_in_the_text(self) -> None:
        arguments = {"document_id": "DOC-0312", "section": "2"}
        generate = FakeGenerate(gemini_response(function_calls=[("open_section", arguments)]))
        case = self.case_file.case("R03")
        reply = GeminiClient(generate, gemini_candidate(), self.redact).send(build_request(self.case_file, case))
        call = generate.calls[0]
        # The case text names the tool in the same words as on the Claude route; no function-calling mode forces it.
        self.assertEqual(
            (call["model"], call["contents"]), ("gemini-test", f"{case.prompt}\n\nUse the open_section tool.")
        )
        config: genai_types.GenerateContentConfig = call["config"]
        self.assertIsNone(config.tool_config)
        self.assertIn(self.case_file.tool_instruction, str(config.system_instruction))
        self.assertEqual(config.max_output_tokens, 512)
        assert config.tools is not None and config.automatic_function_calling is not None
        tool = config.tools[0]
        assert isinstance(tool, genai_types.Tool)
        declarations = tool.function_declarations or []
        self.assertEqual([declaration.name for declaration in declarations], [t.name for t in TOOL_SETS["retrieval"]])
        self.assertEqual(declarations[1].parameters_json_schema, portable(TOOL_SETS["retrieval"][1].parameters))
        self.assertTrue(config.automatic_function_calling.disable)
        self.assertEqual(reply.tool_calls[0].name, "open_section")
        self.assertEqual(json.loads(reply.tool_calls[0].arguments), arguments)

    def test_a_structured_request_asks_for_json_and_thought_parts_are_skipped(self) -> None:
        generate = FakeGenerate(
            gemini_response(text='{"proposals": []}', thought="hidden reasoning", thoughts_tokens=40)
        )
        request = build_request(self.case_file, self.case_file.case("S13"))
        reply = GeminiClient(generate, gemini_candidate(), self.redact).send(request)
        config: genai_types.GenerateContentConfig = generate.calls[0]["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertEqual(config.response_json_schema, portable(OUTPUT_SCHEMAS["citation_proposals"]))
        self.assertEqual(reply.text, '{"proposals": []}')
        self.assertEqual(reply.usage, Usage(110, 65, 40))
        self.assertEqual((reply.model_version, reply.finish_reason), ("gemini-fake-001", "STOP"))

    def test_the_probe_bound_replaces_the_candidates_max_output_tokens(self) -> None:
        generate = FakeGenerate(gemini_response(function_calls=[("search_contracts", {})]))
        request = build_request(self.case_file, self.case_file.case("R05"), max_output_tokens=64)
        GeminiClient(generate, gemini_candidate(), self.redact).send(request)
        self.assertEqual(generate.calls[0]["config"].max_output_tokens, 64)

    def test_failures_map_to_kinds_and_their_detail_is_redacted(self) -> None:
        quota = {"error": {"code": 429, "message": f"quota for {SENTINEL_GEMINI}", "status": "RESOURCE_EXHAUSTED"}}
        failures: list[tuple[BaseException, str]] = [
            (genai_errors.ClientError(429, quota), "rate_limited"),
            (
                genai_errors.ServerError(500, {"error": {"code": 500, "message": "internal", "status": "INTERNAL"}}),
                "server_error",
            ),
            (
                genai_errors.ClientError(400, {"error": {"code": 400, "message": "bad", "status": "INVALID_ARGUMENT"}}),
                "client_error",
            ),
            (httpx2.ReadTimeout("timed out"), "timeout"),
            (httpx.ReadTimeout("timed out"), "timeout"),
            (httpx2.ConnectError("refused"), "transport_error"),
            (httpx.RemoteProtocolError("closed early"), "transport_error"),
            # Without an AnswerLog (a test double of the call) only the SDK's own reading errors are answers.
            (ValueError(f"a value near {SENTINEL_GEMINI}"), "local_error"),
            (RuntimeError("Cannot send a request, as the client has been closed."), "local_error"),
        ]
        for failure, kind in failures:
            with self.subTest(kind):
                client = GeminiClient(FakeGenerate(failure), gemini_candidate(), self.redact)
                with self.assertRaises(ProviderError) as caught:
                    client.send(build_request(self.case_file, self.case_file.case("S13")))
                self.assertEqual(caught.exception.kind, kind)
                self.assertNotIn(SENTINEL_GEMINI, caught.exception.detail)

    def test_request_options_are_checked_against_the_sdk_and_the_harness_fields(self) -> None:
        with self.assertRaises(ConfigError):
            GeminiClient(
                FakeGenerate(), gemini_candidate(request_options={"thinking_config": {"level": 1}}), self.redact
            )
        with self.assertRaisesRegex(ConfigError, "response_json_schema"):
            GeminiClient(FakeGenerate(), gemini_candidate(request_options={"response_json_schema": {}}), self.redact)
        GeminiClient(
            FakeGenerate(),
            gemini_candidate(request_options={"thinking_config": {"thinking_level": "LOW"}}),
            self.redact,
        )

    def send(self, *answers: Any) -> ModelReply:
        client = real_gemini_client(*answers, candidate=gemini_candidate(), redact=self.redact)
        return client.send(build_request(self.case_file, self.case_file.case("R03")))

    def test_a_rate_limit_answer_carries_its_retry_delay_and_the_quota_it_names(self) -> None:
        for headers, wait in ((None, 41.0), ({"retry-after": "17"}, 17.0)):
            with self.subTest(headers=headers), self.assertRaises(ProviderError) as caught:
                self.send(json_answer(GEMINI_QUOTA_ANSWER, 429, headers))
            failure = caught.exception
            self.assertEqual((failure.kind, failure.status, failure.retry_after_seconds), ("rate_limited", 429, wait))
            self.assertEqual(failure.quota, ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier",))
            self.assertNotIn(SENTINEL_GEMINI, failure.detail)

    def test_a_function_call_without_a_name_is_a_problem(self) -> None:
        parts = [{"functionCall": {"args": {"a": 1}}}]
        body = {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}]}
        reply = self.send(json_answer(body))
        self.assertEqual(reply.problems, ("function call 1 has no name",))
        self.assertEqual(reply.tool_calls, (ToolCall("", '{"a": 1}'),))

    def test_an_answer_the_sdk_cannot_read_comes_back_as_a_malformed_reply(self) -> None:
        listed_args = {
            "candidates": [{"content": {"parts": [{"functionCall": {"name": "open_section", "args": [1]}}]}}]
        }
        for answer, error in (
            (json_answer(listed_args), "ValidationError"),
            (raw_answer(b"{not json", "application/json"), "JSONDecodeError"),
        ):
            with self.subTest(error):
                reply = self.send(answer)
                self.assertEqual((reply.tool_calls, reply.text, reply.usage), ((), None, Usage(None, None, None)))
                self.assertEqual(len(reply.problems), 1)
                self.assertTrue(reply.problems[0].startswith(f"the reply could not be read ({error}"))
                self.assertNotIn(SENTINEL_GEMINI, reply.problems[0])

    def test_the_gemini_client_is_built_for_the_gemini_api_without_retries(self) -> None:
        with gemini_environment(), mock.patch("google.genai.Client") as sdk:
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 60.0, self.redact)
        options = sdk.call_args.kwargs["http_options"]
        self.assertEqual(sdk.call_args.kwargs["api_key"], SENTINEL_GEMINI)
        self.assertIs(sdk.call_args.kwargs["vertexai"], False)
        self.assertEqual((options.timeout, options.retry_options), (60000, None))
        self.assertEqual((options.base_url, options.api_version), ("https://generativelanguage.googleapis.com/", "v1"))
        debug = sdk.call_args.kwargs["debug_config"]
        self.assertEqual((debug.client_mode, debug.replays_directory, debug.replay_id), (None, None, None))
        for arguments in (options.client_args, options.async_client_args):
            self.assertIs(arguments["trust_env"], False)
            self.assertIs(arguments["follow_redirects"], False)  # the key never follows a redirect to another host
            self.assertIsInstance(arguments["verify"], ssl.SSLContext)
        self.assertNotIn("transport", options.client_args)  # only tests put a transport under the client
        self.assertIsInstance(client, GeminiClient)

    def test_automatic_continuation_is_off_and_no_candidate_may_turn_it_on(self) -> None:
        """google-genai 3.3.0 follows a CONTINUATION stop with requests of its own unless the config turns it off."""
        generate = FakeGenerate(gemini_response(function_calls=[("search_contracts", {})]))
        GeminiClient(generate, gemini_candidate(), self.redact).send(
            build_request(self.case_file, self.case_file.case("R05"))
        )
        self.assertIs(generate.calls[0]["config"].automatic_continuation, False)
        with self.assertRaisesRegex(ConfigError, "automatic_continuation"):
            GeminiClient(
                FakeGenerate(), gemini_candidate(request_options={"automatic_continuation": True}), self.redact
            )


class GeminiAnswerTest(ProviderTestCase):
    """How the Gemini client reads the answers that the real SDK parses from canned HTTP bodies."""

    def send(self, *answers: Answer, seen: list[httpx2.Request] | None = None) -> ModelReply:
        client = real_gemini_client(*answers, candidate=gemini_candidate(), redact=self.redact, seen=seen)
        return client.send(build_request(self.case_file, self.case_file.case("R03")))

    def test_an_answer_that_refuses_the_key_its_permission_or_the_model_is_an_access_error(self) -> None:
        for label, status, body in GEMINI_ACCESS_ANSWERS:
            with self.subTest(label), self.assertRaises(ProviderError) as caught:
                self.send(json_answer(body, status))
            self.assertEqual((caught.exception.kind, caught.exception.status), ("access_error", status))
        invalid = google_error(400, "INVALID_ARGUMENT", "Invalid JSON payload received.")
        with self.assertRaises(ProviderError) as caught:  # a request refused for its content stays a client error
            self.send(json_answer(invalid, 400))
        self.assertEqual((caught.exception.kind, caught.exception.status), ("client_error", 400))

    def test_a_redirect_is_an_access_error_on_either_route(self) -> None:
        """Neither API is documented to redirect, and a 3xx did not reach the model: the Gemini client stops at it
        (it never follows one), and a Claude 3xx that reaches the SDK, one without a Location, is read alike."""
        seen: list[httpx2.Request] = []
        with self.assertRaises(ProviderError) as caught:
            self.send(lambda: httpx2.Response(302, headers={"location": "https://elsewhere.invalid/"}), seen=seen)
        self.assertEqual((caught.exception.kind, caught.exception.status, len(seen)), ("access_error", 302, 1))
        claude = ClaudeClient.from_sdk(real_claude_sdk(lambda: httpx2.Response(303)), claude_candidate(), self.redact)
        with self.assertRaises(ProviderError) as refused:
            claude.send(self.claude_request("S01"))
        self.assertEqual((refused.exception.kind, refused.exception.status), ("access_error", 303))
        claude.close()

    def test_a_503_unavailable_is_a_rate_limit_answer_as_the_claude_apis_529_is(self) -> None:
        for headers, wait in ((None, None), ({"retry-after": "9"}, 9.0)):
            with self.subTest(headers=headers), self.assertRaises(ProviderError) as caught:
                self.send(json_answer(GEMINI_OVERLOADED_ANSWER, 503, headers))
            failure = caught.exception
            self.assertEqual((failure.kind, failure.status, failure.retry_after_seconds), ("rate_limited", 503, wait))
        internal = google_error(500, "INTERNAL", "An internal error has occurred.")
        with self.assertRaises(ProviderError) as caught:
            self.send(json_answer(internal, 500))
        self.assertEqual(caught.exception.kind, "server_error")

    def test_only_a_reply_that_finished_its_turn_is_read(self) -> None:
        """The Gemini route halts as the Claude route does: a complete function call that came with MAX_TOKENS or
        CONTINUATION, or with any other finish reason than STOP, fails its attempt unread; the usage still counts.

        The CONTINUATION reply carries its continuation token in its candidate, where google-genai 3.3.0 reads it, and
        a finished reply is scripted next: automatic continuation, were it on, would send a second request and
        return a merged STOP reply whose call passes."""
        call = [{"functionCall": {"name": "open_section", "args": VALID_TOOL_ARGUMENTS["open_section"]}}]
        usage = {"promptTokenCount": 700, "candidatesTokenCount": 30, "thoughtsTokenCount": 20}
        finished = {
            "candidates": [{"finishReason": "STOP", "index": 0, "content": {"role": "model", "parts": call}}],
            "usageMetadata": usage,
        }
        rows: tuple[tuple[str, list[dict[str, Any]] | None, str | None], ...] = (
            ("STOP", call, None),
            ("MAX_TOKENS", call, "max_tokens"),
            ("CONTINUATION", call, "max_tokens"),
            ("SAFETY", None, "unexpected_stop"),
            ("TOO_MANY_TOOL_CALLS", call, "unexpected_stop"),
            ("MALFORMED_FUNCTION_CALL", [], "unexpected_stop"),
            ("OTHER", call, "unexpected_stop"),
        )
        for finish, parts, outcome in rows:
            with self.subTest(finish=finish):
                candidate: dict[str, Any] = {"finishReason": finish, "index": 0}
                if parts is not None:
                    candidate["content"] = {"role": "model", "parts": parts}
                if finish == "CONTINUATION":
                    candidate["continuationToken"] = RESUME
                body: dict[str, Any] = {"candidates": [candidate], "usageMetadata": usage}
                seen: list[httpx2.Request] = []
                reply = self.send(json_answer(body), json_answer(finished), seen=seen)
                self.assertEqual(len(seen), 1)  # no automatic continuation follows a CONTINUATION stop
                self.assertEqual((reply.finish_reason, reply.usage, reply.problems), (finish, Usage(700, 50, 20), ()))
                verdict = Grader().grade(self.case_file.case("R03"), reply)
                if outcome is None:
                    self.assertEqual((reply.tool_calls[0].name, verdict.outcome), ("open_section", "valid"))
                    continue
                assert reply.halt is not None
                self.assertEqual((reply.halt.outcome, reply.tool_calls, reply.text), (outcome, (), None))
                self.assertIn(f"finish reason {finish}", reply.halt.reason)
                self.assertEqual((verdict.passed, verdict.outcome), (False, outcome))

    def test_a_blocked_prompt_halts_and_a_reply_without_a_finish_reason_or_a_candidate_is_malformed(self) -> None:
        blocked = {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}, "usageMetadata": {"promptTokenCount": 9}}
        reply = self.send(json_answer(blocked))
        assert reply.halt is not None
        self.assertEqual(
            (reply.halt.outcome, reply.finish_reason), ("unexpected_stop", "PROMPT_BLOCKED_PROHIBITED_CONTENT")
        )
        self.assertIn("block reason PROHIBITED_CONTENT", reply.halt.reason)
        call = [{"functionCall": {"name": "open_section", "args": VALID_TOOL_ARGUMENTS["open_section"]}}]
        unfinished = {"candidates": [{"content": {"role": "model", "parts": call}}]}
        reply = self.send(json_answer(unfinished))
        assert reply.halt is not None
        self.assertEqual(
            (reply.problems, reply.halt.outcome, reply.tool_calls),
            (("the reply holds no finish reason",), "unexpected_stop", ()),
        )
        self.assertEqual(Grader().grade(self.case_file.case("R03"), reply).outcome, "malformed_reply")
        empty = self.send(json_answer({"usageMetadata": {"promptTokenCount": 9}}))
        self.assertEqual((empty.problems, empty.halt), (("the reply holds no candidate",), None))

    def test_request_options_may_not_undo_a_pin_break_the_bound_or_let_another_model_answer(self) -> None:
        """A per-request http_options would override the pinned base URL, headers and retry options, a candidate_count
        above 1 would break the worst-case bound, and so on for every field that GEMINI_RESERVED_FIELDS lists."""
        values: dict[str, Any] = {
            "http_options": {"base_url": "https://elsewhere.invalid/", "retry_options": {"attempts": 3}},
            "should_return_http_response": True,
            "candidate_count": 3,
            "service_tier": "flex",
            "cached_content": "cachedContents/sentinel",
            "response_modalities": ["AUDIO"],
            "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": "sentinel"}}},
            "image_config": {"aspect_ratio": "1:1"},
            "routing_config": {"auto_mode": {}},
            "model_selection_config": {"feature_selection_preference": "PRIORITIZE_QUALITY"},
            "continuation_token": RESUME,
            "generation_output_config": {},
        }
        self.assertLessEqual(set(values), GEMINI_RESERVED_FIELDS)
        for name, value in values.items():
            candidate = gemini_candidate(request_options={name: value})
            with self.subTest(name), self.assertRaisesRegex(ConfigError, f"fields the harness controls: {name}"):
                check_request_options(candidate)
            with self.subTest(name), self.assertRaises(ConfigError):
                GeminiClient(FakeGenerate(), candidate, self.redact)
        self.assertLessEqual(GEMINI_RESERVED_FIELDS, set(genai_types.GenerateContentConfig.model_fields))


class ClaudeAnswerLogTest(ProviderTestCase):
    """The AnswerLog of the Claude route: an exception that the SDK lets escape raw after an answer arrived is an
    unreadable reply, charged at its bound; one raised before any answer is a local error."""

    def client(self, answer: Answer, seen: list[httpx2.Request], log: AnswerLog | None) -> ClaudeClient:
        transport = scripted_transport(answer, seen=seen)
        with anthropic_environment():
            sdk = claude_sdk_client(
                Secret(SENTINEL_ANTHROPIC), 60.0, http_client=httpx2.Client(transport=transport), answers=log
            )
        return ClaudeClient.from_sdk(sdk, claude_candidate(), self.redact, log)

    def test_a_body_that_arrived_but_cannot_be_parsed_is_an_unreadable_reply(self) -> None:
        bodies = {
            "UnicodeDecodeError": b'{"id": "msg_\xff", "type": "message", "content": []}',
            "RecursionError": b"[" * 100_000 + b"]" * 100_000,
        }
        for error, body in bodies.items():
            with self.subTest(error):
                seen: list[httpx2.Request] = []
                client = self.client(raw_answer(body, "application/json"), seen, AnswerLog())
                reply = client.send(self.claude_request("S01"))
                self.assertTrue(reply.problems[0].startswith(f"the reply could not be read ({error}"), reply.problems)
                self.assertEqual((reply.usage, len(seen)), (NO_USAGE, 1))  # answered once, charged at the bound
                self.assertEqual(Grader().grade(self.case_file.case("S01"), reply).outcome, "malformed_reply")
                with self.assertRaises(ProviderError) as caught:
                    client.model_identity()
                self.assertEqual(caught.exception.kind, "client_error")
                self.assertIn("the Models API answer could not be read", caught.exception.detail)
                # A control: without the AnswerLog the same exception would pass for a local error, never charged.
                bare = self.client(raw_answer(body, "application/json"), [], None)
                with self.assertRaises(ProviderError) as unread:
                    bare.send(self.claude_request("S01"))
                self.assertEqual(unread.exception.kind, "local_error")

    def test_the_log_is_a_response_hook_of_the_sdks_own_client_and_changes_nothing_that_is_sent(self) -> None:
        log = AnswerLog()
        with anthropic_environment():
            sdk = claude_sdk_client(Secret(SENTINEL_ANTHROPIC), 60.0, answers=log)
            plain = claude_sdk_client(Secret(SENTINEL_ANTHROPIC), 60.0)
        self.assertEqual(type(sdk._client), type(plain._client))  # the SDK built its own client, as without the log
        self.assertEqual(sdk._client.event_hooks, {"request": [], "response": [log.note]})
        self.assertEqual(plain._client.event_hooks, {"request": [], "response": []})
        sdk.close()
        plain.close()
        seen: list[httpx2.Request] = []
        client = self.client(json_answer(message_body(text="{}")), seen, log)
        self.assertEqual(client.send(self.claude_request("S01")).text, "{}")
        self.assertEqual(log.count(), 1)
        control: list[httpx2.Request] = []
        self.client(json_answer(message_body(text="{}")), control, None).send(self.claude_request("S01"))
        self.assertEqual(
            (seen[0].url, seen[0].content, sorted(seen[0].headers.items())),
            (control[0].url, control[0].content, sorted(control[0].headers.items())),
        )
