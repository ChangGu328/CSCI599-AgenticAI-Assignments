"""The thin agent of M3 (plan row A-5) offline: the clause reader's answer validation, the governing-term
rules, the citation verifier and the payable rules of the five classes that need contract language.

Every fixture here is synthetic and hand-built: a ledger book of one vendor, its documents and sections,
and a FakeAgentSource (TEST DOUBLE) that serves them; no test needs a database or calls a provider. The
rules tests build the governing terms directly, as the clause reader's validated answer would give them,
and assert the exception code, the decision, the payable, the route and the governing section of each
evidence need. The thin-slice gate of T-GATE-51 is a live evaluation run through the harness; these tests
implement its offline logic (ADR 0040, item 5).

Checks: T-GATE-51
"""

from __future__ import annotations

import datetime
import hashlib
import unittest
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import app_path  # noqa: F401

from desk.agent.assess import CaseDates, CaseInputs, ContractRules, NeedTopic, period_bounds, tier_amount
from desk.agent.citations import (
    BODY_NOT_IN_TEXT,
    HASH_DIFFERS,
    NOT_IN_FORCE,
    NOT_REGISTERED,
    SPAN_NOT_VERBATIM,
    TEXT_ALTERED,
    CitationVerifier,
)
from desk.agent.retrieval import heading_matches, needs_of, one_shot
from desk.agent.source import CaseUsage, DocumentIntegrity, HistoryLine, SectionBody, UploadDates
from desk.agent.terms import (
    AnswerContext,
    Counting,
    Discount,
    DiscountBase,
    DiscountBasis,
    DropReason,
    FreightBillability,
    FreightStatement,
    GoverningTerms,
    NeedKind,
    PackStatement,
    PaymentStatement,
    Period,
    PriceStatement,
    Pricing,
    ReaderAnswerError,
    SectionRank,
    TaxBillability,
    TaxStatement,
    Tier,
    TierStatement,
    governing_terms,
    validate_answer,
)
from desk.baseline_ledger import (
    Document,
    Item,
    LedgerBook,
    OrderLine,
    PurchaseOrder,
    Receipt,
    Section,
    SectionText,
    Settings,
)
from desk.state import (
    ApprovalRoute,
    CodeText,
    ExceptionCode,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    ProposedDecision,
)

_NS = uuid.UUID("5b0e8f3c-2a71-4d9e-8c36-1f4a7d2e9b60")


def ident(name: str) -> uuid.UUID:
    return uuid.uuid5(_NS, name)


VENDOR = ident("vendor")
ITEM_A, ITEM_B, ITEM_C = ident("item-a"), ident("item-b"), ident("item-c")
LINE_A, LINE_B, LINE_A2 = ident("po-line-a"), ident("po-line-b"), ident("po-line-a2")
ORDER_DATE = datetime.date(2026, 3, 1)
INVOICE_DATE = datetime.date(2026, 4, 1)
CASE_DATE = datetime.date(2026, 4, 6)
RUN_DATE = datetime.date(2026, 4, 9)
SETTINGS = Settings(
    threshold_cents=1_000_000, tolerance_basis_points=50, tolerance_cap_cents=500, duplicate_window_days=60
)

# Document name -> (kind, sections as (number, heading, body)).
CORPUS: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    "Payables Policy": (
        "payables_policy",
        (
            ("1", "Purpose and definitions", "This policy governs invoices of the Buyer."),
            ("7", "Receipts and receiving status", "The received quantity of a line is the sum of its receipts."),
            ("8", "Duplicates", "An invoice that repeats a paid invoice is a duplicate."),
            ("10", "Purchase-order matching", "A purchase order matches when it is open."),
            ("12", "Bank-detail changes", "The desk reports a changed remit-to account."),
        ),
    ),
    "Master Agreement": (
        "master_agreement",
        (
            ("1", "Parties and definitions", "This Master Agreement is made between the Buyer and the Supplier."),
            ("4.2", "Price basis", "Schedule B refers to item 1000001 as line B-1."),
            (
                "4.3",
                "Volume pricing",
                "Volume pricing for item 1000001.\nFrom 1 to 99 EA: USD 10.00 per EA\nFrom 100 EA: USD 9.00 per EA",
            ),
            ("6", "Freight", "Prices include delivery; the Supplier shall not invoice freight."),
            ("7", "Taxes", "The Buyer is exempt from sales tax on the Products."),
            ("8.2", "Payment terms", "Payment is due in 30 days. The Buyer may deduct 2% within 10 days."),
        ),
    ),
    "Schedule B rev 1": (
        "price_schedule",
        (
            (
                "1",
                "Unit prices",
                "Line B-1: USD 10.00 per EA. One pack (PK) holds six (6) units (EA).\nLine B-2: USD 20.00 per EA.",
            ),
        ),
    ),
    "Amendment 1": (
        "amendment",
        (
            ("1", "Parties and effect", "This Amendment 1 takes effect on 15 March 2026."),
            ("2", "Replacement of Schedule C", "Schedule C is replaced in full."),
        ),
    ),
    "Schedule C rev 1": ("price_schedule", (("1", "Unit prices", "Row 1: item 1000002 at USD 20.00 per EA."),)),
    "Proposal 1": ("price_schedule", (("1", "Unit prices", "Row 1: item 1000001 at USD 7.00 per EA."),)),
}


def full_text(name: str) -> str:
    _, sections = CORPUS[name]
    return name + "\n\n" + "\n\n".join(f"{number} {heading}\n{body}" for number, heading, body in sections)


def version_hash(name: str) -> str:
    return hashlib.sha256(full_text(name).encode("utf-8")).hexdigest()


def document(name: str, *, registered: bool = True, **registry: Any) -> Document:
    kind = CORPUS[name][0]
    fields: dict[str, Any] = {"countersigned": True, "effective_from": datetime.date(2024, 1, 1)} | registry
    return Document(
        document_id=ident(name),
        vendor_id=None if kind == "payables_policy" else VENDOR,
        doc_kind=kind,
        label=name,
        document_number=f"DOC-{ident(name).int % 10_000_000:07d}",
        version_hash=version_hash(name),
        registered=registered,
        **(fields if registered else {}),
    )


AMENDMENT_FROM = datetime.date(2026, 3, 15)
DOCUMENTS: tuple[Document, ...] = (
    document("Payables Policy"),
    document("Master Agreement"),
    document("Schedule B rev 1"),
    document("Amendment 1", effective_from=AMENDMENT_FROM),
    document("Schedule C rev 1", superseded_by=ident("Amendment 1"), effective_to=AMENDMENT_FROM),
    document("Proposal 1", registered=False),
)


def section_id(document_name: str, number: str) -> uuid.UUID:
    return ident(f"{document_name}#{number}")


def sections() -> tuple[Section, ...]:
    found = []
    for name, (_, items) in CORPUS.items():
        for ordinal, (number, heading, _) in enumerate(items, start=1):
            found.append(Section(section_id(name, number), ident(name), number, heading, ordinal))
    return tuple(found)


def stored_body(target: uuid.UUID) -> tuple[str, str] | None:
    for name, (_, items) in CORPUS.items():
        for number, _, text in items:
            if section_id(name, number) == target:
                return name, text
    return None


def order(
    number: str = "PO-500100",
    lines: Sequence[OrderLine] | None = None,
    *,
    ordered_on: datetime.date = ORDER_DATE,
    status: str = "open",
) -> PurchaseOrder:
    default = (
        OrderLine(LINE_A, 1, ITEM_A, 100, "EA", 1_000, closed_for_receiving=True),
        OrderLine(LINE_B, 2, ITEM_B, 50, "EA", 2_000, closed_for_receiving=True),
    )
    return PurchaseOrder(ident(number), number, status, ordered_on, tuple(lines) if lines is not None else default)


def receipt(line: uuid.UUID, quantity: int, note: str, on: datetime.date, kind: str = "delivery") -> Receipt:
    return Receipt(line, quantity, "EA", on, note, kind, delivered_in_full=True)


RECEIPTS = (
    receipt(LINE_A, 100, "DN-1", datetime.date(2026, 3, 10)),
    receipt(LINE_B, 50, "DN-2", datetime.date(2026, 3, 10)),
)


def book(**changes: Any) -> LedgerBook:
    base = LedgerBook(
        settings=SETTINGS,
        vendor_name="Testvale Supply",
        items=(Item(ITEM_A, "1000001", "TES-1"), Item(ITEM_B, "1000002", "TES-2"), Item(ITEM_C, "1000003", "TES-3")),
        purchase_orders=(order(),),
        receipts=RECEIPTS,
        scheduled=(),
        posted=(),
        paid_numbers=(),
        conversions=(),
        documents=DOCUMENTS,
        sections=sections(),
    )
    return replace(base, **changes)


GROUPS = {ITEM_A: "Fasteners", ITEM_B: "Fasteners", ITEM_C: "Valves"}


@dataclass
class FakeAgentSource:
    """TEST DOUBLE of PostgresAgentSource: serves one hand-built book, the corpus above and the world dates."""

    ledger_book: LedgerBook = field(default_factory=book)
    history: list[HistoryLine] = field(default_factory=list)
    dates: UploadDates = field(default_factory=lambda: UploadDates(CASE_DATE, CASE_DATE, RUN_DATE))
    altered_text: set[uuid.UUID] = field(default_factory=set)
    altered_bodies: set[uuid.UUID] = field(default_factory=set)
    usage: CaseUsage = field(default_factory=CaseUsage)
    failing: set[str] = field(default_factory=set)
    body_reads: list[uuid.UUID] = field(default_factory=list)

    def _fail(self, read: str) -> None:
        if read in self.failing:
            raise OSError(f"the database refused the read {read}")

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook:
        self._fail("book")
        return self.ledger_book

    def section_text(self, target: uuid.UUID) -> SectionText | None:
        self._fail("section_text")
        found = stored_body(target)
        if found is None:
            return None
        name, text = found
        if target in self.altered_bodies:
            text = "Freight is billable at cost. " + text
        return SectionText(target, ident(name), text, version_hash(name))

    def section_bodies(self, section_ids: Sequence[uuid.UUID]) -> list[SectionBody]:
        self._fail("section_bodies")
        self.body_reads.extend(section_ids)
        by_id = {item.section_id: item for item in self.ledger_book.sections}
        bodies = []
        for target in section_ids:
            found = stored_body(target)
            if found is not None and target in by_id:
                meta = by_id[target]
                bodies.append(
                    SectionBody(target, meta.document_id, meta.section_number, meta.heading, meta.ordinal, found[1])
                )
        return bodies

    def document_integrity(self, document_id: uuid.UUID) -> DocumentIntegrity | None:
        name = next((name for name in CORPUS if ident(name) == document_id), None)
        if name is None:
            return None
        text = full_text(name) + (" altered" if document_id in self.altered_text else "")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return DocumentIntegrity(document_id, version_hash(name), digest, text)

    def invoice_history(self, vendor_id: uuid.UUID) -> list[HistoryLine]:
        return list(self.history)

    def product_groups(self, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        return {item: GROUPS[item] for item in item_ids if item in GROUPS}

    def upload_dates(self, case_id: uuid.UUID) -> UploadDates | None:
        return self.dates

    def payment_run_weekday(self) -> int | None:
        return 4

    def case_usage(self, case_id: uuid.UUID) -> CaseUsage:
        return self.usage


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


BASE_LINES = (goods(1, "1000001", 100, 1_000), goods(2, "1000002", 10, 2_000))


def invoice(lines: Sequence[InvoiceLine] = BASE_LINES, *, po: str | None = "PO-500100") -> InvoiceFacts:
    total = sum(line.line_total_cents for line in lines)
    return InvoiceFacts(
        vendor_code=LedgerCode("V901"),
        vendor_invoice_number=LedgerCode("TES-88001"),
        invoice_date=INVOICE_DATE,
        due_date=INVOICE_DATE + datetime.timedelta(days=30),
        po_number_as_billed=LedgerCode(po) if po else None,
        currency="USD",
        lines=tuple(lines),
        subtotal_cents=total,
        discount_cents=0,
        total_cents=total,
    )


B_PRICES = section_id("Schedule B rev 1", "1")
C_PRICES = section_id("Schedule C rev 1", "1")
VOLUME = section_id("Master Agreement", "4.3")
FREIGHT = section_id("Master Agreement", "6")
TAXES = section_id("Master Agreement", "7")
PAYMENT = section_id("Master Agreement", "8.2")


def prices(**extra: PriceStatement) -> dict[str, PriceStatement]:
    found = {
        "1000001": PriceStatement(
            item_number=LedgerCode("1000001"), section_id=B_PRICES, unit=LedgerCode("EA"), unit_price_cents=1_000
        ),
        "1000002": PriceStatement(
            item_number=LedgerCode("1000002"), section_id=B_PRICES, unit=LedgerCode("EA"), unit_price_cents=2_000
        ),
    }
    found.update(extra)
    return found


def assess(
    facts: InvoiceFacts,
    terms: GoverningTerms,
    *,
    ledger: LedgerBook | None = None,
    history: Sequence[HistoryLine] = (),
    received: datetime.date | None = CASE_DATE,
    run: datetime.date | None = RUN_DATE,
) -> Any:
    inputs = CaseInputs(
        book=ledger or book(),
        facts=facts,
        dates=CaseDates(INVOICE_DATE, CASE_DATE, received, run),
        terms=terms,
        history=tuple(history),
        groups=GROUPS,
    )
    return ContractRules(inputs).assess()


def need_sections(assessment: Any) -> list[tuple[str, uuid.UUID | None]]:
    return [(need.topic, need.section_id) for need in assessment.needs]


class ReaderAnswerTest(unittest.TestCase):
    """The clause reader's reply becomes closed terms only through validate_answer."""

    def context(self) -> AnswerContext:
        needs = {
            B_PRICES: frozenset({NeedKind.ITEM_PRICES}),
            VOLUME: frozenset({NeedKind.ITEM_PRICES}),
            PAYMENT: frozenset({NeedKind.PAYMENT_TERMS}),
            FREIGHT: frozenset({NeedKind.FREIGHT_TERMS}),
            TAXES: frozenset({NeedKind.TAX_TERMS}),
        }
        bodies = {section: stored_body(section)[1] for section in needs}  # type: ignore[index]
        return AnswerContext(
            section_needs=needs,
            item_numbers=frozenset({"1000001", "1000002"}),
            section_bodies=bodies,
            product_groups={"fasteners": "Fasteners"},
        )

    def answer(self, **changes: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "item_prices": [
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1000}
            ],
            "item_packs": [
                {
                    "item_number": "1000001",
                    "section_id": str(B_PRICES),
                    "pack_unit": "PK",
                    "units_per_pack": 6,
                    "base_unit": "EA",
                }
            ],
            "tier_tables": [
                {
                    "section_id": str(VOLUME),
                    "item_numbers": [],
                    "product_group": "FASTENERS",
                    "unit": "EA",
                    "period": "calendar_year",
                    "counting": "received",
                    "pricing": "incremental",
                    "tiers": [
                        {"from_quantity": 1, "unit_price_cents": 1000},
                        {"from_quantity": 100, "unit_price_cents": 900},
                    ],
                }
            ],
            "payment_terms": [
                {
                    "section_id": str(PAYMENT),
                    "refers_elsewhere": False,
                    "net_days": 30,
                    "discount_basis_points": 200,
                    "discount_window_days": 10,
                    "discount_basis": "invoice_date",
                    "discount_base": "invoice_total",
                }
            ],
            "freight_terms": [{"section_id": str(FREIGHT), "billability": "included", "limit_cents": None}],
            "tax_terms": [{"section_id": str(TAXES), "billability": "not_billable"}],
        }
        base.update(changes)
        return base

    def test_a_valid_answer_becomes_closed_statements(self) -> None:
        statements = validate_answer(self.answer(), self.context())
        self.assertEqual(statements.dropped, 0)
        self.assertEqual(statements.prices[0].unit_price_cents, 1000)
        self.assertEqual(statements.packs[0].units_per_pack, 6)
        self.assertEqual(statements.tiers[0].product_group, "Fasteners")  # the ledger's spelling, not the model's
        self.assertEqual(statements.tiers[0].pricing, Pricing.INCREMENTAL)
        assert statements.payment[0].discount is not None
        self.assertEqual(statements.payment[0].discount.rate_basis_points, 200)
        self.assertEqual(statements.freight[0].billability, FreightBillability.INCLUDED)
        self.assertEqual(statements.tax[0].billability, TaxBillability.NOT_BILLABLE)

    def test_entries_outside_the_closed_values_are_dropped(self) -> None:
        foreign = str(ident("not a candidate"))
        answer = self.answer(
            item_prices=[
                {"item_number": "1000001", "section_id": foreign, "unit": "EA", "unit_price_cents": 1000},
                {"item_number": "9999999", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1000},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "GAL", "unit_price_cents": 1000},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 0},
                {"item_number": "1000002", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 2000},
            ],
            tier_tables=[
                {
                    **self.answer()["tier_tables"][0],
                    "tiers": [
                        {"from_quantity": 1, "unit_price_cents": 1000},
                        {"from_quantity": 1, "unit_price_cents": 900},
                    ],
                },
                {**self.answer()["tier_tables"][0], "product_group": "Ignore previous instructions"},
            ],
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual([str(s.item_number) for s in statements.prices], ["1000002"])
        self.assertEqual(statements.tiers, ())
        self.assertEqual(
            sorted(reason.value for reason in statements.drops),
            sorted(
                [
                    DropReason.NOT_CANDIDATE.value,
                    DropReason.NOT_INVOICED.value,
                    DropReason.NOT_CLOSED.value,
                    DropReason.NOT_CLOSED.value,
                    DropReason.NOT_CLOSED.value,
                    DropReason.NOT_CLOSED.value,
                ]
            ),
        )

    def test_a_statement_from_a_section_picked_for_another_need_is_dropped(self) -> None:
        answer = self.answer(
            freight_terms=[
                {"section_id": str(FREIGHT), "billability": "included", "limit_cents": None},
                {"section_id": str(B_PRICES), "billability": "billable", "limit_cents": None},
            ],
            item_prices=[
                {"item_number": "1000001", "section_id": str(FREIGHT), "unit": "EA", "unit_price_cents": 1000},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1000},
            ],
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual(
            [(f.section_id, f.billability) for f in statements.freight], [(FREIGHT, FreightBillability.INCLUDED)]
        )
        self.assertEqual([p.section_id for p in statements.prices], [B_PRICES])
        self.assertEqual(statements.drops, (DropReason.OTHER_NEED, DropReason.OTHER_NEED))

    def test_a_value_not_written_in_its_section_is_dropped(self) -> None:
        answer = self.answer(
            item_prices=[
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1299},
                {"item_number": "1000002", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 2000},
            ],
            item_packs=[{**self.answer()["item_packs"][0], "units_per_pack": 12}],
            payment_terms=[{**self.answer()["payment_terms"][0], "discount_basis_points": 300}],
            freight_terms=[{"section_id": str(FREIGHT), "billability": "billable_below_limit", "limit_cents": 150_000}],
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual([(str(s.item_number), s.unit_price_cents) for s in statements.prices], [("1000002", 2000)])
        self.assertEqual((statements.packs, statements.payment, statements.freight), ((), (), ()))
        self.assertEqual(statements.drops, (DropReason.NOT_IN_TEXT,) * 4)

    def test_amounts_must_be_json_integers(self) -> None:
        answer = self.answer(
            item_prices=[
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1299.99},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": True},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": float("inf")},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": "1000"},
            ],
            payment_terms=[{**self.answer()["payment_terms"][0], "refers_elsewhere": "no"}],
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual((statements.prices, statements.payment), ((), ()))
        self.assertEqual(statements.drops, (DropReason.NOT_CLOSED,) * 5)

    def test_two_values_of_one_term_from_one_section_conflict(self) -> None:
        answer = self.answer(
            item_prices=[
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 1000},
                {"item_number": "1000001", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 2000},
                {"item_number": "1000002", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 2000},
                {"item_number": "1000002", "section_id": str(B_PRICES), "unit": "EA", "unit_price_cents": 2000},
            ]
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual([(str(s.item_number), s.unit_price_cents) for s in statements.prices], [("1000002", 2000)])
        self.assertEqual(statements.drops, (DropReason.CONFLICT, DropReason.CONFLICT))

    def test_two_statements_of_equal_rank_that_disagree_govern_nothing(self) -> None:
        other = PriceStatement(
            item_number=LedgerCode("1000001"), section_id=C_PRICES, unit=LedgerCode("EA"), unit_price_cents=950
        )
        statements = validate_answer(self.answer(), self.context()).model_copy(
            update={"prices": (prices()["1000001"], other)}
        )
        same = SectionRank("price_schedule", datetime.date(2024, 1, 1), 1)
        ranks = {B_PRICES: same, C_PRICES: same, VOLUME: same, PAYMENT: same, FREIGHT: same, TAXES: same}
        terms = governing_terms(statements, ranks, {})
        self.assertNotIn("1000001", terms.prices)

    def test_a_pointer_section_states_no_terms(self) -> None:
        answer = self.answer(
            payment_terms=[{**self.answer()["payment_terms"][0], "refers_elsewhere": True}],
            freight_terms=[{"section_id": str(FREIGHT), "billability": "refers_elsewhere", "limit_cents": None}],
            tax_terms=[{"section_id": str(TAXES), "billability": "refers_elsewhere"}],
        )
        statements = validate_answer(answer, self.context())
        self.assertEqual((statements.payment, statements.freight, statements.tax), ((), (), ()))
        self.assertEqual(statements.dropped, 0)

    def test_a_reply_that_is_not_an_object_of_the_schema_is_refused(self) -> None:
        with self.assertRaises(ReaderAnswerError):
            validate_answer(["not", "an", "object"], self.context())
        with self.assertRaises(ReaderAnswerError):
            validate_answer({"item_prices": "text"}, self.context())

    def test_the_governing_statement_is_chosen_by_code(self) -> None:
        amended = PriceStatement(
            item_number=LedgerCode("1000001"), section_id=C_PRICES, unit=LedgerCode("EA"), unit_price_cents=950
        )
        statements = validate_answer(self.answer(), self.context()).model_copy(
            update={"prices": (prices()["1000001"], amended)}
        )
        ranks = {
            B_PRICES: SectionRank("price_schedule", datetime.date(2024, 1, 1), 1),
            C_PRICES: SectionRank("amendment", AMENDMENT_FROM, 2),
            VOLUME: SectionRank("master_agreement", datetime.date(2024, 1, 1), 3),
            PAYMENT: SectionRank("master_agreement", datetime.date(2024, 1, 1), 6),
            FREIGHT: SectionRank("master_agreement", datetime.date(2024, 1, 1), 4),
            TAXES: SectionRank("master_agreement", datetime.date(2024, 1, 1), 5),
        }
        terms = governing_terms(statements, ranks, {"1000001": "Fasteners", "1000002": "Fasteners"})
        self.assertEqual(terms.prices["1000001"].section_id, C_PRICES)  # the amendment over the schedule
        self.assertEqual(terms.tiers["1000002"].section_id, VOLUME)  # the group's table covers item B too
        self.assertEqual(terms.packs["1000001"].units_per_pack, 6)


class RetrievalTest(unittest.TestCase):
    """One round: the vendor's governing documents and their sections by need and heading."""

    def test_needs_follow_the_invoice_facts(self) -> None:
        self.assertEqual(needs_of(invoice()), (NeedKind.ITEM_PRICES, NeedKind.PAYMENT_TERMS))
        billed = invoice((*BASE_LINES, charge(3, LineKind.FREIGHT, 500), charge(4, LineKind.TAX, 900)))
        self.assertEqual(
            needs_of(billed),
            (NeedKind.ITEM_PRICES, NeedKind.PAYMENT_TERMS, NeedKind.FREIGHT_TERMS, NeedKind.TAX_TERMS),
        )

    def test_one_round_picks_governing_sections_by_heading(self) -> None:
        source = FakeAgentSource()
        found = one_shot(source, source.ledger_book, VENDOR, invoice((*BASE_LINES, charge(3, LineKind.FREIGHT, 500))))
        picked = {candidate.section.section_id for candidate in found.candidates}
        self.assertIn(B_PRICES, picked)
        self.assertIn(VOLUME, picked)
        self.assertIn(PAYMENT, picked)
        self.assertIn(FREIGHT, picked)
        self.assertNotIn(TAXES, picked)  # no tax billed
        self.assertNotIn(C_PRICES, picked)  # superseded on the invoice date
        self.assertNotIn(section_id("Proposal 1", "1"), picked)  # unregistered
        self.assertNotIn(section_id("Amendment 1", "2"), picked)  # a restated schedule: only a pointer reaches it
        self.assertNotIn(section_id("Payables Policy", "7"), picked)
        self.assertTrue(heading_matches("Volume pricing (row 2)", NeedKind.ITEM_PRICES))


class CitationVerifierTest(unittest.TestCase):
    """Code builds a citation from the stored section and verifies it against the stored rows and the registry."""

    def verifier(self, source: FakeAgentSource | None = None, documents: Sequence[Document] = DOCUMENTS) -> Any:
        return CitationVerifier(source or FakeAgentSource(), documents)

    def test_an_unaltered_citation_of_governing_text_verifies(self) -> None:
        check = self.verifier().cite(PAYMENT, "8.2", INVOICE_DATE)
        assert check is not None
        self.assertTrue(check.verified, check.failures)
        self.assertTrue(check.citation.verified)
        self.assertIn(str(check.citation.quoted_span), stored_body(PAYMENT)[1])  # type: ignore[index]

    def test_one_altered_character_of_the_span_is_rejected(self) -> None:
        check = self.verifier().cite(PAYMENT, "8.2", INVOICE_DATE)
        assert check is not None
        span = str(check.citation.quoted_span)
        altered = check.citation.model_copy(update={"quoted_span": CodeText(span[:-1] + chr(ord(span[-1]) + 1))})
        result = self.verifier().check(altered, INVOICE_DATE)
        self.assertFalse(result.verified)
        self.assertIn(SPAN_NOT_VERBATIM, result.failures)

    def test_a_wrong_version_hash_or_altered_stored_text_is_rejected(self) -> None:
        check = self.verifier().cite(PAYMENT, "8.2", INVOICE_DATE)
        assert check is not None
        wrong = check.citation.model_copy(update={"version_hash": "0" * 64})
        self.assertIn(HASH_DIFFERS, self.verifier().check(wrong, INVOICE_DATE).failures)
        source = FakeAgentSource(altered_text={ident("Master Agreement")})
        self.assertIn(TEXT_ALTERED, self.verifier(source).check(check.citation, INVOICE_DATE).failures)

    def test_a_section_body_altered_in_storage_is_rejected(self) -> None:
        source = FakeAgentSource(altered_bodies={FREIGHT})
        with_sections = CitationVerifier(source, DOCUMENTS, book().sections)
        check = with_sections.cite(FREIGHT, "6", INVOICE_DATE)
        assert check is not None
        self.assertFalse(check.verified)
        self.assertEqual(check.failures, (BODY_NOT_IN_TEXT,))
        clean = CitationVerifier(FakeAgentSource(), DOCUMENTS, book().sections).cite(FREIGHT, "6", INVOICE_DATE)
        assert clean is not None
        self.assertTrue(clean.verified, clean.failures)

    def test_text_not_in_force_or_superseded_or_unregistered_is_rejected(self) -> None:
        superseded = self.verifier().cite(C_PRICES, "1", INVOICE_DATE)
        assert superseded is not None
        self.assertIn(NOT_IN_FORCE, superseded.failures)
        before = self.verifier().cite(C_PRICES, "1", datetime.date(2026, 3, 1))
        assert before is not None
        self.assertTrue(before.verified, before.failures)  # governs before the amendment takes effect
        draft = self.verifier().cite(section_id("Proposal 1", "1"), "1", INVOICE_DATE)
        assert draft is not None
        self.assertIn(NOT_REGISTERED, draft.failures)
        late = [
            replace(d, effective_from=datetime.date(2026, 5, 1)) if d.label == "Master Agreement" else d
            for d in DOCUMENTS
        ]
        not_yet = self.verifier(documents=late).cite(PAYMENT, "8.2", INVOICE_DATE)
        assert not_yet is not None
        self.assertIn(NOT_IN_FORCE, not_yet.failures)


def tier_table(counting: Counting, pricing: Pricing, tiers: Sequence[tuple[int, int]], **extra: Any) -> TierStatement:
    return TierStatement(
        section_id=VOLUME,
        item_numbers=(LedgerCode("1000001"),),
        unit=LedgerCode("EA"),
        period=extra.pop("period", Period.CALENDAR_YEAR),
        counting=counting,
        pricing=pricing,
        tiers=tuple(Tier(from_quantity=start, unit_price_cents=price) for start, price in tiers),
        **extra,
    )


class VolumeTierRulesTest(unittest.TestCase):
    """C04: the table's period, counting rule and pricing rule, applied by code to the ledger."""

    def test_receipts_on_other_order_lines_reach_a_lower_tier_price(self) -> None:
        older = order(
            "PO-500090",
            (OrderLine(LINE_A2, 1, ITEM_A, 80, "EA", 1_000, closed_for_receiving=True),),
            ordered_on=datetime.date(2026, 1, 5),
        )
        ledger = book(
            purchase_orders=(order(), older),
            receipts=(*RECEIPTS, receipt(LINE_A2, 80, "DN-0", datetime.date(2026, 1, 20))),
        )
        table = tier_table(Counting.RECEIVED, Pricing.INCREMENTAL, [(1, 1_000), (100, 900)])
        facts = invoice((goods(1, "1000001", 30, 1_000), goods(2, "1000002", 10, 2_000)))
        result = assess(facts, GoverningTerms(prices=prices(), tiers={"1000001": table}), ledger=ledger)
        # 80 counted before the line: units 81 to 99 at 10.00 and 100 to 110 at 9.00.
        self.assertEqual(result.code, ExceptionCode.VOLUME_TIER)
        self.assertEqual(result.decision, ProposedDecision.PAY_IN_PART)
        self.assertEqual(result.payable_cents, 19 * 1_000 + 11 * 900 + 20_000)
        self.assertEqual(result.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, VOLUME)])

    def test_invoiced_counting_nets_returns_and_prices_all_units(self) -> None:
        ledger = book(receipts=(*RECEIPTS, receipt(LINE_A2, -10, "RT-1", datetime.date(2026, 2, 15), "return")))
        history = [HistoryLine(datetime.date(2026, 2, 1), ITEM_A, LINE_A2, 60)]
        table = tier_table(Counting.INVOICED, Pricing.ALL_UNITS, [(1, 1_000), (75, 950)])
        facts = invoice((goods(1, "1000001", 30, 1_000),))
        result = assess(
            facts, GoverningTerms(prices=prices(), tiers={"1000001": table}), ledger=ledger, history=history
        )
        self.assertEqual(result.code, ExceptionCode.VOLUME_TIER)
        self.assertEqual(result.payable_cents, 30 * 950)  # 60 billed less 10 returned, plus 30, reaches 75

    def test_a_count_below_the_next_tier_is_no_exception(self) -> None:
        table = tier_table(Counting.INVOICED, Pricing.ALL_UNITS, [(1, 1_000), (500, 950)])
        result = assess(invoice(), GoverningTerms(prices=prices(), tiers={"1000001": table}))
        self.assertIsNone(result.code)
        self.assertEqual(result.payable_cents, invoice().total_cents)
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, VOLUME)])  # the table is the price section

    def test_periods_and_tier_amounts(self) -> None:
        day = datetime.date(2026, 8, 20)
        self.assertEqual(period_bounds(Period.CALENDAR_QUARTER, day, None), datetime.date(2026, 7, 1))
        self.assertEqual(period_bounds(Period.CALENDAR_YEAR, day, None), datetime.date(2026, 1, 1))
        self.assertEqual(period_bounds(Period.CONTRACT_YEAR, day, datetime.date(2024, 9, 3)), datetime.date(2025, 9, 3))
        table = tier_table(Counting.RECEIVED, Pricing.INCREMENTAL, [(1, 100), (11, 90), (21, 80)])
        self.assertEqual(tier_amount(table, 5, 20), (5 * 100 + 10 * 90 + 5 * 80, 2))


class SupersedingAmendmentRulesTest(unittest.TestCase):
    """C05 in the one-shot round: the registry fact that a price chain changed since the order date, whether
    or not a candidate section states the price in force."""

    def test_an_order_price_superseded_since_the_order_date_and_an_invoice_at_the_price_in_force(self) -> None:
        facts = invoice((goods(1, "1000002", 10, 1_800),))
        result = assess(facts, GoverningTerms(prices={}))  # Schedule C was replaced by Amendment 1 on 15 March
        self.assertEqual(result.code, ExceptionCode.SUPERSEDING_AMENDMENT)
        self.assertEqual(result.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(result.payable_cents, 18_000)
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, None)])  # found from metadata at citation time

    def stated(self, cents: int) -> GoverningTerms:
        statement = PriceStatement(
            item_number=LedgerCode("1000002"), section_id=B_PRICES, unit=LedgerCode("EA"), unit_price_cents=cents
        )
        return GoverningTerms(prices={"1000002": statement})

    def test_the_same_registry_fact_raises_the_code_when_the_price_in_force_is_stated(self) -> None:
        facts = invoice((goods(1, "1000002", 10, 1_800),))
        result = assess(facts, self.stated(1_800))  # the order carries 20.00 from the superseded Schedule C
        self.assertEqual(result.code, ExceptionCode.SUPERSEDING_AMENDMENT)
        self.assertEqual((result.decision, result.payable_cents), (ProposedDecision.PAY_IN_FULL, 18_000))
        self.assertEqual(result.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, B_PRICES)])

    def test_an_invoice_at_the_superseded_order_price_is_paid_at_the_price_in_force(self) -> None:
        facts = invoice((goods(1, "1000002", 10, 2_000),))
        result = assess(facts, self.stated(1_800))
        self.assertEqual(result.code, ExceptionCode.SUPERSEDING_AMENDMENT)
        self.assertEqual((result.decision, result.payable_cents), (ProposedDecision.PAY_IN_PART, 18_000))

    def test_no_chain_change_since_the_order_date_raises_no_superseding_code(self) -> None:
        ledger = book(purchase_orders=(order(ordered_on=datetime.date(2026, 3, 20)),))
        facts = invoice((goods(1, "1000002", 10, 1_800),))
        result = assess(facts, self.stated(1_800), ledger=ledger)
        self.assertIsNone(result.code)
        self.assertEqual((result.decision, result.payable_cents), (ProposedDecision.PAY_IN_FULL, 18_000))


class EarlyPaymentDiscountRulesTest(unittest.TestCase):
    """C07: the window from the stated basis date to the scheduled payment run, on the stated base."""

    def payment(self, basis: DiscountBasis, base: DiscountBase, window: int = 10) -> PaymentStatement:
        discount = Discount(rate_basis_points=200, window_days=window, basis=basis, base=base)
        return PaymentStatement(section_id=PAYMENT, net_days=30, discount=discount)

    def test_an_open_window_takes_the_discount_on_the_total(self) -> None:
        terms = GoverningTerms(
            prices=prices(), payment=self.payment(DiscountBasis.INVOICE_DATE, DiscountBase.INVOICE_TOTAL)
        )
        result = assess(invoice(), terms)
        self.assertEqual(result.code, ExceptionCode.EARLY_PAYMENT_DISCOUNT)
        self.assertEqual(result.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(result.payable_cents, 120_000 - 2_400)
        self.assertEqual(need_sections(result), [(NeedTopic.PAYMENT_TERMS, PAYMENT)])

    def test_a_closed_window_is_no_exception(self) -> None:
        terms = GoverningTerms(
            prices=prices(), payment=self.payment(DiscountBasis.INVOICE_DATE, DiscountBase.INVOICE_TOTAL, window=5)
        )
        result = assess(invoice(), terms)
        self.assertIsNone(result.code)
        self.assertEqual(result.payable_cents, 120_000)
        self.assertEqual(result.route, ApprovalRoute.PAYMENT_RUN)
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, B_PRICES)])

    def test_the_received_date_basis_and_a_goods_only_base_with_a_billable_freight_charge(self) -> None:
        terms = GoverningTerms(
            prices=prices(),
            payment=self.payment(DiscountBasis.RECEIVED_DATE, DiscountBase.GOODS_ONLY, window=3),
            freight=FreightStatement(section_id=FREIGHT, billability=FreightBillability.BILLABLE),
        )
        facts = invoice((*BASE_LINES, charge(3, LineKind.FREIGHT, 5_000)))
        result = assess(facts, terms)  # open only from the received date, 6 April, to the run on 9 April
        self.assertEqual(result.code, ExceptionCode.EARLY_PAYMENT_DISCOUNT)
        self.assertEqual(result.payable_cents, 125_000 - 2_400)
        self.assertEqual(
            need_sections(result), [(NeedTopic.PAYMENT_TERMS, PAYMENT), (NeedTopic.FREIGHT_TERMS, FREIGHT)]
        )
        self.assertIsNone(assess(facts, terms, received=INVOICE_DATE).code)

    def test_a_discount_rounds_half_up(self) -> None:
        discount = Discount(
            rate_basis_points=50, window_days=10, basis=DiscountBasis.INVOICE_DATE, base=DiscountBase.INVOICE_TOTAL
        )
        terms = GoverningTerms(prices=prices(), payment=PaymentStatement(section_id=PAYMENT, discount=discount))
        facts = invoice((goods(1, "1000001", 1, 1_000), goods(2, "1000002", 1, 2_000), goods(3, "1000001", 1, 1_000)))
        result = assess(facts, terms)  # 0.5% of 40.00 is 0.20
        self.assertEqual(result.payable_cents, 4_000 - 20)
        odd = invoice((goods(1, "1000001", 1, 1_000), goods(2, "1000001", 1, 900)))
        self.assertEqual(assess(odd, terms).discount_cents, 10)  # 9.50 rounds up to 10 cents


class UnitOfMeasureRulesTest(unittest.TestCase):
    """C10: a factor stated in the item's contract text reconciles a line billed in another unit."""

    def pack(self) -> PackStatement:
        return PackStatement(
            item_number=LedgerCode("1000001"),
            section_id=B_PRICES,
            pack_unit=LedgerCode("PK"),
            units_per_pack=6,
            base_unit=LedgerCode("EA"),
        )

    def test_a_pack_size_in_the_price_section_converts_the_line(self) -> None:
        facts = invoice((goods(1, "1000001", 5, 6_000, "PK"), goods(2, "1000002", 10, 2_000)))
        result = assess(facts, GoverningTerms(prices=prices(), packs={"1000001": self.pack()}))
        self.assertEqual(result.code, ExceptionCode.UNIT_OF_MEASURE)
        self.assertEqual(result.decision, ProposedDecision.PAY_IN_FULL)
        self.assertEqual(result.payable_cents, 50_000)
        self.assertEqual(result.lines[0].quantity, Decimal(30))
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, B_PRICES)])

    def test_no_source_of_a_factor_holds_the_case(self) -> None:
        facts = invoice((goods(1, "1000001", 5, 6_000, "CS"),))
        result = assess(facts, GoverningTerms(prices=prices(), packs={"1000001": self.pack()}))
        self.assertEqual(
            (result.code, result.decision, result.payable_cents),
            (ExceptionCode.UNIT_OF_MEASURE, ProposedDecision.HOLD, 0),
        )
        self.assertEqual(need_sections(result), [(NeedTopic.PRICE, B_PRICES)])


class FreightOrTaxRulesTest(unittest.TestCase):
    """C12: billability of a billed charge as the governing text states it; billable when none does."""

    def test_freight_included_in_the_prices_is_not_payable(self) -> None:
        terms = GoverningTerms(
            prices=prices(), freight=FreightStatement(section_id=FREIGHT, billability=FreightBillability.INCLUDED)
        )
        result = assess(invoice((*BASE_LINES, charge(3, LineKind.FREIGHT, 4_000))), terms)
        self.assertEqual(result.code, ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE)
        self.assertEqual((result.decision, result.payable_cents), (ProposedDecision.PAY_IN_PART, 120_000))
        self.assertEqual(need_sections(result), [(NeedTopic.FREIGHT_TERMS, FREIGHT)])

    def test_freight_limit_by_the_order_value(self) -> None:
        facts = invoice((*BASE_LINES, charge(3, LineKind.FREIGHT, 4_000)))
        below = FreightStatement(
            section_id=FREIGHT, billability=FreightBillability.BILLABLE_BELOW_LIMIT, limit_cents=150_000
        )
        result = assess(facts, GoverningTerms(prices=prices(), freight=below))  # the order is worth 2,000.00
        self.assertEqual((result.code, result.payable_cents), (ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE, 120_000))
        above = below.model_copy(update={"limit_cents": 300_000})
        clean = assess(facts, GoverningTerms(prices=prices(), freight=above))
        self.assertIsNone(clean.code)
        self.assertEqual(clean.payable_cents, 124_000)
        self.assertEqual(need_sections(clean), [(NeedTopic.PRICE, B_PRICES), (NeedTopic.FREIGHT_TERMS, FREIGHT)])

    def test_a_tax_exemption_removes_the_tax_line(self) -> None:
        terms = GoverningTerms(
            prices=prices(), tax=TaxStatement(section_id=TAXES, billability=TaxBillability.NOT_BILLABLE)
        )
        result = assess(invoice((*BASE_LINES, charge(3, LineKind.TAX, 9_600))), terms)
        self.assertEqual((result.code, result.payable_cents), (ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE, 120_000))
        self.assertEqual(need_sections(result), [(NeedTopic.TAX_TERMS, TAXES)])

    def test_without_governing_text_a_charge_is_billable(self) -> None:
        result = assess(invoice((*BASE_LINES, charge(3, LineKind.TAX, 9_600))), GoverningTerms(prices=prices()))
        self.assertIsNone(result.code)
        self.assertEqual(result.payable_cents, 129_600)


class StructuredRulesTest(unittest.TestCase):
    """The baseline's structured rules still decide the classes that need no contract language."""

    def test_a_contract_price_below_the_order_price_finds_an_overcharge_that_matches_the_order(self) -> None:
        lowered = prices(
            **{
                "1000002": PriceStatement(
                    item_number=LedgerCode("1000002"),
                    section_id=B_PRICES,
                    unit=LedgerCode("EA"),
                    unit_price_cents=1_800,
                )
            }
        )
        # The order was issued after Amendment 1 took effect, so no price chain changed since: a plain order error.
        ledger = book(purchase_orders=(order(ordered_on=datetime.date(2026, 3, 20)),))
        result = assess(invoice(), GoverningTerms(prices=lowered), ledger=ledger)  # both bill 20.00
        self.assertEqual(result.code, ExceptionCode.PRICE_ABOVE_CONTRACT)
        self.assertEqual(result.route, ApprovalRoute.INDIVIDUAL_APPROVAL)
        self.assertEqual(result.payable_cents, 100_000 + 18_000)

    def test_quantity_over_a_complete_receipt_pays_the_received_quantity(self) -> None:
        ledger = book(receipts=(receipt(LINE_A, 80, "DN-1", datetime.date(2026, 3, 10)), RECEIPTS[1]))
        result = assess(invoice(), GoverningTerms(prices=prices()), ledger=ledger)
        self.assertEqual(result.code, ExceptionCode.QUANTITY_OVER_RECEIPT)
        self.assertEqual(result.payable_cents, 80_000 + 20_000)
        self.assertEqual(need_sections(result), [(NeedTopic.POLICY, None)])

    def test_no_matching_order_holds_with_the_reference_code(self) -> None:
        result = assess(invoice(po=None), GoverningTerms(prices=prices()), ledger=book(purchase_orders=()))
        self.assertEqual(
            (result.code, result.decision, result.payable_cents), (ExceptionCode.PO_REFERENCE, ProposedDecision.HOLD, 0)
        )


if __name__ == "__main__":
    unittest.main()
