"""DV-1 (deploy/m9_dv.py) run end to end on a fresh database that holds the development world: desk's intake segment
and case graph in this process, as desk_rw, with the check's two labelled TEST DOUBLES (the invoice reader and the
planner's model; no model is called). A correct reader double passes every criterion; a reader double that returns a
different PO number, and a ledger lookup that does not pass a closed or another vendor's PO to the planner, fail the
criteria that the requirement of spec 4.7 names. These tests are the offline part of DV-1 (ADR 0040, item 5); its
evidence is a report of `python3 -m deploy.m9_dv dv1` on the Compose database.

Checks: T-EVAL-18
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import m5_checks as m5  # noqa: E402
from deploy import m9_dv as dv  # noqa: E402

URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the DV-1 database tests need PostgreSQL")


def _apply(*arguments: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(done.stdout)
    return loaded


def failing(report: dict[str, Any]) -> list[str]:
    return [item["name"] for item in report["criteria"] if not item["passed"]]


class DV1DatabaseTest(unittest.TestCase):
    """Checks: T-EVAL-18"""

    database: str
    conninfo: str

    @classmethod
    def setUpClass(cls) -> None:
        try:
            import pdfplumber  # noqa: F401

            import evals.render.extract  # noqa: F401
        except ImportError:
            if os.environ.get("A4_REQUIRE_APP_PACKAGES") == "1":
                raise
            raise unittest.SkipTest("pdfplumber or the world packages are not installed") from None
        built = _apply("fresh", "--world", "evals/worlds/dev")
        url = str(built["url"])
        cls.database = url.rsplit("/", 1)[1]
        host_port = url.split("@", 1)[1].split("/", 1)[0]
        host, _, port = host_port.partition(":")
        cls.conninfo = f"host={host} port={port or '5432'} dbname={cls.database}"

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "database", None):
            _apply("drop", cls.database)

    def run_dv1(self, **keywords: Any) -> dict[str, Any]:
        # The roles log in by trust here; desk's Database object still wants a password value.
        commit = m5.revision(None)["head"] or "0" * 40
        with tempfile.TemporaryDirectory() as scratch, mock.patch.dict(os.environ, {"PGPASSWORD": "trust-placeholder"}):
            return dv.run_dv1(self.conninfo, commit, Path(scratch) / "requests.json", **keywords)

    def test_the_reader_double_of_the_printed_number_passes_every_criterion(self) -> None:
        report = self.run_dv1()
        self.assertEqual(failing(report), [], json.dumps(report["criteria"], indent=1)[:3000])
        self.assertEqual(sorted(case["kind"] for case in report["cases"]), sorted(dv.KINDS))
        for case in report["cases"]:
            cited = case["planner_requests"][0]["input"]["printed_purchase_order"]
            self.assertEqual(cited["code"], case["printed_po"])
            self.assertEqual(cited["ledger_id"], case["ledger"][0]["po_id"])

    def test_a_reader_double_that_returns_a_different_po_number_fails(self) -> None:
        compared = {
            task["task_id"]: json.loads((dv.META_DIR / f"{task['task_id']}.json").read_text(encoding="utf-8"))[
                "parameters"
            ]["compared_po"]
            for task in dv.c09b_tasks()
        }
        printed_to_compared = {task["printed_po"]: compared[task["task_id"]] for task in dv.c09b_tasks()}

        def other_number(pdf: bytes, printed_po: str) -> Any:
            # Another existing PO of the vendor: the one gold compares. The read stays grounded (only numbers are).
            return dv.reader_facts(pdf, printed_to_compared[printed_po])

        report = self.run_dv1(facts_of=other_number)
        self.assertEqual(failing(report), [dv.D1_DOUBLE, dv.D1_PLANNER])
        self.assertFalse(report["passed"])

    def test_a_ledger_lookup_that_drops_the_cited_po_fails_the_planner_criterion(self) -> None:
        from desk.agent.services import AgentContext

        # The validation spec 4.7 forbids: only the vendor's open orders count, so a closed PO or another vendor's PO
        # does not reach the planner as the cited PO.
        original = AgentContext.printed_order_ref

        def open_own_only(context: AgentContext, state: Any) -> Any:
            order = context.printed_order(state)
            return original(context, state) if order is not None and order.status == "open" else None

        with mock.patch.object(AgentContext, "printed_order_ref", open_own_only):
            report = self.run_dv1()
        self.assertEqual(failing(report), [dv.D1_PLANNER])
        planner = next(item for item in report["criteria"] if item["name"] == dv.D1_PLANNER)
        failed = {problem.split(":")[0] for problem in planner["problems"]}
        kinds = {case["task_id"]: case["kind"] for case in report["cases"]}
        self.assertEqual(sorted(kinds[task] for task in failed), ["closed", "other_vendor"])


if __name__ == "__main__":
    unittest.main()
