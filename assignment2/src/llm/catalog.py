"""Providers, companies, tiers, and model limits used by the router.

Model IDs come from `src.config.Settings` (pinned and live-verified in M1). The
limits below were read from each provider's official model documentation on
2026-10-25; `docs/sections/llm-routing.md` lists the sources.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from src.config import (
    DEFAULT_ANTHROPIC_MODEL,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_MODEL,
    Provider,
)

PROVIDERS: Final[tuple[Provider, ...]] = ("openai", "anthropic", "google")

# ROUTE-06: the provider floor is checked by company, never by model name.
COMPANY: Final[dict[Provider, str]] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
}

PROVIDER_LABEL: Final[dict[Provider, str]] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google Gemini",
}


class Tier(StrEnum):
    """Capability tiers from ADR 0003."""

    FAST = "fast"
    REASONING = "reasoning"
    LONG_CONTEXT = "long_context"


# ADR 0003: each tier has a primary provider and a fixed fallback order across
# the other two providers.
TIER_ORDER: Final[dict[Tier, tuple[Provider, Provider, Provider]]] = {
    Tier.FAST: ("google", "openai", "anthropic"),
    Tier.REASONING: ("openai", "anthropic", "google"),
    Tier.LONG_CONTEXT: ("anthropic", "openai", "google"),
}

TIER_PURPOSE: Final[dict[Tier, str]] = {
    Tier.FAST: "Fast, cost-sensitive generation",
    Tier.REASONING: "Frontier reasoning and multi-source synthesis",
    Tier.LONG_CONTEXT: "Long-context synthesis and structured extraction",
}


@dataclass(frozen=True)
class ModelLimits:
    """Published limits of one exact model ID."""

    model: str
    context_window: int
    max_output_tokens: int
    source: str


MODEL_LIMITS: Final[dict[str, ModelLimits]] = {
    DEFAULT_OPENAI_MODEL: ModelLimits(
        model=DEFAULT_OPENAI_MODEL,
        context_window=1_050_000,
        max_output_tokens=128_000,
        source="https://developers.openai.com/api/docs/models/gpt-6-sol",
    ),
    DEFAULT_ANTHROPIC_MODEL: ModelLimits(
        model=DEFAULT_ANTHROPIC_MODEL,
        context_window=1_000_000,
        max_output_tokens=128_000,
        source="https://platform.claude.com/docs/en/about-claude/models/overview",
    ),
    DEFAULT_GEMINI_MODEL: ModelLimits(
        model=DEFAULT_GEMINI_MODEL,
        context_window=1_048_576,
        max_output_tokens=65_536,
        source="Gemini models.get, recorded in planning/evidence/m1-online-probes-20261025.json",
    ),
}


def limits_for(model: str) -> ModelLimits | None:
    """Return the published limits for an exact model ID, or None if unknown."""
    return MODEL_LIMITS.get(model)
