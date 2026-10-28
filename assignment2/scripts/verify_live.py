"""M8 live verification of the deployed service (ADR 0081).

    uv run --frozen python scripts/verify_live.py --plan --checks full
    uv run --frozen python scripts/verify_live.py --live URL --checks smoke \
        --max-usd 0.25 --report <fresh evidence path>
    uv run --frozen python scripts/verify_live.py --live URL --checks full,settings \
        --project <project> --max-usd 2.50 --report <fresh evidence path>
    uv run --frozen python scripts/verify_live.py --live URL --checks cold \
        --cold-samples 3 --cold-idle-seconds 960 --max-usd 0.60 --report <fresh path>
    uv run --frozen python scripts/verify_live.py --live URL --checks durable \
        --durable-idle-seconds 960 --max-usd 0.10 --report <fresh path>
    uv run --frozen python scripts/verify_live.py --live URL --checks durable \
        --durable-phase turn1 --state-file <path outside the repository> ...
        (then, with approval, ./deploy.sh --redeploy forces new instances)
    uv run --frozen python scripts/verify_live.py --live URL --checks durable \
        --durable-phase followup --state-file <same path> --report <fresh path>

Check groups (the turns and their pass criteria are in
`evaluation/m8/live_checks_v1.json`, written before any live run):

- every `--live` run, free: `/health` (HTTP 200, status ok, durable Firestore memory
  (audit G74), all three providers configured with closed circuits (G15)), the page
  and its assets with relative URLs (UI-07; the browser part of T-LIVE-02 is a
  separate browser check), and input validation (GT-12);
- `smoke`: one corpus turn and one live-web turn (T-LIVE-01, T-LIVE-09); the
  monitoring run for submission day and the grading window, which also exercises
  Tavily (G43);
- `full`: every grader task with a turn (GT-02 to GT-11), the shared-MCP turns
  (T-LIVE-08, with three web-summary paraphrases and a two-agent web turn; G42),
  multi-agent turns (T-LIVE-04), the three providers and their routing (T-LIVE-05,
  G15), streaming (T-UI-06 live), ten concurrent streams (T-REL-02 live, GT-14), the
  chunk link of a citation, and the docs-versus-trace comparison (GT-15);
- `durable`: T-LIVE-07, GT-05, and GT-13, across a new instance: either the tool
  waits `--durable-idle-seconds` (Cloud Run stops an idle instance within 15
  minutes when the minimum is 0), or it runs in two phases around a redeploy;
- `cold`: T-LIVE-06 and GT-01: for each entry path (`get-first`: load the page,
  pause, then ask the page's own web example; `post-first`: a chat request is the
  first request), `--cold-samples` samples, each after `--cold-idle-seconds` idle;
- `settings`: T-DEP-02 and the configuration part of T-SEC-02, read with read-only,
  value-free `gcloud` projections (needs `--project`); no chat turn.

`--heldout PATH` runs a sealed held-out suite once (T-LIVE-03) and records the
answers; that suite's own criteria are applied by its scorer, not here.

Bounds: every request has a timeout; a run sends at most `--max-turns` chat turns
(never more than HARD_MAX_TURNS, below the default per-client rate limit) and must
name `--max-usd` (never above HARD_MAX_USD). Before each turn, the spend so far
plus the turn's estimate must fit the cap, or the turn is skipped and listed; while
a turn streams, the stream is closed as soon as its cost passes what is left. Spend
comes from the `llm_call` trace frames (priced by the server with
`src.llm.pricing`) and is recomputed here from the reported usage with the same
table; query embeddings are estimated; Tavily calls and credits are counted
separately. An HTTP 429 stops the run.

Evidence: `--report` must be a new file. It keeps per-turn timings, frame counts,
routes, tool calls, citations, costs, and the full answer as ASCII text, and never
a credential: the client has none, configuration is read without values, and every
received byte is scanned for key-shaped strings (only the count is kept).
"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import quote, urlsplit, urlunsplit
from uuid import uuid4

import httpx

ROOT: Final = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.api.chat import CANCEL_WAIT_SECONDS, STREAM_GRACE_SECONDS  # noqa: E402
from src.api.schemas import MAX_QUERY_CHARS  # noqa: E402
from src.config import PROVIDER_COUNT, Settings  # noqa: E402
from src.graph.live_check import ascii_text, ascii_value  # noqa: E402
from src.llm.catalog import PROVIDERS, TIER_ORDER, Tier  # noqa: E402
from src.llm.pricing import PRICES_VERIFIED_ON, estimate_cost  # noqa: E402
from src.llm.rules import FALLBACK_RULE_ID  # noqa: E402
from src.llm.usage import TokenUsage  # noqa: E402
from src.rag.embeddings import cost_usd as embedding_cost_usd  # noqa: E402

SCHEMA: Final = "a2-m8-live/1"
SUITE_PATH: Final = ROOT / "evaluation/m8/live_checks_v1.json"
SERVICE_ENV_PATH: Final = ROOT / "deploy/service.env"
METADATA_DB_PATH: Final = ROOT / "data/generated/peps.sqlite"
HARD_MAX_USD: Final = 5.00
# Below the per-client turn limit (M6's in-app default is 60 per hour; audit G84).
HARD_MAX_TURNS: Final = 50
GROUPS: Final = ("smoke", "full", "durable", "cold", "settings", "spoof")
# Seconds to the response headers, between received bytes (the server sends a
# keep-alive every 10 s), and for one whole request outside a chat stream.
CONNECT_SECONDS: Final = 30.0
READ_GAP_SECONDS: Final = 75.0
REQUEST_SECONDS: Final = 60.0
# Allowance in the request timeout for a cold start before the turn begins (G38).
COLD_START_ALLOWANCE_SECONDS: Final = 30.0
# A tool event "finished" with these statuses (ADR 0027); web results need ok.
FINISHED_STATUSES: Final = frozenset({"ok", "empty"})
TOOL_EVENTS: Final = ("tool_call", "rag_retrieval", "mcp_tool_call")
AGENTS: Final = ("research", "summary", "data")
# T-UI-06 live: a buffered stream delivers its tokens in one burst just before `done`.
STREAM_MIN_TOKEN_FRAMES: Final = 3
STREAM_MIN_SPREAD_SECONDS: Final = 0.5
STREAM_HEADERS: Final = {
    "content-type": "text/event-stream",
    "cache-control": "no-transform",
    "x-accel-buffering": "no",
}
# Key-shaped strings: a match in anything received is a leak. Only counts are kept.
KEY_PATTERNS: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"sk-ant-[A-Za-z0-9_-]{20,}",
        r"sk-(?:proj-)?[A-Za-z0-9_-]{32,}",
        r"AIza[0-9A-Za-z_-]{35}",
        r"tvly-[A-Za-z0-9_-]{20,}",
        r"tavilyApiKey=[^&\s\"']+",
    )
)
# Fields of trace events and frames kept in the evidence.
ROUTE_KEYS: Final = ("hop", "next_agent", "routing_reason", "source")
LLM_ROUTE_KEYS: Final = tuple(
    "agent call_site attempt provider model tier dimension rule_id matched_rule_id reason".split()
)
CALL_KEYS: Final = ("agent", "call_site", "outcome", "total_cost_usd")
ATTEMPT_KEYS: Final = tuple(
    "provider model outcome failure_kind seconds first_text_seconds usage cost_usd".split()
)
TOOL_KEYS: Final = tuple(
    "type agent tool status error_kind arguments query result_count row_count latency_ms".split()
)
STATE_KEYS: Final = tuple(
    "type status messages checkpointer durable error_kind revision instance_id".split()
)
CITATION_KEYS: Final = ("marker", "source_kind", "chunk_id", "url", "agent", "tool")
# The only gcloud commands this tool may run: reads, never changes.
READ_ONLY_GCLOUD: Final = (
    ("run", "services", "describe"),
    ("run", "services", "get-iam-policy"),
    ("run", "revisions", "describe"),
    ("logging", "read"),
)
SERVICE_PROJECTION: Final = (
    "json(metadata.name,metadata.labels,metadata.annotations,status.url,"
    "status.latestReadyRevisionName,status.traffic,spec.template.metadata.annotations,"
    "spec.template.spec.containerConcurrency,spec.template.spec.timeoutSeconds,"
    "spec.template.spec.serviceAccountName,spec.template.spec.containers[].image,"
    "spec.template.spec.containers[].resources,spec.template.spec.containers[].ports,"
    "spec.template.spec.containers[].startupProbe,"
    "spec.template.spec.containers[].env[].name,"
    "spec.template.spec.containers[].env[].valueFrom)"
)


# ------------------------------------------------------------------ small helpers


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def parse_time(value: Any) -> float | None:
    """A Unix timestamp from an ISO 8601 string, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def pick(item: dict[str, Any], keys: Sequence[str], *, present: bool = False) -> dict[str, Any]:
    """The named fields of a trace event or frame (only those present, if asked)."""
    return {k: item.get(k) for k in keys if not present or k in item}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def key_matches(text: str) -> int:
    return sum(len(pattern.findall(text)) for pattern in KEY_PATTERNS)


def git_state() -> dict[str, Any]:
    """Commit and dirty flag of the assignment tree; never fails (no Git is fine)."""

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", "-C", str(ROOT), *args],
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip()

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain", "--", ".")
    return {"commit": commit, "dirty": None if status is None else bool(status)}


def load_service_env(path: Path = SERVICE_ENV_PATH) -> dict[str, str]:
    """The `: "${NAME:=VALUE}"` defaults and `NAME="..."` lines of deploy/service.env."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        default = re.fullmatch(r':\s+"\$\{([A-Z_]+):=(.*)\}"', line.strip())
        plain = re.fullmatch(r'([A-Z_]+)="(.*)"', line.strip())
        if default:
            values[default.group(1)] = default.group(2)
        elif plain:
            values[plain.group(1)] = plain.group(2)
    return values


def secret_id(prefix: str, name: str) -> str:
    return f"{prefix}-{name.lower().replace('_', '-')}"


def base_url(url: str) -> str:
    """Scheme and host only. HTTPS is required except on a loopback test server."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("--live must be an http(s) URL")
    if parts.scheme == "http" and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("--live must use https (http only for a loopback test server)")
    if parts.username or parts.password or parts.query:
        raise ValueError("--live must not carry credentials or a query string")
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


@dataclass
class Criterion:
    name: str
    passed: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": ascii_text(self.detail)}


@dataclass
class CheckResult:
    check_id: str
    criteria: list[Criterion] = field(default_factory=list)
    status: str | None = None  # "not_run" or "recorded" overrides the computed status
    note: str = ""

    def add(self, name: str, passed: bool, detail: str = "") -> None:
        self.criteria.append(Criterion(name, bool(passed), detail))

    @property
    def passed(self) -> bool | None:
        if self.status in ("not_run", "recorded"):
            return None
        return bool(self.criteria) and all(c.passed for c in self.criteria)

    def as_dict(self) -> dict[str, Any]:
        computed = self.passed
        status = self.status or ("passed" if computed else "failed")
        return {
            "status": status,
            "passed": computed,
            "note": ascii_text(self.note),
            "criteria": [c.as_dict() for c in self.criteria],
        }


# ---------------------------------------------------------------------- SSE parsing


class StreamParser:
    """Incremental parser for this server's SSE framing (`src.api.sse`): `event:` and
    `data:` lines, frames ended by a blank line, `:` comment lines as keep-alives."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._buffer = ""
        self.comments = 0

    def feed(self, chunk: bytes) -> list[tuple[str, dict[str, Any]]]:
        self._buffer += self._decoder.decode(chunk).replace("\r\n", "\n")
        frames: list[tuple[str, dict[str, Any]]] = []
        while "\n\n" in self._buffer:
            block, self._buffer = self._buffer.split("\n\n", 1)
            event, data_lines = "message", []
            for line in block.split("\n"):
                if not line:
                    continue
                if line.startswith(":"):
                    self.comments += 1
                    continue
                name, _, value = line.partition(":")
                value = value[1:] if value.startswith(" ") else value
                if name == "event":
                    event = value
                elif name == "data":
                    data_lines.append(value)
            if not data_lines:
                continue
            try:
                data = json.loads("\n".join(data_lines))
            except ValueError:
                data = {"unparsed": True}
            frames.append((event, data if isinstance(data, dict) else {"value": data}))
        return frames


# ------------------------------------------------------------------------- turns


@dataclass
class Frame:
    event: str
    data: dict[str, Any]
    at: float  # seconds since the request was sent


@dataclass
class Turn:
    key: str
    query: str
    session_id: str
    started_wall: float = 0.0
    ended_wall: float = 0.0
    status_code: int | None = None
    transport_error: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    body: Any = None
    ttfb_s: float | None = None
    frames: list[Frame] = field(default_factory=list)
    keepalives: int = 0
    stopped_at_cap: bool = False
    received_key_matches: int = 0

    # ----- derived facts

    def of(self, event: str) -> list[Frame]:
        return [f for f in self.frames if f.event == event]

    def trace(self, event_type: str | None = None) -> list[dict[str, Any]]:
        events = [f.data for f in self.of("trace")]
        return [e for e in events if event_type is None or e.get("type") == event_type]

    @property
    def done(self) -> dict[str, Any] | None:
        dones = self.of("done")
        return dones[-1].data if dones else None

    @property
    def done_last(self) -> bool:
        return bool(self.frames) and self.frames[-1].event == "done" and len(self.of("done")) == 1

    @property
    def answer(self) -> str:
        text = ""
        for frame in self.of("token"):
            if frame.data.get("reset"):
                text = ""
            text += str(frame.data.get("text") or "")
        return text

    @property
    def token_times(self) -> list[float]:
        return [f.at for f in self.of("token") if f.data.get("text")]

    @property
    def first_token_s(self) -> float | None:
        times = self.token_times
        return times[0] if times else None

    @property
    def done_s(self) -> float | None:
        dones = self.of("done")
        return dones[-1].at if dones else None

    def agents(self) -> list[str]:
        found: list[str] = []
        summary = (self.done or {}).get("summary") or {}
        for agent in summary.get("agents") or []:
            if isinstance(agent, str) and agent not in found:
                found.append(agent)
        for event in self.trace("agent_route"):
            agent = event.get("next_agent")
            if agent in AGENTS and agent not in found:
                found.append(agent)
        return found

    def first_route(self) -> str | None:
        for event in self.trace("agent_route"):
            agent = event.get("next_agent")
            if isinstance(agent, str):
                return agent
        return None

    def tool_events(self) -> list[dict[str, Any]]:
        return [e for e in self.trace() if e.get("type") in TOOL_EVENTS]

    def citations(self) -> list[dict[str, Any]]:
        return [f.data for f in self.of("citation")]

    def llm_routes(self) -> list[dict[str, Any]]:
        return self.trace("llm_route")

    def llm_calls(self) -> list[dict[str, Any]]:
        return self.trace("llm_call")

    def providers_succeeded(self) -> set[str]:
        return {
            str(attempt.get("provider"))
            for call in self.llm_calls()
            for attempt in call.get("attempts") or []
            if attempt.get("outcome") == "success"
        }

    def server_cost(self) -> float:
        return round(sum(float(c.get("total_cost_usd") or 0.0) for c in self.llm_calls()), 6)

    def client_cost(self) -> float:
        """The same calls priced here with src.llm.pricing from the reported usage."""
        total = 0.0
        for call in self.llm_calls():
            for attempt in call.get("attempts") or []:
                usage = attempt.get("usage") or {}
                provider = attempt.get("provider")
                if provider not in PROVIDERS or not isinstance(usage, dict):
                    continue
                fields = {k: v for k, v in usage.items() if k in TokenUsage.model_fields}
                estimate = estimate_cost(provider, str(attempt.get("model")), TokenUsage(**fields))
                total += estimate.usd if estimate else 0.0
        return round(total, 6)

    def tavily_calls(self) -> list[dict[str, Any]]:
        return [
            e for e in self.trace("mcp_tool_call") if str(e.get("tool") or "").startswith("tavily_")
        ]

    def embedding_estimate(self) -> float:
        """Query embeddings are not traced per call: about one token per four characters."""
        tokens = sum(
            max(len(str(e.get("query") or "")) // 4, 1) for e in self.trace("rag_retrieval")
        )
        return round(embedding_cost_usd(tokens), 8)

    def record(self) -> dict[str, Any]:
        """The evidence view of this turn: selected fields, never raw frames or secrets."""
        done = self.done or {}
        started = datetime.fromtimestamp(self.started_wall, UTC) if self.started_wall else None
        record = {
            "key": self.key,
            "query": self.query,
            "session_id_suffix": self.session_id[-6:],
            "started_at": started.isoformat(timespec="milliseconds") if started else None,
            "http_status": self.status_code,
            "transport_error": self.transport_error,
            "stream_headers": self.headers,
            "body": self.body,
            "ttfb_s": self.ttfb_s,
            "first_token_s": self.first_token_s,
            "done_s": self.done_s,
            "token_frames": len(self.of("token")),
            "trace_frames": len(self.of("trace")),
            "citation_frames": len(self.of("citation")),
            "error_frames": [f.data for f in self.of("error")],
            "keepalives": self.keepalives,
            "done_last": self.done_last,
            "done_status": done.get("status"),
            "answer_status": done.get("answer_status"),
            "stopped_at_cap": self.stopped_at_cap,
            "agents": self.agents(),
            "routes": [pick(e, ROUTE_KEYS) for e in self.trace("agent_route")],
            "llm_routes": [pick(e, LLM_ROUTE_KEYS) for e in self.llm_routes()],
            "llm_calls": [
                {
                    **pick(c, CALL_KEYS),
                    "attempts": [pick(a, ATTEMPT_KEYS) for a in c.get("attempts") or []],
                }
                for c in self.llm_calls()
            ],
            "tool_events": [pick(e, TOOL_KEYS, present=True) for e in self.tool_events()],
            "state_events": [
                pick(e, STATE_KEYS, present=True)
                for e in self.trace()
                if e.get("type") in ("turn_start", "state_load", "state_save")
            ],
            "citations": [pick(c, CITATION_KEYS, present=True) for c in self.citations()],
            "answer": self.answer,
            "server_cost_usd": self.server_cost(),
            "client_cost_usd": self.client_cost(),
            "embedding_cost_usd_estimate": self.embedding_estimate(),
            "tavily_calls": len(self.tavily_calls()),
            "received_key_matches": self.received_key_matches,
        }
        value: dict[str, Any] = ascii_value(record)
        return value


class Budget:
    """The run's caps: chat turns and USD (server-reported trace costs)."""

    def __init__(self, max_usd: float, max_turns: int) -> None:
        self.max_usd = max_usd
        self.max_turns = max_turns
        self.spent = 0.0
        self.turns = 0
        self.skipped: list[dict[str, Any]] = []
        self.rate_limited = False

    def reserve(self, key: str, estimate: float) -> bool:
        reason = None
        if self.rate_limited:
            reason = "stopped after an HTTP 429"
        elif self.turns >= self.max_turns:
            reason = f"--max-turns {self.max_turns} reached"
        elif self.spent + estimate > self.max_usd:
            reason = (
                f"spent {self.spent:.4f} plus estimate {estimate:.4f} would pass "
                f"--max-usd {self.max_usd:.2f}"
            )
        if reason:
            self.skipped.append({"turn": key, "reason": reason})
            return False
        self.turns += 1
        return True

    def left(self) -> float:
        return max(self.max_usd - self.spent, 0.0)


class Client:
    """HTTP access to the deployed service. Every byte received is scanned for keys."""

    def __init__(self, base: str, http: httpx.AsyncClient) -> None:
        self.base = base
        self.http = http
        self.key_matches = 0
        self.requests = 0

    def _scan(self, text: str) -> int:
        found = key_matches(text)
        self.key_matches += found
        return found

    async def get(self, path: str) -> tuple[httpx.Response | None, float, str | None]:
        """One GET; returns the response (body read), seconds to headers, and an error."""
        self.requests += 1
        started = time.monotonic()
        try:
            response = await self.http.get(self.base + path, timeout=REQUEST_SECONDS)
        except httpx.HTTPError as error:
            return None, time.monotonic() - started, type(error).__name__
        self._scan(response.text)
        return response, round(time.monotonic() - started, 3), None

    async def post_json(self, path: str, body: dict[str, Any]) -> httpx.Response | None:
        self.requests += 1
        try:
            response = await self.http.post(self.base + path, json=body, timeout=REQUEST_SECONDS)
        except httpx.HTTPError:
            return None
        self._scan(response.text)
        return response

    async def chat(
        self,
        key: str,
        query: str,
        session_id: str,
        budget: Budget,
        turn_timeout: float,
        extra_headers: Sequence[tuple[str, str]] = (),
    ) -> Turn:
        """One streamed turn, read frame by frame with arrival times. `extra_headers` may
        repeat a name, which sends one field line per pair (the spoof probe)."""
        turn = Turn(key=key, query=query, session_id=session_id, started_wall=time.time())
        parser = StreamParser()
        started = time.monotonic()
        left = budget.left()
        cost = 0.0
        self.requests += 1
        try:
            async with asyncio.timeout(turn_timeout):
                async with self.http.stream(
                    "POST",
                    self.base + "/api/chat",
                    json={"query": query, "session_id": session_id},
                    headers=[("Accept", "text/event-stream"), *extra_headers],
                    timeout=httpx.Timeout(CONNECT_SECONDS, read=READ_GAP_SECONDS),
                ) as response:
                    turn.status_code = response.status_code
                    turn.ttfb_s = round(time.monotonic() - started, 3)
                    turn.headers = {name: response.headers.get(name, "") for name in STREAM_HEADERS}
                    if response.status_code != 200:
                        text = (await response.aread()).decode("utf-8", errors="replace")
                        turn.received_key_matches += self._scan(text)
                        try:
                            turn.body = json.loads(text)
                        except ValueError:
                            turn.body = {"text": text[:500]}
                        if response.status_code == 429:
                            budget.rate_limited = True
                        return turn
                    async for chunk in response.aiter_bytes():
                        turn.received_key_matches += self._scan(
                            chunk.decode("utf-8", errors="replace")
                        )
                        at = round(time.monotonic() - started, 3)
                        for event, data in parser.feed(chunk):
                            turn.frames.append(Frame(event, data, at))
                            if event == "trace" and data.get("type") == "llm_call":
                                cost += float(data.get("total_cost_usd") or 0.0)
                                if cost > left:
                                    turn.stopped_at_cap = True
                        if turn.stopped_at_cap:
                            break
        except TimeoutError:
            turn.transport_error = "turn_timeout"
        except httpx.HTTPError as error:
            turn.transport_error = type(error).__name__
        finally:
            turn.keepalives = parser.comments
            turn.ended_wall = time.time()
            budget.spent = round(budget.spent + turn.server_cost(), 6)
        return turn


# ------------------------------------------------------------------- expectations


def metadata_truth(sql: str, db_path: Path) -> int | None:
    """The true count from the local metadata database (read-only), or None."""
    if not db_path.is_file():
        return None
    try:
        connection = sqlite3.connect(f"file:{quote(str(db_path.resolve()))}?mode=ro", uri=True)
        try:
            row = connection.execute(sql).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    return int(row[0]) if row and isinstance(row[0], int) else None


def contains_number(text: str, number: int) -> bool:
    plain = text.replace(",", "")
    return re.search(rf"(?<![0-9]){number}(?![0-9])", plain) is not None


def evaluate_turn(
    turn: Turn, expect: dict[str, Any], db_path: Path, prefix: str = ""
) -> list[Criterion]:
    """The pass criteria of one turn, from the suite's `expect` block."""
    out: list[Criterion] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        out.append(Criterion(f"{prefix}{name}", bool(passed), detail))

    done = turn.done or {}
    add(
        "stream_completed",
        turn.status_code == 200 and turn.transport_error is None and not turn.stopped_at_cap,
        f"http {turn.status_code}, transport {turn.transport_error}, "
        f"stopped_at_cap {turn.stopped_at_cap}",
    )
    add("done_last", turn.done_last, f"{len(turn.frames)} frames")
    if expect.get("done_status"):
        add(
            "done_status",
            done.get("status") == expect["done_status"],
            f"status {done.get('status')}, answer_status {done.get('answer_status')}",
        )
    if expect.get("no_error_frame"):
        errors = turn.of("error")
        add("no_error_frame", not errors, "; ".join(str(e.data.get("code")) for e in errors))
    answer = turn.answer
    if expect.get("answer_nonempty"):
        add("answer_nonempty", bool(answer.strip()), f"{len(answer)} characters")
    agents = turn.agents()
    for agent in expect.get("agents_include") or []:
        add(f"agent_{agent}", agent in agents, f"agents {agents}")
    if expect.get("no_agents"):
        add("no_agents", not agents, f"agents {agents}")
    if expect.get("min_distinct_agents"):
        add(
            "distinct_agents",
            len(agents) >= int(expect["min_distinct_agents"]),
            f"agents {agents}",
        )
    if expect.get("no_retrieval"):
        tools = [str(e.get("tool")) for e in turn.tool_events()]
        add("no_retrieval", not tools, f"tools {tools}")
    for spec in expect.get("tools_ok") or []:
        agent, tool = spec.get("agent"), spec.get("tool")
        minimum = int(spec.get("min_results") or 0)
        events = [
            e for e in turn.tool_events() if e.get("agent") == agent and e.get("tool") == tool
        ]
        good = [
            e
            for e in events
            if (e.get("status") == "ok" if minimum else e.get("status") in FINISHED_STATUSES)
            and int(e.get("result_count") or 0) >= minimum
        ]
        statuses = [f"{e.get('status')}/{e.get('result_count')}" for e in events]
        add(f"tool_{agent}_{tool}", bool(good), f"calls {statuses}")
    citations = turn.citations()
    chunks = [c for c in citations if c.get("source_kind") == "chunk" and c.get("chunk_id")]
    webs = [c for c in citations if c.get("source_kind") == "web"]
    if "chunk_citations_min" in expect:
        add(
            "chunk_citations",
            len(chunks) >= int(expect["chunk_citations_min"]),
            f"{len(chunks)} chunk citations",
        )
    if expect.get("chunk_prefixes_any"):
        prefixes = tuple(expect["chunk_prefixes_any"])
        ids = [str(c.get("chunk_id")) for c in chunks]
        add("chunk_prefix", any(i.startswith(prefixes) for i in ids), f"chunk ids {ids[:6]}")
    if "web_citations_min" in expect:
        add(
            "web_citations",
            len(webs) >= int(expect["web_citations_min"]),
            f"{len(webs)} web citations",
        )
    if expect.get("web_citation_agent"):
        agent = expect["web_citation_agent"]
        add(
            f"web_citation_from_{agent}",
            any(c.get("agent") == agent for c in webs),
            f"web citation agents {sorted({str(c.get('agent')) for c in webs})}",
        )
    lowered = answer.lower()
    if expect.get("content_any"):
        keys = [str(k) for k in expect["content_any"]]
        add("content_any", any(k.lower() in lowered for k in keys), f"any of {keys}")
    for index, group in enumerate(expect.get("content_all_groups") or []):
        keys = [str(k) for k in group]
        add(f"content_group_{index + 1}", any(k.lower() in lowered for k in keys), f"{keys}")
    for key in expect.get("content_none") or []:
        add(f"content_without_{key}", str(key).lower() not in lowered, "")
    if expect.get("truth_sql"):
        truth = metadata_truth(str(expect["truth_sql"]), db_path)
        add(
            "correct_number",
            truth is not None and contains_number(answer, truth),
            f"truth {truth} from {relative(db_path)}"
            if truth is not None
            else f"truth unavailable: {relative(db_path)} not readable",
        )
    for provider in expect.get("providers_include") or []:
        add(
            f"provider_{provider}",
            provider in turn.providers_succeeded(),
            f"succeeded {sorted(turn.providers_succeeded())}",
        )
    return out


def headers_ok(turn: Turn) -> Criterion:
    problems = [
        name
        for name, expected in STREAM_HEADERS.items()
        if expected not in turn.headers.get(name, "").lower()
    ]
    return Criterion("stream_headers", not problems, f"missing {problems}" if problems else "")


def streaming_criteria(turn: Turn) -> list[Criterion]:
    """T-UI-06 live: several token frames, the first well before `done`, spread in time."""
    times = turn.token_times
    first, done = turn.first_token_s, turn.done_s
    spread = (times[-1] - times[0]) if len(times) >= 2 else 0.0
    return [
        Criterion(
            f"{turn.key}.token_frames",
            len(times) >= STREAM_MIN_TOKEN_FRAMES,
            f"{len(times)} token frames",
        ),
        Criterion(
            f"{turn.key}.first_token_before_done",
            first is not None and done is not None and done - first >= STREAM_MIN_SPREAD_SECONDS,
            f"first token {first} s, done {done} s",
        ),
        Criterion(
            f"{turn.key}.tokens_spread",
            spread >= STREAM_MIN_SPREAD_SECONDS,
            f"token arrivals span {round(spread, 3)} s (buffering would collapse it)",
        ),
    ]


# ---------------------------------------------------------------------- health


def instance_identity(health: dict[str, Any] | None) -> dict[str, Any]:
    """Revision and instance attribution, where the app reports it (G32, G80)."""
    health = health or {}
    found = health.get("instance")
    instance: dict[str, Any] = found if isinstance(found, dict) else {}
    return {
        "started_at": health.get("started_at"),
        "revision": instance.get("revision") or health.get("revision"),
        "instance_id": instance.get("instance_id") or health.get("instance_id"),
        "source_commit": instance.get("source_commit") or health.get("source_commit"),
    }


def reduce_health(health: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(health, dict):
        return None
    components = health.get("components") or {}
    reduced: dict[str, Any] = {}
    for name, part in components.items():
        if not isinstance(part, dict):
            continue
        keep = {k: v for k, v in part.items() if k in ("status", "state", "detail")}
        if name == "providers":
            keep["detail"] = part.get("detail")
        if name == "conversation_memory":
            keep.update({k: part.get(k) for k in ("backend", "durable", "configured_backend")})
        if name == "tavily_mcp":
            keep.update({k: part.get(k) for k in ("state", "tools", "error_kind")})
        if name == "usage_limits":
            keep.update(part)
        reduced[name] = keep
    value: dict[str, Any] = ascii_value(
        {
            "status": health.get("status"),
            "service": health.get("service"),
            "started_at": health.get("started_at"),
            "checked_at": health.get("checked_at"),
            "identity": instance_identity(health),
            "components": reduced,
        }
    )
    return value


def health_criteria(health: dict[str, Any] | None, http_status: int | None) -> list[Criterion]:
    out = [Criterion("health_http_200", http_status == 200, f"http {http_status}")]
    health = health or {}
    components = health.get("components") or {}
    degraded = sorted(
        n for n, p in components.items() if isinstance(p, dict) and p.get("status") == "degraded"
    )
    out.append(Criterion("health_status_ok", health.get("status") == "ok", f"degraded {degraded}"))
    memory = components.get("conversation_memory") or {}
    out.append(
        Criterion(
            "memory_firestore_durable",
            memory.get("backend") == "firestore"
            and memory.get("durable") is True
            and memory.get("status") == "ok",
            f"backend {memory.get('backend')}, durable {memory.get('durable')}, "
            f"status {memory.get('status')}",
        )
    )
    detail = (components.get("providers") or {}).get("detail") or {}
    ready = sorted(
        p
        for p, v in detail.items()
        if isinstance(v, dict) and v.get("configured") and v.get("circuit") != "open"
    )
    out.append(
        Criterion(
            "providers_all_configured",
            len(ready) == PROVIDER_COUNT,
            f"configured with closed circuits: {ready}",
        )
    )
    credentials = (components.get("configuration") or {}).get("credentials") or {}
    out.append(Criterion("tavily_configured", credentials.get("tavily") is True, f"{credentials}"))
    return out


# ------------------------------------------------------------------------ runner


@dataclass
class Options:
    base: str
    groups: tuple[str, ...]
    suite: dict[str, Any]
    max_usd: float
    max_turns: int
    db_path: Path
    turn_timeout: float
    project: str | None = None
    region: str = "us-west2"
    service: str = "csci599-a2"
    concurrency: int | None = None
    heldout: Path | None = None
    durable_idle_seconds: float = 0.0
    durable_phase: str | None = None
    state_file: Path | None = None
    cold_samples: int = 1
    cold_paths: tuple[str, ...] = ("get-first", "post-first")
    cold_idle_seconds: float = 0.0
    scan_logs: bool = False
    require_instance_id: bool = False
    docs_paths: tuple[Path, ...] = ()
    sleep: Any = asyncio.sleep


class Run:
    def __init__(self, options: Options, http: httpx.AsyncClient) -> None:
        self.o = options
        self.client = Client(options.base, http)
        self.budget = Budget(options.max_usd, options.max_turns)
        self.turns: list[Turn] = []
        self.checks: dict[str, CheckResult] = {}
        self.health: dict[str, Any] | None = None
        self.gcloud_key_matches = 0
        self.extra: dict[str, Any] = {}

    def check(self, check_id: str) -> CheckResult:
        return self.checks.setdefault(check_id, CheckResult(check_id))

    def suite_expect(self, spec: dict[str, Any]) -> dict[str, Any]:
        return {**(self.o.suite.get("default_expect") or {}), **(spec.get("expect") or {})}

    async def turn(self, key: str, query: str, session: str, estimate: float) -> Turn | None:
        if not self.budget.reserve(key, estimate):
            return None
        turn = await self.client.chat(key, query, session, self.budget, self.o.turn_timeout)
        self.turns.append(turn)
        return turn

    async def read_health(self) -> tuple[dict[str, Any] | None, int | None]:
        response, _, _ = await self.client.get("/health")
        if response is None:
            return None, None
        try:
            payload = response.json()
        except ValueError:
            return None, response.status_code
        return (payload if isinstance(payload, dict) else None), response.status_code

    # ----- free checks

    async def base_checks(self) -> None:
        self.health, status = await self.read_health()
        smoke = self.check("T-LIVE-01")
        for criterion in health_criteria(self.health, status):
            smoke.criteria.append(criterion)
        page = self.check("T-LIVE-02")
        page.note = "HTTP part only (UI-07); the full chat flow is a separate browser check."
        response, seconds, error = await self.client.get("/")
        html = response.text if response is not None else ""
        page.add(
            "page_served",
            response is not None
            and response.status_code == 200
            and "text/html" in response.headers.get("content-type", ""),
            f"http {response.status_code if response else error}, {seconds} s",
        )
        sources = re.findall(r'(?:src|href)="([^"]+)"', html)
        absolute = [s for s in sources if re.match(r"(?i)https?://", s)]
        page.add("relative_asset_urls", bool(sources) and not absolute, f"absolute {absolute}")
        for asset in ("/static/app.js", "/static/styles.css"):
            got, _, err = await self.client.get(asset)
            page.add(
                f"asset_{asset.rsplit('/', 1)[-1]}",
                got is not None and got.status_code == 200,
                str(err or ""),
            )
            if asset.endswith(".js") and got is not None:
                script = got.text
                page.add(
                    "relative_api_url",
                    "/api/chat" in script and not re.search(r"https?://[^\"'\s]*/api/", script),
                    "app.js posts to the same origin",
                )
        self.extra["page_examples"] = re.findall(
            r'<button[^>]*class="example"[^>]*>([^<]+)</button>', html
        )
        smoke.add("page_loads", page.criteria[0].passed, page.criteria[0].detail)
        await self.validation_checks()

    async def validation_checks(self) -> None:
        check = self.check("GT-12")
        oversized = int((self.o.suite.get("validation") or {}).get("oversized_chars") or 8001)
        for name, query in (
            ("empty", ""),
            ("oversized", "x" * max(oversized, MAX_QUERY_CHARS + 1)),
        ):
            response = await self.client.post_json("/api/chat", {"query": query})
            body: dict[str, Any] = {}
            if response is not None:
                try:
                    parsed = response.json()
                    body = parsed if isinstance(parsed, dict) else {}
                except ValueError:
                    body = {}
            check.add(
                f"{name}_rejected_422",
                response is not None
                and response.status_code == 422
                and body.get("error") == "invalid_request"
                and bool(body.get("message")),
                f"http {response.status_code if response else None}, "
                f"message {ascii_text(str(body.get('message') or ''))[:160]}",
            )

    # ----- suite turns

    async def suite_turns(self) -> None:
        for spec in self.o.suite.get("turns") or []:
            if not set(spec.get("groups") or []) & set(self.o.groups):
                continue
            key = str(spec["id"])
            turn = await self.turn(
                key, str(spec["query"]), uuid4().hex, float(spec["estimate_usd"])
            )
            for check_id in spec.get("checks") or []:
                result = self.check(check_id)
                if turn is None:
                    result.add(f"{key}.sent", False, "skipped by the caps")
                    continue
                result.criteria.extend(
                    evaluate_turn(turn, self.suite_expect(spec), self.o.db_path, f"{key}.")
                )
            if turn is None or turn.status_code != 200:
                continue
            if "T-UI-06" in (spec.get("checks") or []):
                self.check("T-UI-06").criteria.extend(streaming_criteria(turn))
            if key == "rag-docstring":
                self.check("T-LIVE-01").criteria.append(headers_ok(turn))
                await self.chunk_link(turn)

    async def chunk_link(self, turn: Turn) -> None:
        check = self.check("GT-02")
        chunk_ids = [str(c["chunk_id"]) for c in turn.citations() if c.get("chunk_id")]
        if not chunk_ids:
            check.add("chunk_link_opens", False, "no chunk citation to open")
            return
        response, _, error = await self.client.get("/api/chunks/" + quote(chunk_ids[0], safe=""))
        text = response.text if response is not None else ""
        check.add(
            "chunk_link_opens",
            response is not None and response.status_code == 200 and chunk_ids[0] in text,
            f"{chunk_ids[0]}: http {response.status_code if response else error}",
        )

    async def concurrency_turns(self) -> None:
        spec = self.o.suite.get("concurrency") or {}
        if not set(spec.get("groups") or []) & set(self.o.groups):
            return
        streams = int(self.o.concurrency or spec.get("streams") or 10)
        estimate = float(spec.get("estimate_usd_per_turn") or 0.05)
        check, grader = self.check("T-REL-02"), self.check("GT-14")
        # The streams start together, so the whole batch must fit the caps up front.
        if not self.budget.reserve(f"concurrent-1..{streams}", estimate * streams):
            check.add("streams_sent", False, "skipped by the caps")
            grader.add("streams_sent", False, "skipped by the caps")
            return
        self.budget.turns += streams - 1
        if self.budget.turns > self.budget.max_turns:
            self.budget.turns -= streams
            self.budget.skipped.append({"turn": "concurrency", "reason": "--max-turns"})
            check.add("streams_sent", False, "skipped by --max-turns")
            grader.add("streams_sent", False, "skipped by --max-turns")
            return
        reserved = list(range(streams))
        results = await asyncio.gather(
            *(
                self.client.chat(
                    f"concurrent-{i + 1}",
                    str(spec["query"]),
                    uuid4().hex,
                    self.budget,
                    self.o.turn_timeout,
                )
                for i in reserved
            )
        )
        self.turns.extend(results)
        complete = [
            t
            for t in results
            if t.status_code == 200
            and t.done_last
            and (t.done or {}).get("status") == "completed"
            and not t.of("error")
            and t.token_times
        ]
        overlap = max(
            (
                sum(1 for u in results if u.started_wall <= t.started_wall <= u.ended_wall)
                for t in results
            ),
            default=0,
        )
        for result in (check, grader):
            result.add("streams_sent", len(reserved) == streams, f"{len(reserved)} of {streams}")
            result.add(
                "all_streams_completed",
                len(complete) == len(results) == streams,
                f"{len(complete)} of {len(results)} completed without an error frame",
            )
            result.add("streams_overlapped", overlap >= min(streams, 2), f"max overlap {overlap}")

    # ----- aggregates over the run's turns

    def aggregates(self) -> None:
        live = [t for t in self.turns if t.status_code == 200]
        if not live:
            return
        if {"smoke", "full"} & set(self.o.groups):
            self.providers_check(live)
            answered = next(
                c for c in self.check("T-LIVE-05").criteria if c.name == "every_provider_answered"
            )
            self.check("T-LIVE-01").criteria.append(answered)
        if "full" in self.o.groups:
            self.multi_agent_check(live)
            self.mcp_sharing_check(live)
            self.docs_check(live)

    def providers_check(self, live: list[Turn]) -> None:
        check = self.check("T-LIVE-05")
        succeeded = set().union(*(t.providers_succeeded() for t in live))
        check.add(
            "every_provider_answered",
            set(PROVIDERS) <= succeeded,
            f"succeeded {sorted(succeeded)} of {list(PROVIDERS)}",
        )
        routes = [r for t in live for r in t.llm_routes()]
        fallbacks = [
            r
            for r in routes
            if r.get("dimension") == "fallback" or r.get("rule_id") == FALLBACK_RULE_ID
        ]
        check.add(
            "no_fallback_under_normal_conditions",
            bool(routes) and not fallbacks,
            f"{len(fallbacks)} of {len(routes)} route decisions were fallbacks",
        )
        wrong = []
        for route in routes:
            if route in fallbacks:
                continue
            try:
                primary = TIER_ORDER[Tier(str(route.get("tier")))][0]
            except ValueError:
                wrong.append(f"{route.get('rule_id')}: unknown tier {route.get('tier')}")
                continue
            if route.get("provider") != primary:
                wrong.append(f"{route.get('rule_id')}: {route.get('provider')} != {primary}")
        check.add("routes_use_tier_primary", bool(routes) and not wrong, "; ".join(wrong[:6]))
        health_ok = next(
            (c for c in health_criteria(self.health, 200) if c.name == "providers_all_configured"),
            None,
        )
        if health_ok is not None:
            check.criteria.append(health_ok)

    def multi_agent_check(self, live: list[Turn]) -> None:
        check = self.check("T-LIVE-04")
        multi = [t.key for t in live if len(t.agents()) >= 2]
        check.add("two_agents_in_one_turn", bool(multi), f"turns {multi}")
        firsts = sorted({r for r in (t.first_route() for t in live) if r in AGENTS})
        check.add("different_routes_across_turns", len(firsts) >= 2, f"first routes {firsts}")

    def mcp_sharing_check(self, live: list[Turn]) -> None:
        check = self.check("T-LIVE-08")
        calls = [
            (t.key, e)
            for t in live
            for e in t.tavily_calls()
            if e.get("tool") == "tavily_search"
            and e.get("status") == "ok"
            and int(e.get("result_count") or 0) > 0
        ]
        by_agent: dict[str, list[str]] = {}
        for _key, event in calls:
            by_agent.setdefault(str(event.get("agent")), []).append(
                json.dumps(event.get("arguments") or event.get("query"), sort_keys=True)
            )
        for agent in ("research", "summary"):
            check.add(
                f"tavily_search_ok_by_{agent}",
                bool(by_agent.get(agent)),
                f"{len(by_agent.get(agent) or [])} successful calls",
            )
        research, summary = set(by_agent.get("research") or []), set(by_agent.get("summary") or [])
        check.add(
            "different_arguments_per_agent",
            bool(research) and bool(summary) and research != summary,
            "the two agents searched with their own arguments",
        )

    def docs_check(self, live: list[Turn]) -> None:
        check = self.check("GT-15")
        paths = [p for p in self.o.docs_paths if p.is_file()]
        if not paths:
            check.add("docs_present", False, "no architecture or section docs found")
            return
        text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in paths)
        check.note = "Compared with " + ", ".join(relative(p) for p in paths)
        rules = sorted(
            {
                str(r.get("matched_rule_id") or r.get("rule_id"))
                for t in live
                for r in t.llm_routes()
                if r.get("rule_id") != FALLBACK_RULE_ID
            }
        )
        missing = [r for r in rules if f"`{r}`" not in text]
        check.add("observed_rules_documented", bool(rules) and not missing, f"missing {missing}")
        types = sorted({str(e.get("type")) for t in live for e in t.trace()})
        undocumented = [t for t in types if f"`{t}`" not in text]
        check.add("observed_trace_types_documented", not undocumented, f"missing {undocumented}")
        agents = sorted({a for t in live for a in t.agents()})
        absent = [a for a in agents if a not in text.lower()]
        check.add("observed_agents_documented", not absent, f"missing {absent}")

    # ----- durable state across instances (T-LIVE-07, GT-05, GT-13)

    async def durable(self) -> None:
        spec = self.o.suite.get("durable") or {}
        estimate = float(spec.get("estimate_usd_per_turn") or 0.02)
        word = str(spec["code_word"])
        live07, gt05, gt13 = self.check("T-LIVE-07"), self.check("GT-05"), self.check("GT-13")
        phase = self.o.durable_phase
        state: dict[str, Any]
        if phase in (None, "turn1"):
            session = uuid4().hex
            before, _ = await self.read_health()
            first = await self.turn("durable-turn1", str(spec["turn1"]), session, estimate)
            if first is None:
                live07.add("turn1_sent", False, "skipped by the caps")
                return
            after, _ = await self.read_health()
            state = {
                "schema": "a2-m8-durable-state/1",
                "base": self.o.base,
                "session_id": session,
                "turn1_started": first.started_wall,
                "turn1_ended": first.ended_wall,
                "turn1_completed": (first.done or {}).get("status") == "completed",
                "identity_before": instance_identity(before),
                "identity_turn1": instance_identity(after),
            }
            if phase == "turn1":
                assert self.o.state_file is not None
                self.o.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="ascii")
                live07.status = "recorded"
                live07.note = (
                    "Phase 1 recorded; force new instances (./deploy.sh --redeploy, with "
                    "approval), then run --durable-phase followup with the same state file."
                )
                live07.add("turn1_completed", bool(state["turn1_completed"]), "")
                return
            if self.o.durable_idle_seconds > 0:
                print(
                    f"waiting {self.o.durable_idle_seconds:.0f} s idle for the instance to stop",
                    file=sys.stderr,
                )
                await self.o.sleep(self.o.durable_idle_seconds)
        else:
            assert self.o.state_file is not None
            state = json.loads(self.o.state_file.read_text(encoding="ascii"))
            if state.get("base") != self.o.base:
                live07.add("same_service", False, "the state file names another URL")
                return
        session = str(state["session_id"])
        later, _ = await self.read_health()
        identity_now = instance_identity(later)
        followup = await self.turn("durable-followup", str(spec["followup"]), session, estimate)
        if followup is None:
            live07.add("followup_sent", False, "skipped by the caps")
            return
        after_followup, _ = await self.read_health()
        identity_after = instance_identity(after_followup)
        live07.add("turn1_completed", bool(state.get("turn1_completed")), "")
        started = parse_time(identity_after.get("started_at"))
        live07.add(
            "new_process_after_turn1",
            started is not None and started > float(state["turn1_ended"]),
            f"process started {identity_after.get('started_at')}, turn 1 ended "
            f"{datetime.fromtimestamp(float(state['turn1_ended']), UTC).isoformat()}",
        )
        old_id = (state.get("identity_turn1") or {}).get("instance_id")
        new_id = identity_after.get("instance_id")
        if old_id or new_id or self.o.require_instance_id:
            live07.add(
                "different_instance_id",
                bool(old_id) and bool(new_id) and old_id != new_id,
                f"turn 1 {old_id}, follow-up {new_id}",
            )
        else:
            live07.note = (
                "The app reports no instance ID (audit G32): the new process is shown by "
                "/health started_at only. Proposed hook: ADR 0081 section 6."
            )
        if phase == "followup":
            old_rev = (state.get("identity_turn1") or {}).get("revision")
            new_rev = identity_after.get("revision")
            if old_rev or new_rev:
                live07.add(
                    "new_revision", bool(new_rev) and new_rev != old_rev, f"{old_rev} -> {new_rev}"
                )
        loads = followup.trace("state_load")
        load = loads[0] if loads else {}
        live07.add(
            "state_loaded_from_durable_store",
            load.get("durable") is True
            and load.get("status") == "ok"
            and int(load.get("messages") or 0) > 0,
            f"state_load {pick(load, ('checkpointer', 'durable', 'status', 'messages'))}",
        )
        for criterion in evaluate_turn(
            followup, {"content_any": [word]}, self.o.db_path, "followup."
        ):
            live07.criteria.append(criterion)
            gt05.criteria.append(criterion)
        # The session ID is a bearer value for that conversation: only its suffix is kept.
        kept = {k: v for k, v in state.items() if k != "session_id"}
        kept["session_id_suffix"] = session[-6:]
        self.extra["durable"] = {"state": ascii_value(kept), "identity_followup": identity_now}
        await self.history(session, live07)
        reset = await self.turn(
            "reset-new-session", str(spec["reset_question"]), uuid4().hex, estimate
        )
        if reset is None:
            gt13.add("reset_sent", False, "skipped by the caps")
            return
        gt13.criteria.extend(
            evaluate_turn(
                reset,
                {"done_status": "completed", "content_none": [word]},
                self.o.db_path,
                "reset.",
            )
        )
        new_load = (reset.trace("state_load") or [{}])[0]
        gt13.add(
            "new_session_starts_empty",
            int(new_load.get("messages") or 0) == 0,
            f"state_load messages {new_load.get('messages')}",
        )

    async def history(self, session: str, check: CheckResult) -> None:
        """The stored conversation, if the app has the history route (M6, G60)."""
        response, _, _ = await self.client.get(f"/api/sessions/{session}/messages")
        if response is None or response.status_code == 404:
            self.extra["history_route"] = "absent"
            return
        try:
            body = response.json()
        except ValueError:
            body = {}
        memory = body.get("memory") or {}
        check.add(
            "history_reads_stored_turns",
            response.status_code == 200
            and body.get("status") == "ok"
            and int(body.get("stored_messages") or 0) >= 2
            and memory.get("backend") == "firestore",
            f"http {response.status_code}, status {body.get('status')}, stored "
            f"{body.get('stored_messages')}, backend {memory.get('backend')}",
        )

    # ----- cold start (T-LIVE-06, GT-01)

    async def cold(self) -> None:
        spec = self.o.suite.get("cold") or {}
        estimate = float(spec.get("estimate_usd_per_turn") or 0.08)
        skew = float(spec.get("new_instance_skew_seconds") or 30)
        check, grader = self.check("T-LIVE-06"), self.check("GT-01")
        samples: list[dict[str, Any]] = []
        for path in self.o.cold_paths:
            for index in range(self.o.cold_samples):
                if self.o.cold_idle_seconds > 0:
                    print(
                        f"cold {path} {index + 1}: waiting {self.o.cold_idle_seconds:.0f} s idle",
                        file=sys.stderr,
                    )
                    await self.o.sleep(self.o.cold_idle_seconds)
                key = f"cold-{path}-{index + 1}"
                t0 = time.time()
                sample: dict[str, Any] = {"key": key, "path": path}
                expect: dict[str, Any] = {
                    "done_status": "completed",
                    "no_error_frame": True,
                    "answer_nonempty": True,
                }
                if path == "get-first":
                    page, seconds, error = await self.client.get("/")
                    sample["page_status"] = page.status_code if page is not None else error
                    sample["page_seconds"] = seconds
                    html = page.text if page is not None else ""
                    examples = re.findall(
                        r'<button[^>]*class="example"[^>]*>([^<]+)</button>', html
                    )
                    web = [e for e in examples if "latest" in e.lower() or "new in" in e.lower()]
                    query = web[0].strip() if web else str(spec["get_first_fallback_query"])
                    await self.client.get("/static/app.js")
                    await self.client.get("/static/styles.css")
                    health, _ = await self.read_health()
                    await self.o.sleep(float(spec.get("get_first_pause_seconds") or 25))
                    expect["tools_ok"] = [
                        {"agent": "research", "tool": "tavily_search", "min_results": 1}
                    ]
                    turn = await self.turn(key, query, uuid4().hex, estimate)
                else:
                    turn = await self.turn(
                        key, str(spec["post_first_query"]), uuid4().hex, estimate
                    )
                    health, _ = await self.read_health()
                started = parse_time((health or {}).get("started_at"))
                sample["process_started_at"] = (health or {}).get("started_at")
                sample["new_instance"] = started is not None and started >= t0 - skew
                if turn is None:
                    sample["sent"] = False
                    samples.append(sample)
                    continue
                criteria = evaluate_turn(turn, expect, self.o.db_path, f"{key}.")
                if path == "get-first":
                    criteria.insert(
                        0,
                        Criterion(
                            f"{key}.page_loaded",
                            sample["page_status"] == 200,
                            f"{sample['page_seconds']} s",
                        ),
                    )
                criteria.insert(
                    0,
                    Criterion(
                        f"{key}.new_instance",
                        bool(sample["new_instance"]),
                        f"process started {sample['process_started_at']}",
                    ),
                )
                sample.update(
                    ttfb_s=turn.ttfb_s, first_token_s=turn.first_token_s, done_s=turn.done_s
                )
                samples.append(sample)
                check.criteria.extend(criteria)
                if path == "get-first":
                    grader.criteria.extend(criteria)
        for path in self.o.cold_paths:
            taken = [s for s in samples if s["path"] == path and s.get("sent", True)]
            check.add(
                f"{path}_samples",
                len(taken) >= self.o.cold_samples,
                f"{len(taken)} of {self.o.cold_samples}",
            )
        self.extra["cold_samples"] = ascii_value(samples)

    # ----- spoofed X-Forwarded-For (ADR 0045, ADR 0090 B11)

    async def spoof(self) -> None:
        """The per-client limit follows the real address, whatever X-Forwarded-For a
        client sends. Needs a probe revision with a turn limit of at most
        `max_probe_limit`: its turns spend that limit, each with a spoofed header, and
        then every spoofed shape must be refused with HTTP 429. Only the shapes are
        recorded, never an address (the spoofed ones are RFC 5737 documentation
        addresses)."""
        spec = self.o.suite.get("spoof") or {}
        check = self.check("T-SPOOF")
        check.note = (
            "ADR 0045 live probe of the per-client limit, with ADR 0090 B11's duplicate lines."
        )
        part = ((self.health or {}).get("components") or {}).get("usage_limits") or {}
        limit = part.get("turns_per_hour_per_client")
        if not spec.get("shapes"):
            check.status = "not_run"
            check.note += " The query set has no spoof block."
            return
        if not isinstance(limit, int) or not 0 < limit <= int(spec.get("max_probe_limit") or 5):
            check.status = "not_run"
            check.note += (
                f" The service allows {limit} turns per hour per client; the probe needs a "
                "probe revision with RATE_LIMIT_TURNS_PER_HOUR of at most "
                f"{spec.get('max_probe_limit')} (then redeploy with the approved value)."
            )
            return
        shapes = [(str(s["label"]), [tuple(h) for h in s["headers"]]) for s in spec["shapes"]]
        estimate = float(spec.get("estimate_usd_per_turn") or 0.01)
        sent: list[dict[str, Any]] = []
        for index in range(limit):
            label, headers = shapes[index % len(shapes)]
            if not self.budget.reserve(f"spoof-allowed-{index + 1}", estimate):
                check.add("probe_sent", False, "skipped by the caps")
                return
            turn = await self.client.chat(
                f"spoof-allowed-{index + 1}", str(spec["query"]), uuid4().hex, self.budget,
                self.o.turn_timeout, extra_headers=headers,
            )  # fmt: skip
            self.turns.append(turn)
            sent.append(
                {"phase": "within the limit", "shape": label, "http_status": turn.status_code}
            )
        self.budget.rate_limited = False  # a refusal below is the expected result
        check.add(
            "turns_within_the_limit_answer",
            all(row["http_status"] == 200 for row in sent),
            f"{[row['http_status'] for row in sent]}",
        )
        for label, headers in shapes:
            self.budget.rate_limited = False  # each refusal here is expected, not a stop
            if not self.budget.reserve(f"spoof-{label}", 0.0):
                check.add(f"refused_{label}", False, "skipped by the caps")
                continue
            turn = await self.client.chat(
                f"spoof-{label}", str(spec["query"]), uuid4().hex, self.budget,
                self.o.turn_timeout, extra_headers=headers,
            )  # fmt: skip
            self.turns.append(turn)
            error = (turn.body or {}).get("error") if isinstance(turn.body, dict) else None
            sent.append(
                {
                    "phase": "past the limit",
                    "shape": label,
                    "http_status": turn.status_code,
                    "error": error,
                }
            )
            check.add(
                f"refused_{label.replace(' ', '_')}",
                turn.status_code == 429 and error == "rate_limited",
                f"http {turn.status_code}, error {error}",
            )
        self.budget.rate_limited = False
        self.extra["spoof_probe"] = sent

    # ----- deployed settings (T-DEP-02, T-SEC-02 configuration part)

    def gcloud_read(self, args: list[str]) -> str | None:
        if not any(tuple(args[: len(prefix)]) == prefix for prefix in READ_ONLY_GCLOUD):
            raise ValueError("verify_live.py runs read-only gcloud commands only")
        try:
            done = subprocess.run(
                ["gcloud", *args, "--quiet"], capture_output=True, text=True, timeout=120
            )
        except (OSError, subprocess.SubprocessError):
            return None
        self.gcloud_key_matches += key_matches(done.stdout)
        return done.stdout if done.returncode == 0 else None

    def gcloud_json(self, args: list[str]) -> dict[str, Any] | None:
        """A read-only gcloud query as a JSON object; None if it failed or is not JSON."""
        raw = self.gcloud_read(args)
        try:
            value = json.loads(raw) if raw else None
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def settings(self) -> None:
        check, sec = self.check("T-DEP-02"), self.check("T-SEC-02")
        sec.note = (
            "Deployment part: value-free configuration reads and a key-pattern scan of every "
            "received byte; the image part is M7's."
        )
        if not self.o.project:
            check.status = sec.status = "not_run"
            check.note = "needs --project"
            return
        expected = load_service_env()
        scope = ["--project", self.o.project, "--region", self.o.region]
        service = self.gcloud_json(
            [
                "run",
                "services",
                "describe",
                self.o.service,
                *scope,
                f"--format={SERVICE_PROJECTION}",
            ]
        )
        if service is None:
            check.add("service_readable", False, "gcloud run services describe gave no JSON")
            sec.add("no_key_shaped_strings_in_gcloud_output", self.gcloud_key_matches == 0, "")
            return
        settings_view, criteria = compare_settings(service, expected, self.o.project)
        check.criteria.extend(criteria)
        policy = self.gcloud_json(
            ["run", "services", "get-iam-policy", self.o.service, *scope, "--format=json(bindings)"]
        )
        bindings = [b for b in (policy or {}).get("bindings") or [] if isinstance(b, dict)]
        public = any(
            b.get("role") == "roles/run.invoker" and "allUsers" in (b.get("members") or [])
            for b in bindings
        )
        check.add("public_invoker", public, "allUsers has roles/run.invoker")
        revision = (service.get("status") or {}).get("latestReadyRevisionName")
        digest = None
        if revision:
            described = self.gcloud_json(
                ["run", "revisions", "describe", str(revision), *scope, "--format=json(status)"]
            )
            digest = ((described or {}).get("status") or {}).get("imageDigest")
        image = str(settings_view.get("image") or "")
        check.add(
            "revision_runs_the_deployed_digest",
            bool(digest) and image.endswith(str(digest).rsplit("@", 1)[-1]),
            f"revision {revision}, digest {digest}",
        )
        settings_view["revision"] = revision
        settings_view["revision_digest"] = digest
        self.extra["deployed_settings"] = ascii_value(settings_view)
        check.criteria.append(usage_limits_criterion(self.health, expected))
        sec.add(
            "keys_are_secret_references",
            criteria_passed(criteria, "keys_are_secret_references"),
            "",
        )
        if self.o.scan_logs:
            log_raw = self.gcloud_read(
                [
                    "logging",
                    "read",
                    'resource.type="cloud_run_revision" AND '
                    f'resource.labels.service_name="{self.o.service}"',
                    "--project",
                    self.o.project,
                    "--freshness=2d",
                    "--limit=2000",
                    "--format=json(textPayload,jsonPayload,httpRequest.requestUrl)",
                ]
            )
            sec.add("logs_readable", log_raw is not None, "")
        sec.add(
            "no_key_shaped_strings_in_gcloud_output",
            self.gcloud_key_matches == 0,
            f"{self.gcloud_key_matches} matches (values never recorded)",
        )

    # ----- held-out suite (T-LIVE-03)

    async def heldout(self) -> None:
        assert self.o.heldout is not None
        suite = json.loads(self.o.heldout.read_text(encoding="utf-8"))
        items = suite.get("queries") or suite.get("items") or []
        check = self.check("T-LIVE-03")
        check.status = "recorded"
        check.note = (
            f"{relative(self.o.heldout)} (sha256 {sha256_file(self.o.heldout)}); "
            "scored by the suite's own criteria."
        )
        sessions: dict[str, str] = {}
        for item in items:
            session_key = str(item.get("session") or item.get("id"))
            session = sessions.setdefault(session_key, uuid4().hex)
            turn = await self.turn(
                f"heldout-{item.get('id')}",
                str(item["query"]),
                session,
                float(item.get("estimate_usd") or 0.1),
            )
            if turn is None:
                check.add(f"{item.get('id')}.sent", False, "skipped by the caps")
                continue
            check.criteria.extend(
                evaluate_turn(turn, self.suite_expect({}), self.o.db_path, f"{item.get('id')}.")
            )

    # ----- the whole run

    async def execute(self) -> None:
        await self.base_checks()
        if "settings" in self.o.groups:
            self.settings()
        if {"smoke", "full"} & set(self.o.groups):
            await self.suite_turns()
            await self.concurrency_turns()
        if "durable" in self.o.groups:
            await self.durable()
        if "cold" in self.o.groups:
            await self.cold()
        if "spoof" in self.o.groups:
            await self.spoof()
        if self.o.heldout is not None:
            await self.heldout()
        self.aggregates()
        sec = self.check("T-SEC-02")
        sec.add(
            "no_key_shaped_strings_received",
            self.client.key_matches == 0,
            f"{self.client.key_matches} matches over {self.client.requests} requests "
            "(values never recorded)",
        )


def usage_limits_criterion(health: dict[str, Any] | None, expected: dict[str, str]) -> Criterion:
    """The limits the app applies (its `/health` usage_limits) are the deployed values."""
    part = ((health or {}).get("components") or {}).get("usage_limits") or {}
    turns, spend = part.get("turns_per_hour_per_client"), part.get("daily_spend_limit_usd")
    want_turns = int(expected["RATE_LIMIT_TURNS_PER_HOUR"]) or None
    want_spend = float(expected["DAILY_SPEND_LIMIT_USD"]) or None
    return Criterion(
        "usage_limits_as_deployed",
        turns == want_turns and spend == want_spend,
        f"/health: {turns} turns per hour per client, USD {spend} per day "
        f"({part.get('scope')}); expected {want_turns} and {want_spend}",
    )


def tavily_credits(event: dict[str, Any]) -> int:
    """Estimated Tavily credits of one call: an advanced search costs 2, others 1."""
    arguments = event.get("arguments")
    depth = arguments.get("search_depth") if isinstance(arguments, dict) else None
    return 2 if depth == "advanced" else 1


def criteria_passed(criteria: list[Criterion], name: str) -> bool:
    return any(c.name == name and c.passed for c in criteria)


def compare_settings(
    service: dict[str, Any], expected: dict[str, str], project: str
) -> tuple[dict[str, Any], list[Criterion]]:
    """T-DEP-02: the deployed service against deploy/service.env, without any value."""
    template = (service.get("spec") or {}).get("template") or {}
    annotations = (template.get("metadata") or {}).get("annotations") or {}
    spec = template.get("spec") or {}
    containers = spec.get("containers") or [{}]
    container = containers[0] if containers else {}
    limits = (container.get("resources") or {}).get("limits") or {}
    probe = container.get("startupProbe") or {}
    env = container.get("env") or []
    # Names and secret references only: a literal value is never kept.
    env_view = [
        {
            "name": e.get("name"),
            # "reference", not "secret": a Secret Manager ID under a "secret" key reads to
            # Gitleaks' generic-api-key rule as a key value.
            "reference": ((e.get("valueFrom") or {}).get("secretKeyRef") or {}).get("name"),
            "version": ((e.get("valueFrom") or {}).get("secretKeyRef") or {}).get("key"),
            "literal": "value" in e,
        }
        for e in env
        if isinstance(e, dict)
    ]
    view: dict[str, Any] = {
        "image": container.get("image"),
        "timeout_seconds": spec.get("timeoutSeconds"),
        "concurrency": spec.get("containerConcurrency"),
        "service_account": spec.get("serviceAccountName"),
        "limits": limits,
        "annotations": {
            k: v for k, v in annotations.items() if "googleapis.com" in k or "knative" in k
        },
        "service_annotations": {
            k: v
            for k, v in ((service.get("metadata") or {}).get("annotations") or {}).items()
            if k == "run.googleapis.com/ingress"
        },
        "labels": (service.get("metadata") or {}).get("labels"),
        "startup_probe": probe,
        "env": env_view,
    }
    out: list[Criterion] = []
    deadline = float(Settings.model_fields["turn_deadline_seconds"].default)
    needed = deadline + STREAM_GRACE_SECONDS + CANCEL_WAIT_SECONDS + COLD_START_ALLOWANCE_SECONDS
    timeout = int(spec.get("timeoutSeconds") or 0)
    out.append(
        Criterion(
            "timeout_covers_turn",
            timeout >= needed,
            f"{timeout} s >= {needed:.0f} s (deadline + grace + cancel wait + cold start)",
        )
    )
    out.append(
        Criterion(
            "timeout_as_configured", str(timeout) == expected["TIMEOUT_SECONDS"], f"{timeout}"
        )
    )
    out.append(
        Criterion(
            "concurrency",
            str(spec.get("containerConcurrency")) == expected["CONCURRENCY"],
            f"{spec.get('containerConcurrency')}",
        )
    )
    out.append(
        Criterion(
            "max_instances",
            str(annotations.get("autoscaling.knative.dev/maxScale")) == expected["MAX_INSTANCES"],
            f"{annotations.get('autoscaling.knative.dev/maxScale')}",
        )
    )
    out.append(
        Criterion(
            "min_instances",
            str(annotations.get("autoscaling.knative.dev/minScale", "0"))
            == expected["MIN_INSTANCES"],
            f"{annotations.get('autoscaling.knative.dev/minScale', '0')}",
        )
    )
    out.append(
        Criterion("memory", limits.get("memory") == expected["MEMORY"], f"{limits.get('memory')}")
    )
    cpu = str(limits.get("cpu") or "")
    cpu_count = float(cpu[:-1]) / 1000 if cpu.endswith("m") else float(cpu or 0)
    out.append(Criterion("cpu", cpu_count == float(expected["CPU"]), cpu))
    throttling = str(annotations.get("run.googleapis.com/cpu-throttling", "true")).lower()
    out.append(Criterion("cpu_throttling", throttling == expected["CPU_THROTTLING"], throttling))
    boost = str(annotations.get("run.googleapis.com/startup-cpu-boost", "false")).lower()
    out.append(Criterion("cpu_boost", boost == expected["CPU_BOOST"], boost))
    environment = annotations.get("run.googleapis.com/execution-environment")
    out.append(
        Criterion(
            "execution_environment",
            environment == expected["EXECUTION_ENVIRONMENT"],
            f"{environment}",
        )
    )
    path = ((probe.get("httpGet") or {}).get("path")) if isinstance(probe, dict) else None
    out.append(
        Criterion("startup_probe", path == expected["STARTUP_PROBE_PATH"], f"httpGet.path {path}")
    )
    account = f"{expected['RUNTIME_SA_NAME']}@{project}.iam.gserviceaccount.com"
    out.append(
        Criterion(
            "runtime_service_account",
            spec.get("serviceAccountName") == account,
            f"{spec.get('serviceAccountName')}",
        )
    )
    image = str(container.get("image") or "")
    registry = f"{expected['GCP_REGION']}-docker.pkg.dev/{project}"
    base = f"{registry}/{expected['AR_REPOSITORY']}/{expected['IMAGE_NAME']}@sha256:"
    out.append(Criterion("image_by_digest", image.startswith(base), image))
    names = {str(e["name"]) for e in env_view}
    out.append(
        Criterion(
            "state_backend_set",
            {"STATE_BACKEND", "FIRESTORE_DATABASE"} <= names,
            "STATE_BACKEND and FIRESTORE_DATABASE are set (their values are confirmed by /health)",
        )
    )
    wrong = []
    for name in expected["SECRET_ENV_NAMES"].split():
        entry = next((e for e in env_view if e["name"] == name), None)
        if (
            entry is None
            or entry["literal"]
            or entry["reference"] != secret_id(expected["SECRET_PREFIX"], name)
        ):
            wrong.append(name)
    out.append(
        Criterion("keys_are_secret_references", not wrong, f"not a secret reference: {wrong}")
    )
    labels = (service.get("metadata") or {}).get("labels") or {}
    out.append(
        Criterion(
            "labels",
            labels.get("app") == expected["LABEL_APP"] and bool(labels.get("source_commit")),
            f"app {labels.get('app')}, source_commit {labels.get('source_commit')}",
        )
    )
    ingress = view["service_annotations"].get("run.googleapis.com/ingress")
    out.append(Criterion("ingress_all", ingress in (None, "all"), f"{ingress}"))
    return view, out


# ------------------------------------------------------------------------- plan


def planned_turns(
    suite: dict[str, Any], groups: Sequence[str], options: argparse.Namespace
) -> list[tuple[str, float]]:
    plan: list[tuple[str, float]] = []
    chosen = set(groups)
    if chosen & {"smoke", "full"}:
        for spec in suite.get("turns") or []:
            if set(spec.get("groups") or []) & chosen:
                plan.append((str(spec["id"]), float(spec["estimate_usd"])))
        concurrency = suite.get("concurrency") or {}
        if set(concurrency.get("groups") or []) & chosen:
            streams = int(options.concurrency or concurrency.get("streams") or 10)
            plan += [
                (f"concurrent-{i + 1}", float(concurrency["estimate_usd_per_turn"]))
                for i in range(streams)
            ]
    if "durable" in chosen:
        each = float(suite["durable"]["estimate_usd_per_turn"])
        if options.durable_phase != "followup":
            plan.append(("durable-turn1", each))
        if options.durable_phase != "turn1":
            plan += [("durable-followup", each), ("reset-new-session", each)]
    if "spoof" in chosen:
        each = float(suite["spoof"]["estimate_usd_per_turn"])
        plan += [
            (f"spoof-allowed-{i + 1}", each) for i in range(int(suite["spoof"]["max_probe_limit"]))
        ]
    if "cold" in chosen:
        each = float(suite["cold"]["estimate_usd_per_turn"])
        paths = [p for p in options.cold_paths.split(",") if p]
        plan += [(f"cold-{p}-{i + 1}", each) for p in paths for i in range(options.cold_samples)]
    return plan


def print_plan(suite: dict[str, Any], groups: Sequence[str], options: argparse.Namespace) -> None:
    turns = planned_turns(suite, groups, options)
    print(f"Groups: {', '.join(groups)}; prices verified on {PRICES_VERIFIED_ON.isoformat()}")
    print(
        "Free checks with every --live run: /health, the page and assets, input validation (GT-12)."
    )
    for key, estimate in turns:
        print(f"  turn {key}: estimate USD {estimate:.3f}")
    total = sum(e for _, e in turns)
    print(
        f"{len(turns)} chat turns, estimated USD {total:.3f} "
        f"(pass --max-usd; hard limit {HARD_MAX_USD:.2f})."
    )
    if "settings" in groups:
        print(
            "settings: read-only gcloud projections (T-DEP-02, T-SEC-02); needs --project; "
            "no chat turn."
        )
    if "cold" in groups and options.cold_idle_seconds:
        waits = options.cold_samples * len(options.cold_paths.split(","))
        print(f"cold: {waits} idle waits of {options.cold_idle_seconds:.0f} s.")


# ------------------------------------------------------------------------- main


def build_report(
    run: Run, options: Options, started: str, git_start: dict[str, Any], suite_path: Path
) -> dict[str, Any]:
    checks = {cid: result.as_dict() for cid, result in sorted(run.checks.items())}
    verdicts = [r.passed for r in run.checks.values() if r.passed is not None]
    spend = {
        "server_usd": round(sum(t.server_cost() for t in run.turns), 6),
        "client_recomputed_usd": round(sum(t.client_cost() for t in run.turns), 6),
        "embedding_usd_estimate": round(sum(t.embedding_estimate() for t in run.turns), 8),
        "max_usd": options.max_usd,
        "prices_verified_on": PRICES_VERIFIED_ON.isoformat(),
        "turns_sent": len(run.turns),
        "turns_skipped": run.budget.skipped,
        "rate_limited": run.budget.rate_limited,
        "tavily_calls": sum(len(t.tavily_calls()) for t in run.turns),
        "tavily_credits_estimate": sum(
            tavily_credits(e) for t in run.turns for e in t.tavily_calls()
        ),
        "note": "USD excludes Tavily credits; server_usd is the trace's priced usage.",
    }
    return {
        "schema": SCHEMA,
        "tool": {"path": "scripts/verify_live.py", "sha256": sha256_file(Path(__file__))},
        "suite": {"path": relative(suite_path), "sha256": sha256_file(suite_path)},
        "run": {
            "started_at": started,
            "finished_at": now_utc(),
            "url": options.base,
            "groups": list(options.groups),
            "git_start": git_start,
            "git_end": git_state(),
            "max_turns": options.max_turns,
            "turn_timeout_seconds": options.turn_timeout,
            "metadata_db": relative(options.db_path),
            "client_requests": run.client.requests,
        },
        "health_at_start": reduce_health(run.health),
        "checks": checks,
        "passed": bool(verdicts) and all(verdicts),
        "not_covered_here": [
            "T-LIVE-02 browser part (a browser run on the live URL)",
            "T-LIVE-03 scoring (the sealed suite's own criteria)",
            "T-SEC-02 image part (M7)",
            "T-DEP-01 (the README checklist walk)",
        ],
        "extra": ascii_value(run.extra),
        "spend": spend,
        "turns": [t.record() for t in run.turns],
    }


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--plan", action="store_true", help="print the planned turns and estimates; no network"
    )
    target.add_argument("--live", metavar="URL", help="the deployed service URL")
    parser.add_argument(
        "--checks", default="smoke", help=f"comma list of groups: {', '.join(GROUPS)}"
    )
    parser.add_argument(
        "--max-usd", type=float, help=f"spend cap for this run (at most {HARD_MAX_USD})"
    )
    parser.add_argument("--max-turns", type=int, default=HARD_MAX_TURNS)
    parser.add_argument("--report", type=Path, help="a new evidence file (required with --live)")
    parser.add_argument("--suite", type=Path, default=SUITE_PATH)
    parser.add_argument("--metadata-db", type=Path, default=METADATA_DB_PATH)
    parser.add_argument("--project")
    parser.add_argument("--region")
    parser.add_argument("--service")
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--heldout", type=Path)
    parser.add_argument("--durable-idle-seconds", type=float, default=0.0)
    parser.add_argument("--durable-phase", choices=("turn1", "followup"))
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--cold-samples", type=int, default=1)
    parser.add_argument("--cold-paths", default="get-first,post-first")
    parser.add_argument("--cold-idle-seconds", type=float, default=0.0)
    parser.add_argument("--scan-logs", action="store_true")
    parser.add_argument("--require-instance-id", action="store_true")
    return parser.parse_args(argv)


def validate(args: argparse.Namespace, groups: tuple[str, ...], turns: int) -> str | None:
    """A reason the run must not start, or None."""
    unknown = [g for g in groups if g not in GROUPS]
    if unknown:
        return f"unknown check groups: {unknown}"
    if args.plan:
        return None
    if args.report is None:
        return "--report is required with --live (a fresh evidence path)"
    if args.report.exists():
        return "--report exists; use a fresh evidence path"
    if not args.report.parent.is_dir():
        return "the --report directory does not exist"
    if turns or args.heldout:
        if args.max_usd is None:
            return "--max-usd is required for a run with chat turns"
        if not 0 < args.max_usd <= HARD_MAX_USD:
            return f"--max-usd must be above 0 and at most {HARD_MAX_USD}"
    if not 0 < args.max_turns <= HARD_MAX_TURNS:
        return f"--max-turns must be 1 to {HARD_MAX_TURNS}"
    if args.durable_phase and args.state_file is None:
        return "--durable-phase needs --state-file"
    if args.durable_phase == "turn1" and args.state_file.exists():
        return "--state-file exists; use a fresh path for phase turn1"
    if args.durable_phase == "followup" and not args.state_file.is_file():
        return "--state-file is missing for phase followup"
    if args.state_file is not None and ROOT in args.state_file.resolve().parents:
        return "--state-file must be outside the repository (it holds a session ID)"
    paths = [p for p in args.cold_paths.split(",") if p]
    if any(p not in ("get-first", "post-first") for p in paths) or not paths:
        return "--cold-paths takes get-first and/or post-first"
    if not 1 <= args.cold_samples <= 5:
        return "--cold-samples must be 1 to 5"
    return None


async def run_live(options: Options, report_path: Path, suite_path: Path) -> dict[str, Any]:
    started = now_utc()
    git_start = git_state()
    async with httpx.AsyncClient(
        headers={"User-Agent": "a2-verify-live/1"}, follow_redirects=False
    ) as http:
        run = Run(options, http)
        await run.execute()
    report = build_report(run, options, started, git_start, suite_path)
    text = json.dumps(report, indent=2, ensure_ascii=True) + "\n"
    with report_path.open("x", encoding="ascii") as handle:
        handle.write(text)
    return report


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    groups = tuple(g.strip() for g in args.checks.split(",") if g.strip())
    suite: dict[str, Any] = json.loads(args.suite.read_text(encoding="ascii"))
    turns = planned_turns(suite, groups, args)
    problem = validate(args, groups, len(turns))
    if problem:
        print(f"verify_live.py: {problem}", file=sys.stderr)
        return 2
    if args.plan:
        print_plan(suite, groups, args)
        return 0
    expected = load_service_env()
    try:
        base = base_url(args.live)
    except ValueError as error:
        print(f"verify_live.py: {error}", file=sys.stderr)
        return 2
    options = Options(
        base=base,
        groups=groups,
        suite=suite,
        max_usd=float(args.max_usd or 0.0),
        max_turns=args.max_turns,
        db_path=args.metadata_db,
        turn_timeout=float(expected["TIMEOUT_SECONDS"]) + 30.0,
        project=args.project,
        region=args.region or expected["GCP_REGION"],
        service=args.service or expected["CLOUD_RUN_SERVICE"],
        concurrency=args.concurrency,
        heldout=args.heldout,
        durable_idle_seconds=args.durable_idle_seconds,
        durable_phase=args.durable_phase,
        state_file=args.state_file,
        cold_samples=args.cold_samples,
        cold_paths=tuple(p for p in args.cold_paths.split(",") if p),
        cold_idle_seconds=args.cold_idle_seconds,
        scan_logs=args.scan_logs,
        require_instance_id=args.require_instance_id,
        docs_paths=(
            ROOT / "docs/architecture.md",
            ROOT / "docs/sections/orchestration.md",
            ROOT / "docs/sections/llm-routing.md",
        ),
    )
    report = asyncio.run(run_live(options, args.report, args.suite))
    for check_id, result in report["checks"].items():
        print(f"{result['status']:>9}  {check_id}")
    spend = report["spend"]
    print(
        f"spent USD {spend['server_usd']:.4f} (recomputed {spend['client_recomputed_usd']:.4f}), "
        f"{spend['turns_sent']} turns, {spend['tavily_calls']} Tavily calls; report {args.report}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
