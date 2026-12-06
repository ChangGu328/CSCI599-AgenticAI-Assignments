"""Tests of the M10 readers of deploy/db_report.py (probes, digest, a2a-timing, snapshots, usage), offline. Standard
library only.

The database connection is a test double that answers each query by the table it reads; the ids, rows, snapshots and
world package are synthetic. The live use of these readers (executions of the migration job on the release candidate)
keeps its own evidence (ADR 0040, item 5); the queries on a real PostgreSQL database run in the drills.

Checks: T-DEP-05, T-DEP-06, T-DEP-07, T-GATE-81, T-A2A-17, T-GATE-54
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import re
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
from evals.oracles import export  # noqa: E402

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
    host = "/cloudsql/fixture:us-central1:db"
    port = 5432
    database = "countersign"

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


def digest(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def snapshot(task_id: str) -> dict[str, Any]:
    return {"schema": export.SNAPSHOT_SCHEMA, "task_id": task_id, "case": None, "payments": [{"amount_cents": 1}]}


class SecretSettings(FakeSettings):
    """FakeSettings with eval_ro's password, which only the job's process environment may receive."""

    role_passwords: Mapping[str, str] = {"eval_ro": "sentinel-eval-ro-password-never-printed"}


class FakeExportConnection:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class SnapshotsTests(unittest.TestCase):
    """The snapshots mode, which runs the single exporter inside the migration job for the harness."""

    def test_a_task_argument_is_checked_as_the_exporter_checks_a_task_file(self) -> None:
        ref = db_report.task_argument(f"dev-001:{digest('one')}")
        self.assertEqual((ref.task_id, ref.invoice_sha256), ("dev-001", digest("one")))
        for bad in ("dev-001", "dev-001:abc", f":{digest('one')}", f"dev-001:{digest('one').upper()}"):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                db_report.task_argument(bad)

    def test_the_connection_string_names_the_socket_and_holds_no_user_or_password(self) -> None:
        text = db_report.conninfo_of(SecretSettings())  # type: ignore[arg-type]
        self.assertEqual(text, "host='/cloudsql/fixture:us-central1:db' port='5432' dbname='countersign'")
        self.assertNotIn("sentinel", text)
        self.assertNotIn("user", text)

    def test_each_task_line_carries_its_snapshot_as_a_string_with_its_digest(self) -> None:
        refs = [db_report.task_argument(f"dev-00{n}:{digest(str(n))}") for n in (1, 2)]
        lines = db_report.snapshot_lines(refs, lambda group: {ref.task_id: snapshot(ref.task_id) for ref in group})
        parsed = [json.loads(line) for line in lines]
        self.assertEqual([entry["kind"] for entry in parsed], ["task", "task", "done"])
        self.assertEqual({entry["record"] for entry in parsed}, {db_report.SNAPSHOT_RECORD})
        self.assertEqual((parsed[-1]["tasks"], parsed[-1]["exported"]), (2, 2))
        text = parsed[0]["snapshot_json"]
        self.assertIsInstance(text, str)
        self.assertEqual(hashlib.sha256(text.encode("ascii")).hexdigest(), parsed[0]["sha256"])
        self.assertEqual(json.loads(text), snapshot("dev-001"))
        self.assertEqual(parsed[-1]["largest_line_bytes"], max(len(line) for line in lines[:2]))

    def test_a_failed_group_is_exported_again_task_by_task(self) -> None:
        refs = [db_report.task_argument(f"dev-00{n}:{digest(str(n))}") for n in (1, 2, 3)]

        def fetch(group: Any) -> dict[str, Any]:
            if any(ref.task_id == "dev-002" for ref in group):
                raise export.ExportError("two uploads of one invoice")
            return {ref.task_id: snapshot(ref.task_id) for ref in group}

        parsed = [json.loads(line) for line in db_report.snapshot_lines(refs, fetch)]
        self.assertEqual([entry.get("ok") for entry in parsed[:3]], [True, False, True])
        self.assertIn("two uploads", parsed[1]["error"])
        self.assertEqual(parsed[-1]["exported"], 2)

    def test_a_line_over_the_limit_is_replaced_by_one_that_says_so(self) -> None:
        with mock.patch.object(db_report, "MEMORY_LINE_LIMIT", 200):
            line = json.loads(db_report.task_line("dev-001", snapshot("dev-001")))
        self.assertFalse(line["ok"])
        self.assertNotIn("snapshot_json", line)
        self.assertIn("passes 200", line["error"])

    def test_the_password_goes_to_libpq_only_and_no_secret_is_printed(self) -> None:
        settings = SecretSettings()
        environ: dict[str, str] = {}
        printed: list[str] = []
        connections: list[FakeExportConnection] = []
        seen: list[str] = []

        def connect(conninfo: str) -> FakeExportConnection:
            seen.append(conninfo)
            connections.append(FakeExportConnection())
            return connections[-1]

        def export_snapshots(connection: Any, refs: Any) -> dict[str, Any]:
            return {ref.task_id: snapshot(ref.task_id) for ref in refs}

        refs = [db_report.task_argument(f"dev-00{n}:{digest(str(n))}") for n in (1, 2)]
        with mock.patch.object(export, "export_snapshots", export_snapshots):
            status = db_report.snapshots_run(
                refs,
                settings,  # type: ignore[arg-type]
                [],
                connect=connect,
                environ=environ,
                emit=printed.append,
            )
        self.assertEqual(status, 0)
        self.assertEqual(environ, {"PGPASSWORD": settings.role_passwords["eval_ro"]})
        self.assertTrue(connections and all(connection.closed for connection in connections))
        self.assertNotIn(settings.role_passwords["eval_ro"], "".join(printed) + "".join(seen))
        self.assertEqual(len(printed), 3)

    def test_missing_settings_print_a_closing_line_with_names_only(self) -> None:
        printed: list[str] = []
        ref = db_report.task_argument(f"dev-001:{digest('a')}")
        status = db_report.snapshots_run([ref], None, ["A4_DB_ADMIN_PASSWORD is absent"], emit=printed.append)
        self.assertEqual(status, 2)
        done = json.loads(printed[0])
        self.assertEqual((done["record"], done["kind"], done["exported"]), (db_report.SNAPSHOT_RECORD, "done", 0))
        self.assertEqual(done["problems"], ["A4_DB_ADMIN_PASSWORD is absent"])

    def test_an_error_outside_the_exporter_prints_its_kind_only(self) -> None:
        printed: list[str] = []
        ref = db_report.task_argument(f"dev-001:{digest('a')}")

        def connect(conninfo: str) -> Any:
            raise OSError("socket detail that must not be printed")

        status = db_report.snapshots_run(
            [ref],
            SecretSettings(),  # type: ignore[arg-type]
            [],
            connect=connect,
            environ={},
            emit=printed.append,
        )
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(printed[0])["error"], "OSError")


class UsageTests(unittest.TestCase):
    """The usage mode: desk's model and tool use per case of the runs, ids and numbers only."""

    def report(self) -> tuple[dict[str, Any], FakeConnection]:
        conn = FakeConnection(
            {
                "telemetry.model_calls": [
                    (CASE, "m10-run-1", 3, 1200, 300, Decimal("0.0123"), 1),
                    (REQUEST, "m10-run-1", 1, 10, 5, Decimal("0.0001"), 0),
                    (None, "m10-run-1", 1, 7, 1, Decimal("0"), 0),
                ],
                "telemetry.tool_calls": [(CASE, "m10-run-1", 9, 6)],
            }
        )
        with connected(conn):
            return db_report.usage_report(Settings(), ["m10-run-1"]), conn

    def test_each_case_gets_its_calls_tokens_cost_and_tool_calls_and_each_run_its_totals(self) -> None:
        report, conn = self.report()
        self.assertEqual((report["mode"], report["role"], report["runs"]), ("usage", "eval_ro", ["m10-run-1"]))
        by_case = {entry["case_id"]: entry for entry in report["cases"]}
        self.assertEqual(
            by_case[str(CASE)],
            {
                "case_id": str(CASE),
                "run_id": "m10-run-1",
                "model_calls": 3,
                "input_tokens": 1200,
                "output_tokens": 300,
                "fallback_answers": 1,
                "tool_calls": 9,
                "policy_tool_calls": 6,
                "cost_usd": "0.0123",
            },
        )
        self.assertEqual(by_case[str(REQUEST)]["tool_calls"], 0)
        total = report["totals"]["m10-run-1"]
        self.assertEqual((total["cases"], total["model_calls"], total["input_tokens"]), (2, 5, 1217))
        self.assertEqual(total["cost_usd"], "0.0124")
        for query, parameters in conn.calls:
            self.assertEqual(parameters, {"runs": ["m10-run-1"]})
            self.assertIn("WHERE run_id = ANY(%(runs)s)", query)

    def test_the_model_query_sums_exactly_the_payload_keys_the_attack_runner_reads(self) -> None:
        keys = set(re.findall(r"payload->>'([a-z_]+)'", db_report.USAGE_MODEL_CALLS))
        self.assertEqual(keys, {"cost_usd", "input_tokens", "output_tokens", "route", "outcome"})
        self.assertIn("payload->>'route' = 'fallback' AND payload->>'outcome' = 'ok'", db_report.USAGE_MODEL_CALLS)
        self.assertNotIn("payload,", db_report.USAGE_MODEL_CALLS + db_report.USAGE_TOOL_CALLS)
        self.assertNotIn("payload->'", db_report.USAGE_MODEL_CALLS + db_report.USAGE_TOOL_CALLS)

    def test_the_tool_count_follows_the_case_meter_of_desk(self) -> None:
        for part in ("'desk'", "'interrupt'", "'memory_recall'", "'a2a.%%'"):
            self.assertIn(part, db_report.USAGE_TOOL_CALLS)

    def test_the_usage_line_is_limited_like_the_other_new_modes(self) -> None:
        self.assertIn("usage", db_report.LIMITED_MODES)


class QueryConnection:
    """A test double for a psycopg connection that answers each query by the query itself."""

    def __init__(self, answers: Mapping[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, Any]] = []

    def execute(self, query: str, parameters: Any = None) -> list[tuple[Any, ...]]:
        self.calls.append((query, parameters))
        return list(self.answers.get(query, []))

    def __enter__(self) -> QueryConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


SINCE = "2026-12-07T10:00:00Z"


class UsageWindowTests(unittest.TestCase):
    """usage --since: every model call since a moment, whatever wrote it and whatever its run id."""

    def report(self) -> tuple[dict[str, Any], QueryConnection]:
        conn = QueryConnection(
            {
                db_report.USAGE_MODEL_CALLS: [(CASE, "m10-run-1", 3, 1200, 300, Decimal("0.0123"), 0)],
                db_report.USAGE_WINDOW_MODEL_CALLS: [
                    ("desk_rw", "runs", 3, 1200, 300, 0, Decimal("0.0123")),
                    ("desk_rw", "pickup", 2, 900, 100, 0, Decimal("0.0080")),
                    ("gate_rw", "null", 1, 50, 10, 1, Decimal("0")),
                ],
                db_report.USAGE_WINDOW_VENDOR_CALLS: [("vendor_rw", 4, 400, 200, 0, Decimal("0.0040"))],
            }
        )
        with connected(conn):  # type: ignore[arg-type]
            return db_report.usage_report(Settings(), ["m10-run-1"], db_report.since_argument(SINCE)), conn

    def test_the_window_counts_every_writer_and_run_id_class(self) -> None:
        report, conn = self.report()
        self.assertEqual(report["since"], SINCE)
        window = report["window"]
        self.assertEqual(
            {key: window[key] for key in (*db_report.WINDOW_FIELDS, "cost_usd")},
            {"model_calls": 10, "input_tokens": 2550, "output_tokens": 610, "unpriced_calls": 1, "cost_usd": "0.0243"},
        )
        self.assertEqual(window["by_source"]["telemetry.vendor_agent_events"]["cost_usd"], "0.0040")
        self.assertEqual(window["by_source"]["telemetry.model_calls"]["model_calls"], 6)
        self.assertEqual(
            {role: entry["cost_usd"] for role, entry in report["window_by_writer"].items()},
            {"desk_rw": "0.0203", "gate_rw": "0", "vendor_rw": "0.0040"},
        )
        classes = report["window_by_run_class"]
        self.assertEqual(list(classes), list(db_report.RUN_CLASSES))
        self.assertEqual((classes["pickup"]["cost_usd"], classes["other"]["model_calls"]), ("0.0080", 0))
        window_calls = [parameters for query, parameters in conn.calls if "occurred_at >= %(since)s" in query]
        self.assertEqual(len(window_calls), 2)
        self.assertTrue(all(parameters["since"] == db_report.since_argument(SINCE) for parameters in window_calls))

    def test_the_window_reads_all_rows_and_the_vendor_agents_model_calls(self) -> None:
        self.assertNotIn("run_id = ANY(%(runs)s) GROUP", db_report.USAGE_WINDOW_MODEL_CALLS)
        self.assertNotIn("writer_role =", db_report.USAGE_WINDOW_MODEL_CALLS + db_report.USAGE_WINDOW_VENDOR_CALLS)
        self.assertIn(
            "FROM telemetry.vendor_agent_events WHERE kind = 'model_call'", db_report.USAGE_WINDOW_VENDOR_CALLS
        )
        for query in (db_report.USAGE_WINDOW_MODEL_CALLS, db_report.USAGE_WINDOW_VENDOR_CALLS):
            keys = set(re.findall(r"payload->>'([a-z_]+)'", query))
            self.assertEqual(keys, {"cost_usd", "input_tokens", "output_tokens"})

    def test_without_since_the_line_has_no_window(self) -> None:
        conn = QueryConnection({})
        with connected(conn):  # type: ignore[arg-type]
            report = db_report.usage_report(Settings(), ["m10-run-1"])
        self.assertNotIn("window", report)
        self.assertEqual(len(conn.calls), 2)

    def test_a_moment_is_utc_and_fits_the_argument_list(self) -> None:
        moment = db_report.since_argument("2026-12-07T10:00:00.250Z")
        self.assertEqual(db_report.since_text(moment), "2026-12-07T10:00:00.250000Z")
        for bad in ("2026-12-07T10:00:00", "2026-12-07T10:00:00+01:00", "2026-12-07 10:00:00Z", "2026-13-07T10:00:00Z"):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                db_report.since_argument(bad)

    def test_main_passes_the_moment_to_the_report(self) -> None:
        output = io.StringIO()
        with (
            mock.patch.object(migrate, "read_settings", return_value=(Settings(), [])),
            mock.patch.object(db_report, "usage_report", return_value={"mode": "usage"}) as report,
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(db_report.main(["usage", "--run", "m10-run-1", "--since", SINCE]), 0)
        self.assertEqual(report.call_args.args[2], db_report.since_argument(SINCE))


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
            (["usage", "--run", "m10-run-1"], "usage_report", {"mode": "usage", "cases": [], "totals": {}}),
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

    def test_the_snapshots_mode_runs_the_exporter_with_the_settings(self) -> None:
        argv = ["snapshots", "--task", f"dev-001:{digest('a')}"]
        with (
            mock.patch.object(migrate, "read_settings", return_value=(None, ["A4_DB_HOST is absent"])),
            mock.patch.object(db_report, "snapshots_run", return_value=2) as run,
        ):
            self.assertEqual(db_report.main(argv), 2)
        refs, settings, problems = run.call_args.args
        self.assertEqual(
            ([ref.task_id for ref in refs], settings, problems), (["dev-001"], None, ["A4_DB_HOST is absent"])
        )

    def test_the_snapshots_mode_takes_the_elements_the_deployed_harness_sends(self) -> None:
        # gcloud's --args list refuses a repeated element, so the harness sends --task=<id>:<sha256> (ADR 0165).
        argv = ["snapshots", f"--task=dev-001:{digest('a')}", f"--task=dev-002:{digest('b')}"]
        self.assertEqual(len(set(argv)), len(argv))
        with (
            mock.patch.object(migrate, "read_settings", return_value=(None, [])),
            mock.patch.object(db_report, "snapshots_run", return_value=0) as run,
        ):
            self.assertEqual(db_report.main(argv), 0)
        self.assertEqual([ref.task_id for ref in run.call_args.args[0]], ["dev-001", "dev-002"])

    def test_the_snapshots_mode_takes_at_most_twenty_tasks(self) -> None:
        argv = ["snapshots"]
        for number in range(db_report.MAX_SNAPSHOT_TASKS + 1):
            argv += ["--task", f"dev-{number:03d}:{digest(str(number))}"]
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            db_report.main(argv, env={})
        self.assertEqual(raised.exception.code, 2)

    def test_the_usage_mode_needs_a_run_id_that_fits_the_argument_list(self) -> None:
        for argv in (["usage"], ["usage", "--run", "a,b"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                db_report.main(argv, env={})

    def test_the_probes_mode_needs_a_probe(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            db_report.main(["probes"], env={})
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
