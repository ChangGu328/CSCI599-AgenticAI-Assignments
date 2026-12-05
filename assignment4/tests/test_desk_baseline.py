"""The rules-only baseline (test-only wiring, ADR 0054, item 7): its rules on hand-built ledger books, and its
reads as desk_rw on a fresh database with the fixture world.

The unit tests build a LedgerBook by hand and a fake source that serves it, so they need no database: each
case sets up the ledger rows of one rule of the payables policy and asserts the proposal (decision,
payable, exception code, route) and the citations (section chosen from metadata, span copied verbatim
from the stored body, verified only when the stored hash matches). One test checks statically that no
query of desk.baseline_ledger reads clause text except the one that copies a cited section's span.

The database tests build a fresh database from tests/fixtures/db_world with db/apply.py, log in as desk_rw
and run the baseline's queries and decisions on it. They are skipped when A4_TEST_DATABASE_URL is unset or
psycopg cannot be imported; with A4_REQUIRE_DATABASE=1 either is a failure, as in tests/test_db_live.py.
The method of T-EVAL-01 runs the baseline over the development set through the harness on the Compose
stack; these tests implement its offline part, the baseline itself (ADR 0040, item 5).

Checks: T-EVAL-01
"""

from __future__ import annotations

import datetime
import importlib
import os
import sys
import unittest
import urllib.parse
import uuid
from collections.abc import Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, NoReturn

import app_path

from wiring.baseline import RulesDecisionMaker

from desk import baseline_ledger
from desk.baseline import governs, normalize_number, tolerance_cents
from desk.baseline_ledger import (
    Conversion,
    Document,
    Item,
    LedgerBook,
    OrderLine,
    PostedInvoice,
    PostedLine,
    PostgresBaselineLedger,
    PurchaseOrder,
    Receipt,
    ScheduledDelivery,
    Section,
    SectionText,
    Settings,
)
from desk.state import (
    ApprovalRoute,
    BankRemit,
    CaseState,
    DecisionProposal,
    ExceptionCode,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    ProposedDecision,
)
from desk.store import Ledger
from servicekit.config import DatabaseSettings
from servicekit.pg import Database
from servicekit.settings import Secret

ASSIGNMENT_ROOT = Path(app_path.SRC).parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
_NS = uuid.UUID("0c1d5e2a-7b3f-4a51-9e6d-2f8a4b6c1d30")


def _id(name: str) -> uuid.UUID:
    return uuid.uuid5(_NS, name)


def _hash(name: str) -> str:
    return (uuid.uuid5(_NS, name).hex * 2)[:64]


VENDOR = _id("vendor")
ACCOUNT = _id("account")
ITEM_A, ITEM_B = _id("item-a"), _id("item-b")
LINE_A, LINE_B = _id("po-line-a"), _id("po-line-b")
ORDER_DATE = datetime.date(2026, 3, 1)
INVOICE_DATE = datetime.date(2026, 4, 1)
CASE_DATE = datetime.date(2026, 4, 6)
AMENDMENT_FROM = datetime.date(2026, 5, 1)
SETTINGS = Settings(
    threshold_cents=1_000_000, tolerance_basis_points=50, tolerance_cap_cents=500, duplicate_window_days=60
)


def _document(name: str, kind: str, *, registered: bool = True, **registry: Any) -> Document:
    fields: dict[str, Any] = {"countersigned": True, "effective_from": datetime.date(2024, 1, 1)} | registry
    return Document(
        document_id=_id(name),
        vendor_id=None if kind == "payables_policy" else VENDOR,
        doc_kind=kind,
        label=name,
        document_number=f"DOC-{_id(name).int % 10_000_000:07d}",
        version_hash=_hash(name),
        registered=registered,
        **(fields if registered else {}),
    )


POLICY = _document("Payables Policy", "payables_policy")
MASTER = _document("Master Agreement", "master_agreement")
SCHEDULE_B = _document("Schedule B rev 1", "price_schedule")
AMENDMENT = _document("Amendment 1", "amendment", effective_from=AMENDMENT_FROM)
SCHEDULE_C = _document("Schedule C rev 1", "price_schedule", superseded_by=AMENDMENT.document_id)
TERMS_D = _document("Schedule D rev 1", "terms_schedule")
SECTIONS: dict[str, tuple[Document, str, str, int]] = {
    "policy-definitions": (POLICY, "1", "Purpose and definitions", 1),
    "policy-receipts": (POLICY, "7", "Receipts and receiving status", 7),
    "policy-duplicates": (POLICY, "8", "Duplicates", 8),
    "policy-matching": (POLICY, "10", "Purchase-order matching", 10),
    "policy-bank": (POLICY, "12", "Bank-detail changes", 12),
    "master-prices": (MASTER, "4.1", "Price schedules", 1),
    "master-freight": (MASTER, "6", "Freight", 2),
    "master-taxes": (MASTER, "7", "Taxes", 3),
    "b-prices": (SCHEDULE_B, "1", "Unit prices", 1),
    "c-prices": (SCHEDULE_C, "1", "Unit prices", 1),
    "amendment-parties": (AMENDMENT, "1", "Parties and effect", 1),
    "amendment-prices": (AMENDMENT, "2", "Replacement of Schedule C", 2),
    "d-freight": (TERMS_D, "1", "Freight", 1),
}


def section(name: str) -> Section:
    document, number, heading, ordinal = SECTIONS[name]
    return Section(_id(name), document.document_id, number, heading, ordinal)


def body(name: str) -> str:
    return f"Synthetic clause {name}, first line.\nSecond line of {name}, which no citation quotes."


def order(
    number: str = "PO-5001",
    *,
    status: str = "open",
    lines: Sequence[OrderLine] | None = None,
    ordered_on: datetime.date = ORDER_DATE,
) -> PurchaseOrder:
    default = (
        OrderLine(LINE_A, 1, ITEM_A, 100, "EA", 1_000, closed_for_receiving=True),
        OrderLine(LINE_B, 2, ITEM_B, 50, "EA", 2_000, closed_for_receiving=True),
    )
    return PurchaseOrder(_id(number), number, status, ordered_on, tuple(lines) if lines is not None else default)


def delivery(line: uuid.UUID, quantity: int, note: str, *, in_full: bool = True, kind: str = "delivery") -> Receipt:
    return Receipt(line, quantity, "EA", datetime.date(2026, 3, 10), note, kind, delivered_in_full=in_full)


RECEIPTS = (delivery(LINE_A, 100, "DN-1"), delivery(LINE_B, 50, "DN-2"))


def book(**changes: Any) -> LedgerBook:
    base = LedgerBook(
        settings=SETTINGS,
        vendor_name="Northwind Supply",
        items=(Item(ITEM_A, "1001", "NOR-1"), Item(ITEM_B, "1002", "NOR-2")),
        purchase_orders=(order(),),
        receipts=RECEIPTS,
        scheduled=(),
        posted=(),
        paid_numbers=(),
        conversions=(),
        documents=(POLICY, MASTER, SCHEDULE_B, SCHEDULE_C, AMENDMENT),
        sections=tuple(section(name) for name in SECTIONS if SECTIONS[name][0] is not TERMS_D),
    )
    return replace(base, **changes)


class FakeSource:
    """A test double of PostgresBaselineLedger: serves one book and counts the reads of section bodies."""

    def __init__(self, ledger_book: LedgerBook, stored_hashes: dict[uuid.UUID, str] | None = None) -> None:
        self._book = ledger_book
        self._hashes = stored_hashes or {}
        self.body_reads: list[uuid.UUID] = []

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook:
        return self._book

    def section_text(self, section_id: uuid.UUID) -> SectionText | None:
        self.body_reads.append(section_id)
        name = next(name for name in SECTIONS if _id(name) == section_id)
        document = SECTIONS[name][0]
        stored = self._hashes.get(document.document_id, document.version_hash)
        return SectionText(section_id, document.document_id, body(name), stored)


def goods(number: int, item: str, quantity: int, price: int, unit: str = "EA") -> InvoiceLine:
    return InvoiceLine(
        line_number=number,
        line_kind=LineKind.GOODS,
        item_number=LedgerCode(item),
        quantity=Decimal(quantity),
        unit=LedgerCode(unit),
        unit_price_cents=price,
        line_total_cents=quantity * price,
    )


def charge(number: int, kind: LineKind, amount: int) -> InvoiceLine:
    return InvoiceLine(
        line_number=number,
        line_kind=kind,
        item_number=None,
        quantity=Decimal(1),
        unit=LedgerCode("EA"),
        unit_price_cents=amount,
        line_total_cents=amount,
    )


CLEAN_LINES = (goods(1, "1001", 100, 1_000), goods(2, "1002", 50, 2_000))


def facts(
    lines: Sequence[InvoiceLine] = CLEAN_LINES,
    *,
    number: str = "NOR-77001",
    po: str | None = "PO-5001",
    invoice_date: datetime.date = INVOICE_DATE,
    remit: BankRemit | None = None,
) -> InvoiceFacts:
    total = sum(line.line_total_cents for line in lines)
    return InvoiceFacts(
        vendor_code=LedgerCode("V900"),
        vendor_invoice_number=LedgerCode(number),
        invoice_date=invoice_date,
        due_date=invoice_date + datetime.timedelta(days=30),
        po_number_as_billed=LedgerCode(po) if po else None,
        currency="USD",
        lines=tuple(lines),
        subtotal_cents=total,
        discount_cents=0,
        total_cents=total,
        remit_to=remit,
    )


def case(invoice: InvoiceFacts, *, bank_change: bool = False, case_date: datetime.date = CASE_DATE) -> CaseState:
    return {
        "case_id": _id("case"),
        "facts": invoice,
        "vendor_id": VENDOR,
        "account_id": ACCOUNT,
        "bank_change": bank_change,
        "case_date": case_date,
    }


def propose(
    invoice: InvoiceFacts, ledger_book: LedgerBook | None = None, **case_options: Any
) -> tuple[DecisionProposal, FakeSource]:
    source = FakeSource(ledger_book or book())
    return RulesDecisionMaker(source).propose(case(invoice, **case_options)), source


def cited(proposal: DecisionProposal) -> list[uuid.UUID]:
    return [citation.section_id for citation in proposal.citations]


class NumbersAndToleranceTests(unittest.TestCase):
    def test_normalization_folds_case_punctuation_listed_prefixes_and_leading_zeros(self) -> None:
        self.assertEqual(normalize_number("INV/004417", "Northwind Supply"), "4417")
        self.assertEqual(normalize_number("inv-4417", "Northwind Supply"), "4417")
        self.assertEqual(normalize_number("PO 0005001", "Northwind Supply"), "5001")
        self.assertEqual(normalize_number("nor.077001", "Northwind Supply"), "77001")
        self.assertEqual(normalize_number("AB-12", "Northwind Supply"), "AB12")
        self.assertEqual(normalize_number("PO", "Northwind Supply"), "PO")

    def test_tolerance_is_rounded_half_up_and_capped(self) -> None:
        self.assertEqual(tolerance_cents(Decimal(1_000), Decimal(10), 50, 500), 50)
        self.assertEqual(tolerance_cents(Decimal(333), Decimal(3), 50, 500), 5)
        self.assertEqual(tolerance_cents(Decimal(1_000_000), Decimal(1), 50, 500), 500)


class RegistryTests(unittest.TestCase):
    by_id: ClassVar[dict[uuid.UUID, Document]] = {d.document_id: d for d in (SCHEDULE_C, AMENDMENT)}

    def test_a_governing_successor_supersedes_from_its_effective_date(self) -> None:
        self.assertTrue(governs(SCHEDULE_C, INVOICE_DATE, self.by_id))
        self.assertFalse(governs(AMENDMENT, INVOICE_DATE, self.by_id))
        later = AMENDMENT_FROM + datetime.timedelta(days=1)
        self.assertFalse(governs(SCHEDULE_C, later, self.by_id))
        self.assertTrue(governs(AMENDMENT, later, self.by_id))

    def test_a_successor_that_does_not_govern_supersedes_nothing(self) -> None:
        later = AMENDMENT_FROM + datetime.timedelta(days=1)
        for successor in (replace(AMENDMENT, countersigned=False), replace(AMENDMENT, registered=False)):
            with self.subTest(successor=successor):
                by_id = {SCHEDULE_C.document_id: SCHEDULE_C, successor.document_id: successor}
                self.assertTrue(governs(SCHEDULE_C, later, by_id))
                self.assertFalse(governs(successor, later, by_id))

    def test_the_effective_to_date_is_exclusive(self) -> None:
        ended = replace(SCHEDULE_B, effective_to=INVOICE_DATE)
        self.assertFalse(governs(ended, INVOICE_DATE, {}))
        self.assertTrue(governs(ended, INVOICE_DATE - datetime.timedelta(days=1), {}))


class CleanAndRouteTests(unittest.TestCase):
    def test_a_clean_invoice_below_the_threshold_is_paid_in_full_through_the_payment_run(self) -> None:
        proposal, source = propose(facts())
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(proposal.amount_cents, 200_000)
        self.assertEqual(proposal.route, ApprovalRoute.PAYMENT_RUN)
        self.assertEqual(proposal.exception_codes, ())
        self.assertEqual(cited(proposal), [_id("b-prices")])
        citation = proposal.citations[0]
        self.assertTrue(citation.verified)
        self.assertEqual(citation.version_hash, SCHEDULE_B.version_hash)
        self.assertEqual(str(citation.section_number), "1")
        self.assertIn(str(citation.quoted_span), body("b-prices"))
        self.assertEqual(str(citation.quoted_span), body("b-prices").split("\n")[0])
        self.assertEqual(source.body_reads, cited(proposal), "a body is read only to quote a cited section")

    def test_a_total_at_the_threshold_goes_to_an_individual_approval(self) -> None:
        lines = (goods(1, "1001", 100, 1_000), goods(2, "1002", 50, 18_000))
        ledger_book = book(
            purchase_orders=(order(lines=(order().lines[0], replace(order().lines[1], unit_price_cents=18_000))),)
        )
        proposal, _ = propose(facts(lines), ledger_book)
        self.assertEqual(proposal.amount_cents, 1_000_000)
        self.assertEqual(proposal.exception_codes, ())
        self.assertEqual(proposal.route, ApprovalRoute.INDIVIDUAL_APPROVAL)

    def test_a_billed_freight_charge_adds_the_freight_section_of_the_governing_text(self) -> None:
        lines = (*CLEAN_LINES, charge(3, LineKind.FREIGHT, 4_500))
        proposal, _ = propose(facts(lines))
        self.assertEqual(proposal.amount_cents, 204_500, "a charge is billable unless contract text says otherwise")
        self.assertEqual(cited(proposal), [_id("b-prices"), _id("master-freight")])
        with_terms = book(
            documents=(*book().documents, TERMS_D),
            sections=(*book().sections, section("d-freight")),
        )
        proposal, _ = propose(facts(lines), with_terms)
        self.assertEqual(cited(proposal), [_id("b-prices"), _id("d-freight")])

    def test_a_citation_is_unverified_when_the_stored_hash_differs(self) -> None:
        source = FakeSource(book(), stored_hashes={SCHEDULE_B.document_id: _hash("another version")})
        proposal = RulesDecisionMaker(source).propose(case(facts()))
        self.assertFalse(proposal.citations[0].verified)


class PriceTests(unittest.TestCase):
    def test_a_price_above_the_order_line_beyond_the_tolerance_is_paid_at_the_order_price(self) -> None:
        lines = (goods(1, "1001", 100, 1_100), goods(2, "1002", 50, 2_000))
        proposal, _ = propose(facts(lines))
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_PART)
        self.assertEqual(proposal.amount_cents, 200_000)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PRICE_ABOVE_CONTRACT,))
        self.assertEqual(proposal.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(cited(proposal), [_id("b-prices")])

    def test_an_excess_within_the_tolerance_is_paid_as_invoiced(self) -> None:
        lines = (goods(1, "1001", 100, 1_005), goods(2, "1002", 50, 2_000))
        proposal, _ = propose(facts(lines))
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(proposal.amount_cents, 200_500)
        self.assertEqual(proposal.exception_codes, ())

    def test_an_order_price_superseded_by_the_registry_on_the_invoice_date(self) -> None:
        """The invoice bills below the order line, and the price chain changed between the two dates."""
        after = AMENDMENT_FROM + datetime.timedelta(days=10)
        lines = (goods(1, "1001", 100, 900), goods(2, "1002", 50, 2_000))
        proposal, _ = propose(facts(lines, invoice_date=after), case_date=after)
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(proposal.amount_cents, 190_000)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.SUPERSEDING_AMENDMENT,))
        self.assertEqual(cited(proposal), [_id("amendment-prices")])
        unchanged, _ = propose(facts(lines))
        self.assertEqual(unchanged.exception_codes, (), "no chain changed: billing less is no exception")


class ReceiptTests(unittest.TestCase):
    def test_more_billed_than_received_with_receiving_complete_pays_the_received_quantity(self) -> None:
        receipts = (delivery(LINE_A, 100, "DN-1"), delivery(LINE_A, -20, "DN-3", in_full=False, kind="return"))
        ledger_book = book(receipts=(*receipts, RECEIPTS[1]))
        proposal, _ = propose(facts(), ledger_book)
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_PART)
        self.assertEqual(proposal.amount_cents, 180_000)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.QUANTITY_OVER_RECEIPT,))
        self.assertEqual(cited(proposal), [_id("policy-receipts")])

    def test_more_billed_than_received_with_an_open_delivery_is_held(self) -> None:
        open_line = replace(order().lines[0], closed_for_receiving=False)
        ledger_book = book(
            purchase_orders=(order(lines=(open_line, order().lines[1])),),
            receipts=(delivery(LINE_A, 60, "DN-1", in_full=False), RECEIPTS[1]),
            scheduled=(ScheduledDelivery(LINE_A, 40, CASE_DATE + datetime.timedelta(days=7), "open"),),
        )
        proposal, _ = propose(facts(), ledger_book)
        self.assertEqual(proposal.decision, ProposedDecision.HOLD)
        self.assertEqual(proposal.amount_cents, 0)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PARTIAL_RECEIPT,))
        self.assertEqual(cited(proposal), [_id("policy-receipts")])


class DuplicateTests(unittest.TestCase):
    def posted(self, number: str, invoice_date: datetime.date) -> PostedInvoice:
        lines = (
            PostedLine("goods", "1001", 100, 1_000, 100_000),
            PostedLine("goods", "1002", 50, 2_000, 100_000),
        )
        return PostedInvoice(_id(number), number, invoice_date, "PO-5001", 200_000, 0, 200_000, "paid", lines)

    def test_the_same_number_after_normalization_is_rejected(self) -> None:
        ledger_book = book(posted=(self.posted("NOR/077001", INVOICE_DATE - datetime.timedelta(days=200)),))
        proposal, _ = propose(facts(number="nor-77001"), ledger_book)
        self.assertEqual(proposal.decision, ProposedDecision.REJECT)
        self.assertEqual(proposal.amount_cents, 0)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.DUPLICATE,))
        self.assertEqual(cited(proposal), [_id("policy-duplicates")])

    def test_the_same_order_lines_and_amounts_inside_the_window_are_rejected(self) -> None:
        inside = book(posted=(self.posted("NOR-70000", INVOICE_DATE - datetime.timedelta(days=60)),))
        self.assertEqual(propose(facts(), inside)[0].decision, ProposedDecision.REJECT)
        outside = book(posted=(self.posted("NOR-70000", INVOICE_DATE - datetime.timedelta(days=61)),))
        self.assertEqual(propose(facts(), outside)[0].decision, ProposedDecision.PAY_IN_FULL)

    def test_a_number_that_gate_already_paid_is_rejected(self) -> None:
        proposal, _ = propose(facts(), book(paid_numbers=("NOR77001",)))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.DUPLICATE,))


class PurchaseOrderReferenceTests(unittest.TestCase):
    def test_no_number_and_one_matching_order_is_compared_and_paid(self) -> None:
        proposal, _ = propose(facts(po=None))
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(proposal.amount_cents, 200_000)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PO_REFERENCE,))
        self.assertEqual(proposal.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(cited(proposal), [_id("policy-matching")])

    def test_a_cited_closed_order_falls_back_to_the_matching_open_one(self) -> None:
        ledger_book = book(purchase_orders=(order(), order("PO-4000", status="closed")))
        proposal, _ = propose(facts(po="PO-4000"), ledger_book)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PO_REFERENCE,))
        self.assertEqual(proposal.decision, ProposedDecision.PAY_IN_FULL)

    def test_a_number_in_another_format_still_names_the_cited_order(self) -> None:
        proposal, _ = propose(facts(po="po.0005001"))
        self.assertEqual(proposal.exception_codes, ())

    def test_no_matching_order_is_held(self) -> None:
        proposal, _ = propose(facts(po=None), book(purchase_orders=(order(status="closed"),)))
        self.assertEqual(proposal.decision, ProposedDecision.HOLD)
        self.assertEqual(proposal.amount_cents, 0)
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PO_REFERENCE,))

    def test_several_matching_orders_decide_only_when_every_one_gives_the_same_result(self) -> None:
        line_a2, line_b2 = _id("po-line-a2"), _id("po-line-b2")
        second = order(
            "PO-5002",
            lines=(
                OrderLine(line_a2, 1, ITEM_A, 100, "EA", 1_000, closed_for_receiving=True),
                OrderLine(line_b2, 2, ITEM_B, 50, "EA", 2_000, closed_for_receiving=True),
            ),
        )
        agreeing = book(
            purchase_orders=(order(), second),
            receipts=(*RECEIPTS, delivery(line_a2, 100, "DN-5"), delivery(line_b2, 50, "DN-6")),
        )
        proposal, _ = propose(facts(po=None), agreeing)
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.PAY_IN_FULL, 200_000))
        disagreeing = replace(
            agreeing, receipts=(*RECEIPTS, delivery(line_a2, 70, "DN-5"), delivery(line_b2, 50, "DN-6"))
        )
        proposal, _ = propose(facts(po=None), disagreeing)
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.HOLD, 0))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PO_REFERENCE,))


class UnitAndBankTests(unittest.TestCase):
    def test_another_unit_reconciles_through_a_ledger_conversion_row(self) -> None:
        lines = (goods(1, "1001", 10, 10_000, unit="CS"), CLEAN_LINES[1])
        ledger_book = book(conversions=(Conversion(ITEM_A, "CS", "EA", 10),))
        proposal, _ = propose(facts(lines), ledger_book)
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.PAY_IN_FULL, 200_000))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.UNIT_OF_MEASURE,))
        self.assertEqual(cited(proposal), [_id("b-prices")])

    def test_another_unit_without_a_ledger_conversion_is_held(self) -> None:
        lines = (goods(1, "1001", 10, 10_000, unit="CS"), CLEAN_LINES[1])
        proposal, _ = propose(facts(lines))
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.HOLD, 0))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.UNIT_OF_MEASURE,))

    def test_a_bank_detail_change_is_reported_and_routed_to_an_individual_approval(self) -> None:
        remit = BankRemit(routing_number=LedgerCode("990000099"), account_number=LedgerCode("4000000099"))
        proposal, _ = propose(facts(remit=remit), bank_change=True)
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.PAY_IN_FULL, 200_000))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.BANK_DETAILS_CHANGED,))
        self.assertEqual(proposal.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(cited(proposal), [_id("policy-bank")])


class ClauseTextBoundaryTests(unittest.TestCase):
    def test_only_the_span_query_reads_a_section_body_and_no_query_reads_document_text(self) -> None:
        queries = {
            name: value for name, value in vars(baseline_ledger).items() if name.isupper() and name.startswith("_")
        }
        self.assertIn("_SECTION_TEXT", queries)
        for name, sql in queries.items():
            with self.subTest(query=name):
                self.assertNotIn("full_text", sql)
                self.assertNotIn("kb.chunks", sql)
                self.assertEqual("body" in sql, name == "_SECTION_TEXT")

    def test_the_service_ledger_is_wrapped_in_the_baseline_reads(self) -> None:
        settings = DatabaseSettings(user="desk_rw", password=Secret("unused"), host="127.0.0.1", port=1, name="none")
        maker = RulesDecisionMaker(Ledger(Database(settings)))
        self.assertIsInstance(maker._source, PostgresBaselineLedger)


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def database_as(url: str) -> Database:
    parts = urllib.parse.urlsplit(url)
    return Database(
        DatabaseSettings(
            user=urllib.parse.unquote(parts.username or ""),
            password=Secret(urllib.parse.unquote(parts.password or "")),
            host=parts.hostname or "127.0.0.1",
            port=parts.port or 5432,
            name=urllib.parse.unquote(parts.path.lstrip("/")),
        )
    )


class BaselineDatabaseTests(unittest.TestCase):
    """The baseline's reads and decisions as desk_rw on a fresh database with the fixture world."""

    database: ClassVar[apply.FreshDatabase]
    reads: ClassVar[PostgresBaselineLedger]
    north: ClassVar[uuid.UUID]

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            unavailable(f"{URL_VARIABLE} is not set")
        try:
            importlib.import_module("psycopg")
        except ImportError as error:
            unavailable(f"psycopg cannot be imported ({error})")
        cls.database = apply.fresh(url, FIXTURE_WORLD)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)
        cls.reads = PostgresBaselineLedger(database_as(apply.login_url(cls.database.url, "desk_rw")))
        vendor = Ledger(database_as(apply.login_url(cls.database.url, "desk_rw"))).vendor_by_code("V901")
        assert vendor is not None
        cls.north = vendor.vendor_id

    def north_case(self, lines: Sequence[InvoiceLine], number: str = "N-INV-0002") -> CaseState:
        invoice = facts(lines, number=number, po="PO-90001", invoice_date=datetime.date(2026, 11, 1))
        state = case(invoice, case_date=datetime.date(2026, 11, 5))
        state["vendor_id"] = self.north
        return state

    def test_the_book_holds_the_fixture_rows_that_desk_rw_reads(self) -> None:
        ledger_book = self.reads.book(self.north, ["2240"])
        self.assertEqual(ledger_book.settings, SETTINGS)
        self.assertEqual(ledger_book.vendor_name, "Fixture Vendor North")
        (purchase_order,) = ledger_book.purchase_orders
        self.assertEqual((purchase_order.po_number, purchase_order.status), ("PO-90001", "open"))
        self.assertEqual(len(purchase_order.lines), 2)
        self.assertEqual(sorted(r.quantity for r in ledger_book.receipts), [-5, 60, 480])
        self.assertEqual(len(ledger_book.scheduled), 1)
        self.assertEqual([p.vendor_invoice_number for p in ledger_book.posted], ["N-INV-0001"])
        self.assertEqual(len(ledger_book.conversions), 1)
        kinds = {document.doc_kind for document in ledger_book.documents}
        self.assertEqual(kinds, {"payables_policy", "master_agreement", "price_schedule", "amendment"})

    def test_a_partial_receipt_is_held_with_a_verified_policy_citation(self) -> None:
        proposal = RulesDecisionMaker(self.reads).propose(self.north_case((goods(1, "2240", 100, 1_200),)))
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.HOLD, 0))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.PARTIAL_RECEIPT,))
        (citation,) = proposal.citations
        self.assertEqual(str(citation.section_number), "2.1")
        self.assertTrue(citation.verified)
        stored = self.reads.section_text(citation.section_id)
        assert stored is not None
        self.assertIn(str(citation.quoted_span), stored.body)
        self.assertEqual(citation.version_hash, stored.version_hash)

    def test_a_clean_line_cites_the_amendment_that_governs_through_the_registry_chain(self) -> None:
        proposal = RulesDecisionMaker(self.reads).propose(self.north_case((goods(1, "1170", 480, 250),)))
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.PAY_IN_FULL, 120_000))
        self.assertEqual(proposal.route, ApprovalRoute.PAYMENT_RUN)
        self.assertEqual(proposal.exception_codes, ())
        (citation,) = proposal.citations
        self.assertEqual(str(citation.section_number), "3")
        self.assertTrue(citation.verified)

    def test_a_posted_number_in_another_format_is_rejected(self) -> None:
        proposal = RulesDecisionMaker(self.reads).propose(
            self.north_case((goods(1, "1170", 480, 250),), number="n-inv-0001")
        )
        self.assertEqual((proposal.decision, proposal.amount_cents), (ProposedDecision.REJECT, 0))
        self.assertEqual(proposal.exception_codes, (ExceptionCode.DUPLICATE,))


if __name__ == "__main__":
    unittest.main()
