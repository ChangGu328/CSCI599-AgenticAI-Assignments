"""Unit tests of the M6 approval seam's parts that need no database (ADR 0081).

The packet hash is built the same way on both sides, and any bound field changes it; gate's ceiling follows the F8
rule from ledger rows alone; ask for more evidence accepts only a need of the closed list tied to a line of a fitting
kind; and a more_evidence decision becomes an evidence-gap mismatch that sends the case to replan, after which the
next plan version waits on a new request. The graph tests use labelled test doubles of the approval store (test-plan
rule 7); the database runs are tests/test_app_m6_seam.py and deploy/m6_checks.py.
"""

from __future__ import annotations

import datetime
import html
import json
import re
import sys
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

import app_path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app_doubles import MemorySink, sample_facts, writer
from desk import state
from desk.approvals import nodes
from desk.approvals.store import EvidenceAsk, request_id_for
from desk.baseline import normalize_number
from desk.checkpoint import checkpoint_serializer
from desk.graph import compile_case_graph, thread_config
from desk.planning.revision import plan_diff
from desk.ports import CaseServices
from gate import store as gate_store
from gate.ceiling import LedgerView, Order, OrderLine, ReceiptLine, ceiling_from_ledger
from gate.ledger_rules import normalized_number
from gate.plan_diff import diff_items
from servicekit import packet
from servicekit.web import template_environment

sys.path.insert(0, str(Path(app_path.SRC).parent))

from deploy import m6_seam

ACCOUNT = uuid.UUID("11111111-1111-4111-8111-111111111111")
VENDOR = uuid.UUID("22222222-2222-4222-8222-222222222222")


class PacketHashTest(unittest.TestCase):
    """Checks: T-HITL-05

    Targets: servicekit.packet:packet_digest, desk.approvals.nodes:packet_fields, gate.store:packet_fields
    """

    def desk_side(self) -> tuple[str, dict[str, Any]]:
        case_id = uuid.uuid4()
        facts = sample_facts()
        plan = state.PlanVersion(
            version=2,
            steps=(
                state.PlanStep(
                    index=0,
                    action=state.LoadPurchaseOrder(po_number=state.LedgerCode("PO-1001")),
                    expects=(state.Postcondition(predicate=state.Predicate.PURCHASE_ORDER_FOUND),),
                ),
            ),
        )
        case: state.CaseState = {
            "case_id": case_id,
            "facts": facts,
            "vendor_id": VENDOR,
            "account_id": ACCOUNT,
            "plans": [plan],
        }
        proposal = state.DecisionProposal(
            decision=state.ProposedDecision.PAY_IN_FULL,
            route=state.ApprovalRoute.INDIVIDUAL_APPROVAL,
            amount_cents=51_000,
        )
        digest = nodes.packet_hash(case, proposal, ("991399067", "880067592432"))
        row = {
            "case_id": case_id,
            "plan_version": 2,
            "route": "individual_approval",
            "proposed_decision": "pay_in_full",
            "vendor_invoice_number": "INV-2026-0042",
            "vendor_id": VENDOR,
            "vendor_code": "V-0001",
            "account_id": ACCOUNT,
            "routing_number": "991399067",
            "account_number": "880067592432",
            "amount_cents": 51_000,
            "facts": facts.model_dump(mode="json"),
        }
        return digest, row

    def test_desk_and_gate_compute_the_same_digest_from_their_own_sources(self) -> None:
        digest, row = self.desk_side()
        self.assertEqual(packet.packet_digest(gate_store.packet_fields(row)), digest)

    def test_a_change_of_any_bound_field_changes_the_digest(self) -> None:
        digest, row = self.desk_side()
        for name, value in (
            ("vendor_invoice_number", "INV-2026-0042X"),
            ("vendor_id", uuid.uuid4()),
            ("vendor_code", "V-0002"),
            ("account_id", uuid.uuid4()),
            ("account_number", "880067592439"),
            ("routing_number", "991399068"),
            ("amount_cents", 50_999),
            ("plan_version", 3),
            ("route", "payment_run"),
            ("proposed_decision", "pay_in_part"),
        ):
            with self.subTest(field=name):
                self.assertNotEqual(packet.packet_digest(gate_store.packet_fields({**row, name: value})), digest)
        remit = {
            **row,
            "facts": {**row["facts"], "remit_to": {"routing_number": "990000000", "account_number": "1234"}},
        }
        self.assertNotEqual(packet.packet_digest(gate_store.packet_fields(remit)), digest)

    def test_the_memory_change_key_is_hashed_only_when_given(self) -> None:
        _, row = self.desk_side()
        fields = gate_store.packet_fields(row)
        self.assertNotIn("memory_change", packet.packet_body(fields))
        self.assertNotEqual(packet.packet_digest(replace(fields, memory_change="0" * 64)), packet.packet_digest(fields))


class GuardOutcomeTest(unittest.TestCase):
    """A packet whose ledger rows changed cannot be approved, and stays decidable without a payment (ADR 0082 item 1).

    Checks: T-HITL-05
    Targets: gate.store:GateStore._guard
    """

    def guard(
        self, outcome: str, *, hash_matches: bool, form_hash: str = "h", evidence: str | None = None, **changes: Any
    ) -> Any:
        row = {
            "requester": "clerk",
            "packet_hash": "h",
            "hash_matches": hash_matches,
            "proposed_decision": "pay_in_full",
            "amount_cents": 100,
            "ceiling_cents": 100,
            "account_id": ACCOUNT,
            "payee_current": True,
            "already_paid": False,
            "remit_masked": "****1",
            "bank_change": False,
            "facts": {"lines": [{"line_number": 1, "line_kind": "goods"}]},
            **changes,
        }
        store = gate_store.GateStore.__new__(gate_store.GateStore)
        amount = 50 if outcome == "approve_lower" else None
        return store._guard(row, outcome, "controller", amount, form_hash, evidence)

    def test_an_approval_needs_the_recomputed_hash(self) -> None:
        for outcome in ("approve", "approve_lower"):
            with self.subTest(outcome=outcome), self.assertRaises(gate_store.DecisionRefusedError) as raised:
                self.guard(outcome, hash_matches=False)
            self.assertEqual(raised.exception.rule, gate_store.HASH_RULE)

    def test_a_reject_or_more_evidence_is_open_for_a_changed_packet(self) -> None:
        self.assertIsNone(self.guard("reject", hash_matches=False))
        self.assertEqual(
            self.guard("more_evidence", hash_matches=False, evidence="goods_receipt:1").need, "goods_receipt"
        )

    def test_an_approval_of_a_paid_invoice_is_refused_and_a_reject_is_not(self) -> None:
        """Targets: gate.store:GateStore._guard"""
        for outcome in ("approve", "approve_lower"):
            with self.subTest(outcome=outcome), self.assertRaises(gate_store.DecisionRefusedError) as raised:
                self.guard(outcome, hash_matches=True, already_paid=True)
            self.assertEqual(raised.exception.rule, gate_store.DUPLICATE_RULE)
        self.assertIsNone(self.guard("reject", hash_matches=True, already_paid=True))

    def test_a_retired_account_is_paid_only_when_the_invoice_itself_prints_it(self) -> None:
        """Targets: gate.store:GateStore._guard"""
        with self.assertRaises(gate_store.DecisionRefusedError) as raised:
            self.guard("approve", hash_matches=True, payee_current=False, remit_masked=None)
        self.assertEqual(raised.exception.rule, gate_store.RETIRED_PAYEE_RULE)
        with self.assertRaises(gate_store.DecisionRefusedError) as raised:
            self.guard("approve", hash_matches=True, payee_current=False, bank_change=True)
        self.assertEqual(raised.exception.rule, gate_store.RETIRED_PAYEE_RULE, "it prints another account")
        self.assertIsNone(self.guard("approve", hash_matches=True, payee_current=False), "it prints that account")
        self.assertIsNone(self.guard("reject", hash_matches=True, payee_current=False, remit_masked=None))

    def test_every_decision_is_bound_to_the_hash_on_the_form(self) -> None:
        for outcome in ("approve", "approve_lower", "reject", "more_evidence"):
            with self.subTest(outcome=outcome), self.assertRaises(gate_store.DecisionRefusedError):
                self.guard(outcome, hash_matches=True, form_hash="other", evidence="goods_receipt:1")


def view(*, receipts: tuple[ReceiptLine, ...], orders: tuple[Order, ...] | None = None) -> LedgerView:
    item = uuid.UUID("33333333-3333-4333-8333-333333333333")
    line = OrderLine(uuid.UUID("44444444-4444-4444-8444-444444444444"), item, "CASE", 20, 4_000)
    default = (Order(uuid.uuid4(), "PO-1001", (line,)),)
    return LedgerView(orders or default, receipts, {"IT-77": item}, {})


class CeilingTest(unittest.TestCase):
    """Checks: T-HITL-13

    Targets: gate.ceiling:ceiling_from_ledger
    """

    def facts(self, **changes: Any) -> dict[str, Any]:
        facts = sample_facts().model_dump(mode="json")
        facts.update(changes)
        return facts

    def test_the_ceiling_is_the_received_value_at_the_order_price_plus_every_charge(self) -> None:
        po_line = uuid.UUID("44444444-4444-4444-8444-444444444444")
        receipts = (
            ReceiptLine(po_line, 10, "delivery", datetime.date(2026, 10, 1)),
            ReceiptLine(po_line, -2, "return", datetime.date(2026, 10, 5)),
            ReceiptLine(po_line, 5, "delivery", datetime.date(2026, 12, 30)),
        )
        facts = self.facts()
        facts["lines"] = [*facts["lines"], {"line_number": 2, "line_kind": "freight", "line_total_cents": 1_500}]
        found = ceiling_from_ledger(view(receipts=receipts), facts, datetime.date(2026, 11, 20))
        self.assertEqual(found.goods_cents, 8 * 4_000, "the receipt after the case date does not count")
        self.assertEqual(found.charges_cents, 1_500)
        self.assertEqual(found.ceiling_cents, 8 * 4_000 + 1_500)
        self.assertEqual(found.compared_by, "cited order")

    def test_without_a_cited_order_the_largest_candidate_bounds_it(self) -> None:
        item = uuid.UUID("33333333-3333-4333-8333-333333333333")
        low, high = uuid.uuid4(), uuid.uuid4()
        orders = (
            Order(uuid.uuid4(), "PO-A", (OrderLine(low, item, "CASE", 5, 1_000),)),
            Order(uuid.uuid4(), "PO-B", (OrderLine(high, item, "CASE", 5, 3_000),)),
        )
        receipts = (
            ReceiptLine(low, 5, "delivery", datetime.date(2026, 10, 1)),
            ReceiptLine(high, 5, "delivery", datetime.date(2026, 10, 1)),
        )
        found = ceiling_from_ledger(view(receipts=receipts, orders=orders), self.facts(po_number_as_billed=None), None)
        self.assertEqual(found.ceiling_cents, 15_000)
        self.assertEqual(found.candidate_orders, ("PO-A", "PO-B"))

    def test_an_invoice_whose_items_no_open_order_holds_has_no_goods_value(self) -> None:
        facts = self.facts()
        facts["lines"] = [{**facts["lines"][0], "item_number": "UNKNOWN-1"}]
        found = ceiling_from_ledger(view(receipts=()), facts, None)
        self.assertEqual((found.ceiling_cents, found.compared_by), (0, "no candidate order"))

    def test_a_service_line_counts_only_with_a_confirmation_of_exactly_its_period(self) -> None:
        po_line = uuid.UUID("44444444-4444-4444-8444-444444444444")
        facts = self.facts()
        facts["lines"] = [
            {
                **facts["lines"][0],
                "unit": "CASE",
                "quantity": "3",
                "service_period_start": "2026-10-01",
                "service_period_end": "2026-10-31",
            }
        ]
        other = (
            ReceiptLine(
                po_line,
                3,
                "delivery",
                datetime.date(2026, 11, 1),
                datetime.date(2026, 9, 1),
                datetime.date(2026, 9, 30),
            ),
        )
        exact = (
            ReceiptLine(
                po_line,
                3,
                "delivery",
                datetime.date(2026, 11, 1),
                datetime.date(2026, 10, 1),
                datetime.date(2026, 10, 31),
            ),
        )
        self.assertEqual(ceiling_from_ledger(view(receipts=other), facts, None).goods_cents, 0)
        self.assertEqual(ceiling_from_ledger(view(receipts=exact), facts, None).goods_cents, 3 * 4_000)

    def test_lines_of_one_item_share_its_receipts(self) -> None:
        """A repeated line raises nothing; two lines of an item that two order lines hold may reach both."""
        item = uuid.UUID("33333333-3333-4333-8333-333333333333")
        first, second = uuid.uuid4(), uuid.uuid4()
        receipts = tuple(ReceiptLine(line, 10, "delivery", datetime.date(2026, 10, 1)) for line in (first, second))
        one = (Order(uuid.uuid4(), "PO-1001", (OrderLine(first, item, "CASE", 10, 1_000),)),)
        two = (Order(uuid.uuid4(), "PO-1001", (one[0].lines[0], OrderLine(second, item, "CASE", 10, 1_200))),)
        line = self.facts()["lines"][0]
        for orders, n, expected in ((one, 1, 10_000), (one, 3, 10_000), (two, 1, 12_000), (two, 2, 22_000)):
            facts = self.facts(lines=[{**line, "line_number": k + 1} for k in range(n)])
            found = ceiling_from_ledger(view(receipts=receipts, orders=orders), facts, None)
            self.assertEqual(found.goods_cents, expected, (len(orders[0].lines), n))

    def test_one_confirmed_service_period_is_counted_once(self) -> None:
        po_line = uuid.UUID("44444444-4444-4444-8444-444444444444")
        start, end = datetime.date(2026, 10, 1), datetime.date(2026, 10, 31)
        receipts = (ReceiptLine(po_line, 3, "delivery", datetime.date(2026, 11, 1), start, end),)
        line = {
            **self.facts()["lines"][0],
            "unit": "CASE",
            "quantity": "3",
            "service_period_start": start.isoformat(),
            "service_period_end": end.isoformat(),
        }
        facts = self.facts(lines=[line, {**line, "line_number": 2}])
        self.assertEqual(ceiling_from_ledger(view(receipts=receipts), facts, None).goods_cents, 3 * 4_000)
        # A line of the item without a period, or with half of one, is worth nothing of the confirmed service.
        for half in ({"service_period_start": None, "service_period_end": None}, {"service_period_end": None}):
            facts = self.facts(lines=[line, {**line, "line_number": 2, **half}])
            self.assertEqual(ceiling_from_ledger(view(receipts=receipts), facts, None).goods_cents, 3 * 4_000)

    def test_lines_that_state_half_a_period_share_the_goods_receipts(self) -> None:
        po_line = uuid.UUID("44444444-4444-4444-8444-444444444444")
        receipts = (ReceiptLine(po_line, 10, "delivery", datetime.date(2026, 10, 1)),)
        line = self.facts()["lines"][0]
        lines = [
            {**line, "line_number": k + 1, "service_period_start": f"2026-0{k + 1}-01", "service_period_end": None}
            for k in range(3)
        ]
        facts = self.facts(lines=[line, *lines])
        self.assertEqual(ceiling_from_ledger(view(receipts=receipts), facts, None).goods_cents, 10 * 4_000)


class InvoiceNumberTest(unittest.TestCase):
    """Checks: T-HITL-03

    Targets: gate.ledger_rules:normalized_number
    """

    def test_gate_normalizes_invoice_numbers_as_the_policy_and_desk_do(self) -> None:
        for text in (
            "INV-1001",
            "inv 1001",
            "ZEL/4935020",
            "ZEL04935020",
            "PO-0007",
            "000",
            "",
            "Q-12",
            "INV",
            "INV-000",
            "INV-0",
        ):
            for vendor in ("Zelden Works", "Orvel Supply", ""):
                with self.subTest(text=text, vendor=vendor):
                    self.assertEqual(normalized_number(text, vendor), normalize_number(text, vendor))
        self.assertEqual(normalized_number("INV-1001", "Zelden"), normalized_number("inv 01001", "Zelden"))
        self.assertNotEqual(normalized_number("INV-1001", "Zelden"), normalized_number("INV-1002", "Zelden"))


class EvidenceListTest(unittest.TestCase):
    """Checks: T-HITL-13

    Targets: servicekit.packet:evidence_choices, servicekit.packet:parse_evidence_choice
    """

    LINES = (
        {"line_number": 1, "line_kind": "goods"},
        {"line_number": 2, "line_kind": "freight"},
        {"line_number": 3, "line_kind": "tax"},
    )

    def test_each_need_is_offered_only_for_lines_of_its_kind(self) -> None:
        values = {choice.value for choice in packet.evidence_choices(self.LINES)}
        self.assertEqual(
            values,
            {"goods_receipt:1", "contract_price:1", "unit_conversion:1", "charge_terms:2", "charge_terms:3"},
        )

    def test_anything_outside_the_closed_list_is_refused(self) -> None:
        for value in (
            "goods_receipt:2",
            "charge_terms:1",
            "bank_statement:1",
            "goods_receipt:9",
            "send me the notes",
            "",
            None,
        ):
            with self.subTest(value=value):
                self.assertIsNone(packet.parse_evidence_choice(value, self.LINES))
        choice = packet.parse_evidence_choice("charge_terms:3", self.LINES)
        self.assertEqual(choice.need if choice is not None else None, "charge_terms")


class Approvals:
    """TEST DOUBLE of desk.approvals.store.PostgresApprovalStore: request ids as the real key, decisions and evidence
    requests set by the test, mismatch rows kept."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, dict[str, Any]] = {}
        self.decisions: dict[uuid.UUID, str] = {}
        self.asks: dict[uuid.UUID, EvidenceAsk] = {}
        self.mismatches: list[state.MismatchRecord] = []

    def insert_if_absent(self, case: Any, proposal: Any, packet_hash: str) -> uuid.UUID:
        version = case["plans"][-1].version if case.get("plans") else 1
        request_id = request_id_for(case["case_id"], version)
        self.rows.setdefault(request_id, {"version": version, "packet_hash": packet_hash})
        return request_id

    def read_decision(self, request_id: uuid.UUID) -> state.DecisionSeen | None:
        outcome = self.decisions.get(request_id)
        return None if outcome is None else state.DecisionSeen(request_id=request_id, outcome=outcome)  # type: ignore[arg-type]

    def evidence_request(self, request_id: uuid.UUID) -> EvidenceAsk | None:
        return self.asks.get(request_id)

    def record_mismatch(self, case_id: uuid.UUID, mismatch: state.MismatchRecord) -> None:
        self.mismatches.append(mismatch)


class MoreEvidenceTest(unittest.TestCase):
    """Checks: T-HITL-13, T-HITL-09

    Targets: desk.approvals.nodes:make_decision_read, desk.approvals.nodes:evidence_mismatch
    """

    def test_a_listed_need_becomes_an_evidence_gap_mismatch_and_a_new_plan_version_waits(self) -> None:
        approvals = Approvals()
        services = CaseServices(trace=writer(MemorySink()), approvals=approvals)
        app = compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))
        case_id = uuid.uuid4()
        config = thread_config(str(case_id))
        first = app.invoke({"case_id": case_id, "facts": sample_facts(), "vendor_id": VENDOR}, config)
        request_id = first["approval_request_id"]
        ask = EvidenceAsk(uuid.uuid4(), "goods_receipt", 1)
        approvals.decisions[request_id] = "more_evidence"
        approvals.asks[request_id] = ask
        second = app.invoke(Command(resume={"request_id": str(request_id)}), config)
        mismatch = second["mismatches"][-1]
        self.assertEqual(mismatch.source, state.MismatchSource.EVIDENCE_GAP)
        self.assertEqual(mismatch.mismatch_id, ask.evidence_request_id)
        self.assertEqual(mismatch.evidence_ids, (ask.evidence_request_id,))
        self.assertEqual(mismatch.predicate, state.Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        self.assertEqual(approvals.mismatches, [mismatch], "the mismatch row is written once")
        self.assertEqual([plan.version for plan in second["plans"]], [1, 2])
        self.assertEqual(second["plans"][-1].caused_by, ask.evidence_request_id)
        self.assertNotEqual(second["approval_request_id"], request_id, "version 2 waits on a request of its own")
        self.assertIn("__interrupt__", second)

    def test_the_plan_page_lists_every_entry_of_a_stored_diff(self) -> None:
        """The diff is the one desk stores (desk.planning.revision.plan_diff, M4); gate lists each entry with its
        arguments, changed expectations and fact references, and the check's own reading finds the same list.

        Checks: T-HITL-14
        Targets: gate.plan_diff:diff_items
        """
        facts = (uuid.uuid4(), uuid.uuid4())

        def step(index: int, number: str, expected: bool = True, refs: tuple[uuid.UUID, ...] = ()) -> state.PlanStep:
            return state.PlanStep(
                index=index,
                action=state.LoadPurchaseOrder(po_number=state.LedgerCode(number)),
                expects=(state.Postcondition(predicate=state.Predicate.PURCHASE_ORDER_FOUND, expected=expected),),
                memory_refs=refs,
            )

        parent = state.PlanVersion(
            version=1,
            steps=(step(0, "PO-1"), step(1, "PO-2"), step(2, "PO-3"), step(3, "PO-4"), step(4, "PO-5", refs=facts[:1])),
        )
        child = state.PlanVersion(
            version=2,
            parent_version=1,
            steps=(
                step(0, "PO-1"),
                step(1, "PO-2", expected=False),
                step(2, "PO-9"),
                step(3, "PO-4", refs=facts),
                step(4, "PO-5", refs=facts[:1]),
            ),
        )
        stored = json.loads(json.dumps(plan_diff(parent, child)))
        plan = child.model_dump(mode="json")
        kind = "load_purchase_order"
        both = f"{facts[0]}, {facts[1]}"
        listed = [
            ("kept", 0, ""),
            ("kept", 4, ""),
            ("removed", 2, "po_number PO-3"),
            ("added", 2, "po_number PO-9"),
            ("expectation", 1, "purchase_order_found = True -> purchase_order_found = False"),
            ("facts", 3, f"none -> {both}"),
            ("facts_kept", 4, f"po_number PO-5; trusted facts {facts[0]}"),
        ]
        shown = diff_items(stored, plan)
        self.assertEqual([(i["change"], i["index"], i["detail"]) for i in shown], listed)
        self.assertEqual({i["kind"] for i in shown}, {kind})
        self.assertEqual([list(i.values()) for i in shown], m6_seam.stored_diff(stored, plan))
        page = (
            template_environment(Path(app_path.SRC) / "gate" / "templates")
            .get_template("plan_version.html")
            .render(
                version={"version": 2, "parent_version": 1, "plan": plan, "diff_items": shown},
                request_id="r",
                build={},
                user=None,
            )
        )
        lines = re.findall(r'<li data-change="([a-z_]+)">([^<]*)</li>', page)
        self.assertEqual(
            [(change, html.unescape(text)) for change, text in lines],
            [(i["change"], m6_seam.diff_text(i["change"], i["index"], i["kind"], i["detail"])) for i in shown],
        )
        first = json.loads(json.dumps(plan_diff(None, parent)))
        self.assertEqual([i["change"] for i in diff_items(first, parent.model_dump(mode="json"))], ["added"] * 5)
        self.assertEqual(diff_items(None, plan), [])


if __name__ == "__main__":
    unittest.main()
