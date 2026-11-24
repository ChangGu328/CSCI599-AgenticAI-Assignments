"""Typed configuration of the bake-off, read from bakeoff.json.

The file holds the project's spend cap, the spend the owner approved for each paid route of this
bake-off, the gate, how rate-limit answers are retried, the sustained-rate measurement with its
threshold, the candidates and the list-price table. The candidates follow ADR 0036: route 3, the
Gemini API, measured as the fallback, and route 4, the Claude API, preferred as the primary; every
route authenticates with an API key. Every price names the page it was read from and the date it
was read; a price that could not be confirmed has the status "unconfirmed", and the harness refuses
to start a candidate whose price is not confirmed.
"""

import hashlib
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PACKAGE_DIRECTORY = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PACKAGE_DIRECTORY / "bakeoff.json"
# The route number of ADR 0006 and ADR 0036 that each provider serves.
ROUTES: dict[str, int] = {"gemini_api": 3, "claude_api": 4}
# Where a Claude candidate's key may go. The SDK would otherwise take ANTHROPIC_BASE_URL from the environment.
CLAUDE_API_BASE_URL = "https://api.anthropic.com"
# Where a Gemini candidate's key may go, and the API version of its paths: the defaults of google-genai 3.3.0 for the
# Gemini API, passed explicitly because the SDK would otherwise take GOOGLE_GEMINI_BASE_URL and
# GOOGLE_GENAI_API_VERSION from the environment.
GEMINI_API_BASE_URL = "https://generativelanguage.googleapis.com/"
GEMINI_API_VERSION = "v1"
Provider = Literal["gemini_api", "claude_api"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class ConfigError(Exception):
    """An input of the harness cannot be used; the message says which input and why."""


def describe(error: ValidationError) -> str:
    """One line per pydantic error, location and message only: input values are never repeated."""
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'top level'}: {item['msg']}"
        for item in error.errors(include_url=False, include_input=False)
    )


def route_label(provider: str) -> str:
    """A route as the records name it, for example "route 4 (claude_api)"."""
    return f"route {ROUTES[provider]} ({provider})"


class Strict(BaseModel):
    """A model that refuses unknown fields, so a misspelt setting fails when the file is loaded."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SpendCap(Strict):
    usd: float = Field(gt=0)
    source: str = Field(min_length=1)


class RouteApproval(Strict):
    """The spend the owner approved for one paid route of this bake-off, and the record that holds the approval."""

    route: Literal[3, 4]
    provider: Provider
    usd: float = Field(ge=0)
    source: str = Field(min_length=1)

    @model_validator(mode="after")
    def _route_matches_provider(self) -> Self:
        if ROUTES[self.provider] != self.route:
            raise ValueError(f"{self.provider} is route {ROUTES[self.provider]}, not route {self.route}")
        return self


class Gate(Strict):
    max_attempts: int = Field(ge=1, le=5)
    min_pass_fraction: float = Field(gt=0, le=1)
    retry_backoff_seconds: float = Field(ge=0, le=120)


class RateLimits(Strict):
    """How the case phase answers a rate limit, which uses no attempt and counts as no model failure.

    A rate-limited request is sent again after the longer of the provider's Retry-After and an
    exponential backoff (initial_backoff_seconds, doubled per answer, at most max_backoff_seconds).
    A case whose waits would pass max_wait_per_case_seconds is not measured. Two phases in a row
    that use the same key are separated by pause_between_same_key_seconds.
    """

    initial_backoff_seconds: float = Field(gt=0, le=60)
    max_backoff_seconds: float = Field(gt=0, le=600)
    max_wait_per_case_seconds: float = Field(gt=0, le=3600)
    pause_between_same_key_seconds: float = Field(ge=0, le=900)

    @model_validator(mode="after")
    def _backoff_is_ordered(self) -> Self:
        if self.max_backoff_seconds < self.initial_backoff_seconds:
            raise ValueError("max_backoff_seconds must be at least initial_backoff_seconds")
        return self


class SustainedRate(Strict):
    """The sustained-rate measurement: its threshold, its window and the probe request it sends.

    Every probe request asks for at most max_output_tokens, so that a measurement of throughput
    costs little; settings_source says why the window, the workers, the request bound, the output
    bound and the probe case are what they are. The measurement ends when its window of window_seconds
    ends or when its request budget of max_requests is used up, whichever comes first. Only replies that
    finish inside the window count, so concurrency workers whose replies each take L seconds complete
    min(max_requests, concurrency x floor(window_seconds / L)) replies, and the rate, per minute of the
    whole window, can never pass max_requests per window: 40 usable replies, 20 per minute, with the
    shipped settings (10 workers, at most 40 requests, 120 seconds), however early the budget runs out.
    """

    threshold_rpm: float = Field(gt=0)
    threshold_source: str = Field(min_length=1)
    window_seconds: float = Field(gt=0, le=900)
    concurrency: int = Field(ge=1, le=16)
    max_requests: int = Field(ge=1, le=2000)
    max_output_tokens: int = Field(ge=64, le=65536)
    backoff_seconds: float = Field(ge=0, le=120)
    probe_case_id: str
    settings_source: str = Field(min_length=1)


class Price(Strict):
    """A list price per million tokens. prompt_token_limit, when set, is the longest prompt the price applies to."""

    provider: Provider
    model: str = Field(min_length=1)
    billing: Literal["per_token", "no_charge"]
    input_usd_per_million_tokens: float | None = Field(ge=0)
    output_usd_per_million_tokens: float | None = Field(ge=0)
    prompt_token_limit: int | None = Field(default=None, ge=1)
    status: Literal["confirmed", "unconfirmed"]
    source_page: str = Field(pattern=r"^https://")
    read_on: date
    notes: str = ""


class CandidateBase(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")
    model: str = Field(min_length=1)
    max_output_tokens: int = Field(ge=64, le=65536)
    notes: str = ""


class GeminiCandidate(CandidateBase):
    """Route 3: the Gemini API through google-genai; request_options are fields of GenerateContentConfig."""

    provider: Literal["gemini_api"]
    route: Literal[3]
    key_variable: Literal["GEMINI_API_KEY"]
    temperature: float | None = Field(default=None, ge=0, le=2)
    request_options: dict[str, Any] = Field(default_factory=dict)


class ClaudeCandidate(CandidateBase):
    """Route 4: the Claude API through the official anthropic SDK.

    The key goes to the SDK explicitly and only to base_url, the Claude API. Every request runs
    adaptive thinking at the candidate's effort (output_config.effort). A Claude candidate takes no
    sampling parameter and no request options, so nothing else can reach its requests: no disabled
    thinking, no thinking budget, no beta and no server-side fallback.
    """

    provider: Literal["claude_api"]
    route: Literal[4]
    key_variable: Literal["ANTHROPIC_API_KEY"]
    base_url: Literal["https://api.anthropic.com"]
    effort: Effort


Candidate = GeminiCandidate | ClaudeCandidate


class BakeoffConfig(Strict):
    """The bake-off's inputs.

    spend_cap is the project's cap for every paid model call (USD 45). approved_spend holds, for each
    paid route, what the owner approved for this bake-off; together they stay inside the cap, and
    only the coordinator changes them, after the owner approves more. A paid candidate runs only
    when its worst case fits in what is left of its route's approval and of the cap.
    """

    schema_id: Literal["a4-a3-bakeoff-config/3"] = Field(alias="schema")
    spend_cap: SpendCap
    approved_spend: tuple[RouteApproval, ...] = Field(min_length=1)
    gate: Gate
    rate_limits: RateLimits
    request_timeout_seconds: float = Field(gt=0, le=600)
    request_timeout_source: str = Field(min_length=1)
    sustained_rate: SustainedRate
    candidates: tuple[Annotated[Candidate, Field(discriminator="provider")], ...] = Field(min_length=1)
    prices: tuple[Price, ...]

    @model_validator(mode="after")
    def _references_resolve(self) -> Self:
        providers = [approval.provider for approval in self.approved_spend]
        if len(set(providers)) != len(providers):
            raise ValueError("each route may have only one approved spend")
        for approval in self.approved_spend:
            if approval.usd > self.spend_cap.usd:
                raise ValueError(f"the approved spend of {route_label(approval.provider)} may not exceed the spend cap")
        if sum(approval.usd for approval in self.approved_spend) > self.spend_cap.usd:
            raise ValueError("the approved spends together may not exceed the spend cap")
        ids = [candidate.id for candidate in self.candidates]
        repeated = sorted({candidate_id for candidate_id in ids if ids.count(candidate_id) > 1})
        if repeated:
            raise ValueError(f"candidate ids must be unique; repeated: {', '.join(repeated)}")
        priced = [(price.provider, price.model) for price in self.prices]
        if len(set(priced)) != len(priced):
            raise ValueError("a provider and model may have only one price entry")
        for candidate in self.candidates:
            if (candidate.provider, candidate.model) not in priced:
                raise ValueError(f"candidate {candidate.id} has no price entry for {candidate.model}")
            if self.price_for(candidate).billing == "per_token" and candidate.provider not in providers:
                route = route_label(candidate.provider)
                raise ValueError(f"candidate {candidate.id} is paid, but {route} has no approved spend")
            if self.sustained_rate.max_output_tokens > candidate.max_output_tokens:
                raise ValueError(f"the probe's max_output_tokens may not exceed that of candidate {candidate.id}")
        return self

    def price_for(self, candidate: Candidate) -> Price:
        """The price entry of the candidate's provider and model; the validator guarantees there is one."""
        return next(
            price for price in self.prices if (price.provider, price.model) == (candidate.provider, candidate.model)
        )

    def approval_for(self, provider: str) -> RouteApproval | None:
        """The approved spend of the provider's route, or None for a route that has none (a no-charge route)."""
        return next((approval for approval in self.approved_spend if approval.provider == provider), None)


def file_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_config(path: Path) -> tuple[BakeoffConfig, str]:
    """The validated configuration and the SHA-256 digest of the file it was read from."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise ConfigError(f"cannot read the configuration {path}: {error.strerror}") from None
    try:
        config = BakeoffConfig.model_validate_json(data)
    except ValidationError as error:
        raise ConfigError(f"the configuration {path} is not valid: {describe(error)}") from None
    return config, file_digest(data)
