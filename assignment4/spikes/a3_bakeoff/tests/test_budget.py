"""List-price cost: the worst-case bound, the cost of a reply, the projection, the spend meter and the allowance."""

import math
import threading

from ..budget import (
    CACHE_WRITE_PRICE_FACTOR,
    FRAMING_TOKENS,
    Allowance,
    Rates,
    SpendMeter,
    estimated_input_tokens,
    failure_cost,
    largest_prompt_tokens,
    projected_cost,
    reply_cost,
    worst_case_cost,
)
from ..cases import CLAUDE_STRICT, DEFAULT_CASES_PATH, PORTABLE, build_request, feedback_text, load_cases
from ..cases import FEEDBACK_REASON_LIMIT as LIMIT
from ..providers import Usage
from .fakes import OfflineTestCase

RATES = Rates(0.30, 2.50)


class CostTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)

    def test_the_cost_of_tokens_follows_the_list_price(self) -> None:
        self.assertTrue(math.isclose(RATES.cost(1_000_000, 1_000_000), 2.80))
        self.assertTrue(math.isclose(RATES.cost(2000, 400), 0.0016))

    def test_a_cache_write_costs_twice_the_input_price_and_never_more_than_the_prompt(self) -> None:
        self.assertEqual(CACHE_WRITE_PRICE_FACTOR, 2.0)
        self.assertTrue(math.isclose(RATES.cost(1000, 0, 400), 1400 * 0.30 / 1_000_000))
        self.assertTrue(math.isclose(RATES.cost(1000, 0, 5000), 2000 * 0.30 / 1_000_000))
        self.assertTrue(
            math.isclose(reply_cost(Usage(1000, 100, None, 400), RATES, 0.5)[0], RATES.cost(1000, 100, 400))
        )

    def test_the_input_bound_counts_more_tokens_than_a_tokenizer_would_and_the_tool_use_prompt(self) -> None:
        request = build_request(self.case_file, self.case_file.case("S01"))
        characters = len(request.system) + len(request.user)
        self.assertGreater(estimated_input_tokens(request), characters / 4)
        self.assertGreaterEqual(FRAMING_TOKENS, 286)  # the tool-use system prompt of the Claude 5.5 models

    def test_a_reply_without_usage_is_charged_at_the_bound(self) -> None:
        self.assertEqual(reply_cost(Usage(None, None, None), RATES, 0.5), (0.5, False))
        cost, reported = reply_cost(Usage(1000, 100, None), RATES, 0.5)
        self.assertTrue(reported)
        self.assertTrue(math.isclose(cost, 0.00055))

    def test_only_a_failure_that_may_have_been_billed_is_charged(self) -> None:
        self.assertEqual(failure_cost("rate_limited", 0.5), 0.0)
        self.assertEqual(failure_cost("billing_stop", 0.5), 0.0)  # an answer that the account cannot pay costs nothing
        self.assertEqual(failure_cost("client_error", 0.5), 0.0)
        self.assertEqual(failure_cost("timeout", 0.5), 0.5)
        self.assertEqual(failure_cost("transport_error", 0.5), 0.5)

    def test_a_request_with_its_own_output_bound_is_charged_at_that_bound(self) -> None:
        own = build_request(self.case_file, self.case_file.case("R05"), max_output_tokens=100)
        plain = build_request(self.case_file, self.case_file.case("R05"))
        difference = worst_case_cost(plain, RATES, 2048) - worst_case_cost(own, RATES, 2048)
        self.assertTrue(math.isclose(difference, RATES.cost(0, 2048 - 100)))

    def test_the_projection_counts_every_attempt_and_every_probe_request_in_the_style(self) -> None:
        cases = [self.case_file.case("R01"), self.case_file.case("S01")]
        probe = self.case_file.case("R05")
        note = feedback_text("x" * LIMIT)
        for style in (PORTABLE, CLAUDE_STRICT):
            with self.subTest(style=style.name):
                probe_request = build_request(self.case_file, probe, style=style, max_output_tokens=64)
                expected = 3 * worst_case_cost(probe_request, RATES, 256)
                for case in cases:
                    expected += worst_case_cost(build_request(self.case_file, case, style=style), RATES, 256)
                    expected += worst_case_cost(build_request(self.case_file, case, note, style), RATES, 256)
                projected = projected_cost(
                    self.case_file,
                    cases,
                    probe,
                    RATES,
                    style=style,
                    max_output_tokens=256,
                    probe_max_output_tokens=64,
                    max_attempts=2,
                    probe_requests=3,
                )
                self.assertTrue(math.isclose(projected, expected))
        portable = projected_cost(
            self.case_file,
            cases,
            probe,
            RATES,
            style=PORTABLE,
            max_output_tokens=256,
            probe_max_output_tokens=64,
            max_attempts=2,
            probe_requests=3,
        )
        strict = projected_cost(
            self.case_file,
            cases,
            probe,
            RATES,
            style=CLAUDE_STRICT,
            max_output_tokens=256,
            probe_max_output_tokens=64,
            max_attempts=2,
            probe_requests=3,
        )
        for case in (*cases, probe):  # both styles send the same text: only the schema copies differ
            portable_request = build_request(self.case_file, case, style=PORTABLE)
            strict_request = build_request(self.case_file, case, style=CLAUDE_STRICT)
            self.assertEqual(
                (strict_request.system, strict_request.user), (portable_request.system, portable_request.user)
            )
        self.assertGreater(strict, portable)  # the strict copies carry the moved keywords in longer descriptions

    def test_the_largest_prompt_is_the_largest_input_bound_of_any_request(self) -> None:
        cases = list(self.case_file.cases)
        probe = self.case_file.case("R05")
        largest = largest_prompt_tokens(self.case_file, cases, probe, style=CLAUDE_STRICT, probe_max_output_tokens=64)
        retry = feedback_text("x" * LIMIT)
        bounds = [estimated_input_tokens(build_request(self.case_file, case, retry, CLAUDE_STRICT)) for case in cases]
        self.assertEqual(largest, max(bounds))
        self.assertLess(largest, 100_000)  # far below the prompt size up to which the Haiku price holds

    def test_a_no_charge_route_projects_zero(self) -> None:
        projected = projected_cost(
            self.case_file,
            self.case_file.cases,
            self.case_file.case("R05"),
            Rates(0.0, 0.0),
            style=PORTABLE,
            max_output_tokens=2048,
            probe_max_output_tokens=1024,
            max_attempts=2,
            probe_requests=200,
        )
        self.assertEqual(projected, 0.0)


class SpendMeterTest(OfflineTestCase):
    def test_a_reservation_that_could_pass_the_limit_is_refused(self) -> None:
        meter = SpendMeter(1.0)
        self.assertTrue(meter.reserve(0.6))
        self.assertFalse(meter.reserve(0.6))
        meter.settle(0.6, 0.1)
        self.assertTrue(meter.reserve(0.6))
        self.assertTrue(math.isclose(meter.committed_usd(), 0.7))

    def test_a_meter_without_a_limit_never_refuses(self) -> None:
        meter = SpendMeter(None)
        self.assertTrue(meter.reserve(1e9))
        meter.settle(1e9, 0.0)
        self.assertEqual(meter.committed_usd(), 0.0)

    def test_concurrent_requests_never_pass_the_limit(self) -> None:
        meter = SpendMeter(1.0)
        accepted: list[int] = []
        lock = threading.Lock()

        def spend() -> None:
            for _ in range(50):
                if meter.reserve(0.01):
                    meter.settle(0.01, 0.01)
                    with lock:
                        accepted.append(1)

        threads = [threading.Thread(target=spend) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertLessEqual(meter.committed_usd(), 1.0 + 1e-9)
        self.assertGreaterEqual(len(accepted), 99)


class AllowanceTest(OfflineTestCase):
    def allowance(self, **spent: float) -> Allowance:
        return Allowance(approvals={"claude_api": 25.0, "gemini_api": 3.0}, cap_usd=45.0, spent=spent)

    def test_a_paid_worst_case_is_held_to_its_routes_approval_and_to_the_cap(self) -> None:
        allowance = self.allowance()
        self.assertIsNone(allowance.refusal("claude_api", 25.0))
        self.assertEqual(
            allowance.refusal("gemini_api", 3.5),
            "its worst-case cost of USD 3.5000 exceeds the remaining approved spend of route 3 (gemini_api), "
            "USD 3.0000",
        )
        self.assertIsNone(allowance.refusal("claude_api", 3.5))  # another route's approval is not this one's

    def test_prior_spend_counts_against_its_route_and_the_cap_and_other_spend_against_the_cap_only(self) -> None:
        spent = self.allowance(claude_api=10.0, gemini_api=1.0, other=30.0)
        self.assertEqual((spent.route_left_usd("claude_api"), spent.route_left_usd("gemini_api")), (15.0, 2.0))
        self.assertEqual(spent.cap_left_usd, 4.0)
        self.assertEqual(
            spent.refusal("claude_api", 16.0),
            "its worst-case cost of USD 16.0000 exceeds the remaining approved spend of route 4 (claude_api), "
            "USD 15.0000, and the remaining cap of USD 4.0000",
        )
        self.assertEqual(
            spent.refusal("claude_api", 5.0),
            "its worst-case cost of USD 5.0000 exceeds the remaining cap of USD 4.0000",
        )
        self.assertEqual(self.allowance(other=50.0).cap_left_usd, 0.0)

    def test_a_route_without_an_approval_has_nothing_left(self) -> None:
        allowance = Allowance(approvals={"gemini_api": 3.0}, cap_usd=45.0, spent={})
        self.assertEqual(allowance.route_left_usd("claude_api"), 0.0)
        self.assertIsNotNone(allowance.refusal("claude_api", 0.01))

    def test_a_reservation_holds_until_the_candidate_settles_what_it_committed(self) -> None:
        allowance = self.allowance()
        allowance.reserve("claude_api", 20.0)
        self.assertIsNotNone(allowance.refusal("claude_api", 10.0))
        self.assertIsNone(allowance.refusal("gemini_api", 3.0))
        allowance.settle("claude_api", 20.0, 2.5)
        self.assertIsNone(allowance.refusal("claude_api", 10.0))
        self.assertTrue(math.isclose(allowance.route_left_usd("claude_api"), 22.5))
        self.assertTrue(math.isclose(allowance.cap_left_usd, 42.5))
