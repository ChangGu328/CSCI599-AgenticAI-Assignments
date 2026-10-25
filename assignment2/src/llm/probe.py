"""M3 router evidence runs.

    uv run --frozen python -m src.llm.probe --offline --output <fresh evidence path>
    uv run --frozen python -m src.llm.probe --online --env-file <.env> --output <fresh path>
    uv run --frozen python -m src.llm.probe --gemini-thinking --env-file <.env> --output <path>

Offline mode makes no call. It records the decision matrix of the pure router
under normal and degraded conditions (T-ROUTE-03) and compares the routing
document with the rule table (T-DOC-04).

Online mode makes a small, bounded number of real calls through `LLMExecutor`:
one call per tier and call-site shape (T-ROUTE-01, T-ROUTE-02), plus three real
fallback demonstrations (T-ROUTE-05): a request for a model ID that does not
exist, a provider client timeout of 10 ms, and a circuit that is already open.
It stops before any scenario once the estimated spend reaches `--max-usd`
(default 0.75, never above 1.00). It records decisions, attempts, timings, token
usage, and estimated cost. It never records model output text, secrets, or raw
provider error messages.

Gemini-thinking mode runs the pre-registered thinking-level comparison in
`src.llm.thinking_probe` (ADR 0022), under the same spending cap.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from src.config import ASSIGNMENT_ROOT, Provider, Settings
from src.llm.catalog import COMPANY, PROVIDERS
from src.llm.docs_check import ROUTING_DOC, TABLES, expected_tables, routing_doc_drift
from src.llm.executor import (
    CompletedEvent,
    LLMCallFailed,
    LLMExecutor,
    LLMResult,
    ResetEvent,
    RouteEvent,
    TokenEvent,
)
from src.llm.health import ProviderHealth, all_healthy
from src.llm.providers import GEMINI_THINKING_LEVEL, build_chat_model
from src.llm.router import NoProviderAvailable, RouteDecision, route
from src.llm.signals import (
    CallSite,
    RouteSignals,
    data_sql_signals,
    finalize_signals,
    research_signals,
    summary_signals,
    supervisor_signals,
)

HARD_LIMIT_USD = 1.00
DEFAULT_LIMIT_USD = 0.75
MISSING_MODEL_ID = "gemini-3.8-flash-m3-probe-no-such-model"
INJECTED_TIMEOUT_SECONDS = 0.01

# ------------------------------------------------------------------ offline

CHUNK = "x" * 4_800  # about 1,200 estimated tokens, the size of one corpus chunk

OFFLINE_SCENARIOS: list[tuple[str, CallSite, RouteSignals]] = [
    ("supervisor routing", CallSite.SUPERVISOR, supervisor_signals()),
    ("first SQL attempt", CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps (...)", 0)),
    ("SQL repair after one error", CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps", 1)),
    ("grounded answer over 5 corpus chunks", CallSite.RESEARCH, research_signals([CHUNK] * 5)),
    ("grounded answer over 2 web results", CallSite.RESEARCH, research_signals([CHUNK] * 2)),
    ("research with no context retrieved", CallSite.RESEARCH, research_signals([])),
    (
        "research with extracted web pages, 12 chunks",
        CallSite.RESEARCH,
        research_signals([CHUNK] * 12),
    ),
    ("whole-document summary", CallSite.SUMMARY, summary_signals("y" * 60_000)),
    (
        "finalize one agent result",
        CallSite.FINALIZE,
        finalize_signals("What does PEP 8 say about tabs?", ["short answer"]),
    ),
    (
        "finalize two agent results",
        CallSite.FINALIZE,
        finalize_signals("Summarize PEP 8 and compare it with PEP 257.", ["research", "summary"]),
    ),
    (
        "finalize a greeting, no agent result",
        CallSite.FINALIZE,
        finalize_signals("Hello!", []),
    ),
    (
        "finalize a comparison with no agent result",
        CallSite.FINALIZE,
        finalize_signals("Compare PEP 484 and PEP 526.", []),
    ),
    (
        "finalize very large results",
        CallSite.FINALIZE,
        finalize_signals("Summarize these PEPs.", [CHUNK] * 12),
    ),
]

TurnStep = tuple[CallSite, RouteSignals]

# Typical turns as call sequences of the planned M4 graph: the supervisor routes,
# a worker answers, the supervisor decides to finish, and finalize streams the
# answer. "knowledge" turns must involve at least two companies (ADR 0022);
# "trivial" turns (a greeting) may stay on the fast tier.
TYPICAL_TURNS: list[tuple[str, Literal["knowledge", "trivial"], list[TurnStep]]] = [
    (
        "corpus question",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.RESEARCH, research_signals([CHUNK] * 5)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("What does PEP 8 say about tabs?", ["a"])),
        ],
    ),
    (
        "current-events question with web results",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.RESEARCH, research_signals([CHUNK] * 2)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("What is new in Python this month?", ["a"])),
        ],
    ),
    (
        "comparison question",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.RESEARCH, research_signals([CHUNK] * 5)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("Compare PEP 484 and PEP 526.", ["a"])),
        ],
    ),
    (
        "research over extracted web pages",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.RESEARCH, research_signals([CHUNK] * 12)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("What changed in PEP 8?", ["a"])),
        ],
    ),
    (
        "document summary",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.SUMMARY, summary_signals("y" * 60_000)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("Summarize PEP 8.", ["a"])),
        ],
    ),
    (
        "counting question",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps (...)", 0)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("How many PEPs are Final?", ["a"])),
        ],
    ),
    (
        "counting question with one SQL repair",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps (...)", 0)),
            (CallSite.DATA_SQL, data_sql_signals("CREATE TABLE peps (...)", 1)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("How many PEPs are Final?", ["a"])),
        ],
    ),
    (
        "research plus summary",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.RESEARCH, research_signals([CHUNK] * 5)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.SUMMARY, summary_signals("y" * 40_000)),
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("Explain and summarize PEP 8.", ["a", "b"])),
        ],
    ),
    (
        "comparison answered directly, no agent",
        "knowledge",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("Compare PEP 484 and PEP 526.", [])),
        ],
    ),
    (
        "greeting",
        "trivial",
        [
            (CallSite.SUPERVISOR, supervisor_signals()),
            (CallSite.FINALIZE, finalize_signals("Hello!", [])),
        ],
    ),
]


def typical_turn_rows() -> list[dict[str, Any]]:
    """Route each step of each typical turn and report the companies involved."""
    rows = []
    for name, kind, steps in TYPICAL_TURNS:
        decisions = [route(site, signals, all_healthy()) for site, signals in steps]
        companies = sorted({d.company for d in decisions})
        rows.append(
            {
                "turn": name,
                "kind": kind,
                "steps": [
                    {"call_site": d.call_site.value, "rule_id": d.rule_id, "provider": d.provider}
                    for d in decisions
                ],
                "companies": companies,
                "meets_two_provider_rule": kind == "trivial" or len(companies) >= 2,
            }
        )
    return rows


def _decision_row(name: str, decision: RouteDecision) -> dict[str, Any]:
    return {
        "scenario": name,
        "call_site": decision.call_site.value,
        "provider": decision.provider,
        "company": decision.company,
        "model": decision.model,
        "tier": decision.tier.value,
        "rule_id": decision.rule_id,
        "matched_rule_id": decision.matched_rule_id,
        "dimension": decision.dimension,
        "signals": decision.signals,
        "candidates": [c.model_dump(mode="json") for c in decision.candidates],
        "reason": decision.reason,
    }


def offline_report() -> dict[str, Any]:
    normal = [
        _decision_row(name, route(site, signals, all_healthy()))
        for name, site, signals in OFFLINE_SCENARIOS
    ]
    providers = sorted({row["provider"] for row in normal})
    companies = sorted({row["company"] for row in normal})

    degraded_cases: list[tuple[str, CallSite, RouteSignals, dict[Provider, ProviderHealth]]] = []
    open_google = all_healthy()
    open_google["google"] = ProviderHealth(
        configured=True, circuit="open", detail="3 consecutive failures; retry allowed in 30 s"
    )
    degraded_cases.append(
        ("Gemini circuit open", CallSite.SUPERVISOR, supervisor_signals(), open_google)
    )
    degraded_cases.append(
        (
            "OpenAI key missing",
            CallSite.RESEARCH,
            research_signals([CHUNK]),
            all_healthy({"openai": False, "anthropic": True, "google": True}),
        )
    )
    degraded_cases.append(
        (
            "Anthropic circuit open",
            CallSite.SUMMARY,
            summary_signals("y" * 4_000),
            {**all_healthy(), "anthropic": ProviderHealth(configured=True, circuit="open")},
        )
    )
    degraded = [
        _decision_row(name, route(site, signals, health))
        for name, site, signals, health in degraded_cases
    ]
    turns = typical_turn_rows()
    drift = routing_doc_drift()
    rows_compared = sum(len(rows) for rows in expected_tables().values())
    checks = {
        "T-ROUTE-03": {
            "description": "Decision matrix over signal combinations with no failures injected, "
            "and typical turns: every knowledge turn involves at least two companies",
            "decisions": normal,
            "providers_selected": providers,
            "companies_selected": companies,
            "fallback_dimension_used": any(r["dimension"] == "fallback" for r in normal),
            "typical_turns": turns,
            "knowledge_turns_with_two_or_more_companies": sum(
                1 for r in turns if r["kind"] == "knowledge" and len(r["companies"]) >= 2
            ),
            "knowledge_turns": sum(1 for r in turns if r["kind"] == "knowledge"),
            "passed": len(companies) >= 2
            and not any(r["dimension"] == "fallback" for r in normal)
            and all(r["meets_two_provider_rule"] for r in turns),
        },
        "T-ROUTE-05-routing": {
            "description": "Router decisions when a primary is unavailable (no model call)",
            "decisions": degraded,
            "passed": all(
                r["dimension"] == "fallback" and r["rule_id"] == "fallback.next_healthy"
                for r in degraded
            ),
        },
        "T-DOC-04": {
            "description": "Routing document tables compared with the code",
            "document": ROUTING_DOC.relative_to(ASSIGNMENT_ROOT).as_posix(),
            "tables": list(TABLES),
            "rows_compared": rows_compared,
            "differences": drift,
            "passed": not drift,
        },
        "T-ROUTE-01-configuration": {
            "description": "Providers wired into the router, checked by company",
            "providers": list(PROVIDERS),
            "companies": sorted({COMPANY[p] for p in PROVIDERS}),
            "passed": len({COMPANY[p] for p in PROVIDERS}) >= 2,
        },
    }
    return {
        "scope": "Assignment 2 M3 router offline evidence",
        "mode": "offline",
        "checks": checks,
        "passed": all(check["passed"] for check in checks.values()),
        "limitations": "Pure router decisions and a document comparison; no model is called. "
        "Token counts in signals are characters / 4 estimates.",
    }


# ------------------------------------------------------------------ online

SYSTEM = SystemMessage(
    content="You are a concise assistant for questions about Python Enhancement Proposals."
)


class RouteChoice(BaseModel):
    next_agent: Literal["research", "summary", "data", "finish"]
    reason: str


class SqlQuery(BaseModel):
    sql: str


PEP8_CONTEXT = (
    "[S1] pep-0008#s03-c01: Use 4 spaces per indentation level. Spaces are the "
    "preferred indentation method; tabs should be used solely to remain consistent "
    "with code that is already indented with tabs."
)
SUMMARY_DOCUMENT = (
    "PEP 1 describes the purpose of Python Enhancement Proposals and how they are "
    "written and reviewed. A PEP is a design document that gives information to the "
    "Python community or describes a new feature, a process, or an environment. "
    "Each PEP has a champion who writes it, gathers community feedback, and records "
    "dissenting opinions. There are three kinds: Standards Track PEPs describe new "
    "features or implementations, Informational PEPs describe design issues or give "
    "guidelines without proposing features, and Process PEPs describe changes to "
    "processes around Python. A PEP moves through statuses such as Draft, Accepted, "
    "Final, Rejected, Withdrawn, and Superseded. The Steering Council, or a delegate "
    "it appoints, makes the final decision to accept or reject a Standards Track PEP."
)
SCHEMA = "CREATE TABLE peps (number INTEGER, title TEXT, status TEXT, type TEXT, created TEXT)"


@dataclass
class Scenario:
    name: str
    purpose: str
    call_site: CallSite
    signals: RouteSignals
    messages: list[BaseMessage]
    mode: Literal["stream", "structured"]
    expected_providers: tuple[Provider, ...]
    expected_rule: str
    schema: type[BaseModel] | None = None
    fallback_kinds: tuple[str, ...] = ()
    executor_options: str = "default"


ROUTE_SYSTEM = (
    "Route the request to one agent: research (corpus or web questions), summary "
    "(summarize a document), data (counts and filters over PEP metadata), or finish "
    "(no agent needed, for example a greeting). Give a one-sentence reason."
)
SQL_SYSTEM = "Write one read-only SQLite SELECT statement for the question."
SQL_QUESTION = "How many PEPs have the status Final?"
GREETING = "Hello! What can you help me with?"
PEP8_QUESTION = (
    f"Sources:\n{PEP8_CONTEXT}\n\nQuestion: What indentation does PEP 8 recommend? "
    "Answer in one sentence and cite [S1]."
)
AGENT_RESULTS = [
    "Research Agent: PEP 8 recommends 4 spaces per indentation level [S1].",
    "Summary Agent: PEP 1 defines what a PEP is, its three kinds, and its statuses.",
]


def online_scenarios() -> list[Scenario]:
    route_prompt = [SystemMessage(content=ROUTE_SYSTEM), HumanMessage(content=SQL_QUESTION)]
    return [
        Scenario(
            name="supervisor-structured",
            purpose="Fast tier, cost rule, json_schema structured output",
            call_site=CallSite.SUPERVISOR,
            signals=supervisor_signals(),
            messages=route_prompt,
            mode="structured",
            schema=RouteChoice,
            expected_providers=("google",),
            expected_rule="supervisor.fast",
        ),
        Scenario(
            name="data-sql-first-structured",
            purpose="First SQL attempt on the fast tier, json_schema output",
            call_site=CallSite.DATA_SQL,
            signals=data_sql_signals(SCHEMA, 0),
            messages=[
                SystemMessage(content=SQL_SYSTEM),
                HumanMessage(content=f"Schema: {SCHEMA}\nQuestion: {SQL_QUESTION}"),
            ],
            mode="structured",
            schema=SqlQuery,
            expected_providers=("google",),
            expected_rule="data_sql.fast",
        ),
        Scenario(
            name="finalize-direct-stream",
            purpose="A trivial greeting with no agent result stays on the fast tier, streamed",
            call_site=CallSite.FINALIZE,
            signals=finalize_signals(GREETING, []),
            messages=[SYSTEM, HumanMessage(content=GREETING)],
            mode="stream",
            expected_providers=("google",),
            expected_rule="finalize.direct",
        ),
        Scenario(
            name="research-grounded-stream",
            purpose="A grounded answer over retrieved context uses the reasoning tier, streamed",
            call_site=CallSite.RESEARCH,
            signals=research_signals([PEP8_CONTEXT]),
            messages=[SYSTEM, HumanMessage(content=PEP8_QUESTION)],
            mode="stream",
            expected_providers=("openai",),
            expected_rule="research.grounded",
        ),
        Scenario(
            name="data-sql-escalate-structured",
            purpose="SQL repair escalates to the reasoning tier, json_schema output",
            call_site=CallSite.DATA_SQL,
            signals=data_sql_signals(SCHEMA, 1),
            messages=[
                SystemMessage(content=SQL_SYSTEM),
                HumanMessage(
                    content=f"Schema: {SCHEMA}\nPrevious attempt failed: no such column: "
                    f"state\nQuestion: {SQL_QUESTION}"
                ),
            ],
            mode="structured",
            schema=SqlQuery,
            expected_providers=("openai",),
            expected_rule="data_sql.escalate",
        ),
        Scenario(
            name="finalize-integrate-stream",
            purpose="The final answer integrating two agent results uses the reasoning tier",
            call_site=CallSite.FINALIZE,
            signals=finalize_signals(
                "What indentation does PEP 8 recommend, and what does PEP 1 cover?",
                AGENT_RESULTS,
            ),
            messages=[
                SYSTEM,
                HumanMessage(
                    content="Agent results:\n"
                    + "\n".join(AGENT_RESULTS)
                    + "\n\nQuestion: What indentation does PEP 8 recommend, and what does "
                    "PEP 1 cover? Answer in two sentences, keeping the citation."
                ),
            ],
            mode="stream",
            expected_providers=("openai",),
            expected_rule="finalize.integrate",
        ),
        Scenario(
            name="summary-stream",
            purpose="Long-context tier for a whole-document summary, streamed",
            call_site=CallSite.SUMMARY,
            signals=summary_signals(SUMMARY_DOCUMENT),
            messages=[
                SYSTEM,
                HumanMessage(
                    content=f"Document:\n{SUMMARY_DOCUMENT}\n\nSummarize it in two sentences."
                ),
            ],
            mode="stream",
            expected_providers=("anthropic",),
            expected_rule="summary.long_context",
        ),
        Scenario(
            name="fallback-provider-error",
            purpose="Real provider error: the fast-tier primary is asked for a model ID that "
            "does not exist, so the call falls back",
            call_site=CallSite.SUPERVISOR,
            signals=supervisor_signals(),
            messages=[SYSTEM, HumanMessage(content="Reply with the single word: ready")],
            mode="stream",
            expected_providers=("google", "openai"),
            expected_rule="supervisor.fast",
            fallback_kinds=("not_found", "bad_request"),
            executor_options="missing_model",
        ),
        Scenario(
            name="fallback-timeout",
            purpose="Real timeout: the fast-tier primary's client timeout is 10 ms, so the "
            "call falls back",
            call_site=CallSite.SUPERVISOR,
            signals=supervisor_signals(),
            messages=[SYSTEM, HumanMessage(content="Reply with the single word: ready")],
            mode="stream",
            expected_providers=("google", "openai"),
            expected_rule="supervisor.fast",
            fallback_kinds=("timeout",),
            executor_options="tiny_timeout",
        ),
        Scenario(
            name="fallback-open-circuit",
            purpose="The fast-tier primary's circuit is already open, so the router skips it",
            call_site=CallSite.SUPERVISOR,
            signals=supervisor_signals(),
            messages=[SYSTEM, HumanMessage(content="Reply with the single word: ready")],
            mode="stream",
            expected_providers=("openai",),
            expected_rule="supervisor.fast",
            executor_options="open_circuit",
        ),
    ]


def build_executor(settings: Settings, option: str) -> LLMExecutor:
    if option == "missing_model":
        return LLMExecutor(settings, models={"google": MISSING_MODEL_ID})
    if option == "tiny_timeout":

        def factory(provider: Provider) -> BaseChatModel:
            if provider == "google":
                return build_chat_model(
                    settings, provider, timeout_seconds=INJECTED_TIMEOUT_SECONDS, max_retries=0
                )
            return build_chat_model(settings, provider)

        return LLMExecutor(settings, model_factory=factory)
    executor = LLMExecutor(settings)
    if option == "open_circuit":
        for _ in range(executor.breaker.failure_threshold):
            executor.breaker.record_failure("google")
    return executor


def _check_order(events: list[Any]) -> bool:
    """Each attempt's RouteEvent precedes that attempt's tokens; one route per attempt."""
    current: int | None = None
    for event in events:
        if isinstance(event, RouteEvent):
            current = event.decision.attempt
        elif isinstance(event, TokenEvent) and event.attempt != current:
            return False
    return True


async def run_scenario(settings: Settings, scenario: Scenario) -> dict[str, Any]:
    executor = build_executor(settings, scenario.executor_options)
    record: dict[str, Any] = {
        "name": scenario.name,
        "purpose": scenario.purpose,
        "call_site": scenario.call_site.value,
        "mode": scenario.mode,
        "expected_providers": list(scenario.expected_providers),
        "expected_rule": scenario.expected_rule,
    }
    result: LLMResult | None = None
    try:
        if scenario.mode == "structured" and scenario.schema is not None:
            listened: list[RouteDecision] = []
            structured = await executor.astructured(
                scenario.call_site,
                scenario.signals,
                scenario.messages,
                scenario.schema,
                on_route=listened.append,
            )
            result = structured
            record["route_events_before_calls"] = len(listened) == len(structured.attempts)
            parsed = structured.parsed
            record["structured_valid"] = isinstance(parsed, scenario.schema)
            if isinstance(parsed, RouteChoice):
                record["next_agent"] = parsed.next_agent
            if isinstance(parsed, SqlQuery):
                record["sql_is_select"] = parsed.sql.strip().upper().startswith("SELECT")
        else:
            events: list[Any] = []
            async for event in executor.astream(
                scenario.call_site, scenario.signals, scenario.messages
            ):
                events.append(event)
            completed = [e for e in events if isinstance(e, CompletedEvent)]
            result = completed[0].result if completed else None
            record["stream_events"] = {
                "route": sum(isinstance(e, RouteEvent) for e in events),
                "token": sum(isinstance(e, TokenEvent) for e in events),
                "reset": sum(isinstance(e, ResetEvent) for e in events),
            }
            record["route_events_before_calls"] = _check_order(events)
            record["answer_chars"] = sum(len(e.text) for e in events if isinstance(e, TokenEvent))
    except LLMCallFailed as failure:
        record["status"] = "failed"
        record["error"] = f"LLMCallFailed: {failure.cause}"
        record["routes"] = [d.to_trace_payload() for d in failure.routes]
        record["attempts"] = [a.model_dump(mode="json") for a in failure.attempts]
        record["cost_usd"] = round(sum(a.cost_usd or 0.0 for a in failure.attempts), 8)
        return record
    except NoProviderAvailable:
        record["status"] = "failed"
        record["error"] = "NoProviderAvailable"
        record["cost_usd"] = 0.0
        return record
    assert result is not None
    record["routes"] = [d.to_trace_payload() for d in result.routes]
    record["attempts"] = [a.model_dump(mode="json") for a in result.attempts]
    record["cost_usd"] = result.total_cost_usd
    providers = tuple(d.provider for d in result.routes)
    problems = []
    if providers != scenario.expected_providers:
        problems.append(f"providers {list(providers)} != {list(scenario.expected_providers)}")
    if result.routes[0].matched_rule_id != scenario.expected_rule:
        problems.append(f"matched rule {result.routes[0].matched_rule_id}")
    if len(result.routes) != len(result.attempts):
        problems.append("route and attempt counts differ")
    if not record.get("route_events_before_calls"):
        problems.append("an attempt was not preceded by its route event")
    if scenario.fallback_kinds:
        first = result.attempts[0]
        if first.outcome != "failed" or first.failure_kind not in scenario.fallback_kinds:
            problems.append(f"first attempt failure kind {first.failure_kind}")
        if result.route.dimension != "fallback":
            problems.append("final decision is not a fallback")
    elif scenario.executor_options == "open_circuit":
        if result.routes[0].dimension != "fallback":
            problems.append("open circuit did not produce a fallback decision")
    elif result.route.dimension == "fallback":
        problems.append("a normal scenario used the fallback dimension")
    if result.attempts[-1].outcome != "success":
        problems.append("the last attempt did not succeed")
    if scenario.mode == "structured" and not record.get("structured_valid"):
        problems.append("structured output did not validate")
    record["status"] = "passed" if not problems else "failed"
    if problems:
        record["problems"] = problems
    return record


async def online_report(settings: Settings, max_usd: float) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    spent = 0.0
    for scenario in online_scenarios():
        if spent >= max_usd:
            results.append({"name": scenario.name, "status": "skipped", "error": "budget reached"})
            continue
        record = await run_scenario(settings, scenario)
        spent += float(record.get("cost_usd") or 0.0)
        results.append(record)
    normal = [r for r in results if not r["name"].startswith("fallback-")]
    fallback = [r for r in results if r["name"].startswith("fallback-")]
    answered = sorted(
        {
            a["provider"]
            for r in normal
            if r.get("status") == "passed"
            for a in r.get("attempts", [])
            if a["outcome"] == "success"
        }
    )
    checks = {
        "T-ROUTE-01": {
            "description": "Live calls through the router; each company answered a normal call",
            "providers_answered": answered,
            "companies_answered": sorted({COMPANY[p] for p in answered}),
            "passed": set(answered) == set(PROVIDERS),
        },
        "T-ROUTE-02-live": {
            "description": "Every live attempt was preceded by its route decision",
            "passed": all(r.get("route_events_before_calls") for r in results),
        },
        "T-ROUTE-05-live": {
            "description": "Real provider error, real timeout, and open circuit fell back",
            "passed": bool(fallback) and all(r.get("status") == "passed" for r in fallback),
        },
        "scenarios_passed": {
            "description": "Every scenario routed and completed as expected",
            "passed": all(r.get("status") == "passed" for r in results),
        },
    }
    return {
        "scope": "Assignment 2 M3 router live evidence",
        "mode": "online",
        "credentials_configured": settings.credential_status(),
        "models": {p: settings.provider_model(p) for p in PROVIDERS},
        "gemini_thinking_level": GEMINI_THINKING_LEVEL or "model default (medium)",
        "max_usd": max_usd,
        "estimated_total_cost_usd": round(spent, 8),
        "scenarios": results,
        "checks": checks,
        "passed": all(check["passed"] for check in checks.values()),
        "limitations": "Bounded live calls with short prompts. Model output text, secrets, "
        "and raw provider errors are not recorded. Costs are estimates from reported usage "
        "and the dated price table, not bills.",
    }


def write_report(report: dict[str, Any], output: Path) -> None:
    report = {"captured_at_utc": datetime.now(UTC).isoformat(), **report}
    text = json.dumps(report, indent=2, sort_keys=True)
    if not text.isascii():
        raise SystemExit("Report is not ASCII; refusing to write evidence.")
    if output.exists():
        raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
    output.write_text(text + "\n", encoding="utf-8")
    print(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true", help="Router matrix and doc check.")
    mode.add_argument("--online", action="store_true", help="Bounded live calls (paid).")
    mode.add_argument(
        "--gemini-thinking", action="store_true", help="Gemini thinking-level comparison (paid)."
    )
    parser.add_argument("--env-file", default=str(ASSIGNMENT_ROOT / ".env"))
    parser.add_argument("--output", required=True, help="Fresh evidence path to write.")
    parser.add_argument("--max-usd", type=float, default=DEFAULT_LIMIT_USD)
    args = parser.parse_args(argv)
    output = Path(args.output)
    if output.exists():
        raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
    if args.offline:
        report = offline_report()
    else:
        if not 0 < args.max_usd <= HARD_LIMIT_USD:
            raise SystemExit(f"--max-usd must be above 0 and at most {HARD_LIMIT_USD}.")
        settings = Settings(_env_file=Path(args.env_file))  # type: ignore[call-arg]
        if args.gemini_thinking:
            from src.llm.thinking_probe import thinking_report

            report = asyncio.run(thinking_report(settings, args.max_usd))
        else:
            report = asyncio.run(online_report(settings, args.max_usd))
        report["env_file_present"] = Path(args.env_file).is_file()
    write_report(report, output)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
