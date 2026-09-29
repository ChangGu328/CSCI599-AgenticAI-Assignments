"""Public catalog validation and genuine MCP protocol tests; no provider calls."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from jsonschema import ValidationError as SchemaError
from jsonschema import validate

from mcp_servers.catalog import Catalog, CatalogError, build_catalog, open_readonly
from mcp_servers.course_resources import create_server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def catalog_root(tmp_path: Path) -> Path:
    shutil.copytree(ROOT / "data", tmp_path / "data")
    return tmp_path


def test_deterministic_idempotent_builder_and_sources(catalog_root: Path, tmp_path: Path) -> None:
    output = build_catalog(catalog_root)
    first = output.read_bytes()
    modified = output.stat().st_mtime_ns
    assert output.stat().st_mode & 0o777 == 0o400
    assert build_catalog(catalog_root) == output
    assert output.read_bytes() == first
    assert output.stat().st_mtime_ns == modified
    copy = tmp_path / "independent"
    shutil.copytree(catalog_root / "data", copy / "data")
    assert build_catalog(copy).read_bytes() == first
    assert not list(output.parent.glob(".building-*"))


def test_readonly_queries_and_literal_injection(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    before = hashlib.sha256(output.read_bytes()).hexdigest()
    catalog = Catalog(catalog_root)
    results = catalog.search("memory")
    assert results["count"] == 1
    assert results["resources"][0].id == "session-memory"
    assert catalog.search("' OR 1=1; DROP TABLE resources; --")["count"] == 0
    assert catalog.search("%")["count"] == 0
    assert catalog.search("_")["count"] == 0
    assert catalog.search("database", 1)["count"] == 1
    assert catalog.get("unknown-resource") == {"resource": None}
    resource = catalog.get("session-memory")["resource"]
    assert resource is not None
    assert resource.note_path == "session-memory.md"
    assert str(catalog_root) not in resource.model_dump_json()
    with closing(open_readonly(output)) as connection:
        assert connection.execute("PRAGMA query_only").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("DELETE FROM resources")
    assert hashlib.sha256(output.read_bytes()).hexdigest() == before


@pytest.mark.parametrize(
    ("query", "limit"),
    [
        ("", 5),
        (" " * 201 + "x", 5),
        (" " * 4, 5),
        ("a" * 201, 5),
        ("x\x00y", 5),
        ("memory", 0),
        ("memory", 11),
        ("memory", True),
        ("memory", "5"),
    ],
)
def test_search_bounds(catalog_root: Path, query: str, limit: int) -> None:
    build_catalog(catalog_root)
    with pytest.raises(CatalogError):
        Catalog(catalog_root).search(query, limit)


@pytest.mark.parametrize("identifier", ["../secrets", "x' OR 1=1", "a" * 65, "x\n", ""])
def test_lookup_bounds(catalog_root: Path, identifier: str) -> None:
    build_catalog(catalog_root)
    with pytest.raises(CatalogError):
        Catalog(catalog_root).get(identifier)


def test_existing_unknown_database_is_not_overwritten(catalog_root: Path) -> None:
    output = catalog_root / ".artifacts/catalog/resources.sqlite"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"unknown file contents")
    with pytest.raises(CatalogError, match="invalid or stale"):
        build_catalog(catalog_root)
    assert output.read_bytes() == b"unknown file contents"


def test_changed_source_refuses_stale_database(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    before = output.read_bytes()
    note = catalog_root / "data/notes/session-memory.md"
    note.write_text(note.read_text() + "\nAdditional original note.\n", encoding="ascii")
    with pytest.raises(CatalogError, match="invalid or stale"):
        build_catalog(catalog_root)
    assert output.read_bytes() == before


@pytest.mark.parametrize(
    "target", ["data/resources.json", "data/notes/session-memory.md", ".artifacts"]
)
def test_symlink_sources_or_output_are_rejected(
    catalog_root: Path, target: str, tmp_path: Path
) -> None:
    victim = catalog_root / target
    outside = tmp_path / "outside"
    if victim.is_file():
        outside.write_bytes(victim.read_bytes())
        victim.unlink()
        victim.symlink_to(outside)
    else:
        outside.mkdir()
        victim.symlink_to(outside, target_is_directory=True)
    with pytest.raises(CatalogError, match="symbolic"):
        build_catalog(catalog_root)


def test_database_symlink_rejected(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    outside = catalog_root / "outside.sqlite"
    output.rename(outside)
    output.symlink_to(outside)
    with pytest.raises(CatalogError, match="symbolic"):
        Catalog(catalog_root)


def test_source_hardlink_and_nonregular_file_rejected(catalog_root: Path) -> None:
    source = catalog_root / "data/resources.json"
    os.link(source, catalog_root / "hardlink.json")
    with pytest.raises(CatalogError, match="type or size"):
        build_catalog(catalog_root)
    source.unlink()
    os.mkfifo(source)
    with pytest.raises(CatalogError, match="type or size"):
        build_catalog(catalog_root)


@pytest.mark.parametrize("case", ["path", "url", "duplicate", "control", "version"])
def test_untrusted_source_schema_rejected(catalog_root: Path, case: str) -> None:
    source = catalog_root / "data/resources.json"
    payload = json.loads(source.read_text())
    if case == "path":
        payload["resources"][0]["note_path"] = "../../.env"
    elif case == "url":
        payload["resources"][0]["source_url"] = "https://token@docs.python.org/3/"
    elif case == "duplicate":
        payload["resources"].append(payload["resources"][0])
    elif case == "control":
        payload["resources"][0]["summary"] = "private\nheader"
    else:
        payload["schema_version"] = 2
    source.write_text(json.dumps(payload), encoding="ascii")
    with pytest.raises(CatalogError, match="public data schema"):
        build_catalog(catalog_root)


def test_changed_database_rejected_after_startup(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    catalog = Catalog(catalog_root)
    output.chmod(0o600)
    with closing(sqlite3.connect(output)) as connection:
        connection.execute("UPDATE resources SET summary = 'unexpected replacement'")
        connection.commit()
    with pytest.raises(CatalogError, match="changed after startup"):
        catalog.get("session-memory")
    with pytest.raises(CatalogError, match="invalid or stale"):
        build_catalog(catalog_root)


@pytest.mark.asyncio
async def test_real_inprocess_mcp_discovery_calls_and_schema(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    before = output.read_bytes()
    async with Client(create_server(catalog_root)) as client:
        discovered = {tool.name: tool for tool in await client.list_tools()}
        assert set(discovered) == {"search_resources", "get_resource"}
        search = discovered["search_resources"]
        assert search.annotations.read_only_hint is True
        validate({"query": "memory", "limit": 5}, search.input_schema)
        with pytest.raises(SchemaError):
            validate({"query": "memory", "limit": 11}, search.input_schema)
        response = await client.call_tool("search_resources", {"query": "memory"})
        assert response.structured_content["count"] == 1
        assert response.structured_content["resources"][0]["id"] == "session-memory"
        response = await client.call_tool("get_resource", {"resource_id": "session-memory"})
        assert response.structured_content["resource"]["note_path"] == "session-memory.md"
        response = await client.call_tool("get_resource", {"resource_id": "missing"})
        assert response.structured_content == {"resource": None}
        bad = await client.call_tool("search_resources", {"query": "  "}, raise_on_error=False)
        assert bad.is_error is True
        assert str(catalog_root) not in str(bad.content)
        wrong_type = await client.call_tool(
            "search_resources", {"query": "memory", "limit": "5"}, raise_on_error=False
        )
        assert wrong_type.is_error is True
    assert output.read_bytes() == before


@pytest.mark.asyncio
async def test_real_separate_stdio_server(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    before = output.read_bytes()
    shutil.copytree(
        ROOT / "mcp_servers",
        catalog_root / "mcp_servers",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    with open(os.devnull, "w", encoding="ascii") as server_log:
        transport = StdioTransport(
            command=sys.executable,
            args=["-m", "mcp_servers.course_resources"],
            cwd=str(catalog_root),
            env={"HOME": str(catalog_root)},
            keep_alive=False,
            log_file=server_log,
        )
        async with asyncio.timeout(20), Client(transport, timeout=10) as client:
            names = {tool.name for tool in await client.list_tools()}
            assert names == {"search_resources", "get_resource"}
            result = await client.call_tool("search_resources", {"query": "memory"})
            assert result.structured_content["resources"][0]["id"] == "session-memory"
            lookup = await client.call_tool("get_resource", {"resource_id": "session-memory"})
            assert lookup.structured_content["resource"]["topic"] == "memory"
    assert output.read_bytes() == before


def test_unknown_schema_object_is_rejected(catalog_root: Path) -> None:
    output = build_catalog(catalog_root)
    output.chmod(0o600)
    with closing(sqlite3.connect(output)) as connection:
        # The underscore in SQLite's reserved prefix must be matched literally.
        connection.execute("CREATE TABLE sqlitexunexpected (value TEXT)")
        connection.commit()
    with pytest.raises(CatalogError, match="invalid or stale"):
        build_catalog(catalog_root)
