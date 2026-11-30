"""The vendor facts of M7 in the thin agent's payable rules, on the seven development tasks that need them.

The offline part of the A2A ablation (T-A2A-14; ADR 0040, item 5): on a fresh dev-world database, the rules
of desk.agent.assess run on each task's invoice with no vendor facts and with the facts its gold names as the
vendor's records (the order of the shipment, the pack factor of the billed unit). A pack factor that only the
vendor's records hold turns a hold into gold's decision and payable; the evidence of the check is the
evaluation run its method names, never this test. Also: the labelled dispute double inserts the dispute step
after the mismatch only the vendor can settle (desk.vendors.testing).

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import app_path

ASSIGNMENT = Path(app_path.SRC).parent
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the vendor facts tests need PostgreSQL")

from desk.agent.assess import VendorRecordFacts  # noqa: E402
from desk.agent.services import AgentContext  # noqa: E402
from desk.agent.source import PostgresAgentSource  # noqa: E402
from desk.state import (  # noqa: E402
    CaseState,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    LoadReceipts,
    MismatchRecord,
    MismatchSource,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
)
from desk.vendors.agent_ledger import vendor_record_facts  # noqa: E402
from desk.vendors.testing import DisputeRevisionDouble  # noqa: E402
from servicekit.config import DatabaseSettings  # noqa: E402
from servicekit.pg import Database  # noqa: E402
from servicekit.redaction import Redactor  # noqa: E402
from servicekit.settings import Secret  # noqa: E402
from servicekit.trace import TraceWriter  # noqa: E402
from servicekit.trace_schema import ServiceName  # noqa: E402

VENDOR_RECORD_TASKS = ("dev-027", "dev-039", "dev-043", "dev-062", "dev-069", "dev-084", "dev-115")


def _apply(*arguments: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(result.stdout)
    return loaded


def _facts(invoice: dict[str, Any]) -> InvoiceFacts:
    lines = tuple(
        InvoiceLine(
            line_number=line["line_no"],
            line_kind=LineKind(line["kind"]),
            item_number=LedgerCode(line["item_number"]) if line["item_number"] else None,
            vendor_part_number=LedgerCode(line["vendor_part_number"]) if line.get("vendor_part_number") else None,
            quantity=Decimal(line["quantity"]),
            unit=LedgerCode(line["uom"]),
            unit_price_cents=line["unit_price_cents"],
            line_total_cents=line["amount_cents"],
            delivery_note_numbers=tuple(LedgerCode(number) for number in line["delivery_note_numbers"]),
        )
        for line in invoice["lines"]
    )
    return InvoiceFacts(
        vendor_code=LedgerCode(invoice["vendor_code"]),
        vendor_invoice_number=LedgerCode(invoice["invoice_number"]),
        invoice_date=datetime.date.fromisoformat(invoice["invoice_date"]),
        due_date=datetime.date.fromisoformat(invoice["due_date"]),
        po_number_as_billed=LedgerCode(invoice["po_reference"]) if invoice["po_reference"] else None,
        currency="USD",
        lines=lines,
        subtotal_cents=invoice["subtotal_cents"],
        discount_cents=invoice["discount_cents"],
        total_cents=invoice["total_cents"],
    )


class VendorFactsInTheRulesTests(unittest.TestCase):
    """Checks: T-A2A-14"""

    url: str
    database_name: str

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database_name = cls.url.rsplit("/", 1)[1]

    @classmethod
    def tearDownClass(cls) -> None:
        _apply("drop", cls.database_name)

    def database(self) -> Database:
        host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
        return Database(
            DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, int(port or 5432), self.database_name)
        )

    def assess(self, task_id: str, facts: VendorRecordFacts) -> tuple[str, str | None, int]:
        gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        database = self.database()
        with database.connect() as conn:
            found = conn.execute(
                "SELECT vendor_id FROM erp.vendors WHERE vendor_code = %s", (gold["invoice"]["vendor_code"],)
            ).fetchone()
        upload = task["upload"]
        state = cast(
            CaseState,
            {
                "case_id": None,
                "vendor_id": found["vendor_id"],
                "facts": _facts(gold["invoice"]),
                "case_date": datetime.date.fromisoformat(upload["case_date"]),
                "scheduled_payment_run_date": datetime.date.fromisoformat(upload["scheduled_payment_run_date"]),
            },
        )
        trace = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="vendor-facts-test")
        context = AgentContext(PostgresAgentSource(database), None, trace, vendor_facts=lambda case_id: facts)
        assessment = context.rules(state).assess()
        return assessment.decision.value, assessment.code.value if assessment.code else None, assessment.payable_cents

    def test_a_vendor_pack_factor_turns_each_c10_hold_into_golds_decision(self) -> None:
        """Targets: desk.agent.assess:ContractRules.factor"""
        for task_id in VENDOR_RECORD_TASKS:
            gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
            rows = [
                {
                    "topic": "unit_conversion",
                    "facts": {
                        "conversions": [
                            {"item_number": e["item_number"], "uom": e["uom"], "units_per_pack": e["expected_answer"]}
                        ]
                    },
                }
                if e.get("kind") == "units_per_pack"
                else {"topic": "shipment_quantity", "facts": {"shipments": [{"buyer_po_number": e["buyer_po_number"]}]}}
                for e in gold["vendor_evidence"]
            ]
            expected = (gold["decision"], gold["exceptions"][0], gold["payable_cents"])
            with self.subTest(task=task_id):
                self.assertEqual(self.assess(task_id, vendor_record_facts(rows)), expected)
                without = self.assess(task_id, VendorRecordFacts())
                if gold["class"] == "C10":
                    self.assertEqual(without[0], "hold", "without the vendor's factor the line stays unresolved")


class DisputeDoubleTests(unittest.TestCase):
    """Checks: T-A2A-14"""

    def test_the_labelled_double_inserts_a_dispute_after_a_vendor_only_mismatch_once(self) -> None:
        """Targets: desk.vendors.testing:DisputeRevisionDouble.revise"""

        class Inner:
            def draft(self, state: CaseState) -> PlanVersion:
                raise AssertionError("not used")

            def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
                return state["plans"][-1].model_copy(update={"version": state["plans"][-1].version + 1})

        step = PlanStep(
            index=0,
            action=LoadReceipts(po_number=LedgerCode("PO-1")),
            expects=(Postcondition(predicate=Predicate.RECEIPTS_COVER_INVOICED_QUANTITY),),
        )
        plan = PlanVersion(version=1, steps=(step,))
        mismatch = MismatchRecord(
            mismatch_id=uuid.uuid4(),
            plan_version=1,
            step_index=0,
            predicate=Predicate.RECEIPTS_COVER_INVOICED_QUANTITY,
            expected=True,
            observed=False,
            source=MismatchSource.LEDGER_STATE,
        )
        double = DisputeRevisionDouble(Inner())
        state = cast(CaseState, {"plans": [plan], "vendor_id": uuid.uuid4()})
        revised = double.revise(state, mismatch)
        self.assertEqual([s.action.kind for s in revised.steps], ["open_vendor_dispute", "load_receipts"])
        self.assertEqual(revised.frozen_through, 0)
        self.assertEqual(revised.steps[0].action.topic, "unit_conversion")  # type: ignore[union-attr]
        again = double.revise(cast(CaseState, {"plans": [plan, revised], "vendor_id": uuid.uuid4()}), mismatch)
        self.assertEqual(again.version, revised.version + 1)
        self.assertEqual([s.action.kind for s in again.steps], ["open_vendor_dispute", "load_receipts"])

    def test_the_planner_revises_a_plan_that_holds_a_failed_dispute(self) -> None:
        """A revision after a failed dispute goes on past it; without the step in the catalogue it raised."""
        from desk.agent.planner import ThinPlanner
        from desk.state import DisputeTopic, OpenVendorDispute

        steps = (
            PlanStep(
                index=0,
                action=OpenVendorDispute(topic=DisputeTopic.CREDIT_MEMO),
                expects=(Postcondition(predicate=Predicate.VENDOR_REPLY_RECEIVED),),
            ),
            PlanStep(
                index=1,
                action=LoadReceipts(po_number=LedgerCode("PO-1")),
                expects=(Postcondition(predicate=Predicate.RECEIPTS_COVER_INVOICED_QUANTITY),),
            ),
        )
        mismatch = MismatchRecord(
            mismatch_id=uuid.uuid4(),
            plan_version=1,
            step_index=0,
            predicate=Predicate.VENDOR_REPLY_RECEIVED,
            expected=True,
            observed=False,
            source=MismatchSource.LEDGER_STATE,
        )
        state = cast(CaseState, {"plans": [PlanVersion(version=1, steps=steps)], "next_step": 0})
        revised = ThinPlanner.revise(state, mismatch, None)
        self.assertEqual((revised.version, revised.frozen_through), (2, 1))
        self.assertEqual(revised.steps[0].expects[0].predicate, Predicate.VENDOR_REPLY_RECEIVED)
