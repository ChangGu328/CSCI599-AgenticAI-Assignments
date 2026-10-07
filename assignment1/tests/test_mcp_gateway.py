"""Gateway boundary tests; labeled doubles complement genuine local MCP checks."""

from __future__ import annotations

import asyncio
import json
import os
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


def geocoding_payload() -> dict[str, object]:
    return {
        "results": [
            {
                "id": 123,
                "name": "Los Angeles",
                "latitude": 34.0522,
                "longitude": -118.2437,
                "country_code": "US",
                "country": "United States",
                "admin1": "California",
                "timezone": "America/Los_Angeles",
                "population": 3_800_000,
            }
        ],
        "generationtime_ms": 0.1,
    }


def geocoding_gateway(tmp_path, *, behavior="success", raw=None, payload=None):
    """This explicit adapter double never starts subprocesses or sends network traffic."""
    calls = []
    safe_schema = _object_schema(
        {
            "name": {"type": "string", "minLength": 2, "maxLength": 100},
            "count": {"type": "integer", "minimum": 1, "maximum": 5},
            "country_code": {"type": "string", "pattern": "^[A-Z]{2}$"},
        },
        ["name"],
    )
    raw_schema = raw or _object_schema(
        {
            "name": {"type": "string", "minLength": 2},
            "count": {"type": "integer", "minimum": 1, "maximum": 100},
            "language": {"type": "string"},
            "countryCode": {"type": "string", "pattern": "^[A-Z]{2}$"},
            "format": {"type": "string", "enum": ["json"]},
        },
        ["name"],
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
        return json.dumps(payload if payload is not None else geocoding_payload())

    tool = StructuredTool(
        name="geocoding",
        description="Explicit offline adapter double",
        args_schema=raw_schema,
        coroutine=call,
        handle_tool_error=True,
    )
    binding = _Binding("open_meteo", tool, raw_schema, safe_schema, "Offline double")
    return MCPGateway({"weather_geocode_location": binding}, [], tmp_path), calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"name": 1},
        {"name": " "},
        {"name": "Los Angeles", "count": 6},
        {"name": "Los Angeles", "country_code": "us"},
        {"name": "Los Angeles", "sql": "SELECT 1"},
        {"name": "x" * 101},
        {"name": "sk-" + "x" * 20},
    ],
)
async def test_bad_arguments_never_reach_adapter(tmp_path, arguments):
    gateway, calls = geocoding_gateway(tmp_path)
    result = await gateway.invoke("weather_geocode_location", arguments)
    assert result.error_code == "invalid_arguments" and not result.success
    assert calls == []


@pytest.mark.asyncio
async def test_raw_discovered_schema_is_also_enforced(tmp_path):
    gateway, calls = geocoding_gateway(
        tmp_path,
        raw=_object_schema(
            {
                "name": {"type": "string", "const": "allowed"},
                "count": {"type": "integer"},
                "language": {"type": "string"},
                "format": {"type": "string"},
            },
            ["name"],
        ),
    )
    result = await gateway.invoke("weather_geocode_location", {"name": "other"})
    assert result.error_code == "invalid_arguments"
    assert calls == []


@pytest.mark.asyncio
async def test_broken_discovered_local_schema_reference_is_sanitized(tmp_path):
    gateway, calls = geocoding_gateway(tmp_path, raw={"$ref": "#/$defs/missing"})
    result = await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    assert result.error_code == "invalid_arguments" and calls == []


@pytest.mark.asyncio
async def test_unknown_tool_names_are_not_reflected_or_executed(tmp_path):
    gateway, calls = geocoding_gateway(tmp_path)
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
    gateway, calls = geocoding_gateway(tmp_path, behavior=behavior)
    monkeypatch.setattr(module, "TOOL_TIMEOUT_SECONDS", 0.02)
    result = await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    assert result.error_code == code and not result.success and len(calls) == 1
    assert "private" not in repr(result)


@pytest.mark.asyncio
async def test_cancellation_propagates_without_fabricated_success(tmp_path):
    gateway, _ = geocoding_gateway(tmp_path, behavior="cancel")
    with pytest.raises(asyncio.CancelledError):
        await gateway.invoke("weather_geocode_location", {"name": "Public City"})


@pytest.mark.asyncio
async def test_safe_model_tool_wrapper_still_uses_gateway_boundary(tmp_path):
    gateway, calls = geocoding_gateway(tmp_path)
    result = await gateway.tools[0].ainvoke({"name": " Los Angeles "})
    assert json.loads(result) == {
        "attribution": {"name": "Open-Meteo", "url": "https://open-meteo.com/"},
        "results": [
            {
                "admin1": "California",
                "country": "United States",
                "country_code": "US",
                "latitude": 34.0522,
                "longitude": -118.2437,
                "name": "Los Angeles",
                "timezone": "America/Los_Angeles",
            }
        ],
    }
    assert calls == [{"name": "Los Angeles", "count": 3, "language": "en", "format": "json"}]
    gateway._closed = True
    assert (
        await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    ).error_code == "transport_error"
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_invocation_disables_ambient_tracing_inside_the_adapter(tmp_path, monkeypatch):
    gateway, _ = geocoding_gateway(tmp_path)
    observed = []

    async def observe(**arguments):
        observed.append(get_tracing_context())
        return json.dumps(geocoding_payload())

    gateway._bindings["weather_geocode_location"].tool.coroutine = observe
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    result = await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    assert result.success and observed[0]["enabled"] is False
    assert observed[0]["parent"] is None


def forecast_payload(days=2):
    dates = [f"2026-10-0{day}" for day in range(1, days + 1)]
    return {
        "latitude": 34.05,
        "longitude": -118.25,
        "generationtime_ms": 0.2,
        "utc_offset_seconds": -25200,
        "timezone": "America/Los_Angeles",
        "timezone_abbreviation": "PDT",
        "elevation": 89.0,
        "current_units": {
            "time": "iso8601",
            "interval": "seconds",
            "temperature_2m": "\u00b0C",
            "relative_humidity_2m": "%",
            "apparent_temperature": "\u00b0C",
            "precipitation": "mm",
            "weather_code": "wmo code",
            "wind_speed_10m": "km/h",
        },
        "current": {
            "time": "2026-10-01T12:00",
            "interval": 900,
            "temperature_2m": 24.5,
            "relative_humidity_2m": 45,
            "apparent_temperature": 24.0,
            "precipitation": 0.0,
            "weather_code": 1,
            "wind_speed_10m": 8.4,
            "discard": "untrusted extra",
        },
        "daily_units": {
            "time": "iso8601",
            "weather_code": "wmo code",
            "temperature_2m_max": "\u00b0C",
            "temperature_2m_min": "\u00b0C",
            "precipitation_probability_max": "%",
            "sunrise": "iso8601",
            "sunset": "iso8601",
        },
        "daily": {
            "time": dates,
            "weather_code": [1] * days,
            "temperature_2m_max": [25.0] * days,
            "temperature_2m_min": [15.0] * days,
            "precipitation_probability_max": [10] * days,
            "sunrise": [f"{date}T06:50" for date in dates],
            "sunset": [f"{date}T18:40" for date in dates],
        },
        "hourly": {"private_extra": [1, 2]},
    }


def forecast_gateway(tmp_path, payload):
    calls = []
    safe_schema = _object_schema(
        {
            "latitude": {"type": "number", "minimum": -90, "maximum": 90},
            "longitude": {"type": "number", "minimum": -180, "maximum": 180},
            "forecast_days": {"type": "integer", "minimum": 1, "maximum": 7},
            "temperature_unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
        },
        ["latitude", "longitude"],
    )
    raw_schema = _object_schema(
        {
            "latitude": {"type": "number"},
            "longitude": {"type": "number"},
            "forecast_days": {"type": "integer"},
            "temperature_unit": {"type": "string"},
            "wind_speed_unit": {"type": "string"},
            "precipitation_unit": {"type": "string"},
            "timeformat": {"type": "string"},
            "timezone": {"type": "string"},
            "models": {"type": "string"},
            "current": {"type": "array", "items": {"type": "string"}},
            "daily": {"type": "array", "items": {"type": "string"}},
        },
        ["latitude", "longitude"],
    )

    async def call(**arguments):
        calls.append(arguments)
        return json.dumps(payload)

    tool = StructuredTool(
        name="weather_forecast",
        description="Explicit offline adapter double",
        args_schema=raw_schema,
        coroutine=call,
    )
    binding = _Binding("open_meteo", tool, raw_schema, safe_schema, "Offline double")
    return MCPGateway({"weather_get_forecast": binding}, [], tmp_path), calls


@pytest.mark.asyncio
async def test_forecast_uses_only_fixed_options_and_rebuilds_the_result(tmp_path):
    gateway, calls = forecast_gateway(tmp_path, forecast_payload())
    result = await gateway.invoke(
        "weather_get_forecast",
        {
            "latitude": 34.05,
            "longitude": -118.25,
            "forecast_days": 2,
            "temperature_unit": "celsius",
        },
    )
    assert result.success, result.error_code
    assert calls == [
        {
            "latitude": 34.05,
            "longitude": -118.25,
            "forecast_days": 2,
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
            "timeformat": "iso8601",
            "timezone": "auto",
            "models": "best_match",
            "current": list(module.CURRENT_WEATHER_FIELDS),
            "daily": list(module.DAILY_WEATHER_FIELDS),
        }
    ]
    sanitized = json.loads(result.text)
    assert sanitized["attribution"] == {
        "name": "Open-Meteo",
        "url": "https://open-meteo.com/",
    }
    assert set(sanitized) == {
        "latitude",
        "longitude",
        "elevation",
        "utc_offset_seconds",
        "timezone",
        "timezone_abbreviation",
        "current_units",
        "current",
        "daily_units",
        "daily",
        "attribution",
    }
    assert "discard" not in result.text and "hourly" not in result.text
    assert len(sanitized["daily"]["time"]) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arguments",
    [
        {"latitude": float("nan"), "longitude": 0},
        {"latitude": 0, "longitude": float("inf")},
        {"latitude": 91, "longitude": 0},
        {"latitude": 0, "longitude": 0, "forecast_days": 8},
        {"latitude": 0, "longitude": 0, "temperature_unit": "kelvin"},
        {"latitude": 0, "longitude": 0, "hourly": ["temperature_2m"]},
    ],
)
async def test_invalid_forecast_arguments_never_reach_adapter(tmp_path, arguments):
    gateway, calls = forecast_gateway(tmp_path, forecast_payload())
    result = await gateway.invoke("weather_get_forecast", arguments)
    assert result.error_code == "invalid_arguments" and calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"error": True, "reason": "Synthetic invalid request"},
        {"results": "not a list"},
        {"results": [{"name": "Nowhere", "latitude": float("nan"), "longitude": 0}]},
        {
            "results": [
                {"name": "One", "latitude": 1, "longitude": 1},
                {"name": "Two", "latitude": 2, "longitude": 2},
            ]
        },
        {
            "results": [
                {
                    "name": "sk-" + "x" * 20,
                    "latitude": 1,
                    "longitude": 1,
                }
            ]
        },
    ],
)
async def test_malformed_geocoding_results_are_rejected(tmp_path, payload):
    gateway, _ = geocoding_gateway(tmp_path, payload=payload)
    result = await gateway.invoke("weather_geocode_location", {"name": "Public City", "count": 1})
    assert result.error_code == "invalid_tool_response"


@pytest.mark.asyncio
async def test_no_matching_place_is_an_empty_successful_result(tmp_path):
    # Open-Meteo omits "results" when no place matches; that is not a malformed reply.
    gateway, _ = geocoding_gateway(tmp_path, payload={"generationtime_ms": 0.25})
    result = await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    assert result.success and result.error_code is None
    assert json.loads(result.text) == {
        "results": [],
        "attribution": module.OPEN_METEO_ATTRIBUTION,
    }


@pytest.mark.asyncio
async def test_misaligned_or_nonfinite_forecasts_are_rejected(tmp_path):
    misaligned = forecast_payload()
    misaligned["daily"]["weather_code"] = [1]
    gateway, _ = forecast_gateway(tmp_path, misaligned)
    result = await gateway.invoke(
        "weather_get_forecast", {"latitude": 34.05, "longitude": -118.25, "forecast_days": 2}
    )
    assert result.error_code == "invalid_tool_response"

    nonfinite = forecast_payload()
    nonfinite["current"]["temperature_2m"] = float("nan")
    gateway, _ = forecast_gateway(tmp_path, nonfinite)
    result = await gateway.invoke(
        "weather_get_forecast", {"latitude": 34.05, "longitude": -118.25, "forecast_days": 2}
    )
    assert result.error_code == "invalid_tool_response"


def test_environment_contains_no_parent_secrets_or_proxies(tmp_path, monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "TAVILY_API_KEY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "PYTHONPATH",
        "NODE_OPTIONS",
        "OPEN_METEO_API_URL",
        "OPEN_METEO_GEOCODING_API_URL",
        "DOTENV_CONFIG_PATH",
    ):
        monkeypatch.setenv(name, "private-parent-value")
    environment = module._child_environment(tmp_path, "/usr/local/bin/node")
    assert "private-parent-value" not in repr(environment)
    assert environment["HOME"] == str(tmp_path)
    assert environment["SHELL"] == "/bin/false"
    assert environment["TRANSPORT"] == "stdio"
    assert environment["OPEN_METEO_CACHE_MAX_BYTES"] == "0"
    assert environment["DOTENV_CONFIG_PATH"] == str(tmp_path / "disabled.env")
    assert not (tmp_path / "disabled.env").exists()
    assert "OPEN_METEO_API_URL" not in environment
    assert "OPEN_METEO_GEOCODING_API_URL" not in environment


def test_node_runtime_guard_rejects_mismatch_without_secret_output(tmp_path, monkeypatch):
    (tmp_path / ".node-version").write_text("24.21.0\n", encoding="ascii")
    calls = []

    def mismatch(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "v26.8.1\n", "private-debug-value")

    monkeypatch.setattr(subprocess, "run", mismatch)
    with pytest.raises(module.GatewayStartupError, match="exact official release") as error:
        module._verify_node("/fixed/node", tmp_path)
    assert "private" not in str(error.value)
    assert "v24.21.0" in str(error.value) and "found v26.8.1" in str(error.value)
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


@pytest.mark.asyncio
async def test_local_servers_use_an_isolated_empty_working_directory(tmp_path, monkeypatch):
    root = tmp_path / "assignment"
    (root / "data/notes").mkdir(parents=True)
    (root / "data/notes/public.md").write_text("Public note.\n", encoding="ascii")
    filesystem_server = root / "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js"
    weather_server = root / "node_modules/open-meteo-mcp-server/dist/index.js"
    filesystem_server.parent.mkdir(parents=True)
    weather_server.parent.mkdir(parents=True)
    filesystem_server.write_text("", encoding="ascii")
    weather_server.write_text("", encoding="ascii")
    captured = []

    class CapturedTransport:
        def __init__(self, **kwargs):
            captured.append(kwargs)

    async def fake_discover(stack, client, server, transport, specifications):
        return {}, {
            "server": server,
            "transport": transport,
            "discovered_count": len(specifications),
            "tools": [],
        }

    monkeypatch.setattr(module.shutil, "which", lambda _: "/fixed/node")
    monkeypatch.setattr(module, "_verify_node", lambda *_: None)
    monkeypatch.setattr(module, "StdioTransport", CapturedTransport)
    monkeypatch.setattr(module, "Client", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(module, "_discover", fake_discover)

    async with open_gateway(root, mode="local", tavily_key=None):
        assert len(captured) == 2
        working_directories = {item["cwd"] for item in captured}
        assert len(working_directories) == 2
        for item in captured:
            working_directory = Path(item["cwd"])
            assert working_directory != root.resolve()
            assert list(working_directory.iterdir()) == []
            assert not (working_directory / ".env").exists()
            assert item["env"]["HOME"] == str(working_directory)
            assert item["env"]["DOTENV_CONFIG_PATH"] == str(working_directory / "disabled.env")
            assert item["log_file"].name == os.devnull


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
        or not (ROOT / "node_modules/open-meteo-mcp-server/dist/index.js").is_file()
    ):
        pytest.skip("Run npm ci with the pinned Node runtime for the genuine local MCP test.")
    process = psutil.Process()
    before = {child.pid for child in process.children(recursive=True)}
    async with asyncio.timeout(55), open_gateway(ROOT, mode="local", tavily_key=None) as gateway:
        inventory = gateway.inventory()
        assert {item["server"] for item in inventory} == {"filesystem", "open_meteo"}
        assert all(item["transport"] == "stdio" for item in inventory)
        assert all(item["discovered_count"] >= len(item["tools"]) for item in inventory)
        weather_inventory = next(item for item in inventory if item["server"] == "open_meteo")
        assert weather_inventory["discovered_count"] == 17
        assert {tool["upstream_name"] for tool in weather_inventory["tools"]} == {
            "geocoding",
            "weather_forecast",
        }
        assert {tool.name for tool in gateway.tools} == {
            "filesystem_read_text_file",
            "weather_geocode_location",
            "weather_get_forecast",
        }
        geocoding_arguments = gateway._arguments(
            "weather_geocode_location",
            {"name": "Los Angeles", "count": 2, "country_code": "US"},
        )
        assert geocoding_arguments == {
            "name": "Los Angeles",
            "count": 2,
            "countryCode": "US",
            "language": "en",
            "format": "json",
        }
        forecast_arguments = gateway._arguments(
            "weather_get_forecast",
            {"latitude": 34.05, "longitude": -118.25, "forecast_days": 2},
        )
        assert forecast_arguments["current"] == list(module.CURRENT_WEATHER_FIELDS)
        assert forecast_arguments["daily"] == list(module.DAILY_WEATHER_FIELDS)
        assert forecast_arguments["models"] == "best_match"
        note_name = next(path.name for path in (ROOT / "data/notes").iterdir() if path.is_file())
        note = await gateway.invoke("filesystem_read_text_file", {"path": note_name})
        assert note.success and note.text == (ROOT / "data/notes" / note_name).read_text()
        assert (
            await gateway.invoke("filesystem_read_text_file", {"path": "../.env"})
        ).error_code == "invalid_arguments"
        assert (
            await gateway.invoke("write_file", {"path": "public.md", "content": "no"})
        ).error_code == "unknown_tool"
        assert (
            await gateway.invoke(
                "weather_geocode_location",
                {"name": "Los Angeles", "count": 100},
            )
        ).error_code == "invalid_arguments"
        assert (
            await gateway.invoke(
                "weather_get_forecast",
                {"latitude": 34.05, "longitude": -118.25, "forecast_days": 30},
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "123 Private Street, Los Angeles",
        "Los Angeles\nprivate context",
        "Los Angeles\tprivate context",
        "person@example.invalid",
        "https://example.invalid/private",
        "34.0522,-118.2437",
        "My home in Los Angeles",
        "Private Road",
        "Example Apartment",
        "Los\x00Angeles",
        "Los\u200bAngeles",
        "\uff11\uff12\uff13 Private Street",
    ],
)
async def test_private_location_shapes_are_rejected_before_transport(tmp_path, name):
    gateway, calls = geocoding_gateway(tmp_path)
    outcome = await gateway.invoke("weather_geocode_location", {"name": name})
    assert outcome.error_code == "invalid_arguments" and calls == []
    assert name not in outcome.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name,normalized",
    [
        (" Los Angeles ", "Los Angeles"),
        ("St. Louis", "St. Louis"),
        ("Washington, D.C.", "Washington, D.C."),
        ("Aix-en-Provence", "Aix-en-Provence"),
        ("Sa\u0303o Paulo", "S\u00e3o Paulo"),
        ("L'Ha\u00ff-les-Roses", "L'Ha\u00ff-les-Roses"),
        ("Xi\u2019an", "Xi\u2019an"),
        ("\u6771\u4eac", "\u6771\u4eac"),
    ],
)
async def test_international_public_place_shapes_reach_adapter(tmp_path, name, normalized):
    gateway, calls = geocoding_gateway(tmp_path)
    outcome = await gateway.invoke("weather_geocode_location", {"name": name})
    assert outcome.success and calls[0]["name"] == normalized


@pytest.mark.asyncio
async def test_deep_json_failure_is_sanitized_and_next_call_works(tmp_path):
    gateway, _ = geocoding_gateway(tmp_path)
    attempted = 0

    async def deeply_nested(**arguments):
        nonlocal attempted
        attempted += 1
        if attempted == 1:
            return '{"results":' + "[" * 1500 + "0" + "]" * 1500 + "}"
        return json.dumps(geocoding_payload())

    gateway._bindings["weather_geocode_location"].tool.coroutine = deeply_nested
    outcome = await gateway.invoke("weather_geocode_location", {"name": "Public City"})
    assert not outcome.success and outcome.error_code == "invalid_tool_response"
    assert (await gateway.invoke("weather_geocode_location", {"name": "Public City"})).success


class FlakyTool:
    """Labeled double for a discovered MCP tool: fails or succeeds on request."""

    name = "probe"

    def __init__(self) -> None:
        self.fail = True
        self.calls = 0

    async def ainvoke(self, call):
        from langchain_core.messages import ToolMessage

        self.calls += 1
        if self.fail:
            raise ConnectionError("synthetic closed transport")
        return ToolMessage(content="ok", tool_call_id=call["id"], status="success")


def availability_gateway(transport: str) -> tuple[MCPGateway, FlakyTool]:
    tool = FlakyTool()
    schema = _object_schema({}, [])
    server = "tavily" if transport == "streamable_http" else "open_meteo"
    binding = _Binding(server, tool, schema, schema, "Synthetic probe.")
    inventory = [{"server": server, "transport": transport, "discovered_count": 1, "tools": []}]
    return MCPGateway({"probe_tool": binding}, inventory, Path(".")), tool


@pytest.mark.asyncio
async def test_stdio_transport_failure_marks_integration_unavailable_and_fails_fast():
    gateway, tool = availability_gateway("stdio")
    assert gateway.availability() == {"open_meteo": "available"}
    assert (await gateway.invoke("probe_tool", {})).error_code == "transport_error"
    assert gateway.availability() == {"open_meteo": "unavailable"}
    # Only a restart can replace the lost child, so health asks for one.
    assert gateway.restart_required()
    tool.fail = False
    assert (await gateway.invoke("probe_tool", {})).error_code == "transport_error"
    assert tool.calls == 1


@pytest.mark.asyncio
async def test_remote_integration_needs_consecutive_failures_and_recovers():
    gateway, tool = availability_gateway("streamable_http")
    for expected in ("available", "available", "unavailable"):
        await gateway.invoke("probe_tool", {})
        assert gateway.availability() == {"tavily": expected}
        # A restart cannot repair a remote service (ADR 0023).
        assert not gateway.restart_required()
    tool.fail = False
    assert (await gateway.invoke("probe_tool", {})).success
    assert gateway.availability() == {"tavily": "available"}


@pytest.mark.asyncio
async def test_undiscovered_remote_server_has_a_controlled_placeholder_tool():
    bindings, item = module._undiscovered_server(
        "tavily",
        "streamable_http",
        {"tavily_search": ((), _object_schema({}, []), "Synthetic search.")},
    )
    gateway = MCPGateway(bindings, [item], Path("."))
    assert [tool.name for tool in gateway.tools] == ["tavily_search"]
    assert gateway.availability() == {"tavily": "unavailable"}
    assert not gateway.restart_required()
    for _ in range(2):
        outcome = await gateway.invoke("tavily_search", {"query": "public question"})
        assert not outcome.success and outcome.error_code == "integration_unavailable"
        assert outcome.server == "tavily"
    assert gateway.availability() == {"tavily": "unavailable"}
    assert gateway.inventory() == [
        {"server": "tavily", "transport": "streamable_http", "discovered_count": 0, "tools": []}
    ]


@pytest.mark.asyncio
async def test_tavily_startup_failure_starts_the_local_servers_degraded(monkeypatch):
    """Real local discovery; only the remote discovery is replaced by a labeled outage."""
    if (
        shutil.which("node") is None
        or not (
            ROOT / "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js"
        ).is_file()
    ):
        pytest.skip("Run npm ci with the pinned Node runtime for the genuine local MCP test.")
    genuine = module._discover_with_retry

    async def remote_outage(stack, make_transport, server, transport, specifications):
        if server == "tavily":
            raise ConnectionError("synthetic remote outage after every attempt")
        return await genuine(stack, make_transport, server, transport, specifications)

    monkeypatch.setattr(module, "_discover_with_retry", remote_outage)
    credential = SecretStr("synthetic-placeholder-credential")
    async with (
        asyncio.timeout(55),
        open_gateway(ROOT, mode="all", tavily_key=credential) as gateway,
    ):
        assert gateway.availability() == {
            "filesystem": "available",
            "open_meteo": "available",
            "tavily": "unavailable",
        }
        assert not gateway.restart_required()
        assert "tavily_search" in {tool.name for tool in gateway.tools}
        search = await gateway.invoke("tavily_search", {"query": "public question"})
        assert search.error_code == "integration_unavailable"
        note = await gateway.invoke("filesystem_read_text_file", {"path": "la-trip-itinerary.md"})
        assert note.success


@pytest.mark.asyncio
async def test_discovery_retries_with_fresh_clients_and_keeps_only_the_live_session(monkeypatch):
    from contextlib import AsyncExitStack

    attempts: list[object] = []
    closed: list[int] = []
    pauses: list[float] = []

    async def flaky_discover(stack, client, server, transport, specifications):
        number = len(attempts)
        attempts.append(client)
        stack.push_async_callback(lambda: _record(closed, number))
        if number < 2:
            raise ConnectionError("synthetic startup failure")
        return {}, {"server": server, "transport": transport}

    async def _record(target, number):
        target.append(number)

    async def no_sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(module, "_discover", flaky_discover)
    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    # The transport double stands in for a client; real clients are covered elsewhere.
    monkeypatch.setattr(module, "_client", lambda transport: transport)
    async with AsyncExitStack() as stack:
        result = await module._discover_with_retry(
            stack, lambda: object(), "tavily", "streamable_http", {}
        )
        assert result[1]["server"] == "tavily"
        assert closed == [0, 1]
    assert closed == [0, 1, 2]
    assert len({id(client) for client in attempts}) == 3
    assert pauses == list(module.DISCOVERY_RETRY_PAUSES)


@pytest.mark.asyncio
async def test_discovery_gives_up_after_the_configured_attempts(monkeypatch):
    from contextlib import AsyncExitStack

    calls = []

    async def failing(*args):
        calls.append(args)
        raise ConnectionError("synthetic startup failure")

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(module, "_discover", failing)
    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    # The transport double stands in for a client; real clients are covered elsewhere.
    monkeypatch.setattr(module, "_client", lambda transport: transport)
    with pytest.raises(ConnectionError):
        async with AsyncExitStack() as stack:
            await module._discover_with_retry(stack, lambda: object(), "tavily", "x", {})
    assert len(calls) == module.DISCOVERY_ATTEMPTS
