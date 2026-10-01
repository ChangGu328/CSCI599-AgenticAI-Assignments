"""Bounded native acceptance with explicit offline or live provider authorization.

Offline validates the public fixture, case plan, and execution controls only.
Online launches main.py with all MCP servers and exercises actual loopback HTTP.
No prompt, answer, session identifier, raw tool content, or credential is retained.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal, TextIO, cast
from uuid import uuid4

import httpx
import psutil

from scripts.compatibility import failure_code, require_cleanup_support, stop_worker
from scripts.verify_m2 import (
    MAX_LOG_BYTES,
    MAX_REPORT_BYTES,
    MAX_RESPONSE_BYTES,
    MODEL_PATTERN,
    ProbeState,
    Reply,
    read_reply,
    result,
    timeout_remaining,
    unused_port,
    validate_requests,
)
from scripts.verify_m3 import child_environment as m3_environment
from scripts.verify_m3 import cleanup_descendants
from scripts.verify_m3 import identities as m3_identities
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
Mode = Literal["offline", "online"]
OUTPUT_PATTERN = re.compile(r"planning/evidence/m5-native-[A-Za-z0-9_-]{1,79}-[0-9]{8}\.json")
MAX_CHAT_REQUESTS = 10
MAX_MODEL_CALLS = 4
MAX_TOOL_CALLS = 3
MAX_OUTPUT_TOKENS = 512
TIMEOUTS: dict[Mode, float] = {"offline": 30.0, "online": 900.0}
TOOLS = {
    "filesystem_read_text_file",
    "tavily_search",
    "weather_geocode_location",
    "weather_get_forecast",
}
NOTE = "http-validation.md"
QUOTE = "For an agent endpoint, reject invalid input before a paid model call."
RECALL_QUERY = "Return only the exact public test marker I asked you to remember earlier."
MAX_STDERR_BYTES = 2_000_000
CASE_ROUTES = {
    "no_tool_arithmetic": (),
    "filesystem_quotation": ("filesystem_read_text_file",),
    "official_search": ("tavily_search",),
    "weather_chain": ("weather_geocode_location", "weather_get_forecast"),
    "session_a_store": (),
    "session_b_store": (),
    "session_a_recall": (),
    "session_b_recall": (),
    "fresh_session_isolation": (),
    "prior_question_recall": (),
}
ONLINE_CHECKS = (
    "native_plan_and_controls",
    "production_http_readiness",
    "validation_empty_query",
    "validation_missing_session",
    "validation_wrong_field_type",
    "validation_oversized_query",
    "validation_oversized_session",
    "validation_body_limit",
    "validation_content_type",
    "prepaid_validation_usage_zero",
    *CASE_ROUTES,
    "production_graceful_shutdown",
    "native_runtime_evidence",
)


@dataclass(frozen=True)
class Case:
    name: str
    tools: tuple[str, ...]
    session: str = field(repr=False)
    query: str = field(repr=False)
    expected: str | None = field(default=None, repr=False)


def validate_output(root: Path, name: str) -> Path:
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new dated assignment-relative M5 native evidence path.")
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
    child = m3_environment(environment, home, "http", port)
    if mode == "offline":
        for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
            child.pop(name, None)
        child["A1_MCP_MODE"] = "off"
    return child


def plan(root: Path) -> list[Case]:
    note = root / "data/notes" / NOTE
    for path in (note, note.parent, note.parent.parent):
        if path.is_symlink():
            raise ValueError("The public fixture must not contain symlinks.")
    if not note.is_file() or note.stat().st_size > 16_384:
        raise ValueError("The public fixture is missing or exceeds its bound.")
    if QUOTE not in note.read_text(encoding="ascii"):
        raise ValueError("The expected public quotation is absent.")
    first, second = "public-" + uuid4().hex, "public-" + uuid4().hex
    sessions = ["m5-" + uuid4().hex for _ in range(7)]
    return [
        Case(
            "no_tool_arithmetic",
            (),
            sessions[0],
            "What is 19 plus 23? Return only the number.",
            "42",
        ),
        Case(
            "filesystem_quotation",
            ("filesystem_read_text_file",),
            sessions[1],
            "In the bundled note http-validation.md, quote the complete sentence explaining "
            "when an agent endpoint should reject invalid input. Include the filename.",
        ),
        Case(
            "official_search",
            ("tavily_search",),
            sessions[2],
            "Find the current official FastAPI documentation for request bodies using "
            "Pydantic models. Briefly describe it and cite the official HTTPS page.",
        ),
        Case(
            "weather_chain",
            ("weather_geocode_location", "weather_get_forecast"),
            sessions[3],
            "What are today's maximum and minimum temperatures in Lisbon, Portugal? "
            "Label the maximum and minimum in Celsius, give the local forecast date in "
            "YYYY-MM-DD format, and cite Open-Meteo with its source URL.",
        ),
        Case(
            "session_a_store",
            (),
            sessions[4],
            f"Remember this public test marker for this session: {first}. "
            "Reply with that exact marker only.",
            first,
        ),
        Case(
            "session_b_store",
            (),
            sessions[5],
            f"Remember this public test marker for this session: {second}. "
            "Reply with that exact marker only.",
            second,
        ),
        Case("session_a_recall", (), sessions[4], RECALL_QUERY, first),
        Case("session_b_recall", (), sessions[5], RECALL_QUERY, second),
        Case(
            "fresh_session_isolation",
            (),
            sessions[6],
            "If I previously provided a public test marker in this session, return it. "
            "If I did not, return exactly NO_PRIOR_MARKER.",
            "NO_PRIOR_MARKER",
        ),
        Case(
            "prior_question_recall",
            (),
            sessions[4],
            "What was my immediately preceding user message in this session? "
            "Return its exact wording only, without quotation marks.",
            RECALL_QUERY,
        ),
    ]


def identities(root: Path) -> dict[str, Any]:
    identity = m3_identities(root)
    hashes = cast(dict[str, str], identity["source_sha256"])
    for name in ("scripts/verify_m5.py", "scripts/compatibility.py", "scripts/workflow.py"):
        path = root / name
        if path.is_file() and not path.is_symlink():
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    identity["transport"] = "Production main.py HTTP over IPv4 loopback; A1_MCP_MODE=all."
    return identity


def base_report(mode: Mode) -> dict[str, Any]:
    online = mode == "online"
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M5",
        "mode": mode,
        "status": "failed",
        "checks": [],
        "chat_requests_started": 0,
        "chat_request_limit": MAX_CHAT_REQUESTS if online else 0,
        "invalid_request_limit": 7 if online else 0,
        "model_call_limit_per_chat": MAX_MODEL_CALLS if online else 0,
        "tool_call_limit_per_chat": MAX_TOOL_CALLS if online else 0,
        "model_output_token_limit": MAX_OUTPUT_TOKENS if online else 0,
        "maximum_model_calls": MAX_CHAT_REQUESTS * MAX_MODEL_CALLS if online else 0,
        "maximum_tool_attempts": MAX_CHAT_REQUESTS * MAX_TOOL_CALLS if online else 0,
        "maximum_configured_output_tokens": MAX_CHAT_REQUESTS * MAX_MODEL_CALLS * MAX_OUTPUT_TOKENS
        if online
        else 0,
        "model_sdk_retries": 0,
        "cleanup_verified": False,
        "limitations": [
            "Native acceptance starts production main.py; no container or cloud is tested.",
            "Offline validates fixtures and controls without MCP or provider startup.",
            "Online uses three real MCP servers; separate M4 evidence establishes grounding.",
            "Memory checks cover bounded recall and isolation within one process lifetime.",
            "Only metadata is retained; provider failures can leave usage unknown. No retries.",
        ],
    }


def bounded_reply(
    client: httpx.Client,
    state: ProbeState,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    maximum_timeout: float = 95,
) -> Reply:
    with client.stream(
        method,
        path,
        content=body,
        headers={"Content-Type": "application/json"},
        timeout=timeout_remaining(state.deadline, maximum_timeout),
    ) as response:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            timeout_remaining(state.deadline)
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise ValueError("The HTTP response exceeds its processing bound.")
            chunks.append(chunk)
        return read_reply(
            httpx.Response(response.status_code, headers=response.headers, content=b"".join(chunks))
        )


def readiness(client: httpx.Client, process: subprocess.Popen[bytes], state: ProbeState) -> None:
    deadline = min(state.deadline, time.monotonic() + 40)
    while True:
        if process.poll() is not None:
            raise RuntimeError("The service stopped before readiness.")
        try:
            reply = bounded_reply(
                client, state, "GET", "/health", maximum_timeout=timeout_remaining(deadline, 1)
            )
            if reply.status != 200 or reply.payload != {
                "status": "ok",
                "instance_id": reply.instance_id,
                "tools": "enabled",
                "integrations": {
                    "filesystem": "available",
                    "open_meteo": "available",
                    "tavily": "available",
                },
            }:
                raise ValueError("The readiness contract is invalid.")
            state.instance_id = reply.instance_id
            return
        except (httpx.ConnectError, httpx.TimeoutException):
            time.sleep(min(0.1, timeout_remaining(deadline)))


def chat(client: httpx.Client, state: ProbeState, case: Case) -> dict[str, object]:
    if state.model_requests_started >= MAX_CHAT_REQUESTS:
        raise ValueError("The native chat budget is exhausted.")
    state.model_requests_started += 1
    reply = bounded_reply(
        client,
        state,
        "POST",
        "/chat",
        body=json.dumps(
            {
                "query": case.query,
                "session_id": case.session,
            }
        ).encode(),
    )
    if reply.instance_id != state.instance_id or reply.request_id in state.request_ids:
        raise ValueError("The HTTP response identity is inconsistent.")
    state.request_ids.append(reply.request_id)
    state.model_request_ids.append(reply.request_id)
    answer = reply.payload.get("response")
    shape = (
        reply.status == 200
        and set(reply.payload) == {"response"}
        and isinstance(answer, str)
        and bool(answer.strip())
    )
    content = False
    diagnostics = (
        {
            "weather_date_iso_present": False,
            "weather_celsius_present": False,
            "weather_source_present": False,
        }
        if case.name == "weather_chain"
        else {}
    )
    if isinstance(answer, str):
        if case.expected is not None:
            content = answer.strip() == case.expected
        elif case.name == "filesystem_quotation":
            content = QUOTE in answer and NOTE in answer
        elif case.name == "official_search":
            content = bool(re.search(r"https://fastapi\.tiangolo\.com/[^\s)\]>]+", answer))
        elif case.name == "weather_chain":
            diagnostics = {
                "weather_date_iso_present": bool(
                    re.search(r"\b20[0-9]{2}-[0-9]{2}-[0-9]{2}\b", answer)
                ),
                "weather_celsius_present": (
                    "celsius" in answer.lower()
                    or "\N{DEGREE SIGN}C" in answer
                    or "degrees C" in answer
                ),
                "weather_source_present": "open-meteo" in answer.lower(),
            }
            content = all(diagnostics.values())
    return result(
        case.name,
        shape and content,
        status_code=reply.status,
        response_contract_valid=shape,
        content_check_passed=content,
        **diagnostics,
    )


def valid_case_usage(record: Mapping[str, Any], name: str) -> bool:
    expected = CASE_ROUTES[name]
    return (
        record.get("status_code") == 200
        and record.get("tool_names") == list(expected)
        and type(record.get("tool_calls")) is int
        and record["tool_calls"] == len(expected)
        and type(record.get("model_calls")) is int
        and 1 + len(expected) <= record["model_calls"] <= MAX_MODEL_CALLS
        and record.get("all_tools_succeeded") is True
        and type(record.get("input_tokens")) is int
        and record["input_tokens"] >= 0
        and type(record.get("output_tokens")) is int
        and 0 <= record["output_tokens"] <= record["model_calls"] * MAX_OUTPUT_TOKENS
    )


def runtime_evidence(root: Path, state: ProbeState, cases: list[Case]) -> dict[str, Any]:
    """Correlate completion metadata with each HTTP result without retaining raw records."""
    directory = root / ".artifacts/runtime-logs"
    if directory.is_symlink() or directory.parent.is_symlink() or not directory.is_dir():
        raise ValueError("Runtime logs must be in the expected regular directory.")
    records: dict[str, dict[str, Any]] = {}
    total = 0
    for path in sorted(directory.glob("events.jsonl*")):
        if not re.fullmatch(r"events\.jsonl(?:\.[0-9]+)?", path.name):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Runtime log files must be regular.")
        if path.stat().st_size > MAX_LOG_BYTES - total:
            raise ValueError("Runtime log files exceed their processing bound.")
        with path.open("rb") as stream:
            raw = stream.read(MAX_LOG_BYTES - total + 1)
        total += len(raw)
        if total > MAX_LOG_BYTES:
            raise ValueError("A runtime log grew beyond its processing bound.")
        for line in raw.decode("ascii").splitlines():
            item: Any = json.loads(line)
            if (
                not isinstance(item, dict)
                or item.get("event") != "request_finished"
                or (item.get("instance_id") != state.instance_id)
            ):
                continue
            identifier = item.get("request_id")
            if not isinstance(identifier, str) or identifier not in state.request_ids:
                continue
            if identifier in records:
                raise ValueError("Duplicate request completion evidence.")
            for key in ("status_code", "model_calls", "tool_calls"):
                if type(item.get(key)) is not int or item[key] < 0:
                    raise ValueError("Invalid runtime count metadata.")
            for key in ("input_tokens", "output_tokens"):
                if item.get(key) is not None and (type(item[key]) is not int or item[key] < 0):
                    raise ValueError("Invalid runtime token metadata.")
            names, events = item.get("tool_names"), item.get("tool_events")
            if not isinstance(names, list) or not all(
                isinstance(x, str) and x in TOOLS for x in names
            ):
                raise ValueError("Invalid runtime tool names.")
            if (
                not isinstance(events, list)
                or len(events) != len(names)
                or not all(
                    isinstance(event, dict)
                    and event.get("name") == name
                    and type(event.get("success")) is bool
                    for name, event in zip(names, events, strict=True)
                )
            ):
                raise ValueError("Invalid runtime tool outcomes.")
            records[identifier] = {
                key: item.get(key)
                for key in (
                    "status_code",
                    "model_calls",
                    "tool_calls",
                    "input_tokens",
                    "output_tokens",
                )
            }
            records[identifier].update(
                tool_names=names,
                all_tools_succeeded=all(
                    event["success"] is True and event.get("error_code") is None for event in events
                ),
            )
            model = item.get("model")
            records[identifier]["model"] = (
                model if isinstance(model, str) and MODEL_PATTERN.fullmatch(model) else None
            )
    valid = [records[x] for x in state.model_request_ids if x in records]
    invalid = [
        records[x] for x in state.request_ids if x not in state.model_request_ids and x in records
    ]
    correlated: list[dict[str, Any]] = []
    for case, identifier in zip(cases, state.model_request_ids, strict=False):
        if identifier not in records:
            continue
        record = records[identifier]
        passed = valid_case_usage(record, case.name)
        correlated.append(
            {
                "name": case.name,
                "passed": passed,
                **{key: value for key, value in record.items() if key != "model"},
            }
        )
    usage_known = len(valid) == state.model_requests_started and all(
        type(item[key]) is int for item in valid for key in ("input_tokens", "output_tokens")
    )
    models = {item["model"] for item in valid}
    all_present = len(records) == len(state.request_ids)
    validation_zero = len(invalid) == 7 and all(
        item["status_code"] in (413, 415, 422)
        and item["model_calls"] == item["tool_calls"] == 0
        and item["tool_names"] == []
        and item["input_tokens"] in (None, 0)
        and item["output_tokens"] in (None, 0)
        for item in invalid
    )
    return {
        "matched_request_count": len(records),
        "expected_request_count": len(state.request_ids),
        "all_requests_correlated": all_present,
        "validation_usage_zero": validation_zero,
        "cases": correlated,
        "all_case_tools_correlated": len(correlated) == MAX_CHAT_REQUESTS
        and all(x["passed"] for x in correlated),
        "all_three_servers_used": set(name for item in valid for name in item["tool_names"])
        == TOOLS,
        "usage_available": usage_known,
        "model_calls": sum(item["model_calls"] for item in valid)
        if len(valid) == state.model_requests_started
        else None,
        "tool_calls": sum(item["tool_calls"] for item in valid)
        if len(valid) == state.model_requests_started
        else None,
        "input_tokens": sum(item["input_tokens"] for item in valid) if usage_known else None,
        "output_tokens": sum(item["output_tokens"] for item in valid) if usage_known else None,
        "model": next(iter(models)) if len(models) == 1 else None,
    }


def stop_service(process: subprocess.Popen[bytes], stderr: BinaryIO) -> bool:
    owned: list[psutil.Process] = []
    try:
        if process.poll() is None:
            owned = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        pass
    graceful = False
    try:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        stderr.seek(0)
        output = stderr.read(MAX_STDERR_BYTES + 1)
        graceful = (
            process.returncode in (0, -15)
            and len(output) <= MAX_STDERR_BYTES
            and b"Application shutdown complete." in output
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        stop_worker(process)
        cleanup_descendants(owned)
    return graceful


def run_online(root: Path, environment: Mapping[str, str], report: dict[str, Any]) -> None:
    cases = plan(root)
    state = ProbeState(time.monotonic() + TIMEOUTS["online"] - 25)
    process: subprocess.Popen[bytes] | None = None
    checks: list[dict[str, object]] = report["checks"]
    with (
        tempfile.TemporaryDirectory(prefix="a1-m5-service-home-") as home,
        tempfile.TemporaryFile() as stderr,
    ):
        try:
            port = unused_port()
            process = subprocess.Popen(
                [sys.executable, "main.py"],
                cwd=root,
                env=child_environment(environment, home, "online", port),
                stdout=subprocess.DEVNULL,
                stderr=stderr,
                start_new_session=os.name == "posix",
            )
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False
            ) as client:
                readiness(client, process, state)
                checks.append(result("production_http_readiness", True))
                checks.extend(validate_requests(client, state))
                if not all(item["status"] == "passed" for item in checks):
                    raise ValueError("Invalid requests were not rejected before paid work.")
                validation = runtime_evidence(root, state, cases)
                validation_passed = (
                    validation["all_requests_correlated"] is True
                    and validation["validation_usage_zero"] is True
                )
                checks.append(result("prepaid_validation_usage_zero", validation_passed))
                if not validation_passed:
                    raise ValueError("Invalid request metadata failed before valid chats.")
                for case in cases:
                    check = chat(client, state, case)
                    checks.append(check)
                    if check["status"] != "passed":
                        break
        finally:
            report["chat_requests_started"] = state.model_requests_started
            if process is not None:
                graceful = stop_service(process, stderr)
                report["cleanup_verified"] = True
                checks.append(result("production_graceful_shutdown", graceful))
            if state.instance_id:
                report["instance_id"] = state.instance_id
                evidence = runtime_evidence(root, state, cases)
                report["runtime_usage"] = evidence
                checks.append(
                    result(
                        "native_runtime_evidence",
                        all(
                            evidence[key] is True
                            for key in (
                                "all_requests_correlated",
                                "validation_usage_zero",
                                "all_case_tools_correlated",
                                "all_three_servers_used",
                                "usage_available",
                            )
                        ),
                    )
                )


def run_worker(root: Path, environment: Mapping[str, str], mode: Mode) -> dict[str, Any]:
    report = base_report(mode)
    try:
        cases = plan(root)
        report["identities"] = identities(root)
        controls = child_environment(environment, "/tmp/a1-m5-offline-control", mode)
        valid = (
            len(cases) == MAX_CHAT_REQUESTS
            and {case.name: case.tools for case in cases} == CASE_ROUTES
        )
        valid = valid and all(
            set(case.tools) <= TOOLS and len(case.tools) <= MAX_TOOL_CALLS for case in cases
        )
        valid = valid and all(
            controls[key] == value
            for key, value in {
                "A1_MAX_MODEL_CALLS": "4",
                "A1_MAX_TOOL_CALLS": "3",
                "A1_MAX_OUTPUT_TOKENS": "512",
                "A1_REQUEST_TIMEOUT_SECONDS": "90",
                "HOST": "127.0.0.1",
            }.items()
        )
        report["checks"].append(result("native_plan_and_controls", valid))
        if not valid:
            raise ValueError("The native case plan or runtime controls are invalid.")
        if mode == "online":
            require_cleanup_support()
            run_online(root, environment, report)
        else:
            report["cleanup_verified"] = True
    except Exception as error:
        report["checks"].append(result("worker_execution", False, error_code=failure_code(error)))
    if (
        report["cleanup_verified"]
        and report["checks"]
        and all(item["status"] == "passed" for item in report["checks"])
        and report["chat_requests_started"] == (MAX_CHAT_REQUESTS if mode == "online" else 0)
    ):
        report["status"] = "passed"
    safe_payload(report)
    return report


def validate_worker_report(value: object, mode: Mode, returncode: int | None) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 1
        or value.get("milestone") != "M5"
        or value.get("mode") != mode
        or value.get("status") not in ("passed", "failed")
        or returncode not in (0, 1)
        or (value["status"] == "passed") != (returncode == 0)
    ):
        raise ValueError("The isolated worker report contract is invalid.")
    if value["status"] == "passed":
        checks = value.get("checks")
        if (
            value.get("cleanup_verified") is not True
            or not isinstance(checks, list)
            or not checks
            or not all(isinstance(item, dict) and item.get("status") == "passed" for item in checks)
            or value.get("chat_requests_started") != (MAX_CHAT_REQUESTS if mode == "online" else 0)
        ):
            raise ValueError("The worker did not substantiate its passing result.")
        required_checks = ONLINE_CHECKS if mode == "online" else ("native_plan_and_controls",)
        if tuple(item.get("name") for item in checks) != required_checks:
            raise ValueError("The worker omitted or duplicated a required acceptance check.")
        if mode == "online":
            evidence = value.get("runtime_usage")
            if not isinstance(evidence, dict) or not all(
                evidence.get(key) is True
                for key in (
                    "all_requests_correlated",
                    "validation_usage_zero",
                    "all_case_tools_correlated",
                    "all_three_servers_used",
                    "usage_available",
                )
            ):
                raise ValueError("The worker omitted successful native runtime evidence.")
            rows = evidence.get("cases")
            if (
                evidence.get("matched_request_count") != 17
                or evidence.get("expected_request_count") != 17
                or not isinstance(rows, list)
                or len(rows) != MAX_CHAT_REQUESTS
                or not all(
                    isinstance(row, dict)
                    and row.get("name") == name
                    and row.get("passed") is True
                    and valid_case_usage(row, name)
                    for row, name in zip(rows, CASE_ROUTES, strict=True)
                )
                or not isinstance(evidence.get("model"), str)
                or not MODEL_PATTERN.fullmatch(evidence["model"])
                or not all(
                    type(evidence.get(key)) is int
                    and evidence[key] == sum(row[key] for row in rows)
                    for key in ("model_calls", "tool_calls", "input_tokens", "output_tokens")
                )
            ):
                raise ValueError("The worker supplied incomplete or inconsistent runtime totals.")
    safe_payload(value)
    return value


def run_probe(root: Path, environment: Mapping[str, str], mode: Mode) -> dict[str, Any]:
    plan(root)  # Reject broken public inputs before creating a worker or paid provider.
    require_cleanup_support()
    command = (
        "import json, os, sys; from pathlib import Path; "
        "from scripts.verify_m5 import run_worker; "
        "report = run_worker(Path.cwd(), os.environ, sys.argv[1]); "
        "print(json.dumps(report, sort_keys=True)); "
        "raise SystemExit(0 if report['status'] == 'passed' else 1)"
    )
    report = base_report(mode)
    owned: dict[tuple[int, float], psutil.Process] = {}
    with (
        tempfile.TemporaryDirectory(prefix="a1-m5-supervisor-home-") as home,
        tempfile.TemporaryFile() as output,
    ):
        process = subprocess.Popen(
            [sys.executable, "-c", command, mode],
            cwd=root,
            env=child_environment(environment, home, mode),
            stdout=output,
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
                if os.fstat(output.fileno()).st_size > MAX_REPORT_BYTES:
                    raise ValueError("The isolated report exceeds its size bound.")
                try:
                    process.wait(timeout=timeout_remaining(deadline, 0.1))
                    break
                except subprocess.TimeoutExpired:
                    continue
            output.seek(0)
            raw = output.read(MAX_REPORT_BYTES + 1)
            if len(raw) > MAX_REPORT_BYTES:
                raise ValueError("The isolated report exceeds its size bound.")
            report = validate_worker_report(json.loads(raw), mode, process.returncode)
        except Exception as error:
            report["status"] = "failed"
            report["error_code"] = failure_code(error)
            report["chat_requests_started"] = None if mode == "online" else 0
        finally:
            try:
                stop_worker(process)
                cleanup_descendants(list(owned.values()))
                report["supervisor_cleanup_verified"] = True
            except Exception:
                report.update(
                    status="failed", supervisor_cleanup_verified=False, error_code="cleanup_failed"
                )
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
    modes.add_argument("--offline", action="store_const", dest="mode", const="offline")
    modes.add_argument("--online", action="store_const", dest="mode", const="online")
    parser.add_argument(
        "--output",
        required=True,
        help="New planning/evidence/m5-native-<label>-YYYYMMDD.json path.",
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
                    raise ValueError("The sanitized report exceeds its size bound.")
            except Exception as error:
                report = base_report(args.mode)
                report["error_code"] = failure_code(error)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        print(content, end="")
        return 0 if report["status"] == "passed" else 1
    except (OSError, ValueError):
        print("The M5 evidence path could not be reserved or written safely.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
