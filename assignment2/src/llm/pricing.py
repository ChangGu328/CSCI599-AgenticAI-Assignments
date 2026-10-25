"""Dated per-model token prices and cost estimation from reported usage.

Every rate was read from the provider's official pricing page on
PRICES_VERIFIED_ON. The source URLs and quoted rows are recorded in
`planning/evidence/m3-pricing-verification-20261025.json`. Prices change; M9 and
the release re-verify them before any cost is reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final

from pydantic import BaseModel, ConfigDict

from src.config import DEFAULT_ANTHROPIC_MODEL, DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL, Provider
from src.llm.usage import TokenUsage

PRICES_VERIFIED_ON: Final = date(2026, 10, 25)
PRICE_UNIT: Final = "USD per 1,000,000 tokens, standard (non-batch) tier"

OPENAI_PRICING_URL: Final = "https://developers.openai.com/api/docs/pricing"
ANTHROPIC_PRICING_URL: Final = "https://platform.claude.com/docs/en/about-claude/pricing"
GEMINI_PRICING_URL: Final = "https://ai.google.dev/gemini-api/docs/pricing"


@dataclass(frozen=True)
class PriceEntry:
    """Rates for one model over one validity window, in USD per million tokens."""

    entry_id: str
    provider: Provider
    model: str
    input: float
    cached_input: float
    output: float
    cache_write: float | None
    source_url: str
    note: str
    effective_from: date | None = None
    effective_until: date | None = None
    long_context_above: int | None = None
    long_input: float | None = None
    long_cached_input: float | None = None
    long_output: float | None = None

    def applies_on(self, day: date) -> bool:
        if self.effective_from is not None and day < self.effective_from:
            return False
        return self.effective_until is None or day <= self.effective_until


PRICE_TABLE: Final[tuple[PriceEntry, ...]] = (
    PriceEntry(
        entry_id="openai-gpt-6-sol-standard",
        provider="openai",
        model=DEFAULT_OPENAI_MODEL,
        input=2.00,
        cached_input=0.20,
        output=10.00,
        cache_write=2.50,
        long_context_above=272_000,
        long_input=4.00,
        long_cached_input=0.40,
        long_output=15.00,
        source_url=OPENAI_PRICING_URL,
        note=(
            "Short context is at most 272K input tokens. Reasoning tokens are billed "
            "as output tokens. Cache write is the 30-minute rate; this build does not "
            "request explicit caching."
        ),
    ),
    PriceEntry(
        entry_id="anthropic-claude-sonnet-5-5-standard",
        provider="anthropic",
        model=DEFAULT_ANTHROPIC_MODEL,
        input=2.00,
        cached_input=0.10,
        output=10.00,
        cache_write=2.50,
        source_url=ANTHROPIC_PRICING_URL,
        note=(
            "The full 1M-token context is billed at standard rates. Cache write is the "
            "5-minute rate (1-hour writes are $4.00). Thinking tokens are output tokens."
        ),
    ),
    PriceEntry(
        entry_id="google-gemini-3-8-flash-standard-2026",
        provider="google",
        model=DEFAULT_GEMINI_MODEL,
        input=0.75,
        cached_input=0.075,
        output=3.75,
        cache_write=None,
        effective_until=date(2026, 12, 31),
        source_url=GEMINI_PRICING_URL,
        note=(
            "Paid tier. The output price includes thinking tokens. No prompt-length "
            "tier is listed. Explicit cache storage is billed hourly and is not used."
        ),
    ),
    PriceEntry(
        entry_id="google-gemini-3-8-flash-standard-2027",
        provider="google",
        model=DEFAULT_GEMINI_MODEL,
        input=1.50,
        cached_input=0.15,
        output=7.50,
        cache_write=None,
        effective_from=date(2027, 1, 1),
        source_url=GEMINI_PRICING_URL,
        note="Published rate starting January 1, 2027.",
    ),
)


class CostEstimate(BaseModel):
    """Estimated cost of one call, with the rate entry that produced it."""

    model_config = ConfigDict(frozen=True)

    usd: float
    price_entry_id: str
    priced_on: date
    long_context_rates: bool
    usage_reported: bool


def price_entry(provider: Provider, model: str, day: date) -> PriceEntry | None:
    """Return the rate entry for an exact model on a given day, if known."""
    for entry in PRICE_TABLE:
        if entry.provider == provider and entry.model == model and entry.applies_on(day):
            return entry
    return None


def estimate_cost(
    provider: Provider, model: str, usage: TokenUsage, day: date | None = None
) -> CostEstimate | None:
    """Estimate USD cost from reported usage; None when the model has no price entry."""
    day = day or datetime.now(UTC).date()
    entry = price_entry(provider, model, day)
    if entry is None:
        return None
    long_rates = (
        entry.long_context_above is not None and usage.input_tokens > entry.long_context_above
    )
    rate_in, rate_cached, rate_out = entry.input, entry.cached_input, entry.output
    if long_rates:
        rate_in = entry.long_input if entry.long_input is not None else rate_in
        rate_cached = (
            entry.long_cached_input if entry.long_cached_input is not None else rate_cached
        )
        rate_out = entry.long_output if entry.long_output is not None else rate_out
    rate_write = entry.cache_write if entry.cache_write is not None else rate_in
    uncached = max(usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens, 0)
    usd = (
        uncached * rate_in
        + usage.cache_read_tokens * rate_cached
        + usage.cache_write_tokens * rate_write
        + usage.output_tokens * rate_out
    ) / 1_000_000
    return CostEstimate(
        usd=round(usd, 8),
        price_entry_id=entry.entry_id,
        priced_on=day,
        long_context_rates=long_rates,
        usage_reported=usage.reported,
    )


def _usd(rate: float | None) -> str:
    if rate is None:
        return "-"
    return f"${rate:.2f}" if round(rate, 2) == rate else f"${rate:.3f}"


def _validity(entry: PriceEntry) -> str:
    if entry.effective_from and entry.effective_until:
        return f"{entry.effective_from.isoformat()} to {entry.effective_until.isoformat()}"
    if entry.effective_from:
        return f"from {entry.effective_from.isoformat()}"
    if entry.effective_until:
        return f"through {entry.effective_until.isoformat()}"
    return f"current as of {PRICES_VERIFIED_ON.isoformat()}"


def price_table_rows() -> list[tuple[str, ...]]:
    """Rows of the price table exactly as `docs/sections/llm-routing.md` shows them."""
    rows: list[tuple[str, ...]] = []
    for entry in PRICE_TABLE:
        long_rates = "-"
        if entry.long_context_above is not None:
            long_rates = (
                f"over {entry.long_context_above:,} input tokens: {_usd(entry.long_input)} / "
                f"{_usd(entry.long_cached_input)} / {_usd(entry.long_output)}"
            )
        rows.append(
            (
                f"`{entry.model}`",
                _usd(entry.input),
                _usd(entry.cached_input),
                _usd(entry.output),
                long_rates,
                _validity(entry),
                entry.source_url,
            )
        )
    return rows
