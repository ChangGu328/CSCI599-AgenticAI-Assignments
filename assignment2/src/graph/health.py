"""Per-dependency status without network calls (REL-01, MCP-07).

The API's `/health` (M5) returns this with HTTP 200 even when degraded. It reads
only local facts: configured credentials, the router's circuit state, whether the
index and metadata files exist, whether the index opened when it was last used,
and Tavily's last known availability. It never starts Tavily discovery, opens the
index, or calls a provider.

Component status values: `ok`; `unchecked` (configured, not used yet in this
process, so not known to work); `degraded` (missing, misconfigured, or failing).
The overall status is `degraded` if any component is degraded, otherwise `ok`.

`providers` is degraded while any provider has no key or a circuit that is not
closed (open, or half-open after opening), and `degraded_providers` names them: the
router then falls back to the others, which still answer (ADR 0040 P14). Each
provider's entry also has its own `status`.
"""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Any

from src.graph.context import GraphDeps
from src.rag.store import INDEX_MARKER


def _file_present(path: Path) -> tuple[bool, str | None]:
    """Whether `path` is a file, and why it could not be checked; never raises.

    An unreadable directory makes `Path.is_file()` raise on Python 3.13, which would
    cost `/health` its whole per-component report (ADR 0040 P13)."""
    try:
        return path.is_file(), None
    except OSError as error:
        return False, errno.errorcode.get(error.errno or 0, type(error).__name__)


def _tavily_status(state: str) -> str:
    if state == "available":
        return "ok"
    if state == "not_checked":
        return "unchecked"
    return "degraded"


def dependency_status(deps: GraphDeps) -> dict[str, Any]:
    settings = deps.settings
    providers = {
        provider: {
            "status": "ok" if health.configured and health.circuit == "closed" else "degraded",
            "configured": health.configured,
            "circuit": health.circuit,
            "model": deps.executor.models[provider],
        }
        for provider, health in deps.executor.health().items()
    }
    degraded_providers = sorted(p for p, v in providers.items() if v["status"] == "degraded")
    index_present, index_unreadable = _file_present(settings.resolved_chroma_dir() / INDEX_MARKER)
    database_present, database_unreadable = _file_present(deps.tools.db_path)
    tavily = deps.tools.tavily.status()
    embedding_ready = settings.openai_api_key is not None
    retriever_state = deps.tools.retriever_state
    query_error = getattr(deps.tools, "last_query_error", None)
    if not (index_present and embedding_ready) or retriever_state == "failed" or query_error:
        index_status = "degraded"
    elif retriever_state == "ok":
        index_status = "ok"
    else:
        index_status = "unchecked"
    components: dict[str, dict[str, Any]] = {
        "providers": {
            "status": "degraded" if degraded_providers else "ok",
            "degraded_providers": degraded_providers,
            "detail": providers,
        },
        "vector_index": {
            "status": index_status,
            "present": index_present,
            "query_embeddings_configured": embedding_ready,
            "opened": retriever_state,
            "detail": deps.tools.retriever_detail,
            "last_query_error": query_error,
            "recent_search_failures": getattr(deps.tools, "recent_search_failures", 0),
            "recent_searches": len(getattr(deps.tools, "recent_searches", ())),
        },
        "metadata_db": {"status": "ok" if database_present else "degraded"},
        "tavily_mcp": {"status": _tavily_status(tavily["state"]), **tavily},
    }
    if index_unreadable:
        components["vector_index"]["unreadable"] = index_unreadable
    if database_unreadable:
        components["metadata_db"]["unreadable"] = database_unreadable
    degraded = any(c["status"] == "degraded" for c in components.values())
    return {"status": "degraded" if degraded else "ok", "components": components}
