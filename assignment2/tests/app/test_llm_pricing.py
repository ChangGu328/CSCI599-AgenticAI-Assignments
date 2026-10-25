"""Dated price table, usage normalization, and cost estimation."""

from __future__ import annotations

from datetime import date

import pytest

from src.config import DEFAULT_ANTHROPIC_MODEL, DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL
from src.llm.pricing import (
    ANTHROPIC_PRICING_URL,
    GEMINI_PRICING_URL,
    OPENAI_PRICING_URL,
    PRICE_TABLE,
    PRICES_VERIFIED_ON,
    estimate_cost,
    price_entry,
)
from src.llm.usage import TokenUsage, normalize_usage

MODELS = {
    "openai": DEFAULT_OPENAI_MODEL,
    "anthropic": DEFAULT_ANTHROPIC_MODEL,
    "google": DEFAULT_GEMINI_MODEL,
}


def test_every_pinned_model_has_a_price_today_and_after_the_gemini_change() -> None:
    for day in (PRICES_VERIFIED_ON, date(2026, 12, 31), date(2027, 1, 1)):
        for provider, model in MODELS.items():
            assert price_entry(provider, model, day) is not None, (provider, day)  # type: ignore[arg-type]


def test_price_windows_never_overlap() -> None:
    for provider, model in MODELS.items():
        for day in (date(2026, 10, 25), date(2026, 12, 31), date(2027, 1, 1), date(2027, 6, 1)):
            matches = [
                e
                for e in PRICE_TABLE
                if e.provider == provider and e.model == model and e.applies_on(day)
            ]
            assert len(matches) == 1, (provider, day)


def test_sources_are_the_official_pricing_pages() -> None:
    assert {e.source_url for e in PRICE_TABLE} == {
        OPENAI_PRICING_URL,
        ANTHROPIC_PRICING_URL,
        GEMINI_PRICING_URL,
    }
    assert PRICES_VERIFIED_ON == date(2026, 10, 25)


def test_verified_rates() -> None:
    day = PRICES_VERIFIED_ON
    openai = price_entry("openai", DEFAULT_OPENAI_MODEL, day)
    anthropic = price_entry("anthropic", DEFAULT_ANTHROPIC_MODEL, day)
    gemini = price_entry("google", DEFAULT_GEMINI_MODEL, day)
    assert openai and (openai.input, openai.cached_input, openai.output) == (2.00, 0.20, 10.00)
    assert (openai.long_context_above, openai.long_input, openai.long_output) == (
        272_000,
        4.00,
        15.00,
    )
    assert anthropic and (anthropic.input, anthropic.cached_input, anthropic.output) == (
        2.00,
        0.10,
        10.00,
    )
    assert gemini and (gemini.input, gemini.cached_input, gemini.output) == (0.75, 0.075, 3.75)
    later = price_entry("google", DEFAULT_GEMINI_MODEL, date(2027, 1, 1))
    assert later and (later.input, later.output) == (1.50, 7.50)


def test_cost_uses_reported_output_including_reasoning() -> None:
    usage = TokenUsage(input_tokens=8, output_tokens=93, reasoning_tokens=89, reported=True)
    cost = estimate_cost("google", DEFAULT_GEMINI_MODEL, usage, PRICES_VERIFIED_ON)
    assert cost is not None
    assert cost.usd == pytest.approx((8 * 0.75 + 93 * 3.75) / 1_000_000)


def test_cost_prices_cache_reads_and_writes() -> None:
    usage = TokenUsage(
        input_tokens=10_000, cache_read_tokens=6_000, cache_write_tokens=1_000, output_tokens=500
    )
    cost = estimate_cost("anthropic", DEFAULT_ANTHROPIC_MODEL, usage, PRICES_VERIFIED_ON)
    expected = (3_000 * 2.00 + 6_000 * 0.10 + 1_000 * 2.50 + 500 * 10.00) / 1_000_000
    assert cost is not None and cost.usd == pytest.approx(expected)


def test_openai_long_context_rates_apply_above_272k_input() -> None:
    short = estimate_cost("openai", DEFAULT_OPENAI_MODEL, TokenUsage(input_tokens=272_000))
    long = estimate_cost("openai", DEFAULT_OPENAI_MODEL, TokenUsage(input_tokens=272_001))
    assert short and not short.long_context_rates
    assert long and long.long_context_rates
    assert long.usd == pytest.approx(272_001 * 4.00 / 1_000_000)


def test_gemini_price_changes_on_2027_01_01() -> None:
    usage = TokenUsage(input_tokens=1_000_000)
    assert estimate_cost("google", DEFAULT_GEMINI_MODEL, usage, date(2026, 12, 31)).usd == 0.75  # type: ignore[union-attr]
    assert estimate_cost("google", DEFAULT_GEMINI_MODEL, usage, date(2027, 1, 1)).usd == 1.50  # type: ignore[union-attr]


def test_unknown_model_has_no_estimate() -> None:
    assert estimate_cost("openai", "not-a-pinned-model", TokenUsage(input_tokens=1)) is None


def test_normalize_usage_for_each_provider_shape() -> None:
    openai = normalize_usage(
        {
            "input_tokens": 13,
            "output_tokens": 120,
            "total_tokens": 133,
            "input_token_details": {"cache_read": 0},
            "output_token_details": {"reasoning": 100},
        }
    )
    assert (openai.input_tokens, openai.output_tokens, openai.reasoning_tokens) == (13, 120, 100)
    anthropic = normalize_usage(
        {
            "input_tokens": 300,
            "output_tokens": 40,
            "total_tokens": 340,
            "input_token_details": {
                "cache_read": 100,
                "cache_creation": 0,
                "ephemeral_5m_input_tokens": 50,
            },
            "output_token_details": {"reasoning": 30},
        }
    )
    assert (anthropic.cache_read_tokens, anthropic.cache_write_tokens) == (100, 50)
    assert anthropic.visible_output_tokens == 10
    gemini = normalize_usage({"input_tokens": 8, "output_tokens": 93, "total_tokens": 101})
    assert (gemini.output_tokens, gemini.reasoning_tokens, gemini.reported) == (93, 0, True)
    assert normalize_usage(None) == TokenUsage()
    assert (openai + gemini).input_tokens == 21
