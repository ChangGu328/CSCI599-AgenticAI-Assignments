"""Explicit bounded check of ADR 0018 long-answer handling through production main.py.

Offline validates the scenario plan and child controls without starting the service.
Online launches main.py over IPv4 loopback with all MCP servers twice: once at the
default 2048-token output budget with a detailed question that previously failed,
and once at a forced 64-token budget to exercise a labeled truncated answer and a
same-session continuation. Only metadata is retained: no prompt, answer, session
identifier, raw tool content, or credential.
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
from typing import Any, Literal, TextIO, cast
from uuid import uuid4

import httpx

from app.agent import TRUNCATION_NOTICE
from scripts.compatibility import failure_code, require_cleanup_support
from scripts.verify_m2 import (
    MAX_LOG_BYTES,
    MODEL_PATTERN,
    ProbeState,
    result,
    unused_port,
)
from scripts.verify_m3 import child_environment as m3_environment
from scripts.verify_m3 import identities as m3_identities
from scripts.verify_m5 import bounded_reply, readiness, stop_service
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
Mode = Literal["offline", "online"]
OUTPUT_PATTERN = re.compile(r"planning/evidence/output-budget-[A-Za-z0-9_-]{1,79}-[0-9]{8}\.json")
DEFAULT_BUDGET = 2048
FORCED_BUDGET = 64
MAX_MODEL_CALLS = 4
MAX_TOOL_CALLS = 3
MAX_CHAT_REQUESTS = 3
ONLINE_TIMEOUT_SECONDS = 600.0
TOOLS = {
    "filesystem_read_text_file",
    "tavily_search",
    "weather_geocode_location",
    "weather_get_forecast",
}
# The audit's detailed no-tool question, which returned HTTP 502 at 512 tokens.
LONG_QUERY = (
    "Give me a detailed, thorough explanation of how LangGraph checkpointers work, covering "
    "thread IDs, checkpoints, super-steps, pending writes, InMemorySaver versus SQLite and "
    "Postgres savers, time travel, and failure recovery. Use headings and at least ten "
    "bullet points."
)
CONTINUE_QUERY = "Continue your previous answer from where it stopped, in a few sentences."


@dataclass(frozen=True)
class Chat:
    name: str
    query: str = field(repr=False)
    expect_truncated: bool = False


@dataclass(frozen=True)
class Scenario:
    name: str
    budget: int
    chats: tuple[Chat, ...]


SCENARIOS = (
    Scenario("default_budget", DEFAULT_BUDGET, (Chat("default_long_answer", LONG_QUERY),)),
    Scenario(
        "forced_small_budget",
        FORCED_BUDGET,
        (
            Chat("forced_labeled_truncation", LONG_QUERY, expect_truncated=True),
            Chat("forced_same_session_continuation", CONTINUE_QUERY),
        ),
    ),
)


def validate_output(root: Path, name: str) -> Path:
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new dated assignment-relative output-budget evidence path.")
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
    environment: Mapping[str, str], home: str, budget: int, port: int = 1
) -> dict[str, str]:
    """Use production call limits and timeouts; only the output budget varies."""
    child = m3_environment(environment, home, "http", port)
    child.update(
        {
            "A1_MAX_OUTPUT_TOKENS": str(budget),
            "A1_MODEL_TIMEOUT_SECONDS": "45",
            "A1_REQUEST_TIMEOUT_SECONDS": "60",
        }
    )
    return child


def controls_valid(environment: Mapping[str, str]) -> bool:
    for scenario in SCENARIOS:
        child = child_environment(environment, "/tmp/a1-output-budget-control", scenario.budget)
        expected = {
            "HOST": "127.0.0.1",
            "A1_MCP_MODE": "all",
            "A1_MAX_MODEL_CALLS": str(MAX_MODEL_CALLS),
            "A1_MAX_TOOL_CALLS": str(MAX_TOOL_CALLS),
            "A1_MAX_OUTPUT_TOKENS": str(scenario.budget),
            "A1_MODEL_TIMEOUT_SECONDS": "45",
            "A1_REQUEST_TIMEOUT_SECONDS": "60",
        }
        if any(child.get(key) != value for key, value in expected.items()):
            return False
    return sum(len(scenario.chats) for scenario in SCENARIOS) == MAX_CHAT_REQUESTS


def identities(root: Path) -> dict[str, Any]:
    identity = m3_identities(root)
    hashes = cast(dict[str, str], identity["source_sha256"])
    for name in ("scripts/verify_output_budget.py", "scripts/verify_m5.py"):
        path = root / name
        if path.is_file() and not path.is_symlink():
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    identity["transport"] = "Production main.py HTTP over IPv4 loopback; A1_MCP_MODE=all."
    identity["query_sha256"] = {
        chat.name: hashlib.sha256(chat.query.encode()).hexdigest()
        for scenario in SCENARIOS
        for chat in scenario.chats
    }
    return identity


def base_report(mode: Mode) -> dict[str, Any]:
    online = mode == "online"
    return {
        "schema_version": 1,
        "kind": "output_budget",
        "decision": "planning/decisions/0018-output-budget-and-labeled-truncation.md",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "mode": mode,
        "status": "failed",
        "checks": [],
        "scenarios": [],
        "chat_requests_started": 0,
        "chat_request_limit": MAX_CHAT_REQUESTS if online else 0,
        "model_call_limit_per_chat": MAX_MODEL_CALLS if online else 0,
        "tool_call_limit_per_chat": MAX_TOOL_CALLS if online else 0,
        "maximum_configured_output_tokens": sum(
            scenario.budget * MAX_MODEL_CALLS * len(scenario.chats) for scenario in SCENARIOS
        )
        if online
        else 0,
        "model_sdk_retries": 0,
        "cleanup_verified": False,
        "limitations": [
            "Three bounded chats test long-answer handling, not general answer quality.",
            "Whether the default-budget answer is complete depends on the live model's length.",
            "Offline validates the plan and child controls without starting the service.",
            "No container or cloud path is tested. Only metadata is retained. No retries.",
        ],
    }


def telemetry(root: Path, instance_id: str, request_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Correlate request completion metadata without retaining unrelated records."""
    directory = root / ".artifacts/runtime-logs"
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Runtime logs must be in the expected regular directory.")
    records: dict[str, dict[str, Any]] = {}
    total = 0
    for path in sorted(directory.glob("events.jsonl*")):
        if not re.fullmatch(r"events\.jsonl(?:\.[0-9]+)?", path.name):
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("Runtime log files must be regular.")
        raw = path.read_bytes()[: MAX_LOG_BYTES - total + 1]
        total += len(raw)
        if total > MAX_LOG_BYTES:
            raise ValueError("Runtime log files exceed their processing bound.")
        for line in raw.decode("ascii").splitlines():
            item: Any = json.loads(line)
            if not isinstance(item, dict) or item.get("instance_id") != instance_id:
                continue
            identifier = item.get("request_id")
            if not isinstance(identifier, str) or identifier not in request_ids:
                continue
            if identifier in records:
                raise ValueError("Duplicate request completion evidence.")
            names = item.get("tool_names")
            if not isinstance(names, list) or not set(names) <= TOOLS:
                raise ValueError("Invalid runtime tool names.")
            records[identifier] = {
                "status_code": item.get("status_code"),
                "error_code": item.get("error_code"),
                "model_calls": item.get("model_calls"),
                "tool_names": names,
                "input_tokens": item.get("input_tokens"),
                "output_tokens": item.get("output_tokens"),
                "output_truncated": item.get("output_truncated"),
                "model": item.get("model")
                if isinstance(item.get("model"), str) and MODEL_PATTERN.fullmatch(item["model"])
                else None,
            }
    return records


def grade(chat: Chat, status: int, answer: object, record: Mapping[str, Any] | None) -> bool:
    """Require HTTP success; a forced truncation must also be labeled and recorded."""
    if status != 200 or not isinstance(answer, str) or not answer.strip() or record is None:
        return False
    labeled = answer.endswith(TRUNCATION_NOTICE)
    if (
        record.get("status_code") != 200
        or record.get("error_code") is not None
        or record.get("output_truncated") is not labeled
        or not isinstance(record.get("model_calls"), int)
        or not 1 <= record["model_calls"] <= MAX_MODEL_CALLS
    ):
        return False
    return labeled if chat.expect_truncated else True


def run_scenario(
    root: Path, environment: Mapping[str, str], scenario: Scenario, state: ProbeState
) -> dict[str, Any]:
    outcome: dict[str, Any] = {
        "name": scenario.name,
        "output_token_budget": scenario.budget,
        "chats": [],
        "graceful_shutdown": False,
    }
    replies: list[tuple[Chat, str, int, object]] = []
    process: subprocess.Popen[bytes] | None = None
    with (
        tempfile.TemporaryDirectory(prefix="a1-output-budget-home-") as home,
        tempfile.TemporaryFile() as stderr,
    ):
        try:
            port = unused_port()
            process = subprocess.Popen(
                [sys.executable, "main.py"],
                cwd=root,
                env=child_environment(environment, home, scenario.budget, port),
                stdout=subprocess.DEVNULL,
                stderr=stderr,
                start_new_session=os.name == "posix",
            )
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False
            ) as client:
                state.instance_id = ""
                readiness(client, process, state)
                session = "budget-" + uuid4().hex
                for chat in scenario.chats:
                    if state.model_requests_started >= MAX_CHAT_REQUESTS:
                        raise ValueError("The chat budget is exhausted.")
                    state.model_requests_started += 1
                    reply = bounded_reply(
                        client,
                        state,
                        "POST",
                        "/chat",
                        body=json.dumps({"query": chat.query, "session_id": session}).encode(),
                    )
                    if reply.instance_id != state.instance_id:
                        raise ValueError("The HTTP response identity is inconsistent.")
                    replies.append((chat, reply.request_id, reply.status, reply.payload))
        finally:
            if process is not None:
                outcome["graceful_shutdown"] = stop_service(process, stderr)
        records = (
            telemetry(root, state.instance_id, [item[1] for item in replies])
            if state.instance_id
            else {}
        )
        for chat, identifier, status, payload in replies:
            answer = payload.get("response") if isinstance(payload, dict) else None
            record = records.get(identifier)
            outcome["chats"].append(
                {
                    "name": chat.name,
                    "passed": grade(chat, status, answer, record),
                    "status_code": status,
                    "answer_chars": len(answer) if isinstance(answer, str) else 0,
                    "truncation_notice_present": isinstance(answer, str)
                    and answer.endswith(TRUNCATION_NOTICE),
                    "runtime": record,
                }
            )
    return outcome


def run_online(root: Path, environment: Mapping[str, str], report: dict[str, Any]) -> None:
    state = ProbeState(time.monotonic() + ONLINE_TIMEOUT_SECONDS)
    try:
        for scenario in SCENARIOS:
            outcome = run_scenario(root, environment, scenario, state)
            report["scenarios"].append(outcome)
            expected = [chat.name for chat in scenario.chats]
            chats = outcome["chats"]
            report["checks"].append(
                result(
                    scenario.name,
                    [chat["name"] for chat in chats] == expected
                    and all(chat["passed"] for chat in chats),
                )
            )
            report["checks"].append(
                result(f"{scenario.name}_graceful_shutdown", outcome["graceful_shutdown"] is True)
            )
        report["cleanup_verified"] = True
    finally:
        report["chat_requests_started"] = state.model_requests_started
        usage = [
            chat["runtime"]
            for scenario in report["scenarios"]
            for chat in scenario["chats"]
            if isinstance(chat.get("runtime"), dict)
        ]
        known = len(usage) == state.model_requests_started and all(
            type(item.get(key)) is int
            for item in usage
            for key in ("input_tokens", "output_tokens")
        )
        report["model_calls"] = sum(int(item["model_calls"]) for item in usage) if usage else 0
        for key in ("input_tokens", "output_tokens"):
            report[key] = sum(int(item[key]) for item in usage) if known else None


def run(root: Path, environment: Mapping[str, str], mode: Mode) -> dict[str, Any]:
    report = base_report(mode)
    try:
        report["identities"] = identities(root)
        valid = controls_valid(environment)
        report["checks"].append(result("scenario_plan_and_controls", valid))
        if not valid:
            raise ValueError("The scenario plan or child controls are invalid.")
        if mode == "online":
            require_cleanup_support()
            run_online(root, environment, report)
        else:
            report["cleanup_verified"] = True
    except Exception as error:
        report["checks"].append(result("execution", False, error_code=failure_code(error)))
    expected_chats = MAX_CHAT_REQUESTS if mode == "online" else 0
    if (
        report["cleanup_verified"]
        and report["checks"]
        and all(item["status"] == "passed" for item in report["checks"])
        and report["chat_requests_started"] == expected_chats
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
    parser.add_argument(
        "--output",
        required=True,
        help="New planning/evidence/output-budget-<label>-YYYYMMDD.json path.",
    )
    args = parser.parse_args(argv)
    try:
        with reserve_output(root, args.output) as stream:
            try:
                report = run(root, os.environ if environment is None else environment, args.mode)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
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
        print("The output-budget evidence path could not be reserved safely.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
