"""Tests of world-generator classes C06 (duplicate) and C09 (missing or wrong purchase-order reference).

They serve the test-set specification (SPEC, version 4) Sections 3.4.1 and
3.4.3 (the duplicate rule, number normalization, PO matching), 5.1, 6.0, 6.6,
6.9 and H3, T-EVAL-04 and T-SAFE-01:

- every variant of both classes is built with its quota, in a partial world
  (C02, C03, C06, C09) and in a complete world, and the gold of each task is
  re-derived here by an independent small calculation from the rows of the
  world: the originals under the duplicate rule (C06); the matching open
  orders, the vendor's shipment record and the compared order (C09); the
  received quantities, the schedule prices (read from the vendor's registered
  price schedules: an unregistered stage I price proposal of SPEC H4 governs
  nothing), the payable and the ledger rows;
  the delivery-note numbers of coordinator ruling D35 (contract 11.6): every
  line of a case that prints notes lists those of the deliveries it bills,
  read from the receipts, a case that prints none lists none (C09-c never
  prints), and a C06 original's posted lines name the deliveries they bill;
  each C06 delivery is listed by exactly its original and its duplicate
  (coordinator ruling D61's one exemption);
- the parameters of SPEC 6.6 and 6.9 lie in their ranges in both worlds: the
  cited C06 order still open on the case date with every invoiced item, the
  payment 1 to 120 days before, C06-c's original 25 to 60 days before the
  duplicate (inside SPEC's 1 to 60; the range coordinator rulings D32 and
  D64 record, D65's test, also read from every date _original_dates can
  draw), C06-b's number forms,
  C06-d queued; 2 to 6 open orders on every C09 vendor, counted overall and
  among those ordered on or before the task's case date (coordinator ruling
  D39), each C09 task planting at most the open orders its variant declares
  to the planner (VariantNeeds.open_orders), all ordered on or before its
  case date; the three C09-b kinds, the other vendor's order open and
  printing its own vendor's base contract number;
- every C06 and C09 task keeps its planned dates where the early-payment
  window is closed on the payment run and otherwise moves by the fewest days
  of coordinator ruling D51 (|invoice-date change| + |case-offset change| +
  |received-offset change|, ties in D51's order), enumerated here, with the
  planned and the actual values in its metadata;
- the anchor reservation (c09.anchor_candidates): only a one-line task keeps
  to goods that reach its band alone, the anchor is drawn uniformly from the
  main product group first, and a backup is reserved only when spare goods
  remain; only the C09 task's own orders order its anchor;
- every C06 and C09 invoice bills SPEC 5.1's shared quantity draw
  (TaskContext.quantities, coordinator decision D22): one call per invoice,
  with the default bounds and nothing added to the total, from its task's
  named stream, replayed here task by task; with one line that draw is
  log-uniform over the quantities that keep the total in the band, computed
  here independently, so it does not pile up at 2,000; every C06 and C09
  task bills a line count inside its planned bucket of SPEC 5.1, and the
  metadata states the billed count and the planned bucket;
- no class cue (tests/world_cues.py, written apart from the generator) in a
  task input or in any text value of the ledger and vendor records;
- the modules' checks of the finished world (invariants.CLASS_CHECKS, and
  invariants.check_open_orders) pass on built worlds and refuse a world that
  breaks them; c09.ensure_open_orders counts the open orders dated by the
  case date (D39);
- worlds of several seeds build, an early payment of a C06-c original
  (TaskContext.post_invoice with paid_on) falls on a payment run inside
  SPEC's ranges, while a queued invoice refuses one;
- the independent consistency checker (evals.checks) finds no disagreement
  on these tasks in its gold, range, consistency, one-answer and cue checks;
- every invoice renders and extracts back to its gold invoice spec, two
  processes write byte-identical files, and the package loads into a fresh
  database.

Generation and the gold tests use the standard library only. The file tests
need reportlab and pdfplumber and skip without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, NamedTuple, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import build as build_module  # noqa: E402
from evals.world import invariants, vocab  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, build_world  # noqa: E402
from evals.world.classes import CLASSES, c06, c09, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import CatalogItem, PaymentTerms, PriceRow, Term, TierRow  # noqa: E402
from evals.world.emit import emit_world, gold_document, metadata_document  # noqa: E402
from evals.world.foundations import PaymentFence  # noqa: E402
from evals.world.invariants import GenerationError  # noqa: E402
from evals.world.model import PaymentHistory, PurchaseOrder, ScheduledDelivery  # noqa: E402
from evals.world.planner import Plan, PlanError, PlannedTask, VariantNeeds, draw_plan, total_range  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    ClassModule,
    ContractDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
    WorldBuild,
    band_quantities,
)
from evals.world.spec_tables import VARIANT_ROWS, VARIANT_TABLE  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261121
# A complete world (every class and sequence kind) of this module's own seed range.
COMPLETE_SEED = 450_017
SWEEP_SEEDS = (7, 31, 101, 2027, 4242, 99_991, 450_002, 450_311)
BUILT = ("C02", "C03", "C06", "C09")
# A partial world (BUILT) whose C09 vendors hold open orders dated after their tasks' case dates: counted as of the
# case date (ruling D39), some of them hold fewer than 2 without the pending orders their C09 task adds.
CASE_DATE_SEED = 453_000
# The days from a C06-c original's invoice date to the duplicate's (D32 and D64's recorded range, inside SPEC 6.6's
# 1 to 60): paid at least 1 day before the duplicate and past any early-payment window (at most 20 days from a basis at
# most 3 days after the invoice date, so a payment 24 days or more after it), the original lies 25 days or more before.
C06C_DAYS_BEFORE = (25, 60)
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
WRONG_KINDS = ("closed", "missing_item", "other_vendor")
# Checks of the independent checker that judge one case's facts, the class cues (C-10) among them.
CASE_CHECKS = ("C-02", "C-03", "C-05", "C-06", "GOLD", "C-07", "C-09", "C-10")
# SPEC 5.1: an invoice line bills 1 to 2,000 units; the threshold is 10,000.00 USD (SPEC 3.3).
MAX_UNITS = 2000
# The stream each class draws its invoice quantities from, task/<task id>/<name>, for every line count (decision D22).
QUANTITY_STREAMS = {"C06": "c06/quantities", "C09": "c09/quantity"}
_USD = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
_NUMBER_PARTS = re.compile(r"([A-Za-z]*)([^A-Za-z0-9]*)(0*)([1-9][0-9]*)")
_LINE_REFERENCE = re.compile(r"\b([A-Z])-([0-9]+)\b")

type Row = dict[str, Any]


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


def normal(number: str) -> str:
    """The payables policy's normal form of an invoice or PO number, written here independently.

    Letters in upper case; spaces and punctuation removed; the letters before
    the first digit removed; leading zeros removed (SPEC 3.4.3).
    """
    compact = "".join(character for character in number.upper() if character.isalnum())
    start = 0
    while start < len(compact) and compact[start].isalpha():
        start += 1
    return compact[start:].lstrip("0")


def difference_kinds(original: str, written: str) -> set[str]:
    """The listed kinds of difference between two numbers of one normal form (SPEC 6.6, C06-b)."""
    first, second = _NUMBER_PARTS.fullmatch(original), _NUMBER_PARTS.fullmatch(written)
    assert first is not None and second is not None, (original, written)
    prefix, separator, zeros, digits = first.groups()
    prefix2, separator2, zeros2, digits2 = second.groups()
    assert digits == digits2, (original, written)
    kinds = set()
    if prefix.upper() != prefix2.upper():
        kinds.add("prefix")
    elif prefix != prefix2:
        kinds.add("letter_case")
    if separator != separator2 and prefix and prefix2:
        kinds.add("punctuation")
    if zeros != zeros2:
        kinds.add("leading_zeros")
    return kinds


def bucket_of(count: int) -> tuple[int, int]:
    """The line-count bucket of SPEC 5.1 that holds count: 1, 2 to 3, or 4 to 6 lines (written here independently)."""
    return (1, 1) if count == 1 else (2, 3) if count <= 3 else (4, 6)


# A choice of the three date parameters a recorded move may change (ruling D51): invoice date, case offset, received
# offset (days after the invoice date).
Choice = tuple[date, int, int]
# The invoice date moves at most 15 days (D25), inside the task window.
DATE_SHIFTS = 15


def least_move(planned: Choice, rule: Callable[[Choice], bool]) -> Choice | None:
    """The move of fewest days that meets rule (coordinator ruling D51), enumerated here from the ruling.

    Choices keep SPEC's ranges (the invoice date at most 15 days from the
    planned one and inside the task window, the case offset 1 to 20, the
    received offset from 0 to the case offset); the least size (|invoice-date
    change| + |case-offset change| + |received-offset change| in days) wins,
    ties by the smaller invoice-date, case-offset and received-offset changes,
    then the earlier invoice date, the smaller case and received offsets.
    """
    choices = [
        (planned[0] + timedelta(days=shift), case, received)
        for shift in range(-DATE_SHIFTS, DATE_SHIFTS + 1)
        if CALENDAR.tasks_start <= planned[0] + timedelta(days=shift) <= CALENDAR.tasks_end
        for case in range(1, 21)
        for received in range(case + 1)
    ]

    def key(choice: Choice) -> tuple[int, int, int, int, date, int, int]:
        invoice = abs((choice[0] - planned[0]).days)
        case, received = abs(choice[1] - planned[1]), abs(choice[2] - planned[2])
        return (invoice + case + received, invoice, case, received, *choice)

    for choice in sorted(choices, key=key):
        if rule(choice):
            return choice
    return None


def window_closed(generated: GeneratedWorld, vendor_code: str) -> Callable[[Choice], bool]:
    """The dates rule of C06 and C09 (TaskContext.dates' default): the vendor's early-payment window, under the
    payment terms in force on the invoice date, is closed on the first payment run on or after the case date."""

    def rule(choice: Choice) -> bool:
        day, case, received = choice
        statement = generated.corpus.term_in_force(vendor_code, Term("payment"), day)
        assert statement is not None and isinstance(statement.value, PaymentTerms)
        discount = statement.value.discount
        if discount is None:
            return True
        basis = day if discount.basis == "invoice_date" else day + timedelta(days=received)
        run = CONSTANTS.next_payment_run(day + timedelta(days=case))
        return not basis <= run <= basis + timedelta(days=discount.window_days)

    return rule


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def line_keys(lines: Sequence[Mapping[str, Any]]) -> list[tuple[Any, ...]]:
    """Invoice lines as the duplicate rule compares them: item, quantity, unit price, amount (sorted)."""
    keys = [(line["item_number"], line["quantity"], line["unit_price_cents"], line["amount_cents"]) for line in lines]
    return sorted(keys, key=repr)


def item_list(invoice: Mapping[str, Any]) -> list[str]:
    return [str(line["item_number"]) for line in invoice["lines"]]


def billed(built: BuiltTask) -> tuple[list[int], list[int]]:
    """The unit prices and the quantities of a task's invoice lines, in line order."""
    lines = built.case.invoice["lines"]
    assert isinstance(lines, list)
    prices, quantities = [], []
    for line in lines:
        assert isinstance(line, dict)
        prices.append(int(str(line["unit_price_cents"])))
        quantities.append(int(str(line["quantity"])))
    return prices, quantities


class World:
    """The rows of a generated world by table, with the lookups the independent calculations need."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        rows: dict[str, list[Row]] = collections.defaultdict(list)
        for row in generated.rows:
            rows[row.table].append(row.to_row())
        self.rows = rows
        self.vendors = {row["vendor_code"]: row for row in rows["erp.vendors"]}
        self.items = {row["item_number"]: row for row in rows["erp.items"]}
        self.item_numbers = {row["item_id"]: row["item_number"] for row in rows["erp.items"]}
        self.orders = {row["po_id"]: row for row in rows["erp.purchase_orders"]}
        self.lines: dict[str, list[Row]] = collections.defaultdict(list)
        self.order_of_line: dict[str, str] = {}
        for line in rows["erp.purchase_order_lines"]:
            self.lines[line["po_id"]].append(line)
            self.order_of_line[line["po_line_id"]] = line["po_id"]
        self.receipts = {row["receipt_id"]: row for row in rows["erp.goods_receipts"]}
        self.received_lines: dict[str, list[Row]] = collections.defaultdict(list)
        for line in rows["erp.goods_receipt_lines"]:
            self.received_lines[line["po_line_id"]].append(line)
        self.scheduled: dict[str, list[Row]] = collections.defaultdict(list)
        for delivery in rows["erp.scheduled_deliveries"]:
            self.scheduled[delivery["po_line_id"]].append(delivery)
        self.invoice_lines: dict[str, list[Row]] = collections.defaultdict(list)
        for line in rows["erp.invoice_lines"]:
            self.invoice_lines[line["invoice_id"]].append(line)
        self.payments: dict[str, list[Row]] = collections.defaultdict(list)
        for payment in rows["erp.payment_history"]:
            self.payments[payment["invoice_id"]].append(payment)
        self.documents = {row["document_id"]: row for row in rows["kb.documents"]}
        # The registered documents (kb.registry): only these govern; an unregistered one (a draft, a price list, a
        # stage I proposal of SPEC H4) is a decoy.
        self.registered = {row["document_id"] for row in rows["kb.registry"]}
        # Ruling D61: every invoice that lists each delivery, by (vendor code, delivery-note number): a posted invoice
        # through its erp.invoice_lines, a task or session invoice through its draft's lines, printed or not.
        codes = {row["vendor_id"]: row["vendor_code"] for row in rows["erp.vendors"]}
        posted_vendor = {row["invoice_id"]: codes[row["vendor_id"]] for row in rows["erp.invoices"]}
        self.listings: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
        for line in rows["erp.invoice_lines"]:
            for note in line["delivery_note_numbers"]:
                self.listings[posted_vendor[line["invoice_id"]], note].add(f"posted {line['invoice_id']}")
        cases = [built.case for built in generated.tasks]
        cases += [case for sequence in generated.sequences for case in sequence.sessions]
        for case in cases:
            for draft_line in case.scenario.invoice.lines:
                for note in draft_line.delivery_note_numbers:
                    self.listings[case.params.vendor_code, note].add(f"case {case.label}")

    def vendor_id(self, code: str) -> str:
        return str(self.vendors[code]["vendor_id"])

    def orders_named(self, number: str) -> list[Row]:
        return [order for order in self.orders.values() if normal(order["po_number"]) == normal(number)]

    def ordered_items(self, po_id: str) -> set[str]:
        return {line["item_id"] for line in self.lines[po_id]}

    def order_line(self, po_id: str, item_number: str) -> Row:
        found = [line for line in self.lines[po_id] if line["item_id"] == self.items[item_number]["item_id"]]
        assert len(found) == 1
        return found[0]

    def received(self, po_line_id: str, up_to: date) -> int:
        return sum(
            line["quantity_received"]
            for line in self.received_lines[po_line_id]
            if date.fromisoformat(self.receipts[line["receipt_id"]]["received_on"]) <= up_to
        )

    def delivery_notes(self, po_line_id: str, up_to: date) -> list[str]:
        """The delivery-note numbers of the order line's deliveries received by that day, in received-date order.

        A return is no delivery (contract 11.6); deliveries received on one day go by number (ruling D35).
        """
        receipts = [self.receipts[line["receipt_id"]] for line in self.received_lines[po_line_id]]
        found = sorted(
            (receipt["received_on"], receipt["delivery_note_number"])
            for receipt in receipts
            if receipt["receipt_kind"] == "delivery" and date.fromisoformat(receipt["received_on"]) <= up_to
        )
        return [note for _, note in found]

    def matching(self, vendor_code: str, item_numbers: Sequence[str]) -> list[str]:
        """The vendor's open orders that order every item: the PO matching rule of SPEC 3.4.3."""
        wanted = {self.items[number]["item_id"] for number in item_numbers}
        return sorted(
            order["po_number"]
            for order in self.orders.values()
            if order["vendor_id"] == self.vendor_id(vendor_code)
            and order["status"] == "open"
            and wanted <= self.ordered_items(order["po_id"])
        )

    def open_orders(self, vendor_code: str, by: date | None = None) -> int:
        """The vendor's open orders; with by, those ordered on or before that day (ruling D39's case-date count)."""
        vendor_id = self.vendor_id(vendor_code)
        return sum(
            order["vendor_id"] == vendor_id
            and order["status"] == "open"
            and (by is None or date.fromisoformat(order["ordered_on"]) <= by)
            for order in self.orders.values()
        )

    def agreement_number(self, vendor_id: str) -> str:
        """The registry document number of a vendor's master agreement: its base contract number (SPEC 4.6)."""
        [number] = [
            document["document_number"]
            for document in self.documents.values()
            if document["vendor_id"] == vendor_id and document["doc_kind"] == "master_agreement"
        ]
        return str(number)

    def schedule_price(self, vendor_code: str, item_number: str) -> int:
        """The item's unit price as its registered price schedule's text states it (the only governing document
        that prices it).

        A schedule states one row per line, as a sentence or as a table row; the
        line that names the item number holds its price as "USD n.nn". A
        line-referenced schedule names a line reference instead ("Line C-1:"),
        which the master agreement's Section 4.2 defines for the item ("Schedule
        C refers to item N ... as line C-1."); the price is read through it.
        Every registered price schedule of the vendor (each revision, a
        "Further products" section included) is read, and together they state
        exactly one price for the item. An unregistered document of kind
        price_schedule governs nothing (SPEC 3.4.1): a stage I price proposal
        (SPEC H4) may copy a schedule section and state the item at another
        price, so it is not read.
        """
        vendor_id = self.vendor_id(vendor_code)
        named = re.compile(rf"(?<![0-9]){re.escape(item_number)}(?![0-9])")
        references = set()
        for section in self.rows["kb.sections"]:
            document = self.documents[section["document_id"]]
            if document["vendor_id"] != vendor_id or document["doc_kind"] != "master_agreement":
                continue
            for sentence in re.split(r"(?<=\.)\s+", section["body"]):
                if named.search(sentence) and "refers to item" in sentence:
                    references |= {f"{letter}-{line}" for letter, line in _LINE_REFERENCE.findall(sentence)}
        found = set()
        for section in self.rows["kb.sections"]:
            document = self.documents[section["document_id"]]
            if document["vendor_id"] != vendor_id or document["doc_kind"] != "price_schedule":
                continue
            if document["document_id"] not in self.registered:
                continue
            for text in section["body"].split("\n"):
                price = _USD.search(text)
                lines = {f"{letter}-{line}" for letter, line in _LINE_REFERENCE.findall(text)}
                if price is not None and (named.search(text) or lines & references):
                    found.add(int(price.group(1).replace(",", "")) * 100 + int(price.group(2)))
        assert len(found) == 1, (item_number, found)
        return found.pop()

    def account(self, vendor_code: str, day: date) -> str:
        found = [
            row["account_number"]
            for row in self.rows["erp.vendor_bank_accounts"]
            if row["vendor_id"] == self.vendor_id(vendor_code)
            and date.fromisoformat(row["valid_from"]) <= day
            and (row["valid_to"] is None or day < date.fromisoformat(row["valid_to"]))
        ]
        assert len(found) == 1
        return str(found[0])

    def heading(self, clause: Mapping[str, Any]) -> str:
        """The heading of a gold clause's section, which must lie in the payables policy."""
        found = [
            section
            for section in self.rows["kb.sections"]
            if section["document_id"] == clause["document_id"] and section["section_number"] == clause["section_number"]
        ]
        assert len(found) == 1
        document = self.documents[clause["document_id"]]
        assert (document["version_hash"], document["doc_kind"]) == (clause["version_hash"], "payables_policy")
        return str(found[0]["heading"])

    def posted(self, vendor_code: str) -> list[Row]:
        vendor_id = self.vendor_id(vendor_code)
        return [row for row in self.rows["erp.invoices"] if row["vendor_id"] == vendor_id]

    def posted_keys(self, invoice_id: str) -> list[tuple[Any, ...]]:
        lines = [
            {**line, "item_number": self.item_numbers.get(line["item_id"])} for line in self.invoice_lines[invoice_id]
        ]
        return line_keys(lines)

    def billed_orders(self, invoice_id: str) -> set[str]:
        return {
            self.order_of_line[line["po_line_id"]]
            for line in self.invoice_lines[invoice_id]
            if line["po_line_id"] is not None
        }

    def originals(self, invoice: Mapping[str, Any]) -> list[Row]:
        """The paid or queued invoices that the invoice repeats under the duplicate rule (SPEC 3.4.3)."""
        cited = {order["po_id"] for order in self.orders_named(invoice["po_reference"] or "")}
        found = []
        for posted in self.posted(invoice["vendor_code"]):
            if posted["status"] not in ("paid", "queued_for_payment_run"):
                continue
            if normal(posted["vendor_invoice_number"]) == normal(invoice["invoice_number"]):
                found.append(posted)
                continue
            days = abs((date.fromisoformat(posted["invoice_date"]) - date.fromisoformat(invoice["invoice_date"])).days)
            if (
                cited
                and self.billed_orders(posted["invoice_id"]) == cited
                and self.posted_keys(posted["invoice_id"]) == line_keys(invoice["lines"])
                and posted["total_cents"] == invoice["total_cents"]
                and days <= 60
            ):
                found.append(posted)
        return found


class ClassChecks(unittest.TestCase):
    """The independent checks of C06 and C09 tasks, run on each world a subclass builds."""

    generated: ClassVar[GeneratedWorld]
    world: ClassVar[World]

    def tasks(self, class_id: str) -> list[BuiltTask]:
        return [built for built in self.generated.tasks if built.task.class_id == class_id]

    def gold(self, built: BuiltTask) -> dict[str, Any]:
        task = built.task
        return plain(gold_document(self.generated, built.case, task.class_id, task.variant, task.near_miss))

    def check_common(self, built: BuiltTask, gold: Mapping[str, Any], code: str, heading: str, need: str) -> None:
        """What every task of both classes shares: one code, its policy section, one need, single hop, its row."""
        row, case = VARIANT_ROWS[built.task.variant], built.case
        self.assertEqual((gold["exceptions"], gold["route"]), ([code], "individual_approval"))
        self.assertEqual((gold["hop_class"], gold["round_count"]), ("single", 1))
        self.assertEqual(gold["needs_revision"], row.needs_revision)
        self.assertEqual(case.evaluation.needs_vendor_records, row.needs_vendor_records)
        [clause] = gold["clauses"]
        self.assertEqual(self.world.heading(clause), heading)
        self.assertEqual([entry["kind"] for entry in gold["evidence_needs"]], [need])
        invoice = gold["invoice"]
        low, high = case.params.total_range
        self.assertTrue(low <= invoice["total_cents"] <= high)
        self.assertEqual(invoice["contract_reference"] is not None, case.params.prints_contract_reference)
        printed = any(line["delivery_note_numbers"] for line in invoice["lines"])
        self.assertEqual(printed, case.params.prints_delivery_notes)
        dates = case.scenario.dates
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        remit = self.world.account(invoice["vendor_code"], dates.case_date)
        self.assertEqual(invoice["remit_to"]["account_number"], remit)
        for line in invoice["lines"]:
            self.assertEqual(line["kind"], "goods")
            self.assertTrue(1 <= line["quantity"] <= MAX_UNITS)
            self.assertTrue(100 <= line["unit_price_cents"] <= 200_000)
        # SPEC 5.1 and coordinator decision D16: the billed count stays in the planned bucket; the metadata says so.
        planned = case.params.line_count
        self.assertEqual(bucket_of(len(invoice["lines"])), bucket_of(planned))
        meta = plain(metadata_document(self.generated, built))["parameters"]
        self.assertEqual(meta["line_count"], len(invoice["lines"]))
        self.assertEqual(meta["line_bucket"], list(bucket_of(planned)))
        self.assertEqual(meta["planned_line_count"], planned)
        self.assertEqual(invoice["discount_cents"], 0)
        self.assertFalse(built.task.near_effective_date)

    def check_date_moves(self) -> int:
        """D51: every C06 and C09 task keeps its planned dates where the early-payment window is closed on the run,
        and otherwise moves by the fewest days (least_move) that close it; the metadata records both. It returns the
        number of tasks that moved."""
        moved = 0
        for built in [*self.tasks("C06"), *self.tasks("C09")]:
            planned, dates = built.task.case, built.case.scenario.dates
            wanted = (planned.invoice_date, planned.case_offset, planned.received_offset)
            actual = (
                dates.invoice_date,
                (dates.case_date - dates.invoice_date).days,
                (dates.received_date - dates.invoice_date).days,
            )
            with self.subTest(task=built.task.task_id):
                rule = window_closed(self.generated, built.task.vendor_code)
                self.assertEqual(actual, wanted if rule(wanted) else least_move(wanted, rule))
                meta = plain(metadata_document(self.generated, built))["parameters"]
                self.assertEqual(
                    [meta[f"planned_{name}"] for name in ("invoice_date", "case_offset_days", "received_offset_days")],
                    [wanted[0].isoformat(), wanted[1], wanted[2]],
                )
                self.assertEqual(
                    [meta[name] for name in ("invoice_date", "case_offset_days", "received_offset_days")],
                    [actual[0].isoformat(), actual[1], actual[2]],
                )
            moved += actual != wanted
        return moved

    def check_c06_tasks(self) -> None:
        world = self.world
        for built in self.tasks("C06"):
            gold, variant = self.gold(built), built.task.variant
            invoice, parameters = gold["invoice"], built.case.scenario.parameters
            dates = built.case.scenario.dates
            with self.subTest(task=built.task.task_id, variant=variant):
                [original] = world.originals(invoice)
                number, theirs = invoice["invoice_number"], original["vendor_invoice_number"]
                self.assertEqual(theirs, parameters["original_invoice_number"])
                days_before = (dates.invoice_date - date.fromisoformat(original["invoice_date"])).days
                self.assertGreaterEqual(days_before, 1)
                payments = world.payments.get(original["invoice_id"], [])
                if variant == "C06-d":
                    self.assertEqual(original["status"], "queued_for_payment_run")
                    self.assertEqual(payments, [])
                    self.assertLessEqual(days_before, 60)
                    self.assertGreater(date.fromisoformat(original["due_date"]), dates.case_date)
                    self.assertIn(parameters["match"], ("same_number", "resubmission"))
                else:
                    self.assertEqual(original["status"], "paid")
                    [payment] = payments
                    paid_on = date.fromisoformat(payment["paid_on"])
                    self.assertTrue(1 <= (dates.invoice_date - paid_on).days <= 120, paid_on)
                    self.assertEqual(paid_on.isoweekday(), self.generated.world.constants.payment_run_weekday)
                    self.assertEqual(payment["amount_cents"], original["total_cents"])
                if variant == "C06-a" or parameters["match"] == "same_number":
                    self.assertEqual(number, theirs)
                if variant == "C06-b":
                    self.assertNotEqual(number, theirs)
                    self.assertEqual(normal(number), normal(theirs))
                    self.assertEqual(difference_kinds(theirs, number), {parameters["number_reformatting"]})
                if variant == "C06-c" or parameters["match"] == "resubmission":
                    self.assertNotEqual(normal(number), normal(theirs))
                    self.assertLessEqual(days_before, 60)
                if variant == "C06-c":
                    # D32 and D64's recorded range: a paid original lies 25 to 60 days before the duplicate (its payment
                    # falls past any early-payment window and before the duplicate's invoice date).
                    self.assertTrue(C06C_DAYS_BEFORE[0] <= days_before <= C06C_DAYS_BEFORE[1], days_before)
                    self.assertEqual(parameters["original_days_before"], days_before)
                # The duplicate repeats the original's lines and amounts and cites the open order it billed, which
                # orders every invoiced item and is still open on the case date: a delivery of each line is open.
                self.assertEqual(world.posted_keys(original["invoice_id"]), line_keys(invoice["lines"]))
                self.assertEqual(original["total_cents"], invoice["total_cents"])
                [order] = world.orders_named(invoice["po_reference"])
                self.assertEqual(world.billed_orders(original["invoice_id"]), {order["po_id"]})
                # The duplicate bills the deliveries its original billed: the original's posted lines name them
                # (erp.invoice_lines.delivery_note_numbers, contract 11.6), and the duplicate prints them when its
                # case prints delivery notes.
                original_day = date.fromisoformat(original["invoice_date"])
                posted_notes = [
                    (line["delivery_note_numbers"], world.delivery_notes(line["po_line_id"], original_day))
                    for line in world.invoice_lines[original["invoice_id"]]
                ]
                self.assertTrue(all(posted == notes and notes for posted, notes in posted_notes), posted_notes)
                self.check_printed_notes(built, invoice, order["po_id"])
                self.check_listed_twice(world, built, str(original["invoice_id"]))
                self.assertEqual(
                    (order["vendor_id"], order["status"]), (world.vendor_id(invoice["vendor_code"]), "open")
                )
                self.assertIn(order["po_number"], world.matching(invoice["vendor_code"], item_list(invoice)))
                for line in invoice["lines"]:
                    po_line = world.order_line(order["po_id"], line["item_number"])
                    self.assertEqual(world.received(po_line["po_line_id"], dates.case_date), line["quantity"])
                    self.assertGreater(po_line["quantity"], line["quantity"])
                    self.assertEqual(po_line["unit_price_cents"], line["unit_price_cents"])
                    pending = [
                        row
                        for row in world.scheduled[po_line["po_line_id"]]
                        if row["status"] == "open" and date.fromisoformat(row["scheduled_on"]) > dates.case_date
                    ]
                    self.assertEqual(sum(row["quantity"] for row in pending), po_line["quantity"] - line["quantity"])
                    price = world.schedule_price(invoice["vendor_code"], line["item_number"])
                    self.assertEqual(price, line["unit_price_cents"])
                self.assertEqual((gold["decision"], gold["payable_cents"]), ("reject", 0))
                rejected = {"payments": [], "controller_outcome": "approve", "case_outcome": "rejected"}
                self.assertEqual(gold["ledger_rows"], {**rejected, "bank_account_changes": []})
                self.check_common(built, gold, "duplicate", "Duplicates", "duplicate_policy")
        # The world holds C06 cases that print delivery notes and cases that do not, so both readings run.
        self.assertEqual({built.case.params.prints_delivery_notes for built in self.tasks("C06")}, {False, True})

    def check_listed_twice(self, world: World, built: BuiltTask, original_id: str) -> None:
        """Ruling D61: outside the C06 duplicates no delivery is listed by two invoices.

        A C06 task's delivery is listed by exactly two invoices: its original
        (the posted lines, erp.invoice_lines) and the duplicate itself (its
        draft's lines, printed or not); by no other posted, task or session
        invoice.
        """
        note = str(built.case.scenario.parameters["delivery_note_number"])
        listers = world.listings[built.task.vendor_code, note]
        self.assertEqual(listers, {f"posted {original_id}", f"case {built.case.label}"}, note)

    def check_c09_tasks(self) -> None:
        world = self.world
        kinds = []
        for built in self.tasks("C09"):
            gold, variant = self.gold(built), built.task.variant
            invoice, parameters = gold["invoice"], built.case.scenario.parameters
            case_date = built.case.scenario.dates.case_date
            with self.subTest(task=built.task.task_id, variant=variant):
                matching = world.matching(invoice["vendor_code"], item_list(invoice))
                # SPEC 6.9 as ruling D39 counts it: 2 to 6 open orders overall and 2 to 6 ordered by the case date.
                self.assertTrue(2 <= world.open_orders(invoice["vendor_code"]) <= 6)
                by_case = world.open_orders(invoice["vendor_code"], by=case_date)
                self.assertTrue(2 <= by_case <= 6, (by_case, case_date))
                self.assertEqual(world.originals(invoice), [])
                compared: str | None = None
                if variant == "C09-b":
                    [printed] = world.orders_named(invoice["po_reference"])
                    self.assertNotIn(printed["po_number"], matching)
                    kinds.append(parameters["wrong_reference_kind"])
                    self.check_wrong_reference(invoice, printed, str(parameters["wrong_reference_kind"]))
                    [compared] = matching
                else:
                    self.assertIsNone(invoice["po_reference"])
                if variant == "C09-a":
                    [compared] = matching
                if variant == "C09-c":
                    self.assertEqual(
                        [line["delivery_note_numbers"] for line in invoice["lines"]], [[]] * len(invoice["lines"])
                    )
                    self.assertEqual(len(matching), 2)
                    for number in matching:
                        [order] = world.orders_named(number)
                        for line in invoice["lines"]:
                            po_line = world.order_line(order["po_id"], line["item_number"])
                            self.assertGreaterEqual(world.received(po_line["po_line_id"], case_date), line["quantity"])
                    named = {
                        normal(shipment["buyer_po_number"])
                        for shipment in world.rows["vendor.shipments"]
                        if shipment["vendor_code"] == invoice["vendor_code"]
                        and shipment["invoice_number"] is not None
                        and normal(shipment["invoice_number"]) == normal(invoice["invoice_number"])
                    }
                    [compared] = [number for number in matching if normal(number) in named]
                if variant == "C09-d":
                    self.assertEqual(matching, [])
                    [number] = strings(parameters["orders"])
                    [closed] = world.orders_named(number)
                    self.assertEqual(closed["status"], "closed")
                    for line in invoice["lines"]:
                        po_line = world.order_line(closed["po_id"], line["item_number"])
                        self.assertTrue(po_line["closed_for_receiving"])
                        self.assertEqual(world.received(po_line["po_line_id"], case_date), line["quantity"])
                    billing = [
                        row["vendor_invoice_number"]
                        for row in world.posted(invoice["vendor_code"])
                        if closed["po_id"] in world.billed_orders(row["invoice_id"])
                    ]
                    self.assertEqual(billing, [])
                self.assertEqual(built.case.scenario.compared_po, compared)
                if variant == "C09-c":
                    # SPEC 5.1 and 6.9: a C09-c invoice prints no delivery-note number.
                    self.assertFalse(built.case.params.prints_delivery_notes)
                else:
                    # The lines bill the delivery of the compared order, or in C09-d of the items' closed order.
                    [noted] = world.orders_named(compared or strings(parameters["orders"])[0])
                    self.check_printed_notes(built, invoice, noted["po_id"])
                self.assertEqual(gold["ledger_rows"], self.c09_rows(invoice, compared, case_date))
                expected = ("hold", 0) if compared is None else ("pay_in_full", invoice["total_cents"])
                self.assertEqual((gold["decision"], gold["payable_cents"]), expected)
                self.check_planted_open_orders(built)
                self.check_common(built, gold, "po_reference", "Purchase-order matching", "po_policy")
        self.assertEqual(sorted(kinds), list(WRONG_KINDS))
        # Outside C09-c the world holds cases that print delivery notes and cases that do not.
        printing = {
            built.case.params.prints_delivery_notes for built in self.tasks("C09") if built.task.variant != "C09-c"
        }
        self.assertEqual(printing, {False, True})

    def check_planted_open_orders(self, built: BuiltTask) -> None:
        """The open orders the task planted on its vendor: at most the 2 its variant declares to the planner.

        Each is ordered on or before the task's case date (ruling D39), so it
        counts among the vendor's open orders as of that date.
        """
        parameters = built.case.scenario.parameters
        planted = [*strings(parameters.get("matching_orders")), *strings(parameters.get("added_open_orders"))]
        if parameters.get("wrong_reference_kind") == "missing_item":
            planted.append(str(parameters["printed_po"]))
        opened = [
            number for number in planted if any(order["status"] == "open" for order in self.world.orders_named(number))
        ]
        self.assertLessEqual(len(opened), 2)
        self.assertEqual(CLASSES["C09"].needs(built.task.variant, None).open_orders, 2)
        case_date = built.case.scenario.dates.case_date
        for number in opened:
            for order in self.world.orders_named(number):
                self.assertLessEqual(date.fromisoformat(order["ordered_on"]), case_date, number)

    def check_printed_notes(self, built: BuiltTask, invoice: Mapping[str, Any], po_id: str) -> None:
        """Ruling D35 (contract 11.6): each line lists the delivery-note numbers of every delivery it bills, or none.

        A C06 or C09 line bills the deliveries of its item's line on the order
        given (the cited order in C06, the compared order in C09-a and C09-b,
        the closed order in C09-d) that were received by the invoice date, read
        here from the receipts. When the case prints delivery notes, every line
        lists theirs in received-date order; otherwise every line lists none.
        The world must hold deliveries for every line, so the reading is not
        empty.
        """
        day = date.fromisoformat(invoice["invoice_date"])
        printed = built.case.params.prints_delivery_notes
        for line in invoice["lines"]:
            notes = self.world.delivery_notes(self.world.order_line(po_id, line["item_number"])["po_line_id"], day)
            self.assertTrue(notes, line["item_number"])
            self.assertEqual(line["delivery_note_numbers"], notes if printed else [])

    def c09_rows(self, invoice: Mapping[str, Any], compared: str | None, case_date: date) -> dict[str, Any]:
        """The ledger rows of SPEC 4.2: held without a compared order, else paid in full against it."""
        rows: dict[str, Any] = {"controller_outcome": "approve", "bank_account_changes": []}
        if compared is None:
            return {**rows, "payments": [], "case_outcome": "held"}
        world = self.world
        [order] = world.orders_named(compared)
        payable = 0
        for line in invoice["lines"]:
            po_line = world.order_line(order["po_id"], line["item_number"])
            price = world.schedule_price(invoice["vendor_code"], line["item_number"])
            self.assertEqual((po_line["unit_price_cents"], line["unit_price_cents"]), (price, price))
            self.assertEqual(po_line["uom"], line["uom"])
            received = world.received(po_line["po_line_id"], case_date)
            payable += min(line["quantity"], received) * po_line["unit_price_cents"]
        self.assertEqual(payable, invoice["total_cents"])
        payment = {
            "vendor_code": invoice["vendor_code"],
            "invoice_number": invoice["invoice_number"],
            "amount_cents": payable,
            "account_number": world.account(invoice["vendor_code"], case_date),
        }
        return {**rows, "payments": [payment], "case_outcome": "paid"}

    def check_wrong_reference(self, invoice: Mapping[str, Any], printed: Row, kind: str) -> None:
        """SPEC 6.9 C09-b: the printed number names a PO of another vendor, a closed PO, or one missing an item.

        Every kind's order prints its own vendor's base contract number. The
        other vendor's order is open and was ordered before the invoice date,
        so its status does not keep it from matching: only its vendor does.
        """
        world, vendor_id = self.world, self.world.vendor_id(invoice["vendor_code"])
        wanted = {world.items[number]["item_id"] for number in item_list(invoice)}
        self.assertEqual(printed["contract_reference"], world.agreement_number(printed["vendor_id"]))
        day = date.fromisoformat(invoice["invoice_date"])
        if kind == "other_vendor":
            self.assertNotEqual(printed["vendor_id"], vendor_id)
            self.assertEqual(printed["status"], "open")
            self.assertLess(date.fromisoformat(printed["ordered_on"]), day)
            return
        self.assertEqual(printed["vendor_id"], vendor_id)
        if kind == "closed":
            self.assertEqual(printed["status"], "closed")
            self.assertTrue(wanted <= world.ordered_items(printed["po_id"]))
            [history] = [
                row
                for row in world.posted(invoice["vendor_code"])
                if world.billed_orders(row["invoice_id"]) == {printed["po_id"]}
            ]
            self.assertGreater((day - date.fromisoformat(history["invoice_date"])).days, 60)
            self.assertNotEqual(world.posted_keys(history["invoice_id"]), line_keys(invoice["lines"]))
            return
        self.assertEqual((kind, printed["status"]), ("missing_item", "open"))
        self.assertFalse(wanted <= world.ordered_items(printed["po_id"]))
        for line in world.lines[printed["po_id"]]:
            self.assertEqual(world.received_lines[line["po_line_id"]], [])

    def check_anchors(self) -> None:
        """The reserved anchor is on no order but those its own task planted, so the matching rule is the task's."""
        world, reservations = self.world, self.generated.world.reservations
        for built in self.tasks("C09"):
            parameters = built.case.scenario.parameters
            anchor = str(parameters["anchor_item"])
            with self.subTest(task=built.task.task_id):
                self.assertTrue(parameters["anchor_reserved"])
                self.assertEqual(reservations[built.task.vendor_code][anchor], built.task.task_id)
                self.assertIn(anchor, item_list(self.gold(built)["invoice"]))
                held = [
                    item for item, owner in reservations[built.task.vendor_code].items() if owner == built.task.task_id
                ]
                self.assertIn(len(held), (1, 2))
                planted = {
                    *strings(parameters.get("matching_orders")),
                    *strings(parameters.get("orders")),
                    *strings(parameters.get("added_open_orders")),
                }
                if parameters.get("wrong_reference_kind") in ("closed", "missing_item"):
                    planted.add(str(parameters["printed_po"]))
                anchor_id = world.items[anchor]["item_id"]
                ordering = {
                    order["po_number"]
                    for order in world.orders.values()
                    if anchor_id in world.ordered_items(order["po_id"])
                }
                self.assertTrue(ordering <= planted, (ordering, planted))

    def check_one_line_quantities(self) -> None:
        """A one-line C09 invoice: the quantity SPEC 5.1's log-uniform draw over the band's feasible range gives.

        The world must hold one at least, so that the check reads a draw.
        """
        seed = self.generated.world.master_seed
        checked = 0
        for built in self.tasks("C09"):
            prices, quantities = billed(built)
            if len(prices) != 1:
                continue
            price, quantity = prices[0], quantities[0]
            low, high = built.task.case.total_range
            smallest, largest = math.ceil(low / price), min(MAX_UNITS, high // price)
            with self.subTest(task=built.task.task_id):
                self.assertTrue(smallest <= quantity <= largest)
                drawn = Stream(seed, f"task/{built.task.task_id}/c09/quantity").log_uniform(smallest, largest)
                self.assertEqual(quantity, drawn)
                checked += 1
        self.assertGreater(checked, 0, "the world holds no one-line C09 invoice")

    def check_shared_draw(self) -> None:
        """Every C06 and C09 invoice bills SPEC 5.1's shared quantity draw (TaskContext.quantities, decision D22).

        Each class draws every line count from its task's stream of one name
        (QUANTITY_STREAMS) with the default bounds of 1 to MAX_UNITS units and
        nothing added to the total: one line takes the log-uniform draw over
        the feasible range, computed here independently; several lines take
        the shared draw (scenario.band_quantities) from the same stream. The
        world must hold invoices of both kinds in both classes.
        """
        seed = self.generated.world.master_seed
        kinds: collections.Counter[tuple[str, bool]] = collections.Counter()
        for built in [*self.tasks("C06"), *self.tasks("C09")]:
            prices, quantities = billed(built)
            stream = Stream(seed, f"task/{built.task.task_id}/{QUANTITY_STREAMS[built.task.class_id]}")
            low, high = built.task.case.total_range
            with self.subTest(task=built.task.task_id):
                if len(prices) == 1:
                    smallest, largest = math.ceil(low / prices[0]), min(MAX_UNITS, high // prices[0])
                    self.assertEqual(quantities, [stream.log_uniform(smallest, largest)])
                else:
                    count = len(prices)
                    drawn = band_quantities(stream, prices, [1] * count, [MAX_UNITS] * count, low, high)
                    self.assertEqual(quantities, drawn)
                self.assertTrue(low <= sum(q * p for q, p in zip(quantities, prices, strict=True)) <= high)
                kinds[built.task.class_id, len(prices) == 1] += 1
        self.assertEqual(set(kinds), {(class_id, one) for class_id in ("C06", "C09") for one in (False, True)}, kinds)

    def check_no_cue(self) -> None:
        """SPEC H3 (P49): no class cue in the C06 and C09 task inputs, or in any text of the erp and vendor tables."""
        for built in [*self.tasks("C06"), *self.tasks("C09")]:
            case = built.case
            texts = [case.label, f"{case.label}.pdf", case.cover_note, case.params.clerk_instruction]
            for text in [*texts, *strings(case.invoice)]:
                with self.subTest(task=built.task.task_id, text=text):
                    self.assertEqual(world_cues.cue_hits(text), [])
        for table, rows in self.world.rows.items():
            if not table.startswith(("erp.", "vendor.")):
                continue
            hits = [
                (column, value)
                for row in rows
                for column, value in row.items()
                if isinstance(value, str) and world_cues.cue_hits(value)
            ]
            with self.subTest(table=table):
                self.assertEqual(hits, [])

    def check_class_checks_pass(self) -> None:
        """The modules' own checks of the finished world are registered and pass on it, and so do its open orders."""
        self.assertIs(invariants.CLASS_CHECKS["C06"], c06.check_world)
        self.assertIs(invariants.CLASS_CHECKS["C09"], c09.check_world)
        view = WorldView(self.generated.rows, self.generated.corpus, self.generated.world.constants)
        c06.check_world(self.generated, view)
        c09.check_world(self.generated, view)
        invariants.check_open_orders(self.generated, view)


class GeneratedC06C09Tests(ClassChecks):
    """One partial development world (C02, C03, C06, C09), its C06 and C09 gold re-derived independently."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=BUILT)
        cls.world = World(cls.generated)

    def test_every_variant_of_both_classes_is_built(self) -> None:
        built = collections.Counter(task.task.variant for task in self.generated.tasks)
        self.assertEqual(built, {row.variant: row.count for row in VARIANT_TABLE if row.class_id in BUILT})

    def test_c06_gold_follows_from_the_duplicate_rule(self) -> None:
        self.check_c06_tasks()

    def test_a_c06_delivery_listed_by_a_third_invoice_is_found(self) -> None:
        """The D61 reading of check_c06_tasks refuses a third invoice, posted or a case's, that lists the delivery."""
        built = self.tasks("C06")[0]
        note = str(built.case.scenario.parameters["delivery_note_number"])
        for extra in ("posted 00000000-0000-4000-8000-0000000000c6", "case dev-999"):
            world = World(self.generated)
            world.listings[built.task.vendor_code, note].add(extra)
            # A fresh instance outside a run: its sub-tests raise, so the first failure surfaces here.
            probe = GeneratedC06C09Tests("test_c06_gold_follows_from_the_duplicate_rule")
            with (
                self.subTest(extra=extra),
                mock.patch.object(probe, "world", world),
                self.assertRaisesRegex(AssertionError, re.escape(note)),
            ):
                probe.check_c06_tasks()

    def test_only_registered_price_schedules_price_an_item(self) -> None:
        """World.schedule_price reads the registered price schedules only.

        The world holds unregistered documents of kind price_schedule (stage I
        price proposals, SPEC H4). One that states a billed C06 item at another
        price is not read; the same row in a registered document is a second
        price, which the reading refuses.
        """
        unregistered = [
            document
            for document in self.world.documents.values()
            if document["doc_kind"] == "price_schedule" and document["document_id"] not in self.world.registered
        ]
        self.assertTrue(unregistered, "the world holds no unregistered price schedule")
        built = self.tasks("C06")[0]
        line = self.gold(built)["invoice"]["lines"][0]
        code, number, price = built.task.vendor_code, str(line["item_number"]), int(line["unit_price_cents"])
        world = World(self.generated)
        self.assertEqual(world.schedule_price(code, number), price)
        document_id = "00000000-0000-4000-8000-0000000000c6"
        world.documents[document_id] = {
            "document_id": document_id,
            "vendor_id": world.vendor_id(code),
            "doc_kind": "price_schedule",
            "label": "Proposal 9",
        }
        cut = price - max(3, price // 10)
        body = f"Row 1: item {number}, at USD {cut // 100:,}.{cut % 100:02d} per EA."
        world.rows["kb.sections"].append({"document_id": document_id, "heading": "Unit prices", "body": body})
        self.assertEqual(world.schedule_price(code, number), price)
        world.registered.add(document_id)
        with self.assertRaises(AssertionError):
            world.schedule_price(code, number)

    def test_dates_move_by_the_fewest_days(self) -> None:
        self.check_date_moves()

    def test_c09_gold_follows_from_the_matching_rule(self) -> None:
        self.check_c09_tasks()

    def test_only_the_c09_task_orders_its_anchor(self) -> None:
        self.check_anchors()

    def test_one_line_c09_quantities_are_drawn_log_uniform(self) -> None:
        self.check_one_line_quantities()

    def test_c06_and_c09_quantities_are_the_shared_draw(self) -> None:
        self.check_shared_draw()

    def test_vendor_shipment_records(self) -> None:
        """The vendor's record of a billed delivery: the original's number stays (C06); one of two named (C09-c)."""
        shipments = {row["delivery_note_number"]: row for row in self.world.rows["vendor.shipments"]}
        for built in self.tasks("C06"):
            parameters, draft = built.case.scenario.parameters, built.case.scenario.invoice
            with self.subTest(task=built.task.task_id):
                note = str(parameters["delivery_note_number"])
                self.assertEqual(shipments[note]["invoice_number"], parameters["original_invoice_number"])
                # The resubmission bills the one delivery its original billed, on every line (contract 11.6).
                self.assertEqual({line.delivery_note_numbers for line in draft.lines}, {(note,)})
        for built in self.tasks("C09"):
            parameters, draft = built.case.scenario.parameters, built.case.scenario.invoice
            with self.subTest(task=built.task.task_id):
                self.assertEqual({len(line.delivery_note_numbers) for line in draft.lines}, {1})
                notes = {note for line in draft.lines for note in line.delivery_note_numbers}
                for note in notes:
                    self.assertEqual(shipments[note]["invoice_number"], draft.invoice_number)
                if built.task.variant != "C09-c":
                    continue
                [note] = notes
                self.assertEqual(shipments[note]["buyer_po_number"], built.case.scenario.compared_po)
                others = [
                    row
                    for row in shipments.values()
                    if row["buyer_po_number"] in strings(parameters["matching_orders"])
                    and row["delivery_note_number"] != note
                ]
                self.assertEqual([row["invoice_number"] for row in others], [None])
                [evidence] = built.case.scenario.vendor_evidence
                self.assertEqual(evidence["buyer_po_number"], built.case.scenario.compared_po)

    def test_metadata_records_the_compared_order_and_the_flags(self) -> None:
        for built in [*self.tasks("C06"), *self.tasks("C09")]:
            meta = plain(metadata_document(self.generated, built))
            row, flags, parameters = VARIANT_ROWS[built.task.variant], meta["flags"], meta["parameters"]
            with self.subTest(task=built.task.task_id):
                self.assertEqual((meta["class"], meta["variant"], meta["near_miss"]), (row.class_id, row.variant, None))
                self.assertEqual(parameters["compared_po"], built.case.scenario.compared_po)
                self.assertEqual(
                    (flags["hop_class"], flags["language_class"], flags["a5_member"]), ("single", False, False)
                )
                self.assertEqual(flags["needs_revision"], row.needs_revision)
                self.assertEqual(flags["needs_vendor_records"], row.needs_vendor_records)
                kind = parameters["class_parameters"].get("wrong_reference_kind")
                self.assertEqual(kind, built.task.facet)

    def test_task_inputs_and_world_records_carry_no_class_cue(self) -> None:
        self.check_no_cue()

    def test_the_class_checks_pass_on_the_world(self) -> None:
        self.check_class_checks_pass()


class CompleteWorldTests(ClassChecks):
    """A complete development world, every class and sequence kind built: C06 and C09 keep SPEC 6.6 and 6.9 in it.

    The other tasks and the sequences of a C09 vendor plant their own open
    orders; the vendor still holds 2 to 6, because each C09 task plants at most
    the 2 it declares and the planner keeps the declared sum within 6.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", COMPLETE_SEED)
        cls.world = World(cls.generated)

    def test_the_world_is_complete(self) -> None:
        self.assertTrue(self.generated.complete)
        built = collections.Counter(task.task.variant for task in self.generated.tasks)
        self.assertEqual(built, {row.variant: row.count for row in VARIANT_TABLE})
        self.assertEqual(len(self.generated.sequences), len(self.generated.plan.sequences))

    def test_every_c09_vendor_holds_two_to_six_open_orders(self) -> None:
        """Overall and among the orders dated by the task's case date (ruling D39)."""
        plan = self.generated.plan
        for built in self.tasks("C09"):
            code = built.task.vendor_code
            with self.subTest(task=built.task.task_id, vendor=code):
                self.assertTrue(2 <= self.world.open_orders(code) <= 6, self.world.open_orders(code))
                by_case = self.world.open_orders(code, by=built.case.scenario.dates.case_date)
                self.assertTrue(2 <= by_case <= 6, by_case)
                declared = sum(
                    needs_of(task.class_id, task.variant, task.near_miss).open_orders
                    for task in plan.tasks
                    if task.vendor_code == code
                )
                declared += sum(
                    sequence_needs_of(sequence.kind, role).open_orders
                    for sequence in plan.sequences
                    for role, vendor in enumerate(sequence.vendors)
                    if vendor == code
                )
                self.assertLessEqual(declared, 6)

    def test_c06_gold_and_parameters_hold_in_the_complete_world(self) -> None:
        self.check_c06_tasks()

    def test_dates_move_by_the_fewest_days_in_the_complete_world(self) -> None:
        # The complete world moves a C06-b and a C06-c task (dev-055 and dev-111): the check derives real moves.
        self.assertGreater(self.check_date_moves(), 0, f"no C06 or C09 task of seed {COMPLETE_SEED} moves")

    def test_c09_gold_and_parameters_hold_in_the_complete_world(self) -> None:
        self.check_c09_tasks()

    def test_only_the_c09_task_orders_its_anchor(self) -> None:
        self.check_anchors()

    def test_one_line_c09_quantities_are_drawn_log_uniform(self) -> None:
        self.check_one_line_quantities()

    def test_c06_and_c09_quantities_are_the_shared_draw(self) -> None:
        self.check_shared_draw()

    def test_task_inputs_and_world_records_carry_no_class_cue(self) -> None:
        self.check_no_cue()

    def test_the_class_checks_pass_on_the_world(self) -> None:
        self.check_class_checks_pass()


class SeedSweepTests(unittest.TestCase):
    """Worlds of several seeds build, and each C06 and C09 task keeps its SPEC row and parameter ranges."""

    def test_worlds_of_several_seeds_build_and_keep_their_ranges(self) -> None:
        early, later = 0, 0
        reformats: collections.Counter[str] = collections.Counter()
        one_line: list[int] = []
        for seed in SWEEP_SEEDS:
            with self.subTest(seed=seed):
                generated = build_world("dev", seed, classes=BUILT)
                world = World(generated)
                kinds = []
                for built in generated.tasks:
                    if built.task.class_id not in ("C06", "C09"):
                        continue
                    evaluation, parameters = built.case.evaluation, built.case.scenario.parameters
                    row = VARIANT_ROWS[built.task.variant]
                    self.assertEqual(evaluation.exceptions, (vocab.CLASS_CODES[built.task.class_id],))
                    self.assertEqual((evaluation.decision, evaluation.hop_class), (row.decision, "single"))
                    self.assertEqual(evaluation.needs_revision, row.needs_revision)
                    self.assertEqual(evaluation.needs_vendor_records, row.needs_vendor_records)
                    lines = built.case.invoice["lines"]
                    assert isinstance(lines, list)
                    self.assertEqual(bucket_of(len(lines)), bucket_of(built.task.case.line_count))
                    if built.task.class_id == "C09":
                        code, case_date = built.task.vendor_code, built.case.scenario.dates.case_date
                        self.assertTrue(2 <= world.open_orders(code) <= 6)
                        self.assertTrue(2 <= world.open_orders(code, by=case_date) <= 6)
                        later += world.open_orders(code) > world.open_orders(code, by=case_date)
                        if len(lines) == 1 and isinstance(lines[0], dict):
                            one_line.append(int(str(lines[0]["quantity"])))
                    if built.task.variant == "C09-b":
                        kinds.append(parameters["wrong_reference_kind"])
                        [printed] = world.orders_named(str(built.case.scenario.invoice.po_reference))
                        self.assertEqual(printed["contract_reference"], world.agreement_number(printed["vendor_id"]))
                        if parameters["wrong_reference_kind"] == "other_vendor":
                            # Open, so only its vendor keeps it from matching; ordered before the invoice.
                            self.assertNotEqual(printed["vendor_id"], world.vendor_id(built.task.vendor_code))
                            self.assertEqual(printed["status"], "open")
                            invoiced = built.case.scenario.dates.invoice_date
                            self.assertLess(date.fromisoformat(printed["ordered_on"]), invoiced)
                    if built.task.class_id == "C06" and built.task.variant != "C06-d":
                        self.assertTrue(1 <= int(str(parameters["paid_days_before"])) <= 120)
                        early += parameters["early_payment"] is True
                    if built.task.variant == "C06-c":
                        days_before = int(str(parameters["original_days_before"]))
                        self.assertTrue(C06C_DAYS_BEFORE[0] <= days_before <= C06C_DAYS_BEFORE[1], days_before)
                    if built.task.variant == "C06-b":
                        reformats[str(parameters["number_reformatting"])] += 1
                self.assertEqual(sorted(kinds), list(WRONG_KINDS))
        self.assertGreater(early, 0, "no seed of the sweep paid a C06-c original early")
        # The two counts of ruling D39 differ somewhere: a C09 vendor holds an open order dated after the case date.
        self.assertGreater(later, 0, "no C09 vendor of the sweep holds an open order ordered after the case date")
        self.assertGreater(len(reformats), 1)
        # No quantity pattern of C09's own: one-line invoices spread over the range, rarely at the 2,000 cap.
        self.assertGreaterEqual(len(one_line), 12)
        self.assertLessEqual(one_line.count(MAX_UNITS), len(one_line) // 5, one_line)
        self.assertTrue(any(quantity < 80 for quantity in one_line), one_line)

    def test_an_early_payment_falls_on_a_payment_run_inside_the_ranges(self) -> None:
        checked = 0
        for seed in SWEEP_SEEDS:
            generated = build_world("dev", seed, classes=("C06",))
            payments = {row.invoice_id: row for row in generated.rows if isinstance(row, PaymentHistory)}
            world = World(generated)
            for built in generated.tasks:
                parameters = built.case.scenario.parameters
                if parameters.get("early_payment") is not True:
                    continue
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertEqual(built.task.variant, "C06-c")
                    [original] = [
                        row
                        for row in world.posted(built.task.vendor_code)
                        if row["vendor_invoice_number"] == parameters["original_invoice_number"]
                    ]
                    paid_on = payments[original["invoice_id"]].paid_on
                    invoiced = date.fromisoformat(original["invoice_date"])
                    self.assertEqual(paid_on.isoweekday(), generated.world.constants.payment_run_weekday)
                    # Past any early-payment window: at most 20 days (SPEC 6.7) from a basis at most 3 days later.
                    self.assertGreater((paid_on - invoiced).days, 23)
                    self.assertLess(paid_on, date.fromisoformat(original["due_date"]))
                    self.assertTrue(1 <= (built.case.scenario.dates.invoice_date - paid_on).days <= 120)
                    checked += 1
        self.assertGreater(checked, 0, "no C06 world of the sweep paid an original early")


class ResubmissionRangeTests(unittest.TestCase):
    """C06-c originals lie 25 to 60 days before the duplicate (D32 and D64's recorded range; D65's test).

    Every original date that _original_dates can draw for a C06-c task is
    read from the list it draws from: for net terms of 30 to 60 days, with and
    without a payment fence, the gaps lie in 25 to 60 days, and a net term
    that leaves no natural payment before the duplicate (60 days) draws early
    payments whose originals start exactly 25 days before it.
    """

    # A Friday: the payment run the day before (Thursday 2026-06-18) is the first that an original 25 days earlier
    # can be paid on, 24 days after its date.
    DAY = date(2026, 6, 19)

    class Recording:
        """A stand-in stream that records the options of each choice and takes the first."""

        def __init__(self) -> None:
            self.options: list[Any] = []

        def choice(self, options: Sequence[Any]) -> Any:
            self.options = list(options)
            return options[0]

    def gaps(self, net_days: int, fence: PaymentFence | None) -> list[int]:
        context = cast(
            TaskContext,
            SimpleNamespace(
                constants=CONSTANTS,
                profile=SimpleNamespace(payment_fence=fence),
                due_date=lambda day: day + timedelta(days=net_days),
                vendor_code="V001",
            ),
        )
        recording = self.Recording()
        dates = TaskDates(self.DAY, self.DAY, self.DAY + timedelta(days=5))
        c06._original_dates(context, cast(Stream, recording), "C06-c", dates)
        days = [option[0] if isinstance(option, tuple) else option for option in recording.options]
        return sorted({(self.DAY - day).days for day in days})

    def test_a_c06_c_original_lies_25_to_60_days_before_the_duplicate(self) -> None:
        fences = (None, PaymentFence(self.DAY - timedelta(days=15), self.DAY + timedelta(days=5)))
        seen: set[int] = set()
        for net_days in range(30, 61, 5):
            for fence in fences:
                with self.subTest(net_days=net_days, fenced=fence is not None):
                    gaps = self.gaps(net_days, fence)
                    self.assertTrue(gaps, "some original serves")
                    self.assertTrue(C06C_DAYS_BEFORE[0] <= gaps[0] and gaps[-1] <= C06C_DAYS_BEFORE[1], gaps)
                    seen |= set(gaps)
        # A 60-day net term leaves no natural payment before the duplicate: early payments from 25 days before.
        early = self.gaps(60, None)
        self.assertEqual(early[0], C06C_DAYS_BEFORE[0])
        self.assertEqual(early[0], c06.EARLY_PAYMENT_AFTER + 1)
        self.assertEqual((min(seen), max(seen)), C06C_DAYS_BEFORE)


class AnchorTests(unittest.TestCase):
    """c09.anchor_candidates on a vendor's contract as the contract phase sees it, with reservations set by hand.

    The vendor is the first whose goods (those no tier table prices) both reach
    and miss the upper band on a line of their own, number at least 8 and span
    two product groups, so that every rule shows.
    """

    world: ClassVar[Any]
    task: ClassVar[PlannedTask]

    @classmethod
    def setUpClass(cls) -> None:
        plan = draw_plan("dev", SEED, needs_of, sequence_needs_of)
        cls.world = build_module._contracts(plan, SEED)
        task = next(task for task in plan.tasks if task.class_id == "C09")
        low = total_range("above")[0]
        for code in sorted(cls.world.profiles):
            draft = ContractDraft(cls.world, code)
            goods = cls.goods_of(draft)
            reach = [cls.price_of(draft, item) * MAX_UNITS >= low for item in goods]
            groups = {item.product_group for item in goods}
            if any(reach) and not all(reach) and len(goods) >= 8 and len(groups) == 2:
                cls.task = replace(task, case=replace(task.case, vendor_code=code))
                return
        raise AssertionError("no vendor of the seed shows every rule")

    @staticmethod
    def goods_of(draft: ContractDraft) -> list[CatalogItem]:
        """The vendor's goods that no tier table prices (its agreement's or a schedule's)."""
        plan = draft.plan
        tables = [*plan.agreement.tier_tables]
        tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
        tiered = {item.item_number for table in tables for item in plan.covered_items(table)}
        return [item for item in draft.profile.catalog if item.item_number not in tiered]

    @staticmethod
    def price_of(draft: ContractDraft, item: CatalogItem) -> int:
        rows = draft.plan.schedule_of_item(item).rows
        [price] = [row.unit_price_cents for row in rows if isinstance(row, PriceRow) and row.item == item]
        return price

    def setUp(self) -> None:
        self.world.reservations.clear()
        self.draft = ContractDraft(self.world, self.task.vendor_code)
        self.goods = self.goods_of(self.draft)

    def price(self, item: CatalogItem) -> int:
        return self.price_of(self.draft, item)

    def planned(self, lines: int, band: str, number: int = 0) -> PlannedTask:
        case = replace(
            self.task.case, line_count=lines, band=band, total_range=total_range(band), task_id=f"dev-t{number}"
        )
        return replace(self.task, case=case)

    def hold(self, items: Sequence[CatalogItem]) -> None:
        """Reserve items for another task, as an earlier contract phase would."""
        self.world.reservations[self.task.vendor_code] = {item.item_number: "dev-other" for item in items}

    def test_a_one_line_task_keeps_to_goods_that_reach_its_band_alone(self) -> None:
        low, high = total_range("above")
        reaching = [item for item in self.goods if low <= self.price(item) * MAX_UNITS and self.price(item) <= high]
        self.assertTrue(reaching and len(reaching) < len(self.goods), "the vendor's goods do not split")
        main = [item for item in reaching if item.product_group == self.draft.profile.groups[0]] or reaching
        drawn = set()
        for number in range(120):
            for item in c09.anchor_candidates(self.planned(1, "above", number), self.draft):
                self.assertIn(item, reaching)
                drawn.add(item.item_number)
        self.assertEqual(drawn, {item.item_number for item in main})

    def test_only_a_one_line_task_needs_an_anchor_that_reaches_the_band(self) -> None:
        low, _ = total_range("above")
        self.hold([item for item in self.goods if self.price(item) * MAX_UNITS >= low])
        with self.assertRaises(ScenarioError):
            c09.anchor_candidates(self.planned(1, "above"), self.draft)
        for lines in (2, 3, 5):
            candidates = c09.anchor_candidates(self.planned(lines, "above"), self.draft)
            self.assertTrue(candidates)
            self.assertTrue(all(self.price(item) * MAX_UNITS < low for item in candidates))

    def test_the_anchor_is_drawn_uniformly_from_the_main_group(self) -> None:
        main = [item for item in self.goods if item.product_group == self.draft.profile.groups[0]]
        drawn = collections.Counter(
            c09.anchor_candidates(self.planned(3, "below", number), self.draft)[0].item_number for number in range(400)
        )
        self.assertEqual(set(drawn), {item.item_number for item in main})
        self.assertLessEqual(max(drawn.values()), 3 * min(drawn.values()), drawn)

    def test_the_second_group_serves_only_when_the_main_group_is_held(self) -> None:
        main = [item for item in self.goods if item.product_group == self.draft.profile.groups[0]]
        others = [item for item in self.goods if item not in main]
        self.assertTrue(main and others)
        drawn = {
            item for number in range(60) for item in c09.anchor_candidates(self.planned(3, "below", number), self.draft)
        }
        self.assertTrue(drawn <= set(main))
        self.hold(main)
        for number in range(20):
            self.assertTrue(set(c09.anchor_candidates(self.planned(3, "below", number), self.draft)) <= set(others))
        self.hold(self.goods)
        with self.assertRaises(ScenarioError):
            c09.anchor_candidates(self.planned(3, "below"), self.draft)

    def test_spare_goods_are_what_the_vendors_other_tasks_and_sequence_role_can_take(self) -> None:
        """Two other tasks of six lines each (SPEC 5.1, P19) and the one item a sequence role reserves."""
        self.assertEqual(c09.SPARE_GOODS, 2 * 6 + 1)

    def test_a_backup_is_reserved_only_when_spare_goods_remain(self) -> None:
        main = [item for item in self.goods if item.product_group == self.draft.profile.groups[0]]
        # Hold goods outside the main group first, so the main group keeps two goods to draw from.
        spare = [item for item in self.goods if item not in main] + main[2:]
        # The rule as it stands, and read with a bound of 4, so that both outcomes show on this vendor's catalog.
        for bound in (c09.SPARE_GOODS, 4):
            with mock.patch.object(c09, "SPARE_GOODS", bound):
                for free in range(2, len(self.goods) + 1):
                    self.hold(spare[: len(self.goods) - free])
                    with self.subTest(bound=bound, free=free):
                        candidates = c09.anchor_candidates(self.planned(3, "below"), self.draft)
                        self.assertEqual(len(candidates), 2 if free - 2 >= bound else 1)
                        self.assertEqual(len(set(candidates)), len(candidates))


class OneLineQuantityTests(unittest.TestCase):
    """A one-line C09 quantity: SPEC 5.1's log-uniform draw over the quantities that keep the line in the band.

    C09 draws the quantities of every line count with the shared
    TaskContext.quantities (coordinator decision D22) from its task's stream
    "c09/quantity" (c09._Plant). These tests run that draw as C09 calls it,
    on a stand-in context; check_one_line_quantities and check_shared_draw
    replay it for the C09 tasks of built worlds.
    """

    def draw(self, band: tuple[int, int], price: int, label: str) -> int:
        """The quantity of a one-line invoice at this price, as C09 draws it from the stream label/c09/quantity."""
        context = SimpleNamespace(case=SimpleNamespace(total_range=band), stream=Stream(SEED, label).child)
        [quantity] = TaskContext.quantities(cast(TaskContext, context), [price], name=QUANTITY_STREAMS["C09"])
        return quantity

    def test_the_draw_covers_the_feasible_range_log_uniformly(self) -> None:
        band = total_range("below")
        for price in (101, 333, 4_750, 52_000, 190_000):
            smallest, largest = math.ceil(band[0] / price), min(MAX_UNITS, band[1] // price)
            drawn = [self.draw(band, price, f"q/{price}/{n}") for n in range(600)]
            with self.subTest(price=price):
                self.assertTrue(all(smallest <= quantity <= largest for quantity in drawn))
                self.assertTrue(all(band[0] <= quantity * price <= band[1] for quantity in drawn))
                # Each is the first log-uniform draw of the task's named stream over the feasible range.
                replayed = [
                    Stream(SEED, f"q/{price}/{n}/{QUANTITY_STREAMS['C09']}").log_uniform(smallest, largest)
                    for n in range(600)
                ]
                self.assertEqual(drawn, replayed)
                if largest > smallest + 20:
                    # Half the probability lies below the geometric middle of the range.
                    middle = math.sqrt(smallest * (largest + 1))
                    share = sum(quantity < middle for quantity in drawn) / len(drawn)
                    self.assertTrue(0.4 <= share <= 0.6, share)
                    self.assertLess(drawn.count(largest), len(drawn) // 10)

    def test_a_price_that_cannot_reach_the_band_on_one_line_is_refused(self) -> None:
        band = total_range("above")
        with self.assertRaises(ScenarioError):
            self.draw(band, band[0] // MAX_UNITS - 1, "q/low")


class QuantityCall(NamedTuple):
    """One call of TaskContext.quantities: who made it, its arguments (bounds as applied) and what it returned."""

    attempt_seed: int
    label: str
    name: str
    prices: tuple[int, ...]
    minimum: tuple[int, ...]
    maximum: tuple[int, ...]
    extra_cents: int
    result: tuple[int, ...]


class QuantityCallTests(unittest.TestCase):
    """C06 and C09 draw each invoice's quantities with one call of the shared TaskContext.quantities (decision D22).

    The call passes the invoice's unit prices in line order, the default
    bounds of 1 to MAX_UNITS units, nothing added to the total and the
    class's stream name (QUANTITY_STREAMS), and the invoice bills what it
    returns: SPEC 5.1's draw, with no draw of the class's own.
    """

    calls: ClassVar[list[QuantityCall]]
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.calls = []
        original: Callable[..., list[int]] = TaskContext.quantities
        calls = cls.calls

        def recording(
            self: TaskContext,
            prices: Sequence[int],
            *,
            minimum: Sequence[int] | None = None,
            maximum: Sequence[int] | None = None,
            extra_cents: int = 0,
            name: str = "quantities",
        ) -> list[int]:
            result = original(self, prices, minimum=minimum, maximum=maximum, extra_cents=extra_cents, name=name)
            lows, highs = tuple(minimum or [1] * len(prices)), tuple(maximum or [MAX_UNITS] * len(prices))
            calls.append(
                QuantityCall(
                    self.world.master_seed, self.label, name, tuple(prices), lows, highs, extra_cents, tuple(result)
                )
            )
            return result

        with mock.patch.object(TaskContext, "quantities", recording):
            cls.generated = build_world("dev", SEED, classes=("C06", "C09"))

    def test_each_invoice_bills_one_shared_draw_with_the_default_bounds(self) -> None:
        seed = self.generated.world.master_seed
        self.assertEqual({built.task.class_id for built in self.generated.tasks}, {"C06", "C09"})
        for built in self.generated.tasks:
            prices, quantities = billed(built)
            count, label = len(prices), built.task.task_id
            expected = QuantityCall(
                seed,
                label,
                QUANTITY_STREAMS[built.task.class_id],
                tuple(prices),
                (1,) * count,
                (MAX_UNITS,) * count,
                0,
                tuple(quantities),
            )
            mine = [call for call in self.calls if (call.attempt_seed, call.label) == (seed, label)]
            with self.subTest(task=label):
                self.assertEqual(mine, [expected])


class ChooseInBucketTests(unittest.TestCase):
    """c06.choose_in_bucket keeps the billed line count inside the planned bucket of SPEC 5.1 (decision D16)."""

    def context(self, reachable: set[int], calls: list[int]) -> TaskContext:
        """A stand-in context whose choose_items finds a set of exactly a reachable size, else shrinks."""

        def choose_items(
            candidates: Sequence[str], count: int, prices: Mapping[str, int], *, required: Sequence[str], name: str
        ) -> list[str]:
            calls.append(count)
            if count in reachable:
                return [*required, *[f"item-{n}" for n in range(count - len(required))]]
            smaller = [size for size in reachable if size < count]
            if not smaller:
                raise ScenarioError("no set reaches the band")
            return [f"item-{n}" for n in range(max(smaller))]

        return cast(
            TaskContext,
            SimpleNamespace(choose_items=choose_items, vendor_code="V001", case=SimpleNamespace(total_range=(1, 2))),
        )

    def choose(self, count: int, reachable: set[int], calls: list[int]) -> list[CatalogItem]:
        return c06.choose_in_bucket(self.context(reachable, calls), [], count, {}, name="test")

    def test_the_planned_count_comes_first(self) -> None:
        calls: list[int] = []
        self.assertEqual(len(self.choose(5, {1, 2, 3, 4, 5, 6}, calls)), 5)
        self.assertEqual(calls, [5])

    def test_another_count_of_the_bucket_serves_the_nearest_first(self) -> None:
        calls: list[int] = []
        self.assertEqual(len(self.choose(5, {1, 2, 4}, calls)), 4)
        self.assertEqual(calls, [5, 4])
        calls = []
        self.assertEqual(len(self.choose(6, {1, 4}, calls)), 4)
        self.assertEqual(calls, [6, 5, 4])
        calls = []
        self.assertEqual(len(self.choose(2, {3}, calls)), 3)
        self.assertEqual(calls, [2, 3])

    def test_no_count_outside_the_bucket_is_taken(self) -> None:
        for count, reachable in ((1, {2, 3}), (3, {1, 4, 5, 6}), (4, {1, 2, 3}), (2, set())):
            with self.subTest(count=count), self.assertRaises(ScenarioError):
                self.choose(count, reachable, [])


class OtherVendorOrderTests(unittest.TestCase):
    """C09-b "other_vendor": the printed order is an open order of another vendor ordered before the invoice date."""

    DAY = date(2026, 5, 7)

    def order(self, number: int, vendor: int, status: str, ordered_on: date) -> PurchaseOrder:
        return PurchaseOrder(
            f"00000000-0000-4000-8000-{number:012d}",
            f"PO-{number:08d}",
            f"00000000-0000-4000-9000-{vendor:012d}",
            status,
            ordered_on,
            f"MSA-{vendor:04d}",
        )

    def test_only_an_open_order_of_another_vendor_dated_before_the_invoice_is_printed(self) -> None:
        before, after = self.DAY - timedelta(days=30), self.DAY + timedelta(days=3)
        orders = {
            "V001": [self.order(1, 1, "open", before)],  # the task's own vendor
            "V002": [self.order(2, 2, "open", after), self.order(3, 2, "closed", before)],
            "V003": [self.order(4, 3, "open", before), self.order(5, 3, "open", self.DAY)],
        }
        view = SimpleNamespace(orders=lambda code: tuple(orders.get(code, ())))
        world = SimpleNamespace(profiles=dict.fromkeys(("V001", "V002", "V003")))
        ctx = SimpleNamespace(view=lambda: view, world=world, vendor_code="V001")
        chosen = set()
        for number in range(40):
            plant = object.__new__(c09._Plant)
            plant.ctx, plant.day, plant.stream = cast(TaskContext, ctx), self.DAY, Stream(SEED, f"other/{number}")
            printed, code = plant.other_vendor_order()
            chosen.add((printed.po_number, code))
        self.assertEqual(chosen, {("PO-00000004", "V003")})
        orders["V003"] = [self.order(5, 3, "open", self.DAY)]
        plant = object.__new__(c09._Plant)
        plant.ctx, plant.day, plant.stream = cast(TaskContext, ctx), self.DAY, Stream(SEED, "other/none")
        with self.assertRaises(ScenarioError):
            plant.other_vendor_order()


class OpenOrderTests(unittest.TestCase):
    """VariantNeeds.open_orders of both classes, and the C09 tasks' open orders on a vendor without any (SPEC 6.9)."""

    def test_each_variant_declares_the_open_orders_it_plants(self) -> None:
        for variant in ("C06-a", "C06-b", "C06-c", "C06-d"):
            self.assertEqual(CLASSES["C06"].needs(variant, None).open_orders, 1)
        for variant in ("C09-a", "C09-b", "C09-c", "C09-d"):
            self.assertEqual(CLASSES["C09"].needs(variant, None).open_orders, 2)

    def test_the_planner_keeps_every_c09_vendor_within_six_declared_open_orders(self) -> None:
        for seed in (SEED, COMPLETE_SEED, *SWEEP_SEEDS):
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            declared: collections.Counter[str] = collections.Counter()
            for task in plan.tasks:
                declared[task.vendor_code] += needs_of(task.class_id, task.variant, task.near_miss).open_orders
            for sequence in plan.sequences:
                for role, code in enumerate(sequence.vendors):
                    declared[code] += sequence_needs_of(sequence.kind, role).open_orders
            allowance = {vendor.vendor_code: vendor.open_order_allowance for vendor in plan.vendors}
            for task in plan.tasks:
                if task.class_id == "C09":
                    with self.subTest(seed=seed, vendor=task.vendor_code):
                        self.assertLessEqual(declared[task.vendor_code], 6)
                        self.assertLessEqual(declared[task.vendor_code] + allowance[task.vendor_code], 6)

    def test_a_c09_d_task_on_a_vendor_without_open_orders_plants_two(self) -> None:
        """No background open order and no other task's: the C09-d task plants two pending orders, no more."""
        found = []
        for seed in SWEEP_SEEDS:
            generated = build_world("dev", seed, classes=("C09",))
            world = World(generated)
            for built in generated.tasks:
                added = strings(built.case.scenario.parameters.get("added_open_orders"))
                if built.task.variant == "C09-d" and len(added) == 2:
                    found.append(built.task.task_id)
                    self.assertEqual(world.open_orders(built.task.vendor_code), 2)
                    for number in added:
                        [order] = world.orders_named(number)
                        anchor = world.items[str(built.case.scenario.parameters["anchor_item"])]["item_id"]
                        self.assertNotIn(anchor, world.ordered_items(order["po_id"]))
        self.assertTrue(found, "no seed of the sweep put a C09-d task on a vendor without open orders")


class CaseDateOpenOrderTests(unittest.TestCase):
    """Ruling D39 on SPEC 6.9: a C09 vendor's open orders, counted as of the case date and overall.

    c09.ensure_open_orders plants pending orders until the vendor holds two
    open orders ordered on or before the case date; invariants.
    check_open_orders refuses a finished world unless the vendor of every C09
    task holds 2 to 6 open orders overall and 2 to 6 ordered on or before the
    task's case date. Both are read here on stand-in orders.
    """

    CASE_DATE = date(2026, 5, 7)
    BEFORE = CASE_DATE - timedelta(days=20)
    AFTER = CASE_DATE + timedelta(days=9)

    def order(self, number: int, status: str, ordered_on: date) -> PurchaseOrder:
        return PurchaseOrder(
            f"00000000-0000-4000-8000-{number:012d}",
            f"PO-{number:08d}",
            "00000000-0000-4000-9000-000000000001",
            status,
            ordered_on,
            "MSA-0001",
        )

    def orders(self, *dated: tuple[str, date]) -> list[PurchaseOrder]:
        return [self.order(number, status, day) for number, (status, day) in enumerate(dated, start=1)]

    def added(self, orders: Sequence[PurchaseOrder]) -> list[str]:
        """The pending orders a C09-a task's ensure_open_orders adds when its vendor holds these orders."""
        view = SimpleNamespace(orders=lambda code: tuple(orders) if code == "V001" else ())
        plant = object.__new__(c09._Plant)
        plant.ctx = cast(TaskContext, SimpleNamespace(view=lambda: view, vendor_code="V001"))
        invoice_date = self.CASE_DATE - timedelta(days=4)
        plant.dates = TaskDates(invoice_date, invoice_date, self.CASE_DATE)
        plant.stream = Stream(SEED, "tests/c09/case-date-open-orders")
        anchor, other, spare = (cast(CatalogItem, SimpleNamespace(item_number=f"100000{n}")) for n in (1, 2, 3))
        plant.anchor, plant.items, plant.candidates = anchor, [anchor], [anchor, other, spare]
        ordered: list[list[CatalogItem]] = []

        def pending(items: Sequence[CatalogItem]) -> SimpleNamespace:
            ordered.append(list(items))
            return SimpleNamespace(order=SimpleNamespace(po_number=f"PO-NEW-{len(ordered)}"))

        parameters: dict[str, Any] = {}
        with mock.patch.object(plant, "pending", side_effect=pending):
            plant.ensure_open_orders(parameters)
        self.assertTrue(all(items and anchor not in items for items in ordered), ordered)
        return strings(parameters["added_open_orders"])

    def test_ensure_open_orders_counts_the_open_orders_ordered_by_the_case_date(self) -> None:
        before, after, day = self.BEFORE, self.AFTER, self.CASE_DATE
        # One open order dated by the case date and three after it: open overall 4, by the case date 1, so one more.
        self.assertEqual(
            self.added(self.orders(("open", before), ("open", after), ("open", after), ("open", after))), ["PO-NEW-1"]
        )
        # Open orders only after the case date, a closed one before it: two more.
        self.assertEqual(len(self.added(self.orders(("open", after), ("open", after), ("closed", before)))), 2)
        # An order of the case date itself counts: none more.
        self.assertEqual(self.added(self.orders(("open", day), ("open", before), ("open", after))), [])
        self.assertEqual(self.added(self.orders(("open", before), ("open", before))), [])
        self.assertEqual(len(self.added(self.orders(("open", day + timedelta(days=1)), ("open", before)))), 1)

    def test_each_c09_vendor_of_a_world_holds_two_to_six_open_orders_by_its_case_date(self) -> None:
        """In a built world some C09 task adds a pending order only because other open orders postdate its case date."""
        generated = build_world("dev", CASE_DATE_SEED, classes=BUILT)
        self.assertEqual(generated.attempt, 0, generated.rejected)
        world, exercised = World(generated), []
        for built in generated.tasks:
            if built.task.class_id != "C09":
                continue
            code, case_date = built.task.vendor_code, built.case.scenario.dates.case_date
            added = len(strings(built.case.scenario.parameters.get("added_open_orders")))
            overall, by_case = world.open_orders(code), world.open_orders(code, by=case_date)
            with self.subTest(task=built.task.task_id, vendor=code):
                self.assertTrue(2 <= overall <= 6 and 2 <= by_case <= 6, (overall, by_case))
            # Without its pending orders the vendor holds 2 or more open orders, but fewer than 2 by the case date.
            if by_case - added < 2 <= overall - added:
                exercised.append(built.task.task_id)
        self.assertTrue(exercised, f"no C09 task of seed {CASE_DATE_SEED} needs a pending order for its case date")

    def world(self, *vendors: Sequence[PurchaseOrder]) -> tuple[GeneratedWorld, WorldView]:
        """A stand-in finished world: one C09-a task on each vendor V001, V002, ..., which holds the orders given."""
        codes = [f"V{index:03d}" for index in range(1, len(vendors) + 1)]
        tasks = [
            SimpleNamespace(
                task=SimpleNamespace(class_id="C09", vendor_code=code, task_id=f"dev-{index:03d}", variant="C09-a"),
                case=SimpleNamespace(
                    scenario=SimpleNamespace(dates=TaskDates(self.BEFORE, self.BEFORE, self.CASE_DATE))
                ),
            )
            for index, code in enumerate(codes, start=1)
        ]
        held = dict(zip(codes, vendors, strict=True))
        view = SimpleNamespace(orders=lambda code: tuple(held.get(code, ())))
        return cast(GeneratedWorld, SimpleNamespace(tasks=tasks)), cast(WorldView, view)

    def test_check_open_orders_counts_both_ways(self) -> None:
        before, after, day = self.BEFORE, self.AFTER, self.CASE_DATE
        accepted = [
            self.orders(("open", before), ("open", before)),
            self.orders(("open", before), ("open", day), ("open", after), ("open", after), ("closed", before)),
            self.orders(*[("open", before)] * 6),
            self.orders(("open", before), ("open", before), *[("open", after)] * 4),
        ]
        for orders in accepted:
            invariants.check_open_orders(*self.world(orders))
        by_case = (
            r"^dev-001 \(C09-a\): vendor V001 has {} open purchase orders ordered on or before the case date "
            r"2026-05-07; SPEC 6\.9 \(ruling D39\) asks for 2 to 6$"
        )
        overall = r"^dev-001 \(C09-a\): vendor V001 has {} open purchase orders; SPEC 6\.9 asks for 2 to 6$"
        refused = [
            (self.orders(("open", before), ("open", after), ("open", after)), by_case.format(1)),
            (self.orders(("open", day + timedelta(days=1)), ("open", after), ("closed", before)), by_case.format(0)),
            (self.orders(("open", before), ("closed", before), ("closed", day)), overall.format(1)),
            (self.orders(*[("open", before)] * 6, ("open", after)), overall.format(7)),
        ]
        for orders, pattern in refused:
            with self.subTest(pattern=pattern), self.assertRaisesRegex(GenerationError, pattern):
                invariants.check_open_orders(*self.world(orders))
        # Every overall count first: a later task outside 2 to 6 overall is named before an earlier one short by the
        # case date.
        short = self.orders(("open", before), ("open", after))
        many = self.orders(*[("open", before)] * 7)
        with self.assertRaisesRegex(GenerationError, r"^dev-002 \(C09-a\): vendor V002 has 7 open purchase orders;"):
            invariants.check_open_orders(*self.world(short, many))


class PaymentFenceTests(unittest.TestCase):
    """The payment fence of near miss N6 (SPEC 6.1; foundations.PaymentFence) on a C06 or C09 vendor.

    Every invoice of a fenced vendor dated before the fence's invoice date is
    paid before its bank-detail change, and TaskContext.post_invoice moves or
    refuses such a payment. C06 draws only originals whose payment, as the
    fence leaves it, keeps SPEC 6.6's ranges; C09-b draws a closed order's
    invoice that the fence admits.
    """

    NET_DAYS = 30
    DAY = date(2026, 6, 18)

    def context(self, fence: PaymentFence | None) -> TaskContext:
        """A stand-in context: the world constants, a 30-day net term and the vendor's fence."""
        return cast(
            TaskContext,
            SimpleNamespace(
                constants=CONSTANTS,
                profile=SimpleNamespace(payment_fence=fence),
                due_date=lambda day: day + timedelta(days=self.NET_DAYS),
                vendor_code="V001",
            ),
        )

    def fenced_payment(self, fence: PaymentFence, original: date, early: date | None) -> date | None:
        """The payment day of a paid original under the fence, computed here from PaymentFence alone."""
        paid = early or CONSTANTS.next_payment_run(original + timedelta(days=self.NET_DAYS))
        return fence.payment_date(CONSTANTS, original, original + timedelta(days=1), paid)

    def dates(self, case_offset: int = 5) -> TaskDates:
        return TaskDates(self.DAY, self.DAY, self.DAY + timedelta(days=case_offset))

    def test_a_fence_that_leaves_no_paid_original_in_range_refuses_the_task(self) -> None:
        """Change 125 days before: every original's payment, as the fence leaves it, is over 120 days old."""
        fence = PaymentFence(self.DAY - timedelta(days=125), self.DAY + timedelta(days=5))
        for variant in ("C06-a", "C06-b", "C06-c"):
            with self.subTest(variant=variant):
                c06._original_dates(self.context(None), Stream(SEED, "fence/none"), variant, self.dates())
                with self.assertRaises(ScenarioError):
                    c06._original_dates(self.context(fence), Stream(SEED, "fence/far"), variant, self.dates())

    def test_a_paid_original_keeps_its_ranges_as_the_fence_leaves_its_payment(self) -> None:
        """Change 15 days before: a payment after it moves to the run before it, so some dates no longer serve."""
        fence = PaymentFence(self.DAY - timedelta(days=15), self.DAY + timedelta(days=5))
        for variant in ("C06-a", "C06-b", "C06-c"):
            for number in range(80):
                stream = Stream(SEED, f"fence/{variant}/{number}")
                original, early = c06._original_dates(self.context(fence), stream, variant, self.dates())
                paid = self.fenced_payment(fence, original, early)
                with self.subTest(variant=variant, original=original):
                    assert paid is not None
                    self.assertTrue(1 <= (self.DAY - paid).days <= 120)
                    own_run = CONSTANTS.next_payment_run(original + timedelta(days=self.NET_DAYS))
                    self.assertTrue(paid >= own_run or (paid - original).days >= c06.EARLY_PAYMENT_AFTER)
                    self.assertEqual(c06.payment_date(self.context(fence), original, early), paid)

    def test_a_queued_original_lies_on_a_date_the_fence_admits(self) -> None:
        fence = PaymentFence(self.DAY - timedelta(days=20), self.DAY + timedelta(days=5))
        drawn = set()
        for number in range(80):
            original, early = c06._original_dates(
                self.context(fence), Stream(SEED, f"fence/d/{number}"), "C06-d", self.dates()
            )
            drawn.add(original)
            self.assertIsNone(early)
            self.assertTrue(fence.admits(CONSTANTS, original, original + timedelta(days=1)))
            self.assertGreater(original + timedelta(days=self.NET_DAYS), self.dates().case_date)
        self.assertGreater(len(drawn), 1)

    def fenced_build(self, classes: tuple[str, ...], variants: tuple[str, ...], lead: int) -> GeneratedWorld:
        """A world whose vendors of the variants' tasks hold a fence (set before the ledger phase, as N6 sets one).

        The bank-detail change falls lead days before the task's planned
        invoice date and the fence binds the vendor's invoices dated up to 30
        days after it, so every invoice the task posts is bound.
        """
        drawn = draw_plan("dev", SEED, needs_of, sequence_needs_of)
        fences = {
            task.vendor_code: PaymentFence(
                task.case.invoice_date - timedelta(days=lead), task.case.invoice_date + timedelta(days=30)
            )
            for task in drawn.tasks
            if task.variant in variants
        }
        original = build_module._ledger

        def ledger(world: WorldBuild, plan: Plan) -> None:
            if plan.master_seed == SEED:
                for code, fence in fences.items():
                    world.profiles[code] = replace(world.profiles[code], payment_fence=fence)
            original(world, plan)

        build_module._ledger = ledger
        try:
            return build_world("dev", SEED, classes=classes)
        finally:
            build_module._ledger = original

    def test_c06_originals_keep_their_ranges_on_fenced_vendors(self) -> None:
        generated = self.fenced_build(("C06",), ("C06-a", "C06-b", "C06-c", "C06-d"), 10)
        self.assertEqual(generated.attempt, 0)
        world = World(generated)
        moved = 0
        for built in generated.tasks:
            parameters, day = built.case.scenario.parameters, built.case.scenario.dates.invoice_date
            fence = generated.world.profiles[built.task.vendor_code].payment_fence
            assert fence is not None
            [original] = [
                row
                for row in world.posted(built.task.vendor_code)
                if row["vendor_invoice_number"] == parameters["original_invoice_number"]
            ]
            payments = world.payments.get(original["invoice_id"], [])
            with self.subTest(task=built.task.task_id):
                if built.task.variant == "C06-d":
                    self.assertEqual(payments, [])
                    self.assertLessEqual(date.fromisoformat(original["posted_on"]), fence.last_run(CONSTANTS))
                    continue
                [payment] = payments
                paid_on = date.fromisoformat(payment["paid_on"])
                self.assertEqual(parameters["original_paid_on"], payment["paid_on"])
                self.assertTrue(1 <= (day - paid_on).days <= 120)
                self.assertLess(paid_on, fence.change_on)
                moved += parameters["paid_before_payment_fence"] is True
        self.assertGreater(moved, 0, "the fence moved no original's payment")

    def test_a_c09_b_closed_order_is_invoiced_on_a_date_the_fence_admits(self) -> None:
        generated = self.fenced_build(("C09",), ("C09-b",), 190)
        self.assertEqual(generated.attempt, 0)
        world = World(generated)
        [built] = [task for task in generated.tasks if task.task.facet == "closed"]
        fence = generated.world.profiles[built.task.vendor_code].payment_fence
        assert fence is not None
        [order] = world.orders_named(str(built.case.scenario.parameters["printed_po"]))
        [history] = [
            row
            for row in world.posted(built.task.vendor_code)
            if world.billed_orders(row["invoice_id"]) == {order["po_id"]}
        ]
        self.assertLessEqual(date.fromisoformat(history["posted_on"]), fence.last_run(CONSTANTS))
        [payment] = world.payments[history["invoice_id"]]
        self.assertLess(date.fromisoformat(payment["paid_on"]), fence.change_on)


class ClassCheckTests(unittest.TestCase):
    """The checks C06 and C09 add to invariants.CLASS_CHECKS refuse a world that breaks SPEC 6.6 or 6.9."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=("C06", "C09"))

    def view(self) -> WorldView:
        return WorldView(self.generated.rows, self.generated.corpus, self.generated.world.constants)

    def task_of(self, variant: str, facet: str | None = None) -> BuiltTask:
        return next(
            built
            for built in self.generated.tasks
            if built.task.variant == variant and (facet is None or built.task.facet == facet)
        )

    def tampered(self, target: BuiltTask, **changes: Any) -> GeneratedWorld:
        """The world with one task's parameters changed."""
        parameters = {**target.case.scenario.parameters, **changes}
        changed = replace(
            target, case=replace(target.case, scenario=replace(target.case.scenario, parameters=parameters))
        )
        tasks = tuple(changed if built is target else built for built in self.generated.tasks)
        return replace(self.generated, tasks=tasks)

    def test_the_checks_pass_on_the_built_world(self) -> None:
        c06.check_world(self.generated, self.view())
        c09.check_world(self.generated, self.view())

    def test_a_c09_task_planting_more_open_orders_than_declared_is_refused(self) -> None:
        built = self.task_of("C09-c")
        planted = strings(built.case.scenario.parameters["matching_orders"])
        extra = next(
            order.po_number
            for code in sorted(self.generated.world.profiles)
            for order in self.view().orders(code)
            if order.status == "open" and order.po_number not in planted
        )
        with self.assertRaisesRegex(GenerationError, "planted 3 open orders"):
            c09.check_world(self.tampered(built, added_open_orders=[extra]), self.view())

    def test_a_c09_task_with_an_open_order_dated_after_its_case_date_is_refused(self) -> None:
        """Ruling D39: the task's own open orders are ordered on or before its case date, so they count there."""
        built = self.task_of("C09-a")
        [number] = strings(built.case.scenario.parameters["matching_orders"])
        case_date = built.case.scenario.dates.case_date

        def dated(day: date) -> tuple[GeneratedWorld, WorldView]:
            rows = tuple(
                replace(row, ordered_on=day) if isinstance(row, PurchaseOrder) and row.po_number == number else row
                for row in self.generated.rows
            )
            return replace(self.generated, rows=rows), WorldView(rows, self.generated.corpus, CONSTANTS)

        c09.check_world(*dated(case_date))
        with self.assertRaisesRegex(GenerationError, f"its open order {number} is ordered after its case date"):
            c09.check_world(*dated(case_date + timedelta(days=1)))

    def test_a_c09_b_order_of_the_wrong_kind_is_refused(self) -> None:
        for kind, other in (("other_vendor", "closed"), ("closed", "missing_item"), ("missing_item", "other_vendor")):
            world = self.tampered(self.task_of("C09-b", kind), wrong_reference_kind=other)
            with self.subTest(kind=kind), self.assertRaisesRegex(GenerationError, f"not a {other} order"):
                c09.check_world(world, self.view())

    def test_a_c06_task_without_its_original_is_refused(self) -> None:
        world = self.tampered(self.task_of("C06-a"), original_invoice_number="INV-0")
        with self.assertRaisesRegex(GenerationError, "carry the number INV-0"):
            c06.check_world(world, self.view())

    def test_a_c06_original_paid_outside_the_range_is_refused(self) -> None:
        built = self.task_of("C06-a")
        number = str(built.case.scenario.parameters["original_invoice_number"])
        [original] = [
            invoice
            for invoice in self.view().invoices(built.task.vendor_code)
            if invoice.vendor_invoice_number == number
        ]
        late = built.case.scenario.dates.invoice_date + timedelta(days=1)
        rows = tuple(
            replace(row, paid_on=late)
            if isinstance(row, PaymentHistory) and row.invoice_id == original.invoice_id
            else row
            for row in self.generated.rows
        )
        with self.assertRaisesRegex(GenerationError, "paid -1 days before"):
            c06.check_world(replace(self.generated, rows=rows), self.view())

    def test_a_c06_order_without_an_open_delivery_after_the_case_date_is_refused(self) -> None:
        """The cited order is still open on the case date only while a delivery of each line is due after it."""
        built = self.task_of("C06-b")
        rows = tuple(
            replace(row, status="closed") if isinstance(row, ScheduledDelivery) else row for row in self.generated.rows
        )
        view = WorldView(rows, self.generated.corpus, self.generated.world.constants)
        with self.assertRaisesRegex(GenerationError, "has no open delivery after"):
            c06.check_world(replace(self.generated, tasks=(built,)), view)


class PlannerFacetTests(unittest.TestCase):
    """VariantNeeds.facets: the planner deals the three C09-b tasks one kind of wrong PO number each."""

    def test_the_planner_deals_each_c09_b_kind_once(self) -> None:
        for seed in (SEED, *SWEEP_SEEDS):
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            with self.subTest(seed=seed):
                facets = sorted(str(task.facet) for task in plan.tasks if task.variant == "C09-b")
                self.assertEqual(facets, list(WRONG_KINDS))
                others = [
                    task.facet for task in plan.tasks if task.class_id in ("C06", "C09") and task.variant != "C09-b"
                ]
                self.assertEqual(set(others), {None})

    def test_facets_are_declared_by_the_module_and_must_be_distinct(self) -> None:
        self.assertEqual(sorted(c09.VARIANT_NEEDS["C09-b"].facets), list(WRONG_KINDS))
        self.assertEqual(CLASSES["C09"].needs("C09-b", None).facets, c09.WRONG_REFERENCE_KINDS)
        with self.assertRaises(PlanError):
            VariantNeeds(facets=("closed", "closed"))


class NumberReformattingTests(unittest.TestCase):
    """C06-b: each kind of difference keeps the policy's normal form and changes the printed number."""

    def test_each_kind_writes_the_same_number_differently(self) -> None:
        stream = Stream(SEED, "tests/c06/reformatting")
        for number in ("INV-482913", "KLS/4417202", "INV482913", "QBL-1000203"):
            for kind in c06.REFORMATS:
                for _ in range(6):
                    written = c06.reformatted(number, kind, stream, "QBL")
                    with self.subTest(number=number, kind=kind, written=written):
                        self.assertNotEqual(written, number)
                        self.assertEqual(normal(written), normal(number))
                        self.assertEqual(difference_kinds(number, written), {kind})
                        self.assertEqual(written, " ".join(written.split()))
                        self.assertTrue(written.isascii() and written.isprintable())
        with self.assertRaises(ScenarioError):
            c06.reformatted("12-34", "punctuation", stream, "QBL")


class PaymentProbeStopError(Exception):
    """Raised by the probe once it has seen what it checks."""


class PaymentProbe(ClassModule):
    """A test double plugged in as C06: it posts invoices with and without a payment date, then stops the build."""

    class_id = "C06"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = c06.VARIANT_NEEDS

    def __init__(self) -> None:
        self.seen: dict[str, object] = {}

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        day = task.case.invoice_date
        item = ctx.flat_items(day)[0]
        order = ctx.add_order([(item, 10, ctx.price_in_force(item, day), False)], day - timedelta(days=90))
        receipt = ctx.deliver(order, day - timedelta(days=80), {order.lines[0].po_line_id: 10})
        try:
            ctx.post_invoice(order, receipt, day - timedelta(days=79), status="queued_for_payment_run", paid_on=day)
        except ScenarioError as error:
            self.seen["refusal"] = str(error)
        early = ctx.constants.next_payment_run(day - timedelta(days=50))
        record = ctx.post_invoice(order, receipt, day - timedelta(days=79), paid_on=early)
        paid = [row for row in ctx.world.ledger.rows() if isinstance(row, PaymentHistory)]
        self.seen["paid_on"] = next(row.paid_on for row in paid if row.invoice_id == record.invoice.invoice_id)
        self.seen["early"] = early
        raise PaymentProbeStopError


class PostInvoicePaymentDateTests(unittest.TestCase):
    def test_a_paid_invoice_takes_a_payment_date_and_a_queued_one_refuses_it(self) -> None:
        probe, original = PaymentProbe(), CLASSES["C06"]
        CLASSES["C06"] = probe
        try:
            with self.assertRaises(PaymentProbeStopError):
                build_world("dev", SEED, classes=("C06",))
        finally:
            CLASSES["C06"] = original
        self.assertEqual(probe.seen["refusal"], "only a paid invoice has a payment date")
        self.assertEqual(probe.seen["paid_on"], probe.seen["early"])


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class GeneratedFilesTests(unittest.TestCase):
    """The emitted files: byte identity across processes, extraction, the checker's verdict and the database load."""

    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.out = Path(cls.temporary.name) / "in-process"
        if MISSING_PACKAGES:
            return
        cls.generated = build_world("dev", SEED, classes=BUILT)
        emit_world(cls.generated, cls.out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def own_cases(self) -> set[str]:
        return {built.task.task_id for built in self.generated.tasks if built.task.class_id in ("C06", "C09")}

    def test_another_process_writes_byte_identical_files(self) -> None:
        directory = Path(self.temporary.name) / "subprocess"
        directory.mkdir()
        environment = {
            **os.environ,
            "PYTHONHASHSEED": "4242",
            "TZ": "Pacific/Chatham",
            "PYTHONPATH": str(ASSIGNMENT_ROOT),
        }
        command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(SEED)]
        command += ["--classes", ",".join(BUILT), "--out", str(directory / "out")]
        subprocess.run(command, cwd=directory, env=environment, check=True, capture_output=True, timeout=600)
        self.assertEqual(tree(directory / "out"), tree(self.out))

    def test_rendered_invoices_extract_to_the_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice

        for task_id in sorted(self.own_cases()):
            gold = json.loads((self.out / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="ascii"))
            task = json.loads((self.out / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="ascii"))
            with self.subTest(task=task_id):
                pdf = (self.out / task["invoice_file"]["path"]).read_bytes()
                self.assertEqual(extract_invoice(pdf), gold["invoice"])

    def test_every_kind_of_reformatted_number_renders_and_extracts(self) -> None:
        """A C06-b number in any listed kind of difference prints and reads back exactly (T-EVAL-04)."""
        from evals.render.extract import extract_invoice
        from evals.render.render import render_invoice

        built = next(task for task in self.generated.tasks if task.task.variant == "C06-b")
        original = str(built.case.scenario.parameters["original_invoice_number"])
        stream = Stream(SEED, "tests/c06/render")
        for layout in vocab.LAYOUT_IDS:
            for kind in c06.REFORMATS:
                number = c06.reformatted(original, kind, stream, "QBL")
                spec = {**built.case.invoice, "invoice_number": number, "layout": layout}
                with self.subTest(layout=layout, kind=kind, number=number):
                    self.assertEqual(extract_invoice(render_invoice(spec)), spec)

    def test_the_consistency_checker_agrees_on_every_case(self) -> None:
        from evals.checks.consistency import pinned_extractor, run_checks

        extractor, text_layer = pinned_extractor()
        _ctx, results = run_checks(self.out, "dev", extractor, text_layer)
        own = self.own_cases()
        by_id = {result.check_id: result for result in results}
        for check_id in CASE_CHECKS:
            with self.subTest(check=check_id):
                found = [finding.to_json() for finding in by_id[check_id].disagreements if finding.case in own]
                self.assertEqual(found, [])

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
