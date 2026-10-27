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
