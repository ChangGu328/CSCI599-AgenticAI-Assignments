"""Rubric audit G16 (ADR 0044): a route reason never states a size it does not know.

Before the fix, the first Summary Agent round (no document read yet) was routed with
"Summarizing a document of about 0 tokens is long-context synthesis", and the first
Research round with "Grounded research synthesis over about 0 retrieved or web context
tokens". The Summary rule always selects the long-context tier, so its reason must not
offer the size as the cause either.
"""

from __future__ import annotations

import re

import pytest

from src.llm.health import ProviderHealth
from src.llm.router import route
from src.llm.rules import RULES
from src.llm.signals import CallSite, RouteSignals

HEALTHY = {p: ProviderHealth(configured=True) for p in ("openai", "anthropic", "google")}
ZERO_SIZE = re.compile(r"\babout 0 (?:tokens|retrieved)")


# The rules that can be chosen before any size is known (all signals at zero).
UNSIZED = [rule for rule in RULES if rule.matches(RouteSignals())]


def test_the_unsized_rules_are_the_expected_ones() -> None:
    assert {r.rule_id for r in UNSIZED} == {
        "supervisor.fast",
        "data_sql.fast",
        "research.grounded",
        "summary.long_context",
        "finalize.direct",
    }


@pytest.mark.parametrize("rule", UNSIZED, ids=lambda r: r.rule_id)
def test_no_rule_explains_an_unknown_size_as_zero(rule) -> None:  # type: ignore[no-untyped-def]
    reason = rule.explain(RouteSignals())
    assert not ZERO_SIZE.search(reason), reason


@pytest.mark.parametrize(
    ("call_site", "signals"),
    [
        (CallSite.SUMMARY, RouteSignals()),
        (CallSite.SUMMARY, RouteSignals(document_tokens=54)),
        (CallSite.RESEARCH, RouteSignals()),
    ],
)
def test_decision_reason_is_truthful(call_site: CallSite, signals: RouteSignals) -> None:
    reason = route(call_site, signals, HEALTHY).reason
    assert not ZERO_SIZE.search(reason), reason
    # A 54-token document is not "long-context synthesis"; the size is reported, not
    # offered as the cause.
    assert "tokens is long-context synthesis" not in reason, reason


def test_known_sizes_are_still_reported() -> None:
    summary = route(CallSite.SUMMARY, RouteSignals(document_tokens=20_000), HEALTHY)
    assert "about 20,000 tokens" in summary.reason
    research = route(CallSite.RESEARCH, RouteSignals(context_tokens=2_400), HEALTHY)
    assert "about 2,400 retrieved or web context tokens" in research.reason
