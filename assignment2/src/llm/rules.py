"""The routing rule table: the single source of truth for which tier serves a call.

Rules are evaluated in order within a call site; the first match wins, and the last
rule of every call site always matches. `docs/sections/llm-routing.md` renders the
same table, and `tests/app/test_llm_routing_doc.py` (T-DOC-04) fails if the two
drift apart.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from src.config import Provider
from src.llm.catalog import PROVIDER_LABEL, TIER_ORDER, Tier
from src.llm.signals import CALL_SITE_LABEL, CallSite, RouteSignals

Dimension = Literal["cost", "capability", "hybrid", "fallback"]

# Thresholds (estimated tokens, characters / 4). See ADRs 0021 and 0022.
LONG_CONTEXT_TOKENS: Final = 12_000
COMPLEX_PART_COUNT: Final = 2
SQL_ESCALATE_AFTER_ERRORS: Final = 1
# A candidate is skipped when the estimated prompt plus this reserve exceeds its
# published context window. It reserves room for the answer; it is not an output cap.
OUTPUT_RESERVE_TOKENS: Final = 8_192

FALLBACK_RULE_ID: Final = "fallback.next_healthy"
FALLBACK_CONDITION: Final = (
    "Primary not configured, circuit open, or context window too small; or the "
    "attempt failed (provider error, timeout, refusal, empty or invalid output)"
)


@dataclass(frozen=True)
class Rule:
    """One row of the routing table."""

    rule_id: str
    call_site: CallSite
    condition: str
    tier: Tier
    dimension: Dimension
    rationale: str
    matches: Callable[[RouteSignals], bool]
    explain: Callable[[RouteSignals], str]


def _always(_: RouteSignals) -> bool:
    return True


def _complex(signals: RouteSignals) -> bool:
    return signals.part_count >= COMPLEX_PART_COUNT or signals.comparison or signals.multi_step


def _complexity_text(signals: RouteSignals) -> str:
    features = []
    if signals.part_count >= COMPLEX_PART_COUNT:
        features.append(f"{signals.part_count} question parts")
    if signals.comparison:
        features.append("comparison wording")
    if signals.multi_step:
        features.append("multi-step wording")
    return ", ".join(features) or "a single direct question"


def _research_text(signals: RouteSignals) -> str:
    # Before any tool result, the size is not known: say so instead of "about 0 tokens"
    # (rubric audit G16, ADR 0044).
    if not signals.context_tokens:
        return (
            "No source has been read yet in this research step; it plans its searches and "
            "then writes the grounded answer on one tier (long-context threshold "
            f"{LONG_CONTEXT_TOKENS:,} tokens)"
        )
    return (
        f"Grounded research synthesis over about {signals.context_tokens:,} retrieved or web "
        f"context tokens (long-context threshold {LONG_CONTEXT_TOKENS:,})"
    )


def _summary_text(signals: RouteSignals) -> str:
    # The rule does not depend on the size, so the size is reported, never offered as
    # the reason (rubric audit G16, ADR 0044).
    if not signals.document_tokens:
        return (
            "No document has been read yet in this summary; its size is known only after "
            "a document or page is read"
        )
    return (
        "The documents and pages read so far in this summary total about "
        f"{signals.document_tokens:,} tokens"
    )


RULES: Final[tuple[Rule, ...]] = (
    Rule(
        rule_id="supervisor.fast",
        call_site=CallSite.SUPERVISOR,
        condition="Always (short structured routing output)",
        tier=Tier.FAST,
        dimension="cost",
        rationale="A short structured routing choice needs speed and low cost, not depth.",
        matches=_always,
        explain=lambda s: "The supervisor emits a short structured routing choice",
    ),
    Rule(
        rule_id="data_sql.escalate",
        call_site=CallSite.DATA_SQL,
        condition=f"sql_error_count >= {SQL_ESCALATE_AFTER_ERRORS}",
        tier=Tier.REASONING,
        dimension="capability",
        rationale="A previous SQL attempt failed validation, so a stronger model repairs it.",
        matches=lambda s: s.sql_error_count >= SQL_ESCALATE_AFTER_ERRORS,
        explain=lambda s: (
            f"{s.sql_error_count} earlier SQL attempt(s) failed validation, so the call "
            "escalates to the reasoning tier"
        ),
    ),
    Rule(
        rule_id="data_sql.fast",
        call_site=CallSite.DATA_SQL,
        condition="Otherwise (first SQL attempt)",
        tier=Tier.FAST,
        dimension="cost",
        rationale="Text-to-SQL over a small, known schema is cheap first; escalate on error.",
        matches=_always,
        explain=lambda s: (
            (
                f"First SQL attempt over a schema of about {s.context_tokens:,} tokens"
                if s.context_tokens
                else "First SQL attempt; the schema is not loaded yet (the agent can call "
                "describe_schema)"
            )
            + "; the cheap tier tries first and escalates only after a validation error"
        ),
    ),
    Rule(
        rule_id="research.long_context",
        call_site=CallSite.RESEARCH,
        condition=f"context_tokens > {LONG_CONTEXT_TOKENS}",
        tier=Tier.LONG_CONTEXT,
        dimension="capability",
        rationale="Large retrieved or extracted context needs long-context synthesis.",
        matches=lambda s: s.context_tokens > LONG_CONTEXT_TOKENS,
        explain=lambda s: (
            f"Research context of about {s.context_tokens:,} tokens exceeds the "
            f"{LONG_CONTEXT_TOKENS:,}-token long-context threshold"
        ),
    ),
    Rule(
        rule_id="research.grounded",
        call_site=CallSite.RESEARCH,
        condition="Otherwise (grounded synthesis at or under the long-context threshold)",
        tier=Tier.REASONING,
        dimension="capability",
        rationale=(
            "A grounded answer that cites retrieved or web sources is the user-facing "
            "synthesis, so it uses the reasoning tier (ADR 0022)."
        ),
        matches=_always,
        explain=lambda s: _research_text(s),
    ),
    Rule(
        rule_id="summary.long_context",
        call_site=CallSite.SUMMARY,
        condition="Always (whole-document summaries)",
        tier=Tier.LONG_CONTEXT,
        dimension="capability",
        rationale=(
            "A summary reads whole documents, often longer than any retrieved context, so "
            "every round of one summary stays on the long-context tier and one model."
        ),
        matches=_always,
        explain=lambda s: _summary_text(s),
    ),
    Rule(
        rule_id="finalize.long_context",
        call_site=CallSite.FINALIZE,
        condition=f"context_tokens > {LONG_CONTEXT_TOKENS}",
        tier=Tier.LONG_CONTEXT,
        dimension="hybrid",
        rationale="Integrating very large agent output needs the long-context tier.",
        matches=lambda s: s.context_tokens > LONG_CONTEXT_TOKENS,
        explain=lambda s: (
            f"{s.agent_result_count} agent result(s) total about {s.context_tokens:,} tokens, "
            f"over the {LONG_CONTEXT_TOKENS:,}-token long-context threshold"
        ),
    ),
    Rule(
        rule_id="finalize.integrate",
        call_site=CallSite.FINALIZE,
        condition="agent_result_count >= 1",
        tier=Tier.REASONING,
        dimension="hybrid",
        rationale=(
            "The final answer integrates agent results and their citations, so it uses the "
            "reasoning tier (ADR 0022)."
        ),
        matches=lambda s: s.agent_result_count >= 1,
        explain=lambda s: (
            f"Integrating {s.agent_result_count} agent result(s) of about {s.context_tokens:,} "
            "tokens into the final answer"
        ),
    ),
    Rule(
        rule_id="finalize.complex_direct",
        call_site=CallSite.FINALIZE,
        condition=(
            f"No agent result, but part_count >= {COMPLEX_PART_COUNT}, or comparison "
            "wording, or multi-step wording"
        ),
        tier=Tier.REASONING,
        dimension="hybrid",
        rationale="A direct answer to a multi-part or analytic question is not a trivial reply.",
        matches=_complex,
        explain=lambda s: (
            f"A direct reply with no agent result to a question with {_complexity_text(s)}"
        ),
    ),
    Rule(
        rule_id="finalize.direct",
        call_site=CallSite.FINALIZE,
        condition="Otherwise (no agent result and a single simple query, such as a greeting)",
        tier=Tier.FAST,
        dimension="hybrid",
        rationale="A trivial reply with no retrieval, such as a greeting, stays on the cheap tier.",
        matches=_always,
        explain=lambda s: (
            "A trivial direct reply with no agent result and no multi-part, comparison, or "
            "multi-step wording"
        ),
    ),
)


def rules_for(call_site: CallSite) -> tuple[Rule, ...]:
    return tuple(rule for rule in RULES if rule.call_site == call_site)


def match_rule(call_site: CallSite, signals: RouteSignals) -> Rule:
    """Return the first rule of the call site whose condition holds."""
    for rule in rules_for(call_site):
        if rule.matches(signals):
            return rule
    raise LookupError(f"No routing rule matches call site {call_site}.")


def tier_order_text(tier: Tier) -> tuple[str, str]:
    """Return the primary provider and the fallback order, as table text."""
    primary, *fallbacks = TIER_ORDER[tier]
    return PROVIDER_LABEL[primary], ", then ".join(PROVIDER_LABEL[p] for p in fallbacks)


def rule_table_rows() -> list[tuple[str, ...]]:
    """Rows of the routing table exactly as `docs/sections/llm-routing.md` shows them."""
    rows: list[tuple[str, ...]] = []
    for rule in RULES:
        primary, fallbacks = tier_order_text(rule.tier)
        rows.append(
            (
                f"`{rule.rule_id}`",
                CALL_SITE_LABEL[rule.call_site],
                rule.condition,
                rule.tier.value,
                primary,
                fallbacks,
                rule.dimension,
            )
        )
    rows.append(
        (
            f"`{FALLBACK_RULE_ID}`",
            "Any call",
            FALLBACK_CONDITION,
            "same tier",
            "-",
            "Next healthy provider in the tier's fixed order",
            "fallback",
        )
    )
    return rows


def tier_table_rows(models: Mapping[Provider, str]) -> list[tuple[str, ...]]:
    """Rows of the tier table: tier, primary model, and fallback models in order."""
    rows: list[tuple[str, ...]] = []
    for tier, order in TIER_ORDER.items():
        primary, *fallbacks = order
        rows.append(
            (
                tier.value,
                f"{PROVIDER_LABEL[primary]} `{models[primary]}`",
                ", then ".join(f"{PROVIDER_LABEL[p]} `{models[p]}`" for p in fallbacks),
            )
        )
    return rows


def threshold_rows() -> list[tuple[str, ...]]:
    return [
        ("`LONG_CONTEXT_TOKENS`", f"{LONG_CONTEXT_TOKENS:,}"),
        ("`COMPLEX_PART_COUNT`", str(COMPLEX_PART_COUNT)),
        ("`SQL_ESCALATE_AFTER_ERRORS`", str(SQL_ESCALATE_AFTER_ERRORS)),
        ("`OUTPUT_RESERVE_TOKENS`", f"{OUTPUT_RESERVE_TOKENS:,}"),
    ]
