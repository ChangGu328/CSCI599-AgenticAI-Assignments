"""Live comparison of Gemini thinking levels on fast-tier tasks (ADR 0022).

    uv run --frozen python -m src.llm.probe --gemini-thinking --env-file <.env> --output <path>

It compares the model's default thinking level (medium for gemini-3.8-flash) with
`thinking_level="low"` on the same prompts, interleaved over two rounds, with
known-answer quality checks:

- structured routing of four requests to the expected agent;
- one SQL query whose result is checked against a small in-memory table (toy
  data, read-only authorizer, single statement);
- two streamed replies: a greeting (non-empty) and a grounded PEP 8 question
  (must state 4 spaces).

Pre-registered rule (ADR 0022): pin `low` only if every quality check passes at
`low` in every round and the median streamed time to first text at `low` is below
the default's. It records timings, token usage, cost, and pass or fail per check;
never model output text.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import statistics
import time
from typing import Any, Final, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from src.config import Settings
from src.llm.failures import classify_exception
from src.llm.pricing import estimate_cost
from src.llm.providers import GeminiThinkingLevel, build_chat_model
from src.llm.usage import TokenUsage, normalize_usage

LEVELS: Final[tuple[GeminiThinkingLevel | None, ...]] = (None, "low")
CANDIDATE: Final[GeminiThinkingLevel] = "low"
ROUNDS: Final = 2
CALL_LIMIT_SECONDS: Final = 60.0

ROUTE_SYSTEM = (
    "Route the request to one agent: research (corpus or web questions), summary "
    "(summarize a document), data (counts and filters over PEP metadata), or finish "
    "(no agent needed, for example a greeting). Give a one-sentence reason."
)
ROUTING_CASES: Final = (
    ("How many PEPs have the status Final?", "data"),
    ("Summarize PEP 8 for me.", "summary"),
    ("What does PEP 8 recommend for indentation?", "research"),
    ("Hello!", "finish"),
)
SCHEMA = "CREATE TABLE peps (number INTEGER, title TEXT, status TEXT, type TEXT, created TEXT)"
# Toy rows for the quality check only; three have the status Final.
TOY_ROWS: Final = (
    (1, "PEP Purpose and Guidelines", "Active", "Process", "2000-06-13"),
    (8, "Style Guide for Python Code", "Active", "Process", "2001-07-05"),
    (20, "The Zen of Python", "Active", "Informational", "2004-08-19"),
    (484, "Type Hints", "Final", "Standards Track", "2014-09-29"),
    (526, "Syntax for Variable Annotations", "Final", "Standards Track", "2016-08-09"),
    (572, "Assignment Expressions", "Final", "Standards Track", "2018-02-28"),
)
TOY_FINAL_COUNT: Final = 3
PEP8_CONTEXT = (
    "[S1] pep-0008#s03-c01: Use 4 spaces per indentation level. Spaces are the "
    "preferred indentation method; tabs should be used solely to remain consistent "
    "with code that is already indented with tabs."
)
STREAM_CASES: Final = (
    ("greeting", "Hello! What can you help me with?"),
    (
        "pep8_grounded",
        f"Sources:\n{PEP8_CONTEXT}\n\nQuestion: What indentation does PEP 8 recommend? "
        "Answer in one sentence and cite [S1].",
    ),
)
SYSTEM = "You are a concise assistant for questions about Python Enhancement Proposals."
FOUR_SPACES = re.compile(r"\b(4|four)\b", re.IGNORECASE)


class RouteChoice(BaseModel):
    next_agent: Literal["research", "summary", "data", "finish"]
    reason: str


class SqlQuery(BaseModel):
    sql: str


def level_name(level: GeminiThinkingLevel | None) -> str:
    return "default (medium)" if level is None else level


def toy_count(sql: str) -> int | None:
    """Run one generated statement read-only against the toy table."""
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(SCHEMA)
        connection.executemany("INSERT INTO peps VALUES (?, ?, ?, ?, ?)", TOY_ROWS)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}

        def authorizer(action: int, *_: Any) -> int:
            return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

        connection.set_authorizer(authorizer)
        row = connection.execute(sql).fetchone()
    except (sqlite3.Error, sqlite3.Warning):
        return None
    finally:
        connection.close()
    if row and isinstance(row[0], int):
        return row[0]
    return None


def _usage_fields(usage: TokenUsage, day_cost: float | None) -> dict[str, Any]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "reasoning_tokens": usage.reasoning_tokens,
        "cost_usd": day_cost,
    }


async def _structured(
    model: BaseChatModel, schema: type[BaseModel], messages: list[BaseMessage]
) -> tuple[BaseModel | None, TokenUsage, float]:
    started = time.perf_counter()
    runnable = model.with_structured_output(schema, method="json_schema", include_raw=True)
    async with asyncio.timeout(CALL_LIMIT_SECONDS):
        output = await runnable.ainvoke(messages)
    seconds = time.perf_counter() - started
    raw = output.get("raw") if isinstance(output, dict) else None
    parsed = output.get("parsed") if isinstance(output, dict) else None
    usage = normalize_usage(getattr(raw, "usage_metadata", None))
    return (parsed if isinstance(parsed, schema) else None), usage, seconds


async def _stream(
    model: BaseChatModel, messages: list[BaseMessage]
) -> tuple[str, TokenUsage, float | None, float]:
    started = time.perf_counter()
    first: float | None = None
    text_parts: list[str] = []
    total: AIMessageChunk | None = None
    async with asyncio.timeout(CALL_LIMIT_SECONDS):
        async for chunk in model.astream(messages):
            if not isinstance(chunk, AIMessageChunk):
                continue
            total = chunk if total is None else total + chunk
            text = str(chunk.text)
            if text:
                if first is None:
                    first = time.perf_counter() - started
                text_parts.append(text)
    usage = normalize_usage(total.usage_metadata if total is not None else None)
    return "".join(text_parts), usage, first, time.perf_counter() - started


async def _run_level(
    settings: Settings, level: GeminiThinkingLevel | None, round_number: int
) -> list[dict[str, Any]]:
    model = build_chat_model(settings, "google", gemini_thinking_level=level)
    model_id = settings.provider_model("google")
    records: list[dict[str, Any]] = []

    def base(task: str, case: str) -> dict[str, Any]:
        return {"round": round_number, "level": level_name(level), "task": task, "case": case}

    for request, expected in ROUTING_CASES:
        record = base("routing", expected)
        try:
            parsed, usage, seconds = await _structured(
                model,
                RouteChoice,
                [SystemMessage(content=ROUTE_SYSTEM), HumanMessage(content=request)],
            )
            choice = parsed.next_agent if isinstance(parsed, RouteChoice) else None
            cost = estimate_cost("google", model_id, usage)
            record.update(
                seconds=round(seconds, 3),
                chosen_agent=choice,
                quality_passed=choice == expected,
                **_usage_fields(usage, cost.usd if cost else None),
            )
        except Exception as exc:  # noqa: BLE001 - recorded as a failed check
            record.update(quality_passed=False, error=classify_exception(exc).kind)
        records.append(record)

    record = base("sql", "count_final")
    try:
        parsed, usage, seconds = await _structured(
            model,
            SqlQuery,
            [
                SystemMessage(content="Write one read-only SQLite SELECT statement."),
                HumanMessage(
                    content=f"Schema: {SCHEMA}\nQuestion: How many PEPs have the status Final?"
                ),
            ],
        )
        count = toy_count(parsed.sql) if isinstance(parsed, SqlQuery) else None
        cost = estimate_cost("google", model_id, usage)
        record.update(
            seconds=round(seconds, 3),
            toy_result=count,
            quality_passed=count == TOY_FINAL_COUNT,
            **_usage_fields(usage, cost.usd if cost else None),
        )
    except Exception as exc:  # noqa: BLE001 - recorded as a failed check
        record.update(quality_passed=False, error=classify_exception(exc).kind)
    records.append(record)

    for case, prompt in STREAM_CASES:
        record = base("stream", case)
        try:
            text, usage, first, seconds = await _stream(
                model, [SystemMessage(content=SYSTEM), HumanMessage(content=prompt)]
            )
            if case == "pep8_grounded":
                quality = bool(FOUR_SPACES.search(text))
            else:
                quality = bool(text.strip())
            cost = estimate_cost("google", model_id, usage)
            record.update(
                first_text_seconds=round(first, 3) if first is not None else None,
                seconds=round(seconds, 3),
                answer_chars=len(text),
                quality_passed=quality,
                **_usage_fields(usage, cost.usd if cost else None),
            )
        except Exception as exc:  # noqa: BLE001 - recorded as a failed check
            record.update(quality_passed=False, error=classify_exception(exc).kind)
        records.append(record)
    return records


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 3) if values else None


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for level in LEVELS:
        name = level_name(level)
        rows = [r for r in records if r["level"] == name]
        first = [r["first_text_seconds"] for r in rows if r.get("first_text_seconds") is not None]
        structured = [r["seconds"] for r in rows if r["task"] != "stream" and "seconds" in r]
        summary[name] = {
            "calls": len(rows),
            "quality_passed": sum(1 for r in rows if r.get("quality_passed")),
            "median_stream_first_text_seconds": _median(first),
            "median_structured_seconds": _median(structured),
            "output_tokens": sum(r.get("output_tokens", 0) for r in rows),
            "reasoning_tokens": sum(r.get("reasoning_tokens", 0) for r in rows),
            "cost_usd": round(sum(r.get("cost_usd") or 0.0 for r in rows), 8),
        }
    return summary


def decide(summary: dict[str, Any]) -> dict[str, Any]:
    default, low = summary[level_name(None)], summary[level_name(CANDIDATE)]
    quality_ok = low["quality_passed"] == low["calls"] and low["calls"] > 0
    faster = (
        low["median_stream_first_text_seconds"] is not None
        and default["median_stream_first_text_seconds"] is not None
        and low["median_stream_first_text_seconds"] < default["median_stream_first_text_seconds"]
    )
    return {
        "rule": "Pin low only if every quality check passes at low in every round and the "
        "median streamed time to first text at low is below the default's (ADR 0022).",
        "low_quality_all_passed": quality_ok,
        "low_faster_to_first_text": faster,
        "result": "pin low" if quality_ok and faster else "keep the default and ask the owner",
    }


async def thinking_report(settings: Settings, max_usd: float) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    spent = 0.0
    orders = [LEVELS, tuple(reversed(LEVELS))]
    stopped = False
    for round_number in range(1, ROUNDS + 1):
        for level in orders[(round_number - 1) % 2]:
            if spent >= max_usd:
                stopped = True
                break
            batch = await _run_level(settings, level, round_number)
            spent += sum(r.get("cost_usd") or 0.0 for r in batch)
            records.extend(batch)
    summary = summarize(records)
    selection = decide(summary)
    complete = not stopped and len(records) == ROUNDS * len(LEVELS) * (
        len(ROUTING_CASES) + 1 + len(STREAM_CASES)
    )
    return {
        "scope": "Assignment 2 M3 Gemini thinking-level comparison (ADR 0022)",
        "mode": "online",
        "model": settings.provider_model("google"),
        "parameter": "ChatGoogleGenerativeAI thinking_level (alias of reasoning_effort), "
        "langchain-google-genai 4.4.2",
        "levels": [level_name(level) for level in LEVELS],
        "rounds": ROUNDS,
        "order": "round 1 default then low; round 2 low then default",
        "max_usd": max_usd,
        "estimated_total_cost_usd": round(spent, 8),
        "records": records,
        "summary": summary,
        "selection": selection,
        "complete": complete,
        "passed": complete and selection["result"] == "pin low",
        "limitations": "Small sample (two rounds) on short prompts; timings include network "
        "variance. Quality checks are known-answer sanity checks, not an evaluation. Model "
        "output text is not recorded.",
    }
