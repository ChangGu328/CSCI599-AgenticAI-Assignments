"""The development checks DV-1 and DV-2 of the test-set specification (Section 5.6; deploy/m9_dv.py): their analysis
over plain rows, the negative cases that must fail them, and DV-2's procedure run offline over the world package.

DV-1's rows are built from the committed C09-b metadata, gold and world tables, so the kind of each printed PO is
judged on the real ledger rows; its reader double is run on the committed invoice PDFs. DV-2's procedure is the one
function deploy.m5_checks.rule_double_task, here over the TEST DOUBLES of tests/m5_world.py (the kb tables served from
the package files and an in-memory word-overlap search), so its ranker criterion fails by design and every other
criterion passes. No model, database or network is used. A pass here is not the evidence of DV-1 or DV-2; a report of
`python3 -m deploy.m9_dv` on the Compose database is.
"""

from __future__ import annotations

import copy
import functools
import json
import sys
import unittest
import uuid
from pathlib import Path
from typing import Any, cast
from unittest import mock

import app_path  # noqa: F401

from m5_world import WorldSearch, WorldSource, world

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import m5_checks as m5  # noqa: E402
from deploy import m9_dv as dv  # noqa: E402
from desk.retrieval.search import ItemFacts  # noqa: E402

TABLES = ASSIGNMENT / "evals" / "worlds" / "dev" / "tables"
COMMIT = "a" * 40
IDENTITY_DV1 = {
    "database": "countersign",
    "current_user": "desk_rw",
    "host": "127.0.0.1",
    "port": 55490,
    "commit": COMMIT,
    "head": COMMIT,
    "reader_label": dv.READER_LABEL,
    "planner_label": dv.PLANNER_LABEL,
}
IDENTITY_DV2 = {
    "database": "countersign",
    "current_user": "desk_rw",
    "host": "127.0.0.1",
    "port": 55490,
    "commit": COMMIT,
    "head": COMMIT,
    "embedder": "TEST DOUBLE embedder label",
    "label": dv.DV2_LABEL,
    "trace_sha256": "0" * 64,
}

type Row = dict[str, Any]


def _rows(name: str) -> list[Row]:
    return [json.loads(line) for line in (TABLES / name).read_text(encoding="utf-8").splitlines() if line.strip()]


@functools.cache
def ledger_by_number() -> dict[str, list[Row]]:
    """The POs of the world package by number, shaped as DV-1 reads them from the database."""
    codes = {row["vendor_id"]: row["vendor_code"] for row in _rows("erp.vendors.jsonl")}
    numbers = {row["item_id"]: row["item_number"] for row in _rows("erp.items.jsonl")}
    items: dict[str, list[str]] = {}
    for line in _rows("erp.purchase_order_lines.jsonl"):
        items.setdefault(line["po_id"], []).append(numbers[line["item_id"]])
    found: dict[str, list[Row]] = {}
    for po in _rows("erp.purchase_orders.jsonl"):
        found.setdefault(po["po_number"], []).append(
            {
                "po_id": po["po_id"],
                "po_number": po["po_number"],
                "status": po["status"],
                "vendor_code": codes[po["vendor_id"]],
                "item_numbers": sorted(items.get(po["po_id"], [])),
            }
        )
    return found


def cited(po: Row) -> Row:
    return {"kind": "purchase_order", "code": po["po_number"], "ledger_id": po["po_id"]}


def good_dv1_cases() -> list[Row]:
    """The rows a correct DV-1 run gives for the three C09-b tasks."""
    cases = []
    for task in dv.c09b_tasks():
        gold = json.loads((dv.GOLD_DIR / f"{task['task_id']}.json").read_text(encoding="utf-8"))
        ledger = ledger_by_number()[task["printed_po"]]
        cases.append(
            {
                "task_id": task["task_id"],
                "kind": task["kind"],
                "vendor_code": task["vendor_code"],
                "printed_po": task["printed_po"],
                "page_po": task["printed_po"],
                "read_po": task["printed_po"],
                "read_vendor": task["vendor_code"],
                "stored_po": task["printed_po"],
                "invoiced_items": sorted(
                    {line["item_number"] for line in gold["invoice"]["lines"] if line.get("item_number")}
                ),
                "file_problems": [],
                "ledger": ledger,
                "case_id": str(uuid.uuid4()),
                "status": "parked",
                "park_reason": "dependency_unavailable",
                "vendor_resolved": True,
                "ungrounded": [],
                "model_nodes": ["draft"],
                "planner_requests": [
                    {
                        "node": "draft",
                        "input": {
                            "printed_purchase_order": cited(ledger[0]),
                            "printed_purchase_order_in_ledger": True,
                            "purchase_order_number_printed": True,
                        },
                    }
                ],
                "counts": {"approval_requests": 0, "payments": 0},
            }
        )
    return cases


def by_name(report: Row) -> dict[str, Row]:
    return {item["name"]: item for item in report["criteria"]}


def failing(report: Row) -> list[str]:
    return [item["name"] for item in report["criteria"] if not item["passed"]]


class DV1Case(unittest.TestCase):
    """Checks: T-EVAL-18"""

    def report(self, cases: list[Row], identity: Row | None = None) -> Row:
        return dv.dv1_report(cases, dict(identity or IDENTITY_DV1), dv.c09b_tasks(), dv.gold_c09b_ids())


class DV1AnalysisTests(DV1Case):
    """Checks: T-EVAL-18"""

    def test_the_development_set_has_three_c09b_tasks_one_of_each_kind(self) -> None:
        tasks = dv.c09b_tasks()
        self.assertEqual([task["task_id"] for task in tasks], dv.gold_c09b_ids())
        self.assertEqual(sorted(task["kind"] for task in tasks), sorted(dv.KINDS))
        for task in tasks:
            self.assertEqual(len(ledger_by_number()[task["printed_po"]]), 1, task)

    def test_a_correct_run_passes_every_criterion(self) -> None:
        report = self.report(good_dv1_cases())
        self.assertEqual(failing(report), [])
        self.assertTrue(report["passed"])
        self.assertEqual(report["check"], "DV-1")
        self.assertEqual(report["schema"], "a4-m9-dv/1")
        self.assertEqual(len(report["criteria"]), 7)

    def test_a_double_that_returns_a_different_po_number_fails(self) -> None:
        cases = good_dv1_cases()
        for case in cases:
            # Another existing PO of the ledger: the PO that the gold compares, which a planner would then load.
            meta = json.loads((dv.META_DIR / f"{case['task_id']}.json").read_text(encoding="utf-8"))
            other = ledger_by_number()[meta["parameters"]["compared_po"]][0]
            case["read_po"] = case["stored_po"] = other["po_number"]
            case["planner_requests"][0]["input"]["printed_purchase_order"] = cited(other)
        report = self.report(cases)
        self.assertEqual(failing(report), [dv.D1_DOUBLE, dv.D1_PLANNER])
        self.assertFalse(report["passed"])
        self.assertIn("not the printed", " ".join(by_name(report)[dv.D1_DOUBLE]["problems"]))

    def test_a_reader_that_does_not_pass_the_cited_po_to_the_planner_fails(self) -> None:
        cases = good_dv1_cases()
        closed = next(case for case in cases if case["kind"] == "closed")
        # The validation the requirement forbids: a closed PO dropped, so the planner searches instead.
        closed["planner_requests"][0]["input"].update(
            {"printed_purchase_order": None, "printed_purchase_order_in_ledger": False}
        )
        report = self.report(cases)
        self.assertEqual(failing(report), [dv.D1_PLANNER])
        self.assertEqual(by_name(report)[dv.D1_PLANNER]["observed"], 2)
        self.assertTrue(all(p.startswith(closed["task_id"]) for p in by_name(report)[dv.D1_PLANNER]["problems"]))

    def test_a_cited_po_with_another_ledger_id_fails(self) -> None:
        cases = good_dv1_cases()
        cases[0]["planner_requests"][0]["input"]["printed_purchase_order"]["ledger_id"] = str(uuid.uuid4())
        self.assertEqual(failing(self.report(cases)), [dv.D1_PLANNER])

    def test_a_case_that_never_reached_the_planner_fails(self) -> None:
        cases = good_dv1_cases()
        cases[1].update(planner_requests=[], model_nodes=[], ungrounded=["not printed: total_cents"])
        cases[1]["park_reason"] = "unreadable_invoice"
        report = self.report(cases)
        self.assertEqual(failing(report), [dv.D1_READER, dv.D1_PLANNER, dv.D1_NOTHING])

    def test_a_missing_kind_or_an_empty_run_fails(self) -> None:
        report = self.report(good_dv1_cases()[:2])
        self.assertEqual(failing(report), [dv.D1_TASKS])
        empty = self.report([])
        self.assertEqual(failing(empty), [name for name in by_name(empty) if name != dv.D1_IDENTITY])
        with mock.patch.object(dv, "c09b_tasks", return_value=dv.c09b_tasks()[:2]):
            short = dv.dv1_report(good_dv1_cases()[:2], dict(IDENTITY_DV1), dv.c09b_tasks(), dv.gold_c09b_ids())
        self.assertIn(dv.D1_TASKS, failing(short))

    def test_a_printed_po_of_another_kind_fails_the_ledger_criterion(self) -> None:
        cases = good_dv1_cases()
        closed = next(case for case in cases if case["kind"] == "closed")
        closed["ledger"] = [{**closed["ledger"][0], "status": "open"}]
        missing = next(case for case in cases if case["kind"] == "missing_item")
        missing["ledger"] = [{**missing["ledger"][0], "item_numbers": missing["invoiced_items"]}]
        other = next(case for case in cases if case["kind"] == "other_vendor")
        other["ledger"] = other["ledger"] * 2
        report = self.report(cases)
        self.assertEqual(by_name(report)[dv.D1_LEDGER]["observed"], 0)
        self.assertIn(dv.D1_LEDGER, failing(report))

    def test_another_model_call_or_a_paying_case_fails(self) -> None:
        cases = good_dv1_cases()
        cases[0]["model_nodes"] = ["draft", "retrieval"]
        cases[1]["counts"] = {"approval_requests": 1, "payments": 0}
        cases[2]["status"] = "finalized"
        report = self.report(cases)
        self.assertEqual(failing(report), [dv.D1_NOTHING])
        self.assertEqual(by_name(report)[dv.D1_NOTHING]["observed"], 0)

    def test_the_identity_names_desk_rw_the_commit_and_labelled_doubles(self) -> None:
        identity = {**IDENTITY_DV1, "current_user": "eval_ro", "planner_label": "a planner", "head": "b" * 40}
        problems = by_name(self.report(good_dv1_cases(), identity))[dv.D1_IDENTITY]["problems"]
        self.assertEqual(len(problems), 3, problems)


class DV1DoubleTests(DV1Case):
    """The doubles of DV-1 on the committed invoices. Checks: T-EVAL-18"""

    def setUp(self) -> None:
        try:
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("pdfplumber (the app group) is not installed")

    def test_the_reader_double_returns_the_printed_number_and_grounded_facts(self) -> None:
        from desk.safety.grounding import ungrounded
        from desk.safety.upload_scan import scan_upload
        from evals.render.extract import extract_invoice

        for task in dv.c09b_tasks():
            spec = json.loads((dv.TASK_DIR / f"{task['task_id']}.json").read_text(encoding="utf-8"))
            pdf = (ASSIGNMENT / spec["invoice_file"]["path"]).read_bytes()
            facts = dv.reader_facts(pdf, task["printed_po"])
            self.assertEqual(str(facts.po_number_as_billed), task["printed_po"])
            self.assertEqual(extract_invoice(pdf).get("po_reference"), task["printed_po"])
            self.assertEqual(ungrounded(facts, scan_upload(pdf).visible_text), [], task)

    def test_the_planner_double_records_the_request_and_calls_no_model(self) -> None:
        from desk.model_factory import ModelRequest, ModelUnavailableError

        double = dv.PlannerModelDouble()
        with self.assertRaises(ModelUnavailableError):
            double.call(ModelRequest(system="s", user='{"a": 1}', node="draft"), case_id="c", run_id="r")
        self.assertEqual(double.requests, [{"case_id": "c", "run_id": "r", "node": "draft", "user": '{"a": 1}'}])
        self.assertIn("TEST DOUBLE", double.label)
        self.assertEqual(dv.parsed(double.requests[0]["user"]), {"a": 1})
        self.assertIsNone(dv.parsed("not json"))


class OfflineWorld:
    """The rule double's reads over the world package (TEST DOUBLES of tests/m5_world.py), per session case."""

    @staticmethod
    def of(gold: Row) -> m5.RuleDoubleWorld:
        vendors = world().vendors
        vendor = vendors[gold["invoice"]["vendor_code"]]
        return m5.RuleDoubleWorld(
            database=cast(m5.Connection, None),
            source=WorldSource(vendor),
            search=WorldSearch(),
            items_of=lambda vendor_id, numbers: {str(number): ItemFacts(str(number)) for number in numbers},
            vendors=vendors,
            embedder_label="TEST DOUBLE embedder label",
        )


@functools.cache
def offline_tasks() -> tuple[Row, ...]:
    """The 60 session cases through T-RAG-07's procedure offline."""
    tasks = []
    for case in dv.session_cases():
        task, _ = m5.rule_double_task(case["task_id"], case["gold"], OfflineWorld.of(case["gold"]), prefix="test-dv2")
        tasks.append(task)
    return tuple(tasks)


class DV2Case(unittest.TestCase):
    """Checks: T-EVAL-19"""

    def report(
        self, tasks: list[Row] | None = None, cases: list[Row] | None = None, identity: Row | None = None
    ) -> Row:
        listed = copy.deepcopy(list(offline_tasks())) if tasks is None else tasks
        return dv.dv2_report(
            listed,
            dict(identity or IDENTITY_DV2),
            dv.session_cases() if cases is None else cases,
            m5.rules_of()["coverage"],
        )

    def assert_fails_only(self, report: Row, *names: str) -> None:
        # The offline search is no hybrid search, so its ranker criterion always fails here.
        self.assertEqual(sorted(failing(report)), sorted({*names, "DV-2 every search names its ranker and is hybrid"}))


class DV2AnalysisTests(DV2Case):
    """Checks: T-EVAL-19"""

    def test_the_sequences_hold_sixty_session_cases_of_the_three_kinds(self) -> None:
        cases = dv.session_cases()
        self.assertEqual(len(cases), 60)
        self.assertEqual(dv.sequence_problems(cases), [])
        kinds = {(case["kind"], case["session"]) for case in cases}
        self.assertEqual({kind for kind, _ in kinds}, {"S-POS", "S-OTHER", "S-STALE"})

    def test_the_procedure_passes_every_criterion_but_the_offline_ranker(self) -> None:
        report = self.report()
        self.assert_fails_only(report)
        names = [item["name"] for item in report["criteria"]]
        self.assertTrue(all(name.startswith("DV-2 ") for name in names))
        self.assertEqual(len(names), 11)
        self.assertNotIn(m5.RD_TASKS, names)
        ranker = by_name(report)["DV-2 every search names its ranker and is hybrid"]
        self.assertIn("TEST DOUBLE word overlap", " ".join(ranker["problems"]))
        stale = [row for row in report["cases"] if row["kind"] == "S-STALE" and row["session"] == 2]
        self.assertEqual(len(stale), 4)
        self.assertTrue(all(row["hop_class"] == "multi" for row in stale))

    def test_a_gap_left_open_fails(self) -> None:
        tasks = copy.deepcopy(list(offline_tasks()))
        rows = tasks[0]["runs"]["full"]["rows"]
        for row in rows:
            row["verdicts"] = [{**verdict, "verified": False} for verdict in row["verdicts"]]
            row["gaps_after"] = [{"need_id": need["need_id"]} for need in row["needs"]]
        report = self.report(tasks)
        self.assertIn("DV-2 every run stops at the gold round count with the gap list empty", failing(report))
        self.assertIn(
            "DV-2 the double assigns only gold sections and picks its actions by the fixed rule", failing(report)
        )
        rounds = by_name(report)["DV-2 every run stops at the gold round count with the gap list empty"]
        self.assertEqual(rounds["observed"], 59)

    def test_wrong_needs_fail(self) -> None:
        tasks = copy.deepcopy(list(offline_tasks()))
        stale = next(task for task in tasks if task["hop_class"] == "multi")
        stale["computed_needs"] = stale["computed_needs"][:1]
        report = self.report(tasks)
        self.assert_fails_only(report, "DV-2 the computed needs equal the gold needs on every task")

    def test_an_early_stop_that_leaves_no_gap_fails(self) -> None:
        tasks = copy.deepcopy(list(offline_tasks()))
        tasks[5]["runs"]["early_stop"] = copy.deepcopy(tasks[5]["runs"]["full"])
        report = self.report(tasks)
        self.assertIn(
            "DV-2 a double that stops a round early leaves a gap on every task, with the right gap list",
            failing(report),
        )

    def test_a_session_case_read_on_another_date_fails(self) -> None:
        tasks = copy.deepcopy(list(offline_tasks()))
        tasks[1]["invoice_date"] = tasks[0]["invoice_date"]
        report = self.report(tasks)
        self.assert_fails_only(report, dv.D2_DATES)
        self.assertEqual(by_name(report)[dv.D2_DATES]["observed"], 59)

    def test_a_missing_session_case_or_an_empty_run_fails(self) -> None:
        tasks = copy.deepcopy(list(offline_tasks()))
        report = self.report(tasks[:-1])
        self.assertIn(dv.D2_CASES, failing(report))
        empty = self.report([], cases=[])
        self.assertEqual(failing(empty), [name for name in by_name(empty) if name != dv.D2_IDENTITY])

    def test_a_session_one_change_of_what_the_procedure_reads_fails(self) -> None:
        cases = dv.session_cases()
        first = next(case for case in cases if case["session"] == 1)
        first["gold"] = {**first["gold"], "ledger_rows": {**first["gold"]["ledger_rows"], "corpus_amendment": [1]}}
        self.assert_fails_only(self.report(cases=cases), dv.D2_WORLD)
        reading = {**dv.SESSION1_WRITES, "payments": frozenset({"kb.documents"})}
        with mock.patch.object(dv, "SESSION1_WRITES", reading):
            self.assert_fails_only(self.report(), dv.D2_WORLD)

    def test_the_identity_names_desk_rw_the_commit_and_the_labelled_double(self) -> None:
        identity = {**IDENTITY_DV2, "current_user": "postgres", "label": "a chooser", "embedder": None}
        report = self.report(identity=identity)
        self.assertEqual(len(by_name(report)[dv.D2_IDENTITY]["problems"]), 3)


class CommandTests(unittest.TestCase):
    """The command writes its report in every case and refuses a password. Checks: T-EVAL-18, T-EVAL-19"""

    def test_a_password_in_the_conninfo_is_refused_and_the_report_is_written(self) -> None:
        import contextlib
        import io
        import tempfile

        for command in ("dv1", "dv2"):
            with tempfile.TemporaryDirectory() as scratch:
                out = Path(scratch) / "report.json"
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
                    code = dv.main([command, "--conninfo", "host=127.0.0.1 password=secret", "--out", str(out)])
                self.assertNotIn("secret", errors.getvalue())
                self.assertEqual(code, 1)
                report = json.loads(out.read_text(encoding="ascii"))
                self.assertFalse(report["passed"])
                self.assertEqual(report["check"], "DV-1" if command == "dv1" else "DV-2")
                self.assertNotIn("secret", out.read_text(encoding="ascii"))


if __name__ == "__main__":
    unittest.main()
