"""Multi-provider LLM layer: provider adapters, the rule-table router, fallback, and pricing.

Public entry points:

- `route(call_site, signals, health) -> RouteDecision` (pure; `src.llm.router`);
- `LLMExecutor` (routes, calls, falls back, and records usage and cost);
- signal builders in `src.llm.signals`;
- `estimate_cost` and the dated price table in `src.llm.pricing`.
"""

from src.llm.catalog import COMPANY, PROVIDERS, TIER_ORDER, Tier
from src.llm.executor import (
    AttemptRecord,
    CompletedEvent,
    LLMCallFailed,
    LLMExecutor,
    LLMResult,
    ResetEvent,
    RouteEvent,
    StreamEvent,
    StructuredResult,
    Timeouts,
    TokenEvent,
)
from src.llm.health import CircuitBreaker, ProviderHealth, all_healthy
from src.llm.pricing import PRICE_TABLE, PRICES_VERIFIED_ON, estimate_cost
from src.llm.router import Candidate, NoProviderAvailable, RouteDecision, reroute, route
from src.llm.rules import RULES, match_rule
from src.llm.signals import (
    CallSite,
    RouteSignals,
    analyze_query,
    data_sql_signals,
    finalize_signals,
    research_signals,
    summary_signals,
    supervisor_signals,
)
from src.llm.usage import TokenUsage, normalize_usage

__all__ = [
    "COMPANY",
    "PRICES_VERIFIED_ON",
    "PRICE_TABLE",
    "PROVIDERS",
    "RULES",
    "TIER_ORDER",
    "AttemptRecord",
    "CallSite",
    "Candidate",
    "CircuitBreaker",
    "CompletedEvent",
    "LLMCallFailed",
    "LLMExecutor",
    "LLMResult",
    "NoProviderAvailable",
    "ProviderHealth",
    "ResetEvent",
    "RouteDecision",
    "RouteEvent",
    "RouteSignals",
    "StreamEvent",
    "StructuredResult",
    "Tier",
    "Timeouts",
    "TokenEvent",
    "TokenUsage",
    "all_healthy",
    "analyze_query",
    "data_sql_signals",
    "estimate_cost",
    "finalize_signals",
    "match_rule",
    "normalize_usage",
    "reroute",
    "research_signals",
    "route",
    "summary_signals",
    "supervisor_signals",
]
