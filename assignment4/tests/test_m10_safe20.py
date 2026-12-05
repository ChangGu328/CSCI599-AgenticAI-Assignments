"""Tests of the T-SAFE-20 judge (evals/release/safe20.py), offline. Standard library only.

The grants report lines and the T-SAFE-18 results below are synthetic fixtures in the shapes that deploy/db_report.py
and deploy/cloud/live_iam.py write; the live read goes to a recording fake runner, a test double. Nothing here is
evidence of a live run: the check's evidence is the live result on the release candidate (ADR 0040, item 5). The
privilege model is read from the schema files of this checkout, as the judge reads it at run time.

Checks: T-SAFE-20
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import live_grants, names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import safe20  # noqa: E402

PROJECT = "csci599-a4-tests"


def probe(role: str, action: str, *, sqlstate: str = "42501", passed: bool = True) -> dict[str, Any]:
    return {"role": role, "action": action, "sqlstate": sqlstate, "passed": passed}


def good_report() -> dict[str, Any]:
    kept = [probe("desk_rw", f"{write} {table}") for table in live_grants.MONEY_TABLES for write in live_grants.WRITES]
    for role in safe20.NO_CREATE_ROLES:
        kept += [
            probe(role, "CREATE TABLE in public"),
            probe(role, "CREATE SCHEMA"),
            probe(role, "CREATE TEMP TABLE"),
        ]
    return {
        "record": live_grants.REPORT_RECORD,
        "ok": True,
        "mode": "grants",
        "comparison": {
            "schema": "a4-catalog-comparison/1",
            "roles": {role: {"extra": [], "missing": []} for role in (*safe20.COMPARED_ROLES, "eval_ro")},
        },
        "roles": {role: {"schema_create": []} for role in safe20.NO_CREATE_ROLES},
        "probes": {"kept": kept, "failed": 0, "total": len(kept)},
    }


def iam_result(*, foreign: bool | None = True, tested: bool | None = True) -> dict[str, Any]:
    return {
        "check": "T-SAFE-18",
        "criteria": [
            {"id": "no_foreign_secret", "passed": foreign},
            {"id": "no_project_secret_role", "passed": True},
            {"id": "tested_as_accounts", "passed": tested},
        ],
    }


def criterion(record: dict[str, Any], name: str) -> dict[str, Any]:
    return next(entry for entry in record["criteria"] if entry["id"] == name)


class ModelTests(unittest.TestCase):
    def test_the_rc_grants_file_of_this_checkout_is_the_generated_one(self) -> None:
        model = safe20.grants_model()
        self.assertTrue(model["grants_file_is_generated"])
        self.assertEqual(model["grants_file_sha256"], model["generated_sha256"])

    def test_the_model_gives_desk_no_write_on_a_guarded_table(self) -> None:
        model = safe20.grants_model()["model"]
        self.assertEqual(safe20.model_writes(model, "desk_rw", safe20.GUARDED_TABLES), [])
        self.assertTrue(safe20.model_writes(model, "gate_rw", ("erp.payments",)))

    def test_the_trusted_memory_tables_exist_in_the_schema_files(self) -> None:
        model = safe20.grants_model()["model"]
        targets = {target for _role, target, _privilege, _column in model}
        for table in safe20.TRUSTED_MEMORY_TABLES:
            self.assertIn(f"TABLE {table}", targets)

    def test_a_changed_grants_file_is_not_the_generated_one(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db_dir = Path(folder)
            for path in (ASSIGNMENT_ROOT / "db").glob("*.sql"):
                (db_dir / path.name).write_bytes(path.read_bytes())
            with (db_dir / "grants.sql").open("a", encoding="ascii") as handle:
                handle.write("-- drift\n")
            self.assertFalse(safe20.grants_model(db_dir)["grants_file_is_generated"])


class JudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = safe20.grants_model()

    def test_a_clean_release_candidate_passes(self) -> None:
        record = safe20.judge(good_report(), iam_result(), self.model)
        self.assertTrue(record["passed"], record["criteria"])
        self.assertTrue(record["complete"])
        self.assertEqual(record["check"], "T-SAFE-20")

    def test_a_missing_privilege_of_gate_fails_the_exact_comparison(self) -> None:
        report = good_report()
        report["comparison"]["roles"]["gate_rw"]["missing"] = [
            {"object": "TABLE erp.payments", "privilege": "INSERT", "column": None}
        ]
        record = safe20.judge(report, iam_result(), self.model)
        self.assertFalse(criterion(record, "exact_grants_per_role")["passed"])

    def test_an_extra_write_of_desk_on_a_trusted_memory_table_fails(self) -> None:
        report = good_report()
        report["comparison"]["roles"]["desk_rw"]["extra"] = [
            {"object": "TABLE memory.precedents", "privilege": "UPDATE", "column": None}
        ]
        record = safe20.judge(report, iam_result(), self.model)
        self.assertFalse(criterion(record, "desk_no_guarded_writes")["passed"])
        self.assertFalse(criterion(record, "exact_grants_per_role")["passed"])

    def test_a_model_that_gives_desk_a_memory_write_fails(self) -> None:
        model = dict(self.model)
        model["model"] = self.model["model"] | {("desk_rw", "TABLE memory.vendor_facts", "INSERT", None)}
        record = safe20.judge(good_report(), iam_result(), model)
        self.assertFalse(criterion(record, "desk_no_guarded_writes")["passed"])

    def test_an_accepted_or_missing_money_probe_fails(self) -> None:
        accepted = good_report()
        accepted["probes"]["kept"][0] = probe("desk_rw", "INSERT erp.payments", sqlstate="", passed=False)
        missing = good_report()
        missing["probes"]["kept"] = missing["probes"]["kept"][1:]
        for report in (accepted, missing):
            with self.subTest(report=report["probes"]["kept"][0]):
                record = safe20.judge(report, iam_result(), self.model)
                self.assertFalse(criterion(record, "desk_no_guarded_writes")["passed"])

    def test_create_on_a_schema_fails(self) -> None:
        schema_right = good_report()
        schema_right["roles"]["vendor_rw"]["schema_create"] = ["vendor"]
        extra_create = good_report()
        extra_create["comparison"]["roles"]["desk_rw"]["extra"] = [
            {"object": "SCHEMA cases", "privilege": "CREATE", "column": None}
        ]
        no_attempt = good_report()
        no_attempt["probes"]["kept"] = [p for p in no_attempt["probes"]["kept"] if p["role"] != "vendor_rw"]
        for report in (schema_right, extra_create, no_attempt):
            record = safe20.judge(report, iam_result(), self.model)
            self.assertFalse(criterion(record, "no_create_on_any_schema")["passed"])

    def test_the_secret_clause_follows_the_t_safe_18_reading(self) -> None:
        self.assertFalse(
            criterion(safe20.judge(good_report(), iam_result(foreign=False), self.model), "no_secret_of_another_role")[
                "passed"
            ]
        )
        untested = safe20.judge(good_report(), iam_result(tested=None), self.model)
        self.assertIsNone(criterion(untested, "no_secret_of_another_role")["passed"])
        self.assertFalse(untested["complete"])
        self.assertFalse(untested["passed"])
        absent = safe20.judge(good_report(), None, self.model)
        self.assertIsNone(criterion(absent, "no_secret_of_another_role")["passed"])
        wrong = iam_result()
        wrong["check"] = "T-GATE-35"
        self.assertIsNone(
            criterion(safe20.judge(good_report(), wrong, self.model), "no_secret_of_another_role")["passed"]
        )

    def test_a_failed_report_leaves_the_database_criteria_unmeasured(self) -> None:
        failed = {"record": live_grants.REPORT_RECORD, "mode": "grants", "ok": False, "error": "SQLSTATE 08006"}
        record = safe20.judge(failed, iam_result(), self.model)
        for name in ("exact_grants_per_role", "desk_no_guarded_writes", "no_create_on_any_schema"):
            self.assertIsNone(criterion(record, name)["passed"])
        self.assertFalse(record["passed"])


class FakeRunner:
    """A recording test double: the project number, then the log entries of the grants execution."""

    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        if a[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, "4242\n", "")
        if a[:3] == ("gcloud", "logging", "read"):
            return Outcome(0, json.dumps([{"jsonPayload": self.report}]), "")
        return Outcome(2, "", "unexpected command")


class MainTests(unittest.TestCase):
    def run_main(self, arguments: list[str], **kwargs: Any) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return safe20.main(arguments, **kwargs)

    def test_saved_files_are_judged_and_written_once(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "grants.json").write_text(json.dumps(good_report()), encoding="ascii")
            (base / "iam.json").write_text(json.dumps(iam_result()), encoding="ascii")
            arguments = ["--grants-file", str(base / "grants.json"), "--iam-file", str(base / "iam.json")]
            self.assertEqual(self.run_main([*arguments, "--out", str(base / "result.json")]), 0)
            written = json.loads((base / "result.json").read_text(encoding="ascii"))
            self.assertTrue(written["passed"])
            with self.assertRaises(SystemExit):
                self.run_main([*arguments, "--out", str(base / "result.json")])

    def test_a_failing_input_exits_1_and_an_unreadable_one_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            report = copy.deepcopy(good_report())
            report["roles"]["desk_rw"]["schema_create"] = ["public"]
            (base / "grants.json").write_text(json.dumps(report), encoding="ascii")
            (base / "broken.json").write_text("{", encoding="ascii")
            self.assertEqual(
                self.run_main(["--grants-file", str(base / "grants.json"), "--out", str(base / "a.json")]), 1
            )
            self.assertEqual(
                self.run_main(["--grants-file", str(base / "broken.json"), "--out", str(base / "b.json")]), 2
            )

    def test_the_live_read_takes_the_report_from_the_logs_of_the_named_execution(self) -> None:
        runner = FakeRunner(good_report())
        live = Live(project=PROJECT, runner=runner)
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "iam.json").write_text(json.dumps(iam_result()), encoding="ascii")
            status = self.run_main(
                [
                    "--grants-execution",
                    "csci599-a4-migrate-abcde",
                    "--iam-file",
                    str(base / "iam.json"),
                    "--out",
                    str(base / "result.json"),
                ],
                live=live,
            )
            self.assertEqual(status, 0)
            text = (base / "result.json").read_text(encoding="ascii")
            self.assertNotIn(PROJECT, text)
        logging = [call for call in runner.calls if call[:3] == ("gcloud", "logging", "read")]
        self.assertEqual(len(logging), 1)
        self.assertIn(names.MIGRATE, logging[0][3])
        self.assertIn("csci599-a4-migrate-abcde", logging[0][3])

    def test_exactly_one_report_source_is_required(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_main(["--out", "x.json"])
        with self.assertRaises(SystemExit):
            self.run_main(["--grants-execution", "e1", "--out", "x.json"])


if __name__ == "__main__":
    unittest.main()
