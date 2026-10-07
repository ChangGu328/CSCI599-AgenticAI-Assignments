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
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal, TextIO, cast
from uuid import uuid4

import httpx
import psutil

from app.settings import load_settings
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
NOTE = "la-trip-itinerary.md"
QUOTE = "Each day stays in one city so its weather can be checked with one public city name."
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


def validate_output(root: Path, name: str, pattern: re.Pattern[str] = OUTPUT_PATTERN) -> Path:
    if not pattern.fullmatch(name):
        raise ValueError("Use a new dated assignment-relative M5 evidence path.")
    root = root.resolve(strict=True)
    for directory in (root / "planning", root / "planning/evidence"):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Evidence directories must exist without symlinks.")
    target = root / name
    if target.exists() or target.is_symlink():
        raise ValueError("Evidence must never replace an existing path.")
    return target


def reserve_output(root: Path, name: str, pattern: re.Pattern[str] = OUTPUT_PATTERN) -> TextIO:
    descriptor = os.open(
        validate_output(root, name, pattern),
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
            "In the bundled note la-trip-itinerary.md, quote the complete sentence explaining "
            "why each trip day stays in one city. Include the filename.",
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


def readiness(client: httpx.Client, alive: Callable[[], bool], state: ProbeState) -> None:
    deadline = min(state.deadline, time.monotonic() + 40)
    while True:
        if not alive():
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
        # A published container port can accept and drop connections before the service
        # listens (Docker Desktop's forwarder), so any transport error means "not yet".
        except httpx.TransportError:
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


def collapsed(names: object) -> list[object] | None:
    """Merge consecutive repeats of the same tool; production may repeat a call."""
    if not isinstance(names, list):
        return None
    return [name for index, name in enumerate(names) if index == 0 or names[index - 1] != name]


def valid_case_usage(
    record: Mapping[str, Any],
    name: str,
    limits: tuple[int, int | None] = (MAX_MODEL_CALLS, MAX_OUTPUT_TOKENS),
    *,
    exact_route: bool = True,
) -> bool:
    """Tool route and usage within the run's caps; production sets no output cap.

    Evaluation runs require the exact route. The live service has no tool budget, so
    there consecutive repeats of the expected tools are accepted (ADR 0025 revision).
    """
    expected = CASE_ROUTES[name]
    model_limit, output_limit = limits
    names = record.get("tool_names")
    route = names == list(expected) if exact_route else collapsed(names) == list(expected)
    return (
        record.get("status_code") == 200
        and route
        and type(record.get("tool_calls")) is int
        and isinstance(names, list)
        and record["tool_calls"] == len(names)
        and type(record.get("model_calls")) is int
        and 1 + len(expected) <= record["model_calls"] <= model_limit
        and record.get("all_tools_succeeded") is True
        and type(record.get("input_tokens")) is int
        and record["input_tokens"] >= 0
        and type(record.get("output_tokens")) is int
        and record["output_tokens"] >= 0
        and (
            output_limit is None or record["output_tokens"] <= record["model_calls"] * output_limit
        )
    )


def runtime_log_lines(root: Path) -> list[str]:
    """Read the native service's private metadata log files within their bound."""
    directory = root / ".artifacts/runtime-logs"
    if directory.is_symlink() or directory.parent.is_symlink() or not directory.is_dir():
        raise ValueError("Runtime logs must be in the expected regular directory.")
    lines: list[str] = []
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
        lines.extend(raw.decode("ascii").splitlines())
    return lines


def runtime_evidence(
    root: Path,
    state: ProbeState,
    cases: list[Case],
    lines: list[str] | None = None,
    limits: tuple[int, int | None] = (MAX_MODEL_CALLS, MAX_OUTPUT_TOKENS),
    *,
    exact_route: bool = True,
) -> dict[str, Any]:
    """Correlate completion metadata with each HTTP result without retaining raw records.

    Native runs read the private log files; container runs pass stdout metadata lines.
    """
    records: dict[str, dict[str, Any]] = {}
    for line in runtime_log_lines(root) if lines is None else lines:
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
        if not isinstance(names, list) or not all(isinstance(x, str) and x in TOOLS for x in names):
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
        passed = valid_case_usage(record, case.name, limits, exact_route=exact_route)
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
                running = process
                readiness(client, lambda: running.poll() is None, state)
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


# M5C container acceptance (ADR 0024). The same case plan and grading as the native
# run, against the built image; credentials reach Docker only as named variables.

ContainerMode = Literal["container", "container-smoke", "container-contract"]
CONTAINER_OUTPUT_PATTERN = re.compile(
    r"planning/evidence/m5c-container-[A-Za-z0-9_-]{1,79}-[0-9]{8}\.json"
)
IMAGE_PATTERN = re.compile(r"[a-z0-9][a-z0-9._/-]{0,127}(?::[A-Za-z0-9._-]{1,128})?")
CONTAINER_PORT = 9090  # Deliberately not the 8080 default (T-CONTAINER-01).
CONTAINER_USER = "10001:10001"
CONTAINER_UID = 10001
CONTAINER_TIMEOUT_SECONDS = 1200.0
DOCKER_TIMEOUT_SECONDS = 120.0
MAX_DOCKER_OUTPUT_BYTES = 8_000_000
BASE_IMAGES = {
    "UV_IMAGE": "ghcr.io/astral-sh/uv:0.12.18@sha256:"
    "3adc3706091ce7c2fe595e669628caedd6d951551b92b258b7e7dbe06d9440bc",
    "PYTHON_IMAGE": "python:3.13.15-slim@sha256:"
    "7c61056e61ac89e852de05f3dc6fa51a6dd2181797bceed46aa725dd7cb2cd3b",
    "NODE_IMAGE": "node:24.21.0-slim@sha256:"
    "0e0ff40c39bc087845bfb27465a0df4ea419520094bc35842ff83dd8cbe6f9b6",
}
REQUIRED_DOCKERIGNORE = (
    "**/.env",
    "**/.env.*",
    "**/.git/",
    "**/node_modules/",
    "**/.venv/",
    "**/.artifacts/",
    "planning/",
    "tests/",
)
IMAGE_INPUTS = (
    "Dockerfile",
    ".dockerignore",
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "package-lock.json",
    ".node-version",
    ".python-version",
    "main.py",
    "app",
    "data",
)
# Cloud Run-like limits plus a read-only root filesystem: only /tmp is writable.
HARDENING = (
    "--read-only",
    "--tmpfs",
    "/tmp:rw,size=64m",
    "--cap-drop",
    "ALL",
    "--security-opt",
    "no-new-privileges",
    "--memory",
    "1g",
    "--cpus",
    "1",
)
SYNTHETIC_OPENAI_KEY = "synthetic-offline-placeholder"
SYNTHETIC_TAVILY_KEY = "synthetic-invalid-credential-for-outage"
CONTRACT_CHECKS = ("dockerfile_contract",)
SMOKE_CHECKS = (
    "dockerfile_contract",
    "image_runtime_identity",
    "image_contents",
    "image_secret_exclusion",
    "offline_startup_without_downloads",
    "remote_outage_reported_without_503",
    "early_sigterm_terminates",
)
CONTAINER_CHECKS = (
    *SMOKE_CHECKS,
    *ONLINE_CHECKS[1:-2],
    "container_processes_non_root",
    "production_graceful_shutdown",
    "container_runtime_evidence",
)
IMAGE_PROBE = """
import importlib.util, json, os, pathlib, shutil, subprocess, sys
root = pathlib.Path("/app")
node = shutil.which("node")
version = ""
if node:
    version = subprocess.run(
        [node, "--version"], capture_output=True, text=True, timeout=10
    ).stdout.strip()
try:
    os.listdir("/root")
    root_readable = True
except PermissionError:
    root_readable = False
required = (
    "main.py", "app/api.py", "app/agent.py", "app/mcp_gateway.py", ".node-version",
    "node_modules/@modelcontextprotocol/server-filesystem/dist/index.js",
    "node_modules/open-meteo-mcp-server/dist/index.js",
)
excluded = (".env", "tests", "planning", "scripts", ".git", "README.md", "AGENTS.md")
protected = (".", "app", "app/agent.py", "data/notes", "node_modules", ".venv")
print(json.dumps({
    "uid": os.getuid(),
    "gid": os.getgid(),
    "python": sys.version.split()[0],
    "node": version,
    "node_pin": (root / ".node-version").read_text().strip(),
    "required_present": all((root / name).is_file() for name in required),
    "notes": sorted(path.name for path in (root / "data/notes").glob("*.md")),
    "excluded_absent": not any((root / name).exists() for name in excluded),
    "dev_packages_absent": not any(
        importlib.util.find_spec(name) for name in ("pytest", "mypy", "ruff", "pip_audit")
    ),
    "node_package_managers_absent": not any(
        shutil.which(name) for name in ("npm", "npx", "corepack", "uv")
    ),
    "python_pip_present": shutil.which("pip") is not None,
    "application_read_only": not any(os.access(root / name, os.W_OK) for name in protected),
    "root_home_unreadable": not root_readable,
    "tmp_writable": os.access("/tmp", os.W_OK),
}))
"""
HEALTH_PROBE = f"""
import json, urllib.error, urllib.request
try:
    reply = urllib.request.urlopen("http://127.0.0.1:{CONTAINER_PORT}/health", timeout=3)
    print(json.dumps({{"status": reply.status, "body": json.loads(reply.read())}}))
except urllib.error.HTTPError as error:
    print(json.dumps({{"status": error.code, "body": json.loads(error.read())}}))
"""


def dockerfile_contract(root: Path) -> dict[str, bool]:
    """Static image contract for CI: no Docker daemon, no build, no provider."""
    dockerfile = (root / "Dockerfile").read_text(encoding="ascii")
    ignore = set((root / ".dockerignore").read_text(encoding="ascii").splitlines())
    instructions = [
        line.strip()
        for line in dockerfile.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    starts = [index for index, line in enumerate(instructions) if line.startswith("FROM ")]
    runtime = instructions[starts[-1] :] if starts else []
    arguments = dict(
        line[4:].partition("=")[::2] for line in instructions if line.startswith("ARG ")
    )
    text = "\n".join(instructions)
    return {
        "multi_stage": len(starts) >= 3,
        "base_images_pinned_by_digest": arguments == BASE_IMAGES,
        "stages_use_pinned_arguments": bool(starts)
        and all(
            re.fullmatch(r"FROM \$\{(?:UV|PYTHON|NODE)_IMAGE\} AS [a-z-]+", instructions[index])
            for index in starts
        ),
        "runtime_on_python_slim": runtime[:1] == ["FROM ${PYTHON_IMAGE} AS runtime"],
        "non_root_numeric_user": [line for line in runtime if line.startswith("USER ")]
        == [f"USER {CONTAINER_USER}"],
        "exec_form_command": runtime[-1:] == ['CMD ["python", "main.py"]'],
        "init_entrypoint": [line for line in runtime if line.startswith("ENTRYPOINT ")]
        == ['ENTRYPOINT ["/usr/bin/tini", "--"]'],
        "locked_dependency_installs": "uv sync --locked --no-dev" in text
        and "npm ci --ignore-scripts --omit=dev" in text,
        "no_whole_context_copy": not any(re.match(r"COPY\s+\.\s", line) for line in instructions),
        "no_package_manager_in_runtime": not any(
            re.search(r"\b(?:npm|npx|apt-get|pip)\b", line) for line in runtime
        ),
        "no_credential_settings": not re.search(
            r"OPENAI_API_KEY|TAVILY_API_KEY|SECRET|TOKEN|PASSWORD", text
        ),
        "dockerignore_guards": all(rule in ignore for rule in REQUIRED_DOCKERIGNORE),
    }


def container_identities(root: Path) -> dict[str, Any]:
    """Build inputs and revision; the image ID identifies the built source."""
    names = (
        "Dockerfile",
        ".dockerignore",
        "uv.lock",
        "package-lock.json",
        ".node-version",
        ".python-version",
    )
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=False
    )
    # Only files the image copies; ledger records written during a run do not count.
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", *IMAGE_INPUTS],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    commit = revision.stdout.strip()
    return {
        "build_input_sha256": {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names
        },
        "git_commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None,
        "image_inputs_dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None,
        "base_images": dict(BASE_IMAGES),
    }


def docker_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Only what the Docker CLI needs to reach the daemon; never inherited credentials."""
    keep = (
        "PATH",
        "HOME",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_CERT_PATH",
        "DOCKER_TLS_VERIFY",
    )
    return {name: environment[name] for name in keep if name in environment}


def docker(
    arguments: list[str],
    environment: Mapping[str, str],
    *,
    timeout: float = DOCKER_TIMEOUT_SECONDS,
    check: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    executable = shutil.which("docker", path=environment.get("PATH"))
    if executable is None:
        raise RuntimeError("The Docker CLI is unavailable.")
    completed = subprocess.run(
        [executable, *arguments],
        env=dict(environment),
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if max(len(completed.stdout), len(completed.stderr)) > MAX_DOCKER_OUTPUT_BYTES:
        raise ValueError("Docker output exceeds its processing bound.")
    if check and completed.returncode != 0:
        raise RuntimeError("A Docker command failed.")
    return completed


def image_identity(image: str, environment: Mapping[str, str]) -> dict[str, Any]:
    raw: Any = json.loads(docker(["image", "inspect", image], environment).stdout)
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
        raise ValueError("The image inspection result is invalid.")
    item = raw[0]
    config = item.get("Config") or {}
    settings: dict[str, str] = {}
    for entry in config.get("Env") or []:
        name, _, value = str(entry).partition("=")
        if name in {"HOST", "A1_LOG_DESTINATION", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE"}:
            settings[name] = value
    return {
        "image_id": item.get("Id"),
        "architecture": item.get("Architecture"),
        "os": item.get("Os"),
        "size_bytes": item.get("Size"),
        "layers": len((item.get("RootFS") or {}).get("Layers") or []),
        "user": config.get("User"),
        "exposed_ports": sorted((config.get("ExposedPorts") or {}).keys()),
        "command": config.get("Cmd"),
        "entrypoint": config.get("Entrypoint"),
        "environment": settings,
    }


def image_checks(
    root: Path, image: str, environment: Mapping[str, str], identity: Mapping[str, Any]
) -> list[dict[str, object]]:
    """T-CONTAINER-02 and contents: identity, versions, files, and write protection."""
    probe: Any = json.loads(
        docker(
            [
                "run",
                "--rm",
                "--network",
                "none",
                "--entrypoint",
                "python",
                image,
                "-c",
                IMAGE_PROBE,
            ],
            environment,
        ).stdout
    )
    if not isinstance(probe, dict):
        raise ValueError("The image probe result is invalid.")
    node_pin = (root / ".node-version").read_text(encoding="ascii").strip()
    python_pin = (root / ".python-version").read_text(encoding="ascii").strip()
    notes = sorted(path.name for path in (root / "data/notes").glob("*.md"))
    settings = identity["environment"]
    runtime = (
        identity["user"] == CONTAINER_USER
        and identity["exposed_ports"] == ["8080/tcp"]
        and identity["command"] == ["python", "main.py"]
        and identity["entrypoint"] == ["/usr/bin/tini", "--"]
        and settings.get("HOST") == "0.0.0.0"
        and settings.get("A1_LOG_DESTINATION") == "stdout"
        and probe.get("uid") == CONTAINER_UID
        and probe.get("gid") == CONTAINER_UID
        and probe.get("node") == "v" + node_pin
        and probe.get("node_pin") == node_pin
        and probe.get("python") == python_pin
    )
    flags = (
        "required_present",
        "excluded_absent",
        "dev_packages_absent",
        "node_package_managers_absent",
        "application_read_only",
        "root_home_unreadable",
        "tmp_writable",
    )
    contents = all(probe.get(flag) is True for flag in flags) and probe.get("notes") == notes
    return [
        result(
            "image_runtime_identity",
            runtime,
            uid=probe.get("uid"),
            gid=probe.get("gid"),
            node=probe.get("node"),
            python=probe.get("python"),
        ),
        result(
            "image_contents",
            contents,
            notes=probe.get("notes"),
            python_pip_present=probe.get("python_pip_present"),
            **{flag: probe.get(flag) for flag in flags},
        ),
    ]


def scan_archive(stream: BinaryIO, secrets: list[str]) -> dict[str, int]:
    """Stream a filesystem tar; report counts only, never names of matches or values."""
    needles = [secret.encode() for secret in secrets if secret]
    overlap = max((len(needle) for needle in needles), default=1)
    summary = {"files_scanned": 0, "bytes_scanned": 0, "env_files": 0, "secret_matches": 0}
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for member in archive:
            base = member.name.rstrip("/").rsplit("/", 1)[-1]
            if base == ".env" or base.startswith(".env."):
                summary["env_files"] += 1
            if not member.isfile():
                continue
            summary["files_scanned"] += 1
            summary["bytes_scanned"] += member.size
            content = archive.extractfile(member)
            if content is None or not needles:
                continue
            tail = b""
            while chunk := content.read(1 << 20):
                window = tail + chunk
                if any(needle in window for needle in needles):
                    summary["secret_matches"] += 1
                    break
                tail = window[-overlap:]
    summary["secrets_checked"] = len(needles)
    return summary


def secret_scan(
    image: str, environment: Mapping[str, str], secrets: list[str]
) -> dict[str, object]:
    name = "a1-m5c-export-" + uuid4().hex[:12]
    docker(["create", "--name", name, image], environment)
    try:
        executable = shutil.which("docker", path=environment.get("PATH"))
        if executable is None:
            raise RuntimeError("The Docker CLI is unavailable.")
        exporter = subprocess.Popen(
            [executable, "export", name],
            env=dict(environment),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            if exporter.stdout is None:
                raise RuntimeError("The image export stream is unavailable.")
            summary = scan_archive(cast(BinaryIO, exporter.stdout), secrets)
            exporter.wait(timeout=DOCKER_TIMEOUT_SECONDS)
        finally:
            if exporter.poll() is None:
                exporter.kill()
                exporter.wait()
        if exporter.returncode != 0:
            raise RuntimeError("The image export failed.")
    finally:
        docker(["rm", "-f", name], environment, check=False)
    passed = summary["env_files"] == 0 and summary["secret_matches"] == 0
    return result("image_secret_exclusion", passed, **summary)


def container_state(name: str, environment: Mapping[str, str]) -> dict[str, Any]:
    raw: Any = json.loads(
        docker(["inspect", "--format", "{{json .State}}", name], environment).stdout
    )
    if not isinstance(raw, dict):
        raise ValueError("The container state is invalid.")
    return raw


def internal_health(
    name: str, environment: Mapping[str, str], deadline: float
) -> tuple[dict[str, Any], float]:
    """Poll /health from inside a container that has no published port."""
    started = time.monotonic()
    while time.monotonic() < deadline:
        if container_state(name, environment).get("Running") is not True:
            raise RuntimeError("The container stopped before readiness.")
        probe = docker(["exec", name, "python", "-c", HEALTH_PROBE], environment, check=False)
        if probe.returncode == 0:
            reply: Any = json.loads(probe.stdout)
            if isinstance(reply, dict) and isinstance(reply.get("body"), dict):
                return reply, time.monotonic() - started
        time.sleep(0.5)
    raise TimeoutError("The container did not become ready.")


def stop_container(name: str, environment: Mapping[str, str]) -> dict[str, object]:
    """SIGTERM with a 20-second grace period, then the exit and shutdown evidence."""
    started = time.monotonic()
    docker(["stop", "--time", "20", name], environment, timeout=60)
    elapsed = time.monotonic() - started
    state = container_state(name, environment)
    logs = docker(["logs", name], environment)
    return {
        "exit_code": state.get("ExitCode"),
        "oom_killed": state.get("OOMKilled"),
        "shutdown_seconds": round(elapsed, 1),
        "shutdown_message": b"Application shutdown complete." in logs.stderr,
    }


def graceful(stop: Mapping[str, object]) -> bool:
    """Uvicorn re-raises SIGTERM after a clean shutdown, so 143 with the message is graceful;
    137 means the grace period expired and SIGKILL followed."""
    seconds = stop["shutdown_seconds"]
    return (
        stop["exit_code"] in (0, 143)
        and stop["oom_killed"] is False
        and stop["shutdown_message"] is True
        and isinstance(seconds, float)
        and seconds < 20
    )


def started_container(
    image: str,
    environment: Mapping[str, str],
    settings: list[str],
    *,
    network: str | None,
    publish: bool = False,
) -> str:
    name = "a1-m5c-" + uuid4().hex[:12]
    arguments = ["run", "--detach", "--name", name, *HARDENING]
    if network is not None:
        arguments += ["--network", network]
    if publish:
        # A random host port on loopback only; the service itself binds 0.0.0.0.
        arguments += ["--publish", f"127.0.0.1::{CONTAINER_PORT}"]
    for setting in (f"PORT={CONTAINER_PORT}", *settings):
        arguments += ["--env", setting]
    docker([*arguments, image], environment)
    return name


def health_scenario(
    image: str,
    environment: Mapping[str, str],
    check: str,
    settings: list[str],
    network: str | None,
    expected: tuple[int, str, dict[str, str]],
) -> dict[str, object]:
    """Start with synthetic credentials only, read /health inside, then stop gracefully."""
    name = started_container(image, environment, settings, network=network)
    try:
        reply, seconds = internal_health(name, environment, time.monotonic() + 90)
        stop = stop_container(name, environment)
    finally:
        docker(["rm", "-f", name], environment, check=False)
    body = reply["body"]
    passed = (
        reply.get("status") == expected[0]
        and body.get("status") == expected[1]
        and body.get("integrations") == expected[2]
        and graceful(stop)
    )
    return result(
        check,
        passed,
        startup_seconds=round(seconds, 1),
        status_code=reply.get("status"),
        health_status=body.get("status"),
        integrations=body.get("integrations"),
        **stop,
    )


def offline_startup(image: str, environment: Mapping[str, str]) -> dict[str, object]:
    """T-CONTAINER-03: both stdio servers start with no network, so nothing downloads."""
    return health_scenario(
        image,
        environment,
        "offline_startup_without_downloads",
        ["A1_MCP_MODE=local", f"OPENAI_API_KEY={SYNTHETIC_OPENAI_KEY}"],
        "none",
        (200, "ok", {"filesystem": "available", "open_meteo": "available"}),
    )


def remote_outage(image: str, environment: Mapping[str, str]) -> dict[str, object]:
    """ADR 0023 in the image: a rejected Tavily credential is reported, not a 503."""
    return health_scenario(
        image,
        environment,
        "remote_outage_reported_without_503",
        [
            "A1_MCP_MODE=all",
            f"OPENAI_API_KEY={SYNTHETIC_OPENAI_KEY}",
            f"TAVILY_API_KEY={SYNTHETIC_TAVILY_KEY}",
        ],
        None,
        (
            200,
            "degraded",
            {"filesystem": "available", "open_meteo": "available", "tavily": "unavailable"},
        ),
    )


def early_sigterm(image: str, environment: Mapping[str, str]) -> dict[str, object]:
    """A SIGTERM during import must end the container promptly, never by SIGKILL."""
    name = started_container(
        image,
        environment,
        ["A1_MCP_MODE=local", f"OPENAI_API_KEY={SYNTHETIC_OPENAI_KEY}"],
        network="none",
    )
    try:
        time.sleep(0.3)
        started = time.monotonic()
        docker(["stop", "--time", "20", name], environment, timeout=60)
        elapsed = time.monotonic() - started
        state = container_state(name, environment)
    finally:
        docker(["rm", "-f", name], environment, check=False)
    passed = state.get("ExitCode") in (0, 143) and state.get("OOMKilled") is False and elapsed < 10
    return result(
        "early_sigterm_terminates",
        passed,
        exit_code=state.get("ExitCode"),
        stop_seconds=round(elapsed, 1),
    )


def online_settings() -> list[str]:
    """Evaluation caps as in the native run; credentials by name only, never values."""
    return [
        "A1_MCP_MODE=all",
        f"A1_MAX_MODEL_CALLS={MAX_MODEL_CALLS}",
        f"A1_MAX_TOOL_CALLS={MAX_TOOL_CALLS}",
        f"A1_MAX_OUTPUT_TOKENS={MAX_OUTPUT_TOKENS}",
        "A1_MODEL_TIMEOUT_SECONDS=45",
        "A1_REQUEST_TIMEOUT_SECONDS=90",
        "OPENAI_MODEL",
        "OPENAI_API_KEY",
        "TAVILY_API_KEY",
    ]


def parse_processes(text: str) -> dict[str, object]:
    # docker top requires a PID column: "UID PID ARGS".
    rows = [line.split(None, 2) for line in text.splitlines()[1:] if line.strip()]
    commands = [row[2] if len(row) == 3 else "" for row in rows]
    return {
        "process_count": len(rows),
        "all_non_root": bool(rows) and all(row[0] == str(CONTAINER_UID) for row in rows),
        "init_process": sum(command == "/usr/bin/tini -- python main.py" for command in commands)
        == 1,
        "python_service": sum(command == "python main.py" for command in commands) == 1,
        "filesystem_server": sum(
            "server-filesystem/dist/index.js" in command for command in commands
        )
        == 1,
        "weather_server": sum(
            "open-meteo-mcp-server/dist/index.js" in command for command in commands
        )
        == 1,
    }


def container_stdout(name: str, environment: Mapping[str, str]) -> list[str]:
    """Stdout carries only the allowlisted metadata records (A1_LOG_DESTINATION=stdout)."""
    return docker(["logs", name], environment).stdout.decode("ascii").splitlines()


def memory_usage(name: str, environment: Mapping[str, str]) -> str | None:
    usage = (
        docker(["stats", "--no-stream", "--format", "{{.MemUsage}}", name], environment)
        .stdout.decode("ascii")
        .strip()
    )
    return usage if re.fullmatch(r"[0-9.]+[KMG]i?B / [0-9.]+[KMG]i?B", usage) else None


def configured_credentials(root: Path, environment: Mapping[str, str]) -> dict[str, str]:
    settings = load_settings(root, environment)
    if settings.tavily_key is None:
        raise ValueError("Container acceptance requires a configured Tavily credential.")
    return {
        "OPENAI_API_KEY": settings.openai_key.get_secret_value(),
        "TAVILY_API_KEY": settings.tavily_key.get_secret_value(),
        "OPENAI_MODEL": settings.model,
    }


def run_container_online(
    root: Path,
    environment: Mapping[str, str],
    credentials: Mapping[str, str],
    image: str,
    report: dict[str, Any],
) -> None:
    cases = plan(root)
    state = ProbeState(time.monotonic() + CONTAINER_TIMEOUT_SECONDS - 120)
    checks: list[dict[str, object]] = report["checks"]
    # Values exist only in the Docker CLI's environment; arguments carry names.
    name = started_container(
        image, {**environment, **credentials}, online_settings(), network=None, publish=True
    )
    started = time.monotonic()
    try:
        mapping = docker(["port", name, f"{CONTAINER_PORT}/tcp"], environment)
        published = mapping.stdout.decode("ascii").split()
        host, _, port = (published[0] if published else "").rpartition(":")
        if host != "127.0.0.1" or not port.isdigit():
            raise ValueError("The container port was not published on loopback only.")
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False
        ) as client:
            readiness(
                client,
                lambda: container_state(name, environment).get("Running") is True,
                state,
            )
            report["startup_seconds"] = round(time.monotonic() - started, 1)
            checks.append(result("production_http_readiness", True))
            checks.extend(validate_requests(client, state))
            if not all(item["status"] == "passed" for item in checks):
                raise ValueError("Invalid requests were not rejected before paid work.")
            validation = runtime_evidence(root, state, cases, container_stdout(name, environment))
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
                    raise ValueError("A container acceptance chat failed.")
            report["memory_after_chats"] = memory_usage(name, environment)
            processes = parse_processes(
                docker(["top", name, "-eo", "uid,pid,args"], environment).stdout.decode("ascii")
            )
            checks.append(
                result(
                    "container_processes_non_root",
                    processes["process_count"] == 4
                    and all(
                        value is True for key, value in processes.items() if key != "process_count"
                    ),
                    **processes,
                )
            )
    finally:
        report["chat_requests_started"] = state.model_requests_started
        try:
            stop = stop_container(name, environment)
            checks.append(result("production_graceful_shutdown", graceful(stop), **stop))
            if state.instance_id:
                report["instance_id"] = state.instance_id
                evidence = runtime_evidence(root, state, cases, container_stdout(name, environment))
                report["runtime_usage"] = evidence
                checks.append(
                    result(
                        "container_runtime_evidence",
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
        finally:
            docker(["rm", "-f", name], environment, check=False)
            remaining = docker(["inspect", name], environment, check=False)
            report["cleanup_verified"] = remaining.returncode != 0


def container_report(mode: ContainerMode, image: str | None) -> dict[str, Any]:
    online = mode == "container"
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M5C",
        "mode": mode,
        "image_reference": image,
        "status": "failed",
        "checks": [],
        "chat_requests_started": 0,
        "chat_request_limit": MAX_CHAT_REQUESTS if online else 0,
        "invalid_request_limit": 7 if online else 0,
        "model_call_limit_per_chat": MAX_MODEL_CALLS if online else 0,
        "tool_call_limit_per_chat": MAX_TOOL_CALLS if online else 0,
        "model_output_token_limit": MAX_OUTPUT_TOKENS if online else 0,
        "model_sdk_retries": 0,
        "container_port": CONTAINER_PORT,
        "hardening": list(HARDENING) if mode != "container-contract" else [],
        "cleanup_verified": False,
        "limitations": [
            "The local Docker engine is not Cloud Run; M6 repeats live checks on the service.",
            "Behavior checks reuse the native M5 case plan; the M4 grounding grader runs "
            "in-process against the same frozen runtime, not the container.",
            "Only metadata and counts are retained; no prompt, answer, or credential.",
        ],
    }


def run_container_mode(
    root: Path, environment: Mapping[str, str], mode: ContainerMode, image: str | None
) -> dict[str, Any]:
    report = container_report(mode, image)
    checks: list[dict[str, object]] = report["checks"]
    try:
        contract = dockerfile_contract(root)
        report["dockerfile_contract"] = contract
        report["identities"] = container_identities(root)
        checks.append(result("dockerfile_contract", all(contract.values())))
        if mode == "container-contract":
            report["cleanup_verified"] = True
        else:
            if image is None or not IMAGE_PATTERN.fullmatch(image):
                raise ValueError("A valid local image reference is required.")
            docker_env = docker_environment(environment)
            credentials = configured_credentials(root, environment)
            identity = image_identity(image, docker_env)
            report["image"] = identity
            checks.extend(image_checks(root, image, docker_env, identity))
            checks.append(
                secret_scan(
                    image,
                    docker_env,
                    [credentials["OPENAI_API_KEY"], credentials["TAVILY_API_KEY"]],
                )
            )
            checks.append(offline_startup(image, docker_env))
            checks.append(remote_outage(image, docker_env))
            checks.append(early_sigterm(image, docker_env))
            if mode == "container-smoke":
                report["cleanup_verified"] = True
            else:
                if not all(item["status"] == "passed" for item in checks):
                    raise ValueError("Image checks failed before any paid request.")
                run_container_online(root, docker_env, credentials, image, report)
    except Exception as error:
        checks.append(result("container_execution", False, error_code=failure_code(error)))
    expected = {
        "container-contract": CONTRACT_CHECKS,
        "container-smoke": SMOKE_CHECKS,
        "container": CONTAINER_CHECKS,
    }[mode]
    if (
        tuple(item["name"] for item in checks) == expected
        and all(item["status"] == "passed" for item in checks)
        and report["cleanup_verified"] is True
        and report["chat_requests_started"] == (MAX_CHAT_REQUESTS if mode == "container" else 0)
    ):
        report["status"] = "passed"
    safe_payload(report)
    return report


# M6 live acceptance (ADR 0025): the same case plan against the public Cloud Run URL,
# unauthenticated, with request metadata read back from Cloud Logging.

LIVE_OUTPUT_PATTERN = re.compile(r"planning/evidence/m6-live-[A-Za-z0-9_-]{1,79}-[0-9]{8}\.json")
LIVE_URL_PATTERN = re.compile(r"https://[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})*\.run\.app")
LIVE_SERVICE = "csci599-a1"
LIVE_REGION = "us-west2"  # Los Angeles (ADR 0025 revision).
# Production sets no call or output budget (ADR 0020); bound the plan's model rounds only.
LIVE_LIMITS: tuple[int, int | None] = (8, None)
LIVE_LOG_WAIT_SECONDS = 120.0
UNFAMILIAR_CASES = (
    (
        "unfamiliar_concept",
        (),
        "In two sentences, what does a liveness probe do for a container service?",
    ),
    (
        "unfamiliar_trip_weather",
        ("filesystem_read_text_file", "weather_geocode_location", "weather_get_forecast"),
        "I start my bundled Los Angeles trip plan today. Which city is Day 1, and what is "
        "today's forecast high there? Include the source.",
    ),
    (
        "unfamiliar_weather",
        ("weather_geocode_location", "weather_get_forecast"),
        "What is today's forecast high temperature in Kyoto, Japan? Include the source.",
    ),
    (
        "unfamiliar_search",
        ("tavily_search",),
        "Find a current official web page that introduces the Model Context Protocol and "
        "give its exact URL.",
    ),
)
LIVE_CHECKS = (
    *ONLINE_CHECKS[1:-2],
    *(name for name, _, _ in UNFAMILIAR_CASES),
    "live_runtime_evidence",
)


def gcloud_environment(environment: Mapping[str, str]) -> dict[str, str]:
    """Only what gcloud needs to find its configuration; never provider credentials."""
    return {
        name: value
        for name, value in environment.items()
        if name in {"PATH", "HOME"} or name.startswith("CLOUDSDK_")
    }


def integral(value: Any) -> Any:
    """Cloud Logging may render JSON integers as floats; restore them for correlation."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: integral(item) for key, item in value.items()}
    if isinstance(value, list):
        return [integral(item) for item in value]
    return value


def cloud_log_lines(
    project: str,
    instance_id: str,
    since: str,
    environment: Mapping[str, str],
    expected: set[str],
) -> list[str]:
    """Read this instance's request records until every expected request ID is present."""
    executable = shutil.which("gcloud", path=environment.get("PATH"))
    if executable is None:
        raise RuntimeError("The gcloud CLI is unavailable.")
    query = (
        'resource.type="cloud_run_revision" '
        f'AND resource.labels.service_name="{LIVE_SERVICE}" '
        'AND jsonPayload.event="request_finished" '
        f'AND jsonPayload.instance_id="{instance_id}" '
        f'AND timestamp>="{since}"'
    )
    deadline = time.monotonic() + LIVE_LOG_WAIT_SECONDS
    while True:
        completed = subprocess.run(
            [executable, "logging", "read", query, "--project", project, "--format", "json"]
            + ["--limit", "500", "--order", "asc"],
            env=dict(environment),
            capture_output=True,
            timeout=90,
            check=False,
        )
        if completed.returncode != 0 or len(completed.stdout) > MAX_LOG_BYTES:
            raise RuntimeError("Cloud Logging could not be read within its bound.")
        entries: Any = json.loads(completed.stdout or b"[]")
        payloads = [
            integral(entry["jsonPayload"])
            for entry in entries
            if isinstance(entry, dict) and isinstance(entry.get("jsonPayload"), dict)
        ]
        found = {str(payload.get("request_id")) for payload in payloads}
        if expected <= found or time.monotonic() > deadline:
            return [json.dumps(payload) for payload in payloads]
        time.sleep(5)


def unfamiliar_evidence(lines: list[str], instance_id: str, rows: list[dict[str, Any]]) -> None:
    """Expected capability per question; extra tool calls are allowed, failures are not."""
    records = {}
    for line in lines:
        item: Any = json.loads(line)
        if isinstance(item, dict) and item.get("instance_id") == instance_id:
            records[item.get("request_id")] = item
    for row in rows:
        record = records.get(row["request_id"])
        names = record.get("tool_names") if record else None
        events = record.get("tool_events") if record else None
        row["correlated"] = record is not None
        row["tool_names"] = names if isinstance(names, list) else None
        row["model_calls"] = record.get("model_calls") if record else None
        row["input_tokens"] = record.get("input_tokens") if record else None
        row["output_tokens"] = record.get("output_tokens") if record else None
        row["passed"] = (
            record is not None
            and row["http_ok"] is True
            and isinstance(names, list)
            and set(row["expected_tools"]) <= set(names)
            and (row["expected_tools"] != [] or names == [])
            and isinstance(events, list)
            and all(isinstance(event, dict) and event.get("success") is True for event in events)
        )
        del row["request_id"]


def service_identity(
    project: str, environment: Mapping[str, str], region: str = LIVE_REGION
) -> dict[str, Any]:
    """Public deployment facts only; the revision's environment values are never read."""
    executable = shutil.which("gcloud", path=environment.get("PATH"))
    if executable is None:
        raise RuntimeError("The gcloud CLI is unavailable.")
    fields = (
        "status.url",
        "status.latestReadyRevisionName",
        "spec.template.spec.containers[0].image",
        "spec.template.spec.containers[0].resources.limits.memory",
        "spec.template.spec.containers[0].resources.limits.cpu",
        "spec.template.spec.containerConcurrency",
        "spec.template.spec.timeoutSeconds",
        'spec.template.metadata.annotations."autoscaling.knative.dev/maxScale"',
        "spec.template.spec.containers[0].livenessProbe.httpGet.path",
    )
    completed = subprocess.run(
        [executable, "run", "services", "describe", LIVE_SERVICE, "--project", project]
        + ["--region", region, "--format", "value(" + ",".join(fields) + ")"],
        env=dict(environment),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    values = completed.stdout.rstrip("\n").split("\t")
    if completed.returncode != 0 or len(values) != len(fields):
        raise RuntimeError("The Cloud Run service could not be described.")
    names = (
        "url",
        "revision",
        "image",
        "memory",
        "cpu",
        "concurrency",
        "timeout_seconds",
        "max_instances",
        "liveness_path",
    )
    return dict(zip(names, values, strict=True))


def live_report(url: str | None) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "milestone": "M6",
        "mode": "live",
        "url": url,
        "authentication": "none",
        "status": "failed",
        "checks": [],
        "chat_requests_started": 0,
        "chat_request_limit": MAX_CHAT_REQUESTS + len(UNFAMILIAR_CASES),
        "invalid_request_limit": 7,
        "model_call_limit_per_planned_chat": LIVE_LIMITS[0],
        "model_sdk_retries": 0,
        "cleanup_verified": True,
        "limitations": [
            "The live service runs production settings without call or output budgets.",
            "Unfamiliar questions check status, expected capability, and tool success, "
            "not answer quality in depth.",
            "Only metadata is retained; no prompt, answer, or credential.",
        ],
    }


def run_live(root: Path, environment: Mapping[str, str], url: str | None) -> dict[str, Any]:
    report = live_report(url)
    checks: list[dict[str, object]] = report["checks"]
    state = ProbeState(time.monotonic() + 1500)
    rows: list[dict[str, Any]] = []
    try:
        if url is None or not LIVE_URL_PATTERN.fullmatch(url):
            raise ValueError("Use the service's https://...run.app origin without a path.")
        project = environment.get("GCP_PROJECT_ID", "")
        if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
            raise ValueError("Set GCP_PROJECT_ID to the deployed project.")
        region = environment.get("GCP_REGION", "") or LIVE_REGION
        if not re.fullmatch(r"[a-z]+-[a-z]+[0-9]", region):
            raise ValueError("GCP_REGION must be a Cloud Run region such as us-west2.")
        cloud = gcloud_environment(environment)
        report["service"] = {"region": region, **service_identity(project, cloud, region)}
        cases = plan(root)
        since = datetime.now(UTC).isoformat()
        with httpx.Client(base_url=url, trust_env=False, follow_redirects=False) as client:
            started = time.monotonic()
            readiness(client, lambda: True, state)
            report["first_health_seconds"] = round(time.monotonic() - started, 2)
            checks.append(result("production_http_readiness", True))
            checks.extend(validate_requests(client, state))
            if not all(item["status"] == "passed" for item in checks):
                raise ValueError("Invalid requests were not rejected before paid work.")
            validation = runtime_evidence(
                root,
                state,
                cases,
                cloud_log_lines(project, state.instance_id, since, cloud, set(state.request_ids)),
                LIVE_LIMITS,
            )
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
                    raise ValueError("A live acceptance chat failed.")
            for name, tools, query in UNFAMILIAR_CASES:
                reply = bounded_reply(
                    client,
                    state,
                    "POST",
                    "/chat",
                    body=json.dumps({"query": query, "session_id": "m6-" + uuid4().hex}).encode(),
                )
                answer = reply.payload.get("response")
                rows.append(
                    {
                        "name": name,
                        "request_id": reply.request_id,
                        "expected_tools": list(tools),
                        "status_code": reply.status,
                        "http_ok": reply.status == 200
                        and reply.instance_id == state.instance_id
                        and isinstance(answer, str)
                        and bool(answer.strip()),
                    }
                )
        expected = {*state.request_ids, *(str(row["request_id"]) for row in rows)}
        lines = cloud_log_lines(project, state.instance_id, since, cloud, expected)
        evidence = runtime_evidence(root, state, cases, lines, LIVE_LIMITS, exact_route=False)
        unfamiliar_evidence(lines, state.instance_id, rows)
        for row in rows:
            details = {
                key: row[key]
                for key in ("status_code", "expected_tools", "tool_names", "model_calls")
            }
            checks.append(result(row["name"], row["passed"] is True, **details))
        report["unfamiliar_usage"] = rows
        report["runtime_usage"] = evidence
        report["instance_id"] = state.instance_id
        checks.append(
            result(
                "live_runtime_evidence",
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
    except Exception as error:
        checks.append(result("live_execution", False, error_code=failure_code(error)))
    report["chat_requests_started"] = state.model_requests_started + len(rows)
    if tuple(item["name"] for item in checks) == LIVE_CHECKS and all(
        item["status"] == "passed" for item in checks
    ):
        report["status"] = "passed"
    safe_payload(report)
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
    modes.add_argument(
        "--container-contract",
        action="store_const",
        dest="mode",
        const="container-contract",
        help="M5C: check the Dockerfile and .dockerignore contract without Docker.",
    )
    modes.add_argument(
        "--container-smoke",
        metavar="IMAGE",
        help="M5C: image, secret, offline-startup, and outage checks; no paid calls.",
    )
    modes.add_argument(
        "--container",
        metavar="IMAGE",
        help="M5C: complete local container acceptance with the real provider.",
    )
    modes.add_argument(
        "--live",
        metavar="URL",
        help="M6: acceptance against the public Cloud Run URL; needs GCP_PROJECT_ID.",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="New planning/evidence/m5-native-<label>-YYYYMMDD.json path, "
        "planning/evidence/m5c-container-<label>-YYYYMMDD.json for container modes, or "
        "planning/evidence/m6-live-<label>-YYYYMMDD.json for --live.",
    )
    args = parser.parse_args(argv)
    image: str | None = args.container or args.container_smoke
    mode: str = (
        "live"
        if args.live
        else "container"
        if args.container
        else "container-smoke"
        if args.container_smoke
        else args.mode
    )
    container = mode.startswith("container")
    pattern = (
        LIVE_OUTPUT_PATTERN
        if mode == "live"
        else CONTAINER_OUTPUT_PATTERN
        if container
        else OUTPUT_PATTERN
    )
    source = os.environ if environment is None else environment
    try:
        with reserve_output(root, args.output, pattern) as stream:
            try:
                if mode == "live":
                    report = run_live(root, source, args.live)
                elif container:
                    report = run_container_mode(root, source, cast(ContainerMode, mode), image)
                else:
                    report = run_probe(root, source, cast(Mode, mode))
                safe_payload(report)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
                if len(content.encode("ascii")) > MAX_REPORT_BYTES:
                    raise ValueError("The sanitized report exceeds its size bound.")
            except Exception as error:
                report = (
                    live_report(args.live)
                    if mode == "live"
                    else container_report(cast(ContainerMode, mode), image)
                    if container
                    else base_report(cast(Mode, mode))
                )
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
