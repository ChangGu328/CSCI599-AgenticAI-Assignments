"""The vendor facts of M7 in the thin agent's payable rules, on the seven development tasks that need them.

The offline part of the A2A ablation (T-A2A-14; ADR 0040, item 5): on a fresh dev-world database, the rules
of desk.agent.assess run on each task's invoice with no vendor facts and with the facts its gold names as the
vendor's records (the order of the shipment, the pack factor of the billed unit). A pack factor that only the
vendor's records hold turns a hold into gold's decision and payable; the evidence of the check is the
evaluation run its method names, never this test. Also: the labelled topic double changes only the topic
of a dispute (the test-only wiring tests/wiring/vendors.py), and the order search takes the one covering
order the vendor named.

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
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

import app_path

ASSIGNMENT = Path(app_path.SRC).parent
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the vendor facts tests need PostgreSQL")

from wiring.vendors import CreditMemoTopicDouble  # noqa: E402

from desk.agent.assess import ContractRules, LineAssessment, VendorRecordFacts  # noqa: E402
from desk.agent.services import AgentContext  # noqa: E402
from desk.agent.source import PostgresAgentSource  # noqa: E402
from desk.planning.planner import RevisionOutcome  # noqa: E402
from desk.planning.revision import Alternative, AlternativeKind  # noqa: E402
from desk.state import (  # noqa: E402
    CaseState,
    DisputeTopic,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    LoadPurchaseOrder,
    LoadReceipts,
    MismatchRecord,
    MismatchSource,
    OpenVendorDispute,
    PlanStep,
    PlanVersion,
    Postcondition,
    Predicate,
)
from desk.vendors.agent_ledger import AgentDisputeLedger, vendor_record_facts  # noqa: E402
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
    """Checks: T-A2A-07"""

    def test_the_topic_double_changes_only_the_topic_of_the_dispute_a_revision_added(self) -> None:
        """Targets: wiring.vendors:CreditMemoTopicDouble.revision"""

        def dispute(index: int) -> PlanStep:
            return PlanStep(
                index=index,
                action=OpenVendorDispute(topic=DisputeTopic.UNIT_CONVERSION),
                expects=(Postcondition(predicate=Predicate.VENDOR_REPLY_RECEIVED),),
            )

        receipts = PlanStep(
            index=2,
            action=LoadReceipts(po_number=LedgerCode("PO-1")),
            expects=(Postcondition(predicate=Predicate.RECEIPTS_COVER_INVOICED_QUANTITY),),
        )
        plan = PlanVersion(version=2, steps=(dispute(0), dispute(1), receipts), parent_version=1, frozen_through=1)

        class Inner:
            label = "inner"

            def __init__(self, outcome: RevisionOutcome) -> None:
                self.outcome = outcome
                self.asked: list[DisputeTopic] = []
                self._context = SimpleNamespace(work=lambda state: SimpleNamespace(asked=self.asked))

            def revision(self, state: CaseState, mismatch: MismatchRecord) -> RevisionOutcome:
                return self.outcome

            def park_reason(self, state: CaseState) -> str:
                return "asked of the wrapped planner"

        choice = Alternative("vendor_dispute_unit_conversion", AlternativeKind.VENDOR_DISPUTE)
        state = cast(CaseState, {"plans": [plan]})
        mismatch = MismatchRecord(
            mismatch_id=uuid.uuid4(),
            plan_version=1,
            step_index=0,
            predicate=Predicate.RECEIPTS_COVER_INVOICED_QUANTITY,
            expected=True,
            observed=False,
            source=MismatchSource.LEDGER_STATE,
        )
        inner = Inner(RevisionOutcome(plan, choice, (choice,), "reviser", None))
        double = CreditMemoTopicDouble(inner)
        revised = double.revision(state, mismatch).plan
        self.assertEqual(
            [getattr(s.action, "topic", None) for s in revised.steps], ["unit_conversion", "credit_memo", None]
        )
        self.assertEqual(revised.model_copy(update={"steps": plan.steps}), plan)
        self.assertEqual(inner.asked, [DisputeTopic.UNIT_CONVERSION], "the replaced topic is not offered again")
        self.assertEqual(double.park_reason(state), "asked of the wrapped planner")
        parked = CreditMemoTopicDouble(Inner(RevisionOutcome(None, choice, (choice,), "reviser", None)))
        self.assertIsNone(parked.revision(state, mismatch).plan)

    def test_the_planner_revises_a_plan_that_holds_a_failed_dispute(self) -> None:
        """A revision after a failed dispute goes on past it; without the step in the catalogue it raised."""
        from desk.agent.planner import ThinPlanner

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


class DisputeCandidateTests(unittest.TestCase):
    """The orders a dispute is about, read again in a process that ran none of the plan's steps.

    Checks: T-A2A-07"""

    def ledger(self, *, cited: Any = None, established: Any = None, steps: tuple[PlanStep, ...] = ()) -> Any:
        orders = {number: SimpleNamespace(po_number=number, lines=()) for number in ("PO-1", "PO-2")}
        rules = SimpleNamespace(cited_order=lambda: orders.get(cited), matches=lambda order: True)
        context = SimpleNamespace(
            work=lambda state: SimpleNamespace(
                terms=None, order=orders.get(established), order_step_ran=established is not None
            ),
            rules=lambda state, terms=None: SimpleNamespace(rules=rules),
            covering_orders=lambda state: list(orders.values()),
            order_of=lambda state, number: orders.get(number),
        )
        state = cast(CaseState, {"plans": [PlanVersion(version=1, steps=steps)] if steps else [], "next_step": 1})
        return AgentDisputeLedger(cast(Any, context), None), state

    def test_a_shipment_dispute_is_about_every_covering_order_also_when_they_agree(self) -> None:
        """Targets: desk.vendors.agent_ledger:AgentDisputeLedger.candidate_orders"""
        ledger, state = self.ledger()
        self.assertEqual(ledger.candidate_orders(state, DisputeTopic.SHIPMENT_QUANTITY), ["PO-1", "PO-2"])
        ledger, state = self.ledger(cited="PO-2", established="PO-1")
        self.assertEqual(ledger.candidate_orders(state, DisputeTopic.SHIPMENT_QUANTITY), ["PO-2"])

    def test_a_unit_dispute_is_about_the_order_the_plan_established(self) -> None:
        """Targets: desk.vendors.agent_ledger:AgentDisputeLedger.candidate_orders"""
        load = PlanStep(
            index=0,
            action=LoadPurchaseOrder(po_number=LedgerCode("PO-2")),
            expects=(Postcondition(predicate=Predicate.PURCHASE_ORDER_FOUND),),
        )
        for ledger, state in (self.ledger(established="PO-2"), self.ledger(steps=(load,))):
            self.assertEqual(ledger.candidate_orders(state, DisputeTopic.UNIT_CONVERSION), ["PO-2"])
        ledger, state = self.ledger()
        self.assertEqual(ledger.candidate_orders(state, DisputeTopic.UNIT_CONVERSION), ["PO-1", "PO-2"])


class DisputeLineTests(unittest.TestCase):
    """Checks: T-A2A-01, T-MEM-10"""

    def asked(self, *lines: Any) -> list[tuple[str, str]]:
        contract = SimpleNamespace(compare=lambda order: lines, rules=None)
        context = SimpleNamespace(
            work=lambda state: SimpleNamespace(terms=None), rules=lambda state, terms=None: contract
        )
        ledger = AgentDisputeLedger(cast(Any, context), None)
        invoice = SimpleNamespace(lines=[SimpleNamespace(line_number=n, unit="BX") for n in (1, 2, 3)])
        with mock.patch.object(ledger, "_candidates", return_value=["order"]):
            return list(ledger.dispute_lines(cast(Any, {"facts": invoice}), DisputeTopic.UNIT_CONVERSION))

    def test_a_remembered_factor_is_asked_about_only_when_no_line_is_without_one(self) -> None:
        """Targets: desk.vendors.agent_ledger:AgentDisputeLedger.dispute_lines"""

        def line(number: int, source: str | None) -> LineAssessment:
            factor = None if source is None else Decimal(12)
            return LineAssessment(
                number, f"item-{number}", None, unit_differs=True, factor=factor, factor_source=source
            )

        self.assertEqual(self.asked(line(1, "memory:f"), line(2, None), line(3, "ledger")), [("item-2", "BX")])
        self.assertEqual(self.asked(line(1, "memory:f"), line(3, "contract")), [("item-1", "BX")])
        self.assertEqual(self.asked(line(1, "vendor_record"), line(3, "contract")), [])


class VendorFactorUnitTests(unittest.TestCase):
    """Checks: T-A2A-14"""

    def test_a_vendor_factor_converts_to_a_base_unit_and_to_no_other_pack_unit(self) -> None:
        """Targets: desk.agent.assess:ContractRules.factor"""
        rules = SimpleNamespace(
            inputs=SimpleNamespace(
                terms=SimpleNamespace(packs={}),
                vendor=VendorRecordFacts(pack_factors={("1000001", "CS"): 24}),
                groups={},
                remembered={},
            ),
            rules=SimpleNamespace(factor=lambda item, billed, ordered: None),
        )
        line = SimpleNamespace(unit="CS", item_number="1000001")
        for ordered, expected in (("EA", (Decimal(24), "vendor_record")), ("BX", (None, None))):
            order_line = SimpleNamespace(uom=ordered, item_id=uuid.uuid4())
            found = ContractRules.factor(cast(Any, rules), cast(Any, line), cast(Any, order_line))
            self.assertEqual(found, expected)


class VendorNamedOrderTests(unittest.TestCase):
    """Checks: T-A2A-01"""

    def test_only_one_of_several_covering_orders_that_the_vendor_named_is_taken(self) -> None:
        """Targets: desk.agent.services:AgentContext.named_by_vendor"""
        orders = [SimpleNamespace(po_number=number) for number in ("PO-1", "PO-2", "PO-3")]
        named: tuple[str, ...] = ()
        context = AgentContext(
            cast(Any, None), None, cast(Any, None), vendor_facts=lambda case: VendorRecordFacts(named_orders=named)
        )
        for names, offered, expected in (
            ((), orders, []),
            (("PO-2",), orders, [orders[1]]),
            (("PO-9",), orders, []),
            (("PO-1", "PO-2"), orders, []),
            (("PO-2",), orders[:1], []),
        ):
            named = names
            state = cast(CaseState, {"case_id": uuid.uuid4()})
            with self.subTest(names=names, offered=len(offered)):
                self.assertEqual(context.named_by_vendor(state, cast(Any, offered)), expected)
