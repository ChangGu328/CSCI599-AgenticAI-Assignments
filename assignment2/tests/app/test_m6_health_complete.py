"""`/health` keeps its per-component report when the index cannot be read (ADR 0040
P13): an unreadable index directory, and a read-only root (the index and the
metadata database readable but not writable, and no usable temp dir; the Assignment 1
read-only deduction case). Over labeled doubles (the sample index and scripted
models); the file-system conditions are real.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_api_doubles import api_world, corpus_scenario
from test_graph_doubles import Scenario, fake_settings, make_world

from src.graph import dependency_status

COMPONENTS = ("providers", "vector_index", "metadata_db", "tavily_mcp")
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
pytestmark = pytest.mark.skipif(IS_ROOT, reason="root ignores file modes")


def settings_for(tmp_path: Path) -> object:
    return fake_settings(chroma_persist_dir=tmp_path / "index")


def test_an_unreadable_index_directory_keeps_every_component(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario(), settings=settings_for(tmp_path))  # type: ignore[arg-type]
    os.chmod(world.index_dir, 0)
    try:
        status = dependency_status(world.deps)
    finally:
        os.chmod(world.index_dir, 0o755)
    parts = status["components"]
    assert set(COMPONENTS) <= set(parts)
    assert parts["vector_index"]["status"] == "degraded"
    assert parts["vector_index"]["present"] is False
    assert parts["vector_index"].get("unreadable") == "EACCES"


def test_health_reports_every_component_with_an_unreadable_index(tmp_path: Path) -> None:
    api = api_world(
        tmp_path, corpus_scenario(), settings=fake_settings(chroma_persist_dir=tmp_path / "index")
    )
    os.chmod(api.world.index_dir, 0)
    try:
        with TestClient(api.app) as client:
            body = client.get("/health").json()
    finally:
        os.chmod(api.world.index_dir, 0o755)
    assert set(COMPONENTS) <= set(body["components"]), sorted(body["components"])
    assert "dependencies" not in body["components"]
    assert body["status"] == "degraded"


def _read_only(root: Path) -> None:
    for folder, dirs, files in os.walk(root):
        for name in files:
            os.chmod(os.path.join(folder, name), 0o444)
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o555)
    os.chmod(root, 0o555)


def _writable(root: Path) -> None:
    os.chmod(root, 0o755)
    for folder, dirs, files in os.walk(root):
        for name in dirs:
            os.chmod(os.path.join(folder, name), 0o755)
        for name in files:
            os.chmod(os.path.join(folder, name), 0o644)


@pytest.mark.asyncio
async def test_a_read_only_root_is_reported_with_its_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = make_world(tmp_path, Scenario())
    from test_rag_doubles import KeywordEmbeddings

    from src.rag.retriever import open_retriever

    world.deps.tools._retriever_factory = lambda: open_retriever(  # type: ignore[assignment]
        world.index_dir, KeywordEmbeddings(), lexical_db=world.db_path
    )
    _read_only(world.index_dir)
    os.chmod(world.db_path, 0o444)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "no-usable-tempdir"))
    try:
        with pytest.raises(Exception) as caught:
            await world.deps.tools.aretriever()
        status = dependency_status(world.deps)
    finally:
        _writable(world.index_dir)
        os.chmod(world.db_path, 0o644)
    assert type(caught.value).__name__ == "IndexUnavailable"
    parts = status["components"]
    assert set(COMPONENTS) <= set(parts)
    index = parts["vector_index"]
    assert index["status"] == "degraded" and index["opened"] == "failed"
    assert "read-only" in index["detail"] and "ENOENT" in index["detail"], index
    assert parts["metadata_db"]["status"] == "ok"
