"""LABELED TEST DOUBLES for the M4 graph tests. Nothing here is provider or MCP evidence.

- `ScenarioChatModel`: a fake chat model. It identifies which prompt called it
  (supervisor, an agent, or finalize) from the system message and plays back that
  role's scripted responses: structured JSON, tool calls, or streamed text.
- `FakeTavilyServer`: an in-process MCP server (the official `mcp` FastMCP class)
  exposing fake `tavily_search` and `tavily_extract` tools over the real Streamable
  HTTP protocol, reached through httpx's ASGI transport. It records each call and
  each request URL, and can fail on purpose (bad key, server error, tool error).
- `make_world`: a sample corpus index (keyword-hash embeddings, real Chroma, real
  hybrid retriever), its metadata database, the fake MCP server, and an executor
  whose three providers are all `ScenarioChatModel` instances.

The tests at the bottom check the doubles themselves.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import ConfigDict, Field, SecretStr
from test_rag_doubles import KeywordEmbeddings, build_sample_db, build_sample_index

from src.config import Settings
from src.graph import GraphDeps, build_graph, run_turn
from src.llm import LLMExecutor, Timeouts
from src.mcp import TavilyMCP
from src.rag.retriever import open_retriever

SENTINEL = "sentinel-tavily-credential-7f3a9c2e1b"
FAKE_MCP_URL = "http://fake-tavily.test/mcp/"
USAGE = {"input_tokens": 50, "output_tokens": 20, "total_tokens": 70}

ROLE_MARKERS = {
    "You are the supervisor": "supervisor",
    "You are the Research Agent": "research",
    "You are the Summary Agent": "summary",
    "You are the Data Agent": "data",
    "You are the final answer step": "finalize",
    "You answer questions about Python Enhancement Proposals": "rag_chain",
}


def role_of(messages: list[BaseMessage]) -> str:
    for message in messages:
        if isinstance(message, SystemMessage):
            for marker, role in ROLE_MARKERS.items():
                if str(message.content).startswith(marker):
                    return role
    return "unknown"


def route(next_agent: str, subtask: str = "", reason: str = "scripted route") -> str:
    return json.dumps({"next_agent": next_agent, "subtask": subtask, "routing_reason": reason})


def tool_call(name: str, call_id: str = "", **args: Any) -> dict[str, Any]:
    return {"name": name, "args": args, "id": call_id or f"call-{name}", "type": "tool_call"}


Response = str | AIMessage | Exception | Callable[[list[BaseMessage]], "str | AIMessage"]


@dataclass
class Scenario:
    """Scripted responses per role, consumed in order (the last one repeats)."""

    scripts: dict[str, list[Response]] = field(default_factory=dict)
    # (provider, role) pairs that always raise, to inject provider failures.
    failures: dict[tuple[str, str], Exception] = field(default_factory=dict)
    # Seconds to wait before answering, per role (to exercise timeouts).
    delays: dict[str, float] = field(default_factory=dict)
    # (provider, role) pairs whose stream raises after this many pieces (mid-stream
    # failure, to exercise `token_reset`).
    stream_failures: dict[tuple[str, str], int] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)
    seen: dict[str, list[list[BaseMessage]]] = field(default_factory=dict)
    bound: dict[str, list[list[str]]] = field(default_factory=dict)
    _cursor: dict[str, int] = field(default_factory=dict)

    def next(self, provider: str, messages: list[BaseMessage]) -> AIMessage:
        role = role_of(messages)
        self.calls.append((provider, role))
        self.seen.setdefault(role, []).append(list(messages))
        if (provider, role) in self.failures:
            raise self.failures[(provider, role)]
        script = self.scripts.get(role) or ["scripted reply"]
        index = self._cursor.get(role, 0)
        self._cursor[role] = index + 1
        item = script[min(index, len(script) - 1)]
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(messages)
        if isinstance(item, AIMessage):
            return item.model_copy(update={"usage_metadata": USAGE})
        return AIMessage(content=item, usage_metadata=USAGE)  # type: ignore[arg-type]

    def roles(self) -> list[str]:
        return [role for _, role in self.calls]


class ScenarioChatModel(BaseChatModel):
    """LABELED TEST DOUBLE: a fake chat model that plays a `Scenario`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    provider: str
    scenario: Any
    pending_tools: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scenario-test-double"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("The test double is async only.")

    def _record_tools(self, messages: list[BaseMessage]) -> None:
        if self.pending_tools:
            self.scenario.bound.setdefault(role_of(messages), []).append(list(self.pending_tools))

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self._record_tools(messages)
        await asyncio.sleep(self.scenario.delays.get(role_of(messages), 0.0))
        message = self.scenario.next(self.provider, messages)
        return ChatResult(generations=[ChatGeneration(message=message)])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = self.scenario.next(self.provider, messages)
        words = str(message.content).split(" ")
        fail_after = self.scenario.stream_failures.get((self.provider, role_of(messages)))
        for index, word in enumerate(words):
            if fail_after is not None and index == fail_after:
                raise RuntimeError("scripted mid-stream failure")
            piece = word if index == len(words) - 1 else f"{word} "
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
            await asyncio.sleep(0)
        yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata=USAGE))  # type: ignore[arg-type]

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScenarioChatModel:  # type: ignore[override]
        return self.model_copy(update={"pending_tools": [t.name for t in tools]})

    def with_structured_output(  # type: ignore[override]
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Any:
        async def run(messages: Any) -> dict[str, Any]:
            raw = await self.ainvoke(messages)
            try:
                parsed, error = schema.model_validate_json(str(raw.text)), None
            except Exception as exc:  # noqa: BLE001 - mirrors LangChain's include_raw
                parsed, error = None, exc
            return {"raw": raw, "parsed": parsed, "parsing_error": error}

        return RunnableLambda(run)


def scenario_executor(scenario: Scenario, settings: Settings) -> LLMExecutor:
    models = {
        p: ScenarioChatModel(provider=p, scenario=scenario)
        for p in ("openai", "anthropic", "google")
    }
    return LLMExecutor(
        settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": True, "google": True},
        timeouts=Timeouts(first_output_seconds=5.0, call_seconds=10.0),
    )


# ------------------------------------------------------------------ fake Tavily MCP server


class FakeTavilyServer:
    """LABELED TEST DOUBLE: an in-process MCP server with fake Tavily tools."""

    def __init__(self, *, stateful: bool = False) -> None:
        from mcp.server.fastmcp import FastMCP
        from mcp.server.transport_security import TransportSecuritySettings

        # ok | auth | server_error | rate_limit (HTTP level, every request) |
        # tool_error | hang | payload_401 (inside a successful tools/call result)
        self.mode = "ok"
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.request_urls: list[str] = []
        self.hang_seconds = 5.0
        # Scripted rate limits (ADR 0030): the next N HTTP requests get 429 (with an
        # optional Retry-After header), and the next N tool results carry an error
        # object with `payload_status` (429 by default) and an optional retry_after.
        self.http_429_left = 0
        self.retry_after_header: str | None = None
        # 429 for the next N POSTs of one JSON-RPC method, e.g. "notifications/initialized".
        self.http_429_methods: dict[str, int] = {}
        # Stateful mode (session IDs) makes the client open a GET stream and send a
        # DELETE at close; these statuses answer them (ADR 0032), e.g. 405 or 429.
        self.get_status: int | None = None
        self.delete_status: int | None = None
        # POSTs of these JSON-RPC methods wait `hang_seconds` before they are served.
        self.hang_methods: set[str] = set()
        # POSTs of these JSON-RPC methods fail with httpx.ReadError in the client.
        self.read_error_methods: set[str] = set()
        self.payload_errors_left = 0
        self.payload_status = 429
        self.payload_retry_after: Any = None
        server = FastMCP(
            "fake-tavily",
            stateless_http=not stateful,
            json_response=True,
            streamable_http_path="/mcp/",
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

        @server.tool(name="tavily_search")
        async def tavily_search(
            query: str,
            max_results: int = 5,
            topic: str = "general",
            time_range: str | None = None,
            search_depth: str = "basic",
        ) -> str:
            """Fake web search."""
            return await self._answer(
                "tavily_search", {"query": query, "topic": topic, "time_range": time_range}
            )

        @server.tool(name="tavily_extract")
        async def tavily_extract(urls: list[str], extract_depth: str = "basic") -> str:
            """Fake page extraction."""
            return await self._answer("tavily_extract", {"urls": urls})

        self.server = server
        self.app = server.streamable_http_app()

    async def _answer(self, tool: str, args: dict[str, Any]) -> str:
        self.calls.append((tool, args))
        if self.payload_errors_left > 0:
            self.payload_errors_left -= 1
            body: dict[str, Any] = {"error": "Rate limited", "status": self.payload_status}
            if self.payload_retry_after is not None:
                body["retry_after"] = self.payload_retry_after
            return json.dumps(body)
        if self.mode == "tool_error":
            raise ValueError("scripted tool failure")
        if self.mode == "payload_401":
            # The shape Tavily's remote server returns for a bad key (live diagnosis).
            return json.dumps(
                {
                    "error": "Search failed",
                    "status": 401,
                    "detail": {"error": "Unauthorized: missing or invalid API key."},
                }
            )
        if self.mode == "hang":
            await asyncio.sleep(self.hang_seconds)
        if tool == "tavily_extract":
            url = args["urls"][0]
            return json.dumps(
                {"results": [{"url": url, "raw_content": f"Full page text of {url}."}]}
            )
        query = args["query"]
        return (
            "Detailed Results:\n\n"
            f"Title: News about {query}\nURL: https://news.example.org/{len(self.calls)}\n"
            f"Content: Recent coverage of {query}.\n\n"
            "Title: Second page\nURL: https://blog.example.org/post\nContent: More coverage."
        )

    async def asgi(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            query = scope.get("query_string", b"").decode()
            self.request_urls.append(f"{scope.get('path')}?{query}")
            if scope.get("method") == "GET" and self.get_status is not None:
                await self._send_status(send, self.get_status)
                return
            if scope.get("method") == "DELETE" and self.delete_status is not None:
                await self._send_status(send, self.delete_status)
                return
            if (self.http_429_methods or self.hang_methods) and scope.get("method") == "POST":
                receive, method = await self._peek_method(receive)
                if self.http_429_methods.get(method or "", 0) > 0:
                    self.http_429_methods[method or ""] -= 1
                    await self._send_429(send)
                    return
                if method in self.hang_methods:
                    await asyncio.sleep(self.hang_seconds)
            if self.http_429_left > 0:
                self.http_429_left -= 1
                await self._send_429(send)
                return
            if self.mode == "auth":
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
            if self.mode in ("server_error", "rate_limit"):
                status = 503 if self.mode == "server_error" else 429
                await send({"type": "http.response.start", "status": status, "headers": []})
                await send({"type": "http.response.body", "body": b"down"})
                return
        await self.app(scope, receive, send)

    async def _send_429(self, send: Any) -> None:
        await self._send_status(send, 429)

    async def _send_status(self, send: Any, status: int) -> None:
        headers = []
        if status == 429 and self.retry_after_header is not None:
            headers.append((b"retry-after", self.retry_after_header.encode()))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b"scripted status"})

    async def _peek_method(self, receive: Any) -> tuple[Any, str | None]:
        """Read the request body for its JSON-RPC method, then replay it to the app."""
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        try:
            method = json.loads(body).get("method")
        except (ValueError, AttributeError):
            method = None
        replayed = False

        async def replay() -> Any:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        return replay, method

    def client_factory(
        self, headers: Any = None, timeout: Any = None, auth: Any = None
    ) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=_DropTransport(self, httpx.ASGITransport(app=self.asgi)),
            headers=headers,
            timeout=timeout,
            auth=auth,
        )

    @contextlib.asynccontextmanager
    async def running(self) -> AsyncIterator[FakeTavilyServer]:
        async with self.server.session_manager.run():
            yield self


class _DropTransport(httpx.AsyncBaseTransport):
    """LABELED TEST DOUBLE: raises httpx.ReadError for POSTs of chosen JSON-RPC methods."""

    def __init__(self, server: FakeTavilyServer, inner: httpx.AsyncBaseTransport) -> None:
        self.server = server
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.server.read_error_methods and request.method == "POST":
            body = await request.aread()
            try:
                method = json.loads(body).get("method")
            except (ValueError, AttributeError):
                method = None
            if method in self.server.read_error_methods:
                raise httpx.ReadError("scripted connection drop", request=request)
        return await self.inner.handle_async_request(request)


def unreachable_factory(
    headers: Any = None, timeout: Any = None, auth: Any = None
) -> httpx.AsyncClient:
    """LABELED TEST DOUBLE: every request fails to connect."""

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    return httpx.AsyncClient(
        transport=httpx.MockTransport(refuse), headers=headers, timeout=timeout
    )


def fake_settings(**overrides: Any) -> Settings:
    """Defaults only (no environment, no .env), plus a sentinel Tavily key."""
    values: dict[str, Any] = {
        "tavily_api_key": SecretStr(SENTINEL),
        "tavily_mcp_url": FAKE_MCP_URL,
        "tavily_discovery_timeout_seconds": 5.0,
        "tavily_call_timeout_seconds": 5.0,
    }
    values.update(overrides)
    return Settings.model_construct(**values)


@dataclass
class World:
    settings: Settings
    scenario: Scenario
    server: FakeTavilyServer
    deps: GraphDeps
    graph: Any
    db_path: Path
    index_dir: Path

    async def turn(self, query: str, session: str = "session-1") -> Any:
        """Run one turn. Call inside `async with world.running():` when MCP is used."""
        return await run_turn(self.graph, self.deps, query, session)

    def running(self) -> contextlib.AbstractAsyncContextManager[FakeTavilyServer]:
        return self.server.running()


def make_world(
    tmp_path: Path,
    scenario: Scenario,
    *,
    settings: Settings | None = None,
    http_factory: Any = None,
    checkpointer: Any = None,
    retriever: Any = None,
) -> World:
    index_dir = tmp_path / "index"
    db_path = tmp_path / "peps.sqlite"
    if not index_dir.exists():
        chunks = build_sample_index(index_dir)
        build_sample_db(db_path, chunks)
    settings = settings or fake_settings()
    server = FakeTavilyServer()
    tavily = TavilyMCP(settings, http_client_factory=http_factory or server.client_factory)
    deps = GraphDeps.from_settings(
        settings,
        executor=scenario_executor(scenario, settings),
        retriever=retriever
        or (lambda: open_retriever(index_dir, KeywordEmbeddings(), lexical_db=db_path)),
        tavily=tavily,
        db_path=db_path,
        chroma_dir=index_dir,
    )
    graph = build_graph(deps, checkpointer=checkpointer)
    return World(settings, scenario, server, deps, graph, db_path, index_dir)


# ------------------------------------------------------------------ self-tests of the doubles


def test_role_detection_matches_every_production_prompt() -> None:
    from src.agents.prompts import DATA_PROMPT, RESEARCH_PROMPT, SUMMARY_PROMPT
    from src.graph.finalize import FINALIZE_PROMPT
    from src.graph.supervisor import SUPERVISOR_PROMPT
    from src.rag.chain import SYSTEM_PROMPT

    prompts = {
        "supervisor": SUPERVISOR_PROMPT,
        "research": RESEARCH_PROMPT,
        "summary": SUMMARY_PROMPT,
        "data": DATA_PROMPT,
        "finalize": FINALIZE_PROMPT,
        "rag_chain": SYSTEM_PROMPT,
    }
    for role, prompt in prompts.items():
        assert role_of([SystemMessage(content=prompt)]) == role


@pytest.mark.asyncio
async def test_scenario_plays_scripts_in_order_per_role() -> None:
    scenario = Scenario(scripts={"research": ["one", "two"]})
    model = ScenarioChatModel(provider="openai", scenario=scenario)
    from src.agents.prompts import RESEARCH_PROMPT

    messages = [SystemMessage(content=RESEARCH_PROMPT)]
    assert (await model.ainvoke(messages)).text == "one"
    assert (await model.ainvoke(messages)).text == "two"
    assert (await model.ainvoke(messages)).text == "two"
    assert scenario.calls == [("openai", "research")] * 3


@pytest.mark.asyncio
async def test_fake_tavily_server_speaks_streamable_http_mcp() -> None:
    server = FakeTavilyServer()
    settings = fake_settings()
    async with server.running():
        tavily = TavilyMCP(settings, http_client_factory=server.client_factory)
        outcome = await tavily.call("tavily_search", {"query": "python release"})
    assert outcome.status == "ok"
    assert [r.url for r in outcome.results] == [
        "https://news.example.org/1",
        "https://blog.example.org/post",
    ]
    assert server.calls[0][0] == "tavily_search"
    assert all(SENTINEL in url for url in server.request_urls)
