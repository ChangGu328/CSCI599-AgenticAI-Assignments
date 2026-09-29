"""Gateway boundary tests; labeled doubles complement genuine local MCP checks."""

from __future__ import annotations

import asyncio
import json
import shutil
import stat
import subprocess
from pathlib import Path

import httpx2
import psutil
import pytest
from langchain_core.tools import StructuredTool, ToolException
from langsmith.run_helpers import get_tracing_context
from pydantic import SecretStr

import app.mcp_gateway as module
from app.mcp_gateway import MCPGateway, _Binding, _object_schema, open_gateway

ROOT = Path(__file__).resolve().parents[1]


def double_gateway(tmp_path, *, name="resources_search_resources", behavior="success", raw=None):
    """This explicit adapter double never starts subprocesses or sends network traffic."""
    calls = []
    schema = _object_schema(
        {"query": {"type": "string", "minLength": 1, "maxLength": 200}}, ["query"]
    )
    raw_schema = raw or _object_schema(
        {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
        ["query", "limit"],
    )

    async def call(**arguments):
        calls.append(arguments)
        if behavior == "exception":
            raise RuntimeError("private-provider-diagnostic")
        if behavior == "error":
            raise ToolException("private-provider-diagnostic")
        if behavior == "timeout":
            await asyncio.sleep(1)
        if behavior == "cancel":
            raise asyncio.CancelledError
        if behavior == "image":
            return [{"type": "image_url", "image_url": {"url": "private-location"}}]
        if behavior == "oversized":
            return "x" * 65537
        if behavior == "invalid":
            return "not JSON private-provider-diagnostic"
        return '{"resources":[],"count":0}'

    tool = StructuredTool(
        name="search_resources",
        description="Explicit offline adapter double",
        args_schema=raw_schema,
        coroutine=call,
        handle_tool_error=True,
    )
    binding = _Binding("course_resources", tool, raw_schema, schema, "Offline double")
    return MCPGateway({name: binding}, [], tmp_path), calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"query": 1},
        {"query": " "},
        {"query": "x", "sql": "DROP TABLE resources"},
        {"query": "x" * 201},
    ],
)
async def test_bad_arguments_never_reach_adapter(tmp_path, arguments):
    gateway, calls = double_gateway(tmp_path)
    result = await gateway.invoke("resources_search_resources", arguments)
    assert result.error_code == "invalid_arguments" and not result.success
    assert calls == []


@pytest.mark.asyncio
async def test_raw_discovered_schema_is_also_enforced(tmp_path):
    gateway, calls = double_gateway(
        tmp_path, raw=_object_schema({"query": {"type": "string", "const": "allowed"}}, ["query"])
    )
    result = await gateway.invoke("resources_search_resources", {"query": "other"})
    assert result.error_code == "invalid_arguments"
    assert calls == []


@pytest.mark.asyncio
async def test_broken_discovered_local_schema_reference_is_sanitized(tmp_path):
    gateway, calls = double_gateway(tmp_path, raw={"$ref": "#/$defs/missing"})
    result = await gateway.invoke("resources_search_resources", {"query": "public"})
    assert result.error_code == "invalid_arguments" and calls == []


@pytest.mark.asyncio
async def test_unknown_tool_names_are_not_reflected_or_executed(tmp_path):
    gateway, calls = double_gateway(tmp_path)
    result = await gateway.invoke("private-user-content", {"private": "value"})
    assert result.error_code == "unknown_tool"
    assert result.name == result.server == "unknown"
    assert "private" not in repr(result)
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "behavior,code",
    [
        ("exception", "transport_error"),
        ("error", "server_tool_error"),
        ("timeout", "tool_timeout"),
        ("invalid", "invalid_tool_response"),
        ("image", "invalid_tool_response"),
        ("oversized", "tool_output_too_large"),
    ],
)
async def test_failures_are_classified_without_private_details(
    tmp_path, monkeypatch, behavior, code
):
    gateway, calls = double_gateway(tmp_path, behavior=behavior)
    monkeypatch.setattr(module, "TOOL_TIMEOUT_SECONDS", 0.02)
    result = await gateway.invoke("resources_search_resources", {"query": "public"})
    assert result.error_code == code and not result.success and len(calls) == 1
    assert "private" not in repr(result)


@pytest.mark.asyncio
async def test_cancellation_propagates_without_fabricated_success(tmp_path):
    gateway, _ = double_gateway(tmp_path, behavior="cancel")
    with pytest.raises(asyncio.CancelledError):
        await gateway.invoke("resources_search_resources", {"query": "public"})


@pytest.mark.asyncio
async def test_safe_model_tool_wrapper_still_uses_gateway_boundary(tmp_path):
    gateway, calls = double_gateway(tmp_path)
    result = await gateway.tools[0].ainvoke({"query": "public"})
    assert json.loads(result) == {"count": 0, "resources": []}
    assert calls == [{"query": "public", "limit": 5}]
    gateway._closed = True
    assert (
        await gateway.invoke("resources_search_resources", {"query": "public"})
    ).error_code == "transport_error"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_invocation_disables_ambient_tracing_inside_the_adapter(tmp_path, monkeypatch):
    gateway, _ = double_gateway(tmp_path)
    observed = []

    async def observe(**arguments):
        observed.append(get_tracing_context())
        return '{"resources":[],"count":0}'

    gateway._bindings["resources_search_resources"].tool.coroutine = observe
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    result = await gateway.invoke("resources_search_resources", {"query": "public"})
    assert result.success and observed[0]["enabled"] is False
    assert observed[0]["parent"] is None


def test_environment_contains_no_parent_secrets_or_proxies(tmp_path, monkeypatch):
    for name in ("OPENAI_API_KEY", "TAVILY_API_KEY", "HTTPS_PROXY", "PYTHONPATH", "NODE_OPTIONS"):
        monkeypatch.setenv(name, "private-parent-value")
    environment = module._child_environment(tmp_path, "/usr/local/bin/node")
    assert "private-parent-value" not in repr(environment)
    assert environment["HOME"] == str(tmp_path)
    assert environment["SHELL"] == "/bin/false"


def test_node_runtime_guard_rejects_mismatch_without_secret_output(tmp_path, monkeypatch):
    (tmp_path / ".node-version").write_text("24.21.0\n", encoding="ascii")
    calls = []

    def mismatch(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "v26.8.1\n", "private-debug-value")

    monkeypatch.setattr(subprocess, "run", mismatch)
    with pytest.raises(module.GatewayStartupError, match="exact Node version") as error:
        module._verify_node("/fixed/node", tmp_path)
    assert "private" not in str(error.value)
    assert calls[0][0] == ["/fixed/node", "--version"]
    assert calls[0][1]["env"] == {"PATH": module.os.defpath}
    assert calls[0][1]["timeout"] == 3


@pytest.mark.asyncio
async def test_http_factory_prevents_ambient_proxy_and_every_redirect(monkeypatch):
    seen = {}
    original = httpx2.AsyncClient

    def capture(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", capture)
    async with module._http_client(headers={"X-Public": "value"}, follow_redirects=True):
        pass
    assert seen["trust_env"] is False and seen["follow_redirects"] is False
    assert seen["max_redirects"] == 0 and seen["headers"] == {"X-Public": "value"}


def test_public_note_snapshot_is_read_only_and_rejects_links(tmp_path):
    root = tmp_path / "source"
    notes = root / "data/notes"
    notes.mkdir(parents=True)
    (notes / "public.md").write_text("Public course note.\n", encoding="ascii")
    snapshot = tmp_path / "snapshot"
    assert module._snapshot_notes(root, snapshot) == ["public.md"]
    try:
        assert stat.S_IMODE(snapshot.stat().st_mode) == 0o555
        assert stat.S_IMODE((snapshot / "public.md").stat().st_mode) == 0o444
        assert stat.S_IMODE((notes / "public.md").stat().st_mode) != 0o444
        (notes / "link.md").symlink_to(notes / "public.md")
        with pytest.raises(ValueError):
            module._snapshot_notes(root, tmp_path / "rejected")
    finally:
        snapshot.chmod(0o700)


@pytest.mark.parametrize(
    "schema",
    [
        {"$ref": "https://outside.invalid/schema"},
        {"properties": {"x": {"$dynamicRef": "file:///private"}}},
    ],
)
def test_remote_schema_references_cannot_trigger_secondary_fetches(schema):
    with pytest.raises(ValueError):
        module._check_schema_references(schema)


@pytest.mark.asyncio
async def test_bad_startup_modes_and_missing_remote_credential_fail_early(tmp_path):
    for mode, key in (("arbitrary", None), ("all", None), ("all", SecretStr("with whitespace"))):
        with pytest.raises(module.GatewayStartupError):
            async with open_gateway(tmp_path, mode=mode, tavily_key=key):
                pytest.fail("Invalid startup must not yield a gateway")


def tavily_gateway(tmp_path, payload):
    calls = []
    schema = _object_schema(
        {
            "query": {"type": "string", "maxLength": 400},
            "max_results": {"type": "integer", "minimum": 1, "maximum": 3},
        },
        ["query"],
    )
    raw = {"type": "object"}

    async def call(**arguments):
        calls.append(arguments)
        return json.dumps(payload), {"structured_content": payload}

    tool = StructuredTool(
        name="tavily-search",
        description="Offline remote double",
        args_schema=raw,
        coroutine=call,
        response_format="content_and_artifact",
    )
    return MCPGateway(
        {"tavily_search": _Binding("tavily", tool, raw, schema, "Offline remote double")},
        [],
        tmp_path,
        remote_secret="configured-private-token",
    ), calls


@pytest.mark.asyncio
async def test_tavily_sends_only_bounded_explicit_search_options(tmp_path):
    gateway, calls = tavily_gateway(
        tmp_path,
        {
            "results": [
                {
                    "title": "Public",
                    "url": "https://example.org/reference",
                    "content": "Public snippet",
                    "raw_content": "discard",
                }
            ],
            "answer": "discard",
        },
    )
    result = await gateway.invoke("tavily_search", {"query": "public query", "max_results": 1})
    assert result.success
    assert calls == [
        {
            "query": "public query",
            "max_results": 1,
            "search_depth": "basic",
            "include_images": False,
            "include_raw_content": False,
        }
    ]
    assert "discard" not in result.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query",
    ["configured-private-token", "sk-" + "x" * 20, "https://" + "user:password@example.org", "   "],
)
async def test_tavily_rejects_known_secret_patterns_without_network(tmp_path, query):
    gateway, calls = tavily_gateway(tmp_path, {"results": []})
    result = await gateway.invoke("tavily_search", {"query": query})
    assert result.error_code == "invalid_arguments" and calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"error": "private-message"},
        {"results": [{"title": "x", "url": "file:///private", "content": "x"}]},
        {"results": [{"title": "x", "url": "https://" + "user:pass@example.org", "content": "x"}]},
        {
            "results": [
                {"title": "x", "url": "https://example.org", "content": "configured-private-token"}
            ]
        },
    ],
)
async def test_tavily_rejects_malformed_unsafe_or_secret_results(tmp_path, payload):
    gateway, _ = tavily_gateway(tmp_path, payload)
    result = await gateway.invoke("tavily_search", {"query": "public"})
    assert result.error_code == "invalid_tool_response"
    assert "private" not in repr(result)


@pytest.mark.asyncio
async def test_genuine_local_discovery_calls_confinement_and_process_cleanup():
    """Use the real adapter and two local MCP subprocesses without provider calls."""
    if (
        shutil.which("node") is None
        or not (
            ROOT / "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js"
        ).is_file()
    ):
        pytest.skip("Run npm ci with the pinned Node runtime for the genuine local MCP test.")
    process = psutil.Process()
    before = {child.pid for child in process.children(recursive=True)}
    async with asyncio.timeout(55), open_gateway(ROOT, mode="local", tavily_key=None) as gateway:
        inventory = gateway.inventory()
        assert {item["server"] for item in inventory} == {"filesystem", "course_resources"}
        assert all(item["transport"] == "stdio" for item in inventory)
        assert all(item["discovered_count"] >= len(item["tools"]) for item in inventory)
        assert {tool.name for tool in gateway.tools} == {
            "filesystem_read_text_file",
            "resources_search_resources",
            "resources_get_resource",
        }
        search = await gateway.invoke("resources_search_resources", {"query": "memory"})
        assert search.success, search.error_code
        records = json.loads(search.text)["resources"]
        assert records
        record = records[0]
        lookup = await gateway.invoke("resources_get_resource", {"resource_id": record["id"]})
        assert lookup.success and json.loads(lookup.text)["resource"] == record
        note = await gateway.invoke("filesystem_read_text_file", {"path": record["note_path"]})
        assert note.success and note.text == (ROOT / "data/notes" / record["note_path"]).read_text()
        assert (
            await gateway.invoke("filesystem_read_text_file", {"path": "../.env"})
        ).error_code == "invalid_arguments"
        assert (
            await gateway.invoke("write_file", {"path": "public.md", "content": "no"})
        ).error_code == "unknown_tool"
        assert (
            await gateway.invoke("resources_get_resource", {"resource_id": "missing-public-id"})
        ).text == '{"resource":null}'
        assert (
            await gateway.invoke(
                "resources_search_resources", {"query": "memory", "sql": "SELECT 1"}
            )
        ).error_code == "invalid_arguments"
        safe_inventory = json.dumps(inventory)
        assert str(ROOT) not in safe_inventory
        snapshot = gateway._notes_directory
        assert stat.S_IMODE(snapshot.stat().st_mode) == 0o555
        started = [child for child in process.children(recursive=True) if child.pid not in before]
        assert len(started) >= 2
    assert not snapshot.exists()
    assert all(not child.is_running() for child in started)
