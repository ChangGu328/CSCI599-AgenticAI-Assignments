"""The configuration: candidates of routes 3 and 4, the approvals per route and the cap, prices with source and date."""

import json
import math
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from ..budget import Rates, rates_for
from ..config import DEFAULT_CONFIG_PATH, ClaudeCandidate, ConfigError, GeminiCandidate, Price, load_config
from .fakes import OfflineTestCase

# The owner's current approvals of the paid parts of the bake-off: USD 3 for Gemini, USD 25 for Claude (ADR 0036).
GEMINI_APPROVAL_RECORD = (
    "planning/prompts/2026-11-21T012312Z-owner-allows-agent-generated-db-passwords-and-gemini-spend-up-to-usd-3.md"
)
CLAUDE_APPROVAL_RECORD = (
    "planning/prompts/2026-11-21T040800Z-owner-approves-anthropic-lock-pr-and-claude-spend-up-to-usd-25.md"
)
CLAUDE_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")
# The list prices of the Claude models per million tokens (input, output), confirmed on the live pricing page.
CLAUDE_PRICES = {"claude-haiku-5-5": (0.1, 0.5), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}


def shipped_config() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    return document


def approval(document: dict[str, Any], provider: str) -> dict[str, Any]:
    entry: dict[str, Any] = next(item for item in document["approved_spend"] if item["provider"] == provider)
    return entry


class ConfigTest(OfflineTestCase):
    def load_variant(self, document: dict[str, Any]) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "variant.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            load_config(path)

    def test_the_configuration_schema_is_version_3_and_an_earlier_one_is_refused(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(config.schema_id, "a4-a3-bakeoff-config/3")
        document = shipped_config()
        document["schema"] = "a4-a3-bakeoff-config/2"
        with self.assertRaisesRegex(ConfigError, "schema"):
            self.load_variant(document)

    def test_the_shipped_configuration_holds_routes_3_and_4_and_the_cap_of_adr_0006(self) -> None:
        """Checks: T-LLM-01"""
        config, digest = load_config(DEFAULT_CONFIG_PATH)
        self.assertEqual(len(digest), 64)
        self.assertEqual(config.spend_cap.usd, 45.0)
        self.assertEqual((config.gate.max_attempts, config.gate.min_pass_fraction), (2, 0.95))
        self.assertEqual({candidate.route for candidate in config.candidates}, {3, 4})
        claude = [candidate for candidate in config.candidates if isinstance(candidate, ClaudeCandidate)]
        gemini = [candidate for candidate in config.candidates if isinstance(candidate, GeminiCandidate)]
        self.assertEqual(len(claude) + len(gemini), len(config.candidates))
        self.assertEqual(tuple(candidate.model for candidate in claude), CLAUDE_MODELS)
        for claude_candidate in claude:
            self.assertEqual(
                (claude_candidate.key_variable, claude_candidate.base_url),
                ("ANTHROPIC_API_KEY", "https://api.anthropic.com"),
            )
            self.assertEqual((claude_candidate.effort, claude_candidate.max_output_tokens), ("medium", 6144))
        for gemini_candidate in gemini:
            self.assertEqual(
                (gemini_candidate.key_variable, gemini_candidate.max_output_tokens), ("GEMINI_API_KEY", 2048)
            )
        for candidate in config.candidates:
            config.price_for(candidate)
        self.assertNotIn("nvidia", DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").lower())

    def test_the_shipped_approvals_are_the_owners_per_route_inside_the_cap(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        approvals = {entry.provider: entry for entry in config.approved_spend}
        self.assertEqual((approvals["gemini_api"].route, approvals["gemini_api"].usd), (3, 3.0))
        self.assertEqual((approvals["claude_api"].route, approvals["claude_api"].usd), (4, 25.0))
        self.assertIn(GEMINI_APPROVAL_RECORD, approvals["gemini_api"].source)
        self.assertIn(CLAUDE_APPROVAL_RECORD, approvals["claude_api"].source)
        self.assertLessEqual(sum(entry.usd for entry in config.approved_spend), config.spend_cap.usd)

    def test_approvals_above_the_cap_alone_or_together_are_refused(self) -> None:
        document = shipped_config()
        approval(document, "claude_api")["usd"] = 45.01
        with self.assertRaisesRegex(ConfigError, "may not exceed the spend cap"):
            self.load_variant(document)
        document = shipped_config()
        approval(document, "claude_api")["usd"] = 43.0
        with self.assertRaisesRegex(ConfigError, "together may not exceed the spend cap"):
            self.load_variant(document)
        document = shipped_config()
        document["approved_spend_usd"] = 3.0  # the single approval of the earlier configuration
        with self.assertRaisesRegex(ConfigError, "approved_spend_usd"):
            self.load_variant(document)

    def test_a_paid_candidate_without_an_approval_for_its_route_is_refused(self) -> None:
        document = shipped_config()
        document["approved_spend"] = [approval(document, "gemini_api")]
        with self.assertRaisesRegex(ConfigError, r"is paid, but route 4 \(claude_api\) has no approved spend"):
            self.load_variant(document)

    def test_an_approval_whose_route_and_provider_differ_or_that_repeats_a_route_is_refused(self) -> None:
        document = shipped_config()
        approval(document, "claude_api")["route"] = 3
        with self.assertRaisesRegex(ConfigError, "claude_api is route 4, not route 3"):
            self.load_variant(document)
        document = shipped_config()
        document["approved_spend"].append(dict(approval(document, "gemini_api")))
        with self.assertRaisesRegex(ConfigError, "only one approved spend"):
            self.load_variant(document)

    def test_a_candidate_of_the_excluded_nim_route_is_refused(self) -> None:
        """Checks: T-LLM-01"""
        document = shipped_config()
        document["candidates"][0].update({"provider": "nvidia_nim", "route": 2, "key_variable": "NVIDIA_API_KEY"})
        with self.assertRaises(ConfigError):
            self.load_variant(document)

    def test_the_rate_limit_settings_bound_every_wait(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        limits = config.rate_limits
        self.assertEqual((limits.initial_backoff_seconds, limits.max_backoff_seconds), (5.0, 60.0))
        self.assertEqual((limits.max_wait_per_case_seconds, limits.pause_between_same_key_seconds), (300.0, 60.0))
        self.assertEqual(config.sustained_rate.threshold_rpm, 10.0)
        document = shipped_config()
        document["rate_limits"]["max_backoff_seconds"] = 1.0
        with self.assertRaisesRegex(ConfigError, "max_backoff_seconds must be at least"):
            self.load_variant(document)
        document = shipped_config()
        document["rate_limits"]["initial_backoff_seconds"] = 0.0
        with self.assertRaisesRegex(ConfigError, "initial_backoff_seconds"):
            self.load_variant(document)

    def test_the_probe_and_the_timeout_settings_are_recorded_with_their_reasons(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        probe = config.sustained_rate
        self.assertEqual((probe.window_seconds, probe.concurrency, probe.max_requests), (120.0, 10, 40))
        self.assertEqual((probe.max_output_tokens, probe.probe_case_id), (2048, "R05"))
        self.assertIn("worst cases fit the approvals", probe.settings_source)
        self.assertEqual(probe.max_requests / (probe.window_seconds / 60), 2 * probe.threshold_rpm)
        # The arithmetic of the reason: each worker completes floor(window / L) replies inside the window.
        self.assertIn("completes floor(window / L) replies inside the window", probe.settings_source)
        self.assertIn("at least 10 x floor(120/60) = 20 replies, the threshold of 10 per minute", probe.settings_source)
        self.assertIn("8 x floor(120/48) = 16 replies", probe.settings_source)
        self.assertNotIn("8 workers x 120 s / 48 s = 20 replies", probe.settings_source)
        latest = 60.0  # the longest reply at which the stated workers still reach the threshold
        self.assertEqual(
            probe.concurrency * math.floor(probe.window_seconds / latest),
            probe.threshold_rpm * probe.window_seconds / 60,
        )
        self.assertEqual(config.request_timeout_seconds, 300.0)
        self.assertIn("6144", config.request_timeout_source)
        document = shipped_config()
        document["sustained_rate"]["max_output_tokens"] = 4096  # more than a Gemini candidate's own bound
        with self.assertRaisesRegex(ConfigError, "the probe's max_output_tokens may not exceed"):
            self.load_variant(document)

    def test_every_price_names_its_source_page_and_the_date_it_was_read(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        for price in config.prices:
            self.assertTrue(price.source_page.startswith("https://"))
            self.assertEqual(price.read_on, date(2026, 11, 20))
            if price.status == "confirmed" and price.billing == "per_token":
                self.assertIsNotNone(price.input_usd_per_million_tokens)
                self.assertIsNotNone(price.output_usd_per_million_tokens)
        claude = {price.model: price for price in config.prices if price.provider == "claude_api"}
        self.assertEqual(set(claude), set(CLAUDE_MODELS))
        for model, (input_price, output_price) in CLAUDE_PRICES.items():
            price = claude[model]
            self.assertEqual((price.status, price.billing), ("confirmed", "per_token"))
            self.assertEqual(
                (price.input_usd_per_million_tokens, price.output_usd_per_million_tokens), (input_price, output_price)
            )
            self.assertEqual(price.source_page, "https://platform.claude.com/docs/en/about-claude/pricing.md")
            self.assertIn("cached 2026-11-03", price.notes)
        self.assertEqual(claude["claude-haiku-5-5"].prompt_token_limit, 100000)
        self.assertIsNone(claude["claude-opus-5-5"].prompt_token_limit)

    def test_a_misspelt_setting_is_refused(self) -> None:
        document = shipped_config()
        document["gate"]["max_atempts"] = 3
        with self.assertRaisesRegex(ConfigError, "max_atempts"):
            self.load_variant(document)

    def test_a_candidate_without_a_price_entry_is_refused(self) -> None:
        document = shipped_config()
        document["candidates"][0]["model"] = "gemini-unpriced-model"
        with self.assertRaisesRegex(ConfigError, "no price entry"):
            self.load_variant(document)

    def test_repeated_candidate_ids_are_refused(self) -> None:
        document = shipped_config()
        document["candidates"][1]["id"] = document["candidates"][0]["id"]
        with self.assertRaisesRegex(ConfigError, "unique"):
            self.load_variant(document)

    def test_an_unreadable_configuration_is_a_config_error(self) -> None:
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            load_config(Path(tempfile.gettempdir()) / "no-such-bakeoff-config.json")


class RatesTest(OfflineTestCase):
    def price(self, **changes: Any) -> Price:
        fields: dict[str, Any] = {
            "provider": "gemini_api",
            "model": "gemini-test",
            "billing": "per_token",
            "input_usd_per_million_tokens": 0.3,
            "output_usd_per_million_tokens": 2.5,
            "status": "confirmed",
            "source_page": "https://example.invalid/pricing",
            "read_on": "2026-11-20",
        }
        fields.update(changes)
        return Price.model_validate(fields)

    def test_a_confirmed_paid_price_gives_its_rates(self) -> None:
        self.assertEqual(rates_for(self.price()), Rates(0.3, 2.5))
        self.assertEqual(
            rates_for(self.price(provider="claude_api", input_usd_per_million_tokens=4.0)), Rates(4.0, 2.5)
        )

    def test_a_confirmed_no_charge_price_meters_at_zero(self) -> None:
        self.assertEqual(rates_for(self.price(billing="no_charge")), Rates(0.0, 0.0))

    def test_an_unconfirmed_or_incomplete_price_gives_no_rates(self) -> None:
        self.assertIsNone(rates_for(self.price(status="unconfirmed")))
        self.assertIsNone(rates_for(self.price(billing="no_charge", status="unconfirmed")))
        self.assertIsNone(rates_for(self.price(output_usd_per_million_tokens=None)))
