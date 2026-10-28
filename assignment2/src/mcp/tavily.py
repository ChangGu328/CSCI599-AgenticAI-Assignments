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
- Call-level failures after a successful discovery (ADR 0026): Tavily's remote
  server lists its tools even with a bad key and returns HTTP errors such as 401
  as a JSON error object inside a successful tool result, so such payloads are
  failures too. An auth failure (401, 403) marks Tavily unavailable at once.
  Transient failures (5xx, 429, timeouts, connection and session errors, tool
  errors) mark it degraded; `TRANSIENT_FAILURE_THRESHOLD` of them in a row open a
  breaker for the retry delay, during which calls return at once without
  reaching the server. A success clears the state.
- HTTP 429 (ADR 0030): a `tools/call` that gets 429, as an HTTP status or inside a
  successful result, is retried `TAVILY_RATE_LIMIT_RETRIES` times (default once)
  after Retry-After or a short backoff, never longer than
  `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS`, and only when the retry still fits in
  `TAVILY_CALL_TIMEOUT_SECONDS` and the tool call's deadline. One call counts once
  toward the breaker, however many attempts it makes. No other status is retried.
  The MCP client can lose the status of a failed request (a 429 on
  `notifications/initialized` surfaces as `ClosedResourceError`), so an httpx
  response hook records each response's request method, status, and Retry-After
  value, and nothing else, during an attempt (ADR 0031). Only a POST answered with
  429 fills in a lost status: the client's GET stream and closing DELETE are side
  requests a server may answer with 405 or 429 without failing the call (ADR 0032).

Secrets (SEC-01, T-SEC-03): the endpoint URL carries the key. It is passed only
to the MCP client. Status, traces, and errors use the URL without its query
string, failure details are fixed text plus an exception class name and HTTP
status, and the HTTP and MCP client loggers are turned off.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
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

TRANSIENT_FAILURE_THRESHOLD: Final = 3
# HTTP 429 retry (ADR 0030): the wait without Retry-After, the least time left for a
# retry, and the margin kept before the tool call's deadline.
RATE_LIMIT_STATUS: Final = 429
RATE_LIMIT_BACKOFF_SECONDS: Final = 1.5
MIN_RETRY_SECONDS: Final = 2.0
DEADLINE_MARGIN_SECONDS: Final = 0.5
# Bound on the closing DELETE of a stateful MCP session: it only releases the
# server's session, so a slow answer must not hold a finished or cancelled call open
# (M4 input; ADR 0040 P6).
CLOSE_SECONDS: Final = 2.0
UNREADABLE_RESULT: Final = "The Tavily result could not be read."

# The `time.monotonic()` time by which the current tool call must end. The agent loop
# sets it for each tool call from the turn deadline; None outside an agent turn.
TOOL_CALL_DEADLINE: ContextVar[float | None] = ContextVar("tavily_tool_call_deadline", default=None)
# The (request method, status, Retry-After seconds) of each HTTP response during the
# current attempt or discovery; never a URL or any other header (ADR 0031, ADR 0032).
Seen = list[tuple[str, int, float | None]]
_RESPONSES: ContextVar[Seen | None] = ContextVar("tavily_responses", default=None)
HTTP_STATUS_RANGE: Final = range(100, 600)

TavilyState = Literal["not_configured", "not_checked", "available", "degraded", "unavailable"]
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
    # Requests sent for this call (0 when it never reached the server), and the
    # seconds waited before a 429 retry (ADR 0030).
    attempts: int = 1
    waited_seconds: float = 0.0


@dataclass(frozen=True)
class _Failure:
    """Why one attempt failed: safe kind and detail, the HTTP status, and Retry-After."""

    kind: str
    detail: str
    status: int | None = None
    retry_after: float | None = None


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


def classify_status(code: int) -> tuple[str, str]:
    """Map an HTTP status from Tavily to (kind, safe detail)."""
    if code in (401, 403):
        return "auth", f"Tavily rejected the credential (HTTP {code})."
    if code in (429, 432, 433):
        return "rate_limit", f"Tavily rate limit or plan quota reached (HTTP {code})."
    if code >= 500:
        return "server_error", f"Tavily server error (HTTP {code})."
    return "http_error", f"Tavily returned HTTP {code}."


def _seconds(value: float | int) -> float | None:
    try:
        seconds = float(value)
    except OverflowError:
        return math.inf  # too large to wait for: no retry
    return None if math.isnan(seconds) else max(0.0, seconds)


def retry_after_seconds(value: Any) -> float | None:
    """Seconds from a Retry-After value (delta-seconds or an HTTP date), if it is one.

    A value too large for a float counts as infinite (no retry); NaN is ignored."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return _seconds(value)
    if not isinstance(value, str) or len(value) > 64:
        return None
    text = value.strip()
    try:
        return _seconds(float(text))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when.tzinfo is None:
        return None
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


async def _bound_close(request: Any) -> None:
    """httpx request hook: the closing DELETE gets a short timeout of its own."""
    if str(request.method) == "DELETE":
        timeout = dict(request.extensions.get("timeout") or {})
        for name in ("connect", "read", "write", "pool"):
            current = timeout.get(name)
            timeout[name] = CLOSE_SECONDS if current is None else min(current, CLOSE_SECONDS)
        request.extensions["timeout"] = timeout


async def _note_response(response: Any) -> None:
    """httpx response hook: keep the method, status, and Retry-After of the attempt."""
    seen = _RESPONSES.get()
    if seen is not None:
        wait = retry_after_seconds(response.headers.get("retry-after"))
        seen.append((str(response.request.method), response.status_code, wait))


def _lost_status(failure: _Failure, seen: Sequence[tuple[str, int, float | None]]) -> _Failure:
    """A failure whose status the MCP client lost becomes a 429, but only if a POST of
    this attempt was answered with 429 (ADR 0032). Any other recorded status, such as a
    405 on the client's GET stream or closing DELETE, never replaces the failure."""
    if failure.status is not None:
        return failure
    for method, code, wait in reversed(seen):
        if method == "POST" and code == RATE_LIMIT_STATUS:
            return _Failure(*classify_status(code), code, wait)
    return failure


def _posted(error: Any) -> bool:
    """Whether an httpx status error answers a POST (the MCP request itself)."""
    try:
        return str(error.request.method) == "POST"
    except (AttributeError, RuntimeError):
        return True


def _error_failure(error: BaseException) -> _Failure:
    import httpx

    for item in _walk(error):
        if isinstance(item, httpx.HTTPStatusError) and _posted(item):
            code = item.response.status_code
            kind, detail = classify_status(code)
            wait = retry_after_seconds(item.response.headers.get("retry-after"))
            return _Failure(kind, detail, code, wait)
    return _Failure(*classify_mcp_error(error))


def classify_mcp_error(error: BaseException) -> tuple[str, str]:
    """Map an MCP or HTTP failure to (kind, safe detail). Never uses the message text."""
    import httpx
    from langchain_core.tools import ToolException

    chain = _walk(error)
    for item in chain:
        if isinstance(item, httpx.HTTPStatusError) and _posted(item):
            return classify_status(item.response.status_code)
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
        score=_seconds(score) if isinstance(score, int | float) else None,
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


def _json_candidates(message: ToolMessage) -> list[Any]:
    found: list[Any] = []
    artifact = message.artifact
    if isinstance(artifact, Mapping) and artifact.get("structured_content") is not None:
        found.append(artifact["structured_content"])
    content = message.content
    blocks = [content] if isinstance(content, str) else list(content)
    for block in blocks:
        text = block if isinstance(block, str) else None
        if isinstance(block, Mapping) and block.get("type") == "text":
            text = str(block.get("text", ""))
        if text:
            try:
                found.append(json.loads(text))
            except ValueError:
                continue
    return found


def _payload_retry_after(value: Mapping[str, Any]) -> float | None:
    for source in (value, value.get("detail")):
        if isinstance(source, Mapping):
            for key, item in source.items():
                if str(key).lower().replace("-", "_") == "retry_after":
                    return retry_after_seconds(item)
    return None


def payload_error(message: ToolMessage) -> tuple[str, str] | None:
    """A JSON error object inside a successful tool result, as (kind, safe detail).

    Tavily returns, for example, `{"error": "...", "status": 401, ...}` for a bad
    key. Only the status is used; the server's message text is never kept.
    """
    failure = _payload_failure(message)
    return (failure.kind, failure.detail) if failure else None


def _payload_failure(message: ToolMessage) -> _Failure | None:
    for value in _json_candidates(message):
        if isinstance(value, Mapping) and "result" in value and isinstance(value["result"], str):
            try:
                value = json.loads(value["result"])
            except ValueError:
                continue
        if not isinstance(value, Mapping) or "error" not in value or value.get("results"):
            continue
        status = value.get("status", value.get("status_code"))
        if isinstance(status, str) and status.isascii() and status.isdigit() and len(status) == 3:
            status = int(status)
        if isinstance(status, int) and not isinstance(status, bool) and status in HTTP_STATUS_RANGE:
            status = status if status >= 400 else None
        else:
            status = None
        if status is not None:
            kind, detail = classify_status(status)
            return _Failure(kind, detail, status, _payload_retry_after(value))
        return _Failure("tool_error", "The Tavily tool reported an error for this request.")
    return None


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
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        quiet_http_loggers()
        self.settings = settings
        self._loader = tools_loader
        self._http_client_factory = http_client_factory
        self._clock = clock
        self._sleep = sleep
        self._tools: dict[str, BaseTool] | None = None
        self._state: TavilyState = (
            "not_configured" if settings.tavily_api_key is None else "not_checked"
        )
        self._detail = "TAVILY_API_KEY is not set." if settings.tavily_api_key is None else ""
        self._kind: str | None = "configuration" if settings.tavily_api_key is None else None
        self._retry_at = 0.0
        self._lock: asyncio.Lock | None = None
        self._consecutive_failures = 0
        self.discovery_count = 0
        self.call_count = 0
        # The outcome of the latest discovery attempt, for the `mcp_discovery` event.
        self.last_discovery: dict[str, Any] | None = None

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
        connection["httpx_client_factory"] = self._client
        return connection

    def _client(self, *args: Any, **kwargs: Any) -> Any:
        """The MCP client's httpx client, with the response hook that records statuses."""
        if self._http_client_factory is not None:
            client = self._http_client_factory(*args, **kwargs)
        else:
            from mcp.shared._httpx_utils import create_mcp_http_client

            client = create_mcp_http_client(*args, **kwargs)
        hooks = client.event_hooks
        hooks["request"] = [*hooks.get("request", []), _bound_close]
        hooks["response"] = [*hooks.get("response", []), _note_response]
        client.event_hooks = hooks
        return client

    def status(self) -> dict[str, Any]:
        """Current availability without any network call (for health and traces)."""
        retry_in = max(0.0, self._retry_at - self._clock()) if self._state == "unavailable" else 0
        return {
            "server": SERVER_NAME,
            "endpoint": self.public_endpoint,
            "transport": TRANSPORT,
            "state": self._state,
            "error_kind": self._kind,
            "detail": self._detail,
            "consecutive_failures": self._consecutive_failures,
            "retry_in_seconds": round(retry_in, 1),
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

    async def discover(self, *, background: bool = False) -> dict[str, BaseTool]:
        """Return the cached tools, discovering them on first use. Raises TavilyUnavailable.

        A `background` discovery (the app's warm-up) that fails leaves Tavily degraded
        but opens no retry window: on a new Cloud Run instance the warm-up can run out
        of time while CPU is throttled between requests, and the first request must
        then discover again at once (rubric audit G40, ADR 0044)."""
        if self.settings.tavily_api_key is None:
            raise TavilyUnavailable("configuration", "TAVILY_API_KEY is not set.")
        if self._state == "unavailable" and self._clock() < self._retry_at:
            raise TavilyUnavailable(self._kind or "unknown", self._detail)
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
            started = self._clock()
            seen: Seen = []
            token = _RESPONSES.set(seen)
            try:
                async with asyncio.timeout(self.settings.tavily_discovery_timeout_seconds):
                    tools = await self._load()
            except asyncio.CancelledError:
                raise
            except BaseException as error:  # noqa: BLE001 - every failure degrades
                if isinstance(error, KeyboardInterrupt | SystemExit):
                    raise
                lost = _lost_status(_error_failure(error), seen)
                kind, detail = lost.kind, lost.detail
                if background:
                    self._background_failed(kind, f"Tool discovery failed: {detail}")
                else:
                    self._mark_unavailable(kind, f"Tool discovery failed: {detail}")
                self._discovered(started, "failed", [], kind)
                raise TavilyUnavailable(kind, self._detail) from None
            finally:
                _RESPONSES.reset(token)
            by_name = {tool.name: tool for tool in tools}
            if SEARCH_TOOL not in by_name:
                if background:
                    self._background_failed(
                        "protocol_error", "The server lists no tavily_search tool."
                    )
                else:
                    self._mark_unavailable(
                        "protocol_error", "The server lists no tavily_search tool."
                    )
                self._discovered(started, "failed", sorted(by_name), "protocol_error")
                raise TavilyUnavailable("protocol_error", self._detail)
            self._tools = by_name
            self._discovered(started, "ok", sorted(by_name), None)
            # "degraded" here can only be a failed background discovery (tools are
            # dropped for nothing else while degraded).
            if self._state in ("not_checked", "unavailable", "degraded"):
                self._state, self._kind, self._detail = "available", None, ""
            return by_name

    def _discovered(self, started: float, outcome: str, tools: list[str], kind: str | None) -> None:
        self.last_discovery = {
            "outcome": outcome,
            "tools": tools,
            "error_kind": kind,
            "detail": self._detail if outcome == "failed" else "",
            "latency_ms": round((self._clock() - started) * 1000, 1),
        }

    def _background_failed(self, kind: str, detail: str) -> None:
        """Degraded, with no retry window: the next request discovers again at once."""
        self._tools = None
        self._state, self._kind = "degraded", kind
        self._detail = f"{detail} (background warm-up; the next request discovers again)"

    def _mark_unavailable(self, kind: str, detail: str, *, rediscover: bool = True) -> None:
        if rediscover:
            self._tools = None
        self._state, self._kind, self._detail = "unavailable", kind, detail
        self._retry_at = self._clock() + self.settings.tavily_retry_after_seconds

    def _record_failure(self, kind: str, detail: str) -> None:
        """Auth fails at once; transient failures degrade, then open the breaker."""
        if kind == "auth":
            self._consecutive_failures += 1
            self._mark_unavailable(kind, detail)
            return
        self._consecutive_failures += 1
        if (
            self._consecutive_failures >= TRANSIENT_FAILURE_THRESHOLD
            or self._state == "unavailable"
        ):
            self._mark_unavailable(
                kind,
                f"{detail} ({self._consecutive_failures} failed calls in a row; retrying later)",
                rediscover=kind in ("connection", "protocol_error"),
            )
        else:
            self._state, self._kind, self._detail = "degraded", kind, detail

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._state, self._kind, self._detail = "available", None, ""

    def _failed(
        self,
        tool: str,
        failure: _Failure,
        latency_ms: float,
        args: dict[str, Any],
        attempts: int,
        waited: float,
    ) -> McpCallOutcome:
        self._record_failure(failure.kind, failure.detail)
        return McpCallOutcome(
            tool=tool,
            status="timeout" if failure.kind == "timeout" else "error",
            latency_ms=latency_ms,
            error_kind=failure.kind,
            detail=failure.detail,
            arguments=args,
            attempts=attempts,
            waited_seconds=round(waited, 3),
        )

    async def _attempt(
        self, tool: BaseTool, tool_name: str, args: dict[str, Any], timeout: float
    ) -> tuple[_Failure | None, ToolMessage | None]:
        """Send one `tools/call`; return why it failed, or the tool message."""
        call = {"type": "tool_call", "name": tool_name, "args": args, "id": uuid4().hex}
        self.call_count += 1
        seen: Seen = []
        token = _RESPONSES.set(seen)
        try:
            async with asyncio.timeout(timeout):
                message = await tool.ainvoke(call)
        except asyncio.CancelledError:
            raise
        except BaseException as error:  # noqa: BLE001 - every failure degrades
            if isinstance(error, KeyboardInterrupt | SystemExit):
                raise
            return _lost_status(_error_failure(error), seen), None
        finally:
            _RESPONSES.reset(token)
        if not isinstance(message, ToolMessage):
            message = ToolMessage(content=str(message), tool_call_id=call["id"])
        if message.status == "error":
            detail = "The Tavily tool reported an error for this request."
            return _Failure("tool_error", detail), None
        try:
            embedded = _payload_failure(message)
        except Exception:  # noqa: BLE001 - an unreadable result is a tool error, never a crash
            return _Failure("tool_error", UNREADABLE_RESULT), None
        if embedded is not None:
            return embedded, None
        return None, message

    def _max_wait(self) -> float:
        """The longest wait before a retry: the setting, capped at run time so the retry
        still fits in the call timeout (ADR 0031; no settings validator)."""
        cap = self.settings.tavily_call_timeout_seconds - MIN_RETRY_SECONDS
        return max(0.0, min(self.settings.tavily_rate_limit_max_wait_seconds, cap))

    def _retry_wait(self, failure: _Failure, retries_left: int, budget_end: float) -> float | None:
        """Seconds to wait before retrying a 429, or None when there is no retry."""
        if failure.status != RATE_LIMIT_STATUS or retries_left <= 0:
            return None
        wait = RATE_LIMIT_BACKOFF_SECONDS if failure.retry_after is None else failure.retry_after
        if wait > self._max_wait():
            return None
        if self._clock() + wait + MIN_RETRY_SECONDS > budget_end:
            return None  # never wait past the call limit or the tool call's deadline
        return wait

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
                attempts=0,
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
                attempts=0,
            )
        args = _allowed_arguments(tool, arguments)
        # The whole call, a 429 retry included, ends by the call limit and, inside an
        # agent turn, a little before the tool call's deadline (ADR 0030).
        budget_end = started + self.settings.tavily_call_timeout_seconds
        deadline = TOOL_CALL_DEADLINE.get()
        if deadline is not None:
            left = deadline - time.monotonic() - DEADLINE_MARGIN_SECONDS
            budget_end = min(budget_end, self._clock() + left)
        retries_left = self.settings.tavily_rate_limit_retries
        attempts, waited = 0, 0.0
        timeout = self.settings.tavily_call_timeout_seconds
        while True:
            attempts += 1
            failure, message = await self._attempt(tool, tool_name, args, timeout)
            if failure is None:
                break
            wait = self._retry_wait(failure, retries_left, budget_end)
            if wait is None:
                return self._failed(tool_name, failure, elapsed(), args, attempts, waited)
            await self._sleep(wait)
            waited += wait
            retries_left -= 1
            if self._state == "unavailable" and self._clock() < self._retry_at:
                # The breaker opened, or an auth failure arrived, while this call waited:
                # no further request, and no second failure for this call (ADR 0031).
                return McpCallOutcome(
                    tool=tool_name,
                    status="unavailable",
                    latency_ms=elapsed(),
                    error_kind=self._kind,
                    detail=self._detail,
                    arguments=args,
                    attempts=attempts,
                    waited_seconds=round(waited, 3),
                )
            timeout = max(0.0, budget_end - self._clock())
        assert message is not None
        limit = MAX_EXTRACT_CHARS if tool_name == EXTRACT_TOOL else MAX_RESULT_CONTENT_CHARS
        try:
            results = parse_results(message, limit)
        except Exception:  # noqa: BLE001 - an unreadable result is a tool error, never a crash
            failure = _Failure("tool_error", UNREADABLE_RESULT)
            return self._failed(tool_name, failure, elapsed(), args, attempts, waited)
        self._record_success()
        return McpCallOutcome(
            tool=tool_name,
            status="ok",
            results=results,
            latency_ms=elapsed(),
            arguments=args,
            attempts=attempts,
            waited_seconds=round(waited, 3),
        )
