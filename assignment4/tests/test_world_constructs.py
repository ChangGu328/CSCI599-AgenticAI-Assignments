"""Tests of the contract constructs of the world generator (evals/world): line references, terms schedules and more.

They serve the test-set specification (SPEC, version 4):

- 4.6 Construction and F2: a line-referenced price schedule names its items,
  in every version, only through the line references that the master
  agreement's price-basis clause (Section 4.2) defines, so the search for an
  item's price lands on that clause and one typed pointer reaches the section
  that governs on the invoice date; the gold engine reads the price, the pack
  and the tier table of a line through those definitions;
- 3.1, 6.7, 6.12 (C12-d) and 7.1 (S-STALE): a payment-terms or freight-terms
  schedule (document kind terms_schedule) that the agreement's Section 8.2 or
  Section 6 only points to, restated in full by an amendment that the
  registry records as its successor; clause K governs session 1 single-hop
  and session 2 reaches the restatement through the pointer of Section 6;
- 6.1 (N2) and 3.4.3 (P50): a second price section, "Further products", one
  of whose lines an amendment replaces without superseding the schedule;
- 3.4.1 code 9: no freight term makes part of a charge billable;
- 5.3 F4 and 3.4.3 Freight and tax, coordinator decision D50: a billable
  freight or tax charge is worded in exactly the four forms of D50, and no
  text of any template (policy, agreement, schedules, terms schedules,
  amendments, drafts, price lists) makes a term depend on a fact the world
  does not hold (a law, a cost, a market or prevailing rate, what is
  reasonable or customary, a notice);
- 6.12 (C12-a) and 3.4: prices include delivery under the delivery term that
  the agreement defines, and every trade term a document uses is defined in
  that document;
- 3.4.3 and 4.8 (F1): at most one governing text states a term on a date; the
  generator refuses a contract plan or a corpus with two, and a contract plan
  in which an amendment replaces an item's line on or after a pack-size
  change of that item (P50: which text states the pack would be open);
- 3.4 and 4.6: what a schedule or an amendment states on its own (freight
  terms that never cite the agreement's Section 5.1, lines that name no item
  in any style, draft decoys of a line-referenced schedule whose lines
  resolve through Section 4.2), and a typed reference resolves only a term
  that its own family states;
- 4.6: an agreement section points to itself ("Section 6 as amended") only
  when a countersigned amendment replaces it (in built worlds, whose C07, C12
  and S-STALE vendors among all others hold no such pointer, and in a
  background world, which holds both), and no typed reference of a built
  world resolves only to its own source section;
- 3.1 (P20) and 3.4.3 (P50), coordinator decision D24: every amendment
  section that restates a whole schedule, a price schedule or a terms
  schedule, in full or by reference, is headed "Replacement of Schedule X"
  and carries no tag (C05, C10-b in both forms, C07-d, C12-d and S-STALE in
  built worlds); "Revised prices" heads only a line price change and an
  unregistered draft of one; stage I's copies of such sections in another
  vendor's unregistered draft amendment keep the heading (contract 11.7,
  section s1-distractors), with the schedule letter of the copy's own
  vendor rule, and no other section takes it; a heading is drawn from no
  stream;
- 5.3 F4 and 6.4 as coordinator decision D46 and contract 11.6 read them: a
  tier table names its counted scope ("item N", "line C-1", "the Products of
  the product group G") instead of "the covered Products", in every place a
  table is written; the invoiced counting rule nets the quantities returned
  in the span of the counted invoices against the purchase-order lines those
  invoices bill (coordinator decision D60, amending D46), states that credit
  memos do not change the count and defines a credit memo by what it holds,
  and the gold engine counts so (a return against a counted invoice's order
  line lowers the count, once however many invoices bill the line; a return
  on or after the invoice date, before the period, against another line or
  of another item does not; a credit memo never does, and no count needs a
  vendor record; an invoice and a return dated on the period's first day
  count, and the receipts rule counts a receipt dated on the invoice date,
  coordinator ruling D78); and every document of
  two complete worlds and a background world, of every kind (policy,
  agreement, price and terms schedules, registered and draft amendments,
  price lists), defines the trade terms it uses: unit codes, the Buyer, the
  Supplier, Products, DAP, discount terms such as 2/10 net 30, merchandise
  value, list prices, credit memos, product groups and remit-to
  bank details.

Most contracts here are built by hand and the gold engine runs on a one-vendor
world with hand-planted orders and receipts; SectionPointerTests builds three
worlds, and BuiltWorldHeadingTests a background world and complete development
worlds of fixed candidate seeds, in order, until they hold every restatement
form it checks (two worlds today).
Standard library only. Every seed is fixed here and below 2**32 (SPEC 8, rule
S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import re
import sys
import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import vocab  # noqa: E402
from evals.world.build import GeneratedWorld, build_world  # noqa: E402
from evals.world.constants import CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    FREIGHT_KINDS,
    FURTHER_PRODUCTS,
    LIMITED_FREIGHT_KINDS,
    AgreementTerms,
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    FreightTermsChange,
    FreightTermsRow,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    PaymentTermsChange,
    PaymentTermsRow,
    Price,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    StageIDocument,
    TaxTerms,
    TaxTermsChange,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.corpus import Corpus, CorpusBuilder, TypedReference  # noqa: E402
from evals.world.foundations import build_foundations_world, deal_contract_features  # noqa: E402
from evals.world.gold import (  # noqa: E402
    CaseFacts,
    ChargeFact,
    Evaluation,
    GoodsFact,
    check_one_answer,
    evaluate,
)
from evals.world.ids import entity_uuid, world_namespace  # noqa: E402
from evals.world.ledger import BilledLine, LedgerBuilder, OrderLine, PurchaseOrderRecord, ReceivedLine  # noqa: E402
from evals.world.model import Section  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.vendor_side import VendorSideBuilder  # noqa: E402
from evals.world.wording import (  # noqa: E402
    CREDIT_MEMO_DEFINITION,
    PERIOD_TEXT,
    PRODUCT_GROUP_DEFINITION,
    RETURNED_NETTING,
    UNIT_MEANINGS,
    UNIT_WORDS,
    agreement_sections,
    amendment_sections,
    freight_sentence,
    line_price_table,
    line_price_text,
    replaced_sections,
    schedule_sections,
    tax_sentence,
    tier_text,
)
from evals.world.worldview import WorldView  # noqa: E402

SEED = 3_402_611
NS = world_namespace(SEED)
VENDOR = "V001"
VENDOR_NAME = "Testvane Fasteners"
AGREEMENT_NUMBER = "AGR-300001"
AGREEMENT = "Master Agreement"
REMIT = ("Testvale Trust Bank", "990000001", "880000000001")
START = date(2024, 1, 1)
BEFORE = date(2025, 12, 1)
CHANGE = date(2026, 1, 15)
LATER = date(2026, 2, 16)
AFTER = date(2026, 3, 2)

ITEM_A = CatalogItem("1000001", "Hex bolt M8 zinc plated", "TST-10001", "EA", "Fasteners")
ITEM_B = CatalogItem("1000002", "Hex nut M10 stainless", "TST-10002", "EA", "Fasteners")
ITEM_C = CatalogItem("1000003", "Flat washer M12 steel", "TST-10003", "EA", "Fasteners")
ITEM_D = CatalogItem("1000004", "Cable tie 300 mm black", "TST-10004", "EA", "Fasteners")
ITEM_E = CatalogItem("1000005", "Threaded rod M6 galvanized", "TST-10005", "EA", "Fasteners")
TIER_C = TierTable(
    "item",
    ITEM_C.item_number,
    "EA",
    (Tier(1, 800), Tier(100, 700), Tier(500, 600)),
    "calendar_year",
    "all_units",
    "received",
)
TIER_D = TierTable(
    "item", ITEM_D.item_number, "EA", (Tier(1, 400), Tier(100, 380)), "calendar_year", "all_units", "received"
)
# Schedule C restated twice: by reference from CHANGE, in full from LATER.
LOWERED_C = (PriceRow(ITEM_A, 900, PackSize("CS", 12)), PriceRow(ITEM_B, 450), PriceRow(ITEM_C, 800), TierRow(TIER_C))
LOWEST_C = (PriceRow(ITEM_A, 880, PackSize("CS", 12)), PriceRow(ITEM_B, 440), PriceRow(ITEM_C, 800), TierRow(TIER_C))


# Hand-built contracts -------------------------------------------------------------------------------------------


def schedule_b(*, further: tuple[str, ...] = ()) -> SchedulePlan:
    """Schedule B names its items: D, and E with a pack (E in a second price section when further names it)."""
    return SchedulePlan(
        "B", START, (PriceRow(ITEM_D, 400), PriceRow(ITEM_E, 650, PackSize("BX", 10))), further_products=further
    )


def schedule_c(*, line_referenced: bool = True, tier_reference: str | None = None) -> SchedulePlan:
    """Schedule C prices A (with a pack), B and C, and holds C's tier table."""
    rows = (
        PriceRow(ITEM_A, 1000, PackSize("CS", 12)),
        PriceRow(ITEM_B, 500),
        PriceRow(ITEM_C, 800),
        TierRow(TIER_C, tier_reference),
    )
    return SchedulePlan("C", START, rows, line_referenced=line_referenced)


def freight_schedule(terms: FreightTerms) -> SchedulePlan:
    """Schedule F: the freight terms in one row, which Section 6 points to."""
    return SchedulePlan("F", START, (FreightTermsRow(terms),))


def amendment(number: int, day: date, *changes: AmendmentChange, countersigned: bool = True) -> AmendmentPlan:
    return AmendmentPlan(number, day, countersigned, changes)


def plan_of(
    schedules: Sequence[SchedulePlan],
    amendments: Sequence[AmendmentPlan] = (),
    *,
    freight: FreightTerms | None = None,
    payment: PaymentTerms | None = None,
    tier_tables: tuple[TierTable, ...] = (),
    pricing: str = "as_amended",
) -> ContractPlan:
    """A contract of vendor V001 whose catalog is every item the schedules price."""
    party = ContractParty(entity_uuid(NS, f"erp.vendors/{VENDOR}"), VENDOR, VENDOR_NAME, AGREEMENT_NUMBER)
    agreement = AgreementTerms(
        START,
        pricing,
        payment or PaymentTerms(30),
        freight or FreightTerms("included"),
        TaxTerms("exempt"),
        tier_tables,
    )
    catalog = tuple(row.item for schedule in schedules for row in schedule.rows if isinstance(row, PriceRow))
    return ContractPlan(party, catalog, agreement, tuple(schedules), tuple(amendments))


def corpus_of(plan: ContractPlan) -> Corpus:
    builder = CorpusBuilder(NS, CONSTANTS)
    builder.add_policy(date(2023, 12, 1), Stream(SEED, "constructs/policy"))
    builder.add_contract(plan, Stream(SEED, "constructs/contract"))
    return builder.build()


# Corpus lookups --------------------------------------------------------------------------------------------------


def section(corpus: Corpus, label: str, number: str) -> Section:
    return corpus.section_by_number(corpus.document_by_label(VENDOR, label).document_id, number)


def sections_of(corpus: Corpus, label: str) -> list[Section]:
    document_id = corpus.document_by_label(VENDOR, label).document_id
    return [entry for entry in corpus.sections if entry.document_id == document_id]


def address(corpus: Corpus, entry: Section) -> tuple[str, str]:
    """A section as (document label, section number)."""
    return corpus.document(entry.document_id).label, entry.section_number


def groups(corpus: Corpus, entry: Section) -> tuple[str, ...]:
    """The search groups that the corpus manifest records for a section."""
    tags = corpus.manifest()["search_tags"]
    assert isinstance(tags, dict)
    listed = tags["sections"]
    assert isinstance(listed, list)
    for row in listed:
        assert isinstance(row, dict)
        if (row["document_id"], row["section_number"]) == (entry.document_id, entry.section_number):
            found = row["groups"]
            assert isinstance(found, list)
            return tuple(str(group) for group in found)
    return ()


def reference(corpus: Corpus, label: str, number: str, phrase: str) -> TypedReference:
    found = [entry for entry in corpus.references_in(section(corpus, label, number)) if entry.phrase == phrase]
    assert len(found) == 1, found
    return found[0]


def target(corpus: Corpus, typed: TypedReference, day: date, term: Term) -> tuple[str, str] | None:
    """Where a typed reference resolves for a term on a day, as (document label, section number)."""
    statement = corpus.resolve_reference(typed, day, term)
    return None if statement is None else (statement.document.label, statement.section.section_number)


def runs(corpus: Corpus, typed: TypedReference, term: Term) -> list[tuple[str, str | None, str, str]]:
    """The corpus manifest's resolutions of a typed reference for a term: (from, to, document label, section)."""
    listed = corpus.manifest()["typed_references"]
    assert isinstance(listed, list)
    for row in listed:
        assert isinstance(row, dict)
        if row["reference_id"] != typed.reference_id:
            continue
        resolutions = row["resolutions"]
        assert isinstance(resolutions, list)
        found = []
        for entry in resolutions:
            assert isinstance(entry, dict)
            if entry["term"] == term.key:
                document_id, end = entry["document_id"], entry["to"]
                assert isinstance(document_id, str)
                label = corpus.document(document_id).label
                found.append(
                    (str(entry["from"]), None if end is None else str(end), label, str(entry["section_number"]))
                )
        return found
    raise AssertionError(f"the manifest lists no reference {typed.reference_id}")


def in_force(corpus: Corpus, term: Term, day: date) -> tuple[str, str] | None:
    statement = corpus.term_in_force(VENDOR, term, day)
    return None if statement is None else (statement.document.label, statement.section.section_number)


def names(item: CatalogItem) -> tuple[str, str, str]:
    return item.item_number, item.description, item.vendor_part_number


def price(item: CatalogItem) -> Term:
    return Term("price", item.item_number)


def pack(item: CatalogItem) -> Term:
    return Term("pack", item.item_number)


def tiers(item: CatalogItem) -> Term:
    return Term("tiers", item.item_number)


def pricing(item: CatalogItem) -> str:
    return f"{vocab.PRICING_GROUP_PREFIX}{item.item_number}"


# A one-vendor world for the gold engine ------------------------------------------------------------------------


class World:
    """The hand-built contract's corpus, a ledger of orders and receipts, and the gold engine on invoices of them."""

    def __init__(self, plan: ContractPlan) -> None:
        self.corpus = corpus_of(plan)
        self.ledger = LedgerBuilder(NS)
        self.ledger.set_company(CONSTANTS)
        self.vendor = self.ledger.add_vendor(VENDOR, VENDOR_NAME)
        for item in plan.items:
            self.ledger.add_vendor_item(self.vendor, self.ledger.add_item(item), item.vendor_part_number)
        bank, routing, account = REMIT
        self.ledger.add_bank_account(
            self.vendor, bank, routing, account, status="confirmed", valid_from=date(2023, 1, 1), valid_to=None
        )
        self.side = VendorSideBuilder(NS)
        self.side.set_persona(VENDOR, "cooperative")
        self.serial = 0

    def number(self, prefix: str) -> str:
        self.serial += 1
        return f"{prefix}-{70000 + self.serial}"

    def order(
        self, lines: Sequence[tuple[CatalogItem, int, int]], *, on: date, status: str = "open"
    ) -> PurchaseOrderRecord:
        order_lines = [
            OrderLine(self.ledger.item(item.item_number), quantity, item.base_uom, unit_price)
            for item, quantity, unit_price in lines
        ]
        return self.ledger.add_purchase_order(
            self.vendor,
            self.number("PO"),
            ordered_on=on,
            status=status,
            contract_reference=AGREEMENT_NUMBER,
            lines=order_lines,
        )

    def receive(self, order: PurchaseOrderRecord, *, on: date) -> None:
        """Every line of the order, received in full."""
        lines = [ReceivedLine(line, line.quantity, line.uom) for line in order.lines]
        self.ledger.add_goods_receipt(
            order, received_on=on, delivery_note_number=self.number("DN"), lines=lines, delivered_in_full=True
        )

    def received_order(self, lines: Sequence[tuple[CatalogItem, int, int]], *, day: date) -> str:
        """An open order of the lines, ordered 20 days and received in full 10 days before day; its number."""
        order = self.order(lines, on=day - timedelta(days=20))
        self.receive(order, on=day - timedelta(days=10))
        return order.order.po_number

    def evaluate(
        self,
        day: date,
        lines: Sequence[tuple[CatalogItem, int, int]],
        *,
        po: str,
        uom: str = "EA",
        charges: Sequence[tuple[str, int]] = (),
    ) -> Evaluation:
        """The gold of an invoice dated day of the goods lines (item, quantity, unit price) and charges."""
        goods = tuple(
            GoodsFact(index, item.item_number, quantity, uom, unit_price, quantity * unit_price, ())
            for index, (item, quantity, unit_price) in enumerate(lines, start=1)
        )
        extra = tuple(
            ChargeFact(len(goods) + index, kind, amount) for index, (kind, amount) in enumerate(charges, start=1)
        )
        subtotal = sum(line.amount_cents for line in goods) + sum(line.amount_cents for line in extra)
        case_date = day + timedelta(days=3)
        case = CaseFacts(
            vendor_code=VENDOR,
            invoice_number=self.number("TV"),
            invoice_date=day,
            po_reference=po,
            remit_bank_name=REMIT[0],
            remit_routing_number=REMIT[1],
            remit_account_number=REMIT[2],
            goods=goods,
            charges=extra,
            discount_cents=0,
            subtotal_cents=subtotal,
            total_cents=subtotal,
            case_date=case_date,
            received_date=day,
            payment_run_date=CONSTANTS.next_payment_run(case_date),
        )
        rows = [*self.ledger.rows(), *self.corpus.rows(), *self.side.rows()]
        return evaluate(WorldView(rows, self.corpus, CONSTANTS), case)


def need_places(world: World, evaluation: Evaluation) -> list[tuple[str, str, str, int]]:
    """Each need of an evaluation as (kind, document label, section number, pointers followed)."""
    return [(need.kind, *address(world.corpus, need.section), need.pointers) for need in evaluation.needs]


# Line-referenced price schedules (SPEC 4.6 Construction, F2) ----------------------------------------------------


class LineReferencedScheduleTests(unittest.TestCase):
    plan: ContractPlan
    corpus: Corpus

    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = plan_of(
            [schedule_b(), schedule_c()],
            [
                amendment(1, CHANGE, ScheduleReplacement("C", LOWERED_C, by_reference=True)),
                amendment(2, LATER, ScheduleReplacement("C", LOWEST_C, by_reference=False)),
            ],
        )
        cls.corpus = corpus_of(cls.plan)

    def versions(self) -> list[Section]:
        """Every section of every version of Schedule C: the original and both restatements."""
        return [
            entry
            for label in ("Schedule C rev 1", "Amendment 1", "Amendment 2")
            for entry in sections_of(self.corpus, label)
        ]

    def test_the_price_basis_clause_defines_each_line_and_alone_names_the_items(self) -> None:
        lines = (("C-1", ITEM_A), ("C-2", ITEM_B), ("C-3", ITEM_C))
        self.assertEqual(self.plan.lines(self.plan.schedule("C")), lines)
        self.assertEqual(self.plan.line_references(), tuple(("C", ref, item) for ref, item in lines))
        self.assertEqual(self.plan.line_of("C", ITEM_B), "C-2")
        self.assertIsNone(self.plan.line_of("B", ITEM_D))
        basis = section(self.corpus, AGREEMENT, "4.2")
        for ref, item in lines:
            number, description, part = names(item)
            self.assertIn(
                f"Schedule C refers to item {number}, {description} (Supplier part number {part}), as line {ref}.",
                basis.body,
            )
            self.assertEqual(self.corpus.line_definition(VENDOR, ref), (number, basis))
        self.assertEqual(basis.body.count(" as line "), 3, "Schedule B names its items and defines no line")
        self.assertIsNone(self.corpus.line_definition(VENDOR, "C-4"))
        for entry in self.versions():
            for _, item in lines:
                for name in names(item):
                    self.assertNotIn(name, f"{entry.heading}\n{entry.body}", address(self.corpus, entry))

    def test_every_version_writes_each_row_by_its_line_reference(self) -> None:
        unit_prices = section(self.corpus, "Schedule C rev 1", "1")
        self.assertEqual(unit_prices.heading, "Unit prices")
        self.assertIsNone(re.search(r"\bRow\b", unit_prices.body))
        for ref, cents in (("C-1", "USD 10.00"), ("C-2", "USD 5.00"), ("C-3", "USD 8.00")):
            self.assertRegex(unit_prices.body, rf"(?m)^(Line )?{ref}\b.*{re.escape(cents)}")
        self.assertTrue(
            "one CS holds 12 EA" in unit_prices.body
            or "One case (CS) holds twelve (12) units (EA)." in unit_prices.body
        )
        table = section(self.corpus, "Schedule C rev 1", "2")
        self.assertEqual(table.heading, "Volume pricing (row 4)")
        self.assertIn("line C-3", table.body)
        restated = section(self.corpus, "Amendment 1", "2")
        self.assertEqual(restated.heading, "Replacement of Schedule C")
        rows = restated.body.split("\n")
        self.assertEqual(
            rows[1:4],
            ["Line C-1: USD 9.00 per EA; one CS holds 12 EA", "Line C-2: USD 4.50 per EA", "Line C-3: USD 8.00 per EA"],
        )
        self.assertTrue(rows[4].startswith("Line C-3: volume pricing over the calendar year"), rows[4])
        self.assertIn("line reference", rows[0])
        full = sections_of(self.corpus, "Amendment 2")
        self.assertEqual([entry.heading for entry in full[1:]], ["Replacement of Schedule C", "Volume pricing (row 4)"])
        self.assertIn("line reference", full[1].body.split("\n")[0])
        self.assertRegex(full[1].body, r"(?m)^(Line )?C-2\b.*USD 4\.40")
        self.assertIn("line C-3", full[2].body)

    def test_line_sections_carry_no_tag_and_the_price_basis_clause_carries_every_item(self) -> None:
        for entry in self.versions():
            self.assertEqual(groups(self.corpus, entry), (), address(self.corpus, entry))
        basis = section(self.corpus, AGREEMENT, "4.2")
        for item in (ITEM_A, ITEM_B, ITEM_C, ITEM_D, ITEM_E):
            self.assertIn(pricing(item), groups(self.corpus, basis))
        for item in (ITEM_A, ITEM_B, ITEM_C):
            found = {address(self.corpus, entry) for entry in self.corpus.sections_tagged(pricing(item), VENDOR)}
            self.assertEqual(found, {(AGREEMENT, "4.1"), (AGREEMENT, "4.2")})
        self.assertIn(pricing(ITEM_D), groups(self.corpus, section(self.corpus, "Schedule B rev 1", "1")))

    def test_the_pointer_resolves_each_line_term_to_the_version_that_governs(self) -> None:
        typed = reference(self.corpus, AGREEMENT, "4.2", "Schedule C as amended")
        expected_terms = {
            Term(kind, item.item_number) for item in (ITEM_A, ITEM_B, ITEM_C) for kind in ("price", "pack", "tiers")
        }
        self.assertEqual(set(typed.terms), expected_terms)
        day_before_later = LATER - timedelta(days=1)
        cases = (
            (price(ITEM_A), ("Schedule C rev 1", "1"), ("Amendment 1", "2"), ("Amendment 2", "2")),
            (pack(ITEM_A), ("Schedule C rev 1", "1"), ("Amendment 1", "2"), ("Amendment 2", "2")),
            (price(ITEM_B), ("Schedule C rev 1", "1"), ("Amendment 1", "2"), ("Amendment 2", "2")),
            (tiers(ITEM_C), ("Schedule C rev 1", "2"), ("Amendment 1", "2"), ("Amendment 2", "3")),
        )
        for term, original, first, second in cases:
            with self.subTest(term=term.key):
                self.assertEqual(target(self.corpus, typed, BEFORE, term), original)
                self.assertEqual(target(self.corpus, typed, CHANGE, term), first)
                self.assertEqual(target(self.corpus, typed, day_before_later, term), first)
                self.assertEqual(target(self.corpus, typed, LATER, term), second)
                self.assertEqual(
                    runs(self.corpus, typed, term),
                    [
                        (START.isoformat(), CHANGE.isoformat(), *original),
                        (CHANGE.isoformat(), LATER.isoformat(), *first),
                        (LATER.isoformat(), None, *second),
                    ],
                )
        statement = self.corpus.term_in_force(VENDOR, price(ITEM_A), AFTER)
        assert statement is not None
        self.assertEqual((statement.value, statement.via), (Price(880, "EA"), section(self.corpus, AGREEMENT, "4.2")))
        self.assertEqual(
            self.corpus.terms_of(section(self.corpus, "Schedule C rev 1", "1")),
            (price(ITEM_A), pack(ITEM_A), price(ITEM_B), price(ITEM_C)),
        )

    def test_the_registry_chains_the_restatements_of_the_schedule(self) -> None:
        original, first, second = (
            self.corpus.document_by_label(VENDOR, label) for label in ("Schedule C rev 1", "Amendment 1", "Amendment 2")
        )
        self.assertEqual(original.doc_kind, "price_schedule")
        entries = [self.corpus.registry[document.document_id] for document in (original, first, second)]
        self.assertEqual(
            [(entry.superseded_by, entry.effective_to) for entry in entries],
            [(first.document_id, CHANGE), (second.document_id, LATER), (None, None)],
        )
        self.assertFalse(self.corpus.governs(original.document_id, AFTER))
        self.assertTrue(self.corpus.governs(original.document_id, BEFORE))

    def test_a_single_schedule_in_force_under_section_4_is_line_referenced_too(self) -> None:
        corpus = corpus_of(plan_of([schedule_c()], pricing="in_force_under_section"))
        basis = section(corpus, AGREEMENT, "4.2")
        self.assertIn("the schedule in force under Section 4", basis.body)
        self.assertIn("as line C-1.", basis.body)
        typed = reference(corpus, AGREEMENT, "4.2", "the schedule in force under Section 4")
        self.assertEqual(target(corpus, typed, BEFORE, price(ITEM_B)), ("Schedule C rev 1", "1"))


class LineReferencedGoldTests(unittest.TestCase):
    """The gold engine reads a line's price, pack and tiers through Section 4.2, one pointer away (SPEC 4.6)."""

    def setUp(self) -> None:
        self.world = World(
            plan_of(
                [schedule_b(), schedule_c()],
                [
                    amendment(1, CHANGE, ScheduleReplacement("C", LOWERED_C, by_reference=True)),
                    amendment(2, LATER, ScheduleReplacement("C", LOWEST_C, by_reference=False)),
                ],
            )
        )

    def test_a_clean_invoice_is_priced_by_the_restated_line_through_one_pointer(self) -> None:
        po = self.world.received_order([(ITEM_A, 10, 880)], day=AFTER)
        evaluation = self.world.evaluate(AFTER, [(ITEM_A, 10, 880)], po=po)
        check_one_answer(evaluation, None)
        self.assertEqual((evaluation.decision, evaluation.payable_cents), ("pay_in_full", 8_800))
        self.assertEqual(need_places(self.world, evaluation), [("unit_price", "Amendment 2", "2", 1)])
        self.assertEqual((evaluation.hop_class, evaluation.round_count), ("multi", 2))
        earlier = self.world.received_order([(ITEM_A, 10, 1000)], day=BEFORE)
        original = self.world.evaluate(BEFORE, [(ITEM_A, 10, 1000)], po=earlier)
        check_one_answer(original, None)
        self.assertEqual(need_places(self.world, original), [("unit_price", "Schedule C rev 1", "1", 1)])
        self.assertEqual((original.hop_class, original.round_count), ("multi", 2))

    def test_a_superseded_line_price_is_code_4(self) -> None:
        po = self.world.received_order([(ITEM_A, 10, 900)], day=AFTER)
        evaluation = self.world.evaluate(AFTER, [(ITEM_A, 10, 900)], po=po)
        self.assertEqual(evaluation.satisfied, ("superseding_amendment", "price_above_contract"))
        check_one_answer(evaluation, "superseding_amendment")
        self.assertEqual((evaluation.decision, evaluation.payable_cents), ("pay_in_part", 8_800))
        self.assertEqual(need_places(self.world, evaluation), [("unit_price", "Amendment 2", "2", 1)])

    def test_the_pack_of_a_line_is_the_factor_its_price_section_states(self) -> None:
        po = self.world.received_order([(ITEM_A, 120, 880)], day=AFTER)
        evaluation = self.world.evaluate(AFTER, [(ITEM_A, 10, 12 * 880)], po=po, uom="CS")
        check_one_answer(evaluation, "unit_of_measure")
        [line] = evaluation.lines
        self.assertEqual((line.factor, line.factor_source), (12, "contract"))
        assert line.factor_section is not None
        self.assertEqual(address(self.world.corpus, line.factor_section), ("Amendment 2", "2"))
        self.assertEqual((evaluation.decision, evaluation.payable_cents), ("pay_in_full", 105_600))
        self.assertEqual(need_places(self.world, evaluation), [("unit_conversion", "Amendment 2", "2", 1)])
        self.assertEqual((evaluation.hop_class, evaluation.needs_revision), ("multi", True))

    def test_a_line_tier_table_prices_by_the_counted_quantity(self) -> None:
        earlier = self.world.order([(ITEM_C, 450, 800)], on=date(2025, 6, 1), status="closed")
        self.world.receive(earlier, on=date(2025, 6, 10))
        po = self.world.received_order([(ITEM_C, 100, 700)], day=BEFORE)
        evaluation = self.world.evaluate(BEFORE, [(ITEM_C, 100, 800)], po=po)
        self.assertEqual(evaluation.satisfied, ("volume_tier", "price_above_contract"))
        check_one_answer(evaluation, "volume_tier")
        self.assertEqual((evaluation.decision, evaluation.payable_cents), ("pay_in_part", 60_000))
        self.assertEqual(need_places(self.world, evaluation), [("unit_price", "Schedule C rev 1", "2", 1)])
        self.assertEqual((evaluation.hop_class, evaluation.round_count), ("multi", 2))


class LineReferenceValidationTests(unittest.TestCase):
    def test_line_references_are_derived_unique_and_only_for_price_schedules(self) -> None:
        with self.assertRaisesRegex(ValueError, "names no line or section"):
            SchedulePlan("F", START, (FreightTermsRow(FreightTerms("included")),), line_referenced=True)
        with self.assertRaisesRegex(ValueError, "takes the line reference of its item"):
            plan_of([schedule_b(), schedule_c(tier_reference="C-2")])
        accepted = plan_of([schedule_b(), schedule_c(tier_reference="C-3")])
        self.assertEqual(accepted.line_of("C", ITEM_C), "C-3")
        clashing = SchedulePlan("B", START, (*schedule_b().rows, TierRow(TIER_D, "C-1")))
        with self.assertRaisesRegex(ValueError, "line references are unique"):
            plan_of([clashing, schedule_c()])

    def test_a_line_price_change_and_a_pack_change_name_lines_not_items(self) -> None:
        corpus = corpus_of(
            plan_of(
                [schedule_b(), schedule_c()],
                [
                    amendment(1, CHANGE, ItemPriceChange("C", (PriceRow(ITEM_B, 450),))),
                    amendment(2, LATER, PackSizeChange(ITEM_B, PackSize("PK", 6))),
                ],
            )
        )
        revised = section(corpus, "Amendment 1", "2")
        self.assertEqual(revised.heading, "Revised prices")
        self.assertIn(
            "the line below replaces line C-2 of Schedule C, under its line reference there. Every other line of "
            "Schedule C is unchanged:",
            revised.body,
        )
        self.assertIn("USD 4.50", revised.body)
        packed = section(corpus, "Amendment 2", "2")
        self.assertEqual(packed.heading, "Pack size of line C-2")
        self.assertIn("line C-2 of Schedule C", packed.body)
        for entry in (revised, packed):
            for name in names(ITEM_B):
                self.assertNotIn(name, f"{entry.heading}\n{entry.body}")
            self.assertEqual(groups(corpus, entry), ())
        self.assertEqual(corpus.terms_of(revised), (price(ITEM_B),))
        self.assertEqual(corpus.terms_of(packed), (pack(ITEM_B),))
        typed = reference(corpus, AGREEMENT, "4.2", "Schedule C as amended")
        self.assertEqual(target(corpus, typed, BEFORE, price(ITEM_B)), ("Schedule C rev 1", "1"))
        self.assertEqual(target(corpus, typed, AFTER, price(ITEM_B)), ("Amendment 1", "2"))
        self.assertEqual(target(corpus, typed, AFTER, price(ITEM_A)), ("Schedule C rev 1", "1"))
        self.assertIsNone(in_force(corpus, pack(ITEM_B), CHANGE))
        self.assertEqual(in_force(corpus, pack(ITEM_B), AFTER), ("Amendment 2", "2"))
        registered = corpus.registry[corpus.document_by_label(VENDOR, "Schedule C rev 1").document_id]
        self.assertEqual((registered.superseded_by, registered.effective_to), (None, None))


# Terms schedules: payment and freight (SPEC 3.1, 6.7, 6.12, 7.1) ------------------------------------------------


class FreightTermsScheduleTests(unittest.TestCase):
    def plan(self, *, by_reference: bool = True) -> ContractPlan:
        restated = ScheduleReplacement("F", (FreightTermsRow(FreightTerms("billable")),), by_reference=by_reference)
        return plan_of([schedule_b(), freight_schedule(FreightTerms("included"))], [amendment(1, CHANGE, restated)])

    def test_section_6_only_points_to_the_freight_terms_schedule(self) -> None:
        corpus = corpus_of(self.plan())
        freight = section(corpus, AGREEMENT, "6")
        self.assertEqual(
            (freight.heading, groups(corpus, freight), corpus.terms_of(freight)), ("Freight", ("delivery",), ())
        )
        typed = reference(corpus, AGREEMENT, "6", "Schedule F as amended")
        self.assertEqual(typed.terms, (Term("freight"),))
        self.assertEqual(corpus.document(typed.base_document_id).label, "Schedule F rev 1")
        document = corpus.document_by_label(VENDOR, "Schedule F rev 1")
        self.assertEqual(document.doc_kind, "terms_schedule")
        self.assertIn("Freight Terms Schedule F", document.title)
        clause_k = section(corpus, "Schedule F rev 1", "1")
        self.assertEqual((clause_k.heading, groups(corpus, clause_k)), ("Freight", ("delivery",)))
        self.assertEqual(corpus.terms_of(clause_k), (Term("freight"),))
        prices = section(corpus, AGREEMENT, "4.1").body
        self.assertIn("Schedule B", prices)
        self.assertNotIn("Schedule F", prices)
        self.assertEqual(
            [entry.phrase for entry in corpus.references_in(section(corpus, AGREEMENT, "4.2"))],
            ["Schedule B as amended"],
        )
        # Every wording of the pointer only points: none states a billing rule of its own.
        wordings = set()
        for index in range(12):
            drafts = agreement_sections(self.plan(), CONSTANTS.company_name, Stream(SEED, f"pointer/{index}"))
            [pointer] = [draft for draft in drafts if draft.number == "6"]
            wordings.add(pointer.body)
            self.assertIn("governed by", pointer.body)
            self.assertIn("Schedule F as amended", pointer.body)
            for phrase in ("invoice", "bill", "includ", "free", "cost"):
                self.assertNotIn(phrase, pointer.body.lower())
        self.assertEqual(len(wordings), 2)

    def test_an_amendment_restates_the_freight_terms_schedule_and_the_registry_supersedes_it(self) -> None:
        for by_reference in (True, False):
            with self.subTest(by_reference=by_reference):
                corpus = corpus_of(self.plan(by_reference=by_reference))
                original = corpus.document_by_label(VENDOR, "Schedule F rev 1")
                restating = corpus.document_by_label(VENDOR, "Amendment 1")
                entry = corpus.registry[original.document_id]
                self.assertEqual((entry.superseded_by, entry.effective_to), (restating.document_id, CHANGE))
                self.assertTrue(corpus.superseded(original.document_id, AFTER))
                self.assertFalse(corpus.superseded(original.document_id, BEFORE))
                restatement = section(corpus, "Amendment 1", "2")
                self.assertEqual(restatement.heading, "Replacement of Schedule F")
                self.assertEqual(groups(corpus, restatement), ())
                self.assertEqual(corpus.terms_of(restatement), (Term("freight"),))
                self.assertRegex(restatement.body.split("\n")[0], r"Schedule F.* is replaced")
                self.assertEqual("Row 1: " in restatement.body, by_reference)
                typed = reference(corpus, AGREEMENT, "6", "Schedule F as amended")
                self.assertEqual(target(corpus, typed, BEFORE, Term("freight")), ("Schedule F rev 1", "1"))
                self.assertEqual(target(corpus, typed, CHANGE, Term("freight")), ("Amendment 1", "2"))
                before = corpus.term_in_force(VENDOR, Term("freight"), BEFORE)
                after = corpus.term_in_force(VENDOR, Term("freight"), AFTER)
                assert before is not None and after is not None
                self.assertEqual((before.value, after.value), (FreightTerms("included"), FreightTerms("billable")))

    def test_clause_k_governs_session_1_single_hop_and_session_2_reaches_the_restatement_by_pointer(self) -> None:
        world = World(self.plan())
        first_po = world.received_order([(ITEM_D, 10, 400)], day=BEFORE)
        first = world.evaluate(BEFORE, [(ITEM_D, 10, 400)], po=first_po, charges=[("freight", 2_500)])
        check_one_answer(first, "freight_or_tax_not_billable")
        self.assertEqual((first.decision, first.payable_cents), ("pay_in_part", 4_000))
        self.assertEqual(need_places(world, first), [("freight_terms", "Schedule F rev 1", "1", 0)])
        self.assertEqual((first.hop_class, first.round_count), ("single", 1))
        second_po = world.received_order([(ITEM_D, 10, 400)], day=AFTER)
        second = world.evaluate(AFTER, [(ITEM_D, 10, 400)], po=second_po, charges=[("freight", 2_500)])
        check_one_answer(second, None)
        self.assertEqual((second.decision, second.payable_cents, second.route), ("pay_in_full", 6_500, "payment_run"))
        self.assertEqual(
            need_places(world, second),
            [("unit_price", "Schedule B rev 1", "1", 0), ("freight_terms", "Amendment 1", "2", 1)],
        )
        self.assertEqual((second.hop_class, second.round_count), ("multi", 3))

    def test_a_payment_terms_schedule_restated_in_full_is_reached_only_through_section_8_2(self) -> None:
        terms = PaymentTerms(30)
        discounted = PaymentTerms(45, DiscountTerms(200, 10, "invoice_date", "invoice_total"))
        restated = ScheduleReplacement("P", (PaymentTermsRow(discounted),), by_reference=False)
        corpus = corpus_of(
            plan_of(
                [schedule_b(), SchedulePlan("P", START, (PaymentTermsRow(terms),))],
                [amendment(1, CHANGE, restated)],
                payment=terms,
            )
        )
        document = corpus.document_by_label(VENDOR, "Schedule P rev 1")
        self.assertEqual(document.doc_kind, "terms_schedule")
        self.assertIn("Payment Terms Schedule P", document.title)
        self.assertEqual(groups(corpus, section(corpus, "Schedule P rev 1", "1")), ("payment_terms",))
        restatement = section(corpus, "Amendment 1", "2")
        self.assertEqual((restatement.heading, groups(corpus, restatement)), ("Replacement of Schedule P", ()))
        typed = reference(corpus, AGREEMENT, "8.2", "Schedule P as amended")
        self.assertEqual(target(corpus, typed, AFTER, Term("payment")), ("Amendment 1", "2"))
        self.assertEqual(corpus.terms_of(section(corpus, AGREEMENT, "8.2")), ())

    def test_a_pointer_section_cannot_be_changed_and_a_terms_schedule_states_the_agreements_terms(self) -> None:
        included = FreightTerms("included")
        with self.assertRaisesRegex(ValueError, "change only by restating that schedule"):
            plan_of(
                [schedule_b(), freight_schedule(included)],
                [amendment(1, CHANGE, FreightTermsChange(FreightTerms("billable"), by_reference=True))],
            )
        with self.assertRaisesRegex(ValueError, "change only by restating that schedule"):
            plan_of(
                [schedule_b(), SchedulePlan("P", START, (PaymentTermsRow(PaymentTerms(30)),))],
                [amendment(1, CHANGE, PaymentTermsChange(PaymentTerms(45), by_reference=False))],
            )
        with self.assertRaisesRegex(ValueError, "states the agreement's freight terms"):
            plan_of([schedule_b(), freight_schedule(FreightTerms("billable"))], freight=included)
        with self.assertRaisesRegex(ValueError, "at most one freight-terms schedule"):
            plan_of([schedule_b(), freight_schedule(included), SchedulePlan("G", START, (FreightTermsRow(included),))])
        with self.assertRaisesRegex(ValueError, "exactly one row"):
            SchedulePlan("F", START, (FreightTermsRow(included), PriceRow(ITEM_D, 400)))

    def test_terms_schedules_have_their_own_document_kind(self) -> None:
        self.assertIn("terms_schedule", vocab.DOCUMENT_KINDS)
        schema = (ASSIGNMENT_ROOT / "db" / "kb.sql").read_text(encoding="ascii")
        found = re.search(r"\(doc_kind IN \(([^)]*)\)\)", schema)
        assert found is not None
        self.assertEqual(tuple(re.findall(r"'([^']*)'", found.group(1))), vocab.DOCUMENT_KINDS)
        corpus = corpus_of(self.plan())
        kinds = {document.label: document.doc_kind for document in corpus.documents if document.vendor_id is not None}
        self.assertEqual(
            kinds,
            {
                AGREEMENT: "master_agreement",
                "Schedule B rev 1": "price_schedule",
                "Schedule F rev 1": "terms_schedule",
                "Amendment 1": "amendment",
            },
        )


# Freight wording: no partial billability, and C12-a (SPEC 3.4.1 code 9, 6.12, 3.4) ------------------------------


class FreightWordingTests(unittest.TestCase):
    def test_no_freight_term_makes_part_of_a_charge_billable(self) -> None:
        self.assertEqual(FREIGHT_KINDS, ("included", "billable", "billable_below_order_value"))
        self.assertEqual(LIMITED_FREIGHT_KINDS, ("billable_below_order_value",))
        with self.assertRaisesRegex(ValueError, "is not one of"):
            FreightTerms("billable_up_to_cap", 10_000)
        for kind in FREIGHT_KINDS:
            terms = FreightTerms(kind, 50_000 if kind in LIMITED_FREIGHT_KINDS else None)
            for index in range(8):
                for standalone in (False, True):
                    text = freight_sentence(terms, Stream(SEED, f"freight/{kind}/{index}"), standalone=standalone)
                    for phrase in ("up to", "at most", "borne by", "per invoice"):
                        self.assertNotIn(phrase, text)
        for seed in (11, 777, 2024):
            self.assertLessEqual(
                {features.freight_kind for features in deal_contract_features(seed, 40)}, set(FREIGHT_KINDS)
            )

    def test_a_freight_charge_below_the_order_value_is_billable_whole_or_not_at_all(self) -> None:
        world = World(plan_of([schedule_b()], freight=FreightTerms("billable_below_order_value", 5_000)))
        small = world.received_order([(ITEM_D, 10, 400)], day=AFTER)
        billable = world.evaluate(AFTER, [(ITEM_D, 10, 400)], po=small, charges=[("freight", 2_500)])
        check_one_answer(billable, None)
        self.assertEqual((billable.decision, billable.payable_cents), ("pay_in_full", 6_500))
        large = world.received_order([(ITEM_D, 20, 400)], day=AFTER)
        cut = world.evaluate(AFTER, [(ITEM_D, 20, 400)], po=large, charges=[("freight", 2_500)])
        check_one_answer(cut, "freight_or_tax_not_billable")
        self.assertEqual((cut.decision, cut.payable_cents), ("pay_in_part", 8_000))

    def test_included_freight_rests_on_the_delivery_term_that_section_5_1_defines(self) -> None:
        included = FreightTerms("included")
        for index in range(8):
            agreement_text = freight_sentence(included, Stream(SEED, f"c12a/{index}"))
            self.assertIn("delivery term", agreement_text)
            self.assertIn("Section 5.1", agreement_text)
            self.assertIn("shall not invoice", agreement_text)
            standalone = freight_sentence(included, Stream(SEED, f"c12a/{index}"), standalone=True)
            self.assertNotIn("Section 5.1", standalone)
            if "DAP" in standalone:
                self.assertIn("DAP (delivered at place) means", standalone)
        corpus = corpus_of(plan_of([schedule_b()], freight=included))
        self.assertIn("Section 5.1", section(corpus, AGREEMENT, "6").body)
        self.assertIn("DAP (delivered at place) means", section(corpus, AGREEMENT, "5.1").body)

    def test_the_delivery_clause_points_nowhere(self) -> None:
        plans = (
            plan_of([schedule_b()], freight=FreightTerms("billable")),
            plan_of([schedule_b(), freight_schedule(FreightTerms("included"))]),
        )
        for plan in plans:
            corpus = corpus_of(plan)
            delivery = section(corpus, AGREEMENT, "5.1")
            self.assertEqual(corpus.references_in(delivery), ())
            self.assertNotIn("as amended", delivery.body)


# No outside facts (SPEC 5.3 F4, 3.4.3 Freight and tax; coordinator decision D50) ---------------------------------


# The four billable freight and tax forms of D50, exactly.
BILLABLE_FORMS = {
    "freight": (
        "Freight is billable as a separate invoice line.",
        "The Supplier may invoice freight as a separate line.",
    ),
    "tax": (
        "Sales tax is billable as a separate invoice line.",
        "The Supplier may invoice sales tax on the Products as a separate line.",
    ),
}
# Words that make a term's application depend on a fact the world does not hold (D50: "required by law", "at cost",
# "the cost of", "market", "prevailing", "reasonable", "customary", a rate or price not stated), and a notice period,
# read in every document once item, vendor and company names are taken out.
OUTSIDE_FACT = re.compile(
    r"\b(?:laws?|legal(?:ly)?|statut\w*|regulat\w*|at cost|costs? of|market\w*|prevailing|reasonabl[ey]"
    r"|customar(?:y|ily)|applicable|notice|going rates?|current rates?|usual rates?|tax rates?|rates? of tax"
    r"|rates? the|at the rate)\b",
    re.IGNORECASE,
)
# A billable charge sentence of any wording: "... billable as a separate ..." or "may invoice ... as a separate line".
BILLABLE_SENTENCE = re.compile(
    r"[^.\n]*(?:\bbillable as a separate\b|\bmay invoice\b[^.\n]*\bseparate line\b)[^.\n]*\."
)


class OutsideFactTests(unittest.TestCase):
    """No corpus text makes a term depend on a fact the world does not hold (D50)."""

    def test_billable_freight_and_tax_take_exactly_the_four_forms(self) -> None:
        seen: dict[str, set[str]] = {"freight": set(), "tax": set()}
        for index in range(40):
            for standalone in (False, True):
                stream = Stream(SEED, f"d50/freight/{index}/{standalone}")
                text = freight_sentence(FreightTerms("billable"), stream, standalone=standalone)
                self.assertIn(text, BILLABLE_FORMS["freight"])
                seen["freight"].add(text)
            text = tax_sentence(TaxTerms("billable"), Stream(SEED, f"d50/tax/{index}"))
            self.assertIn(text, BILLABLE_FORMS["tax"])
            seen["tax"].add(text)
        self.assertEqual(seen, {kind: set(forms) for kind, forms in BILLABLE_FORMS.items()})

    def test_no_freight_or_tax_sentence_of_any_kind_needs_an_outside_fact(self) -> None:
        kinds: tuple[FreightTerms | TaxTerms, ...] = (
            *(FreightTerms(kind, 50_000 if kind in LIMITED_FREIGHT_KINDS else None) for kind in FREIGHT_KINDS),
            *(TaxTerms(kind) for kind in ("billable", "exempt", "included")),
        )
        for terms in kinds:
            for index in range(12):
                stream = Stream(SEED, f"d50/any/{terms.kind}/{index}")
                if isinstance(terms, FreightTerms):
                    texts = [freight_sentence(terms, stream), freight_sentence(terms, stream, standalone=True)]
                else:
                    texts = [tax_sentence(terms, stream)]
                for text in texts:
                    with self.subTest(kind=terms.kind, text=text):
                        self.assertEqual(OUTSIDE_FACT.findall(text), [])

    def test_gold_pays_a_billable_charge_at_its_invoiced_amount(self) -> None:
        for kind in ("freight", "tax"):
            plan = plan_of([schedule_b()], freight=FreightTerms("billable"))
            plan = replace(plan, agreement=replace(plan.agreement, tax=TaxTerms("billable")))
            world = World(plan)
            po = world.received_order([(ITEM_D, 10, 400)], day=AFTER)
            evaluation = world.evaluate(AFTER, [(ITEM_D, 10, 400)], po=po, charges=[(kind, 1_234)])
            with self.subTest(kind=kind):
                check_one_answer(evaluation, None)
                self.assertEqual((evaluation.decision, evaluation.payable_cents), ("pay_in_full", 5_234))

    def test_no_document_of_a_built_world_needs_an_outside_fact(self) -> None:
        worlds = [(str(seed), generated.corpus, generated.world.plans) for seed, generated in heading_worlds()[:2]]
        background = build_foundations_world(BACKGROUND_SEED)
        worlds.append(("background", background.corpus, {plan.party.vendor_code: plan for plan in background.plans}))
        found: dict[str, int] = {}
        for name, corpus, plans in worlds:
            for document in corpus.documents:
                code = corpus.vendor_code_of(document.document_id)
                plan = None if code is None else plans[code]
                strip = [CONSTANTS.company_name]
                if plan is not None:
                    strip += [plan.party.vendor_name, *(part for item in plan.items for part in names(item))]
                text = document.full_text
                for phrase in sorted(strip, key=len, reverse=True):
                    text = text.replace(phrase, " ")
                with self.subTest(world=name, document=document.label, vendor=code):
                    self.assertEqual(OUTSIDE_FACT.findall(text), [])
                    for sentence in BILLABLE_SENTENCE.findall(text):
                        if " only " in sentence:
                            continue  # the billable-below form, whose condition the sentence states
                        clause = sentence.strip().removeprefix("Row 1: ")
                        clause = re.sub(r"^.*?(?=Freight is|Sales tax is|The Supplier may)", "", clause)
                        self.assertIn(clause, (*BILLABLE_FORMS["freight"], *BILLABLE_FORMS["tax"]))
                        found[clause] = found.get(clause, 0) + 1
        self.assertEqual(set(found), {*BILLABLE_FORMS["freight"], *BILLABLE_FORMS["tax"]}, found)


# A second price section, "Further products" (SPEC 6.1 N2, 3.4.3 P50) --------------------------------------------


class FurtherProductsTests(unittest.TestCase):
    plan: ContractPlan
    corpus: Corpus

    @classmethod
    def setUpClass(cls) -> None:
        revised = ItemPriceChange("B", (PriceRow(ITEM_E, 600, PackSize("BX", 10)),))
        cls.plan = plan_of(
            [schedule_b(further=(ITEM_E.item_number,)), schedule_c(line_referenced=False)],
            [amendment(1, CHANGE, revised)],
        )
        cls.corpus = corpus_of(cls.plan)

    def test_a_second_price_section_holds_the_further_products(self) -> None:
        schedule = self.plan.schedule("B")
        self.assertEqual(
            (schedule.price_section_of(ITEM_D), schedule.price_section_of(ITEM_E)), ("Unit prices", FURTHER_PRODUCTS)
        )
        first, second = sections_of(self.corpus, "Schedule B rev 1")
        self.assertEqual((first.heading, second.heading), ("Unit prices", "Further products"))
        self.assertEqual(self.corpus.terms_of(first), (price(ITEM_D),))
        self.assertEqual(self.corpus.terms_of(second), (price(ITEM_E), pack(ITEM_E)))
        self.assertIn(ITEM_D.item_number, first.body)
        self.assertNotIn(ITEM_E.item_number, first.body)
        self.assertIn(ITEM_E.item_number, second.body)
        self.assertNotIn(ITEM_D.item_number, second.body)

    def test_an_amendment_replaces_one_further_line_without_superseding_the_schedule(self) -> None:
        schedule = self.corpus.document_by_label(VENDOR, "Schedule B rev 1")
        entry = self.corpus.registry[schedule.document_id]
        self.assertEqual((entry.superseded_by, entry.effective_to), (None, None))
        revised = section(self.corpus, "Amendment 1", "2")
        self.assertIn("in the Further products section of Schedule B", revised.body)
        for name in names(ITEM_E):
            self.assertIn(name, revised.body)
        self.assertNotIn(ITEM_D.item_number, revised.body)
        self.assertIn(pricing(ITEM_E), groups(self.corpus, revised))
        typed = reference(self.corpus, AGREEMENT, "4.2", "Schedule B as amended")
        self.assertEqual(target(self.corpus, typed, BEFORE, price(ITEM_E)), ("Schedule B rev 1", "2"))
        self.assertEqual(target(self.corpus, typed, CHANGE, price(ITEM_E)), ("Amendment 1", "2"))
        self.assertEqual(target(self.corpus, typed, AFTER, pack(ITEM_E)), ("Amendment 1", "2"))
        self.assertEqual(target(self.corpus, typed, AFTER, price(ITEM_D)), ("Schedule B rev 1", "1"))
        self.assertEqual(
            runs(self.corpus, typed, price(ITEM_E)),
            [
                (START.isoformat(), CHANGE.isoformat(), "Schedule B rev 1", "2"),
                (CHANGE.isoformat(), None, "Amendment 1", "2"),
            ],
        )

    def test_gold_prices_each_item_from_its_own_section_single_hop(self) -> None:
        world = World(self.plan)
        po = world.received_order([(ITEM_D, 10, 400)], day=AFTER)
        evaluation = world.evaluate(AFTER, [(ITEM_D, 10, 400)], po=po)
        check_one_answer(evaluation, None)
        self.assertEqual(need_places(world, evaluation), [("unit_price", "Schedule B rev 1", "1", 0)])
        self.assertEqual((evaluation.hop_class, evaluation.round_count), ("single", 1))
        replaced_po = world.received_order([(ITEM_E, 10, 600)], day=AFTER)
        replaced = world.evaluate(AFTER, [(ITEM_E, 10, 600)], po=replaced_po)
        check_one_answer(replaced, None)
        self.assertEqual(need_places(world, replaced), [("unit_price", "Amendment 1", "2", 0)])

    def test_further_products_and_line_replacements_are_validated(self) -> None:
        with self.assertRaisesRegex(ValueError, "priced by a price row"):
            schedule_b(further=("9999999",))
        with self.assertRaisesRegex(ValueError, "keeps at least one price row"):
            schedule_b(further=(ITEM_D.item_number, ITEM_E.item_number))
        with self.assertRaisesRegex(ValueError, "named once"):
            schedule_b(further=(ITEM_E.item_number, ITEM_E.item_number))
        both = ItemPriceChange("B", (PriceRow(ITEM_D, 380), PriceRow(ITEM_E, 600)))
        with self.assertRaisesRegex(ValueError, "one price section"):
            plan_of([schedule_b(further=(ITEM_E.item_number,))], [amendment(1, CHANGE, both)])
        twice = ItemPriceChange("B", (PriceRow(ITEM_D, 380), PriceRow(ITEM_D, 370)))
        with self.assertRaisesRegex(ValueError, "names each item once"):
            plan_of([schedule_b()], [amendment(1, CHANGE, twice)])


# At most one governing text per term and date (SPEC 3.4.3, 4.8 F1) ----------------------------------------------


class OneGoverningTextTests(unittest.TestCase):
    def test_two_tier_tables_of_one_item_are_refused_with_the_plan(self) -> None:
        with self.assertRaisesRegex(ValueError, "more than one tier table"):
            plan_of([schedule_b(), schedule_c()], tier_tables=(TIER_C,))

    def test_two_governing_texts_of_one_term_are_refused_with_the_corpus(self) -> None:
        both: dict[str, tuple[Sequence[SchedulePlan], Sequence[AmendmentPlan]]] = {
            "a pack change of a line that states a pack": (
                [schedule_b(), schedule_c()],
                [amendment(1, CHANGE, PackSizeChange(ITEM_A, PackSize("BX", 10)))],
            ),
            "two line replacements of one item": (
                [schedule_b()],
                [
                    amendment(1, CHANGE, ItemPriceChange("B", (PriceRow(ITEM_D, 380),))),
                    amendment(2, LATER, ItemPriceChange("B", (PriceRow(ITEM_D, 360),))),
                ],
            ),
            "a restatement after a line replacement that still governs": (
                [schedule_b()],
                [
                    amendment(1, CHANGE, ItemPriceChange("B", (PriceRow(ITEM_D, 380),))),
                    amendment(
                        2,
                        LATER,
                        ScheduleReplacement(
                            "B", (PriceRow(ITEM_D, 360), PriceRow(ITEM_E, 600, PackSize("BX", 10))), by_reference=True
                        ),
                    ),
                ],
            ),
            "two replacements of the freight section": (
                [schedule_b()],
                [
                    amendment(1, CHANGE, FreightTermsChange(FreightTerms("billable"), by_reference=True)),
                    amendment(2, LATER, FreightTermsChange(FreightTerms("included"), by_reference=False)),
                ],
            ),
            "two replacements of the tax section": (
                [schedule_b()],
                [
                    amendment(1, CHANGE, TaxTermsChange(TaxTerms("billable"), by_reference=True)),
                    amendment(2, LATER, TaxTermsChange(TaxTerms("included"), by_reference=True)),
                ],
            ),
            "two replacements of the payment section": (
                [schedule_b()],
                [
                    amendment(1, CHANGE, PaymentTermsChange(PaymentTerms(45), by_reference=True)),
                    amendment(2, LATER, PaymentTermsChange(PaymentTerms(60), by_reference=False)),
                ],
            ),
        }
        for name, (schedules, amendments) in both.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, "at most one governing text"):
                corpus_of(plan_of(schedules, amendments))

    def test_a_later_line_replacement_of_a_restated_schedule_governs_alone(self) -> None:
        restated = (PriceRow(ITEM_D, 380), PriceRow(ITEM_E, 600, PackSize("BX", 10)))
        corpus = corpus_of(
            plan_of(
                [schedule_b()],
                [
                    amendment(1, CHANGE, ScheduleReplacement("B", restated, by_reference=True)),
                    amendment(2, LATER, ItemPriceChange("B", (PriceRow(ITEM_D, 360),))),
                ],
            )
        )
        self.assertEqual(in_force(corpus, price(ITEM_D), BEFORE), ("Schedule B rev 1", "1"))
        self.assertEqual(in_force(corpus, price(ITEM_D), CHANGE), ("Amendment 1", "2"))
        self.assertEqual(in_force(corpus, price(ITEM_D), LATER), ("Amendment 2", "2"))
        self.assertEqual(in_force(corpus, pack(ITEM_E), LATER), ("Amendment 1", "2"))
        self.assertEqual(len(corpus.governing_statements(VENDOR, price(ITEM_D), LATER)), 1)

    def test_text_that_does_not_govern_never_counts(self) -> None:
        corpus = corpus_of(
            plan_of(
                [schedule_b()],
                [
                    amendment(1, CHANGE, ItemPriceChange("B", (PriceRow(ITEM_D, 380),))),
                    amendment(2, LATER, ItemPriceChange("B", (PriceRow(ITEM_D, 360),)), countersigned=False),
                ],
            )
        )
        self.assertEqual(in_force(corpus, price(ITEM_D), AFTER), ("Amendment 1", "2"))


# Text that a schedule or an amendment writes on its own: freight, line styles, draft decoys, reference families ------


class StandaloneTextTests(unittest.TestCase):
    """What a schedule or an amendment states on its own, and what a typed reference resolves (SPEC 3.4, 4.6)."""

    def test_no_freight_text_of_a_schedule_or_an_amendment_cites_section_5_1(self) -> None:
        included, billable = FreightTerms("included"), FreightTerms("billable")
        schedule_plan = plan_of([schedule_b(), freight_schedule(included)], freight=included)
        texts: dict[str, set[str]] = {}
        for index in range(12):
            stream = Stream(SEED, f"standalone/{index}")
            [clause_k] = schedule_sections(
                schedule_plan, schedule_plan.schedule("F"), CONSTANTS.company_name, stream.child("schedule")
            )
            texts.setdefault("freight-terms schedule", set()).add(clause_k.body)
            for by_reference in (True, False):
                kind = "by reference" if by_reference else "in full"
                restated = amendment(1, CHANGE, ScheduleReplacement("F", (FreightTermsRow(included),), by_reference))
                restating = plan_of([schedule_b(), freight_schedule(billable)], [restated], freight=billable)
                drafts = amendment_sections(restating, restated, CONSTANTS.company_name, stream.child(kind))
                [replacement] = [draft for draft in drafts if draft.heading == "Replacement of Schedule F"]
                texts.setdefault(f"restatement {kind}", set()).add(replacement.body)
                changed = amendment(1, CHANGE, FreightTermsChange(included, by_reference))
                changing = plan_of([schedule_b()], [changed], freight=billable)
                drafts = amendment_sections(changing, changed, CONSTANTS.company_name, stream.child(f"change {kind}"))
                texts.setdefault(f"freight change {kind}", set()).add(drafts[-1].body)
        self.assertEqual(len(texts), 5)
        for kind, bodies in texts.items():
            with self.subTest(kind=kind):
                for body in bodies:
                    self.assertNotIn("Section 5.1", body)
                    self.assertIn("shall not invoice", body)
                    if "DAP" in body:
                        self.assertIn("DAP (delivered at place) means", body)
                # Both standalone wordings are drawn: one defines the delivery term DAP, the other uses no term.
                self.assertEqual({"DAP" in body for body in bodies}, {True, False})

    def test_no_line_style_names_an_item(self) -> None:
        rows = [("C-1", PriceRow(ITEM_A, 1000, PackSize("CS", 12))), ("C-2", PriceRow(ITEM_B, 500))]
        rendered = set()
        for style in (0, 1, 2):
            table = line_price_table(rows, style)
            texts = [table, *(line_price_text(reference, row, style) for reference, row in rows)]
            rendered.add(table)
            for text in texts:
                for item in (ITEM_A, ITEM_B):
                    for name in names(item):
                        with self.subTest(style=style, name=name):
                            self.assertNotIn(name, text)
            self.assertTrue("C-1" in table and "C-2" in table and "USD 10.00" in table)
        self.assertEqual(len(rendered), 3, "three line styles")

    def test_a_draft_decoy_of_a_line_referenced_schedule_names_no_item_and_its_lines_resolve(self) -> None:
        lined = SchedulePlan("C", START, (PriceRow(ITEM_A, 1000, PackSize("CS", 12)), PriceRow(ITEM_B, 500)), True)
        rows = (PriceRow(ITEM_A, 940, PackSize("CS", 12)), PriceRow(ITEM_B, 470))
        for by_reference in (True, False):
            with self.subTest(by_reference=by_reference):
                decoy = DraftAmendmentDecoy(7, LATER, rows, True, ScheduleReplacement("C", rows, by_reference))
                corpus = corpus_of(replace(plan_of([schedule_b(), lined]), decoys=(decoy,)))
                document = corpus.document_by_label(VENDOR, "Amendment 7")
                self.assertTrue(corpus.is_decoy(document.document_id))
                drafted = sections_of(corpus, "Amendment 7")
                self.assertEqual([entry.heading for entry in drafted[1:]], ["Replacement of Schedule C"])
                for entry in drafted:
                    for item in (ITEM_A, ITEM_B):
                        for name in names(item):
                            self.assertNotIn(name, f"{entry.heading}\n{entry.body}")
                stated = sorted(term for entry in drafted for term in corpus.terms_of(entry))
                self.assertEqual(stated, sorted([price(ITEM_A), pack(ITEM_A), price(ITEM_B)]))
                self.assertEqual(in_force(corpus, price(ITEM_A), AFTER), ("Schedule C rev 1", "1"))

    def test_a_reference_resolves_only_the_terms_its_family_states(self) -> None:
        corpus = corpus_of(plan_of([schedule_b()], tier_tables=(TIER_D,)))
        typed = reference(corpus, AGREEMENT, "4.2", "Schedule B as amended")
        self.assertIn(tiers(ITEM_D), typed.terms)
        self.assertEqual(in_force(corpus, tiers(ITEM_D), AFTER), (AGREEMENT, "4.3"))
        self.assertIsNone(corpus.resolve_reference(typed, AFTER, tiers(ITEM_D)))
        self.assertEqual(runs(corpus, typed, tiers(ITEM_D)), [])
        self.assertEqual(target(corpus, typed, AFTER, price(ITEM_D)), ("Schedule B rev 1", "1"))
        with self.assertRaisesRegex(ValueError, "does not cover"):
            corpus.resolve_reference(typed, AFTER, Term("freight"))


# A pack-size change and later replacements of the item's line (wave-A verifier, problem 1) -------------------------


class PackSizeChangeTests(unittest.TestCase):
    PACKED = amendment(1, CHANGE, PackSizeChange(ITEM_D, PackSize("BX", 10)))
    E_ROW = PriceRow(ITEM_E, 650, PackSize("BX", 10))

    def test_no_line_is_replaced_on_or_after_a_pack_size_change_of_its_item(self) -> None:
        refused: dict[str, AmendmentChange] = {
            "a price change of the item's line": ItemPriceChange("B", (PriceRow(ITEM_D, 380),)),
            "a price change that repeats the pack": ItemPriceChange("B", (PriceRow(ITEM_D, 380, PackSize("BX", 10)),)),
            "a restatement by reference": ScheduleReplacement("B", (PriceRow(ITEM_D, 360), self.E_ROW), True),
            "a restatement in full that repeats the pack": ScheduleReplacement(
                "B", (PriceRow(ITEM_D, 360, PackSize("BX", 10)), self.E_ROW), False
            ),
        }
        for name, change in refused.items():
            for day, countersigned in ((LATER, True), (CHANGE, True), (LATER, False)):
                later = amendment(2, day, change, countersigned=countersigned)
                with (
                    self.subTest(name, day=day, countersigned=countersigned),
                    self.assertRaisesRegex(ValueError, "no line is replaced after its pack-size change"),
                ):
                    plan_of([schedule_b()], [self.PACKED, later])

    def test_a_change_of_another_line_or_an_earlier_change_of_the_line_is_accepted(self) -> None:
        other = amendment(2, LATER, ItemPriceChange("B", (replace(self.E_ROW, unit_price_cents=600),)))
        corpus = corpus_of(plan_of([schedule_b()], [self.PACKED, other]))
        self.assertEqual(in_force(corpus, pack(ITEM_D), AFTER), ("Amendment 1", "2"))
        self.assertEqual(in_force(corpus, price(ITEM_E), AFTER), ("Amendment 2", "2"))
        restated_c = amendment(2, LATER, ScheduleReplacement("C", LOWERED_C, by_reference=True))
        corpus = corpus_of(plan_of([schedule_b(), schedule_c(line_referenced=False)], [self.PACKED, restated_c]))
        self.assertEqual(in_force(corpus, pack(ITEM_D), AFTER), ("Amendment 1", "2"))
        earlier = amendment(1, CHANGE, ItemPriceChange("B", (PriceRow(ITEM_D, 380),)))
        packed_later = amendment(2, LATER, PackSizeChange(ITEM_D, PackSize("BX", 10)))
        corpus = corpus_of(plan_of([schedule_b()], [earlier, packed_later]))
        self.assertEqual(in_force(corpus, price(ITEM_D), AFTER), ("Amendment 1", "2"))
        self.assertEqual(in_force(corpus, pack(ITEM_D), AFTER), ("Amendment 2", "2"))


# "Section N as amended" only where an amendment replaces the section (wave-A verifier, problem 2) ----------------


class SectionPointerTests(unittest.TestCase):
    def test_a_section_points_to_itself_only_when_a_countersigned_amendment_replaces_it(self) -> None:
        changes = (
            FreightTermsChange(FreightTerms("billable"), True),
            TaxTermsChange(TaxTerms("billable"), False),
            PaymentTermsChange(PaymentTerms(45), True),
        )
        plain = plan_of([schedule_b()])
        unsigned = plan_of([schedule_b()], [amendment(1, CHANGE, *changes, countersigned=False)])
        signed = plan_of([schedule_b()], [amendment(1, CHANGE, *changes)])
        self.assertEqual((replaced_sections(plain), replaced_sections(unsigned)), (frozenset(), frozenset()))
        self.assertEqual(replaced_sections(signed), frozenset({"6", "7", "8.2"}))
        terms = {"6": Term("freight"), "7": Term("tax"), "8.2": Term("payment")}
        for plan in (plain, unsigned):
            corpus = corpus_of(plan)
            for number in terms:
                entry = section(corpus, AGREEMENT, number)
                self.assertEqual((corpus.references_in(entry), "as amended" in entry.body), ((), False), number)
        corpus = corpus_of(signed)
        for number, term in terms.items():
            with self.subTest(number=number):
                typed = reference(corpus, AGREEMENT, number, f"Section {number} as amended")
                self.assertEqual(typed.terms, (term,))
                self.assertEqual(target(corpus, typed, BEFORE, term), (AGREEMENT, number))
                after = target(corpus, typed, AFTER, term)
                self.assertEqual(None if after is None else after[0], "Amendment 1")
        # The pointer's position is drawn either way, so the agreement's other wordings do not depend on it.
        drafted = {
            plan: agreement_sections(plan, CONSTANTS.company_name, Stream(SEED, "pointer")) for plan in (plain, signed)
        }
        unchanged = [(a.number, a.body) for a in drafted[plain] if a.number not in terms]
        self.assertEqual(unchanged, [(a.number, a.body) for a in drafted[signed] if a.number not in terms])

    def test_no_typed_reference_of_a_built_world_resolves_only_to_its_own_source_section(self) -> None:
        corpora = [build_world("dev", seed, classes=("C02", "C03")).corpus for seed in (410005, 410006)]
        foundations = build_foundations_world(410007)
        corpora.append(foundations.corpus)
        for corpus in corpora:
            listed = corpus.manifest()["typed_references"]
            assert isinstance(listed, list)
            for entry in listed:
                assert isinstance(entry, dict)
                source = entry["source"]
                assert isinstance(source, dict) and isinstance(entry["resolutions"], list)
                targets = {
                    (resolution["document_id"], resolution["section_number"])
                    for resolution in entry["resolutions"]
                    if isinstance(resolution, dict)
                }
                with self.subTest(phrase=entry["phrase"], source=source):
                    self.assertTrue(targets - {(source["document_id"], source["section_number"])})
        # The foundations world's countersigned amendments replace agreement sections, so it still holds such pointers.
        phrases = [typed.phrase for typed in foundations.corpus.references]
        self.assertTrue(any(re.fullmatch(r"Section \d+(\.\d+)? as amended", phrase) for phrase in phrases))


# Restatement headings (coordinator decision D24; contract 11.1, 11.2 and 11.5) ------------------------------------


class RecordingStream(Stream):
    """A stream that records the bound of every draw (every draw of a Stream is a randbelow)."""

    def __init__(self, master_seed: int, path: str) -> None:
        super().__init__(master_seed, path)
        self.bounds: list[int] = []

    def randbelow(self, bound: int) -> int:
        self.bounds.append(bound)
        return super().randbelow(bound)


def topic_tags(corpus: Corpus, entry: Section) -> tuple[str, ...]:
    """The topic tags among a section's search groups: payment_terms, delivery or tax."""
    return tuple(group for group in groups(corpus, entry) if group in vocab.CONTRACT_TOPICS)


class RestatementHeadingTests(unittest.TestCase):
    """A whole-schedule restatement is "Replacement of Schedule X" with no tag; "Revised prices" a line change.

    Coordinator decision D24: every amendment section that restates a whole
    schedule, a price schedule or a terms schedule, in full or by reference,
    is headed "Replacement of Schedule X" and carries no tag; "Revised prices"
    heads only a line price change, which supersedes nothing (SPEC 3.4.3,
    P50), and an unregistered draft of one. A later part of a restatement in
    full keeps the heading of the part of the schedule it restates ("Further
    products", "Volume pricing (row N)").
    """

    corpus: Corpus

    def restated(
        self, schedules: Sequence[SchedulePlan], change: AmendmentChange, payment: PaymentTerms | None = None
    ) -> list[Section]:
        """The sections after the effect section of Amendment 1, which holds the one change."""
        self.corpus = corpus_of(plan_of(schedules, [amendment(1, CHANGE, change)], payment=payment))
        return sections_of(self.corpus, "Amendment 1")[1:]

    def assert_opening(self, entry: Section, letter: str) -> None:
        """The section that opens a restatement: its heading, its intro naming the schedule, and no topic tag."""
        self.assertEqual(entry.heading, f"Replacement of Schedule {letter}")
        intro = entry.body.split("\n")[0]
        self.assertIn(f"Schedule {letter}", intro)
        self.assertIn("replaced", intro)
        self.assertEqual(topic_tags(self.corpus, entry), (), "a restatement carries no topic tag")

    def test_a_restatement_that_names_no_item_is_headed_by_its_schedule_and_carries_no_tag(self) -> None:
        lined_further = SchedulePlan(
            "C", START, schedule_c().rows, line_referenced=True, further_products=(ITEM_B.item_number,)
        )
        payment = PaymentTerms(30)
        cases: dict[str, tuple[list[SchedulePlan], ScheduleReplacement, PaymentTerms | None, list[str]]] = {}
        for by_reference in (True, False):
            form = "by reference" if by_reference else "in full"
            cases[f"line-referenced price schedule {form}"] = (
                [schedule_b(), schedule_c()],
                ScheduleReplacement("C", LOWERED_C, by_reference),
                None,
                ["Replacement of Schedule C"]
                if by_reference
                else ["Replacement of Schedule C", "Volume pricing (row 4)"],
            )
            cases[f"line-referenced price schedule with further products {form}"] = (
                [schedule_b(), lined_further],
                ScheduleReplacement("C", LOWERED_C, by_reference),
                None,
                ["Replacement of Schedule C"]
                if by_reference
                else ["Replacement of Schedule C", "Further products", "Volume pricing (row 4)"],
            )
            cases[f"freight-terms schedule {form}"] = (
                [schedule_b(), freight_schedule(FreightTerms("included"))],
                ScheduleReplacement("F", (FreightTermsRow(FreightTerms("billable")),), by_reference),
                None,
                ["Replacement of Schedule F"],
            )
            cases[f"payment-terms schedule {form}"] = (
                [schedule_b(), SchedulePlan("P", START, (PaymentTermsRow(payment),))],
                ScheduleReplacement("P", (PaymentTermsRow(PaymentTerms(45)),), by_reference),
                payment,
                ["Replacement of Schedule P"],
            )
        cases["price schedule that names its items, by reference"] = (
            [schedule_b(further=(ITEM_E.item_number,))],
            ScheduleReplacement("B", (PriceRow(ITEM_D, 380), PriceRow(ITEM_E, 600, PackSize("BX", 10))), True),
            None,
            ["Replacement of Schedule B"],
        )
        for name, (schedules, change, terms, headings) in cases.items():
            with self.subTest(name):
                drafted = self.restated(schedules, change, terms)
                self.assertEqual([entry.heading for entry in drafted], headings)
                self.assert_opening(drafted[0], change.schedule_letter)
                for entry in drafted:
                    self.assertEqual(groups(self.corpus, entry), (), (entry.heading, entry.body))
                if name == "line-referenced price schedule with further products in full":
                    # The further products keep their own part: line C-2 there, lines C-1 and C-3 in the first part.
                    self.assertRegex(drafted[1].body, r"(?m)^(Line )?C-2\b")
                    self.assertNotRegex(drafted[1].body, r"(?m)^(Line )?C-[13]\b")
                    self.assertNotRegex(drafted[0].body, r"(?m)^(Line )?C-2\b")

    def test_a_restatement_in_full_that_names_its_items_carries_only_their_pricing_tags(self) -> None:
        # Only the background contracts of a world without tasks restate in full a schedule that is not
        # line-referenced: such a restatement names its items, so the stored tag rule gives each section the pricing
        # tags of the items it names, and never a topic tag.
        rows = (PriceRow(ITEM_D, 380), PriceRow(ITEM_E, 600, PackSize("BX", 10)))
        drafted = self.restated([schedule_b(further=(ITEM_E.item_number,))], ScheduleReplacement("B", rows, False))
        self.assertEqual([entry.heading for entry in drafted], ["Replacement of Schedule B", "Further products"])
        self.assert_opening(drafted[0], "B")
        intro = drafted[0].body.split("\n")[0]
        self.assertTrue("replaced in full" in intro and "row number" in intro, intro)
        self.assertEqual(groups(self.corpus, drafted[0]), (pricing(ITEM_D),))
        self.assertEqual(groups(self.corpus, drafted[1]), (pricing(ITEM_E),))

    def test_revised_prices_heads_only_a_line_price_change_and_an_unregistered_draft_of_one(self) -> None:
        further = schedule_b(further=(ITEM_E.item_number,))
        line_changes: dict[str, tuple[list[SchedulePlan], ItemPriceChange]] = {
            "a line of a line-referenced schedule": (
                [schedule_b(), schedule_c()],
                ItemPriceChange("C", (PriceRow(ITEM_B, 450),)),
            ),
            "a line of Unit prices": ([further], ItemPriceChange("B", (PriceRow(ITEM_D, 380),))),
            "a line of Further products": (
                [further],
                ItemPriceChange("B", (PriceRow(ITEM_E, 600, PackSize("BX", 10)),)),
            ),
        }
        for name, (schedules, change) in line_changes.items():
            with self.subTest(name):
                [revised] = self.restated(schedules, change)
                self.assertEqual(revised.heading, "Revised prices")
                self.assertIn("is unchanged", revised.body)
        draft = DraftAmendmentDecoy(7, LATER, (PriceRow(ITEM_D, 390),), False)
        corpus = corpus_of(replace(plan_of([schedule_b()]), decoys=(draft,)))
        self.assertEqual([entry.heading for entry in sections_of(corpus, "Amendment 7")[1:]], ["Revised prices"])
        # One contract with every kind of change: only its line price change is headed "Revised prices".
        every = plan_of(
            [schedule_b(), schedule_c()],
            [
                amendment(
                    1,
                    CHANGE,
                    ScheduleReplacement("C", LOWERED_C, by_reference=False),
                    FreightTermsChange(FreightTerms("billable"), by_reference=True),
                ),
                amendment(
                    2,
                    LATER,
                    ItemPriceChange("B", (PriceRow(ITEM_D, 380),)),
                    TaxTermsChange(TaxTerms("billable"), by_reference=False),
                ),
                amendment(3, AFTER, PackSizeChange(ITEM_D, PackSize("BX", 10))),
            ],
        )
        corpus = corpus_of(every)
        headings = {
            label: [entry.heading for entry in sections_of(corpus, label)[1:]]
            for label in ("Amendment 1", "Amendment 2", "Amendment 3")
        }
        self.assertEqual(
            headings,
            {
                "Amendment 1": ["Replacement of Schedule C", "Volume pricing (row 4)", "Replacement of Section 6"],
                "Amendment 2": ["Revised prices", "Taxes"],
                "Amendment 3": [f"Pack size of item {ITEM_D.item_number}"],
            },
        )

    def test_a_heading_is_drawn_from_no_stream(self) -> None:
        # A restatement draws the effective date's style, the effect section's wording, its intro's wording (taken
        # even when the plan fixes the wording) and, in full, the row style: no draw for a heading, so D24 changed
        # heading text only.
        expected = {
            (True, None): [2, 2, 2],
            (False, None): [2, 2, 2, 3],
            (True, 1): [2, 2, 2],
            (False, 0): [2, 2, 2, 3],
        }
        for (by_reference, wording), bounds in expected.items():
            restating = amendment(1, CHANGE, ScheduleReplacement("C", LOWERED_C, by_reference, wording))
            plan = plan_of([schedule_b(), schedule_c()], [restating])
            headings = set()
            for index in range(16):
                stream = RecordingStream(SEED, f"headings/{by_reference}/{wording}/{index}")
                drafted = amendment_sections(plan, restating, CONSTANTS.company_name, stream)
                headings.add(tuple(entry.heading for entry in drafted))
                with self.subTest(by_reference=by_reference, wording=wording, index=index):
                    self.assertEqual(stream.bounds, bounds)
            restatement = (
                ("Replacement of Schedule C",)
                if by_reference
                else ("Replacement of Schedule C", "Volume pricing (row 4)")
            )
            self.assertEqual(headings, {("Parties and effect", *restatement)})


# Built worlds: restatement headings and the self-pointer rule (D24; SPEC 4.6) ------------------------------------

# Complete development worlds are built from these seeds, in order, until they hold every restatement form that
# BuiltWorldHeadingTests names and a line price change (near miss N2): two worlds today, 411005 and 411006.
CANDIDATE_SEEDS = tuple(range(411005, 411025))
BACKGROUND_SEED = 411000
# The need whose governing section restates a schedule, for each class or kind that restates one (SPEC 6.5, 6.7,
# 6.10, 6.12, 7.1).
RESTATED_NEED = {
    "C05": "unit_price",
    "C10-b": "unit_conversion",
    "C07-d": "discount_terms",
    "C12-d": "freight_terms",
    "S-STALE": "freight_terms",
}
# The restatement forms (by reference: True, in full: False) the worlds hold for each.
EVERY_FORM = {
    "C05": {True, False},
    "C10-b": {True, False},
    "C07-d": {True, False},
    "C12-d": {False},
    "S-STALE": {False},
}
_WORLDS: list[tuple[int, GeneratedWorld]] = []


def ordered_sections(corpus: Corpus, vendor_code: str, label: str) -> list[Section]:
    """The sections of a vendor's document in their order."""
    document_id = corpus.document_by_label(vendor_code, label).document_id
    return sorted((entry for entry in corpus.sections if entry.document_id == document_id), key=lambda e: e.ordinal)


def change_sections(
    corpus: Corpus, plan: ContractPlan
) -> list[tuple[int, AmendmentChange | None, bool, list[Section]]]:
    """Each change of a vendor's amendments and draft amendments with the sections it wrote, in order.

    As (amendment number, change, registered, sections). Section 1 of an
    amendment is its effect section; then each change writes one section,
    except a restatement in full, which writes one section for each part of
    the schedule it restates: its terms row, its "Unit prices" rows, its
    further products and each tier row (contracts.SchedulePlan). A draft
    without a replacement (change None) writes one section.
    """
    drafted: list[tuple[int, tuple[AmendmentChange | None, ...], bool]] = [
        (entry.number, entry.changes, True) for entry in plan.amendments
    ]
    drafted += [
        (decoy.number, (decoy.replacement,), False) for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)
    ]
    found: list[tuple[int, AmendmentChange | None, bool, list[Section]]] = []
    for number, changes, registered in drafted:
        written = ordered_sections(corpus, plan.party.vendor_code, f"Amendment {number}")
        position = 1
        for change in changes:
            count = 1
            if isinstance(change, ScheduleReplacement) and not change.by_reference:
                further = set(plan.schedule(change.schedule_letter).further_products)
                priced = [row.item.item_number for row in change.rows if isinstance(row, PriceRow)]
                count = sum(isinstance(row, PaymentTermsRow | FreightTermsRow | TierRow) for row in change.rows)
                count += any(item not in further for item in priced) + any(item in further for item in priced)
            found.append((number, change, registered, written[position : position + count]))
            position += count
        assert position == len(written), (plan.party.vendor_code, number, position, len(written))
    return found


def class_restatements(generated: GeneratedWorld) -> list[tuple[str, str, str, Section, bool]]:
    """The restatements of C05, C10-b, C07-d, C12-d and S-STALE (session 2) in a world, read from gold and plans.

    As (kind, case label, schedule letter, the section that opens the
    restatement, by reference). The gold need of RESTATED_NEED lies in the
    amendment that restates the schedule; for C05 every restatement of the
    task's schedule, registered or draft, is listed (SPEC 6.5).
    """
    corpus = generated.corpus
    cases = [("C05" if built.task.class_id == "C05" else built.task.variant, built.case) for built in generated.tasks]
    cases += [
        (built.sequence.kind, built.sessions[1]) for built in generated.sequences if built.sequence.kind == "S-STALE"
    ]
    found = []
    for kind, case in cases:
        if kind not in RESTATED_NEED:
            continue
        plan = generated.world.plans[case.params.vendor_code]
        restated = {
            need.section.section_id: need.section
            for need in case.evaluation.needs
            if need.kind == RESTATED_NEED[kind] and corpus.document(need.section.document_id).doc_kind == "amendment"
        }
        assert len(restated) == 1, (case.label, list(restated))
        [section] = restated.values()
        label = corpus.document(section.document_id).label
        [governing] = [entry for entry in plan.amendments if f"Amendment {entry.number}" == label]
        [change] = [entry for entry in governing.changes if isinstance(entry, ScheduleReplacement)]
        letter = change.schedule_letter
        if kind == "C05":
            found += [
                (kind, case.label, letter, written[0], other.by_reference)
                for _, other, _, written in change_sections(corpus, plan)
                if isinstance(other, ScheduleReplacement) and other.schedule_letter == letter
            ]
        else:
            found.append((kind, case.label, letter, section, change.by_reference))
    return found


def heading_worlds() -> list[tuple[int, GeneratedWorld]]:
    """Complete development worlds of CANDIDATE_SEEDS, in order, until they hold EVERY_FORM and a line price change.

    At least two worlds; built once per test run. When the candidates run out
    first, the list holds all of them and the coverage assertions fail.
    """
    if not _WORLDS:
        forms: dict[str, set[bool]] = {}
        line_changes = 0
        for seed in CANDIDATE_SEEDS:
            generated = build_world("dev", seed)
            _WORLDS.append((seed, generated))
            for kind, _, _, _, by_reference in class_restatements(generated):
                forms.setdefault(kind, set()).add(by_reference)
            line_changes += sum(
                isinstance(change, ItemPriceChange)
                for plan in generated.world.plans.values()
                for entry in plan.amendments
                for change in entry.changes
            )
            if len(_WORLDS) >= 2 and forms == EVERY_FORM and line_changes:
                break
    return _WORLDS


def changed_sections(plan: ContractPlan, *, countersigned: bool) -> set[str]:
    """The agreement sections that the terms changes of the plan's amendments name: "6", "7" or "8.2".

    With countersigned, only the amendments countersigned; otherwise every
    amendment. A FreightTermsChange names Section 6, a TaxTermsChange Section
    7 and a PaymentTermsChange Section 8.2.
    """
    targets: dict[type, str] = {FreightTermsChange: "6", TaxTermsChange: "7", PaymentTermsChange: "8.2"}
    return {
        targets[type(change)]
        for entry in plan.amendments
        if entry.countersigned or not countersigned
        for change in entry.changes
        if type(change) in targets
    }


def stage_i_copies(generated: GeneratedWorld) -> list[tuple[ContractPlan, Section, Section]]:
    """Each section of a stage I document that copies another section, as (writer's plan, copy, source).

    Read from the plans (contracts.StageIDocument.near_duplicate_of names, for
    each section in order, the vendor, document label and section number it
    copies, or None) and the corpus (the document's sections in order).
    """
    corpus = generated.corpus
    found = []
    for code, plan in sorted(generated.world.plans.items()):
        for decoy in plan.decoys:
            if not isinstance(decoy, StageIDocument):
                continue
            written = ordered_sections(corpus, code, decoy.label)
            for entry, source in zip(written, decoy.near_duplicate_of, strict=True):
                if source is not None:
                    vendor, label, number = source
                    document_id = corpus.document_by_label(vendor, label).document_id
                    found.append((plan, entry, corpus.section_by_number(document_id, number)))
    return found


class BuiltWorldHeadingTests(unittest.TestCase):
    """Restatement headings and the self-pointer rule on complete development worlds (D24; SPEC 4.6, 6.0, 7.1)."""

    def test_every_whole_schedule_restatement_is_headed_by_its_schedule_and_carries_no_tag(self) -> None:
        copies, copied_kinds = 0, set()
        for seed, generated in heading_worlds():
            # The opening section of every restatement, and whether the schedule it restates is a terms schedule.
            corpus, opening = generated.corpus, dict[str, bool]()
            for code, plan in sorted(generated.world.plans.items()):
                for number, change, registered, written in change_sections(corpus, plan):
                    if not isinstance(change, ScheduleReplacement):
                        continue
                    schedule = plan.schedule(change.schedule_letter)
                    with self.subTest(seed=seed, vendor=code, amendment=number, registered=registered):
                        # A built world restates only line-referenced and terms schedules, which name no item.
                        self.assertTrue(schedule.is_terms_schedule or schedule.line_referenced)
                        first, *rest = written
                        opening[first.section_id] = schedule.is_terms_schedule
                        self.assertEqual(first.heading, f"Replacement of Schedule {schedule.letter}")
                        self.assertIn("replaced", first.body.split("\n")[0])
                        for entry in rest:
                            self.assertRegex(entry.heading, r"^(Further products|Volume pricing \(row \d+\))$")
                        for entry in written:
                            self.assertEqual(groups(corpus, entry), (), entry.heading)
            # Stage I copies of a restatement's opening section into another vendor's unregistered document keep its
            # heading and words (contract 11.7, s1-distractors); no other copy is so headed. Ruling D67 (contract
            # 11.7 forms, s1-fix): a copy of a section that states a price (a line-referenced price schedule's
            # restatement) is a price proposal; only a copy of a terms schedule's restatement, which states terms and
            # no price, is a draft amendment of the writer.
            copied = set()
            for writer, copy, source in stage_i_copies(generated):
                if source.section_id not in opening:
                    continue
                copied.add(copy.section_id)
                letter = source.heading.removeprefix("Replacement of Schedule ")
                with self.subTest(seed=seed, writer=writer.party.vendor_code, copy=copy.section_id):
                    kind = "amendment" if opening[source.section_id] else "price_schedule"
                    self.assertEqual(corpus.document(copy.document_id).doc_kind, kind)
                    copied_kinds.add(kind)
                    lettered = re.fullmatch(r"Replacement of Schedule ([A-Z])", copy.heading)
                    assert lettered is not None, copy.heading
                    # The source's letter, or one the writer's contract does not use where it uses the source's.
                    used = {schedule.letter for schedule in writer.schedules}
                    if letter in used:
                        self.assertNotIn(lettered.group(1), used)
                    else:
                        self.assertEqual(lettered.group(1), letter)
                    self.assertIn("replaced", copy.body.split("\n")[0])
                    self.assertEqual(groups(corpus, copy), (), copy.heading)
            copies += len(copied)
            headed = {
                entry.section_id for entry in corpus.sections if entry.heading.startswith("Replacement of Schedule")
            }
            self.assertEqual(headed, set(opening) | copied, "no other section is headed as a restatement")
            self.assertGreater(len(opening), 20)
        self.assertGreater(copies, 0, "stage I copies a restatement in these worlds")
        self.assertEqual(copied_kinds, {"amendment", "price_schedule"}, "stage I copies both kinds of restatement")

    def test_revised_prices_heads_only_line_price_changes_and_unregistered_drafts_of_them(self) -> None:
        kinds = set()
        for seed, generated in heading_worlds():
            corpus, expected, changes = generated.corpus, set(), set()
            for code, plan in sorted(generated.world.plans.items()):
                for number, change, registered, written in change_sections(corpus, plan):
                    if change is None or isinstance(change, ItemPriceChange):
                        [entry] = written
                        kinds.add("draft" if change is None else "line price change")
                        expected.add(entry.section_id)
                        if change is not None:
                            changes.add(entry.section_id)
                        with self.subTest(seed=seed, vendor=code, amendment=number):
                            self.assertEqual(entry.heading, "Revised prices")
                            self.assertEqual(registered, change is not None)
            # A stage I copy of a registered line price change, in another vendor's unregistered document, keeps its
            # heading (contract 11.7, s1-distractors). It states a price, so it is a price proposal, never a draft
            # amendment of the writer (ruling D67; contract 11.7 forms, s1-fix).
            for writer, copy, source in stage_i_copies(generated):
                if source.heading == "Revised prices" or copy.heading == "Revised prices":
                    expected.add(copy.section_id)
                    with self.subTest(seed=seed, writer=writer.party.vendor_code, copy=copy.section_id):
                        self.assertIn(source.section_id, changes)
                        self.assertEqual(copy.heading, "Revised prices")
                        self.assertEqual(corpus.document(copy.document_id).doc_kind, "price_schedule")
            revised = {entry.section_id for entry in corpus.sections if entry.heading == "Revised prices"}
            self.assertEqual(revised, expected)
        self.assertEqual(kinds, {"draft", "line price change"})

    def test_the_restatements_of_c05_c10_b_c07_d_c12_d_and_s_stale_are_so_headed_in_both_forms(self) -> None:
        forms: dict[str, set[bool]] = {}
        for seed, generated in heading_worlds():
            for kind, label, letter, section, by_reference in class_restatements(generated):
                forms.setdefault(kind, set()).add(by_reference)
                with self.subTest(seed=seed, case=label, section=section.section_number):
                    self.assertEqual(section.heading, f"Replacement of Schedule {letter}")
                    self.assertEqual(groups(generated.corpus, section), ())
        self.assertEqual(forms, EVERY_FORM)

    def test_an_agreement_section_points_to_itself_only_when_a_countersigned_amendment_replaces_it(self) -> None:
        worlds = [(str(seed), generated.world.plans, generated.corpus) for seed, generated in heading_worlds()]
        background = build_foundations_world(BACKGROUND_SEED)
        worlds.append(("background", {plan.party.vendor_code: plan for plan in background.plans}, background.corpus))
        hosts: dict[str, set[str]] = {}
        for seed, generated in heading_worlds():
            for built in generated.tasks:
                if built.task.class_id in ("C07", "C12"):
                    hosts.setdefault(built.task.variant, set()).add(f"{seed}/{built.task.vendor_code}")
            for sequence in generated.sequences:
                if sequence.sequence.kind == "S-STALE":
                    hosts.setdefault("S-STALE", set()).add(f"{seed}/{sequence.sessions[1].params.vendor_code}")
        checked, seen = set(), set()
        for name, plans, corpus in worlds:
            for code, plan in sorted(plans.items()):
                agreement = corpus.document_by_label(code, AGREEMENT).document_id
                # The sections that a countersigned amendment's terms change replaces, and those that only an
                # amendment without a countersignature would replace, read from the plan (P50).
                replaced = changed_sections(plan, countersigned=True)
                unsigned = changed_sections(plan, countersigned=False) - replaced
                self.assertEqual(replaced_sections(plan), replaced)
                schedules = {"6": plan.freight_terms_schedule, "7": None, "8.2": plan.payment_terms_schedule}
                for number, schedule in schedules.items():
                    entry = corpus.section_by_number(agreement, number)
                    phrases = [typed.phrase for typed in corpus.references_in(entry)]
                    pointer = f"Section {number} as amended"
                    state = "replaced" if number in replaced else "unsigned" if number in unsigned else ""
                    seen.add((state, name == "background"))
                    with self.subTest(world=name, vendor=code, section=number):
                        self.assertEqual(pointer in entry.body, number in replaced)
                        self.assertEqual(pointer in phrases, number in replaced)
                        self.assertNotRegex(entry.body.replace(pointer, ""), r"Section (6|7|8\.2) as amended")
                        if schedule is not None:
                            self.assertEqual(phrases, [f"Schedule {schedule.letter} as amended"])
                        elif number not in replaced:
                            self.assertEqual((phrases, "as amended" in entry.body), ([], False))
                checked.add(f"{name}/{code}")
        # Built worlds plant no terms change, so none of their sections points to itself; the background world's
        # countersigned terms changes replace sections, which then point to themselves, its unsigned ones replace
        # nothing, and other sections are left alone.
        self.assertEqual(seen, {("", False), ("", True), ("replaced", True), ("unsigned", True)})
        expected = {"C07-a", "C07-b", "C07-c", "C07-d", "C12-a", "C12-b", "C12-c", "C12-d", "S-STALE"}
        self.assertEqual(set(hosts), expected)
        self.assertTrue(set().union(*hosts.values()) <= checked)


# Tier tables name their counted scope; the invoiced rule nets returned quantities (D46, D60, contracts 11.6, 11.7) --


# The counted quantity of contract 11.6, by counting rule: <ref> is the scope, <period> the period's name.
COUNTED_FORMS = {
    "received": (
        "the quantity of {ref} received under the Buyer's other purchase-order lines in the {period} that contains "
        "the invoice date, up to and including the invoice date and net of returns, plus the quantity of the invoice "
        "line"
    ),
    "invoiced": (
        "the quantity of {ref} billed on the Supplier's invoices dated in the {period} that contains the invoice date "
        "and before the invoice date, net of the quantities returned in that {period} before the invoice date against "
        "the purchase-order lines that those invoices bill for {ref}, plus the quantity of the invoice line"
    ),
}
# The definition an invoiced-rule table adds (contract 11.7, D60): credit memos play no part in the count, and a memo
# is defined only by what vendor.credit_memos holds.
CREDIT_MEMO_SENTENCE = (
    "Credit memos do not change the quantity counted; a credit memo is a document in which the Supplier states an "
    "invoice reference, an amount and a reason."
)
# The forms D60 retired: the netting by credit memos and the line-quantity clause of the old definition.
RETIRED_NETTING = re.compile(
    r"credit memos for returns credit|credits, against one line|amount divided by that line's unit price"
)
# A counted quantity as a tier text writes it, and the scopes contract 11.6 allows (the row form only in foundations).
COUNTED = re.compile(r"the quantity of (?P<ref>.+?) (?P<rule>received under|billed on) ")
SCOPES = re.compile(
    r"item \d{7}|line [A-Z][A-Z0-9]*-\d+|the Products of the product group [A-Z][A-Za-z ]+|"
    r"the Product of row \d+ of Schedule [A-Z]"
)
GROUP_TIER = TierTable(
    "group",
    "Fasteners",
    "EA",
    (Tier(1, 300), Tier(200, 280), Tier(900, 260)),
    "calendar_quarter",
    "incremental",
    "invoiced",
)
TIER_INVOICED = TierTable(
    "item", ITEM_D.item_number, "EA", (Tier(1, 400), Tier(100, 380)), "calendar_year", "all_units", "invoiced"
)


def counted_forms(body: str) -> list[tuple[str, str]]:
    """Each counted quantity of a text as (scope, rule), the rule "received" or "invoiced"."""
    flat = " ".join(body.split())
    return [
        (match["ref"], "received" if match["rule"] == "received under" else "invoiced")
        for match in COUNTED.finditer(flat)
    ]


class TierWordingTests(unittest.TestCase):
    """Every tier table names its counted scope and its counting rule as contract 11.6 writes them (D46)."""

    def assert_table(self, body: str, table: TierTable, ref: str) -> None:
        flat = " ".join(body.split())
        period = PERIOD_TEXT[table.period][0]
        self.assertIn(COUNTED_FORMS[table.counting_rule].format(ref=ref, period=period), flat)
        self.assertEqual(counted_forms(body), [(ref, table.counting_rule)])
        self.assertNotIn("covered Products", flat)
        self.assertEqual(CREDIT_MEMO_DEFINITION, CREDIT_MEMO_SENTENCE)
        self.assertEqual(CREDIT_MEMO_SENTENCE in flat, table.counting_rule == "invoiced")
        netting = RETURNED_NETTING.format(period=period, ref=ref)
        self.assertEqual(netting in flat, table.counting_rule == "invoiced")
        self.assertIsNone(RETIRED_NETTING.search(flat))
        self.assertEqual(PRODUCT_GROUP_DEFINITION in flat, table.scope_kind == "group")

    def test_the_text_of_a_tier_table_counts_the_scope_it_is_given_in_both_styles(self) -> None:
        tables = (TIER_C, TIER_D, GROUP_TIER, TIER_INVOICED, replace(TIER_C, period="contract_year"))
        for table in tables:
            for ref in (f"item {table.scope}", "line C-3", f"the Products of the product group {table.scope}"):
                for style in (0, 1):
                    with self.subTest(table=table.scope, rule=table.counting_rule, ref=ref, style=style):
                        self.assert_table(tier_text(table, "the subject", style, ref), table, ref)

    def test_the_agreement_and_the_schedules_count_an_item_a_line_or_a_product_group(self) -> None:
        group = GROUP_TIER
        cases = (
            (plan_of([schedule_b()], tier_tables=(TIER_D,)), AGREEMENT, "4.3", TIER_D, f"item {ITEM_D.item_number}"),
            (
                plan_of([schedule_b()], tier_tables=(TIER_INVOICED,)),
                AGREEMENT,
                "4.3",
                TIER_INVOICED,
                f"item {ITEM_D.item_number}",
            ),
            (
                plan_of([schedule_b()], tier_tables=(group,)),
                AGREEMENT,
                "4.3",
                group,
                "the Products of the product group Fasteners",
            ),
            (plan_of([schedule_b(), schedule_c()]), "Schedule C rev 1", "2", TIER_C, "line C-3"),
            (
                plan_of([schedule_b(), schedule_c(line_referenced=False)]),
                "Schedule C rev 1",
                "2",
                TIER_C,
                f"item {ITEM_C.item_number}",
            ),
        )
        for plan, label, number, table, ref in cases:
            with self.subTest(label=label, ref=ref, rule=table.counting_rule):
                entry = section(corpus_of(plan), label, number)
                self.assertRegex(entry.heading, r"^Volume pricing")
                self.assert_table(entry.body, table, ref)

    def test_a_restatement_by_reference_counts_the_line_or_the_row_it_restates(self) -> None:
        cases = (
            (schedule_c(), LOWERED_C, "Line C-3:", "line C-3"),
            (schedule_c(line_referenced=False), LOWERED_C, "Row 4:", "the Product of row 4 of Schedule C"),
        )
        for schedule, rows, opening, ref in cases:
            with self.subTest(ref=ref):
                plan = plan_of(
                    [schedule_b(), schedule], [amendment(1, CHANGE, ScheduleReplacement("C", rows, by_reference=True))]
                )
                corpus = corpus_of(plan)
                [restated] = [entry for entry in sections_of(corpus, "Amendment 1") if entry.heading.startswith("Repl")]
                [row] = [line for line in restated.body.split("\n") if "volume pricing" in line]
                self.assertTrue(row.startswith(opening), row)
                self.assertEqual(counted_forms(row), [(ref, "received")])
                for name in names(ITEM_C):
                    self.assertNotIn(name, restated.body, "a restatement by reference names no item")


# Item D under an invoiced, incremental tier table: units 1 to 99 at USD 4.00, from 100 at USD 3.80. The payable of
# an invoice line of 20 units at USD 4.00 then shows the quantity counted before it exactly (netted_payable).
TIER_NETTED = TierTable(
    "item", ITEM_D.item_number, "EA", (Tier(1, 400), Tier(100, 380)), "calendar_year", "incremental", "invoiced"
)
NETTED_UNITS = 20
# The same tiers under the receipts rule: the receipts of the item's other order lines in the period up to and
# including the invoice date count (coordinator decision D60's "up to and including the invoice date").
TIER_RECEIVED = replace(TIER_NETTED, counting_rule="received")
# The task invoice's period starts: 2026-01-01 for the calendar year, 2026-04-01 for the quarter of 2026-06-15.
PERIOD_FIRST_DAYS = (("calendar_year", date(2026, 1, 1)), ("calendar_quarter", date(2026, 4, 1)))


def netted_payable(before: int) -> int:
    """The amount TIER_NETTED gives NETTED_UNITS units counted after before units (computed here)."""
    return sum(400 if unit < 100 else 380 for unit in range(before + 1, before + NETTED_UNITS + 1))


class ReturnedQuantityGoldTests(unittest.TestCase):
    """The gold engine counts an invoiced tier table net of the quantities returned (D60, amending D46).

    The counted invoices are the vendor's invoices dated in the period before
    the invoice date; the quantities they bill for the table's items count,
    net of the quantities returned in that same span against the
    purchase-order lines that those invoices bill for them (negative receipts
    of the ledger). Credit memos play no part, and no count needs a vendor
    record. The world holds one paid invoice of 90 units of item D (and, with
    other_line, 10 units of item E) dated 2026-02-12, and a task invoice of 20
    units of item D dated 2026-06-15; the period is the calendar year 2026.
    The day boundaries of the count (coordinator ruling D78): an invoice and a
    netted return dated on the period's first day count, and under the
    receipts rule a receipt dated on the invoice date counts.
    """

    DAY = date(2026, 6, 15)

    def world(
        self,
        returns: Sequence[tuple[int, date, int]] = (),
        *,
        memos: Sequence[tuple[str, int]] = (),
        other_line: bool = False,
        split: bool = False,
        history_dates: tuple[date, date, date] = (date(2026, 2, 1), date(2026, 2, 10), date(2026, 2, 12)),
        table: TierTable = TIER_NETTED,
    ) -> Evaluation:
        """The task invoice's gold, after returns (units, date, order line index) against the history order.

        history_dates are the history order's order, receipt and invoice
        dates; with split, two invoices of 50 and 40 units bill its line of
        item D, three days apart. table is item D's tier table.
        """
        world = World(plan_of([schedule_b()], tier_tables=(table,)))
        ordered_on, received_on, invoiced_on = history_dates
        lines = [(ITEM_D, 90, 400)] + ([(ITEM_E, 10, 650)] if other_line else [])
        history = world.order(lines, on=ordered_on, status="closed")
        world.receive(history, on=received_on)
        parts = [(50, 0), (40, 3)] if split else [(90, 0)]
        for index, (units, later) in enumerate(parts, start=1):
            billed = [
                BilledLine.goods(
                    world.ledger.item(item.item_number),
                    units if item == ITEM_D else quantity,
                    "EA",
                    price,
                    po_line=line,
                    delivery_note_numbers=(),
                )
                for (item, quantity, price), line in zip(lines, history.lines, strict=True)
                if item == ITEM_D or index == 1
            ]
            record = world.ledger.add_invoice(
                world.vendor,
                f"TV-INV-{index}",
                invoice_date=invoiced_on + timedelta(days=later),
                due_date=invoiced_on + timedelta(days=later + 30),
                po_number_as_billed=history.order.po_number,
                lines=billed,
                discount_cents=0,
                posted_on=invoiced_on + timedelta(days=later + 1),
            )
            paid_on = invoiced_on + timedelta(days=later + 32)
            account = world.ledger.account_on(world.vendor, paid_on)
            world.ledger.add_payment(
                record, account, amount_cents=record.invoice.total_cents, discount_cents=0, paid_on=paid_on
            )
        for units, on, index in returns:
            line = history.lines[index]
            world.ledger.add_goods_receipt(
                history,
                received_on=on,
                delivery_note_number=world.number("DN"),
                lines=[ReceivedLine(line, -units, line.uom)],
                receipt_kind="return",
            )
        for index, (reason, amount) in enumerate(memos, start=1):
            world.side.add_credit_memo(VENDOR, f"CM-{4400 + index}", "TV-INV-1", amount, reason, date(2026, 3, 1))
        po = world.received_order([(ITEM_D, NETTED_UNITS, 400)], day=self.DAY)
        return world.evaluate(self.DAY, [(ITEM_D, NETTED_UNITS, 400)], po=po)

    def assert_counted(self, evaluation: Evaluation, before: int) -> None:
        """The line was priced after before units: its entitled amount, the decision, the code and no vendor record."""
        [line] = evaluation.lines
        self.assertEqual(line.entitled_cents, netted_payable(before))
        self.assertEqual(evaluation.payable_cents, netted_payable(before))
        billed = NETTED_UNITS * 400
        check_one_answer(evaluation, "volume_tier" if netted_payable(before) < billed else None)
        expected = "pay_in_part" if netted_payable(before) < billed else "pay_in_full"
        self.assertEqual(evaluation.decision, expected)
        self.assertFalse(evaluation.needs_vendor_records, "a ledger return is no vendor-side record")

    def test_a_return_against_a_counted_invoices_order_line_lowers_the_count(self) -> None:
        self.assertEqual((netted_payable(90), netted_payable(85), netted_payable(75)), (7_780, 7_880, 8_000))
        self.assert_counted(self.world(), 90)
        self.assert_counted(self.world([(5, date(2026, 3, 1), 0)]), 85)
        # 15 units returned: 75 + 20 stays below 100, so the billed price is the price in force.
        self.assert_counted(self.world([(15, date(2026, 3, 1), 0)]), 75)
        # Two returns of the line, one the day before the invoice date: both count.
        self.assert_counted(self.world([(5, date(2026, 3, 1), 0), (4, self.DAY - timedelta(days=1), 0)]), 81)

    def test_a_return_counts_once_however_many_counted_invoices_bill_its_order_line(self) -> None:
        self.assert_counted(self.world(split=True), 90)
        self.assert_counted(self.world([(5, date(2026, 3, 1), 0)], split=True), 85)

    def test_a_return_outside_the_span_or_against_another_line_does_not_count(self) -> None:
        cases = {
            "on the invoice date": self.world([(5, self.DAY, 0)]),
            "after the invoice date": self.world([(5, self.DAY + timedelta(days=2), 0)]),
            "of another item on the same invoice": self.world([(5, date(2026, 3, 1), 1)], other_line=True),
            # Received and returned in December 2025, invoiced in January 2026: the invoice counts, the return does not.
            "before the period": self.world(
                [(5, date(2025, 12, 20), 0)],
                history_dates=(date(2025, 12, 1), date(2025, 12, 10), date(2026, 1, 5)),
            ),
        }
        for name, evaluation in cases.items():
            with self.subTest(case=name):
                self.assert_counted(evaluation, 90)

    def test_a_return_against_an_order_line_no_counted_invoice_bills_does_not_count(self) -> None:
        # Invoiced in December 2025, before the period: neither the invoice nor its line's return counts.
        evaluation = self.world(
            [(5, date(2026, 1, 20), 0)], history_dates=(date(2025, 11, 1), date(2025, 11, 10), date(2025, 12, 5))
        )
        self.assert_counted(evaluation, 0)

    def test_an_invoice_and_a_return_dated_on_the_period_s_first_day_both_count(self) -> None:
        """Coordinator ruling D78: the span of the invoiced rule starts on the period's first day, that day included.

        D60's sentences: the invoices "dated in the <period> ... and before
        the invoice date" count, net of the quantities "returned in that
        <period> before the invoice date". The history order is received 21
        days before the period's first day; an invoice or a return dated on
        that first day counts and one dated on its eve does not, for a
        calendar year and a calendar quarter.
        """
        for period, first in PERIOD_FIRST_DAYS:
            table = replace(TIER_NETTED, period=period)
            ordered, received, eve = first - timedelta(days=30), first - timedelta(days=21), first - timedelta(days=1)
            cases = {
                "invoiced on the first day": (self.world(history_dates=(ordered, received, first), table=table), 90),
                "invoiced on the eve": (self.world(history_dates=(ordered, received, eve), table=table), 0),
                "returned on the first day, invoiced later": (
                    self.world(
                        [(5, first, 0)], history_dates=(ordered, received, first + timedelta(days=4)), table=table
                    ),
                    85,
                ),
                "invoiced and returned on the first day": (
                    self.world([(5, first, 0)], history_dates=(ordered, received, first), table=table),
                    85,
                ),
                "returned on the eve, invoiced later": (
                    self.world(
                        [(5, eve, 0)], history_dates=(ordered, received, first + timedelta(days=4)), table=table
                    ),
                    90,
                ),
            }
            for name, (evaluation, before) in cases.items():
                with self.subTest(period=period, case=name):
                    self.assert_counted(evaluation, before)

    def received_world(self, received_on: date, *, period: str = "calendar_year") -> Evaluation:
        """The task invoice's gold under the receipts rule: another order of 90 units of item D received on a date."""
        world = World(plan_of([schedule_b()], tier_tables=(replace(TIER_RECEIVED, period=period),)))
        history = world.order([(ITEM_D, 90, 400)], on=received_on - timedelta(days=9), status="closed")
        world.receive(history, on=received_on)
        po = world.received_order([(ITEM_D, NETTED_UNITS, 400)], day=self.DAY)
        return world.evaluate(self.DAY, [(ITEM_D, NETTED_UNITS, 400)], po=po)

    def test_a_receipts_rule_receipt_on_the_invoice_date_or_the_period_s_first_day_counts(self) -> None:
        """Coordinator ruling D78: the receipts rule counts receipts up to and including the invoice date (D60).

        A receipt of another order line of the item dated on the invoice date
        counts, one dated the day after does not; a receipt on the period's
        first day counts, one on its eve does not.
        """
        cases = [
            ("calendar_year", "on the invoice date", self.DAY, 90),
            ("calendar_year", "the day after the invoice date", self.DAY + timedelta(days=1), 0),
            ("calendar_year", "the day before the invoice date", self.DAY - timedelta(days=1), 90),
        ]
        for period, first in PERIOD_FIRST_DAYS:
            cases += [(period, "on the first day", first, 90), (period, "on the eve", first - timedelta(days=1), 0)]
        for period, name, received_on, before in cases:
            with self.subTest(period=period, case=name):
                self.assert_counted(self.received_world(received_on, period=period), before)

    def test_a_credit_memo_never_changes_the_count(self) -> None:
        for memos in ([("returned_goods", 15 * 400)], [("price_correction", 15 * 400)], [("returned_goods", 401)]):
            with self.subTest(memos=memos):
                self.assert_counted(self.world(memos=memos), 90)
        self.assert_counted(self.world([(5, date(2026, 3, 1), 0)], memos=[("returned_goods", 5 * 400)]), 85)

    def test_no_c04_task_of_a_built_world_needs_a_vendor_record_for_its_count(self) -> None:
        invoiced = 0
        for _seed, generated in heading_worlds():
            for built in generated.tasks:
                if built.task.class_id != "C04":
                    continue
                with self.subTest(seed=generated.master_seed, task=built.task.task_id):
                    self.assertFalse(built.case.evaluation.needs_vendor_records)
                    bodies = " ".join(need.section.body for need in built.case.evaluation.needs)
                    self.assertIsNone(RETIRED_NETTING.search(bodies))
                    if "billed on the Supplier's invoices" in bodies:
                        invoiced += 1
                        self.assertIn("net of the quantities returned in that", bodies)
                        self.assertIn(CREDIT_MEMO_SENTENCE, " ".join(bodies.split()))
        self.assertGreater(invoiced, 0, "the worlds hold C04 tasks under the invoiced counting rule")


# Every document defines the trade terms it uses (SPEC 3.4, 5.3 F4; coordinator decision D46) -----------------------


UNIT_CODE = re.compile(
    r"(?<![A-Za-z0-9-])(" + "|".join(sorted(UNIT_MEANINGS, key=len, reverse=True)) + r")(?![A-Za-z0-9-])"
)


def defined_codes(text: str) -> set[str]:
    """The unit codes a text defines: "EA means one unit", "CS a case" in such a list, "MO, one month of service",
    the agreement's table row "EA | one unit", or inline after the unit's word, "per unit (EA)", "cases (CS)"."""
    found = set()
    for code, meaning in UNIT_MEANINGS.items():
        words = UNIT_WORDS[code]
        forms = (
            rf"\b{code} means {meaning}\b",
            rf"(?:, |and |: ){code} {meaning}\b",
            rf"\b{code}, {meaning}\b",
            rf"(?m)^{code} \| {meaning}$",
            rf"\b(?:{words[0]}|{words[1]}) \({code}\)",
        )
        if any(re.search(form, text) for form in forms):
            found.add(code)
    return found


def document_problems(document_text: str, kind: str, strip: Sequence[str]) -> list[str]:
    """Every trade term a document uses without defining it; strip lists item names, removed before codes are read."""
    text = document_text.replace("Supplier master", "supplier master")
    for phrase in sorted(strip, key=len, reverse=True):
        text = text.replace(phrase, " ")
    flat = " ".join(text.split())
    problems = []
    used = set(UNIT_CODE.findall(text))
    if used - defined_codes(text):
        problems.append(f"unit codes {sorted(used - defined_codes(text))} are used and not defined")
    definitions = {
        r"\bBuyer\b": (r"\(the Buyer\)", r"\bthe Buyer is\b", r"(?m)^Buyer: "),
        r"\bSupplier\b": (r"\(the Supplier\)", r"\bthe Supplier is\b", r"(?m)^Supplier: "),
        r"\bProducts?\b": (r"\bProducts means the goods\b", r"(?m)^Products: the goods\b"),
        r"\bDAP\b": (r"\bDAP \(delivered at place\) means\b",),
        r"\bcredit memos?\b": (re.escape(CREDIT_MEMO_DEFINITION),),
        r"\bproduct group\b": (re.escape(PRODUCT_GROUP_DEFINITION),),
        r"\bremit-to\b": (
            r"\bRemit-to bank details: the bank name\b",
            r"\bthe remit-to bank details of an invoice are\b",
        ),
        r"\blist prices?\b": (r"\bThese are the list prices of\b", r"\blist prices, \d{4}: the prices that\b"),
    }
    for term, forms in definitions.items():
        if re.search(term, flat) and not any(re.search(form, text) for form in forms):
            problems.append(f"{term} is used and not defined")
    for term in sorted(set(re.findall(r"\b\d+(?:\.\d+)?/\d+ net \d+\b", flat))):
        if f"{term} means" not in flat:
            problems.append(f"{term} is used and not defined")
    if flat.count("merchandise value") != flat.count("(the total of its goods lines, excluding freight and tax)"):
        problems.append("merchandise value is used and not defined")
    if "covered Products" in flat:
        problems.append("a tier table counts the covered Products")
    for ref, _rule in counted_forms(document_text):
        if not SCOPES.fullmatch(ref):
            problems.append(f"a tier table counts {ref!r}")
    if flat.count("billed on the Supplier's invoices") != flat.count("net of the quantities returned in that"):
        problems.append("an invoiced counting rule nets no returned quantities")
    if RETIRED_NETTING.search(flat):
        problems.append("a tier table nets credit memos (retired by D60)")
    if kind == "payables_policy" and "MO" not in defined_codes(text):
        problems.append("the policy does not define MO")
    return problems


class DefinedTermsTests(unittest.TestCase):
    """Every document of two complete worlds and a background world defines the trade terms it uses (F4, D46)."""

    def test_every_document_of_every_kind_defines_the_terms_it_uses(self) -> None:
        worlds = [(str(seed), generated.corpus, generated.world.plans) for seed, generated in heading_worlds()[:2]]
        background = build_foundations_world(BACKGROUND_SEED)
        worlds.append(("background", background.corpus, {plan.party.vendor_code: plan for plan in background.plans}))
        kinds: dict[str, int] = {}
        seen: set[str] = set()
        for name, corpus, plans in worlds:
            for document in corpus.documents:
                code = corpus.vendor_code_of(document.document_id)
                plan = None if code is None else plans[code]
                strip = [] if plan is None else [name for item in plan.items for name in names(item)]
                kind = document.doc_kind + (" (draft)" if corpus.is_decoy(document.document_id) else "")
                kinds[kind] = kinds.get(kind, 0) + 1
                seen |= {
                    term
                    for term in ("Unit codes:", "(the Buyer)", "In this schedule", "credit memo")
                    if term in document.full_text
                }
                with self.subTest(world=name, document=document.label, vendor=code):
                    self.assertEqual(document_problems(document.full_text, document.doc_kind, strip), [])
        expected = {"payables_policy", "master_agreement", "price_schedule", "terms_schedule", "amendment"}
        self.assertLessEqual({*expected, "amendment (draft)", "price_list (draft)"}, set(kinds), kinds)
        self.assertEqual(seen, {"Unit codes:", "(the Buyer)", "In this schedule", "credit memo"})

    def test_a_schedule_defines_its_parties_products_and_unit_codes_from_its_rows(self) -> None:
        plan = plan_of([schedule_b(), schedule_c(line_referenced=False)], tier_tables=())
        group_plan = plan_of([schedule_b()], tier_tables=(GROUP_TIER,))
        corpus = corpus_of(plan)
        first = sections_of(corpus, "Schedule B rev 1")[0]
        closing = first.body.split("\n")[-1]
        self.assertEqual(
            closing,
            f"In this schedule, the Supplier is {VENDOR_NAME}. Unit codes: EA means one unit and BX a box.",
        )
        line_first = sections_of(corpus_of(plan_of([schedule_b(), schedule_c()])), "Schedule C rev 1")[0]
        # A line-referenced schedule names no item and so no Supplier part number; its tier row speaks of the Buyer's
        # purchase-order lines; its rows write EA and its packs CS.
        self.assertEqual(
            line_first.body.split("\n")[-1],
            f"In this schedule, the Buyer is {CONSTANTS.company_name}. Unit codes: EA means one unit and CS a case.",
        )
        agreement = section(corpus_of(group_plan), AGREEMENT, "4.3")
        self.assertIn(PRODUCT_GROUP_DEFINITION, agreement.body)
        self.assertIn("the Products of the product group Fasteners", agreement.body)

    def test_an_amendment_names_its_parties_and_defines_what_its_changes_use(self) -> None:
        company = CONSTANTS.company_name
        restated = amendment(1, CHANGE, ScheduleReplacement("C", LOWERED_C, by_reference=True))
        taxed = amendment(1, CHANGE, TaxTermsChange(TaxTerms("billable"), by_reference=False))
        for index in range(6):
            stream = Stream(SEED, f"defined/{index}")
            [effect, *_] = amendment_sections(
                plan_of([schedule_b(), schedule_c()], [restated]), restated, company, stream.child("restated")
            )
            self.assertIn(f"{company} (the Buyer)", effect.body)
            self.assertIn(f"{VENDOR_NAME} (the Supplier)", effect.body)
            self.assertTrue(effect.body.endswith("Unit codes: EA means one unit and CS a case."), effect.body)
            [effect, change] = amendment_sections(plan_of([schedule_b()], [taxed]), taxed, company, stream.child("tax"))
            self.assertEqual("Products" in change.body, "Products means the goods" in effect.body)
            self.assertNotIn("Unit codes", effect.body, "a tax change writes no unit code")


if __name__ == "__main__":
    unittest.main()
