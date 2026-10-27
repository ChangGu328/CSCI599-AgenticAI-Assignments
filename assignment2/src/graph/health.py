"""Per-dependency status without network calls (REL-01, MCP-07).

The API's `/health` (M5) returns this with HTTP 200 even when degraded. It reads
only local facts: configured credentials, the router's circuit state, whether the
index and metadata files exist, whether the index opened when it was last used,
and Tavily's last known availability. It never starts Tavily discovery, opens the
index, or calls a provider.

Component status values: `ok`; `unchecked` (configured, not used yet in this
process, so not known to work); `degraded` (missing, misconfigured, or failing).
The overall status is `degraded` if any component is degraded, otherwise `ok`.
"""

from __future__ import annotations

from typing import Any

from src.graph.context import GraphDeps
from src.rag.store import INDEX_MARKER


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
            "configured": health.configured,
            "circuit": health.circuit,
            "model": deps.executor.models[provider],
        }
        for provider, health in deps.executor.health().items()
    }
    usable = [p for p, v in providers.items() if v["configured"] and v["circuit"] != "open"]
    index_present = (settings.resolved_chroma_dir() / INDEX_MARKER).is_file()
    database_present = deps.tools.db_path.is_file()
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
        "providers": {"status": "ok" if len(usable) >= 2 else "degraded", "detail": providers},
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
    degraded = any(c["status"] == "degraded" for c in components.values())
    return {"status": "degraded" if degraded else "ok", "components": components}
