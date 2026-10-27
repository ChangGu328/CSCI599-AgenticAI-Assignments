"""T-MCP-03 (offline part): Tavily is reached as a remote MCP server over Streamable
HTTP, with the key only in the `tavilyApiKey` query parameter, no local process, and
no OAuth (MCP-06). The live part (`tools/list` plus one call) is a separate run."""

from __future__ import annotations

import ast
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr
from test_graph_doubles import SENTINEL, FakeTavilyServer, fake_settings

from src.config import DEFAULT_TAVILY_MCP_URL, Settings
from src.mcp import SERVER_NAME, TRANSPORT, TavilyMCP

ROOT = Path(__file__).resolve().parents[2]


def production_settings() -> Settings:
    return Settings.model_construct(tavily_api_key=SecretStr(SENTINEL))


def test_connection_is_remote_streamable_http_with_key_in_query() -> None:
    client = TavilyMCP(production_settings())
    connection = client.connection()
    assert connection["transport"] == TRANSPORT == "streamable_http"
    url = urlsplit(connection["url"])
    assert (url.scheme, url.hostname, url.path) == ("https", "mcp.tavily.com", "/mcp/")
    assert parse_qs(url.query) == {"tavilyApiKey": [SENTINEL]}
    assert DEFAULT_TAVILY_MCP_URL == "https://mcp.tavily.com/mcp/"
    # No local process, no headers carrying the key, no OAuth provider.
    assert not {"command", "args", "env", "headers", "auth"} & set(connection)
    assert client.public_endpoint == "https://mcp.tavily.com/mcp/"
    assert SERVER_NAME == "tavily"


def test_status_never_contains_the_key() -> None:
    client = TavilyMCP(production_settings())
    assert SENTINEL not in str(client.status())
    assert client.status()["state"] == "not_checked"


def test_mcp_module_starts_no_local_server_process() -> None:
    source = (ROOT / "src/mcp/tavily.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "subprocess" not in imported and "stdio_client" not in imported
    assert not any(m and ("stdio" in m or "oauth" in m) for m in modules)


@pytest.mark.asyncio
async def test_key_reaches_the_server_only_as_the_query_parameter() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
        tools = await client.discover()
        outcome = await client.call("tavily_search", {"query": "x"})
    assert {"tavily_search", "tavily_extract"} <= set(tools)
    assert outcome.status == "ok"
    assert server.request_urls
    for url in server.request_urls:
        assert parse_qs(urlsplit(url).query) == {"tavilyApiKey": [SENTINEL]}


@pytest.mark.asyncio
async def test_discovery_is_lazy_and_cached() -> None:
    server = FakeTavilyServer()
    client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
    assert server.request_urls == [] and client.discovery_count == 0
    async with server.running():
        await client.call("tavily_search", {"query": "a"})
        await client.call("tavily_search", {"query": "b"})
    assert client.discovery_count == 1
    assert client.status()["state"] == "available"
    assert client.status()["tools"] == ["tavily_extract", "tavily_search"]


@pytest.mark.asyncio
async def test_unknown_arguments_are_dropped_against_the_discovered_schema() -> None:
    server = FakeTavilyServer()
    async with server.running():
        client = TavilyMCP(fake_settings(), http_client_factory=server.client_factory)
        outcome = await client.call(
            "tavily_search", {"query": "a", "country": "US", "max_results": None}
        )
    assert outcome.arguments == {"query": "a"}
    assert server.calls == [
        ("tavily_search", {"query": "a", "topic": "general", "time_range": None})
    ]
