"""REL-01 (M4 part): building the graph and reading health make no network call, and
every missing dependency shows as degraded instead of stopping startup."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest

from src.config import Settings
from src.graph import GraphDeps, build_graph, dependency_status


def test_build_with_nothing_configured_makes_no_network_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network access during startup")

    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    settings = Settings.model_construct(chroma_persist_dir=tmp_path / "missing-index")
    deps = GraphDeps.from_settings(settings, db_path=tmp_path / "missing.sqlite")
    graph = build_graph(deps)
    assert graph is not None
    status = dependency_status(deps)
    assert status["status"] == "degraded"
    components = status["components"]
    assert components["providers"]["status"] == "degraded"
    assert components["vector_index"] == {
        "status": "degraded",
        "present": False,
        "query_embeddings_configured": False,
        "opened": "not_opened",
        "detail": "",
        "last_query_error": None,
        # ADR 0040 (R9): recent-search counts (added keys, no assertion removed).
        "recent_search_failures": 0,
        "recent_searches": 0,
    }
    assert components["metadata_db"]["status"] == "degraded"
    assert components["tavily_mcp"]["state"] == "not_configured"
    assert set(components["providers"]["detail"]) == {"openai", "anthropic", "google"}


@pytest.mark.asyncio
async def test_a_turn_with_nothing_configured_still_answers(tmp_path: Path) -> None:
    from src.graph import run_turn

    settings = Settings.model_construct(chroma_persist_dir=tmp_path / "missing-index")
    deps = GraphDeps.from_settings(settings, db_path=tmp_path / "missing.sqlite")
    result = await run_turn(build_graph(deps), deps, "hello", "s")
    assert result.state["answer_status"] == "fallback"
    assert "Notes:" in result.answer
    assert result.of_type("turn_end")[0]["status"] == "completed"


def test_vector_index_is_unchecked_until_used_and_degraded_after_a_failed_open(
    tmp_path: Path,
) -> None:
    from pydantic import SecretStr

    from src.rag.store import INDEX_MARKER

    index = tmp_path / "index"
    index.mkdir()
    (index / INDEX_MARKER).write_bytes(b"")
    settings = Settings.model_construct(
        chroma_persist_dir=index, openai_api_key=SecretStr("placeholder")
    )

    def broken() -> Any:
        raise RuntimeError("cannot open")

    deps = GraphDeps.from_settings(settings, retriever=broken, db_path=tmp_path / "x.sqlite")
    assert dependency_status(deps)["components"]["vector_index"]["status"] == "unchecked"
    with pytest.raises(RuntimeError):
        deps.tools.retriever()
    component = dependency_status(deps)["components"]["vector_index"]
    assert component["status"] == "degraded" and component["opened"] == "failed"
    assert component["detail"] == "RuntimeError"
