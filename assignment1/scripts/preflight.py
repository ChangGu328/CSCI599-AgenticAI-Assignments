"""Explicit, bounded M1 provider probes with sanitized, immutable evidence.

Inventory is offline. Live probes require explicit flags and are compatibility
checks only; this module neither deploys a service nor changes cloud settings.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Never, TextIO, cast
from urllib.parse import urlsplit
from uuid import uuid4

from scripts.compatibility import (
    content_text,
    failure_code,
    filesystem_probe_context,
    isolated_environment,
    require_cleanup_support,
    stop_worker,
    versions,
)
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "gpt-5.4-mini-2026-03-17"
# Explicit none support verified in official docs for these exact model IDs.
NO_REASONING_MODELS = frozenset({DEFAULT_MODEL, "gpt-5.6-sol"})
OPENAI_ENDPOINT = "https://api.openai.com/v1"
TAVILY_ENDPOINT = "https://mcp.tavily.com/mcp/"
MAX_MODEL_CALLS = 4
MAX_OUTPUT_TOKENS = 512
MODEL_TIMEOUT_SECONDS = 45
WORKER_TIMEOUT_SECONDS = 220
MAX_REPORT_BYTES = 32_768
MAX_REMOTE_CONTENT_BYTES = 262_144
SETTING_NAMES = ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY", "GCP_PROJECT_ID")
MODEL_PATTERN = re.compile(
    r"(?:gpt-[A-Za-z0-9][A-Za-z0-9._-]{0,95}|o[1-9][0-9]*(?:-[A-Za-z0-9._-]+)?)"
)
PROJECT_PATTERN = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
OUTPUT_PATTERN = re.compile(r"planning/evidence/m1-preflight-[A-Za-z0-9_-]{1,100}\.json")


@dataclass(frozen=True)
class Settings:
    """Secrets are never included in the generated repr or inventory."""

    openai_key: str = field(default="", repr=False)
    tavily_key: str = field(default="", repr=False)
    model: str = DEFAULT_MODEL
    model_configured: bool = False
    project_present: bool = False
    project_valid: bool = False


def load_settings(root: Path, environment: Mapping[str, str]) -> Settings:
    """Read only named values, without shell expansion or dotenv interpolation."""
    from dotenv import dotenv_values

    local: dict[str, str | None] = {}
    dotenv = root / ".env"
    if dotenv.is_symlink():
        raise ValueError("Symlinked local settings are not allowed.")
    if dotenv.exists():
        if not dotenv.is_file() or dotenv.stat().st_size > 65_536:
            raise ValueError("Local settings exceed the supported bounds.")
        local = dict(dotenv_values(dotenv, interpolate=False))
    values = {name: environment.get(name, local.get(name) or "").strip() for name in SETTING_NAMES}
    for name in ("OPENAI_API_KEY", "TAVILY_API_KEY"):
        value = values[name]
        if len(value) > 4096 or any(ord(char) < 32 or ord(char) > 126 for char in value):
            raise ValueError("A credential is not a valid bounded header value.")
    model = values["OPENAI_MODEL"] or DEFAULT_MODEL
    if not MODEL_PATTERN.fullmatch(model):
        raise ValueError("The configured model identifier is invalid.")
    safe_payload({"model": model})
    project = values["GCP_PROJECT_ID"]
    return Settings(
        openai_key=values["OPENAI_API_KEY"],
        tavily_key=values["TAVILY_API_KEY"],
        model=model,
        model_configured=bool(values["OPENAI_MODEL"]),
        project_present=bool(project),
        project_valid=bool(PROJECT_PATTERN.fullmatch(project)),
    )


def inventory(settings: Settings) -> dict[str, object]:
    """Presence is not proof of credential validity, access, credits, or billing."""
    return {
        "mode": "offline_inventory",
        "openai_api_key_present": bool(settings.openai_key),
        "tavily_api_key_present": bool(settings.tavily_key),
        "openai_model_configured": settings.model_configured,
        "openai_model_identifier_valid": True,
        "gcp_project_id_present": settings.project_present,
        "gcp_project_id_valid": settings.project_valid,
        "openai_access": "unverified",
        "tavily_access": "unverified",
        "gcp_billing_credits_apis_iam_public_access": "unverified",
    }


def validate_output(root: Path, name: str) -> Path:
    """Refuse traversal, symlinks, unexpected locations, and replaced evidence."""
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new assignment-relative preflight evidence path.")
    root = root.resolve(strict=True)
    for directory in (root / "planning", root / "planning/evidence"):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Evidence directories must already exist without symlinks.")
    target = root / name
    if target.exists() or target.is_symlink():
        raise ValueError("Evidence must never replace an existing path.")
    return target


def reserve_output(root: Path, name: str) -> TextIO:
    """Reserve a new file before any online action; write only sanitized JSON."""
    target = validate_output(root, name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, 0o600)
    return os.fdopen(descriptor, "w", encoding="ascii")


def failed_result(probe: str, error_code: str) -> dict[str, Any]:
    return {"probe": probe, "status": "failed", "error_code": error_code}


def skipped_result(probe: str, reason: str) -> dict[str, Any]:
    return {"probe": probe, "status": "unverified", "reason": reason}


async def probe_tavily(key: str) -> dict[str, Any]:
    """Perform real tools/list and one bounded search, retaining no search text."""
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport
    from jsonschema import validate

    # Adapted from https://docs.tavily.com/documentation/keyless - official keyless header.
    headers = {"Authorization": "Bearer " + key} if key else {"X-Tavily-Access-Mode": "keyless"}
    transport = StreamableHttpTransport(TAVILY_ENDPOINT, headers=headers)
    async with asyncio.timeout(55), Client(transport, timeout=30, init_timeout=10) as client:
        discovered = await client.list_tools()
        selected = next(
            (item for item in discovered if item.name in {"tavily-search", "tavily_search"}),
            None,
        )
        if selected is None:
            raise ValueError("The expected remote search tool was not discovered.")
        arguments = {
            "query": "LangGraph official documentation persistence checkpointer",
            "max_results": 1,
            "search_depth": "basic",
        }
        validate(arguments, selected.input_schema)
        result = await client.call_tool(selected.name, arguments, timeout=30, raise_on_error=False)
        if result.is_error:
            return failed_result("tavily", "remote_tool_error")
        text = "".join(
            block.text for block in result.content if getattr(block, "type", None) == "text"
        )
        if len(text.encode()) > MAX_REMOTE_CONTENT_BYTES:
            raise ValueError("Remote tool text exceeds the content bound.")
        # Structured search results are required; a keyless rate-limit message is not a pass.
        structured: object = result.structured_content
        if structured is None:
            structured = json.loads(text)
        if not isinstance(structured, dict):
            raise ValueError("Search result must contain structured results.")
        results = structured.get("results")
        if not isinstance(results, list) or not results or len(results) > 1:
            raise ValueError("The bounded remote search did not return a result.")
        serialized = json.dumps(structured, sort_keys=True).encode()
        if len(serialized) > MAX_REMOTE_CONTENT_BYTES:
            raise ValueError("Structured remote content exceeds the content bound.")
        source = results[0]
        if not isinstance(source, dict):
            raise ValueError("The search result is not a source object.")
        url = source.get("url")
        title = source.get("title")
        content = source.get("content")
        if not isinstance(url, str) or not isinstance(title, str) or not title.strip():
            raise ValueError("A usable source needs a URL and title.")
        parsed_url = urlsplit(url)
        if (
            parsed_url.scheme not in {"http", "https"}
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
            or not isinstance(content, str)
            or not content.strip()
        ):
            raise ValueError("The source URL or content is invalid.")
        host = parsed_url.hostname
        if "." not in host or host.endswith((".localhost", ".local", ".internal", ".invalid")):
            raise ValueError("The source hostname is not public.")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError("The source address is not public.")
        return {
            "probe": "tavily",
            "status": "passed",
            "access_mode": "api_key" if key else "keyless",
            "transport": "streamable_http",
            "discovered_tool_count": len(discovered),
            "tool_name": selected.name,
            "tool_invocations": 1,
            "argument_schema_validated": True,
            "result_count": len(results),
            "content_sha256": hashlib.sha256(serialized).hexdigest(),
        }


async def probe_openai(root: Path, key: str, model_id: str) -> dict[str, Any]:
    """Four real model calls, one MCP read, and native same/cross-session checks."""
    from jsonschema import validate
    from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
    from langchain_core.runnables import RunnableConfig
    from langchain_openai import ChatOpenAI
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, MessagesState, StateGraph
    from pydantic import SecretStr

    calls = 0
    completed_calls = 0
    usage_reports = 0
    tool_calls = 0
    usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}

    async def execute() -> dict[str, Any]:
        nonlocal calls, completed_calls, usage_reports, tool_calls
        async with asyncio.timeout(205), filesystem_probe_context(root) as fixture:
            model = ChatOpenAI(
                model=model_id,
                api_key=SecretStr(key),
                base_url=OPENAI_ENDPOINT,
                use_responses_api=True,
                use_previous_response_id=False,
                store=False,
                max_retries=0,
                max_completion_tokens=MAX_OUTPUT_TOKENS,
                timeout=MODEL_TIMEOUT_SECONDS,
                reasoning_effort="none" if model_id in NO_REASONING_MODELS else None,
            )
            # Preserve optional MCP fields; local authorization and schema checks still apply.
            tool_model = model.bind_tools(
                [fixture.tool],
                tool_choice=fixture.tool.name,
                parallel_tool_calls=False,
                strict=False,
            )

            async def model_node(state: MessagesState) -> dict[str, list[BaseMessage]]:
                nonlocal calls, completed_calls, usage_reports
                if calls >= MAX_MODEL_CALLS:
                    raise ValueError("The model-call budget is exhausted.")
                calls += 1
                runnable = tool_model if calls == 1 else model
                response = await runnable.ainvoke(state["messages"])
                if not isinstance(response, AIMessage):
                    raise ValueError("Expected an assistant message.")
                completed_calls += 1
                if response.usage_metadata:
                    usage_reports += 1
                    for name in usage:
                        count = response.usage_metadata.get(name)
                        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                            usage[name] += count
                if calls > 1 and response.tool_calls:
                    raise ValueError("Additional tool requests exceed the probe scope.")
                return {"messages": [response]}

            async def tool_node(state: MessagesState) -> dict[str, list[BaseMessage]]:
                nonlocal tool_calls
                response = state["messages"][-1]
                if (
                    not isinstance(response, AIMessage)
                    or len(response.tool_calls) != 1
                    or tool_calls
                ):
                    raise ValueError("Only one fixture read is permitted.")
                call = response.tool_calls[0]
                if call["name"] != fixture.tool.name or call["args"] != {"path": fixture.path}:
                    raise ValueError("Only the exact public fixture path is permitted.")
                validate(call["args"], fixture.input_schema)
                tool_calls += 1
                output = await fixture.tool.ainvoke(call["args"])
                text = content_text(output)
                if text != fixture.marker:
                    raise ValueError("The real MCP result did not match the fixture.")
                return {"messages": [ToolMessage(content=text, tool_call_id=call["id"])]}

            def next_node(state: MessagesState) -> str:
                response = state["messages"][-1]
                return "tool" if isinstance(response, AIMessage) and response.tool_calls else END

            # LangGraph inspects annotations at runtime. Resolve the worker-local lazy
            # imports without importing provider SDKs during offline inventory.
            for node in (model_node, tool_node):
                node.__annotations__ = {
                    "state": MessagesState,
                    "return": dict[str, list[BaseMessage]],
                }
            next_node.__annotations__ = {"state": MessagesState, "return": str}
            builder = StateGraph(MessagesState)
            builder.add_node("model", model_node)
            builder.add_node("tool", tool_node)
            builder.add_edge(START, "model")
            builder.add_conditional_edges("model", next_node, {"tool": "tool", END: END})
            builder.add_edge("tool", "model")
            graph = builder.compile(checkpointer=InMemorySaver())
            first: RunnableConfig = {"configurable": {"thread_id": "preflight-a-" + uuid4().hex}}
            other: RunnableConfig = {"configurable": {"thread_id": "preflight-b-" + uuid4().hex}}
            await graph.ainvoke(
                {
                    "messages": [
                        HumanMessage(
                            content=(
                                f"Read the public fixture at {fixture.path} exactly once using the "
                                "provided tool with only its path argument. "
                                "Remember its complete text. "
                                "After the result, acknowledge briefly without another tool call."
                            )
                        )
                    ]
                },
                first,
            )
            if calls != 2 or tool_calls != 1:
                raise ValueError("The initial model/tool round trip was incomplete.")
            remembered = await graph.ainvoke(
                {
                    "messages": [
                        HumanMessage(
                            content=(
                                "Return the exact public marker read earlier in this session. "
                                "Do not use tools."
                            )
                        )
                    ]
                },
                first,
            )
            same_text = content_text(remembered["messages"][-1].content)
            isolated = await graph.ainvoke(
                {
                    "messages": [
                        HumanMessage(
                            content=(
                                "Return the public marker read earlier in this session, or say "
                                "'No earlier marker is available.' if absent. Do not use tools."
                            )
                        )
                    ]
                },
                other,
            )
            other_text = content_text(isolated["messages"][-1].content)
            first_state = await graph.aget_state(first)
            other_state = await graph.aget_state(other)
            same_recall = fixture.marker in same_text
            first_has_marker = any(
                fixture.marker in content_text(message.content)
                for message in first_state.values["messages"]
            )
            other_has_marker = any(
                fixture.marker in content_text(message.content)
                for message in other_state.values["messages"]
            )
            passed = calls == 4 and same_recall and first_has_marker and not other_has_marker
            if not passed:
                raise ValueError("The native memory compatibility contract did not pass.")
            return {
                "probe": "openai",
                "status": "passed" if passed else "failed",
                "model_id": model_id,
                "model_invocations": calls,
                "maximum_model_invocations": MAX_MODEL_CALLS,
                "maximum_output_tokens_per_call": MAX_OUTPUT_TOKENS,
                "timeout_seconds_per_call": MODEL_TIMEOUT_SECONDS,
                "sdk_retries": 0,
                "remote_response_storage": False,
                "tool_name": fixture.tool.name,
                "tool_invocations": tool_calls,
                "tool_choice_mode": "forced_single_tool_compatibility_check",
                "argument_schema_validated": True,
                "same_session_recall": same_recall,
                "native_checkpoint_contains_tool_result": first_has_marker,
                "cross_session_isolation": not other_has_marker,
                "recall_content_sha256": hashlib.sha256(same_text.encode()).hexdigest(),
                "isolation_content_sha256": hashlib.sha256(other_text.encode()).hexdigest(),
                "usage": usage,
                "usage_available": usage_reports == completed_calls,
            }

    try:
        return await execute()
    except Exception as error:
        return {
            "probe": "openai",
            "status": "failed",
            "error_code": failure_code(error),
            "model_id": model_id,
            "model_invocations_attempted": calls,
            "model_invocations_completed": completed_calls,
            "tool_invocations": tool_calls,
            "usage": usage,
            "usage_available": calls == completed_calls == usage_reports,
        }


def worker_entry() -> int:
    """Internal pipe protocol; never emit raw exceptions or provider responses."""
    probe = "unknown"
    try:
        request: dict[str, str] = json.loads(sys.stdin.read(16_384))
        probe = request["probe"]
        if probe == "tavily":
            report = asyncio.run(probe_tavily(request.get("key", "")))
        elif probe == "openai" and request.get("key") and MODEL_PATTERN.fullmatch(request["model"]):
            report = asyncio.run(probe_openai(ROOT, request["key"], request["model"]))
        else:
            raise ValueError("Invalid worker request.")
        safe_payload(report)
    except Exception as error:
        report = failed_result(
            probe if probe in {"tavily", "openai"} else "unknown", failure_code(error)
        )
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


def validate_usage(parsed: dict[str, Any]) -> None:
    usage = parsed.get("usage")
    if (
        not isinstance(usage, dict)
        or set(usage) != {"input_tokens", "output_tokens", "total_tokens"}
        or any(type(value) is not int or not 0 <= value <= 1_000_000 for value in usage.values())
        or type(parsed.get("usage_available")) is not bool
    ):
        raise ValueError("Invalid token-usage metadata.")


def validate_worker_report(parsed: object, probe: str, settings: Settings) -> dict[str, Any]:
    """Permit only the documented metadata schema, never freeform worker text."""
    if not isinstance(parsed, dict) or parsed.get("probe") != probe:
        raise ValueError("Unexpected worker result.")
    if parsed.get("status") == "failed":
        expected = {"probe", "status", "error_code"}
        if probe == "openai" and "model_invocations_attempted" in parsed:
            expected |= {
                "model_id",
                "model_invocations_attempted",
                "model_invocations_completed",
                "tool_invocations",
                "usage",
                "usage_available",
            }
            if parsed.get("model_id") != settings.model:
                raise ValueError("Unexpected failure model.")
            for name in ("model_invocations_attempted", "model_invocations_completed"):
                if type(parsed.get(name)) is not int or not 0 <= parsed[name] <= MAX_MODEL_CALLS:
                    raise ValueError("Invalid partial model-call count.")
            if parsed["model_invocations_completed"] > parsed["model_invocations_attempted"]:
                raise ValueError("Invalid completed model-call count.")
            if type(parsed.get("tool_invocations")) is not int or parsed[
                "tool_invocations"
            ] not in {0, 1}:
                raise ValueError("Invalid partial tool-call count.")
            validate_usage(parsed)
        if set(parsed) != expected or parsed["error_code"] not in {
            "timeout",
            "missing_dependency",
            "invalid_response",
            "probe_failed",
            "remote_tool_error",
        }:
            raise ValueError("Unexpected failure report.")
        return parsed
    if parsed.get("status") != "passed":
        raise ValueError("Unexpected worker status.")
    common = {"probe", "status", "tool_name", "tool_invocations", "argument_schema_validated"}
    if probe == "tavily":
        expected = common | {
            "access_mode",
            "transport",
            "discovered_tool_count",
            "result_count",
            "content_sha256",
        }
        strings = {
            "access_mode": {"api_key" if settings.tavily_key else "keyless"},
            "transport": {"streamable_http"},
            "tool_name": {"tavily-search", "tavily_search"},
        }
        hashes = {"content_sha256"}
        integers = {"discovered_tool_count", "result_count", "tool_invocations"}
        booleans = {"argument_schema_validated"}
    else:
        expected = common | {
            "model_id",
            "model_invocations",
            "maximum_model_invocations",
            "maximum_output_tokens_per_call",
            "timeout_seconds_per_call",
            "sdk_retries",
            "remote_response_storage",
            "tool_choice_mode",
            "same_session_recall",
            "native_checkpoint_contains_tool_result",
            "cross_session_isolation",
            "recall_content_sha256",
            "isolation_content_sha256",
            "usage",
            "usage_available",
        }
        strings = {
            "model_id": {settings.model},
            "tool_name": {"read_text_file"},
            "tool_choice_mode": {"forced_single_tool_compatibility_check"},
        }
        hashes = {"recall_content_sha256", "isolation_content_sha256"}
        integers = {
            "model_invocations",
            "maximum_model_invocations",
            "maximum_output_tokens_per_call",
            "timeout_seconds_per_call",
            "sdk_retries",
            "tool_invocations",
        }
        booleans = {
            "argument_schema_validated",
            "remote_response_storage",
            "same_session_recall",
            "native_checkpoint_contains_tool_result",
            "cross_session_isolation",
            "usage_available",
        }
        validate_usage(parsed)
    if set(parsed) != expected:
        raise ValueError("Unexpected metadata fields.")
    for name, allowed in strings.items():
        if not isinstance(parsed[name], str) or parsed[name] not in allowed:
            raise ValueError("Invalid metadata string.")
    for name in hashes:
        if not isinstance(parsed[name], str) or not re.fullmatch(r"[0-9a-f]{64}", parsed[name]):
            raise ValueError("Invalid content digest.")
    for name in integers:
        if type(parsed[name]) is not int or not 0 <= parsed[name] <= 1024:
            raise ValueError("Invalid count metadata.")
    if any(type(parsed[name]) is not bool for name in booleans):
        raise ValueError("Invalid check metadata.")
    if parsed["tool_invocations"] != 1 or not parsed["argument_schema_validated"]:
        raise ValueError("The invocation contract did not pass.")
    if probe == "tavily" and parsed["result_count"] != 1:
        raise ValueError("The search contract did not pass.")
    if probe == "openai" and (
        parsed["model_invocations"] != MAX_MODEL_CALLS
        or parsed["maximum_model_invocations"] != MAX_MODEL_CALLS
        or parsed["maximum_output_tokens_per_call"] != MAX_OUTPUT_TOKENS
        or parsed["timeout_seconds_per_call"] != MODEL_TIMEOUT_SECONDS
        or parsed["sdk_retries"] != 0
        or parsed["remote_response_storage"]
        or not all(
            parsed[name]
            for name in {
                "same_session_recall",
                "native_checkpoint_contains_tool_result",
                "cross_session_isolation",
            }
        )
    ):
        raise ValueError("The memory or budget contract did not pass.")
    return parsed


def run_probe(root: Path, probe: str, settings: Settings) -> dict[str, Any]:
    if probe == "openai" and not settings.openai_key:
        return skipped_result(probe, "missing_openai_api_key")
    key = settings.openai_key if probe == "openai" else settings.tavily_key
    request = {"probe": probe, "key": key, "model": settings.model}
    require_cleanup_support()
    with tempfile.TemporaryDirectory(prefix="a1-preflight-home-") as home:
        process = subprocess.Popen(
            [sys.executable, "-m", "scripts.preflight", "--worker"],
            cwd=root,
            env=isolated_environment(home),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
        try:
            output, _ = process.communicate(
                json.dumps(request).encode("ascii"), timeout=WORKER_TIMEOUT_SECONDS
            )
        except subprocess.TimeoutExpired:
            stop_worker(process)
            return failed_result(probe, "timeout")
    try:
        if len(output) > MAX_REPORT_BYTES or process.returncode not in (0, 1):
            raise ValueError("Unexpected worker exit or report size.")
        parsed = validate_worker_report(json.loads(output), probe, settings)
        safe_payload(parsed)
        if (parsed["status"] == "passed") != (process.returncode == 0):
            raise ValueError("Inconsistent worker result.")
        serialized = json.dumps(parsed)
        if any(
            secret and secret in serialized for secret in (settings.openai_key, settings.tavily_key)
        ):
            raise ValueError("Worker evidence contains a credential.")
        return parsed
    except (TypeError, ValueError, KeyError):
        return failed_result(probe, "invalid_worker_report")


class SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # Argparse's default diagnostics can echo a mistakenly supplied secret argument.
        self.exit(2, "Invalid preflight arguments; use --help for supported options.\n")


def main(
    argv: Sequence[str] | None = None,
    *,
    root: Path = ROOT,
    environment: Mapping[str, str] | None = None,
) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    if arguments == ["--worker"]:
        return worker_entry()
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument(
        "--inventory", action="store_true", help="Offline presence-only inventory (default)."
    )
    parser.add_argument(
        "--openai", action="store_true", help="Explicitly run at most four billed model calls."
    )
    parser.add_argument(
        "--tavily",
        action="store_true",
        help="Run one remote MCP search; use keyless access if no key is configured.",
    )
    parser.add_argument(
        "--output", required=True, help="New planning/evidence/m1-preflight-<label>.json path."
    )
    args = parser.parse_args(arguments)
    try:
        # Validate settings and reserve the evidence destination before any worker starts.
        validate_output(root, args.output)
        settings = load_settings(root, os.environ if environment is None else environment)
        report: dict[str, Any] = {
            "schema_version": 1,
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "milestone": "M1",
            "mode": "explicit_provider_preflight",
            "inventory": inventory(settings),
            "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "versions": versions(root),
            "checks": [],
            "status": "passed",
            "limitations": [
                "Inventory presence does not establish provider access or cloud readiness.",
                "The probe forces one tool; semantic tool selection remains unverified.",
                "Native memory is process-local; this is not production session authentication.",
                "A keyless search does not establish credits or future availability.",
                "No GCP project inspection, account change, API enablement, or deployment.",
                "Unreported or interrupted call usage is unavailable, not zero cost.",
                "Remote payload limits are checked after receipt; transport buffers may be larger.",
            ],
        }
        with reserve_output(root, args.output) as stream:
            for probe, requested in (("tavily", args.tavily), ("openai", args.openai)):
                if requested:
                    try:
                        result = run_probe(root, probe, settings)
                    except Exception as error:
                        result = failed_result(probe, failure_code(error))
                    cast(list[dict[str, Any]], report["checks"]).append(result)
            if any(result["status"] != "passed" for result in report["checks"]):
                report["status"] = "incomplete"
            safe_payload(report)
            serialized = json.dumps(report, indent=2, ensure_ascii=True, sort_keys=True) + "\n"
            if len(serialized) > MAX_REPORT_BYTES:
                raise ValueError("Evidence exceeds the report size limit.")
            if any(
                secret and secret in serialized
                for secret in (settings.openai_key, settings.tavily_key)
            ):
                raise ValueError("Evidence contains a credential.")
            stream.write(serialized)
            stream.flush()
            os.fsync(stream.fileno())
        print(json.dumps({"status": report["status"], "report": args.output}))
        return 0 if report["status"] == "passed" else 2
    except Exception as error:
        print(json.dumps({"status": "failed", "error_code": failure_code(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
