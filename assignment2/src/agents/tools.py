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
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from src.data.sql_tool import SqlToolError, arun_query, describe_schema
from src.mcp.tavily import EXTRACT_TOOL, SEARCH_TOOL, TavilyMCP, WebResult
from src.rag.documents import DocumentError, DocumentInfo, DocumentStore
from src.rag.retriever import RetrievalResult, RetrievedChunk, Retriever
from src.telemetry.trace import TraceType

ToolStatus = Literal["ok", "empty", "error", "unavailable"]
# Input-size bound for one tool result shown back to the model (not an output cap).
MAX_TOOL_TEXT_CHARS: Final = 12_000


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
        self.documents = documents
        self.db_path = db_path
        self.tavily = tavily
        self._schema: str | None = None

    def retriever(self) -> Retriever:
        """Open the index on first use; a failure is raised to the calling tool."""
        if self._retriever is None:
            self._retriever = self._retriever_factory()
        return self._retriever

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


def _clip(text: str, limit: int = MAX_TOOL_TEXT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n[... {len(text) - limit} chars cut]"


def _error(kind: str, tool: str, detail: str, agent: str) -> dict[str, Any]:
    return {"agent": agent, "tool": tool, "error_kind": kind, "detail": detail}


# ------------------------------------------------------------------ search_corpus


class SearchCorpusArgs(BaseModel):
    query: str = Field(description="What to look for in the PEP texts, in plain words.")
    pep_numbers: list[int] | None = Field(
        default=None,
        description="Restrict the search to these PEP numbers (only when the user names them).",
    )


def _excluded_notices(infos: dict[int, DocumentInfo]) -> list[str]:
    return [notice for info in infos.values() if (notice := info.excluded_notice())]


async def _search_corpus(args: SearchCorpusArgs, deps: ToolDeps, agent: str) -> ToolOutput:
    pep_filter = sorted({n for n in (args.pep_numbers or []) if 0 <= n <= 9999})
    notices: list[str] = []
    if pep_filter:
        try:
            infos = await asyncio.to_thread(deps.documents.info, pep_filter)
        except DocumentError:
            infos = {}
        notices.extend(_excluded_notices(infos))
        missing = [n for n in pep_filter if infos and n not in infos]
        notices.extend(f"PEP {n} does not exist at the pinned corpus commit." for n in missing)
    try:
        retriever = deps.retriever()
        result: RetrievalResult = await retriever.aretrieve(args.query, None, pep_filter)
    except Exception as error:  # noqa: BLE001 - retrieval failure degrades and reports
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
    if deps.tavily.discovery_count > discoveries:
        status = deps.tavily.status()
        extra.append(
            (
                "mcp_discovery",
                {
                    "server": status["server"],
                    "endpoint": status["endpoint"],
                    "transport": status["transport"],
                    "status": status["state"],
                    "tools": status["tools"],
                    "error_kind": status["error_kind"],
                    "detail": status["detail"],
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
        unavailable = "unavailable" in detail
        return ToolOutput(
            tool="get_document",
            status="error",
            summary=f"get_document failed: {detail}",
            trace={"status": "error", "pep_number": args.pep_number, "detail": detail},
            error=_error("retrieval_error", "get_document", detail, agent) if unavailable else None,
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
            f"get_document read PEP {info.number} ({info.title}; status {info.status}, "
            f"type {info.type}, created {info.created}) as {len(document.chunks)} chunk(s) "
            "in document order."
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
        + ("" if r.in_text_corpus else " | text not in the licensed corpus")
        for r in rows
    ]
    more = (
        f" Showing the first {len(rows)}; narrow the filters to see others."
        if total > len(rows)
        else ""
    )
    return ToolOutput(
        tool="list_documents",
        status="ok" if rows else "empty",
        summary=f"list_documents matched {total} PEP(s).{more}\n" + "\n".join(lines),
        trace={"status": "ok", "filters": filters, "total": total, "listed": len(rows)},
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
    table = json.dumps({"columns": result.columns, "rows": result.rows}, default=str)
    notice = f"\nNotice: {result.notice}" if result.notice else ""
    return ToolOutput(
        tool="run_sql",
        status="ok",
        summary=f"run_sql returned {result.row_count} row(s) in {result.elapsed_ms} ms: "
        f"{_clip(table)}{notice}",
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
