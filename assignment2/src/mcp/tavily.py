"""Tavily Remote MCP client: lazy discovery, bounded calls, degrade and report.

Transport (handout Sections 2.5 and 3.4; MCP-06): Streamable HTTP to the remote
endpoint through `langchain-mcp-adapters`, with the key only in the
`tavilyApiKey` query parameter (`Settings.tavily_endpoint()`). There is no local
MCP process and no OAuth flow.

Availability (MCP-07, REL-01):

- Nothing here touches the network at import or construction, so startup never
  depends on Tavily.
- Tools are discovered on first use, under a timeout, and cached. A failed
  discovery marks Tavily unavailable with a reason and is retried no sooner than
  `TAVILY_RETRY_AFTER_SECONDS` later. Callers get an `McpCallOutcome` with a
  status instead of an exception, so an agent can answer from the corpus and the
  answer can say that live web search failed.

Secrets (SEC-01, T-SEC-03): the endpoint URL carries the key. It is passed only
to the MCP client. Status, traces, and errors use the URL without its query
string, failure details are fixed text plus an exception class name and HTTP
status, and the HTTP and MCP client loggers are turned off.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal
from uuid import uuid4

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from src.config import Settings
from src.telemetry.redaction import quiet_http_loggers

SERVER_NAME: Final = "tavily"
TRANSPORT: Final = "streamable_http"
SEARCH_TOOL: Final = "tavily_search"
EXTRACT_TOOL: Final = "tavily_extract"
# Input-size bounds for text placed in a model prompt (not output caps).
MAX_RESULT_CONTENT_CHARS: Final = 4_000
MAX_EXTRACT_CHARS: Final = 30_000

TavilyState = Literal["not_configured", "not_checked", "available", "unavailable"]
CallStatus = Literal["ok", "error", "timeout", "unavailable"]
ToolsLoader = Callable[[], Awaitable[Sequence[BaseTool]]]
HttpxFactory = Callable[..., Any]


class TavilyUnavailable(Exception):
    """Tavily cannot be used right now. `kind` and `detail` are safe to show."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class WebResult:
    """One web page returned by a Tavily tool. All text is untrusted."""

    url: str
    title: str
    content: str
    published_date: str | None = None
    score: float | None = None


@dataclass
class McpCallOutcome:
    """What one MCP tool call returned, or why it did not."""

    tool: str
    status: CallStatus
    results: list[WebResult] = field(default_factory=list)
    latency_ms: float = 0.0
    error_kind: str | None = None
    detail: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)


def _walk(error: BaseException) -> list[BaseException]:
    """The exception, the leaves of any exception group, and their causes."""
    found: list[BaseException] = []
    stack = [error]
    while stack:
        item = stack.pop()
        if item in found:
            continue
        found.append(item)
        if isinstance(item, BaseExceptionGroup):
            stack.extend(item.exceptions)
        if item.__cause__ is not None:
            stack.append(item.__cause__)
        if item.__context__ is not None and not item.__suppress_context__:
            stack.append(item.__context__)
    return found


def classify_mcp_error(error: BaseException) -> tuple[str, str]:
    """Map an MCP or HTTP failure to (kind, safe detail). Never uses the message text."""
    import httpx
    from langchain_core.tools import ToolException

    chain = _walk(error)
    for item in chain:
        if isinstance(item, httpx.HTTPStatusError):
            code = item.response.status_code
            if code in (401, 403):
                return "auth", f"Tavily rejected the credential (HTTP {code})."
            if code == 429:
                return "rate_limit", "Tavily rate limit or quota reached (HTTP 429)."
            if code >= 500:
                return "server_error", f"Tavily server error (HTTP {code})."
            return "http_error", f"Tavily returned HTTP {code}."
    for item in chain:
        if isinstance(item, TimeoutError | httpx.TimeoutException):
            return "timeout", "Tavily did not respond in time."
        if isinstance(item, httpx.TransportError):
            return "connection", f"Could not reach Tavily ({type(item).__name__})."
    for item in chain:
        if isinstance(item, ToolException):
            return "tool_error", "The Tavily tool reported an error for this request."
        if type(item).__name__ == "McpError":
            return "protocol_error", "The MCP session failed (McpError)."
    return "unknown", f"Tavily call failed ({type(error).__name__})."


_FIELD = re.compile(
    r"^(Title|URL|Content|Raw Content|Published Date|Score|Answer):\s?(.*)$", re.IGNORECASE
)


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... {len(text) - limit} characters not shown]"


def _from_mapping(item: Mapping[str, Any], limit: int) -> WebResult | None:
    url = str(item.get("url") or "").strip()
    content = item.get("raw_content") or item.get("content") or ""
    if not url and not content:
        return None
    score = item.get("score")
    return WebResult(
        url=url,
        title=str(item.get("title") or url or "Web result").strip(),
        content=_clip(str(content), limit),
        published_date=str(item["published_date"]) if item.get("published_date") else None,
        score=float(score) if isinstance(score, int | float) else None,
    )


def _from_json(value: Any, limit: int) -> list[WebResult] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, Mapping):
        for key in ("results", "result"):
            if key in value:
                return _from_json(value[key], limit)
        single = _from_mapping(value, limit)
        return [single] if single else []
    if isinstance(value, list):
        parsed = [_from_mapping(item, limit) for item in value if isinstance(item, Mapping)]
        return [item for item in parsed if item is not None]
    return None


def _from_text(text: str, limit: int) -> list[WebResult]:
    """Parse the `Title: / URL: / Content:` text layout of Tavily's MCP server."""
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}
    last: str | None = None
    for line in text.splitlines():
        match = _FIELD.match(line.strip())
        if match:
            name = match.group(1).lower()
            if name == "answer":
                last = None
                continue
            starts_new = name == "title" or (name == "url" and "url" in current)
            if starts_new and current:
                records.append(current)
                current = {}
            current[name] = match.group(2)
            last = name
        elif last is not None:
            current[last] = current[last] + "\n" + line
    if current:
        records.append(current)
    results = []
    for record in records:
        body = record.get("raw content") or record.get("content") or ""
        if not record.get("url") and not body:
            continue
        results.append(
            WebResult(
                url=record.get("url", "").strip(),
                title=record.get("title", "").strip() or record.get("url", "Web result").strip(),
                content=_clip(body, limit),
                published_date=record.get("published date", "").strip() or None,
            )
        )
    if not results and text.strip():
        results.append(WebResult(url="", title="Web search result", content=_clip(text, limit)))
    return results


def parse_results(message: ToolMessage, limit: int = MAX_RESULT_CONTENT_CHARS) -> list[WebResult]:
    """Turn a Tavily tool message (JSON, structured content, or text) into results."""
    artifact = message.artifact
    if isinstance(artifact, Mapping):
        structured = artifact.get("structured_content")
        parsed = _from_json(structured, limit) if structured is not None else None
        if parsed:
            return parsed
    texts: list[str] = []
    content = message.content
    if isinstance(content, str):
        texts.append(content)
    else:
        for block in content:
            if isinstance(block, str):
                texts.append(block)
            elif isinstance(block, Mapping) and block.get("type") == "text":
                texts.append(str(block.get("text", "")))
    results: list[WebResult] = []
    for text in texts:
        parsed = _from_json(text, limit)
        results.extend(parsed if parsed is not None else _from_text(text, limit))
    return results


def _allowed_arguments(tool: BaseTool, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Drop None values and any argument the discovered tool schema does not define."""
    schema = tool.args if isinstance(tool.args, Mapping) else {}
    return {
        name: value
        for name, value in arguments.items()
        if value is not None and (not schema or name in schema)
    }


class TavilyMCP:
    """Shared Tavily Remote MCP access for every agent that binds a Tavily tool."""

    def __init__(
        self,
        settings: Settings,
        *,
        tools_loader: ToolsLoader | None = None,
        http_client_factory: HttpxFactory | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        quiet_http_loggers()
        self.settings = settings
        self._loader = tools_loader
        self._http_client_factory = http_client_factory
        self._clock = clock
        self._tools: dict[str, BaseTool] | None = None
        self._state: TavilyState = (
            "not_configured" if settings.tavily_api_key is None else "not_checked"
        )
        self._detail = "TAVILY_API_KEY is not set." if settings.tavily_api_key is None else ""
        self._kind: str | None = "configuration" if settings.tavily_api_key is None else None
        self._retry_at = 0.0
        self._lock: asyncio.Lock | None = None
        self.discovery_count = 0

    @property
    def public_endpoint(self) -> str:
        return self.settings.public_tavily_endpoint()

    def connection(self) -> dict[str, Any]:
        """The adapter connection. It contains the key: never log or trace it."""
        timeout = self.settings.tavily_call_timeout_seconds
        connection: dict[str, Any] = {
            "transport": TRANSPORT,
            "url": self.settings.tavily_endpoint(),
            "timeout": timeout,
            "sse_read_timeout": timeout,
        }
        if self._http_client_factory is not None:
            connection["httpx_client_factory"] = self._http_client_factory
        return connection

    def status(self) -> dict[str, Any]:
        """Current availability without any network call (for health and traces)."""
        return {
            "server": SERVER_NAME,
            "endpoint": self.public_endpoint,
            "transport": TRANSPORT,
            "state": self._state,
            "error_kind": self._kind,
            "detail": self._detail,
            "tools": sorted(self._tools) if self._tools else [],
        }

    async def _load(self) -> Sequence[BaseTool]:
        if self._loader is not None:
            return await self._loader()
        from langchain_mcp_adapters.tools import load_mcp_tools

        return await load_mcp_tools(
            None,
            connection=self.connection(),  # type: ignore[arg-type]
            server_name=SERVER_NAME,
        )

    async def discover(self) -> dict[str, BaseTool]:
        """Return the cached tools, discovering them on first use. Raises TavilyUnavailable."""
        if self.settings.tavily_api_key is None:
            raise TavilyUnavailable("configuration", "TAVILY_API_KEY is not set.")
        if self._tools is not None:
            return self._tools
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._tools is not None:
                return self._tools
            if self._state == "unavailable" and self._clock() < self._retry_at:
                raise TavilyUnavailable(self._kind or "unknown", self._detail)
            self.discovery_count += 1
            try:
                async with asyncio.timeout(self.settings.tavily_discovery_timeout_seconds):
                    tools = await self._load()
            except asyncio.CancelledError:
                raise
            except BaseException as error:  # noqa: BLE001 - every failure degrades
                if isinstance(error, KeyboardInterrupt | SystemExit):
                    raise
                kind, detail = classify_mcp_error(error)
                self._mark_unavailable(kind, f"Tool discovery failed: {detail}")
                raise TavilyUnavailable(kind, self._detail) from None
            by_name = {tool.name: tool for tool in tools}
            if SEARCH_TOOL not in by_name:
                self._mark_unavailable("protocol_error", "The server lists no tavily_search tool.")
                raise TavilyUnavailable("protocol_error", self._detail)
            self._tools, self._state, self._kind, self._detail = by_name, "available", None, ""
            return by_name

    def _mark_unavailable(self, kind: str, detail: str) -> None:
        self._tools = None
        self._state, self._kind, self._detail = "unavailable", kind, detail
        self._retry_at = self._clock() + self.settings.tavily_retry_after_seconds

    async def call(self, tool_name: str, arguments: Mapping[str, Any]) -> McpCallOutcome:
        """Call one Tavily tool. Never raises for a Tavily failure; the status says why."""
        started = self._clock()

        def elapsed() -> float:
            return round((self._clock() - started) * 1000, 1)

        try:
            tools = await self.discover()
        except TavilyUnavailable as error:
            return McpCallOutcome(
                tool=tool_name,
                status="unavailable",
                latency_ms=elapsed(),
                error_kind=error.kind,
                detail=error.detail,
                arguments=dict(arguments),
            )
        tool = tools.get(tool_name)
        if tool is None:
            return McpCallOutcome(
                tool=tool_name,
                status="unavailable",
                latency_ms=elapsed(),
                error_kind="missing_tool",
                detail=f"The Tavily server does not offer {tool_name}.",
                arguments=dict(arguments),
            )
        args = _allowed_arguments(tool, arguments)
        call = {"type": "tool_call", "name": tool_name, "args": args, "id": uuid4().hex}
        try:
            async with asyncio.timeout(self.settings.tavily_call_timeout_seconds):
                message = await tool.ainvoke(call)
        except asyncio.CancelledError:
            raise
        except BaseException as error:  # noqa: BLE001 - every failure degrades
            if isinstance(error, KeyboardInterrupt | SystemExit):
                raise
            kind, detail = classify_mcp_error(error)
            if kind in ("auth", "connection", "protocol_error"):
                # The session or credential is broken; rediscover after the delay.
                self._mark_unavailable(kind, detail)
            return McpCallOutcome(
                tool=tool_name,
                status="timeout" if kind == "timeout" else "error",
                latency_ms=elapsed(),
                error_kind=kind,
                detail=detail,
                arguments=args,
            )
        if not isinstance(message, ToolMessage):
            message = ToolMessage(content=str(message), tool_call_id=call["id"])
        if message.status == "error":
            return McpCallOutcome(
                tool=tool_name,
                status="error",
                latency_ms=elapsed(),
                error_kind="tool_error",
                detail="The Tavily tool reported an error for this request.",
                arguments=args,
            )
        limit = MAX_EXTRACT_CHARS if tool_name == EXTRACT_TOOL else MAX_RESULT_CONTENT_CHARS
        return McpCallOutcome(
            tool=tool_name,
            status="ok",
            results=parse_results(message, limit),
            latency_ms=elapsed(),
            arguments=args,
        )
