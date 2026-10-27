"""Per-turn runtime context and the graph's dependencies.

`GraphDeps` holds the long-lived services (router executor, tool dependencies,
redactor). Building it reads settings only: no network call, no index opened, no
MCP discovery, so startup never depends on an external service (REL-01).

`TurnContext` is passed to every node through LangGraph's runtime context. It is
not checkpointed: it holds the turn's tracer and its deadline.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from src.agents.tools import ToolDeps
from src.config import Settings
from src.llm.executor import LLMExecutor
from src.mcp.tavily import TavilyMCP
from src.rag.documents import DocumentStore
from src.rag.parameters import METADATA_DB_PATH, resolve
from src.rag.retriever import Retriever
from src.telemetry.redaction import Redactor, quiet_http_loggers, secrets_from
from src.telemetry.trace import Tracer


class RetrievalUnavailable(RuntimeError):
    """The corpus index cannot be searched. The message is safe to show."""


def _default_retriever(settings: Settings, db_path: Path) -> Callable[[], Retriever]:
    def open_default() -> Retriever:
        from src.rag.embeddings import OpenAIEmbedder
        from src.rag.retriever import open_retriever

        if settings.openai_api_key is None:
            raise RetrievalUnavailable("OPENAI_API_KEY is needed to embed queries.")
        embedder = OpenAIEmbedder(settings.openai_api_key, settings.openai_embedding_model)
        return open_retriever(settings.resolved_chroma_dir(), embedder, lexical_db=db_path)

    return open_default


@dataclass
class GraphDeps:
    settings: Settings
    executor: LLMExecutor
    tools: ToolDeps
    redactor: Redactor

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        executor: LLMExecutor | None = None,
        retriever: Callable[[], Retriever] | None = None,
        tavily: TavilyMCP | None = None,
        db_path: Path | None = None,
        chroma_dir: Path | None = None,
    ) -> GraphDeps:
        quiet_http_loggers()
        database = db_path or resolve(METADATA_DB_PATH)
        index_dir = chroma_dir or settings.resolved_chroma_dir()

        def open_index() -> object:
            from src.rag.store import open_collection

            return open_collection(index_dir)

        tools = ToolDeps(
            retriever=retriever or _default_retriever(settings, database),
            documents=DocumentStore(open_index, database),
            db_path=database,
            tavily=tavily or TavilyMCP(settings),
        )
        return cls(
            settings=settings,
            executor=executor or LLMExecutor(settings),
            tools=tools,
            redactor=Redactor(secrets_from(settings)),
        )


@dataclass
class TurnContext:
    """Runtime context of one turn (not checkpointed)."""

    tracer: Tracer
    deadline: float
    clock: Callable[[], float] = field(default=time.monotonic)

    def remaining(self) -> float:
        return self.deadline - self.clock()
