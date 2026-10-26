"""T-ROUTE-03: the router varies under normal conditions and matches the rule table.

These tests call the pure router only; no model, network, or clock is involved.
Since ADR 0022 they also prove that every typical knowledge turn involves at least
two companies.
"""

from __future__ import annotations

from datetime import date

import pytest

from src.config import Provider
from src.llm import (
    COMPANY,
    RULES,
    TIER_ORDER,
    CallSite,
    NoProviderAvailable,
    RouteSignals,
    all_healthy,
    analyze_query,
    data_sql_signals,
    finalize_signals,
    research_signals,
    route,
    summary_signals,
    supervisor_signals,
)
from src.llm.health import ProviderHealth
from src.llm.rules import (
    LONG_CONTEXT_TOKENS,
    match_rule,
    rules_for,
)

TODAY = date(2026, 10, 25)
CHUNK = "x" * 4_800  # about 1,200 estimated tokens

# (scenario, call site, signals, expected provider, expected rule, expected dimension)
MATRIX: list[tuple[str, CallSite, RouteSignals, Provider, str, str]] = [
    ("supervisor", CallSite.SUPERVISOR, supervisor_signals(), "google", "supervisor.fast", "cost"),
    (
        "first SQL attempt",
        CallSite.DATA_SQL,
        data_sql_signals("CREATE TABLE peps (number INTEGER, status TEXT)", 0),
        "google",
        "data_sql.fast",
        "cost",
    ),
    (
        "SQL repair after a validation error",
        CallSite.DATA_SQL,
        data_sql_signals("CREATE TABLE peps (number INTEGER, status TEXT)", 1),
        "openai",
        "data_sql.escalate",
        "capability",
    ),
    (
        "grounded corpus question",
        CallSite.RESEARCH,
        research_signals([CHUNK] * 3),
        "openai",
        "research.grounded",
        "capability",
    ),
    (
        "grounded answer over one web result",
        CallSite.RESEARCH,
        research_signals([CHUNK]),
        "openai",
        "research.grounded",
        "capability",
    ),
    (
        "research with nothing retrieved",
        CallSite.RESEARCH,
        research_signals([]),
        "openai",
        "research.grounded",
        "capability",
    ),
    (
        "large research context",
        CallSite.RESEARCH,
        research_signals([CHUNK] * 11),
        "anthropic",
        "research.long_context",
        "capability",
    ),
    (
        "whole-document summary",
        CallSite.SUMMARY,
        summary_signals("y" * 40_000),
        "anthropic",
        "summary.long_context",
        "capability",
    ),
    (
        "one agent result",
        CallSite.FINALIZE,
        finalize_signals("What does PEP 8 say about tabs?", ["one short answer"]),
        "openai",
        "finalize.integrate",
        "hybrid",
    ),
    (
        "two results to integrate",
        CallSite.FINALIZE,
        finalize_signals("Explain PEP 8 and summarize it.", ["research", "summary"]),
        "openai",
        "finalize.integrate",
        "hybrid",
    ),
    (
        "greeting with no agent result",
        CallSite.FINALIZE,
        finalize_signals("Hello!", []),
        "google",
        "finalize.direct",
        "hybrid",
    ),
    (
        "comparison answered with no agent result",
        CallSite.FINALIZE,
        finalize_signals("Compare PEP 484 and PEP 526.", []),
        "openai",
        "finalize.complex_direct",
        "hybrid",
    ),
    (
        "two-part question answered with no agent result",
        CallSite.FINALIZE,
        finalize_signals("What is PEP 20? Who wrote it?", []),
        "openai",
        "finalize.complex_direct",
        "hybrid",
    ),
    (
        "very large results",
        CallSite.FINALIZE,
        finalize_signals("Summarize these.", [CHUNK] * 11),
        "anthropic",
        "finalize.long_context",
        "hybrid",
    ),
]


@pytest.mark.parametrize(
    ("scenario", "call_site", "signals", "provider", "rule_id", "dimension"),
    MATRIX,
    ids=[row[0] for row in MATRIX],
)
def test_decision_matrix_under_normal_conditions(
    scenario: str,
    call_site: CallSite,
    signals: RouteSignals,
    provider: Provider,
    rule_id: str,
    dimension: str,
) -> None:
    decision = route(call_site, signals, all_healthy(), today=TODAY)
    assert (decision.provider, decision.rule_id, decision.dimension) == (
        provider,
        rule_id,
        dimension,
    ), scenario
    assert decision.matched_rule_id == rule_id
    assert decision.attempt == 1
    assert decision.fallback_from is None


def test_normal_conditions_use_three_different_companies() -> None:
    providers = {route(c, s, all_healthy(), today=TODAY).provider for _, c, s, *_ in MATRIX}
    assert providers == {"openai", "anthropic", "google"}
    assert len({COMPANY[p] for p in providers}) == 3


def test_no_normal_decision_uses_the_fallback_dimension() -> None:
    for _, call_site, signals, *_ in MATRIX:
        assert route(call_site, signals, all_healthy(), today=TODAY).dimension != "fallback"


def test_every_call_site_has_rules_ending_in_a_catch_all() -> None:
    extremes = [
        RouteSignals(),
        RouteSignals(
            context_tokens=10**6,
            part_count=9,
            comparison=True,
            multi_step=True,
            sql_error_count=5,
            agent_result_count=7,
            document_tokens=10**6,
        ),
    ]
    for call_site in CallSite:
        rules = rules_for(call_site)
        assert rules, call_site
        for signals in extremes:
            assert rules[-1].matches(RouteSignals())
            assert match_rule(call_site, signals).call_site == call_site


def test_rule_ids_are_unique_and_named_by_call_site() -> None:
    ids = [rule.rule_id for rule in RULES]
    assert len(ids) == len(set(ids))
    prefixes = {
        CallSite.SUPERVISOR: "supervisor.",
        CallSite.DATA_SQL: "data_sql.",
        CallSite.RESEARCH: "research.",
        CallSite.SUMMARY: "summary.",
        CallSite.FINALIZE: "finalize.",
    }
    for rule in RULES:
        assert rule.rule_id.startswith(prefixes[rule.call_site])
        assert rule.dimension in {"cost", "capability", "hybrid"}


def test_tiers_follow_adr_0003() -> None:
    assert TIER_ORDER["fast"] == ("google", "openai", "anthropic")  # type: ignore[index]
    assert TIER_ORDER["reasoning"] == ("openai", "anthropic", "google")  # type: ignore[index]
    assert TIER_ORDER["long_context"] == ("anthropic", "openai", "google")  # type: ignore[index]
    for order in TIER_ORDER.values():
        assert sorted(order) == ["anthropic", "google", "openai"]


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (LONG_CONTEXT_TOKENS, "research.grounded"),
        (LONG_CONTEXT_TOKENS + 1, "research.long_context"),
    ],
)
def test_long_context_threshold_boundary(tokens: int, expected: str) -> None:
    signals = RouteSignals(context_tokens=tokens)
    assert route(CallSite.RESEARCH, signals, all_healthy(), today=TODAY).rule_id == expected


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        (RouteSignals(agent_result_count=0), "finalize.direct"),
        (RouteSignals(agent_result_count=1, context_tokens=10), "finalize.integrate"),
        (RouteSignals(agent_result_count=0, part_count=2), "finalize.complex_direct"),
        (RouteSignals(agent_result_count=0, comparison=True), "finalize.complex_direct"),
        (RouteSignals(agent_result_count=0, multi_step=True), "finalize.complex_direct"),
        (
            RouteSignals(agent_result_count=1, context_tokens=LONG_CONTEXT_TOKENS + 1),
            "finalize.long_context",
        ),
    ],
)
def test_finalize_rules(signals: RouteSignals, expected: str) -> None:
    assert route(CallSite.FINALIZE, signals, all_healthy(), today=TODAY).rule_id == expected


def test_only_trivial_replies_and_dispatch_stay_on_the_fast_tier() -> None:
    fast_rules = {rule.rule_id for rule in RULES if rule.tier.value == "fast"}
    assert fast_rules == {"supervisor.fast", "data_sql.fast", "finalize.direct"}


def _turn_companies(steps: list[tuple[CallSite, RouteSignals]]) -> set[str]:
    return {route(site, signals, all_healthy(), today=TODAY).company for site, signals in steps}


KNOWLEDGE_TURNS: dict[str, list[tuple[CallSite, RouteSignals]]] = {
    "corpus question": [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.RESEARCH, research_signals([CHUNK] * 5)),
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("What does PEP 8 say about tabs?", ["answer"])),
    ],
    "web question": [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.RESEARCH, research_signals([CHUNK])),
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("What is new in Python?", ["answer"])),
    ],
    "summary": [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.SUMMARY, summary_signals("y" * 30_000)),
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("Summarize PEP 8.", ["summary"])),
    ],
    "counting": [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps (number INTEGER)", 0)),
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("How many PEPs are Final?", ["42"])),
    ],
    "direct comparison, no agent": [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("Compare PEP 484 and PEP 526.", [])),
    ],
}


@pytest.mark.parametrize("turn", sorted(KNOWLEDGE_TURNS))
def test_every_typical_knowledge_turn_uses_at_least_two_companies(turn: str) -> None:
    assert len(_turn_companies(KNOWLEDGE_TURNS[turn])) >= 2


def test_a_greeting_may_stay_on_the_fast_tier_with_its_reason() -> None:
    steps = [
        (CallSite.SUPERVISOR, supervisor_signals()),
        (CallSite.FINALIZE, finalize_signals("Hello!", [])),
    ]
    assert _turn_companies(steps) == {"Google"}
    decision = route(CallSite.FINALIZE, steps[1][1], all_healthy(), today=TODAY)
    assert "trivial direct reply" in decision.reason


def test_the_evidence_tool_turns_all_meet_the_two_provider_rule() -> None:
    from src.llm.probe import typical_turn_rows

    rows = typical_turn_rows()
    assert all(row["meets_two_provider_rule"] for row in rows)
    assert sum(1 for row in rows if row["kind"] == "knowledge") >= 8


def test_route_is_deterministic() -> None:
    signals = research_signals([CHUNK])
    first = route(CallSite.RESEARCH, signals, all_healthy(), today=TODAY)
    second = route(CallSite.RESEARCH, signals, all_healthy(), today=TODAY)
    assert first == second


def test_decision_lists_every_candidate_in_tier_order() -> None:
    decision = route(CallSite.SUMMARY, summary_signals("text"), all_healthy(), today=TODAY)
    assert [c.provider for c in decision.candidates] == ["anthropic", "openai", "google"]
    assert [c.status for c in decision.candidates] == ["selected", "standby", "standby"]


def test_open_circuit_or_missing_key_selects_the_next_provider_as_fallback() -> None:
    health = all_healthy()
    health["google"] = ProviderHealth(configured=True, circuit="open", detail="3 failures")
    decision = route(CallSite.SUPERVISOR, RouteSignals(), health, today=TODAY)
    assert (decision.provider, decision.dimension, decision.rule_id) == (
        "openai",
        "fallback",
        "fallback.next_healthy",
    )
    assert decision.matched_rule_id == "supervisor.fast"
    assert "circuit open" in decision.reason

    health = all_healthy({"google": False, "openai": True, "anthropic": True})
    decision = route(CallSite.SUPERVISOR, RouteSignals(), health, today=TODAY)
    assert decision.provider == "openai"
    assert "not configured" in decision.candidates[0].note


def test_half_open_circuit_is_eligible() -> None:
    health = all_healthy()
    health["google"] = ProviderHealth(configured=True, circuit="half_open")
    assert route(CallSite.SUPERVISOR, RouteSignals(), health, today=TODAY).provider == "google"


def test_all_open_circuits_still_try_the_first_configured_provider() -> None:
    health = {p: ProviderHealth(configured=True, circuit="open") for p in COMPANY}
    decision = route(CallSite.SUPERVISOR, RouteSignals(), health, today=TODAY)  # type: ignore[arg-type]
    assert decision.provider == "google"
    assert "tried anyway" in decision.candidates[0].note


def test_no_configured_provider_raises() -> None:
    health = all_healthy({"google": False, "openai": False, "anthropic": False})
    with pytest.raises(NoProviderAvailable):
        route(CallSite.SUPERVISOR, RouteSignals(), health, today=TODAY)


def test_context_window_check_skips_models_that_cannot_fit() -> None:
    # Gemini's window is 1,048,576 tokens and gpt-6-sol's is 1,050,000.
    signals = RouteSignals(input_tokens=1_041_000)
    decision = route(CallSite.SUPERVISOR, signals, all_healthy(), today=TODAY)
    assert decision.provider == "openai"
    assert decision.dimension == "fallback"
    assert "context window too small" in decision.candidates[0].note


@pytest.mark.parametrize(
    ("query", "parts", "comparison", "multi_step"),
    [
        ("What does PEP 8 say about indentation?", 1, False, False),
        ("Compare PEP 8 and PEP 257", 1, True, False),
        ("PEP 484 vs. PEP 526", 1, True, False),
        ("What is the difference between PEP 3107 and PEP 484?", 1, True, False),
        ("What is PEP 20? Who wrote it?", 2, False, False),
        ("What is PEP 8 and who wrote it?", 2, False, False),
        ("1. list the authors\n2. list the dates", 2, False, False),
        ("Walk me through the history of PEP 572", 1, False, True),
        ("Analyze the implications of PEP 703", 1, False, True),
        ("hello", 1, False, False),
    ],
)
def test_query_shape(query: str, parts: int, comparison: bool, multi_step: bool) -> None:
    shape = analyze_query(query)
    assert (shape.part_count, shape.comparison, shape.multi_step) == (parts, comparison, multi_step)


def test_signal_builders_estimate_tokens_as_characters_over_four() -> None:
    assert research_signals(["a" * 400, "b" * 401]).context_tokens == 100 + 101
    assert summary_signals("c" * 4_000).document_tokens == 1_000
    shaped = finalize_signals("Compare A and B? And why?", ["d" * 8, "e" * 8])
    assert (shaped.agent_result_count, shaped.context_tokens) == (2, 4)
    assert (shaped.part_count, shaped.comparison) == (2, True)
    assert data_sql_signals("f" * 40, 2).sql_error_count == 2
    assert route(CallSite.SUMMARY, summary_signals("x"), all_healthy(), today=TODAY).signals[
        "token_estimate"
    ] == ("chars/4")
