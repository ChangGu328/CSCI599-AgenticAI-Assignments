"""LABELED TEST DOUBLES: serve the real app over fake models and a fake Tavily server.

This is a manual and browser-check harness, not production code and not provider
or MCP evidence. It runs the production FastAPI app (`src.api.app.create_app`),
graph, SSE layer, and static page, but every LLM is a scripted test double and
Tavily is the in-process fake MCP server from `test_graph_doubles`. It makes no
network call beyond 127.0.0.1 and needs no credentials.

    uv run --frozen python tests/app/serve_ui_doubles.py --port 8765

Scripted behavior, chosen from words in the user's message:

- "how many" or "count": the Data Agent runs SQL; with "what problem" as well, the
  Research Agent then answers from the corpus (two agents, as the page's example);
- "summar": the Summary Agent reads a document; with "news" or "coverage" as well, it
  searches the web with tavily_search instead (the page's Summary web example);
- "latest", "news", or "current": the Research Agent searches the web;
- "simulate agent failure": the Research Agent's model fails (a captured error);
- "simulate crash": the graph itself raises (an `error` frame, then `done`);
- "simulate markdown": the final answer holds the Markdown cases of the delta review
  (bold around `*args`, `***x***`, URLs with parentheses, a fenced block inside a list
  item, a list that starts at 0, a URL inside link text);
- "simulate slow stop": a long answer whose stream, when cancelled, takes
  `--slow-stop-seconds` (default `SLOW_STOP_SECONDS`) to unwind (the page's retry
  after its own Stop; above 4 seconds it also exercises the wake notice, R16);
- "simulate m6 markdown": the final answer holds the Markdown cases of the M6 page
  fixes (R13 bare `**kwargs` beside a real bold, R14 link URLs with an apostrophe and
  brackets, R15 a fence at an outer item's indentation after a sub-list);
- "simulate m6 blocks": the final answer holds the block cases of ADR 0049 (a pipe
  table with markers and alignment, a blockquote, a thematic break, level 5 and
  setext headings, and bare **kwargs inside a call beside a real bold);
- anything else: the Research Agent searches the corpus.

`GET /api/sessions/{id}/messages` is a LABELED DOUBLE of the M6 history endpoint (ADR 0044
contract), not M6's real route: the HistoryDouble wrapper intercepts that route and wraps
`POST /api/chat`, and it does so even when the app underneath has M6's real history route
(after a2-m6's merge), so this harness always serves the double's history, recorded from
the chat streams it passes through. The page's restore against the real route is checked
in a2-m6's browser recheck of the real app, not here. An ID
starting with "memoryfail" answers 503 memory_unavailable and one starting with "svcfail"
answers 503 service_unavailable, so the page's restore can be checked in a browser. A
question containing "simulate rate limit" or "simulate spend limit" gets the M6 usage-limit
refusal (HTTP 429 with Retry-After, `rate_limited` or `spend_limit_reached`). One containing
"simulate unknown shapes" gets a scripted chat stream with an MCP tool, argument shapes,
source kinds, and a marker letter the page does not know (values a2-m6 does not send), so
the page's generic rendering can be checked in a browser. A question containing "summarize
this page:" (the page's example), "simulate unreadable page", "simulate page read failure",
or "summarize this text:" gets a scripted Summary turn in the shapes of a2-m6's G70 contract
(a tavily_extract page read with its [W1] citation, a page that could not be read, a failed
read with its Notes line, or pasted text whose points end with "(your text)"); this
branch's graph has no tavily_extract path, so these streams stand in for a2-m6's. A server
shutdown (K8): "simulate server restart" streams part of an answer, then an error frame
with code server_shutting_down and done(error); "simulate shutting down" gets HTTP 503
server_shutting_down with Retry-After 5 every time, and "simulate brief shutdown" only the
first time per question, so the page's one retry is answered.
`--usage-limits STATE` (ok, near_limit, or limit_reached) puts a labeled double of the M6
`usage_limits` health component in that state into /health (amended contract: status ok
or degraded, a separate state), replacing the app's own component when the app has one
(M6's limits, after a2-m6's merge); without it, /health is the app's own.

`--chat-delay N` holds every chat response for N seconds before its headers (to
exercise the page's wake-up notice); `--word-delay` slows the answer stream.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage  # noqa: E402
from langchain_core.outputs import ChatGenerationChunk  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402
from test_graph_doubles import (  # noqa: E402
    USAGE,
    FakeTavilyServer,
    Scenario,
    ScenarioChatModel,
    fake_settings,
    role_of,
    route,
    tool_call,
)
from test_rag_doubles import KeywordEmbeddings, build_sample_db, build_sample_index  # noqa: E402

from src.api.app import create_app  # noqa: E402
from src.api.runtime import LoadedSettings, Runtime, memory_status  # noqa: E402
from src.api.sse import parse  # noqa: E402
from src.graph import GraphDeps, build_graph  # noqa: E402
from src.llm import LLMExecutor, Timeouts  # noqa: E402
from src.mcp import TavilyMCP  # noqa: E402
from src.rag.retriever import open_retriever  # noqa: E402

FIRST_HOP = "(no agent has run yet in this turn)"
DOUBLE_EMBEDDINGS_KEY = "labeled-test-double-keyword-embeddings"
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
HISTORY_PATH = re.compile(r"^/api/sessions/([^/]+)/messages$")
# The M6 usage-limit refusals (ADR 0044 contract), served by the labeled doubles on demand.
LIMIT_REFUSALS: dict[str, dict[str, Any]] = {
    "simulate rate limit": {
        "error": "rate_limited",
        "message": "This address has started 60 conversation turns in the last hour, the "
        "limit of this public demo. Please try again in about 12 minutes.",
        "retry_after_seconds": 720,
    },
    "simulate spend limit": {
        "error": "spend_limit_reached",
        "message": "This demo has reached its daily model spending limit (USD 5.00). It "
        "resets at 00:00 UTC, in about 3 hours.",
        "retry_after_seconds": 10800,
    },
}
# A scripted chat stream with an MCP tool, argument shapes, source kinds, and a marker
# letter the page does not know yet (G70, item H): stand-ins, not a2-m6's shapes.
UNKNOWN_SHAPES = "simulate unknown shapes"
# The M6 usage_limits health component (amended contract, sha256 19c8a736) in each state,
# served by the labeled doubles on demand.
USAGE_LIMITS_BASE: dict[str, Any] = {
    "turns_per_hour_per_client": 60,
    "daily_spend_limit_usd": 5.0,
    "resets_at_utc": "2026-10-29T00:00:00Z",
    "scope": "this instance",
}
USAGE_LIMITS: dict[str, dict[str, Any]] = {
    "ok": {
        **USAGE_LIMITS_BASE,
        "status": "ok",
        "state": "ok",
        "spent_today_usd": 0.42,
        "refused": {"rate_limited": 0, "spend_limit_reached": 0},
    },
    "near_limit": {
        **USAGE_LIMITS_BASE,
        "status": "ok",
        "state": "near_limit",
        "spent_today_usd": 4.1,
        "refused": {"rate_limited": 1, "spend_limit_reached": 0},
        "detail": "80% of the daily spending limit is used (labeled double).",
    },
    "limit_reached": {
        **USAGE_LIMITS_BASE,
        "status": "degraded",
        "state": "limit_reached",
        "spent_today_usd": 5.0123,
        "refused": {"rate_limited": 1, "spend_limit_reached": 4},
        "detail": "The daily spending limit is reached (labeled double).",
    },
}
# The turn's summary as the chat layer copies it from turn_end into done (SUMMARY_FIELDS).
UNKNOWN_SHAPES_SUMMARY: dict[str, Any] = {
    "hops": 1,
    "agents": ["summary"],
    "llm_calls_routed": 0,
    "providers": [],
    "companies": [],
    "answer_status": "complete",
    "agent_errors": 0,
    "citations": 2,
    "turn_ms": 1600.0,
}
UNKNOWN_SHAPES_FRAMES: list[tuple[str, dict[str, Any]]] = [
    ("trace", {"type": "turn_start", "query_chars": 24}),
    (
        "trace",
        {
            "type": "agent_route",
            "hop": 1,
            "next_agent": "summary",
            "routing_reason": "labeled double: unknown shapes",
            "source": "llm",
        },
    ),
    ("trace", {"type": "node_start", "node": "summary", "agent": "summary"}),
    (
        "trace",
        {
            "type": "mcp_tool_call",
            "agent": "summary",
            "node": "summary",
            "tool": "tavily_crawl",
            "status": "ok",
            "result_count": 5,
            "latency_ms": 900,
            "arguments": {
                "url": "https://docs.python.org/3/",
                "max_depth": 2,
                "select_paths": ["/3/library/*", "/3/tutorial/*"],
            },
        },
    ),
    (
        "trace",
        {
            "type": "mcp_tool_call",
            "agent": "summary",
            "node": "summary",
            "tool": "tavily_extract",
            "status": "ok",
            "result_count": 1,
            "latency_ms": 700,
            "arguments": {"url": "https://peps.python.org/pep-0020/"},
        },
    ),
    ("pause", {}),
    ("token", {"text": "Your text says readability counts [U1]; the Zen of Python agrees [W1]."}),
    (
        "citation",
        {
            "marker": "U1",
            "source_kind": "user_text",
            "title": "Text you pasted",
            "excerpt": "Readability counts.",
            "agent": "summary",
        },
    ),
    (
        "citation",
        {
            "marker": "W1",
            "source_kind": "pasted_url",
            "title": "PEP 20 - The Zen of Python",
            "url": "https://peps.python.org/pep-0020/",
            "agent": "summary",
            "tool": "tavily_extract",
        },
    ),
    ("trace", {"type": "turn_end", "status": "completed", **UNKNOWN_SHAPES_SUMMARY}),
    (
        "done",
        {
            "turn_id": "unknown-shapes",
            "status": "completed",
            "answer_status": "complete",
            "summary": UNKNOWN_SHAPES_SUMMARY,
        },
    ),
]
# Scripted Summary turns in the shapes of a2-m6's G70 contract (sha256 396e4db6; a2-m6 at
# da7021b): this branch's graph has no tavily_extract path, so these LABELED streams stand
# in for a2-m6's, for the page's browser check. Not a2-m6's graph and not evidence of it.
PAGE_READ = "summarize this page:"
UNREADABLE_PAGE = "simulate unreadable page"
PAGE_READ_FAILURE = "simulate page read failure"
PASTED_TEXT = "summarize this text:"
SUMMARY_TRIGGERS = (PAGE_READ, UNREADABLE_PAGE, PAGE_READ_FAILURE, PASTED_TEXT)
PAGE_URL = re.compile(r"https?://[^\s]+")
DEFAULT_PAGE = "https://docs.python.org/3/tutorial/venv.html"
USER_TEXT_ATTRIBUTION = "(your text)"


# A server shutdown (K8, a2-m6 ADR 0046 at 67446e7), served by the labeled doubles on
# demand: mid-stream, an error frame with code server_shutting_down and done(error); for a
# new turn, HTTP 503 server_shutting_down with Retry-After 5 (always, or once per
# question so the page's one retry is answered).
SERVER_RESTART = "simulate server restart"
SHUTTING_DOWN = "simulate shutting down"
BRIEF_SHUTDOWN = "simulate brief shutdown"
SHUTDOWN_MESSAGE = (
    "The server is restarting, so this answer was stopped. Please ask again in a moment."
)
SHUTDOWN_REFUSAL = {"error": "server_shutting_down", "message": SHUTDOWN_MESSAGE}
SERVER_RESTART_FRAMES: list[tuple[str, dict[str, Any]]] = [
    ("trace", {"type": "turn_start", "query_chars": 40}),
    (
        "trace",
        {
            "type": "agent_route",
            "hop": 1,
            "next_agent": "research",
            "source": "llm",
            "routing_reason": "labeled double: a corpus question, then a server restart",
        },
    ),
    ("trace", {"type": "node_start", "node": "research", "agent": "research"}),
    (
        "trace",
        {
            "type": "rag_retrieval",
            "agent": "research",
            "query": "line length",
            "chunks": [{"marker": "S1", "chunk_id": "pep-0008#s03-c01"}],
        },
    ),
    ("pause", {}),
    ("token", {"text": "PEP 8 limits lines to 79 characters [S1], and"}),
    ("error", {"code": "server_shutting_down", "message": SHUTDOWN_MESSAGE}),
    ("done", {"status": "error", "summary": {}}),
]


def summary_turn(query: str) -> list[tuple[str, dict[str, Any]]]:
    """The frames of one scripted Summary turn for a question holding a SUMMARY_TRIGGERS
    phrase: a page read, an unreadable page, a failed page read, or pasted text."""
    lowered = query.lower()
    found = PAGE_URL.search(query)
    url = found.group(0).rstrip(".,;:!?)") if found else DEFAULT_PAGE
    frames: list[tuple[str, dict[str, Any]]] = [
        ("trace", {"type": "turn_start", "query_chars": len(query)}),
        (
            "trace",
            {
                "type": "agent_route",
                "hop": 1,
                "next_agent": "summary",
                "source": "llm",
                "routing_reason": "labeled double: a web page or pasted text to summarize",
            },
        ),
        ("trace", {"type": "node_start", "node": "summary", "agent": "summary"}),
    ]
    call = {
        "type": "mcp_tool_call",
        "agent": "summary",
        "node": "summary",
        "tool": "tavily_extract",
        "server": "tavily",
        "transport": "streamable_http",
        "arguments": {"urls": [url]},
        "latency_ms": 812.4,
        "attempts": 1,
        "round": 1,
    }
    citations: list[dict[str, Any]] = []
    status = "answered"
    if PASTED_TEXT in lowered:
        text = query[lowered.index(PASTED_TEXT) + len(PASTED_TEXT) :]
        points = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()][:3]
        answer = "\n".join(f"- {p.rstrip('.!?')} {USER_TEXT_ATTRIBUTION}" for p in points)
    elif UNREADABLE_PAGE in lowered:
        frames.append(("trace", {**call, "status": "ok", "result_count": 0, "error_kind": None}))
        answer = f"I could not read the page at {url}, so I cannot summarize it."
    elif PAGE_READ_FAILURE in lowered:
        frames.append(
            (
                "trace",
                {**call, "status": "error", "result_count": None, "error_kind": "tool_timeout"},
            )
        )
        answer = (
            f"I could not read the page at {url}.\n\nNotes:\n- Live web search "
            "(tavily_extract) failed for the Summary Agent: the tool time limit ended "
            "the call."
        )
        status = "partial"
    else:
        frames.append(
            (
                "trace",
                {**call, "status": "ok", "result_count": 1, "error_kind": None, "markers": ["W1"]},
            )
        )
        answer = f"The page at {url} is summarized here, as the labeled double scripts it [W1]."
        citations.append(
            {
                "marker": "W1",
                "source_kind": "web",
                "title": url,
                "url": url,
                "agent": "summary",
                "tool": "tavily_extract",
            }
        )
    summary = {**UNKNOWN_SHAPES_SUMMARY, "answer_status": status, "citations": len(citations)}
    frames += [("pause", {}), ("token", {"text": answer})]
    frames += [("citation", citation) for citation in citations]
    frames += [
        ("trace", {"type": "turn_end", "status": "completed", **summary}),
        ("done", {"status": "completed", "answer_status": status, "summary": summary}),
    ]
    return frames


FIRST_ROUND = "Tool calls so far:\n(none yet)"
_QUERY = re.compile(r"(?:Current user message|User question|User message): (.*)")
WEB_WORDS = ("latest", "news", "current")
SLOW_STOP_SECONDS = 2.0
MARKDOWN_ANSWER = (
    "**Use `*args` and `**kwargs` together.** A ***bold italic*** note [S1].\n\n"
    "See [Python (programming language)]"
    "(https://en.wikipedia.org/wiki/Python_(programming_language)) and "
    "https://en.wikipedia.org/wiki/Guido_van_Rossum_(computer_scientist).\n\n"
    "0. Start counting at zero.\n"
    "1. Then a code block in the item:\n"
    "   ```python\n"
    "   def f(*args, **kwargs):\n"
    "       return args\n"
    "   ```\n"
    "2. A link whose text holds a URL: "
    "[see https://peps.python.org/pep-0008/](https://peps.python.org/pep-0008/) [S3]."
)
M6_MARKDOWN_ANSWER = (
    "Use **kwargs and *args; see **PEP 3102** [S1]. Write f(**kw, *a) or f(*a, **kw).\n\n"
    "Read [Moore's law](https://en.wikipedia.org/wiki/Moore's_law) and "
    "[the tagged search](https://example.com/search?tags[]=python&tags[]=pep) [S3].\n\n"
    "1. Install the tools:\n"
    "   - on Linux\n"
    "   - on macOS\n"
    "   ```sh\n"
    "   pip install example\n"
    "   ```\n"
    "2. Run it [S1]."
)
M6_BLOCKS_ANSWER = (
    "##### Comparing two PEPs\n\n"
    "| PEP | Topic | Lines |\n| --- | :---: | ---: |\n"
    "| 1 | Purpose and guidelines [S1] | 79 |\n| 3 | Indentation [S3] | 4 |\n\n"
    "> Beautiful is better than ugly.\n> Explicit is better than implicit.\n\n"
    "---\n\n"
    "Forwarding\n---\n"
    "Forward **kwargs via g(**kwargs); see **PEP 692** [S1]."
)
LONG_ANSWER = " ".join(
    ["PEP 1 recommends limiting lines to 79 characters [S1]."] * 3
    + ["It also says to use four spaces per indentation level [S3]."] * 6
)


def _text(messages: list[BaseMessage]) -> str:
    return "\n".join(str(m.content) for m in messages)


def _user(messages: list[BaseMessage]) -> str:
    found = _QUERY.findall(_text(messages))
    return found[-1].lower() if found else ""


def _counting(query: str) -> bool:
    return "how many" in query or "count" in query


def supervisor(messages: list[BaseMessage]) -> str:
    text = _text(messages)
    query = _user(messages)
    if FIRST_HOP not in text:
        if _counting(query) and "summar" in query and "Summary Agent (" not in text:
            return route("summary", "summarize PEP 1", "the user also asks for a summary")
        if _counting(query) and "what problem" in query and "Research Agent (" not in text:
            return route("research", "explain the PEP", "the user also asks what a PEP solves")
        return route("finish", reason="the agents' results answer the question")
    if _counting(query):
        return route("data", "count the PEPs", "a counting question over PEP metadata")
    if "summar" in query:
        return route("summary", "summarize PEP 1", "the user asks for a document summary")
    if any(word in query for word in WEB_WORDS):
        return route("research", "find current Python news", "current events are not in the corpus")
    if len(query.strip()) < 6:
        return route("finish", reason="a greeting needs no agent")
    return route("research", "answer from the PEP corpus", "a question about PEP content")


def research(messages: list[BaseMessage]) -> AIMessage | str:
    query = _user(messages)
    web = any(word in query for word in WEB_WORDS)
    if FIRST_ROUND not in _text(messages):
        if web:
            return "Python 3.14 is the newest release [W1], announced on the blog [W2]."
        return "PEP 1 sets a 79-character line limit [S1] and explains indentation [S3]."
    if web:
        return AIMessage(
            content="", tool_calls=[tool_call("tavily_search", "w1", query="latest Python release")]
        )
    return AIMessage(
        content="", tool_calls=[tool_call("search_corpus", "s1", query="line length indentation")]
    )


def data(messages: list[BaseMessage]) -> AIMessage | str:
    if FIRST_ROUND not in _text(messages):
        return "There are 3 PEPs in the sample metadata database."
    return AIMessage(
        content="", tool_calls=[tool_call("run_sql", "q1", sql="SELECT COUNT(*) FROM peps")]
    )


def summary(messages: list[BaseMessage]) -> AIMessage | str:
    web = any(word in _user(messages) for word in ("news", "coverage"))
    if FIRST_ROUND not in _text(messages):
        if web:
            return "Recent coverage reports Python 3.14 [W1] and its release notes [W2]."
        return "PEP 1 covers line length [S1] and indentation [S2]."
    if web:
        return AIMessage(
            content="", tool_calls=[tool_call("tavily_search", "w2", query="Python news")]
        )
    return AIMessage(content="", tool_calls=[tool_call("get_document", "d1", pep_number=1)])


def finalize(messages: list[BaseMessage]) -> str:
    text = _text(messages)
    query = _user(messages)
    if "Agent results for this turn" not in text:
        return "Hello! Ask me about Python Enhancement Proposals, PEP statistics, or Python news."
    if "simulate markdown" in query:
        return MARKDOWN_ANSWER
    if "simulate m6 markdown" in query:
        return M6_MARKDOWN_ANSWER
    if "simulate m6 blocks" in query:
        return M6_BLOCKS_ANSWER
    if "simulate slow stop" in query:
        return LONG_ANSWER
    if any(word in query for word in WEB_WORDS):
        return (
            "**Latest release.** Python 3.14 is the *newest* release [W1].\n\n"
            "1. It was announced on the Python blog [W2].\n"
            "   - with a _short_ summary\n\n"
            "2. Details are on [the release page](https://www.python.org/downloads/) [W1]."
        )
    if _counting(query) and "what problem" in query:
        return (
            "There are **3** matching PEPs in the sample metadata database, and PEP 1 "
            "explains the line-length rule [S1]."
        )
    if _counting(query) and "summar" in query:
        return "There are **3** PEPs in the sample database. PEP 1 covers line length [S1]."
    if _counting(query):
        return "There are **3** PEPs in the sample metadata database."
    if "summar" in query:
        return "PEP 1 sets a line-length rule [S1] and an indentation rule [S2]."
    return (
        "PEP 1 recommends limiting lines to 79 characters [S1].\n\n"
        "It also says to use four spaces per indentation level [S3]. "
        "A marker the agents never retrieved, [S9], is removed by the citation check."
    )


class SlowModel(ScenarioChatModel):
    """LABELED TEST DOUBLE: streams the scripted answer one word at a time, slowly."""

    word_delay: float = 0.08
    stop_seconds: float = SLOW_STOP_SECONDS

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = self.scenario.next(self.provider, messages)
        words = str(message.content).split(" ")
        try:
            for index, word in enumerate(words):
                piece = word if index == len(words) - 1 else f"{word} "
                yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
                await asyncio.sleep(self.word_delay)
        except asyncio.CancelledError:
            if "simulate slow stop" in _user(messages):
                await asyncio.sleep(self.stop_seconds)  # a call that is slow to unwind
            raise
        yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata=USAGE))  # type: ignore[arg-type]


class CrashingGraph:
    """LABELED TEST DOUBLE: the real graph, except "simulate crash" raises mid-turn."""

    def __init__(self, graph: Any) -> None:
        self.graph = graph

    def __getattr__(self, name: str) -> Any:
        # Everything else (checkpointer, aget_state) is the real graph's.
        return getattr(self.graph, name)

    async def astream(self, payload: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        crash = "simulate crash" in str(payload.get("query", "")).lower()
        count = 0
        async for part in self.graph.astream(payload, *args, **kwargs):
            yield part
            count += 1
            if crash and count == 6:
                raise RuntimeError("scripted graph failure")


class HistoryDouble:
    """LABELED TEST DOUBLE of GET /api/sessions/{id}/messages (the M6 contract, ADR 0044),
    not M6's real route: it intercepts that route and wraps POST /api/chat, so it shadows
    a real history route in the app underneath.

    It records a turn when its chat stream ends with done(completed): the question, the
    answer as streamed (a token reset clears it), and the citation frames. A stopped
    turn records nothing, as in the real store. With --usage-limits it also replaces the
    app's own usage_limits health component, if the app has one, with a labeled one.
    Not production behavior."""

    def __init__(self, app: Any, usage_limits: str | None = None) -> None:
        self.app = app
        self.saved: dict[str, list[dict[str, Any]]] = {}
        self.busy: set[str] = set()
        self.pause_seconds = 1.5  # before the scripted answer, to see its progress lines
        self.usage_limits = usage_limits
        self.scripted_turns = 0
        self.shutdown_refused: set[str] = set()  # questions refused once (BRIEF_SHUTDOWN)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            match = HISTORY_PATH.match(scope["path"])
            if match and scope["method"] == "GET":
                await self.history(unquote(match.group(1)), scope, receive, send)
                return
            if scope["path"] == "/api/chat" and scope["method"] == "POST":
                await self.chat(scope, receive, send)
                return
            if scope["path"] == "/health" and self.usage_limits:
                await self.health(scope, receive, send)
                return
        await self.app(scope, receive, send)

    async def health(self, scope: Any, receive: Any, send: Any) -> None:
        # The app's own /health, plus the labeled usage_limits component; a degraded one
        # makes the overall status degraded, as in the M6 contract.
        messages: list[Any] = []

        async def keep(message: Any) -> None:
            messages.append(message)

        await self.app(scope, receive, keep)
        status = next(m["status"] for m in messages if m["type"] == "http.response.start")
        raw = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
        body = json.loads(raw)
        part = USAGE_LIMITS[str(self.usage_limits)]
        body.setdefault("components", {})["usage_limits"] = part
        if part["status"] == "degraded":
            body["status"] = "degraded"
        await JSONResponse(body, status, {"Cache-Control": "no-store"})(scope, receive, send)

    async def history(self, session_id: str, scope: Any, receive: Any, send: Any) -> None:
        headers = {"Cache-Control": "no-store"}
        if not SESSION_ID.fullmatch(session_id):
            body: dict[str, Any] = {
                "error": "invalid_request",
                "message": "session_id must be 8 to 64 characters of letters, digits, '-' or '_'.",
            }
            await JSONResponse(body, 422, headers)(scope, receive, send)
            return
        if session_id.startswith("memoryfail"):
            body = {
                "error": "memory_unavailable",
                "message": "Conversation memory could not be read (TimeoutError), so earlier "
                "turns cannot be shown. You can keep asking; each answer says whether it used "
                "earlier turns.",
            }
            await JSONResponse(body, 503, headers)(scope, receive, send)
            return
        if session_id.startswith("svcfail"):
            body = {
                "error": "service_unavailable",
                "message": "The assistant could not start its components (labeled double). "
                "/health shows which dependency is affected.",
            }
            await JSONResponse(body, 503, headers)(scope, receive, send)
            return
        messages = self.saved.get(session_id, [])[-40:]
        body = {
            "session_id": session_id,
            "status": "ok" if messages else "empty",
            "memory": {"backend": "memory", "durable": False},
            "busy": session_id in self.busy,
            "stored_messages": len(messages),
            "truncated": False,
            "messages": messages,
        }
        await JSONResponse(body, 200, headers)(scope, receive, send)

    async def chat(self, scope: Any, receive: Any, send: Any) -> None:
        chunks: list[bytes] = []
        more = True
        while more:
            message = await receive()
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        raw = b"".join(chunks)
        try:
            request = json.loads(raw or b"{}")
        except ValueError:
            request = {}
        session_id = str(request.get("session_id") or "")
        query = str(request.get("query", "")).lower()
        if SHUTTING_DOWN in query or (
            BRIEF_SHUTDOWN in query and query not in self.shutdown_refused
        ):
            self.shutdown_refused.add(query)
            headers = {"Retry-After": "5", "Cache-Control": "no-store"}
            await JSONResponse(SHUTDOWN_REFUSAL, 503, headers)(scope, receive, send)
            return
        if SERVER_RESTART in query:
            await self.scripted(session_id, request, send, SERVER_RESTART_FRAMES)
            return
        for trigger, refusal in LIMIT_REFUSALS.items():
            if trigger in query:
                headers = {
                    "Retry-After": str(refusal["retry_after_seconds"]),
                    "Cache-Control": "no-store",
                }
                await JSONResponse(refusal, 429, headers)(scope, receive, send)
                return
        if UNKNOWN_SHAPES in query:
            await self.scripted(session_id, request, send, UNKNOWN_SHAPES_FRAMES)
            return
        if any(trigger in query for trigger in SUMMARY_TRIGGERS):
            frames = summary_turn(str(request.get("query", "")))
            await self.scripted(session_id, request, send, frames)
            return
        streamed: list[bytes] = []
        replayed = False

        async def replay() -> Any:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": raw, "more_body": False}
            return await receive()

        async def tee(message: Any) -> None:
            if message["type"] == "http.response.body":
                streamed.append(message.get("body", b""))
            await send(message)

        self.busy.add(session_id)
        try:
            await self.app(scope, replay, tee)
        finally:
            self.busy.discard(session_id)
        self.record(session_id, request, parse(b"".join(streamed).decode("utf-8", "replace")))

    async def scripted(
        self, session_id: str, request: Any, send: Any, script: list[tuple[str, dict[str, Any]]]
    ) -> None:
        headers = [(b"content-type", b"text/event-stream"), (b"cache-control", b"no-store")]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        self.scripted_turns += 1
        frames: list[tuple[str, dict[str, Any]]] = []
        for event, data in script:
            if event == "pause":
                await asyncio.sleep(self.pause_seconds)
                continue
            payload = {**data, "seq": len(frames)} if event == "trace" else data
            if event in ("error", "done") and "turn_id" not in payload:
                payload = {**payload, "turn_id": f"scripted-{self.scripted_turns}"}
            frames.append((event, payload))
            body = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=True)}\n\n"
            await send(
                {"type": "http.response.body", "body": body.encode("ascii"), "more_body": True}
            )
        await send({"type": "http.response.body", "body": b"", "more_body": False})
        self.record(session_id, request, frames)

    def record(
        self, session_id: str, request: Any, frames: list[tuple[str, dict[str, Any]]]
    ) -> None:
        if not frames or frames[-1][0] != "done" or frames[-1][1].get("status") != "completed":
            return
        answer = ""
        citations: list[dict[str, Any]] = []
        for event, data in frames:
            if event == "token":
                answer = "" if data.get("reset") else answer + str(data.get("text", ""))
            elif event == "citation":
                citations.append({k: v for k, v in data.items() if k not in ("turn_id", "seq")})
        turn_id = str(frames[-1][1].get("turn_id") or "")
        self.saved.setdefault(session_id, []).extend(
            [
                {"role": "user", "turn_id": turn_id, "text": str(request.get("query", ""))},
                {"role": "assistant", "turn_id": turn_id, "text": answer, "citations": citations},
            ]
        )


class DelayChat:
    """ASGI wrapper: hold chat responses before their headers (wake-up notice check)."""

    def __init__(self, app: Any, seconds: float) -> None:
        self.app = app
        self.seconds = seconds

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"] == "/api/chat" and self.seconds:
            await asyncio.sleep(self.seconds)
        await self.app(scope, receive, send)


class FailingResearch(SlowModel):
    """LABELED TEST DOUBLE: the Research Agent's model fails on "simulate agent failure"."""

    async def _agenerate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        if role_of(messages) == "research" and "simulate agent failure" in _user(messages):
            raise RuntimeError("scripted provider failure")
        return await super()._agenerate(messages, *args, **kwargs)


def build(
    word_delay: float, stop_seconds: float = SLOW_STOP_SECONDS, usage_limits: str | None = None
) -> tuple[Any, Any]:
    scenario = Scenario(
        scripts={
            "supervisor": [supervisor],
            "research": [research],
            "data": [data],
            "summary": [summary],
            "finalize": [finalize],
        },
        delays={"supervisor": 0.6, "research": 0.8, "data": 0.5, "summary": 0.8},
    )
    root = Path(tempfile.mkdtemp(prefix="a2-ui-doubles-"))
    index_dir, db_path = root / "index", root / "peps.sqlite"
    build_sample_db(db_path, build_sample_index(index_dir))
    # A labeled placeholder, not a credential: /health then reports the keyword-embedding
    # double as the configured query embedder, which it is (G73). The OpenAI embedder is
    # built only when no retriever is injected, and this harness injects the double.
    # The index /health looks for is the harness's own sample index, so a fresh clone
    # without a built corpus index shows the truth too.
    settings = fake_settings(
        openai_api_key=SecretStr(DOUBLE_EMBEDDINGS_KEY), chroma_persist_dir=index_dir
    )
    server = FakeTavilyServer()
    models = {
        p: FailingResearch(
            provider=p, scenario=scenario, word_delay=word_delay, stop_seconds=stop_seconds
        )
        for p in ("openai", "anthropic", "google")
    }
    executor = LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": True, "google": True},
        timeouts=Timeouts(first_output_seconds=10.0, call_seconds=30.0),
    )
    deps = GraphDeps.from_settings(
        settings,
        executor=executor,
        retriever=lambda: open_retriever(index_dir, KeywordEmbeddings(), lexical_db=db_path),
        tavily=TavilyMCP(settings, http_client_factory=server.client_factory),
        db_path=db_path,
        chroma_dir=index_dir,
    )
    graph = build_graph(deps, checkpointer=InMemorySaver())
    runtime = Runtime(deps, CrashingGraph(graph), memory_status(settings))  # type: ignore[arg-type]
    app = create_app(
        loaded=LoadedSettings(settings), runtime_factory=lambda _: runtime, warm_up=True
    )
    return HistoryDouble(app, usage_limits), server


async def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--chat-delay", type=float, default=0.0)
    parser.add_argument("--word-delay", type=float, default=0.08)
    parser.add_argument("--slow-stop-seconds", type=float, default=SLOW_STOP_SECONDS)
    parser.add_argument("--usage-limits", choices=sorted(USAGE_LIMITS), default=None)
    args = parser.parse_args()
    app, server = build(args.word_delay, args.slow_stop_seconds, args.usage_limits)
    config = uvicorn.Config(
        DelayChat(app, args.chat_delay), host="127.0.0.1", port=args.port, log_level="info"
    )
    async with server.running():
        with contextlib.suppress(asyncio.CancelledError):
            await uvicorn.Server(config).serve()


if __name__ == "__main__":
    asyncio.run(main())
