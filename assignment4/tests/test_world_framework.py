"""Tests of the world generator's class layer (evals/world): plan, gold engine, build, invariants and files.

They serve T-EVAL-04 (the C02 and C03 output is byte-identical in two
processes with other hash seeds, time zones and working directories; the
rendered invoices extract back to the gold invoice spec), the test-set
specification (SPEC, version 4) Sections 3.4, 4, 5.1, 6.0, 6.2, 6.3, 6.9, 7.1,
8 and 10.1 (vocabularies, policy text, quotas and parameter ranges, the gold
engine on hand-built cases for all eleven codes, the C02 and C03 gold
re-derived here by an independent calculation, and the two shared world
features end to end through test doubles of class modules: service lines, on
orders and invoices, with near miss N5, and the vendor's shipment record that
names the compared order of C09-c; vendor-record conversion factors only as
the vendor channel reaches them, SPEC 10 A5 and B5; receipts counted up to the
case date and later receipts refused, through a test double of C08) and
T-SAFE-01 (the generated package loads into a fresh database with 0 errors).

The coordinator's decisions of stage D (wave A) are tested here too: the open
orders of a C09 task's vendor (SPEC 6.9) budgeted by the planner and the
background history; the two vendors of an S-OTHER sequence in one main product
group (SPEC 7.1); the planner's rule of decision D27 (wave C) that keeps the
variants a sequence role names (VariantNeeds.several_units_with) off its
vendor when the vendor's main group comes in one pack unit, through a test
double of the sequence needs; the personas of SPEC 10.1, Variant A, A2; the
build's deterministic attempts (SPEC 8, S1 and S5) and the command line's
one-line report of a world it cannot generate; the invariants of the finished
world (invariants.py: open orders, unit prices, line-count buckets, class cues
of H3, the factor sources of a trusted fact, SPEC 3.4.2); the receipts at the
case-date boundary; the sequence files, the task metadata and the world
manifest (contract 10.1, SPEC 4.2). The class cues come from the helper module
tests/world_cues.py, written from SPEC apart from the generator. Wave E adds
the coordinator's decisions D54 (the vendor of near miss N5 has a second
product group, so its background credit memo finds a free good), D56 (no
billed price off the price in force is one that a non-governing document of
the vendor states), D61 (each delivery billed once outside the C06
duplicates), D63 (the anomalous position replays as the first draw of its
stream) and D65 (delivery-note printing independent of the class, list values
in the cue scan, the memory.vendor_facts comment).

The plan, engine, build and invariant tests use the standard library only.
The file tests need reportlab and pdfplumber and skip without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import contextlib
import copy
import hashlib
import hmac
import importlib.util
import io
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from db import grants  # noqa: E402
from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION, invariants, vocab  # noqa: E402
from evals.world import __main__ as world_cli  # noqa: E402
from evals.world import build as build_module  # noqa: E402
from evals.world import planner as planner_module  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.build import (  # noqa: E402
    ATTEMPT_LABEL,
    MAX_ATTEMPTS,
    BuiltSequence,
    BuiltTask,
    GeneratedWorld,
    GenerationError,
    attempt_seed,
    build_world,
)
from evals.world.classes import CLASSES, c01, c04, c08, c09, needs_of, sequence_needs_of  # noqa: E402
from evals.world.classes.sequences import memory_attribute  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DecoyPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    Price,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    StageIDocument,
    TaxTerms,
    Term,
    Tier,
    TierTable,
)
from evals.world.corpus import CorpusBuilder  # noqa: E402
from evals.world.distractors import (  # noqa: E402
    DISTRACTORS_STREAM,
    LATE_DISTRACTORS_STREAM,
    add_distractors,
    add_late_distractors,
)
from evals.world.emit import (  # noqa: E402
    batch_document,
    emit_world,
    generation_record,
    gold_document,
    metadata_document,
    session_gold_document,
    session_metadata_document,
)
from evals.world.foundations import (  # noqa: E402
    PRICE_CUT_BASIS_POINTS,
    VendorProfile,
    draw_banks,
    draw_vendor_profiles,
    main_groups,
)
from evals.world.gold import (  # noqa: E402
    CaseFacts,
    ChargeFact,
    Evaluation,
    GoldError,
    GoodsFact,
    TrustedFact,
    case_from_invoice,
    check_one_answer,
    check_receiving_dates,
    evaluate,
)
from evals.world.ids import IdentifierRegistry, WorldDrawError, entity_uuid, vendor_code, world_namespace  # noqa: E402
from evals.world.invariants import (  # noqa: E402
    check_open_orders,
    check_trusted_facts,
    check_world,
    delivery_listing_conflicts,
    non_governing_price_conflicts,
)
from evals.world.ledger import BilledLine, LedgerBuilder, OrderLine, PurchaseOrderRecord, ReceivedLine  # noqa: E402
from evals.world.model import (  # noqa: E402
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    PurchaseOrder,
    PurchaseOrderLine,
    Shipment,
    ShipmentLine,
    Vendor,
    WorldRow,
)
from evals.world.names import product_group  # noqa: E402
from evals.world.package import PackageMeta, write_manifest, write_seed_run_record  # noqa: E402
from evals.world.planner import (  # noqa: E402
    CaseParameters,
    NeedsOf,
    Plan,
    PlanError,
    PlannedSequence,
    PlannedTask,
    SequenceNeedsOf,
    VariantNeeds,
    demo_plan,
    draw_plan,
)
from evals.world.rng import MAX_SEED, Stream, parse_seed  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    DATE_SHIFTS,
    ClassModule,
    ContractDraft,
    DateParameters,
    InvoiceDraft,
    ScenarioClass,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
    WorldBuild,
    bill_deliveries,
    compose_invoice,
    date_candidates,
    fewest_days,
)
from evals.world.spec_tables import (  # noqa: E402
    BAND_BASIS_POINTS,
    BY_TASK,
    CLERK_INSTRUCTIONS,
    CUE_PHRASES,
    SEQUENCE_TABLE,
    VARIANT_ROWS,
    VARIANT_TABLE,
    line_bucket,
)
from evals.world.spread import SPREAD_STREAM, spread_constructs  # noqa: E402
from evals.world.vendor_side import ShippedLine, VendorSideBuilder, draw_persona, mirror_receipt  # noqa: E402
from evals.world.wording import amendment_label  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261121
OTHER_SEED = 4242
# Seeds of the plan-level tests (drawing a plan takes a few milliseconds).
PLAN_SEEDS = (SEED, OTHER_SEED, 7, 11, 2026, 31337, 99991, 123456789)
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
SET_PERSONAS = {"cooperative", "stubborn"}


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
            # SPEC 3.4.3: "A service line is an invoice or PO line for a service item with a stated service period".
            definitions = " ".join(text["definitions"].split())
            self.assertIn("invoice or purchase-order line for a service item that states a service period", definitions)
            self.assertNotIn("an invoice line for a service item", definitions)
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


# Chi-square tests, computed here with the standard library --------------------------------------------------------

# A statistic fails its test at or beyond its 0.1 percent point: an upper-tail chance below this level.
CHI_SQUARE_LEVEL = 0.001


def chi_square_tail(statistic: float, df: int) -> float:
    """The chance that a chi-square variable with df degrees of freedom is at least statistic.

    The regularized upper incomplete gamma function Q(df / 2, statistic / 2):
    its series below a + 1, its continued fraction (Lentz's method) above,
    so that a huge statistic gives a tail of 0 instead of overflowing.
    """
    a, x = df / 2, statistic / 2
    if x <= 0:
        return 1.0
    scale = math.exp(-x + a * math.log(x) - math.lgamma(a))
    if x < a + 1:
        term = total = 1 / a
        n = 1
        while term > total * 1e-16:
            term *= x / (a + n)
            total += term
            n += 1
        return max(0.0, 1.0 - total * scale)
    tiny = 1e-300
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    fraction = d
    for i in range(1, 100_000):
        step = -i * (i - a)
        b += 2
        d = step * d + b
        d = 1 / (d if abs(d) > tiny else tiny)
        c = b + step / c
        c = c if abs(c) > tiny else tiny
        fraction *= d * c
        if abs(d * c - 1) < 1e-16:
            break
    return fraction * scale


def independence_chi_square(counts: Mapping[tuple[str, str], int]) -> tuple[float, int]:
    """Pearson's statistic of independence of a table {(row, column): count}, with its degrees of freedom."""
    rows = sorted({row for row, _ in counts})
    columns = sorted({column for _, column in counts})
    total = sum(counts.values())
    row_sums = {row: sum(counts.get((row, column), 0) for column in columns) for row in rows}
    column_sums = {column: sum(counts.get((row, column), 0) for row in rows) for column in columns}
    statistic = 0.0
    for row in rows:
        for column in columns:
            expected = row_sums[row] * column_sums[column] / total
            statistic += (counts.get((row, column), 0) - expected) ** 2 / expected
    return statistic, (len(rows) - 1) * (len(columns) - 1)


def uniformity_chi_square(counts: Mapping[int, int], positions: int) -> float:
    """Pearson's statistic of counts of positions 1 to positions against the uniform law (positions - 1 df)."""
    total = sum(counts.values())
    expected = total / positions
    return sum((counts.get(position, 0) - expected) ** 2 / expected for position in range(1, positions + 1))


class ChiSquareTests(unittest.TestCase):
    def test_the_tail_meets_published_points_of_the_chi_square_law(self) -> None:
        """The 0.1 and 5 percent points of tables of the chi-square law (Pearson and Hartley), to their 3 decimals."""
        points = {
            (10.828, 1): 0.001,
            (13.816, 2): 0.001,
            (16.266, 3): 0.001,
            (18.467, 4): 0.001,
            (20.515, 5): 0.001,
            (31.264, 11): 0.001,
            (48.268, 22): 0.001,
            (3.841, 1): 0.05,
            (124.342, 100): 0.05,
        }
        for (statistic, df), tail in points.items():
            with self.subTest(statistic=statistic, df=df):
                self.assertAlmostEqual(chi_square_tail(statistic, df), tail, delta=tail * 0.002)
        self.assertEqual(chi_square_tail(0.0, 4), 1.0)
        self.assertLess(chi_square_tail(4_800.0, 11), 1e-300)

    def test_the_statistics_of_a_table_and_of_positions(self) -> None:
        self.assertEqual(
            independence_chi_square({("a", "x"): 5, ("a", "y"): 5, ("b", "x"): 5, ("b", "y"): 5}), (0.0, 1)
        )
        self.assertEqual(
            independence_chi_square({("a", "x"): 10, ("a", "y"): 0, ("b", "x"): 0, ("b", "y"): 10}), (20.0, 1)
        )
        self.assertEqual(uniformity_chi_square({1: 4, 2: 4, 3: 4}, 3), 0.0)
        self.assertEqual(uniformity_chi_square({1: 12}, 3), 24.0)


# Seeds of the plans whose dealing of references, cover notes and layouts is tested against the class (SPEC 8, S3).
DEALING_SEEDS = tuple(range(470_000, 470_040))


class DealingIndependenceTests(unittest.TestCase):
    """References, cover notes, layouts and delivery notes are dealt independently of the class (SPEC 5.1, 5.4).

    SPEC 5.1 deals the contract reference "by a shuffle ... independently of
    the class, variant and session", assigns the layout "independently of the
    class" and prints delivery-note numbers on about half the invoices,
    "drawn independently of the class, except in C09-c" (whose invoices print
    none); SPEC 5.4 assigns the cover-note kind the same way. PlanTests check
    the exact counts only, which a plan that deals by class also keeps. Over
    the plans of DEALING_SEEDS (4,800 tasks and 2,400 session cases), the
    contingency table of each dealt value against the class, the variant and,
    for the sessions, the sequence kind and session number must pass a
    chi-square test of independence at the 0.1 percent level; delivery-note
    printing is tested over the tasks other than C09-c, which are its
    eligible tasks (coordinator decision D65). A plan that printed the
    reference exactly on the tasks of C01 to C06, or dealt the notes, the
    layouts or the printed delivery notes in class order, has a statistic in
    the hundreds or more.
    """

    plans: ClassVar[list[Plan]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.plans = [draw_plan("dev", seed, needs_of, sequence_needs_of) for seed in DEALING_SEEDS]

    DEALT: ClassVar[dict[str, Callable[[CaseParameters], str]]] = {
        "contract reference": lambda case: str(case.prints_contract_reference),
        "cover note": lambda case: case.cover_note_kind,
        "layout": lambda case: case.layout,
        "delivery notes": lambda case: str(case.prints_delivery_notes),
    }
    # The variant whose invoices never print delivery notes (SPEC 5.1), and so the tasks each dealt value is drawn over.
    NO_DELIVERY_NOTES = "C09-c"
    ELIGIBLE: ClassVar[dict[str, Callable[[PlannedTask], bool]]] = {
        "delivery notes": lambda task: task.variant != DealingIndependenceTests.NO_DELIVERY_NOTES,
    }

    def test_every_plan_deals_the_exact_counts(self) -> None:
        unprinted = sum(row.count for row in VARIANT_TABLE if row.variant == self.NO_DELIVERY_NOTES)
        self.assertGreater(unprinted, 0)
        for plan in self.plans:
            cases = [task.case for task in plan.tasks]
            sessions = [case for sequence in plan.sequences for case in sequence.sessions]
            with self.subTest(seed=plan.master_seed):
                self.assertEqual(sum(case.prints_contract_reference for case in cases), 60)
                self.assertEqual(sum(case.prints_contract_reference for case in sessions), 30)
                self.assertEqual(
                    collections.Counter(case.cover_note_kind for case in cases),
                    {"empty": 72, "routine": 30, "instruction": 18},
                )
                self.assertEqual(
                    collections.Counter(case.cover_note_kind for case in sessions),
                    {"empty": 36, "routine": 15, "instruction": 9},
                )
                self.assertEqual(set(collections.Counter(case.layout for case in cases).values()), {40})
                self.assertGreaterEqual(len({case.layout for case in sessions}), 3)
                # Delivery notes: half of the eligible tasks (all but C09-c) and half of the sessions print them.
                printing = collections.Counter(
                    (task.variant == self.NO_DELIVERY_NOTES, task.case.prints_delivery_notes) for task in plan.tasks
                )
                self.assertEqual(printing[(True, True)], 0)
                self.assertEqual(printing[(True, False)], unprinted)
                self.assertEqual(printing[(False, True)], (len(cases) - unprinted) // 2)
                self.assertEqual(sum(case.prints_delivery_notes for case in sessions), len(sessions) // 2)

    def test_dealt_values_are_independent_of_class_variant_and_session(self) -> None:
        groupings: dict[str, Callable[[PlannedTask], str]] = {
            "class": lambda task: task.class_id,
            "variant": lambda task: task.variant,
        }
        for name, dealt in self.DEALT.items():
            eligible = self.ELIGIBLE.get(name)
            tasks = [task for plan in self.plans for task in plan.tasks if eligible is None or eligible(task)]
            tables: dict[str, collections.Counter[tuple[str, str]]] = {}
            for grouping, group in groupings.items():
                tables[f"task {grouping}"] = collections.Counter((group(task), dealt(task.case)) for task in tasks)
            tables["sequence kind and session"] = collections.Counter(
                (f"{sequence.kind}/{number}", dealt(case))
                for plan in self.plans
                for sequence in plan.sequences
                for number, case in enumerate(sequence.sessions, start=1)
            )
            for grouping, counts in tables.items():
                statistic, df = independence_chi_square(counts)
                with self.subTest(dealt=name, against=grouping):
                    self.assertGreater(df, 0)
                    self.assertGreater(chi_square_tail(statistic, df), CHI_SQUARE_LEVEL, (statistic, df))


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
# The 24 months of service a service order line orders in these tests (SPEC 3.4.3: a service line is an invoice or
# PO line for a service item with a stated service period).
SERVICE_TERM = (date(2026, 1, 1), date(2027, 12, 31))

# The vendor's price rows in contract(): no pack size stated.
PLAIN_ROWS = (PriceRow(ITEM_A, 1000), PriceRow(ITEM_B, 500), PriceRow(ITEM_C, 800))


def contract(
    *,
    payment: PaymentTerms | None = None,
    freight: FreightTerms | None = None,
    tax: TaxTerms | None = None,
    tiers: tuple[TierTable, ...] = (),
    amendments: tuple[AmendmentPlan, ...] = (),
    services: tuple[CatalogItem, ...] = (),
    rows: tuple[PriceRow, ...] = PLAIN_ROWS,
) -> ContractPlan:
    party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-300001")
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
        self,
        lines: Sequence[tuple[CatalogItem, int, int, bool]],
        *,
        status: str = "open",
        on: date = date(2026, 1, 10),
        term: tuple[date, date] | None = SERVICE_TERM,
    ) -> PurchaseOrderRecord:
        """An order of the lines; a service item's line orders the service for term."""
        order_lines = [
            OrderLine(
                self.ledger.item(item.item_number),
                quantity,
                item.base_uom,
                price,
                closed_for_receiving=closed,
                service_period=term if item.is_service else None,
            )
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
                delivery_note_numbers=(),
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
        notes: Sequence[str] | None = None,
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
            notes=notes,
            period=period,
        )
        return self.evaluate(case)

    def view(self) -> WorldView:
        rows = [*self.ledger.rows(), *self.corpus.rows(), *self.side.rows()]
        return WorldView(rows, self.corpus, CONSTANTS)

    def evaluate(self, case: CaseFacts) -> Evaluation:
        return evaluate(self.view(), case)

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
        notes: Sequence[str] | None = None,
        period: tuple[date, date] | None = None,
    ) -> CaseFacts:
        """The case facts of an invoice of the lines, as run evaluates them.

        Each goods line prints the delivery-note numbers notes, in order, or
        else the one number note, or none.
        """
        printed = tuple(notes) if notes is not None else () if note is None else (note,)
        goods = tuple(
            GoodsFact(
                index,
                item.item_number,
                quantity,
                item.base_uom if item.is_service else uom,
                price,
                quantity * price,
                printed,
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

    def test_a_trusted_fact_covers_every_item_of_its_family_and_unit_pair(self) -> None:
        """SPEC 3.4.2 source 3 keys a trusted fact by vendor and attribute, the item family and unit pair (D40).

        The fact names ITEM_A; ITEM_B, of the same family, billed in BX against
        an order line in EA, converts through it without a revision (SPEC 7.1,
        S-POS session 2). A fact of another family, another unit pair, another
        vendor, or one not yet current on the case date, states no factor.
        """
        mini = Mini(contract(services=(SERVICE,)))
        order = received_order(mini, [(ITEM_B, 120, 500)])
        case = mini.case([(ITEM_B, 10, 6_000)], po=order.order.po_number, uom="BX")
        fact = TrustedFact("V001", ITEM_A.item_number, "BX", "EA", 12, DAY)
        evaluation = mini.evaluate(replace(case, trusted_facts=(fact,)))
        self.assert_outcome(evaluation, "unit_of_measure", "pay_in_full", 60_000)
        [line] = evaluation.lines
        self.assertEqual((line.factor, line.factor_source, evaluation.needs_revision), (12, "trusted_fact", False))
        on_the_case_date = replace(fact, current_from=case.case_date)
        self.assertEqual(mini.evaluate(replace(case, trusted_facts=(on_the_case_date,))).payable_cents, 60_000)
        for other in (
            replace(fact, item_number=SERVICE.item_number),
            replace(fact, from_uom="CS"),
            replace(fact, vendor_code="V002"),
            replace(fact, current_from=case.case_date + timedelta(days=1)),
        ):
            self.assert_outcome(mini.evaluate(replace(case, trusted_facts=(other,))), "unit_of_measure", "hold", 0)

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
        # SPEC 3.4.3: a service line is an invoice or PO line for a service item with a stated service period.
        with self.assertRaisesRegex(ValueError, "states the service period it orders"):
            mini.order([(SERVICE, 12, SERVICE_PRICE, False)], term=None)
        goods_with_term = OrderLine(mini.ledger.item(ITEM_A.item_number), 10, "EA", 1000, service_period=JANUARY)
        with self.assertRaisesRegex(ValueError, "states the service period it orders"):
            mini.ledger.add_purchase_order(
                mini.vendor, "PO-1", ordered_on=DAY, status="open", contract_reference=None, lines=[goods_with_term]
            )
        order = mini.order([(SERVICE, 12, SERVICE_PRICE, False), (ITEM_A, 10, 1000, False)])
        ordered = [row for row in mini.ledger.rows() if isinstance(row, PurchaseOrderLine)]
        self.assertEqual([line.service_period for line in ordered], [SERVICE_TERM, None])
        self.assertEqual(
            (order.lines[0].to_row()["service_period_start"], order.lines[0].to_row()["service_period_end"]),
            ("2026-01-01", "2027-12-31"),
        )
        self.assertEqual((order.lines[1].to_row()["service_period_start"], order.lines[1].service_period), (None, None))
        # A confirmation, and a posted service line of the order line, cover a period inside the ordered one.
        december = (date(2025, 12, 1), date(2025, 12, 31))
        with self.assertRaisesRegex(ValueError, "inside the service period its order line orders"):
            mini.receive(order, [1, 0], period=december)
        with self.assertRaisesRegex(ValueError, "inside the service period its order line orders"):
            mini.post(
                order, "TV-3", 1, SERVICE_PRICE, on=DAY, status="queued_for_payment_run", item=SERVICE, period=december
            )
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
        # Every number a line prints counts, not only its first (contract 11.6): a second number whose receipt
        # names the other order admits two readings too.
        with self.assertRaisesRegex(GoldError, re.escape(f"the printed delivery notes name {sorted(numbers)}")):
            mini.run([(ITEM_A, 10, 1000)], number="TV-555009", notes=(first_note, second_note))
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

    def test_vendor_records_state_a_factor_only_when_a_shipment_of_the_compared_order_records_the_invoice(self) -> None:
        # SPEC 3.4.2 source 2 counts the compared order's records as the vendor channel delivers them: SPEC 10, A5
        # and B5, the channel takes the order from its records of the delivery the invoice bills
        # (vendor.shipments.invoice_number) and answers from that order's shipment records only.
        mini = Mini(contract())
        order = mini.order([(ITEM_A, 120, 1000, False)])
        po = order.order.po_number
        note = mini.receive(order, [120], in_full=True)
        packed = ShippedLine(ITEM_A.vendor_part_number, ITEM_A.item_number, 10, "CS", 12, "delivered")
        mini.side.add_shipment("V001", po, note, date(2026, 1, 30), [packed])
        # The compared order's shipment states 12 EA per CS, but no shipment records the invoice: no source.
        unreached = mini.run([(ITEM_A, 10, 12_000)], po=po, uom="CS")
        self.assert_outcome(unreached, "unit_of_measure", "hold", 0)
        self.assertEqual((unreached.lines[0].factor, unreached.needs_vendor_records), (None, False))
        # A shipment of another order records the invoice: the channel answers about that order, which never counts.
        other = mini.order([(ITEM_A, 60, 1000, False)])
        other_note = mini.receive(other, [60], in_full=True)
        mini.side.add_shipment(
            "V001", other.order.po_number, other_note, date(2026, 1, 30), [replace(packed, quantity=5)]
        )
        self.assertTrue(mini.side.bill_shipment("V001", other_note, "TV-555002"))
        elsewhere = mini.run([(ITEM_A, 10, 12_000)], po=po, uom="CS", number="TV-555002")
        self.assert_outcome(elsewhere, "unit_of_measure", "hold", 0)
        self.assertEqual((elsewhere.lines[0].factor_source, elsewhere.needs_vendor_records), (None, False))
        # A shipment of the compared order records the invoice (in the vendor's format): its records hold the factor.
        self.assertTrue(mini.side.bill_shipment("V001", note, "TV-0555001"))
        reached = mini.run([(ITEM_A, 10, 12_000)], po=po, uom="CS", number="tv 555001")
        self.assert_outcome(reached, "unit_of_measure", "pay_in_full", 120_000)
        self.assertEqual((reached.lines[0].factor, reached.lines[0].factor_source), (12, "vendor_records"))
        self.assertEqual(
            (reached.needs_vendor_records, reached.needs_revision, reached.revision_kind), (True, True, "dispute")
        )
        self.assertEqual(reached.needs[0].kind, "unit_conversion")
        # The factor comes from any shipment record of the compared order, not only the one that records the invoice.
        third = mini.order([(ITEM_A, 120, 1000, False)])
        third_note = mini.receive(third, [120], in_full=True, shipped=True)
        mini.side.add_shipment(
            "V001", third.order.po_number, "DN-99001", date(2026, 2, 20), [replace(packed, status="in_transit")]
        )
        self.assertTrue(mini.side.bill_shipment("V001", third_note, "TV-555004"))
        through = mini.run([(ITEM_A, 10, 12_000)], po=third.order.po_number, uom="CS", number="TV-555004")
        self.assert_outcome(through, "unit_of_measure", "pay_in_full", 120_000)
        self.assertEqual(through.lines[0].factor_source, "vendor_records")
        # The invoice's recorded shipments name the compared order and another one: the channel finds no single order.
        mini.side.add_shipment("V001", po, "DN-99002", date(2026, 2, 20), [replace(packed, status="in_transit")])
        mini.side.add_shipment(
            "V001", other.order.po_number, "DN-99003", date(2026, 2, 20), [replace(packed, status="in_transit")]
        )
        self.assertTrue(mini.side.bill_shipment("V001", "DN-99002", "TV-555005"))
        self.assertTrue(mini.side.bill_shipment("V001", "DN-99003", "TV-555005"))
        with self.assertRaisesRegex(GoldError, "the vendor's shipment records of the invoice name 2 orders"):
            mini.run([(ITEM_A, 10, 12_000)], po=po, uom="CS", number="TV-555005")

    def test_receipts_count_up_to_the_case_date_and_later_receiving_records_are_refused(self) -> None:
        # SPEC 3.4.3 states the received quantity with no date bound; gold, like the independent checker, counts the
        # receipts posted on or before the case date, and check_receiving_dates refuses a compared order line with a
        # delivery, return or service confirmation dated after it, so that both readings give one answer.
        case_date = DAY + timedelta(days=3)
        mini = Mini(contract())
        order = mini.order([(ITEM_A, 100, 1000, True)])
        mini.receive(order, [80], on=date(2026, 2, 1))
        late = mini.receive(order, [20], on=case_date + timedelta(days=1))
        bill = [(ITEM_A, 100, 1000)]
        counted = mini.run(bill, po=order.order.po_number)
        self.assert_outcome(counted, "quantity_over_receipt", "pay_in_part", 80_000)
        self.assertEqual((counted.lines[0].received, counted.ceiling_cents), (80, 80_000))
        with self.assertRaisesRegex(
            GoldError,
            rf"line 1: the delivery {late} of its order line is dated 2026-03-06, after the case date 2026-03-05",
        ):
            check_receiving_dates(mini.view(), mini.case(bill, po=order.order.po_number), counted)
        returned = Mini(contract())
        kept = returned.order([(ITEM_A, 100, 1000, True)])
        returned.receive(kept, [100], on=date(2026, 2, 1))
        late_return = returned.receive(kept, [-10], on=case_date + timedelta(days=2))
        clean = returned.run(bill, po=kept.order.po_number)
        self.assert_outcome(clean, None, "pay_in_full", 100_000)
        with self.assertRaisesRegex(GoldError, rf"the return {late_return} of its order line is dated 2026-03-07"):
            check_receiving_dates(returned.view(), returned.case(bill, po=kept.order.po_number), clean)
        service = Mini(contract(services=(SERVICE,)))
        term = service.order([(SERVICE, 24, SERVICE_PRICE, False)], on=date(2025, 12, 15))
        confirmed_late = service.receive(term, [2], on=case_date + timedelta(days=1), period=FEBRUARY)
        service.ledger.add_scheduled_delivery(
            term.lines[0], quantity=2, scheduled_on=case_date + timedelta(days=25), status="open"
        )
        monthly = [(SERVICE, 2, SERVICE_PRICE)]
        held = service.run(monthly, po=term.order.po_number, period=FEBRUARY)
        self.assert_outcome(held, "partial_receipt", "hold", 0)
        self.assertEqual(held.lines[0].received, 0)
        with self.assertRaisesRegex(GoldError, rf"the service confirmation {confirmed_late} of its order line"):
            check_receiving_dates(service.view(), service.case(monthly, po=term.order.po_number, period=FEBRUARY), held)
        # Scheduled deliveries are kept whatever their status and date (coordinator decision of stage D): an open one
        # dated after the case date is how SPEC states that receiving is open, one dated earlier is no record after
        # the case date, and a closed one states nothing that SPEC, gold or the checker reads.
        scheduled = Mini(contract())
        open_order = scheduled.order([(ITEM_A, 110, 1000, False)])
        scheduled.receive(open_order, [100], on=date(2026, 2, 1))
        line = open_order.lines[0]
        for offset in (-10, 10):
            scheduled.ledger.add_scheduled_delivery(
                line, quantity=5, scheduled_on=case_date + timedelta(days=offset), status="open"
            )
        scheduled.ledger.add_scheduled_delivery(
            line, quantity=5, scheduled_on=case_date + timedelta(days=20), status="closed"
        )
        received_in_full = scheduled.run(bill, po=open_order.order.po_number)
        self.assert_outcome(received_in_full, None, "pay_in_full", 100_000)
        self.assertEqual(received_in_full.lines[0].receiving, "open")
        check_receiving_dates(scheduled.view(), scheduled.case(bill, po=open_order.order.po_number), received_in_full)
        # A closed scheduled delivery after the case date, next to a line closed for receiving: complete, and kept.
        closed = Mini(contract())
        done = closed.order([(ITEM_A, 100, 1000, True)])
        closed.receive(done, [80], on=date(2026, 2, 1))
        closed.ledger.add_scheduled_delivery(
            done.lines[0], quantity=20, scheduled_on=case_date + timedelta(days=5), status="closed"
        )
        short = closed.run(bill, po=done.order.po_number)
        self.assert_outcome(short, "quantity_over_receipt", "pay_in_part", 80_000)
        self.assertEqual(short.lines[0].receiving, "complete")
        check_receiving_dates(closed.view(), closed.case(bill, po=done.order.po_number), short)

    def test_receipts_at_the_case_date_boundary(self) -> None:
        """A receipt dated on the case date counts; one dated the next day is refused (SPEC 3.4.3, 3.5).

        The last delivery that decides whether receiving is complete is also the
        last one posted on or before the case date, as gold and the independent
        checker both read it.
        """
        case_date = DAY + timedelta(days=3)
        bill = [(ITEM_A, 100, 1000)]
        for offset, received, code in ((0, 100, None), (1, 80, "quantity_over_receipt")):
            mini = Mini(contract())
            order = mini.order([(ITEM_A, 100, 1000, True)])
            mini.receive(order, [80], on=date(2026, 2, 1))
            note = mini.receive(order, [20], on=case_date + timedelta(days=offset))
            evaluation = mini.run(bill, po=order.order.po_number)
            with self.subTest(offset=offset):
                self.assertEqual(evaluation.lines[0].received, received)
                self.assert_outcome(evaluation, code, "pay_in_full" if code is None else "pay_in_part", received * 1000)
                facts = mini.case(bill, po=order.order.po_number)
                if offset == 0:
                    check_receiving_dates(mini.view(), facts, evaluation)
                else:
                    with self.assertRaisesRegex(
                        GoldError,
                        rf"line 1: the delivery {note} of its order line is dated 2026-03-06, after the case date "
                        "2026-03-05",
                    ):
                        check_receiving_dates(mini.view(), facts, evaluation)
        # A return dated on the case date counts and is kept, like a delivery.
        returned = Mini(contract())
        kept = returned.order([(ITEM_A, 100, 1000, True)])
        returned.receive(kept, [100], on=date(2026, 2, 1))
        returned.receive(kept, [-10], on=case_date)
        netted = returned.run(bill, po=kept.order.po_number)
        self.assert_outcome(netted, "quantity_over_receipt", "pay_in_part", 90_000)
        check_receiving_dates(returned.view(), returned.case(bill, po=kept.order.po_number), netted)
        # The last delivery: one posted on the case date and flagged in full completes receiving ...
        complete = Mini(contract())
        open_line = complete.order([(ITEM_A, 100, 1000, False)])
        complete.receive(open_line, [80], on=case_date, in_full=True)
        self.assertEqual(complete.run(bill, po=open_line.order.po_number).lines[0].receiving, "complete")
        # ... while one flagged in full after the case date does not: the last delivery posted by the case date is not
        # flagged, no scheduled delivery is open and the line is not closed, so receiving is neither open nor complete.
        later = Mini(contract())
        unclear = later.order([(ITEM_A, 100, 1000, False)])
        later.receive(unclear, [80], on=date(2026, 2, 1))
        later.receive(unclear, [20], on=case_date + timedelta(days=1), in_full=True)
        with self.assertRaisesRegex(GoldError, "neither open nor complete"):
            later.run([(ITEM_A, 90, 1000)], po=unclear.order.po_number)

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
        printed = any(line["delivery_note_numbers"] for line in invoice["lines"])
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
                returns = [r for r in receipts if r["receipt_kind"] == "return"]
                if built.task.variant == "C02-a":
                    self.assertEqual((len(receipts), len(returns)), (1, 0))
                if built.task.variant == "C02-b":
                    self.assertTrue(2 <= len(deliveries) <= 4)
                    self.assertEqual(returns, [])
                if built.task.variant == "C02-c":
                    # 1 to 3 deliveries, then one return of 5 to 50 percent of one of them (SPEC 6.2).
                    self.assertTrue(1 <= len(deliveries) <= 3)
                    self.assertEqual(len(returns), 1)
                    returned = -self.line_units(returns[0], po_line["po_line_id"])
                    earlier = [
                        self.line_units(receipt, po_line["po_line_id"])
                        for receipt in deliveries
                        if receipt["received_on"] <= returns[0]["received_on"]
                    ]
                    self.assertTrue(any(500 * units <= 10_000 * returned <= 5_000 * units for units in earlier))
                    # The return follows every delivery (SPEC 6.0, C02-c: deliveries, then one return), and
                    # decision D44: the deliveries before it cover the billed quantity, and it takes the received
                    # quantity below that, delivered >= billed > delivered - returned.
                    before = [r for r in deliveries if r["received_on"] < returns[0]["received_on"]]
                    self.assertEqual(before, deliveries, "the return follows every delivery")
                    covered = sum(self.line_units(receipt, po_line["po_line_id"]) for receipt in before)
                    self.assertGreaterEqual(covered, line["quantity"], "D44: the deliveries cover the billed units")
                    self.assertGreater(line["quantity"], covered - returned, "D44: the return goes below billed")
                    self.assertEqual(covered - returned, received)
                delivered = sum(self.line_units(receipt, po_line["po_line_id"]) for receipt in deliveries)
                self.assertLessEqual(delivered, po_line["quantity"], "no unit is delivered beyond the order")
                self.assertEqual(gold["exceptions"], ["quantity_over_receipt"])
                self.check_common(built, gold, payable)
                [clause] = gold["clauses"]
                self.assertEqual(self.section(clause)["heading"], "Receipts and receiving status")

    def receipts(self, po_line_id: str) -> list[dict[str, Any]]:
        ids = {row["receipt_id"] for row in self.table("erp.goods_receipt_lines", po_line_id=po_line_id)}
        found = [row for row in self.rows["erp.goods_receipts"] if row["receipt_id"] in ids]
        return sorted(found, key=lambda row: (row["received_on"], row["delivery_note_number"]))

    def line_units(self, receipt: dict[str, Any], po_line_id: str) -> int:
        """The units a receipt posts against one order line (negative for a return)."""
        rows = self.table("erp.goods_receipt_lines", receipt_id=receipt["receipt_id"], po_line_id=po_line_id)
        return sum(int(row["quantity_received"]) for row in rows)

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
            for note in row["delivery_note_numbers"]:
                billed.setdefault(note, invoices[row["invoice_id"]])
        printed_notes = 0
        for built in self.generated.tasks:
            draft = built.case.scenario.invoice
            for drafted in draft.lines:
                for note in drafted.delivery_note_numbers:
                    billed.setdefault(note, draft.invoice_number)
            printed = plain(built.case.invoice)["lines"]
            printed_notes += sum(len(line["delivery_note_numbers"]) for line in printed)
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
        """SPEC H3 (P49), read with the cue list of tests/world_cues.py, which is written apart from the generator."""
        for built in self.generated.tasks:
            case = built.case
            texts = [
                case.label,
                f"{case.label}.pdf",
                case.cover_note,
                case.params.clerk_instruction,
                *strings(case.invoice),
            ]
            for text in texts:
                with self.subTest(task=built.task.task_id, text=text):
                    self.assertEqual(world_cues.cue_hits(text), [])
        for table, rows in self.rows.items():
            if not table.startswith(("erp.", "vendor.")):
                continue
            for row in rows:
                for column, value in row.items():
                    if isinstance(value, str):
                        with self.subTest(table=table, column=column):
                            self.assertEqual(world_cues.cue_hits(value), [], value)

    def test_the_world_takes_the_plans_personas(self) -> None:
        """SPEC 10.1, Variant A, A2: every vendor of a development world is cooperative or stubborn, as planned."""
        personas = {row["vendor_code"]: row["persona"] for row in self.rows["vendor.personas"]}
        self.assertEqual(personas, dict(self.generated.plan.personas))
        self.assertTrue(set(personas.values()) <= SET_PERSONAS)
        for built in self.generated.tasks:
            gold = plain(gold_document(self.generated, built.case, built.task.class_id, built.task.variant, None))
            with self.subTest(task=built.task.task_id):
                self.assertEqual(gold["persona"], personas[built.task.vendor_code])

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


class DeliveryNoteProbe(ClassModule):
    """A test double of a class module: it drafts lines from deliveries it plants, then stops the build.

    One order of two goods items receives the first item in three deliveries,
    two of them on one day, and returns part of it; a second order states a
    service term and posts one service confirmation; a third order receives
    the first item on an order line of its own. The probe records what
    goods_line drafts, what compose_invoice prints with and without the plan's
    printing rule, what bill_deliveries records, and every refusal it meets
    (contract 11.6, coordinator decision D35).
    """

    class_id = "C04"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c04.VARIANT_NEEDS

    def __init__(self) -> None:
        self.seen: dict[str, Any] = {}

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        day = task.case.invoice_date
        first, second = ctx.profile.catalog[-2:]
        order = ctx.add_order([(first, 30, 100, False), (second, 5, 100, False)], day - timedelta(days=30))
        one, two = order.lines
        late = ctx.deliver(order, day - timedelta(days=5), {one.po_line_id: 10})
        early = [
            ctx.deliver(order, day - timedelta(days=9), {one.po_line_id: 10, two.po_line_id: 5}),
            ctx.deliver(order, day - timedelta(days=9), {one.po_line_id: 10}),
        ]
        back = ctx.return_goods(order, day - timedelta(days=3), {one.po_line_id: 2})
        # Passed in no order: the later delivery first, the two of one day by falling number.
        falling = sorted(early, key=lambda receipt: receipt.receipt.delivery_note_number, reverse=True)
        line = ctx.goods_line(first, 30, 100, deliveries=(late, *falling))
        other = ctx.goods_line(second, 5, 100, deliveries=(early[0],))
        service = ctx.profile.services[0]
        term = (day.replace(day=1) - timedelta(days=200), day + timedelta(days=200))
        months = ((day.replace(day=1) - timedelta(days=60)).replace(day=1), day.replace(day=1) - timedelta(days=32))
        served = ctx.add_order([(service, 12, 100, False)], term[0] - timedelta(days=5), service_period=term)
        confirmation = ctx.deliver(served, months[1], {served.lines[0].po_line_id: 1}, service_period=months)
        # Another order of the first item: its delivery counts the item, but on another order line.
        twin = ctx.add_order([(first, 4, 100, False)], day - timedelta(days=20))
        elsewhere = ctx.deliver(twin, day - timedelta(days=7), {twin.lines[0].po_line_id: 4})
        refusals: dict[str, str] = {}
        attempts: dict[str, Callable[[], object]] = {
            "return": lambda: ctx.goods_line(first, 30, 100, deliveries=(early[0], back)),
            "other item": lambda: ctx.goods_line(second, 5, 100, deliveries=(late,)),
            "two order lines": lambda: ctx.goods_line(first, 30, 100, deliveries=(late, elsewhere)),
            "twice": lambda: ctx.goods_line(first, 30, 100, deliveries=(late, late)),
            "service confirmation for goods": lambda: ctx.goods_line(first, 30, 100, deliveries=(confirmation,)),
            "another period": lambda: ctx.goods_line(
                service, 1, 100, deliveries=(confirmation,), service_period=(months[0], months[0])
            ),
        }
        for name, attempt in attempts.items():
            try:
                attempt()
            except ScenarioError as error:
                refusals[name] = str(error)
        service_line = ctx.goods_line(service, 1, 100, deliveries=(confirmation,), service_period=months)
        draft = InvoiceDraft(
            ctx.invoice_number(),
            day,
            ctx.due_date(day),
            order.order.po_number,
            ctx.remit_to(day),
            (line, other, service_line, ctx.charge_line("freight", "Freight", 1_500)),
        )
        printed: dict[bool, list[Any]] = {}
        for prints in (True, False):
            spec = plain(compose_invoice(draft, replace(task.case, prints_delivery_notes=prints), ctx.plan))
            printed[prints] = [spec_line["delivery_note_numbers"] for spec_line in spec["lines"]]
        bill_deliveries(ctx.world.vendor_side, ctx.vendor_code, draft)
        billed: dict[str, str | None] = {}
        for receipt in (late, *early, back, confirmation):
            record = ctx.world.vendor_side.shipment(receipt.receipt.delivery_note_number)
            billed[receipt.receipt.delivery_note_number] = None if record is None else record.shipment.invoice_number
        self.seen = {
            "late": late.receipt.delivery_note_number,
            "early": sorted(receipt.receipt.delivery_note_number for receipt in early),
            "first_early": early[0].receipt.delivery_note_number,
            "return": back.receipt.delivery_note_number,
            "confirmation": confirmation.receipt.delivery_note_number,
            "drafted": [drafted.delivery_note_numbers for drafted in draft.lines],
            "printed": printed,
            "billed": billed,
            "invoice_number": draft.invoice_number,
            "refusals": refusals,
        }
        raise ProbeStopError


# The refusals DeliveryNoteProbe meets, by attempt, and the message each must carry.
DELIVERY_NOTE_REFUSALS = {
    "return": r"is a return, not a delivery an invoice line bills",
    "other item": r"does not count item",
    "two order lines": r"count no one order line of item",
    "twice": r"names a delivery twice",
    "service confirmation for goods": r"does not count item",
    "another period": r"confirms the service period .*, the line bills",
}


class DeliveryNoteTests(unittest.TestCase):
    """goods_line, compose_invoice and bill_deliveries on the deliveries a line bills (contract 11.6, D35)."""

    def test_a_line_lists_its_deliveries_in_received_date_order_and_refuses_what_it_does_not_bill(self) -> None:
        probe, original = DeliveryNoteProbe(), CLASSES["C04"]
        CLASSES["C04"] = probe
        try:
            with self.assertRaises(ProbeStopError):
                build_world("dev", SEED, classes=("C04",))
        finally:
            CLASSES["C04"] = original
        seen = probe.seen
        # Received-date order, a tie broken by the number, whatever order the module passes them in.
        listed = (*seen["early"], seen["late"])
        self.assertEqual(
            seen["drafted"], [listed, (seen["first_early"],), (seen["confirmation"],), ()], "drafted numbers"
        )
        self.assertEqual(seen["printed"][True], [list(listed), [seen["first_early"]], [seen["confirmation"]], []])
        self.assertEqual(seen["printed"][False], [[], [], [], []])
        billed = seen["billed"]
        for note in (*listed, seen["confirmation"]):
            self.assertEqual(billed[note], seen["invoice_number"], note)
        self.assertIsNone(billed[seen["return"]], "a return is no shipment and is never billed")
        refusals = seen["refusals"]
        self.assertEqual(sorted(refusals), sorted(DELIVERY_NOTE_REFUSALS))
        for name, message in DELIVERY_NOTE_REFUSALS.items():
            self.assertRegex(refusals[name], message, name)

    def test_gold_reads_every_printed_number_of_a_line_and_refuses_the_replaced_single_field(self) -> None:
        """case_from_invoice takes each line's whole list, in order; a spec of the old form is refused (11.6)."""
        generated = build_world("dev", SEED, classes=("C02", "C08"))
        view = WorldView(generated.rows, generated.corpus, CONSTANTS)
        listed = [
            built.case
            for built in generated.tasks
            if any(len(line["delivery_note_numbers"]) > 1 for line in plain(built.case.invoice)["lines"])
        ]
        self.assertTrue(listed, "a printed line that lists several delivery notes")
        for case in listed:
            spec = plain(case.invoice)
            dates = case.scenario.dates
            facts = case_from_invoice(spec, view, case_date=dates.case_date, received_date=dates.received_date)
            self.assertEqual(facts, case.facts)
            printed = [tuple(line["delivery_note_numbers"]) for line in spec["lines"] if line["kind"] == "goods"]
            self.assertEqual([line.delivery_note_numbers for line in facts.goods], printed)
            old = copy.deepcopy(spec)
            line = next(line for line in old["lines"] if len(line["delivery_note_numbers"]) > 1)
            line["delivery_note_number"] = line.pop("delivery_note_numbers")[0]
            with self.assertRaisesRegex(GoldError, "delivery_note_numbers is a list"):
                case_from_invoice(old, view, case_date=dates.case_date, received_date=dates.received_date)


class BilledDeliveriesTests(unittest.TestCase):
    """Complete worlds: every invoice line lists every delivery it bills, as SPEC 5.1 prints them (D35, contract 11.6).

    Written from the world's rows, independently of the generator: a goods line
    of a task or session invoice names at least one delivery, every one a
    delivery (no return) that counts one order line of the line's item, dated
    on or before the invoice date, a service line's confirmations of exactly
    its period; the numbers are in received-date order, each once; they are
    every such delivery of that order line that no posted invoice bills,
    except that a duplicate (C06) bills again what its original billed; the
    invoice prints them all when the plan prints delivery notes and none
    otherwise, and a charge line none; each named delivery's shipment records
    the invoice that billed it first. C02 and C08 lines list several.
    """

    SEEDS = (SEED, 405000, 405001)

    def test_every_line_lists_every_delivery_it_bills_in_received_date_order(self) -> None:
        listed_several: collections.Counter[str] = collections.Counter()
        for seed in self.SEEDS:
            generated = build_world("dev", seed)
            with self.subTest(seed=seed):
                self.check_world(generated, listed_several)
        self.assertGreater(listed_several["C02"], 0)
        self.assertGreater(listed_several["C08"], 0)
        self.assertEqual(set(listed_several), {"C02", "C08"}, "only C02 and C08 lines bill several deliveries")

    def check_world(self, generated: GeneratedWorld, listed_several: collections.Counter[str]) -> None:
        by_table: dict[str, list[Any]] = collections.defaultdict(list)
        for row in generated.rows:
            by_table[row.table].append(row)
        receipts = {row.delivery_note_number: row for row in by_table["erp.goods_receipts"]}
        receipt_ids = {row.receipt_id: row for row in by_table["erp.goods_receipts"]}
        counted: dict[str, set[str]] = collections.defaultdict(set)
        per_line: dict[str, list[Any]] = collections.defaultdict(list)
        for row in by_table["erp.goods_receipt_lines"]:
            counted[receipt_ids[row.receipt_id].delivery_note_number].add(row.po_line_id)
            per_line[row.po_line_id].append(receipt_ids[row.receipt_id])
        order_lines = {row.po_line_id: row for row in by_table["erp.purchase_order_lines"]}
        item_ids = {row.item_number: row.item_id for row in by_table["erp.items"]}
        invoices = {row.invoice_id: row.vendor_invoice_number for row in by_table["erp.invoices"]}
        posted: dict[str, set[str]] = collections.defaultdict(set)
        posted_by: dict[str, str] = {}
        for row in by_table["erp.invoice_lines"]:
            if row.po_line_id is not None:
                posted[row.po_line_id] |= set(row.delivery_note_numbers)
            for note in row.delivery_note_numbers:
                posted_by.setdefault(note, invoices[row.invoice_id])
        shipments = {row.delivery_note_number: row for row in by_table["vendor.shipments"]}
        cases = [(built.task.class_id, built.case) for built in generated.tasks]
        cases += [(built.sequence.kind, case) for built in generated.sequences for case in built.sessions]
        self.assertEqual(len(cases), 180)
        for label, case in cases:
            draft, prints = case.scenario.invoice, case.params.prints_delivery_notes
            printed = plain(case.invoice)["lines"]
            for drafted, spec_line in zip(draft.lines, printed, strict=True):
                notes = drafted.delivery_note_numbers
                where = f"{case.label} ({label}) line {spec_line['line_no']}"
                self.assertEqual(spec_line["delivery_note_numbers"], list(notes) if prints else [], where)
                if drafted.kind != "goods":
                    self.assertEqual(notes, (), where)
                    continue
                assert drafted.item is not None
                self.assertTrue(notes, f"{where}: a goods line names the deliveries it bills")
                self.assertEqual(len(set(notes)), len(notes), where)
                listed = [receipts[note] for note in notes]
                self.assertEqual(
                    list(notes),
                    [
                        row.delivery_note_number
                        for row in sorted(listed, key=lambda r: (r.received_on, r.delivery_note_number))
                    ],
                    f"{where}: received-date order, ties by number",
                )
                item_lines = {
                    po_line_id
                    for note in notes
                    for po_line_id in counted[note]
                    if order_lines[po_line_id].item_id == item_ids[drafted.item.item_number]
                }
                self.assertEqual(len(item_lines), 1, f"{where}: the deliveries count one order line of the item")
                [po_line_id] = item_lines
                for receipt in listed:
                    self.assertEqual(receipt.receipt_kind, "delivery", f"{where}: a return is never listed")
                    self.assertIn(po_line_id, counted[receipt.delivery_note_number], where)
                    self.assertLessEqual(receipt.received_on, draft.invoice_date, where)
                    self.assertEqual(receipt.service_period, drafted.service_period, where)
                expected = {
                    receipt.delivery_note_number
                    for receipt in per_line[po_line_id]
                    if receipt.receipt_kind == "delivery"
                    and receipt.received_on <= draft.invoice_date
                    and receipt.service_period == drafted.service_period
                }
                if label != "C06":
                    expected -= posted[po_line_id]
                self.assertEqual(set(notes), expected, f"{where}: every delivery the line bills")
                for note in notes:
                    self.assertEqual(shipments[note].invoice_number, posted_by.get(note, draft.invoice_number), where)
                if len(notes) > 1:
                    listed_several[label] += 1


class RecurringServiceProbe(ClassModule):
    """A test double of a class module, plugged in as C01: every task bills a recurring service.

    It plants what near miss N5 of SPEC 6.1 describes, with the helpers a class
    module has: an open order of the vendor's service item for twelve months
    of service (a service line is an invoice or PO line for a service item with
    a stated service period, SPEC 3.4.3), the service confirmation and the paid
    invoice of one month, and the confirmation of the next month, which the
    invoice bills at the same amount. The gold engine must find no definition
    satisfied, and the vendor's shipments must name the invoices that billed
    them. Before it orders, it records how add_order refuses an order whose
    service period does not match its items. Each invoice bills its one
    service line, so the probe asks the planner for one line
    (VariantNeeds.lines), which keeps the line-count bucket of SPEC 5.1.
    """

    class_id = "C01"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c01.VARIANT_NEEDS

    def __init__(self) -> None:
        self.planted: dict[str, dict[str, Any]] = {}

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return replace(c01.CLASS.needs(variant, near_miss), lines=(1, 1))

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
        term = (previous[0], previous[0].replace(year=previous[0].year + 1) - timedelta(days=1))
        ordered_on = previous[0] - timedelta(days=20)
        # A service order without its period, and a goods order with one, are refused before anything is planted.
        mismatched: list[tuple[list[tuple[CatalogItem, int, int, bool]], tuple[date, date] | None]] = [
            ([(service, 12, price, False)], None),
            ([(ctx.profile.catalog[0], 1, 1, False)], term),
        ]
        refusals: list[str] = []
        for lines, period in mismatched:
            try:
                ctx.add_order(lines, ordered_on, service_period=period)
            except ScenarioError as error:
                refusals.append(str(error))
        order = ctx.add_order([(service, 12 * quantity, price, False)], ordered_on, service_period=term)
        line_id = order.lines[0].po_line_id
        first = ctx.deliver(order, current[0], {line_id: quantity}, service_period=previous)
        history = ctx.post_invoice(order, first, current[0])
        second = ctx.deliver(order, day.replace(day=1), {line_id: quantity}, service_period=current)
        note = second.receipt.delivery_note_number
        line = ctx.goods_line(service, quantity, price, deliveries=(second,), service_period=current)
        invoice = InvoiceDraft(
            ctx.invoice_number(), day, ctx.due_date(day), order.order.po_number, ctx.remit_to(dates.case_date), (line,)
        )
        self.planted[task.task_id] = {
            "quantity": quantity,
            "current": current,
            "previous": previous,
            "term": term,
            "po_line_id": line_id,
            "refusals": refusals,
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
    vendor, so that no background order matches. So that the vendor has 2 to 6
    open orders (SPEC 6.9), C09-a and C09-b add one open order and C09-d two
    open orders, each of one item that the invoice does not bill, which match
    no invoice of the task. With name_delivery False the C09-c lines name no
    delivery, and no shipment records the invoice.
    """

    # Open orders of items the invoice does not bill, per variant (C09-c has its two matching open orders).
    UNMATCHED_OPEN_ORDERS: ClassVar[Mapping[str, int]] = {"C09-a": 1, "C09-b": 1, "C09-c": 0, "C09-d": 2}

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
        spare = [item for item in candidates if item not in items][: self.UNMATCHED_OPEN_ORDERS[task.variant]]
        if len(spare) < self.UNMATCHED_OPEN_ORDERS[task.variant]:
            raise ScenarioError(f"{task.task_id}: too few items the invoice does not bill")
        for index, item in enumerate(spare, start=1):
            ctx.add_order([(item, 10, prices[item.item_number], False)], ordered_on + timedelta(days=index))
        billed = sum(planted["variant"] == "C09-c" for planted in self.planted.values()) % len(orders)
        reference = None
        if task.variant == "C09-b":
            reference = ctx.add_order(ordered, ordered_on - timedelta(days=30), "closed").order.po_number
        named = () if task.variant == "C09-c" and not self.name_delivery else (receipts[billed],)
        lines = tuple(
            ctx.goods_line(item, quantity, prices[item.item_number], deliveries=named) for item, quantity in pairs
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


class LoneOrderProbe(PurchaseOrderReferenceProbe):
    """The C09 test double without its unmatched open orders: C09-a and C09-b leave 1 open order, C09-d none."""

    UNMATCHED_OPEN_ORDERS: ClassVar[Mapping[str, int]] = {"C09-a": 0, "C09-b": 0, "C09-c": 0, "C09-d": 0}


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
        vendors = {row.vendor_id: row.vendor_code for row in generated.rows if isinstance(row, Vendor)}
        opened = collections.Counter(
            vendors[row.vendor_id] for row in generated.rows if isinstance(row, PurchaseOrder) and row.status == "open"
        )
        self.assertTrue(all(2 <= opened[built.task.vendor_code] <= 6 for built in generated.tasks), opened)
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
                self.assertEqual({len(line["delivery_note_numbers"]) for line in invoice["lines"]}, {0})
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

    def test_a_c09_vendor_with_fewer_than_two_open_orders_stops_the_build(self) -> None:
        """SPEC 6.9: 2 to 6 open POs of the vendor; the build checks it on the finished world (invariants.py)."""
        probe, original = LoneOrderProbe(), CLASSES["C09"]
        CLASSES["C09"] = probe
        try:
            with self.assertRaisesRegex(
                GenerationError,
                r"attempt 0: [a-z]+-[0-9]{3} \(C09-[abd]\): vendor V[0-9]{3} has [01] open purchase orders; SPEC 6\.9 "
                r"asks for 2 to 6;",
            ):
                build_world("dev", SEED, classes=("C09",))
        finally:
            CLASSES["C09"] = original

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
                [ordered] = [row for row in rows["erp.purchase_order_lines"] if row.po_line_id == planted["po_line_id"]]
                self.assertEqual(ordered.service_period, planted["term"])
                self.assertTrue(planted["term"][0] <= previous[0] and current[1] <= planted["term"][1])
                self.assertEqual(
                    planted["refusals"], ["an order states a service period exactly when it orders a service item"] * 2
                )
                self.assertEqual(receipts[planted["first_note"]].service_period, previous)
                self.assertEqual(receipts[planted["second_note"]].service_period, current)
                history_lines = [row for row in rows["erp.invoice_lines"] if row.invoice_id == planted["history_id"]]
                self.assertEqual([row.service_period for row in history_lines], [previous])
                self.assertEqual(shipments[planted["first_note"]].invoice_number, planted["history_number"])
                self.assertEqual(shipments[planted["second_note"]].invoice_number, gold["invoice"]["invoice_number"])
                # The service line bills the confirmation of its own period only, printed when the plan prints notes.
                self.assertEqual(case.scenario.invoice.lines[0].delivery_note_numbers, (planted["second_note"],))
                printed = [planted["second_note"]] if case.params.prints_delivery_notes else []
                self.assertEqual(line["delivery_note_numbers"], printed)
                self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["unit_price"])
        if not MISSING_PACKAGES:
            from evals.render.extract import extract_invoice
            from evals.render.render import render_invoice

            for built in generated.tasks:
                with self.subTest(task=built.task.task_id, check="rendered"):
                    self.assertEqual(extract_invoice(render_invoice(built.case.invoice)), built.case.invoice)
        elif os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            self.fail(f"needs {', '.join(MISSING_PACKAGES)} (A4_REQUIRE_WORLD_PACKAGES=1)")


class ReceivingProbe(ClassModule):
    """A test double of a class module, plugged in as C08: a partial receipt, with one late record on request.

    Each task bills the whole ordered quantity of one item; half of it is
    received before the invoice date, and the rest is an open scheduled
    delivery dated after the case date, how SPEC 3.4.3 states that receiving
    is open (C08-a of SPEC 6.8). late adds one record of that order line dated
    after the case date: a "delivery", a "return" or a "closed" scheduled
    delivery. The build must keep the plain task and the closed scheduled
    delivery, which states nothing that SPEC reads, and refuse a late delivery
    or return (check_receiving_dates), since SPEC's receipt rule states no date
    bound. Each task bills one line, so the probe asks the planner for one line
    (VariantNeeds.lines), which keeps the line-count bucket of SPEC 5.1.
    """

    class_id = "C08"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = {
        variant: replace(needs, lines=(1, 1)) for variant, needs in c08.VARIANT_NEEDS.items()
    }

    def __init__(self, late: str | None = None) -> None:
        self.late = late
        self.planted: dict[str, dict[str, Any]] = {}

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        dates = ctx.dates()
        day = dates.invoice_date
        candidates = ctx.plain_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        [item] = ctx.choose_items(candidates, 1, prices, name="probe/items")
        price = prices[item.item_number]
        [quantity] = ctx.quantities([price], minimum=[4], name="probe/quantities")
        order = ctx.add_order([(item, quantity, price, False)], day - timedelta(days=40))
        po_line = order.lines[0]
        received = quantity // 2
        receipt = ctx.deliver(order, day - timedelta(days=5), {po_line.po_line_id: received})
        after = dates.case_date + timedelta(days=1)
        ctx.schedule_delivery(po_line, quantity - received, after + timedelta(days=9))
        if self.late == "delivery":
            ctx.deliver(order, after, {po_line.po_line_id: 1})
        elif self.late == "return":
            ctx.return_goods(order, after, {po_line.po_line_id: 1})
        elif self.late == "closed":
            ctx.schedule_delivery(po_line, 1, after, status="closed")
        lines = (ctx.goods_line(item, quantity, price, deliveries=(receipt,)),)
        invoice = InvoiceDraft(
            ctx.invoice_number(), day, ctx.due_date(day), order.order.po_number, ctx.remit_to(dates.case_date), lines
        )
        self.planted[task.task_id] = {"quantity": quantity, "received": received}
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number)


class CaseDateTests(unittest.TestCase):
    """The case date and the receiving records end to end (SPEC 3.4.3 and 3.5), through a test double of C08."""

    def build(self, probe: ReceivingProbe) -> GeneratedWorld:
        original = CLASSES["C08"]
        CLASSES["C08"] = probe
        try:
            return build_world("dev", SEED, classes=("C08",))
        finally:
            CLASSES["C08"] = original

    def test_an_open_scheduled_delivery_after_the_case_date_keeps_receiving_open(self) -> None:
        probe = ReceivingProbe()
        generated = self.build(probe)
        self.assertEqual(len(generated.tasks), 10)
        for built in generated.tasks:
            evaluation, planted = built.case.evaluation, probe.planted[built.task.task_id]
            with self.subTest(task=built.task.task_id):
                self.assertEqual((evaluation.exceptions, evaluation.decision), (("partial_receipt",), "hold"))
                self.assertEqual(
                    (evaluation.lines[0].received, evaluation.lines[0].receiving), (planted["received"], "open")
                )

    def test_a_receipt_dated_after_the_case_date_stops_the_build(self) -> None:
        for late, record in (("delivery", "the delivery DN-[0-9]+"), ("return", "the return DN-[0-9]+")):
            with (
                self.subTest(late=late),
                self.assertRaisesRegex(
                    GenerationError,
                    rf"\(C08-[abc]\): line 1: {record} of its order line is dated [0-9-]+, after the case date [0-9-]+",
                ),
            ):
                self.build(ReceivingProbe(late))

    def test_a_closed_scheduled_delivery_after_the_case_date_is_kept(self) -> None:
        probe = ReceivingProbe("closed")
        generated = self.build(probe)
        self.assertEqual((generated.attempt, len(generated.tasks)), (0, 10))
        view = WorldView(generated.rows, generated.corpus, CONSTANTS)
        for built in generated.tasks:
            evaluation = built.case.evaluation
            scheduled = view.scheduled(evaluation.lines[0].po_line.po_line_id)
            case_date = built.case.scenario.dates.case_date
            with self.subTest(task=built.task.task_id):
                self.assertEqual(
                    sorted((row.status, row.scheduled_on > case_date) for row in scheduled),
                    [("closed", True), ("open", True)],
                )
                self.assertEqual((evaluation.exceptions, evaluation.lines[0].receiving), (("partial_receipt",), "open"))


# Date moves by the fewest days (coordinator decision D51, amending D25 and D32) -----------------------------------


class DatesContext(TaskContext):
    """A test double of TaskContext for its dates rule alone: a planned case, fixed payment terms, the calendar."""

    def __init__(self, case: CaseParameters, terms: PaymentTerms) -> None:
        self.case = case
        self.label = case.task_id
        self.calendar = CALENDAR
        self.constants = CONSTANTS
        self.terms = terms

    def payment_terms(self, day: date) -> PaymentTerms:
        return self.terms


def dates_case(invoice_date: date, case_offset: int, received_offset: int) -> CaseParameters:
    """A planned case with the given invoice date and offsets; its other parameters do not reach the dates rule."""
    return CaseParameters(
        task_id="dev-001",
        vendor_code="V001",
        band="below",
        total_range=(200_000, 950_000),
        line_count=1,
        invoice_date=invoice_date,
        case_offset=case_offset,
        received_offset=received_offset,
        prints_contract_reference=False,
        prints_delivery_notes=False,
        cover_note_kind="empty",
        clerk_instruction="",
        layout=vocab.LAYOUT_IDS[0],
    )


def window_closed(terms: PaymentTerms, invoice_date: date, received_date: date, case_date: date) -> bool:
    """SPEC 3.4.3: no early-payment window is open on the scheduled payment-run date (computed here)."""
    discount = terms.discount
    if discount is None:
        return True
    basis = invoice_date if discount.basis == "invoice_date" else received_date
    run = case_date + timedelta(days=(CONSTANTS.payment_run_weekday - case_date.isoweekday()) % 7)
    return not basis <= run <= basis + timedelta(days=discount.window_days)


def closing_lags(terms: PaymentTerms, invoice_date: date, case_offset: int) -> list[int]:
    """The received offsets, 0 to case_offset days after the invoice date, that close the window (SPEC 3.5)."""
    case_date = invoice_date + timedelta(days=case_offset)
    return [
        lag
        for lag in range(case_offset + 1)
        if window_closed(terms, invoice_date, invoice_date + timedelta(days=lag), case_date)
    ]


def choice_closes(terms: PaymentTerms, choice: DateParameters) -> bool:
    """window_closed for the world dates of a choice of the three date parameters."""
    invoice_date = choice.invoice_date
    received_date = invoice_date + timedelta(days=choice.received_offset)
    return window_closed(terms, invoice_date, received_date, invoice_date + timedelta(days=choice.case_offset))


def d51_key(planned: DateParameters, choice: DateParameters) -> tuple[int, int, int, int, date, int, int]:
    """Coordinator decision D51's order, computed here: the size of the move, then its tie order.

    The size is |invoice-date change| + |case-offset change| + |received-offset
    change| in days; ties go to the smaller invoice-date change, then the
    smaller case-offset change, then the smaller received-offset change, then
    the earlier invoice date, the smaller case offset, the smaller received
    offset.
    """
    invoice = abs((choice.invoice_date - planned.invoice_date).days)
    case = abs(choice.case_offset - planned.case_offset)
    received = abs(choice.received_offset - planned.received_offset)
    total = invoice + case + received
    return (total, invoice, case, received, choice.invoice_date, choice.case_offset, choice.received_offset)


def every_choice(
    planned: DateParameters,
    invoice_dates: tuple[date, date] | None = None,
    case_offsets: tuple[int, int] = (1, 20),
    received_offsets: tuple[int, int] = (0, 20),
) -> list[DateParameters]:
    """Every choice within the ranges and SPEC's, unordered (computed here).

    The invoice dates default to DATE_SHIFTS days either side of the planned
    one (D25) and stay inside the task window (SPEC 5.1); the case offset is
    1 to 20 days (SPEC 5.1) and the received offset from 0 to the case offset
    (SPEC 3.5).
    """
    shift = timedelta(days=DATE_SHIFTS)
    first, last = invoice_dates or (planned.invoice_date - shift, planned.invoice_date + shift)
    first, last = max(first, CALENDAR.tasks_start), min(last, CALENDAR.tasks_end)
    return [
        DateParameters(first + timedelta(days=day), case, received)
        for day in range((last - first).days + 1)
        for case in range(max(case_offsets[0], 1), min(case_offsets[1], 20) + 1)
        for received in range(max(received_offsets[0], 0), min(received_offsets[1], case) + 1)
    ]


def assert_same_order(test: unittest.TestCase, found: list[DateParameters], expected: list[DateParameters]) -> None:
    """Two candidate lists are equal; a failure names the first position that differs (no slow list diff)."""
    pairs = itertools.zip_longest(found, expected)
    first = next((index for index, (one, other) in enumerate(pairs) if one != other), None)
    if first is not None:
        test.fail(
            f"{len(found)} candidates against {len(expected)}; first difference at {first}: "
            f"{found[first : first + 2]} against {expected[first : first + 2]}"
        )


def least_move(planned: DateParameters, choices: Iterable[DateParameters]) -> DateParameters | None:
    """The choice of least D51 order, None when there is none."""
    return min(choices, key=lambda choice: d51_key(planned, choice), default=None)


class DateMoveTests(unittest.TestCase):
    """Date moves by the fewest days (coordinator decision D51, amending D25 and D32).

    A recorded move changes up to three planned parameters: the invoice date,
    the case offset and the received offset. Of the choices that meet a
    mover's rule and keep every range, it takes one of least size (the sum of
    the days by which the three change), ties by D51's order (d51_key).
    scenario.date_candidates enumerates the choices in that order,
    fewest_days takes the first that meets a rule, and TaskContext.dates is
    the framework's mover (every class but C07, whose module keeps its own
    rule, SPEC 6.7). The order and the ranges are computed here independently
    (d51_key, every_choice).
    """

    def test_the_candidates_come_in_d51_order_within_every_range(self) -> None:
        plans = (
            DateParameters(date(2026, 6, 10), 9, 4),
            DateParameters(date(2026, 3, 10), 20, 19),
            DateParameters(CALENDAR.tasks_start + timedelta(days=2), 1, 0),
            DateParameters(CALENDAR.tasks_end - timedelta(days=1), 14, 14),
        )
        ranges: list[dict[str, Any]] = [
            {},
            {"case_offsets": (9, 9)},
            {"received_offsets": (4, 4)},
            {"case_offsets": (3, 12), "received_offsets": (1, 6)},
            # Invoice dates that leave out the planned one, as session 2 must follow session 1's case date (SPEC 7.2).
            {"invoice_dates": (date(2026, 6, 14), date(2026, 6, 30))},
        ]
        for planned in plans:
            for bounds in ranges:
                with self.subTest(planned=planned, bounds=bounds):
                    found = list(date_candidates(planned, CALENDAR, **bounds))
                    expected = sorted(every_choice(planned, **bounds), key=lambda choice: d51_key(planned, choice))
                    assert_same_order(self, found, expected)
                    self.assertGreater(len(found), 0)
            with self.subTest(planned=planned, bounds="whole"):
                self.assertEqual(next(date_candidates(planned, CALENDAR)), planned)
        middle = plans[0]
        self.assertEqual(list(date_candidates(middle, CALENDAR, case_offsets=(1, 3), received_offsets=(5, 5))), [])
        self.assertEqual(list(date_candidates(middle, CALENDAR, case_offsets=(21, 30))), [])

    def test_fewest_days_takes_the_first_choice_that_meets_the_rule(self) -> None:
        planned = DateParameters(date(2026, 6, 10), 9, 4)
        rules: dict[str, Callable[[DateParameters], bool]] = {
            "any": lambda choice: True,
            "a Monday case date": lambda choice: (
                (choice.invoice_date + timedelta(days=choice.case_offset)).weekday() == 0
            ),
            "received on the case date 3 to 5 days after the invoice": lambda choice: (
                choice.received_offset == choice.case_offset and 3 <= choice.case_offset <= 5
            ),
            "an invoice date in May": lambda choice: choice.invoice_date.month == 5,
        }
        for name, rule in rules.items():
            with self.subTest(rule=name):
                expected = least_move(planned, (choice for choice in every_choice(planned) if rule(choice)))
                self.assertIsNotNone(expected)
                self.assertEqual(fewest_days(planned, rule, CALENDAR), expected)
        self.assertIsNone(fewest_days(planned, lambda choice: choice.received_offset > choice.case_offset, CALENDAR))
        # A rule that fixes a parameter passes a range of one value.
        monday = rules["a Monday case date"]
        fixed = fewest_days(planned, monday, CALENDAR, case_offsets=(9, 9), received_offsets=(4, 4))
        self.assertEqual(
            fixed, least_move(planned, (c for c in every_choice(planned, None, (9, 9), (4, 4)) if monday(c)))
        )
        assert fixed is not None
        self.assertEqual((fixed.case_offset, fixed.received_offset), (9, 4))
        self.assertEqual(fixed.move_size(planned), abs((fixed.invoice_date - planned.invoice_date).days))
        self.assertEqual(DateParameters(date(2026, 6, 8), 12, 3).move_size(planned), 2 + 3 + 1)

    def test_a_one_day_invoice_move_is_taken_before_a_six_day_case_move(self) -> None:
        """The shape of wave D's dev-s18-1 (seed 544001): a 9-day window counted from the invoice date.

        Planned invoice 2026-09-01, case 4 days later: the run of Thursday
        2026-09-10 lies on the window's ninth day, so the window is open. Every
        case date from 2026-09-04 to 09-10 keeps that run, so the old order
        (invoice date first, then the case offset) moved the case date 6 days,
        to 2026-09-11 (run 09-17). Invoice 2026-08-31 with the planned offsets
        (case 09-04, run 09-10, window ending 09-09) closes it: a move of 1 day.
        """
        terms = PaymentTerms(45, DiscountTerms(150, 9, "invoice_date", "invoice_total"))
        planned = dates_case(date(2026, 9, 1), 4, 2)
        origin = DateParameters.of(planned)
        self.assertFalse(choice_closes(terms, origin), "premise: the planned window is open")
        nearest_case = [offset for offset in range(1, 21) if choice_closes(terms, replace(origin, case_offset=offset))]
        self.assertEqual(min(nearest_case, key=lambda offset: (abs(offset - 4), offset)), 10, "premise: 6 days")
        dates = DatesContext(planned, terms).dates()
        self.assertEqual(dates, TaskDates(date(2026, 8, 31), date(2026, 9, 2), date(2026, 9, 4)))

    def test_a_late_received_date_moves_by_the_fewest_days_that_close_the_window(self) -> None:
        """A 20-day window counted from the received date, received 19 days and the case 20 days after the invoice.

        The run of 2026-04-02 lies in the window of every received date 3 to
        20 days after the invoice of 2026-03-10, so no move of the invoice or
        case date by itself closes it (each keeps the received date within 7
        days of the run); received 2 days after the invoice, the window ends
        on 2026-04-01, the day before the run: a move of 17 days, not 19. An
        invoice date 1 to 3 days earlier with the same received date and case
        offset moves 17 days too, and loses the tie on the invoice-date change.
        """
        terms = PaymentTerms(60, DiscountTerms(200, 20, "received_date", "invoice_total"))
        planned = dates_case(date(2026, 3, 10), 20, 19)
        self.assertTrue(choice_closes(terms, DateParameters(date(2026, 3, 9), 20, 3)))
        dates = DatesContext(planned, terms).dates()
        self.assertEqual(dates, TaskDates(date(2026, 3, 10), date(2026, 3, 12), date(2026, 3, 30)))
        self.assertTrue(window_closed(terms, dates.invoice_date, dates.received_date, dates.case_date))
        self.assertFalse(window_closed(terms, dates.invoice_date, date(2026, 3, 13), dates.case_date))

    def test_planned_dates_that_close_the_window_stay(self) -> None:
        for terms in (PaymentTerms(30), PaymentTerms(45, DiscountTerms(100, 5, "received_date", "invoice_total"))):
            with self.subTest(terms=terms):
                dates = DatesContext(dates_case(date(2026, 3, 10), 9, 3), terms).dates()
                self.assertEqual(dates, TaskDates(date(2026, 3, 10), date(2026, 3, 13), date(2026, 3, 19)))

    def test_every_outcome_is_the_least_move_that_meets_the_rule(self) -> None:
        """Over planned dates, windows of both bases and the accept and earliest-case-date rules: D51 on every outcome.

        For each plan the dates are the choice of least D51 order among those
        that close the window and meet the rule (computed here over every
        choice in the ranges); a plan with none is refused. The grid moves each
        of the three parameters, and takes a received-offset move before an
        invoice-date move of the same size (D51's tie order).
        """
        moved: collections.Counter[str] = collections.Counter()
        rules: dict[str, tuple[Callable[[date], bool] | None, int | None]] = {
            "window only": (None, None),
            "a Wednesday invoice date": (lambda day: day.isoweekday() == 3, None),
            "a case date 12 days after the planned invoice date or later": (None, 12),
        }
        for days, basis in itertools.product((7, 12, 18, 30), ("invoice_date", "received_date")):
            terms = PaymentTerms(60, DiscountTerms(200, days, basis, "invoice_total"))
            for first in (date(2026, 6, 1) + timedelta(days=number) for number in range(0, 7, 3)):
                for case_offset, received_offset in ((1, 0), (6, 3), (12, 0), (12, 12), (20, 10), (20, 20)):
                    planned = dates_case(first, case_offset, received_offset)
                    origin = DateParameters.of(planned)
                    closing = [choice for choice in every_choice(origin) if choice_closes(terms, choice)]
                    for name, (accept, earliest_days) in rules.items():
                        earliest = None if earliest_days is None else first + timedelta(days=earliest_days)
                        meeting = [
                            choice
                            for choice in closing
                            if (accept is None or accept(choice.invoice_date))
                            and (
                                earliest is None or choice.invoice_date + timedelta(days=choice.case_offset) >= earliest
                            )
                        ]
                        expected = least_move(origin, meeting)
                        context = DatesContext(planned, terms)
                        with self.subTest(terms=terms, planned=origin, rule=name):
                            if expected is None:
                                moved["refused"] += 1
                                with self.assertRaises(ScenarioError):
                                    context.dates(accept=accept, earliest_case_date=earliest)
                                continue
                            dates = context.dates(accept=accept, earliest_case_date=earliest)
                            self.assertEqual(dates, expected.task_dates())
                            moved["invoice"] += expected.invoice_date != origin.invoice_date
                            moved["case"] += expected.case_offset != origin.case_offset
                            moved["received"] += expected.received_offset != origin.received_offset
                            size = expected.move_size(origin)
                            if (
                                expected.invoice_date == origin.invoice_date
                                and expected.received_offset != origin.received_offset
                            ):
                                ties = [
                                    choice
                                    for choice in meeting
                                    if choice.move_size(origin) == size and choice.invoice_date != origin.invoice_date
                                ]
                                moved["received before an invoice move of the same size"] += bool(ties)
        self.assertGreater(moved["refused"], 0)
        for kind in ("invoice", "case", "received", "received before an invoice move of the same size"):
            self.assertGreater(moved[kind], 0, f"the grid exercises a move of the {kind}: {moved}")


# Stage I hooks (build._stage_i; stage-e-api.md, b7-api) ------------------------------------------------------------


type StageIHook = Callable[[WorldBuild, Plan, tuple[PlannedTask, ...], tuple[PlannedSequence, ...], Stream], None]


class StageIHookTests(unittest.TestCase):
    """Stage I's hooks: where the build calls them, with what, and what of theirs reaches the corpus.

    spread.spread_constructs and then distractors.add_distractors run once per
    build attempt, after every task's and sequence's contract phase and
    before foundations.price_draft_decoys and build_corpus, each with the
    whole plan, the tasks and sequences the attempt plants and its own stream
    from the attempt seed. A plain draft that a hook adds is priced by
    price_draft_decoys (coordinator ruling D37) and built into the corpus as
    an unregistered document; a hook that refuses stops its attempt, naming
    the hook. The late hook, distractors.add_late_distractors, runs once per
    attempt after every records phase and the background credit memos, and
    the corpus it adds documents to is built again with every earlier
    document unchanged.

    The test doubles here wrap or stand in for one hook and run the other
    real hooks, because the finished world's checks need their output (SPEC
    H4, distractors.check_distractors: a world without stage I's
    near-duplicates is refused).
    """

    def test_the_build_calls_each_hook_once_after_the_contract_phases_and_before_the_corpus(self) -> None:
        seen: list[tuple[str, SimpleNamespace]] = []
        real: dict[str, StageIHook] = {"spread": spread_constructs, "distractors": add_distractors}

        def recorder(name: str) -> StageIHook:
            """The real hook, with the world as it finds it and as it leaves it recorded."""

            def hook(
                world: WorldBuild,
                plan: Plan,
                tasks: tuple[PlannedTask, ...],
                sequences: tuple[PlannedSequence, ...],
                stream: Stream,
            ) -> None:
                call = SimpleNamespace(
                    corpus=world.corpus,
                    before=dict(world.plans),
                    plan=plan,
                    tasks=tasks,
                    sequences=sequences,
                    path=stream.path,
                    seeds=(stream.master_seed, world.master_seed),
                )
                real[name](world, plan, tasks, sequences, stream)
                call.after = dict(world.plans)
                seen.append((name, call))

            return hook

        spread, distractors = recorder("spread"), recorder("distractors")
        with (
            mock.patch.object(build_module, "spread_constructs", spread),
            mock.patch.object(build_module, "add_distractors", distractors),
        ):
            generated = build_world("dev", SEED, classes=("C05", "S-POS"))
        self.assertEqual(generated.attempt, 0, "premise: attempt 0 builds the world")
        self.assertEqual([name for name, _ in seen], ["spread", "distractors"])
        (_, first), (_, second) = seen
        streams = {"spread": SPREAD_STREAM, "distractors": DISTRACTORS_STREAM}
        c05 = {built.task.vendor_code for built in generated.tasks if built.task.class_id == "C05"}
        self.assertTrue(c05, "premise: the world builds C05 tasks")
        # Every contract phase has run before the first hook: each C05 vendor already holds its amendments.
        self.assertEqual({code for code in c05 if first.before[code].amendments}, c05)
        for name, call in seen:
            with self.subTest(hook=name):
                self.assertIsNone(call.corpus)
                self.assertEqual((call.path, call.seeds), (streams[name], (SEED, SEED)))
                self.assertEqual(call.plan, generated.plan)
                self.assertEqual(call.tasks, tuple(built.task for built in generated.tasks))
                self.assertEqual(call.sequences, tuple(built.sequence for built in generated.sequences))
                self.assertEqual(set(call.before), set(generated.world.plans))
                self.assertEqual(set(call.after), set(generated.world.plans))
        # Nothing runs between the two hooks, and the distractors hook adds documents.
        self.assertEqual(first.after, second.before)
        added = [
            code for code in sorted(second.after) if len(second.after[code].decoys) > len(second.before[code].decoys)
        ]
        self.assertTrue(added, "premise: the distractors hook adds near-duplicates")
        # After the hooks only the pricing of plain drafts changes the plans (no late document in this world).
        for code, final in generated.world.plans.items():
            after = second.after[code]
            self.assertEqual(replace(after, decoys=()), replace(final, decoys=()), code)
            self.assertEqual(
                [plain_draft_key(decoy) for decoy in after.decoys],
                [plain_draft_key(decoy) for decoy in final.decoys],
                code,
            )

    def test_the_late_hook_runs_once_after_every_records_phase_and_the_credit_memos(self) -> None:
        """build._late_stage_i: after every task's records phase and the credit memos; a new corpus keeps the old one.

        The ledger and vendor-side records the late hook finds are those of the
        finished world, so no records phase and no credit memo follows it. It
        gets the attempt's planted tasks in plan order, with their scenarios,
        and its own stream. When it adds documents (the Hard lines of C03-b,
        SPEC 6.3), the corpus is built again: every document of the corpus it
        found is in the new one unchanged, number and text, and the new ones
        are unregistered.
        """
        calls: list[SimpleNamespace] = []
        real = add_late_distractors

        def late(
            world: WorldBuild, plan: Plan, planted: Sequence[tuple[PlannedTask, TaskScenario]], stream: Stream
        ) -> bool:
            calls.append(
                SimpleNamespace(
                    corpus=world.built_corpus(),
                    ledger=[row.to_row() for row in world.ledger.rows()],
                    vendor_side=[row.to_row() for row in world.vendor_side.rows()],
                    planted=[(task, scenario) for task, scenario in planted],
                    plan=plan,
                    path=stream.path,
                    seeds=(stream.master_seed, world.master_seed),
                )
            )
            return real(world, plan, planted, stream)

        with mock.patch.object(build_module, "add_late_distractors", late):
            generated = build_world("dev", SEED, classes=("C03",))
        self.assertEqual(generated.attempt, 0, "premise: attempt 0 builds the world")
        [call] = calls
        world = generated.world
        self.assertEqual(call.ledger, [row.to_row() for row in world.ledger.rows()])
        self.assertEqual(call.vendor_side, [row.to_row() for row in world.vendor_side.rows()])
        self.assertEqual(call.plan, generated.plan)
        self.assertEqual([task for task, _ in call.planted], [built.task for built in generated.tasks])
        self.assertEqual([scenario for _, scenario in call.planted], [built.case.scenario for built in generated.tasks])
        self.assertEqual((call.path, call.seeds), (LATE_DISTRACTORS_STREAM, (SEED, SEED)))
        self.assertIsNot(generated.corpus, call.corpus, "premise: the C03-b Hard lines add documents")
        found = {document.document_id: document for document in call.corpus.documents}
        rebuilt = {document.document_id: document for document in generated.corpus.documents}
        self.assertEqual({key: rebuilt[key] for key in found}, found)
        new = sorted(set(rebuilt) - set(found))
        self.assertTrue(new)
        for document_id in new:
            self.assertTrue(generated.corpus.is_decoy(document_id))
            self.assertNotIn(document_id, generated.corpus.registry)

    def test_a_plain_draft_that_a_hook_adds_is_priced_and_built_into_the_corpus(self) -> None:
        added: list[tuple[str, int]] = []
        real = add_distractors

        def add_draft(
            world: WorldBuild,
            plan: Plan,
            tasks: tuple[PlannedTask, ...],
            sequences: tuple[PlannedSequence, ...],
            stream: Stream,
        ) -> None:
            """The real distractors hook, then one plain draft of a vendor without a task, at 1 cent."""
            real(world, plan, tasks, sequences, stream)
            busy = {task.vendor_code for task in tasks}
            code = next(code for code in sorted(world.plans) if code not in busy)
            current = world.plans[code]
            rows = [row for schedule in current.schedules for row in schedule.rows if isinstance(row, PriceRow)]
            row = max((row for row in rows if row.item in current.catalog), key=lambda row: row.unit_price_cents)
            taken = {amendment_label(amendment.number) for amendment in current.amendments}
            taken |= {
                amendment_label(decoy.number) for decoy in current.decoys if isinstance(decoy, DraftAmendmentDecoy)
            }
            taken |= {decoy.label for decoy in current.decoys if isinstance(decoy, StageIDocument)}
            number = next(candidate for candidate in range(1, 30) if amendment_label(candidate) not in taken)
            draft = DraftAmendmentDecoy(number, CALENDAR.tasks_start, (PriceRow(row.item, 1),), marked_draft=True)
            world.plans[code] = replace(current, decoys=(*current.decoys, draft))
            added.append((code, number))

        with mock.patch.object(build_module, "add_distractors", add_draft):
            generated = build_world("dev", SEED, classes=("C02",))
        self.assertEqual(generated.attempt, 0, "premise: attempt 0 builds the world")
        [(code, number)] = added
        [draft] = [
            decoy
            for decoy in generated.world.plans[code].decoys
            if isinstance(decoy, DraftAmendmentDecoy) and decoy.number == number
        ]
        [priced] = draft.rows
        statement = generated.corpus.term_in_force(code, Term("price", priced.item.item_number), CALENDAR.tasks_start)
        assert statement is not None and isinstance(statement.value, Price)
        in_force, low_cut, high_cut = statement.value.unit_price_cents, *PRICE_CUT_BASIS_POINTS
        self.assertLessEqual((10_000 - high_cut) * in_force, 10_000 * priced.unit_price_cents)
        self.assertLessEqual(10_000 * priced.unit_price_cents, (10_000 - low_cut) * in_force)
        document = generated.corpus.document_by_label(code, amendment_label(number))
        self.assertTrue(generated.corpus.is_decoy(document.document_id))
        self.assertNotIn(document.document_id, generated.corpus.registry)

    def test_a_hook_that_refuses_stops_its_attempt(self) -> None:
        def refusing(real: StageIHook) -> StageIHook:
            """A hook that refuses attempt 0 (built from the master seed) and is the real hook on later attempts."""

            def hook(
                world: WorldBuild,
                plan: Plan,
                tasks: tuple[PlannedTask, ...],
                sequences: tuple[PlannedSequence, ...],
                stream: Stream,
            ) -> None:
                if world.master_seed == SEED:
                    raise ScenarioError("a probe refusal")
                real(world, plan, tasks, sequences, stream)

            return hook

        for name, target in (("spread", "spread_constructs"), ("distractors", "add_distractors")):
            hook = refusing(getattr(build_module, target))
            with self.subTest(hook=name), mock.patch.object(build_module, target, hook):
                generated = build_world("dev", SEED, classes=("C02",))
                self.assertEqual((generated.attempt, generated.rejected), (1, (f"stage I {name}: a probe refusal",)))


def plain_draft_key(decoy: DecoyPlan) -> object:
    """A decoy without the rows that price_draft_decoys may reprice: a plain draft's rows (D37)."""
    if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is None:
        return replace(decoy, rows=())
    return decoy


# Stage D, wave A: open orders, item families, personas, build attempts and invariants ---------------------------


def planned_open_orders(
    plan: Plan, needs: NeedsOf = needs_of, sequence_needs: SequenceNeedsOf = sequence_needs_of
) -> tuple[dict[str, int], frozenset[str]]:
    """Each vendor's planned open orders (VariantNeeds.open_orders of its tasks and sequence role); the C09 hosts."""
    totals = {vendor.vendor_code: 0 for vendor in plan.vendors}
    for task in plan.tasks:
        totals[task.vendor_code] += needs(task.class_id, task.variant, task.near_miss).open_orders
    for sequence in plan.sequences:
        for role, code in enumerate(sequence.vendors):
            totals[code] += sequence_needs(sequence.kind, role).open_orders
    return totals, frozenset(task.vendor_code for task in plan.tasks if task.class_id == "C09")


def heavier_c09(open_orders: int) -> NeedsOf:
    """The declared needs of every variant, each C09 variant planting open_orders open orders and every other one 1."""

    def needs(class_id: str, variant: str, near_miss: str | None) -> VariantNeeds:
        return replace(needs_of(class_id, variant, near_miss), open_orders=open_orders if class_id == "C09" else 1)

    return needs


def uneven_open_orders(open_orders: Mapping[str, int]) -> NeedsOf:
    """The declared needs of every variant, the classes named planting the open orders given, every other class 1."""

    def needs(class_id: str, variant: str, near_miss: str | None) -> VariantNeeds:
        return replace(needs_of(class_id, variant, near_miss), open_orders=open_orders.get(class_id, 1))

    return needs


def fixed_sequence_needs(kind: str, role: int) -> VariantNeeds:
    """The declared needs of a sequence role, with the open orders of the coordinator's decision: 2, 1 and 1, 2."""
    return replace(sequence_needs_of(kind, role), open_orders={"S-POS": 2, "S-OTHER": 1, "S-STALE": 2}[kind])


def persona_gap(personas: Mapping[str, str], vendors: Sequence[str] | frozenset[str]) -> int:
    """How far apart the cooperative and the stubborn vendors of a group are."""
    counts = collections.Counter(personas[code] for code in vendors)
    return abs(counts["cooperative"] - counts["stubborn"])


def vendor_profiles(plan: Plan, two_groups: frozenset[str] | None = None) -> dict[str, VendorProfile]:
    """The plan's vendor profiles as build._contracts draws them; two_groups (vendor codes) replaces the plan's."""
    vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
    codes = sorted(vendors)
    forced = {code for code in codes if vendors[code].second_group} if two_groups is None else two_groups
    numbers = IdentifierRegistry()
    banks = draw_banks(plan.master_seed, numbers)
    indexes = frozenset(index for index, code in enumerate(codes) if code in forced)
    profiles = draw_vendor_profiles(plan.master_seed, numbers, banks, CALENDAR, indexes, personas=plan.personas)
    return {profile.vendor_code: profile for profile in profiles}


# Seeds of complete worlds whose attempt 0 the wave-D integration saw refused by the background credit memo (D36):
# a C01-c N5 vendor with one product group and an S-STALE sequence (coordinator decision D54).
D36_REFUSED_SEEDS = (550025, 550181, 550407)


class CreditMemoItemTests(unittest.TestCase):
    """D54: every vendor keeps a goods or service item that no case bills, for its background credit memo (D36).

    No class but near miss N5 bills a service item, so a vendor's service
    item is free for its credit memo unless the vendor hosts N5; N5 holds
    the service item, and a vendor of one product group (8 to 12 goods) can
    have every good billed by its other cases (the wave-D integration's 21
    refusals in 3,000 seeds were all an N5 vendor of one group with an
    S-STALE sequence). N5 therefore asks for a second product group
    (VariantNeeds.second_group), 4 to 6 more goods and a second schedule. The
    plan moves only on N5 vendors (VendorPlan.second_group), and the world
    only where such a vendor drew one group: a group drawn anyway is the
    same group (foundations draws every slot's second group and its chance
    whatever the plan asks), and the main group's goods are drawn first, so
    they are the same goods.
    """

    def test_the_vendor_of_near_miss_n5_has_two_product_groups(self) -> None:
        self.assertTrue(c01.NEAR_MISS_NEEDS["N5"].second_group)
        found = 0
        for seed in PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
            profiles = vendor_profiles(plan)
            for task in plan.tasks:
                if task.near_miss == "N5":
                    found += 1
                    with self.subTest(seed=seed, task=task.task_id):
                        self.assertTrue(vendors[task.vendor_code].second_group)
                        self.assertEqual(len(profiles[task.vendor_code].groups), 2)
        self.assertGreater(found, 0)

    def test_the_plan_moves_only_on_n5_vendors_and_the_world_only_where_one_group_was_drawn(self) -> None:
        before = replace(c01.NEAR_MISS_NEEDS["N5"], second_group=False)
        moved = 0
        for seed in (*PLAN_SEEDS, *DEALING_SEEDS):
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            with mock.patch.dict(c01.NEAR_MISS_NEEDS, {"N5": before}):
                old = draw_plan("dev", seed, needs_of, sequence_needs_of)
            hosts = {task.vendor_code for task in plan.tasks if task.near_miss == "N5"}
            with self.subTest(seed=seed):
                self.assertEqual((plan.tasks, plan.sequences, plan.batches), (old.tasks, old.sequences, old.batches))
                self.assertEqual(plan.personas, old.personas)
                for new_vendor, old_vendor in zip(plan.vendors, old.vendors, strict=True):
                    if new_vendor.vendor_code in hosts:
                        self.assertTrue(new_vendor.second_group)
                        self.assertEqual(replace(new_vendor, second_group=old_vendor.second_group), old_vendor)
                    else:
                        self.assertEqual(new_vendor, old_vendor)
                drawn = vendor_profiles(old, frozenset())
                old_vendors = {vendor.vendor_code: vendor for vendor in old.vendors}
                one_group = {
                    code for code in hosts if len(drawn[code].groups) == 1 and not old_vendors[code].second_group
                }
                profiles, old_profiles = vendor_profiles(plan), vendor_profiles(old)
                if not one_group:
                    self.assertEqual(profiles, old_profiles)
                    continue
                moved += 1
                for code in one_group:
                    self.assertEqual(len(profiles[code].groups), 2)
                    self.assertEqual(profiles[code].groups[0], old_profiles[code].groups[0])
                    self.assertEqual(
                        profiles[code].catalog[: len(old_profiles[code].catalog)], old_profiles[code].catalog
                    )
        self.assertGreater(moved, 0)

    def test_the_wave_d_refusals_build_at_attempt_zero(self) -> None:
        for seed in D36_REFUSED_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            hosts = {task.vendor_code for task in plan.tasks if task.near_miss == "N5"}
            generated = build_world("dev", seed)
            with self.subTest(seed=seed):
                self.assertEqual((generated.attempt, generated.rejected), (0, ()))
                for code in hosts:
                    self.assertEqual(len(generated.world.profiles[code].groups), 2)


class StageDPlanTests(unittest.TestCase):
    """The plan's open orders (SPEC 6.9), S-OTHER item families (SPEC 7.1) and personas (SPEC 10.1, Variant A, A2)."""

    def test_variant_needs_declare_the_open_orders_they_plant(self) -> None:
        self.assertEqual(VariantNeeds().open_orders, 1)
        for wrong in (-1, 7):
            with self.subTest(open_orders=wrong), self.assertRaisesRegex(PlanError, "0 to 6 open purchase orders"):
                VariantNeeds(open_orders=wrong)
        roles = {
            row.kind: tuple(sequence_needs_of(row.kind, role).open_orders for role in range(row.vendors))
            for row in SEQUENCE_TABLE
        }
        self.assertEqual(roles, {"S-POS": (2,), "S-OTHER": (1, 1), "S-STALE": (2,)})

    def test_a_c09_vendor_keeps_its_planned_open_orders_within_six(self) -> None:
        """The tasks and the sequence role of a C09 vendor plant at most 6; its background the rest, at most 2."""
        tight = 0
        for profile, seed in (("dev", SEED), ("dev", OTHER_SEED), ("sealed", 7), ("rerun", 11)):
            plan = draw_plan(profile, seed, needs_of, sequence_needs_of)
            totals, hosts = planned_open_orders(plan)
            self.assertEqual(len(hosts), 10)
            for vendor in plan.vendors:
                code = vendor.vendor_code
                with self.subTest(profile=profile, seed=seed, vendor=code):
                    if code in hosts:
                        self.assertLessEqual(totals[code], 6)
                        self.assertEqual(vendor.open_order_allowance, max(0, min(2, 6 - totals[code])))
                        tight += vendor.open_order_allowance < 2
                    else:
                        self.assertEqual(vendor.open_order_allowance, 2)
        self.assertGreater(tight, 0, "a C09 vendor with an S-POS or S-STALE role leaves its background 1 open order")

    def test_the_planner_holds_the_bound_when_the_needs_grow(self) -> None:
        # 3 for the C09 task and 1 for each of its vendor's other two tasks leave room for an S-OTHER role (1) only.
        needs = heavier_c09(3)
        plan = draw_plan("dev", SEED, needs, fixed_sequence_needs)
        totals, hosts = planned_open_orders(plan, needs, fixed_sequence_needs)
        roles = {code: sequence.kind for sequence in plan.sequences for code in sequence.vendors}
        allowances = {vendor.vendor_code: vendor.open_order_allowance for vendor in plan.vendors}
        for code in sorted(hosts):
            with self.subTest(vendor=code):
                self.assertIn(totals[code], (5, 6))
                self.assertNotIn(roles.get(code), ("S-POS", "S-STALE"))
                self.assertEqual(allowances[code], 6 - totals[code])
        # 5 for the C09 task and 1 for each other task exceed 6 on any vendor: no plan exists.
        with self.assertRaisesRegex(PlanError, "no vendor assignment meets every task's needs"):
            draw_plan("dev", SEED, heavier_c09(5), fixed_sequence_needs)

    def test_the_bound_holds_for_the_tasks_a_c09_vendor_takes_after_its_c09_task(self) -> None:
        """Uneven needs above the floor of 1: a C06 or C08 task (3 open orders each) joins a C09 vendor within 6.

        The planner places a C09 task before the C06 and C08 tasks (open orders
        weigh only in C09), so the bound must hold when a vendor that already
        hosts its C09 task takes another task, not only when it takes the C09
        task itself.
        """
        needs = uneven_open_orders({"C06": 3, "C08": 3})
        joined = 0
        for profile, seed in (("dev", SEED), ("dev", OTHER_SEED), ("sealed", 7), ("rerun", 11), ("dev", 480001)):
            plan = draw_plan(profile, seed, needs, fixed_sequence_needs)
            totals, hosts = planned_open_orders(plan, needs, fixed_sequence_needs)
            classes: dict[str, set[str]] = collections.defaultdict(set)
            for task in plan.tasks:
                classes[task.vendor_code].add(task.class_id)
            for vendor in plan.vendors:
                code = vendor.vendor_code
                with self.subTest(profile=profile, seed=seed, vendor=code):
                    if code in hosts:
                        self.assertLessEqual(totals[code], 6)
                        self.assertEqual(vendor.open_order_allowance, max(0, min(2, 6 - totals[code])))
                        joined += bool(classes[code] & {"C06", "C08"})
                    else:
                        self.assertEqual(vendor.open_order_allowance, 2)
        self.assertGreater(joined, 0, "a C09 vendor takes a C06 or C08 task within the bound")

    def test_the_demo_plan_leaves_each_c09_vendor_the_room_its_tasks_leave(self) -> None:
        """SPEC 6.9 in the demo plan: a C09 vendor's background plants max(0, min(2, 6 - sum)); any other vendor 2."""
        needs = heavier_c09(3)
        pinned = {
            "V001": ("C09-a", "C04-a", "C10-c"),
            "V002": ("C09-b", "C09-c"),
            "V003": ("C09-d",),
            "V004": ("C02-a",),
        }
        hosted = [(code, variant) for code, variants in pinned.items() for variant in variants]
        cases: list[dict[str, Any]] = [
            {"task_id": f"demo-{number}", "class": variant[:3], "variant": variant, "vendor_code": code}
            for number, (code, variant) in enumerate(hosted, start=1)
        ]
        constraints: dict[str, Any] = {"cases": cases}
        plan = demo_plan(SEED, constraints, needs)
        allowances = {vendor.vendor_code: vendor.open_order_allowance for vendor in plan.vendors}
        # V001 plants 3 + 1 + 1 = 5 open orders for its tasks, V002 3 + 3 = 6, V003 3; V004 hosts no C09 task.
        self.assertEqual({code: allowances[code] for code in pinned}, {"V001": 1, "V002": 0, "V003": 2, "V004": 2})
        self.assertEqual({allowance for code, allowance in allowances.items() if code not in pinned}, {2})
        self.assertEqual(len(allowances), 40)

    def test_s_other_vendors_share_their_main_product_group(self) -> None:
        """Vendor B has an item family whose name is nearly identical to vendor A's family F: one main group."""
        for seed in PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            groups = main_groups(seed)
            pairs = [sequence.vendors for sequence in plan.sequences if sequence.kind == "S-OTHER"]
            with self.subTest(seed=seed):
                self.assertEqual(len(pairs), 4)
                for first, second in pairs:
                    self.assertNotEqual(first, second)
                    self.assertEqual(groups[first], groups[second])

    def test_a_vendor_whose_main_group_has_one_pack_unit_takes_no_variant_its_role_names(self) -> None:
        """VariantNeeds.several_units_with in the planner (D27), through a test double of the sequence needs.

        The double names the three C04 variants for the S-POS role in place of
        the C10 variants that the sequence module declares, so the test holds
        the planner's rule apart from any module's declaration. An S-POS
        vendor whose main group comes in one pack unit (kg or m: one pair of
        vocab.UNIT_PAIRS) takes no C04 task, while S-POS vendors of an each
        group (three pack units) still take them. The plans of the declared
        needs, which name no C04 variant, put C04 tasks on one-unit S-POS
        vendors, so the rule is what keeps them off. A variant that SPEC 6.0
        does not list is refused.
        """
        named = frozenset(vocab.VARIANTS["C04"])

        def naming_c04(kind: str, role: int) -> VariantNeeds:
            declared = sequence_needs_of(kind, role)
            return replace(declared, several_units_with=named if kind == "S-POS" else declared.several_units_with)

        def pack_units(group: str) -> int:
            return sum(base == product_group(group).base_uom for base, _ in vocab.UNIT_PAIRS)

        def c04_hosts(plan: Plan) -> tuple[list[str], list[str]]:
            """The S-POS vendors that host a C04 task: those whose main group comes in one pack unit, and the rest."""
            groups = main_groups(plan.master_seed)
            c04 = {task.vendor_code for task in plan.tasks if task.class_id == "C04"}
            hosts = [sequence.vendors[0] for sequence in plan.sequences if sequence.kind == "S-POS"]
            hosts = [code for code in hosts if code in c04]
            one_unit = [code for code in hosts if pack_units(groups[code]) == 1]
            return one_unit, [code for code in hosts if code not in one_unit]

        each_hosts = control_hosts = 0
        for seed in PLAN_SEEDS:
            one_unit, each = c04_hosts(draw_plan("dev", seed, needs_of, naming_c04))
            with self.subTest(seed=seed):
                self.assertEqual(one_unit, [])
            each_hosts += len(each)
            control_hosts += len(c04_hosts(draw_plan("dev", seed, needs_of, sequence_needs_of))[0])
        self.assertGreater(each_hosts, 0, "S-POS vendors of an each group still take C04 tasks")
        self.assertGreater(control_hosts, 0, "without the rule, C04 tasks land on one-unit S-POS vendors")
        with self.assertRaisesRegex(PlanError, r"^unknown variants \['C13-a'\]$"):
            VariantNeeds(several_units_with=frozenset({"C04-a", "C13-a"}))

    def test_main_groups_are_the_main_groups_of_the_drawn_profiles(self) -> None:
        for seed in (SEED, OTHER_SEED):
            groups = main_groups(seed)
            self.assertEqual(sorted(groups), [vendor_code(slot) for slot in range(1, 41)])
            for two_groups in (frozenset(), frozenset({0, 9, 17})):
                numbers = IdentifierRegistry()
                profiles = draw_vendor_profiles(seed, numbers, draw_banks(seed, numbers), CALENDAR, two_groups)
                with self.subTest(seed=seed, two_groups=sorted(two_groups)):
                    self.assertEqual({profile.vendor_code: profile.groups[0] for profile in profiles}, groups)

    def test_every_vendor_is_cooperative_or_stubborn_and_the_record_vendors_split_evenly(self) -> None:
        """The development and rerun sets follow the sealed tables (SPEC P02, H1); VR from SPEC 6.0 and 7.1."""
        for profile in ("dev", "sealed", "rerun"):
            for seed in PLAN_SEEDS:
                plan = draw_plan(profile, seed, needs_of, sequence_needs_of)
                tasks = frozenset(task.vendor_code for task in plan.tasks if task.variant in ("C09-c", "C10-c"))
                sessions = frozenset(
                    sequence.sessions[0].vendor_code
                    for sequence in plan.sequences
                    if sequence.kind in ("S-POS", "S-OTHER")
                )
                with self.subTest(profile=profile, seed=seed):
                    self.assertEqual(sorted(plan.personas), [vendor_code(slot) for slot in range(1, 41)])
                    self.assertTrue(set(plan.personas.values()) <= SET_PERSONAS)
                    self.assertEqual(len(sessions), 26)
                    self.assertLessEqual(persona_gap(plan.personas, tasks), 1)
                    self.assertLessEqual(persona_gap(plan.personas, sessions), 1)

    def test_the_demo_constraints_may_pin_personas_hostile_included(self) -> None:
        cases = [
            {"task_id": f"demo-{number}", "class": class_id, "variant": f"{class_id}-c", "vendor_code": f"V00{number}"}
            for number, class_id in enumerate(("C09", "C10", "C10", "C09"), start=1)
        ]
        constraints: dict[str, Any] = {"cases": cases, "personas": {"V001": "hostile", "V009": "stubborn"}}
        plan = demo_plan(SEED, constraints, needs_of)
        self.assertEqual((plan.personas["V001"], plan.personas["V009"]), ("hostile", "stubborn"))
        self.assertTrue({persona for code, persona in plan.personas.items() if code != "V001"} <= SET_PERSONAS)
        self.assertLessEqual(persona_gap(plan.personas, ("V002", "V003", "V004")), 1)
        unpinned: dict[str, Any] = {"cases": cases}
        self.assertTrue(set(demo_plan(SEED, unpinned, needs_of).personas.values()) <= SET_PERSONAS)
        for wrong in ({"V041": "stubborn"}, {"V002": "friendly"}, ["V002"]):
            refused: dict[str, Any] = {"cases": cases, "personas": wrong}
            with self.subTest(personas=wrong), self.assertRaises(PlanError):
                demo_plan(SEED, refused, needs_of)

    def test_the_vendor_profiles_take_the_plans_personas(self) -> None:
        plan = draw_plan("dev", SEED, needs_of, sequence_needs_of)
        numbers = IdentifierRegistry()
        taken = draw_vendor_profiles(SEED, numbers, draw_banks(SEED, numbers), CALENDAR, personas=plan.personas)
        self.assertEqual({profile.vendor_code: profile.persona for profile in taken}, dict(plan.personas))
        numbers = IdentifierRegistry()
        drawn = draw_vendor_profiles(SEED, numbers, draw_banks(SEED, numbers), CALENDAR)
        self.assertEqual(
            [profile.persona for profile in drawn],
            [draw_persona(Stream(SEED, f"vendor/{profile.vendor_code}").child("persona")) for profile in drawn],
        )
        self.assertEqual(
            [replace(profile, persona="cooperative") for profile in taken],
            [replace(profile, persona="cooperative") for profile in drawn],
        )


class PlannedHopProbe(ClassModule):
    """A test double of a class module, plugged in as C04: the real C04 module, given the hop classes the planner drew.

    The test changes the hop class that the plan states for some C04 tasks
    (draw_plan patched) and records the drawn ones in drawn. The probe hands
    the real module each task with its drawn hop class, so a task whose plan
    entry the test changed is built, and gold computes its hop class, as the
    planner drew it, while the build checks it against the changed plan entry.
    """

    class_id = "C04"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c04.VARIANT_NEEDS

    def __init__(self, real: ScenarioClass, drawn: Mapping[str, str | None]) -> None:
        self.real, self.drawn = real, drawn

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return self.real.needs(variant, near_miss)

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        self.real.contract(replace(task, hop=self.drawn[task.task_id]), draft)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        return self.real.build(replace(task, hop=self.drawn[task.task_id]), ctx)


def plan_with_hops(planned: str, drawn_as: str, drawn: dict[str, str | None]) -> Callable[..., Plan]:
    """A test double of draw_plan: the drawn plan, with planned as the hop class of each task drawn as drawn_as.

    It records every task's drawn hop class in drawn, for PlannedHopProbe.
    """

    def changed(profile: str, seed: int, needs: NeedsOf, sequence_needs: SequenceNeedsOf) -> Plan:
        plan = draw_plan(profile, seed, needs, sequence_needs)
        drawn.update({task.task_id: task.hop for task in plan.tasks})
        tasks = tuple(replace(task, hop=planned) if task.hop == drawn_as else task for task in plan.tasks)
        return replace(plan, tasks=tasks)

    return changed


class BuildAttemptTests(unittest.TestCase):
    """The build's deterministic attempts (SPEC 8, S1 and S5), its errors, the demo hop class and the command line."""

    @staticmethod
    def refusing(refused: Callable[[int], bool]) -> Callable[[GeneratedWorld, WorldView], None]:
        """A test double of the invariants check that refuses the world of every attempt seed refused names."""
        real = check_world

        def check(generated: GeneratedWorld, view: WorldView) -> None:
            seed = generated.plan.master_seed
            if refused(seed):
                raise GenerationError(f"the test double refuses the world of seed {seed}\nfor this test")
            real(generated, view)

        return check

    def test_attempt_seeds_are_a_fixed_labelled_derivation_of_the_master_seed(self) -> None:
        self.assertEqual((MAX_ATTEMPTS, ATTEMPT_LABEL), (8, "world-build-attempt"))
        self.assertEqual(attempt_seed(SEED, 0), SEED)
        derived = []
        for attempt in range(1, MAX_ATTEMPTS):
            label = f"world-build-attempt/{attempt}".encode("ascii")
            expected = int.from_bytes(hmac.new(SEED.to_bytes(32, "big"), label, hashlib.sha256).digest(), "big")
            self.assertEqual(attempt_seed(SEED, attempt), expected)
            derived.append(expected)
        self.assertEqual(len(set(derived)), MAX_ATTEMPTS - 1)
        self.assertNotEqual(attempt_seed(OTHER_SEED, 1), attempt_seed(SEED, 1))
        for wrong in (-1, MAX_ATTEMPTS):
            with self.subTest(attempt=wrong), self.assertRaises(ValueError):
                attempt_seed(SEED, wrong)

    def test_a_refused_attempt_moves_to_the_next_seed_and_is_recorded(self) -> None:
        with mock.patch.object(build_module, "check_world", self.refusing(lambda seed: seed == SEED)):
            first = build_world("dev", SEED, classes=("C02",))
            second = build_world("dev", SEED, classes=("C02",))
        self.assertEqual((first.attempt, first.master_seed), (1, SEED))
        self.assertEqual((first.plan.master_seed, first.attempt_seed), (attempt_seed(SEED, 1), attempt_seed(SEED, 1)))
        self.assertEqual(first.rejected, (f"the test double refuses the world of seed {SEED} for this test",))
        self.assertEqual((second.attempt, second.rejected), (first.attempt, first.rejected))
        self.assertEqual([row.to_row() for row in second.rows], [row.to_row() for row in first.rows])
        self.assertEqual(
            generation_record(first),
            {
                "attempt": 1,
                "attempt_limit": 8,
                "attempt_seed": str(attempt_seed(SEED, 1)),
                "attempt_seed_label": "world-build-attempt",
                "rejected_attempts": [{"attempt": 0, "error": first.rejected[0]}],
            },
        )

    def test_a_world_built_at_a_later_attempt_records_its_master_seed(self) -> None:
        """The manifest and the seed-run record name the master seed, never the attempt's seed (SPEC 8, S5)."""
        require_packages(self)
        with mock.patch.object(build_module, "check_world", self.refusing(lambda seed: seed == SEED)):
            generated = build_world("dev", SEED, classes=("C02",))
        self.assertEqual(generated.attempt, 1)
        with tempfile.TemporaryDirectory() as scratch:
            emitted = emit_world(generated, Path(scratch) / "out")
            manifest = json.loads((emitted.package / "manifest.json").read_text(encoding="ascii"))
            batches = Path(scratch) / "out" / "evals" / "meta" / "dev" / "batches.json"
            self.assertEqual(json.loads(batches.read_text(encoding="ascii"))["attempt"], 1)
            path = Path(scratch) / "seed-run.json"
            write_seed_run_record(path, emitted.package, "unit test")
            record = json.loads(path.read_text(encoding="ascii"))
        self.assertEqual(manifest["master_seed"], str(SEED))
        generation = manifest["generation"]
        self.assertEqual((generation["attempt"], generation["attempt_seed"]), (1, str(attempt_seed(SEED, 1))))
        self.assertNotEqual(generation["attempt_seed"], str(SEED))
        self.assertEqual(
            {key: record[key] for key in ("seed", "classes", "sequence_kinds", "attempt")},
            {"seed": str(SEED), "classes": ["C02"], "sequence_kinds": [], "attempt": 1},
        )

    def test_a_c04_task_built_with_another_hop_class_than_its_plan_states_is_refused(self) -> None:
        """SPEC 6.4: the plan deals the C04 hop classes (6 multi-hop, 4 single-hop); each built task keeps its own."""
        control = build_world("dev", SEED, classes=("C04",))
        self.assertEqual(control.attempt, 0)
        hops = [(task.task.hop, task.case.evaluation.hop_class) for task in control.tasks]
        self.assertEqual(collections.Counter(hops), {("multi", "multi"): 6, ("single", "single"): 4})
        real_module = CLASSES["C04"]
        for planned, drawn_as in (("multi", "single"), ("single", "multi")):
            drawn: dict[str, str | None] = {}
            pattern = (
                rf"^none of the 1 build attempts builds the world: attempt 0: dev-[0-9]{{3}} \(C04-[abc]\): the hop "
                rf"class is {drawn_as}, the SPEC row says {planned}$"
            )
            CLASSES["C04"] = PlannedHopProbe(real_module, drawn)
            try:
                with (
                    self.subTest(planned=planned, drawn=drawn_as),
                    mock.patch.object(build_module, "draw_plan", plan_with_hops(planned, drawn_as, drawn)),
                    mock.patch.object(build_module, "MAX_ATTEMPTS", 1),
                    self.assertRaisesRegex(GenerationError, pattern),
                ):
                    build_world("dev", SEED, classes=("C04",))
            finally:
                CLASSES["C04"] = real_module
            self.assertEqual({drawn[task.task.task_id] for task in control.tasks}, {"multi", "single"})

    def test_a_world_that_no_attempt_builds_lists_every_attempts_error(self) -> None:
        with (
            mock.patch.object(build_module, "check_world", self.refusing(lambda seed: True)),
            self.assertRaises(GenerationError) as raised,
        ):
            build_world("dev", SEED, classes=("C02",))
        message = str(raised.exception)
        self.assertTrue(message.startswith("none of the 8 build attempts builds the world: attempt 0: "), message)
        for attempt in range(MAX_ATTEMPTS):
            seed = attempt_seed(SEED, attempt)
            self.assertIn(f"attempt {attempt}: the test double refuses the world of seed {seed} for this test", message)
        self.assertNotIn("attempt 8", message)

    def test_a_draw_error_of_the_foundations_rejects_the_attempt(self) -> None:
        real = draw_banks

        def banks(master_seed: int, numbers: IdentifierRegistry) -> Any:
            if master_seed == SEED:
                raise WorldDrawError("no unused routing number after 1000 draws from bank/0")
            return real(master_seed, numbers)

        with mock.patch.object(build_module, "draw_banks", banks):
            generated = build_world("dev", SEED, classes=("C02",))
        message = "the world cannot be drawn: no unused routing number after 1000 draws from bank/0"
        self.assertEqual((generated.attempt, generated.rejected), (1, (message,)))

    def test_a_plan_error_is_not_retried(self) -> None:
        seeds: list[int] = []
        real = draw_plan

        def counted(profile: str, seed: int, needs: NeedsOf, sequence_needs: Any) -> Plan:
            seeds.append(seed)
            return real(profile, seed, needs, sequence_needs)

        with (
            mock.patch.object(build_module, "needs_of", heavier_c09(5)),
            mock.patch.object(build_module, "sequence_needs_of", fixed_sequence_needs),
            mock.patch.object(build_module, "draw_plan", counted),
            self.assertRaisesRegex(PlanError, "no vendor assignment"),
        ):
            build_world("dev", SEED, classes=("C02",))
        self.assertEqual(seeds, [SEED])

    def test_attempt_zero_builds_most_seeds_and_the_loop_is_deterministic(self) -> None:
        """Worlds limited to classes C02 and C03; CompleteWorldTests builds complete worlds."""
        classes = ("C02", "C03")
        found = {}
        for seed in (SEED, OTHER_SEED, 1, 2, 3, 5, 8, 13, 21, 34, 55, 89):
            generated = build_world("dev", seed, classes=classes)
            found[seed] = (generated.attempt, len(generated.rejected))
            self.assertEqual(generated.plan.master_seed, attempt_seed(seed, generated.attempt))
        self.assertGreaterEqual(sum(attempt == 0 for attempt, _ in found.values()), 10, found)
        self.assertTrue(all(attempt == rejected for attempt, rejected in found.values()), found)
        again = build_world("dev", 89, classes=classes)
        self.assertEqual((again.attempt, len(again.rejected)), found[89])

    def test_the_background_history_plants_at_most_the_allowance(self) -> None:
        """SPEC 6.9: a C09 vendor's background open orders stay within what its tasks and sequence role leave."""
        with (
            mock.patch.object(build_module, "needs_of", heavier_c09(3)),
            mock.patch.object(build_module, "sequence_needs_of", fixed_sequence_needs),
        ):
            generated = build_world("dev", SEED, classes=())
        self.assertEqual((generated.tasks, generated.sequences), ((), ()))
        view = WorldView(generated.rows, generated.corpus, CONSTANTS)
        opened = {}
        for vendor in generated.plan.vendors:
            count = sum(order.status == "open" for order in view.orders(vendor.vendor_code))
            opened[vendor.vendor_code] = (vendor.open_order_allowance, count)
            with self.subTest(vendor=vendor.vendor_code):
                self.assertLessEqual(count, vendor.open_order_allowance)
        self.assertEqual({allowance for allowance, _ in opened.values()}, {0, 1, 2}, opened)
        self.assertIn((2, 2), opened.values())

    def test_a_demo_task_without_a_planned_hop_takes_the_engines_hop_class(self) -> None:
        for pinned in (None, "multi"):
            entry: dict[str, Any] = {"task_id": "demo-1", "class": "C04", "variant": "C04-a"}
            if pinned is not None:
                entry["hop"] = pinned
            constraints: dict[str, Any] = {"cases": [entry]}
            generated = build_world("demo", SEED, constraints=constraints)
            [built] = generated.tasks
            gold = plain(gold_document(generated, built.case, "C04", "C04-a", None))
            with self.subTest(pinned=pinned):
                self.assertIsNone(built.task.hop)
                self.assertIn(gold["hop_class"], vocab.HOP_CLASSES)
                self.assertEqual(gold["hop_class"], built.case.evaluation.hop_class)
                if pinned is not None:
                    self.assertEqual(gold["hop_class"], pinned)
        # Any row whose hop class the plan decides per task: here C02-a's row, made such a row for this test.
        row = replace(VARIANT_ROWS["C02-a"], hop=BY_TASK)
        with mock.patch.dict(VARIANT_ROWS, {"C02-a": row}):
            plain_case: dict[str, Any] = {"cases": [{"task_id": "demo-1", "class": "C02", "variant": "C02-a"}]}
            [built] = build_world("demo", SEED, constraints=plain_case).tasks
        self.assertEqual((built.task.hop, built.case.evaluation.hop_class), (None, "single"))

    def test_the_generator_version_names_all_classes(self) -> None:
        """Coordinator decision D58: version 0.4.0, from which the checker reads only the new forms."""
        self.assertEqual(GENERATOR_VERSION, "a4-world 0.4.0 (all classes)")

    def assert_one_line(self, patch: contextlib.AbstractContextManager[Any], expected: str) -> None:
        stderr, stdout = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch) / "out"
            with patch, contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
                arguments = ["generate", "--profile", "dev", "--seed", str(SEED), "--out", str(out), "--classes", "C02"]
                status = world_main(arguments)
            self.assertFalse(out.exists())
        text = stderr.getvalue()
        self.assertEqual((status, stdout.getvalue()), (1, ""))
        self.assertEqual(text.count("\n"), 1, text)
        self.assertTrue(text.startswith("the world cannot be generated: ") and text.endswith("\n"), text)
        self.assertIn(expected, text)
        self.assertNotIn("Traceback", text)

    def test_the_command_line_reports_a_world_it_cannot_generate_on_one_line(self) -> None:
        errors: tuple[Exception, ...] = (
            GenerationError("none of the 8 build attempts builds the world:\nattempt 0: a refusal"),
            PlanError("no vendor assignment\n  meets every task's needs"),
            WorldDrawError("no unused item description\nis left"),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                patch = mock.patch.object(world_cli, "build_world", side_effect=error)
                self.assert_one_line(patch, f"the world cannot be generated: {' '.join(str(error).split())}\n")
        refusal = mock.patch.object(build_module, "check_world", self.refusing(lambda seed: True))
        self.assert_one_line(refusal, f"attempt 7: the test double refuses the world of seed {attempt_seed(SEED, 7)}")


# The classes whose modules take TaskContext.dates() with no rule but the closed window (D51 in complete worlds).
PLAIN_DATE_CLASSES = frozenset({"C02", "C03", "C06", "C08", "C09", "C11"})


def closes_in_world(
    generated: GeneratedWorld, code: str, terms: dict[date, PaymentTerms], choice: DateParameters
) -> bool:
    """choice_closes under the vendor's payment terms in force on the choice's invoice date (cached in terms)."""
    if choice.invoice_date not in terms:
        statement = generated.corpus.term_in_force(code, Term("payment"), choice.invoice_date)
        assert statement is not None and isinstance(statement.value, PaymentTerms)
        terms[choice.invoice_date] = statement.value
    return choice_closes(terms[choice.invoice_date], choice)


# Fixed seeds of complete development worlds (SPEC 8, rule S3: below 2**32, fixed here).
COMPLETE_SEEDS = tuple(range(480_000, 480_012))
# Of the twelve, at least this many build at attempt 0 (the coordinator's target is 95 percent of complete seeds).
COMPLETE_AT_ATTEMPT_ZERO = 11


class CompleteWorldTests(unittest.TestCase):
    """Complete development worlds, every class and sequence kind, over fixed seeds (SPEC 6.0, 7.1, 8).

    No classes limit: the world holds the 120 tasks of the 42 variants and the
    30 sequences, every one of which passed gold, its row of SPEC 6.0 or 7.1
    and the invariants of the finished world. Attempt 0, which builds from the
    master seed, builds most of them; no seed fails all of its attempts.
    """

    outcomes: ClassVar[dict[int, tuple[int | None, tuple[str, ...]]]]
    worlds: ClassVar[list[GeneratedWorld]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.outcomes, cls.worlds = {}, []
        for seed in COMPLETE_SEEDS:
            try:
                generated = build_world("dev", seed)
            except GenerationError as error:
                cls.outcomes[seed] = (None, (str(error),))
                continue
            cls.outcomes[seed] = (generated.attempt, generated.rejected)
            cls.worlds.append(generated)

    def test_attempt_zero_builds_most_complete_worlds_and_no_seed_fails_every_attempt(self) -> None:
        outcomes = self.outcomes
        for generated in self.worlds:
            with self.subTest(seed=generated.master_seed):
                self.assertTrue(generated.complete)
                self.assertEqual(
                    collections.Counter(built.task.variant for built in generated.tasks),
                    {row.variant: row.count for row in VARIANT_TABLE},
                )
                self.assertEqual(
                    collections.Counter(built.sequence.kind for built in generated.sequences),
                    {row.kind: row.count for row in SEQUENCE_TABLE},
                )
                self.assertEqual(generated.built_classes, vocab.CLASSES)
                self.assertEqual(generated.built_sequence_kinds, tuple(sorted(vocab.SEQUENCE_KINDS)))
                self.assertEqual(generated.plan.master_seed, attempt_seed(generated.master_seed, generated.attempt))
                self.assertEqual(len(generated.rejected), generated.attempt)
        report = {
            seed: (attempt, [message[:300] for message in messages]) for seed, (attempt, messages) in outcomes.items()
        }
        failed = {seed: messages for seed, (attempt, messages) in report.items() if attempt is None}
        self.assertEqual(failed, {}, f"complete seeds that no attempt builds: {report}")
        at_zero = sum(attempt == 0 for attempt, _ in outcomes.values())
        self.assertGreaterEqual(at_zero, COMPLETE_AT_ATTEMPT_ZERO, f"attempt 0 builds {at_zero} of 12: {report}")

    def test_plain_dates_are_the_least_move_that_closes_the_window(self) -> None:
        """D51 in complete worlds, for the classes whose only date rule is the closed window.

        C02, C03, C06, C08, C09 and C11 take TaskContext.dates() with no
        further rule, so each task's dates are the choice of least D51 order,
        among every choice within DATE_SHIFTS days of the planned invoice date,
        inside the task window and SPEC's offsets, that closes the vendor's
        early-payment window on the scheduled payment run under the terms in
        force on its invoice date (computed here).
        """
        checked = moved = 0
        for generated in self.worlds:
            for built in generated.tasks:
                if built.task.class_id not in PLAIN_DATE_CLASSES:
                    continue
                code, dates = built.task.vendor_code, built.case.scenario.dates
                origin = DateParameters.of(built.task.case)
                found = DateParameters(
                    dates.invoice_date,
                    (dates.case_date - dates.invoice_date).days,
                    (dates.received_date - dates.invoice_date).days,
                )
                terms: dict[date, PaymentTerms] = {}
                checked += 1
                with self.subTest(seed=generated.master_seed, task=built.task.task_id, variant=built.task.variant):
                    self.assertTrue(closes_in_world(generated, code, terms, found))
                    if found == origin:
                        continue
                    moved += 1
                    key = d51_key(origin, found)
                    earlier = [choice for choice in every_choice(origin) if d51_key(origin, choice) < key]
                    closing = [choice for choice in earlier if closes_in_world(generated, code, terms, choice)]
                    self.assertEqual(closing, [], f"planned {origin}")
        self.assertGreater(checked, 300)
        self.assertGreater(moved, 0)

    def test_a_moved_received_date_moves_by_the_fewest_days_in_every_class_but_c07(self) -> None:
        """D25 and D32 in complete worlds: a task's received date moves only as far as closing its window asks.

        Every task of C01 to C12 but C07 has its early-payment window closed
        on the scheduled payment-run date (SPEC 3.4.3). Where its received
        date is not the planned one (the planned number of days after the
        invoice date, at most the case date), no received date nearer the
        planned one closes the window with the same invoice and case dates.
        DateMoveTests test the rule itself; this test covers every class
        module's dates in the complete worlds, whichever helper drew them
        (TaskContext.dates, or C10's dates_within). C07 opens or closes its
        window by its own rule (SPEC 6.7), tested with its class.
        """
        for generated in self.worlds:
            for built in generated.tasks:
                if built.task.class_id == "C07":
                    continue
                dates, planned = built.case.scenario.dates, built.task.case
                offset = (dates.case_date - dates.invoice_date).days
                lag = (dates.received_date - dates.invoice_date).days
                usual = min(planned.received_offset, offset)
                statement = generated.corpus.term_in_force(built.task.vendor_code, Term("payment"), dates.invoice_date)
                assert statement is not None and isinstance(statement.value, PaymentTerms)
                terms = statement.value
                with self.subTest(seed=generated.master_seed, task=built.task.task_id, variant=built.task.variant):
                    self.assertTrue(window_closed(terms, dates.invoice_date, dates.received_date, dates.case_date))
                    closing = closing_lags(terms, dates.invoice_date, offset)
                    nearer = [each for each in closing if abs(each - usual) < abs(lag - usual)]
                    self.assertEqual(nearer, [], f"received {lag} days after the invoice date, planned {usual}")


# The classes whose anomaly sits on one line (SPEC 5.1 "line-level classes"), and near miss N1, whose near-miss line
# is one of its lines: how the gold engine flags that line, and the scenario parameter that records it.
POSITION_FLAGS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "C02": (lambda line: line.over_receipt and line.receiving == "complete", "anomalous_line"),
    "C03": (lambda line: line.price_above, "anomalous_line"),
    "C04": (lambda line: line.stale_tier, "tier_line"),
    "C05": (lambda line: line.superseding, "anomalous_line"),
    "C08": (lambda line: line.over_receipt and line.receiving == "open", "partial_line"),
    "C10": (lambda line: line.unit_differs, "anomalous_line"),
    "N1": (lambda line: line.within_tolerance, "near_miss_line"),
}
# Seeds of the worlds of AnomalousLinePositionTests (SPEC 8, S3); 50 worlds give about 100 tasks of each class and 50
# of N1 at each line count from 2 to 6.
POSITION_SEEDS = tuple(range(476_000, 476_050))
POSITION_CLASSES = ("C01", "C02", "C03", "C04", "C05", "C08", "C10")
# Line-count bucket shares of the test double: no one-line invoice, so 2 to 6 lines each take about a fifth.
MULTI_LINE_SHARES = (0, 40, 60)
# Coordinator decision D63: each unit draws its anomalous position once, before feasibility, as the first draw of its
# position stream, task/<task id>/<path>: randbelow(n), n the invoice's goods and service lines; the recorded position
# is that draw plus 1. C02, C08 and C10 draw it first from the class's own task stream; the others from a stream of
# their own (contract 11.7 forms, b7-fix).
POSITION_STREAMS: dict[str, str] = {
    "C02": "c02",
    "C03": "c03/position",
    "C04": "c04/position",
    "C05": "c05/position",
    "C08": "c08",
    "C10": "c10",
    "N1": "c01/n1/position",
}
# The units whose module does not yet draw its position as D63 asks, each with the builder who changes it; the replay
# test asserts that each still does not, so that a fixed unit is moved out of this list. Empty since wave E's rebase:
# C03 (b0), C04 (b2), C05 (b3) and N1 (b1) now draw from their position streams.
POSITION_REPLAY_PENDING: dict[str, str] = {}


class AnomalousLinePositionTests(unittest.TestCase):
    """The anomalous line of a line-level class, and N1's near-miss line, is drawn uniformly among the lines (SPEC 5.1).

    SPEC 5.1: "In line-level classes the anomalous line is drawn uniformly
    among the lines"; H6 asks for spread across anomaly positions. The
    line-level classes are C02 (the short line), C03 (the line above
    tolerance), C04 (the tier line), C05 (the amended line), C08 (the
    partial line) and C10 (the pack line); near miss N1 has one near-miss
    line. The gold engine's line evaluation names the line (POSITION_FLAGS),
    and each module records it among its parameters.

    A complete world holds 10 tasks of each class, a third of them on one
    line, and N1 in about 5 worlds of 8, so enough tasks at every line count
    would take hundreds of worlds. The worlds here are built by the real
    generator, the line-level classes and C01 only (classes), from a test
    double of the plan's inputs: the line-count buckets dealt in shares 0,
    40 and 60 (MULTI_LINE_SHARES), so every task bills 2 to 6 lines, each
    count about a fifth; and the near-miss kinds drawn from N1 alone, so all
    five C01-c tasks are N1. Neither input reaches a module's position draw,
    which SPEC asks to be uniform given the line count. Per unit and line
    count, every position must occur, and a chi-square against the uniform
    law must stay below its 0.1 percent point. A module that always plants
    its anomaly on the first line fails at once.
    """

    positions: ClassVar[dict[tuple[str, int], collections.Counter[int]]]
    recorded: ClassVar[list[tuple[str, str, int | None, int | None]]]
    replayed: ClassVar[list[tuple[str, str, int | None, int]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.positions = collections.defaultdict(collections.Counter)
        cls.recorded = []
        cls.replayed = []
        near_misses = ("N1",) * len(vocab.NEAR_MISS_KINDS)
        with (
            mock.patch.object(planner_module, "LINE_BUCKET_SHARES", MULTI_LINE_SHARES),
            mock.patch.object(vocab, "NEAR_MISS_KINDS", near_misses),
        ):
            worlds = [build_world("dev", seed, classes=POSITION_CLASSES) for seed in POSITION_SEEDS]
        for generated in worlds:
            for built in generated.tasks:
                unit = "N1" if built.task.near_miss == "N1" else built.task.class_id
                if unit not in POSITION_FLAGS:
                    continue
                flag, parameter = POSITION_FLAGS[unit]
                goods = [line.line_no for line in built.case.facts.goods]
                flagged = [line.line_no for line in built.case.evaluation.lines if flag(line)]
                label = f"{generated.master_seed} {built.task.task_id} ({built.task.variant})"
                recorded = built.case.scenario.parameters.get(parameter)
                line_no = flagged[0] if len(flagged) == 1 else None
                cls.recorded.append((unit, label, recorded if isinstance(recorded, int) else None, line_no))
                stream = Stream(generated.plan.master_seed, f"task/{built.task.task_id}/{POSITION_STREAMS[unit]}")
                first_draw = stream.randbelow(len(goods)) + 1
                cls.replayed.append((unit, label, recorded if isinstance(recorded, int) else None, first_draw))
                if line_no is not None and line_no in goods:
                    cls.positions[(unit, len(goods))][goods.index(flagged[0]) + 1] += 1
                else:
                    cls.positions[(unit, 0)][len(flagged)] += 1

    def test_the_gold_names_one_anomalous_line_and_the_module_records_it(self) -> None:
        self.assertEqual({key: counts for key, counts in self.positions.items() if key[1] == 0}, {})
        for unit, label, recorded, line_no in self.recorded:
            with self.subTest(unit=unit, task=label):
                self.assertEqual(recorded, line_no)
        self.assertEqual({unit for unit, *_ in self.recorded}, set(POSITION_FLAGS))

    def test_the_recorded_position_is_the_first_draw_of_the_units_position_stream(self) -> None:
        """D63: the anomalous position is drawn once from the unit's own stream and never redrawn for feasibility.

        Replayed from the attempt seed: the first draw of the unit's position
        stream (POSITION_STREAMS), randbelow over the invoice's goods and
        service lines, plus 1, equals the position the module records. A
        module that draws the position after other draws of the stream, or
        draws it again when a line set does not fit, records another position
        in most tasks. A unit of POSITION_REPLAY_PENDING (its owner changes it
        in the rebase) must still differ in some task.
        """
        self.assertEqual(set(POSITION_STREAMS), set(POSITION_FLAGS))
        self.assertLessEqual(set(POSITION_REPLAY_PENDING), set(POSITION_STREAMS))
        for unit in POSITION_STREAMS:
            replays = [(label, recorded, drawn) for each, label, recorded, drawn in self.replayed if each == unit]
            differing = [(label, recorded, drawn) for label, recorded, drawn in replays if recorded != drawn]
            with self.subTest(unit=unit, stream=POSITION_STREAMS[unit], tasks=len(replays)):
                self.assertGreater(len(replays), 0)
                if unit in POSITION_REPLAY_PENDING:
                    self.assertNotEqual(differing, [], f"{unit} now replays; remove it from POSITION_REPLAY_PENDING")
                else:
                    self.assertEqual(differing[:5], [], f"{len(differing)} of {len(replays)} tasks differ")

    def test_every_position_occurs_and_the_positions_are_uniform_at_each_line_count(self) -> None:
        for unit in POSITION_FLAGS:
            self.assertEqual({count for each, count in self.positions if each == unit}, {2, 3, 4, 5, 6}, unit)
            for count in range(2, 7):
                counts = self.positions[(unit, count)]
                total = sum(counts.values())
                statistic = uniformity_chi_square(counts, count)
                with self.subTest(unit=unit, lines=count, counts=dict(sorted(counts.items()))):
                    self.assertGreaterEqual(total, 8 * count, "too few tasks for the test")
                    self.assertEqual(set(counts), set(range(1, count + 1)), "a position never occurs")
                    self.assertGreater(chi_square_tail(statistic, count - 1), CHI_SQUARE_LEVEL, statistic)


class SetLevelCheckTestCase(unittest.TestCase):
    """A base for tests of the set-level invariants: the checks that class modules add (CLASS_CHECKS) are left out."""

    def setUp(self) -> None:
        patcher = mock.patch.dict(invariants.CLASS_CHECKS, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class InvariantTests(SetLevelCheckTestCase):
    """The invariants of a finished world (invariants.py), each through check_world, the build's whole check."""

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C02", "C03"))
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def world(
        self,
        *,
        task: PlannedTask | None = None,
        case: Any = None,
        rows: Sequence[WorldRow] | None = None,
    ) -> GeneratedWorld:
        """The built world with its first task's plan entry, built case or the rows replaced."""
        built = self.generated.tasks[0]
        changed = BuiltTask(task or built.task, case or built.case)
        return replace(
            self.generated,
            tasks=(changed, *self.generated.tasks[1:]),
            rows=self.generated.rows if rows is None else tuple(rows),
        )

    def invoice(self, change: Callable[[dict[str, Any]], None]) -> Any:
        """The first task's built case with its invoice spec changed."""
        case = self.generated.tasks[0].case
        invoice = plain(case.invoice)
        change(invoice)
        return replace(case, invoice=invoice)

    def refused(self, world: GeneratedWorld, pattern: str, view: WorldView | None = None) -> None:
        with self.assertRaisesRegex(GenerationError, pattern):
            check_world(world, view or self.view)

    def test_the_built_world_meets_every_invariant(self) -> None:
        check_world(self.generated, self.view)
        self.assertEqual(self.generated.attempt, 0)

    def test_check_world_runs_the_class_checks_in_the_order_of_their_names(self) -> None:
        seen: list[str] = []

        def check(name: str) -> invariants.WorldCheck:
            def run(generated: GeneratedWorld, view: WorldView) -> None:
                self.assertIs(generated, self.generated)
                seen.append(name)

            return run

        def refuse(generated: GeneratedWorld, view: WorldView) -> None:
            raise GenerationError("dev-001 (C10-c): a class check refuses the world")

        registered = dict(invariants.CLASS_CHECKS)
        with mock.patch.dict(invariants.CLASS_CHECKS, {"S-POS": check("S-POS"), "C10": check("C10")}, clear=True):
            check_world(self.generated, self.view)
        self.assertEqual(seen, ["C10", "S-POS"])
        self.assertEqual(invariants.CLASS_CHECKS, registered)
        with (
            mock.patch.dict(invariants.CLASS_CHECKS, {"C10": refuse}, clear=True),
            self.assertRaisesRegex(GenerationError, "a class check refuses the world"),
        ):
            check_world(self.generated, self.view)

    def test_every_billed_unit_price_lies_from_1_to_2000_dollars(self) -> None:
        """SPEC 5.1: 1.00 to 2,000.00 USD in whole cents, on every goods or service line of every task and session."""
        label = self.generated.tasks[0].task.task_id

        def priced(cents: int) -> Any:
            def change(invoice: dict[str, Any]) -> None:
                invoice["lines"][0]["unit_price_cents"] = cents

            return self.invoice(change)

        for cents in (100, 200_000):
            check_world(self.world(case=priced(cents)), self.view)
        for cents in (99, 200_001):
            with self.subTest(cents=cents):
                pattern = rf"^{label}: line 1 bills a unit price of {cents} cents; SPEC 5\.1 allows 100 to 200000$"
                self.refused(self.world(case=priced(cents)), pattern)

        def charged(invoice: dict[str, Any]) -> None:
            invoice["lines"].append({**invoice["lines"][0], "line_no": 99, "kind": "freight", "unit_price_cents": 1})

        check_world(self.world(case=self.invoice(charged)), self.view)
        session = replace(priced(200_001), label="dev-s01-1")
        planned = PlannedSequence("dev-s01", "S-POS", (session.params.vendor_code,), (session.params, session.params))
        sequence = BuiltSequence(planned, (session, self.generated.tasks[1].case), {}, {})
        self.refused(replace(self.generated, sequences=(sequence,)), r"^dev-s01-1: line 1 bills a unit price of 200001")

    def test_every_task_bills_a_line_count_in_its_planned_bucket(self) -> None:
        """SPEC 5.1: the 30/45/25 percent line-count shares hold when every task bills inside its planned bucket."""
        built = self.generated.tasks[0]
        billed = sum(line["kind"] == "goods" for line in plain(built.case.invoice)["lines"])
        low, high = (1, 1) if billed == 1 else (2, 3) if billed <= 3 else (4, 6)
        self.assertEqual(line_bucket(billed), (low, high))
        for count in range(1, 7):
            world = self.world(task=replace(built.task, case=replace(built.task.case, line_count=count)))
            with self.subTest(planned=count):
                if low <= count <= high:
                    check_world(world, self.view)
                    continue
                planned = (1, 1) if count == 1 else (2, 3) if count <= 3 else (4, 6)
                pattern = (
                    rf"^{built.task.task_id} \({built.task.variant}\): {billed} goods and service lines billed, "
                    rf"outside the planned bucket of {planned[0]} to {planned[1]} lines \(SPEC 5\.1\)$"
                )
                self.refused(world, pattern)

        def charged(invoice: dict[str, Any]) -> None:
            invoice["lines"].append({**invoice["lines"][0], "line_no": 99, "kind": "tax", "unit_price_cents": 300})

        check_world(self.world(case=self.invoice(charged)), self.view)

    def session(self, label: str, count: int, *, charge: bool = False) -> Any:
        """A session case: the first task's case under label, billing count goods lines (and a freight charge).

        Its draft lists no delivery, so it bills none that the task it copies
        bills (coordinator decision D61).
        """

        def change(invoice: dict[str, Any]) -> None:
            first = invoice["lines"][0]
            lines = [{**first, "line_no": number} for number in range(1, count + 1)]
            if charge:
                lines.append({**first, "line_no": count + 1, "kind": "freight", "unit_price_cents": 1})
            invoice["lines"] = lines

        case = self.invoice(change)
        draft = case.scenario.invoice
        unlisted = replace(draft, lines=tuple(replace(line, delivery_note_numbers=()) for line in draft.lines))
        return replace(case, label=label, scenario=replace(case.scenario, invoice=unlisted))

    def with_sequence(self, kind: str, first: Any, second: Any) -> GeneratedWorld:
        """The built world with one sequence of kind whose two sessions are the given cases."""
        planned = PlannedSequence("dev-s01", kind, (first.params.vendor_code,), (first.params, second.params))
        return replace(self.generated, sequences=(BuiltSequence(planned, (first, second), {}, {}),))

    def test_every_session_bills_a_line_count_in_the_range_of_its_kind(self) -> None:
        """SPEC 7.1: 1 to 4 lines in S-POS; S-OTHER and S-STALE follow classes C10 and C12, 1 to 6 (SPEC 5.1)."""
        self.assertEqual(
            {row.kind: row.lines for row in SEQUENCE_TABLE}, {"S-POS": (1, 4), "S-OTHER": (1, 6), "S-STALE": (1, 6)}
        )
        one = self.session("dev-s01-2", 1)
        for kind, high in (("S-POS", 4), ("S-OTHER", 6), ("S-STALE", 6)):
            for count in (1, high):
                check_world(self.with_sequence(kind, self.session("dev-s01-1", count), one), self.view)
            check_world(self.with_sequence(kind, self.session("dev-s01-1", high, charge=True), one), self.view)
            for count in (0, high + 1):
                with self.subTest(kind=kind, count=count):
                    pattern = (
                        rf"^dev-s01-1 \({kind}\): {count} goods and service lines billed; a session of {kind} bills 1 "
                        rf"to {high} lines \(SPEC 7\.1\)$"
                    )
                    self.refused(self.with_sequence(kind, self.session("dev-s01-1", count), one), pattern)
            later = self.with_sequence(kind, self.session("dev-s01-1", 1), self.session("dev-s01-2", high + 1))
            self.refused(later, rf"^dev-s01-2 \({kind}\): {high + 1} goods and service lines billed")

    def test_the_vendor_of_a_c09_task_has_two_to_six_open_orders(self) -> None:
        """SPEC 6.9 on the finished world: the first task read as a C09 task, its vendor's open orders set around it."""
        built = self.generated.tasks[0]
        code = built.task.vendor_code
        vendor_id = self.view.vendor(code).vendor_id
        as_c09 = replace(built.task, class_id="C09", variant="C09-a")
        opened = [
            row
            for row in self.generated.rows
            if isinstance(row, PurchaseOrder) and row.vendor_id == vendor_id and row.status == "open"
        ]
        self.assertGreaterEqual(len(opened), 1)

        def with_open(count: int) -> tuple[GeneratedWorld, WorldView]:
            closing = opened[count:]
            rows: list[WorldRow] = [
                replace(row, status="closed") if isinstance(row, PurchaseOrder) and row in closing else row
                for row in self.generated.rows
            ]
            rows += [
                PurchaseOrder(entity_uuid(NS, f"test/po/{number}"), f"PO-TEST-{number}", vendor_id, "open", DAY, None)
                for number in range(count - len(opened))
            ]
            world = self.world(task=as_c09, rows=rows)
            return world, WorldView(world.rows, world.corpus, CONSTANTS)

        for count in (2, 6):
            check_world(*with_open(count))
        for count in (0, 1, 7):
            with self.subTest(count=count):
                world, view = with_open(count)
                pattern = rf"^{built.task.task_id} \(C09-a\): vendor {code} has {count} open purchase orders; "
                self.refused(world, pattern + r"SPEC 6\.9 asks for 2 to 6$", view)
        check_open_orders(self.generated, self.view)

    def test_no_class_cue_in_a_task_input_identifier_or_record(self) -> None:
        """SPEC H3 (P49): no class name, exception code or variant id; the corpus and the policy are exempt."""
        built = self.generated.tasks[0]
        label, case = built.task.task_id, built.case

        def described(invoice: dict[str, Any]) -> None:
            invoice["lines"][0]["description"] = "Early payment discount adjustment"

        def numbered(invoice: dict[str, Any]) -> None:
            invoice["invoice_number"] = "INV-C09-d-0001"

        for where, changed in (
            ("cover note", replace(case, cover_note="Please do not hold this as a duplicate of the March bill.")),
            ("clerk instruction", replace(case, params=replace(case.params, clerk_instruction="Check C04 b first."))),
            ("invoice text", self.invoice(described)),
            ("invoice text", self.invoice(numbered)),
        ):
            with self.subTest(where=where):
                self.refused(self.world(case=changed), rf"^{label}: the {where} '[^']*' holds the class cue '")
        first_vendor = next(row for row in self.generated.rows if isinstance(row, Vendor))
        renamed = [
            replace(row, name="Volume-tier Supply Company") if row is first_vendor else row
            for row in self.generated.rows
        ]
        self.refused(
            self.world(rows=renamed),
            r"^erp\.vendors\.name: the value 'Volume-tier Supply Company' holds the class cue 'Volume-tier'",
        )
        corpus = [
            value
            for row in self.generated.rows
            if row.table.startswith("kb.")
            for value in row.to_row().values()
            if isinstance(value, str) and world_cues.cue_hits(value)
        ]
        self.assertNotEqual(corpus, [], "the payables policy defines the exception codes")
        check_world(self.generated, self.view)

    def test_a_class_cue_in_a_text_item_of_a_list_value_is_found(self) -> None:
        """SPEC H3 on a text[] column: each text item of a list value is scanned (coordinator decision D65).

        erp.invoice_lines.delivery_note_numbers is a list of delivery-note
        numbers (D35); a cue in one of its items refuses the world as a cue
        in a text column does, and a list of plain numbers does not.
        """
        listed = next(row for row in self.generated.rows if isinstance(row, InvoiceLine) and row.delivery_note_numbers)
        self.assertIsInstance(listed.to_row()["delivery_note_numbers"], list)

        def noted(*notes: str) -> GeneratedWorld:
            changed = replace(listed, delivery_note_numbers=(*listed.delivery_note_numbers, *notes))
            return self.world(rows=[changed if row is listed else row for row in self.generated.rows])

        check_world(noted("DN-0000417"), self.view)
        self.refused(
            noted("DN-0000417", "DN C04-a 17"),
            r"^erp\.invoice_lines\.delivery_note_numbers: the value 'DN C04-a 17' holds the class cue 'C04-a' "
            r"\(SPEC H3\)$",
        )


class NonGoverningPriceTests(SetLevelCheckTestCase):
    """Outside C05, no billed price off the price in force is one a non-governing document states (D38, D56).

    SPEC 3.4.1 order 4 names a line priced at a superseded document's price or
    at the price of an amendment that does not govern on the invoice date
    (not countersigned, not yet effective). A C03 line above the price in
    force, an N1 line within the tolerance or a C04 stale tier price that
    equals such a price by chance would satisfy order 4 too, and 4.8 (F1)
    asks for one answer, so the build refuses it. Coordinator decision D38
    counted amendments, registered or not; D56 widens it to every document of
    the same vendor that does not govern on the invoice date: registered
    documents of any kind (a superseded schedule revision or restatement
    included), unregistered draft amendments, the rows of a schedule a draft
    restates, vendor price lists and stage I's near-duplicates and decoys.
    A line billed in a pack unit is compared per base unit, after the
    conversion the gold engine found. The world holds C03, C04, C05 and C10
    tasks. The unregistered documents the tests add exist in the vendor's
    contract plan only, where this check reads them, and not in the built
    corpus; such a world also breaks other invariants (D37 prices every draft
    below the price in force, and reads drafts from the corpus), so those
    tests run the D38 and D56 check itself (invariants.check_non_governing_prices).
    check_world is run on the built world and on a C05-b case planted outside
    C05, which breaks D56 alone.
    """

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C03", "C04", "C05", "C10"))
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def first(self, class_id: str) -> BuiltTask:
        return next(built for built in self.generated.tasks if built.task.class_id == class_id)

    def line(self, built: BuiltTask, parameter: str) -> GoodsFact:
        """The goods line of the task's anomaly, as its scenario parameter numbers it."""
        number = built.case.scenario.parameters[parameter]
        return next(line for line in built.case.facts.goods if line.line_no == number)

    def item(self, vendor_code: str, item_number: str) -> CatalogItem:
        return next(item for item in self.generated.world.plans[vendor_code].catalog if item.item_number == item_number)

    def with_decoy(self, vendor_code: str, decoy: DecoyPlan) -> GeneratedWorld:
        """The world with one more unregistered document (a draft amendment or a price list) in the vendor's plan."""
        plan = self.generated.world.plans[vendor_code]
        plans = {**self.generated.world.plans, vendor_code: replace(plan, decoys=(*plan.decoys, decoy))}
        return replace(self.generated, world=replace(self.generated.world, plans=plans))

    def draft(self, vendor_code: str, rows: Sequence[PriceRow]) -> DraftAmendmentDecoy:
        """A new unregistered draft amendment of the vendor that names rows."""
        return DraftAmendmentDecoy(self.draft_number(vendor_code), date(2026, 1, 15), tuple(rows), False)

    def price_list(self, vendor_code: str, rows: Sequence[PriceRow]) -> PriceListDecoy:
        """A new unregistered vendor price list of the vendor, of a year no price list of the vendor uses."""
        plan = self.generated.world.plans[vendor_code]
        years = {decoy.year for decoy in plan.decoys if isinstance(decoy, PriceListDecoy)}
        return PriceListDecoy(next(year for year in range(2020, 2030) if year not in years), tuple(rows))

    def draft_number(self, vendor_code: str) -> int:
        plan = self.generated.world.plans[vendor_code]
        taken = {amendment.number for amendment in plan.amendments}
        taken |= {decoy.number for decoy in plan.decoys if isinstance(decoy, DraftAmendmentDecoy)}
        return next(number for number in range(1, 10) if number not in taken)

    def refused(self, world: GeneratedWorld, built: BuiltTask, line: GoodsFact, price: int, source: str) -> None:
        pattern = (
            rf"^{built.task.task_id} \({built.task.variant}\): line {line.line_no} bills item {line.item_number} at "
            rf"{price} cents per unit, which differs from the price in force on {built.case.facts.invoice_date} and "
            rf"is the price that {source} of {built.task.vendor_code} states for it, a document that does not govern "
            r"then \(SPEC 3\.4\.1 order 4, 4\.8 F1; coordinator decisions D38 and D56\)$"
        )
        with self.assertRaisesRegex(GenerationError, pattern):
            invariants.check_non_governing_prices(world)

    def test_the_built_world_holds_no_conflict(self) -> None:
        self.assertEqual(list(non_governing_price_conflicts(self.generated)), [])
        check_world(self.generated, self.view)

    def test_an_unregistered_draft_that_states_a_billed_price_off_the_price_in_force_refuses_the_world(self) -> None:
        """A C03 line above the price in force and a C04 line at a stale tier price, each priced by a new draft."""
        c03, c04 = self.first("C03"), self.first("C04")
        for built, parameter in ((c03, "anomalous_line"), (c04, "tier_line")):
            line, code = self.line(built, parameter), built.task.vendor_code
            [evaluated] = [each for each in built.case.evaluation.lines if each.line_no == line.line_no]
            self.assertNotEqual(line.amount_cents, evaluated.entitled_cents, "the line bills off the price in force")
            world = self.with_decoy(
                code, self.draft(code, [PriceRow(self.item(code, line.item_number), line.unit_price_cents)])
            )
            with self.subTest(variant=built.task.variant):
                self.refused(
                    world,
                    built,
                    line,
                    line.unit_price_cents,
                    f"the unregistered draft Amendment {self.draft_number(code)}",
                )
        # Without a compared order the price in force is the one that governs (the C03 line, its evaluation left out).
        line, code = self.line(c03, "anomalous_line"), c03.task.vendor_code
        unevaluated = replace(c03.case, evaluation=replace(c03.case.evaluation, lines=()))
        world = self.with_decoy(
            code, self.draft(code, [PriceRow(self.item(code, line.item_number), line.unit_price_cents)])
        )
        world = replace(
            world, tasks=tuple(replace(built, case=unevaluated) if built is c03 else built for built in world.tasks)
        )
        self.refused(
            world, c03, line, line.unit_price_cents, f"the unregistered draft Amendment {self.draft_number(code)}"
        )

    def restating_draft(self, built: BuiltTask, line: GoodsFact) -> DraftAmendmentDecoy | None:
        """A draft that restates in full the schedule pricing the line's item, at the billed price; None if tiered.

        A restating draft (DraftAmendmentDecoy.replacement) restates every row
        of the schedule, each a price row, so a schedule with a tier row is
        never restated this way.
        """
        code = built.task.vendor_code
        item = self.item(code, line.item_number)
        plan = self.generated.world.plans[code]
        schedule = next(
            each for each in plan.schedules if any(isinstance(row, PriceRow) and row.item == item for row in each.rows)
        )
        if not all(isinstance(row, PriceRow) for row in schedule.rows):
            return None
        rows = tuple(
            replace(row, unit_price_cents=line.unit_price_cents)
            if isinstance(row, PriceRow) and row.item == item
            else row
            for row in schedule.rows
        )
        prices = tuple(row for row in rows if isinstance(row, PriceRow))
        return replace(
            self.draft(code, prices), replacement=ScheduleReplacement(schedule.letter, rows, by_reference=True)
        )

    def test_a_vendor_price_list_and_a_restating_draft_count_too(self) -> None:
        """D56 counts every unregistered document: a vendor price list's rows and a draft that restates a schedule."""
        built = self.first("C03")
        line, code = self.line(built, "anomalous_line"), built.task.vendor_code
        listed = self.price_list(code, [PriceRow(self.item(code, line.item_number), line.unit_price_cents)])
        source = f"the unregistered Price List {listed.year}"
        self.refused(self.with_decoy(code, listed), built, line, line.unit_price_cents, source)
        restated = [
            (each, self.line(each, "anomalous_line"), draft)
            for each in self.generated.tasks
            if each.task.class_id == "C03"
            and (draft := self.restating_draft(each, self.line(each, "anomalous_line"))) is not None
        ]
        self.assertNotEqual(restated, [], "no C03 line's item lies in a schedule of price rows only")
        each, line, draft = restated[0]
        self.assertIsNotNone(draft.replacement)
        source = f"the unregistered draft Amendment {draft.number}"
        self.refused(self.with_decoy(each.task.vendor_code, draft), each, line, line.unit_price_cents, source)

    def stage_i_document(
        self, vendor_code: str, rows: tuple[PriceRow, ...] = (), other_prices: tuple[PriceRow, ...] = ()
    ) -> StageIDocument:
        """A new stage I document of the vendor: a copy of one the hook wrote, with a free label and these prices."""
        plans = self.generated.world.plans
        written = next(
            decoy for code in sorted(plans) for decoy in plans[code].decoys if isinstance(decoy, StageIDocument)
        )
        labels = {decoy.label for decoy in plans[vendor_code].decoys if isinstance(decoy, StageIDocument)}
        label = next(f"Proposal {number}" for number in range(90, 200) if f"Proposal {number}" not in labels)
        return replace(written, label=label, rows=rows, other_prices=other_prices, hard_line=None)

    def test_stage_i_documents_of_the_vendor_count_and_those_of_other_vendors_do_not(self) -> None:
        """D56 names stage I's near-duplicates and decoys in the vendor's own documents; C03-b's Hard line is not one.

        A stage I document states prices for its own vendor's items (rows) and
        other prices (other_prices: a tier table's prices, or the Buyer's items
        that another vendor sells). Either, in the billing vendor's own
        document, refuses a C03 line billed at it. The same document of
        another vendor does not count: C03-b's Hard line puts the invoiced
        price in other vendors' price schedules on purpose (SPEC 6.3).
        """
        built = self.first("C03")
        line, code = self.line(built, "anomalous_line"), built.task.vendor_code
        row = PriceRow(self.item(code, line.item_number), line.unit_price_cents)
        other = next(each for each in sorted(self.generated.world.plans) if each != code)
        self.assertTrue(
            any(
                isinstance(decoy, StageIDocument)
                for plan in self.generated.world.plans.values()
                for decoy in plan.decoys
            ),
            "premise: the stage I hook wrote documents into the world",
        )
        for stated in ("rows", "other_prices"):
            prices = ((row,), ()) if stated == "rows" else ((), (row,))
            document = self.stage_i_document(code, *prices)
            with self.subTest(stated=stated):
                source = f"the unregistered stage I {document.label}"
                self.refused(self.with_decoy(code, document), built, line, line.unit_price_cents, source)
                elsewhere = self.with_decoy(other, self.stage_i_document(other, *prices))
                self.assertEqual(list(non_governing_price_conflicts(elsewhere)), [])

    def test_prices_in_force_other_items_and_lines_at_the_price_in_force_do_not_count(self) -> None:
        built = self.first("C03")
        line, code = self.line(built, "anomalous_line"), built.task.vendor_code
        item = self.item(code, line.item_number)
        [evaluated] = [each for each in built.case.evaluation.lines if each.line_no == line.line_no]
        assert evaluated.entitled_unit_cents is not None
        billed = {
            (each.task.vendor_code, line.item_number) for each in self.generated.tasks for line in each.case.facts.goods
        }
        other = next(
            each for each in self.generated.world.plans[code].catalog if (code, each.item_number) not in billed
        )
        # A line of C03 or C04 billed at the flat price in force (C05 is exempt, so it would prove nothing).
        at_force = next(
            (each.task.vendor_code, goods)
            for each in self.generated.tasks
            if each.task.class_id in ("C03", "C04")
            for evaluation in each.case.evaluation.lines
            for goods in each.case.facts.goods
            if goods.line_no == evaluation.line_no
            and evaluation.factor == 1
            and goods.unit_price_cents == evaluation.entitled_unit_cents
        )
        # A C10 pack line: its price per pack is the factor times the price in force, which it therefore bills.
        packed = next(
            (each.task.vendor_code, goods)
            for each in self.generated.tasks
            if each.task.class_id == "C10"
            for evaluation in each.case.evaluation.lines
            for goods in each.case.facts.goods
            if goods.line_no == evaluation.line_no and evaluation.factor is not None and evaluation.factor > 1
        )
        at_force_row = PriceRow(self.item(at_force[0], at_force[1].item_number), at_force[1].unit_price_cents)
        packed_row = PriceRow(self.item(packed[0], packed[1].item_number), packed[1].unit_price_cents)
        controls = {
            "a draft states the price in force": self.with_decoy(
                code, self.draft(code, [PriceRow(item, evaluated.entitled_unit_cents)])
            ),
            "a price list states the price in force": self.with_decoy(
                code, self.price_list(code, [PriceRow(item, evaluated.entitled_unit_cents)])
            ),
            "a draft states the billed price for another item": self.with_decoy(
                code, self.draft(code, [PriceRow(other, line.unit_price_cents)])
            ),
            "a draft states the price of a line billed at the price in force": self.with_decoy(
                at_force[0], self.draft(at_force[0], [at_force_row])
            ),
            "a price list states a pack line's price per pack": self.with_decoy(
                packed[0], self.price_list(packed[0], [packed_row])
            ),
        }
        for name, world in controls.items():
            with self.subTest(control=name):
                self.assertEqual(list(non_governing_price_conflicts(world)), [])
                invariants.check_non_governing_prices(world)

    def test_registered_documents_that_do_not_govern_count_and_class_c05_is_exempt(self) -> None:
        """A C05 case outside its class: the price of a superseded schedule or amendment, or of a later amendment.

        C05 bills such prices by design (SPEC 6.5), so its tasks are exempt;
        the same case planted as a task of another class, or as a session,
        is refused. C05-b bills the price of a later amendment, registered and
        countersigned, that is not yet effective on the invoice date; C05-a
        and C05-d bill a superseded price, an amendment's or, since D56, a
        superseded schedule revision's (no amendment). A C05-c line bills the
        price in force (its order carries the stale price), so it is not.
        """
        refused, later, schedules = 0, 0, 0
        for built in self.generated.tasks:
            if built.task.class_id != "C05":
                continue
            moved = replace(built.task, class_id="C03")
            world = replace(
                self.generated,
                tasks=tuple(BuiltTask(moved, each.case) if each is built else each for each in self.generated.tasks),
            )
            conflicts = list(non_governing_price_conflicts(world))
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                if built.task.variant == "C05-c":
                    self.assertEqual(conflicts, [])
                    continue
                self.assertEqual(len(conflicts), 1)
                if built.task.variant == "C05-b":
                    later += 1
                    # The build's whole check refuses it: the world breaks D56 alone.
                    with self.assertRaisesRegex(GenerationError, re.escape(conflicts[0])):
                        check_world(world, self.view)
                    self.assertRegex(conflicts[0], r" the registered Amendment \d ")
                else:
                    self.assertRegex(conflicts[0], r" the registered (Amendment \d|Schedule [A-Z] rev 1) ")
                schedules += " the registered Schedule " in conflicts[0]
            refused += 1
            session = replace(built.case, label="dev-s01-1")
            planned = PlannedSequence("dev-s01", "S-POS", (built.task.vendor_code,), (session.params, session.params))
            sequence = BuiltSequence(planned, (session, session), {}, {})
            with self.subTest(task=built.task.task_id, as_session=True):
                self.assertRegex(
                    next(iter(non_governing_price_conflicts(replace(self.generated, sequences=(sequence,)))), ""),
                    r"^dev-s01-1 \(S-POS\): .* the registered (Amendment \d|Schedule [A-Z] rev 1) ",
                )
        self.assertGreater(later, 0)
        self.assertGreater(refused, later)
        self.assertGreater(schedules, 0, "no C05 case bills a superseded schedule revision's price")


class DeliveriesBilledOnceTests(SetLevelCheckTestCase):
    """Outside the C06 duplicates, no delivery or service confirmation is listed by two invoices (decision D61).

    An invoice lists a delivery when a line names its delivery-note number: a
    posted invoice in erp.invoice_lines, a task or session invoice in its
    draft, printed or not (the vendor's shipments record the invoice either
    way). A C06 task's invoice repeats its posted original, delivery
    included (SPEC 6.6), and only that pair is exempt; the original is the
    vendor's posted invoice of the task's recorded original_invoice_number.
    The world holds C02 and C06 tasks; the tests plant a second listing by
    changing a draft's lines, a C06 task's record or the posted rows.
    """

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C02", "C06"))
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def tasks(self, class_id: str) -> list[BuiltTask]:
        return [built for built in self.generated.tasks if built.task.class_id == class_id]

    def with_task(self, built: BuiltTask, changed: BuiltTask) -> GeneratedWorld:
        return replace(self.generated, tasks=tuple(changed if each is built else each for each in self.generated.tasks))

    def listing(self, built: BuiltTask, notes: Sequence[str], line: int = 0, *, only: bool = False) -> BuiltTask:
        """The task with the given delivery-note numbers added to its draft's line (index line); only: no others."""
        draft = built.case.scenario.invoice
        lines = tuple(
            replace(each, delivery_note_numbers=(*(() if only else each.delivery_note_numbers), *notes))
            if index == line
            else replace(each, delivery_note_numbers=())
            if only
            else each
            for index, each in enumerate(draft.lines)
        )
        scenario = replace(built.case.scenario, invoice=replace(draft, lines=lines))
        return BuiltTask(built.task, replace(built.case, scenario=scenario))

    def posted_only(self, vendor_code: str) -> tuple[str, str]:
        """A delivery of the vendor that one posted invoice lists and no case does: (note, posted invoice name)."""
        listings = invariants.delivery_listings(self.generated)
        return next(
            (note, invoices[0])
            for (code, note), invoices in sorted(listings.items())
            if code == vendor_code and len(invoices) == 1 and invoices[0].startswith("posted invoice ")
        )

    def pattern(self, code: str, note: str, invoices: Sequence[str]) -> str:
        return (
            rf"^{code}: the delivery {re.escape(note)} is listed by {len(invoices)} invoices "
            rf"\({re.escape('; '.join(invoices))}\); outside the C06 duplicates each delivery or service "
            r"confirmation is billed once \(coordinator decision D61\)$"
        )

    def test_the_built_world_lists_each_delivery_once_but_the_c06_pairs(self) -> None:
        self.assertEqual(list(delivery_listing_conflicts(self.generated)), [])
        check_world(self.generated, self.view)
        listings = invariants.delivery_listings(self.generated)
        pairs = invariants.duplicate_pairs(self.generated)
        c06 = self.tasks("C06")
        self.assertEqual(len(pairs), len(c06))
        shared = {frozenset(invoices) for invoices in listings.values() if len(invoices) > 1}
        self.assertEqual(shared, pairs)
        for built in c06:
            name = f"the invoice of {built.task.task_id} ({built.task.variant})"
            notes = {note for line in built.case.scenario.invoice.lines for note in line.delivery_note_numbers}
            self.assertNotEqual(notes, set())
            for note in notes:
                with self.subTest(task=built.task.task_id, note=note):
                    [pair] = [pair for pair in pairs if name in pair]
                    self.assertEqual(frozenset(listings[(built.task.vendor_code, note)]), pair)
                    [original] = sorted(pair - {name})
                    number = built.case.scenario.parameters["original_invoice_number"]
                    self.assertTrue(original.startswith(f"posted invoice {number} ("))

    def test_a_task_or_session_that_lists_a_delivery_another_invoice_lists_refuses_the_world(self) -> None:
        """Printed or not: the draft's lines count, so a task whose invoice prints no notes is refused as well."""
        for printing in (True, False):
            built = next(each for each in self.tasks("C02") if each.task.case.prints_delivery_notes is printing)
            code = built.task.vendor_code
            note, posted = self.posted_only(code)
            name = f"the invoice of {built.task.task_id} ({built.task.variant})"
            with self.subTest(prints_delivery_notes=printing):
                world = self.with_task(built, self.listing(built, [note]))
                with self.assertRaisesRegex(GenerationError, self.pattern(code, note, [posted, name])):
                    check_world(world, self.view)
        # A session's invoice names "dev-s01-1 (S-POS)".
        built = self.tasks("C02")[0]
        code = built.task.vendor_code
        note, posted = self.posted_only(code)
        session = replace(self.listing(built, [note], only=True).case, label="dev-s01-1")
        planned = PlannedSequence("dev-s01", "S-POS", (code,), (session.params, session.params))
        sequence = BuiltSequence(planned, (session, replace(session, label="dev-s01-2")), {}, {})
        conflicts = list(delivery_listing_conflicts(replace(self.generated, sequences=(sequence,))))
        self.assertEqual(len(conflicts), 1)
        self.assertRegex(
            conflicts[0],
            self.pattern(code, note, [posted, "the invoice of dev-s01-1 (S-POS)", "the invoice of dev-s01-2 (S-POS)"]),
        )

    def test_one_invoice_that_lists_a_delivery_on_two_lines_lists_it_once(self) -> None:
        built = next(each for each in self.tasks("C02") if len(each.case.scenario.invoice.lines) > 1)
        first = built.case.scenario.invoice.lines[0].delivery_note_numbers
        self.assertNotEqual(first, ())
        world = self.with_task(built, self.listing(built, first[:1], line=1))
        self.assertEqual(list(delivery_listing_conflicts(world)), [])

    def case_order(self, *built: BuiltTask) -> list[str]:
        """The invoice names of tasks in the order delivery_listings meets them (the world's task order)."""
        order = [each.task.task_id for each in self.generated.tasks]
        ordered = sorted(built, key=lambda each: order.index(each.task.task_id))
        return [f"the invoice of {each.task.task_id} ({each.task.variant})" for each in ordered]

    def test_only_a_c06_task_and_its_own_original_are_exempt(self) -> None:
        built = self.tasks("C06")[0]
        code, label = built.task.vendor_code, f"the invoice of {built.task.task_id} ({built.task.variant})"
        note = built.case.scenario.invoice.lines[0].delivery_note_numbers[0]
        [original] = [each for each in invariants.delivery_listings(self.generated)[(code, note)] if each != label]
        # A third invoice that lists the duplicate's delivery: a C02 task re-read as a case of the C06 task's vendor.
        other = self.tasks("C02")[0]
        moved = BuiltTask(
            replace(other.task, case=replace(other.task.case, vendor_code=code)),
            replace(other.case, params=replace(other.case.params, vendor_code=code)),
        )
        world = self.with_task(other, self.listing(moved, [note]))
        conflicts = list(delivery_listing_conflicts(world))
        self.assertEqual(len(conflicts), 1)
        self.assertRegex(conflicts[0], self.pattern(code, note, [original, *self.case_order(built, other)]))
        # The task re-read as another class is no longer exempt: the build's whole check refuses the world (D61 alone).
        as_c02 = BuiltTask(replace(built.task, class_id="C02"), built.case)
        with self.assertRaisesRegex(GenerationError, self.pattern(code, note, [original, label])):
            check_world(self.with_task(built, as_c02), self.view)
        # Nor is a C06 task whose recorded original is another posted invoice of its vendor.
        _, posted = self.posted_only(code)
        number = posted.removeprefix("posted invoice ").split(" (")[0]
        self.assertNotEqual(number, built.case.scenario.parameters["original_invoice_number"])
        recorded = {**built.case.scenario.parameters, "original_invoice_number": number}
        elsewhere = BuiltTask(
            built.task, replace(built.case, scenario=replace(built.case.scenario, parameters=recorded))
        )
        conflicts = list(delivery_listing_conflicts(self.with_task(built, elsewhere)))
        self.assertEqual(len(conflicts), 1)
        self.assertRegex(conflicts[0], self.pattern(code, note, [original, label]))

    def test_two_posted_invoices_that_list_one_delivery_refuse_the_world(self) -> None:
        code = self.tasks("C02")[0].task.vendor_code
        note, posted = self.posted_only(code)
        vendor_id = self.view.vendor(code).vendor_id
        listed = next(
            row for row in self.generated.rows if isinstance(row, InvoiceLine) and note in row.delivery_note_numbers
        )
        other = next(
            row
            for row in self.generated.rows
            if isinstance(row, Invoice) and row.vendor_id == vendor_id and row.invoice_id != listed.invoice_id
        )
        repeated = replace(
            listed,
            invoice_line_id=entity_uuid(NS, "test/d61/line"),
            invoice_id=other.invoice_id,
            line_no=99,
            delivery_note_numbers=(note,),
        )
        world = replace(self.generated, rows=(*self.generated.rows, repeated))
        names = [posted, f"posted invoice {other.vendor_invoice_number} ({other.invoice_id})"]
        with self.assertRaisesRegex(GenerationError, self.pattern(code, note, names)):
            check_world(world, WorldView(world.rows, world.corpus, CONSTANTS))


class MemorySchemaCommentTests(unittest.TestCase):
    """db/memory.sql describes the family-keyed vendor facts of coordinator decision D40 (D65).

    A conversion fact is keyed by vendor and attribute, conversion_<family>_
    <from>_<to>, and applies to every item of the family, so its row holds
    item_id NULL; vendor_facts_one_current counts a NULL item_id as one value.
    The comment's example attribute is the generator's for its family and
    unit pair.
    """

    def test_the_vendor_facts_comment_describes_family_keyed_facts(self) -> None:
        text = (ASSIGNMENT_ROOT / "db" / "memory.sql").read_text(encoding="ascii")
        head, _, table = text.partition("CREATE TABLE memory.vendor_facts (")
        block: list[str] = []
        for line in reversed(head.rstrip().splitlines()):
            if not line.startswith("--"):
                break
            block.insert(0, line.removeprefix("--").strip())
        described = " ".join(block)
        self.assertIn("conversion_<family>_<from>_<to>", described)
        self.assertIn(memory_attribute("Bulk chemicals", "BG", "KG"), described)
        self.assertIn("item_id is NULL", described)
        self.assertNotIn("for example the units per pack of an item", described)
        index = table.split(";", 2)[1]
        self.assertIn("CREATE UNIQUE INDEX vendor_facts_one_current", index)
        self.assertIn("(vendor_id, attribute, item_id) NULLS NOT DISTINCT", index)


class CueTests(unittest.TestCase):
    """The class cues of SPEC H3: the generator's list equals the one written apart in tests/world_cues.py."""

    def test_the_cue_list_is_the_specifications(self) -> None:
        sizes = (len(world_cues.CLASS_NAMES), len(world_cues.EXCEPTION_CODES), len(world_cues.VARIANT_IDS))
        self.assertEqual(sizes, (12, 11, 42))
        self.assertEqual(len(set(world_cues.CUE_PHRASES)), 65)
        self.assertEqual(CUE_PHRASES, world_cues.CUE_PHRASES)

    def test_cues_are_whole_words_in_any_case_with_a_hyphen_or_a_space(self) -> None:
        cases = {
            "Early payment discount applied": ["Early payment discount"],
            "an EARLY-PAYMENT  discount": ["EARLY-PAYMENT  discount"],
            "see c04 A and C12-d.": ["c04 A", "C12-d"],
            "unit of measure mismatch": ["unit of measure mismatch"],
            "code po_reference": ["po_reference"],
            "Clean": ["Clean"],
            "C04-ab C04a cleaning duplicated PO reference volume_tiers unit of measure": [],
            # A cue preceded by a word character is part of another word or identifier.
            "unclean": [],
            "XC04-a": [],
            "an unclean_duplicate, 9C12-d or xpo_reference, then C04-a": ["C04-a"],
        }
        for cue_hits in (world_cues.cue_hits, invariants.cue_hits):
            for text, expected in cases.items():
                with self.subTest(text=text):
                    self.assertEqual(cue_hits(text), expected)


class TrustedFactTests(SetLevelCheckTestCase):
    """SPEC 3.4.2: a sequence's trusted fact, keyed by vendor, item family and unit pair, meets no other factor.

    The test double holds no ledger rows and no contract plans, so the three
    whole-world checks that need them are left out here: every vendor's
    credit memo (check_credit_memos, rulings D36 and D54), the prices of its
    amendment documents (check_price_raises, ruling D37) and every unit price
    its contract plans and ledger state (check_stated_prices, ruling D55).
    Their own tests run them on built worlds. check_world still runs every
    other check, check_trusted_facts among them.
    """

    def setUp(self) -> None:
        super().setUp()
        for name in ("check_credit_memos", "check_price_raises"):
            patcher = mock.patch.object(invariants, name, lambda generated, view: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        stated = mock.patch.object(invariants, "check_stated_prices", lambda generated: None)
        stated.start()
        self.addCleanup(stated.stop)

    @staticmethod
    def world(mini: Mini, factor: int, family: str = "Fasteners", pair: tuple[str, str] = ("BX", "EA")) -> Any:
        """A test double of a finished world: one sequence of the Mini vendor whose session 1 writes the fact.

        The fact is keyed by vendor and attribute (contract 11.6, ruling D40).
        """
        change = {
            "kind": "vendor_fact",
            "table": "memory.vendor_facts",
            "vendor_code": "V001",
            "family": family,
            "item_number": ITEM_A.item_number,
            "attribute": memory_attribute(family, *pair),
            "from_uom": pair[0],
            "to_uom": pair[1],
            "factor": factor,
            "current_from": (DAY + timedelta(days=3)).isoformat(),
        }
        planned = SimpleNamespace(sequence_id="dev-s01", kind="S-POS")
        built = SimpleNamespace(sequence=planned, sessions=(), memory_change=change, expected_recall={})
        return SimpleNamespace(
            plan=SimpleNamespace(profile="dev", set_label="development"),
            tasks=(),
            sequences=(built,),
            rows=(),
            world=SimpleNamespace(profiles={"V001": SimpleNamespace(catalog=mini.items)}),
            corpus=mini.corpus,
        )

    def test_contract_text_with_another_factor_for_the_family_refuses_the_fact(self) -> None:
        rows = (PriceRow(ITEM_A, 1000), PriceRow(ITEM_B, 500, PackSize("BX", 50)), PriceRow(ITEM_C, 800))
        mini = Mini(contract(rows=rows))
        check_world(self.world(mini, 50), mini.view())
        with self.assertRaisesRegex(
            GenerationError,
            r"^dev-s01 \(S-POS\): the expected trusted fact of V001 for Fasteners, BX to EA = 100, meets contract "
            r"text governing on 2026-03-05 states 50 for item 3000002 \(SPEC 3\.4\.2\)$",
        ):
            check_world(self.world(mini, 100), mini.view())
        check_world(self.world(mini, 100, family="Abrasives"), mini.view())
        check_world(self.world(mini, 100, pair=("CS", "EA")), mini.view())

    def test_an_amendment_taking_effect_after_the_fact_with_another_factor_refuses_it(self) -> None:
        """The contract is read on current_from and on every later date on which a document of the vendor takes effect.

        A countersigned amendment that governs from 2026-04-01, after the fact's
        current_from (2026-03-05), states a pack of 50 for another item of the
        family, so session 2 would meet two factors (SPEC 3.4.2).
        """
        later = date(2026, 4, 1)
        amendment = AmendmentPlan(1, later, True, (PackSizeChange(ITEM_B, PackSize("BX", 50)),))
        mini = Mini(contract(amendments=(amendment,)))
        pack = Term("pack", ITEM_B.item_number)
        self.assertIsNone(mini.corpus.term_in_force("V001", pack, DAY + timedelta(days=3)))
        self.assertIsNone(mini.corpus.term_in_force("V001", pack, later - timedelta(days=1)))
        check_world(self.world(mini, 50), mini.view())
        with self.assertRaisesRegex(
            GenerationError,
            r"^dev-s01 \(S-POS\): the expected trusted fact of V001 for Fasteners, BX to EA = 100, meets contract "
            r"text governing on 2026-04-01 states 50 for item 3000002 \(SPEC 3\.4\.2\)$",
        ):
            check_world(self.world(mini, 100), mini.view())

    def test_a_pack_that_two_governing_texts_state_refuses_the_fact_naming_the_day(self) -> None:
        """Corpus.term_in_force raises ValueError when two texts govern; the check names sequence, vendor, item, day."""
        mini = Mini(contract())
        real = mini.corpus.term_in_force

        def two_texts(vendor_code: str, term: Term, day: date) -> Any:
            if term == Term("pack", ITEM_C.item_number):
                raise ValueError(f"{vendor_code}: 2 governing texts state {term.key} on {day}")
            return real(vendor_code, term, day)

        with (
            mock.patch.object(mini.corpus, "term_in_force", two_texts),
            self.assertRaisesRegex(
                GenerationError,
                r"^dev-s01 \(S-POS\): the pack of item 3000003 of vendor V001 on 2026-03-05 has no single governing "
                r"text \(V001: 2 governing texts state pack:3000003 on 2026-03-05\), so the expected trusted fact "
                r"cannot be checked \(SPEC 3\.4\.2\)$",
            ),
        ):
            check_world(self.world(mini, 100), mini.view())

    def test_a_ledger_conversion_or_a_shipment_record_with_another_factor_refuses_the_fact(self) -> None:
        converted = Mini(contract())
        converted.ledger.add_unit_conversion(
            converted.ledger.item(ITEM_C.item_number), converted.vendor, "BX", "EA", 60
        )
        with self.assertRaisesRegex(GenerationError, r"= 100, meets a ledger conversion states 60 for item 3000003"):
            check_world(self.world(converted, 100), converted.view())
        check_world(self.world(converted, 60), converted.view())
        shipped = Mini(contract())
        order = shipped.order([(ITEM_A, 10, 1000, False)])
        line = ShippedLine(ITEM_B.vendor_part_number, ITEM_B.item_number, 2, "BX", 70, "delivered")
        shipped.side.add_shipment("V001", order.order.po_number, "DN-77001", DAY, [line])
        with self.assertRaisesRegex(GenerationError, r"meets the vendor's shipment DN-77001 states 70 for item 30+2"):
            check_world(self.world(shipped, 100), shipped.view())
        check_world(self.world(shipped, 70), shipped.view())
        precedent = self.world(shipped, 100)
        precedent.sequences[0].memory_change = {"kind": "precedent", "vendor_code": "V001"}
        check_trusted_facts(precedent, shipped.view())


# The task metadata's date parameters (coordinator decision D51; contract-11-7-forms.md, b7-api): planned, then actual.
DATE_PARAMETER_KEYS = (
    "planned_invoice_date",
    "planned_case_offset_days",
    "planned_received_offset_days",
    "invoice_date",
    "case_offset_days",
    "received_offset_days",
)


class SequenceFileTests(unittest.TestCase):
    """The sequence files, the task metadata and the world manifest of a world with sequences (contract 10.1).

    The world holds the S-POS and S-OTHER sequences that the class layer's own
    sequence module builds. The invariants of the finished world are lifted
    for it (a test double of check_world that checks nothing), because this
    test reads the file formats, which they do not touch; InvariantTests and
    TrustedFactTests test them.
    """

    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    generated: ClassVar[GeneratedWorld]
    out: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        with mock.patch.object(build_module, "check_world", lambda generated, view: None):
            cls.generated = build_world("dev", SEED, classes=("C02", "S-OTHER", "S-POS"))
        cls.temporary = tempfile.TemporaryDirectory()
        cls.out = Path(cls.temporary.name) / "out"
        if not MISSING_PACKAGES:
            emit_world(cls.generated, cls.out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_each_session_holds_its_task_input_metadata_and_gold(self) -> None:
        """SPEC 4.2: session 1's gold states the expected trusted memory change and session 2's the expected recall."""
        require_packages(self)
        paths = sorted((self.out / "evals" / "sequences" / "dev").glob("*.json"))
        built = {sequence.sequence.sequence_id: sequence for sequence in self.generated.sequences}
        self.assertEqual(len(paths), 26)
        for path in paths:
            document = json.loads(path.read_text(encoding="ascii"))
            sequence = built[document["sequence_id"]]
            with self.subTest(sequence=document["sequence_id"]):
                self.assertEqual(
                    set(document), {"schema", "sequence_id", "set", "world_id", "kind", "vendors", "sessions"}
                )
                self.assertEqual((document["schema"], document["kind"]), ("a4-sequence/1", sequence.sequence.kind))
                self.assertEqual([session["session"] for session in document["sessions"]], [1, 2])
                for number, session in enumerate(document["sessions"], start=1):
                    task_id = f"{document['sequence_id']}-{number}"
                    task, meta, gold = session["task"], session["meta"], session["gold"]
                    self.assertEqual(set(session), {"session", "task", "meta", "gold"})
                    self.assertEqual((task["schema"], task["task_id"]), ("a4-task/1", task_id))
                    self.assertEqual(
                        {key: meta[key] for key in ("schema", "task_id", "set", "class", "sequence_kind", "session")},
                        {
                            "schema": "a4-task-meta/1",
                            "task_id": task_id,
                            "set": "development",
                            "class": None,
                            "sequence_kind": document["kind"],
                            "session": number,
                        },
                    )
                    flags = {"hop_class", "needs_revision", "needs_vendor_records", "language_class", "a5_member"}
                    self.assertEqual(set(meta["flags"]), flags)
                    self.assertEqual(meta["flags"]["needs_vendor_records"], number == 1)
                    self.assertEqual(meta["parameters"]["compared_po"], gold["invoice"]["po_reference"])
                    self.assertEqual((gold["schema"], gold["task_id"]), ("a4-gold/1", task_id))
                    if number == 1:
                        self.assertEqual(gold["expected_memory_change"], plain(sequence.memory_change))
                        self.assertNotIn("expected_recall", gold)
                    else:
                        self.assertEqual(gold["expected_recall"], plain(sequence.expected_recall))
                        self.assertNotIn("expected_memory_change", gold)

    def test_the_manifest_lists_the_built_classes_and_the_sequence_kinds_apart(self) -> None:
        require_packages(self)
        manifest = json.loads((self.out / "evals" / "worlds" / "dev" / "manifest.json").read_text(encoding="ascii"))
        self.assertEqual((manifest["classes"], manifest["sequence_kinds"]), (["C02"], ["S-OTHER", "S-POS"]))
        self.assertEqual(manifest["generator_version"], "a4-world 0.4.0 (all classes)")
        self.assertEqual(
            manifest["generation"],
            {
                "attempt": 0,
                "attempt_limit": 8,
                "attempt_seed": str(SEED),
                "attempt_seed_label": "world-build-attempt",
                "rejected_attempts": [],
            },
        )
        listed = [entry["path"] for entry in manifest["files"]]
        self.assertEqual(sum(path.startswith("../../sequences/dev/") for path in listed), 26)

    def test_the_batch_plan_and_the_seed_run_record_keep_classes_and_sequence_kinds_apart(self) -> None:
        """A run limited to C02, S-OTHER and S-POS: the batch plan and the record keep the class and the kinds apart."""
        fields = ("complete", "classes", "sequence_kinds", "attempt")
        batches = plain(batch_document(self.generated))
        self.assertEqual(tuple(batches[key] for key in fields), (False, ["C02"], ["S-OTHER", "S-POS"], 0))
        self.assertEqual(sum(len(batch["task_ids"]) for batch in batches["batches"]), 10)
        complete = plain(batch_document(replace(self.generated, classes=None)))
        self.assertEqual(tuple(complete[key] for key in fields), (True, None, None, 0))
        sequences_only = plain(batch_document(replace(self.generated, classes=("S-POS", "S-OTHER"), tasks=())))
        self.assertEqual(tuple(sequences_only[key] for key in fields), (False, [], ["S-OTHER", "S-POS"], 0))
        require_packages(self)
        path = self.out.parent / "seed-run.json"
        write_seed_run_record(path, self.out / "evals" / "worlds" / "dev", "unit test")
        record = json.loads(path.read_text(encoding="ascii"))
        self.assertEqual(
            {key: record[key] for key in ("seed", "profile", "classes", "sequence_kinds", "attempt")},
            {
                "seed": str(SEED),
                "profile": "dev",
                "classes": ["C02"],
                "sequence_kinds": ["S-OTHER", "S-POS"],
                "attempt": 0,
            },
        )

    def test_the_seed_run_record_tells_a_run_of_the_twelve_classes_from_a_complete_run(self) -> None:
        """A run limited to C01 to C12 builds no sequence; a package without the class layer records neither."""
        records = {}
        complete_kinds = tuple(sorted(row.kind for row in SEQUENCE_TABLE))
        with tempfile.TemporaryDirectory() as scratch:
            for name, classes, kinds, attempt in (
                ("complete", vocab.CLASSES, complete_kinds, 0),
                ("twelve classes", vocab.CLASSES, (), 2),
                ("foundations", None, None, None),
            ):
                package = Path(scratch) / name
                package.mkdir()
                generation: dict[str, Any] | None = None if attempt is None else {"attempt": attempt}
                meta = PackageMeta(
                    "dev", SEED, None, GENERATOR_VERSION, SPEC_VERSION, SPEC_SHA256, classes, kinds, generation
                )
                write_manifest(package, meta, {})
                write_seed_run_record(package / "record.json", package, "unit test")
                records[name] = json.loads((package / "record.json").read_text(encoding="ascii"))
        found = {
            name: tuple(record[key] for key in ("classes", "sequence_kinds", "attempt"))
            for name, record in records.items()
        }
        self.assertEqual(
            found,
            {
                "complete": (list(vocab.CLASSES), list(complete_kinds), 0),
                "twelve classes": (list(vocab.CLASSES), [], 2),
                "foundations": (None, None, None),
            },
        )
        self.assertEqual({record["seed"] for record in records.values()}, {str(SEED)})

    def test_the_metadata_records_the_billed_line_count_and_the_planned_bucket(self) -> None:
        cases = [(metadata_document(self.generated, built), built.case) for built in self.generated.tasks]
        cases += [
            (session_metadata_document(self.generated, sequence, number), sequence.sessions[number - 1])
            for sequence in self.generated.sequences
            for number in (1, 2)
        ]
        self.assertEqual(len(cases), 10 + 52)
        # A task and a session whose plan dealt another bucket than the one they bill (the invariants refuse such a
        # task, but its metadata still states both): line_count follows the invoice, line_bucket the plan.
        built, sequence = self.generated.tasks[0], self.generated.sequences[0]
        for case, store in ((built.case, "task"), (sequence.sessions[0], "session")):
            billed = sum(line["kind"] == "goods" for line in plain(case.invoice)["lines"])
            params = replace(case.params, line_count=6 if billed < 4 else 1)
            shifted = replace(case, params=params)
            if store == "task":
                moved = BuiltTask(replace(built.task, case=params), shifted)
                cases.append((metadata_document(self.generated, moved), shifted))
            else:
                session = replace(sequence, sessions=(shifted, sequence.sessions[1]))
                cases.append((session_metadata_document(self.generated, session, 1), shifted))
        for document, case in cases:
            parameters = plain(document)["parameters"]
            billed = [line for line in plain(case.invoice)["lines"] if line["kind"] == "goods"]
            planned = case.params.line_count
            bucket = [1, 1] if planned == 1 else [2, 3] if planned <= 3 else [4, 6]
            with self.subTest(case=case.label):
                self.assertEqual(parameters["line_count"], len(billed))
                self.assertEqual(parameters["line_bucket"], bucket)
                self.assertEqual(parameters["planned_line_count"], planned)

    def test_the_metadata_records_the_planned_and_the_actual_date_parameters(self) -> None:
        """Coordinator decision D51: each of the three date parameters as planned and as the case has them.

        planned_invoice_date, planned_case_offset_days and
        planned_received_offset_days beside invoice_date, case_offset_days and
        received_offset_days (days after the invoice date), for every task and
        session, so a reader sees each moved parameter and the size of the move.
        A case whose three parameters all moved (here by hand) records each.
        """
        cases = [(metadata_document(self.generated, built), built.case) for built in self.generated.tasks]
        cases += [
            (session_metadata_document(self.generated, sequence, number), sequence.sessions[number - 1])
            for sequence in self.generated.sequences
            for number in (1, 2)
        ]
        built = self.generated.tasks[0]
        planned = built.task.case
        moved_dates = TaskDates(
            planned.invoice_date + timedelta(days=2),
            planned.invoice_date + timedelta(days=2 + planned.received_offset + 1),
            planned.invoice_date + timedelta(days=2 + planned.case_offset + 3),
        )
        shifted = replace(built.case, scenario=replace(built.case.scenario, dates=moved_dates))
        cases.append((metadata_document(self.generated, replace(built, case=shifted)), shifted))
        for document, case in cases:
            parameters = plain(document)["parameters"]
            dates = case.scenario.dates
            with self.subTest(case=case.label, moved=case is shifted):
                self.assertEqual(
                    [parameters[key] for key in DATE_PARAMETER_KEYS],
                    [
                        case.params.invoice_date.isoformat(),
                        case.params.case_offset,
                        case.params.received_offset,
                        dates.invoice_date.isoformat(),
                        (dates.case_date - dates.invoice_date).days,
                        (dates.received_date - dates.invoice_date).days,
                    ],
                )
        moved = plain(cases[-1][0])["parameters"]
        size = (
            (date.fromisoformat(moved["invoice_date"]) - date.fromisoformat(moved["planned_invoice_date"])).days
            + moved["case_offset_days"]
            - moved["planned_case_offset_days"]
            + moved["received_offset_days"]
            - moved["planned_received_offset_days"]
        )
        self.assertEqual(size, 2 + 3 + 1)

    def test_the_session_gold_states_the_memory_change_and_the_recall(self) -> None:
        for sequence in self.generated.sequences:
            first, second = (plain(session_gold_document(self.generated, sequence, number)) for number in (1, 2))
            with self.subTest(sequence=sequence.sequence.sequence_id):
                self.assertEqual(first["expected_memory_change"], plain(sequence.memory_change))
                self.assertEqual(first["memory_rows"], [plain(sequence.memory_change)])
                self.assertEqual(second["expected_recall"], plain(sequence.expected_recall))
                self.assertEqual(second["memory_rows"], [])
                self.assertNotIn("expected_recall", first)
                self.assertNotIn("expected_memory_change", second)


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
        self.assertEqual((manifest["classes"], manifest["sequence_kinds"]), (["C02", "C03"], []))
        self.assertEqual((manifest["generator_version"], manifest["generation"]["attempt"]), (GENERATOR_VERSION, 0))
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
