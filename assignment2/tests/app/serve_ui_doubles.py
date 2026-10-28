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

`--chat-delay N` holds every chat response for N seconds before its headers (to
exercise the page's wake-up notice); `--word-delay` slows the answer stream.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import re
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage  # noqa: E402
from langchain_core.outputs import ChatGenerationChunk  # noqa: E402
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from pydantic import SecretStr  # noqa: E402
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
from src.graph import GraphDeps, build_graph  # noqa: E402
from src.llm import LLMExecutor, Timeouts  # noqa: E402
from src.mcp import TavilyMCP  # noqa: E402
from src.rag.retriever import open_retriever  # noqa: E402

FIRST_HOP = "(no agent has run yet in this turn)"
DOUBLE_EMBEDDINGS_KEY = "labeled-test-double-keyword-embeddings"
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


def build(word_delay: float, stop_seconds: float = SLOW_STOP_SECONDS) -> tuple[Any, Any]:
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
    return app, server


async def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--chat-delay", type=float, default=0.0)
    parser.add_argument("--word-delay", type=float, default=0.08)
    parser.add_argument("--slow-stop-seconds", type=float, default=SLOW_STOP_SECONDS)
    args = parser.parse_args()
    app, server = build(args.word_delay, args.slow_stop_seconds)
    config = uvicorn.Config(
        DelayChat(app, args.chat_delay), host="127.0.0.1", port=args.port, log_level="info"
    )
    async with server.running():
        with contextlib.suppress(asyncio.CancelledError):
            await uvicorn.Server(config).serve()


if __name__ == "__main__":
    asyncio.run(main())
