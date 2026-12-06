"""Tests of the deployed database reads (evals/release/db_reads.py), offline. Standard library only.

Every gcloud command goes to a recording fake runner, a test double that answers an execution of the migration job
with its name and Cloud Logging with the report line; the ids, digests and execution names are synthetic. Nothing
here is evidence of a live run: the reads on the release candidate keep their own evidence (ADR 0040, item 5).

Checks: T-DEP-05, T-DEP-07, T-GATE-81, T-A2A-17
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import db_report  # noqa: E402
from deploy.cloud import names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import db_reads  # noqa: E402

PROJECT = "csci599-a4-tests"
CASE = uuid.UUID("0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61")
REQUEST = uuid.UUID("1c7a4d2f-6e1b-4d2f-8b62-80e4d5c6b7a2")
EXECUTION = "csci599-a4-migrate-x7k2p"


def probe(kind: str, key: uuid.UUID, digest: str, *, found: bool = True) -> dict[str, Any]:
    return {"kind": kind, "id": str(key), "found": found, "tables": [], "sha256": digest}


def report(mode: str, **fields: Any) -> dict[str, Any]:
    return {"record": db_report.RECORD, "ok": True, "mode": mode, **fields}


class FakeGcloud:
    """A recording test double: the execution prints its name; the log read answers with the report line late."""

    def __init__(self, line: dict[str, Any] | None, *, late: int = 0, fail_execute: bool = False) -> None:
        self.line = line
        self.late = late
        self.fail_execute = fail_execute
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append(a)
        if a[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, "424242424242\n", "")
        if a[:4] == ("gcloud", "run", "jobs", "execute"):
            return Outcome(1, "", "ERROR: failed") if self.fail_execute else Outcome(0, EXECUTION + "\n", "")
        if a[:3] == ("gcloud", "logging", "read"):
            if self.late > 0 or self.line is None:
                self.late -= 1
                return Outcome(0, "[]", "")
            return Outcome(0, json.dumps([{"jsonPayload": self.line}]), "")
        return Outcome(2, "", "unexpected command")


def read(path: Path, value: dict[str, Any]) -> Path:
    path.write_text(json.dumps(value), encoding="ascii")
    return path


class CommandTests(unittest.TestCase):
    def test_each_mode_is_one_execution_of_the_migration_job(self) -> None:
        argv = db_reads.probes_execution(PROJECT, [("paid_case", CASE), ("pending_approval", REQUEST)])
        self.assertEqual(argv[:5], ("gcloud", "run", "jobs", "execute", names.MIGRATE))
        self.assertIn(
            f"--args=python,-m,deploy.db_report,probes,--probe=paid_case:{CASE},--probe=pending_approval:{REQUEST}",
            argv,
        )
        self.assertIn("--wait", argv)
        self.assertIn("--args=python,-m,deploy.db_report,digest", db_reads.digest_execution(PROJECT))
        timing = db_reads.a2a_timing_execution(PROJECT, ["m10-run-1", "m10-run-2"])
        self.assertIn("--args=python,-m,deploy.db_report,a2a-timing,--run=m10-run-1,--run=m10-run-2", timing)

    def test_bad_arguments_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            db_reads.probes_execution(PROJECT, [])
        with self.assertRaises(ValueError):
            db_reads.a2a_timing_execution(PROJECT, [])
        with self.assertRaises(ValueError):
            db_reads.report_execution(PROJECT, "rows", ["--case", "a,b"])
        with self.assertRaises(ValueError):
            db_reads.report_execution(PROJECT, "probes", ["--probe", "a", "--probe", "b"])
        with self.assertRaises(argparse.ArgumentTypeError):
            db_reads.probes_execution(PROJECT, [("unknown_kind", CASE)])


class RunReportTests(unittest.TestCase):
    def run_report(self, runner: FakeGcloud, mode: str = "probes") -> dict[str, Any]:
        live = Live(PROJECT, runner)
        argv = db_reads.probes_execution(PROJECT, [("parked_case", CASE)])
        return db_reads.run_report(live, argv, mode, sleep=lambda _seconds: None)

    def test_the_report_is_read_back_from_the_logs_of_the_named_execution(self) -> None:
        runner = FakeGcloud(report("probes", probes=[probe("parked_case", CASE, "a" * 64)]), late=2)
        entry = self.run_report(runner)
        self.assertEqual(entry["execution"], EXECUTION)
        self.assertIsNone(entry.get("error"))
        self.assertEqual(entry["report"]["probes"][0]["sha256"], "a" * 64)
        reads = [call for call in runner.calls if call[:3] == ("gcloud", "logging", "read")]
        self.assertEqual(len(reads), 3)
        self.assertIn(EXECUTION, reads[0][3])

    def test_a_failed_execution_a_missing_line_or_a_failed_report_is_an_error(self) -> None:
        self.assertIn("exited", self.run_report(FakeGcloud(None, fail_execute=True))["error"])
        self.assertIsNotNone(self.run_report(FakeGcloud(None))["error"])
        failed = report("probes", probes=[]) | {"ok": False}
        self.assertIn("did not run", self.run_report(FakeGcloud(failed))["error"])


class CompareTests(unittest.TestCase):
    def reads(self, before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, Any]:
        first = {"execution": "e1", "report": report("probes", probes=before)}
        second = {"execution": "e2", "report": report("probes", probes=after)}
        return db_reads.compare_probes(first, second)

    def test_equal_hashes_n_of_n_pass(self) -> None:
        before = [probe("paid_case", CASE, "a" * 64), probe("pending_approval", REQUEST, "b" * 64)]
        result = self.reads(before, list(reversed(before)))
        self.assertTrue(result["passed"])
        self.assertEqual((result["equal"], result["n"]), (2, 2))

    def test_a_changed_or_missing_record_fails(self) -> None:
        before = [probe("paid_case", CASE, "a" * 64), probe("pending_approval", REQUEST, "b" * 64)]
        changed = self.reads(before, [probe("paid_case", CASE, "c" * 64), before[1]])
        missing = self.reads(before, before[:1])
        gone = self.reads(before, [probe("paid_case", CASE, "a" * 64, found=False), before[1]])
        for result in (changed, missing, gone):
            self.assertFalse(result["passed"])
            self.assertEqual(result["equal"], 1)
        self.assertFalse(self.reads([], [])["passed"])

    def test_two_resets_with_one_digest_matching_the_package_pass(self) -> None:
        one = {"execution": "e1", "report": report("digest", world="demo", sha256="d" * 64, rows_match_package=True)}
        two = {"execution": "e2", "report": report("digest", world="demo", sha256="d" * 64, rows_match_package=True)}
        self.assertTrue(db_reads.compare_digests(one, two)["passed"])
        other = {"execution": "e3", "report": report("digest", world="demo", sha256="e" * 64, rows_match_package=True)}
        self.assertFalse(db_reads.compare_digests(one, other)["passed"])
        short = {"execution": "e4", "report": report("digest", world="demo", sha256="d" * 64, rows_match_package=False)}
        self.assertFalse(db_reads.compare_digests(one, short)["passed"])


class MainTests(unittest.TestCase):
    def test_without_live_the_command_is_printed_and_nothing_runs(self) -> None:
        runner = FakeGcloud(None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = db_reads.main(["digest", "--project", PROJECT], live=Live(PROJECT, runner))
        self.assertEqual(status, 0)
        self.assertEqual(runner.calls, [])
        self.assertIn("deploy.db_report,digest", out.getvalue())

    def test_a_live_read_writes_a_new_redacted_file(self) -> None:
        runner = FakeGcloud(report("digest", world="demo", sha256="d" * 64, rows_match_package=True))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "digest.json"
            arguments = ["digest", "--project", PROJECT, "--live", "--out", str(path)]
            with contextlib.redirect_stdout(io.StringIO()):
                status = db_reads.main(arguments, live=Live(PROJECT, runner), sleep=lambda _s: None)
            text = path.read_text(encoding="ascii")
            self.assertEqual(status, 0)
            self.assertNotIn(PROJECT, text)
            self.assertEqual(json.loads(text)["schema"], db_reads.SCHEMA)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                db_reads.main(arguments, live=Live(PROJECT, runner))

    def test_the_comparisons_run_offline_from_saved_reads(self) -> None:
        before = {"execution": "e1", "report": report("probes", probes=[probe("parked_case", CASE, "a" * 64)])}
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            first, second = read(base / "a.json", before), read(base / "b.json", before)
            arguments = ["compare-probes", "--before", str(first), "--after", str(second), "--out", str(base / "c")]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(db_reads.main(arguments), 0)
            self.assertTrue(json.loads((base / "c").read_text(encoding="ascii"))["passed"])
            broken = base / "broken.json"
            broken.write_text("{", encoding="ascii")
            arguments = ["compare-digests", "--first", str(broken), "--second", str(second), "--out", str(base / "d")]
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(db_reads.main(arguments), 2)


if __name__ == "__main__":
    unittest.main()
