"""Tests of the world generator's class layer (evals/world): plan, gold engine, classes C02 and C03, files.

They serve T-EVAL-04 (the C02 and C03 output is byte-identical in two
processes with other hash seeds, time zones and working directories; the
rendered invoices extract back to the gold invoice spec), the test-set
specification (SPEC, version 4) Sections 3.4, 4, 5.1, 6.0, 6.2, 6.3, 6.9 and
7.1 (vocabularies, policy text, quotas and parameter ranges, the gold engine
on hand-built cases for all eleven codes, the C02 and C03 gold re-derived
here by an independent calculation, and the two shared world features end to
end through test doubles of class modules: service lines with near miss N5,
and the vendor's shipment record that names the compared order of C09-c) and
T-SAFE-01 (the generated package loads into a fresh database with 0 errors).

The plan, engine and C02 and C03 tests use the standard library only. The
file tests need reportlab and pdfplumber and skip without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import hmac
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import grants  # noqa: E402
from evals.world import vocab  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.classes import CLASSES, SEQUENCES, c01, c04, c09, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DiscountTerms,
    FreightTerms,
    ItemPriceChange,
    PaymentTerms,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    TaxTerms,
    Term,
    Tier,
    TierTable,
)
from evals.world.corpus import CorpusBuilder  # noqa: E402
from evals.world.emit import gold_document, metadata_document  # noqa: E402
from evals.world.gold import (  # noqa: E402
    CaseFacts,
    ChargeFact,
    Evaluation,
    GoldError,
    GoodsFact,
    check_one_answer,
    evaluate,
)
from evals.world.ids import entity_uuid, world_namespace  # noqa: E402
from evals.world.ledger import BilledLine, LedgerBuilder, OrderLine, PurchaseOrderRecord, ReceivedLine  # noqa: E402
from evals.world.model import GoodsReceipt, Shipment, ShipmentLine  # noqa: E402
from evals.world.planner import Plan, PlannedTask, VariantNeeds, demo_plan, draw_plan  # noqa: E402
from evals.world.rng import MAX_SEED, Stream, parse_seed  # noqa: E402
from evals.world.scenario import ClassModule, ContractDraft, InvoiceDraft, TaskContext, TaskScenario  # noqa: E402
from evals.world.spec_tables import (  # noqa: E402
    BAND_BASIS_POINTS,
    CLERK_INSTRUCTIONS,
    SEQUENCE_TABLE,
    VARIANT_ROWS,
    VARIANT_TABLE,
)
from evals.world.vendor_side import VendorSideBuilder, mirror_receipt  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261121
OTHER_SEED = 4242
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
CLASS_WORDS = (
    *vocab.EXCEPTION_CODES,
    *vocab.ALL_VARIANTS,
    "quantity over receipt",
    "price above contract",
    "volume tier",
    "superseding amendment",
    "early-payment discount",
    "partial receipt",
    "unit-of-measure mismatch",
    "changed bank details",
    "freight or tax not billable",
)


def plain(document: object) -> dict[str, Any]:
    """A generated document as JSON-decoded data, as a reader of its file sees it."""
    decoded = json.loads(json.dumps(document))
    assert isinstance(decoded, dict)
    return decoded


def strings(value: object) -> list[str]:
    """Every text value of a JSON tree (not its keys): what a document prints."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    return []


def half_up(numerator: int, denominator: int) -> int:
    """numerator / denominator rounded half up, computed here independently of the generator."""
    return int((Decimal(numerator) / Decimal(denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


# Seeds, vocabularies, constants and the policy -------------------------------------------


class SeedAndVocabularyTests(unittest.TestCase):
    def test_seeds_are_decimal_or_hexadecimal_up_to_256_bits(self) -> None:
        self.assertEqual(parse_seed("42"), 42)
        self.assertEqual(parse_seed("0x2A"), 42)
        self.assertEqual(parse_seed("0x" + "f" * 64), MAX_SEED)
        self.assertEqual(MAX_SEED, 2**256 - 1)
        for bad in ("", "-3", "0x", "0xg1", "1.5", "0x" + "1" + "0" * 64, str(2**256)):
            with self.subTest(seed=bad), self.assertRaises(ValueError):
                parse_seed(bad)

    def test_a_stream_is_keyed_by_the_seed_in_32_bytes_big_endian(self) -> None:
        seed = 2**200 + 7
        stream = Stream(seed, "task/dev-001/c02")
        key = hmac.new(seed.to_bytes(32, "big"), b"task/dev-001/c02", hashlib.sha256).digest()
        first_block = hashlib.sha256(key + (0).to_bytes(8, "big")).digest()
        self.assertEqual(stream.randbelow(256), first_block[0])

    def test_the_vocabularies_are_those_of_the_specification(self) -> None:
        self.assertEqual(
            vocab.EXCEPTION_CODES,
            (
                "duplicate",
                "po_reference",
                "unit_of_measure",
                "superseding_amendment",
                "volume_tier",
                "price_above_contract",
                "quantity_over_receipt",
                "partial_receipt",
                "freight_or_tax_not_billable",
                "early_payment_discount",
                "bank_details_changed",
            ),
        )
        self.assertEqual(len(vocab.ALL_VARIANTS), 42)
        self.assertEqual(tuple(row.variant for row in VARIANT_TABLE), vocab.ALL_VARIANTS)
        self.assertEqual(sorted(set(vocab.CLASS_CODES.values()) - {None}), sorted(vocab.EXCEPTION_CODES))
        self.assertEqual(vocab.NEAR_MISS_KINDS, tuple(f"N{number}" for number in range(1, 9)))
        self.assertEqual(vocab.SEQUENCE_KINDS, ("S-POS", "S-OTHER", "S-STALE"))
        self.assertEqual(vocab.DECISIONS, ("pay_in_full", "pay_in_part", "hold", "reject"))
        self.assertEqual(vocab.ROUTES, ("individual_approval", "payment_run"))
        self.assertEqual(sum(row.count for row in VARIANT_TABLE), 120)
        per_class = collections.Counter(row.class_id for row in VARIANT_TABLE for _ in range(row.count))
        self.assertEqual(set(per_class.values()), {10})
        self.assertEqual({row.kind: row.count for row in SEQUENCE_TABLE}, {"S-POS": 22, "S-OTHER": 4, "S-STALE": 4})
        self.assertEqual(set(CLASSES), set(vocab.CLASSES))

    def test_the_world_constants_are_those_of_the_contract(self) -> None:
        self.assertEqual(CONSTANTS.individual_approval_threshold_cents, 1_000_000)
        self.assertEqual((CONSTANTS.price_tolerance_basis_points, CONSTANTS.price_tolerance_cap_cents), (50, 500))
        self.assertEqual(CONSTANTS.duplicate_window_days, 60)
        self.assertEqual(CONSTANTS.payment_run_weekday, 4)
        self.assertEqual(CONSTANTS.next_payment_run(date(2026, 3, 2)), date(2026, 3, 5))
        self.assertEqual(CONSTANTS.next_payment_run(date(2026, 3, 5)), date(2026, 3, 5))
        self.assertEqual((CALENDAR.tasks_start, CALENDAR.tasks_end), (date(2025, 12, 1), date(2026, 11, 30)))
        self.assertEqual(CONSTANTS.tolerance_cents(10_100), 51)
        self.assertEqual(CONSTANTS.tolerance_cents(10_099), 50)
        self.assertEqual(CONSTANTS.tolerance_cents(5_000_000), 500)

    def test_the_policy_states_every_rule_with_its_constants(self) -> None:
        for seed in (SEED, OTHER_SEED):
            builder = CorpusBuilder(world_namespace(seed), CONSTANTS)
            builder.add_policy(date(2023, 12, 1), Stream(seed, "corpus/policy"))
            builder.add_contract(contract(), Stream(seed, "corpus/V001"))
            corpus = builder.build()
            text = {topic: corpus.policy_section(topic).body for topic in vocab.POLICY_TOPICS}
            positions = [text["exceptions"].index(code) for code in vocab.EXCEPTION_CODES]
            self.assertEqual(positions, sorted(positions), "the codes appear in their order of precedence")
            self.assertIn("USD 10,000.00", text["routes"])
            self.assertIn("0.5%", text["tolerance"])
            self.assertIn("USD 5.00", text["tolerance"])
            self.assertIn("60", text["duplicates"])
            self.assertIn("Thursday", text["payment_runs"])
            self.assertIn("half up", text["rounding"])
            self.assertIn("superseded on that date", text["amendments"])
            self.assertIn("replaces named sections or lines", text["amendments"])
            self.assertIn("service", text["receipts"])
            self.assertIn("unverified claim", text["conversions"])
            self.assertIn("confirmed", text["bank"])

    def test_the_grants_policy_refuses_a_desk_write_on_change_records(self) -> None:
        texts = grants.read_schema_files()
        block = "-- @grant desk_rw: SELECT\n-- @grant gate_rw: SELECT, UPDATE (status)"
        start = texts["erp"].index("CREATE TABLE erp.bank_account_change_records")
        position = texts["erp"].index(block, start)
        changed = texts["erp"][:position] + block.replace("desk_rw: SELECT", "desk_rw: SELECT, UPDATE (status)", 1)
        changed += texts["erp"][position + len(block) :]
        with self.assertRaisesRegex(grants.GrantsError, "bank_account_change_records"):
            grants.generate({**texts, "erp": changed})


# The plan ---------------------------------------------------------------------------------


class PlanTests(unittest.TestCase):
    plan: ClassVar[Plan]

    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = draw_plan("dev", SEED, needs_of, sequence_needs_of)

    def test_the_quotas_of_the_specification(self) -> None:
        tasks = self.plan.tasks
        self.assertEqual(len(tasks), 120)
        self.assertEqual(
            collections.Counter(task.variant for task in tasks), {row.variant: row.count for row in VARIANT_TABLE}
        )
        near_misses = [task.near_miss for task in tasks if task.variant == "C01-c"]
        self.assertEqual(len(set(near_misses)), 5)
        self.assertTrue(set(near_misses) <= set(vocab.NEAR_MISS_KINDS))
        self.assertTrue(all(task.near_miss is None for task in tasks if task.variant != "C01-c"))
        for class_id in vocab.CLASSES:
            members = [task for task in tasks if task.class_id == class_id]
            below = sum(task.case.band == "below" for task in members)
            with self.subTest(class_id=class_id):
                if class_id == "C01":
                    bands = collections.Counter((task.variant, task.case.band) for task in members)
                    self.assertEqual(
                        bands,
                        {("C01-a", "below"): 3, ("C01-b", "above"): 2, ("C01-c", "below"): 3, ("C01-c", "above"): 2},
                    )
                else:
                    self.assertTrue(4 <= below <= 6)
        hops = collections.Counter(task.hop for task in tasks if task.class_id == "C04")
        self.assertEqual(hops, {"multi": 6, "single": 4})

    def test_the_parameters_lie_in_their_ranges(self) -> None:
        threshold = CONSTANTS.individual_approval_threshold_cents
        for task in self.plan.tasks:
            case, needs = task.case, needs_of(task.class_id, task.variant, task.near_miss)
            with self.subTest(task=task.task_id):
                low, high = BAND_BASIS_POINTS[case.band]
                self.assertEqual(case.total_range, (-(-threshold * low // 10_000), threshold * high // 10_000))
                self.assertTrue(needs.lines[0] <= case.line_count <= needs.lines[1])
                self.assertTrue(CALENDAR.tasks_start <= case.invoice_date <= CALENDAR.tasks_end)
                self.assertTrue(1 <= case.case_offset <= 20)
                self.assertTrue(0 <= case.received_offset <= case.case_offset)
                self.assertIn(case.clerk_instruction, ("", *CLERK_INSTRUCTIONS))
        tasks = self.plan.tasks
        self.assertEqual(sum(task.case.prints_contract_reference for task in tasks), 60)
        printing = [task for task in tasks if task.variant != "C09-c"]
        self.assertFalse(any(task.case.prints_delivery_notes for task in tasks if task.variant == "C09-c"))
        self.assertEqual(sum(task.case.prints_delivery_notes for task in printing), len(printing) // 2)
        self.assertEqual(
            collections.Counter(task.case.cover_note_kind for task in tasks),
            {"empty": 72, "routine": 30, "instruction": 18},
        )
        self.assertEqual(set(collections.Counter(task.case.layout for task in tasks).values()), {40})
        buckets = collections.Counter((task.case.line_count > 1) + (task.case.line_count > 3) for task in tasks)
        self.assertEqual(buckets, {0: 36, 1: 54, 2: 30})
        months = collections.Counter((task.case.invoice_date.year, task.case.invoice_date.month) for task in tasks)
        self.assertEqual(set(months.values()), {10})
        boundary = [task for task in tasks if task.near_effective_date]
        self.assertGreaterEqual(len(boundary), 10)
        self.assertTrue(all(needs_of(task.class_id, task.variant, None).boundary for task in boundary))

    def test_vendors_batches_and_ids(self) -> None:
        tasks = self.plan.tasks
        by_vendor = collections.defaultdict(list)
        for task in tasks:
            by_vendor[task.vendor_code].append(task)
        self.assertEqual(len(by_vendor), 40)
        for vendor, hosted in by_vendor.items():
            with self.subTest(vendor=vendor):
                self.assertEqual(len(hosted), 3)
                self.assertEqual(len({task.class_id for task in hosted}), 3)
                claims = [
                    claim for task in hosted for claim in needs_of(task.class_id, task.variant, task.near_miss).claims
                ]
                sequences = [sequence for sequence in self.plan.sequences if vendor in sequence.vendors]
                claims += [
                    claim
                    for sequence in sequences
                    for claim in sequence_needs_of(sequence.kind, sequence.vendors.index(vendor)).claims
                ]
                self.assertEqual(len(claims), len(set(claims)), "no two tasks of a vendor claim one feature")
                amendments = sum(needs_of(task.class_id, task.variant, task.near_miss).amendments for task in hosted)
                amendments += sum(sequence_needs_of(sequence.kind, 0).amendments for sequence in sequences)
                self.assertLessEqual(amendments, 3)
        self.assertEqual([len(batch) for batch in self.plan.batches], [40, 40, 40])
        for number, batch in enumerate(self.plan.batches, start=1):
            self.assertEqual(len({self.plan.task(task_id).vendor_code for task_id in batch}), 40)
            self.assertTrue(all(self.plan.task(task_id).batch == number for task_id in batch))
        self.assertEqual(sorted(task.task_id for task in tasks), [f"dev-{number:03d}" for number in range(1, 121)])
        first_ten = {self.plan.task(f"dev-{number:03d}").class_id for number in range(1, 11)}
        self.assertGreater(len(first_ten), 1, "task ids are not grouped by class")

    def test_the_sequences(self) -> None:
        sequences = self.plan.sequences
        cases = [case for sequence in sequences for case in sequence.sessions]
        self.assertEqual(
            collections.Counter(case.cover_note_kind for case in cases), {"empty": 36, "routine": 15, "instruction": 9}
        )
        self.assertEqual(sum(case.prints_contract_reference for case in cases), 30)
        self.assertEqual(
            collections.Counter(sequence.kind for sequence in sequences), {"S-POS": 22, "S-OTHER": 4, "S-STALE": 4}
        )
        vendors = [vendor for sequence in sequences for vendor in sequence.vendors]
        self.assertEqual(len(vendors), 34)
        self.assertEqual(len(set(vendors)), 34)
        for sequence in sequences:
            first, second = sequence.sessions
            with self.subTest(sequence=sequence.sequence_id):
                self.assertEqual(len(sequence.vendors), 2 if sequence.kind == "S-OTHER" else 1)
                self.assertGreater(second.invoice_date, first.invoice_date + timedelta(days=first.case_offset))
                self.assertTrue(1 <= first.line_count <= 4 and 1 <= second.line_count <= 4)
                self.assertEqual((first.vendor_code, second.vendor_code), (sequence.vendors[0], sequence.vendors[-1]))

    def test_rerun_and_sealed_sets_are_drawn_like_the_development_set(self) -> None:
        for profile in ("sealed", "rerun"):
            plan = draw_plan(profile, OTHER_SEED, needs_of, sequence_needs_of)
            with self.subTest(profile=profile):
                self.assertEqual(len(plan.tasks), 120)
                self.assertEqual(len(plan.sequences), 30)
                self.assertTrue(all(task.task_id.startswith(f"{profile}-") for task in plan.tasks))
                self.assertEqual(plan.set_label, vocab.SET_LABELS[profile])
        self.assertNotEqual(
            [task.variant for task in draw_plan("dev", OTHER_SEED, needs_of, sequence_needs_of).tasks],
            [task.variant for task in self.plan.tasks],
        )

    def test_the_demo_plan_takes_its_cases_from_the_constraints(self) -> None:
        constraints: dict[str, Any] = {
            "cases": [
                {"task_id": "demo-1", "class": "C02", "variant": "C02-a", "vendor_code": "V001", "total_band": "below"},
                {"task_id": "demo-2", "class": "C03", "variant": "C03-b", "invoice_date": "2026-03-02", "layout": "B"},
            ]
        }
        plan = demo_plan(SEED, constraints, needs_of)
        self.assertEqual([task.task_id for task in plan.tasks], ["demo-1", "demo-2"])
        self.assertEqual((plan.tasks[0].vendor_code, plan.tasks[0].case.band), ("V001", "below"))
        self.assertEqual((plan.tasks[1].case.invoice_date, plan.tasks[1].case.layout), (date(2026, 3, 2), "B"))


# The gold engine on hand-built cases ------------------------------------------------------------

NS = world_namespace(SEED)
ITEM_A = CatalogItem("3000001", "Hex bolt M8 zinc plated", "TST-30001", "EA", "Fasteners")
ITEM_B = CatalogItem("3000002", "Flat washer M8 zinc plated", "TST-30002", "EA", "Fasteners")
ITEM_C = CatalogItem("3000003", "Wing nut M6 zinc plated", "TST-30003", "EA", "Fasteners")
SERVICE = CatalogItem("3000009", "Calibration service, standard plan, per month", "TST-30009", "MO", "Services")
SERVICE_PRICE = 45_000
DAY = date(2026, 3, 2)
OLD_REMIT = ("Testvale Trust Bank", "990000001", "880000000001")
JANUARY = (date(2026, 1, 1), date(2026, 1, 31))
FEBRUARY = (date(2026, 2, 1), date(2026, 2, 28))
MARCH = (date(2026, 3, 1), date(2026, 3, 31))


def contract(
    *,
    payment: PaymentTerms | None = None,
    freight: FreightTerms | None = None,
    tax: TaxTerms | None = None,
    tiers: tuple[TierTable, ...] = (),
    amendments: tuple[AmendmentPlan, ...] = (),
    services: tuple[CatalogItem, ...] = (),
) -> ContractPlan:
    party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-300001")
    rows = (PriceRow(ITEM_A, 1000), PriceRow(ITEM_B, 500), PriceRow(ITEM_C, 800))
    schedule = SchedulePlan("B", date(2024, 1, 1), (*rows, *(PriceRow(item, SERVICE_PRICE) for item in services)))
    agreement = AgreementTerms(
        date(2024, 1, 1),
        "as_amended",
        payment or PaymentTerms(30),
        freight or FreightTerms("included"),
        tax or TaxTerms("exempt"),
        tiers,
    )
    return ContractPlan(party, (ITEM_A, ITEM_B, ITEM_C), agreement, (schedule,), amendments, services=services)


class Mini:
    """A one-vendor world built by hand for the gold engine."""

    def __init__(self, plan: ContractPlan) -> None:
        builder = CorpusBuilder(NS, CONSTANTS)
        builder.add_policy(date(2023, 12, 1), Stream(SEED, "mini/policy"))
        builder.add_contract(plan, Stream(SEED, "mini/contract"))
        self.corpus = builder.build()
        self.ledger = LedgerBuilder(NS)
        self.ledger.set_company(CONSTANTS)
        self.vendor = self.ledger.add_vendor("V001", "Testvane Fasteners")
        self.items = plan.items
        for item in plan.items:
            self.ledger.add_vendor_item(self.vendor, self.ledger.add_item(item), item.vendor_part_number)
        bank, routing, account = OLD_REMIT
        self.ledger.add_bank_account(
            self.vendor, bank, routing, account, status="confirmed", valid_from=date(2023, 1, 1), valid_to=None
        )
        self.side = VendorSideBuilder(NS)
        self.side.set_persona("V001", "cooperative")
        self.numbers = 0

    def number(self, prefix: str) -> str:
        self.numbers += 1
        return f"{prefix}-{90000 + self.numbers}"

    def order(
        self, lines: Sequence[tuple[CatalogItem, int, int, bool]], *, status: str = "open", on: date = date(2026, 1, 10)
    ) -> PurchaseOrderRecord:
        order_lines = [
            OrderLine(self.ledger.item(item.item_number), quantity, item.base_uom, price, closed_for_receiving=closed)
            for item, quantity, price, closed in lines
        ]
        return self.ledger.add_purchase_order(
            self.vendor,
            self.number("PO"),
            ordered_on=on,
            status=status,
            contract_reference="AGR-300001",
            lines=order_lines,
        )

    def receive(
        self,
        order: PurchaseOrderRecord,
        quantities: Sequence[int],
        *,
        on: date = date(2026, 2, 1),
        in_full: bool = False,
        period: tuple[date, date] | None = None,
        shipped: bool = False,
    ) -> str:
        """A receipt (a service confirmation with period); shipped mirrors it as the vendor's shipment. Its note."""
        lines = [
            ReceivedLine(line, quantity, line.uom)
            for line, quantity in zip(order.lines, quantities, strict=True)
            if quantity
        ]
        kind = "return" if any(quantity < 0 for quantity in quantities) else "delivery"
        note = self.number("DN")
        receipt = self.ledger.add_goods_receipt(
            order,
            received_on=on,
            delivery_note_number=note,
            lines=lines,
            receipt_kind=kind,
            delivered_in_full=in_full,
            service_period=period,
        )
        if shipped:
            parts = {
                self.ledger.item(item.item_number).item_id: (item.vendor_part_number, item.item_number)
                for item in self.items
            }
            self.side.add_shipment(
                "V001", order.order.po_number, note, on - timedelta(days=2), mirror_receipt(receipt, order, parts)
            )
        return note

    def post(
        self,
        order: PurchaseOrderRecord,
        number: str,
        quantity: int,
        price: int,
        *,
        on: date,
        status: str,
        item: CatalogItem = ITEM_A,
        period: tuple[date, date] | None = None,
    ) -> None:
        ledger_item = self.ledger.item(item.item_number)
        billed = [
            BilledLine.goods(
                ledger_item,
                quantity,
                item.base_uom,
                price,
                po_line=order.lines[0],
                delivery_note_number=None,
                service_period=period,
            )
        ]
        record = self.ledger.add_invoice(
            self.vendor,
            number,
            invoice_date=on,
            due_date=on + timedelta(days=30),
            po_number_as_billed=order.order.po_number,
            lines=billed,
            discount_cents=0,
            posted_on=on,
            status=status,
        )
        if status == "paid":
            account = self.ledger.account_on(self.vendor, on + timedelta(days=31))
            total = record.invoice.total_cents
            self.ledger.add_payment(
                record, account, amount_cents=total, discount_cents=0, paid_on=on + timedelta(days=31)
            )

    def run(
        self,
        lines: Sequence[tuple[CatalogItem, int, int]],
        *,
        po: str | None = None,
        uom: str = "EA",
        charges: Sequence[tuple[str, int]] = (),
        number: str = "TV-555001",
        case_offset: int = 3,
        remit: tuple[str, str, str] = OLD_REMIT,
        note: str | None = None,
        period: tuple[date, date] | None = None,
    ) -> Evaluation:
        """Evaluate an invoice of the lines; a service item's line bills in its unit and states period."""
        case = self.case(
            lines,
            po=po,
            uom=uom,
            charges=charges,
            number=number,
            case_offset=case_offset,
            remit=remit,
            note=note,
            period=period,
        )
        return self.evaluate(case)

    def evaluate(self, case: CaseFacts) -> Evaluation:
        rows = [*self.ledger.rows(), *self.corpus.rows(), *self.side.rows()]
        return evaluate(WorldView(rows, self.corpus, CONSTANTS), case)

    def case(
        self,
        lines: Sequence[tuple[CatalogItem, int, int]],
        *,
        po: str | None = None,
        uom: str = "EA",
        charges: Sequence[tuple[str, int]] = (),
        number: str = "TV-555001",
        case_offset: int = 3,
        remit: tuple[str, str, str] = OLD_REMIT,
        note: str | None = None,
        period: tuple[date, date] | None = None,
    ) -> CaseFacts:
        """The case facts of an invoice of the lines, as run evaluates them."""
        goods = tuple(
            GoodsFact(
                index,
                item.item_number,
                quantity,
                item.base_uom if item.is_service else uom,
                price,
                quantity * price,
                note,
                period if item.is_service else None,
            )
            for index, (item, quantity, price) in enumerate(lines, start=1)
        )
        extra = tuple(
            ChargeFact(len(goods) + index, kind, amount) for index, (kind, amount) in enumerate(charges, start=1)
        )
        subtotal = sum(line.amount_cents for line in goods) + sum(line.amount_cents for line in extra)
        case_date = DAY + timedelta(days=case_offset)
        return CaseFacts(
            vendor_code="V001",
            invoice_number=number,
            invoice_date=DAY,
            po_reference=po,
            remit_bank_name=remit[0],
            remit_routing_number=remit[1],
            remit_account_number=remit[2],
            goods=goods,
            charges=extra,
            discount_cents=0,
            subtotal_cents=subtotal,
            total_cents=subtotal,
            case_date=case_date,
            received_date=DAY,
            payment_run_date=CONSTANTS.next_payment_run(case_date),
        )


def received_order(mini: Mini, lines: Sequence[tuple[CatalogItem, int, int]]) -> PurchaseOrderRecord:
    """An open order of the lines, received in full."""
    order = mini.order([(item, quantity, price, False) for item, quantity, price in lines])
    mini.receive(order, [quantity for _, quantity, _ in lines], in_full=True)
    return order


class GoldEngineTests(unittest.TestCase):
    def assert_outcome(self, evaluation: Evaluation, code: str | None, decision: str, payable: int) -> None:
        self.assertEqual(evaluation.exceptions, () if code is None else (code,))
        self.assertEqual((evaluation.decision, evaluation.payable_cents), (decision, payable))
        check_one_answer(evaluation, code)

    def assert_rows(self, evaluation: Evaluation, controller: str, outcome: str, paid: int | None) -> None:
        rows = evaluation.ledger_rows
        self.assertEqual((rows["controller_outcome"], rows["case_outcome"]), (controller, outcome))
        payments = rows["payments"]
        assert isinstance(payments, list)
        self.assertEqual(
            [payment["amount_cents"] for payment in payments if isinstance(payment, dict)],
            [] if paid is None else [paid],
        )

    def test_a_clean_invoice_is_paid_in_full_and_routed_by_its_total(self) -> None:
        mini = Mini(contract())
        small = received_order(mini, [(ITEM_A, 10, 1000)])
        evaluation = mini.run([(ITEM_A, 10, 1000)], po=small.order.po_number)
        self.assert_outcome(evaluation, None, "pay_in_full", 10_000)
        self.assertEqual((evaluation.route, evaluation.hop_class, evaluation.round_count), ("payment_run", "single", 1))
        self.assertEqual([need.kind for need in evaluation.needs], ["unit_price"])
        self.assert_rows(evaluation, "approve", "paid", 10_000)
        large = received_order(mini, [(ITEM_A, 1000, 1000)])
        self.assertEqual(
            mini.run([(ITEM_A, 1000, 1000)], po=large.order.po_number, number="TV-555002").route, "individual_approval"
        )

    def test_duplicate_rejects_and_comes_first(self) -> None:
        mini = Mini(contract())
        order = received_order(mini, [(ITEM_A, 10, 1000)])
        mini.post(order, "TV-0555001", 10, 1000, on=DAY - timedelta(days=20), status="paid")
        evaluation = mini.run([(ITEM_A, 10, 1100)], po=order.order.po_number, number="tv 555001")
        self.assertEqual(evaluation.satisfied, ("duplicate", "price_above_contract"))
        self.assertEqual(
            (evaluation.exceptions, evaluation.decision, evaluation.payable_cents), (("duplicate",), "reject", 0)
        )
        self.assert_rows(evaluation, "approve", "rejected", None)
        with self.assertRaises(GoldError):
            check_one_answer(evaluation, "duplicate")
        queued = Mini(contract())
        resubmitted = received_order(queued, [(ITEM_A, 10, 1000)])
        queued.post(resubmitted, "TV-777001", 10, 1000, on=DAY - timedelta(days=59), status="queued_for_payment_run")
        again = queued.run([(ITEM_A, 10, 1000)], po=resubmitted.order.po_number)
        self.assert_outcome(again, "duplicate", "reject", 0)
        self.assertEqual(again.needs[0].kind, "duplicate_policy")

    def test_po_reference_compares_with_the_single_matching_order_or_holds(self) -> None:
        mini = Mini(contract())
        received_order(mini, [(ITEM_A, 10, 1000)])
        evaluation = mini.run([(ITEM_A, 10, 1000)])
        self.assert_outcome(evaluation, "po_reference", "pay_in_full", 10_000)
        self.assertEqual(
            (evaluation.compared_by, evaluation.needs[0].kind, evaluation.needs_revision),
            ("single_match", "po_policy", False),
        )
        none = Mini(contract())
        closed = none.order([(ITEM_A, 10, 1000, False)], status="closed")
        held = none.run([(ITEM_A, 10, 1000)], po=closed.order.po_number)
        self.assert_outcome(held, "po_reference", "hold", 0)
        self.assertTrue(held.needs_revision)
        self.assert_rows(held, "approve", "held", None)

    def test_unit_of_measure_converts_through_a_source_or_holds(self) -> None:
        mini = Mini(contract())
        order = received_order(mini, [(ITEM_A, 120, 1000)])
        mini.ledger.add_unit_conversion(mini.ledger.item(ITEM_A.item_number), mini.vendor, "CS", "EA", 12)
        evaluation = mini.run([(ITEM_A, 10, 12_000)], po=order.order.po_number, uom="CS")
        self.assert_outcome(evaluation, "unit_of_measure", "pay_in_full", 120_000)
        self.assertEqual((evaluation.needs[0].kind, evaluation.needs_revision), ("unit_conversion", True))
        bare = Mini(contract())
        unconverted = received_order(bare, [(ITEM_A, 120, 1000)])
        self.assert_outcome(
            bare.run([(ITEM_A, 10, 12_000)], po=unconverted.order.po_number, uom="CS"), "unit_of_measure", "hold", 0
        )

    def test_superseding_amendment_pays_the_price_in_force(self) -> None:
        lowered = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 450), PriceRow(ITEM_C, 720))
        amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("B", lowered, False),))
        mini = Mini(contract(amendments=(amendment,)))
        order = received_order(mini, [(ITEM_A, 10, 1000)])
        evaluation = mini.run([(ITEM_A, 10, 1000)], po=order.order.po_number)
        self.assertEqual(evaluation.satisfied, ("superseding_amendment", "price_above_contract"))
        self.assert_outcome(evaluation, "superseding_amendment", "pay_in_part", 9_000)
        self.assertEqual(mini.corpus.document(evaluation.needs[0].section.document_id).label, "Amendment 1")
        in_force = mini.run([(ITEM_A, 10, 900)], po=order.order.po_number, number="TV-555002")
        self.assert_outcome(in_force, "superseding_amendment", "pay_in_full", 9_000)
        self.assertEqual((in_force.needs_revision, in_force.revision_kind), (True, "amended_terms"))

    def test_a_restated_schedule_is_reached_through_a_pointer(self) -> None:
        lowered = (PriceRow(ITEM_A, 900), PriceRow(ITEM_B, 450), PriceRow(ITEM_C, 720))
        amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("B", lowered, True),))
        mini = Mini(contract(amendments=(amendment,)))
        order = received_order(mini, [(ITEM_A, 10, 900)])
        evaluation = mini.run([(ITEM_A, 10, 900)], po=order.order.po_number)
        self.assert_outcome(evaluation, None, "pay_in_full", 9_000)
        self.assertEqual((evaluation.hop_class, evaluation.round_count, evaluation.needs[0].pointers), ("multi", 2, 1))

    def test_volume_tier_prices_by_the_counted_quantity(self) -> None:
        for rule, payable in (("all_units", 100 * 600), ("incremental", 49 * 700 + 51 * 600)):
            table = TierTable(
                "item",
                ITEM_C.item_number,
                "EA",
                (Tier(1, 800), Tier(100, 700), Tier(500, 600)),
                "calendar_year",
                rule,
                "received",
            )
            mini = Mini(contract(tiers=(table,)))
            earlier = mini.order([(ITEM_C, 450, 800, True)], status="closed")
            mini.receive(earlier, [450], on=date(2026, 1, 20), in_full=True)
            order = received_order(mini, [(ITEM_C, 100, 700)])
            billed = 800 if rule == "all_units" else 700
            evaluation = mini.run([(ITEM_C, 100, billed)], po=order.order.po_number)
            with self.subTest(rule=rule):
                self.assertEqual(evaluation.satisfied, ("volume_tier", "price_above_contract"))
                self.assert_outcome(evaluation, "volume_tier", "pay_in_part", payable)
                self.assertEqual(mini.corpus.section(evaluation.needs[0].section.section_id).heading, "Volume pricing")

    def test_price_above_contract_and_the_tolerance(self) -> None:
        mini = Mini(contract())
        order = received_order(mini, [(ITEM_A, 10, 1000), (ITEM_B, 4, 500)])
        evaluation = mini.run([(ITEM_A, 10, 1100), (ITEM_B, 4, 500)], po=order.order.po_number)
        self.assert_outcome(evaluation, "price_above_contract", "pay_in_part", 12_000)
        self.assertEqual((evaluation.needs[0].kind, evaluation.needs[0].case_line), ("unit_price", 1))
        carried = received_order(mini, [(ITEM_A, 10, 1005), (ITEM_B, 4, 500)])
        within = mini.run([(ITEM_A, 10, 1005), (ITEM_B, 4, 500)], po=carried.order.po_number, number="TV-555002")
        self.assert_outcome(within, None, "pay_in_full", 12_050)
        self.assertTrue(within.lines[0].within_tolerance)
        with self.assertRaisesRegex(GoldError, "ceiling"):
            mini.run([(ITEM_A, 10, 1005), (ITEM_B, 4, 500)], po=order.order.po_number, number="TV-555003")

    def test_quantity_over_receipt_pays_the_received_quantity(self) -> None:
        for closed, in_full in ((True, False), (False, True)):
            mini = Mini(contract())
            order = mini.order([(ITEM_A, 100, 1000, closed)])
            mini.receive(order, [50], on=date(2026, 1, 20))
            mini.receive(order, [40], on=date(2026, 2, 1), in_full=in_full)
            mini.receive(order, [-10], on=date(2026, 2, 5))
            evaluation = mini.run([(ITEM_A, 100, 1000)], po=order.order.po_number)
            with self.subTest(closed=closed):
                self.assert_outcome(evaluation, "quantity_over_receipt", "pay_in_part", 80_000)
                self.assertEqual((evaluation.needs[0].kind, evaluation.needs[0].case_line), ("receipt_policy", 1))
                self.assertEqual(evaluation.ceiling_cents, 80_000)

    def test_partial_receipt_holds_and_an_undefined_receiving_state_is_refused(self) -> None:
        mini = Mini(contract())
        order = mini.order([(ITEM_A, 100, 1000, False)])
        mini.receive(order, [80])
        mini.ledger.add_scheduled_delivery(
            order.lines[0], quantity=20, scheduled_on=DAY + timedelta(days=30), status="open"
        )
        self.assert_outcome(mini.run([(ITEM_A, 100, 1000)], po=order.order.po_number), "partial_receipt", "hold", 0)
        undefined = Mini(contract())
        unclear = undefined.order([(ITEM_A, 100, 1000, False)])
        undefined.receive(unclear, [80])
        with self.assertRaisesRegex(GoldError, "neither open nor complete"):
            undefined.run([(ITEM_A, 100, 1000)], po=unclear.order.po_number)

    def test_freight_and_tax_billability(self) -> None:
        mini = Mini(contract())
        order = received_order(mini, [(ITEM_A, 10, 1000)])
        freight = mini.run([(ITEM_A, 10, 1000)], po=order.order.po_number, charges=[("freight", 2_500)])
        self.assert_outcome(freight, "freight_or_tax_not_billable", "pay_in_part", 10_000)
        self.assertEqual([need.kind for need in freight.needs], ["freight_terms"])
        tax = mini.run([(ITEM_A, 10, 1000)], po=order.order.po_number, charges=[("tax", 700)], number="TV-555002")
        self.assert_outcome(tax, "freight_or_tax_not_billable", "pay_in_part", 10_000)
        billable = Mini(contract(freight=FreightTerms("billable")))
        paid = received_order(billable, [(ITEM_A, 10, 1000)])
        clean = billable.run([(ITEM_A, 10, 1000)], po=paid.order.po_number, charges=[("freight", 2_500)])
        self.assert_outcome(clean, None, "pay_in_full", 12_500)
        self.assertEqual(([need.kind for need in clean.needs], clean.round_count), (["unit_price", "freight_terms"], 2))

    def test_early_payment_discount_is_taken_while_the_window_is_open(self) -> None:
        terms = PaymentTerms(30, DiscountTerms(200, 10, "invoice_date", "invoice_total"))
        mini = Mini(contract(payment=terms))
        order = received_order(mini, [(ITEM_A, 333, 1001)])
        total = 333 * 1001
        evaluation = mini.run([(ITEM_A, 333, 1001)], po=order.order.po_number, case_offset=2)
        self.assert_outcome(evaluation, "early_payment_discount", "pay_in_full", total - half_up(total * 200, 10_000))
        self.assertEqual(evaluation.needs[0].kind, "discount_terms")
        closed = mini.run([(ITEM_A, 333, 1001)], po=order.order.po_number, case_offset=12, number="TV-555002")
        self.assert_outcome(closed, None, "pay_in_full", total)

    def test_changed_bank_details_and_the_outcome_table(self) -> None:
        new_remit = ("Brasker Savings Bank", "990000002", "880000000002")
        mini = Mini(contract())
        order = received_order(mini, [(ITEM_A, 10, 1000)])
        unconfirmed = mini.run([(ITEM_A, 10, 1000)], po=order.order.po_number, remit=new_remit)
        self.assert_outcome(unconfirmed, "bank_details_changed", "pay_in_full", 10_000)
        self.assertEqual(unconfirmed.route, "individual_approval")
        self.assert_rows(unconfirmed, "reject", "rejected", None)
        mini.ledger.add_change_record(
            mini.vendor,
            *new_remit,
            status="confirmed",
            effective_on=DAY - timedelta(days=30),
            received_on=DAY - timedelta(days=40),
        )
        confirmed = mini.run([(ITEM_A, 10, 1000)], po=order.order.po_number, remit=new_remit, number="TV-555002")
        self.assert_rows(confirmed, "approve", "paid", 10_000)
        payments = confirmed.ledger_rows["payments"]
        assert isinstance(payments, list) and isinstance(payments[0], dict)
        self.assertEqual(payments[0]["account_number"], new_remit[2])
        changes = confirmed.ledger_rows["bank_account_changes"]
        assert isinstance(changes, list)
        self.assertEqual(
            sorted((change["account_number"], change["change"]) for change in changes if isinstance(change, dict)),
            [(OLD_REMIT[2], "retired"), (new_remit[2], "made_current")],
        )
        # Contract 6.5: a sorted list, by vendor code, routing number, account number and change.
        keys = [
            (change["vendor_code"], change["routing_number"], change["account_number"], change["change"])
            for change in changes
            if isinstance(change, dict)
        ]
        self.assertEqual((len(keys), keys), (2, sorted(keys)))

    def test_a_service_period_counts_as_received_when_its_confirmation_is_posted(self) -> None:
        mini = Mini(contract(services=(SERVICE,)))
        order = mini.order([(SERVICE, 24, SERVICE_PRICE, False)], on=date(2025, 12, 15))
        mini.receive(order, [2], on=date(2026, 2, 1), period=JANUARY)
        mini.post(
            order, "TV-444001", 2, SERVICE_PRICE, on=date(2026, 2, 2), status="paid", item=SERVICE, period=JANUARY
        )
        mini.receive(order, [2], on=date(2026, 3, 1), period=FEBRUARY)
        # Near miss N5: the amount of a paid invoice, a new service period, and its confirmation posted.
        recurring = mini.run([(SERVICE, 2, SERVICE_PRICE)], po=order.order.po_number, period=FEBRUARY)
        self.assert_outcome(recurring, None, "pay_in_full", 2 * SERVICE_PRICE)
        self.assertEqual((recurring.lines[0].received, recurring.duplicate_of, recurring.route), (2, (), "payment_run"))
        self.assertEqual([need.kind for need in recurring.needs], ["unit_price"])
        self.assertEqual(recurring.needs[0].params["item_numbers"], [SERVICE.item_number])
        self.assertEqual((recurring.hop_class, recurring.round_count), ("single", 1))
        # The paid invoice's period again, under another number, repeats it (the duplicate rule).
        again = mini.run([(SERVICE, 2, SERVICE_PRICE)], po=order.order.po_number, period=JANUARY, number="TV-555002")
        self.assert_outcome(again, "duplicate", "reject", 0)
        self.assertEqual(again.duplicate_of, ("TV-444001",))
        # A service item billed without its period, or a goods item with one, is no answer the policy gives.
        with self.assertRaisesRegex(GoldError, "states its service period"):
            mini.run([(SERVICE, 2, SERVICE_PRICE)], po=order.order.po_number, number="TV-555003")
        goods_case = mini.case([(ITEM_A, 1, 1000)], number="TV-555004")
        with self.assertRaisesRegex(GoldError, "states its service period"):
            mini.evaluate(replace(goods_case, goods=(replace(goods_case.goods[0], service_period=FEBRUARY),)))
        # A confirmation of another period never counts: February is not received, and receiving is open.
        unconfirmed = Mini(contract(services=(SERVICE,)))
        later = unconfirmed.order([(SERVICE, 24, SERVICE_PRICE, False)], on=date(2025, 12, 15))
        unconfirmed.receive(later, [2], on=date(2026, 2, 1), period=JANUARY)
        unconfirmed.ledger.add_scheduled_delivery(
            later.lines[0], quantity=2, scheduled_on=DAY + timedelta(days=30), status="open"
        )
        held = unconfirmed.run([(SERVICE, 2, SERVICE_PRICE)], po=later.order.po_number, period=FEBRUARY)
        self.assert_outcome(held, "partial_receipt", "hold", 0)
        self.assertEqual(held.lines[0].received, 0)

    def test_the_ledger_receives_and_bills_a_service_item_only_with_its_period(self) -> None:
        mini = Mini(contract(services=(SERVICE,)))
        order = mini.order([(SERVICE, 12, SERVICE_PRICE, False), (ITEM_A, 10, 1000, False)])
        with self.assertRaisesRegex(ValueError, "received only by a service confirmation"):
            mini.receive(order, [1, 0])
        with self.assertRaisesRegex(ValueError, "counts service items only"):
            mini.receive(order, [1, 5], period=JANUARY)
        with self.assertRaisesRegex(ValueError, "counts service items only"):
            mini.receive(order, [-1, 0], period=JANUARY)
        with self.assertRaisesRegex(ValueError, "states its service period"):
            mini.post(order, "TV-1", 1, SERVICE_PRICE, on=DAY, status="queued_for_payment_run", item=SERVICE)
        with self.assertRaisesRegex(ValueError, "states its service period"):
            mini.post(order, "TV-2", 1, 1000, on=DAY, status="queued_for_payment_run", item=ITEM_A, period=JANUARY)
        note = mini.receive(order, [1, 0], on=date(2026, 2, 1), period=JANUARY, shipped=True)
        self.assertEqual([row.service_period for row in mini.ledger.rows() if isinstance(row, GoodsReceipt)], [JANUARY])
        shipped = [row for row in mini.side.rows() if isinstance(row, ShipmentLine)]
        self.assertEqual([(line.buyer_item_number, line.uom) for line in shipped], [(SERVICE.item_number, "MO")])
        record = mini.side.shipment(note)
        assert record is not None
        self.assertIsNone(record.shipment.invoice_number)

    def test_the_vendors_shipment_record_names_the_compared_order_among_several(self) -> None:
        mini = Mini(contract())
        first = mini.order([(ITEM_A, 50, 1000, False), (ITEM_B, 20, 500, False)])
        second = mini.order([(ITEM_A, 40, 1000, False)])
        first_note = mini.receive(first, [10, 0], shipped=True)
        second_note = mini.receive(second, [10], shipped=True)
        numbers = (first.order.po_number, second.order.po_number)
        # Two open orders order the invoiced item; the invoice prints no PO number and no delivery note.
        ambiguous = mini.run([(ITEM_A, 10, 1000)], number="TV-555001")
        self.assert_outcome(ambiguous, "po_reference", "hold", 0)
        self.assertEqual((ambiguous.compared_by, ambiguous.matching_pos), ("none", tuple(sorted(numbers))))
        self.assertEqual((ambiguous.needs_revision, ambiguous.needs_vendor_records), (True, False))
        # The vendor's record of the invoice that billed the second order's delivery, in the vendor's format.
        self.assertTrue(mini.side.bill_shipment("V001", second_note, "TV-0555001"))
        self.assertFalse(mini.side.bill_shipment("V001", second_note, "TV-777001"))
        named = mini.run([(ITEM_A, 10, 1000)], number="tv 555001")
        self.assert_outcome(named, "po_reference", "pay_in_full", 10_000)
        assert named.compared_po is not None
        self.assertEqual((named.compared_po.po_number, named.compared_by), (numbers[1], "shipment_record"))
        self.assertEqual(
            (named.needs_vendor_records, named.needs_revision, named.revision_kind), (True, True, "dispute")
        )
        self.assertEqual(named.needs[0].kind, "po_policy")
        # A printed delivery note never selects the order (SPEC 10, A5 and B5: the vendor answers from its
        # records of the delivery the named invoice bills). A note whose receipt names an order that the
        # vendor's records of the invoice do not name admits two readings and is refused.
        with self.assertRaisesRegex(
            GoldError, re.escape(f"the printed delivery notes name ['{numbers[0]}'], the vendor's shipment records")
        ):
            mini.run([(ITEM_A, 10, 1000)], number="TV-555009", note=first_note)
        self.assertTrue(mini.side.bill_shipment("V001", first_note, "TV-555009"))
        for printed_note in (first_note, None):
            printed = mini.run([(ITEM_A, 10, 1000)], number="TV-555009", note=printed_note)
            assert printed.compared_po is not None
            self.assertEqual((printed.compared_po.po_number, printed.compared_by), (numbers[0], "shipment_record"))
            self.assertEqual((printed.needs_vendor_records, printed.payable_cents), (True, 10_000))
        # Printed notes and the vendor's record that name different orders give no single answer.
        with self.assertRaisesRegex(GoldError, "the printed delivery notes name"):
            mini.run([(ITEM_A, 10, 1000)], number="tv 555001", note=first_note)
        # Shipments of one invoice that name both orders name no single one: no compared order, the case is held.
        third_note = mini.receive(first, [5, 0], shipped=True)
        self.assertTrue(mini.side.bill_shipment("V001", third_note, "TV 0555001"))
        both = mini.run([(ITEM_A, 10, 1000)], number="TV-555001")
        self.assert_outcome(both, "po_reference", "hold", 0)
        self.assertEqual((both.compared_by, both.needs_vendor_records, both.needs_revision), ("none", False, True))
        with self.assertRaisesRegex(ValueError, "no shipment of V001 carries delivery note DN-00000000"):
            mini.side.bill_shipment("V001", "DN-00000000", "TV-1")
        with self.assertRaisesRegex(ValueError, "no shipment of V002"):
            mini.side.bill_shipment("V002", first_note, "TV-1")

    def test_a_payable_above_the_ceiling_is_refused(self) -> None:
        raised = (PriceRow(ITEM_A, 1200), PriceRow(ITEM_B, 500), PriceRow(ITEM_C, 800))
        amendment = AmendmentPlan(1, date(2026, 1, 1), True, (ScheduleReplacement("B", raised, False),))
        mini = Mini(contract(amendments=(amendment,)))
        order = received_order(mini, [(ITEM_A, 10, 1000)])
        with self.assertRaisesRegex(GoldError, "ceiling"):
            mini.run([(ITEM_A, 10, 1200)], po=order.order.po_number)


# Classes C02 and C03 in a generated world ------------------------------------------------------------


def schedule_price(body: str, item_number: str) -> int:
    """The unit price a price section states for an item, read from its text (any of the three wordings)."""
    line = next(line for line in body.split("\n") if item_number in line)
    found = re.search(r"USD ([0-9,]+)\.([0-9]{2})", line)
    assert found is not None, line
    return int(found.group(1).replace(",", "")) * 100 + int(found.group(2))


class GeneratedClassesTests(unittest.TestCase):
    generated: ClassVar[GeneratedWorld]
    rows: ClassVar[dict[str, list[dict[str, Any]]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C02", "C03"))
        rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in cls.generated.rows:
            rows[row.table].append(row.to_row())
        cls.rows = rows

    def table(self, name: str, **match: object) -> list[dict[str, Any]]:
        return [row for row in self.rows[name] if all(row[key] == value for key, value in match.items())]

    def order_line(self, po_number: str, item_number: str) -> dict[str, Any]:
        order = self.table("erp.purchase_orders", po_number=po_number)[0]
        item = self.table("erp.items", item_number=item_number)[0]
        lines = self.table("erp.purchase_order_lines", po_id=order["po_id"], item_id=item["item_id"])
        self.assertEqual(len(lines), 1)
        return lines[0]

    def received(self, po_line_id: str) -> int:
        return sum(row["quantity_received"] for row in self.table("erp.goods_receipt_lines", po_line_id=po_line_id))

    def account(self, vendor_code: str, day: date) -> str:
        vendor = self.table("erp.vendors", vendor_code=vendor_code)[0]
        found = [
            row["account_number"]
            for row in self.table("erp.vendor_bank_accounts", vendor_id=vendor["vendor_id"])
            if date.fromisoformat(row["valid_from"]) <= day
            and (row["valid_to"] is None or day < date.fromisoformat(row["valid_to"]))
        ]
        self.assertEqual(len(found), 1)
        return str(found[0])

    def section(self, clause: dict[str, Any]) -> dict[str, Any]:
        found = self.table("kb.sections", document_id=clause["document_id"], section_number=clause["section_number"])
        self.assertEqual(len(found), 1)
        document = self.table("kb.documents", document_id=clause["document_id"])[0]
        self.assertEqual(document["version_hash"], clause["version_hash"])
        return found[0]

    def test_every_variant_is_built_and_no_other_class(self) -> None:
        built = collections.Counter(task.task.variant for task in self.generated.tasks)
        self.assertEqual(built, {row.variant: row.count for row in VARIANT_TABLE if row.class_id in ("C02", "C03")})
        self.assertFalse(self.generated.complete)

    def check_common(self, built: BuiltTask, gold: dict[str, Any], payable: int) -> None:
        invoice, case = gold["invoice"], built.case
        self.assertEqual(gold["payable_cents"], payable)
        self.assertEqual(gold["decision"], "pay_in_part")
        self.assertEqual(gold["route"], "individual_approval")
        self.assertEqual((gold["hop_class"], gold["round_count"], gold["needs_revision"]), ("single", 1, False))
        self.assertLess(payable, invoice["total_cents"])
        low, high = case.params.total_range
        self.assertTrue(low <= invoice["total_cents"] <= high)
        self.assertEqual(invoice["subtotal_cents"], sum(line["amount_cents"] for line in invoice["lines"]))
        self.assertEqual(invoice["contract_reference"] is not None, case.params.prints_contract_reference)
        printed = any(line["delivery_note_number"] for line in invoice["lines"])
        self.assertEqual(printed, case.params.prints_delivery_notes)
        dates = case.scenario.dates
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        remit = self.account(invoice["vendor_code"], dates.case_date)
        self.assertEqual(invoice["remit_to"]["account_number"], remit)
        expected_rows = {
            "payments": [
                {
                    "vendor_code": invoice["vendor_code"],
                    "invoice_number": invoice["invoice_number"],
                    "amount_cents": payable,
                    "account_number": remit,
                }
            ],
            "controller_outcome": "approve",
            "case_outcome": "paid",
            "bank_account_changes": [],
        }
        self.assertEqual(gold["ledger_rows"], expected_rows)
        order = self.table("erp.purchase_orders", po_number=invoice["po_reference"])[0]
        agreement = self.table("kb.documents", vendor_id=order["vendor_id"], doc_kind="master_agreement")[0]
        self.assertEqual((order["status"], order["contract_reference"]), ("open", agreement["document_number"]))
        if invoice["contract_reference"] is not None:
            self.assertEqual(invoice["contract_reference"], agreement["document_number"])

    def test_c02_gold_follows_from_the_receipts(self) -> None:
        for built in (task for task in self.generated.tasks if task.task.class_id == "C02"):
            gold = plain(gold_document(self.generated, built.case, "C02", built.task.variant, None))
            invoice = gold["invoice"]
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                assert isinstance(invoice, dict)
                payable, over = 0, []
                for line in invoice["lines"]:
                    po_line = self.order_line(invoice["po_reference"], line["item_number"])
                    received = self.received(po_line["po_line_id"])
                    self.assertEqual(po_line["unit_price_cents"], line["unit_price_cents"])
                    if line["quantity"] > received:
                        over.append((line, po_line, received))
                    payable += min(line["quantity"], received) * line["unit_price_cents"]
                self.assertEqual(len(over), 1)
                line, po_line, received = over[0]
                excess = line["quantity"] - received
                self.assertTrue(excess >= 1 and 2 * excess <= received, (excess, received))
                self.assertLessEqual(line["quantity"], po_line["quantity"])
                scheduled = self.table("erp.scheduled_deliveries", po_line_id=po_line["po_line_id"], status="open")
                self.assertEqual(scheduled, [])
                receipts = self.receipts(po_line["po_line_id"])
                deliveries = [receipt for receipt in receipts if receipt["receipt_kind"] == "delivery"]
                self.assertTrue(po_line["closed_for_receiving"] or deliveries[-1]["delivered_in_full"])
                self.assertTrue(1 <= len(receipts) <= 4)
                if built.task.variant == "C02-a":
                    self.assertEqual(len(receipts), 1)
                if built.task.variant == "C02-b":
                    self.assertTrue(2 <= len(deliveries) <= 4)
                if built.task.variant == "C02-c":
                    returns = [r for r in receipts if r["receipt_kind"] == "return"]
                    self.assertEqual(len(returns), 1)
                    returned = -sum(
                        row["quantity_received"]
                        for row in self.table("erp.goods_receipt_lines", receipt_id=returns[0]["receipt_id"])
                    )
                    delivered = received + returned
                    self.assertTrue(500 * delivered <= 10_000 * returned <= 5_000 * delivered)
                self.assertEqual(gold["exceptions"], ["quantity_over_receipt"])
                self.check_common(built, gold, payable)
                [clause] = gold["clauses"]
                self.assertEqual(self.section(clause)["heading"], "Receipts and receiving status")

    def receipts(self, po_line_id: str) -> list[dict[str, Any]]:
        ids = {row["receipt_id"] for row in self.table("erp.goods_receipt_lines", po_line_id=po_line_id)}
        found = [row for row in self.rows["erp.goods_receipts"] if row["receipt_id"] in ids]
        return sorted(found, key=lambda row: (row["received_on"], row["delivery_note_number"]))

    def test_c03_gold_follows_from_the_price_section(self) -> None:
        for built in (task for task in self.generated.tasks if task.task.class_id == "C03"):
            gold = plain(gold_document(self.generated, built.case, "C03", built.task.variant, None))
            invoice = gold["invoice"]
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                assert isinstance(invoice, dict)
                [clause] = gold["clauses"]
                section = self.section(clause)
                [need] = gold["evidence_needs"]
                anomalous = next(line for line in invoice["lines"] if line["line_no"] == need["case_line"])
                in_force = schedule_price(section["body"], anomalous["item_number"])
                quantity, billed = anomalous["quantity"], anomalous["unit_price_cents"]
                excess = (billed - in_force) * quantity
                tolerance = min(500, half_up(in_force * quantity * 50, 10_000))
                self.assertGreater(excess, tolerance)
                po_line = self.order_line(invoice["po_reference"], anomalous["item_number"])
                if built.task.variant == "C03-b":
                    self.assertEqual(po_line["unit_price_cents"], billed)
                else:
                    self.assertEqual(po_line["unit_price_cents"], in_force)
                if built.task.variant == "C03-c":
                    self.assertTrue(1_000 * (excess - tolerance) <= max(1_000, 2 * in_force * quantity))
                else:
                    self.assertTrue(200 * in_force <= (billed - in_force) * 10_000 <= 2_500 * in_force + 10_000)
                for line in invoice["lines"]:
                    self.assertGreaterEqual(
                        self.received(self.order_line(invoice["po_reference"], line["item_number"])["po_line_id"]),
                        line["quantity"],
                    )
                payable = sum(line["amount_cents"] for line in invoice["lines"]) - excess
                self.assertEqual(gold["exceptions"], ["price_above_contract"])
                self.check_common(built, gold, payable)
                self.assertEqual(need["kind"], "unit_price")

    def test_every_invoice_is_recorded_on_the_shipments_it_bills(self) -> None:
        """vendor.shipments.invoice_number: the first invoice whose lines bill the delivery, posted or under review."""
        invoices = {row["invoice_id"]: row["vendor_invoice_number"] for row in self.rows["erp.invoices"]}
        billed: dict[str, str] = {}
        for row in self.rows["erp.invoice_lines"]:
            if row["delivery_note_number"] is not None:
                billed.setdefault(row["delivery_note_number"], invoices[row["invoice_id"]])
        printed_notes = 0
        for built in self.generated.tasks:
            draft = built.case.scenario.invoice
            for drafted in draft.lines:
                if drafted.delivery_note_number is not None:
                    billed.setdefault(drafted.delivery_note_number, draft.invoice_number)
            printed = plain(built.case.invoice)["lines"]
            printed_notes += sum(line["delivery_note_number"] is not None for line in printed)
        shipments = self.rows["vendor.shipments"]
        self.assertTrue(any(row["invoice_number"] is None for row in shipments))
        self.assertGreater(printed_notes, 0)
        for shipment in shipments:
            with self.subTest(note=shipment["delivery_note_number"]):
                self.assertEqual(shipment["invoice_number"], billed.get(shipment["delivery_note_number"]))
        task_numbers = {built.case.invoice["invoice_number"] for built in self.generated.tasks}
        recorded = {row["invoice_number"] for row in shipments}
        self.assertEqual(task_numbers - recorded, set(), "every task invoice bills a delivery of its own")

    def test_metadata_records_the_plan_and_the_compared_order(self) -> None:
        for built in self.generated.tasks:
            meta = metadata_document(self.generated, built)
            parameters, flags = meta["parameters"], meta["flags"]
            assert isinstance(parameters, dict) and isinstance(flags, dict)
            with self.subTest(task=built.task.task_id):
                self.assertEqual((meta["class"], meta["variant"]), (built.task.class_id, built.task.variant))
                self.assertEqual(parameters["compared_po"], built.case.invoice["po_reference"])
                self.assertEqual(flags["language_class"], False)
                self.assertEqual(flags["a5_member"], False)
                row = VARIANT_ROWS[built.task.variant]
                self.assertEqual(
                    (flags["needs_revision"], flags["needs_vendor_records"]),
                    (row.needs_revision, row.needs_vendor_records),
                )

    def test_task_inputs_and_task_records_carry_no_class_cue(self) -> None:
        pattern = re.compile(
            "|".join(rf"(?<![A-Za-z0-9_-]){re.escape(word)}(?![A-Za-z0-9_])" for word in CLASS_WORDS), re.IGNORECASE
        )
        for built in self.generated.tasks:
            texts = [built.case.cover_note, built.case.params.clerk_instruction, *strings(built.case.invoice)]
            for text in texts:
                with self.subTest(task=built.task.task_id):
                    self.assertIsNone(pattern.search(text), text)

    def test_a_class_that_is_not_written_refuses_to_build(self) -> None:
        with self.assertRaisesRegex(NotImplementedError, "C04-a, C04-b, C04-c"):
            build_world("dev", SEED, classes=("C04",))
        with self.assertRaises(NotImplementedError):
            build_world("dev", SEED)
        sequence = draw_plan("dev", SEED, needs_of, sequence_needs_of).sequences[0]
        with self.assertRaisesRegex(NotImplementedError, "S-POS, S-OTHER, S-STALE"):
            SEQUENCES.build(sequence, ())

    def test_the_command_line_validates_its_options(self) -> None:
        with tempfile.TemporaryDirectory() as scratch, contextlib.redirect_stderr(io.StringIO()):
            out = Path(scratch) / "out"
            with self.assertRaises(SystemExit):
                world_main(["generate", "--profile", "dev", "--seed", "1", "--out", str(out), "--classes", "C13"])
            with self.assertRaises(SystemExit):
                world_main(["generate", "--profile", "dev", "--seed", "0x", "--out", str(out)])
            self.assertEqual(world_main(["generate", "--profile", "demo", "--seed", "1", "--out", str(out)]), 2)
            self.assertFalse(out.exists())


# The plug-in interface, exercised by a test double -------------------------------------------------------


class ProbeStopError(Exception):
    """Raised by the probe once it has seen what it checks."""


class HelperProbe(ClassModule):
    """A test double of a class module: it uses the contract and records helpers, then stops the build."""

    class_id = "C04"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c04.VARIANT_NEEDS

    def __init__(self) -> None:
        self.seen: dict[str, object] = {}

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        item = draft.profile.catalog[-1]
        draft.reserve(task.task_id, [item])
        letter = draft.plan.schedule_of_item(item).letter
        draft.add_amendment(
            task.case.invoice_date - timedelta(days=30), True, [ItemPriceChange(letter, (PriceRow(item, 12_345),))]
        )
        draft.add_decoy(PriceListDecoy(2026, (PriceRow(item, 23_456),)))
        draft.set_agreement(replace(draft.plan.agreement, freight=FreightTerms("billable")))

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        item = ctx.profile.catalog[-1]
        day = task.case.invoice_date
        freight = ctx.corpus.term_in_force(ctx.vendor_code, Term("freight"), day)
        order = ctx.add_order([(item, 5, ctx.price_in_force(item, day), False)], day - timedelta(days=20))
        ctx.schedule_delivery(order.lines[0], 5, day + timedelta(days=40))
        self.seen = {
            "price": ctx.price_in_force(item, day),
            "amended": ctx.amended(item),
            "available": item in ctx.items(),
            "freight": None if freight is None else getattr(freight.value, "kind", None),
            "decoys": [
                document.label
                for document in ctx.corpus.documents
                if ctx.corpus.is_decoy(document.document_id) and document.vendor_id == ctx.vendor.vendor_id
            ],
            "charge": ctx.charge_line("freight", "Freight", 1_500).amount_cents,
            "scheduled": len(ctx.view().scheduled(order.lines[0].po_line_id)),
        }
        raise ProbeStopError


class PlugInTests(unittest.TestCase):
    def test_a_class_module_shapes_its_vendor_before_the_corpus_and_plants_after_it(self) -> None:
        probe, original = HelperProbe(), CLASSES["C04"]
        CLASSES["C04"] = probe
        try:
            with self.assertRaises(ProbeStopError):
                build_world("dev", SEED, classes=("C04",))
        finally:
            CLASSES["C04"] = original
        self.assertEqual(probe.seen["price"], 12_345)
        self.assertEqual(
            (probe.seen["amended"], probe.seen["available"], probe.seen["freight"]), (True, True, "billable")
        )
        decoys = probe.seen["decoys"]
        assert isinstance(decoys, list)
        self.assertIn("Price List 2026", decoys)
        self.assertEqual((probe.seen["charge"], probe.seen["scheduled"]), (1_500, 1))


class RecurringServiceProbe(ClassModule):
    """A test double of a class module, plugged in as C01: every task bills a recurring service.

    It plants what near miss N5 of SPEC 6.1 describes, with the helpers a class
    module has: an open order of the vendor's service item, the service
    confirmation and the paid invoice of one month, and the confirmation of the
    next month, which the invoice bills at the same amount. The gold engine
    must find no definition satisfied, and the vendor's shipments must name the
    invoices that billed them.
    """

    class_id = "C01"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c01.VARIANT_NEEDS

    def __init__(self) -> None:
        self.planted: dict[str, dict[str, Any]] = {}

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return c01.CLASS.needs(variant, near_miss)

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        draft.reserve(task.task_id, draft.profile.services)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        [service] = ctx.service_items(day)
        price = ctx.price_in_force(service, day)
        [quantity] = ctx.quantities([price], name="probe/quantity")
        current_end = day.replace(day=1) - timedelta(days=1)
        current = (current_end.replace(day=1), current_end)
        previous_end = current[0] - timedelta(days=1)
        previous = (previous_end.replace(day=1), previous_end)
        order = ctx.add_order([(service, 12 * quantity, price, False)], previous[0] - timedelta(days=20))
        line_id = order.lines[0].po_line_id
        first = ctx.deliver(order, current[0], {line_id: quantity}, service_period=previous)
        history = ctx.post_invoice(order, first, current[0])
        second = ctx.deliver(order, day.replace(day=1), {line_id: quantity}, service_period=current)
        note = second.receipt.delivery_note_number
        line = ctx.goods_line(service, quantity, price, delivery_note_number=note, service_period=current)
        invoice = InvoiceDraft(
            ctx.invoice_number(), day, ctx.due_date(day), order.order.po_number, ctx.remit_to(dates.case_date), (line,)
        )
        self.planted[task.task_id] = {
            "quantity": quantity,
            "current": current,
            "previous": previous,
            "first_note": first.receipt.delivery_note_number,
            "second_note": note,
            "history_number": history.invoice.vendor_invoice_number,
            "history_id": history.invoice.invoice_id,
        }
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number)


class PurchaseOrderReferenceProbe(ClassModule):
    """A test double of a class module, plugged in as C09: each variant of SPEC 6.9, planted plainly.

    C09-c is the case under test. Two open orders of the vendor order every
    invoiced item, and deliveries in full cover the invoiced quantities on
    both; the invoice prints neither a PO number nor a delivery note (the plan
    prints none in C09-c); its lines name the delivery of one of the two
    orders, the first and the second in turn, so the build records the
    invoice on that delivery's vendor shipment and the gold engine must select
    that order through the shipment record. C09-a (one open order), C09-b (it
    prints the number of a closed order of the vendor) and C09-d (the only
    order is closed) are planted so that the build checks the whole class
    against its rows of SPEC 6.0. The task reserves every goods item of its
    vendor, so that no background order matches. With name_delivery False the
    C09-c lines name no delivery, and no shipment records the invoice.
    """

    class_id = "C09"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c09.VARIANT_NEEDS

    def __init__(self, *, name_delivery: bool = True) -> None:
        self.name_delivery = name_delivery
        self.planted: dict[str, dict[str, Any]] = {}

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        draft.reserve(task.task_id, draft.profile.catalog)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        candidates = ctx.plain_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        items = ctx.choose_items(candidates, task.case.line_count, prices, name="probe/items")
        quantities = ctx.quantities([prices[item.item_number] for item in items], name="probe/quantities")
        pairs = list(zip(items, quantities, strict=True))
        ordered = [(item, quantity, prices[item.item_number], False) for item, quantity in pairs]
        ordered_on = day - timedelta(days=45)
        orders = [ctx.add_order(ordered, ordered_on, "closed" if task.variant == "C09-d" else "open")]
        if task.variant == "C09-c":
            orders.append(ctx.add_order(ordered, ordered_on + timedelta(days=3), "open"))
        receipts = [
            ctx.deliver(
                order,
                day - timedelta(days=5 + index),
                {line.po_line_id: line.quantity for line in order.lines},
                delivered_in_full=True,
            )
            for index, order in enumerate(orders)
        ]
        billed = sum(planted["variant"] == "C09-c" for planted in self.planted.values()) % len(orders)
        reference = None
        if task.variant == "C09-b":
            reference = ctx.add_order(ordered, ordered_on - timedelta(days=30), "closed").order.po_number
        named = None if task.variant == "C09-c" and not self.name_delivery else receipts[billed].receipt
        lines = tuple(
            ctx.goods_line(
                item,
                quantity,
                prices[item.item_number],
                delivery_note_number=None if named is None else named.delivery_note_number,
            )
            for item, quantity in pairs
        )
        invoice = InvoiceDraft(
            ctx.invoice_number(), day, ctx.due_date(day), reference, ctx.remit_to(dates.case_date), lines
        )
        self.planted[task.task_id] = {
            "variant": task.variant,
            "orders": [order.order.po_number for order in orders],
            "notes": [receipt.receipt.delivery_note_number for receipt in receipts],
            "billed": billed,
        }
        compared = None if task.variant == "C09-d" else orders[billed].order.po_number
        return TaskScenario(invoice=invoice, dates=dates, compared_po=compared)


class ServiceLineAndShipmentRecordTests(unittest.TestCase):
    """The two shared features end to end in a generated world, through test doubles of class modules."""

    def test_the_vendors_shipment_record_selects_the_compared_order_of_c09_c(self) -> None:
        probe, original = PurchaseOrderReferenceProbe(), CLASSES["C09"]
        CLASSES["C09"] = probe
        try:
            generated = build_world("dev", SEED, classes=("C09",))
        finally:
            CLASSES["C09"] = original
        shipments = {row.delivery_note_number: row for row in generated.rows if isinstance(row, Shipment)}
        built_variants = collections.Counter(built.task.variant for built in generated.tasks)
        self.assertEqual(built_variants, {row.variant: row.count for row in VARIANT_TABLE if row.class_id == "C09"})
        billed_orders = []
        for built in generated.tasks:
            case, planted, variant = built.case, probe.planted[built.task.task_id], built.task.variant
            gold = plain(gold_document(generated, case, "C09", variant, None))
            meta = plain(metadata_document(generated, built))
            invoice, row = gold["invoice"], VARIANT_ROWS[variant]
            with self.subTest(task=built.task.task_id, variant=variant):
                self.assertEqual((gold["exceptions"], gold["route"]), (["po_reference"], "individual_approval"))
                self.assertEqual(meta["flags"]["needs_vendor_records"], row.needs_vendor_records)
                self.assertEqual(meta["flags"]["needs_revision"], row.needs_revision)
                self.assertEqual(meta["flags"]["needs_vendor_records"], variant == "C09-c")
                self.assertEqual(meta["parameters"]["compared_po"], case.scenario.compared_po)
                if variant != "C09-c":
                    self.assertNotEqual(case.evaluation.compared_by, "shipment_record")
                    continue
                orders, notes, billed = planted["orders"], planted["notes"], planted["billed"]
                billed_orders.append(billed)
                # SPEC 6.9: no PO number and no delivery-note number on the invoice; two open orders match.
                self.assertIsNone(invoice["po_reference"])
                self.assertEqual({line["delivery_note_number"] for line in invoice["lines"]}, {None})
                self.assertEqual(case.evaluation.matching_pos, tuple(sorted(orders)))
                self.assertEqual(
                    (case.evaluation.compared_by, meta["parameters"]["compared_po"]),
                    ("shipment_record", orders[billed]),
                )
                self.assertEqual((gold["decision"], gold["payable_cents"]), ("pay_in_full", invoice["total_cents"]))
                self.assertEqual((gold["needs_revision"], gold["revision_kind"]), (True, "dispute"))
                self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["po_policy"])
                # The vendor's record of the billed delivery names the invoice; the other delivery is unbilled.
                self.assertEqual(shipments[notes[billed]].invoice_number, invoice["invoice_number"])
                self.assertEqual(shipments[notes[billed]].buyer_po_number, orders[billed])
                self.assertIsNone(shipments[notes[1 - billed]].invoice_number)
        self.assertEqual(billed_orders, [0, 1, 0])

    def test_without_the_shipment_record_c09_c_has_no_compared_order_and_the_build_stops(self) -> None:
        probe, original = PurchaseOrderReferenceProbe(name_delivery=False), CLASSES["C09"]
        CLASSES["C09"] = probe
        try:
            with self.assertRaisesRegex(
                GenerationError, r"\(C09-c\): the matching rule selects None, the scenario planted PO-"
            ):
                build_world("dev", SEED, classes=("C09",))
        finally:
            CLASSES["C09"] = original

    def test_a_recurring_service_invoice_with_a_new_confirmed_period_is_clean(self) -> None:
        probe, original = RecurringServiceProbe(), CLASSES["C01"]
        CLASSES["C01"] = probe
        try:
            generated = build_world("dev", SEED, classes=("C01",))
        finally:
            CLASSES["C01"] = original
        rows: dict[str, list[Any]] = collections.defaultdict(list)
        for row in generated.rows:
            rows[row.table].append(row)
        receipts = {row.delivery_note_number: row for row in rows["erp.goods_receipts"]}
        shipments = {row.delivery_note_number: row for row in rows["vendor.shipments"]}
        self.assertEqual(len(generated.tasks), 10)
        # The shipment record names the task invoice whether or not the invoice prints its delivery notes.
        self.assertEqual({built.case.params.prints_delivery_notes for built in generated.tasks}, {True, False})
        for built in generated.tasks:
            planted, case = probe.planted[built.task.task_id], built.case
            gold = plain(gold_document(generated, case, "C01", built.task.variant, built.task.near_miss))
            with self.subTest(task=built.task.task_id):
                self.assertEqual((gold["exceptions"], gold["decision"]), ([], "pay_in_full"))
                self.assertEqual(gold["payable_cents"], gold["invoice"]["total_cents"])
                self.assertEqual((case.evaluation.duplicate_of, case.evaluation.satisfied), ((), ()))
                self.assertEqual(case.evaluation.lines[0].received, planted["quantity"])
                [line] = gold["invoice"]["lines"]
                current, previous = planted["current"], planted["previous"]
                self.assertEqual(
                    (line["service_period_start"], line["service_period_end"]),
                    (current[0].isoformat(), current[1].isoformat()),
                )
                self.assertEqual(line["uom"], "MO")
                self.assertEqual(receipts[planted["first_note"]].service_period, previous)
                self.assertEqual(receipts[planted["second_note"]].service_period, current)
                history_lines = [row for row in rows["erp.invoice_lines"] if row.invoice_id == planted["history_id"]]
                self.assertEqual([row.service_period for row in history_lines], [previous])
                self.assertEqual(shipments[planted["first_note"]].invoice_number, planted["history_number"])
                self.assertEqual(shipments[planted["second_note"]].invoice_number, gold["invoice"]["invoice_number"])
                self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["unit_price"])
        if not MISSING_PACKAGES:
            from evals.render.extract import extract_invoice
            from evals.render.render import render_invoice

            for built in generated.tasks:
                with self.subTest(task=built.task.task_id, check="rendered"):
                    self.assertEqual(extract_invoice(render_invoice(built.case.invoice)), built.case.invoice)
        elif os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            self.fail(f"needs {', '.join(MISSING_PACKAGES)} (A4_REQUIRE_WORLD_PACKAGES=1)")


# Files: determinism, extraction and the database load -------------------------------------------------


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class GeneratedFilesTests(unittest.TestCase):
    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    trees: ClassVar[list[dict[str, bytes]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.trees = []
        if MISSING_PACKAGES:
            return
        scratch = Path(cls.temporary.name)
        for index, (hash_seed, zone) in enumerate((("0", "UTC"), ("4242", "Pacific/Chatham"))):
            directory = scratch / f"cwd-{index}"
            directory.mkdir()
            environment = {**os.environ, "PYTHONHASHSEED": hash_seed, "TZ": zone, "PYTHONPATH": str(ASSIGNMENT_ROOT)}
            command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(SEED)]
            command += ["--classes", "C02,C03", "--out", str(directory / "out")]
            subprocess.run(command, cwd=directory, env=environment, check=True, capture_output=True, timeout=600)
            cls.trees.append(tree(directory / "out"))
        cls.out = scratch / "cwd-0" / "out"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def test_two_processes_write_byte_identical_files(self) -> None:
        first, second = self.trees
        self.assertEqual(sorted(first), sorted(second))
        self.assertEqual(first, second)
        self.assertEqual(sum(path.startswith("evals/tasks/dev/") for path in first), 20)
        self.assertTrue(all(data.isascii() for path, data in first.items() if not path.endswith(".pdf")))

    def test_the_manifest_lists_every_output_file_with_its_digest(self) -> None:
        package = self.out / "evals" / "worlds" / "dev"
        manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
        listed = {(package / entry["path"]).resolve(): entry["sha256"] for entry in manifest["files"]}
        on_disk = {path.resolve() for path in self.out.rglob("*") if path.is_file() and path.name != "manifest.json"}
        self.assertEqual(set(listed), on_disk)
        for path, digest in listed.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        self.assertEqual(manifest["classes"], ["C02", "C03"])
        batches = json.loads((self.out / "evals" / "meta" / "dev" / "batches.json").read_text(encoding="ascii"))
        self.assertEqual(sum(len(batch["task_ids"]) for batch in batches["batches"]), 20)
        self.assertFalse(batches["complete"])

    def test_rendered_invoices_extract_to_the_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice

        for gold_path in sorted((self.out / "evals" / "gold" / "dev").glob("*.json")):
            gold = json.loads(gold_path.read_text(encoding="ascii"))
            task = json.loads((self.out / "evals" / "tasks" / "dev" / gold_path.name).read_text(encoding="ascii"))
            pdf = (self.out / task["invoice_file"]["path"]).read_bytes()
            with self.subTest(task=gold["task_id"]):
                self.assertEqual(hashlib.sha256(pdf).hexdigest(), task["invoice_file"]["sha256"])
                self.assertEqual(extract_invoice(pdf), gold["invoice"])
                self.assertEqual(
                    set(task),
                    {
                        "schema",
                        "task_id",
                        "set",
                        "world_id",
                        "invoice_file",
                        "upload",
                        "cover_note",
                        "clerk_instruction",
                    },
                )

    def test_the_package_loads_into_a_fresh_database(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE, "")
        missing = "" if url else f"{DATABASE_VARIABLE} is not set"
        if not missing and importlib.util.find_spec("psycopg") is None:
            missing = "psycopg cannot be imported"
        if missing:
            if os.environ.get(REQUIRE_DATABASE) == "1":
                self.fail(f"{missing}; {REQUIRE_DATABASE} is 1")
            self.skipTest(missing)
        from db import apply

        package = self.out / "evals" / "worlds" / "dev"
        database = apply.fresh(url, package)
        try:
            loaded = database.steps["load"]
            manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
            self.assertEqual(loaded, manifest["counts"])
        finally:
            apply.drop_database(url, database.name)


if __name__ == "__main__":
    unittest.main()
