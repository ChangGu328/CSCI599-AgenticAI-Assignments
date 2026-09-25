"""Bounded offline M1 checks using a real local MCP server and native graph state.

This is compatibility evidence, not a production agent or a model evaluation.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import operator
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, TypedDict
from uuid import uuid4

from scripts.workflow import contained_path, safe_payload, safe_text

if TYPE_CHECKING:
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    from langchain_core.runnables import RunnableConfig
    from langchain_core.tools import BaseTool

ROOT = Path(__file__).resolve().parents[1]
WORKER_TIMEOUT_SECONDS = 60
MCP_TIMEOUT_SECONDS = 20
MAX_REPORT_BYTES = 32_768
PACKAGES = (
    "langchain",
    "langchain-core",
    "langchain-openai",
    "langgraph",
    "langgraph-checkpoint",
    "mcp",
    "fastmcp",
    "openai",
    "fastapi",
    "pydantic",
    "psutil",
)


class Step(TypedDict):
    name: str
    status: str
    details: dict[str, object]


class ProbeReport(TypedDict):
    schema_version: int
    timestamp_utc: str
    milestone: str
    mode: str
    status: str
    versions: dict[str, str | None]
    source_sha256: str
    steps: list[Step]
    limitations: list[str]


class MemoryState(TypedDict):
    items: Annotated[list[str], operator.add]


@dataclass(frozen=True)
class FilesystemProbe:
    """Public fixture and its single allowed read tool; valid only inside context."""

    tool: BaseTool
    client: Client[StdioTransport]
    path: str
    marker: str
    discovery_count: int
    input_schema: dict[str, object]


def step(name: str, passed: bool, **details: object) -> Step:
    return {"name": name, "status": "passed" if passed else "failed", "details": details}


def failure_code(error: BaseException) -> str:
    """Never copy exception messages, URLs, paths, or remote payloads into evidence."""
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "timeout"
    if isinstance(error, (ImportError, FileNotFoundError)):
        return "missing_dependency"
    if isinstance(error, (ValueError, TypeError)):
        return "invalid_response"
    return "probe_failed"


def versions(root: Path) -> dict[str, str | None]:
    result: dict[str, str | None] = {"python": platform.python_version()}
    for package in PACKAGES:
        try:
            result[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            result[package] = None
    node = shutil.which("node")
    result["node"] = None
    if node:
        try:
            completed = subprocess.run(
                [node, "--version"], capture_output=True, check=True, timeout=3
            )
            value = completed.stdout.decode("ascii").strip()
            if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", value):
                result["node"] = value.removeprefix("v")
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    package_file = root / "node_modules/@modelcontextprotocol/server-filesystem/package.json"
    result["@modelcontextprotocol/server-filesystem"] = None
    try:
        package = json.loads(package_file.read_text(encoding="utf-8"))
        value = package.get("version")
        if isinstance(value, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
            result["@modelcontextprotocol/server-filesystem"] = value
    except (OSError, ValueError, AttributeError):
        pass
    safe_payload(result)
    return result


@asynccontextmanager
async def filesystem_probe_context(root: Path) -> AsyncIterator[FilesystemProbe]:
    """Start the pinned local server on a fresh public-only fixture directory.

    The upstream server also advertises write tools. This probe selects and calls
    only read_text_file; it does not claim production permission enforcement.
    """
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    from langchain.mcp import MCPAdapter

    node = shutil.which("node")
    server = root / "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js"
    if node is None or not server.is_file():
        raise FileNotFoundError("Install the locked local runtime dependencies first.")
    with (
        tempfile.TemporaryDirectory(prefix="a1-public-mcp-probe-") as temporary,
        open(os.devnull, "w", encoding="ascii") as server_log,
    ):
        directory = Path(temporary).resolve()
        marker = "public-fixture-" + uuid4().hex
        fixture = directory / "probe.txt"
        fixture.write_text(marker, encoding="ascii")
        fixture.chmod(0o444)
        transport = StdioTransport(
            command=node,
            args=[str(server), str(directory)],
            env={"HOME": str(directory)},
            cwd=str(directory),
            keep_alive=False,
            log_file=server_log,
        )
        async with Client(transport, timeout=10) as client:
            discovered = await client.list_tools()
            raw = next((tool for tool in discovered if tool.name == "read_text_file"), None)
            if raw is None:
                raise ValueError("The expected read tool was not discovered.")
            async with MCPAdapter(client) as adapter:
                converted = await adapter.list_tools()
                tool = next((item for item in converted if item.name == "read_text_file"), None)
                if tool is None:
                    raise ValueError("The adapter did not expose the expected read tool.")
                yield FilesystemProbe(
                    tool=tool,
                    client=client,
                    path=str(fixture),
                    marker=marker,
                    discovery_count=len(discovered),
                    input_schema=raw.input_schema,
                )


def content_text(value: object) -> str:
    """Accept the adapter's bounded text content without recording the content."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        blocks = [
            block.get("text", "")
            for block in value
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        if all(isinstance(block, str) for block in blocks):
            return "".join(blocks)
    raise ValueError("Unexpected adapter result shape.")


async def probe_mcp(root: Path) -> list[Step]:
    from jsonschema import validate

    async with asyncio.timeout(MCP_TIMEOUT_SECONDS), filesystem_probe_context(root) as fixture:
        arguments = {"path": fixture.path}
        validate(instance=arguments, schema=fixture.input_schema)
        raw = await fixture.client.call_tool("read_text_file", arguments)
        raw_text = "".join(item.text for item in raw.content if item.type == "text")
        converted = await fixture.tool.ainvoke(arguments)
        return [
            step(
                "mcp_tools_list",
                fixture.discovery_count > 0,
                discovered_tool_count=fixture.discovery_count,
                selected_tool="read_text_file",
                schema_validation="passed",
                transport="stdio",
            ),
            step(
                "mcp_tools_call",
                raw_text == fixture.marker,
                marker_match=raw_text == fixture.marker,
            ),
            step(
                "langchain_mcp_adapter_call",
                content_text(converted) == fixture.marker,
                marker_match=content_text(converted) == fixture.marker,
                selected_adapter_tools=["read_text_file"],
            ),
        ]


def identity_node(state: MemoryState) -> MemoryState:
    """Do no model work; preserve the graph reducer's stored public test state."""
    return {"items": []}


def probe_memory() -> list[Step]:
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(MemoryState)
    builder.add_node("identity", identity_node)
    builder.add_edge(START, "identity")
    builder.add_edge("identity", END)
    graph = builder.compile(checkpointer=InMemorySaver())
    first: RunnableConfig = {"configurable": {"thread_id": "offline-first"}}
    second: RunnableConfig = {"configurable": {"thread_id": "offline-second"}}
    marker_first, marker_second = "public-" + uuid4().hex, "public-" + uuid4().hex
    graph.invoke({"items": [marker_first]}, first)
    recalled = graph.invoke({"items": []}, first)
    separate = graph.invoke({"items": [marker_second]}, second)
    unchanged = graph.invoke({"items": []}, first)
    return [
        step(
            "native_same_thread_retention",
            recalled["items"] == [marker_first],
            checkpointer="langgraph.checkpoint.memory.InMemorySaver",
        ),
        step(
            "native_cross_thread_isolation",
            separate["items"] == [marker_second] and unchanged["items"] == [marker_first],
            distinct_threads=2,
        ),
    ]


def base_report(root: Path) -> ProbeReport:
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M1",
        "mode": "offline_compatibility_plumbing",
        "status": "failed",
        "versions": versions(root),
        "source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "steps": [],
        "limitations": [
            "No model, search provider, cloud service, or other remote API was called.",
            "Deterministic graph state checks do not establish model recall or agent behavior.",
            "The local server receives only a temporary directory with public synthetic data.",
            "Read-only tool selection does not establish production filesystem confinement.",
            "The checkpoint state is in memory and is lost when the worker process exits.",
        ],
    }


def worker_report(root: Path) -> ProbeReport:
    report = base_report(root)
    try:
        report["steps"].extend(asyncio.run(probe_mcp(root)))
    except Exception as error:
        report["steps"].append(step("mcp_compatibility", False, error_code=failure_code(error)))
    try:
        report["steps"].extend(probe_memory())
    except Exception as error:
        report["steps"].append(step("native_graph_memory", False, error_code=failure_code(error)))
    if report["steps"] and all(item["status"] == "passed" for item in report["steps"]):
        report["status"] = "passed"
    safe_payload(report)
    return report


def isolated_environment(home: str) -> dict[str, str]:
    """Do not inherit keys, dotenv configuration, cloud identity, or tracing settings."""
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": home,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "TMPDIR": home,
        "TEMP": home,
        "TMP": home,
    }
    for name in ("SYSTEMROOT", "WINDIR", "PATHEXT"):
        if name in os.environ:
            environment[name] = os.environ[name]
    return environment


def stop_worker(process: subprocess.Popen[bytes]) -> None:
    """Stop task descendants even when the MCP SDK creates a separate session.

    Suspend each parent before enumerating its children, closing the ordinary
    fork race. psutil's signal methods check process identity before acting, so
    a reused PID cannot cause this cleanup to target an unrelated process.
    """
    import psutil

    if process.poll() is not None:
        process.communicate(timeout=5)
        return
    owned: list[psutil.Process] = []
    cleanup_failed = False

    def suspend_tree(parent: psutil.Process) -> None:
        try:
            parent.suspend()
            owned.append(parent)
            children = parent.children()
        except psutil.NoSuchProcess:
            return
        for child in children:
            suspend_tree(child)

    try:
        suspend_tree(psutil.Process(process.pid))
    except psutil.NoSuchProcess:
        pass
    except (OSError, psutil.Error):
        cleanup_failed = True
    finally:
        for member in reversed(owned):
            try:
                member.kill()
            except psutil.NoSuchProcess:
                pass
            except (OSError, psutil.Error):
                cleanup_failed = True
        if process.poll() is None:
            process.kill()
    process.communicate(timeout=5)
    _, remaining = psutil.wait_procs(owned, timeout=2)
    for member in remaining:
        try:
            if member.is_running() and member.status() != psutil.STATUS_ZOMBIE:
                cleanup_failed = True
        except psutil.NoSuchProcess:
            pass
        except (OSError, psutil.Error):
            cleanup_failed = True
    if cleanup_failed:
        raise RuntimeError("Task descendant cleanup could not be verified.")


def require_cleanup_support() -> None:
    """Fail before spawning if reliable descendant cleanup is unavailable."""
    import psutil

    # Restricted hosts can permit spawning but deny descendant enumeration.
    # Discover that mismatch before creating a worker that cannot be managed.
    try:
        psutil.Process().children()
    except (OSError, psutil.Error):
        raise RuntimeError("Task descendant cleanup is unavailable on this host.") from None


def run_offline(root: Path) -> ProbeReport:
    """Bound imports, graph work, server cleanup, and telemetry to a clean worker."""
    require_cleanup_support()
    with tempfile.TemporaryDirectory(prefix="a1-offline-home-") as home:
        process = subprocess.Popen(
            [sys.executable, "-m", "scripts.compatibility", "--worker"],
            cwd=root,
            env=isolated_environment(home),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
        try:
            output, _ = process.communicate(timeout=WORKER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            stop_worker(process)
            report = base_report(root)
            report["steps"] = [step("isolated_worker", False, error_code="timeout")]
            return report
    try:
        if process.returncode not in (0, 1) or len(output) > MAX_REPORT_BYTES:
            raise ValueError("Invalid worker output.")
        parsed: ProbeReport = json.loads(output)
        safe_payload(parsed)
        if parsed["schema_version"] != 1 or parsed["mode"] != "offline_compatibility_plumbing":
            raise ValueError("Invalid worker report.")
        if (parsed["status"] == "passed") != (process.returncode == 0):
            raise ValueError("Inconsistent worker result.")
        return parsed
    except (ValueError, TypeError, KeyError):
        report = base_report(root)
        report["steps"] = [step("isolated_worker", False, error_code="invalid_response")]
        return report


def output_path(root: Path, name: str) -> Path:
    safe_text(name)
    if not re.fullmatch(r"planning/evidence/m1-offline-[A-Za-z0-9_-]+\.json", name):
        raise ValueError("Use a new planning/evidence/m1-offline-<label>.json path.")
    path = contained_path(root, name)
    if path.exists():
        raise ValueError("Evidence must never replace an existing file.")
    return path


def save_report(root: Path, name: str, report: ProbeReport) -> None:
    safe_payload(report)
    content = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if len(content.encode("ascii")) > MAX_REPORT_BYTES:
        raise ValueError("Report exceeds the evidence size limit.")
    target = output_path(root, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".m1-offline-{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="ascii") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--offline", action="store_true", help="Run actual local compatibility probes."
    )
    parser.add_argument("--output", help="New planning/evidence/m1-offline-<label>.json path.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGCHAIN_TRACING_V2"] = "false"
        report = worker_report(ROOT)
        print(json.dumps(report, sort_keys=True))
        return 0 if report["status"] == "passed" else 1
    if not args.offline:
        parser.error("Choose --offline; this utility performs no remote probes.")
    try:
        if args.output:
            output_path(ROOT, args.output)
        report = run_offline(ROOT)
        if args.output:
            save_report(ROOT, args.output, report)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["status"] == "passed" else 1
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        print(
            "Compatibility probe failed safely; no raw diagnostics were retained.", file=sys.stderr
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
