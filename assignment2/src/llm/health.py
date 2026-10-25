"""Per-provider circuit breaker.

A provider's circuit opens after `failure_threshold` consecutive failures that say
something about its health (timeouts, rate limits, server, connection, and
credential errors). While open, the router skips it. After `cooldown_seconds` the
circuit is half-open: the provider may be tried again, a success closes it, and a
failure reopens it at once. State is per process; each Cloud Run instance keeps
its own.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from src.config import Provider
from src.llm.catalog import PROVIDERS

CircuitState = Literal["closed", "open", "half_open"]


class ProviderHealth(BaseModel):
    """What the router knows about one provider when it decides."""

    model_config = ConfigDict(frozen=True)

    configured: bool
    circuit: CircuitState = "closed"
    detail: str = ""


HealthSnapshot = Mapping[Provider, ProviderHealth]


def all_healthy(
    configured: Mapping[Provider, bool] | None = None,
) -> dict[Provider, ProviderHealth]:
    """A snapshot with every circuit closed (normal conditions)."""
    flags = configured or {}
    return {p: ProviderHealth(configured=flags.get(p, True)) for p in PROVIDERS}


class CircuitBreaker:
    """Consecutive-failure circuit breaker for each provider."""

    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1 or cooldown_seconds <= 0:
            raise ValueError("Use a positive failure threshold and cooldown.")
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock
        self._failures: dict[Provider, int] = dict.fromkeys(PROVIDERS, 0)
        self._opened_at: dict[Provider, float | None] = dict.fromkeys(PROVIDERS, None)

    def state(self, provider: Provider) -> CircuitState:
        opened = self._opened_at[provider]
        if opened is None:
            return "closed"
        if self._clock() - opened < self.cooldown_seconds:
            return "open"
        return "half_open"

    def record_success(self, provider: Provider) -> None:
        self._failures[provider] = 0
        self._opened_at[provider] = None

    def record_failure(self, provider: Provider) -> None:
        if self.state(provider) == "half_open":
            self._opened_at[provider] = self._clock()
            return
        self._failures[provider] += 1
        if self._failures[provider] >= self.failure_threshold:
            self._opened_at[provider] = self._clock()

    def consecutive_failures(self, provider: Provider) -> int:
        return self._failures[provider]

    def _detail(self, provider: Provider) -> str:
        state = self.state(provider)
        opened = self._opened_at[provider]
        if state == "open" and opened is not None:
            remaining = max(self.cooldown_seconds - (self._clock() - opened), 0.0)
            return (
                f"{self._failures[provider]} consecutive failures; "
                f"retry allowed in {remaining:.0f} s"
            )
        if state == "half_open":
            return "cooldown elapsed; one trial call allowed"
        failures = self._failures[provider]
        return f"{failures} recent consecutive failure(s)" if failures else ""

    def snapshot(self, configured: Mapping[Provider, bool]) -> dict[Provider, ProviderHealth]:
        return {
            provider: ProviderHealth(
                configured=bool(configured.get(provider, False)),
                circuit=self.state(provider),
                detail=self._detail(provider),
            )
            for provider in PROVIDERS
        }
