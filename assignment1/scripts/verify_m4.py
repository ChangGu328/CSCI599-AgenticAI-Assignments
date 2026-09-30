"""Explicit bounded M4 behavior evaluation with metadata-only immutable evidence.

Offline validates the four-case contract without provider or MCP startup. Online
uses the production FastAPI application through in-process ASGI HTTP transport and
its actual lifespan, with real model/MCP clients and transparent observers. This
does not claim to exercise the socket listener or production launcher (M3 does).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TextIO, cast
from uuid import uuid4

import httpx
import psutil

from scripts.behavior import (
    Observation,
    ObservedGateway,
    ObservedModel,
    grade_case,
    load_freeze_reference,
    load_suite,
)
from scripts.compatibility import failure_code, require_cleanup_support, stop_worker
from scripts.verify_m2 import MAX_REPORT_BYTES, MODEL_PATTERN, read_reply, result, timeout_remaining
from scripts.verify_m3 import child_environment as m3_environment
from scripts.verify_m3 import cleanup_descendants
from scripts.verify_m3 import identities as m3_identities
from scripts.workflow import safe_payload

ROOT = Path(__file__).resolve().parents[1]
Mode = Literal["offline", "online"]
Split = Literal["development", "regression", "heldout"]
OUTPUT_PATTERN = re.compile(r"planning/evidence/m4-behavior-[A-Za-z0-9_-]{1,79}-[0-9]{8}\.json")
FREEZE_PATTERN = re.compile(r"planning/evidence/m4-runtime-freeze-[A-Za-z0-9_-]{1,79}\.json")
TIMEOUTS: dict[Mode, float] = {"offline": 45.0, "online": 480.0}
MAX_CHATS = 4
RUNTIME_DEPENDENCIES = (
    "package-lock.json",
    "uv.lock",
    "pyproject.toml",
    "package.json",
    ".node-version",
    ".python-version",
)
EVALUATOR_FILES = (
    "scripts/behavior.py",
    "scripts/verify_m4.py",
    "scripts/verify_m2.py",
    "scripts/verify_m3.py",
    "scripts/compatibility.py",
    "scripts/workflow.py",
)
EXPECTED_TOOLS = {
    "filesystem_read_text_file",
    "tavily_search",
    "weather_geocode_location",
    "weather_get_forecast",
}


def validate_output(root: Path, name: str) -> Path:
    if not OUTPUT_PATTERN.fullmatch(name):
        raise ValueError("Use a new assignment-relative dated M4 evidence path.")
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


def child_environment(environment: Mapping[str, str], home: str, mode: Mode) -> dict[str, str]:
    child = m3_environment(environment, home, "http")
    if mode == "offline":
        for name in ("OPENAI_API_KEY", "OPENAI_MODEL", "TAVILY_API_KEY"):
            child.pop(name, None)
    return child


def fingerprint(root: Path, names: list[str] | tuple[str, ...]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name in names:
        path = root / name
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size > 4_000_000
            or any(
                (root / parent).is_symlink()
                for parent in path.relative_to(root).parents
                if parent != Path(".")
            )
        ):
            raise ValueError("A fingerprint input is missing or unsafe.")
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def freeze_fingerprints(root: Path) -> dict[str, dict[str, str]]:
    names = [path.relative_to(root).as_posix() for path in sorted((root / "app").glob("*.py"))]
    if not names or (root / "app").is_symlink():
        raise ValueError("The runtime sources are unavailable.")
    return {
        "source_sha256": fingerprint(root, [*names, "main.py"]),
        "dependency_sha256": fingerprint(root, RUNTIME_DEPENDENCIES),
        "evaluator_sha256": fingerprint(root, EVALUATOR_FILES),
        "data_sha256": fingerprint(
            root,
            [
                path.relative_to(root).as_posix()
                for path in sorted((root / "data/notes").glob("*.md"))
            ],
        ),
    }


def validate_freeze(root: Path, suite: Split) -> dict[str, str] | None:
    reference = load_freeze_reference(root, suite)
    if suite in {"development", "regression"}:
        return None
    if reference is None or not FREEZE_PATTERN.fullmatch(reference):
        raise ValueError("The held-out runtime freeze reference is invalid.")
    path = root / reference
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > MAX_REPORT_BYTES
        or any(parent.is_symlink() for parent in (path.parent, path.parent.parent))
    ):
        raise ValueError("The runtime freeze is unavailable or unsafe.")
    frozen: Any = json.loads(path.read_text(encoding="ascii"))
    if (
        not isinstance(frozen, dict)
        or frozen.get("schema_version") != 1
        or frozen.get("milestone") != "M4"
        or frozen.get("status") != "frozen"
    ):
        raise ValueError("The runtime freeze contract is invalid.")
    current = freeze_fingerprints(root)
    for field, hashes in current.items():
        if frozen.get(field) != hashes:
            raise ValueError("The held-out runtime or evaluator changed after freezing.")
    development = frozen.get("development_report")
    if (
        not isinstance(development, dict)
        or set(development) != {"path", "sha256"}
        or not isinstance(development["path"], str)
        or not OUTPUT_PATTERN.fullmatch(development["path"])
    ):
        raise ValueError("The accepted development report reference is invalid.")
    previous = root / development["path"]
    if (
        previous.is_symlink()
        or not previous.is_file()
        or previous.stat().st_size > MAX_REPORT_BYTES
    ):
        raise ValueError("The accepted development report is unavailable.")
    content = previous.read_bytes()
    accepted: Any = json.loads(content)
    if (
        hashlib.sha256(content).hexdigest() != development["sha256"]
        or not isinstance(accepted, dict)
        or accepted.get("milestone") != "M4"
        or accepted.get("mode") != "online"
        or accepted.get("suite") != "development"
        or accepted.get("status") != "passed"
        or accepted.get("evaluation_inputs") != current
        or accepted.get("supervisor_cleanup_verified") is not True
        or not isinstance(frozen.get("runtime_model"), str)
        or not MODEL_PATTERN.fullmatch(frozen["runtime_model"])
        or accepted.get("runtime_model") != frozen["runtime_model"]
    ):
        raise ValueError("The freeze does not reference accepted development evidence.")
    validate_worker_report(accepted, "online", "development", 0)
    return {
        "path": reference,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "runtime_model": frozen["runtime_model"],
    }


def identities(root: Path, suite: Split) -> dict[str, Any]:
    identity = m3_identities(root)
    source = cast(dict[str, str], identity["source_sha256"])
    source.update(fingerprint(root, EVALUATOR_FILES))
    identity["suite_sha256"] = fingerprint(root, [f"evaluation/{suite}.json"])
    identity["transport"] = (
        "In-process ASGI HTTP through the production FastAPI application and lifespan; "
        "real OpenAI model, Filesystem/Open-Meteo stdio, and Tavily Streamable HTTP. "
        "The M4 runner does not exercise a TCP listener or main.py launcher."
    )
    return identity


def base_report(mode: Mode, suite: Split) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "milestone": "M4",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "mode": mode,
        "suite": suite,
        "status": "failed",
        "checks": [],
        "cases": [],
        "chat_requests_started": 0,
        "chat_request_limit": MAX_CHATS if mode == "online" else 0,
        "model_call_limit_per_chat": 4 if mode == "online" else 0,
        "tool_call_limit_per_chat": 3 if mode == "online" else 0,
        "output_token_limit_per_model_call": 512 if mode == "online" else 0,
        "request_timeout_seconds": 90 if mode == "online" else 0,
        "suite_tool_call_limit_per_name": 1 if mode == "online" else 0,
        "suite_tool_calls_started": {},
        "cleanup_verified": False,
        "limitations": [
            "Four natural prompts establish the specified cases, not general reliability.",
            "Offline validates contracts only, with no provider calls or MCP connections.",
            "Raw prompts, answers, tool arguments/results and hidden reasoning are not persisted.",
            "Usage for incomplete provider calls may be unknown; the runner never retries.",
            "In-process ASGI verification is not container, cloud or socket-launcher evidence.",
        ],
    }


def usage(observation: Observation) -> dict[str, Any]:
    records = observation.model_usage
    complete = len(records) == observation.model_round and bool(records)
    totals: dict[str, Any] = {"model_calls": observation.model_round}
    for field in ("input_tokens", "output_tokens"):
        known = complete and all(type(record.get(field)) is int for record in records)
        totals[field] = sum(cast(int, record[field]) for record in records) if known else None
    return totals


async def run_online(
    root: Path, environment: Mapping[str, str], suite: Split, report: dict[str, Any]
) -> None:
    from app.api import create_app
    from app.mcp_gateway import open_gateway
    from app.provider import OpenAIChatModel
    from app.settings import load_settings

    cases = load_suite(root, suite)
    settings = load_settings(root, environment)
    if suite == "heldout" and (
        not isinstance(report.get("freeze"), dict)
        or settings.model != report["freeze"].get("runtime_model")
    ):
        raise ValueError("The held-out model must match the accepted frozen development model.")
    if (
        settings.mcp_mode != "all"
        or settings.max_model_calls != 4
        or settings.max_tool_calls != 3
        or settings.max_output_tokens != 512
        or settings.request_timeout_seconds != 90
    ):
        raise ValueError("The online evaluator requires the fixed bounded production settings.")
    report["runtime_model"] = settings.model
    baseline = {process.pid for process in psutil.Process().children(recursive=True)}
    observation = Observation()
    observer: ObservedGateway | None = None
    resources_closed = False
    try:
        with tempfile.TemporaryDirectory(prefix="a1-m4-metadata-") as directory:
            async with AsyncExitStack() as stack:
                gateway = await stack.enter_async_context(
                    open_gateway(root, tavily_key=settings.tavily_key, mode="all")
                )
                report["mcp_inventory"] = gateway.inventory()
                if {tool.name for tool in gateway.tools} != EXPECTED_TOOLS:
                    raise ValueError("All four public tools must be bound for every behavior case.")
                report["checks"].append(result("all_three_servers_and_four_tools_available", True))
                observer = ObservedGateway(gateway, observation)
                provider = await OpenAIChatModel.create(settings, tools=observer.tools)
                stack.push_async_callback(provider.aclose)
                model = ObservedModel(provider, observation)
                application = create_app(
                    settings, model=model, gateway=observer, log_directory=Path(directory).resolve()
                )
                await stack.enter_async_context(application.router.lifespan_context(application))
                client = await stack.enter_async_context(
                    httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=application),
                        base_url="http://evaluation.local",
                        trust_env=False,
                        follow_redirects=False,
                    )
                )
                request_ids: set[str] = set()
                for case in cases:
                    if report["chat_requests_started"] >= MAX_CHATS:
                        raise ValueError("The suite chat budget is exhausted.")
                    observation.reset()
                    report["chat_requests_started"] += 1
                    case_report: dict[str, Any] = {
                        "id": case.id,
                        "category": case.category,
                        "status": "failed",
                    }
                    report["cases"].append(case_report)
                    try:
                        async with asyncio.timeout(95):
                            response = await client.post(
                                "/chat",
                                json={
                                    "query": case.query,
                                    "session_id": "m4-" + uuid4().hex,
                                },
                            )
                        reply = read_reply(response)
                        answer = reply.payload.get("response")
                        valid = (
                            reply.status == 200
                            and reply.instance_id == application.state.instance_id
                            and reply.request_id not in request_ids
                            and set(reply.payload) == {"response"}
                            and isinstance(answer, str)
                            and bool(answer.strip())
                        )
                        request_ids.add(reply.request_id)
                        case_report["status_code"] = reply.status
                        case_report["http_contract_passed"] = valid
                        if valid:
                            grade = grade_case(case, cast(str, answer), observation)
                            case_report["grade"] = grade
                            if grade.get("passed") is True:
                                case_report["status"] = "passed"
                    except Exception as error:
                        case_report["error_code"] = failure_code(error)
                    finally:
                        case_report["usage"] = usage(observation)
                    if case_report["status"] != "passed":
                        break
        resources_closed = True
    finally:
        if observer is not None:
            report["suite_tool_calls_started"] = dict(observer.calls_started)
        remaining = [p for p in psutil.Process().children(recursive=True) if p.pid not in baseline]
        report["cleanup_verified"] = resources_closed and not remaining
        report["checks"].append(result("mcp_descendant_cleanup", not remaining))
        report["checks"].append(result("application_and_clients_closed", resources_closed))
        case_usage = [case["usage"] for case in report["cases"] if "usage" in case]
        report["total_model_calls"] = sum(item["model_calls"] for item in case_usage)
        for field in ("input_tokens", "output_tokens"):
            report[field] = (
                sum(item[field] for item in case_usage)
                if case_usage and all(type(item[field]) is int for item in case_usage)
                else None
            )
    report["checks"].append(
        result(
            "all_behavior_cases_passed",
            len(report["cases"]) == MAX_CHATS
            and all(case["status"] == "passed" for case in report["cases"]),
        )
    )


def run_worker(
    root: Path, environment: Mapping[str, str], mode: Mode, suite: Split
) -> dict[str, Any]:
    report = base_report(mode, suite)
    try:
        cases = load_suite(root, suite)
        report["freeze"] = validate_freeze(root, suite)
        report["evaluation_inputs"] = freeze_fingerprints(root)
        report["identities"] = identities(root, suite)
        report["checks"].append(result("four_case_suite_contract", len(cases) == MAX_CHATS))
        if mode == "online":
            require_cleanup_support()
            asyncio.run(run_online(root, environment, suite, report))
        else:
            report["cleanup_verified"] = True
    except Exception as error:
        report["checks"].append(result("worker_execution", False, error_code=failure_code(error)))
    if (
        report["cleanup_verified"]
        and report["checks"]
        and all(check["status"] == "passed" for check in report["checks"])
    ):
        report["status"] = "passed"
    safe_payload(report)
    return report


def validate_worker_report(
    value: object, mode: Mode, suite: Split, returncode: int
) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 1
        or value.get("milestone") != "M4"
        or value.get("mode") != mode
        or value.get("suite") != suite
        or value.get("status") not in ("passed", "failed")
        or returncode not in (0, 1)
        or (value["status"] == "passed") != (returncode == 0)
        or not isinstance(value.get("checks"), list)
        or not isinstance(value.get("cases"), list)
        or type(value.get("chat_requests_started")) is not int
        or not 0 <= value["chat_requests_started"] <= (MAX_CHATS if mode == "online" else 0)
    ):
        raise ValueError("The isolated report contract is invalid.")
    if value["status"] == "passed" and (
        value.get("cleanup_verified") is not True
        or not value["checks"]
        or any(
            not isinstance(check, dict) or check.get("status") != "passed"
            for check in value["checks"]
        )
        or (
            mode == "online"
            and (
                value["chat_requests_started"] != MAX_CHATS
                or len(value["cases"]) != MAX_CHATS
                or any(
                    not isinstance(case, dict)
                    or case.get("status") != "passed"
                    or not isinstance(case.get("grade"), dict)
                    or case["grade"].get("passed") is not True
                    or not isinstance(case["grade"].get("criteria"), dict)
                    or not case["grade"]["criteria"]
                    or any(
                        criterion is not True for criterion in case["grade"]["criteria"].values()
                    )
                    for case in value["cases"]
                )
            )
        )
    ):
        raise ValueError("The isolated report does not establish success.")
    safe_payload(value)
    return cast(dict[str, Any], value)


def run_probe(
    root: Path, environment: Mapping[str, str], mode: Mode, suite: Split
) -> dict[str, Any]:
    # Contract and freeze failures cannot launch a worker, MCP or provider.
    load_suite(root, suite)
    validate_freeze(root, suite)
    require_cleanup_support()
    command = (
        "import json, os, sys; from pathlib import Path; "
        "from scripts.verify_m4 import run_worker; "
        "report = run_worker(Path.cwd(), os.environ, sys.argv[1], sys.argv[2]); "
        "print(json.dumps(report, sort_keys=True)); "
        "raise SystemExit(0 if report['status'] == 'passed' else 1)"
    )
    report = base_report(mode, suite)
    owned: dict[tuple[int, float], psutil.Process] = {}
    with tempfile.TemporaryDirectory(prefix="a1-m4-supervisor-home-") as home:
        process = subprocess.Popen(
            [sys.executable, "-c", command, mode, suite],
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
            if len(output) > MAX_REPORT_BYTES:
                raise ValueError("The isolated report exceeds its size bound.")
            report = validate_worker_report(json.loads(output), mode, suite, process.returncode)
        except Exception as error:
            report["status"] = "failed"
            report["error_code"] = failure_code(error)
            report["chat_requests_started"] = None if mode == "online" else 0
            report["suite_tool_calls_started"] = None if mode == "online" else {}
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
    modes.add_argument("--offline", action="store_const", dest="mode", const="offline")
    modes.add_argument("--online", action="store_const", dest="mode", const="online")
    parser.add_argument("--suite", choices=("development", "regression", "heldout"), required=True)
    parser.add_argument(
        "--output",
        required=True,
        help="New planning/evidence/m4-behavior-<label>-YYYYMMDD.json path.",
    )
    args = parser.parse_args(argv)
    try:
        with reserve_output(root, args.output) as stream:
            try:
                report = run_probe(
                    root, os.environ if environment is None else environment, args.mode, args.suite
                )
                safe_payload(report)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
                if len(content.encode("ascii")) > MAX_REPORT_BYTES:
                    raise ValueError("The report exceeds its size bound.")
            except Exception as error:
                report = base_report(args.mode, args.suite)
                report["error_code"] = failure_code(error)
                content = json.dumps(report, indent=2, sort_keys=True) + "\n"
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        print(content, end="")
        return 0 if report["status"] == "passed" else 1
    except (OSError, ValueError):
        print("The M4 evidence path could not be reserved or written safely.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
