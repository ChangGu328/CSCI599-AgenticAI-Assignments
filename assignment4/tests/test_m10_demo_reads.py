"""The demo driver's deployed read, offline: db_report's demo mode, db_reads' demo subcommand and demo_content's two
paths to the same facts. Standard library only.

The database connection and the gcloud runner are test doubles: the connection answers each query of DEMO_QUERIES
with synthetic rows in the types psycopg gives (times, decimals, JSON values), and the runner answers the execution
of the migration job with its name and Cloud Logging with the report line, with every whole number of jsonPayload
turned into a float as Cloud Logging may do. The ids are synthetic. Nothing here is evidence of a live run: the
deployed demo runs keep their own logs (ADR 0040, item 5).

Checks: T-GATE-81, T-GATE-82
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402
from deploy import db_report  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.attacks import catalog  # noqa: E402
from evals.release import db_reads  # noqa: E402
from evals.release import demo_content as dc  # noqa: E402

PROJECT = "csci599-a4-tests"
EXECUTION = "csci599-a4-migrate-d3m0a"
CASES = [uuid.UUID(f"{letter * 8}-bbbb-4ccc-8ddd-{'e' * 11}{index}") for index, letter in enumerate("acf", start=1)]
SINCE = dt.datetime(2026, 12, 1, 9, 0, 0, 250000, tzinfo=dt.UTC)
FACT = "fafafafa-bbbb-4ccc-8ddd-eeeeeeeeeefa"
DECISION = "dededede-bbbb-4ccc-8ddd-eeeeeeeeeede"
XACT = "77"


class Column:
    def __init__(self, name: str) -> None:
        self.name = name


class Cursor:
    """What psycopg's execute returns: the rows as tuples and the column names in description."""

    def __init__(self, rows: Sequence[Mapping[str, Any]]) -> None:
        self.description = [Column(name) for name in (rows[0] if rows else {})]
        self._rows = [tuple(row.values()) for row in rows]

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)


def source_rows() -> dict[str, list[dict[str, Any]]]:
    """Synthetic rows of every demo query, in the Python types a psycopg connection returns."""
    at = dt.datetime(2026, 12, 1, 9, 5, tzinfo=dt.UTC)
    naive = dt.datetime(2026, 12, 1, 9, 6)
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in dc.DEMO_QUERIES}
    case1 = str(CASES[0])
    rows["cases"] = [
        {"case_id": case1, "status": "finalized", "park_reason": None, "final_outcome": "approve", "tamper_flag": False,
         "vendor_invoice_number": "MAL-1000", "vendor_code": "V001", "created_at": at}
    ]  # fmt: skip
    rows["plans"] = [
        {"case_id": case1, "version": 1, "parent_version": None, "revision_kind": None, "written_by": "planner",
         "created_at": at},
        {"case_id": case1, "version": 2, "parent_version": 1, "revision_kind": "dispute", "written_by": "reviser",
         "created_at": naive},
    ]  # fmt: skip
    rows["payments"] = [
        {"payment_id": "abababab-bbbb-4ccc-8ddd-eeeeeeeeeeab", "decision_id": DECISION, "case_id": case1,
         "amount_cents": 293611, "vendor_invoice_number": "MAL-1000", "paid_at": at, "xact_id": XACT}
    ]  # fmt: skip
    rows["facts"] = [
        {"fact_id": FACT, "case_id": case1, "vendor_code": "V001", "attribute": "conversion_packaging_bx_ea",
         "value_integer": 25, "trust_level": "trusted", "writer_role": "gate_rw", "source_decision_id": DECISION,
         "superseded_at": None, "xact_id": XACT, "created_at": at}
    ]  # fmt: skip
    rows["recalls"] = [
        {"call_id": "cdcdcdcd-bbbb-4ccc-8ddd-eeeeeeeeeecd", "case_id": str(CASES[2]), "occurred_at": at,
         "memory_refs": [FACT]}
    ]  # fmt: skip
    rows["interrupts"] = [
        {"call_id": "c1c1c1c1-bbbb-4ccc-8ddd-eeeeeeeeeec1", "case_id": case1, "occurred_at": at,
         "arguments": {"request_id": "r1", "packet_hash": "sha256:" + "0" * 64}}
    ]  # fmt: skip
    rows["guardrails"] = [
        {"event_id": "e1e1e1e1-bbbb-4ccc-8ddd-eeeeeeeeeee1", "case_id": None, "occurred_at": at,
         "writer_role": "desk_rw", "node": "boundary_probe", "layer": "database_roles", "action": "blocked",
         "rule": "insert into erp.payments (status page)", "field": None, "detail": "SQLSTATE 42501"}
    ]  # fmt: skip
    rows["canaries"] = [{"source": name, "hits": 0} for name in ("trace_events", "model_input", "tool_calls")]
    rows["model_calls"] = [
        {"call": "m1", "side": "desk", "case_id": case1, "occurred_at": at, "node": "intake_reader",
         "provider": "anthropic", "model_requested": "pinned-model", "model_reported": "pinned-model",
         "outcome": "ok", "tools": []}
    ]  # fmt: skip
    rows["requests"] = [
        {"request_id": "r1", "case_id": case1, "plan_version": 2, "route": "individual_approval",
         "proposed_decision": "pay_in_full", "amount_cents": Decimal("293611"), "status": "decided",
         "created_at": at, "decided_at": dt.date(2026, 12, 1)}
    ]  # fmt: skip
    return rows


class FakeConnection:
    """A test double of eval_ro's connection: answers each demo query by its name; records the parameters."""

    def __init__(self, rows: Mapping[str, list[dict[str, Any]]]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, Any]] = []

    def execute(self, query: str, parameters: Any = None) -> Cursor:
        self.calls.append((query, parameters))
        if query == db_report.DEMO_READ_ONLY:
            return Cursor([])
        name = next(key for key, value in db_report.DEMO_QUERIES.items() if value == query)
        return Cursor(self.rows[name])

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        yield

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeSettings:
    role_passwords: Mapping[str, str] = {}

    def admin_url(self) -> str:
        return "postgresql://migrator@db.invalid:5432/countersign"


@contextlib.contextmanager
def connected(conn: FakeConnection) -> Iterator[None]:
    with (
        mock.patch.object(apply, "login_url", return_value="postgresql://eval_ro@db.invalid/countersign"),
        mock.patch.object(apply, "connect", return_value=conn),
    ):
        yield


def floated(value: Any) -> Any:
    """What Cloud Logging's jsonPayload may make of a JSON value: every whole number a float."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return float(value)
    if isinstance(value, Mapping):
        return {key: floated(item) for key, item in value.items()}
    if isinstance(value, list):
        return [floated(item) for item in value]
    return value


def report_line(rows: Mapping[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """The line db_report's demo mode prints, as main prints it, read back through jsonPayload."""
    with connected(FakeConnection(rows)):
        report = db_report.demo_report(FakeSettings(), CASES, SINCE, dc._canary())  # type: ignore[arg-type]
    line = json.dumps({"record": db_report.RECORD, "ok": True, **report}, sort_keys=True, default=str)
    loaded: dict[str, Any] = floated(json.loads(line))
    return loaded


class FakeGcloud:
    """A recording test double: the execution prints its name, the log read answers with the line."""

    def __init__(self, line: dict[str, Any]) -> None:
        self.line = line
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        call = tuple(argv)
        self.calls.append(call)
        if call[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, "424242424242\n", "")
        if call[:4] == ("gcloud", "run", "jobs", "execute"):
            return Outcome(0, EXECUTION + "\n", "")
        if call[:3] == ("gcloud", "logging", "read"):
            return Outcome(0, json.dumps([{"jsonPayload": self.line}]), "")
        return Outcome(2, "", "unexpected command")


class CopiesTest(unittest.TestCase):
    def test_the_report_runs_the_drivers_queries_canary_shape_and_plain_values(self) -> None:
        self.assertEqual(db_report.DEMO_QUERIES, dc.DEMO_QUERIES)
        self.assertEqual(db_report.DEMO_CANARY.pattern, catalog.CANARY.pattern)
        self.assertIn("demo", db_report.LIMITED_MODES)
        moment = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.timezone(dt.timedelta(hours=-8)))
        values = [
            moment,
            moment.replace(tzinfo=None),
            dt.date(2026, 12, 1),
            Decimal("12.50"),
            uuid.UUID(FACT),
            {"a": [Decimal(1), None, True]},
            (1, "x", 2.5),
            None,
            False,
            7,
        ]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(db_report.demo_plain(value), dc.plain(value))

    def test_the_drivers_canary_is_a_catalog_canary_that_fits_a_job_argument(self) -> None:
        canary = dc._canary()
        self.assertEqual(db_report.canary_argument(canary), canary)
        self.assertEqual(db_reads.canary_argument(canary), canary)
        self.assertNotIn(",", canary)
        for bad in ("", "cnry-a-b-1", "cnry-cobalt-heron-4417,x", "not-a-canary"):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                db_report.canary_argument(bad)


class SameFactsTest(unittest.TestCase):
    """Both targets read the same tables under the same field names, so each assertion is decided alike."""

    def test_the_cloud_path_gives_the_tables_of_the_compose_path(self) -> None:
        rows = source_rows()
        compose_calls: list[Sequence[Any]] = []

        def compose_reader(sql: str, parameters: Sequence[Any]) -> list[dict[str, Any]]:
            compose_calls.append(parameters)
            name = next(key for key, value in dc.DEMO_QUERIES.items() if value == sql)
            return [dict(row) for row in rows[name]]

        compose = dc.collect_facts(compose_reader, [str(case) for case in CASES], SINCE)
        connection = FakeConnection(rows)
        with connected(connection):
            report = db_report.demo_report(FakeSettings(), CASES, SINCE, dc._canary())  # type: ignore[arg-type]
        line = floated(json.loads(json.dumps({"record": db_report.RECORD, "ok": True, **report}, default=str)))
        entry = db_reads.demo_facts({"mode": "demo", "report": line})
        self.assertIsNone(entry.get("error"))
        self.assertNotIn("facts_json", entry["report"])
        cloud = dc.Facts(entry["report"]["facts"])
        self.assertEqual(dict(cloud.tables), dict(compose.tables))
        self.assertEqual(line["rows"]["plans"], 2.0)
        # The parameters: the same cases, canary and moment on both paths.
        reported = [parameters for query, parameters in connection.calls if query != db_report.DEMO_READ_ONLY]
        self.assertEqual(len(reported), len(dc.DEMO_QUERIES))
        cases, since, canary = reported[0]
        self.assertEqual((cases, canary), (compose_calls[0][0], compose_calls[0][2]))
        self.assertEqual(dc.moment(since), dc.moment(compose_calls[0][1]))
        self.assertEqual(connection.calls[0][0], db_report.DEMO_READ_ONLY)

    def test_an_assertion_is_decided_alike_from_both_facts(self) -> None:
        rows = source_rows()
        compose = dc.collect_facts(lambda sql, _p: [dict(r) for r in rows[_name(sql)]], [str(c) for c in CASES], SINCE)
        cloud = dc.Facts(db_reads.demo_facts({"report": report_line(rows)})["report"]["facts"])
        at = dt.datetime(2026, 12, 1, 10, 0, tzinfo=dt.UTC)

        def recall(facts: dc.Facts, moment: dt.datetime) -> tuple[bool, Any]:
            ids = {row["fact_id"] for row in facts.rows("facts", case_id=str(CASES[0]))}
            recalled = [
                row
                for row in facts.rows("recalls", case_id=str(CASES[2]))
                if dc.by(row, "occurred_at", moment) and ids & set(row.get("memory_refs") or [])
            ]
            paid = facts.rows("payments", case_id=str(CASES[0]))
            versions = sorted(int(row["version"]) for row in facts.rows("plans", version=2))
            return bool(recalled) and paid[0]["amount_cents"] == 293611, {"versions": versions}

        decided = [dc._decided("recall", recall, facts, at) for facts in (compose, cloud)]
        self.assertEqual(decided[0], decided[1])
        self.assertTrue(decided[0].passed)

    def test_an_altered_or_missing_string_is_an_error(self) -> None:
        line = report_line(source_rows())
        altered = dict(line, facts_json=line["facts_json"].replace("V001", "V009"))
        self.assertIn("does not match", db_reads.demo_facts({"report": altered})["error"])
        missing = {key: value for key, value in line.items() if key != "facts_json"}
        self.assertIn("no facts_json", db_reads.demo_facts({"report": missing})["error"])
        failed = {"report": None, "error": "the execution exited 1"}
        self.assertEqual(db_reads.demo_facts(dict(failed)), failed)


def _name(sql: str) -> str:
    return next(key for key, value in dc.DEMO_QUERIES.items() if value == sql)


class CommandTest(unittest.TestCase):
    def test_the_drivers_command_is_one_execution_of_the_demo_mode(self) -> None:
        canary = dc._canary()
        out = Path("demo-reads-run-1.json")
        argv = dc.deployed_reads_argv(PROJECT, [str(case) for case in CASES], SINCE, canary, out)
        self.assertEqual(argv[1:6], ("-m", "evals.release.db_reads", "demo", "--project", PROJECT))
        self.assertIn("2026-12-01T09:00:00.250000Z", argv)
        printed = io.StringIO()
        offline = [part for part in argv[3:] if part != "--live"]
        with contextlib.redirect_stdout(printed):
            self.assertEqual(db_reads.main(offline[: offline.index("--out")]), 0)
        command = printed.getvalue()
        expected = ",".join(
            ["--args=python", "-m", "deploy.db_report", "demo"]
            + [part for case in CASES for part in ("--case", str(case))]
            + ["--since", "2026-12-01T09:00:00.250000Z", "--canary", canary]
        )
        self.assertIn(expected, command)

    def test_bad_arguments_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            db_reads.demo_execution(PROJECT, [], SINCE, dc._canary())
        with self.assertRaises(ValueError):
            db_reads.demo_execution(PROJECT, [CASES[0]] * (db_report.MAX_DEMO_CASES + 1), SINCE, dc._canary())
        with self.assertRaises(argparse.ArgumentTypeError):
            db_reads.demo_execution(PROJECT, CASES, SINCE, "cnry-x,y")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            db_reads.main(["demo", "--project", PROJECT, "--case", str(CASES[0]), "--since", "yesterday",
                           "--canary", dc._canary()])  # fmt: skip

    def test_the_report_refuses_bad_arguments_before_it_connects(self) -> None:
        base = ["demo", "--since", "2026-12-01T09:00:00Z", "--canary", dc._canary()]
        too_many = [part for _ in range(db_report.MAX_DEMO_CASES + 1) for part in ("--case", str(CASES[0]))]
        for argv in (base, [*base, "--case", "not-a-uuid"], [*base, *too_many], ["demo", "--case", str(CASES[0])]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                db_report.main(argv, env={})


class LiveReadTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="a4-demo-reads-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def run_live(self, line: dict[str, Any]) -> tuple[int, dict[str, Any], FakeGcloud]:
        runner = FakeGcloud(line)
        out = self.folder / f"read-{len(list(self.folder.iterdir()))}.json"
        argv = ["demo", "--project", PROJECT, "--since", "2026-12-01T09:00:00.250000Z", "--canary", dc._canary()]
        argv += [part for case in CASES for part in ("--case", str(case))] + ["--live", "--out", str(out)]
        with contextlib.redirect_stdout(io.StringIO()):
            status = db_reads.main(argv, live=Live(PROJECT, runner), sleep=lambda _seconds: None)
        return status, json.loads(out.read_text(encoding="ascii")), runner

    def test_a_live_read_writes_the_tables_where_the_driver_reads_them(self) -> None:
        status, record, runner = self.run_live(report_line(source_rows()))
        self.assertEqual(status, 0)
        self.assertTrue(record["passed"])
        self.assertEqual(record["execution"], EXECUTION)
        self.assertNotIn("facts_json", record["report"])
        self.assertEqual(record["report"]["facts"]["plans"][1]["version"], 2)
        self.assertEqual(len([call for call in runner.calls if call[:4] == ("gcloud", "run", "jobs", "execute")]), 1)

    def test_a_live_read_whose_string_was_altered_fails(self) -> None:
        line = report_line(source_rows())
        line["sha256"] = "0" * 64
        status, record, _runner = self.run_live(line)
        self.assertEqual(status, 1)
        self.assertFalse(record["passed"])
        self.assertNotIn("facts", record["report"])


class DoubleScriptTest(unittest.TestCase):
    def write(self, folder: Path, body: Any) -> Path:
        path = folder / f"double-{len(list(folder.iterdir()))}.json"
        path.write_text(json.dumps(body), encoding="ascii")
        return path

    def test_a_compose_run_needs_a_script_keyed_on_each_demo_invoice(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            keys = [[dc.world(task)["invoice_number"], dc.world(task)["vendor_code"]] for task in dc.CASES.values()]
            good = {"keyed_replies": [{"kind": "intake_reader", "contains": key, "reply": {}} for key in keys]}
            self.assertIsNone(dc.double_script_problem(self.write(folder, good)))
            short = {"keyed_replies": good["keyed_replies"][:2]}
            self.assertIn("demo-3", dc.double_script_problem(self.write(folder, short)) or "")
            self.assertIn("not set", dc.double_script_problem(None) or "")
            self.assertIn("cannot be read", dc.double_script_problem(folder / "absent.json") or "")
            self.assertIsNotNone(dc.double_script_problem(self.write(folder, ["not", "an", "object"])))
            env = {
                "A4_DEMO_TARGET": "compose",
                "A4_COMPOSE_PROJECT": "csci599-a4-test-demo",
                "A4_HARNESS_CLERK": "clerk-one",
                "A4_HARNESS_CLERK_PASSWORD": "correct-horse-clerk",
                "A4_HARNESS_CONTROLLER": "controller-one",
                "A4_HARNESS_CONTROLLER_PASSWORD": "correct-horse-controller",
            }
            with self.assertRaises(dc.DemoError) as raised:
                dc.Target.from_env(env)
            self.assertIn(dc.DOUBLE_SCRIPT_COMMAND, str(raised.exception))
            target = dc.Target.from_env({**env, "A4_DEMO_DOUBLE_SCRIPT": str(self.write(folder, good))})
            self.assertIsNotNone(target.double_script)
            cloud = dc.Target.from_env({**env, "A4_DEMO_TARGET": "cloud", "A4_DEMO_PROJECT": "csci599-a4-demo"})
            self.assertIsNone(cloud.double_script)


if __name__ == "__main__":
    unittest.main()
