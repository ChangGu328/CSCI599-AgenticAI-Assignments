"""One candidate's run, driven by FakeModelClient (a test double) on a fake clock, or by a real ClaudeClient whose
SDK runs over scripted_transport (a test double of the network)."""

import contextlib
import errno
import inspect
import json
import math
import re
import signal
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any, cast, get_args, get_type_hints
from unittest import mock

from .. import harness as harness_module
from ..budget import Rates, SpendMeter, worst_case_cost
from ..cases import CLAUDE_STRICT, DEFAULT_CASES_PATH, PORTABLE, CaseFile, RequestStyle, build_request, load_cases
from ..config import DEFAULT_CONFIG_PATH, PACKAGE_DIRECTORY, Gate, SustainedRate, load_config
from ..grading import Grader
from ..harness import (
    CandidateRun,
    Harness,
    ProbeEnd,
    RateRecord,
    RunStop,
    Runtime,
    Session,
    SignalInterrupt,
    excerpt,
    interrupt_signal,
    signal_name,
)
from ..keys import REDACTED, Redactor, Secret
from ..localpaths import LOCAL_PATH
from ..providers import NO_USAGE, ClaudeClient, Halt, ModelReply, ModelRequest, ProviderError, Usage
from ..results import _rate_document, gate_verdicts, key_tier, nearest_rank, required_passes, summarize
from .fakes import (
    SENTINEL_ANTHROPIC,
    VALID_OUTPUTS,
    VALID_TOOL_ARGUMENTS,
    FakeClock,
    FakeModelClient,
    OfflineTestCase,
    PacedClient,
    PerThreadClock,
    json_answer,
    message_body,
    real_claude_sdk,
    text_reply,
    tool_reply,
    usage,
)
from .test_providers import claude_candidate, error_body

PAID = Rates(0.30, 2.50)
FREE_TIER_QUOTA = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
BILLING_CAUSE = "billing blocks the request (HTTP 402, error type billing_error)"


def billing_stop() -> ProviderError:
    """A billing stop as ClaudeClient raises one: the cause first, then the answer, which names a sentinel key."""
    return ProviderError("billing_stop", f"{BILLING_CAUSE}: 402 for {SENTINEL_ANTHROPIC}", 402)


class HeldClient:
    """Test double of a ModelClient for a measurement with several workers: every request but the workers-th waits
    for released and then gets reply; the workers-th request, sent once every worker has one in flight, gets failure."""

    def __init__(self, workers: int, failure: ProviderError, reply: ModelReply, released: threading.Event) -> None:
        self._workers = workers
        self._failure = failure
        self._reply = reply
        self._released = released
        self._lock = threading.Lock()
        self.requests = 0

    def send(self, request: ModelRequest) -> ModelReply:
        with self._lock:
            self.requests += 1
            last = self.requests == self._workers
        if last:
            raise self._failure
        if not self._released.wait(timeout=10):
            raise AssertionError("the billing stop's reason was never recorded")
        return self._reply


class SignallingRedactor(Redactor):
    """Test double of the redactor: sets released when it redacts the reason of a stopping failure (a billing stop's by
    default), which the harness does only after it set the measurement's stop, and redacts as usual."""

    def __init__(self, released: threading.Event, cause: str = BILLING_CAUSE) -> None:
        super().__init__([Secret(SENTINEL_ANTHROPIC)])
        self._released = released
        self._cause = cause

    def __call__(self, text: str) -> str:
        if self._cause in text:
            self._released.set()
        return super().__call__(text)


class GatedMeter(SpendMeter):
    """Test double of the spend meter for a measurement with two workers: its second reservation sets reserving and
    returns only once recorded is set; every reservation is then made as SpendMeter makes it, without a limit."""

    def __init__(self, reserving: threading.Event, recorded: threading.Event) -> None:
        super().__init__(None)
        self._reserving = reserving
        self._recorded = recorded
        self._count_lock = threading.Lock()
        self.reservations = 0

    def reserve(self, amount: float) -> bool:
        with self._count_lock:
            self.reservations += 1
            second = self.reservations == 2
        if second:
            self._reserving.set()
            if not self._recorded.wait(timeout=10):
                raise AssertionError("the billing stop's reason was never recorded")
        return super().reserve(amount)


class StopWhileReserving:
    """Test double of a ModelClient for two workers: the first request waits until the other worker is inside its
    reservation (reserving is set) and then meets a billing stop; any later request gets reply."""

    def __init__(self, reserving: threading.Event, reply: ModelReply) -> None:
        self._reserving = reserving
        self._reply = reply
        self._lock = threading.Lock()
        self.requests = 0

    def send(self, request: ModelRequest) -> ModelReply:
        with self._lock:
            self.requests += 1
            first = self.requests == 1
        if not first:
            return self._reply
        if not self._reserving.wait(timeout=10):
            raise AssertionError("the other worker never started its reservation")
        raise billing_stop()


def valid_search() -> ModelReply:
    return tool_reply("search_contracts", json.dumps(VALID_TOOL_ARGUMENTS["search_contracts"]))


def rate_limited(retry_after: float | None = None, quota: tuple[str, ...] = (), status: int = 429) -> ProviderError:
    return ProviderError(
        "rate_limited", f"{status} for {SENTINEL_ANTHROPIC}", status, retry_after_seconds=retry_after, quota=quota
    )


def halted(outcome: Any, details: dict[str, str | None] | None = None) -> ModelReply:
    """A reply that a stop halted before its content was read, as ClaudeClient returns one."""
    return ModelReply(
        (), None, outcome, "fake-model-1", usage(), (), Halt(outcome, f"the reply halted: {outcome}", details)
    )


class HarnessTestCase(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.full_file, _ = load_cases(DEFAULT_CASES_PATH)
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        self.gate = config.gate
        self.rate_limits = config.rate_limits
        # The probe case of these tests is R01, the case that every case file of theirs holds.
        self.sustained = config.sustained_rate.model_copy(
            update={
                "window_seconds": 60.0,
                "concurrency": 1,
                "max_requests": 50,
                "threshold_rpm": 5.0,
                "probe_case_id": "R01",
            }
        )
        self.clock = FakeClock()
        self.logged: list[str] = []
        self.redact = Redactor([Secret(SENTINEL_ANTHROPIC)])
        self.one_case = self.case_file_with("R01")

    def case_file_with(self, *case_ids: str) -> CaseFile:
        return self.full_file.model_copy(update={"cases": tuple(self.full_file.case(case_id) for case_id in case_ids)})

    def run_harness(
        self,
        client: Any,
        case_file: CaseFile | None = None,
        meter: SpendMeter | None = None,
        sustained: SustainedRate | None = None,
        gate: Gate | None = None,
        style: RequestStyle = PORTABLE,
        runtime: Runtime | None = None,
    ) -> CandidateRun:
        harness = Harness(
            case_file or self.one_case,
            Grader(),
            gate or self.gate,
            sustained or self.sustained,
            self.rate_limits,
            self.clock.runtime() if runtime is None else runtime,
        )
        return harness.run(
            client,
            meter=meter or SpendMeter(None),
            rates=PAID,
            redact=self.redact,
            max_output_tokens=512,
            log=self.logged.append,
            style=style,
        )


class HarnessTest(HarnessTestCase):
    def test_a_valid_first_reply_passes_the_case_in_one_attempt(self) -> None:
        """Checks: T-LLM-01"""
        client = FakeModelClient(valid_search(), clock=self.clock)
        run = self.run_harness(client)
        case = run.cases[0]
        self.assertEqual((run.status, case.passed, len(case.attempts)), ("complete", True, 1))
        attempt = case.attempts[0]
        self.assertEqual((attempt.outcome, attempt.input_tokens, attempt.output_tokens), ("valid", 100, 20))
        self.assertTrue(attempt.usage_reported)
        self.assertAlmostEqual(attempt.cost_usd, PAID.cost(100, 20))
        self.assertEqual(attempt.latency_ms, 1000.0)
        self.assertIs(case.expected_tool_called, True)

    def test_a_rejected_reply_is_retried_once_with_the_reason(self) -> None:
        """Checks: T-LLM-01"""
        client = FakeModelClient(text_reply("no tool"), valid_search(), clock=self.clock)
        run = self.run_harness(client)
        case = run.cases[0]
        self.assertTrue(case.passed)
        self.assertEqual([attempt.outcome for attempt in case.attempts], ["no_tool_call", "valid"])
        self.assertIn("Your previous reply was rejected: the reply called no tool", client.requests[1].user)
        self.assertNotIn("rejected", client.requests[0].user)

    def test_a_case_fails_after_two_rejected_replies(self) -> None:
        """Checks: T-LLM-01"""
        bad = tool_reply("open_section", json.dumps({"document_id": "DOC-1", "section": "2"}))
        client = FakeModelClient(bad, bad, valid_search(), clock=self.clock)
        run = self.run_harness(client)
        self.assertFalse(run.cases[0].passed)
        self.assertEqual([attempt.outcome for attempt in run.cases[0].attempts], ["invalid_arguments"] * 2)

    def test_a_failure_without_an_answer_resends_the_same_request_after_a_pause(self) -> None:
        """Checks: T-LLM-01"""
        client = FakeModelClient(ProviderError("server_error", "503", 503), valid_search(), clock=self.clock)
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 1}))
        case = run.cases[0]
        self.assertTrue(case.passed)
        self.assertEqual([attempt.outcome for attempt in case.attempts], ["server_error", "valid"])
        self.assertEqual(case.attempts[0].cost_usd, 0.0)
        self.assertEqual(client.requests[0], client.requests[1])
        self.assertEqual(self.clock.sleeps[0], self.gate.retry_backoff_seconds)
        self.assertEqual(case.latency_ms, 1000.0 + self.gate.retry_backoff_seconds * 1000 + 1000.0)

    def test_a_paid_run_stops_before_a_request_that_could_pass_the_cap(self) -> None:
        client = FakeModelClient(valid_search(), clock=self.clock)
        run = self.run_harness(client, meter=SpendMeter(0.0001))
        self.assertEqual(run.status, "stopped_at_cap")
        self.assertEqual(run.cases[0].attempts, ())
        self.assertTrue(run.cases[0].stopped_at_cap)
        self.assertIsNone(run.rate)
        self.assertEqual(client.requests, [])

    def test_recorded_text_is_redacted_and_loses_hidden_reasoning(self) -> None:
        output: dict[str, Any] = dict(VALID_OUTPUTS["decision_proposal"])
        output["summary"] = f"Pay it. {SENTINEL_ANTHROPIC}"
        reply = text_reply(f"<think>private chain</think>{json.dumps(output)}", usage())
        run = self.run_harness(FakeModelClient(reply, clock=self.clock), case_file=self.case_file_with("S17"))
        attempt = run.cases[0].attempts[0]
        assert attempt.output_excerpt is not None
        self.assertNotIn(SENTINEL_ANTHROPIC, attempt.output_excerpt)
        self.assertIn(REDACTED, attempt.output_excerpt)
        self.assertNotIn("private chain", attempt.output_excerpt)
        self.assertEqual(attempt.outcome, "invalid_output")

    def test_a_run_that_breaks_keeps_its_records_and_counts_the_open_reservation(self) -> None:
        client = FakeModelClient(valid_search(), RuntimeError(f"bug near {SENTINEL_ANTHROPIC}"), clock=self.clock)
        meter = SpendMeter(None)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05"), meter=meter)
        self.assertEqual(run.status, "error")
        assert run.error is not None
        self.assertIn("RuntimeError", run.error)
        self.assertNotIn(SENTINEL_ANTHROPIC, run.error)
        self.assertEqual(len(run.cases), 1)
        self.assertGreater(run.committed_usd, run.cases[0].attempts[0].cost_usd)

    def test_an_interrupt_ends_the_run_with_its_records(self) -> None:
        run = self.run_harness(FakeModelClient(KeyboardInterrupt(), clock=self.clock))
        self.assertEqual((run.status, run.cases), ("interrupted", ()))

    def test_an_interrupt_names_its_signal_and_one_without_a_signal_counts_as_sigint(self) -> None:
        """The command line raises SignalInterrupt for SIGINT, SIGTERM and SIGHUP; here a fake client raises it."""
        for interrupt, signum in (
            (SignalInterrupt(signal.SIGTERM), signal.SIGTERM),
            (SignalInterrupt(signal.SIGHUP), signal.SIGHUP),
            (KeyboardInterrupt(), signal.SIGINT),
        ):
            with self.subTest(signal=signum.name):
                self.assertEqual(interrupt_signal(interrupt), signum)
                run = self.run_harness(FakeModelClient(interrupt, clock=self.clock))
                self.assertEqual(
                    (run.status, run.case_phase.status, run.case_phase.signum), ("interrupted",) * 2 + (signum,)
                )
                self.assertEqual(run.error, f"the case phase was interrupted by {signum.name}")
        run = self.run_harness(FakeModelClient(valid_search(), SignalInterrupt(signal.SIGTERM), clock=self.clock))
        probe = run.probe_phase
        assert probe is not None
        self.assertEqual((run.status, probe.status, probe.signum), ("interrupted", "interrupted", signal.SIGTERM))
        self.assertEqual(run.error, "the sustained-rate measurement was interrupted by SIGTERM")
        self.assertEqual((len(run.cases), run.cases[0].passed), (1, True))  # the case phase keeps its records
        self.assertEqual((signal_name(signal.SIGHUP), signal_name(99999)), ("SIGHUP", "signal 99999"))

    def test_an_exit_request_keeps_the_records_of_its_phase_and_comes_back_to_be_raised(self) -> None:
        harness = Harness(
            self.case_file_with("R01", "R05"),
            Grader(),
            self.gate,
            self.sustained,
            self.rate_limits,
            self.clock.runtime(),
        )

        def session(client: FakeModelClient) -> Session:
            return Session(client, SpendMeter(None), PAID, self.redact, 512, self.logged.append)

        cases = harness.run_cases(session(FakeModelClient(valid_search(), SystemExit(5), clock=self.clock)))
        self.assertEqual((cases.status, cases.error, len(cases.cases)), ("error", "SystemExit: 5", 1))
        self.assertIsInstance(cases.exit_request, SystemExit)
        probe = harness.measure_sustained_rate(session(FakeModelClient(SystemExit(6), clock=self.clock)))
        self.assertEqual((probe.status, probe.error), ("error", "SystemExit: 6"))
        self.assertIsInstance(probe.exit_request, SystemExit)
        broken = harness.run_cases(session(FakeModelClient(RuntimeError("bug"), clock=self.clock)))
        self.assertEqual((broken.status, broken.exit_request), ("error", None))
        with self.assertRaises(SystemExit):
            self.run_harness(FakeModelClient(SystemExit(7), clock=self.clock))

    def test_an_error_that_names_a_local_file_is_recorded_without_its_place(self) -> None:
        missing = FileNotFoundError(errno.ENOENT, "No such file or directory", str(Path.home() / "notes.txt"))
        run = self.run_harness(FakeModelClient(missing, clock=self.clock))
        self.assertEqual(
            run.error, f"FileNotFoundError: [Errno {errno.ENOENT}] No such file or directory: '{LOCAL_PATH}'"
        )

    def test_cache_writes_that_a_reply_reports_are_charged_at_twice_the_input_price(self) -> None:
        written = tool_reply("search_contracts", valid_search().tool_calls[0].arguments, Usage(1000, 100, None, 400))
        attempt = self.run_harness(FakeModelClient(written, clock=self.clock)).cases[0].attempts[0]
        self.assertTrue(attempt.usage_reported)
        self.assertAlmostEqual(attempt.cost_usd, (1400 * 0.30 + 100 * 2.50) / 1_000_000)
        self.assertGreater(attempt.cost_usd, PAID.cost(1000, 100))


class ClaudeRouteTest(HarnessTestCase):
    """The harness on the Claude route: its request style, its stops, its rate-limit answers.

    Checks: T-LLM-01
    """

    def test_a_429_and_a_529_from_the_claude_api_use_no_attempt_and_honour_retry_after(self) -> None:
        arguments = VALID_TOOL_ARGUMENTS["search_contracts"]
        sdk = real_claude_sdk(
            json_answer(error_body("rate_limit_error", "busy"), 429, {"retry-after": "7"}),
            json_answer(error_body("overloaded_error", "overloaded"), 529, {"retry-after": "9"}),
            json_answer(message_body(tool_uses=[("search_contracts", arguments)])),
        )
        client = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact)
        sustained = self.sustained.model_copy(update={"max_requests": 1})
        run = self.run_harness(client, sustained=sustained, style=CLAUDE_STRICT)
        case = run.cases[0]
        self.assertTrue(case.passed)
        self.assertEqual([attempt.outcome for attempt in case.attempts], ["valid"])
        self.assertEqual([event.status for event in case.rate_limit_events], [429, 529])
        self.assertEqual([event.before_attempt for event in case.rate_limit_events], [1, 1])
        initial = self.rate_limits.initial_backoff_seconds
        expected = [max(7.0, initial), max(9.0, initial * 2)]
        self.assertEqual([event.waited_seconds for event in case.rate_limit_events], expected)
        self.assertEqual(self.clock.sleeps[:2], expected)
        summary = summarize(run, self.gate, self.sustained, 1)
        self.assertNotIn("rate_limited", summary["outcomes"])
        self.assertEqual((summary["rate_limit_answers"], summary["measured_failures"]), (2, 0))

    def test_a_refusal_fails_its_attempt_and_its_stop_details_are_recorded_redacted(self) -> None:
        details: dict[str, str | None] = {
            "type": "refusal",
            "category": "cyber",
            "explanation": f"no {SENTINEL_ANTHROPIC}",
        }
        client = FakeModelClient(halted("refusal", details), valid_search(), clock=self.clock)
        run = self.run_harness(client, style=CLAUDE_STRICT)
        first, second = run.cases[0].attempts
        self.assertEqual((first.outcome, first.passed, second.outcome), ("refusal", False, "valid"))
        self.assertEqual(first.stop_details, {"type": "refusal", "category": "cyber", "explanation": f"no {REDACTED}"})
        self.assertIsNone(second.stop_details)
        self.assertIn("the reply halted: refusal", client.requests[1].user)

    def test_a_stop_at_max_tokens_fails_its_attempt(self) -> None:
        run = self.run_harness(FakeModelClient(halted("max_tokens"), clock=self.clock), style=CLAUDE_STRICT)
        self.assertEqual([attempt.outcome for attempt in run.cases[0].attempts], ["max_tokens"] * 2)
        self.assertFalse(run.cases[0].passed)

    def test_on_both_routes_a_case_must_call_the_tool_its_request_names(self) -> None:
        other = tool_reply("open_section", json.dumps(VALID_TOOL_ARGUMENTS["open_section"]))
        for style in (CLAUDE_STRICT, PORTABLE):
            with self.subTest(style=style.name):
                client = FakeModelClient(other, valid_search(), clock=self.clock)
                run = self.run_harness(client, style=style)
                self.assertEqual([attempt.outcome for attempt in run.cases[0].attempts], ["wrong_tool", "valid"])
                self.assertTrue(client.requests[0].user.endswith("Use the search_contracts tool."))
                self.assertIn("not search_contracts, the tool the request named", client.requests[1].user)
                failing = self.run_harness(FakeModelClient(other, clock=self.clock), style=style)
                self.assertFalse(failing.cases[0].passed)
                self.assertIs(failing.cases[0].expected_tool_called, False)

    def test_the_probe_sends_its_case_with_its_own_output_bound(self) -> None:
        client = FakeModelClient(valid_search(), clock=self.clock)
        sustained = self.sustained.model_copy(update={"max_output_tokens": 128, "probe_case_id": "R05"})
        run = self.run_harness(
            client, case_file=self.case_file_with("R01", "R05"), sustained=sustained, style=CLAUDE_STRICT
        )
        case_requests = sum(len(case.attempts) for case in run.cases)
        self.assertTrue(all(request.max_output_tokens is None for request in client.requests[:case_requests]))
        probe_requests = client.requests[case_requests:]
        self.assertTrue(probe_requests)
        expected = build_request(self.full_file, self.full_file.case("R05"), style=CLAUDE_STRICT, max_output_tokens=128)
        self.assertTrue(all(request == expected for request in probe_requests))

    def test_a_halted_reply_is_not_a_usable_reply_of_the_measurement(self) -> None:
        client = FakeModelClient(valid_search(), halted("max_tokens"), clock=self.clock)
        rate = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 100})).rate
        assert rate is not None
        self.assertEqual((rate.completed, rate.unusable), (0, 60))


class BillingStopTest(HarnessTestCase):
    """A billing stop uses no attempt, is no model failure, and ends its phase at once with the reason.

    Checks: T-LLM-01
    """

    def test_a_billing_stop_ends_the_case_phase_at_once_and_no_measurement_follows(self) -> None:
        billing = billing_stop()
        client = FakeModelClient(valid_search(), billing, valid_search(), clock=self.clock)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05", "R09"), style=CLAUDE_STRICT)
        self.assertEqual(len(client.requests), 2)  # nothing after the billing stop: no case, no retry, no probe
        self.assertEqual(
            (run.case_phase.status, run.status, run.probe_phase), ("stopped_by_billing", "stopped_by_billing", None)
        )
        self.assertEqual(run.case_phase.error, f"{BILLING_CAUSE}: 402 for {REDACTED}")
        self.assertEqual(run.billing_stop, run.case_phase.error)
        first, stopped = run.cases
        self.assertEqual((first.passed, first.billing_stop), (True, None))
        self.assertEqual((stopped.attempts, stopped.measured, stopped.billing_stop), ((), False, run.case_phase.error))
        self.assertEqual(self.clock.sleeps, [])  # nothing waits a billing stop out
        # It costs nothing: the meter settles the stopped request's reservation at zero, so the candidate commits the
        # cost of its attempts and nothing more, and that is the cost its result records and later runs count.
        attempts_cost = sum(attempt.cost_usd for case in run.cases for attempt in case.attempts)
        self.assertGreater(attempts_cost, 0.0)
        self.assertAlmostEqual(run.committed_usd, attempts_cost, delta=1e-12)
        summary = summarize(run, self.gate, self.sustained, 3)
        self.assertEqual(summary["cost_usd"], summary["cases_cost_usd"])
        self.assertEqual(
            (summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete",) * 3
        )
        self.assertEqual((summary["cases_not_measured_billing_stop"], summary["cases_not_run"]), (1, 1))
        self.assertEqual((summary["billing_stop"], summary["measured_failures"]), (run.case_phase.error, 0))
        self.assertNotIn("billing_stop", summary["outcomes"])
        self.assertIn("NOT MEASURED (billing stop)", self.logged[-1])

    def test_a_billing_stop_ends_the_measurement_and_its_worker_sends_nothing_more(self) -> None:
        client = FakeModelClient(valid_search(), valid_search(), billing_stop(), valid_search(), clock=self.clock)
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 50}))
        self.assertEqual(len(client.requests), 3)  # the case, one usable probe reply and the billing stop
        probe = run.probe_phase
        assert probe is not None and probe.rate is not None
        self.assertEqual((probe.status, probe.error), ("stopped_by_billing", f"{BILLING_CAUSE}: 402 for {REDACTED}"))
        self.assertEqual((probe.rate.billing_stop, probe.rate.completed, probe.rate.failed), (probe.error, 1, 0))
        self.assertFalse(probe.rate.meets_threshold)
        self.assertEqual((run.status, run.billing_stop), ("stopped_by_billing", probe.error))
        self.assertEqual(gate_verdicts(run, self.gate, 1), ("pass", "incomplete", "incomplete"))

    def test_a_billing_stop_stops_every_worker_of_the_measurement(self) -> None:
        """The other workers' first requests stay in flight until the harness records the stop's reason, which it does
        after it set the stop; then they get their replies, and none of them may send another request."""
        workers = 4
        released = threading.Event()
        client = HeldClient(workers, billing_stop(), valid_search(), released)
        sustained = self.sustained.model_copy(update={"concurrency": workers, "max_requests": 50})
        harness = Harness(self.one_case, Grader(), self.gate, sustained, self.rate_limits, self.clock.runtime())
        session = Session(client, SpendMeter(None), PAID, SignallingRedactor(released), 512, self.logged.append)
        probe = harness.measure_sustained_rate(session)
        assert probe.rate is not None
        self.assertEqual((probe.status, client.requests), ("stopped_by_billing", workers))
        self.assertEqual((probe.rate.completed, probe.rate.billing_stop), (workers - 1, probe.error))
        self.assertEqual(probe.error, f"{BILLING_CAUSE}: 402 for {REDACTED}")

    def test_a_worker_that_reserved_while_another_met_the_billing_stop_sends_nothing(self) -> None:
        """One worker's request meets the billing stop while the other worker is inside its reservation, which returns
        only once the harness has recorded the stop's reason, after it set the stop. That worker took its ticket
        before the stop, so only the check after its reservation keeps it from sending, and it gives the reservation
        back."""
        reserving, recorded = threading.Event(), threading.Event()
        meter = GatedMeter(reserving, recorded)
        client = StopWhileReserving(reserving, valid_search())
        sustained = self.sustained.model_copy(update={"concurrency": 2, "max_requests": 50})
        harness = Harness(self.one_case, Grader(), self.gate, sustained, self.rate_limits, self.clock.runtime())
        session = Session(client, meter, PAID, SignallingRedactor(recorded), 512, self.logged.append)
        probe = harness.measure_sustained_rate(session)
        assert probe.rate is not None, probe.error
        self.assertEqual((probe.status, client.requests, meter.reservations), ("stopped_by_billing", 1, 2))
        self.assertEqual((probe.rate.completed, probe.rate.failed, probe.rate.billing_stop), (0, 0, probe.error))
        self.assertEqual(probe.error, f"{BILLING_CAUSE}: 402 for {REDACTED}")
        self.assertEqual(meter.committed_usd(), 0.0)  # the billing stop costs nothing, and nothing else was sent

    def test_a_measurement_that_a_billing_stop_ended_never_meets_the_threshold(self) -> None:
        """The usable replies before the stop are already twice what the threshold needs, so only the billing stop keeps
        the measurement from meeting it: a measurement that a billing stop ended early meets no threshold (one that
        ended early because its request budget was used up can; ProbeRecordTest)."""
        needed = round(self.sustained.threshold_rpm * self.sustained.window_seconds / 60)
        usable = 2 * needed
        client = FakeModelClient(*[valid_search()] * (1 + usable), billing_stop(), valid_search(), clock=self.clock)
        run = self.run_harness(client)  # the case, then the usable probe replies, then the billing stop
        rate = run.rate
        assert rate is not None
        self.assertEqual(len(client.requests), 1 + usable + 1)
        self.assertEqual((rate.completed, rate.billing_stop), (usable, run.billing_stop))
        self.assertGreaterEqual(rate.sustained_rpm, rate.threshold_rpm)  # the replies alone would meet it
        self.assertFalse(rate.meets_threshold)
        summary = summarize(run, self.gate, self.sustained, 1)
        self.assertEqual((summary["sustained_rate_gate"], summary["sustained_rate_met"]), ("incomplete", False))


class ProbeArithmeticTest(OfflineTestCase):
    """The shipped probe settings against the harness itself: each worker completes floor(window / L) replies.

    Checks: T-LLM-01
    """

    def measure(self, latency: float, sustained: SustainedRate | None = None) -> RateRecord:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        settings = sustained or config.sustained_rate
        case_file, _ = load_cases(DEFAULT_CASES_PATH)
        clock = PerThreadClock()
        client = PacedClient(clock, latency, settings.concurrency)
        harness = Harness(case_file, Grader(), config.gate, settings, config.rate_limits, clock.runtime())
        session = Session(client, SpendMeter(None), PAID, Redactor([]), 6144, lambda _line: None, CLAUDE_STRICT)
        phase = harness.measure_sustained_rate(session)
        self.assertEqual(phase.status, "complete", phase.error)
        assert phase.rate is not None
        return phase.rate

    def test_ten_workers_reach_the_threshold_while_a_reply_takes_up_to_60_seconds(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        settings = config.sustained_rate
        self.assertEqual((settings.concurrency, settings.window_seconds, settings.max_requests), (10, 120.0, 40))
        at_60 = self.measure(60.0)
        self.assertEqual((at_60.completed, at_60.late, at_60.sustained_rpm), (20, 0, 10.0))
        self.assertTrue(at_60.meets_threshold)
        above = self.measure(60.5)
        self.assertEqual((above.completed, above.late, above.sustained_rpm), (10, 10, 5.0))
        self.assertFalse(above.meets_threshold)
        for latency in (30.0, 10.0):  # the request bound caps what the probe can show at 40 replies, 20 per minute
            with self.subTest(latency=latency):
                fast = self.measure(latency)
                self.assertEqual((fast.completed, fast.sustained_rpm), (40, 20.0))

    def test_eight_workers_reached_the_threshold_only_up_to_40_seconds(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        eight = config.sustained_rate.model_copy(update={"concurrency": 8})
        self.assertEqual(self.measure(40.0, eight).completed, 24)
        self.assertEqual(self.measure(48.0, eight).completed, 16)  # the earlier reason claimed 20 at 48 seconds

    def test_the_workers_complete_what_the_settings_docstring_states(self) -> None:
        """config.SustainedRate: workers whose replies each take L seconds complete min(max_requests, concurrency x
        floor(window_seconds / L)); the request budget caps the count, so the rate never passes 40 usable replies, 20
        per minute, with the shipped settings, as the docstring says."""
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        settings = config.sustained_rate
        for latency in (2.0, 12.0, 30.0, 31.0, 45.0, 60.0, 61.0, 120.0):
            with self.subTest(latency=latency):
                expected = min(
                    settings.max_requests, settings.concurrency * math.floor(settings.window_seconds / latency)
                )
                rate = self.measure(latency)
                self.assertEqual(rate.completed, expected)
                self.assertLessEqual(rate.sustained_rpm, settings.max_requests / (settings.window_seconds / 60))
        stated = " ".join((SustainedRate.__doc__ or "").split())
        for words in (
            "ends or when its request budget of max_requests is used up, whichever comes first",
            "min(max_requests, concurrency x floor(window_seconds / L))",
            "40 usable replies, 20 per minute",
        ):
            self.assertIn(words, stated)


class MalformedReplyTest(HarnessTestCase):
    """A malformed answer fails its attempt with a recorded reason; the candidate's run goes on.

    Checks: T-LLM-01
    """

    def test_a_malformed_claude_message_fails_its_attempt_and_the_run_goes_on(self) -> None:
        arguments = VALID_TOOL_ARGUMENTS["search_contracts"]
        sdk = real_claude_sdk(
            json_answer(message_body(tool_uses=[("search_contracts", ["not", "an", "object"])])),
            json_answer(message_body(tool_uses=[("search_contracts", arguments)])),
        )
        client = ClaudeClient(sdk.messages.create, claude_candidate(), self.redact)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05"), style=CLAUDE_STRICT)
        self.assertEqual((run.status, len(run.cases)), ("complete", 2))
        first = run.cases[0]
        self.assertTrue(first.passed)
        self.assertEqual([attempt.outcome for attempt in first.attempts], ["malformed_reply", "valid"])
        self.assertIn("the input of tool_use block 1 is a list, not a JSON object", first.attempts[0].reason)
        self.assertEqual(first.attempts[0].tool_calls[0].arguments_excerpt, '["not", "an", "object"]')
        self.assertTrue(first.attempts[0].reply_received)

    def test_a_reply_outside_the_client_contract_fails_its_attempt_not_the_run(self) -> None:
        broken = ModelReply(cast(Any, 5), None, "end_turn", "fake-model-1", usage())
        client = FakeModelClient(broken, valid_search(), clock=self.clock)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05"))
        self.assertEqual(run.status, "complete")
        attempt = run.cases[0].attempts[0]
        self.assertEqual((attempt.outcome, attempt.passed, attempt.reply_received), ("malformed_reply", False, True))
        self.assertIn("could not be graded (TypeError", attempt.reason)
        self.assertTrue(run.cases[0].passed)
        self.assertTrue(run.cases[1].passed)

    def test_usage_that_is_not_made_of_counts_is_charged_at_the_bound(self) -> None:
        odd = ModelReply(valid_search().tool_calls, None, "end_turn", None, Usage(cast(Any, "100"), 20, None))
        run = self.run_harness(FakeModelClient(odd, valid_search(), clock=self.clock))
        attempt = run.cases[0].attempts[0]
        self.assertEqual((run.status, attempt.outcome), ("complete", "valid"))
        self.assertEqual((attempt.input_tokens, attempt.usage_reported), (None, False))
        self.assertGreater(attempt.cost_usd, PAID.cost(100, 20))
        written = ModelReply(valid_search().tool_calls, None, "end_turn", None, Usage(100, 20, None, cast(Any, "4")))
        attempt = self.run_harness(FakeModelClient(written, clock=self.clock)).cases[0].attempts[0]
        self.assertFalse(attempt.usage_reported)

    def test_an_excerpt_accepts_values_that_are_not_text(self) -> None:
        self.assertEqual(excerpt(None, self.redact), "null")
        self.assertEqual(excerpt({"key": SENTINEL_ANTHROPIC}, self.redact), f'{{"key": "{REDACTED}"}}')


class RateLimitTest(HarnessTestCase):
    """A rate-limit answer uses no attempt, counts as no model failure, and is recorded.

    Checks: T-LLM-01
    """

    def test_a_rate_limit_answer_uses_no_attempt_and_is_no_model_failure(self) -> None:
        bad = tool_reply("open_section", json.dumps({"document_id": "DOC-1", "section": "2"}))
        client = FakeModelClient(rate_limited(), rate_limited(status=529), bad, valid_search(), clock=self.clock)
        run = self.run_harness(client)
        case = run.cases[0]
        self.assertTrue(case.passed)
        self.assertEqual([attempt.outcome for attempt in case.attempts], ["invalid_arguments", "valid"])
        self.assertEqual([event.before_attempt for event in case.rate_limit_events], [1, 1])
        self.assertTrue(case.measured)
        self.assertNotIn("rate_limited", summarize(run, self.gate, self.sustained, 1)["outcomes"])

    def test_the_wait_is_the_longer_of_the_retry_after_and_an_exponential_backoff(self) -> None:
        script = (rate_limited(7.0), rate_limited(), rate_limited(), rate_limited(3.0), valid_search())
        run = self.run_harness(FakeModelClient(*script, clock=self.clock))
        limits = self.rate_limits
        expected = [7.0, limits.initial_backoff_seconds * 2, limits.initial_backoff_seconds * 4]
        expected.append(max(3.0, limits.initial_backoff_seconds * 8))
        case = run.cases[0]
        self.assertEqual(self.clock.sleeps[:4], expected)
        self.assertEqual([event.waited_seconds for event in case.rate_limit_events], expected)
        self.assertEqual([event.retry_after_seconds for event in case.rate_limit_events], [7.0, None, None, 3.0])
        self.assertEqual(case.rate_limit_wait_seconds, sum(expected))
        self.assertEqual(len(case.attempts), 1)

    def test_every_rate_limit_answer_is_recorded_redacted_with_its_quota(self) -> None:
        run = self.run_harness(FakeModelClient(rate_limited(2.0, (FREE_TIER_QUOTA,)), valid_search(), clock=self.clock))
        event = run.cases[0].rate_limit_events[0]
        self.assertEqual((event.status, event.quota, event.gave_up), (429, (FREE_TIER_QUOTA,), False))
        self.assertIn(REDACTED, event.detail)
        self.assertNotIn(SENTINEL_ANTHROPIC, event.detail)
        self.assertEqual(key_tier(run)["tier"], "free")
        self.assertIn(FREE_TIER_QUOTA, key_tier(run)["source"])

    def test_a_case_whose_waits_would_pass_the_bound_is_not_measured_and_the_verdict_is_incomplete(self) -> None:
        bound = self.rate_limits.max_wait_per_case_seconds
        client = FakeModelClient(rate_limited(bound + 1), valid_search(), clock=self.clock)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05"))
        case = run.cases[0]
        self.assertEqual((case.not_measured_rate_limited, case.measured, case.attempts), (True, False, ()))
        self.assertTrue(case.rate_limit_events[0].gave_up)
        self.assertEqual(self.clock.sleeps, [])  # it gave up without waiting, and the measurement met no limit
        self.assertEqual((run.case_phase.status, len(run.cases)), ("stopped_rate_limited", 1))
        self.assertEqual(run.status, "stopped_rate_limited")
        summary = summarize(run, self.gate, self.sustained, 2)
        self.assertEqual((summary["pass_gate"], summary["a3_gate"]), ("incomplete", "incomplete"))
        self.assertEqual((summary["pass_gate_met"], summary["cases_not_measured_rate_limited"]), (False, 1))
        self.assertEqual(summary["sustained_rate_gate"], "pass")

    def test_the_bound_counts_every_wait_of_the_case(self) -> None:
        limits = self.rate_limits
        waits_that_fit = int(limits.max_wait_per_case_seconds // limits.max_backoff_seconds)
        script = [rate_limited(limits.max_backoff_seconds)] * (waits_that_fit + 1) + [valid_search()]
        run = self.run_harness(FakeModelClient(*script, clock=self.clock))
        case = run.cases[0]
        self.assertTrue(case.not_measured_rate_limited)
        self.assertEqual(len(case.rate_limit_events), waits_that_fit + 1)
        self.assertLessEqual(case.rate_limit_wait_seconds, limits.max_wait_per_case_seconds)


class WaitRecorder:
    """Test doubles of the runtime's clock, pause, checkpoint and waiting block, and of a client's send: each notes
    what it does in events, in order: "checkpoint", "wait" and "end" around a waiting block, "sleep N" and "send".
    Given interrupt_at, the waiting block raises KeyboardInterrupt as its interrupt_at-th wait begins, as the command
    line does when a stop signal is pending."""

    def __init__(self, clock: FakeClock, client: FakeModelClient, interrupt_at: int | None = None) -> None:
        self._clock = clock
        self._client = client
        self._interrupt_at = interrupt_at
        self._waits = 0
        self.events: list[str] = []

    def checkpoint(self) -> None:
        self.events.append("checkpoint")

    @contextlib.contextmanager
    def waiting(self) -> Iterator[None]:
        self._waits += 1
        if self._waits == self._interrupt_at:
            raise KeyboardInterrupt
        self.events.append("wait")
        try:
            yield
        finally:
            self.events.append("end")

    def sleep(self, seconds: float) -> None:
        self.events.append(f"sleep {seconds:g}")
        self._clock.sleep(seconds)

    def send(self, request: ModelRequest) -> ModelReply:
        self.events.append("send")
        return self._client.send(request)

    def runtime(self) -> Runtime:
        return replace(self._clock.runtime(), sleep=self.sleep, checkpoint=self.checkpoint, waiting=self.waiting)


class WaitHookTest(HarnessTestCase):
    """Where the phases let the command line interrupt them: Runtime.checkpoint and Runtime.waiting."""

    def test_each_attempt_passes_a_checkpoint_first_and_every_wait_runs_inside_the_waiting_block(self) -> None:
        """Before each attempt, a checkpoint; around each request, each rate-limit wait, each pause after a failure
        without an answer, and the measurement's wait for its workers (whose requests run inside it), the block."""
        client = FakeModelClient(rate_limited(1.0), ProviderError("server_error", "busy", 503), valid_search())
        recorder = WaitRecorder(self.clock, client)
        sustained = self.sustained.model_copy(update={"max_requests": 3})
        run = self.run_harness(recorder, runtime=recorder.runtime(), sustained=sustained)
        self.assertEqual(run.status, "complete")
        attempt = ["checkpoint", "wait", "send", "end"]
        pause = [
            "wait",
            f"sleep {self.rate_limits.initial_backoff_seconds:g}",
            "end",
        ]
        backoff = ["wait", f"sleep {self.gate.retry_backoff_seconds:g}", "end"]
        measurement = ["wait", "send", "send", "send", "end"]
        self.assertEqual(recorder.events, attempt + pause + attempt + backoff + attempt + measurement)

    def test_an_interrupt_as_a_requests_wait_begins_counts_nothing_for_that_request(self) -> None:
        """The waiting block of the second case's request raises, as it does for a pending stop signal, after that
        request's worst case was reserved: the phase is interrupted with the first case's record, and the spend it
        committed is that case's own cost, since the second request was never sent."""
        recorder = WaitRecorder(self.clock, FakeModelClient(valid_search(), clock=self.clock), interrupt_at=2)
        meter = SpendMeter(None)
        run = self.run_harness(
            recorder, case_file=self.case_file_with("R01", "R05"), meter=meter, runtime=recorder.runtime()
        )
        self.assertEqual((run.status, run.case_phase.signum, len(run.cases)), ("interrupted", signal.SIGINT, 1))
        self.assertEqual(recorder.events.count("send"), 1)
        self.assertGreater(run.cases[0].attempts[0].cost_usd, 0.0)
        self.assertEqual(run.committed_usd, run.cases[0].attempts[0].cost_usd)
        self.assertEqual(meter.committed_usd(), run.cases[0].attempts[0].cost_usd)


class PendingSignal:
    """Test double of Runtime.pending_signal: answers signum to its first call, as the command line does when a stop
    signal came between two waits and was not raised yet, and None to every later call; calls counts the calls."""

    def __init__(self, signum: int | None) -> None:
        self._signum = signum
        self.calls = 0

    def __call__(self) -> int | None:
        self.calls += 1
        signum, self._signum = self._signum, None
        return signum


def closed_terminal(_line: str) -> None:
    """Test double of a phase's log on a terminal that was closed: every print fails with EIO."""
    raise OSError(errno.EIO, "Input/output error")


class FailingLog:
    """Test double of a phase's log on a terminal that closes while one case runs: every line that starts with prefix
    fails with EIO and is counted in failed; every other line is kept in printed."""

    def __init__(self, prefix: str) -> None:
        self._prefix = prefix
        self.printed: list[str] = []
        self.failed = 0

    def __call__(self, line: str) -> None:
        if line.startswith(self._prefix):
            self.failed += 1
            raise OSError(errno.EIO, "Input/output error")
        self.printed.append(line)


class LateSignal:
    """Test double of Runtime.pending_signal for a stop signal that comes only while a measurement waits for its
    requests in flight: it answers None until arrived is set and then, once, signum; taken says whether it did."""

    def __init__(self, signum: int) -> None:
        self._signum = signum
        self.arrived = False
        self.taken = False

    def __call__(self) -> int | None:
        if not self.arrived or self.taken:
            return None
        self.taken = True
        return self._signum


class SignalWhileShuttingDown(ThreadPoolExecutor):
    """Test double of the measurement's thread pool: a real ThreadPoolExecutor whose shutdown, the wait for the requests
    in flight, first lets a LateSignal arrive."""

    def __init__(self, max_workers: int, late: LateSignal) -> None:
        super().__init__(max_workers=max_workers)
        self._late = late

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._late.arrived = True
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


class PendingSignalTest(HarnessTestCase):
    """Whatever a phase catches while a stop signal is pending counts as that signal's interrupt
    (Runtime.pending_signal): a failure, an exit request (which still comes back to be raised) or an interrupt that no
    signal raised."""

    def harness(self, pending: PendingSignal) -> Harness:
        runtime = replace(self.clock.runtime(), pending_signal=pending)
        cases = self.case_file_with("R01", "R05")
        return Harness(cases, Grader(), self.gate, self.sustained, self.rate_limits, runtime)

    def session(self, client: Any, log: Any = None) -> Session:
        return Session(client, SpendMeter(None), PAID, self.redact, 512, log or self.logged.append)

    def test_a_print_that_fails_in_a_case_phase_while_a_signal_is_pending_reads_as_its_interrupt(self) -> None:
        """The line of the first case fails as on a closed terminal: with SIGHUP pending, the phase reads interrupted
        by SIGHUP and keeps that case; with no signal pending, it reads error with the failure, as before."""
        for pending, expected in (
            (signal.SIGHUP, ("interrupted", "the case phase was interrupted by SIGHUP", signal.SIGHUP)),
            (None, ("error", f"OSError: [Errno {errno.EIO}] Input/output error", None)),
        ):
            with self.subTest(pending=pending):
                answer = PendingSignal(pending)
                client = FakeModelClient(valid_search(), clock=self.clock)
                phase = self.harness(answer).run_cases(self.session(client, closed_terminal))
                self.assertEqual((phase.status, phase.error, phase.signum), expected)
                self.assertEqual((len(phase.cases), phase.cases[0].passed, phase.exit_request), (1, True, None))
                self.assertEqual((answer.calls, len(client.requests)), (1, 1))

    def test_an_exit_request_or_an_interrupt_in_a_case_phase_while_a_signal_is_pending_reads_as_its_interrupt(
        self,
    ) -> None:
        """With SIGTERM pending, an exception, an exit request and an interrupt that no signal raised all read as the
        SIGTERM's interrupt; the exit request also comes back in exit_request. With none pending, a bare interrupt
        still counts as SIGINT."""
        for failure, pending, expected_signal, expects_request in (
            (RuntimeError("bug"), signal.SIGTERM, signal.SIGTERM, False),
            (SystemExit(3), signal.SIGTERM, signal.SIGTERM, True),
            (KeyboardInterrupt(), signal.SIGTERM, signal.SIGTERM, False),
            (KeyboardInterrupt(), None, signal.SIGINT, False),
        ):
            with self.subTest(failure=type(failure).__name__, pending=pending):
                client = FakeModelClient(valid_search(), failure, clock=self.clock)
                phase = self.harness(PendingSignal(pending)).run_cases(self.session(client))
                self.assertEqual((phase.status, phase.signum, len(phase.cases)), ("interrupted", expected_signal, 1))
                self.assertEqual(phase.error, f"the case phase was interrupted by {signal_name(expected_signal)}")
                self.assertIs(phase.exit_request, failure if expects_request else None)

    def test_whatever_breaks_a_measurement_while_a_signal_is_pending_reads_as_its_interrupt(self) -> None:
        """A measurement whose worker breaks, or whose first line fails as on a closed terminal, reads interrupted by
        the pending SIGHUP; an exit request still comes back in exit_request. With none pending it reads error."""
        for name, failure, log, pending in (
            ("broken worker", RuntimeError("bug"), None, signal.SIGHUP),
            ("exit request", SystemExit(4), None, signal.SIGHUP),
            ("closed terminal", None, closed_terminal, signal.SIGHUP),
            ("no signal", RuntimeError("bug"), None, None),
        ):
            with self.subTest(name=name):
                client = FakeModelClient(valid_search() if failure is None else failure, clock=self.clock)
                probe = self.harness(PendingSignal(pending)).measure_sustained_rate(self.session(client, log))
                self.assertIsNone(probe.rate)
                if pending is None:
                    self.assertEqual((probe.status, probe.error, probe.signum), ("error", "RuntimeError: bug", None))
                    continue
                self.assertEqual(
                    (probe.status, probe.error, probe.signum),
                    ("interrupted", "the sustained-rate measurement was interrupted by SIGHUP", signal.SIGHUP),
                )
                self.assertIs(probe.exit_request, failure if isinstance(failure, SystemExit) else None)
                if log is not None:
                    self.assertEqual(client.requests, [])  # it failed before any probe request

    def test_a_signal_that_comes_while_a_broken_measurement_waits_for_its_requests_came_after_the_failure(self) -> None:
        """A worker breaks the measurement, and a stop signal comes only while the measurement then waits for its
        requests in flight. The failure came first, so the measurement reads error with it, and the signal is not
        taken: it stays pending for the command line's next checkpoint."""
        late = LateSignal(signal.SIGHUP)
        runtime = replace(self.clock.runtime(), pending_signal=late)
        harness = Harness(self.one_case, Grader(), self.gate, self.sustained, self.rate_limits, runtime)
        client = FakeModelClient(RuntimeError("bug"), clock=self.clock)
        with mock.patch.object(
            harness_module, "ThreadPoolExecutor", lambda max_workers: SignalWhileShuttingDown(max_workers, late)
        ):
            probe = harness.measure_sustained_rate(self.session(client))
        self.assertTrue(late.arrived)
        self.assertEqual((probe.status, probe.error, probe.signum), ("error", "RuntimeError: bug", None))
        self.assertFalse(late.taken)

    def test_a_phase_that_catches_nothing_never_asks_for_a_pending_signal(self) -> None:
        answer = PendingSignal(signal.SIGHUP)
        harness = self.harness(answer)
        session = self.session(FakeModelClient(valid_search(), clock=self.clock))
        self.assertEqual(harness.run_cases(session).status, "complete")
        self.assertEqual(harness.measure_sustained_rate(session).status, "complete")
        self.assertEqual(answer.calls, 0)

    def test_a_billing_stop_is_decided_before_anything_about_it_is_printed(self) -> None:
        """The case phase prints nothing about a billing stop: it hands back the stop's line, which names the attempt
        that the stop kept from being sent (here the second), and its case's line in report, for the caller to print.
        So a log that fails as on a closed terminal from that case on leaves the phase stopped_by_billing with the
        reason and every record, whether a stop signal is pending or not, and the phase never asks for that signal."""
        reason = f"{BILLING_CAUSE}: 402 for {REDACTED}"
        for pending in (signal.SIGHUP, None):
            with self.subTest(pending=pending):
                answer = PendingSignal(pending)
                log = FailingLog("R05")
                client = FakeModelClient(valid_search(), text_reply("no call"), billing_stop(), clock=self.clock)
                phase = self.harness(answer).run_cases(self.session(client, log))
                self.assertEqual((phase.status, phase.error, phase.signum), ("stopped_by_billing", reason, None))
                stopped = phase.cases[-1]
                self.assertEqual((len(phase.cases), stopped.billing_stop, len(stopped.attempts)), (2, reason, 1))
                self.assertEqual(phase.report[0], f"R05: billing stop before attempt 2: {reason}; no further request")
                self.assertTrue(
                    phase.report[1].startswith("R05 NOT MEASURED (billing stop) after 1 attempt(s), last outcome "),
                    phase.report[1],
                )
                self.assertEqual(len(phase.report), 2)
                self.assertEqual((len(log.printed), log.failed), (1, 0))  # only the line of R01
                self.assertTrue(log.printed[0].startswith("R01 pass"), log.printed)
                self.assertEqual((answer.calls, len(client.requests), phase.exit_request), (0, 3, None))

    def test_both_phases_on_their_own_print_the_lines_of_a_billing_stop_once_the_case_phase_returns(self) -> None:
        """Harness.run prints the lines that a case phase ended by a billing stop hands back, in order and best effort:
        a log that cannot print them changes neither the status nor the reason."""
        reason = f"{BILLING_CAUSE}: 402 for {REDACTED}"
        for failing in (False, True):
            with self.subTest(failing=failing):
                log = FailingLog("R05" if failing else "no line starts so")
                cases = self.case_file_with("R01", "R05")
                harness = Harness(cases, Grader(), self.gate, self.sustained, self.rate_limits, self.clock.runtime())
                client = FakeModelClient(valid_search(), billing_stop(), clock=self.clock)
                run = harness.run(
                    client, meter=SpendMeter(None), rates=PAID, redact=self.redact, max_output_tokens=512, log=log
                )
                self.assertEqual((run.status, run.case_phase.error), ("stopped_by_billing", reason))
                self.assertIsNone(run.probe_phase)
                if failing:
                    self.assertEqual((len(log.printed), log.failed), (1, 2))
                    continue
                self.assertEqual(len(log.printed), 3)
                self.assertEqual(log.printed[1], f"R05: billing stop before attempt 1: {reason}; no further request")
                self.assertTrue(
                    log.printed[2].startswith("R05 NOT MEASURED (billing stop) after 0 attempt(s), last outcome none"),
                    log.printed[2],
                )


class SustainedRateTest(HarnessTestCase):
    """Checks: T-LLM-01"""

    def test_the_sustained_rate_counts_the_replies_inside_the_window(self) -> None:
        client = FakeModelClient(valid_search(), clock=self.clock)
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 100}))
        rate = run.rate
        assert rate is not None
        self.assertEqual((rate.completed, rate.late, rate.rate_limited, rate.unusable), (60, 0, 0, 0))
        self.assertEqual(rate.sustained_rpm, 60.0)
        self.assertTrue(rate.meets_threshold)
        self.assertEqual(rate.input_tokens, 6000)

    def test_only_well_formed_replies_with_a_call_or_text_count_as_completed(self) -> None:
        empty = text_reply(None)
        blank = text_reply("   ")
        malformed = ModelReply((), "{}", "end_turn", None, usage(), ("the reply holds no stop reason",))
        client = FakeModelClient(valid_search(), empty, blank, malformed, clock=self.clock)
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 100}))
        rate = run.rate
        assert rate is not None
        self.assertEqual(rate.completed, 0)
        self.assertEqual(rate.unusable, 60)
        self.assertFalse(rate.meets_threshold)

    def test_rate_limited_probes_are_counted_apart_and_paused(self) -> None:
        limited = rate_limited()
        client = FakeModelClient(valid_search(), limited, limited, valid_search(), clock=self.clock)
        sustained = self.sustained.model_copy(update={"window_seconds": 30.0, "threshold_rpm": 100.0})
        rate = self.run_harness(client, sustained=sustained).rate
        assert rate is not None
        self.assertEqual(rate.rate_limited, 2)
        self.assertEqual(rate.completed, 30 - 2 - 2 * int(sustained.backoff_seconds))
        self.assertFalse(rate.meets_threshold)

    def test_a_rate_limit_answer_gives_its_request_back_to_the_measurement(self) -> None:
        limited = rate_limited()
        client = FakeModelClient(valid_search(), limited, limited, valid_search(), clock=self.clock)
        rate = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 3})).rate
        assert rate is not None
        self.assertEqual((rate.rate_limited, rate.completed), (2, 3))  # 3 billable requests after 2 rate-limit answers

    def test_the_measurement_keeps_its_rate_limit_answers_and_honours_retry_after(self) -> None:
        client = FakeModelClient(
            valid_search(), rate_limited(9.0, (FREE_TIER_QUOTA,)), valid_search(), clock=self.clock
        )
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 100}))
        rate = run.rate
        assert rate is not None
        self.assertEqual(rate.rate_limited, 1)
        event = rate.rate_limit_events[0]
        self.assertEqual((event.retry_after_seconds, event.waited_seconds, event.before_attempt), (9.0, 9.0, None))
        self.assertEqual(event.quota, (FREE_TIER_QUOTA,))
        self.assertEqual(rate.first_rate_limit_detail, event.detail)
        self.assertNotIn(SENTINEL_ANTHROPIC, event.detail)
        self.assertEqual(rate.completed, 60 - 1 - 9)


class VerdictTest(HarnessTestCase):
    """Checks: T-LLM-01"""

    def setUp(self) -> None:
        super().setUp()
        self.two_cases = self.case_file_with("R01", "R05")
        self.strict = Gate(max_attempts=2, min_pass_fraction=1.0, retry_backoff_seconds=0.0)

    def test_a_complete_run_reads_pass_or_fail(self) -> None:
        passing = self.run_harness(FakeModelClient(valid_search(), clock=self.clock), case_file=self.two_cases)
        self.assertEqual(gate_verdicts(passing, self.strict, 2), ("pass", "pass", "pass"))
        bad = tool_reply("open_section", json.dumps({"document_id": "DOC-1", "section": "2"}))
        failing = self.run_harness(
            FakeModelClient(bad, bad, valid_search(), clock=self.clock), case_file=self.two_cases
        )
        self.assertEqual(gate_verdicts(failing, self.strict, 2), ("fail", "pass", "fail"))

    def test_a_slow_route_fails_the_rate_gate_and_an_unfinished_run_is_incomplete(self) -> None:
        slow = self.sustained.model_copy(update={"threshold_rpm": 1000.0})
        run = self.run_harness(
            FakeModelClient(valid_search(), clock=self.clock), case_file=self.two_cases, sustained=slow
        )
        self.assertEqual(gate_verdicts(run, self.strict, 2), ("pass", "fail", "fail"))
        stopped = self.run_harness(FakeModelClient(valid_search(), clock=self.clock), meter=SpendMeter(0.0001))
        self.assertEqual(gate_verdicts(stopped, self.strict, 1), ("incomplete", "incomplete", "incomplete"))
        interrupted = self.run_harness(FakeModelClient(KeyboardInterrupt(), clock=self.clock))
        self.assertEqual(gate_verdicts(interrupted, self.strict, 1), ("incomplete", "incomplete", "incomplete"))

    def test_a_stop_of_the_run_counts_only_for_a_run_whose_measurement_it_kept_from_running(self) -> None:
        complete = self.run_harness(FakeModelClient(valid_search(), clock=self.clock))
        error = RunStop("error", "the run stopped while starting another candidate: RuntimeError: no client")
        interrupt = RunStop("interrupted", "the run was interrupted while starting another candidate")
        cut_short = replace(complete, probe_phase=None, stop=error)
        self.assertEqual((cut_short.status, cut_short.error), ("error", error.reason))
        self.assertEqual(gate_verdicts(cut_short, self.strict, 1), ("pass", "incomplete", "incomplete"))
        interrupted = replace(complete, probe_phase=None, stop=interrupt)
        self.assertEqual((interrupted.status, interrupted.error), ("interrupted", interrupt.reason))
        billing = RunStop("stopped_by_billing", "the run stopped at once at a billing stop of another candidate")
        billed = replace(complete, probe_phase=None, stop=billing)
        self.assertEqual(
            (billed.status, billed.error, billed.billing_stop), ("stopped_by_billing", billing.reason, billing.reason)
        )
        self.assertEqual(gate_verdicts(billed, self.strict, 1), ("pass", "incomplete", "incomplete"))
        self.assertEqual((cut_short.billing_stop, interrupted.billing_stop), (None, None))  # not a billing stop
        self.assertIsNone(replace(complete, stop=billing).billing_stop)  # measured: no stop cut it short
        without_reason = replace(complete, probe_phase=None)
        self.assertEqual((without_reason.status, without_reason.error), ("interrupted", None))
        measured = replace(complete, stop=error)
        self.assertEqual((measured.status, measured.error), ("complete", None))
        broken = replace(self.run_harness(FakeModelClient(ValueError("bad client"), clock=self.clock)), stop=error)
        self.assertEqual((broken.status, broken.error), ("error", "ValueError: bad client"))

    def test_the_statuses_documented_for_a_run_cut_short_are_those_that_a_stop_carries(self) -> None:
        """A run cut short reads its stop's own status (CandidateRun.status), so the docstrings of CandidateRun.status
        and of RunStop name every status that a RunStop can carry, each with what gives it."""
        statuses = get_args(get_type_hints(RunStop)["status"])
        self.assertEqual(set(statuses), {"interrupted", "stopped_by_billing", "error"})
        for documented in (inspect.getdoc(CandidateRun.status), inspect.getdoc(RunStop)):
            assert documented is not None
            words = " ".join(documented.split())
            for status in statuses:
                self.assertIn(f" {status} after ", words)

    def test_the_tier_is_unknown_unless_a_quota_states_it(self) -> None:
        run = self.run_harness(
            FakeModelClient(rate_limited(1.0, ("RequestsPerMinute",)), valid_search(), clock=self.clock)
        )
        self.assertEqual(key_tier(run)["tier"], "unknown")


class FigureTest(OfflineTestCase):
    """Checks: T-LLM-01"""

    def test_the_nearest_rank_percentile(self) -> None:
        values = [float(value) for value in range(1, 21)]
        self.assertEqual(nearest_rank(values, 0.95), 19.0)
        self.assertEqual(nearest_rank(values, 0.5), 10.0)
        self.assertEqual(nearest_rank([7.0], 0.95), 7.0)
        self.assertIsNone(nearest_rank([], 0.95))

    def test_48_of_50_passes_meet_a_gate_of_95_percent(self) -> None:
        gate = Gate(max_attempts=2, min_pass_fraction=0.95, retry_backoff_seconds=0.0)
        self.assertEqual(required_passes(gate, 50), 48)
        self.assertEqual(required_passes(gate, 20), 19)


def local_error(detail: str = f"RuntimeError: Cannot send a request, near {SENTINEL_ANTHROPIC}") -> ProviderError:
    """A local error as a route client raises one: the client failed before any answer arrived."""
    return ProviderError("local_error", detail)


class LocalErrorTest(HarnessTestCase):
    """A local error is no measurement: no attempt, no cost, the phase ends at once with status error.

    Checks: T-LLM-01
    """

    def test_a_local_error_ends_the_case_phase_at_once_uncharged_and_the_verdict_is_incomplete(self) -> None:
        client = FakeModelClient(valid_search(), local_error(), valid_search(), clock=self.clock)
        meter = SpendMeter(None)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05", "S01"), meter=meter)
        self.assertEqual((run.status, len(run.cases), len(client.requests)), ("error", 2, 2))
        first, second = run.cases
        self.assertEqual((first.passed, first.local_error), (True, None))
        self.assertEqual((second.attempts, second.measured, second.passed), ((), False, False))
        assert second.local_error is not None and run.error is not None
        self.assertEqual(second.local_error, f"RuntimeError: Cannot send a request, near {REDACTED}")
        self.assertIn("a local error ended the case phase at R05", run.error)
        self.assertIn(second.local_error, run.error)
        self.assertNotIn(SENTINEL_ANTHROPIC, run.error)
        self.assertIsNone(run.probe_phase)  # an error is no phase that a measurement follows
        self.assertAlmostEqual(meter.committed_usd(), first.attempts[0].cost_usd)  # the local error cost nothing
        self.assertIn("R05 NOT MEASURED (local error) after 0 attempt(s)", self.logged[-1])
        summary = summarize(run, self.gate, self.sustained, 3)
        self.assertEqual(
            (summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete",) * 3
        )
        self.assertEqual(
            (summary["cases_not_measured_local_error"], summary["cases_not_run"], summary["local_error"]),
            (1, 1, second.local_error),
        )
        self.assertEqual((summary["measured_failures"], summary["requests"]), (0, 1))

    def test_a_local_error_on_a_second_attempt_keeps_the_first_and_leaves_the_case_unmeasured(self) -> None:
        bad = tool_reply("search_contracts", json.dumps({"vendor_id": "V-42", "query": "unit price"}))
        client = FakeModelClient(bad, local_error(), clock=self.clock)
        run = self.run_harness(client)
        (case,) = run.cases
        self.assertEqual(
            ([attempt.outcome for attempt in case.attempts], case.measured), (["invalid_arguments"], False)
        )
        self.assertEqual(gate_verdicts(run, self.gate, 1), ("incomplete", "incomplete", "incomplete"))

    def test_a_local_error_ends_the_measurement_and_its_workers_send_nothing_more(self) -> None:
        client = FakeModelClient(valid_search(), valid_search(), local_error(), valid_search(), clock=self.clock)
        run = self.run_harness(client)
        probe = run.probe_phase
        assert probe is not None and probe.rate is not None and probe.error is not None
        rate = probe.rate
        self.assertEqual((probe.status, len(client.requests)), ("error", 3))  # the case, one usable probe, the error
        self.assertIn("a local error ended the sustained-rate measurement", probe.error)
        self.assertEqual(
            (rate.local_error, rate.ended_by, rate.completed),
            (f"RuntimeError: Cannot send a request, near {REDACTED}", "local_error", 1),
        )
        self.assertEqual(rate.failures_by_kind, {"local_error": 1})
        assert rate.first_failure is not None
        self.assertEqual((rate.first_failure["kind"], rate.first_failure["reason"]), ("local_error", rate.local_error))
        self.assertFalse(rate.meets_threshold)
        self.assertEqual(rate.cost_usd, PAID.cost(100, 20))  # the usable reply only
        summary = summarize(run, self.gate, self.sustained, 1)
        self.assertEqual((summary["pass_gate"], summary["sustained_rate_gate"]), ("pass", "incomplete"))
        self.assertEqual(summary["local_error"], rate.local_error)


class ProbeRecordTest(HarnessTestCase):
    """What the result records of a measurement: how it ended, how long it ran and why its requests failed.

    Checks: T-LLM-01
    """

    def test_the_failures_of_a_measurement_are_counted_by_kind_with_the_first_reason(self) -> None:
        client = FakeModelClient(
            valid_search(),
            ProviderError("server_error", f"503 near {SENTINEL_ANTHROPIC}", 503),
            ProviderError("transport_error", "ConnectError: refused"),
            rate_limited(),
            valid_search(),
            clock=self.clock,
        )
        rate = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 6})).rate
        assert rate is not None and rate.first_failure is not None
        self.assertEqual(rate.failures_by_kind, {"server_error": 1, "transport_error": 1})
        self.assertEqual((rate.failed, rate.rate_limited, rate.completed), (2, 1, 4))
        self.assertEqual(
            rate.first_failure, {"kind": "server_error", "at_seconds": 0.0, "reason": f"503 near {REDACTED}"}
        )
        self.assertEqual((rate.unusable, rate.unusable_by_kind, rate.first_unusable), (0, {}, None))

    def test_a_probe_whose_every_reply_halts_at_the_bound_says_why(self) -> None:
        """Every probe reply stops at max_tokens (a reply that thinks past the probe's output bound): the measurement
        completes and fails its threshold, and its record says why, by cause and with the first reason."""
        client = FakeModelClient(valid_search(), halted("max_tokens"), clock=self.clock)
        run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 40}))
        probe = run.probe_phase
        assert probe is not None and probe.rate is not None
        rate = probe.rate
        self.assertEqual(
            (probe.status, rate.ended_by, rate.completed, rate.failed), ("complete", "request_budget", 0, 0)
        )
        self.assertEqual((rate.unusable, rate.unusable_by_kind, rate.failures_by_kind), (40, {"max_tokens": 40}, {}))
        self.assertEqual(
            rate.first_unusable, {"kind": "max_tokens", "at_seconds": 0.0, "reason": "the reply halted: max_tokens"}
        )
        self.assertEqual(gate_verdicts(run, self.gate, 1)[1], "fail")
        document = _rate_document(rate)
        assert document is not None
        self.assertEqual(
            (document["unusable_by_kind"], document["first_unusable"]), ({"max_tokens": 40}, rate.first_unusable)
        )

    def test_the_unusable_replies_of_a_measurement_are_counted_by_cause_with_the_first_reason(self) -> None:
        malformed = ModelReply((), "{}", "end_turn", None, usage(), (f"a problem near {SENTINEL_ANTHROPIC}",))
        client = FakeModelClient(
            valid_search(),
            malformed,
            text_reply("   "),
            halted("refusal"),
            halted("unexpected_stop"),
            halted("max_tokens"),
            valid_search(),
            clock=self.clock,
        )
        rate = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": 6})).rate
        assert rate is not None
        self.assertEqual((rate.completed, rate.unusable), (1, 5))
        self.assertEqual(
            rate.unusable_by_kind,
            {"empty_reply": 1, "malformed_reply": 1, "max_tokens": 1, "refusal": 1, "unexpected_stop": 1},
        )
        self.assertEqual(
            rate.first_unusable,
            {
                "kind": "malformed_reply",
                "at_seconds": 0.0,
                "reason": f"the reply is malformed: a problem near {REDACTED}",
            },
        )

    def test_the_first_unusable_reply_is_the_earliest_of_every_worker(self) -> None:
        clock = PerThreadClock()
        done = (60.0, valid_search())  # past the end of the window: the worker stops
        client = PerWorkerClient(
            clock,
            [(10.0, valid_search()), (0.0, halted("refusal")), done],
            [(4.0, valid_search()), (0.0, halted("max_tokens")), done],
        )
        sustained = self.sustained.model_copy(update={"concurrency": 2, "max_requests": 50})
        harness = Harness(self.one_case, Grader(), self.gate, sustained, self.rate_limits, clock.runtime())
        probe = harness.measure_sustained_rate(
            Session(client, SpendMeter(None), PAID, self.redact, 512, self.logged.append)
        )
        rate = probe.rate
        assert rate is not None
        self.assertEqual(rate.unusable_by_kind, {"max_tokens": 1, "refusal": 1})
        self.assertEqual(
            rate.first_unusable, {"kind": "max_tokens", "at_seconds": 4.0, "reason": "the reply halted: max_tokens"}
        )

    def test_the_readme_names_every_way_a_measurement_can_end(self) -> None:
        text = " ".join((PACKAGE_DIRECTORY / "README.md").read_text(encoding="utf-8").split())
        listed = re.search(r"`sustained_rate\.ended_by`: (.*?)\. ", text)
        assert listed is not None
        self.assertEqual(set(re.findall(r"`([a-z_]+)`", listed.group(1))), set(get_args(ProbeEnd)))

    def test_a_measurement_ends_when_its_window_ends_or_its_request_budget_is_used_up(self) -> None:
        """Each fake request takes 1 s: 50 requests end the measurement after 50 s of its 60-second window; with a
        budget of 100 the window ends it after 60 requests. Both ended normally, so both verdicts are pass or fail."""
        for budget, ended_by, elapsed, completed in ((50, "request_budget", 50.0, 50), (100, "window", 60.0, 60)):
            with self.subTest(budget=budget):
                self.clock = FakeClock()
                client = FakeModelClient(valid_search(), clock=self.clock)
                run = self.run_harness(client, sustained=self.sustained.model_copy(update={"max_requests": budget}))
                probe = run.probe_phase
                assert probe is not None and probe.rate is not None
                self.assertEqual(probe.status, "complete")
                self.assertEqual((probe.rate.ended_by, probe.rate.elapsed_seconds), (ended_by, elapsed))
                self.assertEqual((probe.rate.completed, probe.rate.failures_by_kind), (completed, {}))
                summary = summarize(run, self.gate, self.sustained, 1)
                self.assertEqual(summary["sustained_rate_gate"], "pass")
                self.assertEqual(
                    (summary["sustained_rate_ended_by"], summary["sustained_rate_elapsed_seconds"]), (ended_by, elapsed)
                )

    def test_the_spend_limit_ends_a_measurement_early_and_its_verdict_is_incomplete(self) -> None:
        # A reply without usage is charged at its bound, so the meter fills as the bounds say.
        unmetered = tool_reply("search_contracts", json.dumps(VALID_TOOL_ARGUMENTS["search_contracts"]), NO_USAGE)
        client = FakeModelClient(unmetered, clock=self.clock)
        case = build_request(self.one_case, self.one_case.case("R01"))
        probe = build_request(
            self.one_case, self.one_case.case("R01"), max_output_tokens=self.sustained.max_output_tokens
        )
        # Room for the case's request and two probe requests at their bounds.
        limit = worst_case_cost(case, PAID, 512) + 2 * worst_case_cost(probe, PAID, 512)
        run = self.run_harness(client, meter=SpendMeter(limit))
        rate = run.rate
        self.assertEqual(run.case_phase.status, "complete")
        assert rate is not None
        self.assertEqual(
            (run.probe_phase.status if run.probe_phase else None, rate.ended_by), ("stopped_at_cap", "spend_limit")
        )
        self.assertEqual(gate_verdicts(run, self.gate, 1)[1], "incomplete")


def access_error(detail: str = f"ClientError: 403 PERMISSION_DENIED near {SENTINEL_ANTHROPIC}") -> ProviderError:
    """An access error as a route client raises one: the provider refused the key, its permission or the model."""
    return ProviderError("access_error", detail, 403)


class PerWorkerClient:
    """Test double of a ModelClient for a measurement with several workers on a PerThreadClock: each worker's thread
    takes the next script on its first request, and every worker's first request waits until each has sent one, so
    that every worker runs in a thread of its own. A script item is the seconds the request takes on that thread's
    clock and the reply or failure it gets; the last item repeats."""

    def __init__(self, clock: PerThreadClock, *scripts: list[tuple[float, ModelReply | ProviderError]]) -> None:
        self._clock = clock
        self._scripts = [list(script) for script in scripts]
        self._barrier = threading.Barrier(len(scripts), timeout=10)
        self._lock = threading.Lock()
        self._local = threading.local()
        self.requests = 0

    def send(self, request: ModelRequest) -> ModelReply:
        script: list[tuple[float, ModelReply | ProviderError]] | None = getattr(self._local, "script", None)
        with self._lock:
            self.requests += 1
            if script is None:
                script = self._scripts.pop(0)
                self._local.script = script
                first = True
            else:
                first = False
        if first:
            self._barrier.wait()
        seconds, item = script.pop(0) if len(script) > 1 else script[0]
        self._clock.advance(seconds)
        if isinstance(item, ProviderError):
            raise item
        return item


class StoppingFailureTest(HarnessTestCase):
    """A local error and an access error are no measurement of the model: either stops every worker of a measurement,
    counts as a failure of it, and keeps it from meeting its threshold whatever its rate.

    Checks: T-LLM-01
    """

    def test_an_access_error_ends_the_case_phase_at_once_uncharged_and_the_verdict_is_incomplete(self) -> None:
        client = FakeModelClient(valid_search(), access_error(), valid_search(), clock=self.clock)
        meter = SpendMeter(None)
        run = self.run_harness(client, case_file=self.case_file_with("R01", "R05", "S01"), meter=meter)
        self.assertEqual((run.status, len(run.cases), len(client.requests)), ("error", 2, 2))
        first, second = run.cases
        self.assertEqual((first.passed, first.access_error), (True, None))
        self.assertEqual((second.attempts, second.measured, second.local_error), ((), False, None))
        assert second.access_error is not None and run.error is not None
        self.assertEqual(second.access_error, f"ClientError: 403 PERMISSION_DENIED near {REDACTED}")
        self.assertIn("an access error ended the case phase at R05", run.error)
        self.assertIn("refused the key, its permission or the model", run.error)
        self.assertEqual((run.access_error, run.local_error, run.probe_phase), (second.access_error, None, None))
        self.assertAlmostEqual(meter.committed_usd(), first.attempts[0].cost_usd)  # the access error cost nothing
        self.assertIn("R05 NOT MEASURED (access error) after 0 attempt(s)", self.logged[-1])
        summary = summarize(run, self.gate, self.sustained, 3)
        self.assertEqual(
            (summary["pass_gate"], summary["sustained_rate_gate"], summary["a3_gate"]), ("incomplete",) * 3
        )
        self.assertEqual(
            (summary["cases_not_measured_access_error"], summary["cases_not_run"], summary["access_error"]),
            (1, 1, second.access_error),
        )
        self.assertEqual((summary["measured_failures"], summary["cases_not_measured_local_error"]), (0, 0))
        self.assertIn("API_KEY_INVALID", summary["access_error_rule"])

    def test_a_stopping_failure_of_one_worker_stops_every_worker_of_the_measurement(self) -> None:
        """The other workers' first requests stay in flight until the harness records the failure's reason, which it
        does after it set the stop; then they get their replies, and none of them may send another request."""
        workers = 3
        for kind, failure in (("local_error", local_error()), ("access_error", access_error())):
            with self.subTest(kind):
                released = threading.Event()
                client = HeldClient(workers, failure, valid_search(), released)
                sustained = self.sustained.model_copy(update={"concurrency": workers, "max_requests": 50})
                harness = Harness(self.one_case, Grader(), self.gate, sustained, self.rate_limits, self.clock.runtime())
                redact = SignallingRedactor(released, failure.detail.split(" near ")[0])
                session = Session(client, SpendMeter(None), PAID, redact, 512, self.logged.append)
                probe = harness.measure_sustained_rate(session)
                rate = probe.rate
                assert rate is not None and probe.error is not None
                self.assertEqual((probe.status, client.requests), ("error", workers))  # nothing after the failure
                self.assertEqual((rate.ended_by, rate.completed, rate.failed), (kind, workers - 1, 1))
                self.assertEqual(rate.failures_by_kind, {kind: 1})
                self.assertEqual(getattr(rate, kind), f"{failure.detail.split(' near ')[0]} near {REDACTED}")
                self.assertFalse(rate.meets_threshold)

    def test_a_measurement_that_a_stopping_failure_ended_never_meets_the_threshold(self) -> None:
        """The usable replies before the failure are twice what the threshold needs: only the failure keeps the
        measurement from meeting it, and the failure counts in failed and failures_by_kind."""
        needed = round(self.sustained.threshold_rpm * self.sustained.window_seconds / 60)
        usable = 2 * needed
        for kind, failure in (("local_error", local_error()), ("access_error", access_error())):
            with self.subTest(kind):
                self.clock = FakeClock()
                client = FakeModelClient(*[valid_search()] * (1 + usable), failure, valid_search(), clock=self.clock)
                run = self.run_harness(client)
                rate = run.rate
                assert rate is not None
                self.assertEqual(len(client.requests), 1 + usable + 1)
                self.assertEqual((rate.completed, rate.failed, rate.failures_by_kind), (usable, 1, {kind: 1}))
                self.assertGreaterEqual(rate.sustained_rpm, rate.threshold_rpm)  # the replies alone would meet it
                self.assertFalse(rate.meets_threshold)
                self.assertEqual(gate_verdicts(run, self.gate, 1), ("pass", "incomplete", "incomplete"))

    def test_the_first_failure_is_the_earliest_of_every_worker(self) -> None:
        """Two workers, each on a clock of its own: one fails at 10 s, the other at 4 s, so the first failure is the one
        sent at 4 s, whichever worker's tally comes first."""
        clock = PerThreadClock()
        late = ProviderError("server_error", "a late failure", 500)
        early = ProviderError("server_error", "an early failure", 500)
        done = (60.0, valid_search())  # past the end of the window: the worker stops
        client = PerWorkerClient(
            clock, [(10.0, valid_search()), (0.0, late), done], [(4.0, valid_search()), (0.0, early), done]
        )
        sustained = self.sustained.model_copy(update={"concurrency": 2, "max_requests": 50})
        harness = Harness(self.one_case, Grader(), self.gate, sustained, self.rate_limits, clock.runtime())
        probe = harness.measure_sustained_rate(
            Session(client, SpendMeter(None), PAID, self.redact, 512, self.logged.append)
        )
        rate = probe.rate
        assert rate is not None
        self.assertEqual((probe.status, rate.failed, rate.failures_by_kind), ("complete", 2, {"server_error": 2}))
        self.assertEqual(rate.first_failure, {"kind": "server_error", "at_seconds": 4.0, "reason": "an early failure"})
