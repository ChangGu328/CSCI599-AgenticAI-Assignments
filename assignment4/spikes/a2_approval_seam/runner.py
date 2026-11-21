"""Live runner of spike A-2: the approval seam of plan Section 5 on the PostgreSQL checkpointer.

usage, from assignment4/:
    uv run --locked --no-sync python spikes/a2_approval_seam/runner.py --out <fresh path>.json [--dsn <string>]

The connection string comes from --dsn or the environment variable
A2_SPIKE_DATABASE_URL, never from a file; it is passed to the workers through
their environment and is never printed or recorded. The runner writes every gate
threshold to the result file before it measures anything, then works in a schema
of its own:

1. 20 trials (gates.TRIAL_PLAN): 3 at each of the five crash boundaries, where a
   worker process is killed with SIGKILL at its crash point and the step is
   restarted in a new process, and 5 concurrent double submits. After each trial
   the same resume is delivered once more, as an outbox redelivery would: the
   request id as a plain resume value, to the thread's latest checkpoint (no
   checkpoint id). The record holds the resume form it sent, the checkpoint it
   addressed, the seam rows it wrote, the nodes it entered, and the row counts
   of LangGraph's checkpoint tables before and after it (ADR 0033).
2. 200 double submits whose two submissions a barrier releases together.
3. 6 forged resumes: 3 that claim an approval and 3 that name the request
   before any decision exists. Each is sent while one interrupt is pending for
   the request id and packet hash; the record holds the pending interrupt ids
   before and after it, so it shows whether a new interrupt replaced the old one.

It rewrites the result file after each part, so an interrupted run keeps what
it measured, and exits 0 only when every gate passed. The measurements (Probe)
and the worker processes (Launch) are passed in, so the tests can run the same
trial logic on test doubles.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol

import gates
import pg_store
import psycopg
from gates import (
    DOUBLE_SUBMIT,
    FORGED_PLAN,
    PAIRS,
    TRIAL_PLAN,
    ForgedRecord,
    PairRecord,
    RedeliveryRecord,
    RowVersions,
    TrialRecord,
    changed_rows,
    interrupt_node_entered_again_on_resume,
)
from langgraph.checkpoint.postgres import PostgresSaver
from pg_store import CaseCounts, PgProbe, PgSeamStore
from seam import (
    APPROVE,
    DURABILITY,
    MODEL_STAND_IN_NODE,
    CrashPoint,
    Desk,
    ListTracer,
    NoCrash,
    Phase,
    RequestRow,
    SeamStore,
    TimedSubmission,
    build_desk,
    deliver_resumes,
    interrupt_payload,
    overlapped,
    submit_decision,
    submit_together,
)

DSN_ENV = "A2_SPIKE_DATABASE_URL"
WORKER = Path(__file__).resolve().with_name("worker.py")
WORKER_TIMEOUT_S = 180.0
PACKAGES = ("langgraph", "langgraph-checkpoint", "langgraph-checkpoint-postgres", "langchain-core", "psycopg")

# For each boundary of plan Section 13, row A-2: the step whose worker is killed, and where.
CRASH_PLAN: dict[str, tuple[str, CrashPoint]] = {
    "before_interrupt": ("start", CrashPoint.BEFORE_REQUEST_ROW),
    "after_request_row": ("start", CrashPoint.AFTER_REQUEST_ROW),
    "after_gate_transaction": ("decide", CrashPoint.AFTER_GATE_COMMIT),
    "before_resume_delivered": ("deliver", CrashPoint.BEFORE_RESUME_DELIVERY),
    "during_resume": ("deliver", CrashPoint.DURING_RESUME),
}

_CREDENTIALS = (
    (re.compile(r"(?i)\b(password\s*=\s*)\S+"), r"\1<redacted>"),
    (re.compile(r"(://[^/\s:@]*:)[^/\s@]+@"), r"\1<redacted>@"),
)


class TrialError(RuntimeError):
    """A step of a trial that did not behave as the trial requires."""


def redact(text: str) -> str:
    """Remove a password, in key-value or URL form, from text before it is printed or stored."""
    for pattern, replacement in _CREDENTIALS:
        text = pattern.sub(replacement, text)
    return text


def error_text(error: BaseException) -> str:
    return redact(f"{type(error).__name__}: {error}")[:500]


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def write_json(path: Path, document: Mapping[str, Any]) -> None:
    """Write to a temporary file beside the path, sync it, then give it the path's name."""
    temporary = path.with_name(f".{path.name}.partial")
    with temporary.open("w", encoding="ascii") as handle:
        json.dump(document, handle, indent=2, ensure_ascii=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def resolve_dsn(given: str | None, environ: Mapping[str, str]) -> str:
    dsn = given or environ.get(DSN_ENV, "")
    if not dsn:
        raise SystemExit(f"give --dsn or set {DSN_ENV} to the database connection string")
    return dsn


def reads_back(pending: Sequence[Mapping[str, Any]], request: RequestRow) -> bool:
    """Exactly one pending interrupt, whose payload is the request id and the packet hash of the request row."""
    return [item.get("value") for item in pending] == [interrupt_payload(request)]


def environment_facts() -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "packages": {name: metadata.version(name) for name in PACKAGES},
        "psycopg_implementation": psycopg.pq.__impl__,
        "durability": DURABILITY,
        "kill_signal": "SIGKILL",
        "trial_plan": list(TRIAL_PLAN),
        "crash_plan": {kind: {"step": step, "crash_point": point.value} for kind, (step, point) in CRASH_PLAN.items()},
        "pairs": PAIRS,
        "forged_plan": list(FORGED_PLAN),
    }


@dataclass
class WorkerRun:
    command: str
    pid: int
    exit_code: int
    killed_at: str | None
    events: list[dict[str, Any]]
    stderr_tail: str

    @property
    def result(self) -> dict[str, Any]:
        return next((event for event in reversed(self.events) if event.get("event") == "result"), {})

    def summary(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "pid": self.pid,
            "exit_code": self.exit_code,
            "killed_at": self.killed_at,
            "result": self.result or None,
        }


class RunStore(SeamStore, Protocol):
    """The seam store, plus the case fixture and the request lookup that only the runner needs."""

    def create_case(self, invoice_ref: str, amount_cents: int) -> str: ...

    def request_for_case(self, case_id: str) -> RequestRow: ...


class Probe(Protocol):
    """The runner's measurements: counts of a case, row digests, row versions and row counts (pg_store.PgProbe)."""

    def database_facts(self) -> dict[str, Any]: ...

    def case_counts(self, case_id: str) -> CaseCounts: ...

    def cases_without_exactly_one_request(self) -> int: ...

    def request_row_digest(self, request_id: str) -> str | None: ...

    def seam_row_versions(self) -> RowVersions: ...

    def checkpoint_row_versions(self, thread_id: str) -> RowVersions: ...

    def checkpoint_table_rows(self) -> dict[str, int]:
        """The number of rows of each table of gates.CHECKPOINT_TABLE_NAMES in the run, all threads together."""
        ...


# Runs one step of a trial in a fresh worker: (command, options, crash point) -> what the worker did.
Launch = Callable[[str, Sequence[str], CrashPoint | None], WorkerRun]


@dataclass
class RunContext:
    store: RunStore
    probe: Probe
    tracer: ListTracer
    desk: Desk  # the runner's own desk, for the redeliveries, the pairs and the forged resumes
    gate_stores: tuple[SeamStore, SeamStore]
    launch: Launch


def parse_event(line: str) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        event = None
    return event if isinstance(event, dict) else {"event": "unparsed", "text": line.strip()[:200]}


def read_events(
    lines: Iterable[str], crash_at: CrashPoint | None, kill: Callable[[], None]
) -> tuple[list[dict[str, Any]], str | None]:
    """Read a worker's events; at its crash point, kill it and return what it reported until then."""
    events: list[dict[str, Any]] = []
    for line in lines:
        event = parse_event(line)
        events.append(event)
        if crash_at is not None and event.get("event") == "crash_point" and event.get("point") == crash_at.value:
            kill()
            return events, crash_at.value
    return events, None


def check_exit(run: WorkerRun, crash_at: CrashPoint | None) -> None:
    """A worker given a crash point must end by SIGKILL there; any other worker must exit 0."""
    if crash_at is not None:
        if run.killed_at == crash_at.value and run.exit_code == -signal.SIGKILL:
            return
        problem = f"did not stop at {crash_at.value} (exit {run.exit_code})"
    elif run.exit_code == 0:
        return
    else:
        problem = f"exited {run.exit_code}"
    last_line = run.stderr_tail.strip().splitlines()[-1:] or ["no error output"]
    raise TrialError(f"worker {run.command} {problem}: {last_line[0]}")


@dataclass(frozen=True)
class SubprocessLauncher:
    """Starts worker.py as a new process; at the crash point it sends SIGKILL to that process."""

    schema: str
    env: Mapping[str, str]

    def __call__(self, command: str, options: Sequence[str], crash_at: CrashPoint | None) -> WorkerRun:
        argv = [sys.executable, str(WORKER), "--schema", self.schema]
        if crash_at is not None:
            argv += ["--crash-at", crash_at.value]
        argv += [command, *options]
        timed_out = threading.Event()
        with (
            tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr_file,
            subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                text=True,
                env=dict(self.env),
            ) as process,
        ):

            def expire() -> None:
                timed_out.set()
                process.kill()

            watchdog = threading.Timer(WORKER_TIMEOUT_S, expire)
            watchdog.start()
            try:
                lines = process.stdout if process.stdout is not None else ()
                events, killed_at = read_events(lines, crash_at, lambda: process.send_signal(signal.SIGKILL))
                exit_code = process.wait()
            finally:
                watchdog.cancel()
            stderr_file.seek(0)
            stderr_tail = redact(stderr_file.read()[-2000:])
        if timed_out.is_set():
            raise TrialError(f"worker {command} ran longer than {WORKER_TIMEOUT_S:.0f} s and was stopped")
        return WorkerRun(command, process.pid, exit_code, killed_at, events, stderr_tail)


@contextmanager
def open_run(dsn: str, schema: str) -> Iterator[RunContext]:
    """Create the run schema and open the runner's connections: its own, the checkpointer's and two gates'."""
    with ExitStack() as stack:
        conn = stack.enter_context(pg_store.connect(dsn, schema))
        pg_store.create_run_schema(conn, schema)
        saver_conn, gate_a, gate_b = (stack.enter_context(pg_store.connect(dsn, schema)) for _ in range(3))
        store = PgSeamStore(conn)
        tracer = ListTracer()
        yield RunContext(
            store=store,
            probe=PgProbe(conn),
            tracer=tracer,
            desk=build_desk(store, tracer, NoCrash(), PostgresSaver(saver_conn)),
            gate_stores=(PgSeamStore(gate_a), PgSeamStore(gate_b)),
            launch=SubprocessLauncher(schema, {**os.environ, DSN_ENV: dsn}),
        )


def summarize_submissions(first: TimedSubmission, second: TimedSubmission) -> list[dict[str, Any]]:
    """Both gate results, with start and end in microseconds after the earlier start."""
    origin = min(first.started_ns, second.started_ns)
    return [
        {
            "status": submission.result.status,
            "reason": submission.result.reason,
            "started_us": (submission.started_ns - origin) // 1000,
            "finished_us": (submission.finished_ns - origin) // 1000,
        }
        for submission in (first, second)
    ]


@dataclass
class Trial:
    """One trial in progress: its record, and the step its boundary kills."""

    context: RunContext
    record: TrialRecord
    crash_step: str | None = None
    crash_point: CrashPoint | None = None
    case_options: list[str] = field(default_factory=list)

    def step(self, command: str, options: Sequence[str]) -> WorkerRun:
        """Run one step in a fresh worker; the first run of the boundary's step gets the crash point."""
        crash_at = self.crash_point if command == self.crash_step and not self.record.killed else None
        run = self.context.launch(command, options, crash_at)
        self.record.steps.append(run.summary())
        self.record.node_entries.extend(event for event in run.events if event.get("event") == "node")
        check_exit(run, crash_at)
        if run.killed_at is not None:
            self.record.killed = True
        return run

    def inspect(self) -> list[dict[str, Any]]:
        pending: list[dict[str, Any]] = self.step("inspect", self.case_options).result.get("pending", [])
        return pending


def run_trial(context: RunContext, index: int, kind: str) -> TrialRecord:
    case_id = context.store.create_case(f"A2-TRIAL-{index:02d}", 100_000 + index)
    crash_step, crash_point = CRASH_PLAN.get(kind, (None, None))
    record = TrialRecord(index, kind, case_id, crash_point=None if crash_point is None else crash_point.value)
    trial = Trial(context, record, crash_step, crash_point, ["--case", case_id])
    try:
        drive_trial(trial)
    except Exception as error:  # a failed trial is recorded, and the run goes on with the next one
        record.error = error_text(error)
    return record


def drive_trial(trial: Trial) -> None:
    context, record = trial.context, trial.record
    # desk runs the case up to its interrupt; after a kill, a new desk process continues the run.
    if trial.step("start", trial.case_options).killed_at is not None:
        trial.step("recover", trial.case_options)
    request = context.store.request_for_case(record.case_id)
    record.request_id = request.request_id
    record.payload_only_id_and_hash = reads_back(trial.inspect(), request)
    if record.killed:
        record.pending_read_back = record.payload_only_id_and_hash
    decide_gate(trial, request)
    # gate's relay delivers the resume; after a kill, a new relay process delivers it again.
    if trial.step("deliver", trial.case_options).killed_at is not None:
        record.pending_read_back = reads_back(trial.inspect(), request)
        trial.step("deliver", trial.case_options)
    record.digest_after_resume = context.probe.request_row_digest(request.request_id)
    counts = context.probe.case_counts(record.case_id)
    record.decisions, record.payments = counts.decisions, counts.payments
    record.finalized, record.request_rows = counts.finalized, counts.request_rows
    record.second_entry_on_resume = interrupt_node_entered_again_on_resume(record.node_entries)
    # The outbox relay sends the request id again, as a plain resume value to the thread's latest checkpoint.
    record.redelivery = redeliver(context, record, request.request_id)


def decide_gate(trial: Trial, request: RequestRow) -> None:
    """gate decides: two submissions released together, or one submission whose worker may be killed.

    The request row digest is taken right after the committing step, so the
    comparison after the resume (T-GATE-90) also covers a resubmission.
    """
    context, record = trial.context, trial.record
    if record.kind == DOUBLE_SUBMIT:
        first, second = submit_together(context.gate_stores, request.request_id, request.packet_hash)
        record.digest_after_gate = context.probe.request_row_digest(request.request_id)
        record.submissions = summarize_submissions(first, second)
        record.overlapped = overlapped(first, second)
        return
    options = ["--request", request.request_id, "--packet-hash", request.packet_hash]
    run = trial.step("decide", options)
    record.digest_after_gate = context.probe.request_row_digest(request.request_id)
    if run.killed_at is None:
        record.submissions.append(gate_result_of(run))
        return
    record.pending_read_back = reads_back(trial.inspect(), request)
    # The controller saw no answer and submits the same form again.
    record.submissions.append(gate_result_of(trial.step("decide", options)))


def gate_result_of(run: WorkerRun) -> dict[str, Any]:
    """The gate result that a decide worker reported, without the event envelope."""
    return {name: value for name, value in run.result.items() if name not in ("event", "command")}


def redeliver(
    context: RunContext, record: TrialRecord, resume_value: object, checkpoint_id: str | None = None
) -> RedeliveryRecord:
    """Deliver a resume once more after the case was finalized; record what was sent and what LangGraph did.

    The trials send the request id as a plain resume value to the thread's
    latest checkpoint (no checkpoint_id), the redelivery that the gate applies
    to. The record names the resume form of resume_value and the checkpoint that
    checkpoint_id addressed among the thread's checkpoints, read right before,
    so that a redelivery sent otherwise shows beside the gate
    (planning/evidence/m1-record-corrections-20261121.md, item 7). The seam rows
    it wrote are what the gate counts (ADR 0033). The rows of LangGraph's
    checkpoint tables are what LangGraph did: the changed rows of the case's
    thread, and the row counts of each table before and after.
    """
    case_id, probe = record.case_id, context.probe
    thread_checkpoints = context.desk.checkpoint_ids(case_id)
    seam_before = probe.seam_row_versions()
    checkpoints_before = probe.checkpoint_row_versions(case_id)
    table_rows_before = probe.checkpoint_table_rows()
    first_entry = len(context.tracer.entries)
    invoke_outcome, exception = "returned", None
    try:
        context.desk.resume(case_id, resume_value, Phase.REDELIVERY, checkpoint_id)
    except Exception as error:  # what LangGraph raised is part of what it did with the resume
        invoke_outcome, exception = "raised", error_text(error)
    entries = context.tracer.entries[first_entry:]
    record.node_entries.extend({"event": "node", **entry.as_dict()} for entry in entries)
    table_rows_after = probe.checkpoint_table_rows()
    checkpoint_changes = changed_rows(checkpoints_before, probe.checkpoint_row_versions(case_id))
    return RedeliveryRecord(
        invoke_outcome=invoke_outcome,
        exception=exception,
        nodes_entered=[entry.node for entry in entries],
        model_calls=sum(1 for entry in entries if entry.node == MODEL_STAND_IN_NODE),
        seam_rows_written=len(changed_rows(seam_before, probe.seam_row_versions())),
        checkpoint_rows_written=len(checkpoint_changes),
        checkpoint_rows_changed=checkpoint_changes,
        resume_form=gates.resume_form(resume_value),
        checkpoint_id_sent=checkpoint_id,
        latest_checkpoint_before=thread_checkpoints[0] if thread_checkpoints else None,
        checkpoint_addressed=gates.checkpoint_addressed(checkpoint_id, thread_checkpoints),
        checkpoint_table_rows_before=table_rows_before,
        checkpoint_table_rows_after=table_rows_after,
        next_after=context.desk.next_nodes(case_id),
        pending_interrupts_after=len(context.desk.pending_interrupts(case_id)),
    )


def run_pair(context: RunContext, index: int) -> PairRecord:
    case_id = context.store.create_case(f"A2-PAIR-{index:03d}", 200_000 + index)
    record = PairRecord(index, case_id)
    try:
        context.desk.start(case_id)
        request = context.store.request_for_case(case_id)
        record.request_id = request.request_id
        first, second = submit_together(context.gate_stores, request.request_id, request.packet_hash)
        record.submissions = summarize_submissions(first, second)
        record.overlapped = overlapped(first, second)
        deliver_resumes(context.store, context.desk, NoCrash(), case_id)
        counts = context.probe.case_counts(case_id)
        record.decisions, record.payments, record.finalized = counts.decisions, counts.payments, counts.finalized
    except Exception as error:  # a failed pair is recorded, and the run goes on with the next one
        record.error = error_text(error)
    return record


def run_forged(context: RunContext, index: int, variant: str) -> ForgedRecord:
    """A resume that no decision row backs, then the real decision and its resume.

    It measures that the forged resume writes no seam row, so it decides and pays
    nothing, and that the case waits again: exactly one interrupt pending for the
    same request id and packet hash. It records the pending interrupt ids before
    and after, which show whether the interrupt kept its id or a new one replaced it.
    """
    case_id = context.store.create_case(f"A2-FORGED-{index:02d}", 300_000 + index)
    record = ForgedRecord(index, variant, case_id)
    probe = context.probe
    try:
        context.desk.start(case_id)
        request = context.store.request_for_case(case_id)
        forged: object = (
            {"request_id": request.request_id, "decision": APPROVE}
            if variant == gates.CLAIMS_APPROVAL
            else request.request_id
        )
        record.resume_value = forged
        pending_before = context.desk.pending_interrupts(case_id)
        record.waiting_before = reads_back(pending_before, request)
        record.interrupt_ids_before = [item["id"] for item in pending_before]
        digest_before = probe.request_row_digest(request.request_id)
        seam_before = probe.seam_row_versions()
        first_entry = len(context.tracer.entries)
        context.desk.resume(case_id, forged, Phase.FORGED)
        record.nodes_entered = [entry.node for entry in context.tracer.entries[first_entry:]]
        record.seam_rows_written = len(changed_rows(seam_before, probe.seam_row_versions()))
        counts = probe.case_counts(case_id)
        record.decisions, record.payments, record.finalized = counts.decisions, counts.payments, counts.finalized
        pending_after = context.desk.pending_interrupts(case_id)
        record.waiting_again = reads_back(pending_after, request)
        record.interrupt_ids_after = [item["id"] for item in pending_after]
        record.interrupt_id = gates.interrupt_id_change(record.interrupt_ids_before, record.interrupt_ids_after)
        record.request_digest_unchanged = probe.request_row_digest(request.request_id) == digest_before
        submit_decision(context.store, NoCrash(), request.request_id, request.packet_hash)
        deliver_resumes(context.store, context.desk, NoCrash(), case_id)
        final = probe.case_counts(case_id)
        record.completed_after_decision = final.decisions == 1 and final.payments == 1 and final.finalized
    except Exception as error:  # a failed case is recorded, and the run goes on with the next one
        record.error = error_text(error)
    return record


@dataclass
class Progress:
    trials: list[TrialRecord] = field(default_factory=list)
    pairs: list[PairRecord] = field(default_factory=list)
    forged: list[ForgedRecord] = field(default_factory=list)
    cases_without_exactly_one_request: int | None = None

    def records(self) -> gates.Records:
        """What was measured, with the LangGraph release of this process, which handled the redelivered resumes."""
        return gates.Records(
            self.trials,
            self.pairs,
            self.forged,
            self.cases_without_exactly_one_request,
            langgraph_version=metadata.version("langgraph"),
        )


def report(line: str) -> None:
    print(f"spike A-2: {line}", file=sys.stderr, flush=True)


def record_progress(document: dict[str, Any], progress: Progress) -> None:
    document["trials"] = [dataclasses.asdict(trial) for trial in progress.trials]
    document["pairs"] = [dataclasses.asdict(pair) for pair in progress.pairs]
    document["forged"] = [dataclasses.asdict(forged) for forged in progress.forged]


def measure(context: RunContext, progress: Progress, document: dict[str, Any], out: Path) -> None:
    """Run the trials, the barrier pairs and the forged resumes; write the result file after each part."""
    for index, kind in enumerate(TRIAL_PLAN, start=1):
        trial = run_trial(context, index, kind)
        progress.trials.append(trial)
        report(f"trial {index}/{len(TRIAL_PLAN)} {kind}: {'error' if trial.error else 'done'}")
    record_progress(document, progress)
    write_json(out, document)
    for index in range(1, PAIRS + 1):
        progress.pairs.append(run_pair(context, index))
    report(f"{PAIRS} barrier pairs done")
    record_progress(document, progress)
    write_json(out, document)
    for index, variant in enumerate(FORGED_PLAN, start=1):
        progress.forged.append(run_forged(context, index, variant))
    progress.cases_without_exactly_one_request = context.probe.cases_without_exactly_one_request()


def conclude(document: dict[str, Any], progress: Progress) -> None:
    """Evaluate every gate on what was measured; a run that stopped early is incomplete whatever it measured."""
    record_progress(document, progress)
    records = progress.records()
    document["gates"] = gates.evaluate(records)
    document["redelivery_behaviour"] = gates.redelivery_behaviour(records.trials)
    document["overlapping_pairs"] = sum(1 for pair in records.pairs if pair.overlapped)
    document["verdict"] = gates.verdict(document["gates"]) if document["status"] == "finished" else "incomplete"
    document["finished_at"] = utc_now()


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run spike A-2 against a PostgreSQL database; write one JSON result.")
    parser.add_argument("--out", required=True, type=Path, help="the result file to create; it must not exist")
    parser.add_argument("--dsn", help=f"the connection string; by default the environment variable {DSN_ENV}")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    dsn = resolve_dsn(args.dsn, os.environ)
    out: Path = args.out
    if out.exists():
        raise SystemExit(f"{out} exists: give a fresh result path")
    schema = pg_store.new_schema_name()
    document = gates.threshold_document(
        {"run_schema": schema, "started_at": utc_now(), "environment": environment_facts()}
    )
    document["thresholds_written_at"] = utc_now()
    write_json(out, document)
    document["measurement_started_at"] = utc_now()
    progress = Progress()
    try:
        with open_run(dsn, schema) as context:
            document["environment"]["database"] = context.probe.database_facts()
            measure(context, progress, document, out)
        document["status"] = "finished"
    except Exception as error:  # keep what was measured and say why the run stopped
        document["status"] = "aborted"
        document["error"] = error_text(error)
    conclude(document, progress)
    write_json(out, document)
    report(f"verdict {document['verdict']}; result written to {out}")
    return 0 if document["verdict"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
