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

The bounded live check (T-STATE-01 live part, owner decision 2026-10-27T23:33:27Z)
runs only when asked, against a real database, with the caller's Application Default
Credentials:

    uv run --frozen python scripts/verify_firestore_saver.py --live \
        --project <project id> --output <fresh evidence path>

It uses its own root collection (`csci599_a2_m6_live_<run id>`, never the service's
`langgraph_threads`): a conversation written in one process continues in a second,
two sessions stay isolated, pruning keeps one checkpoint, and every document carries
`expire_at`. It then deletes every document it wrote and checks that its collection
and each thread's subcollections are empty. It counts every document write and
delete and stops before `LIVE_WRITE_LIMIT`. It records the project, database, and
credential type the client used (never a credential value or an account identity),
and makes no LLM, Tavily, or embedding call.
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


# The live check stays well under the coordinator's bound of 150 writes.
LIVE_WRITE_LIMIT = 120


class WriteCount:
    """Counts the document sets and deletes a saver's batches send."""

    def __init__(self) -> None:
        self.sets = 0
        self.deletes = 0

    @property
    def total(self) -> int:
        return self.sets + self.deletes


def make_saver(
    root_collection: str,
    project: str = PROJECT,
    ttl_days: float | None = None,
    count: WriteCount | None = None,
) -> Any:
    from datetime import timedelta

    from google.cloud.firestore_v1.async_client import AsyncClient

    from src.state.firestore_saver import AsyncFirestoreSaver

    ttl = timedelta(days=ttl_days) if ttl_days else None
    client = AsyncClient(project=project)
    if count is not None:
        make_batch = client.batch

        def counted() -> Any:
            batch = make_batch()
            set_one, delete_one = batch.set, batch.delete

            def counted_set(*args: Any, **kwargs: Any) -> Any:
                count.sets += 1
                return set_one(*args, **kwargs)

            def counted_delete(*args: Any, **kwargs: Any) -> Any:
                count.deletes += 1
                return delete_one(*args, **kwargs)

            batch.set, batch.delete = counted_set, counted_delete  # type: ignore[method-assign]
            return batch

        client.batch = counted  # type: ignore[method-assign]
    return AsyncFirestoreSaver(client, root_collection=root_collection, ttl=ttl)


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


async def graph_turns(
    thread_id: str,
    root_collection: str,
    turns: int,
    project: str = PROJECT,
    ttl_days: float | None = None,
    count: WriteCount | None = None,
) -> list[str]:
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
    app = graph.compile(checkpointer=make_saver(root_collection, project, ttl_days, count))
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


def _counting_graph(checkpointer: Any) -> Any:
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.graph import END, START, MessagesState, StateGraph

    def count_turns(state: MessagesState) -> dict[str, Any]:
        seen = [m.content for m in state["messages"] if isinstance(m, HumanMessage)]
        return {"messages": [AIMessage(content=f"turns={len(seen)} last={seen[-1]}")]}

    graph = StateGraph(MessagesState)
    graph.add_node("count", count_turns)
    graph.add_edge(START, "count")
    graph.add_edge("count", END)
    return graph.compile(checkpointer=checkpointer)


async def _turn(app: Any, thread_id: str, text: str, durability: str = "exit") -> str:
    from langchain_core.messages import HumanMessage

    result = await app.ainvoke(
        {"messages": [HumanMessage(content=text)]},
        {"configurable": {"thread_id": thread_id}},
        durability=durability,
    )
    return str(result["messages"][-1].content)


async def _documents(saver: Any, thread_id: str) -> dict[str, list[dict[str, Any]]]:
    from google.cloud.firestore_v1 import FieldFilter

    found: dict[str, list[dict[str, Any]]] = {"thread": [], "checkpoints": [], "blobs": []}
    found["writes"] = []
    query = saver.root.where(filter=FieldFilter("thread_id", "==", thread_id))
    async for thread in query.stream():
        found["thread"].append(thread.to_dict() or {})
        for name in ("checkpoints", "blobs", "writes"):
            async for snapshot in thread.reference.collection(name).stream():
                found[name].append(snapshot.to_dict() or {})
    return found


def _signal_group(process: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    try:
        os.killpg(process.pid, sig)
    except ProcessLookupError:
        pass


async def run_state_checks(emulator: subprocess.Popen[bytes]) -> dict[str, Any]:
    """T-STATE-01 on the emulator (ADR 0040): per-session write and read, isolation,
    the stored-history bound (pruning), the TTL field, an oversize turn (ADR 0044),
    and the guard's degrade path against a paused store (reads and writes hang) and a
    stopped store. Runs last: it stops the emulator."""
    from datetime import timedelta

    from google.cloud.firestore_v1.async_client import AsyncClient

    from src.state.firestore_saver import AsyncFirestoreSaver
    from src.state.guard import GuardedSaver, StateStoreError, turn_scope

    collection = f"state_{uuid.uuid4().hex}"
    ttl = timedelta(days=30)

    def factory() -> AsyncFirestoreSaver:
        return AsyncFirestoreSaver(
            AsyncClient(project=PROJECT), root_collection=collection, ttl=ttl
        )

    guard = GuardedSaver(
        factory, backend="firestore", durable=True, read_seconds=2.0, write_seconds=2.0
    )
    app = _counting_graph(guard)
    alice, bob = f"alice-{uuid.uuid4().hex}", f"bob-{uuid.uuid4().hex}"
    # Write probes use their own thread: a timed-out write may still commit later.
    probe = f"probe-{uuid.uuid4().hex}"
    results: dict[str, Any] = {}

    # Write and read per session, and isolation between sessions.
    answers_alice = [await _turn(app, alice, "a1"), await _turn(app, alice, "a2")]
    answers_bob = [await _turn(app, bob, "b1")]
    state_alice = await app.aget_state({"configurable": {"thread_id": alice}})
    texts_alice = [m.content for m in state_alice.values["messages"]]
    results["write_and_read"] = {
        "alice_answers": answers_alice,
        "bob_answers": answers_bob,
        "alice_messages": len(texts_alice),
        "passed": answers_alice == ["turns=1 last=a1", "turns=2 last=a2"]
        and answers_bob == ["turns=1 last=b1"]
        and not any("b1" in str(text) for text in texts_alice),
    }

    # Pruning: an "async" turn writes several checkpoints; aprune keeps the latest.
    await _turn(app, alice, "a3", durability="async")
    before = await _documents(guard.inner, alice)
    pruned = await guard.aprune_thread(alice)
    after = await _documents(guard.inner, alice)
    continued = await _turn(app, alice, "a4")
    results["prune"] = {
        "checkpoints_before": len(before["checkpoints"]),
        "checkpoints_after": len(after["checkpoints"]),
        "blobs_before": len(before["blobs"]),
        "blobs_after": len(after["blobs"]),
        "writes_after": len(after["writes"]),
        "next_turn_answer": continued,
        "passed": pruned
        and len(before["checkpoints"]) > 1
        and len(after["checkpoints"]) == 1
        and continued == "turns=4 last=a4",
    }

    # TTL: every document written carries expire_at, about now + ttl.
    documents = await _documents(guard.inner, alice)
    stamps = [doc.get("expire_at") for docs in documents.values() for doc in docs]
    now = datetime.now(UTC)
    in_range = [
        stamp is not None and ttl - timedelta(hours=1) < stamp - now <= ttl for stamp in stamps
    ]
    results["ttl_field"] = {
        "documents": len(stamps),
        "with_expire_at_near_now_plus_ttl": sum(in_range),
        "passed": bool(stamps) and all(in_range),
    }

    # An oversize turn (rubric audit G3, ADR 0044): a state value above the 1 MiB
    # document limit is refused before anything is written; the turn still answers,
    # the write is reported failed (StateTooLarge), the stored conversation is left as
    # it was, and the follow-up turn continues from it.
    carol = f"carol-{uuid.uuid4().hex}"
    first = await _turn(app, carol, "c1")
    stored_before = await _documents(guard.inner, carol)
    with turn_scope() as oversize:
        heavy_answer = await _turn(app, carol, "x" * 1_200_000)
    stored_after = await _documents(guard.inner, carol)
    follow_up = await _turn(app, carol, "c3")
    results["oversize_turn"] = {
        "first_answer": first,
        "heavy_turn_answered": heavy_answer.startswith("turns=2"),
        "write_status": oversize.status,
        "write_error_kind": oversize.error_kind,
        "documents_unchanged": {k: len(v) for k, v in stored_before.items()}
        == {k: len(v) for k, v in stored_after.items()},
        "follow_up_answer": follow_up,
        "passed": first == "turns=1 last=c1"
        and heavy_answer.startswith("turns=2")
        and oversize.status == "failed"
        and oversize.error_kind == "StateTooLarge"
        and {k: len(v) for k, v in stored_before.items()}
        == {k: len(v) for k, v in stored_after.items()}
        and follow_up == "turns=2 last=c3",
    }
    # The refused write is a real store failure: /health would show it until the next
    # confirmed write (the follow-up above confirmed one).

    # A paused store: reads and writes hang; the guard bounds both and degrades.
    _signal_group(emulator, signal.SIGSTOP)
    try:
        started = time.monotonic()
        try:
            await guard.aget_tuple({"configurable": {"thread_id": alice}})
            read_kind = "no error"
        except StateStoreError as error:
            read_kind = error.kind
        read_seconds = time.monotonic() - started
        started = time.monotonic()
        with turn_scope() as writes:
            await _turn_writes_only(guard, probe)
        write_seconds = time.monotonic() - started
    finally:
        _signal_group(emulator, signal.SIGCONT)
    results["paused_store"] = {
        "read_error_kind": read_kind,
        "read_seconds": round(read_seconds, 2),
        "write_status": writes.status,
        "write_error_kind": writes.error_kind,
        "write_seconds": round(write_seconds, 2),
        "health_status": guard.status()["status"],
        "passed": read_kind == "TimeoutError"
        and read_seconds < 3.5
        and writes.status == "failed"
        and write_seconds < 3.5
        and guard.status()["status"] == "degraded",
    }

    # The store answers again after it resumes, and the conversation continues.
    resumed = await _turn(app, alice, "a5")
    results["recovered"] = {
        "next_turn_answer": resumed,
        "health_status": guard.status()["status"],
        "passed": resumed == "turns=5 last=a5" and guard.status()["status"] == "ok",
    }

    # A stopped store: the read fails within the bound, the write is recorded.
    stop_emulator(emulator)
    started = time.monotonic()
    try:
        await guard.aget_tuple({"configurable": {"thread_id": alice}})
        stopped_kind = "no error"
    except StateStoreError as error:
        stopped_kind = error.kind
    stopped_seconds = time.monotonic() - started
    with turn_scope() as writes:
        await _turn_writes_only(guard, probe)
    results["stopped_store"] = {
        "read_error_kind": stopped_kind,
        "read_seconds": round(stopped_seconds, 2),
        "write_status": writes.status,
        "health": {key: guard.status()[key] for key in ("status", "failing")},
        "passed": stopped_kind != "no error"
        and stopped_seconds < 3.5
        and writes.status == "failed"
        and guard.status()["status"] == "degraded",
    }
    results["passed"] = all(part["passed"] for part in results.values())
    return results


async def _turn_writes_only(guard: Any, thread_id: str) -> None:
    """One checkpoint write as LangGraph makes it at the end of a turn."""
    from langgraph.checkpoint.base import empty_checkpoint

    checkpoint = empty_checkpoint()
    await guard.aput(
        {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
        checkpoint,
        {"source": "loop", "step": 1, "parents": {}},
        {},
    )


async def main_async(args: argparse.Namespace) -> int:
    port = free_port()
    host = f"127.0.0.1:{port}"
    started = time.perf_counter()
    emulator = start_emulator(port)
    os.environ["FIRESTORE_EMULATOR_HOST"] = host
    try:
        conformance = await run_conformance()
        cross_process = await run_cross_process(host)
        state = await run_state_checks(emulator)
    finally:
        stop_emulator(emulator)
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "scope": "AsyncFirestoreSaver against the local Firestore emulator (ADR 0009); "
        "T-STATE-01 checks of the saver and its guard (ADR 0040)",
        "emulator": "gcloud cloud-firestore-emulator on 127.0.0.1, project " + PROJECT,
        "conformance": conformance,
        "cross_process_durability": cross_process,
        "state_checks": state,
        "seconds": round(time.perf_counter() - started, 1),
        "passed": bool(
            conformance["passed_all_base"] and cross_process["passed"] and state["passed"]
        ),
        "limitations": "The emulator does not enforce indexes, IAM, quotas, or TTL "
        "deletion (only the expire_at field is checked). The design avoids composite "
        "indexes; M8 repeats durability against the real database.",
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        path = Path(args.output)
        if path.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


LIVE_TTL_DAYS = 1.0


def _live_child(
    thread_id: str, collection: str, turns: int, project: str, emulator_host: str | None
) -> dict[str, Any]:
    """Live graph turns in a separate process: its answers and its write count."""
    environment = {k: v for k, v in os.environ.items() if k != "FIRESTORE_EMULATOR_HOST"}
    if emulator_host:
        environment["FIRESTORE_EMULATOR_HOST"] = emulator_host  # the dry run only
    completed = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--child-live-turns",
            thread_id,
            collection,
            str(turns),
            project,
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    if completed.returncode != 0:
        raise RuntimeError("A child process failed while running live graph turns.")
    result: dict[str, Any] = json.loads(completed.stdout.strip().splitlines()[-1])
    return result


async def _leftovers(saver: Any, threads: list[str]) -> list[str]:
    """Paths still in this run's collection: any thread document, and any document in
    a subcollection of this run's threads (read directly, never by collection group)."""
    left = [s.reference.path async for s in saver.root.limit(5).stream()]
    for thread in threads:
        reference = saver._thread_ref(thread, "")
        for name in ("checkpoints", "blobs", "writes"):
            left += [s.reference.path async for s in reference.collection(name).limit(5).stream()]
    return left


async def run_live(project: str, emulator_host: str | None = None) -> dict[str, Any]:
    """The bounded live check; see the module docstring. Always tries to clean up.

    With `emulator_host` (the dry run) the same steps run against the local emulator
    with a `demo-` project and no credential, to measure the writes before a live run."""
    if emulator_host:
        os.environ["FIRESTORE_EMULATOR_HOST"] = emulator_host
        credentials_type, adc_project = "none (emulator dry run)", None
    else:
        import google.auth

        os.environ.pop("FIRESTORE_EMULATOR_HOST", None)
        credentials, adc_project = google.auth.default()
        credentials_type = f"{type(credentials).__module__}.{type(credentials).__name__}"
    collection = f"csci599_a2_m6_live_{uuid.uuid4().hex[:12]}"
    alice, bob = f"alice-{uuid.uuid4().hex}", f"bob-{uuid.uuid4().hex}"
    count = WriteCount()
    saver = make_saver(collection, project, LIVE_TTL_DAYS, count)
    results: dict[str, Any] = {
        "project_requested": project,
        "project_used_by_client": saver.client.project,
        "database_used_by_client": saver.client._database,
        "adc_default_project": adc_project,
        "credential_type": credentials_type,
        "root_collection": collection,
        "write_limit": LIVE_WRITE_LIMIT,
    }
    child_writes = 0

    def within_limit(step: str) -> None:
        if child_writes + count.total > LIVE_WRITE_LIMIT:
            raise RuntimeError(f"Stopped before {step}: the write limit was reached.")

    try:
        first = _live_child(alice, collection, 2, project, emulator_host)
        child_writes += first["writes"]
        within_limit("the second process")
        second = _live_child(alice, collection, 1, project, emulator_host)
        child_writes += second["writes"]
        within_limit("the other session")
        other = _live_child(bob, collection, 1, project, emulator_host)
        child_writes += other["writes"]
        within_limit("pruning")
        results["cross_process"] = {
            "process_a": first["answers"],
            "process_b": second["answers"],
            "other_session": other["answers"],
            "passed": first["answers"] == ["turns=1", "turns=2"]
            and second["answers"] == ["turns=3"]
            and other["answers"] == ["turns=1"],
        }
        before = await _documents(saver, alice)
        await saver.aprune([alice])
        after = await _documents(saver, alice)
        results["prune"] = {
            "checkpoints_before": len(before["checkpoints"]),
            "checkpoints_after": len(after["checkpoints"]),
            "passed": len(before["checkpoints"]) >= 1 and len(after["checkpoints"]) == 1,
        }
        stamps = [doc.get("expire_at") for docs in after.values() for doc in docs]
        results["ttl_field"] = {
            "documents": len(stamps),
            "with_expire_at": sum(stamp is not None for stamp in stamps),
            "passed": bool(stamps) and all(stamp is not None for stamp in stamps),
        }
    except Exception as error:  # noqa: BLE001 - reported; cleanup still runs
        results["error"] = {"kind": type(error).__name__, "detail": str(error)[:200]}
        results["checks_completed"] = {"passed": False}
    finally:
        found = 0
        errors: list[str] = []
        for thread in (alice, bob):
            try:
                documents = await _documents(saver, thread)
                found += sum(len(docs) for docs in documents.values())
                await saver.adelete_thread(thread)
            except Exception as error:  # noqa: BLE001 - reported with the leftovers
                errors.append(type(error).__name__)
        try:
            left = await _leftovers(saver, [alice, bob])
        except Exception as error:  # noqa: BLE001 - the check itself failed
            errors.append(type(error).__name__)
            left = ["(the leftover check failed)"]
        results["cleanup"] = {
            "documents_found_before_delete": found,
            "delete_errors": errors,
            "documents_left": left,
            "passed": not left and not errors,
        }
        results["writes"] = {
            "child_process_sets": child_writes,
            "parent_sets": count.sets,
            "parent_deletes": count.deletes,
            "total": child_writes + count.total,
            "passed": child_writes + count.total < 150,
        }
    results["passed"] = all(
        part.get("passed") for part in results.values() if isinstance(part, dict)
    )
    return results


async def live_main(args: argparse.Namespace) -> int:
    if not args.project or not args.output:
        raise SystemExit("--live needs --project and --output.")
    path = Path(args.output)
    if path.exists():
        raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
    started = time.perf_counter()
    if args.emulator_dry_run:
        if not args.project.startswith("demo-"):
            raise SystemExit("The emulator dry run needs a demo- project.")
        port = free_port()
        emulator = start_emulator(port)
        try:
            live = await run_live(args.project, emulator_host=f"127.0.0.1:{port}")
        finally:
            stop_emulator(emulator)
    else:
        live = await run_live(args.project)
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "scope": "T-STATE-01 live part: AsyncFirestoreSaver against the real Firestore "
        "database with the caller's ADC (owner decision 2026-10-27T23:33:27Z)",
        "live": live,
        "seconds": round(time.perf_counter() - started, 1),
        "passed": bool(live["passed"]),
        "limitations": "No instance replacement (T-LIVE-07 in M8); no TTL policy (M8); the "
        "documents counted are those found before cleanup.",
    }
    text = json.dumps(report, indent=2, sort_keys=True, default=str)
    path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", help="Fresh evidence path to write.")
    parser.add_argument("--live", action="store_true", help="The bounded live check.")
    parser.add_argument("--project", help="The project for --live (passed explicitly).")
    parser.add_argument(
        "--emulator-dry-run",
        action="store_true",
        help="With --live: run the same steps on the local emulator (a demo- project).",
    )
    parser.add_argument("--child-turns", nargs=3, help=argparse.SUPPRESS)
    parser.add_argument("--child-live-turns", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child_turns:
        thread_id, collection, turns = args.child_turns
        print(json.dumps(asyncio.run(graph_turns(thread_id, collection, int(turns)))))
        return 0
    if args.child_live_turns:
        thread_id, collection, turns, project = args.child_live_turns
        count = WriteCount()
        answers = asyncio.run(
            graph_turns(thread_id, collection, int(turns), project, LIVE_TTL_DAYS, count)
        )
        print(json.dumps({"answers": answers, "writes": count.total}))
        return 0
    if args.live:
        return asyncio.run(live_main(args))
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
