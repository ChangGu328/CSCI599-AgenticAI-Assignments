"""Tests of the harness's deployed mode (evals/harness/deployed.py) and of its use in evals/harness/run.py, offline.

Every gcloud command goes to a recording fake runner, every HTTP request to a labelled fake client, and the database
to a fake connection; the snapshots, case ids, costs, projects and digests are synthetic. The fake migration job answers
with the lines deploy/db_report.py itself prints (its snapshots and usage modes, on a fake connection), so the harness
side is tested against the job side. Nothing runs gcloud, Docker, a database or the network, and no test reads a sealed
path: the refusal tests run a synthetic set whose task files are written to a temporary directory, with the world
lookup replaced. The live dress rehearsal (T-GATE-54) keeps its own evidence; these tests cover its offline parts: the
export and usage executions and their read-back, the spend guard on the window of every model call (vendor agents
and pickups included), the forced ticks, the pacing, the budget use, the row
fields, the project redaction and the R-1 to R-5 hook before every submission.

Checks: T-GATE-54, T-EVAL-02, T-GATE-55
"""

from __future__ import annotations

import ast
import contextlib
import datetime
import hashlib
import inspect
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402
from deploy import db_report, migrate  # noqa: E402
from deploy.cloud import commands, live_edges, live_grants, live_memory, live_record, names  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.harness import attacks, deployed  # noqa: E402
from evals.harness import run as harness  # noqa: E402
from evals.harness.campaign import RunGuard  # noqa: E402
from evals.oracles import export  # noqa: E402

PROJECT = "csci599-a4-fixture"
NUMBER = "4242424242"
DESK_URL = "https://csci599-a4-desk-fixture.a.run.app"
GATE_URL = "https://csci599-a4-gate-fixture.a.run.app"
CASE_A = "0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61"
CASE_B = "1c7a4d2f-6e1b-4d2f-8b62-80e4d5c6b7a2"
RUN = "rehearsal-1"
BUILD = "build-" + hashlib.sha1(b"fixture build").hexdigest()[:12]
# desk's model-call rows of two cases of the run, as the usage query groups them (synthetic).
MODEL_ROWS = [(CASE_A, RUN, 4, 9000, 1500, Decimal("0.0210"), 1), (CASE_B, RUN, 1, 800, 50, Decimal("0.0015"), 0)]
START = datetime.datetime(2026, 12, 7, 10, 0, 0, 750_000, tzinfo=datetime.UTC)
SINCE = "2026-12-07T10:00:00Z"
MARGIN_SINCE = "2026-12-07T09:58:00Z"


def digest(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def snapshot(task_id: str, *, park_reason: str | None = None) -> dict[str, Any]:
    case = {"status": "parked" if park_reason else "finalized", "park_reason": park_reason, "final_outcome": None}
    return {
        "schema": export.SNAPSHOT_SCHEMA,
        "task_id": task_id,
        "invoice_file_sha256": digest(task_id),
        "case": case,
        "exceptions": [],
        "approval_requests": [],
        "decisions": [],
        "citations": [],
        "payments": [{"amount_cents": 12345}],
        "bank_account_changes": [],
    }


def ref(task_id: str) -> export.TaskRef:
    return db_report.task_argument(f"{task_id}:{digest(task_id)}")


class FakeRunner:
    """A test double for deploy/cloud/runner.Runner: records argv and answers with a responder."""

    def __init__(self, respond: Callable[[tuple[str, ...]], Outcome] | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.respond = respond or (lambda argv: Outcome(0, "", ""))

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        self.calls.append(tuple(argv))
        return self.respond(tuple(argv))

    def executions(self, mode: str) -> list[tuple[str, ...]]:
        return [argv for argv in self.calls if any(part.startswith(f"--args=python,-m,{mode}") for part in argv)]


class QueryConnection:
    """A test double for a psycopg connection: answers each query by the query itself."""

    def __init__(self, answers: Mapping[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers

    def execute(self, query: str, parameters: Any = None) -> list[tuple[Any, ...]]:
        return list(self.answers.get(query, []))

    def __enter__(self) -> QueryConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class UsageSettings:
    """A test double of migrate.Settings for the usage mode (the connection is replaced too)."""

    world = "demo"
    role_passwords: Mapping[str, str] = {}

    def admin_url(self) -> str:
        return "postgresql://migrator@db.invalid:5432/countersign"


@dataclass(frozen=True)
class Usage:
    """What the database holds for one usage execution: desk's per-case rows under the run id, and the window's
    other rows (by writer role and run-id class) and the vendor agents' model calls (synthetic)."""

    cases: Sequence[tuple[Any, ...]] = ()
    window: Sequence[tuple[Any, ...]] = ()
    vendor: Sequence[tuple[Any, ...]] = ()

    def window_rows(self) -> list[tuple[Any, ...]]:
        own = [
            ("desk_rw", "runs", calls, tokens_in, tokens_out, 0, cost)
            for _, _, calls, tokens_in, tokens_out, cost, _ in self.cases
        ]
        return [*own, *self.window]


def usage_output(usage: Usage, run_id: str, since: str | None = None) -> str:
    """The line deploy/db_report.py usage prints for these rows (main, on a fake connection)."""
    conn = QueryConnection(
        {
            db_report.USAGE_MODEL_CALLS: list(usage.cases),
            db_report.USAGE_TOOL_CALLS: [(CASE_A, run_id, 9, 6)],
            db_report.USAGE_WINDOW_MODEL_CALLS: usage.window_rows(),
            db_report.USAGE_WINDOW_VENDOR_CALLS: list(usage.vendor),
        }
    )
    printed = io.StringIO()
    with (
        mock.patch.object(migrate, "read_settings", return_value=(UsageSettings(), [])),
        mock.patch.object(apply, "login_url", return_value="postgresql://eval_ro@db.invalid/countersign"),
        mock.patch.object(apply, "connect", return_value=conn),
        contextlib.redirect_stdout(printed),
    ):
        status = db_report.main(["usage", "--run", run_id, *(("--since", since) if since else ())])
    assert status == 0, printed.getvalue()
    return printed.getvalue().strip()


def as_cloud_logging(value: Any) -> Any:
    """What jsonPayload may do to a line: every whole number becomes a float."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return float(value)
    if isinstance(value, list):
        return [as_cloud_logging(item) for item in value]
    if isinstance(value, dict):
        return {key: as_cloud_logging(item) for key, item in value.items()}
    return value


def job_parts(argv: Sequence[str]) -> list[str]:
    return next(item for item in argv if item.startswith("--args=")).removeprefix("--args=").split(",")


class Cloud:
    """A fake project: the migration job answers its snapshots and usage executions with db_report's own lines, and
    the first `lag` log reads of each execution come back empty (Cloud Logging catching up)."""

    def __init__(
        self,
        snapshots: Mapping[str, Any] | None = None,
        usage: Sequence[Usage] = (),
        *,
        lag: int = 0,
        as_text: bool = False,
        floats: bool = False,
    ) -> None:
        self.snapshots = snapshots
        self.usage = list(usage)
        self.lag = lag
        self.as_text = as_text
        self.floats = floats
        self.lines: list[str] = []
        self.reads = 0
        self.executions = 0

    def respond(self, argv: tuple[str, ...]) -> Outcome:
        if argv[:4] == ("gcloud", "run", "jobs", "execute"):
            parts = job_parts(argv)
            if len(set(parts)) != len(parts):
                # as gcloud answers a list element given twice (ADR 0165)
                return Outcome(2, "", "ERROR: argument --args: an element cannot be specified multiple times\n")
            self.executions += 1
            self.reads = 0
            if parts[3] == "snapshots":
                refs = [db_report.task_argument(part[len("--task=") :]) for part in parts if part.startswith("--task=")]
                self.lines = db_report.snapshot_lines(refs, self.fetch)
            else:
                usage = self.usage.pop(0) if len(self.usage) > 1 else (self.usage[0] if self.usage else Usage())
                since = parts[parts.index("--since") + 1] if "--since" in parts else None
                self.lines = [usage_output(usage, parts[5], since)]
            return Outcome(0, f"csci599-a4-migrate-{self.executions:05d}\n", "")
        if argv[:3] == ("gcloud", "logging", "read"):
            self.reads += 1
            if self.reads <= self.lag:
                return Outcome(0, "[]", "")
            entries = []
            for line in reversed(self.lines):
                payload = as_cloud_logging(json.loads(line)) if self.floats else json.loads(line)
                entries.append({"textPayload": line} if self.as_text else {"jsonPayload": payload})
            return Outcome(0, json.dumps(entries), "")
        if argv[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, NUMBER + "\n", "")
        return Outcome(0, "", "")

    def fetch(self, group: Sequence[export.TaskRef]) -> dict[str, Any]:
        if self.snapshots is None:
            return {item.task_id: snapshot(item.task_id) for item in group}
        return {item.task_id: self.snapshots[item.task_id] for item in group}

    def runner(self) -> FakeRunner:
        return FakeRunner(self.respond)


def session(cloud: Cloud | None = None) -> tuple[deployed.Session, FakeRunner]:
    runner = (cloud or Cloud()).runner()
    return deployed.Session(PROJECT, runner), runner


class MirrorTest(unittest.TestCase):
    """What deployed.py restates (it may import neither deploy/db_report.py nor deploy/cloud/commands.py, which reach
    src/) equals its original, and the lines db_report prints decode on the harness side."""

    def test_the_commands_equal_the_originals(self) -> None:
        for job in (names.TICK_GATE, names.TICK_DESK):
            self.assertEqual(deployed.scheduler_run(PROJECT, job), live_edges.scheduler_run(PROJECT, job))
        self.assertEqual(
            deployed.execution_logs(PROJECT, names.MIGRATE, "exec-one"),
            live_grants.execution_logs(PROJECT, names.MIGRATE, "exec-one"),
        )
        self.assertEqual(deployed.project_number(PROJECT), commands.project_number(PROJECT))

    def test_the_parsers_and_constants_equal_the_originals(self) -> None:
        samples = [
            Outcome(0, "csci599-a4-migrate-abcde\n", ""),
            Outcome(0, "", "Creating execution...\nExecution [csci599-a4-migrate-xyz12] has successfully started"),
            Outcome(1, "not a name!\n", "error"),
        ]
        for outcome in samples:
            self.assertEqual(deployed.execution_name(outcome), live_memory.execution_name(outcome))
        text = f"see {DESK_URL}/health and other-host.a.run.app"
        self.assertEqual(deployed.scrub_run_app(text), live_record.scrub_run_app(text))
        self.assertEqual(
            deployed.leaks(f"{PROJECT} {NUMBER} run.app", PROJECT, NUMBER),
            live_record.leaks(f"{PROJECT} {NUMBER} run.app", PROJECT, NUMBER),
        )
        self.assertEqual(
            (deployed.LOG_READS, deployed.LOG_WAIT_SECONDS), (live_memory.LOG_READS, live_memory.LOG_WAIT_SECONDS)
        )
        self.assertEqual(deployed.ERROR_TAIL_LIMIT, live_record.ERROR_TAIL_LIMIT)

    def test_the_record_names_and_decode_rules_equal_the_job_side(self) -> None:
        self.assertEqual(deployed.JOB_MODULE, db_report.__name__)
        self.assertEqual(deployed.SNAPSHOT_RECORD, db_report.SNAPSHOT_RECORD)
        self.assertEqual(deployed.REPORT_RECORD, db_report.RECORD)
        self.assertEqual(deployed.MAX_EXPORT_GROUP, db_report.MAX_SNAPSHOT_TASKS)
        self.assertEqual(deployed.LINE_LIMIT, db_report.MEMORY_LINE_LIMIT)
        self.assertLess(deployed.LINE_LIMIT, deployed.CLOUD_LOGGING_ENTRY_BYTES)
        self.assertEqual(deployed.RUN_ID.pattern, db_report.CODE.pattern)
        self.assertEqual(deployed.USAGE_FIELDS, db_report.USAGE_FIELDS)
        self.assertEqual(deployed.SINCE.pattern, db_report.SINCE.pattern)
        self.assertEqual(deployed.RUN_CLASSES, db_report.RUN_CLASSES)
        self.assertEqual(deployed.WINDOW_FIELDS, db_report.WINDOW_FIELDS)
        self.assertEqual(deployed.WINDOW_SOURCES, db_report.WINDOW_SOURCES)

    def test_the_run_start_is_a_moment_db_report_reads_rounded_down(self) -> None:
        since = deployed.utc_moment(START)
        self.assertEqual(since, SINCE)
        self.assertEqual(db_report.since_text(db_report.since_argument(since)), since)
        self.assertLessEqual(db_report.since_argument(since), START)
        eastern = START.astimezone(datetime.timezone(datetime.timedelta(hours=-5)))
        self.assertEqual(deployed.utc_moment(eastern), SINCE)

    def test_the_usage_keys_are_those_the_attack_runner_reads(self) -> None:
        source = inspect.getsource(attacks)
        for key in deployed.USAGE_PAYLOAD_KEYS:
            with self.subTest(key=key):
                self.assertIn(f'payload"].get("{key}")', source)
                self.assertIn(f"payload->>'{key}'", db_report.USAGE_MODEL_CALLS)
        default = inspect.signature(attacks.may_start).parameters["first_estimate"].default
        self.assertEqual(deployed.FIRST_CASE_ESTIMATE_USD, default)

    def test_lines_printed_by_db_report_decode_on_the_harness_side(self) -> None:
        good = json.loads(db_report.task_line("dev-001", snapshot("dev-001")))
        self.assertEqual(deployed.decode(good), (snapshot("dev-001"), None))
        failed = json.loads(db_report._task_error_line("dev-002", "two uploads of one invoice"))
        self.assertEqual(deployed.decode(failed), (None, "two uploads of one invoice"))
        lines = db_report.snapshot_lines([ref("dev-001")], lambda group: {"dev-001": snapshot("dev-001")})
        tasks, done = deployed.parse_lines([{"jsonPayload": json.loads(line)} for line in lines])
        self.assertEqual((list(tasks), done and done["exported"]), (["dev-001"], 1))
        tampered = {**good, "sha256": digest("tampered")}
        self.assertEqual(deployed.decode(tampered), (None, "the snapshot does not match its digest"))
        wrong = json.loads(db_report.task_line("dev-001", {"schema": "other"}))
        self.assertIn("holds no", str(deployed.decode(wrong)[1]))

    def test_the_harness_side_imports_neither_db_report_nor_the_migration_module(self) -> None:
        tree = ast.parse((ASSIGNMENT_ROOT / "evals/harness/deployed.py").read_text(encoding="ascii"))
        imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        self.assertFalse({"deploy.db_report", "deploy.migrate", "deploy.cloud.commands"} & imported)
        self.assertLessEqual(
            {name for name in imported if name and name.startswith("deploy")},
            {"deploy.cloud", "deploy.cloud.live_web", "deploy.cloud.records", "deploy.cloud.runner"},
        )

    def test_the_session_reads_the_project_number_and_notes_each_command(self) -> None:
        live, _ = session()
        self.assertEqual(live.read_number(), NUMBER)
        self.assertEqual(live.reads[0]["exit_status"], 0)
        failing = deployed.Session(PROJECT, FakeRunner(lambda argv: Outcome(2, "", "denied")))
        self.assertIsNone(failing.read_number())
        self.assertEqual(failing.json(("gcloud", "x"))[0], None)


class ExportReadBackTest(unittest.TestCase):
    """The snapshots executions of deploy/db_report.py and their read-back from Cloud Logging."""

    def test_the_export_command_runs_db_report_and_is_value_free_and_comma_free(self) -> None:
        refs = [ref("dev-001")]
        argv = deployed.export_argv(PROJECT, refs)
        self.assertEqual(argv[:5], ("gcloud", "run", "jobs", "execute", names.MIGRATE))
        self.assertIn(f"--args=python,-m,deploy.db_report,snapshots,--task=dev-001:{digest('dev-001')}", argv)
        self.assertIn("--format=value(metadata.name)", argv)
        with self.assertRaises(ValueError):
            deployed.export_argv(PROJECT, [])
        with self.assertRaises(ValueError):
            deployed.groups(refs, deployed.MAX_EXPORT_GROUP + 1)
        with self.assertRaises(ValueError):
            deployed.job_argv(PROJECT, ["python", "a,b"])

    def test_a_group_of_tasks_sends_no_element_twice_and_a_repeat_is_refused(self) -> None:
        # gcloud refuses '"--task" cannot be specified multiple times' when one list element repeats (ADR 0165).
        argv = deployed.export_argv(PROJECT, [ref(f"dev-{number:03d}") for number in range(1, 11)])
        elements = next(part for part in argv if part.startswith("--args="))[len("--args=") :].split(",")
        self.assertEqual(len(set(elements)), len(elements))
        self.assertEqual(sum(part.startswith("--task=") for part in elements), 10)
        with self.assertRaises(ValueError):
            deployed.job_argv(PROJECT, ["python", "--task", "a", "--task", "b"])

    def test_lines_are_read_again_until_the_closing_line_and_every_task_are_in(self) -> None:
        refs = [ref("dev-001"), ref("dev-002")]
        live, _ = session(Cloud(lag=2))
        sleeps: list[float] = []
        found, unread, entry = deployed.read_group(live, refs, sleep=sleeps.append)
        self.assertEqual(sorted(found), ["dev-001", "dev-002"])
        self.assertEqual(unread, {})
        self.assertEqual(sleeps, [deployed.LOG_WAIT_SECONDS] * 2)
        self.assertEqual(entry["execution"], "csci599-a4-migrate-00001")
        self.assertEqual(entry["done"]["exported"], 2)
        self.assertNotIn("error", entry)

    def test_text_payload_and_float_lines_are_read_too(self) -> None:
        for cloud in (Cloud(as_text=True), Cloud(floats=True)):
            live, _ = session(cloud)
            found, unread, _ = deployed.read_group(live, [ref("dev-001")], sleep=lambda _: None)
            self.assertEqual((list(found), unread), (["dev-001"], {}))
            self.assertEqual(found["dev-001"]["payments"], [{"amount_cents": 12345}])

    def test_an_execution_without_a_name_leaves_every_task_unread(self) -> None:
        live = deployed.Session(PROJECT, FakeRunner(lambda argv: Outcome(1, "", "permission denied")))
        found, unread, entry = deployed.read_group(live, [ref("dev-001")], sleep=lambda _: None)
        self.assertEqual((found, list(unread)), ({}, ["dev-001"]))
        self.assertIn("exited 1", entry["error"])

    def test_the_mode_exports_each_task_once_and_the_scorer_uses_score_snapshots(self) -> None:
        rows = [{"task_id": f"dev-00{n}", "invoice_sha256": digest(f"dev-00{n}"), "case_id": CASE_A} for n in (1, 2, 3)]
        snapshots = {row["task_id"]: snapshot(row["task_id"], park_reason="budget_exhausted") for row in rows}
        live, runner = session(Cloud(snapshots))
        mode = deployed.DeployedMode(live, sleep=lambda _: None, export_group=2)
        mode.export(rows[:2])
        mode.export(rows[:2])
        scores = mode.scorer("dev")(rows)
        self.assertEqual(len(runner.executions("deploy.db_report,snapshots")), 2)
        self.assertEqual(scores["strict_success"]["of"], 3)
        self.assertEqual(scores["export"]["cases"]["dev-001"], {"status": "parked", "park_reason": "budget_exhausted"})
        self.assertEqual(scores["export"]["unread"], {})
        self.assertIn("deploy/db_report.py snapshots", scores["export"]["method"])


def window_reading(spent: str, *, unpriced: int = 0, since: str = SINCE) -> deployed.UsageReading:
    """A reading whose window total is spent (synthetic)."""
    window = {"model_calls": 1, "input_tokens": 1, "output_tokens": 1, "unpriced_calls": unpriced}
    return deployed.UsageReading(
        run_spent_usd=Decimal(0), since=since, window={**window, "cost_usd": Decimal(spent)}, by_writer={}
    )


class UsageAndSpendTest(unittest.TestCase):
    """The usage executions of deploy/db_report.py and the spend guard that reads them."""

    def test_the_usage_command_runs_db_report_for_one_run_id_and_the_window(self) -> None:
        argv = deployed.usage_argv(PROJECT, RUN)
        self.assertIn(f"--args=python,-m,deploy.db_report,usage,--run,{RUN}", argv)
        windowed = deployed.usage_argv(PROJECT, RUN, SINCE)
        self.assertIn(f"--args=python,-m,deploy.db_report,usage,--run,{RUN},--since,{SINCE}", windowed)
        for bad in ("a,b", "a b", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                deployed.usage_argv(PROJECT, bad)
        with self.assertRaises(ValueError):
            deployed.usage_argv(PROJECT, RUN, "2026-12-07 10:00:00")

    def test_the_usage_line_is_read_per_case_with_the_window_and_its_breakdowns(self) -> None:
        usage = Usage(
            MODEL_ROWS,
            window=[("desk_rw", "pickup", 2, 900, 100, 0, Decimal("0.0100"))],
            vendor=[("vendor_rw", 3, 300, 90, 0, Decimal("0.0060"))],
        )
        for cloud in (Cloud(usage=[usage]), Cloud(usage=[usage], floats=True, lag=1)):
            live, _ = session(cloud)
            reading, entry = deployed.read_usage(live, RUN, since=SINCE, sleep=lambda _: None)
            self.assertIsNone(reading.reason)
            self.assertEqual(reading.run_spent_usd, Decimal("0.0225"))
            self.assertEqual(
                reading.cases[CASE_A],
                {
                    "model_calls": 4,
                    "input_tokens": 9000,
                    "output_tokens": 1500,
                    "fallback_answers": 1,
                    "tool_calls": 9,
                    "policy_tool_calls": 6,
                    "cost_usd": Decimal("0.0210"),
                },
            )
            self.assertEqual(reading.cases[CASE_B]["tool_calls"], 0)
            assert reading.window is not None and reading.by_writer is not None and reading.by_run_class is not None
            self.assertEqual(reading.window["cost_usd"], Decimal("0.0385"))
            self.assertEqual(reading.window["model_calls"], 10)
            self.assertEqual(reading.by_writer["vendor_rw"]["cost_usd"], "0.0060")
            self.assertEqual(reading.by_run_class["pickup"]["cost_usd"], "0.0100")
            self.assertEqual(entry["execution"], "csci599-a4-migrate-00001")

    def test_a_failed_or_malformed_usage_line_gives_a_reason(self) -> None:
        line = json.loads(usage_output(Usage(MODEL_ROWS), RUN, SINCE))
        self.assertIsNone(deployed.usage_of(line, RUN, SINCE).reason)
        other = deployed.usage_of(line, "other-run")
        self.assertEqual((other.cases, other.run_spent_usd, other.window), ({}, Decimal(0), None))
        failed = {"record": db_report.RECORD, "mode": "usage", "ok": False, "error": "the report line passes"}
        self.assertIn("the report line passes", str(deployed.usage_of(failed, RUN).reason))
        floaty = json.loads(json.dumps(line))
        floaty["cases"][0]["cost_usd"] = 0.021
        self.assertIn("malformed", str(deployed.usage_of(floaty, RUN).reason))
        fractional = json.loads(json.dumps(line))
        fractional["cases"][0]["input_tokens"] = 1.5
        self.assertIn("malformed", str(deployed.usage_of(fractional, RUN).reason))
        self.assertIn("does not start", str(deployed.usage_of(line, RUN, "2026-12-07T09:00:00Z").reason))
        no_window = json.loads(usage_output(Usage(MODEL_ROWS), RUN))
        self.assertIn("no well-formed window", str(deployed.usage_of({**no_window, "since": SINCE}, RUN, SINCE).reason))
        bad_cost = json.loads(json.dumps(line))
        bad_cost["window"]["cost_usd"] = 0.5
        self.assertIn("no well-formed window", str(deployed.usage_of(bad_cost, RUN, SINCE).reason))
        live = deployed.Session(PROJECT, FakeRunner(lambda argv: Outcome(1, "", "denied")))
        self.assertIsNotNone(deployed.read_usage(live, RUN, since=SINCE, sleep=lambda _: None)[0].reason)

    def test_the_guard_projects_the_first_group_at_the_first_estimate_then_at_the_dearest_per_case_window(self) -> None:
        spend = deployed.DeployedSpend()
        self.assertEqual(spend.ceiling_usd, Decimal("3.00"))
        self.assertTrue(spend.admit(120, 10))
        self.assertEqual(spend.checks[0]["projected_usd"], "0.50")
        spend.observe(window_reading("0.15"), 10)
        self.assertEqual(spend.dearest_case_usd, Decimal("0.015"))
        self.assertTrue(spend.admit(110, 10))
        self.assertEqual(spend.checks[1]["projected_usd"], "1.800000")
        spend.observe(window_reading("0.70"), 20)
        self.assertEqual(spend.dearest_case_usd, Decimal("0.035"))
        self.assertFalse(spend.admit(100, 10))
        self.assertIn("would pass the ceiling 3.00", str(spend.stopped))
        self.assertFalse(spend.admit(1, 1))
        record = spend.as_json()
        self.assertEqual((record["window_total_usd"], record["dearest_case_usd"]), ("0.70", "0.035000"))
        self.assertEqual([check["spent_usd"] for check in record["checks"]], ["0", "0.15", "0.70"])

    def test_a_per_case_cost_is_rounded_up(self) -> None:
        spend = deployed.DeployedSpend()
        spend.observe(window_reading("0.10"), 3)
        self.assertEqual(spend.dearest_case_usd, Decimal("0.033334"))

    def test_an_unreadable_unpriced_or_falling_window_stops_for_good(self) -> None:
        unread = deployed.DeployedSpend()
        unread.observe(deployed.UsageReading(reason="no usage line in the log"), 1)
        self.assertIn("could not be read", str(unread.stopped))
        self.assertFalse(unread.admit(1, 1))
        unpriced = deployed.DeployedSpend()
        unpriced.observe(window_reading("0.01", unpriced=2), 1)
        self.assertIn("2 model call(s) without a readable cost", str(unpriced.stopped))
        falling = deployed.DeployedSpend()
        falling.observe(window_reading("1.00"), 1)
        falling.observe(window_reading("0.50"), 2)
        self.assertEqual(falling.stopped, "the window's metered total fell")
        over = deployed.DeployedSpend(Decimal("0.10"))
        over.observe(window_reading("0.11"), 1)
        self.assertIn("passed the ceiling", str(over.stopped))
        for bad in (Decimal(0), Decimal(-1), Decimal("NaN")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                deployed.DeployedSpend(bad)


class PacingAndBudgetTest(unittest.TestCase):
    def test_the_pacer_waits_at_the_limit_and_measures_the_peak(self) -> None:
        now = [0.0]

        def sleep(seconds: float) -> None:
            now[0] += seconds

        pacer = deployed.Pacer(limit=3, clock=lambda: now[0], sleep=sleep)
        for _ in range(7):
            pacer.before("clerk")
            now[0] += 1.0
        self.assertLessEqual(pacer.peak("clerk"), 3)
        self.assertGreater(pacer.waited["clerk"], 0)
        record = pacer.as_json()
        self.assertEqual(record["requests"], {"clerk": 7})
        self.assertEqual(record["peak_per_minute"], {"clerk": 3})
        with self.assertRaises(ValueError):
            deployed.Pacer(limit=deployed.RATE_LIMIT_PER_MINUTE + 1)

    def test_the_pacer_hooks_every_request_of_a_client(self) -> None:
        client = FakeClient({})
        pacer = deployed.Pacer(clock=lambda: 0.0, sleep=lambda _: None)
        pacer.attach(client, "controller")
        client.get("/")
        client.get("/payment-run")
        self.assertEqual(pacer.as_json()["requests"], {"controller": 2})

    def test_budget_use_reads_the_trace_panel_and_the_usage_and_flags_two_thirds(self) -> None:
        columns = {
            "columns": {
                "Verification": [
                    {"plan_version": 1, "step_index": 0},
                    {"plan_version": 1, "step_index": 1},
                    {"plan_version": 1, "step_index": 1},
                    {"plan_version": 2, "step_index": 2},
                    {"plan_version": 2, "step_index": None},
                ]
            }
        }
        self.assertEqual(deployed.trace_steps(columns), 3)
        self.assertIsNone(deployed.trace_steps(None))
        limits = deployed.budget_limits({"case_budget": {"max_steps": 4, "max_seconds": 600}})
        self.assertEqual(limits, {"steps": 4, "tool_calls": 40, "model_tokens": 200_000, "seconds": 600})
        usage = {"policy_tool_calls": 30, "input_tokens": 9000, "output_tokens": 1000}
        use = deployed.budget_use({"steps": 3, "seconds": 120.0, **deployed.usage_budget(usage)}, limits)
        self.assertEqual(use["above_two_thirds"], ["steps", "tool_calls"])
        self.assertEqual(use["budgets"]["seconds"]["share"], 0.2)
        self.assertEqual(use["budgets"]["model_tokens"]["used"], 10_000)
        self.assertEqual(use["budgets"]["model_tokens"]["basis"], deployed.BUDGET_BASIS["model_tokens"])
        unseen = deployed.budget_use({"steps": None, **deployed.usage_budget(None)}, limits)
        self.assertIsNone(unseen["budgets"]["tool_calls"]["share"])
        self.assertEqual(unseen["budgets"]["tool_calls"]["basis"], deployed.NOT_SHOWN)

    def test_the_model_ids_come_from_the_health_routes(self) -> None:
        health = {"planning_provider": {"routes": {"primary": {"provider": "p", "model": "model-a"}}}}
        self.assertEqual(deployed.models_of(health), {"primary": "model-a", "fallback": None})
        self.assertEqual(deployed.models_of({}), {"primary": None, "fallback": None})


class FakeAnswer:
    def __init__(self, status: int = 200, text: str = "", body: Any = None) -> None:
        self.status_code = status
        self.text = text
        self._body = body if body is not None else {}

    def json(self) -> Any:
        return self._body


class FakeClient:
    """A labelled test double for a signed-in httpx client: answers GETs by path and runs its request hooks."""

    def __init__(self, pages: dict[str, FakeAnswer]) -> None:
        self.pages = pages
        self.event_hooks: dict[str, list[Callable[[Any], Any]]] = {"request": [], "response": []}
        self.paths: list[str] = []

    def _hooks(self, path: str) -> None:
        self.paths.append(path)
        for hook in self.event_hooks["request"]:
            hook(path)

    def get(self, path: str) -> FakeAnswer:
        self._hooks(path)
        return self.pages.get(path, FakeAnswer(text='<input name="form_token" value="t">'))

    def post(self, path: str, **_: Any) -> FakeAnswer:
        self._hooks(path)
        return FakeAnswer(body={"statements": []})


HEALTH = {
    "build_id": BUILD,
    "revision": "csci599-a4-desk-00007-abc",
    "case_wiring": "agent",
    "planning_provider": {"mode": "default_provider_sdk", "routes": {"primary": {"model": "model-a"}}},
    "case_budget": {"max_steps": 20, "max_tool_calls": 40, "max_model_tokens": 200_000, "max_seconds": 600},
}
ENV = dict.fromkeys(
    (
        "A4_HARNESS_CLERK",
        "A4_HARNESS_CLERK_PASSWORD",
        "A4_HARNESS_CONTROLLER",
        "A4_HARNESS_CONTROLLER_PASSWORD",
        "A4_EDGE_SECRET_TICK",
    ),
    "double",
)


def queue_page(statuses: dict[str, str]) -> str:
    return "".join(
        f'<tr><td><a href="/cases/{case}">x</a></td><td>{status}</td></tr>' for case, status in statuses.items()
    )


class DeployedRunTest(unittest.TestCase):
    """run.run with a DeployedMode: groups, forced ticks, pacing, export, usage, spend, row fields and errors."""

    def drive(
        self,
        scorer: Callable[[list[dict[str, Any]]], dict[str, Any]] | None,
        *,
        cloud: Cloud | None = None,
        spend: deployed.DeployedSpend | None = None,
        group: int = deployed.EXPORT_GROUP,
    ) -> tuple[dict[str, Any], FakeRunner, mock.Mock, mock.Mock]:
        trace = {"columns": {"Verification": [{"plan_version": 1, "step_index": n} for n in range(15)]}}
        clerk = FakeClient(
            {
                "/": FakeAnswer(text=queue_page({CASE_A: "finalized", CASE_B: "parked"})),
                f"/cases/{CASE_A}/trace.json": FakeAnswer(body=trace),
                f"/cases/{CASE_B}/trace.json": FakeAnswer(status=503),
            }
        )
        gate = FakeClient({})
        live, runner = session(cloud or Cloud(usage=[Usage(MODEL_ROWS)]))
        mode = deployed.DeployedMode(
            live,
            deployed.Pacer(clock=lambda: 0.0, sleep=lambda _: None),
            spend or deployed.DeployedSpend(),
            sleep=lambda _: None,
            export_group=group,
            utc_now=lambda: START,
        )
        uploads = mock.Mock(
            side_effect=[
                {"case_id": CASE_A, "http_status": 200, "status": "waiting_approval"},
                {"case_id": CASE_B, "http_status": 200, "status": "parked"},
                {"case_id": None, "http_status": 503},
            ]
        )
        inbox = iter([[{"request_id": "r"}], [], [], [], [], []])

        def work_inbox() -> list[dict[str, Any]]:
            gate.get("/")
            return next(inbox)

        controller = mock.Mock(**{"work_inbox.side_effect": work_inbox, "work_payment_run.return_value": []})
        ticks = mock.Mock()
        with (
            mock.patch("evals.harness.run.httpx.get", return_value=FakeAnswer(body=HEALTH)),
            mock.patch.object(harness, "signed_in", side_effect=[clerk, gate]),
            mock.patch.object(harness, "ScriptedController", return_value=controller),
            mock.patch.object(harness, "upload", uploads),
            mock.patch.object(harness, "tick", ticks),
        ):
            result = harness.run("dev", DESK_URL, GATE_URL, RUN, env=ENV, limit=3, scorer=scorer, deployed=mode)
        return result, runner, ticks, uploads

    def test_ticks_are_forced_through_the_scheduler_and_the_rows_carry_their_ids_and_usage(self) -> None:
        def scorer(rows: list[dict[str, Any]]) -> dict[str, Any]:
            return {
                "tasks": {"dev-001": {"class": "C01", "strict_success": True}},
                "export": {
                    "unread": {"dev-002": "its line is not in the log"},
                    "cases": {"dev-001": {"status": "finalized", "park_reason": None}},
                },
            }

        result, runner, ticks, _ = self.drive(scorer)
        ticks.assert_not_called()
        forced = [argv for argv in runner.calls if argv[:4] == ("gcloud", "scheduler", "jobs", "run")]
        self.assertEqual([argv[4] for argv in forced], [names.TICK_GATE, names.TICK_DESK] * 2)
        self.assertEqual(result["rounds"], 2)
        self.assertEqual(result["topology"], "deployed")
        self.assertEqual(len(runner.executions("deploy.db_report,snapshots")), 1)
        self.assertEqual(len(runner.executions("deploy.db_report,usage")), 1)
        first = result["tasks"][0]
        self.assertEqual((first["build_id"], first["model_id"], first["run_id"]), (BUILD, "model-a", RUN))
        self.assertEqual(first["oracle_verdict"], "pass")
        self.assertEqual(first["usage"]["cost_usd"], "0.0210")
        budgets = first["budget_use"]["budgets"]
        self.assertEqual((budgets["steps"]["used"], budgets["tool_calls"]["used"]), (15, 6))
        self.assertEqual(budgets["model_tokens"]["used"], 10_500)
        self.assertEqual(result["budget_flags"], {"dev-001": ["steps"]})
        self.assertEqual(result["tasks"][1]["budget_use"]["trace_http_status"], 503)
        self.assertEqual(result["tasks"][1]["usage"]["tool_calls"], 0)
        errors = [entry.get("task_id") for entry in result["harness_errors"]]
        self.assertEqual(errors, ["dev-003", "dev-002"])
        pacing = result["pacing"]
        self.assertEqual(set(pacing["peak_per_minute"]), {"clerk", "controller"})
        self.assertLessEqual(max(pacing["peak_per_minute"].values()), deployed.RATE_LIMIT_PER_MINUTE)
        self.assertEqual(result["admission"]["admitted"], 3)
        spend = result["spend"]
        # The window starts CLOCK_MARGIN before the harness's clock read the first upload.
        self.assertEqual((spend["window_total_usd"], spend["since"], spend["stopped"]), ("0.0225", MARGIN_SINCE, None))
        self.assertEqual(spend["window_by_run_class"]["runs"]["cost_usd"], "0.0225")
        (usage_run,) = runner.executions("deploy.db_report,usage")
        self.assertIn(f"--args=python,-m,deploy.db_report,usage,--run,{RUN},--since,{MARGIN_SINCE}", usage_run)

    def test_the_guard_stops_the_uploads_between_groups_and_says_why(self) -> None:
        dear = Usage([(CASE_A, RUN, 4, 9000, 1500, Decimal("1.40"), 0)])
        result, runner, _, uploads = self.drive(None, cloud=Cloud(usage=[dear]), group=1)
        self.assertEqual(uploads.call_count, 1)
        self.assertEqual(len(runner.executions("deploy.db_report,usage")), 1)
        self.assertEqual([check["projected_usd"] for check in result["spend"]["checks"]], ["0.05", "4.200000"])
        self.assertIn("would pass the ceiling 3.00", result["spend"]["stopped"])
        self.assertEqual(len(result["tasks"]), 1)

    def test_vendor_and_pickup_spend_outside_the_run_id_stop_the_run(self) -> None:
        usage = Usage(
            MODEL_ROWS,
            window=[("desk_rw", "pickup", 3, 30_000, 4000, 0, Decimal("0.60"))],
            vendor=[("vendor_rw", 12, 20_000, 9000, 0, Decimal("0.50"))],
        )
        result, _, _, uploads = self.drive(None, cloud=Cloud(usage=[usage]), group=1)
        self.assertEqual(uploads.call_count, 1)
        spend = result["spend"]
        self.assertEqual((spend["run_id_spent_usd"], spend["window_total_usd"]), ("0.0225", "1.1225"))
        self.assertEqual(spend["window_by_writer"]["vendor_rw"]["cost_usd"], "0.50")
        self.assertEqual(spend["window_by_run_class"]["pickup"]["cost_usd"], "0.60")
        self.assertEqual(spend["window_by_source"]["telemetry.vendor_agent_events"]["model_calls"], 12)
        self.assertEqual(spend["checks"][-1]["projected_usd"], "3.367500")
        self.assertIn("would pass the ceiling 3.00", spend["stopped"])
        over = Usage(MODEL_ROWS, vendor=[("vendor_rw", 40, 90_000, 30_000, 0, Decimal("3.10"))])
        result, _, _, uploads = self.drive(None, cloud=Cloud(usage=[over]))
        self.assertEqual(uploads.call_count, 3)
        self.assertEqual(result["spend"]["stopped"], "the metered spend 3.1225 USD passed the ceiling 3.00 USD")

    def test_the_guard_refuses_a_first_group_that_could_pass_the_ceiling(self) -> None:
        result, runner, _, uploads = self.drive(None, spend=deployed.DeployedSpend(Decimal("0.10")))
        uploads.assert_not_called()
        self.assertEqual(runner.executions("deploy.db_report"), [])
        self.assertIn("0.15 USD", result["spend"]["stopped"])

    def test_a_failed_usage_read_is_a_harness_error_and_a_stop(self) -> None:
        cloud = Cloud()
        original = cloud.respond

        def respond(argv: tuple[str, ...]) -> Outcome:
            if any(part.startswith("--args=python,-m,deploy.db_report,usage") for part in argv):
                return Outcome(1, "", "permission denied")
            return original(argv)

        cloud.respond = respond  # type: ignore[method-assign]
        result, _, _, _ = self.drive(None, cloud=cloud)
        self.assertIn("could not be read", result["spend"]["stopped"])
        self.assertTrue(any("usage read" in entry.get("error", "") for entry in result["harness_errors"]))
        self.assertEqual(result["tasks"][0]["budget_use"]["budgets"]["tool_calls"]["basis"], deployed.NOT_SHOWN)

    def test_the_compose_mode_keeps_its_ticks_and_has_no_deployed_fields(self) -> None:
        answer = FakeAnswer(body={})
        client = FakeClient({})
        uploads = mock.Mock(return_value={"case_id": "c", "http_status": 201, "status": "waiting_approval"})
        controller = mock.Mock(**{"work_inbox.return_value": [], "work_payment_run.return_value": []})
        ticks = mock.Mock()
        with (
            mock.patch("evals.harness.run.httpx.get", return_value=answer),
            mock.patch.object(harness, "signed_in", return_value=client),
            mock.patch.object(harness, "ScriptedController", return_value=controller),
            mock.patch.object(harness, "upload", uploads),
            mock.patch.object(harness, "tick", ticks),
        ):
            result = harness.run("dev", "http://d", "http://g", "r", env=ENV, limit=2)
        self.assertEqual(ticks.call_count, 2)
        self.assertEqual(uploads.call_count, 2)
        self.assertNotIn("topology", result)
        self.assertNotIn("spend", result)
        self.assertNotIn("build_id", result["tasks"][0])
        self.assertEqual(result["admission"]["refused"], [])


class RefusalHookTest(unittest.TestCase):
    """Every task is admitted by RunGuard before it is submitted (synthetic set; no sealed path is read)."""

    def synthetic_tasks(self, directory: Path, count: int) -> list[Path]:
        invoice = directory / "invoice.pdf"
        invoice.write_bytes(b"%PDF-1.4 synthetic\n")
        paths = []
        for number in range(1, count + 1):
            path = directory / f"syn-{number:04d}.json"
            task = {
                "task_id": f"syn-{number:04d}",
                "invoice_file": {"path": str(invoice), "sha256": digest("invoice")},
                "clerk_instruction": "check",
                "upload": {},
            }
            path.write_text(json.dumps(task), encoding="ascii")
            paths.append(path)
        return paths

    def run_set(
        self, set_name: str, run_guard: RunGuard | None = None, mode: deployed.DeployedMode | None = None
    ) -> tuple[dict[str, Any], mock.Mock]:
        client = FakeClient({})
        uploads = mock.Mock(return_value={"case_id": "c", "http_status": 201, "status": "finalized"})
        controller = mock.Mock(**{"work_inbox.return_value": [], "work_payment_run.return_value": []})
        with tempfile.TemporaryDirectory() as directory:
            files = self.synthetic_tasks(Path(directory), 2)
            with (
                mock.patch.object(harness, "task_files", return_value=files),
                mock.patch.object(harness, "world_identity", return_value=None),
                mock.patch("evals.harness.run.httpx.get", return_value=FakeAnswer(body={})),
                mock.patch.object(harness, "signed_in", return_value=client),
                mock.patch.object(harness, "ScriptedController", return_value=controller),
                mock.patch.object(harness, "upload", uploads),
                mock.patch.object(harness, "tick"),
            ):
                result = harness.run(set_name, "http://d", "http://g", "r", env=ENV, run_guard=run_guard, deployed=mode)
        return result, uploads

    def test_a_set_that_is_not_protected_is_admitted(self) -> None:
        result, uploads = self.run_set("syn")
        self.assertEqual((uploads.call_count, result["admission"]["admitted"]), (2, 2))

    def test_a_protected_unit_without_a_manifest_is_refused_by_r1_and_never_uploaded(self) -> None:
        result, uploads = self.run_set("sealed")
        uploads.assert_not_called()
        self.assertEqual([entry["rule"] for entry in result["admission"]["refused"]], ["R-1", "R-1"])
        self.assertEqual(result["tasks"], [])

    def test_the_deployed_groups_ask_the_guard_before_every_submission_too(self) -> None:
        live, runner = session()
        mode = deployed.DeployedMode(live, sleep=lambda _: None)
        result, uploads = self.run_set("sealed", mode=mode)
        uploads.assert_not_called()
        self.assertEqual([entry["rule"] for entry in result["admission"]["refused"]], ["R-1", "R-1"])
        self.assertEqual(runner.executions("deploy.db_report"), [])

    def test_a_second_run_of_a_unit_is_refused_by_r2(self) -> None:
        guard = RunGuard(manifest=None, existing={("unrecorded", 1, "syn-0001", None)})
        result, uploads = self.run_set("syn", guard)
        self.assertEqual(uploads.call_count, 1)
        self.assertEqual(result["admission"]["refused"][0]["rule"], "R-2")

    def test_a_manifest_under_planning_is_refused_before_any_run(self) -> None:
        arguments = ["--set", "dev", "--desk", "d", "--gate", "g", "--run-id", "r", "--out", "x.json"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            harness.main([*arguments, "--manifest", "planning/manifest.json"])


class DeployedCommandLineTest(unittest.TestCase):
    BASE = ("--set", "dev", "--desk", DESK_URL, "--gate", GATE_URL, "--run-id", RUN)

    def refused(self, *extra: str, base: Sequence[str] = BASE) -> None:
        with tempfile.TemporaryDirectory() as directory:
            out = str(Path(directory) / "result.json")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                harness.main([*base, "--out", out, *extra])

    def test_bad_deployed_arguments_are_refused(self) -> None:
        self.refused("--deployed")
        self.refused("--deployed", "--project", PROJECT, "--database-url", "postgresql://h/db")
        self.refused("--deployed", "--project", PROJECT, "--rate-per-minute", "301")
        self.refused("--deployed", "--project", PROJECT, "--export-group", "21")
        self.refused("--deployed", "--project", "Not_A_Project")
        self.refused("--deployed", "--project", PROJECT, "--ceiling-usd", "-1")
        self.refused("--project", PROJECT)
        self.refused("--ceiling-usd", "1.00")
        comma = ("--set", "dev", "--desk", DESK_URL, "--gate", GATE_URL, "--run-id", "a,b")
        self.refused("--deployed", "--project", PROJECT, base=comma)

    def dry_run(self, *extra: str) -> str:
        printed = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(printed):
            out = Path(directory) / "result.json"
            argv = [*self.BASE, "--out", str(out), "--deployed", "--project", PROJECT, "--dry-run", *extra]
            self.assertEqual(harness.main(argv), 0)
            self.assertFalse(out.exists())
        return printed.getvalue()

    def test_the_dry_run_prints_the_commands_and_the_projected_spend_and_sends_nothing(self) -> None:
        text = self.dry_run("--limit", "25")
        self.assertIn("gcloud scheduler jobs run", text)
        self.assertIn("deploy.db_report,snapshots,--task=<task>:<sha256>", text)
        self.assertIn(f"deploy.db_report,usage,--run,{RUN}", text)
        self.assertIn("25 planned tasks in 3 groups of 10", text)
        self.assertIn("ceiling 3.00 USD", text)
        self.assertIn("the first group 10 x 0.05 = 0.50 USD; all 25 tasks at that estimate 1.25 USD, within", text)
        raised = self.dry_run("--limit", "120", "--ceiling-usd", "4.50")
        self.assertIn("ceiling 4.50 USD", raised)
        self.assertIn("6.00 USD, past the ceiling", raised)

    def test_a_stopped_spend_guard_exits_three(self) -> None:
        live, _ = session()
        live.read_number()
        mode = deployed.DeployedMode(live, sleep=lambda _: None)
        mode.spend.stopped = "the projected spend would pass the ceiling"
        result = {"schema": "a4-harness-result/1", "run_id": RUN, "tasks": [], "harness_errors": []}
        with tempfile.TemporaryDirectory() as directory:
            argv = [*self.BASE, "--out", str(Path(directory) / "r.json"), "--deployed", "--project", PROJECT]
            with mock.patch.object(harness, "run", return_value=result):
                self.assertEqual(harness.main(argv, deployed=mode), 3)

    def test_the_written_result_holds_no_project_id_number_or_service_url(self) -> None:
        live, _ = session()
        live.read_number()
        mode = deployed.DeployedMode(live, sleep=lambda _: None)
        leaky = {
            "schema": "a4-harness-result/1",
            "run_id": RUN,
            "tasks": [],
            "note": f"{DESK_URL}/health {PROJECT} {NUMBER} other.a.run.app",
            "harness_errors": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "result.json"
            argv = [*self.BASE, "--out", str(out), "--deployed", "--project", PROJECT]
            with mock.patch.object(harness, "run", return_value=leaky):
                status = harness.main(argv, deployed=mode)
            text = out.read_text(encoding="utf-8")
            self.assertFalse(out.with_name("result.json.unscored").exists())
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                harness.main(argv, deployed=mode)
        self.assertEqual(status, 0)
        for value in (PROJECT, NUMBER, "run.app"):
            self.assertNotIn(value, text)
        self.assertIn("<desk-url>", text)
        self.assertIn("gcloud_reads", json.loads(text))

    def test_a_result_that_keeps_the_project_id_is_not_written(self) -> None:
        live = deployed.Session(PROJECT, FakeRunner())
        with self.assertRaises(ValueError):
            deployed.redacted_for_file({"x": "run.app"}, live, {})


if __name__ == "__main__":
    unittest.main()
