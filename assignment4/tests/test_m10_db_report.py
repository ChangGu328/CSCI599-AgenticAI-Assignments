"""Tests of the M10 readers of deploy/db_report.py (probes, digest, a2a-timing), offline. Standard library only.

The database connection is a test double that answers each query by the table it reads; the ids, rows and world
package are synthetic. The live use of these readers (executions of the migration job on the release candidate) keeps
its own evidence (ADR 0040, item 5); the queries on a real PostgreSQL database run in the drills.

Checks: T-DEP-05, T-DEP-06, T-DEP-07, T-GATE-81, T-A2A-17
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from collections.abc import Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402
from deploy import db_report, m7_live, migrate  # noqa: E402

CASE = uuid.UUID("0b6f3c1e-5d0a-4c1e-9a51-7f2d3c4b5a61")
REQUEST = uuid.UUID("1c7a4d2f-6e1b-4d2f-8b62-80e4d5c6b7a2")
SENTINEL = "sentinel-row-content-never-printed"


class FakeConnection:
    """A test double for a psycopg connection: answers each query by the first table name it holds."""

    def __init__(self, answers: Mapping[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, Any]] = []

    def execute(self, query: str, parameters: Any = None) -> list[tuple[Any, ...]]:
        self.calls.append((query, parameters))
        found = [(query.find(f"FROM {table} "), table) for table in self.answers if f"FROM {table} " in query]
        if not found:
            raise AssertionError(f"unexpected query: {query}")
        return list(self.answers[min(found)[1]])

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeSettings:
    """A test double of migrate.Settings: only what the readers use."""

    world = "demo"
    role_passwords: Mapping[str, str] = {}

    def admin_url(self) -> str:
        return "postgresql://migrator@db.invalid:5432/countersign"


def Settings() -> Any:  # noqa: N802 - reads like the class it stands in for
    return FakeSettings()


@contextlib.contextmanager
def connected(conn: FakeConnection) -> Iterator[None]:
    with (
        mock.patch.object(apply, "login_url", return_value="postgresql://eval_ro@db.invalid/countersign"),
        mock.patch.object(apply, "connect", return_value=conn),
    ):
        yield


class ArgumentTests(unittest.TestCase):
    def test_a_probe_is_a_known_kind_and_a_uuid(self) -> None:
        self.assertEqual(db_report.probe_argument(f"parked_case:{CASE}"), ("parked_case", CASE))
        for text in (f"nope:{CASE}", "paid_case:not-a-uuid", "paid_case", f"paid_case:{CASE},--x"):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                db_report.probe_argument(text)

    def test_a_run_id_fits_the_argument_list_of_gcloud(self) -> None:
        self.assertEqual(db_report.run_argument("m10-run-7"), "m10-run-7")
        for text in ("a,b", "a b", ""):
            with self.subTest(text=text), self.assertRaises(argparse.ArgumentTypeError):
                db_report.run_argument(text)

    def test_every_probe_kind_of_the_drills_is_known(self) -> None:
        self.assertEqual(
            set(db_report.PROBE_TABLES),
            {"paid_case", "pending_approval", "parked_case", "memory_fact", "vendor_wait"},
        )


class DigestTests(unittest.TestCase):
    def test_the_digest_ignores_the_order_of_the_rows(self) -> None:
        self.assertEqual(db_report.rows_digest(["(b)", "(a)"]), db_report.rows_digest(["(a)", "(b)"]))
        self.assertEqual(db_report.rows_digest(["(a)", "(b)"])[0], 2)
        self.assertNotEqual(db_report.rows_digest(["(a)"]), db_report.rows_digest(["(a)", "(a)"]))


class ProbesTests(unittest.TestCase):
    def report(self, answers: Mapping[str, list[tuple[Any, ...]]], probes: list[tuple[str, uuid.UUID]]) -> Any:
        conn = FakeConnection(answers)
        with connected(conn):
            return db_report.probes_report(Settings(), probes), conn

    def test_each_probe_is_hashed_per_table_and_no_row_content_is_kept(self) -> None:
        answers = {
            "cases.cases": [(f"({CASE},finalized,{SENTINEL})",)],
            "approvals.decisions": [("(d1,approve)",)],
            "erp.payments": [("(p1,1200)",)],
            "cases.approval_requests": [(f"({REQUEST},pending)",)],
        }
        report, conn = self.report(answers, [("paid_case", CASE), ("pending_approval", REQUEST)])
        self.assertEqual(report["mode"], "probes")
        self.assertEqual(report["role"], "eval_ro")
        paid, pending = report["probes"]
        self.assertEqual(
            [part["table"] for part in paid["tables"]], [t for t, _ in db_report.PROBE_TABLES["paid_case"]]
        )
        self.assertTrue(paid["found"] and pending["found"])
        self.assertNotIn(SENTINEL, json.dumps(report))
        for query, parameters in conn.calls:
            self.assertIn("SELECT t::text FROM", query)
            self.assertIn(parameters["value"], (CASE, REQUEST))

    def test_a_changed_row_changes_the_hash_and_a_missing_record_is_not_found(self) -> None:
        before, _ = self.report({"cases.cases": [("(a,parked)",)]}, [("parked_case", CASE)])
        same, _ = self.report({"cases.cases": [("(a,parked)",)]}, [("parked_case", CASE)])
        after, _ = self.report({"cases.cases": [("(a,running)",)]}, [("parked_case", CASE)])
        gone, _ = self.report({"cases.cases": []}, [("parked_case", CASE)])
        self.assertEqual(before["probes"][0]["sha256"], same["probes"][0]["sha256"])
        self.assertNotEqual(before["probes"][0]["sha256"], after["probes"][0]["sha256"])
        self.assertFalse(gone["probes"][0]["found"])


class WorldDigestTests(unittest.TestCase):
    def package(self, folder: Path) -> Path:
        world = folder / "demo"
        (world / "tables").mkdir(parents=True)
        files = []
        for name, lines in (("erp.vendors", ['{"vendor_id": "v1"}', '{"vendor_id": "v2"}']), ("kb.sections", ["{}"])):
            data = ("\n".join(lines) + "\n").encode("ascii")
            (world / "tables" / f"{name}.jsonl").write_bytes(data)
            files.append({"path": f"tables/{name}.jsonl", "sha256": hashlib.sha256(data).hexdigest()})
        manifest = {"schema": apply.MANIFEST_SCHEMA, "files": files}
        (world / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")
        return world

    def test_the_loaded_world_is_digested_per_table_with_the_package_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            world = self.package(Path(folder))
            conn = FakeConnection({"erp.vendors": [("(v2)",), ("(v1)",)], "kb.sections": [("(s1)",)]})
            with connected(conn), mock.patch.object(migrate, "world_directory", return_value=world):
                report = db_report.digest_report(Settings())
                shuffled = FakeConnection({"erp.vendors": [("(v1)",), ("(v2)",)], "kb.sections": [("(s1)",)]})
                with mock.patch.object(apply, "connect", return_value=shuffled):
                    again = db_report.digest_report(Settings())
        self.assertEqual(report["world"], "demo")
        self.assertEqual([entry["table"] for entry in report["tables"]], ["erp.vendors", "kb.sections"])
        self.assertTrue(report["rows_match_package"])
        self.assertEqual(report["sha256"], again["sha256"])
        self.assertEqual(len(report["package_files"]), 2)
        self.assertTrue(all(len(entry["sha256"]) == 64 for entry in report["package_files"]))

    def test_a_missing_row_breaks_the_match_with_the_package(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            world = self.package(Path(folder))
            conn = FakeConnection({"erp.vendors": [("(v1)",)], "kb.sections": [("(s1)",)]})
            with connected(conn), mock.patch.object(migrate, "world_directory", return_value=world):
                report = db_report.digest_report(Settings())
        self.assertFalse(report["rows_match_package"])

    def test_a_missing_package_is_an_error(self) -> None:
        with (
            mock.patch.object(migrate, "world_directory", return_value=None),
            self.assertRaises(apply.ApplyError),
        ):
            db_report.digest_report(Settings())


class A2ATimingTests(unittest.TestCase):
    def test_frames_keep_timing_fields_only_in_the_shape_m7_live_reads(self) -> None:
        conn = FakeConnection(
            {
                "telemetry.a2a_frames": [
                    ("client", "SendMessage", "m10-run-1", "2026-12-07T10:00:00+00:00", Decimal("2400.5")),
                    ("client", "GetTask", "m10-run-1", "2026-12-07T10:00:03+00:00", 310),
                    ("server", "SendMessage", "m10-run-1", "2026-12-07T10:00:01+00:00", None),
                ],
                "telemetry.vendor_agent_events": [("model_call", "2026-12-07T10:00:01+00:00", 1800)],
            }
        )
        with connected(conn):
            report = db_report.a2a_timing_report(Settings(), ["m10-run-1"])
        self.assertEqual(report["mode"], "a2a-timing")
        self.assertEqual(set(report["frames"][0]), {"side", "rpc_method", "run_id", "occurred_at", "payload"})
        self.assertEqual(report["frames"][0]["payload"], {"elapsed_ms": 2400.5})
        self.assertIsNone(report["frames"][2]["payload"]["elapsed_ms"])
        for query, parameters in conn.calls:
            self.assertNotIn("request_sha256", query)
            self.assertEqual(parameters, {"runs": ["m10-run-1"]})
        timing = m7_live.timing(report, "m10-run-1")
        self.assertEqual(timing["exchanges"]["n"], 2)
        self.assertEqual(timing["vendor_model_calls"]["n"], 1)


class MainTests(unittest.TestCase):
    def run_main(self, argv: list[str], reporter: str, report: dict[str, Any]) -> tuple[int, str]:
        output = io.StringIO()
        with (
            mock.patch.object(migrate, "read_settings", return_value=(Settings(), [])),
            mock.patch.object(db_report, reporter, return_value=report),
            contextlib.redirect_stdout(output),
        ):
            status = db_report.main(argv)
        return status, output.getvalue()

    def test_each_new_mode_prints_one_line_of_its_report(self) -> None:
        cases = (
            (["probes", "--probe", f"paid_case:{CASE}"], "probes_report", {"mode": "probes", "probes": []}),
            (["digest"], "digest_report", {"mode": "digest", "tables": []}),
            (["a2a-timing", "--run", "m10-run-1"], "a2a_timing_report", {"mode": "a2a-timing", "frames": []}),
        )
        for argv, reporter, report in cases:
            with self.subTest(mode=argv[0]):
                status, output = self.run_main(argv, reporter, report)
                self.assertEqual(status, 0)
                line = json.loads(output)
                self.assertEqual((line["record"], line["ok"], line["mode"]), (db_report.RECORD, True, argv[0]))

    def test_a_line_over_the_limit_is_refused_for_the_new_modes(self) -> None:
        big = {"mode": "a2a-timing", "frames": ["x" * (db_report.MEMORY_LINE_LIMIT + 1)]}
        status, output = self.run_main(["a2a-timing", "--run", "r1"], "a2a_timing_report", big)
        self.assertEqual(status, 1)
        self.assertFalse(json.loads(output)["ok"])

    def test_the_probes_mode_needs_a_probe(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            db_report.main(["probes"], env={})
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
