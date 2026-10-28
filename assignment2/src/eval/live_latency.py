"""Latency, time to first token, and cost per query on the deployed URL (M9b).

    uv run --frozen python -m src.eval.live_latency --plan \
        --questions evaluation/m9/ragas_questions_v2.json --freeze-record <freeze record>
    uv run --frozen python -m src.eval.live_latency --online --url <deployed URL> \
        --questions evaluation/m9/ragas_questions_v2.json --freeze-record <freeze record> \
        --max-usd <hard cap> --report <fresh evidence path>
    uv run --frozen python -m src.eval.live_latency --from-records <live report>... \
        --report <fresh evidence path>

`--plan` makes no request: it checks the set against its freeze record and prints the
planned turns and a cost estimate.

`--online` sends every question of the frozen set, one at a time, each in a new
session, to `POST /api/chat` on the deployed service, exactly as the page does. It
reads `/health` first, so a sleeping instance wakes there and the turns measure warm
latency; it reads `/health` again at the end and reports whether the instance was
replaced. Each turn records:

- client times on this machine's clock: response headers (TTFB), the first answer
  token (client TTFT), and the `done` frame (client total);
- server times from the turn's own trace frames: the server total (`done`
  `elapsed_ms`), retrieval (the retriever's `timings_ms.total` of every
  `search_corpus` call), LLM (the `seconds` of every model attempt), web (`latency_ms`
  of every Tavily call), other tools (`latency_ms` of every other tool call), and the
  rest (orchestration, prompt building, state load and save); and the server TTFT,
  the trace time at which the answering attempt of the final-answer call started plus
  that attempt's time to its first text;
- cost from the trace: every attempt's priced usage (`src/llm/pricing.py` on the
  server), by role, provider, and model, with tokens; Tavily calls are counted.

Spending: before each turn, the spend so far plus a turn estimate (the larger of
`TURN_ESTIMATE_USD` and the costliest turn so far) must fit under `--max-usd` minus
`SAFETY_MARGIN_USD`; a running turn is closed as soon as its own priced calls pass
what is left of the cap. `--max-usd` never exceeds `HARD_CEILING_USD`. An HTTP 429
(the service's usage limits) stops the run.

`--from-records` applies the same per-turn breakdown to turn records that another
live run kept (M8's `scripts/verify_live.py` reports: client times, LLM attempts,
usage, and cost, without retrieval timings), so finished live runs are reused rather
than repeated. Turns whose client intervals overlap are reported as concurrent and
kept apart from the sequential ones.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from src.api.schemas import new_session_id
from src.eval.frozen_set import load_frozen_set, sha256_of, verify_freeze

ASSIGNMENT_ROOT: Final = Path(__file__).resolve().parents[2]
SCHEMA: Final = "a2-m9b-live/1"
SUMMARY_SCHEMA: Final = "a2-m9b-live-records/1"
HARD_CEILING_USD: Final = 2.00
SAFETY_MARGIN_USD: Final = 0.25
# The costliest routed turn of the M9a run on the same set was USD 0.048
# (evaluation/m9/ragas_run_20261028T060521Z_samples.json); the estimate keeps headroom.
TURN_ESTIMATE_USD: Final = 0.08
# Routed mean cost per question in that run, for the plan only.
PLAN_MEAN_TURN_USD: Final = 0.021
TURN_TIMEOUT_SECONDS: Final = 330.0
HEALTH_TIMEOUT_SECONDS: Final = 120.0
# Query embeddings: text-embedding-3-small at USD 0.02 per million tokens
# (src/rag/parameters.py); tokens are estimated as characters / 4.
EMBEDDING_USD_PER_TOKEN: Final = 0.02 / 1_000_000
LATENCY_FIELDS: Final = (
    "client_ttfb_s",
    "client_ttft_s",
    "client_total_s",
    "server_total_ms",
    "server_ttft_ms",
    "retrieval_ms",
    "llm_ms",
    "web_ms",
    "tool_ms",
    "other_ms",
)


# ------------------------------------------------------------------ statistics


def percentile(ordered: Sequence[float], q: float) -> float:
    """Linear interpolation between closest ranks (numpy's default)."""
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q / 100
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def stats(values: Iterable[float | None], digits: int = 3) -> dict[str, Any]:
    ordered = sorted(float(v) for v in values if v is not None)
    if not ordered:
        return {"n": 0}
    return {
        "n": len(ordered),
        "mean": round(sum(ordered) / len(ordered), digits),
        "p50": round(percentile(ordered, 50), digits),
        "p90": round(percentile(ordered, 90), digits),
        "min": round(ordered[0], digits),
        "max": round(ordered[-1], digits),
    }


# ------------------------------------------------------------------ per-turn breakdown


def _ms(value: Any) -> float:
    return float(value or 0.0)


def _attempts(
    calls: Sequence[Mapping[str, Any]],
) -> list[tuple[Mapping[str, Any], dict[str, Any]]]:
    return [(call, dict(a)) for call in calls for a in call.get("attempts") or []]


def server_ttft_ms(trace: Sequence[Mapping[str, Any]]) -> float | None:
    """When the final-answer model first produced text, on the server's trace clock.

    The final-answer call emits an `llm_route` event as each attempt starts (with its
    attempt number) and one `llm_call` event when it completes, listing every
    attempt with `first_text_seconds`. The first attempt that produced text started
    at its route event; the answer text began `first_text_seconds` later. Text the
    server holds back to check citation markers reaches the client a little later,
    which the client TTFT includes."""
    starts = {
        int(e.get("attempt") or 0): _ms(e.get("elapsed_ms"))
        for e in trace
        if e.get("type") == "llm_route" and e.get("node") == "finalize"
    }
    for call in trace:
        if call.get("type") != "llm_call" or call.get("node") != "finalize":
            continue
        for attempt in call.get("attempts") or []:
            first = attempt.get("first_text_seconds")
            number = int(attempt.get("attempt") or 0)
            if first is not None and number in starts:
                return round(starts[number] + float(first) * 1000, 1)
    return None


def breakdown(trace: Sequence[Mapping[str, Any]], done: Mapping[str, Any] | None) -> dict[str, Any]:
    """Server-side timing, cost, tokens, and routing of one turn from its trace."""
    calls = [e for e in trace if e.get("type") == "llm_call"]
    retrievals = [e for e in trace if e.get("type") == "rag_retrieval"]
    web = [e for e in trace if e.get("type") == "mcp_tool_call"]
    tools = [e for e in trace if e.get("type") == "tool_call"]
    timed = [e for e in retrievals if isinstance(e.get("timings_ms"), Mapping)]
    llm_ms = sum(float(a.get("seconds") or 0.0) for _, a in _attempts(calls)) * 1000
    retrieval_ms = sum(_ms(e["timings_ms"].get("total")) for e in timed)
    web_ms = sum(_ms(e.get("latency_ms")) for e in web)
    tool_ms = sum(_ms(e.get("latency_ms")) for e in tools)
    total = done.get("elapsed_ms") if done else None
    row: dict[str, Any] = {
        "server_total_ms": None if total is None else float(total),
        "server_ttft_ms": server_ttft_ms(trace),
        "retrieval_ms": round(retrieval_ms, 1) if retrievals else 0.0,
        "retrieval_calls": len(retrievals),
        "retrieval_untimed": len(retrievals) - len(timed),
        "llm_ms": round(llm_ms, 1),
        "web_ms": round(web_ms, 1),
        "tool_ms": round(tool_ms, 1),
        "other_ms": None,
    }
    if total is not None:
        row["other_ms"] = round(float(total) - llm_ms - retrieval_ms - web_ms - tool_ms, 1)
    row.update(call_costs(calls))
    row["tavily_calls"] = dict(Counter(str(e.get("tool")) for e in web))
    row["retrieval_parts_ms"] = {
        part: round(sum(_ms(e["timings_ms"].get(part)) for e in timed), 2)
        for part in sorted({k for e in timed for k in e["timings_ms"] if k != "total"})
    }
    row["route_rules"] = [
        str(e.get("matched_rule_id") or e.get("rule_id"))
        for e in trace
        if e.get("type") == "llm_route"
    ]
    return row


def call_costs(calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Cost and tokens by role (the calling agent) and by provider and model."""
    by_role: dict[str, dict[str, float]] = defaultdict(lambda: {"calls": 0, "usd": 0.0, "s": 0.0})
    by_model: dict[str, dict[str, float]] = defaultdict(
        lambda: {"attempts": 0, "usd": 0.0, "input": 0, "cached": 0, "output": 0, "reasoning": 0}
    )
    answered: Counter[str] = Counter()
    for call in calls:
        role = str(call.get("agent") or call.get("call_site"))
        by_role[role]["calls"] += 1
        by_role[role]["usd"] += float(call.get("total_cost_usd") or 0.0)
        for attempt in call.get("attempts") or []:
            by_role[role]["s"] += float(attempt.get("seconds") or 0.0)
            key = f"{attempt.get('provider')}/{attempt.get('model')}"
            usage = attempt.get("usage") or {}
            entry = by_model[key]
            entry["attempts"] += 1
            entry["usd"] += float(attempt.get("cost_usd") or 0.0)
            entry["input"] += int(usage.get("input_tokens") or 0)
            entry["cached"] += int(usage.get("cache_read_tokens") or 0)
            entry["output"] += int(usage.get("output_tokens") or 0)
            entry["reasoning"] += int(usage.get("reasoning_tokens") or 0)
            if attempt.get("outcome") == "success":
                answered[str(attempt.get("provider"))] += 1
    return {
        "cost_usd": round(sum(r["usd"] for r in by_role.values()), 6),
        "cost_by_role": {
            k: {"calls": int(v["calls"]), "usd": round(v["usd"], 6), "seconds": round(v["s"], 3)}
            for k, v in sorted(by_role.items())
        },
        "usage_by_model": {
            k: {**{n: int(x) for n, x in v.items() if n != "usd"}, "usd": round(v["usd"], 6)}
            for k, v in sorted(by_model.items())
        },
        "answered_by_provider": dict(sorted(answered.items())),
    }


def embedding_estimate(trace: Sequence[Mapping[str, Any]]) -> float:
    queries = [str(e.get("query") or "") for e in trace if e.get("type") == "rag_retrieval"]
    return round(sum(len(q) / 4 for q in queries) * EMBEDDING_USD_PER_TOKEN, 8)


# ------------------------------------------------------------------ live capture


def _health_view(payload: Mapping[str, Any]) -> dict[str, Any]:
    components = payload.get("components") or {}
    limits = components.get("usage_limits") or {}
    return {
        "status": payload.get("status"),
        "started_at": payload.get("started_at"),
        "identity": payload.get("identity"),
        "usage_limits": {
            k: limits.get(k)
            for k in ("state", "turns_per_hour_per_client", "daily_spend_limit_usd", "spent_today")
            if k in limits
        },
    }


async def read_health(
    client: httpx.AsyncClient, url: str, clock: Callable[[], float] = time.monotonic
) -> dict[str, Any]:
    started = clock()
    try:
        response = await client.get(f"{url}/health", timeout=HEALTH_TIMEOUT_SECONDS)
    except httpx.HTTPError as error:
        return {"http_status": None, "error": type(error).__name__}
    seconds = round(clock() - started, 3)
    try:
        body = response.json()
    except ValueError:
        body = {}
    return {"http_status": response.status_code, "seconds": seconds, **_health_view(body)}


async def capture_turn(
    client: httpx.AsyncClient,
    url: str,
    query: str,
    *,
    cost_limit: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Send one chat turn in a new session and time every frame on the client."""
    session = new_session_id()
    record: dict[str, Any] = {
        "session_id_suffix": session[-6:],
        "started_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "http_status": None,
        "transport_error": None,
        "client_ttfb_s": None,
        "client_ttft_s": None,
        "client_total_s": None,
        "token_frames": 0,
        "token_resets": 0,
        "citation_frames": 0,
        "keepalives": 0,
        "error_frames": [],
        "done": None,
        "stopped_at_cap": False,
    }
    trace: list[dict[str, Any]] = []
    answer: list[str] = []
    turn_cost = 0.0
    started = clock()

    def handle(event: str, data: dict[str, Any], at: float) -> bool:
        """Record one frame; True stops reading."""
        nonlocal turn_cost
        if event == "token":
            record["token_frames"] += 1
            if data.get("reset"):
                record["token_resets"] += 1
                answer.clear()
            elif data.get("text"):
                answer.append(str(data["text"]))
                if record["client_ttft_s"] is None:
                    record["client_ttft_s"] = round(at, 3)
        elif event == "trace":
            trace.append(data)
            if data.get("type") == "llm_call":
                turn_cost += float(data.get("total_cost_usd") or 0.0)
                if cost_limit is not None and turn_cost > cost_limit:
                    record["stopped_at_cap"] = True
                    return True
        elif event == "citation":
            record["citation_frames"] += 1
        elif event == "error":
            record["error_frames"].append(str(data.get("code")))
        elif event == "done":
            record["client_total_s"] = round(at, 3)
            record["done"] = data
            return True
        return False

    try:
        async with client.stream(
            "POST",
            f"{url}/api/chat",
            json={"query": query, "session_id": session},
            headers={"Accept": "text/event-stream"},
            timeout=httpx.Timeout(TURN_TIMEOUT_SECONDS, connect=30.0),
        ) as response:
            record["http_status"] = response.status_code
            record["client_ttfb_s"] = round(clock() - started, 3)
            if response.status_code != 200:
                record["body"] = (await response.aread()).decode("utf-8", "replace")[:500]
                record["retry_after"] = response.headers.get("retry-after")
            else:
                event, data_lines = "message", list[str]()
                async for line in response.aiter_lines():
                    if line == "":
                        stop = False
                        if data_lines:
                            payload = json.loads("\n".join(data_lines))
                            stop = handle(event, payload, clock() - started)
                        event, data_lines = "message", []
                        if stop:
                            break
                        continue
                    if line.startswith(":"):
                        record["keepalives"] += 1
                        continue
                    name, _, value = line.partition(":")
                    value = value[1:] if value.startswith(" ") else value
                    if name == "event":
                        event = value
                    elif name == "data":
                        data_lines.append(value)
    except httpx.HTTPError as error:
        record["transport_error"] = type(error).__name__
    done = record["done"]
    record["status"] = (done or {}).get("status")
    record["answer_status"] = (done or {}).get("answer_status")
    record["answer"] = "".join(answer)
    record.update(breakdown(trace, done))
    record["embedding_usd_estimate"] = embedding_estimate(trace)
    record["agents"] = sorted(
        {str(e.get("node")) for e in trace if e.get("type") == "node_start"}
        - {"supervisor", "finalize"}
    )
    record["trace"] = trace
    return record


async def run_live(
    url: str,
    questions: Sequence[Mapping[str, Any]],
    *,
    max_usd: float,
    client: httpx.AsyncClient | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Every question once, in order, each in a new session, under the cap."""
    if not 0 < max_usd <= HARD_CEILING_USD:
        raise ValueError(f"--max-usd must be in (0, {HARD_CEILING_USD}]")
    url = url.rstrip("/")
    owned = client is None
    client = client or httpx.AsyncClient(follow_redirects=False)
    turns: list[dict[str, Any]] = []
    skipped: list[str] = []
    stop: str | None = None
    spent = 0.0
    try:
        health_before = await read_health(client, url, clock)
        if health_before.get("http_status") != 200:
            stop = "health_unavailable"
        for question in questions:
            if stop:
                skipped.append(str(question["id"]))
                continue
            estimate = max([TURN_ESTIMATE_USD, *(t["cost_usd"] for t in turns)])
            if spent + estimate > max_usd - SAFETY_MARGIN_USD:
                stop = "cap"
                skipped.append(str(question["id"]))
                continue
            turn = await capture_turn(
                client, url, str(question["question"]), cost_limit=max_usd - spent, clock=clock
            )
            turn = {"id": question["id"], "question_type": question.get("question_type"), **turn}
            turns.append(turn)
            spent += float(turn["cost_usd"])
            if turn["http_status"] == 429:
                stop = "rate_limited"
            elif turn["stopped_at_cap"]:
                stop = "cap"
            elif turn["http_status"] != 200 or turn["transport_error"]:
                stop = "request_failed"
        health_after = await read_health(client, url, clock)
    finally:
        if owned:
            await client.aclose()
    replaced = health_before.get("started_at") != health_after.get("started_at")
    completed = [t for t in turns if t.get("status") == "completed"]
    return {
        "health_before": health_before,
        "health_after": health_after,
        "instance_replaced": replaced,
        "stop": stop,
        "skipped": skipped,
        "spend": {
            "server_usd": round(spent, 6),
            "embedding_usd_estimate": round(sum(t["embedding_usd_estimate"] for t in turns), 8),
            "max_usd": max_usd,
            "margin_usd": SAFETY_MARGIN_USD,
            "within_cap": spent <= max_usd,
            "tavily_calls": sum(sum(t["tavily_calls"].values()) for t in turns),
        },
        "turns": turns,
        "passed": stop is None and len(completed) == len(questions) and spent <= max_usd,
    }


# ------------------------------------------------------------------ summaries


def concurrent_keys(turns: Sequence[Mapping[str, Any]]) -> set[str]:
    """Turns whose client intervals [start, start + total] overlap another turn's."""
    spans = []
    for turn in turns:
        start = datetime.fromisoformat(str(turn["started_at"])).timestamp()
        spans.append((str(turn["key"]), start, start + float(turn.get("client_total_s") or 0.0)))
    found: set[str] = set()
    for i, (key, start, end) in enumerate(spans):
        for other, s2, e2 in spans[i + 1 :]:
            if start < e2 and s2 < end:
                found |= {key, other}
    return found


def from_record(turn: Mapping[str, Any]) -> dict[str, Any]:
    """A turn kept by M8's live checker, in this module's per-turn shape."""
    calls = [{"type": "llm_call", **c} for c in turn.get("llm_calls") or []]
    routes = [{"type": "llm_route", **r} for r in turn.get("llm_routes") or []]
    tools = [dict(e) for e in turn.get("tool_events") or []]
    row = {
        "key": turn.get("key"),
        "started_at": turn.get("started_at"),
        "status": turn.get("done_status"),
        "answer_status": turn.get("answer_status"),
        "client_ttfb_s": turn.get("ttfb_s"),
        "client_ttft_s": turn.get("first_token_s"),
        "client_total_s": turn.get("done_s"),
        **breakdown([*routes, *calls, *tools], None),
        "agents": turn.get("agents"),
        "server_cost_usd": turn.get("server_cost_usd"),
    }
    # The kept records have no retrieval, tool, or server timings, so those stay
    # unknown rather than zero; the LLM time comes from the kept attempts.
    for name in ("server_total_ms", "server_ttft_ms", "retrieval_ms", "web_ms", "tool_ms"):
        row[name] = None
    return row


def summarize(turns: Sequence[Mapping[str, Any]], group: str = "question_type") -> dict[str, Any]:
    """Latency statistics, cost per query, cost by role, tokens, and routing."""
    counted = [t for t in turns if t.get("status") == "completed"]
    role_usd: dict[str, float] = defaultdict(float)
    role_seconds: dict[str, list[float]] = defaultdict(list)
    models: dict[str, Counter[str]] = defaultdict(Counter)
    model_usd: dict[str, float] = defaultdict(float)
    rules: Counter[str] = Counter()
    answered: Counter[str] = Counter()
    for turn in counted:
        for role, entry in turn["cost_by_role"].items():
            role_usd[role] += entry["usd"]
            role_seconds[role].append(entry["seconds"])
        for model, entry in turn["usage_by_model"].items():
            models[model].update({k: v for k, v in entry.items() if k != "usd"})
            model_usd[model] += entry["usd"]
        rules.update(turn["route_rules"])
        answered.update(turn["answered_by_provider"])
    n = len(counted)
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for turn in counted:
        groups[str(turn.get(group))].append(turn)
    return {
        "turns": len(turns),
        "completed": n,
        "latency": {name: stats(t.get(name) for t in counted) for name in LATENCY_FIELDS},
        "by_group": {
            name: {
                "n": len(items),
                "client_ttft_s_p50": stats(t.get("client_ttft_s") for t in items).get("p50"),
                "client_total_s_p50": stats(t.get("client_total_s") for t in items).get("p50"),
                "retrieval_ms_p50": stats(t.get("retrieval_ms") for t in items).get("p50"),
                "llm_ms_p50": stats(t.get("llm_ms") for t in items).get("p50"),
                "cost_usd_mean": stats((t["cost_usd"] for t in items), 6).get("mean"),
            }
            for name, items in sorted(groups.items())
        },
        "cost_per_query_usd": stats((t["cost_usd"] for t in counted), 6),
        "cost_by_role_per_query_usd": {
            role: round(usd / n, 6) for role, usd in sorted(role_usd.items())
        }
        if n
        else {},
        "seconds_by_role": {role: stats(v) for role, v in sorted(role_seconds.items())},
        "usage_by_model": {
            model: {**dict(models[model]), "usd": round(model_usd[model], 6)}
            for model in sorted(models)
        },
        "route_rules": dict(sorted(rules.items())),
        "answered_by_provider": dict(sorted(answered.items())),
    }


def from_heldout(case: Mapping[str, Any], record: Mapping[str, Any]) -> dict[str, Any]:
    """A turn of a held-out suite run (`src/eval/heldout.py` live reports), which keeps
    every trace event, so the server-side breakdown is complete."""
    done = record.get("done")
    return {
        "key": f"{case.get('id')}#{record.get('turn')}",
        "category": case.get("category"),
        "status": (done or {}).get("status"),
        "answer_status": (done or {}).get("answer_status"),
        "client_ttfb_s": None,
        "client_ttft_s": record.get("first_token_s"),
        "client_total_s": record.get("done_s"),
        **breakdown(record.get("trace_events") or [], done),
        "agents": record.get("agents"),
    }


def records_summary(paths: Sequence[Path]) -> dict[str, Any]:
    """Reuse finished live runs: the breakdown of every kept turn, in four groups.

    - `heldout`: turns of a held-out suite report (it has `cases`);
    - `cold`: turns of a live-check report whose groups include `cold` (the first
      request to a new instance);
    - `concurrent`: turns whose client intervals overlap another turn's;
    - `sequential`: every other kept turn."""
    sources = []
    groups: dict[str, list[dict[str, Any]]] = {
        "sequential": [],
        "concurrent": [],
        "cold": [],
        "heldout": [],
    }
    for path in paths:
        report = json.loads(path.read_text(encoding="utf-8"))
        run = report.get("run") or {}
        overlap: set[str] = set()
        if "cases" in report:
            turns = [from_heldout(c, r) for c in report["cases"] for r in c.get("records") or []]
            for turn in turns:
                turn["group"] = "heldout"
            info = {
                "url": report.get("target_url"),
                "started_at": report.get("started_at_utc"),
                "finished_at": report.get("captured_at_utc"),
                "groups": [report.get("suite_id")],
                "server_usd": (report.get("spend_usd") or {}).get("turns"),
            }
        else:
            turns = [from_record(t) for t in report.get("turns") or []]
            cold = "cold" in (run.get("groups") or [])
            overlap = set() if cold else concurrent_keys(turns)
            for turn in turns:
                turn["group"] = (
                    "cold" if cold else "concurrent" if turn["key"] in overlap else "sequential"
                )
            info = {
                "url": run.get("url"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
                "groups": run.get("groups"),
                "server_usd": (report.get("spend") or {}).get("server_usd"),
            }
            if cold:
                info["cold_samples"] = (report.get("extra") or {}).get("cold_samples")
        for turn in turns:
            groups[turn["group"]].append(turn)
        sources.append(
            {
                "path": path.name,
                "sha256": sha256_of(path),
                **info,
                "turns": len(turns),
                "concurrent_turns": sorted(overlap),
            }
        )
    return {
        "schema": SUMMARY_SCHEMA,
        "sources": sources,
        **{
            name: summarize(turns, group="category" if name == "heldout" else "key")
            for name, turns in groups.items()
        },
        "turns": [turn for turns in groups.values() for turn in turns],
    }


# ------------------------------------------------------------------ CLI


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=ASSIGNMENT_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def provenance() -> dict[str, Any]:
    status = _git("status", "--porcelain", "--", ".")
    return {
        "at_utc": datetime.now(UTC).isoformat(),
        "git_commit": _git("rev-parse", "HEAD") or "unknown",
        "worktree_dirty": None if status is None else bool(status),
    }


def _relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(ASSIGNMENT_ROOT).as_posix()
    except ValueError:
        return str(path)


def _questions(args: argparse.Namespace) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    path = Path(args.questions)
    digest = verify_freeze(path, Path(args.freeze_record))
    questions = list(load_frozen_set(path)["questions"])
    return questions, {
        "path": _relative(path),
        "sha256": digest,
        "freeze_record": _relative(Path(args.freeze_record)),
        "count": len(questions),
    }


def _write(path: Path, value: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=True) + "\n", encoding="ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--online", action="store_true")
    mode.add_argument("--from-records", nargs="+", type=Path)
    parser.add_argument("--questions")
    parser.add_argument("--freeze-record")
    parser.add_argument("--url")
    parser.add_argument("--max-usd", type=float)
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--source-ref", help="Where the --from-records files were read from (branch and commit)."
    )
    args = parser.parse_args(argv)

    if args.from_records:
        if args.report is None or args.report.exists():
            parser.error("--from-records needs a fresh --report path")
        summary = records_summary(args.from_records)
        captured = {**provenance(), "source_ref": args.source_ref}
        _write(args.report, {**summary, "captured": captured})
        print(json.dumps({"sources": summary["sources"]}, indent=2))
        return 0

    if not (args.questions and args.freeze_record):
        parser.error("--questions and --freeze-record are required")
    questions, set_info = _questions(args)
    if args.plan:
        print(
            json.dumps(
                {
                    "questions": set_info,
                    "turns": len(questions),
                    "estimate_usd": round(len(questions) * PLAN_MEAN_TURN_USD, 2),
                    "turn_estimate_usd": TURN_ESTIMATE_USD,
                    "hard_ceiling_usd": HARD_CEILING_USD,
                    "margin_usd": SAFETY_MARGIN_USD,
                },
                indent=2,
            )
        )
        return 0

    if not args.url or not args.url.startswith("https://"):
        parser.error("--online needs the deployed https:// --url")
    if args.max_usd is None or not 0 < args.max_usd <= HARD_CEILING_USD:
        parser.error(f"--max-usd must be in (0, {HARD_CEILING_USD}]")
    if args.report is None or args.report.exists():
        parser.error("--online needs a fresh --report path")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.touch()  # fail before any request if the path is not writable
    started = provenance()
    result = asyncio.run(run_live(args.url, questions, max_usd=args.max_usd))
    report = {
        "schema": SCHEMA,
        "purpose": "M9b live latency, TTFT, and cost per query on the deployed URL "
        "(T-EVAL-02, T-EVAL-03 warm part, T-EVAL-04).",
        "tool": {
            "path": _relative(Path(__file__)),
            "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        },
        "questions": set_info,
        "run": {"url": args.url, "started": started, "ended": provenance()},
        **{k: v for k, v in result.items() if k != "turns"},
        "summary": summarize(result["turns"]),
        "turns": result["turns"],
    }
    _write(args.report, report)
    print(json.dumps({k: report[k] for k in ("stop", "skipped", "spend", "passed")}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
