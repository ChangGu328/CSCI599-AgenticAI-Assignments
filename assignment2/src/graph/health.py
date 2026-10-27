"""Per-dependency status without network calls (REL-01, MCP-07).

The API's `/health` (M5) returns this with HTTP 200 even when degraded. It reads
only local facts: configured credentials, the router's circuit state, whether the
index and metadata files exist, and Tavily's last known availability. It never
starts Tavily discovery or opens a provider connection.
"""

from __future__ import annotations

from typing import Any

from src.graph.context import GraphDeps
from src.rag.store import INDEX_MARKER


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
    components: dict[str, dict[str, Any]] = {
        "providers": {"status": "ok" if len(usable) >= 2 else "degraded", "detail": providers},
        "vector_index": {
            "status": "ok" if index_present and embedding_ready else "degraded",
            "present": index_present,
            "query_embeddings_configured": embedding_ready,
        },
        "metadata_db": {"status": "ok" if database_present else "degraded"},
        "tavily_mcp": {
            "status": "degraded" if tavily["state"] in ("unavailable", "not_configured") else "ok",
            **tavily,
        },
    }
    overall = "ok" if all(c["status"] == "ok" for c in components.values()) else "degraded"
    return {"status": overall, "components": components}
