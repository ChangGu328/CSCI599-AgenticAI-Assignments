"""M4 live checks: T-ORCH-07, T-MCP-03 (live part), and T-MCP-04 (M4 part).

    uv run --frozen python -m src.graph.live_check --plan
    uv run --frozen python -m src.graph.live_check --online --env-file <.env> \
        --max-usd 1.00 --report <fresh evidence path>
    uv run --frozen python -m src.graph.live_check --online --only greeting \
        --env-file <.env> --max-usd 0.01 --report <fresh evidence path>
    uv run --frozen python -m src.graph.live_check --combine <full report> \
        <selected-query report> --report <fresh evidence path>
    uv run --frozen python -m src.graph.live_check --normalize <raw report> \
        --report <fresh evidence path>

`--plan` makes no call: it validates the development query set and prints the
planned runs with call and cost estimates.

`--online` makes bounded real calls, in this order:

1. Tavily MCP (T-MCP-03): `tools/list` through discovery, one `tavily_search`, and
   one `tavily_extract` of a returned page; the parser must find URLs in the real
   result format.
2. Tavily failures (T-MCP-04, M4 part; ADR 0029): a deliberately invalid key, for
   which discovery succeeds and the call then returns a 401 inside a successful
   tool result, and an unreachable host (no credits used); then one full graph
   turn whose web search fails because of the invalid key: the turn must still
   answer, with a notice, and `dependency_status` must report Tavily degraded.
   A transport or 5xx failure during `tools/call` after discovery, app start,
   and `/health` are checked in M5 and M6, not here.
3. The development suite (T-ORCH-07): every query in
   `evaluation/m4/dev_live_queries_v3.json` runs through the real graph with the
   real providers, retriever, and Tavily, and is scored against the criteria
   fixed in that file.

Spending: before each graph turn the estimated spend so far (provider-reported
usage times the dated prices in `src.llm.pricing`, plus query embeddings) plus that
turn's own pre-check estimate is compared with `--max-usd` (never above 1.00); a turn
that would not fit is skipped and listed, and a running turn stops once its cost
passes the remaining budget (ADR 0028). The estimates come from the first live run
and two of them were exceeded at `fc91ec9`, so the mid-turn stop is the real bound.
Tavily credits are counted separately and are not in the USD figures.

`--only <id>` runs just the named queries (no MCP checks, no degraded turn).
`--combine` writes one verdict over a full-suite report and selected-query reports:
each query must come from exactly one report, the suite checks are recomputed over
the union, and `git diff` must show that `src/` changed only in this tool between
the runs' commits. A report records the commit and dirty flag at the start of the
run and at its end. It keeps route decisions, tool calls, citations, timings,
usage, cost, the full answer, and the content keys found in it with their
positions. It never keeps secrets: every value passes through the redactor before
it is written. Evidence must be ASCII English text, so model-written text is
transliterated (typographic quotes and dashes become ASCII; any other non-ASCII
character becomes a visible `\\uXXXX` escape). `--normalize` applies the same
transformation to a report written before this rule existed and records the raw
file's SHA-256.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pydantic import SecretStr

from src.config import ASSIGNMENT_ROOT, Settings
from src.data.sql_tool import run_query
from src.graph.builder import build_graph
from src.graph.context import GraphDeps
from src.graph.health import dependency_status
from src.graph.runner import stream_turn
from src.llm.catalog import COMPANY
from src.llm.pricing import PRICES_VERIFIED_ON
from src.mcp.tavily import TavilyMCP
from src.rag.embeddings import cost_usd as embedding_cost_usd
from src.rag.parameters import METADATA_DB_PATH, resolve
from src.telemetry.redaction import Redactor, install_log_redaction, secrets_from

HARD_LIMIT_USD: Final = 1.00
QUERIES_PATH: Final = Path("evaluation/m4/dev_live_queries_v3.json")
# A tool "finished without error" when its result status is one of these (ADR 0027).
FINISHED_STATUSES: Final = frozenset({"ok", "empty"})
INVALID_TAVILY_KEY: Final = "tvly-invalid-m4"
UNREACHABLE_MCP_URL: Final = "https://127.0.0.1:9/mcp/"
MCP_PROBE_QUERY: Final = "Python 3.14 release"
DEGRADED_QUERY: Final = "What is the newest stable Python release as of this week?"
# Per-turn pre-check estimates, USD: the first live run's measured cost per turn
# (m4-live-20261027T021252Z.json) times about 1.5 to 2, priced with the table verified
# on 2026-10-25 (src/llm/pricing.py). Before each turn the run checks that the spend
# so far plus this estimate stays within --max-usd (review finding R9, ADR 0028). The
# fc91ec9 run exceeded two of them (web-research, multi-agent); the mid-turn stop in
# run_one bounds any overshoot to the call in flight.
TURN_ESTIMATE_USD: Final[dict[str, float]] = {
    "corpus-research": 0.035,
    "web-research": 0.05,
    "document-summary": 0.13,
    "web-summary": 0.10,
    "metadata-count": 0.02,
    "multi-agent": 0.06,
    "license-excluded": 0.04,
    "greeting": 0.005,
    "degraded-web": 0.04,
}
# The first routes that must differ across query classes (T-ORCH-04 live).
ROUTE_CLASSES: Final[dict[str, str]] = {
    "corpus-research": "research",
    "document-summary": "summary",
    "metadata-count": "data",
}


_ASCII_MAP: Final[dict[str, str]] = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2026": "...",
    "\u00a0": " ",
    "\u2022": "*",
    "\u2192": "->",
}


def ascii_text(value: str) -> str:
    """Transliterate common typography; show any other non-ASCII character as an escape."""
    return "".join(ch if ch.isascii() else _ASCII_MAP.get(ch, f"\\u{ord(ch):04x}") for ch in value)


def ascii_value(value: Any) -> Any:
    if isinstance(value, str):
        return ascii_text(value)
    if isinstance(value, dict):
        return {ascii_text(str(k)): ascii_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [ascii_value(item) for item in value]
    return value


def normalize_report(raw_path: Path) -> dict[str, Any]:
    """An ASCII copy of a raw report, with the raw file's SHA-256 recorded."""
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    normalized: dict[str, Any] = ascii_value(raw)
    normalized["ascii_normalization"] = {
        "raw_report_sha256": _sha256(raw_path),
        "rule": "typographic quotes, dashes, ellipsis, bullet, arrow, and no-break space "
        "mapped to ASCII; any other non-ASCII character written as a \\uXXXX escape",
    }
    return normalized


def load_queries(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("set_type") != "m4-development" or data.get("version") != 3:
        raise SystemExit("The query file is not version 3 of the M4 development set.")
    ids = [q["id"] for q in data["queries"]]
    if len(ids) != len(set(ids)):
        raise SystemExit("Query IDs must be unique.")
    return dict(data)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_head() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ASSIGNMENT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _git_dirty() -> bool | None:
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain", "--", "."],
            cwd=ASSIGNMENT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return bool(out.strip())


def plan(queries: dict[str, Any]) -> dict[str, Any]:
    turns = [
        {"id": q["id"], "class": q["class"], "estimate_usd": TURN_ESTIMATE_USD[q["id"]]}
        for q in queries["queries"]
    ]
    turns.append(
        {
            "id": "degraded-web",
            "class": "T-MCP-04 turn",
            "estimate_usd": TURN_ESTIMATE_USD["degraded-web"],
        }
    )
    return {
        "mcp_checks": [
            "tools/list plus tavily_search (1 Tavily credit)",
            "tavily_extract of one returned page (1 Tavily credit)",
            "invalid key: discovery succeeds, then a 401 inside a successful tool result "
            "(no credit)",
            "unreachable host (no credit, no network beyond localhost)",
        ],
        "graph_turns": turns,
        "estimated_total_usd": round(sum(t["estimate_usd"] for t in turns), 3),
        "hard_limit_usd": HARD_LIMIT_USD,
        "prices_verified_on": PRICES_VERIFIED_ON.isoformat(),
    }


# ------------------------------------------------------------------ MCP checks


async def mcp_checks(settings: Settings) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    client = TavilyMCP(settings)
    started = time.monotonic()
    try:
        tools = await client.discover()
        listed: dict[str, Any] = {
            "check": "T-MCP-03 tools/list",
            "status": "ok",
            "seconds": round(time.monotonic() - started, 3),
            "tools": sorted(tools),
            "argument_names": {
                name: sorted(tools[name].args)
                for name in ("tavily_search", "tavily_extract")
                if name in tools
            },
        }
    except Exception as error:  # noqa: BLE001 - recorded as a failed check
        listed = {"check": "T-MCP-03 tools/list", "status": "failed", "error": type(error).__name__}
    results.append({**listed, "status_after": client.status()})
    search = await client.call("tavily_search", {"query": MCP_PROBE_QUERY, "max_results": 3})
    urls = [r.url for r in search.results if r.url]
    results.append(
        {
            "check": "T-MCP-03 tavily_search call",
            "status": search.status,
            "latency_ms": search.latency_ms,
            "result_count": len(search.results),
            "results_with_urls": len(urls),
            "urls": urls,
            "titles": [r.title for r in search.results],
            "error_kind": search.error_kind,
            "passed": search.status == "ok" and bool(urls),
        }
    )
    if urls:
        extract = await client.call("tavily_extract", {"urls": urls[:1]})
        results.append(
            {
                "check": "T-MCP-03 tavily_extract call",
                "status": extract.status,
                "latency_ms": extract.latency_ms,
                "result_count": len(extract.results),
                "content_chars": [len(r.content) for r in extract.results],
                "error_kind": extract.error_kind,
                "passed": extract.status == "ok" and any(r.content for r in extract.results),
            }
        )
    for label, update in (
        (
            "T-MCP-04 (M4 part) invalid key: discovery succeeds, then a 401 inside a "
            "successful tool result",
            {"tavily_api_key": SecretStr(INVALID_TAVILY_KEY)},
        ),
        (
            "T-MCP-04 (M4 part) unreachable host: discovery fails",
            {"tavily_mcp_url": UNREACHABLE_MCP_URL},
        ),
    ):
        broken = TavilyMCP(settings.model_copy(update=update))
        outcome = await broken.call("tavily_search", {"query": MCP_PROBE_QUERY})
        status = broken.status()
        calls_before = broken.call_count
        repeat = await broken.call("tavily_search", {"query": MCP_PROBE_QUERY})
        record: dict[str, Any] = {
            "check": label,
            "status": outcome.status,
            "error_kind": outcome.error_kind,
            "detail": outcome.detail,
            "latency_ms": outcome.latency_ms,
            "discovery_count": broken.discovery_count,
            "health_state": status["state"],
            "repeat_status": repeat.status,
            "repeat_reached_server": broken.call_count > calls_before,
        }
        if "invalid key" in label:
            record["passed"] = (
                broken.discovery_count == 1
                and outcome.status == "error"
                and outcome.error_kind == "auth"
                and status["state"] == "unavailable"
                and repeat.status == "unavailable"
                and not record["repeat_reached_server"]
            )
        else:
            record["passed"] = outcome.status == "unavailable" and status["state"] == "unavailable"
        results.append(record)
    return results


# ------------------------------------------------------------------ graph turns


def _cost(items: list[dict[str, Any]]) -> float:
    return round(
        sum(
            float(e.get("total_cost_usd") or 0.0)
            for e in items
            if e.get("kind") == "trace" and e.get("type") == "llm_call"
        ),
        6,
    )


async def run_one(
    graph: Any, deps: GraphDeps, query: str, session: str, budget: float | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]], float | None, float]:
    """Run one turn. With `budget`, the turn is stopped as soon as its routed calls have
    cost more than that, so at most the call in flight passes the cap."""
    items: list[dict[str, Any]] = []
    state: dict[str, Any] = {}
    started = time.monotonic()
    first_token: float | None = None
    cost = 0.0
    stream = stream_turn(graph, deps, query, session)
    try:
        async for item in stream:
            if item.get("kind") == "result":
                state = dict(item["state"])
                continue
            if item.get("kind") == "token" and first_token is None and item.get("text"):
                first_token = time.monotonic() - started
            items.append(item)
            if item.get("type") == "llm_call":
                cost += float(item.get("total_cost_usd") or 0.0)
                if budget is not None and cost > budget:
                    items.append({"kind": "stopped_at_cap", "cost_usd": round(cost, 6)})
                    break
    finally:
        await stream.aclose()
    return state, items, first_token, time.monotonic() - started


def _turn_record(
    turn_id: str,
    query: str,
    state: dict[str, Any],
    items: list[dict[str, Any]],
    first_token: float | None,
    seconds: float,
) -> dict[str, Any]:
    trace = [i for i in items if i.get("kind") == "trace"]
    answer = str(state.get("final_answer") or "")
    # Only providers that answered count (review finding R12), not attempted routes.
    providers = sorted(
        {
            a["provider"]
            for e in trace
            if e["type"] == "llm_call"
            for a in e.get("attempts") or []
            if a.get("outcome") == "success"
        }
    )
    tools_by_agent: dict[str, list[str]] = {}
    for result in state.get("agent_results") or []:
        merged = tools_by_agent.setdefault(result["agent"], [])
        merged.extend(t for t in result["tools_used"] if t not in merged)
    finished_tools: dict[str, list[str]] = {}
    for e in trace:
        if (
            e["type"] in ("tool_call", "rag_retrieval", "mcp_tool_call")
            and e.get("status") in FINISHED_STATUSES
        ):
            good = finished_tools.setdefault(str(e.get("agent")), [])
            if e.get("tool") not in good:
                good.append(str(e.get("tool")))
    return {
        "id": turn_id,
        "query": query,
        "routes": [
            {k: e.get(k) for k in ("hop", "next_agent", "routing_reason", "source")}
            for e in trace
            if e["type"] == "agent_route"
        ],
        "agents": [r["agent"] for r in state.get("agent_results") or []],
        "agent_status": {r["agent"]: r["status"] for r in state.get("agent_results") or []},
        "tools_by_agent": tools_by_agent,
        "finished_tools": finished_tools,
        "llm_calls": [
            {
                "agent": e.get("agent"),
                "call_site": e.get("call_site"),
                "provider": e.get("provider"),
                "model": e.get("model"),
                "outcome": e.get("outcome"),
                "attempts": [
                    {
                        k: a.get(k)
                        for k in (
                            "provider",
                            "outcome",
                            "failure_kind",
                            "seconds",
                            "first_text_seconds",
                            "usage",
                            "cost_usd",
                        )
                    }
                    for a in e.get("attempts") or []
                ],
                "total_cost_usd": e.get("total_cost_usd"),
            }
            for e in trace
            if e["type"] == "llm_call"
        ],
        "llm_route_rules": [
            {k: e.get(k) for k in ("agent", "call_site", "provider", "rule_id", "dimension")}
            for e in trace
            if e["type"] == "llm_route"
        ],
        "tool_events": [
            {
                k: e.get(k)
                for k in (
                    "type",
                    "agent",
                    "tool",
                    "status",
                    "error_kind",
                    "arguments",
                    "query",
                    "pep_filter",
                    "retrieval_mode",
                    "lexical_status",
                    "markers",
                    "row_count",
                    "result_count",
                    "latency_ms",
                    # Requests sent and seconds waited before a 429 retry, so a live
                    # report shows whether a retry happened (M4 input, ADR 0040 P12).
                    "attempts",
                    "waited_seconds",
                )
                if k in e
            }
            for e in trace
            if e["type"] in ("tool_call", "rag_retrieval", "mcp_tool_call", "mcp_discovery")
        ],
        "citation_checks": [
            {
                k: e.get(k)
                for k in (
                    "stage",
                    "agent",
                    "status",
                    "markers",
                    "invalid_markers",
                    "discarded_invalid_markers",
                    "repaired",
                )
                if k in e
            }
            for e in trace
            if e["type"] == "citation_check"
        ],
        "citations": [
            {k: c.get(k) for k in ("marker", "source_kind", "chunk_id", "url", "title")}
            for c in state.get("citations") or []
        ],
        "agent_errors": state.get("agent_errors") or [],
        "notices": state.get("notices") or [],
        "answer_status": state.get("answer_status"),
        "answer_chars": len(answer),
        "answer": answer,
        "providers": providers,
        "companies": sorted({COMPANY[p] for p in providers if p in COMPANY}),
        "graph_error": any(i.get("kind") == "error" for i in items),
        "turn_status": next((e.get("status") for e in trace if e["type"] == "turn_end"), None),
        "first_token_seconds": round(first_token, 3) if first_token is not None else None,
        "turn_seconds": round(seconds, 3),
        "cost_usd": _cost(items),
    }


def _contains_number(text: str, number: int) -> bool:
    return (
        re.search(rf"(?<![\d,.]){number:,}(?![\d,])|(?<![\d,.]){number}(?![\d,])", text) is not None
    )


def content_key_matches(spec: dict[str, Any], answer: str) -> list[dict[str, Any]]:
    """Each content key of the spec found in the answer, with its first position."""
    lower = answer.lower()
    return [
        {"key": key, "index": lower.index(key.lower())}
        for key in spec.get("content_keys_any") or []
        if key.lower() in lower
    ]


def score(spec: dict[str, Any], record: dict[str, Any], truth: int | None) -> dict[str, bool]:
    """Score one turn against the pre-registered v3 criteria (query set v3)."""
    agents = set(record["agents"])
    tools = record["tools_by_agent"]
    successful = record.get("finished_tools", tools)
    text = str(record.get("answer") or "")
    lower = text.lower()
    corpus = [
        str(c.get("chunk_id") or "") for c in record["citations"] if c.get("source_kind") == "chunk"
    ]
    web = [c for c in record["citations"] if c.get("source_kind") == "web"]
    scope = spec.get("corpus_cite_prefixes") or []
    checks = {
        "turn_completed": record["turn_status"] == "completed" and not record["graph_error"],
        "no_agent_errors": not record["agent_errors"],
        "exact_agent_set": any(agents == set(group) for group in spec["agent_sets"]),
        "required_tools": all(
            tool in tools.get(agent, [])
            for agent, needed in spec["required_tools"].items()
            for tool in needed
        ),
        "required_tools_any": all(
            any(tool in successful.get(agent, []) for tool in needed)
            for agent, needed in spec.get("required_tools_any", {}).items()
            if agent in agents
        ),
        "corpus_citations": len(corpus) >= spec["citations"]["corpus_min"],
        "web_citations": len(web) >= spec["citations"]["web_min"],
        "cited_pep_scope": all(any(cid.startswith(p) for p in scope) for cid in corpus)
        if scope
        else True,
        "must_cite": all(
            any(cid.startswith(prefix) for cid in corpus)
            for prefix in spec.get("must_cite_prefixes", [])
        ),
        "content_keys": not spec.get("content_keys_any") or bool(content_key_matches(spec, text)),
        "answer_must_not_contain": not any(
            phrase.lower() in lower for phrase in spec["answer_must_not_contain"]
        ),
    }
    if spec.get("required_notice"):
        wanted = str(spec["required_notice"]).lower()
        checks["required_notice"] = any(wanted in str(n).lower() for n in record["notices"])
    if any(group for group in spec["agent_sets"]):
        checks["two_companies"] = len(record["companies"]) >= 2
    if truth is not None:
        checks["truth_in_answer"] = _contains_number(text, truth)
    return checks


def _truth(spec: dict[str, Any], db_path: Path) -> int | None:
    if not spec.get("truth_sql"):
        return None
    return int(run_query(db_path, spec["truth_sql"]).rows[0][0])


async def degraded_turn(settings: Settings, budget: float | None = None) -> dict[str, Any]:
    broken = settings.model_copy(update={"tavily_api_key": SecretStr(INVALID_TAVILY_KEY)})
    deps = GraphDeps.from_settings(broken)
    state, items, first, seconds = await run_one(
        build_graph(deps), deps, DEGRADED_QUERY, "m4-live-degraded", budget
    )
    record = _turn_record("degraded-web", DEGRADED_QUERY, state, items, first, seconds)
    answer = str(state.get("final_answer") or "")
    health = dependency_status(deps)["components"]["tavily_mcp"]
    mcp = [e for e in record["tool_events"] if e["type"] == "mcp_tool_call"]
    record["health_tavily"] = {k: health.get(k) for k in ("status", "state", "error_kind")}
    record["checks"] = {
        "turn_completed": record["turn_status"] == "completed" and not record["graph_error"],
        "web_call_failed": bool(mcp) and all(e["status"] != "ok" for e in mcp),
        "answer_present": bool(answer.strip()),
        "notice_in_answer": "Live web search" in answer,
        "health_degraded": health["status"] == "degraded" and health["state"] == "unavailable",
    }
    record["passed"] = all(record["checks"].values())
    return record


def _embedding_tokens(deps: GraphDeps) -> int:
    return deps.tools.query_embedding_tokens


def fits(spent: float, turn_id: str, max_usd: float) -> bool:
    """True when the spend so far plus this turn's own upper estimate stays within the
    cap (ADR 0028). A turn whose running cost would pass the remaining budget is still
    stopped mid-turn by `run_one`, so at most the call in flight passes the cap."""
    return spent + TURN_ESTIMATE_USD[turn_id] <= max_usd + 1e-9


def suite_checks(turns: list[dict[str, Any]], skipped: list[str]) -> dict[str, bool]:
    knowledge = [t for t in turns if t["id"] != "greeting"]
    companies = sorted({c for t in turns for c in t["companies"]})
    tavily_agents = {
        e["agent"]
        for t in turns
        for e in t["tool_events"]
        if e["type"] == "mcp_tool_call"
        and e.get("tool") == "tavily_search"
        and e.get("status") == "ok"
    }
    first_routes = {t["id"]: (t["routes"][0]["next_agent"] if t["routes"] else None) for t in turns}
    return {
        "all_turns_ran": not skipped,
        "all_turns_passed": all(t["passed"] for t in turns) and not skipped,
        "knowledge_turns_use_two_companies": all(len(t["companies"]) >= 2 for t in knowledge),
        "three_companies_used": companies == ["Anthropic", "Google", "OpenAI"],
        "tavily_search_by_research_and_summary": {"research", "summary"} <= tavily_agents,
        "routes_differ_across_classes": all(
            first_routes.get(turn_id) == agent for turn_id, agent in ROUTE_CLASSES.items()
        ),
    }


async def online_report(
    settings: Settings,
    queries: dict[str, Any],
    max_usd: float,
    only: Sequence[str] | None = None,
) -> dict[str, Any]:
    """The full live run, or with `only` just the named queries (no MCP checks and no
    degraded turn; ADR 0028). Suite checks are computed only for a full run."""
    redactor = Redactor(secrets_from(settings))
    install_log_redaction(redactor)
    started_at = {
        "at_utc": datetime.now(UTC).isoformat(),
        "git_commit": _git_head(),
        "worktree_dirty": _git_dirty(),
    }
    db_path = resolve(METADATA_DB_PATH)
    spent = 0.0
    skipped: list[str] = []
    selected = [q for q in queries["queries"] if not only or q["id"] in only]
    mcp: list[dict[str, Any]] = [] if only else await mcp_checks(settings)
    degraded: dict[str, Any] | None = None
    if not only:
        if fits(spent, "degraded-web", max_usd):
            degraded = await degraded_turn(settings, budget=max_usd - spent)
            spent += degraded["cost_usd"]
        else:
            skipped.append("degraded-web")
    deps = GraphDeps.from_settings(settings)
    graph = build_graph(deps)
    turns: list[dict[str, Any]] = []
    embedding_tokens = 0
    for spec in selected:
        if not fits(spent, spec["id"], max_usd):
            skipped.append(spec["id"])
            continue
        state, items, first, seconds = await run_one(
            graph, deps, spec["query"], f"m4-{spec['id']}", budget=max_usd - spent
        )
        record = _turn_record(spec["id"], spec["query"], state, items, first, seconds)
        truth = _truth(spec, db_path)
        record["truth"] = truth
        record["content_key_matches"] = content_key_matches(spec, record["answer"])
        record["checks"] = score(spec, record, truth)
        record["passed"] = all(record["checks"].values())
        used = _embedding_tokens(deps)
        record["embedding_cost_usd"] = round(embedding_cost_usd(used - embedding_tokens), 8)
        embedding_tokens = used
        spent += record["cost_usd"] + record["embedding_cost_usd"]
        record["stopped_at_cap"] = any(i.get("kind") == "stopped_at_cap" for i in items)
        if record["stopped_at_cap"]:
            record["passed"] = False
        turns.append(record)
    suite = suite_checks(turns, skipped) if not only else {}
    if only:
        passed = len(turns) == len(selected) and all(t["passed"] for t in turns)
    else:
        passed = (
            all(c.get("passed", c["status"] == "ok") for c in mcp)
            and degraded is not None
            and degraded["passed"]
            and all(suite.values())
        )
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "M4 live: T-ORCH-07, T-MCP-03 (live), T-MCP-04 (M4 part; ADR 0029)",
        "mode": "selected queries" if only else "full suite",
        "only": list(only or []),
        "started": started_at,
        "git_commit": started_at["git_commit"],
        "worktree_dirty": started_at["worktree_dirty"],
        "ended": {"git_commit": _git_head(), "worktree_dirty": _git_dirty()},
        "queries_file": QUERIES_PATH.as_posix(),
        "queries_sha256": _sha256(resolve(QUERIES_PATH)),
        "models": dict(deps.executor.models),
        "prices_verified_on": PRICES_VERIFIED_ON.isoformat(),
        "max_usd": max_usd,
        "turn_estimates_usd": TURN_ESTIMATE_USD,
        "estimated_spend_usd": round(spent, 6),
        "embedding_query_tokens": embedding_tokens,
        "tavily_calls": sum(
            1
            for t in [*turns, *([degraded] if degraded else [])]
            for e in t["tool_events"]
            if e["type"] == "mcp_tool_call"
        )
        + sum(1 for c in mcp if "call" in c["check"]),
        "mcp_checks": mcp,
        "degraded_turn": degraded,
        "turns": turns,
        "skipped_turns": skipped,
        "suite_checks": suite,
        "passed": passed,
        "limitations": [
            "Development queries written by the implementing agent; not a held-out suite.",
            "One run per query; model output varies between runs.",
            "Costs are estimates from provider-reported usage and dated prices.",
            "Tavily credits are counted in tavily_calls and are not in the USD figures.",
        ],
    }
    cleaned: dict[str, Any] = ascii_value(redactor.value(report))
    return cleaned


def _src_diff(old: str, new: str) -> tuple[list[str], str]:
    """Files under `src/` that differ between two commits, and the `--stat` text."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ASSIGNMENT_ROOT, capture_output=True, text=True, check=True
        ).stdout

    names = [
        line for line in git("diff", "--name-only", old, new, "--", "src").splitlines() if line
    ]
    return names, git("diff", "--stat", old, new, "--", "src").strip()


ALLOWED_SRC_CHANGES: Final = frozenset({"assignment2/src/graph/live_check.py"})


def combine_reports(paths: Sequence[Path]) -> dict[str, Any]:
    """One verdict over several live reports (ADR 0028).

    Each query must come from exactly one report (ADR 0029); the MCP checks and the
    degraded turn come from the full-suite report. The suite checks are recomputed
    over the union, and production code (`src/` apart from this tool) must be the same
    at every report's commit.
    """
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    full = [r for r in reports if r.get("mode", "full suite") == "full suite"]
    if len(full) != 1:
        raise SystemExit("Combine exactly one full-suite report with selected-query reports.")
    base = full[0]
    turns: dict[str, dict[str, Any]] = {}
    origin: dict[str, str] = {}
    for path, report in zip(paths, reports, strict=True):
        for turn in report["turns"]:
            if turn["id"] in turns:
                raise SystemExit(
                    f"Query {turn['id']} ran in more than one report "
                    f"({origin[turn['id']]} and {path.as_posix()}); combine disjoint runs."
                )
            turns[turn["id"]] = turn
            origin[turn["id"]] = path.as_posix()
    ids = [q["id"] for q in load_queries(resolve(QUERIES_PATH))["queries"]]
    ordered = [turns[i] for i in ids if i in turns]
    missing = [i for i in ids if i not in turns]
    suite = suite_checks(ordered, missing)
    diffs = []
    for report in reports:
        if report["git_commit"] == base["git_commit"]:
            continue
        names, stat = _src_diff(base["git_commit"], report["git_commit"])
        diffs.append(
            {
                "from": base["git_commit"],
                "to": report["git_commit"],
                "changed_src_files": names,
                "stat": stat,
                "only_the_live_check_tool_changed": set(names) <= ALLOWED_SRC_CHANGES,
            }
        )
    same_queries = len({r["queries_sha256"] for r in reports}) == 1
    passed = (
        all(c.get("passed", c["status"] == "ok") for c in base["mcp_checks"])
        and bool(base["degraded_turn"])
        and base["degraded_turn"]["passed"]
        and all(suite.values())
        and all(d["only_the_live_check_tool_changed"] for d in diffs)
        and same_queries
    )
    combined = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "M4 live verdict over several runs: T-ORCH-07, T-MCP-03 (live), "
        "T-MCP-04 (M4 part)",
        "combined_at": {"git_commit": _git_head(), "worktree_dirty": _git_dirty()},
        "reports": [
            {
                "path": path.as_posix(),
                "sha256": _sha256(path),
                "git_commit": r["git_commit"],
                "mode": r.get("mode", "full suite"),
                "passed": r["passed"],
                "estimated_spend_usd": r["estimated_spend_usd"],
            }
            for path, r in zip(paths, reports, strict=True)
        ],
        "queries_file": base["queries_file"],
        "same_query_set": same_queries,
        "query_results": [
            {
                "id": t["id"],
                "passed": t["passed"],
                "from": origin[t["id"]],
                "failed_checks": [k for k, v in t["checks"].items() if not v],
            }
            for t in ordered
        ],
        "missing_queries": missing,
        "mcp_checks_from": paths[reports.index(base)].as_posix(),
        "mcp_checks_passed": all(c.get("passed", c["status"] == "ok") for c in base["mcp_checks"]),
        "degraded_turn_passed": bool(base["degraded_turn"]) and base["degraded_turn"]["passed"],
        "suite_checks_over_union": suite,
        "production_code_diffs": diffs,
        "total_estimated_spend_usd": round(sum(r["estimated_spend_usd"] for r in reports), 6),
        "first_token_seconds": {t["id"]: t["first_token_seconds"] for t in ordered},
        "passed": passed,
    }
    cleaned: dict[str, Any] = ascii_value(combined)
    return cleaned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Validate and estimate; no calls.")
    mode.add_argument("--online", action="store_true", help="Run the bounded live checks.")
    mode.add_argument("--normalize", help="Write an ASCII copy of an existing raw report.")
    mode.add_argument("--combine", nargs="+", help="Combine live reports into one verdict.")
    parser.add_argument(
        "--only", action="append", help="With --online: run only this query ID (repeatable)."
    )
    parser.add_argument("--env-file", help="The .env file with the provider and Tavily keys.")
    parser.add_argument("--max-usd", type=float, default=HARD_LIMIT_USD)
    parser.add_argument("--report", help="A fresh evidence path (never overwritten).")
    args = parser.parse_args(argv)
    queries = load_queries(resolve(QUERIES_PATH))
    if args.plan:
        print(json.dumps(plan(queries), indent=2))
        return 0
    if args.normalize:
        if not args.report or Path(args.report).exists():
            raise SystemExit("--normalize needs a fresh --report path.")
        normalized = normalize_report(Path(args.normalize))
        Path(args.report).write_text(
            json.dumps(normalized, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return 0
    if args.combine:
        if not args.report or Path(args.report).exists():
            raise SystemExit("--combine needs a fresh --report path.")
        verdict = combine_reports([Path(p) for p in args.combine])
        Path(args.report).write_text(
            json.dumps(verdict, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(json.dumps({"passed": verdict["passed"]}))
        return 0 if verdict["passed"] else 1
    if args.only:
        known = {q["id"] for q in queries["queries"]}
        unknown = sorted(set(args.only) - known)
        if unknown:
            raise SystemExit(f"Unknown query IDs: {', '.join(unknown)}.")
    if not args.env_file or not args.report:
        raise SystemExit("--online needs --env-file and --report.")
    if not 0 < args.max_usd <= HARD_LIMIT_USD:
        raise SystemExit(f"--max-usd must be above 0 and at most {HARD_LIMIT_USD}.")
    report_path = Path(args.report)
    if report_path.exists():
        raise SystemExit("The report path already exists; choose a fresh path.")
    settings = Settings(_env_file=Path(args.env_file))  # type: ignore[call-arg]
    missing = [name for name, ok in settings.credential_status().items() if not ok]
    if missing:
        raise SystemExit(f"Missing credentials: {', '.join(missing)}.")
    report = asyncio.run(online_report(settings, queries, args.max_usd, args.only))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "spend_usd": report["estimated_spend_usd"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
