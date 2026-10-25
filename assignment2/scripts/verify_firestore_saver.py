"""Verify the Firestore checkpoint saver against the local Firestore emulator.

Run from the assignment directory with the locked environment and the gcloud
`cloud-firestore-emulator` component installed:

    uv run --frozen python scripts/verify_firestore_saver.py --output <fresh evidence path>

The script starts the emulator on a free local port, then runs two checks:

1. the official `langgraph-checkpoint-conformance` suite (every base capability
   must pass);
2. a real LangGraph conversation that continues in a second, separate process,
   showing that state lives in Firestore rather than in process memory.

It then stops the emulator. No cloud resource or credential is used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PROJECT = "demo-csci599-a2"  # "demo-" projects never reach real Google Cloud.


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def start_emulator(port: int) -> subprocess.Popen[bytes]:
    gcloud = shutil.which("gcloud")
    if gcloud is None:
        raise SystemExit("gcloud is required to start the Firestore emulator.")
    process = subprocess.Popen(
        [gcloud, "emulators", "firestore", "start", f"--host-port=127.0.0.1:{port}", "--quiet"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as response:
                if response.status == 200:
                    return process
        except OSError:
            time.sleep(0.5)
    stop_emulator(process)
    raise SystemExit("The Firestore emulator did not become ready within 90 seconds.")


def _group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    return True


def stop_emulator(process: subprocess.Popen[bytes]) -> None:
    """Stop the whole process group: the gcloud wrapper exits before the Java emulator."""
    group = process.pid
    try:
        os.killpg(group, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        pass
    deadline = time.monotonic() + 20
    while _group_alive(group) and time.monotonic() < deadline:
        time.sleep(0.25)
    if _group_alive(group):
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass


def make_saver(root_collection: str) -> Any:
    from google.cloud.firestore_v1.async_client import AsyncClient

    from src.state.firestore_saver import AsyncFirestoreSaver

    return AsyncFirestoreSaver(AsyncClient(project=PROJECT), root_collection=root_collection)


async def run_conformance() -> dict[str, Any]:
    from langgraph.checkpoint.conformance import checkpointer_test, validate

    @checkpointer_test(name="AsyncFirestoreSaver")
    async def firestore_saver() -> AsyncIterator[Any]:
        yield make_saver(f"conformance_{uuid.uuid4().hex}")

    report = await validate(firestore_saver)
    capabilities = {
        str(getattr(capability, "value", capability)): {
            "passed": result.passed,
            "tests_passed": result.tests_passed,
            "tests_failed": result.tests_failed,
            "failures": [str(item)[:300] for item in getattr(result, "failures", [])],
        }
        for capability, result in report.results.items()
    }
    return {
        "conformance_level": report.conformance_level(),
        "passed_all_base": report.passed_all_base(),
        "capabilities": capabilities,
    }


async def graph_turns(thread_id: str, root_collection: str, turns: int) -> list[str]:
    """Run `turns` user turns on one thread with a fresh saver and Firestore client."""
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.graph import END, START, MessagesState, StateGraph

    def count_turns(state: MessagesState) -> dict[str, Any]:
        seen = sum(isinstance(message, HumanMessage) for message in state["messages"])
        return {"messages": [AIMessage(content=f"turns={seen}")]}

    graph = StateGraph(MessagesState)
    graph.add_node("count", count_turns)
    graph.add_edge(START, "count")
    graph.add_edge("count", END)
    app = graph.compile(checkpointer=make_saver(root_collection))
    answers = []
    for _ in range(turns):
        result = await app.ainvoke(
            {"messages": [HumanMessage(content="hello")]},
            {"configurable": {"thread_id": thread_id}},
        )
        answers.append(str(result["messages"][-1].content))
    return answers


def run_turns_in_new_process(host: str, thread_id: str, collection: str, turns: int) -> list[str]:
    environment = dict(os.environ, FIRESTORE_EMULATOR_HOST=host)
    completed = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--child-turns",
            thread_id,
            collection,
            str(turns),
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    if completed.returncode != 0:
        raise RuntimeError("A child process failed while running graph turns.")
    answers: list[str] = json.loads(completed.stdout.strip().splitlines()[-1])
    return answers


async def run_cross_process(host: str) -> dict[str, Any]:
    thread_id = f"thread-{uuid.uuid4().hex}"
    other_thread = f"thread-{uuid.uuid4().hex}"
    collection = f"durability_{uuid.uuid4().hex}"
    first = run_turns_in_new_process(host, thread_id, collection, 2)
    second = run_turns_in_new_process(host, thread_id, collection, 1)
    isolated = run_turns_in_new_process(host, other_thread, collection, 1)
    saver = make_saver(collection)
    await saver.adelete_thread(thread_id)
    after_delete = await saver.aget_tuple({"configurable": {"thread_id": thread_id}})
    passed = (
        first == ["turns=1", "turns=2"]
        and second == ["turns=3"]
        and isolated == ["turns=1"]
        and after_delete is None
    )
    return {
        "process_a_answers": first,
        "process_b_answers": second,
        "other_thread_answers": isolated,
        "deleted_thread_is_empty": after_delete is None,
        "passed": passed,
    }


async def main_async(args: argparse.Namespace) -> int:
    port = free_port()
    host = f"127.0.0.1:{port}"
    started = time.perf_counter()
    emulator = start_emulator(port)
    os.environ["FIRESTORE_EMULATOR_HOST"] = host
    try:
        conformance = await run_conformance()
        cross_process = await run_cross_process(host)
    finally:
        stop_emulator(emulator)
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "scope": "AsyncFirestoreSaver against the local Firestore emulator (ADR 0009)",
        "emulator": "gcloud cloud-firestore-emulator on 127.0.0.1, project " + PROJECT,
        "conformance": conformance,
        "cross_process_durability": cross_process,
        "seconds": round(time.perf_counter() - started, 1),
        "passed": bool(conformance["passed_all_base"] and cross_process["passed"]),
        "limitations": "The emulator does not enforce indexes, IAM, or quotas. The design "
        "avoids composite indexes; M8 repeats durability against the real database.",
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        path = Path(args.output)
        if path.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", help="Fresh evidence path to write.")
    parser.add_argument("--child-turns", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child_turns:
        thread_id, collection, turns = args.child_turns
        print(json.dumps(asyncio.run(graph_turns(thread_id, collection, int(turns)))))
        return 0
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
