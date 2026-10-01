"""Explicit live localhost verification; sanitized evidence never contains chat text.

Run with --online --output planning/evidence/m2-http-<label>.json. The probe
starts the production entry point, performs at most six model requests without
retries, and stops its own process tree. Ordinary tests do not invoke this CLI.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO
from uuid import UUID, uuid4

import httpx

from scripts.compatibility import failure_code, require_cleanup_support, stop_worker
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATTERN = re.compile(r"planning/evidence/m2-http-[A-Za-z0-9_-]{1,100}\.json")
MODEL_PATTERN = re.compile(
    r"(?:gpt-[A-Za-z0-9][A-Za-z0-9._-]{0,95}|o[1-9][0-9]*(?:-[A-Za-z0-9._-]+)?)"
)
MAX_MODEL_REQUESTS = 6
READINESS_TIMEOUT_SECONDS = 20.0
HTTP_TIMEOUT_SECONDS = 65.0
WORKER_TIMEOUT_SECONDS = 420.0
MAX_REPORT_BYTES = 65_536
MAX_RESPONSE_BYTES = 65_536
MAX_LOG_BYTES = 8_388_608
PACKAGES = (
    "fastapi",
    "uvicorn",
    "httpx",
    "langgraph",
    "langgraph-checkpoint",
    "langchain-openai",
    "openai",
)


@dataclass(frozen=True)
class Reply:
    """Transient response text is intentionally omitted from its representation."""

    status: int
    request_id: str
    instance_id: str
    payload: dict[str, object] = field(repr=False)


@dataclass
class ProbeState:
    deadline: float
    instance_id: str = ""
    request_ids: list[str] = field(default_factory=list)
    model_request_ids: list[str] = field(default_factory=list)
    model_requests_started: int = 0


def result(name: str, passed: bool, **details: object) -> dict[str, object]:
    return {"name": name, "status": "passed" if passed else "failed", "details": details}


def validate_output(root: Path, name: str) -> Path:
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new assignment-relative M2 HTTP evidence path.")
    root = root.resolve(strict=True)
    for directory in (root / "planning", root / "planning/evidence"):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Evidence directories must exist without symlinks.")
    target = root / name
    if target.exists() or target.is_symlink():
        raise ValueError("Evidence must never replace an existing path.")
    return target


def reserve_output(root: Path, name: str) -> TextIO:
    target = validate_output(root, name)
    descriptor = os.open(
        target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600
    )
    return os.fdopen(descriptor, "w", encoding="ascii")


def child_environment(environment: Mapping[str, str], home: str, port: int) -> dict[str, str]:
    """Allow only essential runtime settings and explicitly selected model inputs.

    The production settings loader may read its own ignored .env. This probe
    neither reads that file nor inherits tracing, proxy, cloud, or debug settings.
    """
    if not 1 <= port <= 65535:
        raise ValueError("The localhost port is invalid.")
    child = {
        "PATH": environment.get("PATH", os.defpath),
        "HOME": home,
        "TMPDIR": home,
        "TEMP": home,
        "TMP": home,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "HOST": "127.0.0.1",
        "A1_MCP_MODE": "off",
        "PORT": str(port),
        "A1_MAX_OUTPUT_TOKENS": "256",
        "A1_MODEL_TIMEOUT_SECONDS": "45",
        "A1_REQUEST_TIMEOUT_SECONDS": "60",
    }
    for name in ("SYSTEMROOT", "WINDIR", "PATHEXT", "OPENAI_API_KEY", "OPENAI_MODEL"):
        if name in environment:
            child[name] = environment[name]
    return child


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as stream:
        stream.bind(("127.0.0.1", 0))
        return int(stream.getsockname()[1])


def timeout_remaining(deadline: float, maximum: float = HTTP_TIMEOUT_SECONDS) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("The probe deadline expired.")
    return min(maximum, remaining)


def valid_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def read_reply(response: httpx.Response) -> Reply:
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise ValueError("The HTTP response exceeds the evidence processing bound.")
    payload: object = response.json()
    request_id = response.headers.get("x-request-id", "")
    instance_id = response.headers.get("x-instance-id", "")
    if not isinstance(payload, dict) or not valid_uuid(request_id) or not valid_uuid(instance_id):
        raise ValueError("The HTTP response contract is invalid.")
    return Reply(response.status_code, request_id, instance_id, payload)


def request(
    client: httpx.Client,
    state: ProbeState,
    *,
    body: bytes,
    content_type: str = "application/json",
    model_request: bool = False,
) -> Reply:
    if model_request:
        if state.model_requests_started >= MAX_MODEL_REQUESTS:
            raise ValueError("The model request budget is exhausted.")
        state.model_requests_started += 1
    with client.stream(
        "POST",
        "/chat",
        content=body,
        headers={"Content-Type": content_type},
        timeout=timeout_remaining(state.deadline),
    ) as response:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            timeout_remaining(state.deadline)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ValueError("The HTTP response exceeds the processing bound.")
            chunks.append(chunk)
        reply = read_reply(
            httpx.Response(response.status_code, headers=response.headers, content=b"".join(chunks))
        )
    if reply.instance_id != state.instance_id or reply.request_id in state.request_ids:
        raise ValueError("The HTTP response identity is inconsistent.")
    state.request_ids.append(reply.request_id)
    if model_request:
        state.model_request_ids.append(reply.request_id)
    return reply


def readiness(client: httpx.Client, process: subprocess.Popen[bytes], state: ProbeState) -> None:
    deadline = min(state.deadline, time.monotonic() + READINESS_TIMEOUT_SECONDS)
    while True:
        if process.poll() is not None:
            raise RuntimeError("The application stopped before readiness.")
        timeout = timeout_remaining(deadline, 1.0)
        try:
            response = client.get("/health", timeout=timeout)
            reply = read_reply(response)
            if reply.status != 200 or reply.payload != {
                "status": "ok",
                "instance_id": reply.instance_id,
                "tools": "disabled",
                "integrations": {},
            }:
                raise ValueError("The readiness response contract is invalid.")
            state.instance_id = reply.instance_id
            return
        except (httpx.ConnectError, httpx.TimeoutException):
            time.sleep(min(0.1, timeout_remaining(deadline)))


def validate_requests(client: httpx.Client, state: ProbeState) -> list[dict[str, object]]:
    cases = (
        ("empty_query", b'{"query":" ","session_id":"validation"}', "application/json", 422),
        ("missing_session", b'{"query":"public validation"}', "application/json", 422),
        ("wrong_field_type", b'{"query":42,"session_id":"validation"}', "application/json", 422),
        (
            "oversized_query",
            json.dumps({"query": "x" * 20_000, "session_id": "validation"}).encode(),
            "application/json",
            422,
        ),
        (
            "oversized_session",
            json.dumps({"query": "public validation", "session_id": "x" * 4096}).encode(),
            "application/json",
            422,
        ),
        ("body_limit", b"x" * 32_769, "application/json", 413),
        ("content_type", b"public validation", "text/plain", 415),
    )
    checks: list[dict[str, object]] = []
    for name, body, content_type, expected in cases:
        reply = request(client, state, body=body, content_type=content_type)
        error = reply.payload.get("error")
        valid_error = (
            set(reply.payload) == {"error"}
            and isinstance(error, dict)
            and set(error) == {"code", "message", "request_id"}
            and isinstance(error.get("code"), str)
            and bool(error["code"])
            and isinstance(error.get("message"), str)
            and bool(error["message"])
            and str(error["message"]).isascii()
            and error.get("request_id") == reply.request_id
        )
        checks.append(
            result(
                "validation_" + name,
                reply.status == expected and valid_error,
                status_code=reply.status,
                expected_status_code=expected,
            )
        )
    return checks


def model_checks(client: httpx.Client, state: ProbeState) -> list[dict[str, object]]:
    first, second = "public-" + uuid4().hex, "public-" + uuid4().hex
    sessions = [str(uuid4()) for _ in range(4)]
    cases = (
        (
            "session_a_store",
            sessions[0],
            f"Remember this public test marker for this session: {first}. "
            "Reply with that exact marker only.",
            first,
        ),
        (
            "session_b_store",
            sessions[1],
            f"Remember this public test marker for this session: {second}. "
            "Reply with that exact marker only.",
            second,
        ),
        (
            "session_a_recall",
            sessions[0],
            "Return only the exact public test marker I asked you to "
            "remember earlier in this session.",
            first,
        ),
        (
            "session_b_recall",
            sessions[1],
            "Return only the exact public test marker I asked you to "
            "remember earlier in this session.",
            second,
        ),
        (
            "new_session_isolation",
            sessions[2],
            "If I previously provided a public test marker in this session, "
            "return it. If I did not, return exactly NO_PRIOR_MARKER.",
            "NO_PRIOR_MARKER",
        ),
        (
            "general_no_tool_answer",
            sessions[3],
            "Explain what an HTTP request is in one short English sentence. "
            "Do not use external tools.",
            None,
        ),
    )
    checks: list[dict[str, object]] = []
    for name, session, query, expected in cases:
        reply = request(
            client,
            state,
            body=json.dumps({"query": query, "session_id": session}).encode(),
            model_request=True,
        )
        answer = reply.payload.get("response")
        shape_ok = (
            reply.status == 200
            and set(reply.payload) == {"response"}
            and isinstance(answer, str)
            and bool(answer.strip())
        )
        content_ok = isinstance(answer, str) and (
            (answer.strip() == expected)
            if expected
            else (len(answer.strip()) >= 10 and "HTTP" in answer.upper())
        )
        if name == "new_session_isolation":
            content_ok = (
                content_ok
                and isinstance(answer, str)
                and first not in answer
                and second not in answer
            )
        checks.append(
            result(
                name,
                shape_ok and content_ok,
                status_code=reply.status,
                exact_marker_match=content_ok if expected else None,
            )
        )
        if reply.status != 200:
            break
    return checks


def runtime_usage(root: Path, state: ProbeState) -> dict[str, object]:
    """Read only bounded local log files and whitelist aggregates for our requests."""
    directory = root / ".artifacts/runtime-logs"
    if directory.is_symlink() or (root / ".artifacts").is_symlink():
        raise ValueError("Runtime log directories must not be symlinks.")
    records: dict[str, dict[str, object]] = {}
    total_bytes = 0
    for path in sorted(directory.glob("events.jsonl*")):
        if not re.fullmatch(r"events\.jsonl(?:\.[0-9]+)?", path.name):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Runtime logs must be regular files.")
        total_bytes += path.stat().st_size
        if total_bytes > MAX_LOG_BYTES:
            raise ValueError("Runtime logs exceed the processing bound.")
        for line in path.read_text(encoding="ascii").splitlines():
            record: object = json.loads(line)
            if (
                not isinstance(record, dict)
                or record.get("event") != "request_finished"
                or record.get("instance_id") != state.instance_id
            ):
                continue
            request_id = record.get("request_id")
            if isinstance(request_id, str) and request_id in state.request_ids:
                if request_id in records:
                    raise ValueError("Duplicate request completion evidence.")
                records[request_id] = record
    model_records = [records[name] for name in state.model_request_ids if name in records]
    input_values = [item.get("input_tokens") for item in model_records]
    output_values = [item.get("output_tokens") for item in model_records]
    usage_known = len(model_records) == state.model_requests_started and all(
        type(value) is int and value >= 0 for value in input_values + output_values
    )
    model_values = {
        value
        for item in model_records
        if isinstance(value := item.get("model"), str) and MODEL_PATTERN.fullmatch(value)
    }
    model = next(iter(model_values)) if len(model_values) == 1 else None
    validation_records = [
        records[name]
        for name in state.request_ids
        if name not in state.model_request_ids and name in records
    ]
    return {
        "matched_request_count": len(records),
        "expected_request_count": len(state.request_ids),
        "matched_model_request_count": len(model_records),
        "usage_available": usage_known,
        "input_tokens": sum(value for value in input_values if type(value) is int)
        if usage_known
        else None,
        "output_tokens": sum(value for value in output_values if type(value) is int)
        if usage_known
        else None,
        "model": model,
        "all_tool_calls_zero": bool(records)
        and all(item.get("tool_calls") == 0 for item in records.values()),
        "validation_usage_zero": len(validation_records)
        == len(state.request_ids) - len(state.model_request_ids)
        and all(
            item.get("input_tokens") in (None, 0) and item.get("output_tokens") in (None, 0)
            for item in validation_records
        ),
        "source": "Instance and request identifiers matched against bounded local runtime logs.",
    }


def identities(root: Path) -> dict[str, object]:
    sources = [
        root / "main.py",
        root / "scripts/verify_m2.py",
        *sorted((root / "app").rglob("*.py")),
    ]
    hashes = {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sources
        if path.is_file()
    }
    locks = {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in ("uv.lock", "pyproject.toml", "package-lock.json")
        if (root / name).is_file()
    }
    installed: dict[str, str | None] = {"python": platform.python_version()}
    for package in PACKAGES:
        try:
            installed[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            installed[package] = None
    return {
        "source_sha256": hashes,
        "dependency_sha256": locks,
        "versions": installed,
        "entry_point": "main.py",
        "transport": "HTTP over IPv4 loopback",
    }


def run_local_probe(root: Path, environment: Mapping[str, str]) -> dict[str, object]:
    report: dict[str, object] = {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M2",
        "mode": "online_localhost_http",
        "status": "failed",
        "identities": identities(root),
        "checks": [],
        "model_requests_started": 0,
        "model_request_limit": MAX_MODEL_REQUESTS,
        "model_output_token_limit": 256,
        "model_sdk_retries": 0,
        "cleanup_verified": False,
        "limitations": [
            "This runs the native local production entry point; no container "
            "or cloud deployment is performed.",
            "Memory evidence is limited to one process lifetime and does not "
            "establish durable storage or authentication.",
            "M2 has no MCP tools. This probe does not establish MCP "
            "integration or semantic tool selection.",
            "Model requests can incur provider charges; token totals are "
            "observed usage, not a billing invoice.",
            "A response failure can leave provider usage unknown; requests "
            "are never retried by this probe.",
            "Exact marker checks test bounded recall and isolation, not "
            "arbitrary conversational quality.",
        ],
    }
    checks: list[dict[str, object]] = []
    state = ProbeState(time.monotonic() + WORKER_TIMEOUT_SECONDS)
    process: subprocess.Popen[bytes] | None = None
    try:
        require_cleanup_support()
        port = unused_port()
        with tempfile.TemporaryDirectory(prefix="a1-m2-http-home-") as home:
            try:
                process = subprocess.Popen(
                    [sys.executable, "main.py"],
                    cwd=root,
                    env=child_environment(environment, home, port),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=os.name == "posix",
                )
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False
                ) as client:
                    readiness(client, process, state)
                    checks.append(result("production_http_readiness", True))
                    checks.extend(validate_requests(client, state))
                    if not all(check["status"] == "passed" for check in checks):
                        raise ValueError("Input validation failed before model evaluation.")
                    checks.extend(model_checks(client, state))
            finally:
                if process is not None:
                    stop_worker(process)
                    report["cleanup_verified"] = True
    except Exception as error:
        checks.append(result("http_probe", False, error_code=failure_code(error)))
    report["model_requests_started"] = state.model_requests_started
    report["instance_id"] = state.instance_id or None
    if state.instance_id:
        try:
            usage = runtime_usage(root, state)
            report["runtime_usage"] = usage
            checks.append(
                result(
                    "runtime_evidence",
                    usage["matched_request_count"] == usage["expected_request_count"]
                    and usage["matched_model_request_count"] == state.model_requests_started
                    and usage["all_tool_calls_zero"] is True
                    and usage["validation_usage_zero"] is True,
                )
            )
        except Exception as error:
            checks.append(result("runtime_evidence", False, error_code=failure_code(error)))
    report["checks"] = checks
    if (
        state.model_requests_started == MAX_MODEL_REQUESTS
        and report["cleanup_verified"]
        and checks
        and all(item["status"] == "passed" for item in checks)
    ):
        report["status"] = "passed"
    safe_payload(report)
    return report


def run_probe(root: Path, environment: Mapping[str, str]) -> dict[str, object]:
    """Supervise all HTTP work with a real wall-clock deadline and tree cleanup."""
    require_cleanup_support()
    command = (
        "import json, os; from pathlib import Path; "
        "from scripts.verify_m2 import run_local_probe; "
        "report = run_local_probe(Path.cwd(), os.environ); "
        "print(json.dumps(report, sort_keys=True)); "
        "raise SystemExit(0 if report['status'] == 'passed' else 1)"
    )
    cleanup_verified = False
    error_code = "invalid_response"
    with tempfile.TemporaryDirectory(prefix="a1-m2-supervisor-home-") as home:
        process = subprocess.Popen(
            [sys.executable, "-c", command],
            cwd=root,
            env=child_environment(environment, home, 1),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name == "posix",
        )
        try:
            output, _ = process.communicate(timeout=WORKER_TIMEOUT_SECONDS)
            if len(output) > MAX_REPORT_BYTES or process.returncode not in (0, 1):
                raise ValueError("The isolated report is invalid.")
            parsed: object = json.loads(output)
            if (
                not isinstance(parsed, dict)
                or parsed.get("schema_version") != 1
                or parsed.get("mode") != "online_localhost_http"
                or parsed.get("status") not in ("passed", "failed")
                or (parsed["status"] == "passed") != (process.returncode == 0)
            ):
                raise ValueError("The isolated report contract is invalid.")
            safe_payload(parsed)
            parsed["supervisor_timeout_seconds"] = WORKER_TIMEOUT_SECONDS
            return parsed
        except Exception as error:
            error_code = failure_code(error)
        finally:
            stop_worker(process)
            cleanup_verified = True
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M2",
        "mode": "online_localhost_http",
        "status": "failed",
        "error_code": error_code,
        "identities": identities(root),
        "model_requests_started": None,
        "model_request_limit": MAX_MODEL_REQUESTS,
        "supervisor_timeout_seconds": WORKER_TIMEOUT_SECONDS,
        "cleanup_verified": cleanup_verified,
        "limitations": [
            "The worker did not produce valid final evidence; usage and completed checks "
            "remain unknown. No automatic retry is performed."
        ],
    }


def main(
    argv: list[str] | None = None,
    *,
    root: Path = ROOT,
    environment: Mapping[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--online",
        action="store_true",
        help="Authorize up to six live model requests through a new localhost service.",
    )
    parser.add_argument("--output", help="New planning/evidence/m2-http-<label>.json path.")
    args = parser.parse_args(argv)
    if not args.online or not args.output:
        parser.error("Both --online and --output are required; no model request was made.")
    try:
        with reserve_output(root, args.output) as stream:
            try:
                report = run_probe(root, os.environ if environment is None else environment)
                safe_payload(report)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
                if len(content.encode("ascii")) > MAX_REPORT_BYTES:
                    raise ValueError("The sanitized report exceeds its size limit.")
            except Exception as error:
                report = {
                    "schema_version": 1,
                    "milestone": "M2",
                    "mode": "online_localhost_http",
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
        print("The M2 evidence path could not be reserved or written safely.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
