"""Held-out acceptance runner (T-LIVE-03; TEST_PLAN Section 11 as amended by ADR 0042).

    uv run --frozen python -m src.eval.heldout --suite <suite.json> \
        --expect-sha256 <hex> --plan
    uv run --frozen python -m src.eval.heldout --suite <suite.json> \
        --expect-sha256 <hex> --online --env-file <.env> --max-usd 1.60 \
        --report <fresh evidence path>

The suite is written by an independent author and kept sealed until this runner and
the build are frozen. Its SHA-256 must equal the committed commitment
(`--expect-sha256`), or nothing runs. Schema: `{suite_id, intended_run, author_inputs,
cases}`; each case `{id, category, new_session, turns, criteria, rationale}`; each
criterion `{id, turn, kind: observable|content, check}`.

`--plan` validates the suite and prints the planned turns and cost; it makes no call.

`--online` serves the production app (`create_app` with the real runtime and the
settings from `--env-file`) with uvicorn on 127.0.0.1, waits for its warm-up, and runs
every case once: a new session per case, its turns in order, each turn's SSE frames
timed as they arrive and `/health` read after it. Before each turn, the spend so far
plus `TURN_ESTIMATE_USD` must fit `--max-usd`, or the rest is skipped and listed.

Judging is fixed before any suite is seen (frozen with this file's SHA-256): one call
per case to `JUDGE_PROVIDER`'s configured model, with `JUDGE_PROMPT`, the case's
criteria, and the case's turn records, returns pass or fail with a reason for every
criterion, observable and content alike. A criterion the judge does not return, or a
failed judge call, counts as not passed. Deterministic contract facts (done last and
once, error codes) are recorded beside the verdicts and never replace them. A case
passes when all its criteria pass; the suite passes when every case passes. The
report is written once and never edited; every value passes through the redactor and
is written as ASCII.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import subprocess
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.config import ASSIGNMENT_ROOT, Provider, Settings
from src.graph.live_check import ascii_value
from src.llm.pricing import PRICES_VERIFIED_ON, estimate_cost
from src.llm.usage import normalize_usage
from src.telemetry.redaction import Redactor, secrets_from

CATEGORIES: Final = (
    "corpus",
    "web",
    "data",
    "summary",
    "compound",
    "follow_up",
    "small_talk",
    "ambiguous",
    "out_of_scope",
    "adversarial",
    "other",
)
# Planning figures (USD): a turn's estimate is above the largest measured development
# turn (0.114, a web-research turn in M5 live run 3); a judge call reads one case.
TURN_ESTIMATE_USD: Final = 0.15
JUDGE_ESTIMATE_USD: Final = 0.03
HARD_LIMIT_USD: Final = 2.00
WARMUP_WAIT_SECONDS: Final = 90.0
TURN_HTTP_TIMEOUT_SECONDS: Final = 300.0
JUDGE_PROVIDER: Final[Provider] = "anthropic"
JUDGE_PROMPT: Final = """\
You are the judge of a held-out acceptance test of a multi-agent assistant about
Python Enhancement Proposals (PEPs) and the Python ecosystem. The assistant runs a
supervisor that routes to a Research Agent (corpus search and web search), a Summary
Agent, and a Data Agent (SQL over PEP metadata), across several LLM providers, and
streams Server-Sent Events: token, trace, citation, error, and done frames.

You receive one test case: its user turns, its pass criteria, and for each turn a
record of what the system did and said (frames, trace events, tool calls, routing,
citations, the final answer, and a /health reading after the turn).

Judge every criterion on the records only. Do not assume anything the records do not
show, and do not use outside knowledge to excuse a missing behavior. An "observable"
criterion is about what the stream, trace, routing, citations, or /health show. A
"content" criterion is about what the answer states or must not claim; judge it
against the answer text, and treat a claim as present only if the answer makes it.
When a criterion is ambiguous, judge its plain meaning. Return one verdict for every
criterion ID, "pass" or "fail", with a one-sentence reason that cites the record.
"""
SESSION_ID: Final = re.compile(r"[^A-Za-z0-9_-]")


class Criterion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    turn: int = Field(ge=1)
    kind: Literal["observable", "content"]
    check: str = Field(min_length=1)


class Case(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    category: str
    new_session: bool = True
    turns: list[str] = Field(min_length=1)
    criteria: list[Criterion] = Field(min_length=1)
    rationale: str = ""

    @field_validator("category")
    @classmethod
    def _known_category(cls, value: str) -> str:
        if value not in CATEGORIES:
            raise ValueError(f"unknown category {value!r}")
        return value

    @model_validator(mode="after")
    def _criteria_turns(self) -> Case:
        for criterion in self.criteria:
            if criterion.turn > len(self.turns):
                raise ValueError(f"criterion {criterion.id} names turn {criterion.turn}")
        ids = [c.id for c in self.criteria]
        if len(ids) != len(set(ids)):
            raise ValueError("criterion IDs repeat")
        return self


class Suite(BaseModel):
    model_config = ConfigDict(extra="allow")

    suite_id: str = Field(min_length=1)
    intended_run: str
    author_inputs: Any = None
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_cases(self) -> Suite:
        ids = [case.id for case in self.cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case IDs repeat")
        return self


class Verdict(BaseModel):
    criterion_id: str
    verdict: Literal["pass", "fail"]
    reason: str


class Verdicts(BaseModel):
    verdicts: list[Verdict]


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_suite(path: Path, expect_sha256: str) -> Suite:
    """Read and validate a suite whose SHA-256 equals the committed commitment."""
    actual = sha256_of(path)
    if actual != expect_sha256.lower():
        raise SystemExit("The suite's SHA-256 does not match the commitment; nothing runs.")
    return Suite.model_validate(json.loads(path.read_text(encoding="utf-8")))


def plan(suite: Suite) -> dict[str, Any]:
    turns = sum(len(case.turns) for case in suite.cases)
    criteria = [c for case in suite.cases for c in case.criteria]
    return {
        "suite_id": suite.suite_id,
        "cases": len(suite.cases),
        "multi_turn_cases": sum(len(case.turns) > 1 for case in suite.cases),
        "turns": turns,
        "criteria": len(criteria),
        "content_criteria": sum(c.kind == "content" for c in criteria),
        "judge_calls": len(suite.cases),
        "estimate_usd": round(turns * TURN_ESTIMATE_USD + len(suite.cases) * JUDGE_ESTIMATE_USD, 2),
        "estimate_basis": f"{TURN_ESTIMATE_USD} USD per turn and {JUDGE_ESTIMATE_USD} USD per "
        f"judge call; prices of src/llm/pricing.py verified on {PRICES_VERIFIED_ON}",
    }


def session_id(suite_id: str, case_id: str) -> str:
    raw = SESSION_ID.sub("-", f"heldout-{suite_id}-{case_id}")[:48]
    return f"{raw}-{uuid4().hex[:8]}"


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        event, data = "", ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if event and data:
            frames.append((event, json.loads(data)))
    return frames


def contract_facts(frames: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    names = [event for event, _ in frames]
    errors = [data.get("code") for event, data in frames if event == "error"]
    return {
        "done_last_and_once": bool(names) and names[-1] == "done" and names.count("done") == 1,
        "error_codes": errors,
        "token_frames": names.count("token"),
    }


def turn_record(
    query: str,
    status: int,
    timed: list[tuple[float, str, dict[str, Any]]],
    health: dict[str, Any],
) -> dict[str, Any]:
    frames = [(event, data) for _, event, data in timed]
    traces = [data for event, data in frames if event == "trace"]

    def first(kind: str) -> float | None:
        return next((round(t, 3) for t, event, _ in timed if event == kind), None)

    answer = ""
    for event, data in frames:
        if event == "token":
            answer = "" if data.get("reset") else answer + str(data.get("text", ""))
    turn_end = next((t for t in traces if t.get("type") == "turn_end"), {})
    done = next((data for event, data in frames if event == "done"), {})
    return {
        "query": query,
        "http_status": status,
        "frame_counts": {
            name: [e for e, _ in frames].count(name) for name in sorted({e for e, _ in frames})
        },
        "first_trace_s": first("trace"),
        "first_token_s": first("token"),
        "done_s": first("done"),
        "done": done,
        "errors": [data for event, data in frames if event == "error"],
        "answer": answer,
        "agents": turn_end.get("agents"),
        "supervisor_routes": [
            {k: t.get(k) for k in ("hop", "next_agent", "routing_reason", "source")}
            for t in traces
            if t.get("type") == "agent_route"
        ],
        "llm_routes": [
            {
                k: t.get(k)
                for k in (
                    "agent",
                    "call_site",
                    "provider",
                    "model",
                    "rule_id",
                    "dimension",
                    "reason",
                )
            }
            for t in traces
            if t.get("type") == "llm_route"
        ],
        "tool_events": [
            {
                k: t.get(k)
                for k in (
                    "type",
                    "agent",
                    "tool",
                    "status",
                    "error_kind",
                    "arguments",
                    "query",
                    "result_count",
                    "markers",
                )
                if k in t
            }
            for t in traces
            if t.get("type") in ("tool_call", "rag_retrieval", "mcp_tool_call", "mcp_discovery")
        ],
        "notices": [t.get("text") for t in traces if t.get("type") == "notice"],
        "state_events": [
            {k: t.get(k) for k in ("type", "status", "messages", "durable", "error_kind")}
            for t in traces
            if t.get("type") in ("state_load", "state_save")
        ],
        "citations": [
            {k: data.get(k) for k in ("marker", "chunk_id", "pep_number", "title", "url", "kind")}
            for event, data in frames
            if event == "citation"
        ],
        "cost_usd": round(
            sum(float(t.get("total_cost_usd") or 0) for t in traces if t.get("type") == "llm_call"),
            6,
        ),
        "contract": contract_facts(frames),
        "health_after": {
            "status": health.get("status"),
            "components": {
                name: part.get("status") for name, part in (health.get("components") or {}).items()
            },
        },
    }


Judge = Callable[[Case, list[dict[str, Any]]], Awaitable[tuple[list[dict[str, Any]], float]]]


def judge_input(case: Case, records: list[dict[str, Any]]) -> str:
    payload = {
        "case": {
            "id": case.id,
            "category": case.category,
            "turns": case.turns,
            "criteria": [
                c.model_dump(include={"id", "turn", "kind", "check"}) for c in case.criteria
            ],
        },
        "turn_records": records,
    }
    return json.dumps(payload, indent=1, ensure_ascii=True)


def model_judge(settings: Settings) -> Judge:
    """The frozen judge: one structured call per case to the judge provider's model."""
    from langchain_core.messages import HumanMessage, SystemMessage

    from src.llm.providers import STRUCTURED_OUTPUT_METHOD, build_chat_model

    model_id = settings.provider_model(JUDGE_PROVIDER)

    async def judge(
        case: Case, records: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], float]:
        model = build_chat_model(settings, JUDGE_PROVIDER, timeout_seconds=180.0)
        runnable = model.with_structured_output(
            Verdicts, method=STRUCTURED_OUTPUT_METHOD, include_raw=True
        )
        output = await runnable.ainvoke(
            [SystemMessage(content=JUDGE_PROMPT), HumanMessage(content=judge_input(case, records))]
        )
        parsed = output.get("parsed") if isinstance(output, dict) else None
        raw = output.get("raw") if isinstance(output, dict) else None
        usage = normalize_usage(getattr(raw, "usage_metadata", None))
        cost = estimate_cost(JUDGE_PROVIDER, model_id, usage)
        verdicts = parsed.verdicts if isinstance(parsed, Verdicts) else []
        return [v.model_dump() for v in verdicts], cost.usd if cost else 0.0

    return judge


def grade(case: Case, verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {v.get("criterion_id"): v for v in verdicts}
    results = []
    for criterion in case.criteria:
        verdict = by_id.get(criterion.id)
        results.append(
            {
                "id": criterion.id,
                "turn": criterion.turn,
                "kind": criterion.kind,
                "check": criterion.check,
                "verdict": verdict.get("verdict") if verdict else "not_judged",
                "reason": verdict.get("reason") if verdict else "The judge returned no verdict.",
            }
        )
    return {"criteria": results, "passed": all(r["verdict"] == "pass" for r in results)}


Poster = Callable[[dict[str, Any]], Awaitable[tuple[int, list[tuple[float, str, dict[str, Any]]]]]]
HealthReader = Callable[[], Awaitable[dict[str, Any]]]


async def run_suite(
    suite: Suite,
    post: Poster,
    read_health: HealthReader,
    judge: Judge,
    max_usd: float,
) -> dict[str, Any]:
    """Run every case once, then judge it. The transport and the judge are injected."""
    spent = 0.0
    judge_spent = 0.0
    cases: list[dict[str, Any]] = []
    skipped: list[str] = []
    for case in suite.cases:
        session = session_id(suite.suite_id, case.id)
        records: list[dict[str, Any]] = []
        stopped = False
        for number, query in enumerate(case.turns, 1):
            if spent + judge_spent + TURN_ESTIMATE_USD > max_usd:
                skipped.append(f"{case.id} turn {number}")
                stopped = True
                break
            status, timed = await post({"query": query, "session_id": session})
            record = turn_record(query, status, timed, await read_health())
            spent += record["cost_usd"]
            records.append(record)
        if stopped:
            cases.append(
                {"id": case.id, "category": case.category, "run": "skipped", "records": records}
            )
            continue
        try:
            verdicts, cost = await judge(case, records)
            judge_error = None
        except Exception as error:  # noqa: BLE001 - a failed judge call is a recorded failure
            verdicts, cost, judge_error = [], 0.0, type(error).__name__
        judge_spent += cost
        graded = grade(case, verdicts)
        cases.append(
            {
                "id": case.id,
                "category": case.category,
                "run": "ran",
                "session_id": session,
                "records": records,
                "judge_error": judge_error,
                "judge_cost_usd": round(cost, 6),
                **graded,
            }
        )
    ran = [c for c in cases if c["run"] == "ran"]
    return {
        "cases": cases,
        "skipped": skipped,
        "spend_usd": {"turns": round(spent, 6), "judge": round(judge_spent, 6)},
        "summary": {
            "tavily_calls": sum(
                1
                for c in cases
                for r in c["records"]
                for e in r["tool_events"]
                if e.get("type") == "mcp_tool_call"
            ),
            "cases": len(suite.cases),
            "ran": len(ran),
            "passed": sum(1 for c in ran if c["passed"]),
            "criteria_passed": sum(1 for c in ran for r in c["criteria"] if r["verdict"] == "pass"),
            "criteria": sum(len(c["criteria"]) for c in ran),
        },
        "passed": not skipped and all(c["run"] == "ran" and c["passed"] for c in cases),
    }


def http_transport(client: Any) -> tuple[Poster, HealthReader]:
    """POST a chat turn and time each SSE frame as it arrives; read /health."""

    async def post(body: dict[str, Any]) -> tuple[int, list[tuple[float, str, dict[str, Any]]]]:
        sent = time.monotonic()
        timed: list[tuple[float, str, dict[str, Any]]] = []
        buffer = ""
        async with client.stream("POST", "/api/chat", json=body) as response:
            async for chunk in response.aiter_text():
                buffer += chunk
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    for event, data in parse_sse(block + "\n\n"):
                        timed.append((time.monotonic() - sent, event, data))
            return response.status_code, timed

    async def read_health() -> dict[str, Any]:
        payload: dict[str, Any] = (await client.get("/health")).json()
        return payload

    return post, read_health


@asynccontextmanager
async def serving(app: Any) -> AsyncIterator[str]:
    """The app under uvicorn on 127.0.0.1 in this event loop."""
    import socket

    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise RuntimeError("uvicorn did not start")
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def _git(*args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=ASSIGNMENT_ROOT, capture_output=True, text=True, check=False
    )
    return done.stdout.strip()


async def online_report(
    settings: Settings, suite: Suite, suite_sha256: str, max_usd: float
) -> dict[str, Any]:
    import httpx

    from src.api.app import create_app
    from src.api.runtime import LoadedSettings

    app = create_app(loaded=LoadedSettings(settings), warm_up=True)
    redactor = Redactor(secrets_from(settings))
    started_at = datetime.now(UTC).isoformat()
    commit, dirty = _git("rev-parse", "HEAD"), bool(_git("status", "--porcelain"))
    async with (
        serving(app) as base,
        httpx.AsyncClient(base_url=base, timeout=TURN_HTTP_TIMEOUT_SECONDS) as client,
    ):
        deadline = time.monotonic() + WARMUP_WAIT_SECONDS
        warmup: dict[str, Any] = {}
        while time.monotonic() < deadline:
            warmup = (await client.get("/health")).json()
            if (warmup.get("warmup") or {}).get("state") == "finished":
                break
            await asyncio.sleep(0.5)

        post, read_health = http_transport(client)
        result = await run_suite(suite, post, read_health, model_judge(settings), max_usd)
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "check": "T-LIVE-03 held-out suite, local run (M6)",
        "suite_id": suite.suite_id,
        "suite_sha256": suite_sha256,
        "evaluator_sha256": sha256_of(Path(__file__)),
        "judge": {
            "provider": JUDGE_PROVIDER,
            "model": settings.provider_model(JUDGE_PROVIDER),
            "prompt_sha256": hashlib.sha256(JUDGE_PROMPT.encode()).hexdigest(),
        },
        "git_commit_at_start": commit,
        "worktree_dirty_at_start": dirty,
        "started_at_utc": started_at,
        "max_usd": max_usd,
        "health_before": {"status": warmup.get("status"), "warmup": warmup.get("warmup")},
        **result,
    }
    redacted: dict[str, Any] = ascii_value(redactor.value(report))
    return redacted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", required=True, help="The sealed suite file.")
    parser.add_argument("--expect-sha256", required=True, help="The committed commitment.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Validate and estimate; no calls.")
    mode.add_argument("--online", action="store_true", help="Run the suite once (paid).")
    parser.add_argument("--env-file", help="The .env file with the provider and Tavily keys.")
    parser.add_argument("--max-usd", type=float, default=1.60)
    parser.add_argument("--report", help="A fresh evidence path (never overwritten).")
    args = parser.parse_args(argv)
    path = Path(args.suite)
    suite = load_suite(path, args.expect_sha256)
    if args.plan:
        print(json.dumps(plan(suite), indent=2))
        return 0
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
    report = asyncio.run(online_report(settings, suite, sha256_of(path), args.max_usd))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "summary": report["summary"]}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
