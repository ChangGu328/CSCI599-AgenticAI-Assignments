"""T-REL-01: the M6 fault matrix (REL-01, REL-02), with T-ORCH-05 (ORCH-05) and
T-MCP-04 (MCP-07) repeated inside it.

Test doubles only; never provider or MCP evidence. Every dependency here is a
LABELED TEST DOUBLE from `test_graph_doubles.py`, `test_api_doubles.py`, and
`test_rag_doubles.py`: scripted chat models stand in for OpenAI, Anthropic, and
Gemini; the in-process fake Tavily MCP server (real Streamable HTTP through httpx's
ASGI transport) stands in for Tavily; a sample Chroma index with keyword-hash
embeddings and its SQLite metadata database stand in for the corpus. The few doubles
defined below are labeled too. The guard in `conftest.py` blocks every non-loopback
lookup and connection; the shutdown column serves the app on 127.0.0.1 only.

Layout: one row per dependency fault, one column per phase, one test ID per cell:
`test_startup[<row>]`, `test_request[<row>]`, and `test_shutdown[<row>]`.

Columns (the production `create_app` with its warm-up on, over the doubles; the
fault is injected before the app starts):

- startup: this module drives the app's ASGI lifespan the way a server does.
  Startup completes, no model is called, every `GET /health` answers 200, `GET /`
  answers 200, and after the warm-up exactly the components the fault makes
  detectable at startup are degraded. A fault that only shows on first use (a
  provider, a Tavily `tools/call`, an index query) leaves `/health` at `ok`, by
  design: startup makes no network call and probes no key (ADR 0036 row 31).
- request: one `POST /api/chat` with the dependency failing. `done` is the last
  frame and comes once; the graph completes (`turn_end` completed, no
  `turn_failed`/`stream_failed` error). The answer discloses the failure in its
  Notes, or (no provider answered) the fallback notice streams and an `error` frame
  comes before `done`, or (a provider fallback, a configuration fallback) a normal
  answer streams. The failure is traced (`agent_error`, a degraded tool event, or a
  failed provider attempt with a fallback route). `/health` afterwards is 200 with
  the component the code tracks degraded.
- shutdown: the app under uvicorn on 127.0.0.1 (the server `main.py` uses). A chat
  stream with the dependency failing is still open when shutdown is requested (the
  listener has closed while frames still arrive). The stream ends with `done`,
  uvicorn stops, the lifespan shutdown completes, and no startup or shutdown step
  logs a failure.

Rows (fault; components degraded at startup / after one request):

| Row | Fault | Startup | After a request |
| --- | --- | --- | --- |
| provider-openai-down | every OpenAI call raises a connection error | none | providers |
| provider-anthropic-down | every Anthropic call raises | none | providers |
| provider-google-down | every Gemini call raises | none | providers |
| provider-all-down | every call to all three raises | none | providers |
| provider-all-keys-missing | no provider key is configured | providers | providers |
| tavily-unreachable | every connection is refused | tavily_mcp | tavily_mcp |
| tavily-auth-401 | every HTTP request gets 401 | tavily_mcp | tavily_mcp |
| tavily-server-error-503 | every HTTP request gets 503 | tavily_mcp | tavily_mcp |
| tavily-hang-discovery | `initialize` hangs past the discovery timeout | tavily_mcp | tavily_mcp |
| tavily-hang-call | `tools/call` hangs past the call timeout | none | tavily_mcp |
| tavily-drop-during-call | the transport drops on `tools/call` | none | tavily_mcp |
| tavily-401-in-result | a 401 inside a successful `tools/call` result | none | tavily_mcp |
| index-missing | the index directory is deleted | vector_index | vector_index |
| index-unreadable-dir | the index directory has mode 000 | vector_index | vector_index |
| index-unreadable-file | the index's chroma.sqlite3 has mode 000 | vector_index | vector_index |
| index-read-only-root | read-only index and DB, no usable temp dir | vector_index | vector_index |
| index-query-error | the index opens, every query raises | none | vector_index |
| metadata-db-missing | the metadata database file is deleted | metadata_db | metadata_db |
| config-invalid-setting | two environment values fail validation | configuration | configuration |
| config-unreadable-env-file | the .env file is not valid UTF-8 | configuration | configuration |
| state-read-error | every conversation-store read raises | none | conversation_memory |
| state-write-error | every conversation-store write raises | none | conversation_memory |
| state-store-hang | store reads and writes never answer | none | conversation_memory |
| state-store-unbuildable | the store client cannot be created | none | conversation_memory |
| state-read-in-run-error | LangGraph's in-run read raises; the pre-turn read works | none | none |
| orchestration-supervisor-error | the supervisor step raises after an agent ran | none | none |
| orchestration-finalize-error | the finalize step raises after its answer streamed | none | none |

With one provider down, `providers` is degraded and names it in `degraded_providers`
(ADR 0040 P14); the answer still streams from the other providers.
The conversation-store rows (ADR 0040 P1) put the production `GuardedSaver`, with
short bounds, around labeled failing savers; the store is first used by a turn, so
startup reports nothing for them. A failed or slow read makes the turn answer
without memory and say so in its Notes; a failed write leaves an ordinary answer and
is reported in `state_save` and `/health`. A store that fails only LangGraph's own
read at the start of the run (an intermittent fault after a good pre-turn read)
leaves an ordinary answer with memory: that read uses the pre-turn read (review
finding B2).
The SIGTERM cells (`test_shutdown_sigterm[<row>]`, K8, ADR 0046) repeat the shutdown
column with a real SIGTERM raised while the stream is open (uvicorn's own handler is
installed; the test's base handler is a no-op, so uvicorn's re-raise after shutdown
is harmless): the stream ends with `error` (`server_shutting_down`) then `done`, and
uvicorn and the lifespan shut down cleanly.
The usage-limit cells (`test_usage_limit[<row>]`, rubric audit G84, ADR 0044) run the
startup and request phases with one limit set low: `limit-rate-exceeded` (one turn
per hour per client) and `limit-spend-reached` (a ceiling the first turn's estimated
cost passes). The first turn streams; the next is refused with HTTP 429, a
`Retry-After` header, and a plain message before any stream or model call; `/health`
reports `usage_limits` degraded only while the spend ceiling is reached.
The orchestration rows (rubric audit G4, ADR 0044) raise inside the supervisor and
finalize steps themselves, outside their model calls: the supervisor takes its
default route (finish with the finished agent's result), and finalize streams the
fallback answer after a reset and stores it, each with an `agent_errors` entry.
Known defects are strict xfails listed in `KNOWN_DEFECTS` (none since ADR 0040 P13
fixed the unreadable-index-directory report).
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import httpx
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr
from test_api_doubles import corpus_scenario, free_port
from test_graph_doubles import (
    FAKE_MCP_URL,
    ROLE_MARKERS,
    SENTINEL,
    Scenario,
    ScenarioChatModel,
    World,
    fake_settings,
    make_world,
    route,
    tool_call,
    unreachable_factory,
)

from src.api.app import create_app
from src.api.runtime import LoadedSettings, Runtime, load_settings, memory_status
from src.api.sse import FRAME_EVENTS, parse
from src.config import Settings
from src.llm import LLMExecutor, Timeouts
from src.state.guard import GuardedSaver

Frames = list[tuple[str, dict[str, Any]]]

PROVIDERS: Final = ("openai", "anthropic", "google")
ROLES: Final = (*ROLE_MARKERS.values(), "unknown")
# Every component `/health` reports (src/api/health.py, src/graph/health.py).
COMPONENTS: Final = (
    "configuration",
    "frontend",
    "graph",
    "providers",
    "vector_index",
    "metadata_db",
    "tavily_mcp",
    "conversation_memory",
)
LIFECYCLE_OK: Final = ["lifespan.startup.complete", "lifespan.shutdown.complete"]
# Log lines that mean a lifecycle step or a turn failed instead of degrading.
FAILURE_LOGS: Final = (
    "startup step failed",
    "shutdown step failed",
    "graph runtime unavailable",
    "request failed",
    "ended with a graph error",
    "could not be encoded",
)
CRASH_CODES: Final = {"turn_failed", "stream_failed", "frame_failed", "turn_timeout"}
WEB_NOTE: Final = "Live web search (tavily_search) failed for the Research Agent"
CORPUS_NOTE: Final = "search_corpus tool failed"
DATA_NOTE: Final = "run_sql tool failed"
# Bounds that keep each cell fast.
HANG_SECONDS: Final = 1.0
HANG_TIMEOUT_SECONDS: Final = 0.3
WARMUP_WAIT_SECONDS: Final = 10.0
LIFESPAN_WAIT_SECONDS: Final = 10.0
# Each checkpointer read in a shutdown cell takes this long, so the turn's stream is
# still open when uvicorn starts its shutdown (it polls `should_exit` every 0.1 s).
OPEN_STREAM_READ_SECONDS: Final = 0.3
IS_ROOT: Final = hasattr(os, "geteuid") and os.geteuid() == 0

ROWS: Final = (
    "provider-openai-down",
    "provider-anthropic-down",
    "provider-google-down",
    "provider-all-down",
    "provider-all-keys-missing",
    "tavily-unreachable",
    "tavily-auth-401",
    "tavily-server-error-503",
    "tavily-hang-discovery",
    "tavily-hang-call",
    "tavily-drop-during-call",
    "tavily-401-in-result",
    "index-missing",
    "index-unreadable-dir",
    "index-unreadable-file",
    "index-read-only-root",
    "index-query-error",
    "metadata-db-missing",
    "config-invalid-setting",
    "config-unreadable-env-file",
    "state-read-error",
    "state-write-error",
    "state-store-hang",
    "state-store-unbuildable",
    "state-read-in-run-error",
    "orchestration-supervisor-error",
    "orchestration-finalize-error",
)
STATE_ROWS: Final = frozenset(r for r in ROWS if r.startswith("state-"))
STATE_NOTE: Final = "Conversation memory could not be read"
STATE_BOUND_SECONDS: Final = 0.3
# Rows that need file permissions to bite (root ignores mode 000).
PERMISSION_ROWS: Final = frozenset(
    {"index-unreadable-dir", "index-unreadable-file", "index-read-only-root"}
)


class MissingComponent(Exception):
    """`/health` left out a component it must report."""


UNREADABLE_DIR_DEFECT: Final = (
    "M6 fault matrix: an index directory without read/search permission makes "
    "dependency_status() raise PermissionError from Path.is_file() "
    "(src/graph/health.py:41, index_present); src/api/health.py:94-100 then replaces "
    "providers, vector_index, metadata_db, and tavily_mcp with one 'dependencies' entry"
)
# The unreadable-directory cells were strict xfails for UNREADABLE_DIR_DEFECT until
# ADR 0040 P13 fixed it; they now pass.
KNOWN_DEFECTS: Final[dict[tuple[str, str], tuple[str, type[BaseException]]]] = {}


@dataclass(frozen=True)
class Row:
    scenario: Literal["corpus", "web", "data", "tiers"]
    # Components degraded after the startup warm-up, and after one chat request.
    startup: tuple[str, ...]
    request: tuple[str, ...]
    # notes: the answer's Notes name the failure; answer: a normal answer streams;
    # error: the fallback notice streams and an `error` frame comes before `done`.
    outcome: Literal["notes", "answer", "error"]
    disclosure: str = ""


SPECS: Final[dict[str, Row]] = {
    "provider-openai-down": Row("tiers", (), ("providers",), "answer"),
    "provider-anthropic-down": Row("tiers", (), ("providers",), "answer"),
    "provider-google-down": Row("tiers", (), ("providers",), "answer"),
    "provider-all-down": Row("tiers", (), ("providers",), "error", "providers_unavailable"),
    "provider-all-keys-missing": Row(
        "tiers", ("providers",), ("providers",), "error", "providers_unavailable"
    ),
    "tavily-unreachable": Row("web", ("tavily_mcp",), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-auth-401": Row("web", ("tavily_mcp",), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-server-error-503": Row("web", ("tavily_mcp",), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-hang-discovery": Row("web", ("tavily_mcp",), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-hang-call": Row("web", (), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-drop-during-call": Row("web", (), ("tavily_mcp",), "notes", WEB_NOTE),
    "tavily-401-in-result": Row("web", (), ("tavily_mcp",), "notes", WEB_NOTE),
    "index-missing": Row("corpus", ("vector_index",), ("vector_index",), "notes", CORPUS_NOTE),
    "index-unreadable-dir": Row(
        "corpus", ("vector_index",), ("vector_index",), "notes", CORPUS_NOTE
    ),
    "index-unreadable-file": Row(
        "corpus", ("vector_index",), ("vector_index",), "notes", CORPUS_NOTE
    ),
    "index-read-only-root": Row(
        "corpus", ("vector_index",), ("vector_index",), "notes", CORPUS_NOTE
    ),
    "index-query-error": Row("corpus", (), ("vector_index",), "notes", CORPUS_NOTE),
    "metadata-db-missing": Row("data", ("metadata_db",), ("metadata_db",), "notes", DATA_NOTE),
    "config-invalid-setting": Row("corpus", ("configuration",), ("configuration",), "answer"),
    "config-unreadable-env-file": Row("corpus", ("configuration",), ("configuration",), "answer"),
    "state-read-error": Row("corpus", (), ("conversation_memory",), "notes", STATE_NOTE),
    "state-write-error": Row("corpus", (), ("conversation_memory",), "answer"),
    "state-store-hang": Row("corpus", (), ("conversation_memory",), "notes", STATE_NOTE),
    "state-store-unbuildable": Row("corpus", (), ("conversation_memory",), "notes", STATE_NOTE),
    "state-read-in-run-error": Row("corpus", (), (), "answer"),
    "orchestration-supervisor-error": Row(
        "data", (), (), "notes", "The supervisor could not finish its work"
    ),
    "orchestration-finalize-error": Row(
        "corpus", (), (), "notes", "The final answer step could not finish its work"
    ),
}
# State rows: (state_load status and error kind, state_save status, the failing call
# kinds /health names after the request).
STATE: Final[dict[str, tuple[str, str, str, list[str]]]] = {
    "state-read-error": ("unavailable", "ConnectionError", "not_used", ["read"]),
    "state-write-error": ("empty", "", "failed", ["write"]),
    "state-store-hang": ("unavailable", "TimeoutError", "not_used", ["read"]),
    "state-store-unbuildable": ("unavailable", "PermissionError", "not_used", ["connect"]),
    "state-read-in-run-error": ("empty", "", "ok", []),
}

# Tavily rows: (state and error kind at startup, the mcp_tool_call status and error
# kind of the request's call, and the state after it). A failed warm-up discovery
# leaves Tavily degraded with no retry window, so the request discovers again and
# its own failure opens the window (rubric audit G40, ADR 0044).
TAVILY: Final[dict[str, tuple[str, str | None, str, str, str]]] = {
    "tavily-unreachable": ("degraded", "connection", "unavailable", "connection", "unavailable"),
    "tavily-auth-401": ("degraded", "auth", "unavailable", "auth", "unavailable"),
    "tavily-server-error-503": (
        "degraded",
        "server_error",
        "unavailable",
        "server_error",
        "unavailable",
    ),
    "tavily-hang-discovery": ("degraded", "timeout", "unavailable", "timeout", "unavailable"),
    "tavily-hang-call": ("available", None, "timeout", "timeout", "degraded"),
    "tavily-drop-during-call": ("available", None, "error", "connection", "degraded"),
    "tavily-401-in-result": ("available", None, "error", "auth", "unavailable"),
}

QUERIES: Final = {
    "corpus": "How are functions named?",
    "web": "What is the latest Python release?",
    "data": "How many PEPs are there?",
    "tiers": "How are functions named, and what does PEP 8 cover?",
}


def cells(phase: str) -> list[Any]:
    params = []
    for row in ROWS:
        marks: list[Any] = []
        if row in PERMISSION_ROWS:
            marks.append(pytest.mark.skipif(IS_ROOT, reason="root ignores file modes"))
        defect = KNOWN_DEFECTS.get((row, phase))
        if defect is not None:
            marks.append(pytest.mark.xfail(strict=True, reason=defect[0], raises=defect[1]))
        params.append(pytest.param(row, id=row, marks=marks))
    return params


def down_providers(row: str) -> tuple[str, ...]:
    """The providers a `provider-*-down` row takes down (none for other rows)."""
    if not (row.startswith("provider-") and row.endswith("-down")):
        return ()
    return PROVIDERS if row == "provider-all-down" else (row.split("-")[1],)


# ------------------------------------------------------------------ labeled doubles


class ScriptedProviderConnectionError(Exception):
    """LABELED TEST DOUBLE failure: what a provider SDK raises when its API cannot be
    reached (the name makes the executor classify it as `connection`)."""


class QueryFailingRetriever:
    """LABELED TEST DOUBLE: an index that opens, then fails every query (as a corrupt
    HNSW segment does)."""

    async def aretrieve(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("scripted query-time index failure")


class SlowReadSaver(InMemorySaver):
    """LABELED TEST DOUBLE: in-process checkpoints whose every read takes
    `OPEN_STREAM_READ_SECONDS`, so a turn's stream stays open for a while."""

    async def aget_tuple(self, config: Any) -> Any:
        await asyncio.sleep(OPEN_STREAM_READ_SECONDS)
        return await super().aget_tuple(config)


def in_run_read() -> bool:
    """True when LangGraph's run loop makes this read (its `__aenter__`)."""
    return any(
        frame.function == "__aenter__" and "pregel" in frame.filename for frame in inspect.stack(0)
    )


class FailingStore(InMemorySaver):
    """LABELED TEST DOUBLE: a conversation store whose reads or writes fail, or never
    answer, each after `OPEN_STREAM_READ_SECONDS` (so a shutdown cell's stream is
    still open when the server stops)."""

    def __init__(self, row: str) -> None:
        super().__init__()
        self.row = row

    async def aget_tuple(self, config: Any) -> Any:
        await asyncio.sleep(OPEN_STREAM_READ_SECONDS)
        if self.row == "state-read-error":
            raise ConnectionError("scripted store outage")
        if self.row == "state-read-in-run-error" and in_run_read():
            raise ConnectionError("scripted intermittent store fault")
        if self.row == "state-store-hang":
            await asyncio.sleep(3600)
        return await super().aget_tuple(config)

    async def aput(self, *args: Any, **kwargs: Any) -> Any:
        if self.row == "state-write-error":
            raise ConnectionError("scripted store outage")
        if self.row == "state-store-hang":
            await asyncio.sleep(3600)
        return await super().aput(*args, **kwargs)


def state_store(row: str) -> GuardedSaver:
    """The production guard, with short bounds, around the row's failing store."""

    def factory() -> InMemorySaver:
        if row == "state-store-unbuildable":
            time.sleep(OPEN_STREAM_READ_SECONDS)
            raise PermissionError("scripted: no credentials for the store")
        return FailingStore(row)

    return GuardedSaver(
        factory,
        backend="firestore",
        durable=True,
        name="AsyncFirestoreSaver",
        read_seconds=STATE_BOUND_SECONDS * 2,
        write_seconds=STATE_BOUND_SECONDS,
    )


def unconfigured_executor(scenario: Scenario, settings: Settings) -> LLMExecutor:
    """The scripted models behind an executor that sees no provider key."""
    models = {p: ScenarioChatModel(provider=p, scenario=scenario) for p in PROVIDERS}
    return LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        configured=dict.fromkeys(PROVIDERS, False),  # type: ignore[arg-type]
        timeouts=Timeouts(first_output_seconds=5.0, call_seconds=10.0),
    )


# ------------------------------------------------------------------ scenarios


def web_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [
                route("research", "latest Python release", "a current-events question"),
                route("finish"),
            ],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("tavily_search", "w1", query="latest Python release"),
                        tool_call("search_corpus", "c1", query="release schedule"),
                    ],
                ),
                "From the corpus only: see the release PEPs [S1].",
            ],
            "finalize": ["From the corpus only: see the release PEPs [S1]."],
        }
    )


def data_scenario() -> Scenario:
    return Scenario(
        scripts={
            "supervisor": [route("data", "count the PEPs", "a counting question"), route("finish")],
            "data": [
                AIMessage(
                    content="",
                    tool_calls=[tool_call("run_sql", "d1", sql="SELECT COUNT(*) FROM peps")],
                ),
                "The PEP count could not be read from the metadata database.",
            ],
            "finalize": ["The PEP count could not be read from the metadata database."],
        }
    )


def tiers_scenario() -> Scenario:
    """Each provider is the primary of at least one call: Gemini (supervisor), OpenAI
    (research, finalize), Anthropic (summary)."""
    return Scenario(
        scripts={
            "supervisor": [
                route("research", "naming rules", "a corpus question"),
                route("summary", "summarize PEP 8", "a summary request"),
                route("finish"),
            ],
            "research": [
                AIMessage(
                    content="", tool_calls=[tool_call("search_corpus", "c1", query="naming")]
                ),
                "Use snake_case for functions [S1].",
            ],
            "summary": ["PEP 8 is the style guide for Python code."],
            "finalize": [
                "Functions use snake_case [S1]. PEP 8 is the style guide for Python code."
            ],
        }
    )


SCENARIOS: Final[dict[str, Callable[[], Scenario]]] = {
    "corpus": corpus_scenario,
    "web": web_scenario,
    "data": data_scenario,
    "tiers": tiers_scenario,
}


# ------------------------------------------------------------------ building one cell


def read_only_tree(root: Path, cleanup: list[Callable[[], None]]) -> None:
    for folder, dirs, files in os.walk(root):
        for name in files:
            os.chmod(os.path.join(folder, name), 0o444)
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o555)
    os.chmod(root, 0o555)

    def restore() -> None:
        os.chmod(root, 0o755)
        for folder, dirs, files in os.walk(root):
            for name in dirs:
                os.chmod(os.path.join(folder, name), 0o755)
            for name in files:
                os.chmod(os.path.join(folder, name), 0o644)

    cleanup.append(restore)


@pytest.fixture(autouse=True)
def private_tempdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Read-only index copies stay inside pytest's temporary tree.
    copies = tmp_path / "tempdir"
    copies.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(copies))


@pytest.fixture
def cleanup() -> Iterator[list[Callable[[], None]]]:
    actions: list[Callable[[], None]] = []
    yield actions
    for action in reversed(actions):
        action()


def healthy_values(tmp_path: Path) -> dict[str, Any]:
    """Settings under which every component reads `ok` after the warm-up: the sample
    index, a placeholder embedding key (never sent; the doubles embed locally), the
    fake Tavily endpoint, and a circuit that opens on the first provider failure, so
    `/health` shows it after one request."""
    return {
        "tavily_api_key": SecretStr(SENTINEL),
        "tavily_mcp_url": FAKE_MCP_URL,
        "openai_api_key": SecretStr("placeholder-embedding-key-for-health-only"),
        "chroma_persist_dir": tmp_path / "index",
        "tavily_discovery_timeout_seconds": 5.0,
        "tavily_call_timeout_seconds": 5.0,
        "llm_circuit_failure_threshold": 1,
    }


def loaded_from_environment(
    monkeypatch: pytest.MonkeyPatch,
    values: dict[str, Any],
    *,
    environ: dict[str, str],
    env_file: Path | None,
) -> LoadedSettings:
    """The production `load_settings()` over a controlled environment."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    for key, value in environ.items():
        monkeypatch.setenv(key, value)

    def factory(**overrides: Any) -> Settings:
        return Settings(**{"_env_file": env_file, **values, **overrides})

    return load_settings(factory)


@dataclass
class Cell:
    row: str
    spec: Row
    world: World
    app: Any

    @property
    def scenario(self) -> Scenario:
        return self.world.scenario

    def body(self) -> dict[str, str]:
        return {"query": QUERIES[self.spec.scenario], "session_id": f"fault-matrix-{self.row}"}


def build(
    row: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[Callable[[], None]],
    *,
    slow_reads: bool = False,
) -> Cell:
    """The production app over the doubles, with `row`'s fault injected."""
    spec = SPECS[row]
    scenario = SCENARIOS[spec.scenario]()
    values = healthy_values(tmp_path)
    loaded: LoadedSettings | None = None
    http_factory: Any = None
    retriever: Any = None
    if down_providers(row):
        error = ScriptedProviderConnectionError("scripted provider outage")
        scenario.failures = {(p, role): error for p in down_providers(row) for role in ROLES}
    elif row == "tavily-unreachable":
        http_factory = unreachable_factory
    elif row == "tavily-hang-discovery":
        values["tavily_discovery_timeout_seconds"] = HANG_TIMEOUT_SECONDS
    elif row == "tavily-hang-call":
        values["tavily_call_timeout_seconds"] = HANG_TIMEOUT_SECONDS
    elif row == "index-query-error":
        retriever = QueryFailingRetriever
    elif row == "config-invalid-setting":
        environ = {"TURN_DEADLINE_SECONDS": "not-a-number", "GRAPH_HOP_LIMIT": "-3"}
        loaded = loaded_from_environment(monkeypatch, values, environ=environ, env_file=None)
    elif row == "config-unreadable-env-file":
        env_file = tmp_path / ".env"
        env_file.write_bytes(b"# not UTF-8: caf\xe9\nGRAPH_HOP_LIMIT=4\n")
        loaded = loaded_from_environment(monkeypatch, values, environ={}, env_file=env_file)
    if row in STATE_ROWS:
        values["state_backend"] = "firestore"  # /health then describes the durable store
    settings = loaded.settings if loaded is not None else fake_settings(**values)
    store = state_store(row) if row in STATE_ROWS else None
    world = make_world(
        tmp_path,
        scenario,
        settings=settings,
        http_factory=http_factory,
        checkpointer=store or (SlowReadSaver() if slow_reads else InMemorySaver()),
        retriever=retriever,
    )
    server = world.server
    if row == "provider-all-keys-missing":
        world.deps.executor = unconfigured_executor(scenario, settings)
    elif row == "tavily-auth-401":
        server.mode = "auth"
    elif row == "tavily-server-error-503":
        server.mode = "server_error"
    elif row == "tavily-hang-discovery":
        server.hang_methods, server.hang_seconds = {"initialize"}, HANG_SECONDS
    elif row == "tavily-hang-call":
        server.mode, server.hang_seconds = "hang", HANG_SECONDS
    elif row == "tavily-drop-during-call":
        server.read_error_methods = {"tools/call"}
    elif row == "tavily-401-in-result":
        server.mode = "payload_401"
    elif row == "index-missing":
        shutil.rmtree(world.index_dir)
    elif row == "index-unreadable-dir":
        os.chmod(world.index_dir, 0)
        cleanup.append(lambda: os.chmod(world.index_dir, 0o700))
    elif row == "index-unreadable-file":
        marker = world.index_dir / "chroma.sqlite3"
        os.chmod(marker, 0)
        cleanup.append(lambda: os.chmod(marker, 0o600))
    elif row == "index-read-only-root":
        # A read-only root file system (the Assignment 1 deduction case): the index
        # and the metadata database can be read but not written, and no temp dir can
        # hold a copy of the index.
        read_only_tree(world.index_dir, cleanup)
        os.chmod(world.db_path, 0o444)
        cleanup.append(lambda: os.chmod(world.db_path, 0o644))
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-usable-tempdir"))
    elif row == "metadata-db-missing":
        world.db_path.unlink()
    elif row == "orchestration-supervisor-error":
        import src.graph.supervisor as supervisor_module

        real_results_text = supervisor_module._results_text

        def failing_results_text(state: Any) -> str:
            if state.get("agent_results"):
                raise TypeError("scripted supervisor failure")
            return real_results_text(state)

        monkeypatch.setattr(supervisor_module, "_results_text", failing_results_text)
    elif row == "orchestration-finalize-error":
        import src.graph.finalize as finalize_module

        def failing_markers(*args: Any, **kwargs: Any) -> list[str]:
            raise TypeError("scripted finalize failure")

        monkeypatch.setattr(finalize_module, "agent_markers", failing_markers)
    runtime = Runtime(world.deps, world.graph, memory_status(world.settings), store=store)
    app = create_app(
        loaded=loaded or LoadedSettings(settings),
        runtime_factory=lambda _: runtime,
        warm_up=True,
    )
    return Cell(row, spec, world, app)


# ------------------------------------------------------------------ lifecycle helpers


async def _first(task: asyncio.Task[Any], event: asyncio.Event) -> None:
    waiter = asyncio.ensure_future(event.wait())
    await asyncio.wait({task, waiter}, timeout=LIFESPAN_WAIT_SECONDS, return_when="FIRST_COMPLETED")
    waiter.cancel()


@contextlib.asynccontextmanager
async def lifespan(app: Any) -> AsyncIterator[list[str]]:
    """Drive the app's ASGI lifespan as a server does; yields the message types the
    app sends (plus `raised:<Error>` or `timeout` if the protocol breaks)."""
    inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    sent: list[str] = []
    replied = asyncio.Event()

    async def receive() -> dict[str, Any]:
        return await inbox.get()

    async def send(message: dict[str, Any]) -> None:
        sent.append(str(message["type"]))
        replied.set()

    scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": {}}
    task = asyncio.create_task(app(scope, receive, send))
    await inbox.put({"type": "lifespan.startup"})
    await _first(task, replied)
    replied.clear()
    try:
        yield sent
    finally:
        if not task.done():
            await inbox.put({"type": "lifespan.shutdown"})
            await _first(task, replied)
        await asyncio.wait({task}, timeout=LIFESPAN_WAIT_SECONDS)
        if not task.done():
            task.cancel()
            sent.append("timeout")
        elif task.exception() is not None:
            sent.append(f"raised:{type(task.exception()).__name__}")


class LifespanRecorder:
    """Wraps an ASGI app and records the lifespan messages the app sends."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.sent: list[str] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return

        async def record(message: dict[str, Any]) -> None:
            self.sent.append(str(message["type"]))
            await send(message)

        await self.app(scope, receive, record)


@dataclass
class Live:
    base: str
    server: Any
    task: asyncio.Task[None]


@contextlib.asynccontextmanager
async def serving(app: Any) -> AsyncIterator[Live]:
    """uvicorn on 127.0.0.1 in this event loop with main.py's defaults (graceful
    shutdown without a timeout); waits for it to stop on exit."""
    import uvicorn

    port = free_port()
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning", log_config=None, lifespan="on"
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10
    while not server.started:
        if task.done() or time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        await asyncio.sleep(0.02)
    live = Live(f"http://127.0.0.1:{port}", server, task)
    try:
        yield live
    finally:
        server.should_exit = True
        await asyncio.wait({task}, timeout=LIFESPAN_WAIT_SECONDS)
        if not task.done():
            server.force_exit = True
            await asyncio.wait({task}, timeout=LIFESPAN_WAIT_SECONDS)


def listening(server: Any) -> bool:
    return any(s.is_serving() for s in getattr(server, "servers", []))


def asgi_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fault-matrix.test"
    )


async def settled_health(http: httpx.AsyncClient) -> httpx.Response:
    """`GET /health` until the warm-up has finished; every answer must be 200."""
    deadline = time.monotonic() + WARMUP_WAIT_SECONDS
    while True:
        response = await http.get("/health")
        assert response.status_code == 200, response.status_code
        state = (response.json().get("warmup") or {}).get("state")
        if state == "finished" or time.monotonic() > deadline:
            return response
        await asyncio.sleep(0.02)


def assert_no_failure_logs(caplog: pytest.LogCaptureFixture) -> None:
    failures = [
        record.getMessage()
        for record in caplog.records
        if record.name == "a2.api" and any(text in record.getMessage() for text in FAILURE_LOGS)
    ]
    assert not failures, failures


# ------------------------------------------------------------------ frame and health checks


def answer_text(frames: Frames) -> str:
    text = ""
    for event, data in frames:
        if event == "token":
            text = "" if data.get("reset") else text + str(data.get("text", ""))
    return text


def traces(frames: Frames, kind: str) -> list[dict[str, Any]]:
    return [data for event, data in frames if event == "trace" and data.get("type") == kind]


def check_frames(cell: Cell, frames: Frames) -> None:
    """The REL-02 stream contract, the ORCH-05 graph outcome, and the row's outcome."""
    names = [event for event, _ in frames]
    assert names and names[-1] == "done" and names.count("done") == 1, names
    assert set(names) <= set(FRAME_EVENTS), names
    errors = [data for event, data in frames if event == "error"]
    assert not [e for e in errors if e.get("code") in CRASH_CODES], errors
    [turn_end] = traces(frames, "turn_end")
    assert turn_end["status"] == "completed", turn_end
    done = frames[-1][1]
    answer = answer_text(frames)
    spec = cell.spec
    if spec.outcome == "notes":
        assert not errors and done["status"] == "completed", (errors, done)
        assert "Notes:" in answer and spec.disclosure in answer, answer
    elif spec.outcome == "answer":
        assert not errors and done["status"] == "completed", (errors, done)
        assert answer.strip() and "Notes:" not in answer, answer
        assert not traces(frames, "agent_error")
    else:
        assert [e.get("code") for e in errors] == [spec.disclosure], errors
        assert names.index("error") < len(names) - 1
        assert done["status"] == "error", done
        assert answer.strip(), "the fallback notice still streams"
    check_trace(cell.row, frames)


def check_trace(row: str, frames: Frames) -> None:
    """The failure is traced, and never as a graph crash."""
    errors = traces(frames, "agent_error")
    if len(down_providers(row)) == 1:
        [provider] = down_providers(row)
        attempts = [a for call in traces(frames, "llm_call") for a in call.get("attempts") or []]
        assert any(
            a.get("provider") == provider
            and a.get("outcome") == "failed"
            and a.get("failure_kind") == "connection"
            for a in attempts
        ), attempts
        fallbacks = [r for r in traces(frames, "llm_route") if r.get("dimension") == "fallback"]
        assert fallbacks and all(r.get("provider") != provider for r in fallbacks), fallbacks
    elif row in ("provider-all-down", "provider-all-keys-missing"):
        assert errors and {e.get("error_kind") for e in errors} <= {"llm_error"}, errors
        failed = [c for c in traces(frames, "llm_call") if c.get("outcome") == "failed"]
        assert failed, "the failed calls are traced"
    elif row in TAVILY:
        _, _, status, kind, _ = TAVILY[row]
        calls = traces(frames, "mcp_tool_call")
        assert [(c.get("status"), c.get("error_kind")) for c in calls] == [(status, kind)], calls
        assert [(e.get("tool"), e.get("error_kind")) for e in errors] == [
            ("tavily_search", "mcp_error")
        ], errors
    elif row.startswith("index-"):
        [retrieval] = traces(frames, "rag_retrieval")
        assert retrieval["status"] == "error", retrieval
        assert [(e.get("tool"), e.get("error_kind")) for e in errors] == [
            ("search_corpus", "retrieval_error")
        ], errors
    elif row in STATE_ROWS:
        load_status, load_kind, save_status, _ = STATE[row]
        [load] = traces(frames, "state_load")
        [save] = traces(frames, "state_save")
        assert (load["status"], load.get("error_kind", "")) == (load_status, load_kind), load
        assert save["status"] == save_status, save
        assert load["durable"] is True and save["durable"] is True
        if save_status == "failed":
            assert save["error_kind"] == "ConnectionError" and "messages" not in save, save
    elif row == "orchestration-supervisor-error":
        assert [(e.get("agent"), e.get("error_kind")) for e in errors] == [
            ("supervisor", "supervisor_exception")
        ], errors
        last = traces(frames, "agent_route")[-1]
        assert (last["source"], last["next_agent"]) == ("default", "finish"), last
        assert "PEP" in answer_text(frames), "the Data Agent's finished result is shown"
    elif row == "orchestration-finalize-error":
        assert [(e.get("agent"), e.get("error_kind")) for e in errors] == [
            ("finalize", "finalize_exception")
        ], errors
        assert frames[-1][1]["answer_status"] == "fallback", frames[-1][1]
    elif row == "metadata-db-missing":
        sql = [c for c in traces(frames, "tool_call") if c.get("tool") == "run_sql"]
        assert sql and sql[0]["status"] == "error", sql
        assert [(e.get("tool"), e.get("error_kind")) for e in errors] == [
            ("run_sql", "data_error")
        ], errors


def components(body: dict[str, Any]) -> dict[str, Any]:
    parts = body.get("components") or {}
    missing = [name for name in COMPONENTS if name not in parts]
    if missing:
        raise MissingComponent(f"/health does not report {missing}; it reports {sorted(parts)}")
    return dict(parts)


def degraded(parts: dict[str, Any]) -> list[str]:
    return sorted(name for name, part in parts.items() if part.get("status") == "degraded")


def check_health(cell: Cell, phase: Literal["startup", "request"], response: Any) -> None:
    assert response.status_code == 200
    body = response.json()
    parts = components(body)
    expected = sorted(cell.spec.startup if phase == "startup" else cell.spec.request)
    assert degraded(parts) == expected, {n: parts[n] for n in degraded(parts)}
    assert body["status"] == ("degraded" if expected else "ok"), body["status"]
    check_details(cell.row, phase, body, parts)


def check_details(row: str, phase: str, body: dict[str, Any], parts: dict[str, Any]) -> None:
    """What the degraded (or not yet degraded) component itself says."""
    warmup = body["warmup"]
    providers = parts["providers"]["detail"]
    if down_providers(row):
        for provider in PROVIDERS:
            open_now = phase == "request" and provider in down_providers(row)
            assert providers[provider]["circuit"] == ("open" if open_now else "closed"), providers
            assert providers[provider]["status"] == ("degraded" if open_now else "ok"), providers
        expected = sorted(down_providers(row)) if phase == "request" else []
        assert parts["providers"]["degraded_providers"] == expected, parts["providers"]
    elif row == "provider-all-keys-missing":
        assert all(not providers[p]["configured"] for p in PROVIDERS), providers
    elif row in TAVILY:
        start_state, start_kind, _, call_kind, after_state = TAVILY[row]
        tavily = parts["tavily_mcp"]
        if phase == "startup":
            assert (tavily["state"], tavily["error_kind"]) == (start_state, start_kind), tavily
            assert warmup["tavily_mcp"].startswith("failed" if start_kind else "ok"), warmup
        else:
            assert tavily["state"] == after_state, tavily
            assert tavily["error_kind"] == (start_kind or call_kind), tavily
    elif row.startswith("index-"):
        index = parts["vector_index"]
        if row == "index-missing":
            assert index["present"] is False, index
        if row == "index-query-error":
            assert warmup["vector_index"].startswith("ok"), warmup
            if phase == "request":
                assert index["last_query_error"] == "RuntimeError", index
        else:
            assert warmup["vector_index"].startswith("failed"), warmup
            assert index["opened"] == "failed", index
        if row == "index-unreadable-dir":
            # P13: the full report survives and names why the index cannot be read.
            assert index["present"] is False and index["unreadable"] == "EACCES", index
        if row == "index-read-only-root":
            # The copy the read-only index needs cannot be made: reported, not raised.
            detail = str(index.get("detail") or "") + str(index.get("open_detail") or "")
            assert "read-only" in detail and "ENOENT" in detail, index
            assert parts["metadata_db"]["status"] == "ok", parts["metadata_db"]
    elif row == "metadata-db-missing":
        assert warmup["metadata_db"].startswith("failed"), warmup
        assert parts["metadata_db"]["warmup_check"].startswith("failed"), parts["metadata_db"]
    elif row == "config-invalid-setting":
        assert parts["configuration"]["rejected"] == ["graph_hop_limit", "turn_deadline_seconds"]
        assert "not-a-number" not in str(body)
    elif row in STATE_ROWS:
        memory = parts["conversation_memory"]
        assert memory["backend"] == "firestore" and memory["durable"] is True, memory
        store = memory["store"]
        if phase == "startup":
            assert store["status"] == "not_used_yet", store  # no store call at startup
        else:
            assert store["failing"] == STATE[row][3], store
    elif row == "config-unreadable-env-file":
        configuration = parts["configuration"]
        assert configuration["env_file_unreadable"] is True, configuration
        assert ".env" in configuration["detail"], configuration


# ------------------------------------------------------------------ the matrix


@pytest.mark.asyncio
@pytest.mark.parametrize("row", cells("startup"))
async def test_startup(
    row: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[Callable[[], None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="a2.api")
    cell = build(row, tmp_path, monkeypatch, cleanup)
    async with cell.world.running(), lifespan(cell.app) as lifecycle:
        assert lifecycle == ["lifespan.startup.complete"], lifecycle
        async with asgi_client(cell.app) as http:
            health = await settled_health(http)
            page = await http.get("/")
    assert lifecycle == LIFECYCLE_OK, lifecycle
    assert cell.scenario.calls == [], "startup called no model"
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert health.json()["warmup"]["state"] == "finished", health.json()["warmup"]
    assert_no_failure_logs(caplog)
    check_health(cell, "startup", health)


@pytest.mark.asyncio
@pytest.mark.parametrize("row", cells("request"))
async def test_request(
    row: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[Callable[[], None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="a2.api")
    cell = build(row, tmp_path, monkeypatch, cleanup)
    async with cell.world.running(), lifespan(cell.app) as lifecycle:
        async with asgi_client(cell.app) as http:
            await settled_health(http)
            response = await http.post("/api/chat", json=cell.body())
            after = await http.get("/health")
    assert lifecycle == LIFECYCLE_OK, lifecycle
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    check_frames(cell, parse(response.text))
    called = {provider for provider, _ in cell.scenario.calls}
    assert set(down_providers(row)) <= called, "the failing provider was really called"
    if row == "provider-all-keys-missing":
        assert cell.scenario.calls == [], "no model is called without a key"
    assert_no_failure_logs(caplog)
    check_health(cell, "request", after)


@pytest.mark.asyncio
@pytest.mark.parametrize("row", cells("shutdown"))
async def test_shutdown(
    row: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[Callable[[], None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="a2.api")
    cell = build(row, tmp_path, monkeypatch, cleanup, slow_reads=True)
    recorder = LifespanRecorder(cell.app)
    raw = ""
    after_close = 0
    async with cell.world.running():
        async with serving(recorder) as live:
            async with httpx.AsyncClient(base_url=live.base, timeout=30) as http:
                await settled_health(http)
                async with http.stream("POST", "/api/chat", json=cell.body()) as response:
                    assert response.status_code == 200
                    async for text in response.aiter_text():
                        if live.server.should_exit and not listening(live.server):
                            after_close += text.count("event: ")
                        raw += text
                        if not live.server.should_exit and "event: trace" in raw:
                            assert listening(live.server), "the listener is open before"
                            live.server.should_exit = True  # what SIGTERM sets
    assert after_close >= 1, "the stream was still open while the server shut down"
    check_frames(cell, parse(raw))
    assert live.task.done() and not live.task.cancelled() and live.task.exception() is None
    assert recorder.sent == LIFECYCLE_OK, recorder.sent
    lifespan_state = live.server.lifespan
    assert not (lifespan_state.startup_failed or lifespan_state.shutdown_failed)
    assert not lifespan_state.error_occurred
    assert_no_failure_logs(caplog)


# ------------------------------------------------------------------ usage limits (G84)

LIMIT_ROWS: Final[dict[str, tuple[dict[str, Any], str, str]]] = {
    # settings, the refusal code, and the usage_limits status after the refusal
    "limit-rate-exceeded": ({"rate_limit_turns_per_hour": 1}, "rate_limited", "ok"),
    "limit-spend-reached": ({"daily_spend_limit_usd": 0.000001}, "spend_limit_reached", "degraded"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("row", sorted(LIMIT_ROWS))
async def test_usage_limit(row: str, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="a2.api")
    overrides, code, after_status = LIMIT_ROWS[row]
    settings = fake_settings(**{**healthy_values(tmp_path), **overrides})
    world = make_world(
        tmp_path, SCENARIOS["corpus"](), settings=settings, checkpointer=InMemorySaver()
    )
    runtime = Runtime(world.deps, world.graph, memory_status(settings))
    app = create_app(
        loaded=LoadedSettings(settings), runtime_factory=lambda _: runtime, warm_up=True
    )
    async with world.running(), lifespan(app) as lifecycle:
        async with asgi_client(app) as http:
            startup = (await settled_health(http)).json()
            first = await http.post(
                "/api/chat", json={"query": QUERIES["corpus"], "session_id": f"{row}-one"}
            )
            calls = len(world.scenario.calls)
            refused = await http.post(
                "/api/chat", json={"query": QUERIES["corpus"], "session_id": f"{row}-two"}
            )
            after = (await http.get("/health")).json()
    assert lifecycle == LIFECYCLE_OK, lifecycle
    assert startup["components"]["usage_limits"]["status"] == "ok"
    assert first.status_code == 200 and parse(first.text)[-1][0] == "done"
    assert refused.status_code == 429
    assert refused.json()["error"] == code and refused.json()["message"]
    assert int(refused.headers["retry-after"]) > 0
    assert len(world.scenario.calls) == calls, "a refused turn calls no model"
    assert after["components"]["usage_limits"]["status"] == after_status
    assert_no_failure_logs(caplog)


# ------------------------------------------------------------------ SIGTERM mid-stream (K8)

SIGTERM_ROWS: Final = ("provider-openai-down", "tavily-hang-call", "state-write-error")


@pytest.mark.asyncio
@pytest.mark.parametrize("row", SIGTERM_ROWS)
async def test_shutdown_sigterm(
    row: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cleanup: list[Callable[[], None]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    import signal

    caplog.set_level(logging.WARNING, logger="a2.api")
    # uvicorn restores this handler after shutdown and re-raises the captured signal:
    # a no-op here keeps that re-raise from ending the test process.
    base = signal.signal(signal.SIGTERM, lambda *_: None)
    cleanup.append(lambda: signal.signal(signal.SIGTERM, base))
    cell = build(row, tmp_path, monkeypatch, cleanup, slow_reads=True)
    recorder = LifespanRecorder(cell.app)
    raw = ""
    async with cell.world.running():
        async with serving(recorder) as live:
            async with httpx.AsyncClient(base_url=live.base, timeout=30) as http:
                await settled_health(http)
                async with http.stream("POST", "/api/chat", json=cell.body()) as response:
                    assert response.status_code == 200
                    async for text in response.aiter_text():
                        raw += text
                        if not live.server.should_exit and "event: trace" in raw:
                            handler = signal.getsignal(signal.SIGTERM)
                            assert callable(handler) and handler is not base, handler
                            signal.raise_signal(signal.SIGTERM)
    frames = parse(raw)
    names = [event for event, _ in frames]
    assert names[-2:] == ["error", "done"] and names.count("done") == 1, names
    assert frames[-2][1]["code"] == "server_shutting_down", frames[-2][1]
    assert frames[-1][1]["status"] == "error"
    assert live.task.done() and not live.task.cancelled() and live.task.exception() is None
    assert recorder.sent == LIFECYCLE_OK, recorder.sent
    assert_no_failure_logs(caplog)
