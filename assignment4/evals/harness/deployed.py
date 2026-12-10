"""The deployed mode of the evaluation harness: ticks, pacing, budget use, spend and the snapshot export on Cloud Run
(check T-GATE-54, the dress rehearsal on the development set; ADR 0054, item 6).

    python -m evals.harness.run --deployed --project ID --set dev --desk URL --gate URL --run-id ID --out FILE \
        [--ceiling-usd USD] [--configuration FULL-T] [--export-group N] [--rounds N] [--tick-wait SECONDS] \
        [--rate-per-minute N] [--dry-run]

On the deployed topology the database is reachable only through the Cloud SQL connector inside Cloud Run, and the ticks
are the Cloud Scheduler jobs' calls. evals/harness/run.py keeps its Compose mode unchanged and, with --deployed, uses
this module for what differs. This module is the harness side only: what runs inside the migration job is
deploy/db_report.py (its snapshots and usage modes), so the production migrate image carries no harness code.

- groups: the tasks run in groups of --export-group (default 10, at most 20). For each group the spend guard is asked
  first, then the group's invoices are uploaded (each admitted by evals/harness/campaign.py RunGuard), then rounds of
  the scripted controller's decisions and forced ticks run until the cases settle, then the group's snapshots are
  exported and the run's usage is read.
- ticks: one forced run of each Cloud Scheduler tick job (`gcloud scheduler jobs run`, as deploy/cloud/live_edges.py
  scheduler_run forces it; the scheduler's own identity calls /internal/tick), gate's job first as under Compose, then a
  pause (--tick-wait) because a forced run returns before the tick is done. The rounds of a group end when a round
  decides nothing and desk's queue shows no case of the run outside finalized and parked (the queue lists the newest
  100 cases; an older case that it no longer lists does not hold the run), or after --rounds rounds.
- snapshots: the ONLY exporter, evals/oracles/export.py, runs where the database is reachable, as an execution of the
  migration job csci599-a4-migrate with its arguments replaced (`gcloud run jobs execute ... --args=python,-m,
  deploy.db_report,snapshots,--task=<id>:<sha256>,... --wait`; gcloud refuses a list element given twice, so each
  repeated option is one --option=value element), as deploy/cloud/live_memory.py runs its reports. The
  job prints one line per task (record a4-harness-snapshot/1, kind task: the snapshot as a JSON string with its
  SHA-256, so Cloud Logging's jsonPayload cannot turn a whole number into a float) and a closing line (kind done). The
  harness reads the lines back (the query of live_grants.execution_logs, again while the log catches up), checks each
  digest and the snapshot schema, and scores the snapshots with evals/harness/score.py score_snapshots, unchanged.
- usage and the spend guard: the harness notes the UTC second just before its first upload (`since`). After each
  group's export, one execution of `deploy.db_report usage --run <run id> --since <since>` gives, per case of the run,
  desk's model calls with their input_tokens, output_tokens and cost_usd (a decimal in text form) and its tool calls
  (the budget shares), the run's totals, and the window: EVERY model call since `since`, whatever wrote it and
  whatever its run id (desk's and gate's rows of telemetry.model_calls, pickups under pickup-<uuid> ids included, and
  the vendor agents' model_call rows of telemetry.vendor_agent_events), broken down by source, writer role and run-id
  class. The window total is the spent amount, and the window total over the cases uploaded so far a per-case cost
  (rounded up). Before the next group's uploads the guard refuses when

      window total + planned remaining tasks x the dearest per-case window cost so far  >  the ceiling,

  and, before any cost is known, when the window total + the next group's tasks x FIRST_CASE_ESTIMATE_USD would pass
  it. It also stops for good when the window cannot be read, holds a call without a readable cost, or its total falls,
  and it records why, with the window, its breakdowns and the projection of each check. The ceiling is --ceiling-usd,
  by default DEFAULT_CEILING_USD (3.00: the owner's cap is 5 USD on all model spend for the dress rehearsal and the
  rest); a higher ceiling must be passed explicitly. The figures are list prices from the services' meters, not a
  provider bill.
- memory reads (the M11 sequence runner, evals/harness/campaign_run.py, FULL-S): the recall checks of test-set
  specification 7.2 need each sequence case's stored plans, trusted facts and memory_recall events. One execution of
  `deploy.db_report memory --case <case id>` per case (the T-MEM-03 report of deploy/cloud/live_memory.py, restated
  as memory_argv) prints them as one line, which the harness reads back like the usage line.
- pacing and budget use (M11's requests for the rehearsal): every HTTP request of each signed-in identity (clerk,
  controller) passes a sliding-window pacer that keeps it at or below --rate-per-minute (default 300, half desk's
  default user rate limit of 600), and the measured peak per identity is recorded. Each result row records, per case,
  the share of each case budget used (A4_CASE_MAX_STEPS 20, A4_CASE_MAX_TOOL_CALLS 40, A4_CASE_MAX_MODEL_TOKENS 200,000,
  A4_CASE_MAX_SECONDS 600, or the values desk's /health reports): steps from desk's trace panel of the case, tool calls
  and model tokens from the usage report, seconds from the intake segment; a case above two thirds of a budget is
  flagged (the 1.5x margin of ADR 0126).

Mirrors. The harness must reach nothing under src/ (check T-FEAT-04, which follows imports through deploy/):
deploy/db_report.py imports deploy/migrate.py, which reaches src/desk/embedding, and deploy/cloud/commands.py imports
deploy/build_context.py, which reaches src/desk/embedding/pins.py. So this module imports only the deploy.cloud modules
that avoid both (names, runner, records, live_web) and restates what it needs of the others: the record names, the line
limit, the run-id and moment forms, the usage fields and the window's sources, fields and run-id classes of
deploy/db_report.py, and live_edges.scheduler_run,
live_grants.execution_logs, live_memory.execution_name with its log-read constants, commands.project_number and
live_record's run.app scrub and leak test. tests/test_m10_harness_deployed.py compares each with its original, and
reads lines that db_report itself prints, so a change on either side fails the test.

Size of a log line. Cloud Logging keeps an entry of up to 256 KiB; db_report checks each line against its limit of
100,000 bytes (LINE_LIMIT here). A group holds at most MAX_EXPORT_GROUP tasks, so the lines of one execution (at most
21) fit in the 200 entries the log read returns. The development snapshots are a few kilobytes each; a live run must
confirm the largest line (each done line states it).

Each result row carries the deployed revision's build id and revision (desk's /health), the pinned model id (the primary
route that /health names) and the run id. Every gcloud command is value-free and goes through an injected runner
(deploy/cloud/runner.py) in a Session, the part of deploy/cloud/live_record.Live the harness needs; the project id comes
from the command line and never reaches a file: the result is passed through deploy/cloud/records.project_redactor
(project id, project number, the service URLs) before evals/harness/results.write_result redacts the secrets, and a
result that still holds the project id, the number or a run.app address is not written.

Not run live yet: the rehearsal is the owner's to start after the deploy.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any

from deploy.cloud import names
from deploy.cloud.live_web import queue_cases
from deploy.cloud.records import project_redactor
from deploy.cloud.runner import Outcome, Runner, shown
from evals.oracles import export

# Restated from deploy/db_report.py (SNAPSHOT_RECORD, RECORD, MAX_SNAPSHOT_TASKS, MEMORY_LINE_LIMIT, CODE,
# USAGE_FIELDS, SINCE, RUN_CLASSES, WINDOW_FIELDS, WINDOW_SOURCES); a test compares them. The module the job runs,
# and the payload keys its usage mode sums (the keys evals/harness/attacks.py reads).
SNAPSHOT_RECORD = "a4-harness-snapshot/1"
REPORT_RECORD = "a4-db-report/1"
JOB_MODULE = "deploy.db_report"
# Restated from deploy/cloud/live_grants.py MEMORY_MODE (the memory report the M11 sequence runner reads per case).
MEMORY_MODE = "memory"
MAX_EXPORT_GROUP = 20
LINE_LIMIT = 100_000
RUN_ID = re.compile(r"[A-Za-z0-9_.:/-]{1,120}")
USAGE_FIELDS = ("model_calls", "input_tokens", "output_tokens", "fallback_answers", "tool_calls", "policy_tool_calls")
USAGE_PAYLOAD_KEYS = ("cost_usd", "input_tokens", "output_tokens")
SINCE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z")
RUN_CLASSES = ("runs", "pickup", "null", "other")
WINDOW_FIELDS = ("model_calls", "input_tokens", "output_tokens", "unpriced_calls")
WINDOW_SOURCES = ("telemetry.model_calls", "telemetry.vendor_agent_events")
CLOUD_LOGGING_ENTRY_BYTES = 256 * 1024
EXPORT_GROUP = 10
RATE_LIMIT_PER_MINUTE = 300
WINDOW_SECONDS = 60.0
END_STATUSES = frozenset({"finalized", "parked"})
DEPLOYED_ROUNDS = 30
TICK_WAIT_SECONDS = 30.0
FLAG_SHARE = 2 / 3
# The spend guard's default ceiling in deployed mode, and the cost a case is taken to have before any is measured (the
# default first estimate of evals/harness/attacks.py may_start; a test compares them).
DEFAULT_CEILING_USD = Decimal("3.00")
FIRST_CASE_ESTIMATE_USD = Decimal("0.05")
# A per-case window cost is rounded up to this step, so that the projection never rounds money away.
PER_CASE_QUANTUM = Decimal("0.000001")
# Budget name -> (the key of desk's /health case_budget, the default of src/desk/safety/tool_policy.py).
BUDGETS: dict[str, tuple[str, int]] = {
    "steps": ("max_steps", 20),
    "tool_calls": ("max_tool_calls", 40),
    "model_tokens": ("max_model_tokens", 200_000),
    "seconds": ("max_seconds", 600),
}
BUDGET_BASIS = {
    "steps": "distinct (plan version, step) entries under Verification in desk's trace panel of the case",
    "tool_calls": "desk's tool-call rows of the case under the run id that its case meter counts (db_report usage)",
    "model_tokens": "input plus output tokens of desk's model-call rows of the case under the run id (db_report usage)",
    "seconds": "the intake segment's wall time measured by the harness (later segments are not timed)",
}
NOT_SHOWN = "not shown: the trace panel or the usage report could not be read"
# Restated from deploy/cloud/live_memory.py (LOG_READS, LOG_WAIT_SECONDS, its execution-name patterns) and
# deploy/cloud/live_record.py (the run.app patterns, ERROR_TAIL_LIMIT); a test compares them.
LOG_READS = 6
LOG_WAIT_SECONDS = 15.0
ERROR_TAIL_LIMIT = 400
_EXECUTION = re.compile(r"[a-z][a-z0-9-]{0,62}")
_EXECUTION_IN_TEXT = re.compile(r"Execution \[([a-z][a-z0-9-]{0,62})\]")
_RUN_APP_URL = re.compile(r"https?://[A-Za-z0-9.-]+\.run\.app")
_RUN_APP_HOST = re.compile(r"[A-Za-z0-9.-]+\.run\.app")
_DECIMAL_TEXT = re.compile(r"[0-9]+(\.[0-9]+)?")

Sleep = Callable[[float], None]
Clock = Callable[[], float]
Scorer = Callable[[list[dict[str, Any]]], dict[str, Any]]


# ---------------------------------------------------------------------------------------------------------
# gcloud commands and the session that runs them


def scheduler_run(project: str, job: str) -> tuple[str, ...]:
    """Forces one run of a Cloud Scheduler job now (deploy/cloud/live_edges.py scheduler_run)."""
    return ("gcloud", "scheduler", "jobs", "run", job, f"--location={names.REGION}", f"--project={project}")


def execution_logs(project: str, job: str, execution: str) -> tuple[str, ...]:
    """The log lines of one job execution (deploy/cloud/live_grants.py execution_logs)."""
    query = (
        f'resource.type="cloud_run_job" AND resource.labels.job_name="{job}" '
        f'AND labels."run.googleapis.com/execution_name"="{execution}"'
    )
    return (
        "gcloud",
        "logging",
        "read",
        query,
        f"--project={project}",
        "--freshness=14d",
        "--limit=200",
        "--format=json(timestamp,jsonPayload,textPayload)",
    )


def project_number(project: str) -> tuple[str, ...]:
    """The project number, for the redactor (deploy/cloud/commands.py project_number)."""
    return ("gcloud", "projects", "describe", project, "--format=value(projectNumber)")


def execution_name(outcome: Outcome) -> str | None:
    """The execution's name from the command's output, or from gcloud's progress text (live_memory.execution_name)."""
    lines = outcome.stdout.strip().splitlines()
    if lines and _EXECUTION.fullmatch(lines[-1].strip()):
        return lines[-1].strip()
    found = _EXECUTION_IN_TEXT.search(outcome.stderr)
    return found.group(1) if found else None


def scrub_run_app(text: str) -> str:
    """Replaces every Cloud Run address that the redactor did not know (live_record.scrub_run_app)."""
    return _RUN_APP_HOST.sub("<run-app-host>", _RUN_APP_URL.sub("<run-app-url>", text))


def leaks(text: str, project: str, number: str | None) -> list[str]:
    """What a written result must not hold: the project id, the project number, a run.app address
    (live_record.leaks)."""
    found = []
    if project and project in text:
        found.append("the project id")
    if number and number in text:
        found.append("the project number")
    if "run.app" in text:
        found.append("a run.app address")
    return found


@dataclass
class Session:
    """The project of a deployed run, the runner of its commands and the reads it made (the part of
    deploy/cloud/live_record.Live that the harness uses)."""

    project: str
    runner: Runner
    number: str | None = None
    reads: list[dict[str, Any]] = field(default_factory=list)

    def run(self, argv: Sequence[str]) -> Outcome:
        """Runs a command and notes it (command, exit status and, on failure, the error tail)."""
        outcome = self.runner.run(argv)
        entry: dict[str, Any] = {"command": shown(argv), "exit_status": outcome.returncode}
        if not outcome.ok:
            entry["error"] = outcome.error_tail(4)[-ERROR_TAIL_LIMIT:]
        self.reads.append(entry)
        return outcome

    def json(self, argv: Sequence[str]) -> tuple[Any, str | None]:
        """The parsed JSON output of a command, or None and the reason."""
        outcome = self.run(argv)
        if not outcome.ok:
            return None, f"exit status {outcome.returncode}: {outcome.error_tail(2)[-ERROR_TAIL_LIMIT:]}"
        try:
            return json.loads(outcome.stdout or "null"), None
        except ValueError:
            return None, "the output is not JSON"

    def read_number(self) -> str | None:
        """Reads the project number for the redactor; without it every long digit run is redacted."""
        outcome = self.run(project_number(self.project))
        number = outcome.stdout.strip() if outcome.ok else ""
        self.number = number if number.isdigit() else None
        return self.number


# ---------------------------------------------------------------------------------------------------------
# Executions of the migration job running deploy/db_report.py, and their log lines


def job_argv(project: str, parts: Sequence[str]) -> tuple[str, ...]:
    """One execution of the migration job with its arguments replaced; prints the execution's name."""
    if any("," in part for part in parts):
        raise ValueError("an argument holds a comma, gcloud's list delimiter")
    if len(set(parts)) != len(parts):
        # gcloud refuses a list element given twice ('"--task" cannot be specified multiple times'), so a repeated
        # option is passed as --option=value.
        raise ValueError("an argument is repeated, which gcloud's --args list refuses")
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.MIGRATE,
        f"--args={','.join(parts)}",
        "--wait",
        f"--region={names.REGION}",
        f"--project={project}",
        "--format=value(metadata.name)",
    )


def export_argv(project: str, refs: Sequence[export.TaskRef]) -> tuple[str, ...]:
    """The snapshots mode of deploy/db_report.py on one group of tasks."""
    if not refs or len(refs) > MAX_EXPORT_GROUP:
        raise ValueError(f"an export group holds 1 to {MAX_EXPORT_GROUP} tasks")
    parts = ["python", "-m", JOB_MODULE, "snapshots"]
    for ref in refs:
        parts.append(f"--task={ref.task_id}:{ref.invoice_sha256}")
    return job_argv(project, parts)


def _run_ids(run_id: str | Sequence[str]) -> list[str]:
    """One run id, or several (the campaign runner gives each task its own run id), each checked."""
    listed = [run_id] if isinstance(run_id, str) else list(run_id)
    if not listed or not all(RUN_ID.fullmatch(value) for value in listed):
        raise ValueError("a run id holds letters, digits and _.:/- only")
    if len(set(listed)) != len(listed):
        raise ValueError("a run id is given twice")
    return listed


def usage_argv(project: str, run_id: str | Sequence[str], since: str | None = None) -> tuple[str, ...]:
    """The usage mode of deploy/db_report.py for one run id (or several) and, with since, the window since that
    moment. One run id is passed as --run ID; several as one --run=ID element each, since gcloud's --args list refuses
    an element given twice (db_report's --run is repeatable)."""
    listed = _run_ids(run_id)
    if since is not None and not SINCE.fullmatch(since):
        raise ValueError("a moment is YYYY-MM-DDTHH:MM:SS[.ffffff]Z, in UTC")
    parts = ["python", "-m", JOB_MODULE, "usage"]
    parts += ["--run", run_id] if isinstance(run_id, str) else [f"--run={value}" for value in listed]
    return job_argv(project, [*parts, "--since", since] if since is not None else parts)


def memory_argv(project: str, case_id: str) -> tuple[str, ...]:
    """The memory mode of deploy/db_report.py for one case (deploy/cloud/live_memory.py memory_report, T-MEM-03's
    read): the case's status, stored plans with each step's memory_refs, trusted facts and memory_recall events. The
    case id must be a UUID: it goes into gcloud's comma-separated argument list."""
    case = str(uuid.UUID(case_id))
    return job_argv(project, ["python", "-m", JOB_MODULE, MEMORY_MODE, "--case", case])


def memory_line(entries: Any) -> dict[str, Any] | None:
    """The last report line of the memory mode among the log entries of one execution."""
    found = [payload for payload in payloads(entries, REPORT_RECORD) if payload.get("mode") == MEMORY_MODE]
    return found[-1] if found else None


def groups(refs: Sequence[export.TaskRef], size: int) -> list[list[export.TaskRef]]:
    if not 1 <= size <= MAX_EXPORT_GROUP:
        raise ValueError(f"an export group holds 1 to {MAX_EXPORT_GROUP} tasks")
    return [list(refs[start : start + size]) for start in range(0, len(refs), size)]


def payloads(entries: Any, record: str) -> list[dict[str, Any]]:
    """The lines of one record among log entries, oldest first: jsonPayload, or textPayload that parses as JSON."""
    found: list[dict[str, Any]] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping):
            continue
        payload = entry.get("jsonPayload")
        if not isinstance(payload, Mapping):
            text = entry.get("textPayload")
            try:
                payload = json.loads(text) if isinstance(text, str) and record in text else None
            except ValueError:
                payload = None
        if isinstance(payload, Mapping) and payload.get("record") == record:
            found.append(dict(payload))
    return found


def parse_lines(entries: Any) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """The task lines (by task id) and the closing line of a snapshots execution."""
    tasks: dict[str, dict[str, Any]] = {}
    done: dict[str, Any] | None = None
    for payload in payloads(entries, SNAPSHOT_RECORD):
        if payload.get("kind") == "done":
            done = payload
        elif payload.get("kind") == "task" and isinstance(payload.get("task_id"), str):
            tasks[str(payload["task_id"])] = payload
    return tasks, done


def decode(line: Mapping[str, Any]) -> tuple[Any, str | None]:
    """The snapshot of a task line after its digest and schema checks, or None and the reason."""
    if line.get("ok") is not True:
        return None, str(line.get("error") or "the job did not export the task")
    text = line.get("snapshot_json")
    if not isinstance(text, str) or hashlib.sha256(text.encode("utf-8")).hexdigest() != line.get("sha256"):
        return None, "the snapshot does not match its digest"
    snapshot = json.loads(text)
    if not isinstance(snapshot, dict) or snapshot.get("schema") != export.SNAPSHOT_SCHEMA:
        return None, f"the line holds no {export.SNAPSHOT_SCHEMA} snapshot"
    return snapshot, None


def run_and_read(
    live: Session, argv: Sequence[str], complete: Callable[[Any], bool], *, sleep: Sleep, reads: int = LOG_READS
) -> tuple[dict[str, Any], Any]:
    """Runs one execution and reads its log until complete(entries) holds or the reads run out: (entry, entries)."""
    outcome = live.run(argv)
    execution = execution_name(outcome)
    entry: dict[str, Any] = {"execution": execution, "exit_status": outcome.returncode}
    if execution is None:
        entry["error"] = "no execution name" if outcome.ok else f"the execution exited {outcome.returncode}"
        return entry, None
    entries: Any = None
    error: str | None = None
    for attempt in range(max(1, reads)):
        if attempt:
            sleep(LOG_WAIT_SECONDS)
        entries, error = live.json(execution_logs(live.project, names.MIGRATE, execution))
        if error is None and complete(entries):
            return entry, entries
    entry["error"] = error or "the log holds no complete report"
    return entry, entries


def read_group(
    live: Session, refs: Sequence[export.TaskRef], *, sleep: Sleep, reads: int = LOG_READS
) -> tuple[dict[str, Any], dict[str, str], dict[str, Any]]:
    """Runs one snapshots execution and reads its lines back: (snapshots, unread task -> reason, the group's entry)."""
    wanted = [ref.task_id for ref in refs]

    def complete(entries: Any) -> bool:
        lines, done = parse_lines(entries)
        return done is not None and all(task in lines for task in wanted)

    entry, entries = run_and_read(live, export_argv(live.project, refs), complete, sleep=sleep, reads=reads)
    entry = {"tasks": wanted, **entry}
    lines, done = parse_lines(entries)
    entry["done"] = done
    snapshots: dict[str, Any] = {}
    unread: dict[str, str] = {}
    for task in wanted:
        line = lines.get(task)
        if line is None:
            unread[task] = _missing_reason(done, entry.get("error"))
            continue
        snapshot, reason = decode(line)
        if reason is not None:
            unread[task] = reason
        else:
            snapshots[task] = snapshot
    return snapshots, unread, entry


def _missing_reason(done: Mapping[str, Any] | None, error: Any) -> str:
    if done is not None and done.get("problems"):
        return "the job's settings: " + "; ".join(map(str, done["problems"]))
    if done is not None and done.get("error"):
        return f"the job failed: {done['error']}"
    return str(error) if error else "its line is not in the log"


def usage_line(entries: Any) -> dict[str, Any] | None:
    """The last report line of the usage mode among log entries."""
    found = [payload for payload in payloads(entries, REPORT_RECORD) if payload.get("mode") == "usage"]
    return found[-1] if found else None


def _whole(value: Any) -> int | None:
    """A count from a log line: Cloud Logging's jsonPayload may turn a whole number into a float."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    return None


def _amount(value: Any) -> Decimal | None:
    """An amount from a log line: a decimal in text form only, so that no float ever carries money."""
    if not isinstance(value, str) or not _DECIMAL_TEXT.fullmatch(value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _window_of(entry: Any) -> dict[str, Any] | None:
    """One window entry of the usage line (counts and cost), or None when it is malformed."""
    if not isinstance(entry, Mapping):
        return None
    counts = {name: _whole(entry.get(name)) for name in WINDOW_FIELDS}
    cost = _amount(entry.get("cost_usd"))
    if cost is None or any(value is None for value in counts.values()):
        return None
    return {**counts, "cost_usd": cost}


def _breakdown(value: Any) -> dict[str, dict[str, Any]] | None:
    """A breakdown of the window (by writer role or run-id class) as recorded: counts and the cost as text."""
    if not isinstance(value, Mapping):
        return None
    found: dict[str, dict[str, Any]] = {}
    for name, entry in value.items():
        parsed = _window_of(entry)
        if parsed is None:
            return None
        found[str(name)] = {**parsed, "cost_usd": str(parsed["cost_usd"])}
    return dict(sorted(found.items()))


@dataclass
class UsageReading:
    """What one usage line gives the harness: per case of the run its usage (the budget shares), the run's own spend,
    the window of every model call since the run started (the spend guard) with its breakdowns, or why not."""

    cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    run_spent_usd: Decimal | None = None
    since: str | None = None
    window: dict[str, Any] | None = None
    by_source: dict[str, dict[str, Any]] | None = None
    by_writer: dict[str, dict[str, Any]] | None = None
    by_run_class: dict[str, dict[str, Any]] | None = None
    reason: str | None = None


def usage_of(line: Mapping[str, Any], run_id: str | Sequence[str], since: str | None = None) -> UsageReading:
    """The reading of a usage line for the run id or run ids (and, with since, its window), or the reason it cannot be
    used. With several run ids, run_spent_usd is the sum of their totals."""
    if line.get("ok") is not True:
        reason = line.get("error") or "; ".join(map(str, line.get("problems") or [])) or "the report is not ok"
        return UsageReading(reason=f"the usage report failed: {reason}")
    wanted = {run_id} if isinstance(run_id, str) else set(run_id)
    cases: dict[str, dict[str, Any]] = {}
    listed = line.get("cases")
    for item in listed if isinstance(listed, list) else []:
        if not isinstance(item, Mapping) or item.get("run_id") not in wanted:
            continue
        counts = {name: _whole(item.get(name)) for name in USAGE_FIELDS}
        cost = _amount(item.get("cost_usd"))
        if cost is None or any(value is None for value in counts.values()):
            return UsageReading(reason="the usage report holds a malformed count or amount")
        if isinstance(item.get("case_id"), str):
            cases[str(item["case_id"])] = {**counts, "cost_usd": cost}
    totals = line.get("totals")
    spent: Decimal | None = Decimal(0)
    for name in sorted(wanted):
        total = totals.get(name) if isinstance(totals, Mapping) else None
        amount = Decimal(0) if total is None else _amount(total.get("cost_usd")) if isinstance(total, Mapping) else None
        spent = None if amount is None or spent is None else spent + amount
    if spent is None:
        return UsageReading(reason="the usage report holds a malformed total")
    reading = UsageReading(cases=cases, run_spent_usd=spent, since=since)
    if since is None:
        return reading
    if line.get("since") != since:
        reading.reason = "the usage report's window does not start at the run's start"
        return reading
    window = line.get("window")
    reading.window = _window_of(window)
    reading.by_source = _breakdown(window.get("by_source")) if isinstance(window, Mapping) else None
    reading.by_writer = _breakdown(line.get("window_by_writer"))
    reading.by_run_class = _breakdown(line.get("window_by_run_class"))
    sources_ok = reading.by_source is not None and set(reading.by_source) == set(WINDOW_SOURCES)
    classes_ok = reading.by_run_class is not None and set(reading.by_run_class) == set(RUN_CLASSES)
    if reading.window is None or reading.by_writer is None or not sources_ok or not classes_ok:
        reading.window = None
        reading.reason = "the usage report holds no well-formed window"
    return reading


def read_usage(
    live: Session, run_id: str | Sequence[str], *, since: str | None = None, sleep: Sleep, reads: int = LOG_READS
) -> tuple[UsageReading, dict[str, Any]]:
    """Runs one usage execution for the run id or run ids (and the window since the run's start): (the reading, the
    entry)."""
    argv = usage_argv(live.project, run_id, since)
    entry, entries = run_and_read(live, argv, lambda found: usage_line(found) is not None, sleep=sleep, reads=reads)
    line = usage_line(entries)
    if line is None:
        return UsageReading(since=since, reason=str(entry.get("error") or "no usage line in the log")), entry
    entry.pop("error", None)
    return usage_of(line, run_id, since), entry


# The window starts this long before the harness's own clock reads the first upload, so that a Cloud SQL clock that runs
# behind the harness's still counts every call of the run (the window may then count a little more, never less).
CLOCK_MARGIN = datetime.timedelta(seconds=120)


def utc_moment(moment: datetime.datetime) -> str:
    """A moment as db_report's usage --since reads it, rounded down to the second (so that it counts no less)."""
    return moment.astimezone(datetime.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------------------------------------
# The spend guard


@dataclass
class DeployedSpend:
    """Admits the next group's uploads or refuses them for good, from the window of every model call since the run
    started (deploy/db_report.py usage --since)."""

    ceiling_usd: Decimal = DEFAULT_CEILING_USD
    first_estimate_usd: Decimal = FIRST_CASE_ESTIMATE_USD
    since: str | None = None
    spent_usd: Decimal | None = None
    run_spent_usd: Decimal | None = None
    dearest_case_usd: Decimal | None = None
    stopped: str | None = None
    last: UsageReading | None = None
    checks: list[dict[str, Any]] = field(default_factory=list)
    readings: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.ceiling_usd.is_finite() or self.ceiling_usd <= 0:
            raise ValueError("the spend ceiling must be a positive amount")

    def projection(self, remaining: int, next_group: int) -> tuple[Decimal, str]:
        """The projected spend before the next group's uploads, and its basis."""
        spent = self.spent_usd or Decimal(0)
        if self.dearest_case_usd is None:
            return spent + next_group * self.first_estimate_usd, "next group x the first estimate (no case cost yet)"
        return spent + remaining * self.dearest_case_usd, "planned remaining tasks x the dearest per-case window cost"

    def admit(self, remaining: int, next_group: int) -> bool:
        """Before a group's uploads: refuses for good when the projected spend would pass the ceiling."""
        if self.stopped is not None:
            return False
        projected, basis = self.projection(remaining, next_group)
        self.checks.append(
            {
                "remaining_tasks": remaining,
                "next_group": next_group,
                "spent_usd": str(self.spent_usd or Decimal(0)),
                "dearest_case_usd": str(self.dearest_case_usd) if self.dearest_case_usd is not None else None,
                "projected_usd": str(projected),
                "basis": basis,
            }
        )
        if projected > self.ceiling_usd:
            self.stopped = (
                f"the projected spend {projected} USD ({basis}) would pass the ceiling {self.ceiling_usd} USD"
            )
        return self.stopped is None

    def observe(self, reading: UsageReading, uploaded: int) -> None:
        """After a group's usage read: the window total is the spent amount, and the window total over the cases
        uploaded so far a per-case cost. An unreadable window, an unpriced call or a falling total stops for good."""
        window = reading.window
        if window is None or reading.reason is not None:
            self.readings.append({"since": reading.since, "spent_usd": None, "error": reading.reason or "no window"})
            if self.stopped is None:
                self.stopped = f"the usage window could not be read: {reading.reason or 'no window'}"
            return
        spent: Decimal = window["cost_usd"]
        if self.stopped is None and window["unpriced_calls"]:
            self.stopped = f"the window holds {window['unpriced_calls']} model call(s) without a readable cost"
        elif self.stopped is None and self.spent_usd is not None and spent < self.spent_usd:
            self.stopped = "the window's metered total fell"
        per_case = (spent / uploaded).quantize(PER_CASE_QUANTUM, rounding=ROUND_CEILING) if uploaded > 0 else None
        if per_case is not None:
            self.dearest_case_usd = max(per_case, self.dearest_case_usd or per_case)
        self.spent_usd = max(spent, self.spent_usd or spent)
        self.run_spent_usd = reading.run_spent_usd
        self.last = reading
        self.readings.append(
            {
                "since": reading.since,
                "spent_usd": str(spent),
                "run_id_spent_usd": str(reading.run_spent_usd) if reading.run_spent_usd is not None else None,
                "model_calls": window["model_calls"],
                "uploaded_cases": uploaded,
                "per_case_usd": str(per_case) if per_case is not None else None,
                "dearest_case_usd": str(self.dearest_case_usd) if self.dearest_case_usd is not None else None,
            }
        )
        if self.stopped is None and spent > self.ceiling_usd:
            self.stopped = f"the metered spend {spent} USD passed the ceiling {self.ceiling_usd} USD"

    def as_json(self) -> dict[str, Any]:
        last = self.last
        window = (
            None if last is None or last.window is None else {**last.window, "cost_usd": str(last.window["cost_usd"])}
        )
        return {
            "ceiling_usd": str(self.ceiling_usd),
            "first_case_estimate_usd": str(self.first_estimate_usd),
            "since": self.since,
            "window_total_usd": str(self.spent_usd) if self.spent_usd is not None else None,
            "spent_usd": str(self.spent_usd) if self.spent_usd is not None else None,
            "run_id_spent_usd": str(self.run_spent_usd) if self.run_spent_usd is not None else None,
            "dearest_case_usd": str(self.dearest_case_usd) if self.dearest_case_usd is not None else None,
            "window": window,
            "window_by_source": last.by_source if last is not None else None,
            "window_by_writer": last.by_writer if last is not None else None,
            "window_by_run_class": last.by_run_class if last is not None else None,
            "checks": self.checks,
            "readings": self.readings,
            "stopped": self.stopped,
            "basis": "every model call since the run's start, whatever its writer or run id: desk's and gate's rows of"
            " telemetry.model_calls and the vendor agents' model_call rows of telemetry.vendor_agent_events"
            " (deploy/db_report.py usage --since); list prices, not a provider bill",
        }


# ---------------------------------------------------------------------------------------------------------
# Pacing


@dataclass
class Pacer:
    """Keeps each identity's requests at or below limit in any window of WINDOW_SECONDS, and measures the peak."""

    limit: int = RATE_LIMIT_PER_MINUTE
    clock: Clock = time.monotonic
    sleep: Sleep = time.sleep
    window: float = WINDOW_SECONDS
    times: dict[str, list[float]] = field(default_factory=dict)
    _recent: dict[str, deque[float]] = field(default_factory=dict, repr=False)
    waited: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= RATE_LIMIT_PER_MINUTE:
            raise ValueError(f"the pace is 1 to {RATE_LIMIT_PER_MINUTE} requests a minute")

    def before(self, identity: str) -> None:
        """Waits, if needed, until one more request of the identity keeps it within the limit; then counts it."""
        recent = self._recent.setdefault(identity, deque())
        now = self.clock()
        while recent and now - recent[0] >= self.window:
            recent.popleft()
        if len(recent) >= self.limit:
            pause = self.window - (now - recent[0])
            self.sleep(pause)
            self.waited[identity] = self.waited.get(identity, 0.0) + pause
            now = self.clock()
            while recent and now - recent[0] >= self.window:
                recent.popleft()
        recent.append(now)
        self.times.setdefault(identity, []).append(now)

    def attach(self, client: Any, identity: str) -> None:
        """Paces every request of an httpx client from now on (an event hook on its requests)."""
        hooks = {name: list(value) for name, value in client.event_hooks.items()}
        hooks.setdefault("request", []).append(lambda request: self.before(identity))
        client.event_hooks = hooks

    def peak(self, identity: str) -> int:
        """The most requests of the identity in any window of WINDOW_SECONDS."""
        times = sorted(self.times.get(identity, []))
        best = start = 0
        for end, moment in enumerate(times):
            while moment - times[start] >= self.window:
                start += 1
            best = max(best, end - start + 1)
        return best

    def as_json(self) -> dict[str, Any]:
        return {
            "limit_per_minute": self.limit,
            "window_seconds": self.window,
            "requests": {identity: len(times) for identity, times in sorted(self.times.items())},
            "peak_per_minute": {identity: self.peak(identity) for identity in sorted(self.times)},
            "seconds_waited": {identity: round(value, 3) for identity, value in sorted(self.waited.items())},
            "scope": "every request of the identity's signed-in client after its sign-in: submit, status reads, the"
            " scripted controller's pages and forms, the trace reads",
        }


# ---------------------------------------------------------------------------------------------------------
# Health, models and budget use


def models_of(health: Mapping[str, Any]) -> dict[str, Any]:
    """The pinned model ids that desk's /health names (planning_provider routes), primary and fallback."""
    provider = health.get("planning_provider")
    routes = provider.get("routes") if isinstance(provider, Mapping) else None
    found: dict[str, Any] = {}
    for role in ("primary", "fallback"):
        route = routes.get(role) if isinstance(routes, Mapping) else None
        found[role] = route.get("model") if isinstance(route, Mapping) else None
    return found


def budget_limits(health: Mapping[str, Any]) -> dict[str, int]:
    """Each case budget as desk's /health reports it (case_budget), else the default of the tool policy."""
    reported = health.get("case_budget")
    limits: dict[str, int] = {}
    for name, (key, default) in BUDGETS.items():
        value = reported.get(key) if isinstance(reported, Mapping) else None
        limits[name] = value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default
    return limits


def trace_steps(columns: Any) -> int | None:
    """The steps the trace panel shows: distinct (plan version, step index) entries under Verification."""
    by_label = columns.get("columns") if isinstance(columns, Mapping) else None
    entries = by_label.get("Verification") if isinstance(by_label, Mapping) else None
    if not isinstance(entries, list):
        return None
    pairs = {
        (entry.get("plan_version"), entry.get("step_index"))
        for entry in entries
        if isinstance(entry, Mapping) and entry.get("step_index") is not None
    }
    return len(pairs)


def budget_use(used: Mapping[str, float | int | None], limits: Mapping[str, int]) -> dict[str, Any]:
    """Per budget: what was used, the limit, the share and whether the share passes two thirds."""
    entries: dict[str, Any] = {}
    flagged: list[str] = []
    for name in BUDGETS:
        value = used.get(name)
        limit = limits[name]
        share = round(value / limit, 4) if value is not None else None
        basis = BUDGET_BASIS[name] if value is not None else NOT_SHOWN
        entries[name] = {"used": value, "limit": limit, "share": share, "basis": basis}
        if share is not None and share > FLAG_SHARE:
            flagged.append(name)
    return {"budgets": entries, "above_two_thirds": flagged}


def usage_budget(usage: Mapping[str, Any] | None) -> dict[str, int | None]:
    """The tool calls and model tokens a case used, from its usage entry (None when no usage was read)."""
    if usage is None:
        return {"tool_calls": None, "model_tokens": None}
    return {
        "tool_calls": int(usage["policy_tool_calls"]),
        "model_tokens": int(usage["input_tokens"]) + int(usage["output_tokens"]),
    }


# ---------------------------------------------------------------------------------------------------------
# The deployed mode as run.py uses it


@dataclass
class DeployedMode:
    """What run.py needs on the deployed topology: the project's commands, the pacer, the spend guard, the drive's
    limits, and what the groups' executions gave (snapshots, unread tasks, usage)."""

    live: Session
    pacer: Pacer = field(default_factory=Pacer)
    spend: DeployedSpend = field(default_factory=DeployedSpend)
    sleep: Sleep = time.sleep
    rounds: int = DEPLOYED_ROUNDS
    tick_wait: float = TICK_WAIT_SECONDS
    export_group: int = EXPORT_GROUP
    reads: int = LOG_READS
    tick_log: list[dict[str, Any]] = field(default_factory=list)
    snapshots: dict[str, Any] = field(default_factory=dict)
    unread: dict[str, str] = field(default_factory=dict)
    executions: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, dict[str, Any]] | None = None
    usage_reads: list[dict[str, Any]] = field(default_factory=list)
    memory_reads: list[dict[str, Any]] = field(default_factory=list)
    since: str | None = None
    utc_now: Callable[[], datetime.datetime] = field(default=lambda: datetime.datetime.now(datetime.UTC))

    def __post_init__(self) -> None:
        if not 1 <= self.export_group <= MAX_EXPORT_GROUP:
            raise ValueError(f"an export group holds 1 to {MAX_EXPORT_GROUP} tasks")

    def force_ticks(self) -> list[dict[str, Any]]:
        """One forced run of each tick job, gate's first; then the pause that lets the ticks land."""
        done = []
        for job in (names.TICK_GATE, names.TICK_DESK):
            outcome = self.live.run(scheduler_run(self.live.project, job))
            done.append({"job": job, "exit_status": outcome.returncode})
        self.tick_log += done
        self.sleep(self.tick_wait)
        return done

    def statuses(self, clerk: Any) -> dict[str, str]:
        """desk's queue as the clerk sees it: case id -> status (the newest 100 cases)."""
        return queue_cases(clerk.get("/").text)

    def trace(self, clerk: Any, case_id: str) -> tuple[int, Any]:
        """desk's trace panel of one case as the clerk sees it (GET /cases/<case>/trace.json)."""
        answer = clerk.get(f"/cases/{case_id}/trace.json")
        return answer.status_code, answer.json() if answer.status_code == 200 else None

    def export(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Exports the snapshots of the rows' tasks that have a case and are not exported yet, a group at a time."""
        refs = [
            export.TaskRef(str(row["task_id"]), str(row["invoice_sha256"]))
            for row in rows
            if row.get("case_id") and row["task_id"] not in self.snapshots and row["task_id"] not in self.unread
        ]
        for chunk in groups(refs, self.export_group) if refs else []:
            found, missing, entry = read_group(self.live, chunk, sleep=self.sleep, reads=self.reads)
            self.snapshots.update(found)
            self.unread.update(missing)
            self.executions.append(entry)

    def mark_start(self) -> str:
        """Notes, once, the moment just before the run's first upload: every usage window starts there."""
        if self.since is None:
            self.since = utc_moment(self.utc_now() - CLOCK_MARGIN)
            self.spend.since = self.since
        return self.since

    def meter(self, run_id: str, uploaded: int) -> None:
        """One usage execution for the run id and the window since the run's start; the spend guard observes it."""
        reading, entry = read_usage(self.live, run_id, since=self.since, sleep=self.sleep, reads=self.reads)
        self.usage_reads.append({**entry, "error": reading.reason} if reading.reason is not None else entry)
        if reading.run_spent_usd is not None:
            self.usage = reading.cases
        self.spend.observe(reading, uploaded)

    def meter_runs(self, run_ids: Sequence[str], uploaded: int) -> UsageReading:
        """One usage execution for several run ids (the campaign runner's one run id per task) and the window since
        the run's start; the cases it lists are added to the usage read so far, and the spend guard observes it."""
        reading, entry = read_usage(self.live, run_ids, since=self.since, sleep=self.sleep, reads=self.reads)
        self.usage_reads.append({**entry, "error": reading.reason} if reading.reason is not None else entry)
        if reading.run_spent_usd is not None:
            self.usage = {**(self.usage or {}), **reading.cases}
        self.spend.observe(reading, uploaded)
        return reading

    def read_memory(self, case_ids: Sequence[str]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """One memory execution per case and its report read back: (case -> report, unread case -> reason). A report
        that failed or names another case is unread."""
        reports: dict[str, dict[str, Any]] = {}
        unread: dict[str, str] = {}
        for case_id in case_ids:
            try:
                argv = memory_argv(self.live.project, case_id)
            except ValueError:
                unread[case_id] = "the case id is not a UUID"
                continue
            entry, entries = run_and_read(
                self.live, argv, lambda found: memory_line(found) is not None, sleep=self.sleep, reads=self.reads
            )
            line = memory_line(entries)
            if line is None:
                unread[case_id] = str(entry.get("error") or "no memory line in the log")
            elif line.get("ok") is not True:
                unread[case_id] = f"the memory report failed: {line.get('error') or line.get('problems')}"
            elif line.get("case_id") != str(uuid.UUID(case_id)):
                unread[case_id] = "the memory report names another case"
            else:
                entry.pop("error", None)
                reports[case_id] = line
            self.memory_reads.append(
                {"case_id": case_id, **entry, **({"error": unread[case_id]} if case_id in unread else {})}
            )
        return reports, unread

    def after_group(self, rows: Sequence[Mapping[str, Any]], run_id: str, uploaded: int) -> None:
        """After a group settles: its snapshots, then the usage for the spend guard (uploaded: cases so far)."""
        self.export(rows)
        self.meter(run_id, uploaded)

    def case_usage(self, case_id: str) -> dict[str, Any] | None:
        """The case's usage from the last good usage read: zeros when the read lists no row of the case."""
        if self.usage is None:
            return None
        return self.usage.get(case_id) or {**dict.fromkeys(USAGE_FIELDS, 0), "cost_usd": Decimal(0)}

    def scorer(self, set_name: str) -> Scorer:
        """A scorer like score.oracle_scorer: the groups' snapshots, and an export of any task not exported yet."""

        def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
            from .score import score_snapshots

            self.export(rows)
            wanted = {row["task_id"] for row in rows if row.get("case_id")}
            snapshots = {task: snapshot for task, snapshot in self.snapshots.items() if task in wanted}
            scores = score_snapshots(set_name, snapshots)
            scores["export"] = {
                "method": "evals/oracles/export.py as eval_ro in executions of the migration job running"
                " deploy/db_report.py snapshots, read from Cloud Logging",
                "group": self.export_group,
                "executions": self.executions,
                "unread": {task: reason for task, reason in sorted(self.unread.items()) if task in wanted},
                "cases": {task: _case_fields(snapshot) for task, snapshot in sorted(snapshots.items())},
            }
            return scores

        return score


def _case_fields(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    case = snapshot.get("case")
    if not isinstance(case, Mapping):
        return {"status": None, "park_reason": None, "note": "no upload of the task's invoice"}
    return {"status": case.get("status"), "park_reason": case.get("park_reason")}


def open_cases(statuses: Mapping[str, str], case_ids: Iterable[str]) -> list[str]:
    """The run's cases that the queue lists outside finalized and parked."""
    return sorted(case for case in case_ids if case in statuses and statuses[case] not in END_STATUSES)


def tick_failures(log: Sequence[Mapping[str, Any]]) -> int:
    return sum(1 for entry in log if entry.get("exit_status") != 0)


def redacted_for_file(value: Any, live: Session, urls: Mapping[str, str]) -> Any:
    """The value with the project id, the project number and the service URLs replaced; raises ValueError when one
    of them, or any run.app address, is left."""
    redactor = project_redactor(live.project, live.number, urls)
    text = scrub_run_app(json.dumps(redactor.value(value), sort_keys=True, default=str))
    found = leaks(text, live.project, live.number)
    if found:
        raise ValueError(f"the result still holds {', '.join(found)}; nothing was written")
    return json.loads(text)


def plan_lines(
    project: str,
    set_name: str,
    group: int = EXPORT_GROUP,
    *,
    planned: int = 0,
    ceiling_usd: Decimal = DEFAULT_CEILING_USD,
    run_id: str = "RUN-ID",
) -> list[str]:
    """The dry run: the gcloud commands a deployed run sends and the projected spend; nothing is sent."""
    sample = [export.TaskRef(f"{set_name}-000", "0" * 64)]
    count = -(-planned // group) if planned else 0
    first = min(group, planned) * FIRST_CASE_ESTIMATE_USD
    whole = planned * FIRST_CASE_ESTIMATE_USD
    verdict = "within" if whole <= ceiling_usd else "past"
    return [
        f"# Deployed harness run, dry run: nothing is sent. {planned} planned tasks in {count} groups of {group}.",
        "# Per round, after the scripted controller's decisions, both tick jobs are forced:",
        *(shown(scheduler_run(project, job)) for job in (names.TICK_GATE, names.TICK_DESK)),
        "# After each group settles, one export execution and its log lines:",
        shown(export_argv(project, sample)).replace(f"{set_name}-000:{'0' * 64}", "<task>:<sha256>"),
        shown(execution_logs(project, names.MIGRATE, "<execution>")),
        "# then one usage execution for the run id and the window since the run's start (the UTC second before the"
        " first upload; its log lines as above), which the spend guard reads:",
        shown(usage_argv(project, run_id, "2000-01-01T00:00:00Z")).replace("2000-01-01T00:00:00Z", "<start>"),
        f"# Spend guard: ceiling {ceiling_usd} USD (--ceiling-usd; default {DEFAULT_CEILING_USD} in deployed mode).",
        f"# Projected spend before any cost is measured: the first group {min(group, planned)} x"
        f" {FIRST_CASE_ESTIMATE_USD} = {first} USD; all {planned} tasks at that estimate {whole} USD, {verdict}"
        " the ceiling. After each group the guard projects the window total (every model call since the start:"
        " desk, gate, the vendor agents, pickups) + remaining tasks x the dearest per-case window cost.",
    ]
