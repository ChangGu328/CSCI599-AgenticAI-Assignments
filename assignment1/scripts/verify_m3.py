"""Explicit bounded M3 protocol or localhost checks with sanitized evidence.

Select exactly one of --offline, --online, or --http and a new evidence path.
Offline discovers and invokes two local production MCP servers. Online adds one
Tavily search without a model. HTTP permits three production chats, each bounded
by four model calls. These modes are never selected by ordinary tests.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TextIO, cast
from uuid import uuid4

import httpx
import psutil

from scripts.compatibility import failure_code, require_cleanup_support, stop_worker
from scripts.verify_m2 import (
    MAX_LOG_BYTES,
    MAX_REPORT_BYTES,
    MAX_RESPONSE_BYTES,
    ProbeState,
    read_reply,
    result,
    timeout_remaining,
    unused_port,
)
from scripts.verify_m2 import (
    child_environment as m2_environment,
)
from scripts.verify_m2 import (
    identities as m2_identities,
)
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
Mode = Literal["offline", "online", "http"]
OUTPUT_PATTERN = re.compile(r"planning/evidence/m3-[A-Za-z0-9_-]{1,100}\.json")
TIMEOUTS: dict[Mode, float] = {"offline": 90.0, "online": 150.0, "http": 360.0}
MAX_CHAT_REQUESTS = 3
MAX_MODEL_CALLS_PER_CHAT = 4
EXPECTED_TOOLS = {
    "filesystem_read_text_file",
    "resources_search_resources",
    "resources_get_resource",
}
TAVILY_QUERY = "LangGraph official documentation memory checkpointer"


def validate_output(root: Path, name: str) -> Path:
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new assignment-relative M3 evidence path.")
    root = root.resolve(strict=True)
    for directory in (root / "planning", root / "planning/evidence"):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Evidence directories must exist without symlinks.")
    target = root / name
    if target.exists() or target.is_symlink():
        raise ValueError("Evidence must never replace an existing path.")
    return target


def reserve_output(root: Path, name: str) -> TextIO:
    descriptor = os.open(
        validate_output(root, name),
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    return os.fdopen(descriptor, "w", encoding="ascii")


def child_environment(
    environment: Mapping[str, str], home: str, mode: Mode, port: int = 1
) -> dict[str, str]:
    child = m2_environment(environment, home, port)
    child.update(
        {
            "A1_MCP_MODE": "local" if mode == "offline" else "all",
            "A1_MAX_MODEL_CALLS": str(MAX_MODEL_CALLS_PER_CHAT),
            "A1_MAX_TOOL_CALLS": "3",
            "A1_MAX_OUTPUT_TOKENS": "512",
            "A1_REQUEST_TIMEOUT_SECONDS": "90",
        }
    )
    if mode != "http":
        child.pop("OPENAI_API_KEY", None)
        child.pop("OPENAI_MODEL", None)
    if mode != "offline" and "TAVILY_API_KEY" in environment:
        child["TAVILY_API_KEY"] = environment["TAVILY_API_KEY"]
    return child


def identities(root: Path) -> dict[str, object]:
    identity = m2_identities(root)
    hashes = cast(dict[str, str], identity["source_sha256"])
    paths = [root / "scripts/verify_m3.py", *sorted((root / "mcp_servers").rglob("*.py"))]
    paths.extend(sorted((root / "data").rglob("*.json")))
    paths.extend(sorted((root / "data/notes").glob("*.md")))
    for path in paths:
        if path.is_file() and not path.is_symlink():
            hashes[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    installed = cast(dict[str, str | None], identity["versions"])
    for package in (
        "langchain",
        "langchain-core",
        "mcp",
        "fastmcp",
        "jsonschema",
        "httpx2",
        "pydantic",
        "psutil",
    ):
        try:
            installed[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            installed[package] = None
    installed["node"] = None
    node = shutil.which("node")
    if node:
        try:
            completed = subprocess.run(
                [node, "--version"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
                env={"PATH": os.defpath},
            )
            value = completed.stdout.strip()
            if completed.returncode == 0 and re.fullmatch(
                r"v[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", value
            ):
                installed["node"] = value
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    for package in ("@modelcontextprotocol/server-filesystem", "@modelcontextprotocol/sdk"):
        path = root / "node_modules" / package / "package.json"
        installed[package] = None
        try:
            if not path.is_symlink() and path.stat().st_size <= 65_536:
                metadata: Any = json.loads(path.read_text(encoding="utf-8"))
                version = metadata.get("version") if isinstance(metadata, dict) else None
                if isinstance(version, str) and re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,63}", version):
                    installed[package] = version
        except (OSError, ValueError):
            pass
    identity["transport"] = (
        "Local MCP uses stdio; Tavily uses Streamable HTTP. HTTP mode also uses IPv4 loopback."
    )
    return identity


def base_report(root: Path, mode: Mode) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M3",
        "mode": mode,
        "status": "failed",
        "identities": identities(root),
        "checks": [],
        "direct_search_limit": 1 if mode == "online" else 0,
        "direct_searches_started": 0,
        "chat_request_limit": MAX_CHAT_REQUESTS if mode == "http" else 0,
        "chat_requests_started": 0,
        "model_call_limit_per_chat": MAX_MODEL_CALLS_PER_CHAT if mode == "http" else 0,
        "cleanup_verified": False,
        "limitations": [
            "This is native local verification; no container or cloud action occurs.",
            "Tool and model output is transient; evidence contains only reviewed metadata.",
            "Protocol integration and bounded smoke checks do not establish full "
            "M4 behavior coverage.",
            "Provider failures may leave charged usage unknown; "
            "this probe never retries a paid call.",
        ],
    }


def read_fixture(root: Path) -> tuple[Path, str, dict[str, Any]]:
    notes = sorted((root / "data/notes").glob("*.md"))
    if not notes or notes[0].is_symlink():
        raise ValueError("The public note fixture is unavailable.")
    note = notes[0]
    content = note.read_text(encoding="ascii")
    if not content.strip() or len(content.encode()) > 16_384:
        raise ValueError("The public note fixture is outside its bound.")
    data: object = json.loads((root / "data/resources.json").read_text(encoding="ascii"))
    rows = data.get("resources") if isinstance(data, dict) else data
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise ValueError("The public catalog fixture is invalid.")
    return note, content, rows[0]


async def run_protocol(root: Path, mode: Mode, report: dict[str, Any]) -> None:
    from app.mcp_gateway import open_gateway
    from app.settings import load_tavily_key

    note, note_content, row = read_fixture(root)
    key = None if mode == "offline" else load_tavily_key(root)
    if mode == "online" and key is None:
        raise ValueError("The online mode requires its search credential.")
    baseline = {p.pid for p in psutil.Process().children(recursive=True)}
    checks: list[dict[str, object]] = report["checks"]
    async with open_gateway(
        root, tavily_key=key, mode="local" if mode == "offline" else "all"
    ) as gateway:
        inventory = gateway.inventory()
        report["inventory"] = inventory
        names = {tool.name for tool in gateway.tools}
        expected = EXPECTED_TOOLS | ({"tavily_search"} if mode == "online" else set())
        checks.append(
            result("production_tools_list", names == expected, server_count=len(inventory))
        )
        outcome = await gateway.invoke("filesystem_read_text_file", {"path": note.name})
        checks.append(
            result(
                "filesystem_real_read",
                outcome.success and note_content.strip() in outcome.text,
                success=outcome.success,
                error_code=outcome.error_code,
                fixture_sha256=hashlib.sha256(note_content.encode()).hexdigest(),
            )
        )
        resource_id = str(row["id"])
        outcome = await gateway.invoke(
            "resources_search_resources", {"query": row["title"], "limit": 3}
        )
        payload = json.loads(outcome.text) if outcome.success else {}
        found = payload.get("resources", []) if isinstance(payload, dict) else []
        checks.append(
            result(
                "catalog_real_search",
                outcome.success
                and any(isinstance(item, dict) and item.get("id") == resource_id for item in found),
                success=outcome.success,
                error_code=outcome.error_code,
            )
        )
        outcome = await gateway.invoke("resources_get_resource", {"resource_id": resource_id})
        payload = json.loads(outcome.text) if outcome.success else {}
        checks.append(
            result(
                "catalog_real_get",
                outcome.success and isinstance(payload, dict) and payload.get("resource") == row,
                success=outcome.success,
                error_code=outcome.error_code,
            )
        )
        invalid_cases = (
            (
                "filesystem_traversal_rejected",
                "filesystem_read_text_file",
                {"path": "../.env"},
                "invalid_arguments",
            ),
            (
                "filesystem_write_unavailable",
                "filesystem_write_file",
                {"path": note.name, "content": "public probe"},
                "unknown_tool",
            ),
            (
                "catalog_extra_sql_rejected",
                "resources_search_resources",
                {"query": "public", "sql": "SELECT 1"},
                "invalid_arguments",
            ),
            (
                "catalog_limit_rejected",
                "resources_search_resources",
                {"query": "public", "limit": 0},
                "invalid_arguments",
            ),
        )
        for label, name, arguments, expected_error in invalid_cases:
            outcome = await gateway.invoke(name, arguments)
            checks.append(
                result(
                    label,
                    not outcome.success and outcome.error_code == expected_error,
                    error_code=outcome.error_code,
                )
            )
        if mode == "online":
            if not all(check["status"] == "passed" for check in checks):
                raise ValueError("Local integration failed before online verification.")
            report["direct_searches_started"] = 1
            outcome = await gateway.invoke(
                "tavily_search", {"query": TAVILY_QUERY, "max_results": 3}
            )
            payload = json.loads(outcome.text) if outcome.success else {}
            found = payload.get("results", []) if isinstance(payload, dict) else []
            checks.append(
                result(
                    "tavily_real_search",
                    outcome.success and isinstance(found, list) and 0 < len(found) <= 3,
                    result_count=len(found) if isinstance(found, list) else 0,
                    error_code=outcome.error_code,
                )
            )
    remaining = [p for p in psutil.Process().children(recursive=True) if p.pid not in baseline]
    report["cleanup_verified"] = not remaining
    checks.append(result("mcp_descendant_cleanup", not remaining))


def readiness(client: httpx.Client, process: subprocess.Popen[bytes], state: ProbeState) -> None:
    deadline = min(state.deadline, time.monotonic() + 35)
    while True:
        if process.poll() is not None:
            raise RuntimeError("The production service stopped before readiness.")
        try:
            reply = read_reply(client.get("/health", timeout=timeout_remaining(deadline, 1)))
            if reply.status != 200 or reply.payload != {
                "status": "ok",
                "stage": "M3",
                "instance_id": reply.instance_id,
            }:
                raise ValueError("The production readiness contract is invalid.")
            state.instance_id = reply.instance_id
            return
        except (httpx.ConnectError, httpx.TimeoutException):
            time.sleep(min(0.1, timeout_remaining(deadline)))


def bounded_chat(client: httpx.Client, state: ProbeState, query: str) -> tuple[bool, int]:
    if state.model_requests_started >= MAX_CHAT_REQUESTS:
        raise ValueError("The HTTP chat budget is exhausted.")
    state.model_requests_started += 1
    body = json.dumps({"query": query, "session_id": "m3-" + uuid4().hex}).encode()
    with client.stream(
        "POST",
        "/chat",
        content=body,
        headers={"Content-Type": "application/json"},
        timeout=timeout_remaining(state.deadline, 95),
    ) as response:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            timeout_remaining(state.deadline)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ValueError("The HTTP response exceeds its bound.")
            chunks.append(chunk)
        reply = read_reply(
            httpx.Response(response.status_code, headers=response.headers, content=b"".join(chunks))
        )
    if reply.instance_id != state.instance_id or reply.request_id in state.request_ids:
        raise ValueError("The response identity is inconsistent.")
    state.request_ids.append(reply.request_id)
    state.model_request_ids.append(reply.request_id)
    text = reply.payload.get("response")
    return reply.status == 200 and set(reply.payload) == {"response"} and isinstance(
        text, str
    ) and bool(text.strip()), reply.status


def runtime_tools(root: Path, state: ProbeState) -> list[dict[str, object]]:
    directory = root / ".artifacts/runtime-logs"
    if directory.is_symlink() or (root / ".artifacts").is_symlink():
        raise ValueError("Runtime log directories must not be symlinks.")
    records: dict[str, dict[str, object]] = {}
    size = 0
    for path in sorted(directory.glob("events.jsonl*")):
        if not re.fullmatch(r"events\.jsonl(?:\.[0-9]+)?", path.name):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Runtime evidence must be regular files.")
        size += path.stat().st_size
        if size > MAX_LOG_BYTES:
            raise ValueError("Runtime evidence exceeds its bound.")
        for line in path.read_text(encoding="ascii").splitlines():
            record: Any = json.loads(line)
            if (
                not isinstance(record, dict)
                or record.get("event") != "request_finished"
                or record.get("instance_id") != state.instance_id
            ):
                continue
            request_id = record.get("request_id")
            if isinstance(request_id, str) and request_id in state.model_request_ids:
                if request_id in records:
                    raise ValueError("Duplicate runtime evidence.")
                names = record.get("tool_names", [])
                if not isinstance(names, list) or not all(
                    isinstance(name, str) and name in EXPECTED_TOOLS | {"tavily_search"}
                    for name in names
                ):
                    raise ValueError("Invalid runtime tool metadata.")
                safe = {
                    name: record.get(name)
                    for name in (
                        "status_code",
                        "model_calls",
                        "tool_calls",
                        "input_tokens",
                        "output_tokens",
                    )
                }
                if any(
                    value is not None and (type(value) is not int or value < 0)
                    for value in safe.values()
                ):
                    raise ValueError("Invalid runtime usage metadata.")
                safe["tool_names"] = names
                records[request_id] = safe
    return [records[name] for name in state.model_request_ids if name in records]


def run_http(root: Path, environment: Mapping[str, str], report: dict[str, Any]) -> None:
    note, _, row = read_fixture(root)
    queries = (
        (
            "filesystem_http",
            "filesystem_read_text_file",
            f"Read the bundled note named {note.name} with the filesystem tool. "
            "State one concrete detail from it in one sentence.",
        ),
        (
            "catalog_http",
            "resources_get_resource",
            f"Look up catalog resource ID {row['id']} using the resource details tool. "
            "Return its title and URL.",
        ),
        (
            "search_http",
            "tavily_search",
            "Use web search to find the official LangGraph memory checkpointer documentation. "
            "Include one source URL in a short English answer.",
        ),
    )
    state = ProbeState(time.monotonic() + TIMEOUTS["http"])
    checks: list[dict[str, object]] = report["checks"]
    process: subprocess.Popen[bytes] | None = None
    with tempfile.TemporaryDirectory(prefix="a1-m3-http-home-") as home:
        try:
            port = unused_port()
            process = subprocess.Popen(
                [sys.executable, "main.py"],
                cwd=root,
                env=child_environment(environment, home, "http", port),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
            )
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False
            ) as client:
                readiness(client, process, state)
                checks.append(result("production_http_readiness", True))
                for label, _, query in queries:
                    passed, status = bounded_chat(client, state, query)
                    checks.append(result(label, passed, status_code=status))
                    if not passed:
                        break
        finally:
            report["chat_requests_started"] = state.model_requests_started
            if process is not None:
                stop_worker(process)
                report["cleanup_verified"] = True
    usage = runtime_tools(root, state)
    report["runtime_usage"] = usage
    checks.append(
        result(
            "runtime_tools_correlated",
            len(usage) == MAX_CHAT_REQUESTS
            and all(
                expected in cast(list[str], record["tool_names"])
                and type(record.get("model_calls")) is int
                and 1 <= cast(int, record["model_calls"]) <= MAX_MODEL_CALLS_PER_CHAT
                for (_, expected, _), record in zip(queries, usage, strict=False)
            ),
        )
    )


def run_worker(root: Path, environment: Mapping[str, str], mode: Mode) -> dict[str, Any]:
    report = base_report(root, mode)
    try:
        require_cleanup_support()
        if mode == "http":
            run_http(root, environment, report)
        else:
            asyncio.run(run_protocol(root, mode, report))
    except Exception as error:
        report["checks"].append(result("worker_execution", False, error_code=failure_code(error)))
    if (
        report["cleanup_verified"]
        and report["checks"]
        and all(item["status"] == "passed" for item in report["checks"])
    ):
        report["status"] = "passed"
    safe_payload(report)
    return report


def cleanup_descendants(owned: list[psutil.Process]) -> None:
    failed = False
    for process in reversed(owned):
        try:
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                process.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error:
            failed = True
    _, live = psutil.wait_procs(owned, timeout=2)
    for process in live:
        try:
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                failed = True
        except psutil.NoSuchProcess:
            pass
    if failed:
        raise RuntimeError("Owned process cleanup could not be verified.")


def run_probe(root: Path, environment: Mapping[str, str], mode: Mode) -> dict[str, Any]:
    require_cleanup_support()
    command = (
        "import json, os, sys; from pathlib import Path; "
        "from scripts.verify_m3 import run_worker; "
        "report = run_worker(Path.cwd(), os.environ, sys.argv[1]); "
        "print(json.dumps(report, sort_keys=True)); "
        "raise SystemExit(0 if report['status'] == 'passed' else 1)"
    )
    report = base_report(root, mode)
    owned: dict[tuple[int, float], psutil.Process] = {}
    with tempfile.TemporaryDirectory(prefix="a1-m3-supervisor-home-") as home:
        process = subprocess.Popen(
            [sys.executable, "-c", command, mode],
            cwd=root,
            env=child_environment(environment, home, mode),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
        try:
            deadline = time.monotonic() + TIMEOUTS[mode]
            while True:
                try:
                    for descendant in psutil.Process(process.pid).children(recursive=True):
                        owned[(descendant.pid, descendant.create_time())] = descendant
                except psutil.NoSuchProcess:
                    pass
                try:
                    output, _ = process.communicate(timeout=timeout_remaining(deadline, 0.1))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if len(output) > MAX_REPORT_BYTES or process.returncode not in (0, 1):
                raise ValueError("The isolated report is invalid.")
            parsed: Any = json.loads(output)
            if (
                not isinstance(parsed, dict)
                or parsed.get("schema_version") != 1
                or parsed.get("milestone") != "M3"
                or parsed.get("mode") != mode
                or parsed.get("status") not in ("passed", "failed")
                or (parsed["status"] == "passed") != (process.returncode == 0)
            ):
                raise ValueError("The isolated report contract is invalid.")
            safe_payload(parsed)
            report = parsed
        except Exception as error:
            report["status"] = "failed"
            report["error_code"] = failure_code(error)
            report["direct_searches_started"] = None if mode == "online" else 0
            report["chat_requests_started"] = None if mode == "http" else 0
        finally:
            try:
                stop_worker(process)
                cleanup_descendants(list(owned.values()))
                report["supervisor_cleanup_verified"] = True
            except Exception:
                report["status"] = "failed"
                report["supervisor_cleanup_verified"] = False
                report["error_code"] = "cleanup_failed"
    report["supervisor_timeout_seconds"] = TIMEOUTS[mode]
    return report


def main(
    argv: list[str] | None = None,
    *,
    root: Path = ROOT,
    environment: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument(
        "--offline",
        action="store_const",
        dest="mode",
        const="offline",
        help="Verify two local production MCP servers without provider calls.",
    )
    modes.add_argument(
        "--online",
        action="store_const",
        dest="mode",
        const="online",
        help="Also authorize exactly one direct Tavily search; no model calls.",
    )
    modes.add_argument(
        "--http",
        action="store_const",
        dest="mode",
        const="http",
        help="Authorize at most three live chats and four model calls per chat.",
    )
    parser.add_argument(
        "--output", required=True, help="New planning/evidence/m3-<label>.json path."
    )
    args = parser.parse_args(argv)
    try:
        with reserve_output(root, args.output) as stream:
            try:
                report = run_probe(
                    root, os.environ if environment is None else environment, args.mode
                )
                safe_payload(report)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
                if len(content.encode("ascii")) > MAX_REPORT_BYTES:
                    raise ValueError("The report exceeds its size bound.")
            except Exception as error:
                report = {
                    "schema_version": 1,
                    "milestone": "M3",
                    "mode": args.mode,
                    "status": "failed",
                    "error_code": failure_code(error),
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                }
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        print(content, end="")
        return 0 if report["status"] == "passed" else 1
    except (OSError, ValueError):
        print("The M3 evidence path could not be reserved or written safely.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
