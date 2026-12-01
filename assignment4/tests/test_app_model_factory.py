"""The provider-neutral model factory: routes from configuration, meters and the append-only trace.

The provider is the StubProvider test double; no test calls a provider. The checks T-LLM-03 and
T-EVAL-06 are integration tests on the Compose stack; these tests implement their offline parts
(ADR 0040, item 5), and the Compose runs remain their evidence.
"""

from __future__ import annotations

import ast
import json
import tempfile
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import app_path

from app_doubles import TEST_BUILD_ID, FailingSink, MemorySink, StubProvider, writer
from desk import model_factory
from desk.model_factory import (
    ClaudeAdapter,
    GeminiAdapter,
    ModelFactory,
    ModelRequest,
    ModelUnavailableError,
    ProviderFailureError,
    ToolOffer,
    load_keys,
    load_routes,
    parse_routes,
)
from servicekit.faults import FaultKind, FaultPlan
from servicekit.redaction import Redactor
from servicekit.settings import Problems, Secret
from servicekit.trace import TraceUnavailableError, TraceWriter
from servicekit.trace_schema import ModelCallEvent, ModelCallOutcome, ServiceName

SDK_MODULES = ("anthropic", "google.genai", "google.generativeai", "openai")


def routes() -> model_factory.RouteConfig:
    config = load_routes({}, Problems())
    assert config is not None
    return config


def factory(sink: MemorySink, primary: StubProvider, fallback: StubProvider | None = None) -> ModelFactory:
    adapters = {"claude_api": primary}
    if fallback is not None:
        adapters["gemini_api"] = fallback
    return ModelFactory(routes(), adapters, writer(sink), sleep=lambda seconds: None)


def request(step: int | None = 0) -> ModelRequest:
    return ModelRequest(
        system="You plan accounts-payable cases.", user='{"total_cents": 51000}', node="draft", step_index=step
    )


class MetersTest(unittest.TestCase):
    """Checks: T-LLM-03, T-EVAL-06"""

    def test_twenty_calls_yield_twenty_metered_records(self) -> None:
        sink = MemorySink()
        models = factory(sink, StubProvider())
        for _ in range(20):
            models.call(request(), case_id=uuid.uuid4(), run_id="run-meters")
        records = [event for event in sink.events if isinstance(event, ModelCallEvent)]
        self.assertEqual(len(records), 20)
        for record in records:
            self.assertEqual(record.provider, "claude_api")
            self.assertEqual(record.model_requested, "claude-haiku-5-5")
            self.assertEqual(record.model_reported, "claude-haiku-5-5")
            self.assertEqual((record.input_tokens, record.output_tokens), (1200, 300))
            self.assertGreaterEqual(record.latency_ms, 0)
            self.assertEqual(record.cost_usd, Decimal("0.00027"))
            self.assertEqual(record.build_id, TEST_BUILD_ID)
            self.assertEqual(record.run_id, "run-meters")
            self.assertEqual(record.outcome, ModelCallOutcome.OK)

    def test_k_calls_give_exactly_k_records_with_input_and_output(self) -> None:
        sink = MemorySink()
        provider = StubProvider()
        models = factory(sink, provider)
        for k in range(3):
            models.call(request(step=k), run_id="run-k")
        records = [event for event in sink.events if isinstance(event, ModelCallEvent)]
        self.assertEqual(len(records), len(provider.received))
        self.assertEqual(records[0].input["user"], '{"total_cents": 51000}')
        self.assertEqual(records[0].output["tool_calls"][0]["name"], "load_purchase_order")
        self.assertEqual([record.step_index for record in records], [0, 1, 2])

    def test_list_price_cost_uses_the_configured_prices(self) -> None:
        price = routes().primary.price
        self.assertEqual(price.cost(1_000_000, 1_000_000), Decimal("0.60"))
        self.assertEqual(routes().fallback.price.cost(1_000_000, 0), Decimal("0.30"))  # type: ignore[union-attr]

    def test_provider_sdk_imports_only_in_the_factory_module(self) -> None:
        offenders = []
        for path in sorted(Path(app_path.SRC).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
                for name in names:
                    if any(name == sdk or name.startswith(sdk + ".") for sdk in SDK_MODULES):
                        offenders.append(path.relative_to(app_path.SRC).as_posix())
        # Each service that calls a model does so in one metered module: desk's factory and, from M7, the vendor
        # agents' own model client in counterparty, which shares no code with desk (check T-A2A-02).
        self.assertEqual(sorted(set(offenders)), ["counterparty/voice.py", "desk/model_factory.py"])


class RoutingTest(unittest.TestCase):
    """Fallback, retries, the model-id check and the trace precondition."""

    def test_the_primary_is_haiku_and_the_fallback_gemini_flash_lite(self) -> None:
        config = routes()
        self.assertEqual((config.primary.provider, config.primary.model), ("claude_api", "claude-haiku-5-5"))
        assert config.fallback is not None
        self.assertEqual((config.fallback.provider, config.fallback.model), ("gemini_api", "gemini-3.5-flash-lite"))

    def test_rate_limits_exhaust_the_primary_then_the_fallback_answers(self) -> None:
        sink = MemorySink()
        limited = [ProviderFailureError(ModelCallOutcome.RATE_LIMITED, "HTTP 429", retryable=True) for _ in range(2)]
        reply = factory(sink, StubProvider(failures=limited), StubProvider(provider="gemini_api")).call(request())
        self.assertEqual((reply.route, reply.model, reply.attempts), ("fallback", "gemini-3.5-flash-lite", 3))
        outcomes = [(e.route, e.outcome) for e in sink.events if isinstance(e, ModelCallEvent)]
        self.assertEqual(
            outcomes, [("primary", ModelCallOutcome.RATE_LIMITED)] * 2 + [("fallback", ModelCallOutcome.OK)]
        )

    def test_a_reply_that_names_another_model_is_refused_and_recorded(self) -> None:
        sink = MemorySink()
        models = factory(sink, StubProvider(model_reported="claude-other-model"))
        with self.assertRaises(ModelUnavailableError):
            models.call(request())
        record = next(e for e in sink.events if isinstance(e, ModelCallEvent))
        self.assertEqual(record.outcome, ModelCallOutcome.MODEL_ID_MISMATCH)
        self.assertEqual(record.model_reported, "claude-other-model")

    def test_no_route_answering_raises_model_unavailable(self) -> None:
        failure = ProviderFailureError(ModelCallOutcome.CONFIGURATION, "HTTP 401", retryable=False)
        with self.assertRaises(ModelUnavailableError):
            factory(MemorySink(), StubProvider(failures=[failure])).call(request())

    def test_no_call_is_made_while_the_trace_cannot_be_written(self) -> None:
        provider = StubProvider()
        no_sink = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id=TEST_BUILD_ID)
        models = ModelFactory(routes(), {"claude_api": provider}, no_sink)
        with self.assertRaises(TraceUnavailableError):
            models.call(request())
        self.assertEqual(provider.received, [])
        failing = TraceWriter(FailingSink(), Redactor(), service=ServiceName.DESK, build_id=TEST_BUILD_ID)
        with self.assertRaises(TraceUnavailableError):
            ModelFactory(routes(), {"claude_api": StubProvider()}, failing).call(request())

    def test_the_fault_plan_injects_429_on_every_route(self) -> None:
        sink = MemorySink()
        plan = FaultPlan({"model_provider": FaultKind.HTTP_429})
        models = ModelFactory(
            routes(),
            {"claude_api": StubProvider(), "gemini_api": StubProvider()},
            writer(sink),
            plan,
            sleep=lambda seconds: None,
        )
        with self.assertRaises(ModelUnavailableError):
            models.call(request())
        self.assertEqual(models.health.last, {"primary": "rate_limited", "fallback": "rate_limited"})


class FakeClock:
    """TEST DOUBLE clock: time passes only when a hanging provider waits or the factory sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class HangingProvider:
    """TEST DOUBLE provider that never answers: each attempt waits out its own timeout and fails."""

    def __init__(self, provider: str, clock: FakeClock) -> None:
        self.provider = provider
        self.clock = clock
        self.timeouts: list[float] = []

    def send(self, route: model_factory.Route, request: ModelRequest) -> Any:
        self.timeouts.append(route.timeout_seconds)
        self.clock.now += route.timeout_seconds
        raise ProviderFailureError(ModelCallOutcome.TIMEOUT, "timeout", retryable=True)


class DeadlineTest(unittest.TestCase):
    """One call, every attempt and the fallback together, ends within the call's deadline, so a hung provider
    cannot hold desk's request past its timeout (plan Section 5; check T-GATE-37).

    Checks: T-GATE-37
    """

    def test_a_hanging_provider_is_cut_at_the_deadline_and_the_fallback_still_gets_a_turn(self) -> None:
        clock = FakeClock()
        primary, fallback = HangingProvider("claude_api", clock), HangingProvider("gemini_api", clock)
        sink = MemorySink()
        models = ModelFactory(
            routes(), {"claude_api": primary, "gemini_api": fallback}, writer(sink), clock=clock, sleep=clock.sleep
        )
        with self.assertRaises(ModelUnavailableError):
            models.call(request())
        self.assertLessEqual(clock.now, model_factory.CALL_DEADLINE_SECONDS)
        self.assertTrue(primary.timeouts and fallback.timeouts, "the fallback is tried before the deadline ends")
        self.assertLessEqual(
            primary.timeouts[0], model_factory.CALL_DEADLINE_SECONDS - model_factory.FALLBACK_RESERVE_SECONDS
        )
        self.assertTrue(
            all(value >= model_factory.MIN_ATTEMPT_SECONDS for value in primary.timeouts + fallback.timeouts)
        )
        outcomes = {e.outcome for e in sink.events if isinstance(e, ModelCallEvent)}
        self.assertEqual(outcomes, {ModelCallOutcome.TIMEOUT})

    def test_the_deadline_leaves_desk_margin_under_its_cloud_run_request_timeout(self) -> None:
        commands = (Path(app_path.SRC).parent / "deploy" / "cloud" / "commands.py").read_text(encoding="utf-8")
        timeout = int(commands.split('"--timeout=', 1)[1].split('"', 1)[0])
        self.assertLessEqual(model_factory.CALL_DEADLINE_SECONDS * 2, timeout)

    def test_a_fast_failure_keeps_its_retries_inside_the_deadline(self) -> None:
        clock = FakeClock()
        limited = [ProviderFailureError(ModelCallOutcome.RATE_LIMITED, "HTTP 429", retryable=True) for _ in range(2)]
        models = ModelFactory(
            routes(),
            {"claude_api": StubProvider(failures=limited), "gemini_api": StubProvider(provider="gemini_api")},
            writer(MemorySink()),
            clock=clock,
            sleep=clock.sleep,
        )
        reply = models.call(request())
        self.assertEqual((reply.route, reply.attempts), ("fallback", 3))
        self.assertLess(clock.now, 10.0)


class StartedCallTest(unittest.TestCase):
    """Each attempt is recorded as started before it leaves, and as a model-call record once it ends; an attempt
    cut off with its process keeps its started record (review finding 4).

    Checks: T-EVAL-06
    """

    def test_every_attempt_is_started_then_recorded_and_k_calls_keep_k_model_call_records(self) -> None:
        sink = MemorySink()
        limited = [ProviderFailureError(ModelCallOutcome.RATE_LIMITED, "HTTP 429", retryable=True)]
        models = factory(sink, StubProvider(failures=limited))
        for _ in range(3):
            models.call(request())
        kinds = [event.kind for event in sink.events if event.kind in ("model_call_started", "model_call")]
        self.assertEqual(kinds, ["model_call_started", "model_call"] * 4)
        self.assertEqual(sum(1 for e in sink.events if isinstance(e, ModelCallEvent)), 4, "one record per attempt")

    def test_an_attempt_cut_off_with_its_process_keeps_its_started_record(self) -> None:
        class CutOff(BaseException):
            pass

        class Cut(StubProvider):  # TEST DOUBLE: the process ends while the request is out
            def send(self, route: Any, request: Any) -> Any:
                raise CutOff()

        sink = MemorySink()
        with self.assertRaises(CutOff):
            factory(sink, Cut()).call(request())
        self.assertEqual([event.kind for event in sink.events], ["model_call_started"])


class SegmentDeadlineTest(unittest.TestCase):
    """A run segment's model calls together end within the segment's deadline (review finding 6).

    Checks: T-GATE-37
    """

    def test_several_calls_of_one_segment_share_its_deadline(self) -> None:
        clock = FakeClock()
        primary, fallback = HangingProvider("claude_api", clock), HangingProvider("gemini_api", clock)
        sink = MemorySink()
        models = ModelFactory(
            routes(), {"claude_api": primary, "gemini_api": fallback}, writer(sink), clock=clock, sleep=clock.sleep
        )
        with model_factory.segment_deadline(150.0, clock=clock):
            for _ in range(3):
                with self.assertRaises(ModelUnavailableError):
                    models.call(request())
        self.assertLessEqual(clock.now, 150.0)
        self.assertGreater(clock.now, model_factory.CALL_DEADLINE_SECONDS, "the second call used what was left")
        started = sum(1 for event in sink.events if event.kind == "model_call_started")
        self.assertEqual(started, len(primary.timeouts) + len(fallback.timeouts), "no attempt once the time is spent")
        self.assertIsNone(model_factory.segment_left(clock), "the deadline ends with its block")

    def test_the_segment_deadline_reaches_the_graphs_nodes_and_keeps_the_earlier_end_when_nested(self) -> None:
        from typing import TypedDict

        from langgraph.graph import END, START, StateGraph

        class Seen(TypedDict, total=False):
            left: float | None

        def node(state: Seen) -> Seen:
            return {"left": model_factory.segment_left()}

        built: StateGraph[Seen] = StateGraph(Seen)
        built.add_node("node", node)
        built.add_edge(START, "node")
        built.add_edge("node", END)
        app = built.compile()
        self.assertIsNone(app.invoke({})["left"])
        with model_factory.segment_deadline(100.0):
            left = app.invoke({})["left"]
            with model_factory.segment_deadline(500.0):
                nested = model_factory.segment_left()
        self.assertTrue(left is not None and 90.0 < left <= 100.0)
        self.assertTrue(nested is not None and nested <= 100.0)
        self.assertLessEqual(model_factory.SEGMENT_DEADLINE_SECONDS + 30, 300, "a segment ends well under 300 s")


class BilledFailureTest(unittest.TestCase):
    """A reply that arrives but cannot be used is still metered with its billed tokens.

    Checks: T-EVAL-06
    """

    def test_a_refusal_is_recorded_with_its_tokens_and_cost(self) -> None:
        sink = MemorySink()
        refusal = ProviderFailureError(
            ModelCallOutcome.REFUSED,
            "the model refused",
            retryable=False,
            input_tokens=900,
            output_tokens=40,
            model_reported="claude-haiku-5-5",
        )
        with self.assertRaises(ModelUnavailableError):
            factory(sink, StubProvider(failures=[refusal])).call(request())
        record = next(e for e in sink.events if isinstance(e, ModelCallEvent))
        self.assertEqual(
            (record.outcome, record.input_tokens, record.output_tokens), (ModelCallOutcome.REFUSED, 900, 40)
        )
        self.assertEqual(record.cost_usd, Decimal("0.00011"))

    def fake_gemini(self, finish: str) -> Any:
        """TEST DOUBLE of a google-genai client whose reply ends with the given finish reason."""
        usage = SimpleNamespace(prompt_token_count=100, candidates_token_count=20, thoughts_token_count=5)
        response = SimpleNamespace(
            usage_metadata=usage,
            model_version="gemini-3.5-flash-lite",
            prompt_feedback=None,
            candidates=[SimpleNamespace(finish_reason=finish)],
            function_calls=None,
            text='{"ok": true}',
        )
        return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: response))

    def test_the_gemini_adapter_reads_the_finish_reason(self) -> None:
        fallback = routes().fallback
        assert fallback is not None
        adapter = GeminiAdapter(Secret("fixture-gemini-not-a-key"))
        adapter._client = self.fake_gemini("STOP")
        reply = adapter.send(fallback, request())
        self.assertEqual(
            (reply.input_tokens, reply.output_tokens, reply.model_reported), (100, 25, "gemini-3.5-flash-lite")
        )
        for finish, outcome in (("MAX_TOKENS", ModelCallOutcome.CUT_AT_BOUND), ("SAFETY", ModelCallOutcome.REFUSED)):
            adapter._client = self.fake_gemini(f"FinishReason.{finish}")
            with self.subTest(finish=finish), self.assertRaises(ProviderFailureError) as raised:
                adapter.send(fallback, request())
            self.assertEqual((raised.exception.outcome, raised.exception.output_tokens), (outcome, 25))


class ConfigurationTest(unittest.TestCase):
    def test_harness_provenance_uses_actual_adapters_and_never_exposes_credentials(self) -> None:
        """Checks: T-PLAN-01, T-PLAN-02, T-PLAN-12"""
        from unittest import mock

        secret = Secret("fixture-only-origin-value")
        live = ModelFactory(routes(), {"claude_api": ClaudeAdapter(secret)}, writer())
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(live.evidence_origin({})["mode"], "default_provider_sdk")
            self.assertEqual(live.evidence_origin({}, custom_services=True)["mode"], "injected_services_or_adapter")
            self.assertEqual(
                factory(MemorySink(), StubProvider()).evidence_origin({})["mode"], "injected_services_or_adapter"
            )
            self.assertEqual(ModelFactory(routes(), {}, writer()).evidence_origin({})["mode"], "primary_unconfigured")
            with mock.patch.dict("os.environ", {"ANTHROPIC_BASE_URL": "http://fixture.invalid"}):
                origin = live.evidence_origin({})
                self.assertEqual(origin["mode"], "nondefault_provider_endpoint")
                self.assertNotIn("fixture", json.dumps(origin))

    def test_out_of_range_route_values_are_refused(self) -> None:
        data = json.loads(model_factory.ROUTES_FILE.read_text(encoding="utf-8"))
        data["primary"]["max_attempts"] = 50
        with self.assertRaises(ValueError):
            parse_routes(data)

    def test_keys_come_from_the_key_file_and_are_never_shown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "keys.txt"
            key_file.write_text('ANTHROPIC_API_KEY="fixture-claude-key-from-file"\nOTHER=ignored\n', encoding="utf-8")
            keys = load_keys({"A4_MODEL_KEY_FILE": str(key_file)}, Problems())
        self.assertEqual(keys["claude_api"].reveal(), "fixture-claude-key-from-file")
        self.assertNotIn("fixture", repr(keys["claude_api"]))
        self.assertNotIn("gemini_api", keys)

    def test_the_claude_adapter_sends_the_measured_settings(self) -> None:
        adapter = ClaudeAdapter(Secret("fixture-claude-key-not-real"))
        tool = ToolOffer("load_purchase_order", "Load a purchase order.", {"type": "object"})
        arguments = adapter.arguments(routes().primary, ModelRequest("system", "user", "draft", tools=(tool,)))
        self.assertEqual(arguments["thinking"], {"type": "adaptive"})
        self.assertEqual(arguments["output_config"], {"effort": "medium"})
        self.assertEqual(arguments["max_tokens"], 6144)
        self.assertEqual(arguments["tool_choice"], {"type": "auto"})
        self.assertTrue(arguments["tools"][0]["strict"])


if __name__ == "__main__":
    unittest.main()
