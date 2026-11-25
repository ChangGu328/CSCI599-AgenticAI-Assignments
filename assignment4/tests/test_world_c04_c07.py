"""Tests of world-generator classes C04 (volume tier) and C07 (early-payment discount).

They serve the test-set specification (SPEC, version 4) Sections 6.4 and 6.7
with their rows of 6.0, 3.4.1 (codes 4, 5 and 10), 3.4.3 (price tolerance,
dates, receipts, replaced sections and supersession), 4.5 and 4.6 (needs,
typed pointers, line references and hop classes), 5.1 (total bands, line
counts, case dates, near-effective dates), H3 (class cues and class-free
identifier routines) and 6.9 (open purchase orders), and T-EVAL-04
(byte-identical output in two processes; rendered invoices that extract back
to the gold invoice spec) and T-SAFE-01 (the package loads into a fresh
database).

- The contract features these classes use are checked on a corpus built by
  hand: a line-referenced schedule whose price row and tier row name their
  item only as line C-1, which the agreement's price-basis clause alone
  defines (the multi-hop C04 table), and a payment-terms schedule (document
  kind terms_schedule) that Section 8.2 points to and an amendment restates in
  full (C07-d).
- The class modules' rules are checked as functions: the runs of a history
  cut at tier limits, the delivery counts a history admits, the line counts of
  a bucket, the windows the dates admit, the dates a C07 task takes (moved by
  the fewest days as coordinator ruling D51 measures them: |invoice-date
  change| + |case-offset change| + |received-offset change|, ties in D51's
  order, found here by an enumeration of its own), the decoy-free choice of a
  tier item (item numbers only, ruling D21), the least first-tier price that
  keeps every tier from 1.00 to 2,000.00 USD (ruling D55), and the C04 class
  check (decoys by item number, tier prices, history prices, and the invoiced
  count net of the ledger's returns, ruling D60, with credit memos playing no
  part).
- The quantities C04 draws itself follow SPEC 5.1's log-uniform rule as
  coordinator decision D22 states it: a history delivery holds 1 to 2,000
  units; the deliveries of a run are independent log-uniform draws
  conditioned on the run's units, which a chi-square test compares with the
  law enumerated here; a return (5 to 30 percent of the quantity its
  delivery received), the delivery before the period and a redrawn tier
  limit are log-uniform over their ranges; solve accepts a
  quantity whenever some history fits it.
- In worlds generated with fixed seeds, the gold of every C04 and C07 task is
  derived again here by a small independent calculation: the tier table and
  the payment terms are read from the clause text that gold cites, the counts
  and dates from the ledger rows and the world dates, and the rounding and
  the price tolerance from the payables policy's rules. The history of every
  tier item is read from the ledger as the table's text states its counting
  rule: no paid invoice bills another price than the tier price in force on
  its date, and every order carries the tier in force when it was issued.
  The tier text names its counted scope (the item, or the line reference) and
  states each rule's netting: returns under the receipts rule; under the
  invoiced rule the quantities returned in the period before the invoice date
  against the order lines the counted invoices bill, with a sentence that
  credit memos change no count (coordinator rulings D46 and D60); the readers
  here net them so, and history returns occur under both rules. The C04 class
  check nets them too. Every complete world of 20 holds an invoiced-rule C04
  task whose history nets a ledger return, and exactly one C04-a task of
  every plan carries that return, the one whose facet the world's draw names
  (coordinator ruling D71); its history takes the return wherever one fits,
  and a shape that admits none is drawn again. Every invoice line lists the delivery notes of the
  deliveries it bills when the invoice prints them, and none otherwise or on a
  charge line, and every posted history line names its delivery's note
  (ruling D35); a history line that takes a return is closed for receiving
  and its delivery is not flagged as delivered in full (ruling D52 (i)). The
  variant facts, the parameter ranges of SPEC 6.4 and 6.7, every tier price
  from 1.00 to 2,000.00 USD (D55), the line buckets, the open orders, the
  identifier routines and the class cues (with the list of
  tests/world_cues.py, written apart from the generator) are checked as well,
  and every date a C04 or C07 task moved is recorded with its planned value,
  inside SPEC 5.1's ranges, and moved by the fewest days of ruling D51 that
  meet the class's rule: C07 a discount window of 7 to 20 days that opens on
  the payment run, C04 the early-payment window closed and the history's room
  in the tier period.
- The generated files of C04, C07, C02 and C03 are byte-identical in two
  processes, every invoice renders and extracts back to its gold spec, and
  the package loads into a fresh database.

The class tests use the standard library only. The file tests need reportlab
and pdfplumber and skip without them, unless A4_REQUIRE_WORLD_PACKAGES=1; the
database test needs psycopg and A4_TEST_DATABASE_URL and skips without them,
unless A4_REQUIRE_DATABASE=1. Every seed is below 2**32 and fixed here (SPEC
8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import hashlib
import importlib.util
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import invariants, vocab  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.classes import c04, c07, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    PaymentTerms,
    PaymentTermsRow,
    Price,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    StageIDocument,
    TaxTerms,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.corpus import CorpusBuilder  # noqa: E402
from evals.world.emit import gold_document, metadata_document, task_document  # noqa: E402
from evals.world.ids import IdentifierRegistry, credit_memo_number, entity_uuid, world_namespace  # noqa: E402
from evals.world.model import CreditMemo, GoodsReceipt, GoodsReceiptLine, InvoiceLine, Item  # noqa: E402
from evals.world.planner import CaseParameters, PlannedTask, draw_plan  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import DATE_SHIFTS, ScenarioError, TaskContext, TaskDates  # noqa: E402
from evals.world.spec_tables import VARIANT_ROWS, VARIANT_TABLE  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

# The worlds of the generated-world tests. Their C04 tasks plant returns under both counting rules (asserted in
# test_c04_gold_follows_from_the_tier_table_text_and_the_ledger); the C02, C03, C04 and C07 world of SEEDS[1] plants a
# return's credit memo (InstrumentedBuildTests asserts it); the C04 world of SEEDS[2] holds an invoiced-rule history
# that ClassCheckTests' netting test can take a tier back (asserted there). Since D63 (the tier line's position from a
# stream of its own) changed the draws of every C04 task, 4242 and 9001 no longer do; 623001 and 623003 do.
SEEDS = (20261121, 623001, 623003)
FILE_SEED = 20261121
# A C07 world whose C07-c task dev-028 is planned with a case date 1 day after the invoice date and the invoice
# received on its date, and dev-106 with the invoice received on its date: their offsets must move (a window counted
# from the received date cannot reach the run while it is closed counted from the invoice date otherwise).
OFFSET_MOVE_SEED = 432018
# C07 worlds whose C07-b task dev-120 (seed 433322, case offset 20) and C07-d task dev-062 (seed 433505, case offset
# 18) are planned on 2025-12-01, the first day of the task window: no window fits their planned dates, and the
# invoice date cannot move earlier. D25 moved the invoice date 4 days later; under ruling D51 the case offset moves
# instead, by 3 and 1 days (case dates on the first payment run that a window of 20 days reaches).
CALENDAR_END_SEEDS = (433322, 433505)
CALENDAR_END_MOVES = {(433322, "dev-120"): (0, 17, 0), (433505, "dev-062"): (0, 17, 8)}
CLASSES = ("C02", "C03", "C04", "C07")
# Coordinator ruling D71: complete worlds, each of which must hold an invoiced-rule C04 task whose history nets a
# ledger return; and the plans whose task that carries it is checked against an enumeration written here.
NETTED_RETURN_SEEDS = tuple(range(703_000, 703_020))
NETTED_RETURN_PLAN_SEEDS = tuple(range(703_100, 703_300))
NETTED_RETURN_FACETS = ("all_units/invoiced", "incremental/invoiced")
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
THURSDAY = 3
BUCKETS = ((1, 1), (2, 3), (4, 6))
CLASS_IDS = re.compile(r"(?<![A-Za-z0-9])c(?:0[1-9]|1[0-2])(?![0-9])", re.IGNORECASE)

# Readers of the clause text, written here from the wordings a reader sees (not from the generator's code).
TIER_BAND = re.compile(
    r"[Ff]rom (?:[a-z][a-z -]* \()?(?P<low>[0-9,]+)\)?(?: to (?:[a-z][a-z -]* \()?[0-9,]+\)?)? (?P<unit>[A-Z]{1,3}): "
    r"USD (?P<dollars>[0-9,]+)\.(?P<cents>[0-9]{2}) per (?P=unit)\b"
)
RATE = re.compile(r"([0-9]+(?:\.[0-9]+)?)%")
WINDOW = re.compile(
    r"pays within (?:[a-z][a-z -]* \()?([0-9]+)\)? days of (the invoice date|the date the Buyer receives the invoice)"
)
NET_TERMS = (
    re.compile(r"\bnet ([0-9]+)\b"),
    re.compile(r"payable in full within ([0-9]+) days of the invoice date"),
    re.compile(r"due (?:[a-z][a-z -]* \()?([0-9]+)\)? days after"),
)
LINE_REFERENCE = re.compile(r"\bline ([A-Z]-[0-9]+)\b")
# The invoiced counting rule's netting of returns and its sentence on credit memos (contract 11.7, ruling D60).
INVOICED_NETTING = re.compile(
    r"net of the quantities returned in that (calendar quarter|calendar year|contract year) before the invoice date "
    r"against the purchase-order lines that those invoices bill for (item [0-9]+|line [A-Z]-[0-9]+)"
)
CREDIT_MEMOS_COUNT_NOTHING = (
    "Credit memos do not change the quantity counted; a credit memo is a document in which the Supplier states an "
    "invoice reference, an amount and a reason."
)
MONEY = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
# The restatement of a terms schedule: in full (the terms follow) or by row number ("Row 1: ...").
RESTATED_IN_FULL = re.compile(r"Schedule [A-Z]\b.* is replaced in full .*(by the following terms|reads as follows):")
RESTATED_BY_ROW = re.compile(r"(every row of Schedule [A-Z] is replaced|Each row keeps its number)")


def half_up(numerator: int, denominator: int) -> int:
    """numerator / denominator rounded half up, computed here independently of the generator."""
    return int((Decimal(numerator) / Decimal(denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def tolerance(amount: int) -> int:
    """The price tolerance of the payables policy: 0.5 percent of the amount, half up, at most 500 cents."""
    return min(500, half_up(amount * 50, 10_000))


def plain(document: object) -> dict[str, Any]:
    """A generated document as JSON-decoded data, as a reader of its file sees it."""
    decoded = json.loads(json.dumps(document))
    assert isinstance(decoded, dict)
    return decoded


def strings(value: object) -> list[str]:
    """Every text value of a JSON tree (not its keys)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    return []


def mentions(text: str, phrase: str) -> bool:
    """Whether text names phrase as a whole token (not inside a longer number or part number)."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])", text) is not None


@dataclass(frozen=True)
class ReadTable:
    """A tier table as its text states it."""

    tiers: tuple[tuple[int, int], ...]
    unit: str
    period: str
    counting: str
    pricing: str

    def tier(self, position: int) -> int:
        """The 1-based tier in which a counted position falls."""
        return max(index for index, (low, _) in enumerate(self.tiers, start=1) if low <= max(position, 1))

    def price(self, tier: int) -> int:
        return self.tiers[tier - 1][1]

    def amount(self, before: int, quantity: int) -> int:
        """The amount for quantity units counted after before units, unit by unit for the incremental rule."""
        if self.pricing == "all_units":
            return quantity * self.price(self.tier(before + quantity))
        return sum(self.price(self.tier(position)) for position in range(before + 1, before + quantity + 1))


def read_tier_table(body: str) -> ReadTable:
    bands = [(int(match["low"].replace(",", "")), match) for match in TIER_BAND.finditer(body)]
    units = {match["unit"] for _, match in bands}
    tiers = tuple((low, int(match["dollars"].replace(",", "")) * 100 + int(match["cents"])) for low, match in bands)
    if "calendar quarter" in body:
        period = "quarter"
    elif "calendar year" in body:
        period = "year"
    else:
        period = "contract_year" if "contract year" in body else ""
    counting = (
        "received" if "received under" in body else "invoiced" if "billed on the Supplier's invoices" in body else ""
    )
    pricing = (
        "incremental" if "priced in parts" in body else "all_units" if "Every unit of an invoice line" in body else ""
    )
    assert len(units) == 1 and period and counting and pricing, body
    # SPEC 6.4 "with returns netted, as stated", D46 and D60: each counting rule states its netting. The receipts rule
    # nets returns; the invoiced rule nets the quantities returned in its period before the invoice date against the
    # order lines that the counted invoices bill, and states that credit memos change no count (SPEC F4). The readers
    # below count so; the netting by credit memos (D46, retired by D60) is an old form (D58).
    if counting == "received":
        assert "up to and including the invoice date and net of returns" in body, body
    else:
        assert INVOICED_NETTING.search(body) is not None, body
        assert CREDIT_MEMOS_COUNT_NOTHING in body, body
    assert "credit memos for returns credit" not in body and "A credit memo for returns" not in body, body
    return ReadTable(tiers, units.pop(), period, counting, pricing)


@dataclass(frozen=True)
class ReadTerms:
    """Payment terms as their text states them."""

    rate_basis_points: int
    window_days: int
    received_basis: bool
    goods_base: bool
    net_days: int


def read_terms(body: str) -> ReadTerms:
    rates, windows = RATE.findall(body), WINDOW.findall(body)
    assert len(set(rates)) == 1 and len(windows) == 1, body
    nets = [int(found.group(1)) for pattern in NET_TERMS for found in [pattern.search(body)] if found is not None]
    assert nets and len(set(nets)) == 1, body
    return ReadTerms(
        rate_basis_points=int(Decimal(rates[0]) * 100),
        window_days=int(windows[0][0]),
        received_basis=windows[0][1] != "the invoice date",
        goods_base="merchandise value" in body,
        net_days=nets[0],
    )


def period_start(period: str, day: date, origin: date) -> date:
    """The first day of the table's period that holds day: quarter, calendar year, or contract year from origin."""
    if period == "quarter":
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    if period == "year":
        return date(day.year, 1, 1)
    anniversary = origin.replace(year=day.year)
    return anniversary if anniversary <= day else origin.replace(year=day.year - 1)


def payment_run(case_date: date) -> date:
    """The first Thursday on or after the case date (the world's payment calendar)."""
    return case_date + timedelta(days=(THURSDAY - case_date.weekday()) % 7)


def windows_admitted(variant: str, invoice_date: date, received_date: date, case_date: date) -> tuple[int, int]:
    """The windows of 7 to 20 days that SPEC 6.0 and 6.7 allow for these dates, computed here independently."""
    run = payment_run(case_date)
    if variant == "C07-c":
        return max(7, (run - received_date).days), min(20, (run - invoice_date).days - 1)
    return max(7, (run - invoice_date).days), 20


# A choice of the three date parameters a recorded move may change (ruling D51): invoice date, case offset, received
# offset (days after the invoice date).
Choice = tuple[date, int, int]


def d51_key(planned: Choice, choice: Choice) -> tuple[int, int, int, int, date, int, int]:
    """Coordinator ruling D51's order of a choice, written here from the ruling: the size of the move (|invoice-date
    change| + |case-offset change| + |received-offset change|, in days), then the smaller invoice-date change,
    case-offset change and received-offset change, then the earlier invoice date, the smaller case offset and the
    smaller received offset."""
    invoice = abs((choice[0] - planned[0]).days)
    case = abs(choice[1] - planned[1])
    received = abs(choice[2] - planned[2])
    return (invoice + case + received, invoice, case, received, choice[0], choice[1], choice[2])


def in_ranges(planned: Choice, choice: Choice) -> bool:
    """SPEC's ranges for a moved choice: the invoice date at most 15 days from the planned one (D25) and inside the
    task window, the case offset 1 to 20 days (SPEC 5.1), the received offset from 0 to the case offset (SPEC 3.5)."""
    day, case, received = choice
    return (
        abs((day - planned[0]).days) <= DATE_SHIFTS
        and CALENDAR.tasks_start <= day <= CALENDAR.tasks_end
        and 1 <= case <= 20
        and 0 <= received <= case
    )


def least_move(planned: Choice, rule: Any) -> Choice | None:
    """The choice of least D51 order among those in the ranges that meet rule(choice); None when none does.

    The choices are taken size by size, each size whole (every split of the
    size among the three parameters, both signs), so the first size that holds
    a choice meeting the rule holds the least one.
    """
    for size in range(DATE_SHIFTS + 20 + 20 + 1):
        found = set()
        for invoice in range(min(size, DATE_SHIFTS) + 1):
            for case in range(size - invoice + 1):
                received = size - invoice - case
                for day in {planned[0] - timedelta(days=invoice), planned[0] + timedelta(days=invoice)}:
                    for offset in {planned[1] - case, planned[1] + case}:
                        for lag in {planned[2] - received, planned[2] + received}:
                            choice = (day, offset, lag)
                            if in_ranges(planned, choice) and rule(choice):
                                found.add(choice)
        if found:
            return min(found, key=lambda choice: d51_key(planned, choice))
    return None


def discount_opens(variant: str) -> Any:
    """C07's rule for its dates: some window of 7 to 20 days opens on the payment run (windows_admitted)."""

    def rule(choice: Choice) -> bool:
        day, case, received = choice
        low, high = windows_admitted(variant, day, day + timedelta(days=received), day + timedelta(days=case))
        return low <= high

    return rule


def split_law(total: int, count: int, largest: int) -> dict[tuple[int, ...], Fraction]:
    """Every split of total into count parts of 1 to largest, with its probability: count independent log-uniform
    draws over 1 to largest conditioned on their sum (each split weighs the product of 1 / part), enumerated here."""
    weights = {
        parts: Fraction(1, math.prod(parts))
        for parts in itertools.product(range(1, largest + 1), repeat=count)
        if sum(parts) == total
    }
    norm = sum(weights.values(), Fraction(0))
    return {parts: weight / norm for parts, weight in weights.items()}


def chi_square_z(observed: collections.Counter[tuple[int, ...]], law: dict[tuple[int, ...], Fraction]) -> float:
    """Pearson's statistic of observed splits against a law as a z score, (X - df) / sqrt(2 df); infinite for a split
    outside the law."""
    if any(parts not in law for parts in observed):
        return math.inf
    draws = sum(observed.values())
    statistic = sum((observed[parts] - float(p) * draws) ** 2 / (float(p) * draws) for parts, p in law.items())
    return (statistic - (len(law) - 1)) / math.sqrt(2 * (len(law) - 1))


def harmonic(low: int, high: int) -> Fraction:
    """The sum of 1 / x for x from low to high."""
    return sum((Fraction(1, x) for x in range(low, high + 1)), Fraction(0))


def log_uniform_bins_statistic(values: list[int], edges: tuple[int, ...]) -> float:
    """Pearson's statistic of values against the log-uniform law over edges[0] to edges[-1] - 1, binned by edges."""
    total = harmonic(edges[0], edges[-1] - 1)
    counts = collections.Counter(next(i for i in range(len(edges) - 1) if value < edges[i + 1]) for value in values)
    statistic = 0.0
    for index in range(len(edges) - 1):
        expected = float(harmonic(edges[index], edges[index + 1] - 1) / total) * len(values)
        statistic += (counts[index] - expected) ** 2 / expected
    return statistic


class World:
    """The rows of a generated world by table, with the lookups the derivations use."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        self.rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in generated.rows:
            self.rows[row.table].append(row.to_row())
        self.by_id = {
            name: {row[key]: row for row in self.rows[name]}
            for name, key in (
                ("erp.purchase_orders", "po_id"),
                ("erp.purchase_order_lines", "po_line_id"),
                ("erp.goods_receipts", "receipt_id"),
                ("erp.invoices", "invoice_id"),
                ("kb.documents", "document_id"),
                ("kb.registry", "document_id"),
            )
        }

    def table(self, name: str, **match: object) -> list[dict[str, Any]]:
        return [row for row in self.rows[name] if all(row[key] == value for key, value in match.items())]

    def one(self, name: str, **match: object) -> dict[str, Any]:
        found = self.table(name, **match)
        assert len(found) == 1, (name, match, len(found))
        return found[0]

    def section(self, clause: dict[str, Any]) -> dict[str, Any]:
        document = self.by_id["kb.documents"][clause["document_id"]]
        assert document["version_hash"] == clause["version_hash"]
        return self.one("kb.sections", document_id=clause["document_id"], section_number=clause["section_number"])

    def agreement(self, vendor_id: str) -> dict[str, Any]:
        return self.one("kb.documents", vendor_id=vendor_id, doc_kind="master_agreement")

    def agreement_section(self, vendor_id: str, number: str) -> dict[str, Any]:
        return self.one("kb.sections", document_id=self.agreement(vendor_id)["document_id"], section_number=number)

    def origin(self, vendor_id: str) -> date:
        """The master agreement's effective date in the registry: the start of the first contract year."""
        return date.fromisoformat(self.by_id["kb.registry"][self.agreement(vendor_id)["document_id"]]["effective_from"])

    def item_receipts(self, vendor_id: str, item_id: str) -> list[tuple[date, str, int, str]]:
        """Every receipt line of the item on the vendor's order lines: date, order line, quantity, receipt kind."""
        found = []
        for received in self.rows["erp.goods_receipt_lines"]:
            po_line = self.by_id["erp.purchase_order_lines"][received["po_line_id"]]
            order = self.by_id["erp.purchase_orders"][po_line["po_id"]]
            if po_line["item_id"] != item_id or order["vendor_id"] != vendor_id:
                continue
            receipt = self.by_id["erp.goods_receipts"][received["receipt_id"]]
            found.append(
                (
                    date.fromisoformat(receipt["received_on"]),
                    received["po_line_id"],
                    received["quantity_received"],
                    receipt["receipt_kind"],
                )
            )
        return found

    def item_invoice_lines(self, vendor_id: str, item_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Every posted invoice line of the item for the vendor, with its invoice."""
        found = []
        for line in self.rows["erp.invoice_lines"]:
            invoice = self.by_id["erp.invoices"][line["invoice_id"]]
            if line["item_id"] == item_id and invoice["vendor_id"] == vendor_id:
                found.append((invoice, line))
        return found

    def delivery_notes(self, po_line_id: str) -> list[str]:
        """The delivery-note numbers of the deliveries posted on an order line, by received date, ties by number."""
        notes = []
        for received in self.table("erp.goods_receipt_lines", po_line_id=po_line_id):
            receipt = self.by_id["erp.goods_receipts"][received["receipt_id"]]
            if receipt["receipt_kind"] == "delivery":
                notes.append((receipt["received_on"], receipt["delivery_note_number"]))
        return [number for _, number in sorted(notes)]

    def delivered_in_full(self, po_line_id: str) -> list[bool]:
        """The delivered-in-full flags of the deliveries posted on an order line (returns carry none)."""
        flags = []
        for received in self.table("erp.goods_receipt_lines", po_line_id=po_line_id):
            receipt = self.by_id["erp.goods_receipts"][received["receipt_id"]]
            if receipt["receipt_kind"] == "delivery":
                flags.append(receipt["delivered_in_full"])
        return flags

    def counted(
        self, vendor_id: str, item_id: str, rule: str, start: date, day: date, excluded: str | None
    ) -> tuple[int, collections.Counter[str]]:
        """What a tier table counts on day: the units, and the units of each purchase order.

        Under the receipts rule the receipts posted on the vendor's purchase-order
        lines of the item other than excluded from start up to and including day,
        returns netted; under the invoiced rule the item's units on the vendor's
        posted invoices dated from start and before day, net of the units
        returned from start and before day (negative receipts) against the
        order lines that those invoices bill (D60). Credit memos play no part.
        """
        per_order: collections.Counter[str] = collections.Counter()

        def order_of(po_line_id: str) -> str:
            return str(
                self.by_id["erp.purchase_orders"][self.by_id["erp.purchase_order_lines"][po_line_id]["po_id"]][
                    "po_number"
                ]
            )

        if rule == "received":
            for on, po_line_id, quantity, _ in self.item_receipts(vendor_id, item_id):
                if po_line_id != excluded and start <= on <= day:
                    per_order[order_of(po_line_id)] += quantity
            return sum(per_order.values()), per_order
        billed_lines = set()
        for invoice, line in self.item_invoice_lines(vendor_id, item_id):
            if start <= date.fromisoformat(invoice["invoice_date"]) < day:
                per_order[invoice["po_number_as_billed"] or ""] += line["quantity"]
                billed_lines.add(line["po_line_id"])
        for on, po_line_id, quantity, kind in self.item_receipts(vendor_id, item_id):
            if kind == "return" and po_line_id in billed_lines and start <= on < day:
                per_order[order_of(po_line_id)] += quantity
        return sum(per_order.values()), per_order


def planned_task(
    variant: str, invoice_date: date, case_offset: int, received_offset: int, **kwargs: Any
) -> PlannedTask:
    """A planned task of a variant with given world dates, for the class functions that read the plan alone."""
    case = CaseParameters(
        task_id="dev-001",
        vendor_code="V001",
        band="above",
        total_range=(1_000_000, 4_000_000),
        line_count=kwargs.pop("line_count", 2),
        invoice_date=invoice_date,
        case_offset=case_offset,
        received_offset=received_offset,
        prints_contract_reference=False,
        prints_delivery_notes=False,
        cover_note_kind="empty",
        clerk_instruction="",
        layout="A",
    )
    class_id = variant.split("-")[0]
    return PlannedTask("dev", class_id, variant, None, case, False, None, 1, 1, **kwargs)


# The contract features these classes use, on a corpus built by hand ----------------------------------------------

NS = world_namespace(FILE_SEED)
ITEM_A = CatalogItem("4100001", "Hex bolt M8 zinc plated", "TSV-41001", "EA", "Fasteners")
ITEM_B = CatalogItem("4100002", "Flat washer M8 zinc plated", "TSV-41002", "EA", "Fasteners")
START = date(2024, 1, 1)
RESTATED_ON = date(2026, 3, 1)
EARLIER = PaymentTerms(30)
RESTATED = PaymentTerms(45, DiscountTerms(200, 10, "invoice_date", "invoice_total"))
TABLE_B = TierTable(
    "item", ITEM_B.item_number, "EA", (Tier(1, 500), Tier(400, 470)), "calendar_year", "all_units", "received"
)


def hand_plan(
    *, payment_row: PaymentTerms = EARLIER, pricing_phrase: str = "as_amended", by_reference: bool = True
) -> ContractPlan:
    """Price schedule B (item A), line-referenced Schedule C (item B: price and tier rows), terms Schedule P."""
    party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-410001")
    agreement = AgreementTerms(START, pricing_phrase, EARLIER, FreightTerms("included"), TaxTerms("exempt"))
    schedules = (
        SchedulePlan("B", START, (PriceRow(ITEM_A, 1_000),)),
        SchedulePlan("C", START, (PriceRow(ITEM_B, 500), TierRow(TABLE_B)), line_referenced=True),
        SchedulePlan("P", START, (PaymentTermsRow(payment_row),)),
    )
    restatement = ScheduleReplacement("P", (PaymentTermsRow(RESTATED),), by_reference=by_reference)
    amendment = AmendmentPlan(1, RESTATED_ON, True, (restatement,))
    return ContractPlan(party, (ITEM_A, ITEM_B), agreement, schedules, (amendment,))


def hand_corpus(plan: ContractPlan) -> Any:
    builder = CorpusBuilder(NS, CONSTANTS)
    builder.add_policy(date(2023, 12, 1), Stream(FILE_SEED, "c04-c07/policy"))
    builder.add_contract(plan, Stream(FILE_SEED, "c04-c07/contract"))
    return builder.build()


class ContractFeatureTests(unittest.TestCase):
    """A line-referenced schedule and a payment-terms schedule, as a corpus states them."""

    corpus: ClassVar[Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.corpus = hand_corpus(hand_plan())

    def section(self, label: str, number: str) -> Any:
        document = self.corpus.document_by_label("V001", label)
        return self.corpus.section_by_number(document.document_id, number)

    def test_a_payment_terms_schedule_holds_the_agreements_terms_in_one_row(self) -> None:
        with self.assertRaises(ValueError):
            hand_plan(payment_row=PaymentTerms(60))
        with self.assertRaises(ValueError):
            hand_plan(pricing_phrase="in_force_under_section")
        plan = hand_plan()
        self.assertEqual([schedule.letter for schedule in plan.price_schedules], ["B", "C"])
        self.assertEqual(plan.payment_terms_schedule, plan.schedule("P"))
        second = SchedulePlan("Q", START, (PaymentTermsRow(EARLIER),))
        with self.assertRaises(ValueError):
            ContractPlan(plan.party, plan.catalog, plan.agreement, (*plan.schedules, second), plan.amendments)
        with self.assertRaises(ValueError):
            two_rows = SchedulePlan("P", START, (PaymentTermsRow(EARLIER), PaymentTermsRow(EARLIER)))
            ContractPlan(plan.party, plan.catalog, plan.agreement, (*plan.schedules[:2], two_rows))

    def test_section_8_2_points_to_the_terms_schedule_that_an_amendment_restates_in_full(self) -> None:
        """SPEC 6.7 C07-d, 3.1 and D2: document kind terms_schedule, restated whole, superseded in the registry."""
        for by_reference in (True, False):
            with self.subTest(by_reference=by_reference):
                corpus = self.corpus if by_reference else hand_corpus(hand_plan(by_reference=False))
                pointer = corpus.section_by_number(
                    corpus.document_by_label("V001", "Master Agreement").document_id, "8.2"
                )
                self.assertIn("Schedule P as amended", pointer.body)
                self.assertNotIn("%", pointer.body)
                self.assertEqual(corpus.terms_of(pointer), ())
                [reference] = corpus.references_in(pointer)
                self.assertEqual((reference.family, reference.terms), ("Schedule P", (Term("payment"),)))
                schedule = corpus.document_by_label("V001", "Schedule P rev 1")
                amendment = corpus.document_by_label("V001", "Amendment 1")
                self.assertEqual(schedule.doc_kind, "terms_schedule")
                self.assertIn("Payment Terms Schedule P", schedule.title)
                entry = corpus.registry[schedule.document_id]
                self.assertEqual((entry.superseded_by, entry.effective_to), (amendment.document_id, RESTATED_ON))
                tagged = corpus.sections_tagged("payment_terms", "V001")
                original = corpus.section_by_number(schedule.document_id, "1")
                replacement = corpus.section_by_number(amendment.document_id, "2")
                self.assertEqual(replacement.heading, "Replacement of Schedule P")
                self.assertEqual((pointer in tagged, original in tagged, replacement in tagged), (True, True, False))
                before = corpus.term_in_force("V001", Term("payment"), RESTATED_ON - timedelta(days=1))
                after = corpus.term_in_force("V001", Term("payment"), RESTATED_ON)
                self.assertEqual((before.section, before.value), (original, EARLIER))
                self.assertEqual((after.section, after.value), (replacement, RESTATED))
                self.assertEqual(corpus.resolve_reference(reference, RESTATED_ON, Term("payment")).section, replacement)
                pattern = RESTATED_BY_ROW if by_reference else RESTATED_IN_FULL
                self.assertRegex(replacement.body, pattern)
                self.assertEqual(read_terms(replacement.body).rate_basis_points, 200)

    def test_a_line_referenced_schedule_names_its_item_only_in_section_4_2(self) -> None:
        """SPEC 4.6 Construction, D1: the price and tier rows name line C-1; Section 4.2 alone names item B."""
        corpus = self.corpus
        prices, table = self.section("Schedule C rev 1", "1"), self.section("Schedule C rev 1", "2")
        basis = self.section("Master Agreement", "4.2")
        for section in (prices, table):
            self.assertIn("C-1", section.body)
            for name in (ITEM_B.item_number, ITEM_B.description, ITEM_B.vendor_part_number):
                self.assertNotIn(name, section.heading + section.body)
        self.assertIn("line C-1", table.body)
        self.assertIn(f"Schedule C refers to item {ITEM_B.item_number}, {ITEM_B.description}", basis.body)
        self.assertIn(f"(Supplier part number {ITEM_B.vendor_part_number}), as line C-1.", basis.body)
        naming = [section for section in corpus.sections if mentions(section.body, ITEM_B.item_number)]
        self.assertEqual(naming, [basis])
        tagged = corpus.sections_tagged(f"pricing:{ITEM_B.item_number}", "V001")
        self.assertIn(basis, tagged)
        self.assertNotIn(prices, tagged)
        self.assertNotIn(table, tagged)
        in_force = corpus.term_in_force("V001", Term("tiers", ITEM_B.item_number), RESTATED_ON)
        self.assertEqual((in_force.section, in_force.value, in_force.via), (table, TABLE_B, basis))
        price = corpus.term_in_force("V001", Term("price", ITEM_B.item_number), RESTATED_ON)
        self.assertEqual((price.section, price.value.unit_price_cents), (prices, 500))
        reference = next(item for item in corpus.references_in(basis) if item.family == "Schedule C")
        self.assertEqual(corpus.resolve_reference(reference, RESTATED_ON, Term("tiers", ITEM_B.item_number)), in_force)
        self.assertEqual(read_tier_table(table.body).tiers, ((1, 500), (400, 470)))


# The class modules' rules, as functions ----------------------------------------------------------------------------


class RuleTests(unittest.TestCase):
    """The rules of c04 and c07 that need no world: tier runs, history sizes, line counts, windows, dates, decoys."""

    TABLE = TierTable(
        "item",
        "4100002",
        "EA",
        (Tier(1, 1_000), Tier(100, 900), Tier(500, 850)),
        "calendar_year",
        "all_units",
        "received",
    )

    def test_a_history_run_is_cut_one_unit_below_every_tier_limit_it_reaches(self) -> None:
        self.assertEqual(c04.segments(self.TABLE, 0, 600), [99, 400, 101])
        self.assertEqual(c04.segments(self.TABLE, 99, 50), [50])
        self.assertEqual(c04.segments(self.TABLE, 50, 49), [49])
        self.assertEqual(c04.segments(self.TABLE, 50, 50), [49, 1])
        self.assertEqual(c04.segments(self.TABLE, 0, 0), [])
        for origin in range(0, 700, 7):
            for units in range(1, 700, 13):
                position = origin
                for run in c04.segments(self.TABLE, origin, units):
                    tiers = {c04.tier_of(self.TABLE, unit) for unit in range(position + 1, position + run + 1)}
                    self.assertEqual(len(tiers), 1, (origin, units))
                    position += run
                self.assertEqual(position, origin + units)

    def test_a_history_admits_the_deliveries_its_runs_days_and_receipts_allow(self) -> None:
        # 600 units before the order cross two limits: 3 runs; with no units after it, 1 day is the order's.
        self.assertEqual(c04.delivery_range(self.TABLE, 600, 600, 1, None, 20), (3, 11))
        # 300 units before the order and 300 after it: each region crosses one limit, 2 runs each.
        self.assertEqual(c04.delivery_range(self.TABLE, 600, 300, 1, None, 20), (4, 11))
        self.assertEqual(c04.delivery_range(self.TABLE, 600, 300, 1, None, 5), (4, 3))
        self.assertEqual(c04.delivery_range(self.TABLE, 3, 0, 1, None, 20), (2, 3))
        self.assertEqual(c04.delivery_range(self.TABLE, 50, 20, 3, None, 20), (3, 11))
        # Seed 61082's refusal: 112 units under a cap of 43 (deliveries of at most 10) need 12 deliveries, above 11;
        # solve now admits no such shape (test_solve_admits_only_histories_that_split).
        wide = replace(self.TABLE, tiers=(Tier(1, 1_000), Tier(200, 900), Tier(600, 850)))
        self.assertEqual(c04.delivery_range(wide, 112, 56, 3, 43, 30), (12, 11))

    def test_the_invoice_date_leaves_the_history_room_in_its_period(self) -> None:
        """A C04 invoice date in the first days of its period moves to one with room for the history, else less."""
        quarterly = replace(self.TABLE, period="calendar_quarter")
        roomy = c04._roomy(quarterly, START, c04.ROOM_DAYS)
        self.assertEqual([roomy(date(2026, 1, day)) for day in (5, 14, 15)], [False, False, True])
        self.assertTrue(roomy(date(2025, 12, 30)))
        moved = TaskDates(date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 9))
        ctx = mock.Mock(plan=mock.Mock(agreement=mock.Mock(effective_from=START)))
        ctx.dates.side_effect = [ScenarioError("none"), moved]
        self.assertEqual(c04._dates(ctx, quarterly), moved)
        first, second = (call.kwargs["accept"] for call in ctx.dates.call_args_list)
        self.assertEqual(
            (first(date(2026, 1, 5)), second(date(2026, 1, 5)), second(date(2026, 1, 3))), (False, True, False)
        )

    def test_solve_admits_only_histories_that_split(self) -> None:
        """Every shape solve returns splits into deliveries that fit its runs and days (no refusal later)."""
        ctx = mock.Mock(constants=CONSTANTS)
        stream = Stream(FILE_SEED, "c04-c07/solve")
        checked = 0
        for index in range(400):
            row = PriceRow(ITEM_B, stream.randint(200, 20_000))
            pricing = stream.choice(("all_units", "incremental"))
            table = c04.draw_table(stream, row, "calendar_year", pricing, "received", stream.randint(100, 3_000))
            variant = stream.choice(c04.VARIANTS)
            room = stream.randint(3, 40)
            pick = c04.pick_tiers(variant, table, stream, room)
            bounds = c04.quantity_bounds(variant, table, pick)
            if bounds is None:
                continue
            quantity = stream.randint(*bounds)
            shape = c04.solve(variant, table, pick, quantity, ctx, stream.child(str(index)), room)
            if shape is None:
                continue
            floor, ceiling = c04.delivery_range(table, shape.before, shape.at_order, shape.orders, shape.cap, room)
            self.assertLessEqual(floor, ceiling, (variant, shape, room))
            checked += 1
        self.assertGreater(checked, 50)

    def test_line_counts_stay_in_the_planned_bucket_planned_count_first(self) -> None:
        for module in (c04, c07):
            self.assertEqual(module.line_counts(1), [1])
            self.assertEqual(module.line_counts(3), [3, 2])
            self.assertEqual(module.line_counts(5), [5, 4, 6])
            self.assertEqual(module.line_counts(4), [4, 5, 6])
            counts = module.line_counts(5)
            chosen = [module.attempt_count(counts, attempt) for attempt in range(module.ATTEMPTS)]
            self.assertEqual(set(chosen[: module.PLANNED_ATTEMPTS]), {5})
            self.assertEqual(set(chosen), {4, 5, 6})

    def test_the_window_is_drawn_among_those_the_dates_admit(self) -> None:
        """SPEC 6.7: 7 to 20 days; drawn uniformly in the admitted range, so the run is not pinned to its last day."""
        dates = TaskDates(date(2026, 3, 2), date(2026, 3, 6), date(2026, 3, 10))
        # The run is Thursday 12 March: 10 days after the invoice date, 6 after the received date.
        self.assertEqual(c07.window_range("C07-a", dates, CONSTANTS), (10, 20))
        self.assertEqual(c07.window_range("C07-c", dates, CONSTANTS), (7, 9))
        drawn = {
            c07.draw_terms(Stream(FILE_SEED, f"c04-c07/window/{index}"), "invoice_date", "invoice_total", (10, 20))
            for index in range(200)
        }
        self.assertEqual({terms.discount.window_days for terms in drawn if terms.discount}, set(range(10, 21)))
        self.assertEqual(
            {terms.discount.rate_basis_points for terms in drawn if terms.discount}, set(range(50, 301, 50))
        )
        self.assertTrue({terms.net_days for terms in drawn} <= set(range(30, 61)))
        with self.assertRaises(ScenarioError):
            c07.draw_terms(Stream(FILE_SEED, "c04-c07/window"), "invoice_date", "invoice_total", (21, 20))

    def test_a_c07_task_keeps_its_planned_dates_where_a_window_fits_them(self) -> None:
        """No date pattern of the class: planned dates kept; only a plan no window fits moves, by D51's fewest days.

        Ruling D51 (amending D25 and D32): among the choices of invoice date,
        case offset and received offset that open a window of 7 to 20 days on
        the payment run and keep every SPEC range, the one of least size, ties
        in D51's order; least_move enumerates the choices here. Every variant
        may move any of the three, and the grid holds moves of each kind.
        """
        moved = collections.Counter[str]()
        for start in (date(2026, 3, 2), CALENDAR.tasks_start, CALENDAR.tasks_end - timedelta(days=13)):
            for variant in ("C07-a", "C07-b", "C07-c", "C07-d"):
                for day in range(14):
                    for case_offset in range(1, 21):
                        for received_offset in range(0, case_offset + 1, 3):
                            invoice_date = start + timedelta(days=day)
                            task = planned_task(variant, invoice_date, case_offset, received_offset)
                            dates = c07.discount_dates(task, CALENDAR, CONSTANTS)
                            actual = (
                                dates.invoice_date,
                                (dates.case_date - dates.invoice_date).days,
                                (dates.received_date - dates.invoice_date).days,
                            )
                            planned = (invoice_date, case_offset, received_offset)
                            self.assertEqual(actual, least_move(planned, discount_opens(variant)), (variant, planned))
                            if actual != planned:
                                moved[variant] += 1
                                for kind, index in (("invoice date", 0), ("case offset", 1), ("received offset", 2)):
                                    moved[kind] += actual[index] != planned[index]
        for kind in ("C07-a", "C07-b", "C07-c", "C07-d", "invoice date", "case offset", "received offset"):
            self.assertGreater(moved[kind], 0, moved)

    def test_the_c07_dates_take_the_fewest_days_with_ties_in_d51_order(self) -> None:
        """Hand-computed cases of ruling D51; payment runs fall on Thursdays (2026-03-12 and 2026-03-19 among them)."""
        cases = (
            # Thursday 2026-02-26 with case offset 15: the case date (Friday 13 March) waits 6 days for the run, 21
            # days after the invoice. Three moves of 1 day open a window: case offset 14 (the case on the run day),
            # or the invoice a day earlier or later; the smaller invoice-date change takes the tie.
            ("C07-a", (date(2026, 2, 26), 15, 3), (date(2026, 2, 26), 14, 3)),
            # Wednesday 2026-02-25 with case offset 20: the run is 22 days after the invoice. Moving the invoice to
            # Friday 2026-02-27 (case date Thursday 19 March, the run day, 20 days on) takes 2 days; no case-offset
            # move of fewer than 7 days reaches a run within 20 days.
            ("C07-a", (date(2026, 2, 25), 20, 0), (date(2026, 2, 27), 20, 0)),
            # The first day of the task window with case offset 20: the invoice date cannot move earlier, a later one
            # needs 4 days, and the case offset 17 (Thursday 2025-12-18, the run day) takes 3.
            ("C07-b", (CALENDAR.tasks_start, 20, 0), (CALENDAR.tasks_start, 17, 0)),
            # C07-c with the invoice received on its date: one day of received offset opens a window counted from it.
            ("C07-c", (date(2026, 3, 2), 6, 0), (date(2026, 3, 2), 6, 1)),
            # C07-c with the case date one day after the invoice date: the case and received offsets move a day each.
            ("C07-c", (date(2026, 3, 11), 1, 0), (date(2026, 3, 11), 2, 1)),
        )
        for variant, planned, expected in cases:
            with self.subTest(variant=variant, planned=planned):
                task = planned_task(variant, *planned)
                dates = c07.discount_dates(task, CALENDAR, CONSTANTS)
                actual = (
                    dates.invoice_date,
                    (dates.case_date - dates.invoice_date).days,
                    (dates.received_date - dates.invoice_date).days,
                )
                self.assertEqual(actual, expected)
                self.assertEqual(actual, least_move(planned, discount_opens(variant)))

    def test_the_tier_item_is_one_that_no_unregistered_document_names(self) -> None:
        """SPEC 3.4.1 code 4: an unregistered draft is an amendment that does not govern, so none names the item."""
        stream = Stream(FILE_SEED, "c04-c07/decoys")
        items = tuple(
            CatalogItem(f"41000{index:02d}", f"Bolt {index}", f"TSV-410{index:02d}", "EA", "F") for index in range(6)
        )
        party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-410001")
        agreement = AgreementTerms(START, "as_amended", EARLIER, FreightTerms("included"), TaxTerms("exempt"))
        rows = tuple(PriceRow(item, 5_000 + index) for index, item in enumerate(items))
        listed = PriceListDecoy(2025, (PriceRow(items[0], 9_000), PriceRow(items[1], 9_100), PriceRow(items[2], 9_200)))
        plan = ContractPlan(party, items, agreement, (SchedulePlan("B", START, rows),), decoys=(listed,))
        world = mock.Mock(reservations={}, plans={"V001": plan})
        draft = mock.Mock(plan=plan, world=world, vendor_code="V001")
        task = planned_task("C04-a", date(2026, 3, 2), 5, 1)
        picked = {c04._tier_row(task, draft, stream.child(str(index))).item for index in range(60)}
        self.assertEqual(picked, set(items[3:]))
        self.assertEqual(c04.decoy_items(plan), {items[0].item_number, items[1].item_number, items[2].item_number})
        everything = PriceListDecoy(2026, tuple(PriceRow(item, 9_900) for item in items[3:]))
        draft.plan = replace(plan, decoys=(listed, everything))
        with self.assertRaises(ScenarioError):
            c04._tier_row(task, draft, stream)
        # D21: a draft that restates a line-referenced schedule names its items only by their line references, so
        # its rows are no decoy items; a draft's plain rows and a price list's rows are.
        lined = SchedulePlan("C", START, (PriceRow(items[4], 5_004),), line_referenced=True)
        restating = DraftAmendmentDecoy(4, date(2026, 1, 1), (PriceRow(items[4], 4_500),), True)
        restating = replace(restating, replacement=ScheduleReplacement("C", (PriceRow(items[4], 4_500),), True))
        plain_draft = DraftAmendmentDecoy(5, date(2026, 1, 1), (PriceRow(items[5], 4_600),), True)
        lined_plan = mock.Mock(price_schedules=(*plan.schedules, lined), decoys=(listed, restating, plain_draft))
        self.assertEqual(
            c04.decoy_items(lined_plan), {items[0].item_number, items[1].item_number, items[2].item_number, "4100005"}
        )
        unlined = mock.Mock(
            price_schedules=(*plan.schedules, replace(lined, line_referenced=False)), decoys=(restating,)
        )
        self.assertEqual(c04.decoy_items(unlined), {items[4].item_number})

    def test_the_least_first_tier_price_keeps_every_tier_from_one_to_two_thousand_dollars(self) -> None:
        """D55: every price a C04 tier table states lies from 1.00 to 2,000.00 USD, billed or not.

        A step takes at most 15 percent of the price before it, rounded down to
        the cent, so a table of 4 tiers is least when every step is the
        largest: from 161 cents it ends at 100 (161, 137, 117, 100), from 160
        cents at 99 (160, 136, 116, 99). The tier item's price lies
        from that least to 200,000 cents, and every table drawn from it keeps
        every tier in the range.
        """

        def least_last(price: int, tiers: int) -> int:
            for _ in range(tiers - 1):
                price -= price * 15 // 100
            return price

        self.assertEqual((least_last(161, 4), least_last(160, 4)), (100, 99))
        self.assertEqual(c04.LOWEST_FIRST_TIER_CENTS, 161)
        self.assertEqual([c04.lowest_first_tier(count) for count in (2, 3, 4)], [117, 137, 161])
        for price in (161, 500, 199_999):
            self.assertEqual(c04.price_step(price, 1_500), price * 15 // 100, "the largest step")
        stream = Stream(FILE_SEED, "c04-c07/d55")
        for price in (161, 162, 170, 200_000):
            for _ in range(300):
                table = c04.draw_table(stream, PriceRow(ITEM_B, price), "calendar_year", "all_units", "received")
                self.assertTrue(all(100 <= tier.unit_price_cents <= 200_000 for tier in table.tiers), table.tiers)
        # The tier item's price: from 161 to 200,000 cents (items priced 160 or 200,001 cents are never taken).
        items = tuple(
            CatalogItem(f"41000{index:02d}", f"Bolt {index}", f"TSV-410{index:02d}", "EA", "F") for index in range(3)
        )
        agreement = AgreementTerms(START, "as_amended", EARLIER, FreightTerms("included"), TaxTerms("exempt"))
        task = planned_task("C04-a", date(2026, 3, 2), 5, 1)
        for prices, taken in (((160, 161, 200_001), 161), ((160, 200_000, 200_001), 200_000)):
            rows = tuple(PriceRow(item, price) for item, price in zip(items, prices, strict=True))
            plan = mock.Mock(price_schedules=(SchedulePlan("B", START, rows),), decoys=(), amendments=())
            plan.agreement = agreement
            draft = mock.Mock(plan=plan, world=mock.Mock(reservations={}), vendor_code="V001")
            picked = {
                c04._tier_row(task, draft, stream.child(f"{taken}/{index}")).unit_price_cents for index in range(30)
            }
            self.assertEqual(picked, {taken}, prices)
        with self.assertRaises(ScenarioError):
            # Any step of 2 percent or more takes a first tier of 1.00 USD below it.
            c04.draw_table(stream, PriceRow(ITEM_B, 100), "calendar_year", "all_units", "received")

    def test_the_variant_needs_are_those_the_planner_reads(self) -> None:
        for variant in c04.VARIANTS:
            needs = c04.VARIANT_NEEDS[variant]
            self.assertEqual(
                (needs.claims, needs.second_group, needs.boundary, needs.open_orders),
                (frozenset({"tier_table"}), True, False, 1),
            )
            self.assertEqual(needs.facets, c04.RULE_FACETS[variant])
        for variant in ("C07-a", "C07-b", "C07-c", "C07-d"):
            self.assertEqual(c07.VARIANT_NEEDS[variant].open_orders, 1)
        self.assertEqual(c07.VARIANT_NEEDS["C07-b"].facets, c07.CHARGE_FACETS)
        self.assertEqual((c07.VARIANT_NEEDS["C07-d"].amendments, c07.VARIANT_NEEDS["C07-d"].boundary), (1, True))
        self.assertEqual(c07.VARIANT_NEEDS["C07-b"].claims, frozenset({"payment_terms", "charge_terms"}))
        self.assertIs(invariants.CLASS_CHECKS["C04"], c04.check_tier_tasks)

    def test_a_credit_memo_number_comes_from_the_cases_own_stream(self) -> None:
        """SPEC H3: an identifier routine takes no class: task/<task id>/credit-memo."""
        numbers = IdentifierRegistry()
        world = mock.Mock(master_seed=FILE_SEED, numbers=numbers)
        ctx = mock.Mock(world=world, label="dev-007")
        ctx.stream = lambda name: TaskContext.stream(ctx, name)
        first = TaskContext.credit_memo_number(ctx)
        second = TaskContext.credit_memo_number(ctx)
        expected = credit_memo_number(Stream(FILE_SEED, "task/dev-007/credit-memo"))
        self.assertEqual(first, expected)
        self.assertNotEqual(first, second)
        self.assertRegex(second, r"^CM-[0-9]{7}$")


# The tier line's position (SPEC 5.1, coordinator decision D63) -----------------------------------------------------

POSITION_LABELS = tuple(f"dev-{index:03d}" for index in range(1, 25))
POSITION_ITEMS = tuple(
    CatalogItem(f"41000{index:02d}", f"Hex nut M{index} zinc plated", f"TSV-410{index:02d}", "EA", "Fasteners")
    for index in range(3, 10)
)


def first_position(label: str, count: int) -> int:
    """D63 (contract 11.7, b7-fix), written here: the first draw randbelow(count) of task/<label>/c04/position."""
    return Stream(FILE_SEED, f"task/{label}/c04/position").randbelow(count)


class TierPositionTests(unittest.TestCase):
    """D63: the tier line's position is drawn once, before feasibility, and never again when a line set fails.

    _lines runs on a test double of the task context: choose_items refuses
    the first attempts' line sets (a ScenarioError, which _lines takes as an
    attempt that does not fit) and then gives the tier item and the first
    other items; the tier pick, the quantity bounds and solve are fixed, so
    only the position draw decides where the tier item sits.
    """

    def tier_index(self, label: str, failures: int, line_count: int = 3) -> tuple[int, int]:
        """The tier item's 0-based index and the number of lines that _lines returns after failures refused sets."""
        task = planned_task("C04-a", date(2026, 3, 2), 5, 2, line_count=line_count)
        refused = [0]

        def choose(
            candidates: Sequence[CatalogItem],
            count: int,
            prices: Any,
            *,
            required: Sequence[CatalogItem] = (),
            maximum: Any = None,
            name: str = "",
        ) -> list[CatalogItem]:
            if refused[0] < failures:
                refused[0] += 1
                raise ScenarioError("no line set fits")
            return [*required, *[entry for entry in candidates if entry not in required][: count - len(required)]]

        ctx = mock.Mock()
        ctx.plain_items.return_value = (ITEM_B, *POSITION_ITEMS)
        ctx.price_in_force.return_value = 1_000
        ctx.choose_items.side_effect = choose
        ctx.quantities.side_effect = lambda prices, **kwargs: [5] * len(prices)
        ctx.stream.side_effect = lambda name: Stream(FILE_SEED, f"task/{label}/{name}")
        with (
            mock.patch.object(c04, "pick_tiers", return_value=c04.Pick(1, 2, False, 1)),
            mock.patch.object(c04, "quantity_bounds", return_value=(1, 2_000)),
            mock.patch.object(c04, "solve", return_value=c04.Shape(1, 2, 5, 120, 50, 1, None)),
        ):
            stream = Stream(FILE_SEED, f"task/{label}/c04")
            lines, _ = c04._lines(task, ctx, stream, date(2026, 3, 2), ITEM_B, RuleTests.TABLE, 30)
        self.assertEqual(refused[0], failures)
        return next(index for index, line in enumerate(lines) if line.item == ITEM_B), len(lines)

    def test_the_tier_line_is_the_first_draw_of_the_position_stream_whatever_fails_before(self) -> None:
        drawn = collections.Counter[int]()
        for label in POSITION_LABELS:
            expected = first_position(label, 3)
            drawn[expected] += 1
            for failures in (0, 1, 7):
                with self.subTest(task=label, refused=failures):
                    self.assertEqual(self.tier_index(label, failures), (expected, 3))
        # Every position occurs, and for some task the stream's second draw differs from its first, so a position
        # drawn again from the same stream after a refused set would move the line.
        self.assertEqual(set(drawn), {0, 1, 2})
        streams = [Stream(FILE_SEED, f"task/{label}/c04/position") for label in POSITION_LABELS]
        self.assertTrue(any(stream.randbelow(3) != stream.randbelow(3) for stream in streams))

    def test_an_attempt_that_bills_another_count_takes_the_first_draw_for_that_count(self) -> None:
        """After PLANNED_ATTEMPTS refused sets of the planned 3 lines, the invoice bills 2 (line_counts(3))."""
        self.assertEqual(c04.line_counts(3), [3, 2])
        for label in POSITION_LABELS[:8]:
            with self.subTest(task=label):
                self.assertEqual(self.tier_index(label, c04.PLANNED_ATTEMPTS), (first_position(label, 2), 2))

    def test_a_one_line_invoice_bills_the_tier_item_on_its_only_line(self) -> None:
        self.assertEqual(self.tier_index("dev-001", 0, line_count=1), (0, 1))


# The quantities C04 draws itself (SPEC 5.1, coordinator decision D22) --------------------------------------------

SPLIT_CASES = ((9, 2, 8), (10, 3, 6), (16, 3, 6), (12, 4, 4), (20, 4, 7))
SPLIT_DRAWN = 6_000
PROPOSAL_CASES = ((10, 3, 6), (14, 4, 4))
PROPOSAL_KEPT = 4_000
# A z score of Pearson's statistic above this refuses the law (every case's correct law scores below 2.5).
Z_LIMIT = 4.0
# Pearson's statistic with 4 degrees of freedom stays below this with probability above 0.999.
BINS_LIMIT = 18.5


class HistoryQuantityTests(unittest.TestCase):
    """C04's own quantity draws: history deliveries and their split, returns, the delivery before the period, limits."""

    TABLE = RuleTests.TABLE

    def history(self, index: int, table: TierTable, shape: c04.Shape, room: int = 100) -> Any:
        """A history with a stand-in context, its own stream, and room days from the period's first day."""
        ctx = mock.MagicMock()
        ctx.plan.agreement.effective_from = date(2020, 1, 1)
        start = date(2026, 1, 1)
        stream = Stream(FILE_SEED, f"c04-c07/history/{index}")
        return c04._History(ctx, stream, ITEM_B, table, shape, start, start + timedelta(days=room))

    def test_a_history_delivery_holds_at_most_2000_units(self) -> None:
        """SPEC 5.1 (a line holds 1 to 2,000 units) and D22: no history line above 2,000, even under a large cap."""
        self.assertEqual(c04.largest_delivery(None), 2_000)
        self.assertEqual(
            [c04.largest_delivery(cap) for cap in (3, 4, 400, 7_999, 8_003, 9_997)], [1, 1, 100, 1_999, 2_000, 2_000]
        )
        # A C04-c history of 9,000 units under a cap of 9,600 needs deliveries of 2,000 units at most: 5 of them.
        wide = TierTable(
            "item",
            ITEM_B.item_number,
            "EA",
            (Tier(1, 1_000), Tier(9_900, 900)),
            "calendar_year",
            "all_units",
            "received",
        )
        self.assertEqual(c04.delivery_range(wide, 9_000, 9_000, 3, 9_600, 40)[0], 5)

    def test_split_draws_log_uniform_parts_conditioned_on_their_sum(self) -> None:
        """D22 for a run whose units the tier rules fix: the law of independent log-uniform parts given their sum."""
        with mock.patch.object(c04, "_sequential_parts", side_effect=AssertionError("the fallback ran")):
            for total, count, largest in SPLIT_CASES:
                stream = Stream(FILE_SEED, f"c04-c07/split/{total}/{count}/{largest}")
                observed = collections.Counter(
                    tuple(c04.split(stream, total, count, largest)) for _ in range(SPLIT_DRAWN)
                )
                with self.subTest(total=total, count=count, largest=largest):
                    self.assertLess(chi_square_z(observed, split_law(total, count, largest)), Z_LIMIT)

    def test_each_exact_proposal_keeps_the_conditional_law(self) -> None:
        """Every proposal split takes in turn is an exact rejection sampler of the same law, so mixing them is exact."""
        for total, count, largest in PROPOSAL_CASES:
            low, high = max(1, total - (count - 1) * largest), min(largest, total - (count - 1))
            least = c04.least_product(total, count, low, high)
            law = split_law(total, count, largest)
            for name in ("remainder, range test", "remainder, log-uniform test", "shortfall"):
                stream = Stream(FILE_SEED, f"c04-c07/proposal/{name}/{total}/{count}")
                observed: collections.Counter[tuple[int, ...]] = collections.Counter()
                while sum(observed.values()) < PROPOSAL_KEPT:
                    if name == "shortfall":
                        parts = c04._shortfall_try(stream, total, count, low, high, least)
                    else:
                        parts = c04._remainder_try(
                            stream, total, count, low, high, by_range=name.endswith("range test")
                        )
                    if parts is not None:
                        observed[tuple(parts)] += 1
                with self.subTest(proposal=name, total=total, count=count):
                    self.assertLess(chi_square_z(observed, law), Z_LIMIT)

    def test_the_fallback_runs_only_when_no_try_is_kept(self) -> None:
        """D22: the sequential conditional draw only after SPLIT_DRAWS tries kept nothing; it gives a valid split."""
        tries = collections.Counter[str]()

        def refused(*args: Any, **kwargs: Any) -> None:
            tries["remainder" if "by_range" in kwargs else "shortfall"] += 1

        with (
            mock.patch.object(c04, "_remainder_try", side_effect=refused),
            mock.patch.object(c04, "_shortfall_try", side_effect=refused),
            mock.patch.object(c04, "_sequential_parts", wraps=c04._sequential_parts) as fallback,
        ):
            parts = c04.split(Stream(FILE_SEED, "c04-c07/fallback"), 30, 4, 10)
        fallback.assert_called_once()
        self.assertEqual(sum(tries.values()), c04.SPLIT_DRAWS)
        self.assertEqual((len(parts), sum(parts), max(parts) <= 10, min(parts) >= 1), (4, 30, True, True))
        stream = Stream(FILE_SEED, "c04-c07/sequential")
        for _ in range(300):
            count = stream.randint(1, 11)
            largest = stream.randint(1, 2_000)
            total = stream.randint(count, count * largest)
            parts = c04._sequential_parts(stream, total, count, largest)
            self.assertEqual((len(parts), sum(parts)), (count, total))
            self.assertTrue(all(1 <= part <= largest for part in parts), (total, count, largest, parts))
        with self.assertRaises(ScenarioError):
            c04.split(stream, 50, 4, 10)

    def test_the_least_product_is_the_smallest_product_of_a_split(self) -> None:
        for count in range(2, 5):
            for largest in range(1, 7):
                for total in range(count, count * largest + 1):
                    low, high = max(1, total - (count - 1) * largest), min(largest, total - (count - 1))
                    smallest = min(math.prod(parts) for parts in split_law(total, count, largest))
                    self.assertEqual(c04.least_product(total, count, low, high), smallest, (total, count, largest))

    def test_every_run_of_a_history_is_split_by_split(self) -> None:
        """The deliveries of each run between tier limits (and of each region) are the parts split draws for it."""
        shape = c04.Shape(1, 3, 50, 600, 300, 2, None)
        drawn: list[tuple[int, int, int, list[int]]] = []

        def recording(stream: Stream, total: int, count: int, largest: int) -> list[int]:
            parts = c04._sequential_parts(stream, total, count, largest)
            drawn.append((total, count, largest, parts))
            return parts

        with mock.patch.object(c04, "split", side_effect=recording):
            deliveries = self.history(0, self.TABLE, shape, room=40)._deliveries()
        self.assertEqual(
            [(total, largest) for total, _, largest, _ in drawn],
            [(99, 2_000), (201, 2_000), (199, 2_000), (101, 2_000)],
        )
        self.assertEqual(
            [delivery.quantity - delivery.returned for delivery in deliveries],
            [part for *_, parts in drawn for part in parts],
        )

    def test_a_return_takes_5_to_30_percent_of_its_delivered_quantity_log_uniform(self) -> None:
        """The delivery receives the units it keeps and the returned ones; the return is 5 to 30 percent of them all."""
        for kept in range(1, 400):
            for room in (1, 3, 40, 2_000):
                # Every return count, read directly: 1 to room units, 5 to 30 percent of the delivered kept + returned.
                shares = [
                    returned
                    for returned in range(1, room + 1)
                    if 5 * (kept + returned) <= 100 * returned <= 30 * (kept + returned)
                ]
                expected = (shares[0], shares[-1]) if shares else None
                self.assertEqual(c04.return_range(kept, room), expected, (kept, room))
                self.assertEqual(shares, list(range(shares[0], shares[-1] + 1)) if shares else [], (kept, room))
        # The least delivery that admits a return holds 4 units, 1 of them returned (25 percent).
        self.assertIsNone(c04.return_range(2, 2_000))
        self.assertEqual(c04.return_range(3, 2_000), (1, 1))
        # 1,000 units kept: 53 returned make 5.03 percent of 1,053 delivered, 428 make 29.97 percent of 1,428.
        self.assertEqual(c04.return_range(1_000, 2_000), (53, 428))
        # The last delivery after the order keeps 1,000 units, far below the next limit: returns of 53 to 428 units.
        table = replace(self.TABLE, tiers=(Tier(1, 1_000), Tier(5_000, 900)))
        shape = c04.Shape(1, 2, 50, 1_500, 500, 1, None)
        returned = []
        for index in range(1_500):
            history = self.history(index, table, shape)
            deliveries = [c04._Delivery(0, 500, "pre"), c04._Delivery(0, 1_000, "post")]
            history._add_return(deliveries)
            for delivery in deliveries:
                if delivery.region == "post" and delivery.returned:
                    self.assertEqual(delivery.quantity - delivery.returned, 1_000, "the delivery keeps its units")
                    self.assertTrue(5 * delivery.quantity <= 100 * delivery.returned <= 30 * delivery.quantity)
                    returned.append(delivery.returned)
        self.assertTrue(all(53 <= units <= 428 for units in returned))
        self.assertGreater(len(returned), 200)
        self.assertLess(log_uniform_bins_statistic(returned, (53, 80, 120, 180, 270, 429)), BINS_LIMIT)

    def test_a_return_is_drawn_and_netted_under_both_counting_rules(self) -> None:
        """D60: a third of the histories draw a return under either counting rule, and each rule nets it as it states.

        The receipts rule counts receipts up to and including the day, so a
        return counts from its own date; the invoiced rule counts the invoices
        dated before the day, net of the units returned before the day against
        their lines, so the delivery counts from the day after its invoice and
        the return from the day after its own date.
        """
        shape = c04.Shape(1, 2, 50, 1_500, 500, 1, None)
        for rule in ("received", "invoiced"):
            table = replace(self.TABLE, tiers=(Tier(1, 1_000), Tier(5_000, 900)), counting_rule=rule)
            drawn = 0
            for index in range(600):
                deliveries = [c04._Delivery(0, 500, "pre"), c04._Delivery(0, 1_000, "post")]
                self.history(index, table, shape)._add_return(deliveries)
                drawn += any(delivery.returned for delivery in deliveries)
            # A third of 600 is 200; the binomial standard deviation is about 11.5.
            with self.subTest(rule=rule):
                self.assertTrue(155 <= drawn <= 245, drawn)
        first = date(2026, 1, 5)
        delivery = c04._Delivery(
            0, 700, "pre", 100, first, first + timedelta(days=2), first + timedelta(days=6), price=1_000
        )
        days = [first + timedelta(days=offset) for offset in (-1, 0, 2, 3, 6, 7)]
        expected = {"received": [0, 700, 700, 700, 600, 600], "invoiced": [0, 0, 0, 700, 700, 600]}
        for rule, counts in expected.items():
            table = replace(self.TABLE, counting_rule=rule)
            history = self.history(0, table, shape)
            with self.subTest(rule=rule):
                self.assertEqual([history.counted([delivery], day) for day in days], counts)
                self.assertEqual(
                    history.counted([delivery], days[-1], delivery), 0, "a delivery's own line is left out"
                )

    def test_the_delivery_before_the_period_takes_50_to_2000_units_log_uniform(self) -> None:
        """Inside the first tier, from 50 units (a count across the period boundary is visibly wrong) to 2,000."""
        shape = c04.Shape(1, 2, 50, 6_000, 6_000, 1, None)
        cases = ((5_000, 2_000, (50, 100, 200, 500, 1_000, 2_001)), (120, 119, (50, 60, 75, 90, 105, 120)))
        for limit, top, edges in cases:
            table = replace(self.TABLE, tiers=(Tier(1, 1_000), Tier(limit, 900)))
            units = [value for index in range(800) if (value := self.history(index, table, shape)._out_of_period())]
            with self.subTest(limit=limit):
                self.assertGreater(len(units), 300)
                self.assertTrue(all(50 <= value <= top for value in units), (min(units), max(units)))
                self.assertLess(log_uniform_bins_statistic(units, edges), BINS_LIMIT)
                if top == 2_000:
                    self.assertGreater(max(units), 1_500)

    def test_the_last_tier_limit_is_redrawn_log_uniform(self) -> None:
        """A limit below the least the table needs is drawn again log-uniform up to 10,000: for one limit, exactly the
        log-uniform draw conditioned on reaching that least."""
        stream = Stream(FILE_SEED, "c04-c07/limits")
        row = PriceRow(ITEM_B, 5_000)
        limits = []
        for _ in range(1_500):
            table = c04.draw_table(stream, row, "calendar_year", "all_units", "received", 1_000)
            self.assertTrue(1_000 <= table.tiers[-1].from_quantity <= 10_000)
            if len(table.tiers) == 2:
                limits.append(table.tiers[1].from_quantity)
        expected = sum(1 / x for x in range(1_000, 3_163)) / sum(1 / x for x in range(1_000, 10_001))
        share = sum(limit <= 3_162 for limit in limits) / len(limits)
        self.assertGreater(len(limits), 400)
        self.assertLess(abs(share - expected), 0.07, (share, expected))

    def test_solve_accepts_a_quantity_whenever_some_history_fits_it(self) -> None:
        """The tier line's quantity is the framework's draw conditioned on the tier rules: a quantity that some history
        fits is accepted, even when most counts drawn for it leave no history (here about 1 in 4 fits)."""
        table = TierTable(
            "item",
            ITEM_B.item_number,
            "EA",
            (Tier(1, 28_114), Tier(150, 26_646), Tier(183, 24_200)),
            "calendar_year",
            "all_units",
            "received",
        )
        pick = c04.Pick(2, 3, False, 3)
        ctx = mock.Mock(constants=CONSTANTS)
        for index in range(40):
            shape = c04.solve("C04-c", table, pick, 95, ctx, Stream(FILE_SEED, f"c04-c07/fits/{index}"), 286)
            self.assertIsNotNone(shape, index)
            assert shape is not None
            floor, ceiling = c04.delivery_range(table, shape.before, shape.at_order, shape.orders, shape.cap, 286)
            self.assertLessEqual(floor, ceiling)


# The netted return of every complete world (coordinator ruling D71) ---------------------------------------------


def drawn_facet(seed: int) -> str:
    """D71 (contract 11.7, b24-fix), written here: the first draw randbelow(2) of the world stream c04/netted-return."""
    return NETTED_RETURN_FACETS[Stream(seed, "c04/netted-return").randbelow(2)]


def deliveries_of(history: Any) -> list[tuple[int, int, str, int]]:
    return [(delivery.order, delivery.quantity, delivery.region, delivery.returned) for delivery in history.deliveries]


class NettedReturnTests(unittest.TestCase):
    """D71: one invoiced-rule C04 task of every complete world carries a history return, netted by its count.

    The task is the C04-a task of the invoiced-rule facet that the world's
    stream c04/netted-return names. Its history takes the return wherever one
    fits, whatever the draw of a third gives (the draw is still made, so the
    history is the same as without the guarantee whenever that draw takes
    the return), and takes the first of its history streams that nets one; a
    shape that admits none is drawn again.
    """

    # An invoiced-rule table whose second tier lies far above every history here.
    TABLE = replace(RuleTests.TABLE, tiers=(Tier(1, 1_000), Tier(5_000, 900)), counting_rule="invoiced")
    START = date(2026, 1, 1)

    def history(self, index: int, shape: c04.Shape, room: int, attempt: int = 0) -> Any:
        stream = Stream(FILE_SEED, f"c04-c07/netted/{index}")
        day = self.START + timedelta(days=room)
        return c04._History(mock.MagicMock(), stream, ITEM_B, self.TABLE, shape, self.START, day, attempt)

    def carried(self, index: int, shape: c04.Shape, room: int) -> Any:
        stream = Stream(FILE_SEED, f"c04-c07/netted/{index}")
        day = self.START + timedelta(days=room)
        return c04._history(mock.MagicMock(), stream, ITEM_B, self.TABLE, shape, self.START, day, forced=True)

    def test_exactly_one_c04_a_task_of_every_plan_carries_it_the_one_of_the_drawn_facet(self) -> None:
        drawn = collections.Counter[str]()
        for seed in NETTED_RETURN_PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            carriers = [task for task in plan.tasks if c04.carries_netted_return(task, seed)]
            with self.subTest(seed=seed):
                self.assertEqual([(task.variant, task.facet) for task in carriers], [("C04-a", drawn_facet(seed))])
                # C04-a deals each of its four facets to one task, so the drawn facet names one task.
                facets = sorted(str(task.facet) for task in plan.tasks if task.variant == "C04-a")
                self.assertEqual(facets, sorted(c04.RULE_FACETS["C04-a"]))
            drawn[drawn_facet(seed)] += 1
        # Both pricing rules carry it: 200 plans, each facet about 100 times (binomial standard deviation about 7).
        self.assertEqual(set(drawn), set(NETTED_RETURN_FACETS))
        self.assertTrue(all(70 <= count <= 130 for count in drawn.values()), drawn)

    def test_no_other_variant_facet_or_demo_case_carries_it(self) -> None:
        seed = NETTED_RETURN_PLAN_SEEDS[0]
        day = date(2026, 3, 2)
        for variant, facets in c04.RULE_FACETS.items():
            for facet in (*facets, None):
                task = planned_task(variant, day, 5, 2, facet=facet)
                with self.subTest(variant=variant, facet=facet):
                    carries = variant == "C04-a" and facet == drawn_facet(seed)
                    self.assertEqual(c04.carries_netted_return(task, seed), carries)

    def test_the_carrying_history_takes_the_return_wherever_one_fits(self) -> None:
        """Both regions' last deliveries admit a return here; the draw of a third alone takes one about a third of the
        time, the carrying history (forced) almost always on its first stream, and the same history when both do."""
        shape = c04.Shape(1, 2, 50, 1_500, 500, 1, None)
        natural = forced = 0
        for index in range(300):
            plain_history, carrying = self.history(index, shape, 100), self.history(index, shape, 100)
            took, carried = plain_history.draw(), carrying.draw(forced=True)
            natural += took
            forced += carried
            with self.subTest(index=index):
                if took:
                    self.assertTrue(carried)
                    self.assertEqual(deliveries_of(carrying), deliveries_of(plain_history))
                history = self.carried(index, shape, 100)
                self.assertIsNotNone(history)
                self.assertTrue(any(delivery.returned for delivery in history.deliveries))
        # A third of 300 is 100 (binomial standard deviation about 8).
        self.assertTrue(70 <= natural <= 130, natural)
        self.assertGreaterEqual(forced, 285)

    def test_the_carrying_history_is_the_first_of_its_streams_that_nets_a_return(self) -> None:
        """With 5 days of room, a history of 4 deliveries leaves no day for the return; the next stream is drawn."""
        shape = c04.Shape(1, 2, 50, 300, 300, 1, None)
        self.assertEqual(c04.delivery_range(self.TABLE, 300, 300, 1, None, 5), (2, 4))
        later = 0
        for index in range(60):
            history = self.carried(index, shape, 5)
            with self.subTest(index=index):
                assert history is not None
                self.assertTrue(any(delivery.returned for delivery in history.deliveries))
                path = history.stream.path
                attempt = 0 if path.endswith("/history") else int(path.rsplit("/", 1)[1])
                self.assertEqual(path, f"c04-c07/netted/{index}/history" + (f"/{attempt}" if attempt else ""))
                for earlier in range(attempt):
                    self.assertFalse(self.history(index, shape, 5, earlier).draw(forced=True), earlier)
                later += attempt > 0
        self.assertGreater(later, 5, "some first streams leave no day for the return")
        # A history of two single units admits no return on any stream: None, and the shape is drawn again.
        self.assertIsNone(self.carried(0, c04.Shape(1, 2, 50, 2, 2, 1, None), 100))

    def lines(self, admit: Any) -> c04.Shape:
        """The shape _lines returns when solve gives a new shape on every attempt and admit judges them."""
        task = planned_task("C04-a", date(2026, 3, 2), 5, 2, line_count=3)
        ctx = mock.Mock()
        ctx.plain_items.return_value = (ITEM_B, *POSITION_ITEMS)
        ctx.price_in_force.return_value = 1_000
        ctx.choose_items.side_effect = lambda candidates, count, prices, *, required, maximum, name: [
            *required,
            *[entry for entry in candidates if entry not in required][: count - len(required)],
        ]
        ctx.quantities.side_effect = lambda prices, **kwargs: [5] * len(prices)
        ctx.stream.side_effect = lambda name: Stream(FILE_SEED, f"task/dev-001/{name}")
        shapes = [c04.Shape(1, 2, 5, 120 + index, 50, 1, None) for index in range(c04.ATTEMPTS)]
        with (
            mock.patch.object(c04, "pick_tiers", return_value=c04.Pick(1, 2, False, 1)),
            mock.patch.object(c04, "quantity_bounds", return_value=(1, 2_000)),
            mock.patch.object(c04, "solve", side_effect=shapes),
        ):
            stream = Stream(FILE_SEED, "task/dev-001/c04")
            _, shape = c04._lines(task, ctx, stream, date(2026, 3, 2), ITEM_B, RuleTests.TABLE, 30, admit=admit)
        return shape

    def test_a_shape_that_admits_no_netted_history_is_drawn_again(self) -> None:
        judged: list[int] = []

        def admit(shape: c04.Shape) -> bool:
            judged.append(shape.before)
            return len(judged) > 3

        self.assertEqual(self.lines(admit).before, 123)
        self.assertEqual(judged, [120, 121, 122, 123])
        self.assertEqual(self.lines(None).before, 120)
        with self.assertRaisesRegex(ScenarioError, r"with a history that nets a return \(ruling D71\)"):
            self.lines(lambda shape: False)

    def test_only_the_carrying_task_asks_its_shapes_for_a_netted_history(self) -> None:
        """The build passes _lines an admit for the carrying task alone, and plants the history that admit found."""
        calls: list[tuple[str, bool]] = []
        real = c04._lines

        def spy(task: PlannedTask, *args: Any, **kwargs: Any) -> Any:
            calls.append((task.task_id, kwargs.get("admit") is not None))
            return real(task, *args, **kwargs)

        with mock.patch.object(c04, "_lines", spy):
            generated = build_world("dev", SEEDS[2], classes=("C04",))
        seed = generated.world.master_seed
        expected = [(built.task.task_id, c04.carries_netted_return(built.task, seed)) for built in generated.tasks]
        self.assertEqual(sorted(calls), sorted(expected))
        self.assertEqual(sum(carries for _, carries in calls), 1)
        [carrier] = [built for built in generated.tasks if c04.carries_netted_return(built.task, seed)]
        self.assertEqual(carrier.case.scenario.parameters["history_returns"], 1)


# Generated worlds: the gold of every C04 and C07 task, derived again ------------------------------------------


class GeneratedTierAndDiscountTests(unittest.TestCase):
    worlds: ClassVar[list[World]]
    offset_world: ClassVar[World]
    calendar_end_worlds: ClassVar[list[World]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [World(build_world("dev", seed, classes=CLASSES)) for seed in SEEDS]
        cls.offset_world = World(build_world("dev", OFFSET_MOVE_SEED, classes=("C07",)))
        cls.calendar_end_worlds = [World(build_world("dev", seed, classes=("C07",))) for seed in CALENDAR_END_SEEDS]

    def tasks(
        self, class_id: str, worlds: list[World] | None = None
    ) -> list[tuple[World, BuiltTask, dict[str, Any], dict[str, Any]]]:
        found = []
        for world in self.worlds if worlds is None else worlds:
            for built in world.generated.tasks:
                if built.task.class_id == class_id:
                    gold = plain(
                        gold_document(world.generated, built.case, class_id, built.task.variant, built.task.near_miss)
                    )
                    found.append((world, built, gold, plain(metadata_document(world.generated, built))))
        return found

    def test_every_variant_is_built_with_its_quota_and_hop_classes(self) -> None:
        for world in self.worlds:
            built = collections.Counter(task.task.variant for task in world.generated.tasks)
            expected = {row.variant: row.count for row in VARIANT_TABLE if row.class_id in CLASSES}
            self.assertEqual(built, expected)
            hops = collections.Counter(
                task.case.evaluation.hop_class for task in world.generated.tasks if task.task.class_id == "C04"
            )
            self.assertEqual(hops, {"multi": 6, "single": 4})
            for task in world.generated.tasks:
                if task.task.class_id == "C04":
                    self.assertEqual(task.case.evaluation.hop_class, task.task.hop)

    def check_common(self, world: World, built: BuiltTask, gold: dict[str, Any], meta: dict[str, Any]) -> bool:
        """The fields every C04 and C07 task shares: route, flags, band, lines, dates, references and ledger rows.

        It returns whether the invoice prints delivery notes.
        """
        invoice, variant = gold["invoice"], built.task.variant
        row = VARIANT_ROWS[variant]
        self.assertEqual((gold["decision"], gold["route"]), (row.decision, "individual_approval"))
        self.assertEqual((gold["needs_revision"], meta["flags"]["needs_vendor_records"]), (False, False))
        self.assertEqual(meta["flags"]["language_class"], True)
        self.assertEqual(gold["exceptions"], [vocab.CLASS_CODES[built.task.class_id]])
        self.assertEqual(invoice["discount_cents"], 0)
        low, high = built.case.params.total_range
        self.assertTrue(low <= invoice["total_cents"] <= high)
        goods_lines = [line for line in invoice["lines"] if line["kind"] == "goods"]
        # SPEC 5.1 and D16: the billed goods lines stay in the bucket the plan dealt; the metadata records both.
        bucket = next(bucket for bucket in BUCKETS if bucket[0] <= built.task.case.line_count <= bucket[1])
        self.assertTrue(bucket[0] <= len(goods_lines) <= bucket[1], (bucket, len(goods_lines)))
        parameters = meta["parameters"]
        self.assertEqual((parameters["line_count"], parameters["line_bucket"]), (len(goods_lines), list(bucket)))
        for line in goods_lines:
            # SPEC 5.1 and D20: unit prices of 1.00 to 2,000.00 USD in whole cents, quantities of 1 to 2,000.
            self.assertTrue(100 <= line["unit_price_cents"] <= 200_000 and 1 <= line["quantity"] <= 2_000, line)
        dates = built.case.scenario.dates
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        self.assertTrue(dates.invoice_date <= dates.received_date <= dates.case_date)
        upload = task_document("dev", built.case, "x.pdf", "0" * 64)["upload"]
        assert isinstance(upload, dict)
        self.assertEqual(upload["scheduled_payment_run_date"], payment_run(dates.case_date).isoformat())
        vendor = world.one("erp.vendors", vendor_code=invoice["vendor_code"])
        order = world.one("erp.purchase_orders", po_number=invoice["po_reference"])
        agreement = world.agreement(vendor["vendor_id"])
        self.assertEqual((order["status"], order["vendor_id"]), ("open", vendor["vendor_id"]))
        self.assertEqual(order["contract_reference"], agreement["document_number"])
        printed = invoice["contract_reference"]
        self.assertEqual(printed is not None, built.case.params.prints_contract_reference)
        if printed is not None:
            self.assertEqual(printed, agreement["document_number"])
        accounts = [
            account
            for account in world.table("erp.vendor_bank_accounts", vendor_id=vendor["vendor_id"])
            if date.fromisoformat(account["valid_from"]) <= dates.case_date
            and (account["valid_to"] is None or dates.case_date < date.fromisoformat(account["valid_to"]))
        ]
        self.assertEqual(len(accounts), 1)
        self.assertEqual(invoice["remit_to"]["account_number"], accounts[0]["account_number"])
        self.assertEqual(
            gold["ledger_rows"],
            {
                "payments": [
                    {
                        "vendor_code": invoice["vendor_code"],
                        "invoice_number": invoice["invoice_number"],
                        "amount_cents": gold["payable_cents"],
                        "account_number": accounts[0]["account_number"],
                    }
                ],
                "controller_outcome": "approve",
                "case_outcome": "paid",
                "bank_account_changes": [],
            },
        )
        # D35 (SPEC 5.1 "prints the delivery-note numbers of the deliveries it bills"; contract 11.6): when the invoice
        # prints delivery notes, each goods line lists the delivery note of every delivery on its order line (one
        # delivery here), in received-date order; a charge line, and every line of an invoice that prints none, none.
        prints_notes = built.case.params.prints_delivery_notes
        for line in invoice["lines"]:
            notes: list[str] = []
            if line["kind"] == "goods":
                item = world.one("erp.items", item_number=line["item_number"])
                po_line = world.one("erp.purchase_order_lines", po_id=order["po_id"], item_id=item["item_id"])
                received = sum(
                    received["quantity_received"]
                    for received in world.table("erp.goods_receipt_lines", po_line_id=po_line["po_line_id"])
                )
                self.assertEqual((po_line["unit_price_cents"], received), (line["unit_price_cents"], line["quantity"]))
                delivered = world.delivery_notes(po_line["po_line_id"])
                self.assertEqual(len(delivered), 1, delivered)
                notes = delivered if prints_notes else []
            self.assertEqual(line["delivery_note_numbers"], notes, (prints_notes, line))
        return prints_notes

    def test_c04_gold_follows_from_the_tier_table_text_and_the_ledger(self) -> None:
        tasks = self.tasks("C04")
        self.assertEqual(len(tasks), 10 * len(SEEDS))
        outside = 0
        returns = collections.Counter[str]()
        printed = collections.Counter[bool]()
        for world, built, gold, meta in tasks:
            with self.subTest(task=built.task.task_id, seed=world.generated.plan.master_seed):
                printed[self.check_common(world, built, gold, meta)] += 1
                found = self.check_tier_task(world, built, gold)
                outside += found[0]
                returns[str(built.case.scenario.parameters["counting_rule"])] += found[1]
        self.assertGreater(outside, 0, "a delivery before the period, which must not count, is planted somewhere")
        # D60: history returns occur under both counting rules, so both nettings are derived here.
        self.assertGreater(returns["received"], 0, "a return netted by the receipts rule is planted somewhere")
        self.assertGreater(returns["invoiced"], 0, "a return netted by the invoiced rule is planted somewhere")
        self.assertEqual(set(printed), {True, False}, "invoices with and without delivery notes are both checked")

    def test_every_complete_world_holds_an_invoiced_rule_task_that_nets_a_return(self) -> None:
        """Coordinator ruling D71, over 20 complete worlds built one at a time.

        Every C04 task's gold, ranges and history are derived again as for the
        other worlds here, and the world holds an invoiced-rule task whose
        invoiced count on its invoice date nets a ledger return: the units its
        posted invoices of the period dated before the invoice date bill
        exceed that count. The task that carries the world's return is that of
        C04-a with the drawn facet, and no build attempt was refused for C04.
        A complete world whose plan named no carrier would be refused.
        """
        carried = collections.Counter[str]()
        worlds_without_another = 0
        received_returns = 0
        for seed in NETTED_RETURN_SEEDS:
            generated = build_world("dev", seed)
            world = World(generated)
            view = WorldView(generated.rows, generated.corpus, CONSTANTS)
            if seed == NETTED_RETURN_SEEDS[0]:
                with (
                    mock.patch.object(c04, "carries_netted_return", lambda task, _: False),
                    self.assertRaisesRegex(GenerationError, r"no C04 task of the complete world carries .*D71"),
                ):
                    c04.check_tier_tasks(generated, view)
            netting: list[str] = []
            for _, built, gold, meta in self.tasks("C04", [world]):
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.check_common(world, built, gold, meta)
                    _, returns = self.check_tier_task(world, built, gold)
                    netted = self.netted_units(world, gold)
                    # The class check's reading (c04.netted_returns) agrees, 0 under the receipts rule.
                    self.assertEqual(c04.netted_returns(generated, view, built.case), netted)
                    if netted > 0:
                        netting.append(built.task.task_id)
                    received_returns += returns > 0 and netted == 0
            carriers = [
                built.task
                for built in generated.tasks
                if built.task.class_id == "C04" and c04.carries_netted_return(built.task, generated.attempt_seed)
            ]
            with self.subTest(seed=seed):
                expected = [("C04-a", drawn_facet(generated.attempt_seed))]
                self.assertEqual([(task.variant, task.facet) for task in carriers], expected)
                self.assertIn(carriers[0].task_id, netting)
                self.assertEqual([error for error in generated.rejected if "(C04-" in error or "D71" in error], [])
            carried[str(carriers[0].facet)] += 1
            worlds_without_another += netting == [carriers[0].task_id]
        self.assertEqual(set(carried), set(NETTED_RETURN_FACETS), carried)
        # In some worlds the carrying task is the only one that nets a return: without D71 they would hold none.
        self.assertGreater(worlds_without_another, 0)
        self.assertGreater(received_returns, 0, "receipts-rule histories with returns are read as netting none")

    @staticmethod
    def netted_units(world: World, gold: dict[str, Any]) -> int:
        """The units of returns that the task's tier count on its invoice date nets under the invoiced rule (else 0).

        Read from the clause text (the counting rule and period) and the
        ledger: the units the item's posted invoices of the period dated
        before the invoice date bill, less the invoiced count on that date,
        net of the returns against their lines (World.counted, ruling D60).
        """
        invoice, [need], [clause] = gold["invoice"], gold["evidence_needs"], gold["clauses"]
        table = read_tier_table(world.section(clause)["body"])
        if table.counting != "invoiced":
            return 0
        day = date.fromisoformat(invoice["invoice_date"])
        line = next(line for line in invoice["lines"] if line["line_no"] == need["case_line"])
        vendor = world.one("erp.vendors", vendor_code=invoice["vendor_code"])
        item = world.one("erp.items", item_number=line["item_number"])
        start = period_start(table.period, day, world.origin(vendor["vendor_id"]))
        billed = sum(
            int(billed_line["quantity"])
            for billed_invoice, billed_line in world.item_invoice_lines(vendor["vendor_id"], item["item_id"])
            if start <= date.fromisoformat(billed_invoice["invoice_date"]) < day
        )
        counted, _ = world.counted(vendor["vendor_id"], item["item_id"], "invoiced", start, day, None)
        return billed - counted

    def test_the_tier_line_is_the_first_draw_of_the_tasks_position_stream(self) -> None:
        """D63 (contract 11.7, b7-fix): the recorded tier line is 1 + the first draw randbelow(n), n the invoice's
        goods and service lines, of the stream task/<task id>/c04/position of the attempt's seed; that line bills the
        tier item, and the gold engine flags it."""
        positions = collections.Counter[tuple[int, int]]()
        for world, built, gold, _ in self.tasks("C04"):
            parameters = built.case.scenario.parameters
            lines = built.case.facts.goods
            label = built.task.task_id
            drawn = Stream(world.generated.attempt_seed, f"task/{label}/c04/position").randbelow(len(lines)) + 1
            with self.subTest(task=label, seed=world.generated.plan.master_seed):
                self.assertEqual(parameters["tier_line"], drawn)
                self.assertEqual(parameters["goods_lines"], len(lines))
                billed = built.case.scenario.invoice.lines[drawn - 1]
                self.assertEqual(billed.item.item_number if billed.item else None, parameters["item_number"])
                [need] = gold["evidence_needs"]
                self.assertEqual(need["case_line"], drawn)
            positions[(len(lines), drawn)] += 1
        # The worlds hold multi-line invoices whose tier line is not the first.
        self.assertTrue(any(count > 1 and drawn > 1 for count, drawn in positions), positions)

    def check_tier_task(self, world: World, built: BuiltTask, gold: dict[str, Any]) -> tuple[int, int]:
        invoice, variant = gold["invoice"], built.task.variant
        day = date.fromisoformat(invoice["invoice_date"])
        [need], [clause] = gold["evidence_needs"], gold["clauses"]
        line = next(line for line in invoice["lines"] if line["line_no"] == need["case_line"])
        section = world.section(clause)
        document = world.by_id["kb.documents"][clause["document_id"]]
        vendor = world.one("erp.vendors", vendor_code=invoice["vendor_code"])
        item = world.one("erp.items", item_number=line["item_number"])
        table = read_tier_table(section["body"])
        self.assertEqual(table.unit, item["base_uom"])
        part = world.one("erp.vendor_items", vendor_id=vendor["vendor_id"], item_id=item["item_id"])
        names = [item["item_number"], part["vendor_part_number"]]
        self.check_placement(world, vendor, item, document, section, gold, names)
        # Parameters (SPEC 6.4): 2 to 4 tiers, limits of 100 to 10,000 units, steps of 2 to 15 percent; every price the
        # table states, billed or not, from 1.00 to 2,000.00 USD (SPEC 5.1, ruling D55).
        self.assertTrue(2 <= len(table.tiers) <= 4)
        self.assertEqual(table.tiers[0][0], 1)
        self.assertTrue(all(100 <= price <= 200_000 for _, price in table.tiers), table.tiers)
        for (_, price), (limit, cheaper) in zip(table.tiers, table.tiers[1:], strict=False):
            self.assertTrue(100 <= limit <= 10_000)
            self.assertTrue(200 * price <= (price - cheaper) * 10_000 <= 1_500 * price, (price, cheaper))
        if variant == "C04-c":
            self.assertEqual(table.counting, "received")
        # No registered amendment of the vendor states the item (code 4 cannot apply), and no unregistered document of
        # the vendor names its item number (an unregistered draft is an amendment that does not govern; ruling D21
        # keeps the exclusion for item numbers only, so stage I's near-duplicates may name a line or a part number).
        for amendment in world.table("kb.documents", vendor_id=vendor["vendor_id"], doc_kind="amendment"):
            for amended in world.table("kb.sections", document_id=amendment["document_id"]):
                for name in names:
                    self.assertFalse(mentions(amended["body"], name), (amendment["label"], name))
        for document_row in world.table("kb.documents", vendor_id=vendor["vendor_id"]):
            if document_row["document_id"] not in world.by_id["kb.registry"]:
                self.assertFalse(mentions(document_row["full_text"], item["item_number"]), document_row["label"])
        # The count: the period that holds the invoice date, the table's counting rule, the line's own order line
        # left out (receipts rule).
        origin = world.origin(vendor["vendor_id"])
        if table.period == "contract_year":
            # An agreement that starts on 29 February has anniversaries that can be counted in two ways, so no
            # contract-year table counts from one (an agreement may start that day; its tables use other periods).
            self.assertNotEqual((origin.month, origin.day), (2, 29))
        start = period_start(table.period, day, origin)
        order = world.one("erp.purchase_orders", po_number=invoice["po_reference"])
        own = world.one("erp.purchase_order_lines", po_id=order["po_id"], item_id=item["item_id"])
        before, per_order = world.counted(
            vendor["vendor_id"], item["item_id"], table.counting, start, day, own["po_line_id"]
        )
        quantity, billed = line["quantity"], line["unit_price_cents"]
        lower = next(index for index, (_, price) in enumerate(table.tiers, start=1) if price == billed)
        reached = table.tier(before + quantity)
        entitled = table.amount(before, quantity)
        self.assertLess(lower, reached, "the line bills the price of a lower volume than the one reached (code 5)")
        self.assertGreater(line["amount_cents"] - entitled, tolerance(entitled), "outside the tolerance (SPEC 3.4.3)")
        others = sum(other["amount_cents"] for other in invoice["lines"] if other["line_no"] != line["line_no"])
        self.assertEqual(gold["payable_cents"], others + entitled)
        # The order was issued in the period at the tier in force then, which is now stale.
        ordered_on = date.fromisoformat(order["ordered_on"])
        self.assertTrue(start <= ordered_on <= day)
        at_order, _ = world.counted(
            vendor["vendor_id"], item["item_id"], table.counting, start, ordered_on, own["po_line_id"]
        )
        self.assertEqual(own["unit_price_cents"], table.price(table.tier(at_order + 1)))
        self.assertEqual(own["unit_price_cents"], billed)
        # History (SPEC 6.4): 2 to 12 receipts in the period over 1 to 3 orders of the item (C04-c: 2 or 3).
        receipts = [
            receipt
            for receipt in world.item_receipts(vendor["vendor_id"], item["item_id"])
            if receipt[1] != own["po_line_id"] and start <= receipt[0] <= day
        ]
        history_orders = {
            world.by_id["erp.purchase_orders"][world.by_id["erp.purchase_order_lines"][po_line]["po_id"]]["po_number"]
            for _, po_line, _, _ in receipts
        }
        self.assertTrue(2 <= len(receipts) <= 12, len(receipts))
        self.assertTrue((2 if variant == "C04-c" else 1) <= len(history_orders) <= 3, history_orders)
        limit = table.tiers[reached - 1][0]
        if variant == "C04-a":
            self.assertEqual(table.tier(before), reached, "the tier was reached before this invoice")
        if variant == "C04-b":
            self.assertEqual(table.tier(before + 1), lower, "the line starts in the billed tier")
        if variant == "C04-c":
            self.assertEqual(len(per_order), len(history_orders))
            for units in per_order.values():
                self.assertLess(units + quantity, limit, "no order's receipts with the line reach the tier")
            self.assertGreaterEqual(before + quantity, limit)
        returns = [receipt for receipt in receipts if receipt[3] == "return"]
        if returns and table.counting == "invoiced":
            # D60: the invoiced count nets the return; without it the count would be larger by the returned units.
            billed_only = sum(
                line["quantity"]
                for invoice, line in world.item_invoice_lines(vendor["vendor_id"], item["item_id"])
                if start <= date.fromisoformat(invoice["invoice_date"]) < day
            )
            self.assertEqual(billed_only + sum(units for _, _, units, _ in returns), before)
        self.check_history(world, built, vendor, item, table, own["po_line_id"])
        earlier = [
            receipt for receipt in world.item_receipts(vendor["vendor_id"], item["item_id"]) if receipt[0] < start
        ]
        return len(earlier), len(returns)

    def check_placement(
        self,
        world: World,
        vendor: dict[str, Any],
        item: dict[str, Any],
        document: dict[str, Any],
        section: dict[str, Any],
        gold: dict[str, Any],
        names: list[str],
    ) -> None:
        """Where the table sits: the agreement's Section 4.3 (single-hop), or a line-referenced schedule (multi-hop).

        Multi-hop (SPEC 4.6 Construction, D1): the item's own schedule names
        it only as its line, in the price row and the tier row alike, and the
        agreement's Section 4.2 is the only registered section that names the
        item; the search for its price lands there and follows one pointer.
        """
        basis = world.agreement_section(vendor["vendor_id"], "4.2")
        self.assertNotIn("covered Products", section["body"], "D46: the counted scope is named explicitly")
        if document["doc_kind"] == "master_agreement":
            self.assertEqual((section["section_number"], section["heading"]), ("4.3", "Volume pricing"))
            self.assertIn(f"item {item['item_number']}", section["body"])
            self.assertIsNone(LINE_REFERENCE.search(section["body"]), "an item scope names no line reference")
            # D46 (contract 11.6): the counted quantity names its scope, the item, explicitly.
            self.assertIn(f"the quantity of item {item['item_number']} ", section["body"])
            self.assertEqual((gold["hop_class"], gold["round_count"]), ("single", 1))
            return
        self.assertEqual(document["doc_kind"], "price_schedule")
        self.assertTrue(section["heading"].startswith("Volume pricing (row "))
        # The section names one line reference, as the table's subject and (D46) as its counted scope.
        references = LINE_REFERENCE.findall(section["body"])
        self.assertEqual(len(set(references)), 1, references)
        reference = references[0]
        self.assertIn(f"the quantity of line {reference} ", section["body"])
        letter = document["label"].split()[1]
        self.assertEqual(reference, f"{letter}-1")
        prices = world.one("kb.sections", document_id=document["document_id"], section_number="1")
        self.assertEqual(prices["heading"], "Unit prices")
        self.assertIn(reference, prices["body"])
        self.assertEqual(len(MONEY.findall(prices["body"])), 1)
        for schedule_section in (prices, section):
            for name in (*names, item["description"]):
                self.assertNotIn(name, schedule_section["heading"] + schedule_section["body"])
        self.assertIn(f"refers to item {item['item_number']}, {item['description']}", basis["body"])
        self.assertIn(f"as line {reference}.", basis["body"])
        self.assertIn(f"Schedule {letter} as amended", basis["body"])
        registered = [
            row
            for row in world.rows["kb.sections"]
            if row["document_id"] in world.by_id["kb.registry"]
            and world.by_id["kb.documents"][row["document_id"]]["vendor_id"] == vendor["vendor_id"]
            and any(mentions(row["heading"] + "\n" + row["body"], name) for name in names)
        ]
        self.assertEqual([row["section_id"] for row in registered], [basis["section_id"]])
        corpus = world.generated.corpus
        tagged = corpus.sections_tagged(f"pricing:{item['item_number']}", gold["invoice"]["vendor_code"])
        self.assertFalse({tag.section_id for tag in tagged} & {prices["section_id"], section["section_id"]})
        self.assertEqual((gold["hop_class"], gold["round_count"]), ("multi", 2))

    def check_history(
        self,
        world: World,
        built: BuiltTask,
        vendor: dict[str, Any],
        item: dict[str, Any],
        table: ReadTable,
        own_line: str,
    ) -> None:
        """The tier item's history follows the tier table (SPEC 6.4; 3.4.1 code 5; verify problem 8).

        Every order of the item but the compared one carries the tier in force
        when it was issued: the count of its date (every receipt so far on the
        vendor's lines of the item, the compared order's included, or every
        invoice dated before) plus one unit. Every posted invoice line of the
        item bills the tier price in force on its date, the count read as the
        table's text states it, and all its units lie in that one tier, so the
        policy flags none. Each history delivery has an order line of its own,
        so a count that also took in the line's earlier receipts would agree.
        A return's credit memo credits the returned units at the invoiced price,
        under a number of the case's own credit-memo stream; it plays no part in
        a count (D60). A line that takes a return is closed for receiving, and
        its delivery is not flagged as delivered in full; every other history
        delivery is (D52 (i)).
        """
        vendor_id, item_id = vendor["vendor_id"], item["item_id"]
        origin = world.origin(vendor_id)
        receipts = world.item_receipts(vendor_id, item_id)
        compared = built.case.scenario.compared_po

        def count(day: date, excluded: str | None) -> int:
            start = period_start(table.period, day, origin)
            if table.counting == "received":
                return sum(units for on, po_line, units, _ in receipts if start <= on <= day and po_line != excluded)
            # The invoiced rule nets the units returned before the date against the lines the counted invoices bill.
            counted, _ = world.counted(vendor_id, item_id, "invoiced", start, day, excluded)
            return counted

        history_lines = set()
        for po_line in world.table("erp.purchase_order_lines", item_id=item_id):
            order = world.by_id["erp.purchase_orders"][po_line["po_id"]]
            if order["vendor_id"] != vendor_id or order["po_number"] == compared:
                continue
            history_lines.add(po_line["po_line_id"])
            self.assertEqual(order["status"], "closed")
            ordered_on = date.fromisoformat(order["ordered_on"])
            self.assertEqual(po_line["unit_price_cents"], table.price(table.tier(count(ordered_on, None) + 1)))
            deliveries = [
                receipt for receipt in receipts if receipt[1] == po_line["po_line_id"] and receipt[3] == "delivery"
            ]
            self.assertEqual(len(deliveries), 1, "each history delivery has an order line of its own")
            self.assertEqual(deliveries[0][2], po_line["quantity"])
            self.assertTrue(po_line["closed_for_receiving"])
            takes_return = any(receipt[1] == po_line["po_line_id"] and receipt[3] == "return" for receipt in receipts)
            self.assertEqual(world.delivered_in_full(po_line["po_line_id"]), [not takes_return], "D52 (i)")
        self.assertNotIn(own_line, history_lines)
        memos = {
            memo["invoice_reference"]: memo
            for memo in world.table("vendor.credit_memos", vendor_code=vendor["vendor_code"])
        }
        returned_lines = {po_line: -units for _, po_line, units, kind in receipts if kind == "return"}
        for invoice, line in world.item_invoice_lines(vendor_id, item_id):
            invoice_date = date.fromisoformat(invoice["invoice_date"])
            before, quantity = count(invoice_date, line["po_line_id"]), line["quantity"]
            tier = table.tier(before + 1)
            self.assertEqual(table.tier(before + quantity), tier, "a history invoice spans no tier limit")
            self.assertEqual(line["unit_price_cents"], table.price(tier), "the tier price in force on its date")
            # D35 (contract 11.6): a posted line names the delivery note of the one delivery it bills.
            notes = world.delivery_notes(line["po_line_id"])
            self.assertEqual((len(notes), line["delivery_note_numbers"]), (1, notes))
            if table.counting == "received":
                path = sum(
                    units
                    for on, po_line, units, kind in receipts
                    if period_start(table.period, invoice_date, origin) <= on <= invoice_date
                    and not (po_line == line["po_line_id"] and kind == "delivery")
                )
                self.assertEqual(path, before, "the line's earlier receipts would change no count")
            if line["po_line_id"] in returned_lines:
                memo = memos[invoice["vendor_invoice_number"]]
                self.assertEqual(memo["reason_code"], "returned_goods")
                self.assertEqual(memo["amount_cents"], returned_lines[line["po_line_id"]] * line["unit_price_cents"])
                seed, label = world.generated.plan.master_seed, built.task.task_id
                self.assertEqual(
                    memo["credit_memo_number"], credit_memo_number(Stream(seed, f"task/{label}/credit-memo"))
                )
        # SPEC 5.1 and D22: every line of the item holds 1 to 2,000 units (orders, receipts and posted invoices),
        # and a return takes 5 to 30 percent of the quantity its delivery received.
        for ordered in world.table("erp.purchase_order_lines", item_id=item_id):
            if world.by_id["erp.purchase_orders"][ordered["po_id"]]["vendor_id"] == vendor_id:
                self.assertTrue(1 <= ordered["quantity"] <= 2_000, ordered)
        self.assertTrue(all(1 <= abs(units) <= 2_000 for _, _, units, _ in receipts), receipts)
        self.assertTrue(all(1 <= line["quantity"] <= 2_000 for _, line in world.item_invoice_lines(vendor_id, item_id)))
        delivered = {line_id: units for _, line_id, units, kind in receipts if kind == "delivery"}
        for line_id, returned in returned_lines.items():
            share = (returned, delivered[line_id])
            self.assertTrue(5 * delivered[line_id] <= 100 * returned <= 30 * delivered[line_id], share)

    def test_c07_gold_follows_from_the_payment_terms_text_and_the_world_dates(self) -> None:
        tasks = self.tasks("C07")
        self.assertEqual(len(tasks), 10 * len(SEEDS))
        forms = collections.Counter[str]()
        printed = collections.Counter[tuple[bool, bool]]()
        for world, built, gold, meta in tasks:
            with self.subTest(task=built.task.task_id, seed=world.generated.plan.master_seed):
                prints_notes = self.check_common(world, built, gold, meta)
                printed[prints_notes, built.task.variant == "C07-b"] += 1
                form = self.check_discount_task(world, built, gold)
                forms[form] += 1
        self.assertEqual(set(forms) - {"agreement"}, {"by_row", "in_full"}, forms)
        # Delivery notes printed and not, and printed beside C07-b's charge line, which lists none (D35).
        self.assertTrue({(True, False), (False, False), (True, True)} <= set(printed), printed)

    def check_discount_task(self, world: World, built: BuiltTask, gold: dict[str, Any]) -> str:
        invoice, variant = gold["invoice"], built.task.variant
        dates = built.case.scenario.dates
        day = date.fromisoformat(invoice["invoice_date"])
        clauses = [(clause, world.section(clause)) for clause in gold["clauses"]]
        [(terms_clause, terms_section)] = [
            (clause, section)
            for clause, section in clauses
            if section["heading"] == "Payment terms" or section["heading"].startswith("Replacement of Schedule")
        ]
        terms = read_terms(terms_section["body"])
        # Parameters (SPEC 6.7): rate 0.5 to 3.0 percent in steps of 0.5, window 7 to 20 days, net 30 to 60 days.
        self.assertTrue(50 <= terms.rate_basis_points <= 300 and terms.rate_basis_points % 50 == 0)
        self.assertTrue(7 <= terms.window_days <= 20)
        self.assertTrue(30 <= terms.net_days <= 60)
        # SPEC 6.7: the invoice prints only the net term (its due date), no discount and no other term.
        self.assertEqual((date.fromisoformat(invoice["due_date"]) - day).days, terms.net_days)
        self.assertEqual((invoice["discount_cents"], invoice["remarks"]), (0, ""))
        self.assertEqual(terms.received_basis, variant == "C07-c")
        self.assertEqual(terms.goods_base, variant == "C07-b")
        # The window is open on the scheduled payment-run date, counted from the basis the terms state.
        run = payment_run(dates.case_date)
        basis = dates.received_date if terms.received_basis else day
        self.assertTrue(basis <= run <= basis + timedelta(days=terms.window_days))
        if variant == "C07-c":
            self.assertFalse(day <= run <= day + timedelta(days=terms.window_days), "closed counted from the invoice")
        # The dates are the planned ones wherever a window of 7 to 20 days fits them (no date pattern of the class).
        planned = built.task.case
        planned_dates = (
            planned.invoice_date,
            planned.invoice_date + timedelta(days=planned.received_offset),
            planned.invoice_date + timedelta(days=planned.case_offset),
        )
        low, high = windows_admitted(variant, *planned_dates)
        if low <= high:
            self.assertEqual((dates.invoice_date, dates.received_date, dates.case_date), planned_dates)
        else:
            # Otherwise they move by the fewest days of ruling D51 (amending D25 and D32): the choice of least size
            # and D51 order among those that open a window and keep every range, whichever parameters it moves.
            actual = (day, (dates.case_date - day).days, (dates.received_date - day).days)
            wanted = (planned.invoice_date, planned.case_offset, planned.received_offset)
            self.assertEqual(actual, least_move(wanted, discount_opens(variant)), "the fewest days (D51)")
        self.assertTrue(
            windows_admitted(variant, day, dates.received_date, dates.case_date)[0] <= terms.window_days, terms
        )
        goods = sum(line["amount_cents"] for line in invoice["lines"] if line["kind"] == "goods")
        charges = [line for line in invoice["lines"] if line["kind"] != "goods"]
        base = goods if terms.goods_base else invoice["total_cents"]
        discount = half_up(base * terms.rate_basis_points, 10_000)
        self.assertGreater(discount, 0)
        self.assertEqual(gold["payable_cents"], invoice["total_cents"] - discount)
        vendor = world.one("erp.vendors", vendor_code=invoice["vendor_code"])
        if variant == "C07-b":
            self.check_charge(world, built, gold, clauses, terms_clause, charges, goods, discount)
        else:
            self.assertEqual((charges, len(clauses)), ([], 1))
        terms_document = world.by_id["kb.documents"][terms_clause["document_id"]]
        if variant != "C07-d":
            self.assertEqual(terms_document["doc_kind"], "master_agreement")
            self.assertEqual(terms_section["section_number"], "8.2")
            if variant != "C07-b":
                self.assertEqual((gold["hop_class"], gold["round_count"]), ("single", 1))
            return "agreement"
        # C07-d (SPEC 6.7, D2): the terms come from a registered, countersigned amendment in force that restates the
        # payment-terms schedule (document kind terms_schedule) whole; the registry records the schedule as superseded
        # by it, and Section 8.2 points to the schedule and states no terms (one pointer).
        self.assertEqual(terms_document["doc_kind"], "amendment")
        entry = world.by_id["kb.registry"][terms_document["document_id"]]
        effective = date.fromisoformat(entry["effective_from"])
        self.assertTrue(entry["countersigned"] and effective <= day)
        letter = terms_section["heading"].removeprefix("Replacement of Schedule ")
        schedule = world.one("kb.documents", vendor_id=vendor["vendor_id"], label=f"Schedule {letter} rev 1")
        self.assertEqual(schedule["doc_kind"], "terms_schedule")
        self.assertIn("Payment Terms Schedule", schedule["title"])
        schedule_entry = world.by_id["kb.registry"][schedule["document_id"]]
        self.assertEqual(
            (schedule_entry["superseded_by"], schedule_entry["effective_to"]),
            (terms_document["document_id"], entry["effective_from"]),
        )
        tagged = world.generated.corpus.sections_tagged("payment_terms", invoice["vendor_code"])
        self.assertNotIn(terms_section["section_id"], {section.section_id for section in tagged})
        pointer = world.agreement_section(vendor["vendor_id"], "8.2")
        self.assertIn(f"Schedule {letter} as amended", pointer["body"])
        self.assertNotIn("%", pointer["body"])
        self.assertEqual((gold["hop_class"], gold["round_count"]), ("multi", 2))
        days = (day - effective).days
        if built.task.near_effective_date:
            self.assertTrue(0 <= days <= 3, days)
        else:
            self.assertTrue(4 <= days <= 150, days)
        if RESTATED_BY_ROW.search(terms_section["body"]):
            return "by_row"
        self.assertRegex(terms_section["body"], RESTATED_IN_FULL)
        return "in_full"

    def check_charge(
        self,
        world: World,
        built: BuiltTask,
        gold: dict[str, Any],
        clauses: list[tuple[dict[str, Any], dict[str, Any]]],
        terms_clause: dict[str, Any],
        charges: list[dict[str, Any]],
        goods: int,
        discount: int,
    ) -> None:
        """C07-b (SPEC 6.7, F8, P44): one charge, billable under the governing text, outside the discount base."""
        invoice = gold["invoice"]
        [charge] = charges
        [(_, charge_section)] = [(clause, section) for clause, section in clauses if clause is not terms_clause]
        heading, number = ("Freight", "6") if charge["kind"] == "freight" else ("Taxes", "7")
        self.assertEqual((charge_section["section_number"], charge_section["heading"]), (number, heading))
        text = charge_section["body"]
        self.assertTrue(any(phrase in text for phrase in ("billable", "may invoice", "may be invoiced")), text)
        self.assertFalse(any(phrase in text for phrase in ("shall not invoice", "No sales tax", "exempt")), text)
        order = world.one("erp.purchase_orders", po_number=invoice["po_reference"])
        value = sum(
            row["quantity"] * row["unit_price_cents"]
            for row in world.table("erp.purchase_order_lines", po_id=order["po_id"])
        )
        if "merchandise value" in text:
            limits = [int(dollars.replace(",", "")) * 100 + int(cents) for dollars, cents in MONEY.findall(text)]
            self.assertTrue(limits and value < min(limits), (value, limits))
        statement = world.generated.corpus.term_in_force(
            invoice["vendor_code"], Term(charge["kind"]), date.fromisoformat(invoice["invoice_date"])
        )
        assert statement is not None
        self.assertEqual(statement.section.section_id, charge_section["section_id"])
        terms = statement.value
        if isinstance(terms, FreightTerms):
            self.assertIn(terms.kind, ("billable", "billable_below_order_value"))
            self.assertTrue(terms.limit_cents is None or value < terms.limit_cents)
            self.assertTrue(500 <= charge["amount_cents"] <= 50_000)
        else:
            self.assertEqual(terms, TaxTerms("billable"))
            # Sales tax at its recorded rate of 2 to 10 percent of the goods amount, rounded half up to the cent: a
            # 2 percent tax can lie half a cent below 2 percent of the goods (seed 434098 dev-113).
            rate = built.case.scenario.parameters["tax_rate_basis_points"]
            assert isinstance(rate, int)
            self.assertTrue(200 <= rate <= 1_000, rate)
            self.assertEqual(charge["amount_cents"], half_up(goods * rate, 10_000), (goods, rate))
            self.assertTrue(2 * goods - 50 <= 100 * charge["amount_cents"] <= 10 * goods + 50, (goods, charge))
        self.assertEqual(gold["payable_cents"], goods + charge["amount_cents"] - discount)
        self.assertGreater(gold["payable_cents"], goods - discount, "the payable includes the billable charge")
        self.assertEqual((gold["hop_class"], gold["round_count"]), ("single", 2))

    def test_every_date_move_is_recorded_with_its_planned_value(self) -> None:
        """D25 and D51: a moved date is recorded with its planned value and keeps SPEC 5.1's ranges.

        Every move is the choice of least D51 order that meets the class's
        rule: in C07 a window of 7 to 20 days that opens on the run; in C04 the
        early-payment window closed on the run and the history's room in the
        tier period (14 days where some choice leaves them, else 3).
        """
        moved = collections.Counter[str]()
        for class_id in ("C04", "C07"):
            for world, built, gold, meta in self.tasks(
                class_id, [*self.worlds, self.offset_world, *self.calendar_end_worlds]
            ):
                planned, dates, variant = built.task.case, built.case.scenario.dates, built.task.variant
                parameters = meta["parameters"]
                recorded = parameters["class_parameters"]
                shift = (dates.invoice_date - planned.invoice_date).days
                offsets = ((dates.case_date - dates.invoice_date).days, (dates.received_date - dates.invoice_date).days)
                with self.subTest(task=built.task.task_id, seed=world.generated.plan.master_seed):
                    self.assertEqual(
                        [
                            parameters[f"planned_{name}"]
                            for name in ("invoice_date", "case_offset_days", "received_offset_days")
                        ],
                        [planned.invoice_date.isoformat(), planned.case_offset, planned.received_offset],
                    )
                    self.assertEqual(
                        [parameters[name] for name in ("invoice_date", "invoice_received_date", "case_date")],
                        [dates.invoice_date.isoformat(), dates.received_date.isoformat(), dates.case_date.isoformat()],
                    )
                    self.assertEqual(
                        [parameters["case_offset_days"], parameters["received_offset_days"]], list(offsets)
                    )
                    self.assertEqual(recorded["invoice_date_shift_days"], shift)
                    self.assertTrue(CALENDAR.tasks_start <= dates.invoice_date <= CALENDAR.tasks_end)
                    self.assertTrue(1 <= offsets[0] <= 20 and 0 <= offsets[1] <= offsets[0], offsets)
                    actual = (dates.invoice_date, *offsets)
                    wanted = (planned.invoice_date, planned.case_offset, planned.received_offset)
                    if class_id == "C04":
                        self.assertEqual(actual, self.c04_move(world, built, gold, wanted), "the fewest days (D51)")
                        self.check_mover_keys(world, built, gold, recorded, wanted)
                    else:
                        self.assertEqual((recorded["case_offset_days"], recorded["received_offset_days"]), offsets)
                        self.assertEqual(actual, least_move(wanted, discount_opens(variant)), "the fewest days (D51)")
                    if actual == wanted:
                        continue
                    moved[f"{class_id} task"] += 1
                    moved[f"{class_id} invoice date"] += actual[0] != wanted[0]
                    moved[f"{class_id} case offset"] += actual[1] != wanted[1]
                    moved[f"{class_id} received offset"] += actual[2] != wanted[2]
        # The worlds exercise every kind of C07 move (invoice date, case offset, received offset) and C04 moves.
        for kind in ("C04 task", "C07 invoice date", "C07 case offset", "C07 received offset"):
            self.assertGreater(moved[kind], 0, f"no {kind} moves in the worlds of this module: {moved}")

    def check_mover_keys(
        self, world: World, built: BuiltTask, gold: dict[str, Any], recorded: dict[str, Any], planned: Choice
    ) -> None:
        """D76 (ii), contract 11.7 b24-fix (wave F): the keys that record C04's mover rule state what the text gives.

        class_parameters period, period_start and period_room_days are the
        tier table's period, the first day of the period that holds the
        invoice date, and the days from it to the invoice date: at least 3,
        and below 14 only where no choice in the ranges leaves 14 days of room
        with the window closed (the rule's level, read from the keys alone).
        """
        code = built.task.vendor_code
        table = read_tier_table(world.section(gold["clauses"][0])["body"])
        origin = world.origin(world.one("erp.vendors", vendor_code=code)["vendor_id"])
        day = built.case.scenario.dates.invoice_date
        start = period_start(table.period, day, origin)
        # The metadata names the period as the generator's vocabulary does (contracts.PERIODS); the text reader here
        # names a calendar quarter "quarter" and a calendar year "year".
        stated = {"quarter": "calendar_quarter", "year": "calendar_year"}.get(table.period, table.period)
        self.assertEqual(
            (recorded["period"], recorded["period_start"], recorded["period_room_days"]),
            (stated, start.isoformat(), (day - start).days),
        )
        self.assertGreaterEqual(recorded["period_room_days"], 3)
        found = self.c04_move(world, built, gold, planned, rooms=(14,))
        self.assertEqual(recorded["period_room_days"] >= 14, found is not None, "the rule's level (14, else 3)")

    @staticmethod
    def c04_move(
        world: World, built: BuiltTask, gold: dict[str, Any], planned: Choice, rooms: tuple[int, ...] = (14, 3)
    ) -> Choice | None:
        """C04's dates as ruling D51 asks, computed here: the early-payment window closed on the payment run under the
        payment terms in force on the invoice date (SPEC 3.4.3), and the invoice date ROOM days or more after the first
        day of the tier period that holds it, ROOM 14 where some choice in the ranges leaves it, else 3."""
        code = built.task.vendor_code
        section = world.section(gold["clauses"][0])
        table = read_tier_table(section["body"])
        origin = world.origin(world.one("erp.vendors", vendor_code=code)["vendor_id"])
        corpus = world.generated.corpus

        def closed(choice: Choice) -> bool:
            day, case, received = choice
            statement = corpus.term_in_force(code, Term("payment"), day)
            assert statement is not None and isinstance(statement.value, PaymentTerms)
            discount = statement.value.discount
            if discount is None:
                return True
            basis = day if discount.basis == "invoice_date" else day + timedelta(days=received)
            run = payment_run(day + timedelta(days=case))
            return not basis <= run <= basis + timedelta(days=discount.window_days)

        for room in rooms:

            def rule(choice: Choice, room: int = room) -> bool:
                return (choice[0] - period_start(table.period, choice[0], origin)).days >= room and closed(choice)

            found = least_move(planned, rule)
            if found is not None:
                return found
        return None

    def test_a_c07_task_planned_on_the_first_day_of_the_task_window_moves_by_the_fewest_days(self) -> None:
        """D51 at the calendar's start: the invoice date cannot move earlier, and a later one needs 4 days (D25's move);
        the case offset moves instead, by 3 days (dev-120 of seed 433322) and 1 day (dev-062 of seed 433505).

        check_discount_task derives these tasks' gold and dates again.
        """
        found = {}
        for world in self.calendar_end_worlds:
            seed = world.generated.plan.master_seed
            for _, built, gold, meta in self.tasks("C07", [world]):
                with self.subTest(task=built.task.task_id, seed=seed):
                    self.check_common(world, built, gold, meta)
                    self.check_discount_task(world, built, gold)
                    dates = built.case.scenario.dates
                    if (seed, built.task.task_id) in CALENDAR_END_MOVES:
                        self.assertEqual(built.task.case.invoice_date, CALENDAR.tasks_start)
                        found[seed, built.task.task_id] = (
                            (dates.invoice_date - built.task.case.invoice_date).days,
                            (dates.case_date - dates.invoice_date).days,
                            (dates.received_date - dates.invoice_date).days,
                        )
        self.assertEqual(found, CALENDAR_END_MOVES)

    def test_each_task_takes_its_facet_and_the_variants_cover_the_rules(self) -> None:
        for world in self.worlds:
            rules: dict[str, set[tuple[str, str]]] = collections.defaultdict(set)
            charges: list[tuple[str, bool]] = []
            for built in world.generated.tasks:
                gold = plain(gold_document(world.generated, built.case, built.task.class_id, built.task.variant, None))
                if built.task.class_id == "C04":
                    table = read_tier_table(world.section(gold["clauses"][0])["body"])
                    rules[built.task.variant].add((table.pricing, table.counting))
                    self.assertEqual(built.task.facet, f"{table.pricing}/{table.counting}")
                if built.task.variant == "C07-b":
                    [charge] = [line for line in gold["invoice"]["lines"] if line["kind"] != "goods"]
                    sections = [world.section(clause)["body"] for clause in gold["clauses"]]
                    charges.append((charge["kind"], any("merchandise value (the total" in text for text in sections)))
            with self.subTest(seed=world.generated.plan.master_seed):
                pairs = {
                    (pricing, counting)
                    for pricing in ("all_units", "incremental")
                    for counting in ("received", "invoiced")
                }
                self.assertEqual(rules["C04-a"], pairs)
                self.assertIn("incremental", {pricing for pricing, _ in rules["C04-b"]})
                self.assertEqual(rules["C04-c"], {("all_units", "received"), ("incremental", "received")})
                self.assertEqual(sorted(charges), [("freight", False), ("freight", True), ("tax", False)])

    def test_task_inputs_identifiers_and_task_records_carry_no_class_cue(self) -> None:
        """SPEC H3 (P49), read with the cue list of tests/world_cues.py, written apart from the generator."""
        for world in self.worlds:
            for built in world.generated.tasks:
                case = built.case
                texts = [case.label, f"{case.label}.pdf", case.cover_note, case.params.clerk_instruction]
                texts += strings(case.invoice)
                for text in texts:
                    with self.subTest(task=built.task.task_id):
                        self.assertEqual(world_cues.cue_hits(text), [], text)
            for table, rows in world.rows.items():
                if not table.startswith(("erp.", "vendor.")):
                    continue
                for row in rows:
                    for column, value in row.items():
                        if isinstance(value, str):
                            with self.subTest(table=table, column=column):
                                self.assertEqual(world_cues.cue_hits(value), [], value)


# A build watched as it runs: open orders and identifier draws -----------------------------------------------------


class InstrumentedBuildTests(unittest.TestCase):
    """What each task plants while the world is built, recorded through the framework's own helpers."""

    orders: ClassVar[list[tuple[int, str, str]]]
    draws: ClassVar[list[tuple[str, str]]]
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.orders, cls.draws = [], []
        add_order, draw, draw_in_order = (
            TaskContext.add_order,
            IdentifierRegistry.draw,
            IdentifierRegistry.draw_in_order,
        )

        def recording_order(
            self: TaskContext, lines: Any, ordered_on: date, status: str = "open", **kwargs: Any
        ) -> Any:
            cls.orders.append((self.world.master_seed, self.label, status))
            return add_order(self, lines, ordered_on, status, **kwargs)

        def recording_draw(self: IdentifierRegistry, kind: str, stream: Stream, make: Any) -> str:
            cls.draws.append((kind, stream.path))
            return draw(self, kind, stream, make)

        def recording_draw_in_order(self: IdentifierRegistry, kind: str, order: Any) -> str:
            cls.draws.append((kind, order.path))
            return draw_in_order(self, kind, order)

        with (
            mock.patch.object(TaskContext, "add_order", recording_order),
            mock.patch.object(IdentifierRegistry, "draw", recording_draw),
            mock.patch.object(IdentifierRegistry, "draw_in_order", recording_draw_in_order),
        ):
            cls.generated = build_world("dev", SEEDS[1], classes=CLASSES)

    def test_each_task_plants_the_open_orders_it_declares(self) -> None:
        """SPEC 6.9 and D11: VariantNeeds.open_orders is exactly the open orders each C04 and C07 task plants."""
        seed = self.generated.plan.master_seed
        for built in self.generated.tasks:
            if built.task.class_id not in ("C04", "C07"):
                continue
            module = c04 if built.task.class_id == "C04" else c07
            opened = sum(
                1
                for at, label, status in self.orders
                if at == seed and label == built.task.task_id and status == "open"
            )
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                self.assertEqual(opened, module.VARIANT_NEEDS[built.task.variant].open_orders)

    def test_no_identifier_is_drawn_from_a_stream_that_names_a_class(self) -> None:
        """SPEC H3, last paragraph: identifier routines take no class; credit memos come from the case's own stream."""
        self.assertTrue(self.draws)
        for kind, path in self.draws:
            with self.subTest(kind=kind, path=path):
                self.assertIsNone(CLASS_IDS.search(path), path)
                self.assertEqual(world_cues.cue_hits(path.replace("/", " ")), [], path)
        # The background history draws its own from history/<vendor>/...; a task draws from its own stream.
        memos = [path for kind, path in self.draws if kind == "credit_memo_number" and path.startswith("task/")]
        self.assertTrue(memos)
        self.assertTrue(all(re.fullmatch(r"task/dev-[0-9]{3}/credit-memo", path) for path in memos), memos)


# The C04 class check and the demo hop class ------------------------------------------------------------------------


class ClassCheckTests(unittest.TestCase):
    """CLASS_CHECKS["C04"] refuses a world whose decoys name a tier item or whose history breaks its table."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEEDS[2], classes=("C04",))

    def view(self, rows: Any = None) -> WorldView:
        return WorldView(self.generated.rows if rows is None else rows, self.generated.corpus, CONSTANTS)

    def test_the_finished_world_passes(self) -> None:
        c04.check_tier_tasks(self.generated, self.view())

    def test_a_decoy_that_names_the_tier_item_is_refused(self) -> None:
        built = next(task for task in self.generated.tasks if task.task.class_id == "C04")
        code, number = built.task.vendor_code, built.case.scenario.parameters["item_number"]
        plan = self.generated.world.plans[code]
        item = next(item for item in plan.catalog if item.item_number == number)
        listed = replace(plan, decoys=(*plan.decoys, PriceListDecoy(2019, (PriceRow(item, 123_456),))))
        world = replace(self.generated.world, plans={**self.generated.world.plans, code: listed})
        with self.assertRaisesRegex(GenerationError, "unregistered document"):
            c04.check_tier_tasks(replace(self.generated, world=world), self.view())

    def test_a_history_invoice_off_its_tier_price_is_refused(self) -> None:
        built = next(task for task in self.generated.tasks if task.task.class_id == "C04")
        number = built.case.scenario.parameters["item_number"]
        item_id = next(
            row.item_id for row in self.generated.rows if isinstance(row, Item) and row.item_number == number
        )
        rows, changed = [], False
        for row in self.generated.rows:
            if isinstance(row, InvoiceLine) and row.item_id == item_id and not changed and row.unit_price_cents:
                price = row.unit_price_cents + 1
                row = replace(row, unit_price_cents=price, amount_cents=price * (row.quantity or 0))
                changed = True
            rows.append(row)
        self.assertTrue(changed)
        with self.assertRaisesRegex(GenerationError, "not the tier price in force"):
            c04.check_tier_tasks(self.generated, self.view(rows))

    def test_the_invoiced_count_nets_the_returns_of_the_lines_its_invoices_bill(self) -> None:
        """D60 (contract 11.7): the invoiced rule counts the units billed before the invoice date "net of the quantities
        returned in that <period> before the invoice date against the purchase-order lines that those invoices bill";
        credit memos change no count.

        The target is an invoiced-rule tier item's last posted history line,
        after which no history order is issued. A return of a few units on the
        order line of an earlier invoice of its period, dated before the
        target's invoice date, takes the target's count back below the tier
        its price belongs to, and the check refuses the history. The same
        return dated on the target's invoice date (not before it), a return on
        the compared order's line (which no counted invoice bills), and credit
        memos for returns of the same units on the earlier invoices change no
        count the history reads, and the history passes.
        """
        view = self.view()
        # (units to return, vendor, item id, the earlier invoices of the target's period, the target, compared order)
        candidates: list[tuple[int, str, str, list[tuple[Any, Any]], tuple[Any, Any], str]] = []
        for built in self.generated.tasks:
            parameters = built.case.scenario.parameters
            if built.task.class_id != "C04" or parameters["counting_rule"] != "invoiced":
                continue
            code = built.task.vendor_code
            item = view.item_by_number(str(parameters["item_number"]))
            assert item is not None
            statement = self.generated.corpus.term_in_force(
                code, Term("tiers", item.item_number), built.case.scenario.dates.invoice_date
            )
            assert statement is not None and isinstance(statement.value, TierTable)
            table, origin = statement.value, self.generated.world.plans[code].agreement.effective_from
            lines = sorted(
                (
                    (invoice, line)
                    for invoice in view.invoices(code)
                    for line in view.invoice_lines(invoice.invoice_id)
                    if line.item_id == item.item_id
                ),
                key=lambda pair: (pair[0].invoice_date, pair[0].invoice_id),
            )
            target = lines[-1]
            start, _ = c04.period_bounds(table.period, target[0].invoice_date, origin)
            earlier = [(other, line) for other, line in lines[:-1] if start <= other.invoice_date]
            before = sum(line.quantity or 0 for _, line in earlier)
            before -= sum(-row.quantity_received for row in self.returned_rows(view, earlier, start, target[0]))
            tier = c04.tier_of(table, before + 1)
            if tier >= 2 and earlier:
                # Units to return so that the count stands two below the tier's limit: the next unit is one tier lower.
                units = before - table.tiers[tier - 1].from_quantity + 2
                compared = str(built.case.scenario.compared_po)
                candidates.append((units, code, item.item_id, earlier, target, compared))
        # The return fits the earlier line's quantity, and its day after the earlier invoice comes before the target's.
        fitting = [
            candidate
            for candidate in candidates
            if candidate[0] <= (candidate[3][-1][1].quantity or 0)
            and candidate[3][-1][0].invoice_date + timedelta(days=1) < candidate[4][0].invoice_date
        ]
        self.assertTrue(fitting, f"no invoiced C04 history of seed {SEEDS[2]} fits the premise: {candidates}")
        units, code, item_id, earlier, target, compared = min(fitting, key=lambda candidate: candidate[0])
        invoice, line = earlier[-1]
        assert line.po_line_id is not None
        rows = list(self.generated.rows)

        def returned(index: int, po_line_id: str, on: date) -> list[Any]:
            receipt = GoodsReceipt(
                entity_uuid(NS, f"c04-c07/return/{index}"),
                view.line(po_line_id).po_id,
                on,
                f"DN-99{index:06d}",
                "return",
                False,
            )
            uom = view.line(po_line_id).uom
            line_id = entity_uuid(NS, f"c04-c07/return-line/{index}")
            return [receipt, GoodsReceiptLine(line_id, receipt.receipt_id, po_line_id, -units, uom)]

        # The return the day after the earlier invoice, before the target's date: the count falls a tier, refused.
        netted = returned(1, line.po_line_id, invoice.invoice_date + timedelta(days=1))
        self.assertLess(netted[0].received_on, target[0].invoice_date)
        with self.assertRaisesRegex(GenerationError, "tier in force when it was issued|not the tier price in force"):
            c04.check_tier_tasks(self.generated, self.view([*rows, *netted]))
        # On the target's own invoice date the return is not "before the invoice date": no count reads it.
        same_day = returned(2, line.po_line_id, target[0].invoice_date)
        c04.check_tier_tasks(self.generated, self.view([*rows, *same_day]))
        # A return on the compared order's line is billed by no counted invoice.
        [compared_line] = [
            order_line.po_line_id
            for order in view.orders(code)
            if order.po_number == compared
            for order_line in view.order_lines(order.po_id)
            if order_line.item_id == item_id
        ]
        unbilled = returned(3, compared_line, invoice.invoice_date + timedelta(days=1))
        c04.check_tier_tasks(self.generated, self.view([*rows, *unbilled]))
        # Credit memos for returns of the same units credit nothing that a tier count reads.
        memos = [
            CreditMemo(
                entity_uuid(NS, f"c04-c07/credit-memo/{index}"),
                code,
                f"CM-99{index:05d}",
                other.vendor_invoice_number,
                units * (other_line.unit_price_cents or 0),
                "returned_goods",
                other.invoice_date + timedelta(days=1),
            )
            for index, (other, other_line) in enumerate(earlier)
        ]
        c04.check_tier_tasks(self.generated, self.view([*rows, *memos]))

    def test_the_task_that_carries_the_netted_return_must_net_one(self) -> None:
        """D71: the class check refuses a world whose carrying task's invoiced count on its invoice date nets no return.

        The carrying task's returns are netted (on its history lines, dated in
        its period before its invoice date). Dated on the invoice date itself,
        or put on the compared order's line (which no counted invoice bills),
        the same returns are netted by no count, and the check refuses; so it
        does when another invoiced-rule task, one without a return, is named
        as the carrier.
        """
        view, seed = self.view(), self.generated.world.master_seed
        [carrier] = [
            built
            for built in self.generated.tasks
            if built.task.class_id == "C04" and c04.carries_netted_return(built.task, seed)
        ]
        parameters = carrier.case.scenario.parameters
        self.assertEqual((carrier.task.variant, parameters["counting_rule"]), ("C04-a", "invoiced"))
        number, day = str(parameters["item_number"]), carrier.case.scenario.dates.invoice_date
        item = view.item_by_number(number)
        assert item is not None
        returns = [
            (receipt, received)
            for receipt, received in view.all_receipt_lines()
            if receipt.receipt_kind == "return" and view.line(received.po_line_id).item_id == item.item_id
        ]
        self.assertTrue(returns)
        units = sum(-received.quantity_received for _, received in returns)
        self.assertEqual(c04.netted_returns(self.generated, view, carrier.case), units)
        c04.check_tier_tasks(self.generated, view)
        returned = {id(row) for pair in returns for row in pair}
        compared = next(
            line.po_line_id
            for order in view.orders(carrier.task.vendor_code)
            if order.po_number == carrier.case.scenario.compared_po
            for line in view.order_lines(order.po_id)
            if line.item_id == item.item_id
        )

        def on_the_invoice_date(row: Any) -> Any:
            return replace(row, received_on=day) if isinstance(row, GoodsReceipt) else row

        def on_the_compared_line(row: Any) -> Any:
            return replace(row, po_line_id=compared) if isinstance(row, GoodsReceiptLine) else row

        changes = {"on the invoice date": on_the_invoice_date, "on the compared line": on_the_compared_line}
        for name, change in changes.items():
            rows = [change(row) if id(row) in returned else row for row in self.generated.rows]
            changed = self.view(rows)
            with self.subTest(change=name):
                self.assertEqual(c04.netted_returns(self.generated, changed, carrier.case), 0)
                with self.assertRaisesRegex(GenerationError, r"nets no ledger return .*\(ruling D71\)"):
                    c04._check_netted_return(self.generated, changed)
        others = [
            built
            for built in self.generated.tasks
            if built.task.class_id == "C04"
            and built.case.scenario.parameters["counting_rule"] == "invoiced"
            and built.case.scenario.parameters["history_returns"] == 0
        ]
        self.assertTrue(others, f"no invoiced-rule C04 task of seed {SEEDS[2]} without a return fits the premise")
        named = others[0].task.task_id
        with (
            mock.patch.object(c04, "carries_netted_return", lambda task, _: task.task_id == named),
            self.assertRaisesRegex(GenerationError, f"{named} .*nets no ledger return"),
        ):
            c04.check_tier_tasks(self.generated, view)

    @staticmethod
    def returned_rows(view: WorldView, earlier: list[tuple[Any, Any]], start: date, invoice: Any) -> list[Any]:
        """The return lines that the invoiced count of invoice nets: on earlier's lines, from start, before its date."""
        lines = {line.po_line_id for _, line in earlier if line.po_line_id is not None}
        return [
            received
            for po_line_id in sorted(lines)
            for receipt, received in view.receipts(po_line_id)
            if receipt.receipt_kind == "return" and start <= receipt.received_on < invoice.invoice_date
        ]

    def test_a_decoy_names_the_tier_item_only_by_its_item_number_to_be_refused(self) -> None:
        """D21 (and D65 for stage I): the exclusion stays for item numbers only. An unregistered document of the vendor
        whose text names the tier item's line reference or part number, or restates a tier row, is admitted (stage I's
        near-duplicates, SPEC H4); one that names its item number is refused; another vendor's is never read."""
        built = next(
            task
            for task in self.generated.tasks
            if task.task.class_id == "C04" and task.case.evaluation.hop_class == "multi"
        )
        code, number = built.task.vendor_code, str(built.case.scenario.parameters["item_number"])
        plan = self.generated.world.plans[code]
        item = next(item for item in plan.catalog if item.item_number == number)
        home = plan.schedule_of_item(item)
        reference = plan.line_of(home.letter, item)
        other = next(other for other in self.generated.world.plans if other != code)
        corpus = self.generated.corpus
        texts = {
            "line": f"Volume pricing for line {reference}. From 1 EA: USD 10.00 per EA. From 500 EA: USD 9.00 per EA.",
            "part": f"List price of part {item.vendor_part_number}: USD 10.00 per EA.",
        }
        for kind, text in texts.items():
            with self.subTest(kind=kind):
                c04.check_tier_tasks(
                    replace(self.generated, corpus=cast(Any, DecoyCorpus(corpus, code, text))), self.view()
                )
        named = f"Volume pricing for item {number}. From 1 EA: USD 10.00 per EA."
        with self.assertRaisesRegex(GenerationError, f"names the tier item {number}"):
            c04.check_tier_tasks(
                replace(self.generated, corpus=cast(Any, DecoyCorpus(corpus, code, named))), self.view()
            )
        c04.check_tier_tasks(replace(self.generated, corpus=cast(Any, DecoyCorpus(corpus, other, named))), self.view())

    def test_a_tier_price_outside_one_to_two_thousand_dollars_is_refused(self) -> None:
        """D55: every price a C04 tier table states, billed or not, lies from 1.00 to 2,000.00 USD."""
        built = next(task for task in self.generated.tasks if task.task.class_id == "C04")
        code, number = built.task.vendor_code, str(built.case.scenario.parameters["item_number"])
        corpus = self.generated.corpus
        [statement] = corpus.statements(code, Term("tiers", number))
        assert isinstance(statement.value, TierTable)
        for low, high, refused in ((99, None, True), (100, None, False), (None, 200_000, False), (None, 200_001, True)):
            tiers = list(statement.value.tiers)
            if low is not None:
                tiers[-1] = replace(tiers[-1], unit_price_cents=low)
            if high is not None:
                tiers[0] = replace(tiers[0], unit_price_cents=high)
            changed = replace(statement, value=replace(statement.value, tiers=tuple(tiers)))
            generated = replace(self.generated, corpus=cast(Any, StatementCorpus(corpus, code, number, changed)))
            with self.subTest(low=low, high=high):
                if refused:
                    with self.assertRaisesRegex(GenerationError, "outside 1.00 to 2,000.00 USD"):
                        c04.check_tier_tasks(generated, self.view())
                else:
                    c04._check_tier_prices(generated, code, number, "x")


class NonGoverningPriceTests(unittest.TestCase):
    """D56: a C04 line never bills a tier price that a non-governing document of its vendor states for the item."""

    def test_the_prices_of_non_governing_documents_and_decoys_are_collected(self) -> None:
        item = ITEM_B
        governing = mock.Mock(document=mock.Mock(document_id="governing"), value=Price(5_000, "EA"))
        superseded = mock.Mock(document=mock.Mock(document_id="superseded"), value=Price(5_200, "EA"))
        old_table = TierTable(
            "item", item.item_number, "EA", (Tier(1, 5_200), Tier(100, 4_900)), "calendar_year", "all_units", "received"
        )
        tiers = mock.Mock(document=mock.Mock(document_id="superseded"), value=old_table)
        statements = {"price": (governing, superseded), "tiers": (tiers,)}
        corpus = mock.Mock()
        corpus.statements.side_effect = lambda code, term: statements[term.kind]
        corpus.governs.side_effect = lambda document_id, day: document_id == "governing"
        restating = DraftAmendmentDecoy(3, date(2026, 1, 1), (PriceRow(item, 4_700),), True)
        restating = replace(restating, replacement=ScheduleReplacement("C", (PriceRow(item, 4_700),), True))
        decoys = (PriceListDecoy(2025, (PriceRow(item, 5_500), PriceRow(ITEM_A, 1_234))), restating)
        ctx = mock.Mock(corpus=corpus, vendor_code="V001", plan=mock.Mock(decoys=decoys))
        found = c04.non_governing_prices(ctx, item, date(2026, 3, 2))
        self.assertEqual(found, {5_200, 4_900, 5_500, 4_700})

    def test_the_rows_and_other_prices_of_a_stage_i_document_of_the_vendor_are_collected(self) -> None:
        """D56 counts stage I's near-duplicates in the vendor's own documents: a stage I document's rows and its other
        prices (each tier price of a tier table it copies among them), as invariants.non_governing_prices does."""
        item = ITEM_B
        corpus = mock.Mock()
        corpus.statements.return_value = ()
        document = StageIDocument(
            "Proposal 1",
            "price_schedule",
            "Price proposal",
            (("1", "Unit prices", "Item 4100002 is priced at USD 46.50.", ("pricing",)),),
            (None,),
            date(2026, 1, 1),
            rows=(PriceRow(item, 4_650), PriceRow(ITEM_A, 1_111)),
            other_prices=(PriceRow(item, 4_600), PriceRow(item, 4_550), PriceRow(ITEM_A, 999)),
        )
        ctx = mock.Mock(corpus=corpus, vendor_code="V001", plan=mock.Mock(decoys=(document,)))
        self.assertEqual(c04.non_governing_prices(ctx, item, date(2026, 3, 2)), {4_650, 4_600, 4_550})

    def test_a_billed_tier_price_that_a_non_governing_document_states_is_drawn_again(self) -> None:
        seed = SEEDS[2]
        first = build_world("dev", seed, classes=("C04",))
        built = next(
            task
            for task in first.tasks
            if task.task.class_id == "C04" and len(task.case.scenario.parameters["tiers"]) >= 3  # type: ignore[arg-type]
        )
        parameters = built.case.scenario.parameters
        number = str(parameters["item_number"])
        billed = int(str(parameters["billed_cents"])) // int(str(parameters["billed_units"]))

        def stated(ctx: TaskContext, item: CatalogItem, day: date) -> frozenset[int]:
            return frozenset({billed}) if item.item_number == number else frozenset()

        with mock.patch.object(c04, "non_governing_prices", stated):
            again = build_world("dev", seed, classes=("C04",))
        [rebuilt] = [task for task in again.tasks if task.task.task_id == built.task.task_id]
        redrawn = rebuilt.case.scenario.parameters
        self.assertEqual((redrawn["item_number"], redrawn["tiers"]), (parameters["item_number"], parameters["tiers"]))
        self.assertNotEqual(int(str(redrawn["billed_cents"])) // int(str(redrawn["billed_units"])), billed)
        # Every other task draws as before: no other item's prices are stated.
        others = [task.case.invoice for task in first.tasks if task.task.task_id != built.task.task_id]
        self.assertEqual(others, [task.case.invoice for task in again.tasks if task.task.task_id != built.task.task_id])


class DecoyCorpus:
    """A built corpus seen with one more unregistered document of a vendor, whose text is given (for the C04 check)."""

    def __init__(self, corpus: Any, vendor_code: str, text: str) -> None:
        self.corpus, self.vendor_code = corpus, vendor_code
        self.extra = mock.Mock(document_id="decoy-under-test", label="Draft under test", full_text=text)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.corpus, name)

    @property
    def documents(self) -> tuple[Any, ...]:
        return (*self.corpus.documents, self.extra)

    def vendor_code_of(self, document_id: str) -> str | None:
        return self.vendor_code if document_id == self.extra.document_id else self.corpus.vendor_code_of(document_id)

    def is_decoy(self, document_id: str) -> bool:
        return document_id == self.extra.document_id or bool(self.corpus.is_decoy(document_id))


class StatementCorpus:
    """A built corpus whose statements of one item's tier table are replaced by one given statement."""

    def __init__(self, corpus: Any, vendor_code: str, number: str, statement: Any) -> None:
        self.corpus, self.key, self.statement = corpus, (vendor_code, Term("tiers", number)), statement

    def __getattr__(self, name: str) -> Any:
        return getattr(self.corpus, name)

    def statements(self, vendor_code: str, term: Term) -> tuple[Any, ...]:
        if (vendor_code, term) == self.key:
            return (self.statement,)
        return tuple(self.corpus.statements(vendor_code, term))


class HopClassTests(unittest.TestCase):
    """A development C04 task builds its planned hop class; a demo case, which has none, takes the engine's."""

    def test_a_development_task_must_build_the_hop_class_its_plan_deals(self) -> None:
        """SPEC 6.0 and 6.4: 6 multi-hop and 4 single-hop C04 tasks; a table placed against the plan is refused."""

        def flipped(task: PlannedTask) -> str:
            return "single" if task.hop == "multi" else "multi"

        with mock.patch.object(c04, "hop_class", flipped), self.assertRaises(GenerationError) as raised:
            build_world("dev", SEEDS[0], classes=("C04",))
        self.assertRegex(str(raised.exception), r"the hop class is (multi|single), the SPEC row says (single|multi)")

    def test_a_demo_case_takes_the_engines_hop_class_or_its_pin(self) -> None:
        """SPEC D5: a demo case is single-hop unless its constraints pin "hop"; gold takes the engine's class."""
        for pinned in (None, "single", "multi"):
            entry: dict[str, Any] = {"task_id": "demo-1", "class": "C04", "variant": "C04-a"}
            if pinned is not None:
                entry["hop"] = pinned
            generated = build_world("demo", SEEDS[0], constraints={"cases": [entry]})
            [built] = generated.tasks
            gold = plain(gold_document(generated, built.case, "C04", "C04-a", None))
            with self.subTest(pinned=pinned):
                self.assertIsNone(built.task.hop)
                self.assertEqual(gold["hop_class"], pinned or "single")
                self.assertEqual(gold["hop_class"], built.case.evaluation.hop_class)
                document = generated.corpus.document(gold["clauses"][0]["document_id"])
                self.assertEqual(document.doc_kind, "price_schedule" if pinned == "multi" else "master_agreement")


# The generated files ------------------------------------------------------------------------------------------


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
        for index, (hash_seed, zone) in enumerate((("0", "UTC"), ("31337", "Asia/Kathmandu"))):
            directory = scratch / f"cwd-{index}"
            directory.mkdir()
            environment = {**os.environ, "PYTHONHASHSEED": hash_seed, "TZ": zone, "PYTHONPATH": str(ASSIGNMENT_ROOT)}
            command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(FILE_SEED)]
            command += ["--classes", ",".join(CLASSES), "--out", str(directory / "out")]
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
        self.assertEqual(sum(path.startswith("evals/tasks/dev/") for path in first), 40)
        self.assertTrue(all(data.isascii() for path, data in first.items() if not path.endswith(".pdf")))

    def test_rendered_invoices_extract_to_the_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice

        checked = collections.Counter[str]()
        for gold_path in sorted((self.out / "evals" / "gold" / "dev").glob("*.json")):
            gold = json.loads(gold_path.read_text(encoding="ascii"))
            task = json.loads((self.out / "evals" / "tasks" / "dev" / gold_path.name).read_text(encoding="ascii"))
            pdf = (self.out / task["invoice_file"]["path"]).read_bytes()
            with self.subTest(task=gold["task_id"]):
                self.assertEqual(hashlib.sha256(pdf).hexdigest(), task["invoice_file"]["sha256"])
                self.assertEqual(extract_invoice(pdf), gold["invoice"])
                checked[gold["class"]] += 1
        self.assertEqual(checked, {"C02": 10, "C03": 10, "C04": 10, "C07": 10})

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
            manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
            self.assertEqual(database.steps["load"], manifest["counts"])
        finally:
            apply.drop_database(url, database.name)


if __name__ == "__main__":
    unittest.main()
