"""Both routes as the live run wires them: through build_client, the real SDK clients and the harness.

The real SDK clients run over transports that are test doubles of the network (scripted_transport,
answering_transport), so that the SDKs' own request building and response parsing meet canned HTTP
answers, shaped as the Gemini API reference and google-genai's own tests show them. No socket is
opened. Every key is a sentinel, and every variable of the environment that can reach a google-genai
client either holds a sentinel or is absent (gemini_environment). The built google-genai clients are
watched through weak references and their httpx2 clients only, so that no test keeps one alive: a
client that the harness let go is collected as in the live run.
"""

import contextlib
import gc
import inspect
import io
import json
import tempfile
import threading
import weakref
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import httpx2
from google import genai
from google.genai import types as genai_types

from .. import providers
from ..budget import Rates, SpendMeter, worst_case_cost
from ..cases import CLAUDE_STRICT, DEFAULT_CASES_PATH, PORTABLE, CaseFile, build_request, load_cases
from ..cli import main, process_main
from ..config import DEFAULT_CONFIG_PATH, load_config
from ..grading import Grader
from ..harness import Harness, Session
from ..keys import REDACTED, Redactor, Secret
from ..providers import (
    AnswerLog,
    ClaudeClient,
    GeminiClient,
    ProviderError,
    RefusedEnvironmentError,
    build_client,
    gemini_sdk_client,
)
from ..results import PREREGISTRATION_NAME
from ..schemas import OUTPUT_SCHEMAS, portable
from .fakes import (
    NAMED_TOOL,
    SENTINEL_ANTHROPIC,
    SENTINEL_GEMINI,
    VALID_OUTPUTS,
    VALID_TOOL_ARGUMENTS,
    Answer,
    CannedClient,
    FakeClock,
    OfflineTestCase,
    answering_transport,
    anthropic_environment,
    gemini_environment,
    json_answer,
    message_body,
    raw_answer,
    real_claude_sdk,
    real_gemini_sdk,
    scripted_transport,
)
from .test_providers import (
    GEMINI_ACCESS_ANSWERS,
    GEMINI_OVERLOADED_ANSWER,
    GEMINI_QUOTA_ANSWER,
    RESUME,
    claude_candidate,
    gemini_candidate,
)

GEMINI_HOST = "generativelanguage.googleapis.com"
CLOSED = "RuntimeError: Cannot send a request, as the client has been closed."
# The list prices of gemini-3.5-flash-lite and claude-haiku-5-5 (bakeoff.json), with which these tests cost answers.
GEMINI_RATES = Rates(0.30, 2.50)
CLAUDE_RATES = Rates(0.10, 0.50)
# Values that the other Google and Gemini variables hold; none may reach a request of the harness.
SENTINEL_GOOGLE_KEY = "sentinel-sentinel-google-value"
SENTINEL_ENVIRONMENT_KEY = "sentinel-sentinel-gemini-environment-value"
SENTINEL_HOST = "sentinel-endpoint.invalid"
SENTINEL_PROJECT = "sentinel-project-value"
SENTINEL_LOCATION = "sentinel-location-value"
SENTINEL_VERSION = "v9sentinel"
SENTINEL_REPLAY = "sentinel-replay-value"
SENTINEL_PROXY = "http://sentinel-proxy.invalid:3128"
# Values of the variables that only google-genai's generated client reads (google/genai/_gaos).
SENTINEL_GENERATED_KEY = "sentinel-sentinel-generated-key-value"
SENTINEL_ACCESS_TOKEN = "sentinel-sentinel-access-token-value"
SENTINEL_DEFAULT_HEADER = "sentinel-default-header-value"
SENTINEL_USER_PROJECT = "sentinel-user-project-value"
OTHER_SENTINELS = (
    SENTINEL_GOOGLE_KEY,
    SENTINEL_ENVIRONMENT_KEY,
    SENTINEL_HOST,
    SENTINEL_PROJECT,
    SENTINEL_LOCATION,
    SENTINEL_VERSION,
    SENTINEL_REPLAY,
    SENTINEL_GENERATED_KEY,
    SENTINEL_ACCESS_TOKEN,
    SENTINEL_DEFAULT_HEADER,
    SENTINEL_USER_PROJECT,
)
# An error page in Latin-1, as an intermediary could answer: google-genai cannot read it as JSON or as UTF-8.
LATIN1_PAGE = b"<html><body>Service indisponible, acc\xe8s refus\xe9</body></html>"
LATIN1_TYPE = "text/html; charset=ISO-8859-1"
MODEL_BODY: dict[str, Any] = {
    "name": "models/gemini-test",
    "version": "3.5",
    "displayName": "Gemini Test 3.5",
    "description": "A synthetic model of the tests.",
    "inputTokenLimit": 1048576,
    "outputTokenLimit": 65536,
    "supportedGenerationMethods": ["generateContent", "countTokens"],
    "temperature": 1,
    "maxTemperature": 2,
    "topP": 0.95,
    "topK": 64,
    "thinking": True,
}
SAFETY_RATINGS = [
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "probability": "HIGH", "blocked": True},
    {"category": "HARM_CATEGORY_HARASSMENT", "probability": "NEGLIGIBLE"},
]


def usage_body(prompt: int, candidates: int | None = None, thoughts: int | None = None) -> dict[str, Any]:
    """The usageMetadata of a Gemini answer: promptTokenCount, candidatesTokenCount and thoughtsTokenCount."""
    body: dict[str, Any] = {
        "promptTokenCount": prompt,
        "promptTokensDetails": [{"modality": "TEXT", "tokenCount": prompt}],
    }
    if candidates is not None:
        body["candidatesTokenCount"] = candidates
    if thoughts is not None:
        body["thoughtsTokenCount"] = thoughts
    body["totalTokenCount"] = prompt + (candidates or 0) + (thoughts or 0)
    return body


def answer_body(
    parts: list[dict[str, Any]] | None,
    finish: str,
    usage: dict[str, Any],
    *,
    ratings: bool = False,
    continuation: str | None = None,
) -> dict[str, Any]:
    """A generateContent answer with one candidate; parts None leaves the candidate without content.

    continuation, when given, is the candidate's continuationToken, where google-genai 3.3.0 reads it
    (Candidate.continuation_token, _extra_utils.should_continue_generation): with automatic continuation on, the SDK
    would follow such an answer by a request of its own.
    """
    candidate: dict[str, Any] = {"finishReason": finish, "index": 0}
    if parts is not None:
        candidate["content"] = {"parts": parts, "role": "model"} if parts else {"role": "model"}
    if ratings:
        candidate["safetyRatings"] = SAFETY_RATINGS
    if continuation is not None:
        candidate["continuationToken"] = continuation
    return {
        "candidates": [candidate],
        "usageMetadata": usage,
        "modelVersion": "gemini-test-001",
        "responseId": "response-of-the-test",
    }


def function_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A functionCall part, with the thoughtSignature that a Gemini 3 model sends with it."""
    return {"functionCall": {"name": name, "args": arguments}, "thoughtSignature": "c2lnbmF0dXJlLW9mLXRoZS10ZXN0"}


FUNCTION_CALL_BODY = answer_body(
    [function_call("open_section", VALID_TOOL_ARGUMENTS["open_section"])], "STOP", usage_body(812, 24, 32)
)
STRUCTURED_BODY = answer_body(
    [{"text": json.dumps(VALID_OUTPUTS["invoice_reading"])}], "STOP", usage_body(1460, 180, 96)
)
# A structured reply that the output bound cut: thinking took most of it, and the JSON document is unfinished.
MAX_TOKENS_BODY = answer_body(
    [{"text": '{"vendor_invoice_number": "77-1042", "vendor_id": "V-00'}], "MAX_TOKENS", usage_body(900, 16, 2032)
)
# A complete function call that came with CONTINUATION: generation was cut at the per-request bound, not finished. Its
# candidate carries a continuation token, so that automatic continuation, were it on, would send a second request.
CONTINUATION_BODY = answer_body(
    [function_call("open_section", VALID_TOOL_ARGUMENTS["open_section"])],
    "CONTINUATION",
    usage_body(812, 24, 32),
    continuation=RESUME,
)
# A tool reply whose thinking used the whole output bound: the candidate holds no part at all.
THOUGHTS_ONLY_MAX_TOKENS_BODY = answer_body([], "MAX_TOKENS", usage_body(700, None, 2048))
SAFETY_BODY = answer_body(None, "SAFETY", usage_body(640), ratings=True)
PROMPT_BLOCKED_BODY = {
    "promptFeedback": {"blockReason": "SAFETY", "safetyRatings": SAFETY_RATINGS},
    "usageMetadata": usage_body(640),
    "modelVersion": "gemini-test-001",
}
INVALID_ARGUMENT_BODY = {
    "error": {
        "code": 400,
        "message": "Invalid JSON payload received. Unknown name \"sentinel_field\" at 'generation_config'.",
        "status": "INVALID_ARGUMENT",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.BadRequest",
                "fieldViolations": [{"field": "generation_config", "description": "Unknown name"}],
            }
        ],
    }
}


def google_sentinels(directory: Path) -> dict[str, str]:
    """Every variable of google-genai 3.3.0 that could change a request's endpoint, credentials, headers or transport
    (the audit in the README), each with a sentinel; the TLS variables name files that do not exist."""
    return {
        "GOOGLE_API_KEY": SENTINEL_GOOGLE_KEY,
        "GEMINI_API_KEY": SENTINEL_ENVIRONMENT_KEY,
        "GOOGLE_GEMINI_BASE_URL": f"https://{SENTINEL_HOST}",
        "GOOGLE_VERTEX_BASE_URL": f"https://vertex.{SENTINEL_HOST}",
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_GENAI_USE_ENTERPRISE": "true",
        "GOOGLE_CLOUD_PROJECT": SENTINEL_PROJECT,
        "GOOGLE_CLOUD_LOCATION": SENTINEL_LOCATION,
        "GOOGLE_GENAI_API_VERSION": SENTINEL_VERSION,
        "GOOGLE_GENAI_CLIENT_MODE": "replay",
        "GOOGLE_GENAI_REPLAYS_DIRECTORY": str(directory / "replays"),
        "GOOGLE_GENAI_REPLAY_ID": SENTINEL_REPLAY,
        "GOOGLE_GENAI_HTTP_CLIENT": "httpx2",
        "GOOGLE_APPLICATION_CREDENTIALS": str(directory / "missing-credentials.json"),
        "GOOGLE_API_USE_CLIENT_CERTIFICATE": "true",
        "GOOGLE_API_USE_MTLS_ENDPOINT": "always",
        "SSL_CERT_FILE": str(directory / "missing-bundle.pem"),
        "SSL_CERT_DIR": str(directory / "missing-certificates"),
        "NO_PROXY": f"localhost,{SENTINEL_HOST}",
        "GOOGLE_GENAI_API_KEY": SENTINEL_GENERATED_KEY,
        "GOOGLE_GENAI_ACCESS_TOKEN": SENTINEL_ACCESS_TOKEN,
        "GOOGLE_GENAI_DEFAULT_HEADERS": json.dumps({"x-sentinel-header": SENTINEL_DEFAULT_HEADER}),
        "GOOGLE_GENAI_USER_PROJECT": SENTINEL_USER_PROJECT,
        "GOOGLE_GENAI_DEBUG": "1",
    }


def model_answer(request: httpx2.Request) -> httpx2.Response:
    """What models.get answers: the model that the path names after its API version."""
    name = "/".join(request.url.path.split("/")[2:])
    return httpx2.Response(200, json={**MODEL_BODY, "name": name, "displayName": f"Display of {name}"})


def valid_answer(request: httpx2.Request) -> httpx2.Response:
    """A schema-valid answer to any request of the harness: the named tool's call, or the response schema's document."""
    if request.method == "GET":
        return model_answer(request)
    body = json.loads(request.content)
    text = body["contents"][0]["parts"][0]["text"]
    named = NAMED_TOOL.search(text)
    if named is not None:
        parts = [function_call(named.group(1), VALID_TOOL_ARGUMENTS[named.group(1)])]
    else:
        schema = body["generationConfig"]["responseJsonSchema"]
        output = next(name for name, draft in OUTPUT_SCHEMAS.items() if portable(draft) == schema)
        parts = [{"text": json.dumps(VALID_OUTPUTS[output])}]
    return httpx2.Response(200, json=answer_body(parts, "STOP", usage_body(800, 40, 24)))


def wire(request: httpx2.Request) -> str:
    """Everything of a request that leaves the client: its URL, its headers and its body."""
    return str(request.url) + json.dumps(dict(request.headers)) + request.content.decode()


def http_client_of(sdk: genai.Client) -> Any:
    """The httpx2 client that a google-genai client owns (a private attribute, read by these tests only)."""
    return sdk._api_client._httpx_client


class LiveWiringTestCase(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)
        self.redact = Redactor([Secret(SENTINEL_GEMINI), Secret(SENTINEL_ANTHROPIC)])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # The built google-genai clients, watched without keeping them alive.
        self.sdk_refs: list[weakref.ref[genai.Client]] = []
        self.http_clients: list[Any] = []

    def case_file_with(self, *case_ids: str) -> CaseFile:
        return self.case_file.model_copy(update={"cases": tuple(self.case_file.case(case_id) for case_id in case_ids)})

    @contextlib.contextmanager
    def gemini_through(self, network: httpx2.BaseTransport) -> Iterator[mock.MagicMock]:
        """Patch the builder that build_client calls, so that the real one builds its client over network."""
        real = providers.gemini_sdk_client

        def build(key: Secret, timeout_seconds: float, *, answers: AnswerLog | None = None, **_: Any) -> genai.Client:
            sdk = real(key, timeout_seconds, answers=answers, transport=network)
            self.sdk_refs.append(weakref.ref(sdk))
            self.http_clients.append(http_client_of(sdk))
            return sdk

        with mock.patch.object(providers, "gemini_sdk_client", side_effect=build) as builder:
            yield builder

    def request(self, case_id: str) -> Any:
        return build_request(self.case_file, self.case_file.case(case_id))


class GeminiLiveWiringTest(LiveWiringTestCase):
    def test_the_live_client_outlives_build_client_and_reaches_the_gemini_api_with_the_key_alone(self) -> None:
        """gc.collect() between build_client and the first send: the client that build_client returned still sends,
        and the lookup and the request reach the Gemini API with the sentinel key and no other credential."""
        seen: list[httpx2.Request] = []
        transport = scripted_transport(json_answer(MODEL_BODY), json_answer(FUNCTION_CALL_BODY), seen=seen)
        with gemini_environment(google_sentinels(self.root)), self.gemini_through(transport) as builder:
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
            gc.collect()
            identity = client.model_identity() if isinstance(client, GeminiClient) else {}
            reply = client.send(self.request("R03"))
        builder.assert_called_once()
        self.assertEqual((builder.call_args.args[0].reveal(), builder.call_args.args[1]), (SENTINEL_GEMINI, 300.0))
        self.assertEqual(
            identity,
            {
                "requested_model": "gemini-test",
                "name": "models/gemini-test",
                "version": "3.5",
                "display_name": "Gemini Test 3.5",
            },
        )
        self.assertEqual(reply.tool_calls[0].name, "open_section")
        self.assertTrue(Grader().grade(self.case_file.case("R03"), reply).passed)
        self.assertEqual(
            [(request.method, request.url.path) for request in seen],
            [("GET", "/v1/models/gemini-test"), ("POST", "/v1/models/gemini-test:generateContent")],
        )
        for request in seen:
            self.assertEqual((request.url.scheme, request.url.host), ("https", GEMINI_HOST))
            self.assertEqual(request.headers.get("x-goog-api-key"), SENTINEL_GEMINI)
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("x-goog-user-project", request.headers)
            self.assertNotIn("x-sentinel-header", request.headers)
            for other in OTHER_SENTINELS:
                self.assertNotIn(other, wire(request))
        (sdk_ref,) = self.sdk_refs
        sdk = sdk_ref()
        assert sdk is not None  # the route client still holds it
        # The generated client, the only reader of GOOGLE_GENAI_API_KEY, _ACCESS_TOKEN, _DEFAULT_HEADERS, _USER_PROJECT
        # and _DEBUG, is never built: the lookup and the request go through the SDK's own API client.
        self.assertIsNone(sdk._nextgen_client_instance)
        providers.close_client(client)

    def test_the_client_holds_its_sdk_client_until_it_is_closed(self) -> None:
        with gemini_environment(), self.gemini_through(answering_transport(valid_answer)):
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        gc.collect()
        (sdk_ref,), (http_client,) = self.sdk_refs, self.http_clients
        self.assertIsNotNone(sdk_ref())  # the route client holds the google-genai client itself
        self.assertFalse(http_client.is_closed)
        assert isinstance(client, GeminiClient)
        client.close()
        self.assertTrue(http_client.is_closed)
        with self.assertRaises(ProviderError) as caught:
            client.send(self.request("R03"))
        self.assertEqual((caught.exception.kind, caught.exception.detail), ("local_error", CLOSED))
        client.close()  # closing twice is harmless
        del client
        gc.collect()
        self.assertIsNone(sdk_ref())  # nothing else held it

    def test_holding_only_a_bound_method_lets_the_sdk_close_its_http_client(self) -> None:
        """A control for the client lifetime: the wiring of the live run of 2026-11-21 kept only the bound method
        models.generate_content, and google-genai's Client.__del__ closed the HTTP client that the method uses."""
        sdk = real_gemini_sdk(answering_transport(valid_answer))
        generate = sdk.models.generate_content
        del sdk
        gc.collect()
        with self.assertRaisesRegex(RuntimeError, "the client has been closed"):
            generate(model="gemini-test", contents="Use the open_section tool.")

    def test_without_the_pins_each_variable_would_change_the_request(self) -> None:
        """A control for the audit: given one at a time to a client built without the harness's pins, each variable
        takes effect, while gemini_sdk_client keeps every request as it is."""

        def plain(variables: dict[str, str], seen: list[httpx2.Request]) -> genai.Client:
            with gemini_environment(variables):
                return genai.Client(
                    api_key=None if "GOOGLE_API_KEY" in variables else SENTINEL_GEMINI,
                    vertexai=False,
                    http_options=genai_types.HttpOptions(
                        client_args={"transport": answering_transport(valid_answer, seen)}
                    ),
                )

        cases: list[tuple[str, dict[str, str], Callable[[httpx2.Request], object], object]] = [
            ("base URL", {"GOOGLE_GEMINI_BASE_URL": f"https://{SENTINEL_HOST}"}, lambda r: r.url.host, SENTINEL_HOST),
            (
                "API version",
                {"GOOGLE_GENAI_API_VERSION": SENTINEL_VERSION},
                lambda r: r.url.path.split("/")[1],
                SENTINEL_VERSION,
            ),
            (
                "key",
                {"GOOGLE_API_KEY": SENTINEL_GOOGLE_KEY},
                lambda r: r.headers["x-goog-api-key"],
                SENTINEL_GOOGLE_KEY,
            ),
        ]
        for label, variables, read, expected in cases:
            with self.subTest(label):
                seen: list[httpx2.Request] = []
                held = plain(variables, seen)  # held, or Client.__del__ would close its HTTP client
                held.models.get(model="gemini-test")
                self.assertEqual(read(seen[0]), expected)
                pinned: list[httpx2.Request] = []
                with gemini_environment(variables):
                    sdk = gemini_sdk_client(
                        Secret(SENTINEL_GEMINI), 60.0, transport=answering_transport(valid_answer, pinned)
                    )
                sdk.models.get(model="gemini-test")
                self.assertEqual(
                    (pinned[0].url.host, pinned[0].url.path, pinned[0].headers["x-goog-api-key"]),
                    (GEMINI_HOST, "/v1/models/gemini-test", SENTINEL_GEMINI),
                )
        replaying = plain({"GOOGLE_GENAI_CLIENT_MODE": "replay"}, [])
        self.assertEqual(type(replaying._api_client).__name__, "ReplayApiClient")
        missing = {"SSL_CERT_FILE": str(self.root / "missing-bundle.pem")}
        with self.assertRaises(OSError):
            plain(missing, [])  # the SDK would read the bundle that the variable names
        with gemini_environment(missing):
            gemini_sdk_client(Secret(SENTINEL_GEMINI), 60.0, transport=answering_transport(valid_answer))

    def test_variables_that_cannot_be_pinned_refuse_the_client(self) -> None:
        refused = (
            {"GOOGLE_GENAI_HTTP_CLIENT": "httpx"},
            {"GOOGLE_GENAI_HTTP_CLIENT": " HTTPX "},
            {"HTTPS_PROXY": SENTINEL_PROXY},
            {"http_proxy": SENTINEL_PROXY},
            {"ALL_PROXY": SENTINEL_PROXY},
        )
        for variables in refused:
            with self.subTest(variables=variables):
                with gemini_environment(variables), self.assertRaises(RefusedEnvironmentError) as caught:
                    build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
                self.assertIn(next(iter(variables)).upper(), str(caught.exception))
                self.assertNotIn("sentinel-proxy", str(caught.exception))
        for variables in (
            {"GOOGLE_GENAI_HTTP_CLIENT": "httpx2"},
            {"GOOGLE_GENAI_HTTP_CLIENT": "auto"},
            {"NO_PROXY": "*"},
        ):
            with self.subTest(variables=variables), gemini_environment(variables):
                gemini_sdk_client(Secret(SENTINEL_GEMINI), 60.0, transport=answering_transport(valid_answer))

    def test_the_client_ignores_the_proxy_settings_of_the_system(self) -> None:
        """trust_env=False: a proxy that the system settings name (urllib's getproxies falls back on them on macOS) is
        not mounted; a control shows that the SDK's own client would mount it."""
        system = {"https": SENTINEL_PROXY}
        with gemini_environment(), mock.patch("httpx2._utils.getproxies", return_value=system):
            pinned = gemini_sdk_client(Secret(SENTINEL_GEMINI), 60.0)
            plain = genai.Client(api_key=SENTINEL_GEMINI, vertexai=False)
        self.assertEqual(http_client_of(pinned)._mounts, {})
        self.assertNotEqual(http_client_of(plain)._mounts, {})
        self.assertIs(http_client_of(pinned).trust_env, False)
        pinned.close()
        plain.close()

    def test_the_closed_client_of_the_live_run_is_a_local_error(self) -> None:
        """The live run's failure replayed through the real google-genai client over a closed transport: a local error,
        never charged, that ends the case phase at once with the reason, so that the gate verdicts read incomplete."""
        seen: list[httpx2.Request] = []
        log = AnswerLog()
        sdk = real_gemini_sdk(answering_transport(valid_answer, seen), log)
        client = GeminiClient.from_sdk(sdk, gemini_candidate(), self.redact, log)
        sdk.close()
        with self.assertRaises(ProviderError) as caught:
            client.send(self.request("R03"))
        self.assertEqual((caught.exception.kind, caught.exception.detail), ("local_error", CLOSED))
        harness, _ = self.harness(self.case_file_with("R03", "S01", "R05"))
        meter = SpendMeter(1.0)
        session = Session(client, meter, GEMINI_RATES, self.redact, 512, lambda _line: None, PORTABLE)
        phase = harness.run_cases(session)
        self.assertEqual(phase.status, "error")
        assert phase.error is not None
        self.assertIn("a local error ended the case phase at R03", phase.error)
        self.assertIn(CLOSED, phase.error)
        (case,) = phase.cases
        self.assertEqual((case.attempts, case.local_error, case.measured), ((), CLOSED, False))
        self.assertEqual((meter.committed_usd(), seen), (0.0, []))
        self.assertEqual(phase.report, ("R03 NOT MEASURED (local error) after 0 attempt(s), last outcome none, 0 ms",))

    def harness(self, case_file: CaseFile) -> tuple[Harness, FakeClock]:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        clock = FakeClock()
        harness = Harness(case_file, Grader(), config.gate, config.sustained_rate, config.rate_limits, clock.runtime())
        return harness, clock

    def test_answer_bodies_are_graded_and_costed_as_the_readme_says(self) -> None:
        """Each body is the first answer of its case and a valid one the second: the first attempt is graded on its
        content, its finish reason recorded, and costed from promptTokenCount, candidatesTokenCount and
        thoughtsTokenCount; a 429 uses no attempt and a 400 is a client error, neither charged."""
        rows: list[tuple[str, str, dict[str, Any], int, str, str | None, tuple[int, int, int | None]]] = [
            ("function call", "R03", FUNCTION_CALL_BODY, 200, "valid", "STOP", (812, 56, 32)),
            ("structured JSON", "S01", STRUCTURED_BODY, 200, "valid", "STOP", (1460, 276, 96)),
            ("cut at MAX_TOKENS", "S01", MAX_TOKENS_BODY, 200, "max_tokens", "MAX_TOKENS", (900, 2048, 2032)),
            (
                "thinking used the bound",
                "R03",
                THOUGHTS_ONLY_MAX_TOKENS_BODY,
                200,
                "max_tokens",
                "MAX_TOKENS",
                (700, 2048, 2048),
            ),
            (
                "a complete call cut at CONTINUATION",
                "R03",
                CONTINUATION_BODY,
                200,
                "max_tokens",
                "CONTINUATION",
                (812, 56, 32),
            ),
            ("safety block", "R03", SAFETY_BODY, 200, "unexpected_stop", "SAFETY", (640, 0, None)),
            (
                "prompt blocked",
                "R03",
                PROMPT_BLOCKED_BODY,
                200,
                "unexpected_stop",
                "PROMPT_BLOCKED_SAFETY",
                (640, 0, None),
            ),
        ]
        for label, case_id, body, status, outcome, finish, tokens in rows:
            with self.subTest(label):
                seen: list[httpx2.Request] = []
                transport = first_then_valid(json_answer(body, status), seen)
                phase, meter = self.run_case(case_id, transport)
                (case,) = phase.cases
                first = case.attempts[0]
                self.assertEqual((first.outcome, first.finish_reason, first.reply_received), (outcome, finish, True))
                self.assertEqual((first.input_tokens, first.output_tokens, first.reasoning_tokens), tokens)
                self.assertTrue(first.usage_reported)
                self.assertAlmostEqual(first.cost_usd, GEMINI_RATES.cost(tokens[0], tokens[1]))
                if outcome != "valid":
                    self.assertEqual((first.tool_calls, first.output_excerpt), ((), None))  # halted: never read
                    self.assertEqual(case.attempts[1].outcome, "valid")
                    self.assertIn("Your previous reply was rejected", seen[1].content.decode())
                    self.assertEqual(len(seen), 2)  # one request per attempt: no automatic continuation
                self.assertTrue(case.passed)
                self.assertAlmostEqual(meter.committed_usd(), sum(attempt.cost_usd for attempt in case.attempts))
        with self.subTest("429 RESOURCE_EXHAUSTED"):
            transport = first_then_valid(json_answer(GEMINI_QUOTA_ANSWER, 429))
            phase, meter = self.run_case("R03", transport)
            (case,) = phase.cases
            self.assertEqual(([attempt.outcome for attempt in case.attempts], case.passed), (["valid"], True))
            (event,) = case.rate_limit_events
            self.assertEqual((event.status, event.retry_after_seconds, event.waited_seconds), (429, 41.0, 41.0))
            self.assertEqual(event.quota, ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier",))
            self.assertAlmostEqual(meter.committed_usd(), case.attempts[0].cost_usd)  # the 429 cost nothing
        with self.subTest("503 UNAVAILABLE"):
            transport = first_then_valid(json_answer(GEMINI_OVERLOADED_ANSWER, 503))
            phase, meter = self.run_case("R03", transport)
            (case,) = phase.cases
            self.assertEqual(([attempt.outcome for attempt in case.attempts], case.passed), (["valid"], True))
            (event,) = case.rate_limit_events
            self.assertEqual((event.status, event.retry_after_seconds, event.waited_seconds), (503, None, 5.0))
            self.assertAlmostEqual(meter.committed_usd(), case.attempts[0].cost_usd)  # the 503 cost nothing
        with self.subTest("400 INVALID_ARGUMENT"):
            transport = first_then_valid(json_answer(INVALID_ARGUMENT_BODY, 400))
            phase, meter = self.run_case("R03", transport)
            (case,) = phase.cases
            first = case.attempts[0]
            self.assertEqual((first.outcome, first.reply_received, first.cost_usd), ("client_error", False, 0.0))
            self.assertIn("INVALID_ARGUMENT", first.reason)
            self.assertNotIn(SENTINEL_GEMINI, first.reason)
            self.assertEqual(case.attempts[1].outcome, "valid")

    def run_case(self, case_id: str, transport: httpx2.BaseTransport, *more: str) -> tuple[Any, SpendMeter]:
        with gemini_environment(), self.gemini_through(transport):
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        gc.collect()
        harness, _ = self.harness(self.case_file_with(case_id, *more))
        meter = SpendMeter(1.0)
        phase = harness.run_cases(Session(client, meter, GEMINI_RATES, self.redact, 512, lambda _line: None, PORTABLE))
        providers.close_client(client)
        return phase, meter

    def test_an_exception_after_an_answer_arrived_is_an_unreadable_reply_and_before_it_a_local_error(self) -> None:
        """The AnswerLog tells them apart: the same TypeError is an answer that could not be read (charged at its
        bound) when the SDK raised it while it read the answer, and a local error when it raised it while it built
        the request, before anything was sent."""
        for target, answered in (
            ("google.genai.models._GenerateContentResponse_from_mldev", True),
            ("google.genai.models._GenerateContentParameters_to_mldev", False),
        ):
            with self.subTest(answered=answered):
                seen: list[httpx2.Request] = []
                log = AnswerLog()
                sdk = real_gemini_sdk(answering_transport(valid_answer, seen), log)
                client = GeminiClient.from_sdk(sdk, gemini_candidate(), self.redact, log)
                with mock.patch(target, side_effect=TypeError(f"an odd shape near {SENTINEL_GEMINI}")):
                    if answered:
                        reply = client.send(self.request("R03"))
                        self.assertTrue(reply.problems[0].startswith("the reply could not be read (TypeError"))
                        self.assertEqual((reply.usage.input_tokens, len(seen)), (None, 1))  # charged at the bound
                        self.assertNotIn(SENTINEL_GEMINI, reply.problems[0])
                    else:
                        with self.assertRaises(ProviderError) as caught:
                            client.send(self.request("R03"))
                        self.assertEqual((caught.exception.kind, len(seen)), ("local_error", 0))
                        self.assertIn(REDACTED, caught.exception.detail)
                client.close()

    def test_build_client_gives_the_live_client_its_answer_log(self) -> None:
        """Through build_client: a TypeError that the SDK raises while it reads an answer that arrived is an answer
        that could not be read, charged at its bound, never an uncharged local error; the httpx2 client that the SDK
        owns carries the AnswerLog's hook."""
        seen: list[httpx2.Request] = []
        with gemini_environment(), self.gemini_through(answering_transport(valid_answer, seen)):
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        gc.collect()
        (http_client,) = self.http_clients
        (hook,) = http_client.event_hooks["response"]
        self.assertIsInstance(getattr(hook, "__self__", None), AnswerLog)
        harness, _ = self.harness(self.case_file_with("R03"))
        meter = SpendMeter(1.0)
        session = Session(client, meter, GEMINI_RATES, self.redact, 512, lambda _line: None, PORTABLE)
        odd = TypeError(f"an odd shape near {SENTINEL_GEMINI}")
        with mock.patch("google.genai.models._GenerateContentResponse_from_mldev", side_effect=odd):
            phase = harness.run_cases(session)
        providers.close_client(client)
        (case,) = phase.cases
        worst = worst_case_cost(self.request("R03"), GEMINI_RATES, 512)
        self.assertEqual((phase.status, case.measured, len(case.attempts), len(seen)), ("complete", True, 2, 2))
        for attempt in case.attempts:
            self.assertEqual(
                (attempt.outcome, attempt.reply_received, attempt.usage_reported), ("malformed_reply", True, False)
            )
            self.assertIn("the reply could not be read (TypeError", attempt.reason)
            self.assertNotIn(SENTINEL_GEMINI, attempt.reason)
            self.assertGreaterEqual(attempt.cost_usd, worst)  # at its bound; the retry carries a note and bounds more
        self.assertAlmostEqual(case.attempts[0].cost_usd, worst)
        self.assertAlmostEqual(meter.committed_usd(), sum(attempt.cost_usd for attempt in case.attempts))

    def test_an_access_error_of_a_request_ends_the_case_phase_unmeasured_and_uncharged(self) -> None:
        """Every answer that refuses the key, its permission or the model, through build_client and the harness: the
        case phase ends at once with status error, nothing is charged, and the verdict reads incomplete."""
        for label, status, body in GEMINI_ACCESS_ANSWERS:
            with self.subTest(label):
                self.sdk_refs.clear()
                self.http_clients.clear()
                seen: list[httpx2.Request] = []
                phase, meter = self.run_case("R03", scripted_transport(json_answer(body, status), seen=seen), "R05")
                self.assertEqual(phase.status, "error")
                assert phase.error is not None
                self.assertIn("an access error ended the case phase at R03", phase.error)
                (case,) = phase.cases
                self.assertEqual((case.attempts, case.measured, meter.committed_usd(), len(seen)), ((), False, 0.0, 1))
                self.assertIn(str(status), case.access_error or "")
                self.assertNotIn(SENTINEL_GEMINI, phase.error)

    def test_an_error_answer_whose_body_is_not_utf8_is_classified_by_its_status(self) -> None:
        """google-genai 3.3.0 catches only JSONDecodeError around the body of an error answer, so a Latin-1 page
        escapes raw as a UnicodeDecodeError after the answer arrived. Through build_client it is still classified by
        its status, for a request and for the lookup alike, never as an unreadable reply charged at its bound: a 503
        or 429 is a rate-limit answer with its Retry-After, a 403 an access error, a 502 a server error."""
        rows: tuple[tuple[int, dict[str, str], str, float | None], ...] = (
            (503, {"retry-after": "7"}, "rate_limited", 7.0),
            (429, {}, "rate_limited", None),
            (403, {}, "access_error", None),
            (502, {}, "server_error", None),
        )
        for status, headers, kind, wait in rows:
            with self.subTest(status=status):
                self.sdk_refs.clear()
                self.http_clients.clear()
                seen: list[httpx2.Request] = []
                transport = scripted_transport(latin1_answer(status, headers), seen=seen)
                with gemini_environment(), self.gemini_through(transport):
                    client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
                gc.collect()
                assert isinstance(client, GeminiClient)
                with self.assertRaises(ProviderError) as caught:
                    client.send(self.request("R03"))
                failure = caught.exception
                self.assertEqual((failure.kind, failure.status, failure.retry_after_seconds), (kind, status, wait))
                self.assertIn("UnicodeDecodeError", failure.detail)
                with self.assertRaises(ProviderError) as lookup:
                    client.model_identity()
                self.assertEqual((lookup.exception.kind, lookup.exception.status), (kind, status))
                self.assertEqual(len(seen), 2)
                client.close()
        with self.subTest("the harness waits a 503 out"):
            phase, meter = self.run_case("R03", first_then_valid(latin1_answer(503, {"retry-after": "7"})))
            (case,) = phase.cases
            self.assertEqual(([attempt.outcome for attempt in case.attempts], case.passed), (["valid"], True))
            (event,) = case.rate_limit_events
            self.assertEqual((event.status, event.retry_after_seconds, event.waited_seconds), (503, 7.0, 7.0))
            self.assertAlmostEqual(meter.committed_usd(), case.attempts[0].cost_usd)  # the 503 cost nothing
        with self.subTest("the harness ends the case phase at a 403"):
            seen = []
            phase, meter = self.run_case("R03", scripted_transport(latin1_answer(403), seen=seen), "R05")
            self.assertEqual(phase.status, "error")
            assert phase.error is not None
            self.assertIn("an access error ended the case phase at R03", phase.error)
            (case,) = phase.cases
            self.assertEqual((case.attempts, case.measured, meter.committed_usd(), len(seen)), ((), False, 0.0, 1))

    def test_an_error_answer_whose_status_is_not_a_string_is_classified_by_its_http_status(self) -> None:
        """google-genai passes the body's status field through unchanged. An object or a list there, which the Gemini
        API does not send, counts as no google.rpc status: through build_client the answer is classified by its HTTP
        status alone, for a request and for the lookup alike, and no TypeError escapes the ProviderError contract."""
        rows: tuple[tuple[int, dict[str, Any], str], ...] = (
            (500, {"error": {"code": 500, "message": "m", "status": {"code": "INTERNAL"}}}, "server_error"),
            (429, {"error": {"code": 429, "message": "m", "status": ["RESOURCE_EXHAUSTED"]}}, "rate_limited"),
            (403, {"error": {"code": 403, "message": "m", "status": {"code": "PERMISSION_DENIED"}}}, "access_error"),
            (400, {"error": {"code": 400, "message": "m", "status": ["INVALID_ARGUMENT"]}}, "client_error"),
            (500, {"status": ["RESOURCE_EXHAUSTED"], "message": "m"}, "server_error"),
        )
        for status, body, kind in rows:
            with self.subTest(status=status, body=body):
                self.sdk_refs.clear()
                self.http_clients.clear()
                seen: list[httpx2.Request] = []
                transport = scripted_transport(json_answer(body, status), seen=seen)
                with gemini_environment(), self.gemini_through(transport):
                    client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
                gc.collect()
                assert isinstance(client, GeminiClient)
                with self.assertRaises(ProviderError) as caught:
                    client.send(self.request("R03"))
                self.assertEqual((caught.exception.kind, caught.exception.status), (kind, status))
                with self.assertRaises(ProviderError) as lookup:
                    client.model_identity()
                self.assertEqual((lookup.exception.kind, lookup.exception.status), (kind, status))
                self.assertEqual(len(seen), 2)
                client.close()
        with self.subTest("the harness records the case and settles its reservation"):
            body = {"error": {"code": 500, "message": "m", "status": {"code": "INTERNAL"}}}
            phase, meter = self.run_case("R03", first_then_valid(json_answer(body, 500)))
            self.assertEqual(phase.status, "complete")
            (case,) = phase.cases
            self.assertEqual([attempt.outcome for attempt in case.attempts][-1], "valid")
            self.assertAlmostEqual(meter.committed_usd(), sum(attempt.cost_usd for attempt in case.attempts))

    def test_a_redirect_is_never_followed_and_is_an_access_error(self) -> None:
        """google-genai would follow a redirect, and httpx2 drops only the Authorization header on one to another
        host, so the x-goog-api-key header would go along (the control). The client that build_client builds stops at
        the redirect: the key never leaves the Gemini API's host, and the redirect is an access error, for a request
        and for the lookup alike, which then refuses its candidate before any paid request."""
        elsewhere = f"https://{SENTINEL_HOST}/v1/models/gemini-test:generateContent"

        def answer(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == GEMINI_HOST:
                return httpx2.Response(307, headers={"location": elsewhere})
            return valid_answer(request)

        seen: list[httpx2.Request] = []
        with gemini_environment(), self.gemini_through(answering_transport(answer, seen)):
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        assert isinstance(client, GeminiClient)
        with self.assertRaises(ProviderError) as caught:
            client.send(self.request("R03"))
        self.assertEqual((caught.exception.kind, caught.exception.status), ("access_error", 307))
        with self.assertRaises(ProviderError) as lookup:
            client.model_identity()
        self.assertEqual((lookup.exception.kind, lookup.exception.status), ("access_error", 307))
        self.assertEqual({request.url.host for request in seen}, {GEMINI_HOST})
        client.close()
        followed: list[httpx2.Request] = []
        with gemini_environment():
            plain = genai.Client(
                api_key=SENTINEL_GEMINI,
                vertexai=False,
                http_options=genai_types.HttpOptions(client_args={"transport": answering_transport(answer, followed)}),
            )
        plain.models.generate_content(model="gemini-test", contents="Use the open_section tool.")
        self.assertEqual([request.url.host for request in followed], [GEMINI_HOST, SENTINEL_HOST])
        self.assertEqual(followed[1].headers["x-goog-api-key"], SENTINEL_GEMINI)  # the key went along
        plain.close()

    def test_a_probe_whose_replies_halt_at_the_bound_records_why(self) -> None:
        """A Gemini probe whose replies all think past the probe's output bound, through build_client: the record
        counts them by cause and keeps the first one's reason, which names the finish reason MAX_TOKENS."""
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        settings = config.sustained_rate.model_copy(update={"concurrency": 1, "max_requests": 4})
        clock = FakeClock()

        def halting(request: httpx2.Request) -> httpx2.Response:
            clock.advance(5.0)
            return httpx2.Response(200, json=THOUGHTS_ONLY_MAX_TOKENS_BODY)

        with gemini_environment(), self.gemini_through(answering_transport(halting)):
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        harness = Harness(self.case_file, Grader(), config.gate, settings, config.rate_limits, clock.runtime())
        session = Session(client, SpendMeter(None), GEMINI_RATES, self.redact, 512, lambda _line: None, PORTABLE)
        phase = harness.measure_sustained_rate(session)
        providers.close_client(client)
        rate = phase.rate
        assert rate is not None and rate.first_unusable is not None
        self.assertEqual((phase.status, rate.completed, rate.unusable, rate.failed), ("complete", 0, 4, 0))
        self.assertEqual((rate.unusable_by_kind, rate.failures_by_kind), ({"max_tokens": 4}, {}))
        self.assertEqual((rate.first_unusable["kind"], rate.first_unusable["at_seconds"]), ("max_tokens", 0.0))
        self.assertIn("finish reason MAX_TOKENS", str(rate.first_unusable["reason"]))
        self.assertFalse(rate.meets_threshold)

    def test_the_probe_workers_share_the_one_live_client(self) -> None:
        """The shipped probe settings, 10 workers and at most 40 requests, on one client that build_client built: each
        worker sends from a thread of its own through the same google-genai client, and every reply is usable."""
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        settings = config.sustained_rate
        clock = FakeClock()
        barrier = threading.Barrier(settings.concurrency, timeout=10)
        threads: list[int] = []
        lock = threading.Lock()

        def answer(request: httpx2.Request) -> httpx2.Response:
            with lock:
                first = threading.get_ident() not in threads
                threads.append(threading.get_ident())
            if first:
                barrier.wait()  # every worker has a request in flight before any reply
            clock.advance(1.0)
            return valid_answer(request)

        seen: list[httpx2.Request] = []
        with gemini_environment(), self.gemini_through(answering_transport(answer, seen)) as builder:
            client = build_client(gemini_candidate(), Secret(SENTINEL_GEMINI), 300.0, self.redact)
        gc.collect()
        harness = Harness(self.case_file, Grader(), config.gate, settings, config.rate_limits, clock.runtime())
        session = Session(client, SpendMeter(None), GEMINI_RATES, self.redact, 512, lambda _line: None, PORTABLE)
        phase = harness.measure_sustained_rate(session)
        self.assertEqual(phase.status, "complete", phase.error)
        rate = phase.rate
        assert rate is not None
        self.assertEqual((rate.completed, rate.failed, rate.failures_by_kind, rate.first_failure), (40, 0, {}, None))
        self.assertEqual((rate.ended_by, rate.elapsed_seconds, rate.sustained_rpm), ("request_budget", 40.0, 20.0))
        builder.assert_called_once()
        self.assertEqual((len(seen), len(set(threads))), (40, settings.concurrency))
        (http_client,) = self.http_clients
        self.assertFalse(http_client.is_closed)
        providers.close_client(client)
        self.assertTrue(http_client.is_closed)


def latin1_answer(status: int, headers: dict[str, str] | None = None) -> Answer:
    """A canned error answer whose body is LATIN1_PAGE, a Latin-1 page that is neither JSON nor UTF-8."""
    return lambda: httpx2.Response(
        status, content=LATIN1_PAGE, headers={"content-type": LATIN1_TYPE, **(headers or {})}
    )


def first_then_valid(first: Answer, seen: list[httpx2.Request] | None = None) -> httpx2.MockTransport:
    """Test double of the network: the first request gets first, every later one valid_answer."""
    answered: list[bool] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        if not answered:
            answered.append(True)
            return first()
        return valid_answer(request)

    return answering_transport(answer, seen)


class ClaudeLiveWiringTest(LiveWiringTestCase):
    def test_the_live_claude_client_holds_its_sdk_client_and_closes_it(self) -> None:
        seen: list[httpx2.Request] = []
        real = providers.claude_sdk_client
        built: list[weakref.ref[Any]] = []

        def build(key: Secret, timeout_seconds: float, *, answers: AnswerLog | None = None, **_: Any) -> Any:
            transport = scripted_transport(json_answer(message_body(text="{}")), seen=seen)
            sdk = real(key, timeout_seconds, http_client=httpx2.Client(transport=transport), answers=answers)
            built.append(weakref.ref(sdk))
            return sdk

        with anthropic_environment(), mock.patch.object(providers, "claude_sdk_client", side_effect=build):
            client = build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
        gc.collect()
        (sdk_ref,) = built
        sdk = sdk_ref()
        assert sdk is not None and isinstance(client, ClaudeClient)
        request = build_request(self.case_file, self.case_file.case("S01"), style=CLAUDE_STRICT)
        self.assertEqual(client.send(request).text, "{}")
        self.assertFalse(sdk.is_closed())
        client.close()
        self.assertTrue(sdk.is_closed())
        with self.assertRaises(ProviderError) as caught:
            client.send(request)
        self.assertEqual((caught.exception.kind, caught.exception.detail), ("local_error", CLOSED))
        self.assertEqual(len(seen), 1)
        del sdk, client, caught  # the exception's context holds the SDK's frames
        gc.collect()
        self.assertIsNone(sdk_ref())

    def test_an_answer_that_the_sdk_cannot_parse_is_charged_at_its_bound_through_build_client(self) -> None:
        """A 200 application/json body that is not UTF-8, or JSON nested too deep, arrived and may have been billed:
        through build_client and the harness each attempt is a malformed reply charged at its bound, never an
        uncharged local error that ends the phase."""
        real = providers.claude_sdk_client
        bodies = {
            "UnicodeDecodeError": b'{"type": "message", "content": [{"type": "text", "text": "\xff"}]}',
            "RecursionError": b"[" * 100_000 + b"]" * 100_000,
        }
        for error, body in bodies.items():
            with self.subTest(error):
                seen: list[httpx2.Request] = []

                def build(key: Secret, timeout_seconds: float, *, answers: AnswerLog | None = None, **_: Any) -> Any:
                    transport = scripted_transport(raw_answer(body, "application/json"), seen=seen)  # noqa: B023
                    return real(key, timeout_seconds, http_client=httpx2.Client(transport=transport), answers=answers)

                with anthropic_environment(), mock.patch.object(providers, "claude_sdk_client", side_effect=build):
                    client = build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
                gc.collect()
                case_file = self.case_file_with("S01")
                config, _ = load_config(DEFAULT_CONFIG_PATH)
                clock = FakeClock()
                harness = Harness(
                    case_file, Grader(), config.gate, config.sustained_rate, config.rate_limits, clock.runtime()
                )
                meter = SpendMeter(1.0)
                session = Session(client, meter, CLAUDE_RATES, self.redact, 512, lambda _line: None, CLAUDE_STRICT)
                phase = harness.run_cases(session)
                providers.close_client(client)
                (case,) = phase.cases
                worst = worst_case_cost(
                    build_request(case_file, case_file.case("S01"), style=CLAUDE_STRICT), CLAUDE_RATES, 512
                )
                self.assertEqual(
                    (phase.status, case.local_error, case.measured, len(seen)), ("complete", None, True, 2)
                )
                for attempt in case.attempts:
                    self.assertEqual((attempt.outcome, attempt.usage_reported), ("malformed_reply", False))
                    self.assertIn(f"the reply could not be read ({error}", attempt.reason)
                self.assertAlmostEqual(case.attempts[0].cost_usd, worst)
                self.assertGreater(meter.committed_usd(), worst)  # both attempts at their bounds

    def test_a_body_that_breaks_off_inside_the_sdk_send_is_charged_at_its_bound_through_build_client(self) -> None:
        """The anthropic SDK reads a body that is not streamed inside httpx2's send and wraps whatever escapes that read
        in APIConnectionError. A 200 answer whose body breaks off after its first chunk arrived and may have been
        billed: through build_client and the harness each attempt is a malformed reply charged at its bound, never an
        uncharged local error that ends the phase, and the same answer to the lookup leaves the identity unread."""
        real = providers.claude_sdk_client

        class BrokenBody(httpx2.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                yield b'{"type": "mess'
                raise RuntimeError("the body broke off")

        def broken() -> httpx2.Response:
            return httpx2.Response(200, stream=BrokenBody(), headers={"content-type": "application/json"})

        seen: list[httpx2.Request] = []

        def build(key: Secret, timeout_seconds: float, *, answers: AnswerLog | None = None, **_: Any) -> Any:
            transport = scripted_transport(broken, seen=seen)
            return real(key, timeout_seconds, http_client=httpx2.Client(transport=transport), answers=answers)

        with anthropic_environment(), mock.patch.object(providers, "claude_sdk_client", side_effect=build):
            client = build_client(claude_candidate(), Secret(SENTINEL_ANTHROPIC), 300.0, self.redact)
        gc.collect()
        assert isinstance(client, ClaudeClient)
        with self.assertRaises(ProviderError) as lookup:
            client.model_identity()
        self.assertEqual(lookup.exception.kind, "client_error")
        self.assertIn("the Models API answer could not be read (RuntimeError", lookup.exception.detail)
        case_file = self.case_file_with("S01")
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        clock = FakeClock()
        harness = Harness(case_file, Grader(), config.gate, config.sustained_rate, config.rate_limits, clock.runtime())
        meter = SpendMeter(1.0)
        session = Session(client, meter, CLAUDE_RATES, self.redact, 512, lambda _line: None, CLAUDE_STRICT)
        phase = harness.run_cases(session)
        providers.close_client(client)
        (case,) = phase.cases
        worst = worst_case_cost(build_request(case_file, case_file.case("S01"), style=CLAUDE_STRICT), CLAUDE_RATES, 512)
        self.assertEqual((phase.status, case.local_error, case.measured, len(seen)), ("complete", None, True, 3))
        for attempt in case.attempts:
            self.assertEqual((attempt.outcome, attempt.usage_reported), ("malformed_reply", False))
            self.assertIn("the reply could not be read (RuntimeError", attempt.reason)
        self.assertAlmostEqual(case.attempts[0].cost_usd, worst)
        self.assertGreater(meter.committed_usd(), worst)  # both attempts at their bounds

    def test_a_closed_claude_client_is_a_local_error_that_the_sdk_wrapped(self) -> None:
        seen: list[httpx2.Request] = []
        sdk = real_claude_sdk(json_answer(message_body(text="{}")), seen=seen)
        client = ClaudeClient.from_sdk(sdk, claude_candidate(), self.redact)
        sdk.close()
        request = build_request(self.case_file, self.case_file.case("S01"), style=CLAUDE_STRICT)
        with self.assertRaises(ProviderError) as caught:
            client.send(request)
        self.assertEqual((caught.exception.kind, caught.exception.detail, seen), ("local_error", CLOSED, []))
        with self.assertRaises(ProviderError) as lookup:
            client.model_identity()
        self.assertEqual(lookup.exception.kind, "local_error")


class LiveWiringCliTest(LiveWiringTestCase):
    """The command line with its own client factory, build_client, whose google-genai clients run over a transport that
    is a test double of the network."""

    def setUp(self) -> None:
        super().setUp()
        self.out_dir = self.root / "run"
        self.config_path = self.root / "bakeoff.json"
        document: dict[str, Any] = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        document["sustained_rate"].update({"window_seconds": 20.0, "concurrency": 2, "max_requests": 6})
        self.config_path.write_text(json.dumps(document), encoding="utf-8")
        self.clock = FakeClock()

    def cli(self, *arguments: str, **options: Any) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        code = main(
            [*arguments[:1], "--config", str(self.config_path), "--out-dir", str(self.out_dir), *arguments[1:]],
            environ={"GEMINI_API_KEY": SENTINEL_GEMINI, "ANTHROPIC_API_KEY": SENTINEL_ANTHROPIC},
            runtime=self.clock.runtime(),
            stdout=out,
            stderr=err,
            **options,
        )
        return code, out.getvalue(), err.getvalue()

    def result(self, candidate_id: str) -> dict[str, Any]:
        document: dict[str, Any] = json.loads((self.out_dir / f"{candidate_id}.json").read_text(encoding="utf-8"))
        return document

    def test_gemini_candidates_run_end_to_end_through_build_client(self) -> None:
        """No client factory is given, so the run builds every client with build_client: a client built elsewhere
        would miss the patched builder. Each candidate's lookup and requests go through its one live client, which
        the run closes when the candidate is done."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        seen: list[httpx2.Request] = []
        with (
            gemini_environment(google_sentinels(self.root)),
            self.gemini_through(answering_transport(valid_answer, seen)) as builder,
        ):
            code, out, err = self.cli(
                "run", "--candidate", "gemini-3-5-flash-lite", "--candidate", "gemini-3-1-flash-lite"
            )
        self.assertEqual(code, 0, out + err)
        self.assertEqual(builder.call_count, 2)
        self.assertEqual({call.args[0].reveal() for call in builder.call_args_list}, {SENTINEL_GEMINI})
        for candidate_id, model in (
            ("gemini-3-5-flash-lite", "gemini-3.5-flash-lite"),
            ("gemini-3-1-flash-lite", "gemini-3.1-flash-lite"),
        ):
            document = self.result(candidate_id)
            summary = document["summary"]
            self.assertEqual((document["status"], summary["passes"], summary["pass_gate"]), ("complete", 50, "pass"))
            self.assertEqual((summary["local_error"], summary["cases_not_measured_local_error"]), (None, 0))
            identity = document["model_identity"]
            self.assertEqual(
                (identity["name"], identity["version"], identity["error"]), (f"models/{model}", "3.5", None)
            )
            self.assertIn(f"[{candidate_id}] model identity read: models/{model}, version 3.5", out)
            self.assertEqual(document["sustained_rate"]["ended_by"], "request_budget")
        paths = [request.url.path for request in seen]
        self.assertEqual(paths.count("/v1/models/gemini-3.5-flash-lite"), 1)
        self.assertEqual(paths.count("/v1/models/gemini-3.5-flash-lite:generateContent"), 50 + 6)
        for request in seen:
            self.assertEqual((request.url.host, request.headers["x-goog-api-key"]), (GEMINI_HOST, SENTINEL_GEMINI))
            for other in OTHER_SENTINELS:
                self.assertNotIn(other, wire(request))
        self.assertTrue(all(http_client.is_closed for http_client in self.http_clients))
        self.assertTrue((self.out_dir / PREREGISTRATION_NAME).exists())
        for entry in (main, process_main):  # the command line's own factory is build_client itself, nothing in between
            self.assertIs(inspect.signature(entry).parameters["client_factory"].default, build_client)

    def test_a_local_error_ends_its_candidate_and_the_run_goes_on(self) -> None:
        """A Gemini candidate whose client is closed already (the live run's failure): its result reads error with the
        reason, nothing is charged, its verdicts read incomplete, and the next candidate still runs."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        clients: list[GeminiClient] = []

        def factory(candidate: Any, key: Secret, timeout: float, redact: Redactor) -> Any:
            if candidate.provider != "gemini_api":
                return CannedClient(self.clock)
            log = AnswerLog()
            sdk = real_gemini_sdk(answering_transport(valid_answer), log)
            client = GeminiClient.from_sdk(sdk, candidate, redact, log)
            sdk.close()
            clients.append(client)
            return client

        code, out, err = self.cli(
            "run", "--candidate", "gemini-3-5-flash-lite", "--candidate", "claude-haiku-5-5", client_factory=factory
        )
        self.assertEqual(code, 1, out + err)
        document = self.result("gemini-3-5-flash-lite")
        summary = document["summary"]
        self.assertEqual(document["status"], "error")
        self.assertIn("a local error ended the case phase at", document["error"])
        self.assertIn(CLOSED, document["error"])
        self.assertEqual(
            (summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete",) * 3
        )
        self.assertEqual((summary["cost_usd"], summary["cases_not_measured_local_error"]), (0.0, 1))
        self.assertEqual((summary["cases_run"], summary["cases_not_run"], summary["local_error"]), (1, 49, CLOSED))
        self.assertIsNone(document["sustained_rate"])
        self.assertIn("NOT MEASURED (local error)", out)
        self.assertEqual(document["model_identity"]["error"], f"ProviderError: local_error: {CLOSED}")
        self.assertEqual(self.result("claude-haiku-5-5")["status"], "complete")

    def test_a_lookup_that_the_api_refuses_refuses_its_candidate_before_any_paid_request(self) -> None:
        """The free models.get meets an answer that refuses the key, its permission or the model: the candidate is
        refused before its marker, no generateContent request is sent, no result is written, and the next candidate
        still runs. Before this rule such a candidate sent 126 requests and read fail on every gate at cost 0."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        refused, other = "gemini-3-5-flash-lite", "gemini-3-1-flash-lite"
        for label, status, body in GEMINI_ACCESS_ANSWERS:
            with self.subTest(label):
                self.http_clients.clear()
                seen: list[httpx2.Request] = []

                def answer(request: httpx2.Request) -> httpx2.Response:
                    if "gemini-3.5-flash-lite" in request.url.path:
                        return httpx2.Response(status, json=body)  # noqa: B023
                    return valid_answer(request)

                first = label == GEMINI_ACCESS_ANSWERS[0][0]  # the first run also runs the other candidate
                candidates = ("--candidate", refused, "--candidate", other) if first else ("--candidate", refused)
                with gemini_environment(), self.gemini_through(answering_transport(answer, seen)):
                    code, out, err = self.cli("run", *candidates)
                self.assertEqual(code, 1, out + err)
                self.assertIn(f"[{refused}] refused: its Models API lookup failed with access_error", out)
                self.assertNotIn(SENTINEL_GEMINI, out + err)
                self.assertFalse((self.out_dir / f"{refused}.json").exists())
                self.assertFalse((self.out_dir / f".{refused}.started").exists())
                refused_paths = [request.url.path for request in seen if "gemini-3.5-flash-lite" in request.url.path]
                self.assertEqual(refused_paths, ["/v1/models/gemini-3.5-flash-lite"])  # the lookup alone
                self.assertTrue(self.http_clients[0].is_closed)
        self.assertEqual(self.result(other)["status"], "complete")

    def test_a_lookup_that_cannot_reach_the_api_refuses_its_candidate(self) -> None:
        """A machine that reaches the Gemini API only through a proxy, which the client ignores, or a lookup that times
        out: the lookup fails with a transport error or a timeout, and the candidate is refused before its marker, so
        that no paid request is charged at its bound for a connection that was never made. The lookup's error is
        printed, which is its only record, since no result is written (the identity lookup rule)."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        failures: tuple[tuple[str, Callable[[httpx2.Request], Exception]], ...] = (
            ("transport_error", lambda request: httpx2.ConnectError("[Errno 65] No route to host", request=request)),
            ("timeout", lambda request: httpx2.ReadTimeout("The read operation timed out", request=request)),
        )
        for kind, failure in failures:
            with self.subTest(kind):
                attempts: list[str] = []

                def unreachable(request: httpx2.Request) -> httpx2.Response:
                    attempts.append(request.url.path)  # noqa: B023
                    raise failure(request)  # noqa: B023

                with gemini_environment(), self.gemini_through(httpx2.MockTransport(unreachable)):
                    code, out, err = self.cli("run", "--candidate", "gemini-3-5-flash-lite")
                self.assertEqual(code, 1, out + err)
                self.assertIn(f"[gemini-3-5-flash-lite] model identity not read: ProviderError: {kind}: ", out)
                self.assertIn(
                    f"[gemini-3-5-flash-lite] refused: its Models API lookup failed with {kind}, so the API could not "
                    "be reached",
                    out,
                )
                self.assertNotIn(SENTINEL_GEMINI, out + err)
                self.assertEqual(attempts, ["/v1/models/gemini-3.5-flash-lite"])
                self.assertEqual(list(self.out_dir.glob("*gemini-3-5-flash-lite*")), [])  # no marker and no result

    def test_a_variable_that_cannot_be_pinned_refuses_its_candidate_before_its_marker(self) -> None:
        """A proxy variable or a GOOGLE_GENAI_HTTP_CLIENT other than httpx2 left in the shell refuses the Gemini client
        before any SDK client exists: nothing is sent, no marker or result is written, and once the variable is unset
        the candidate runs into the same directory."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        seen: list[httpx2.Request] = []
        refused = (
            ({"HTTPS_PROXY": SENTINEL_PROXY}, "HTTPS_PROXY is set"),
            ({"GOOGLE_GENAI_HTTP_CLIENT": "httpx"}, "GOOGLE_GENAI_HTTP_CLIENT selects another HTTP library"),
        )
        for variables, reason in refused:
            with self.subTest(variables=variables):
                with gemini_environment(variables), self.gemini_through(answering_transport(valid_answer, seen)):
                    code, out, err = self.cli("run", "--candidate", "gemini-3-5-flash-lite")
                self.assertEqual(code, 1, out + err)
                self.assertIn(
                    "[gemini-3-5-flash-lite] refused: its client could not be built (RefusedEnvironmentError: "
                    + reason,
                    out,
                )
                self.assertEqual((seen, list(self.out_dir.glob("*gemini-3-5-flash-lite*"))), ([], []))
        with gemini_environment(), self.gemini_through(answering_transport(valid_answer, seen)):
            code, out, err = self.cli("run", "--candidate", "gemini-3-5-flash-lite")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.result("gemini-3-5-flash-lite")["status"], "complete")

    def test_an_access_error_of_a_request_ends_its_candidate_and_the_run_goes_on(self) -> None:
        """The lookup succeeds, but generateContent answers 403 PERMISSION_DENIED: the candidate's result reads error,
        nothing is charged, its verdicts read incomplete, and the next candidate still runs."""
        code, _, err = self.cli("preregister")
        self.assertEqual(code, 0, err)
        denied = GEMINI_ACCESS_ANSWERS[2][2]

        def answer(request: httpx2.Request) -> httpx2.Response:
            if request.method == "POST" and "gemini-3.5-flash-lite" in request.url.path:
                return httpx2.Response(403, json=denied)
            return valid_answer(request)

        with gemini_environment(), self.gemini_through(answering_transport(answer)):
            code, out, err = self.cli(
                "run", "--candidate", "gemini-3-5-flash-lite", "--candidate", "gemini-3-1-flash-lite"
            )
        self.assertEqual(code, 1, out + err)
        document = self.result("gemini-3-5-flash-lite")
        summary = document["summary"]
        self.assertEqual(document["status"], "error")
        self.assertIn("an access error ended the case phase at", document["error"])
        self.assertEqual(
            (summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete",) * 3
        )
        self.assertEqual(
            (summary["cost_usd"], summary["cases_not_measured_access_error"], summary["cases_run"]), (0.0, 1, 1)
        )
        self.assertIn("PERMISSION_DENIED", summary["access_error"])
        self.assertEqual(document["model_identity"]["error"], None)
        self.assertIn("NOT MEASURED (access error)", out)
        self.assertEqual(self.result("gemini-3-1-flash-lite")["status"], "complete")
        self.assertTrue(all(http_client.is_closed for http_client in self.http_clients))
