"""The pure router: `route(call_site, signals, health) -> RouteDecision`.

The router reads only its arguments: no clock, no network, no global state. The
same inputs always give the same decision, which makes every decision explainable
and testable. `RouteDecision.to_trace_payload()` is the `llm_route` trace event
body; M4 emits it before every LLM call.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from src.config import DEFAULT_ANTHROPIC_MODEL, DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL, Provider
from src.llm.catalog import COMPANY, PROVIDER_LABEL, TIER_ORDER, Tier, limits_for
from src.llm.failures import AttemptFailure
from src.llm.health import HealthSnapshot, ProviderHealth
from src.llm.pricing import PRICES_VERIFIED_ON, price_entry
from src.llm.rules import (
    FALLBACK_RULE_ID,
    OUTPUT_RESERVE_TOKENS,
    Dimension,
    Rule,
    match_rule,
)
from src.llm.signals import CALL_SITE_LABEL, CallSite, RouteSignals

CandidateStatus = Literal["selected", "standby", "skipped", "failed"]

DEFAULT_MODELS: Mapping[Provider, str] = {
    "openai": DEFAULT_OPENAI_MODEL,
    "anthropic": DEFAULT_ANTHROPIC_MODEL,
    "google": DEFAULT_GEMINI_MODEL,
}


class NoProviderAvailable(Exception):
    """No configured provider remains for this call."""

    def __init__(self, call_site: CallSite, candidates: list[Candidate]) -> None:
        notes = "; ".join(f"{c.provider}: {c.note}" for c in candidates)
        super().__init__(f"No provider available for {call_site.value} ({notes}).")
        self.call_site = call_site
        self.candidates = candidates


class Candidate(BaseModel):
    """One provider the router considered, in the tier's fixed order."""

    model_config = ConfigDict(frozen=True)

    provider: Provider
    company: str
    model: str
    status: CandidateStatus
    note: str


class RouteDecision(BaseModel):
    """An inspectable routing decision for exactly one LLM call attempt."""

    model_config = ConfigDict(frozen=True)

    call_site: CallSite
    attempt: int
    provider: Provider
    company: str
    model: str
    tier: Tier
    dimension: Dimension
    rule_id: str
    matched_rule_id: str
    signals: dict[str, int | bool | str]
    candidates: list[Candidate]
    reason: str
    fallback_from: Provider | None = None
    previous_failure: str | None = None

    def to_trace_payload(self) -> dict[str, Any]:
        """The `llm_route` trace event body (JSON-serializable, no secrets)."""
        return {"type": "llm_route", **self.model_dump(mode="json")}


def _model_text(provider: Provider, models: Mapping[Provider, str]) -> str:
    return f"{PROVIDER_LABEL[provider]} {models[provider]}"


def _window_note(model: str, signals: RouteSignals) -> str | None:
    limits = limits_for(model)
    if limits is None:
        return None
    needed = signals.input_tokens + OUTPUT_RESERVE_TOKENS
    if needed > limits.context_window:
        return (
            f"context window too small: about {signals.input_tokens} input tokens plus a "
            f"{OUTPUT_RESERVE_TOKENS}-token answer reserve exceed {limits.context_window}"
        )
    return None


def _skip_note(health: ProviderHealth, model: str, signals: RouteSignals) -> str | None:
    if not health.configured:
        return "not configured (no API key)"
    if health.circuit == "open":
        return f"circuit open ({health.detail})" if health.detail else "circuit open"
    return _window_note(model, signals)


def _cost_note(provider: Provider, models: Mapping[Provider, str], today: date) -> str:
    entry = price_entry(provider, models[provider], today)
    if entry is None:
        return ""
    others = []
    for other in TIER_ORDER[Tier.FAST]:
        other_entry = price_entry(other, models[other], today) if other != provider else None
        if other_entry is not None:
            others.append(f"{PROVIDER_LABEL[other]} ${other_entry.input:g}/${other_entry.output:g}")
    versus = f", versus {' and '.join(others)}" if others else ""
    return (
        f" Price per 1M tokens: ${entry.input:g} input / ${entry.output:g} output{versus} "
        f"(verified {PRICES_VERIFIED_ON.isoformat()})."
    )


def _select(
    rule: Rule,
    signals: RouteSignals,
    health: HealthSnapshot,
    models: Mapping[Provider, str],
    failed: Mapping[Provider, AttemptFailure],
) -> tuple[Provider, list[Candidate]]:
    """Pick the first eligible provider in the tier's fixed order."""
    order = TIER_ORDER[rule.tier]
    chosen: Provider | None = None
    entries: list[tuple[Provider, CandidateStatus, str]] = []
    for provider in order:
        state = health.get(provider, ProviderHealth(configured=False))
        if provider in failed:
            entries.append((provider, "failed", f"attempt failed: {failed[provider].describe()}"))
            continue
        note = _skip_note(state, models[provider], signals)
        if note is not None:
            entries.append((provider, "skipped", note))
        elif chosen is None:
            chosen = provider
            entries.append((provider, "selected", "first eligible provider in the fixed order"))
        else:
            entries.append((provider, "standby", "eligible fallback"))
    if chosen is None:
        # Every remaining configured provider has an open circuit. Try the first one
        # anyway rather than refuse the call: a stale circuit must not cause an outage.
        for index, (provider, status, note) in enumerate(entries):
            state = health.get(provider, ProviderHealth(configured=False))
            if status == "skipped" and state.configured and state.circuit == "open":
                chosen = provider
                entries[index] = (
                    provider,
                    "selected",
                    f"{note}; tried anyway because no other provider is available",
                )
                break
    candidates = [
        Candidate(
            provider=provider,
            company=COMPANY[provider],
            model=models[provider],
            status=status,
            note=note,
        )
        for provider, status, note in entries
    ]
    if chosen is None:
        raise NoProviderAvailable(rule.call_site, candidates)
    return chosen, candidates


def _decision(
    rule: Rule,
    signals: RouteSignals,
    health: HealthSnapshot,
    models: Mapping[Provider, str],
    failed: Mapping[Provider, AttemptFailure],
    attempt: int,
    fallback_from: Provider | None,
    today: date,
) -> RouteDecision:
    provider, candidates = _select(rule, signals, health, models, failed)
    primary = TIER_ORDER[rule.tier][0]
    site = CALL_SITE_LABEL[rule.call_site]
    tier_name = rule.tier.value.replace("_", "-")
    is_fallback = provider != primary or bool(failed)
    if not is_fallback:
        reason = (
            f"{site}: {rule.explain(signals)}. Rule {rule.rule_id} selects the {tier_name} "
            f"tier, whose primary is {_model_text(provider, models)}. {rule.rationale}"
        )
        if rule.dimension == "cost":
            reason += _cost_note(provider, models, today)
        dimension: Dimension = rule.dimension
        rule_id = rule.rule_id
    else:
        if fallback_from is not None and fallback_from in failed:
            cause = (
                f"attempt {attempt - 1} on {_model_text(fallback_from, models)} "
                f"{failed[fallback_from].describe()}"
            )
        else:
            skipped = next(c for c in candidates if c.provider == primary)
            cause = f"the primary {_model_text(primary, models)} was skipped: {skipped.note}"
        reason = (
            f"{site}: rule {rule.rule_id} selects the {tier_name} tier, but {cause}. "
            f"Rule {FALLBACK_RULE_ID} picks {_model_text(provider, models)}, the next "
            "healthy provider in the tier's fixed order."
        )
        dimension = "fallback"
        rule_id = FALLBACK_RULE_ID
    return RouteDecision(
        call_site=rule.call_site,
        attempt=attempt,
        provider=provider,
        company=COMPANY[provider],
        model=models[provider],
        tier=rule.tier,
        dimension=dimension,
        rule_id=rule_id,
        matched_rule_id=rule.rule_id,
        signals=signals.relevant(rule.call_site),
        candidates=candidates,
        reason=reason,
        fallback_from=fallback_from,
        previous_failure=failed[fallback_from].kind
        if fallback_from is not None and fallback_from in failed
        else None,
    )


def route(
    call_site: CallSite,
    signals: RouteSignals,
    health: HealthSnapshot,
    *,
    models: Mapping[Provider, str] = DEFAULT_MODELS,
    today: date | None = None,
) -> RouteDecision:
    """Decide which provider and model serve the first attempt of a call."""
    rule = match_rule(call_site, signals)
    return _decision(rule, signals, health, models, {}, 1, None, today or datetime.now(UTC).date())


def reroute(
    previous: RouteDecision,
    failed: Mapping[Provider, AttemptFailure],
    signals: RouteSignals,
    health: HealthSnapshot,
    *,
    models: Mapping[Provider, str] = DEFAULT_MODELS,
    today: date | None = None,
) -> RouteDecision:
    """Decide the next attempt after `previous.provider` failed.

    `failed` maps every provider already tried in this call to its failure, so a
    provider is never retried within the same call.
    """
    rule = match_rule(previous.call_site, signals)
    return _decision(
        rule,
        signals,
        health,
        models,
        failed,
        previous.attempt + 1,
        previous.provider,
        today or datetime.now(UTC).date(),
    )
