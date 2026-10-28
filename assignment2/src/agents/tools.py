"""The agents' tools: argument schemas, descriptions, and implementations.

Each tool is bound to exactly the agents listed in `src.agents.specs`. A tool
call fetches its data (calls may run concurrently), then the agent loop registers
the returned sources in call order, so `[S#]` and `[W#]` markers are deterministic.

| Tool | Data | Agents |
| --- | --- | --- |
| `search_corpus` | hybrid top-k retrieval over the PEP index (M2 retriever) | Research |
| `tavily_search` | Tavily Remote MCP web search (shared MCP tool) | Research, Summary |
| `tavily_extract` | Tavily Remote MCP page extraction | Research |
| `get_document` | every chunk of one PEP, in order | Summary |
| `list_documents` | PEP header facts, filtered | Summary |
| `describe_schema` | metadata database schema | Data |
| `run_sql` | one read-only SELECT over the metadata database (M2 SQL tool) | Data |

Tool failures never raise: the output carries a status, a safe message for the
model, and (for infrastructure failures) an `agent_errors` entry.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import threading
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field, field_validator

from src.data.sql_tool import SqlToolError, arun_query, describe_schema
from src.mcp.tavily import EXTRACT_TOOL, SEARCH_TOOL, TavilyMCP, WebResult
from src.rag.documents import DocumentError, DocumentInfo, DocumentStore
from src.rag.retriever import RetrievalResult, RetrievedChunk, Retriever
from src.rag.store import IndexUnavailable
from src.telemetry.trace import TraceType

ToolStatus = Literal["ok", "empty", "error", "unavailable"]
# Input-size bound for the rows or lines of one tool result shown back to the model
# (not an output cap). It stays below the agent's tool-log entry limit, so the counts
# and notices placed before the rows are always seen (review finding R3).
MAX_TOOL_TEXT_CHARS: Final = 4_500
# list_documents rows carry each PEP's Python version too, so they get a little more
# room (49 typing PEPs fit, as before the version was added; review finding F2). With
# the header and the call's arguments it still fits the 6,000-character log entry.
LIST_DOCUMENTS_TEXT_CHARS: Final = 5_200
# A corpus-search failure is reported until this many searches in a row succeed.
RECENT_SEARCHES: Final = 10


class ToolDeps:
    """What the tools read. Every dependency is opened lazily, never at startup."""

    def __init__(
        self,
        *,
        retriever: Callable[[], Retriever],
        documents: DocumentStore,
        db_path: Path,
        tavily: TavilyMCP,
    ) -> None:
        self._retriever_factory = retriever
        self._retriever: Retriever | None = None
        self._retriever_lock = threading.Lock()
        self.retriever_state = "not_opened"
        self.retriever_detail = ""
        # Outcomes of the latest corpus searches (True = ok), so /health shows a
        # query-time index failure until RECENT_SEARCHES searches in a row succeed,
        # not only until the next lucky one (ADR 0039; final-review R9, ADR 0040).
        self.recent_searches: deque[bool] = deque(maxlen=RECENT_SEARCHES)
        self._last_failure: str | None = None
        self.documents = documents
        self.db_path = db_path
        self.tavily = tavily
        self._schema: str | None = None

    @property
    def last_query_error(self) -> str | None:
        """The exception class of the latest failed search while a recent one failed."""
        return self._last_failure if False in self.recent_searches else None

    @property
    def recent_search_failures(self) -> int:
        return sum(not ok for ok in self.recent_searches)

    def note_search(self, error: BaseException | None) -> None:
        self.recent_searches.append(error is None)
        if error is not None:
            self._last_failure = type(error).__name__

    def retriever(self) -> Retriever:
        """Open the index on first use (thread-safe); a failure is raised to the tool
        and kept for health, and the next use tries again."""
        if self._retriever is not None:
            return self._retriever
        with self._retriever_lock:
            if self._retriever is None:
                try:
                    self._retriever = self._retriever_factory()
                except Exception as error:
                    self.retriever_state = "failed"
                    # IndexUnavailable carries safe text of our own (why the index or its
                    # read-only copy cannot be opened); others keep only the type, as
                    # the shared index handle does (ADR 0040 P13).
                    safe = str(error) if isinstance(error, IndexUnavailable) else ""
                    name = type(error).__name__
                    self.retriever_detail = f"{name}: {safe}" if safe else name
                    raise
                self.retriever_state, self.retriever_detail = "ok", ""
            return self._retriever

    @property
    def query_embedding_tokens(self) -> int:
        """Billed query-embedding tokens so far (0 before the index is opened)."""
        embedder = getattr(self._retriever, "embedder", None)
        return int(getattr(embedder, "prompt_tokens", 0) or 0)

    async def aretriever(self) -> Retriever:
        """Open the index off the event loop; opening Chroma takes about half a second."""
        if self._retriever is not None:
            return self._retriever
        return await asyncio.to_thread(self.retriever)

    async def schema(self) -> str:
        if self._schema is None:
            self._schema = await asyncio.to_thread(describe_schema, self.db_path)
        return self._schema


@dataclass
class ToolOutput:
    """A fetched tool result, before its sources get turn markers."""

    tool: str
    status: ToolStatus
    summary: str
    trace_type: TraceType = "tool_call"
    trace: dict[str, Any] = field(default_factory=dict)
    chunks: list[tuple[RetrievedChunk, dict[str, Any]]] = field(default_factory=list)
    web: list[WebResult] = field(default_factory=list)
    error: dict[str, Any] | None = None
    notices: list[str] = field(default_factory=list)
    sql_error: bool = False
    document_text: str = ""
    # Trace events to emit before the main one (for example an MCP discovery).
    extra_events: list[tuple[TraceType, dict[str, Any]]] = field(default_factory=list)


ToolRunner = Callable[[Any, "ToolDeps", str], Awaitable[ToolOutput]]

REPLACEMENT_CHARACTER: Final = "\ufffd"


def _encodable_text(text: str) -> str:
    """`text` with every lone UTF-16 surrogate replaced by U+FFFD."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "".join(REPLACEMENT_CHARACTER if 0xD800 <= ord(c) <= 0xDFFF else c for c in text)
    return text


def _encodable(value: Any) -> Any:
    if isinstance(value, str):
        return _encodable_text(value)
    if isinstance(value, dict):
        return {_encodable(k): _encodable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(_encodable(item) for item in value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        changes = {
            f.name: _encodable(getattr(value, f.name))
            for f in dataclasses.fields(value)
            if isinstance(getattr(value, f.name), str | dict | list | tuple)
        }
        return dataclasses.replace(value, **changes)
    return value


def encodable_output(output: ToolOutput) -> ToolOutput:
    """A copy of `output` in which every text a model may read can be encoded.

    Tool output is untrusted text from the web, the database, or MCP; a lone
    surrogate in it (for example a JSON escape such as \\udc80) would make the provider
    SDK fail to encode the next request, and that failure would count against the
    provider's circuit for every user (ADR 0039; ADR 0040 P10). Such characters
    become U+FFFD."""
    result: ToolOutput = _encodable(output)
    return result


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    args_model: type[BaseModel]
    run: ToolRunner

    def as_langchain_tool(self) -> BaseTool:
        """The schema the model sees. The agent loop executes calls itself."""

        async def not_called_directly(**_: Any) -> str:
            raise RuntimeError("Agent tools are executed by the agent loop.")

        return StructuredTool.from_function(
            coroutine=not_called_directly,
            name=self.name,
            description=self.description,
            args_schema=self.args_model,
        )


def _fit_lines(lines: list[str], limit: int = MAX_TOOL_TEXT_CHARS) -> list[str]:
    """The leading lines that fit into `limit` characters."""
    shown: list[str] = []
    used = 0
    for line in lines:
        used += len(line) + 1
        if used > limit:
            break
        shown.append(line)
    return shown


def _fit_rows(
    columns: list[str], rows: list[list[Any]], limit: int = MAX_TOOL_TEXT_CHARS
) -> list[list[Any]]:
    """The leading rows whose JSON fits into `limit` characters."""
    shown: list[list[Any]] = []
    used = len(json.dumps({"columns": columns, "rows": []}, default=str))
    for row in rows:
        used += len(json.dumps(row, default=str)) + 2
        if used > limit:
            break
        shown.append(row)
    return shown


def _error(kind: str, tool: str, detail: str, agent: str) -> dict[str, Any]:
    return {"agent": agent, "tool": tool, "error_kind": kind, "detail": detail}


# ------------------------------------------------------------------ search_corpus


class SearchCorpusArgs(BaseModel):
    query: str = Field(description="What to look for in the PEP texts, in plain words.")
    pep_numbers: list[int] | None = Field(
        default=None,
        description="Restrict the search to these PEP numbers (only when the user names them).",
    )

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        # A blank query is the model's mistake, not an index failure: it is rejected
        # here (not run, with a Notes line) and never marks the index degraded (R11).
        if not value.strip():
            raise ValueError("the query is empty; say what to look for")
        return value


def _excluded_notices(infos: dict[int, DocumentInfo]) -> list[str]:
    return [notice for info in infos.values() if (notice := info.excluded_notice())]


async def _header_facts(
    deps: ToolDeps, numbers: list[int], known: dict[int, DocumentInfo] | None = None
) -> list[str]:
    """The header facts of the given PEPs, in first-seen order. `known` holds facts
    already read; the rest are looked up, and none is shown when the metadata database
    cannot be read (the chunks are still returned)."""
    wanted = list(dict.fromkeys(numbers))
    infos = dict(known or {})
    missing = [number for number in wanted if number not in infos]
    if missing:
        try:
            infos.update(await asyncio.to_thread(deps.documents.info, missing))
        except DocumentError:
            pass
    return [infos[number].facts() for number in wanted if number in infos]


async def _search_corpus(args: SearchCorpusArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    pep_filter = sorted({n for n in (args.pep_numbers or []) if 0 <= n <= 9999})
    notices: list[str] = []
    infos: dict[int, DocumentInfo] | None = None
    if pep_filter:
        try:
            infos = await asyncio.to_thread(deps.documents.info, pep_filter)
        except DocumentError:
            infos = None  # the metadata lookup failed; existence is unknown
        if infos is not None:
            notices.extend(_excluded_notices(infos))
            missing = [n for n in pep_filter if n not in infos]
            notices.extend(f"PEP {n} does not exist at the pinned corpus commit." for n in missing)
    try:
        retriever = await deps.aretriever()
        result: RetrievalResult = await retriever.aretrieve(args.query, None, pep_filter)
    except Exception as error:  # noqa: BLE001 - retrieval failure degrades and reports
        deps.note_search(error)
        detail = f"Corpus search is unavailable ({type(error).__name__})."
        return ToolOutput(
            tool="search_corpus",
            status="error",
            summary=detail + " Use other tools or say the corpus could not be searched.",
            trace_type="rag_retrieval",
            trace={"status": "error", "query": args.query, "pep_filter": pep_filter},
            error=_error("retrieval_error", "search_corpus", detail, agent),
            notices=notices,
        )
    deps.note_search(None)
    if result.notice:
        notices.append(result.notice)
    chunks = [
        (
            chunk,
            {
                "cosine_similarity": round(chunk.similarity, 4),
                "vector_rank": chunk.vector_rank,
                "lexical_rank": chunk.lexical_rank,
                "fused_score": chunk.fused_score,
                "rank": chunk.rank,
            },
        )
        for chunk in result.chunks
    ]
    trace = {
        "status": "ok" if chunks else "empty",
        "query": result.query,
        "k": result.k,
        "pep_filter": list(result.pep_filter),
        "retrieval_mode": result.mode,
        "lexical_status": result.lexical_status,
        "notice": result.notice,
        "embedding_model": result.embedding_model,
        "fusion": result.fusion,
        "timings_ms": result.timings_ms,
    }
    summary = (
        f"search_corpus found {len(chunks)} chunk(s) with {result.mode} retrieval."
        if chunks
        else "search_corpus found no matching chunks."
    )
    # The PEPs the call named come first, so a license-excluded PEP, which has no
    # chunks, still shows the header facts its notice says are available (F1).
    facts = await _header_facts(
        deps, [*pep_filter, *(chunk.pep_number for chunk, _ in chunks)], known=infos
    )
    if facts:
        summary += " Header facts of these PEPs (metadata database): " + "; ".join(facts) + "."
    return ToolOutput(
        tool="search_corpus",
        status="ok" if chunks else "empty",
        summary=summary,
        trace_type="rag_retrieval",
        trace=trace,
        chunks=chunks,
        notices=notices,
    )


# ------------------------------------------------------------------ Tavily (shared MCP tool)


class TavilySearchArgs(BaseModel):
    query: str = Field(description="The web search query.")
    max_results: int | None = Field(
        default=None, ge=1, le=20, description="How many results to return (default 5)."
    )
    topic: Literal["general", "news", "finance"] | None = Field(
        default=None, description="Use 'news' for recent events."
    )
    time_range: Literal["day", "week", "month", "year"] | None = Field(
        default=None, description="Only results from this recent period."
    )
    start_date: str | None = Field(default=None, description="Earliest date, YYYY-MM-DD.")
    end_date: str | None = Field(default=None, description="Latest date, YYYY-MM-DD.")
    include_domains: list[str] | None = Field(default=None, description="Only these domains.")
    exclude_domains: list[str] | None = Field(default=None, description="Skip these domains.")
    search_depth: Literal["basic", "advanced"] | None = Field(
        default=None, description="'advanced' for harder queries."
    )
    country: str | None = Field(default=None, description="Boost results from this country.")


class TavilyExtractArgs(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=5, description="Pages to read in full.")
    extract_depth: Literal["basic", "advanced"] | None = Field(
        default=None, description="'advanced' for complex pages."
    )
    query: str | None = Field(
        default=None, description="Optional focus question to rank the page content."
    )


async def _tavily(tool: str, arguments: dict[str, Any], deps: ToolDeps, agent: str) -> ToolOutput:
    discoveries = deps.tavily.discovery_count
    outcome = await deps.tavily.call(tool, arguments)
    extra: list[tuple[TraceType, dict[str, Any]]] = []
    discovery = deps.tavily.last_discovery
    if deps.tavily.discovery_count > discoveries and discovery is not None:
        # The discovery attempt itself, not the client state after this call (ADR 0029).
        extra.append(
            (
                "mcp_discovery",
                {
                    "server": "tavily",
                    "endpoint": deps.tavily.public_endpoint,
                    "transport": "streamable_http",
                    "status": discovery["outcome"],
                    "tools": discovery["tools"],
                    "error_kind": discovery["error_kind"],
                    "detail": discovery["detail"],
                    "latency_ms": discovery["latency_ms"],
                },
            )
        )
    trace = {
        "server": "tavily",
        "endpoint": deps.tavily.public_endpoint,
        "transport": "streamable_http",
        "tool": tool,
        "arguments": outcome.arguments,
        "status": outcome.status,
        "latency_ms": outcome.latency_ms,
        "result_count": len(outcome.results),
        "error_kind": outcome.error_kind,
        "detail": outcome.detail,
        "attempts": outcome.attempts,
        "waited_seconds": outcome.waited_seconds,
    }
    if outcome.status != "ok":
        detail = outcome.detail or "Live web search failed."
        return ToolOutput(
            tool=tool,
            status="unavailable" if outcome.status == "unavailable" else "error",
            summary=f"{tool} failed: {detail} Answer from other sources and say web search failed.",
            trace_type="mcp_tool_call",
            trace=trace,
            error=_error("mcp_error", tool, detail, agent),
            notices=[f"Live web search failed: {detail}"],
            extra_events=extra,
        )
    results = [r for r in outcome.results if r.url or r.content]
    return ToolOutput(
        tool=tool,
        status="ok" if results else "empty",
        summary=f"{tool} returned {len(results)} web result(s).",
        trace_type="mcp_tool_call",
        trace=trace,
        web=results,
        extra_events=extra,
    )


async def _tavily_search(args: TavilySearchArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    return await _tavily(SEARCH_TOOL, args.model_dump(exclude_none=True), deps, agent)


async def _tavily_extract(args: TavilyExtractArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    return await _tavily(EXTRACT_TOOL, args.model_dump(exclude_none=True), deps, agent)


# ------------------------------------------------------------------ documents


class GetDocumentArgs(BaseModel):
    pep_number: int = Field(ge=0, le=9999, description="The PEP to read in full.")


class ListDocumentsArgs(BaseModel):
    status: str | None = Field(
        default=None,
        description="Draft, Active, Accepted, Provisional, Final, Deferred, "
        "Rejected, Withdrawn, Superseded, or April Fool!",
    )
    pep_type: str | None = Field(
        default=None, description="Standards Track, Informational, or Process."
    )
    topic: str | None = Field(default=None, description="Governance, Packaging, Release, Typing.")
    title_contains: str | None = Field(default=None, description="Text in the title.")
    author_contains: str | None = Field(default=None, description="Text in an author name.")
    created_year_from: int | None = Field(default=None, description="Created in or after.")
    created_year_to: int | None = Field(default=None, description="Created in or before.")
    limit: int | None = Field(default=None, ge=1, le=100, description="Rows to list (25).")


async def _get_document(args: GetDocumentArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    try:
        document = await asyncio.to_thread(deps.documents.get_document, args.pep_number)
    except DocumentError as error:
        detail = str(error)
        return ToolOutput(
            tool="get_document",
            status="error",
            summary=f"get_document failed: {detail}",
            trace={"status": "error", "pep_number": args.pep_number, "detail": detail},
            error=_error("retrieval_error", "get_document", detail, agent)
            if error.infrastructure
            else None,
        )
    info = document.info
    notice = info.excluded_notice()
    if notice:
        facts = json.dumps(info.as_dict())
        return ToolOutput(
            tool="get_document",
            status="empty",
            summary=f"{notice} Header facts: {facts}",
            trace={"status": "metadata_only", "pep_number": info.number, "license": info.license},
            notices=[notice],
        )
    return ToolOutput(
        tool="get_document",
        status="ok",
        summary=(
            f"get_document read {info.facts()} as {len(document.chunks)} chunk(s) in "
            "document order. These header facts come from the metadata database."
        ),
        trace={
            "status": "ok",
            "pep_number": info.number,
            "chunk_count": len(document.chunks),
            "characters": len(document.text),
        },
        chunks=[(chunk, {"document_position": chunk.rank}) for chunk in document.chunks],
        document_text=document.text,
    )


async def _list_documents(args: ListDocumentsArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    filters = args.model_dump(exclude_none=True)
    limit = filters.pop("limit", 25)
    try:
        rows, total = await asyncio.to_thread(deps.documents.list_documents, limit=limit, **filters)
    except DocumentError as error:
        detail = str(error)
        return ToolOutput(
            tool="list_documents",
            status="error",
            summary=f"list_documents failed: {detail}",
            trace={"status": "error", "filters": filters, "detail": detail},
            error=_error("retrieval_error", "list_documents", detail, agent),
        )
    lines = [
        f"PEP {r.number}: {r.title} | {r.status} | {r.type} | created {r.created}"
        + (f" | Python {', '.join(r.python_versions)}" if r.python_versions else "")
        + ("" if r.in_text_corpus else " | text not in the local licensed corpus")
        for r in rows
    ]
    shown = _fit_lines(lines, LIST_DOCUMENTS_TEXT_CHARS)
    header = f"list_documents matched {total} PEP(s); {len(shown)} of them are listed here."
    if len(shown) < total:
        header += " Narrow the filters or use a smaller limit to see the others."
    return ToolOutput(
        tool="list_documents",
        status="ok" if rows else "empty",
        summary=header + "\n" + "\n".join(shown),
        trace={"status": "ok", "filters": filters, "total": total, "listed": len(shown)},
    )


# ------------------------------------------------------------------ SQL


class DescribeSchemaArgs(BaseModel):
    table: str | None = Field(
        default=None, description="Show only this table; leave empty for every table."
    )


class RunSqlArgs(BaseModel):
    sql: str = Field(description="Exactly one read-only SQLite SELECT statement.")


async def _describe_schema(args: DescribeSchemaArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    try:
        schema = await deps.schema()
    except SqlToolError as error:
        detail = str(error)
        return ToolOutput(
            tool="describe_schema",
            status="error",
            summary=f"describe_schema failed: {detail}",
            trace={"status": "error", "detail": detail},
            error=_error("data_error", "describe_schema", detail, agent),
        )
    if args.table:
        wanted = args.table.strip().lower()
        lines = [
            line
            for line in schema.splitlines()
            if wanted in line.lower() or not line.startswith(("CREATE", "- "))
        ]
        schema = "\n".join(lines)
    return ToolOutput(
        tool="describe_schema",
        status="ok",
        summary=schema,
        trace={"status": "ok", "table": args.table, "characters": len(schema)},
    )


async def _run_sql(args: RunSqlArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    try:
        result = await arun_query(deps.db_path, args.sql)
    except SqlToolError as error:
        detail = str(error)
        unavailable = "not available" in detail or "could not be opened" in detail
        return ToolOutput(
            tool="run_sql",
            status="error",
            summary=f"run_sql rejected or failed the query: {detail}",
            trace={"status": "error", "sql": args.sql, "detail": detail},
            error=_error("data_error", "run_sql", detail, agent) if unavailable else None,
            sql_error=not unavailable,
        )
    rows = _fit_rows(result.columns, result.rows)
    header = f"run_sql returned {result.row_count} row(s) in {result.elapsed_ms} ms"
    if result.truncated:
        header += f" (the cap; more rows matched). Notice: {result.notice}"
    header += f". {len(rows)} of {result.row_count} returned row(s) are shown"
    if len(rows) < result.row_count:
        header += "; use COUNT(*), GROUP BY, or a narrower query for complete figures"
    table = json.dumps({"columns": result.columns, "rows": rows}, default=str)
    return ToolOutput(
        tool="run_sql",
        status="ok",
        summary=f"{header}:\n{table}",
        trace={
            "status": "ok",
            "sql": args.sql,
            "row_count": result.row_count,
            "truncated": result.truncated,
            "notice": result.notice,
            "query_ms": result.elapsed_ms,
            "limits": result.limits,
        },
        notices=[result.notice] if result.notice else [],
    )


# ------------------------------------------------------------------ registry of tools

TOOLS: Final[dict[str, AgentTool]] = {
    tool.name: tool
    for tool in (
        AgentTool(
            "search_corpus",
            "Hybrid top-k retrieval (vector similarity plus BM25) over the licensed text of "
            "Python Enhancement Proposals. Returns cited chunks.",
            SearchCorpusArgs,
            _search_corpus,
        ),
        AgentTool(
            SEARCH_TOOL,
            "Live web search through Tavily Remote MCP, for current events, releases, and "
            "anything the PEP corpus does not cover.",
            TavilySearchArgs,
            _tavily_search,
        ),
        AgentTool(
            EXTRACT_TOOL,
            "Read up to five web pages in full through Tavily Remote MCP, when search "
            "snippets are not enough.",
            TavilyExtractArgs,
            _tavily_extract,
        ),
        AgentTool(
            "get_document",
            "Read one whole PEP, every chunk in document order, for summarizing.",
            GetDocumentArgs,
            _get_document,
        ),
        AgentTool(
            "list_documents",
            "List PEPs by status, type, topic, title text, author, or creation year.",
            ListDocumentsArgs,
            _list_documents,
        ),
        AgentTool(
            "describe_schema",
            "Show the tables and columns of the PEP metadata database.",
            DescribeSchemaArgs,
            _describe_schema,
        ),
        AgentTool(
            "run_sql",
            "Run one read-only SQLite SELECT over the PEP metadata database. Results are "
            "capped at 200 rows and 3 seconds, with a notice when cut.",
            RunSqlArgs,
            _run_sql,
        ),
    )
}
