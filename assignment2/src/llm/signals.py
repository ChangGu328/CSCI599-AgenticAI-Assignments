"""Routing signals: call sites and the measurable facts the rule table reads.

Signals are computed from values held in graph state (the user query, retrieved
context, agent results, the SQL error count, the document text) by the builder
functions below. They are deterministic, cheap, and need no network or tokenizer
download. Token counts are estimates (characters / 4), labeled as such in every
route decision.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from enum import StrEnum
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field

TOKEN_ESTIMATE_METHOD: Final = "chars/4"


class CallSite(StrEnum):
    """Every place in the system that calls an LLM."""

    SUPERVISOR = "supervisor"
    DATA_SQL = "data_sql"
    RESEARCH = "research_synthesis"
    SUMMARY = "summary"
    FINALIZE = "finalize"


CALL_SITE_LABEL: Final[dict[CallSite, str]] = {
    CallSite.SUPERVISOR: "Supervisor routing",
    CallSite.DATA_SQL: "Data Agent SQL",
    CallSite.RESEARCH: "Research synthesis",
    CallSite.SUMMARY: "Summary",
    CallSite.FINALIZE: "Finalize",
}

# Signals shown in each call site's route decision, so a reader sees only the
# facts that its rules can act on.
RELEVANT_SIGNALS: Final[dict[CallSite, tuple[str, ...]]] = {
    CallSite.SUPERVISOR: ("input_tokens",),
    CallSite.DATA_SQL: ("input_tokens", "context_tokens", "sql_error_count"),
    CallSite.RESEARCH: ("input_tokens", "context_tokens"),
    CallSite.SUMMARY: ("input_tokens", "document_tokens"),
    CallSite.FINALIZE: (
        "input_tokens",
        "context_tokens",
        "agent_result_count",
        "part_count",
        "comparison",
        "multi_step",
    ),
}

COMPARISON_PATTERN: Final = re.compile(
    r"\b(compare[sd]?|comparing|comparison|contrast|versus|vs\.?|"
    r"differences?\s+between|differ(?:s|ent)?\s+from|trade-?offs?|pros\s+and\s+cons|"
    r"similarit(?:y|ies)|better\s+than|worse\s+than)(?!\w)",
    re.IGNORECASE,
)
MULTI_STEP_PATTERN: Final = re.compile(
    r"\b(step[- ]by[- ]step|walk\s+(?:me\s+)?through|in\s+detail|implications?|"
    r"analy[sz]e|analysis|evaluate|evolution|evolved|history\s+of|over\s+time|"
    r"timeline|reason\s+about|justify|derive)\b",
    re.IGNORECASE,
)
LIST_ITEM_PATTERN: Final = re.compile(r"^\s*(?:\d+[.)]|[-*])\s+\S", re.MULTILINE)
JOINED_QUESTION_PATTERN: Final = re.compile(
    r"(?:\band\b|\balso\b|\bthen\b|[,;])\s+(?:what|who|when|where|why|how|which)\b",
    re.IGNORECASE,
)


class RouteSignals(BaseModel):
    """Facts read from state for one LLM call. Token counts are estimates."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = Field(default=0, ge=0, description="Estimated prompt size of the call")
    context_tokens: int = Field(default=0, ge=0, description="Retrieved or aggregated context")
    part_count: int = Field(default=1, ge=1, description="Question parts in the user query")
    comparison: bool = Field(default=False, description="Comparison wording in the query")
    multi_step: bool = Field(default=False, description="Multi-step or analytic wording")
    sql_error_count: int = Field(default=0, ge=0, description="Prior invalid SQL attempts")
    agent_result_count: int = Field(default=0, ge=0, description="Agent results to integrate")
    document_tokens: int = Field(default=0, ge=0, description="Document size to summarize")

    def with_input_tokens(self, tokens: int) -> RouteSignals:
        return self.model_copy(update={"input_tokens": max(tokens, 0)})

    def relevant(self, call_site: CallSite) -> dict[str, int | bool | str]:
        values: dict[str, int | bool | str] = {
            name: getattr(self, name) for name in RELEVANT_SIGNALS[call_site]
        }
        values["token_estimate"] = TOKEN_ESTIMATE_METHOD
        return values


def estimate_tokens(text: str) -> int:
    """Estimate tokens as characters / 4, rounded up (no tokenizer download)."""
    return math.ceil(len(text) / 4) if text else 0


def estimate_total(texts: Iterable[str]) -> int:
    return sum(estimate_tokens(text) for text in texts)


def message_text(content: Any) -> str:
    """Flatten LangChain message content (a string or a list of blocks) to text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                for key in ("text", "thinking", "reasoning"):
                    value = block.get(key)
                    if isinstance(value, str):
                        parts.append(value)
        return "\n".join(parts)
    return ""


def estimate_messages(messages: Sequence[Any]) -> int:
    """Estimate the prompt size of a message list, including tool-call arguments."""
    total = 0
    for message in messages:
        if isinstance(message, str):
            total += estimate_tokens(message)
            continue
        total += estimate_tokens(message_text(getattr(message, "content", "")))
        for call in getattr(message, "tool_calls", None) or []:
            total += estimate_tokens(str(call.get("args", "")))
    return total


class QueryShape(BaseModel):
    """Complexity features of a user query."""

    model_config = ConfigDict(frozen=True)

    part_count: int
    comparison: bool
    multi_step: bool


def analyze_query(query: str) -> QueryShape:
    """Count question parts and detect comparison or multi-step wording."""
    questions = query.count("?")
    list_items = len(LIST_ITEM_PATTERN.findall(query))
    joined = 1 + len(JOINED_QUESTION_PATTERN.findall(query))
    return QueryShape(
        part_count=max(1, questions, list_items, joined),
        comparison=bool(COMPARISON_PATTERN.search(query)),
        multi_step=bool(MULTI_STEP_PATTERN.search(query)),
    )


def supervisor_signals() -> RouteSignals:
    """The supervisor always produces a short structured routing decision."""
    return RouteSignals()


def data_sql_signals(schema: str, sql_error_count: int) -> RouteSignals:
    return RouteSignals(context_tokens=estimate_tokens(schema), sql_error_count=sql_error_count)


def research_signals(context: Sequence[str]) -> RouteSignals:
    """Signals for research synthesis over retrieved and web context."""
    return RouteSignals(context_tokens=estimate_total(context))


def summary_signals(document: str) -> RouteSignals:
    return RouteSignals(document_tokens=estimate_tokens(document))


def finalize_signals(query: str, agent_results: Sequence[str]) -> RouteSignals:
    """Signals for the final answer: agent results, their size, and the query shape."""
    shape = analyze_query(query)
    return RouteSignals(
        context_tokens=estimate_total(agent_results),
        agent_result_count=len(agent_results),
        part_count=shape.part_count,
        comparison=shape.comparison,
        multi_step=shape.multi_step,
    )
