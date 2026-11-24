"""Tests of the world generator's classes C08, C10 and C11 (evals/world/classes/c08.py, c10.py, c11.py).

They serve the test-set specification (SPEC, version 4) Sections 6.0, 6.8
(partial receipt), 6.10 (unit-of-measure mismatch), 6.11 (changed bank
details), 3.4.2, 3.4.3, 4.2, 4.5 to 4.7, 5.1, H3 and F2, T-EVAL-04 and
T-SAFE-01, and the stage-D coordinator decisions D1 (line references), D11
(open orders), D16 (line-count buckets), D20 (unit prices), D22 (line
quantities), D23 (purchase-order quantities), D24 (restatement headings),
D29 (a C08 task reserves, in its contract phase, an item that reaches its
band), D42 and D57 (at least two other items of a C10 task's vendor state
another factor), D51 (a recorded date move is the move of fewest days) and
D63 (the anomalous line's position is the first draw of the task's stream).
For each generated task of the three classes the test re-derives the gold by
an independent small calculation from the world's rows and the documents'
text, never from the generator's records of what it planted:

- C08: the received quantity of each compared order line (receipts posted on
  or before the case date), the open scheduled deliveries after the case
  date, the one partial line and its received share, the receipt counts and
  the completeness of the other lines per variant; gold hold, payable 0;
- C10: the factor of the one line billed in a pack unit, read from the
  item's price section (its schedule row; in C10-b the line of the amendment
  that restates the item's line-referenced schedule, found through the
  definition in the master agreement's Section 4.2, the only text that names
  the item), from the vendor's shipment lines of the compared order, or found
  nowhere; then the billed price per pack, the converted quantity and the
  payable; and at least two other items of the vendor whose pack, in text
  that governs on the invoice date (kb.registry's date rule), holds another
  number of units (SPEC 6.10 Hard, D57), the items the metadata records
  among them; and near-duplicates of the item's price section in other
  vendors' documents (pairs of the world's corpus manifest, SPEC H4) whose
  line of the item states the billed pack unit at two or more factors other
  than the task's (SPEC 6.10 Hard, the copies of stage I);
- C11: the vendor master's current account on the case date, the change kind
  of the remit-to (its bank name and routing number one bank of the world,
  both kept or both changed), and the change records that name it, with the
  policy's confirmation rule; then the ledger rows of SPEC 4.2.

It also checks the class-level rules (at least 3 unit pairs in C10, both
change kinds and both decoy kinds in C11, both restatement forms under the
one heading "Replacement of Schedule X" and more than one line position in
C10-b, base-unit purchase history for some C10 items and not for others,
two other factors beside every C10 task's in complete worlds, among them
those whose C10-b siblings came with the task's factor, and the draws that
give other items another factor, in the item's own schedule and, where it
has too few rows, in the vendor's other schedules),
the C08 anchor of D29 (which tasks reserve one, which items qualify, that a
later reservation cannot take it, that the invoice bills it, and a complete
world in which a later contract phase would take a one-line task's anchor
had the task not reserved it first), the line quantities (each invoice bills
SPEC 5.1's shared draw within its class bounds, C10's pack line in packs, and
a pack line's order line orders the billed packs times the factor, more than
2,000 base units in some tasks), the open orders each task plants, the line-count
buckets, the position of the anomalous line in C08 and C10 at every line count
(each task's position replayed as the first uniform draw of its stream, SPEC
5.1 and D63, and C08's draw itself on lines that cannot all carry the partial
quantity), the class checks each module adds to the build's invariants (they
refuse worlds changed to break SPEC 6.8, 6.10 and 6.11), the vendors of the
C11-b decoy records, the class cues of tests/world_cues.py, that the module
state of one world does not reach another, that the C10 build refuses a world
whose sources another contract phase changed, the boundary dates of C10-b
(the move of fewest days of D51, against an independent search of every
choice),
the rendered invoices (they extract back to the gold invoice spec) and the
load of the generated package into a fresh database.

The world builds use the standard library only. The rendering test needs
reportlab and pdfplumber and skips without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test also needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import build as build_module  # noqa: E402
from evals.world import invariants  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.classes import CLASSES, c08, c10, c11, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    ItemPriceChange,
    PackSize,
    PaymentTerms,
    PriceRow,
    ScheduleReplacement,
    ScheduleRow,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.corpus import Corpus, TermStatement  # noqa: E402
from evals.world.emit import gold_document, metadata_document  # noqa: E402
from evals.world.model import (  # noqa: E402
    BankAccountChangeRecord,
    GoodsReceipt,
    GoodsReceiptLine,
    ScheduledDelivery,
    UnitConversion,
    Vendor,
    VendorBankAccount,
    WorldRow,
)
from evals.world.planner import CaseParameters, PlannedTask, draw_plan, total_range  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    INSTRUCTION_NOTES,
    ROUTINE_NOTES,
    ContractDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
)
from evals.world.spec_tables import VARIANT_TABLE  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEEDS = (20261121, 4242, 7)
OTHER_SEED = 99
# Seeds of this module's sweeps (C11-b decoy vendors) and of its complete world, from the range of the stage-D owner
# of these classes.
DECOY_SEEDS = tuple(range(460100, 460124))
COMPLETE_SEED = 460402
# The C08 anchor (D29): the seed whose contract-phase world the anchor rules are read on, worlds of C08 alone from
# the range of the wave-C phase-1 owner of C08, and candidate complete worlds from the range of the phase-2 owner in
# which a later contract phase, a sequence, would take a one-line task's anchor had the task not reserved it first
# (a probe of the attempt-0 contract phases of 462000-462999 found them).
ANCHOR_SEED = 461000
ANCHOR_SEEDS = tuple(range(461900, 461912))
RESERVED_FIRST_SEEDS = (462502, 462033, 462190, 462316, 462440)
# D42 (SPEC 6.10 Hard): candidate complete worlds, from the range of the wave-D owner of these classes, in which a
# C10-b task draws siblings that all state a pack at the task's factor (a sweep of 463000-463999 on the wave-D tree
# before the fix found them; there no other item of the vendor stated another factor).
SHARED_FACTOR_SEEDS = (463051, 463082, 463084, 463112, 463167, 463240, 463270, 463303, 463323, 463373)
# Worlds of C08 and C10 alone whose tasks bill every line count from 1 to 6 in both classes (PositionDrawTests, D63).
POSITION_SEEDS = tuple(range(605100, 605112))
# A complete world with a flagged C10-b task whose planned dates leave its vendor's window open, so dates_within moves
# them (D51; found by a sweep of this owner's range on the wave-E tree), beside COMPLETE_SEED.
DATE_MOVE_SEED = 605000
# SPEC 5.1 and 6.8: a line bills at most 2,000 units; the partial line of C08-b bills at least 3 (2 or 3 receipts
# below 90 percent of it), that of C08-a and C08-c at least 2 (one receipt below 90 percent).
MAX_UNITS = 2000
FEWEST_BILLED = {"C08-a": 2, "C08-b": 3, "C08-c": 2}
BUILT_CLASSES = ("C02", "C03", "C08", "C10", "C11")
UNDER_TEST = ("C08", "C10", "C11")
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
BANK_ACCOUNT_CLAIM = "bank_account"
UNIT_PAIRS = {("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("KG", "BG"), ("M", "RL")}
# SPEC 5.1: the line-count buckets of the 120 tasks, and the unit-price range of every billed line.
LINE_BUCKETS = ((1, 1), (2, 3), (4, 6))
UNIT_PRICE_RANGE = (100, 200_000)
# The three wordings of a pack size on a schedule row that names its item, read independently.
PACK_PATTERNS = (
    re.compile(r"\bone ([A-Z]{2}) holds ([0-9,]+) ([A-Z]{1,2})\b"),
    re.compile(r"\bsupplied in [a-z]+ \(([A-Z]{2})\) of ([0-9,]+) ([A-Z]{1,2})\b"),
    re.compile(r"\bOne [a-z]+ \(([A-Z]{2})\) holds [a-z -]+ \(([0-9,]+)\) [a-z]+ \(([A-Z]{1,2})\)"),
)
# A pack-size change may also name its item (or line) between the pack unit and the units: "one case (CS) of item N,
# ... holds twelve (12) units (EA)".
PACK_OF_PATTERN = re.compile(
    r"\bone [a-z]+ \(([A-Z]{2})\) of .+? holds [a-z ,-]+ \(([0-9,]+)\) [a-z]+ \(([A-Z]{1,2})\)"
)
# Section 4.2's definition of a line reference (SPEC 4.6, Construction): the only text that names a lined item.
LINE_DEFINITION = re.compile(
    r"Schedule (?P<letter>[A-Z]) refers to item (?P<item>[0-9A-Za-z-]+), (?P<description>.+?) \(Supplier part number "
    r"(?P<part>[^)]+)\), as line (?P<line>[A-Z]-[0-9]+)\."
)
# The three forms of a line row: "Line D-1: ...", a pipe table and prose with the amounts in words.
_PRICE = r"USD (?P<price>[0-9,]+\.[0-9]{2})"
LINE_ROWS = (
    re.compile(
        rf"Line (?P<line>[A-Z]-[0-9]+): {_PRICE} per (?P<unit>[A-Z]{{1,2}})"
        r"(?:; one (?P<pack>[A-Z]{2}) holds (?P<units>[0-9,]+) (?P<base>[A-Z]{1,2}))?"
    ),
    re.compile(
        rf"(?P<line>[A-Z]-[0-9]+) \| (?P<unit>[A-Z]{{1,2}}) \| {_PRICE} \| "
        r"(?:none stated|one (?P<pack>[A-Z]{2}) holds (?P<units>[0-9,]+) (?P<base>[A-Z]{1,2}))"
    ),
    re.compile(
        rf"Line (?P<line>[A-Z]-[0-9]+) is priced at [a-z ,-]+ \({_PRICE}\) per [a-z]+ \((?P<unit>[A-Z]{{1,2}})\)\."
        r"(?: One [a-z]+ \((?P<pack>[A-Z]{2})\) holds [a-z ,-]+ \((?P<units>[0-9,]+)\) [a-z]+ "
        r"\((?P<base>[A-Z]{1,2})\)\.)?"
    ),
)
LINE_TABLE_HEADER = "Line | Unit | Unit price | Pack size"
# The introductions of a restatement of a line-referenced schedule (contract 11.1), read apart from the generator:
# two by reference and two in full; the date is in ISO form or day, month name and year.
_WHEN = r"(?P<when>[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{1,2} [A-Z][a-z]+ [0-9]{4})"
RESTATEMENT_INTROS = (
    (
        "by_reference",
        re.compile(
            rf"Schedule (?P<letter>[A-Z]), including every earlier change to it, is replaced in full with effect from "
            rf"{_WHEN}\. Each line keeps its line reference and reads as follows:"
        ),
    ),
    (
        "by_reference",
        re.compile(
            rf"With effect from {_WHEN}, every line of Schedule (?P<letter>[A-Z]) is replaced\. The references below "
            r"are the line references of Schedule (?P=letter):"
        ),
    ),
    (
        "in_full",
        re.compile(
            rf"Schedule (?P<letter>[A-Z]), including every earlier change to it, is replaced in full with effect from "
            rf"{_WHEN}\. Every line of the new schedule follows, under the line references of the schedule it "
            r"replaces:"
        ),
    ),
    (
        "in_full",
        re.compile(
            rf"With effect from {_WHEN}, Schedule (?P<letter>[A-Z]) is replaced in full by the lines below, each under "
            r"its line reference in Schedule (?P=letter):"
        ),
    ),
)
MONTH_NAMES = (
    *("January", "February", "March", "April", "May", "June"),
    *("July", "August", "September", "October", "November", "December"),
)
MONEY = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
RECEIPTS_HEADING = "Receipts and receiving status"
BANK_HEADING = "Bank-detail changes"
# Words that would read as a pack factor next to a pack unit, written here apart from the generator's list.
PACK_WORD = re.compile(
    r"(?<![A-Za-z0-9])(?:count|ct|pcs?|pieces?|dozens?|pairs?|bg|bx|cs|pk|rl|bags?|box(?:es)?|cases?|cartons?|"
    r"packs?|packets?|packages?|rolls?|reels?|tubes?|bottles?|vials?|jars?|cans?|drums?|pails?|containers?)"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)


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


def stated_packs(text: str) -> list[tuple[str, int, str]]:
    """Every pack statement of a text: (pack unit, units per pack, base unit)."""
    return [
        (match.group(1), int(match.group(2).replace(",", "")), match.group(3))
        for pattern in PACK_PATTERNS
        for match in pattern.finditer(text)
    ]


def cents(text: str) -> int:
    """An amount such as 1,401.08 in cents."""
    whole, fraction = text.replace(",", "").split(".")
    return int(whole) * 100 + int(fraction)


def line_rows(body: str) -> dict[str, tuple[int, str, tuple[str, int, str] | None]]:
    """The line rows of a section body: line reference to (price in cents, unit, pack as (unit, units, base))."""
    found: dict[str, tuple[int, str, tuple[str, int, str] | None]] = {}
    for text in body.split("\n"):
        for form in LINE_ROWS:
            match = form.fullmatch(text)
            if match is not None:
                pack = None
                if match["pack"] is not None:
                    pack = (match["pack"], int(match["units"].replace(",", "")), match["base"])
                assert match["line"] not in found, text
                found[match["line"]] = (cents(match["price"]), match["unit"], pack)
                break
    return found


def bucket(count: int) -> tuple[int, int]:
    [found] = [pair for pair in LINE_BUCKETS if pair[0] <= count <= pair[1]]
    return found


def restatement_form(body: str) -> tuple[str, str, date]:
    """How a restatement of a line-referenced schedule is written, read from its introduction (contract 11.1).

    Returns the form ("by_reference" or "in_full"), the letter of the
    schedule it restates and the date it takes effect.
    """
    intro = body.split("\n")[0]
    found = [(form, match) for form, pattern in RESTATEMENT_INTROS if (match := pattern.fullmatch(intro)) is not None]
    assert len(found) == 1, intro
    form, match = found[0]
    when = match["when"]
    if "-" in when:
        return form, match["letter"], date.fromisoformat(when)
    day, month, year = when.split(" ")
    return form, match["letter"], date(int(year), MONTH_NAMES.index(month) + 1, int(day))


class World:
    """A generated world and indexes over its rows, as the tests read them."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in generated.rows:
            rows[row.table].append(row.to_row())
        self.rows = rows
        self._groups: dict[tuple[str, str], tuple[str, ...]] | None = None

    def search_groups(self, document_id: str, section_number: str) -> tuple[str, ...]:
        """The search groups (tags) that the corpus manifest of the world package records for a section."""
        if self._groups is None:
            listed = plain(self.generated.corpus.manifest())["search_tags"]["sections"]
            self._groups = {(row["document_id"], row["section_number"]): tuple(row["groups"]) for row in listed}
        return self._groups.get((document_id, section_number), ())

    def table(self, name: str, **match: object) -> list[dict[str, Any]]:
        return [row for row in self.rows[name] if all(row[key] == value for key, value in match.items())]

    def one(self, name: str, **match: object) -> dict[str, Any]:
        found = self.table(name, **match)
        assert len(found) == 1, (name, match, len(found))
        return found[0]

    def tasks(self, class_id: str) -> Iterator[BuiltTask]:
        return (built for built in self.generated.tasks if built.task.class_id == class_id)

    def gold(self, built: BuiltTask) -> dict[str, Any]:
        task = built.task
        return plain(gold_document(self.generated, built.case, task.class_id, task.variant, task.near_miss))

    def metadata(self, built: BuiltTask) -> dict[str, Any]:
        return plain(metadata_document(self.generated, built))

    def vendor_id(self, vendor_code: str) -> str:
        return str(self.one("erp.vendors", vendor_code=vendor_code)["vendor_id"])

    def vendor_code(self, vendor_id: str) -> str:
        return str(self.one("erp.vendors", vendor_id=vendor_id)["vendor_code"])

    def holders(self) -> set[str]:
        """The vendors whose tasks or sequence role claim the vendor's bank account (C11 tasks and near miss N6)."""
        return {vendor.vendor_code for vendor in self.generated.plan.vendors if BANK_ACCOUNT_CLAIM in vendor.claims}

    def item(self, item_number: str) -> dict[str, Any]:
        return self.one("erp.items", item_number=item_number)

    def part_number(self, vendor_code: str, item_number: str) -> str:
        found = self.one(
            "erp.vendor_items", vendor_id=self.vendor_id(vendor_code), item_id=self.item(item_number)["item_id"]
        )
        return str(found["vendor_part_number"])

    def order_line(self, po_id: str, item_number: str) -> dict[str, Any]:
        return self.one("erp.purchase_order_lines", po_id=po_id, item_id=self.item(item_number)["item_id"])

    def receipts(self, po_line_id: str, up_to: date | None = None) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(receipt, receipt line) of an order line, oldest first, posted on or before up_to when given."""
        found = []
        for line in self.table("erp.goods_receipt_lines", po_line_id=po_line_id):
            receipt = self.one("erp.goods_receipts", receipt_id=line["receipt_id"])
            if up_to is None or date.fromisoformat(receipt["received_on"]) <= up_to:
                found.append((receipt, line))
        return sorted(found, key=lambda pair: (pair[0]["received_on"], pair[0]["delivery_note_number"]))

    def current_account(self, vendor_code: str, day: date) -> dict[str, Any]:
        found = [
            row
            for row in self.table("erp.vendor_bank_accounts", vendor_id=self.vendor_id(vendor_code))
            if date.fromisoformat(row["valid_from"]) <= day
            and (row["valid_to"] is None or day < date.fromisoformat(row["valid_to"]))
        ]
        assert len(found) == 1, (vendor_code, day, found)
        return found[0]

    def section(self, clause: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """The document and section a gold clause names; the version hash must be the document's."""
        document = self.one("kb.documents", document_id=clause["document_id"])
        assert document["version_hash"] == clause["version_hash"]
        section = self.one("kb.sections", document_id=clause["document_id"], section_number=clause["section_number"])
        return document, section

    def sections(self, document_id: str) -> list[dict[str, Any]]:
        return self.table("kb.sections", document_id=document_id)


_WORLDS: dict[int, World] = {}


def world(seed: int) -> World:
    """The world of a seed with the classes under test and C02 and C03, built once per test run."""
    if seed not in _WORLDS:
        _WORLDS[seed] = World(build_world("dev", seed, classes=BUILT_CLASSES))
    return _WORLDS[seed]


def complete_world(seed: int) -> World:
    """The complete world of a seed (every class and sequence kind), built once per test run."""
    key = -(2**33) - seed
    if key not in _WORLDS:
        _WORLDS[key] = World(build_world("dev", seed))
    return _WORLDS[key]


def ledger_rows(payments: list[dict[str, Any]], controller: str, outcome: str, changes: list[Any]) -> dict[str, Any]:
    return {
        "payments": payments,
        "controller_outcome": controller,
        "case_outcome": outcome,
        "bank_account_changes": changes,
    }


def probe_id(name: str) -> str:
    """A fixed UUID for a row that a test adds to a world."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"a4-test-c08-c10-c11/{name}"))


class ClassCountTests(unittest.TestCase):
    def test_every_variant_of_the_three_classes_is_built(self) -> None:
        for seed in SEEDS:
            built = collections.Counter(task.task.variant for task in world(seed).generated.tasks)
            with self.subTest(seed=seed):
                for row in VARIANT_TABLE:
                    if row.class_id in BUILT_CLASSES:
                        self.assertEqual(built[row.variant], row.count, row.variant)

    def test_no_task_input_or_ledger_or_vendor_value_carries_a_class_cue(self) -> None:
        """SPEC H3 (P49), read with the cue list of tests/world_cues.py, written apart from the generator."""
        for seed in SEEDS:
            current = world(seed)
            for built in current.generated.tasks:
                if built.task.class_id not in UNDER_TEST:
                    continue
                texts = [built.case.cover_note, built.case.params.clerk_instruction, *strings(built.case.invoice)]
                for text in texts:
                    with self.subTest(seed=seed, task=built.task.task_id):
                        self.assertEqual(world_cues.cue_hits(text), [], text)
            for name, rows in current.rows.items():
                if name.startswith(("erp.", "vendor.")):
                    values = [value for row in rows for value in row.values() if isinstance(value, str)]
                    with self.subTest(seed=seed, table=name):
                        self.assertEqual([value for value in values if world_cues.cue_hits(value)], [])


class C08Derivation(unittest.TestCase):
    """The gold of a C08 task re-derived from the world's rows (SPEC 6.8); a base with no test of its own."""

    def check_c08(self, current: World, built: BuiltTask) -> None:
        gold, variant = current.gold(built), built.task.variant
        invoice, dates = gold["invoice"], built.case.scenario.dates
        order = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
        self.assertEqual((order["status"], order["vendor_id"]), ("open", current.vendor_id(invoice["vendor_code"])))
        partial: list[tuple[dict[str, Any], dict[str, Any], int, list[dict[str, Any]]]] = []
        others = []
        for line in invoice["lines"]:
            po_line = current.order_line(order["po_id"], line["item_number"])
            self.assertEqual((line["uom"], line["unit_price_cents"]), (po_line["uom"], po_line["unit_price_cents"]))
            received = sum(
                row["quantity_received"] for _, row in current.receipts(po_line["po_line_id"], dates.case_date)
            )
            scheduled = current.table("erp.scheduled_deliveries", po_line_id=po_line["po_line_id"])
            open_after = [
                row
                for row in scheduled
                if row["status"] == "open" and date.fromisoformat(row["scheduled_on"]) > dates.case_date
            ]
            for row in scheduled:
                # Nothing that SPEC's rule reads on the case date is dated after it, except an open delivery.
                if row["status"] != "open":
                    self.assertLessEqual(date.fromisoformat(row["scheduled_on"]), dates.case_date)
                else:
                    self.assertGreater(date.fromisoformat(row["scheduled_on"]), dates.case_date)
            if line["quantity"] > received:
                partial.append((line, po_line, received, open_after))
            else:
                self.assertEqual(received, line["quantity"])
                self.assertEqual(open_after, [])
                others.append(po_line)
        self.assertEqual(len(partial), 1)
        line, po_line, received, open_after = partial[0]
        billed = line["quantity"]
        self.assertTrue(20 * billed <= 100 * received <= 90 * billed, (received, billed))
        self.assertTrue(open_after)
        self.assertEqual(sum(row["quantity"] for row in open_after), po_line["quantity"] - received)
        self.assertGreaterEqual(po_line["quantity"], billed)
        order_receipts = {row["receipt_id"]: row for row in current.table("erp.goods_receipts", po_id=order["po_id"])}
        self.assertTrue(1 <= len(order_receipts) <= 3)
        for receipt in order_receipts.values():
            self.assertEqual(receipt["receipt_kind"], "delivery")
            self.assertLess(date.fromisoformat(receipt["received_on"]), dates.invoice_date)
        partial_receipts = current.receipts(po_line["po_line_id"])
        self.assertFalse(any(receipt["delivered_in_full"] for receipt, _ in partial_receipts))
        if variant == "C08-a":
            self.assertEqual(len(order_receipts), 1)
            self.assertEqual(len(open_after), 1)
            self.assertEqual(billed, po_line["quantity"])
        if variant == "C08-b":
            self.assertTrue(2 <= len(partial_receipts) <= 3)
        if variant == "C08-c":
            self.assertGreaterEqual(len(invoice["lines"]), 2)
            for other in others:
                deliveries = [receipt for receipt, _ in current.receipts(other["po_line_id"])]
                self.assertTrue(other["closed_for_receiving"] or deliveries[-1]["delivered_in_full"])
        # Every line names every receipt of its order line, the partial line all of its 1 to 3, in received-date
        # order, printed when the plan prints delivery notes (coordinator decision D35, contract 11.6).
        printing = built.case.params.prints_delivery_notes
        for drafted, printed in zip(built.case.scenario.invoice.lines, invoice["lines"], strict=True):
            ordered = current.order_line(order["po_id"], printed["item_number"])
            notes = [receipt["delivery_note_number"] for receipt, _ in current.receipts(ordered["po_line_id"])]
            self.assertEqual(list(drafted.delivery_note_numbers), notes, printed["line_no"])
            self.assertEqual(printed["delivery_note_numbers"], notes if printing else [], printed["line_no"])
        self.assertEqual(
            len(built.case.scenario.invoice.lines[line["line_no"] - 1].delivery_note_numbers), len(partial_receipts)
        )
        self.assertEqual(gold["exceptions"], ["partial_receipt"])
        self.assertEqual((gold["decision"], gold["payable_cents"]), ("hold", 0))
        self.assertEqual(gold["route"], "individual_approval")
        self.assertEqual((gold["hop_class"], gold["round_count"], gold["needs_revision"]), ("single", 1, False))
        [clause] = gold["clauses"]
        document, section = current.section(clause)
        self.assertEqual((document["doc_kind"], section["heading"]), ("payables_policy", RECEIPTS_HEADING))
        [need] = gold["evidence_needs"]
        self.assertEqual(need["case_line"], line["line_no"])
        self.assertEqual(gold["ledger_rows"], ledger_rows([], "approve", "held", []))
        flags = current.metadata(built)["flags"]
        self.assertEqual((flags["needs_revision"], flags["needs_vendor_records"]), (False, False))

    def check_anchor(self, current: World, built: BuiltTask) -> int | None:
        """D29: the item the task holds in the world's reservations, which its invoice bills; its line, or None.

        A one-line task holds exactly its line's item, which totals inside the
        band on that line with some quantity from the variant's fewest billed
        units to 2,000; a task of several lines holds at most one item, only in
        the upper band, and bills it; the metadata names the held item.
        """
        task = built.task
        reservations = current.generated.world.reservations.get(task.vendor_code, {})
        held = [item for item, owner in reservations.items() if owner == task.task_id]
        parameters = current.metadata(built)["parameters"]["class_parameters"]
        self.assertEqual(parameters["reserved_item"], held[0] if held else None)
        lines = current.gold(built)["invoice"]["lines"]
        self.assertLessEqual(len(held), 1)
        if task.case.line_count == 1:
            [line] = lines
            self.assertEqual(held, [line["item_number"]])
        if not held:
            self.assertGreater(task.case.line_count, 1)
            return None
        if task.case.line_count > 1:
            self.assertEqual(task.case.band, "above")
        [position] = [line["line_no"] for line in lines if line["item_number"] == held[0]]
        price = lines[position - 1]["unit_price_cents"]
        self.assertTrue(reaches(price, task.case.total_range, FEWEST_BILLED[task.variant]), (price, task.task_id))
        return int(position)


def reaches(price: int, band: tuple[int, int], fewest: int) -> bool:
    """True when some quantity from fewest to 2,000 units at this unit price totals inside the band (SPEC 5.1)."""
    low, high = band
    return any(low <= quantity * price <= high for quantity in range(fewest, MAX_UNITS + 1))


class PartialReceiptTests(C08Derivation):
    """C08 (SPEC 6.8): one line bills more than received while a scheduled delivery for it is open."""

    def test_c08_gold_follows_from_the_receipts_and_the_open_deliveries(self) -> None:
        for seed in SEEDS:
            current = world(seed)
            for built in current.tasks("C08"):
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.check_c08(current, built)

    def test_each_task_bills_the_anchor_it_reserved_and_anchors_take_drawn_lines(self) -> None:
        """D29 over the partial worlds and over worlds of C08 alone: one-line tasks always hold an anchor."""
        counts: collections.Counter[str] = collections.Counter()
        positions: collections.Counter[tuple[int, int]] = collections.Counter()
        worlds = [world(seed) for seed in SEEDS]
        worlds += [World(build_world("dev", seed, classes=("C08",))) for seed in ANCHOR_SEEDS]
        for current in worlds:
            for built in current.tasks("C08"):
                with self.subTest(seed=current.generated.master_seed, task=built.task.task_id):
                    self.check_c08(current, built)
                    position = self.check_anchor(current, built)
                    lines = built.task.case.line_count
                    counts[f"{'one' if lines == 1 else 'several'}/{built.task.case.band}/{position is not None}"] += 1
                    if position is not None and lines > 1:
                        positions[(position, lines)] += 1
        for kind in ("one/above/True", "one/below/True", "several/above/True", "several/above/False"):
            self.assertGreater(counts[kind], 0, (kind, counts))
        self.assertEqual(counts["one/above/False"] + counts["one/below/False"] + counts["several/below/True"], 0)
        self.assertGreater(len({position for position, _ in positions}), 1, positions)
        self.assertTrue(any(position == lines for position, lines in positions), positions)


class C10Derivation(unittest.TestCase):
    """The gold of a C10 task re-derived from the world's rows and text (SPEC 6.10, 3.4.2); no test of its own."""

    def history(self, current: World, built: BuiltTask) -> list[dict[str, Any]]:
        """The orders of the vendor other than the compared order that order the C10 item, each checked."""
        invoice = current.gold(built)["invoice"]
        [line] = [line for line in invoice["lines"] if line["uom"] in {pack for _, pack in UNIT_PAIRS}]
        item = current.item(line["item_number"])
        vendor_id = current.vendor_id(invoice["vendor_code"])
        compared = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
        found = []
        for order in current.table("erp.purchase_orders", vendor_id=vendor_id):
            ordered = current.table("erp.purchase_order_lines", po_id=order["po_id"], item_id=item["item_id"])
            if order["po_id"] == compared["po_id"] or not ordered:
                continue
            found.append(order)
            self.assertEqual(order["status"], "closed")
            self.assertLess(date.fromisoformat(order["ordered_on"]), CALENDAR.tasks_start)
            [po_line] = ordered
            self.assertEqual((po_line["uom"], po_line["closed_for_receiving"]), (item["base_uom"], True))
            receipts = current.receipts(po_line["po_line_id"])
            self.assertEqual(sum(row["quantity_received"] for _, row in receipts), po_line["quantity"])
            self.assertTrue(all(row["uom"] == item["base_uom"] for _, row in receipts))
            billed = current.table("erp.invoice_lines", po_line_id=po_line["po_line_id"])
            self.assertTrue(billed)
            for row in billed:
                self.assertEqual((row["uom"], row["unit_price_cents"]), (item["base_uom"], po_line["unit_price_cents"]))
                self.assertEqual(len(current.table("erp.payment_history", invoice_id=row["invoice_id"])), 1)
            shipments = current.table("vendor.shipments", buyer_po_number=order["po_number"])
            for shipment in shipments:
                for shipped in current.table("vendor.shipment_lines", shipment_id=shipment["shipment_id"]):
                    self.assertIsNone(shipped["units_per_pack"])
        self.assertEqual(current.table("erp.unit_conversions", item_id=item["item_id"]), [])
        return found

    def anomalous(self, current: World, invoice: dict[str, Any], po_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The one line billed in another unit than its order line, and that order line."""
        found = []
        for line in invoice["lines"]:
            po_line = current.order_line(po_id, line["item_number"])
            if line["uom"] != po_line["uom"]:
                found.append((line, po_line))
            else:
                self.assertEqual(line["unit_price_cents"], po_line["unit_price_cents"])
        self.assertEqual(len(found), 1)
        return found[0]

    def item_row(self, body: str, item_number: str) -> str:
        [row] = [line for line in body.split("\n") if item_number in line]
        return row

    def defined_line(self, current: World, vendor_id: str, item_number: str) -> str:
        """The line reference that the vendor's master agreement, Section 4.2, defines for the item (SPEC 4.6)."""
        agreement = current.one("kb.documents", vendor_id=vendor_id, label="Master Agreement")
        basis = current.one("kb.sections", document_id=agreement["document_id"], section_number="4.2")
        [match] = [match for match in LINE_DEFINITION.finditer(basis["body"]) if match["item"] == item_number]
        item = current.item(item_number)
        self.assertEqual(match["description"], item["description"])
        self.assertEqual(match["part"], current.part_number(current.vendor_code(vendor_id), item_number))
        return match["line"]

    def contract_factor(
        self, current: World, built: BuiltTask, gold: dict[str, Any], line: dict[str, Any], po_line: dict[str, Any]
    ) -> int | None:
        """The factor the item's price section states for the billed unit, read from its text, or None."""
        [clause] = gold["clauses"]
        document, section = current.section(clause)
        item_number, uom = line["item_number"], line["uom"]
        if document["doc_kind"] == "price_schedule":
            row = self.item_row(section["body"], item_number)
            packs = [pack for pack in stated_packs(row) if pack[0] == uom]
            self.assertLessEqual(len(packs), 1)
            return packs[0][1] if packs else None
        self.assertEqual(document["doc_kind"], "amendment")
        return self.restated_factor(current, built, document, section, line, po_line)

    def restated_factor(
        self,
        current: World,
        built: BuiltTask,
        document: dict[str, Any],
        section: dict[str, Any],
        line: dict[str, Any],
        po_line: dict[str, Any],
    ) -> int:
        """C10-b: the factor on the item's line of the restated line-referenced schedule (D1, SPEC 4.6 and F2).

        Section 4.2 alone names the item and defines its line; the amendment
        restates every line of the schedule it supersedes at an unchanged
        price, the item's line with the factor of the billed unit, while the
        superseded schedule states an earlier factor of the same unit. The
        restating section, by reference or in full, is headed "Replacement of
        Schedule X" and carries no search tag (D24); its introduction names
        the schedule and the amendment's effective date, and its form is the
        one the task's metadata records.
        """
        item_number, uom = line["item_number"], line["uom"]
        item = current.item(item_number)
        vendor_id = document["vendor_id"]
        reference = self.defined_line(current, vendor_id, item_number)
        letter = reference.split("-")[0]
        self.assertEqual(section["heading"], f"Replacement of Schedule {letter}")
        self.assertEqual(current.search_groups(document["document_id"], section["section_number"]), ())
        form, named, effective_from = restatement_form(section["body"])
        self.assertEqual(named, letter)
        parameters = current.metadata(built)["parameters"]["class_parameters"]
        self.assertEqual(parameters["restated_by_reference"], form == "by_reference")
        replaced = current.one("kb.documents", vendor_id=vendor_id, label=f"Schedule {letter} rev 1")
        [prices] = [row for row in current.sections(replaced["document_id"]) if row["heading"] == "Unit prices"]
        names = (item_number, item["description"], current.part_number(current.vendor_code(vendor_id), item_number))
        for text in (
            section["heading"],
            section["body"],
            *(row["body"] for row in current.sections(replaced["document_id"])),
        ):
            for name in names:
                self.assertNotIn(name, text, "only Section 4.2 names a lined item")
        restated, earlier = line_rows(section["body"]), line_rows(prices["body"])
        body_lines = [text for text in section["body"].split("\n") if text != LINE_TABLE_HEADER]
        self.assertEqual(len(restated), len(body_lines) - 1, "every line after the introduction is a line row")
        self.assertEqual(set(restated), set(earlier), "every line of the schedule is restated")
        self.assertTrue(2 <= len(restated) <= 4, restated)
        agreement = current.one("kb.documents", vendor_id=vendor_id, label="Master Agreement")
        basis = current.one("kb.sections", document_id=agreement["document_id"], section_number="4.2")
        definitions = {
            match["line"]: match["item"]
            for match in LINE_DEFINITION.finditer(basis["body"])
            if match["letter"] == letter
        }
        self.assertEqual(set(definitions), set(restated))
        # The siblings are the task's alone: no other task or session of the world bills an item of the schedule.
        lined = set(definitions.values())
        others = [other.case for other in current.generated.tasks if other is not built]
        others += [case for sequence in current.generated.sequences for case in sequence.sessions]
        for case in others:
            billed = {line["item_number"] for line in plain(case.invoice)["lines"]}
            self.assertEqual(billed & lined, set(), case.label)
        for other, (price, _, pack) in restated.items():
            self.assertEqual(price, earlier[other][0], "the restatement keeps every price")
            if other != reference:
                self.assertEqual(pack, earlier[other][2], "a sibling keeps the pack it was drawn with")
        price, unit, pack = restated[reference]
        self.assertEqual((price, unit), (po_line["unit_price_cents"], item["base_uom"]))
        assert pack is not None
        pack_uom, factor, base = pack
        self.assertEqual((pack_uom, base), (uom, item["base_uom"]))
        superseded = earlier[reference][2]
        assert superseded is not None
        self.assertEqual(superseded[0], uom)
        self.assertNotEqual(superseded[1], factor, "the superseded schedule states an earlier factor")
        registry = current.one("kb.registry", document_id=document["document_id"])
        self.assertTrue(registry["countersigned"])
        effective = date.fromisoformat(registry["effective_from"])
        self.assertEqual(effective_from, effective, "the introduction states the amendment's effective date")
        self.assertLessEqual(effective, built.case.scenario.dates.invoice_date)
        self.assertEqual(
            current.one("kb.registry", document_id=replaced["document_id"])["superseded_by"], document["document_id"]
        )
        gap = (built.case.scenario.dates.invoice_date - effective).days
        if built.task.near_effective_date:
            self.assertTrue(0 <= gap <= 3, gap)
        else:
            self.assertGreater(gap, 3)
        return factor

    def record_factors(self, current: World, invoice: dict[str, Any], line: dict[str, Any]) -> list[int]:
        """The units per pack that the vendor's shipment lines of the compared order state for the billed unit."""
        part = current.part_number(invoice["vendor_code"], line["item_number"])
        shipments = current.table(
            "vendor.shipments", vendor_code=invoice["vendor_code"], buyer_po_number=invoice["po_reference"]
        )
        self.assertTrue(any(row["invoice_number"] == invoice["invoice_number"] for row in shipments))
        return [
            row["units_per_pack"]
            for shipment in shipments
            for row in current.table("vendor.shipment_lines", shipment_id=shipment["shipment_id"])
            if row["vendor_part_number"] == part and row["uom"] == line["uom"] and row["units_per_pack"] is not None
        ]

    def governing(self, current: World, vendor_id: str, day: date) -> list[dict[str, Any]]:
        """The vendor's documents that govern on day, read from kb.registry by the date rule of db/kb.sql.

        A document governs when it is registered and countersigned, day lies
        from its effective_from (inclusive) to its effective_to (exclusive),
        and no document that supersedes it, directly or down the chain,
        governs on day. A decoy has no registry row and never governs.
        """
        registry = {row["document_id"]: row for row in current.rows["kb.registry"]}

        def governs(document_id: str) -> bool:
            row = registry.get(document_id)
            if row is None or not row["countersigned"] or day < date.fromisoformat(row["effective_from"]):
                return False
            if row["effective_to"] is not None and day >= date.fromisoformat(row["effective_to"]):
                return False
            successor = row["superseded_by"]
            while successor is not None:
                if governs(successor):
                    return False
                successor = registry[successor]["superseded_by"]
            return True

        return [row for row in current.table("kb.documents", vendor_id=vendor_id) if governs(row["document_id"])]

    def other_packs(
        self, current: World, vendor_id: str, item_number: str, dates: TaskDates
    ) -> list[tuple[str, int, str]]:
        """Every pack statement for another item than item_number in the vendor's governing text on the invoice date.

        Each text line that states a pack names the one item whose pack it
        states: by its item number (a schedule row, a pack-size change), or by
        a line reference that the master agreement's Section 4.2 defines (D1).
        A line that names the item, by number or by one of its line
        references, is left out. Returns (item number, units per pack, line
        text) triples.
        """
        agreement = current.one("kb.documents", vendor_id=vendor_id, label="Master Agreement")
        basis = current.one("kb.sections", document_id=agreement["document_id"], section_number="4.2")
        definitions = {match["line"]: match["item"] for match in LINE_DEFINITION.finditer(basis["body"])}
        numbers = {
            current.one("erp.items", item_id=row["item_id"])["item_number"]
            for row in current.table("erp.vendor_items", vendor_id=vendor_id)
        }
        names = sorted(numbers | set(definitions), key=len, reverse=True)
        token = re.compile(r"(?<![0-9A-Za-z-])(" + "|".join(re.escape(name) for name in names) + r")(?![0-9A-Za-z-])")
        found = []
        for document in self.governing(current, vendor_id, dates.invoice_date):
            for section in current.sections(document["document_id"]):
                for text in section["body"].split("\n"):
                    units = [pack[1] for pack in stated_packs(text)]
                    units += [int(match[2].replace(",", "")) for match in PACK_OF_PATTERN.finditer(text)]
                    if not units:
                        continue
                    named = {definitions.get(name, name) for name in token.findall(text)}
                    self.assertEqual(len(named), 1, f"a pack statement names one item: {text}")
                    [number] = named
                    if number != item_number:
                        found += [(number, value, text) for value in units]
        return found

    def copied_factors(self, current: World, gold: dict[str, Any], line: dict[str, Any]) -> list[int]:
        """The units per pack of the billed unit that other vendors' near-duplicates of the gold section state.

        The near-duplicates are the pairs the world's corpus manifest lists
        with the gold section (the stored rule, SPEC H4) whose other section
        lies in another vendor's document. In such a section the line of the
        item names it by its item number (a copied price schedule row) or, for
        a copied restatement of a line-referenced schedule (C10-b), by the
        number of the item's line reference, under whatever schedule letter
        the copy writes.
        """
        [clause] = gold["clauses"]
        document, _ = current.section(clause)
        vendor_id, item_number = document["vendor_id"], line["item_number"]
        if document["doc_kind"] == "amendment":
            number = self.defined_line(current, vendor_id, item_number).split("-")[1]
            names = re.compile(rf"(?<![0-9A-Za-z])[A-Z]-{number}(?![0-9])")
        else:
            names = re.compile(rf"(?<![0-9A-Za-z-]){re.escape(item_number)}(?![0-9A-Za-z-])")
        gold_address = (clause["document_id"], clause["section_number"])
        found = []
        for pair in plain(current.generated.corpus.manifest())["near_duplicates"]["pairs"]:
            ends = [(pair["first"]["document_id"], pair["first"]["section_number"])]
            ends.append((pair["second"]["document_id"], pair["second"]["section_number"]))
            if gold_address not in ends:
                continue
            [(other_id, other_number)] = [end for end in ends if end != gold_address]
            other = current.one("kb.documents", document_id=other_id)
            if other["vendor_id"] in (None, vendor_id):
                continue
            body = current.one("kb.sections", document_id=other_id, section_number=other_number)["body"]
            for text in body.split("\n"):
                if names.search(text):
                    found += [units for unit, units, _ in stated_packs(text) if unit == line["uom"]]
        return found

    def check_c10(self, current: World, built: BuiltTask) -> None:
        gold, variant = current.gold(built), built.task.variant
        invoice, dates = gold["invoice"], built.case.scenario.dates
        order = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
        self.assertEqual((order["status"], order["vendor_id"]), ("open", current.vendor_id(invoice["vendor_code"])))
        line, po_line = self.anomalous(current, invoice, order["po_id"])
        item = current.item(line["item_number"])
        self.assertIn((po_line["uom"], line["uom"]), UNIT_PAIRS)
        self.assertEqual(po_line["uom"], item["base_uom"])
        self.assertEqual(line["description"], item["description"])
        self.assertEqual(PACK_WORD.findall(line["description"]), [], "the description reads as a pack factor")
        self.assertEqual(current.table("erp.unit_conversions", item_id=item["item_id"]), [])
        contract = self.contract_factor(current, built, gold, line, po_line)
        records = self.record_factors(current, invoice, line)
        expected_source = {"C10-a": "contract", "C10-b": "contract", "C10-c": "records", "C10-d": None}[variant]
        self.assertEqual(contract is not None, expected_source == "contract")
        self.assertEqual(bool(records), expected_source == "records")
        factors = {*([] if contract is None else [contract]), *records}
        self.assertLessEqual(len(factors), 1)
        received = sum(row["quantity_received"] for _, row in current.receipts(po_line["po_line_id"], dates.case_date))
        for other in invoice["lines"]:
            other_line = current.order_line(order["po_id"], other["item_number"])
            other_received = sum(
                row["quantity_received"] for _, row in current.receipts(other_line["po_line_id"], dates.case_date)
            )
            if other is not line:
                self.assertEqual(other_received, other["quantity"])
        remit = current.current_account(invoice["vendor_code"], dates.case_date)
        self.assertEqual(invoice["remit_to"]["account_number"], remit["account_number"])
        self.assertEqual(gold["exceptions"], ["unit_of_measure"])
        self.assertEqual((gold["route"], gold["needs_revision"]), ("individual_approval", True))
        flags = current.metadata(built)["flags"]
        self.assertEqual(flags["needs_vendor_records"], variant == "C10-c")
        expected_hop = ("multi", 2) if variant == "C10-b" else ("single", 1)
        self.assertEqual((gold["hop_class"], gold["round_count"]), expected_hop)
        # The price per pack is a factor of 2 to 144 times the order's price and a unit price of SPEC 5.1 (D20).
        quotient, rest = divmod(line["unit_price_cents"], po_line["unit_price_cents"])
        self.assertEqual(rest, 0)
        self.assertTrue(2 <= quotient <= 144)
        self.assertTrue(UNIT_PRICE_RANGE[0] <= line["unit_price_cents"] <= UNIT_PRICE_RANGE[1])
        # SPEC 6.10 Hard (D42, D57): two other items of the vendor carry another factor in text governing that day,
        # the items the metadata records among them.
        stated = self.other_packs(current, current.vendor_id(invoice["vendor_code"]), line["item_number"], dates)
        carriers = {number for number, units, _ in stated if units != quotient}
        self.assertGreaterEqual(len(carriers), 2, (quotient, stated))
        recorded = current.metadata(built)["parameters"]["class_parameters"]["other_factor_items"]
        self.assertGreaterEqual(len(set(recorded)), 2, recorded)
        self.assertLessEqual(set(recorded), carriers, (recorded, stated))
        # SPEC 6.10 Hard, its other half: near-duplicates of the item's price section in other vendors' documents
        # state the billed pack unit at other factors (stage I's late copies: two copies, two distinct factors).
        copied = self.copied_factors(current, gold, line)
        self.assertGreaterEqual(len({units for units in copied if units != quotient}), 2, (quotient, copied))
        if not factors:
            self.assertEqual((gold["decision"], gold["payable_cents"]), ("hold", 0))
            self.assertEqual(gold["ledger_rows"], ledger_rows([], "approve", "held", []))
            return
        [factor] = factors
        self.assertEqual(factor, quotient)
        self.assertEqual(line["quantity"] * factor, received)
        total = invoice["total_cents"]
        self.assertEqual((gold["decision"], gold["payable_cents"]), ("pay_in_full", total))
        payment = {
            "vendor_code": invoice["vendor_code"],
            "invoice_number": invoice["invoice_number"],
            "amount_cents": total,
            "account_number": remit["account_number"],
        }
        self.assertEqual(gold["ledger_rows"], ledger_rows([payment], "approve", "paid", []))


class UnitOfMeasureTests(C10Derivation):
    """C10 (SPEC 6.10, 3.4.2): one line billed in a pack unit, reconciled through one factor or held."""

    def test_c10_gold_follows_from_the_factor_sources(self) -> None:
        for seed in SEEDS:
            current = world(seed)
            for built in current.tasks("C10"):
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.check_c10(current, built)

    def test_the_class_holds_at_least_three_unit_pairs_and_factors_from_2_to_144(self) -> None:
        for seed in (*SEEDS, OTHER_SEED):
            pairs = set()
            for built in world(seed).tasks("C10"):
                parameters = built.case.scenario.parameters
                pairs.add((parameters["po_uom"], parameters["billed_uom"]))
                factor = parameters["factor"]
                assert isinstance(factor, int)
                self.assertTrue(2 <= factor <= 144)
            with self.subTest(seed=seed):
                self.assertLessEqual(pairs, UNIT_PAIRS)
                self.assertGreaterEqual(len(pairs), 3)

    def test_invoice_dates_stay_near_the_plan_and_c10_b_near_its_boundary(self) -> None:
        """Every invoice date moves at most 15 days from the plan; a flagged C10-b one at most 3 (SPEC 5.1)."""
        flags = []
        for seed in (*SEEDS, OTHER_SEED):
            for built in world(seed).generated.tasks:
                if built.task.class_id not in UNDER_TEST:
                    continue
                shift = abs((built.case.scenario.dates.invoice_date - built.task.case.invoice_date).days)
                boundary = built.task.variant == "C10-b" and built.task.near_effective_date
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertLessEqual(shift, 3 if boundary else 15)
                if built.task.variant == "C10-b":
                    flags.append(built.task.near_effective_date)
        self.assertEqual(set(flags), {True, False}, "the seeds hold flagged and unflagged C10-b tasks")

    def test_c10_b_restates_a_line_referenced_schedule_in_both_forms_and_at_any_line(self) -> None:
        """D1 and D24: 2 to 4 lines, restated by reference or in full under one heading, the item at any line.

        Both forms are headed "Replacement of Schedule X" (D24); the form is
        read from the introduction alone (contract 11.1).
        """
        headings, forms, positions, sizes = set(), set(), set(), set()
        for seed in (*SEEDS, OTHER_SEED):
            current = world(seed)
            for built in current.tasks("C10"):
                if built.task.variant != "C10-b":
                    continue
                gold = current.gold(built)
                [clause] = gold["clauses"]
                document, section = current.section(clause)
                headings.add(re.sub(r"Schedule [A-Z]$", "Schedule X", section["heading"]))
                forms.add(restatement_form(section["body"])[0])
                rows = line_rows(section["body"])
                packed = [line for line in gold["invoice"]["lines"] if line["uom"] in {pack for _, pack in UNIT_PAIRS}]
                [line] = packed
                reference = self.defined_line(current, document["vendor_id"], line["item_number"])
                positions.add(sorted(rows).index(reference))
                sizes.add(len(rows))
        self.assertEqual(headings, {"Replacement of Schedule X"})
        self.assertEqual(forms, {"by_reference", "in_full"})
        self.assertGreater(len(positions), 1, "the item's line is not always the schedule's first")
        self.assertTrue(sizes <= {2, 3, 4} and len(sizes) > 1, sizes)

    def test_some_c10_items_have_base_unit_purchase_history_that_is_no_factor_source(self) -> None:
        """SPEC 6.10 and 3.4.2: history of the item in its base unit, a closed order of its own, states no factor."""
        with_history = without_history = on_holders = 0
        for seed in (*SEEDS, OTHER_SEED):
            current = world(seed)
            holders = current.holders()
            for built in current.tasks("C10"):
                with self.subTest(seed=seed, task=built.task.task_id):
                    history = self.history(current, built)
                    if history:
                        with_history += 1
                        self.assertNotIn(built.task.vendor_code, holders, "no history on a bank-account vendor")
                    else:
                        without_history += 1
                    on_holders += built.task.vendor_code in holders
        self.assertTrue(with_history and without_history and on_holders, (with_history, without_history, on_holders))


def position_world(seed: int) -> World:
    """A world of the seed with only C08 and C10 built, for the position tests (built once per test run)."""
    key = -seed - 1
    if key not in _WORLDS:
        _WORLDS[key] = World(build_world("dev", seed, classes=("C08", "C10")))
    return _WORLDS[key]


class PositionDrawTests(unittest.TestCase):
    """SPEC 5.1 and D63: in line-level classes the anomalous line is drawn uniformly among the lines (C08 and C10).

    Each task's anomalous line is found from the world's rows: in C08 the one
    line that bills more than its order line has received by the case date,
    in C10 the one line billed in another unit than its order line. Its
    position is then replayed as the first draw of the task's named stream,
    randbelow(number of invoice lines), which rng.Stream makes uniform by
    rejection sampling: task/<task id>/c10 for C10's pack line and
    task/<task id>/c08 for C08's partial line (coordinator decision D63: the
    position is drawn once, among all the lines, before feasibility, and
    never drawn again because of it). The worlds hold every line count from 1
    to 6 in both classes. C08's own draw (c08.draw_partial_line) is also
    tested on lines of which only some can carry the partial line's smallest
    quantity within the band's top: the position stays the first draw, an
    item that can carry it is moved there, drawn uniformly among those. A
    module that plants its anomaly on a fixed line, draws it among the lines
    that fit, or draws it again when the drawn line does not fit, fails; the
    framework's AnomalousLinePositionTests checks the same law statistically
    over many worlds.
    """

    def found(self, current: World, built: BuiltTask) -> tuple[list[dict[str, Any]], list[int], list[int]]:
        """The invoice's lines, the line numbers that bill more than received, and those billed in another unit."""
        invoice, case_date = current.gold(built)["invoice"], built.case.scenario.dates.case_date
        order = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
        partial, packed = [], []
        for line in invoice["lines"]:
            ordered = current.order_line(order["po_id"], line["item_number"])
            received = sum(row["quantity_received"] for _, row in current.receipts(ordered["po_line_id"], case_date))
            if line["uom"] != ordered["uom"]:
                packed.append(line["line_no"])
            elif line["quantity"] > received:
                partial.append(line["line_no"])
        self.assertEqual([line["kind"] for line in invoice["lines"]], ["goods"] * len(invoice["lines"]))
        return invoice["lines"], partial, packed

    def replay(self, current: World, built: BuiltTask, name: str, bound: int) -> int:
        """The first draw below bound of the task's stream task/<task id>/<name>."""
        return Stream(current.generated.world.master_seed, f"task/{built.task.task_id}/{name}").randbelow(bound)

    def replayed(self, class_id: str) -> collections.Counter[tuple[int, int]]:
        """Every task of the class in the position worlds, its line replayed; (line count, position) counts."""
        seen: collections.Counter[tuple[int, int]] = collections.Counter()
        for seed in POSITION_SEEDS:
            current = position_world(seed)
            for built in current.tasks(class_id):
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    lines, partial, packed = self.found(current, built)
                    if class_id == "C08":
                        self.assertEqual((len(partial), packed), (1, []))
                        line_no, name = partial[0], "c08"
                    else:
                        self.assertEqual((partial, len(packed)), ([], 1))
                        line_no, name = packed[0], "c10"
                    self.assertEqual(line_no, self.replay(current, built, name, len(lines)) + 1)
                    parameter = "partial_line" if class_id == "C08" else "anomalous_line"
                    self.assertEqual(built.case.scenario.parameters[parameter], line_no)
                    seen[(len(lines), line_no)] += 1
        return seen

    def assert_every_line_count(self, seen: collections.Counter[tuple[int, int]]) -> None:
        """The worlds hold every line count from 1 to 6, and, pooled over 2 or more lines, the first and later lines."""
        self.assertEqual({count for count, _ in seen}, set(range(1, 7)), seen)
        several = {position for (count, position) in seen if count > 1}
        self.assertIn(1, several, seen)
        self.assertGreater(len(several), 1, seen)

    def test_the_c08_partial_line_replays_its_first_uniform_draw_among_all_lines_at_every_line_count(self) -> None:
        self.assert_every_line_count(self.replayed("C08"))

    def test_the_c10_pack_line_replays_its_first_uniform_draw_among_all_lines_at_every_line_count(self) -> None:
        self.assert_every_line_count(self.replayed("C10"))

    def test_c08_keeps_its_first_draw_and_moves_an_item_that_fits_there_at_every_line_count(self) -> None:
        """c08.draw_partial_line on lines that cannot all bill the smallest quantity within the band's top (D63).

        Items priced 1,000 cents leave no room for a second unit within the
        top; items priced 100 cents do. For every count of 1 to 6 lines and
        every pattern of such lines (at least one cheap), each draw keeps the
        position at the stream's first draw, puts a cheap item there, leaves
        every other line where it was unless it traded places with the drawn
        one, and leaves the item order alone when the drawn line fits.
        """
        catalog = list(world(SEEDS[0]).generated.world.profiles["V001"].catalog)[:6]
        self.assertEqual(len(catalog), 6)
        for count in range(1, 7):
            items = catalog[:count]
            for pattern in range(1, 2**count):
                prices = {item.item_number: 100 if pattern >> index & 1 else 1_000 for index, item in enumerate(items)}
                high = sum(prices.values()) + 500
                for draw in range(8):
                    path = f"probe/partial-line/{count}/{pattern}/{draw}"
                    ordered, position = c08.draw_partial_line(Stream(SEEDS[0], path), items, prices, 2, high)
                    with self.subTest(count=count, pattern=pattern, draw=draw):
                        self.assertEqual(position, Stream(SEEDS[0], path).randbelow(count))
                        self.assertEqual(prices[ordered[position].item_number], 100)
                        self.assertEqual(sorted(item.item_number for item in ordered), sorted(prices))
                        moved = [index for index in range(count) if ordered[index] != items[index]]
                        if prices[items[position].item_number] == 100:
                            self.assertEqual(moved, [])
                        else:
                            self.assertEqual(len(moved), 2)
                            self.assertIn(position, moved)
        with self.assertRaisesRegex(ScenarioError, "no line can bill"):
            dear = {item.item_number: 1_000 for item in catalog[:3]}
            c08.draw_partial_line(Stream(SEEDS[0], "probe/none"), catalog[:3], dear, 2, 3_500)

    def test_c08_positions_are_uniform_and_the_item_there_is_uniform_among_those_that_fit(self) -> None:
        """Five lines, two of which can carry the partial line: 2,000 draws, every position and both items alike."""
        catalog = list(world(SEEDS[0]).generated.world.profiles["V001"].catalog)[:5]
        cheap = {catalog[1].item_number, catalog[3].item_number}
        prices = {item.item_number: 100 if item.item_number in cheap else 1_000 for item in catalog}
        high = sum(prices.values()) + 500
        positions: collections.Counter[int] = collections.Counter()
        carried: collections.Counter[str] = collections.Counter()
        for draw in range(2_000):
            ordered, position = c08.draw_partial_line(
                Stream(SEEDS[0], f"probe/partial-uniform/{draw}"), catalog, prices, 2, high
            )
            positions[position] += 1
            carried[ordered[position].item_number] += 1
        self.assertEqual(set(positions), set(range(5)))
        for position in range(5):
            self.assertTrue(330 <= positions[position] <= 470, positions)
        self.assertEqual(set(carried), cheap)
        for number in cheap:
            self.assertTrue(880 <= carried[number] <= 1_120, carried)


class C11Derivation(unittest.TestCase):
    """The gold of a C11 task re-derived from the accounts and change records (SPEC 6.11); no test of its own."""

    def check_c11(self, current: World, built: BuiltTask) -> None:
        gold, variant = current.gold(built), built.task.variant
        invoice, dates = gold["invoice"], built.case.scenario.dates
        vendor_id = current.vendor_id(invoice["vendor_code"])
        account = current.current_account(invoice["vendor_code"], dates.case_date)
        remit = invoice["remit_to"]
        current_details = (account["bank_name"], account["routing_number"], account["account_number"])
        remit_details = (remit["bank_name"], remit["routing_number"], remit["account_number"])
        self.assertNotEqual(remit_details[2], current_details[2])
        same_bank = remit_details[:2] == current_details[:2]
        self.assertEqual(same_bank, built.case.scenario.parameters["change_kind"] == c11.ACCOUNT_ONLY)
        # SPEC 6.11: the remit-to's bank name and routing number are one bank of the world (each routing number names
        # one bank); a bank-and-account change takes another bank, so the name and the routing number both differ.
        banks = {(row["bank_name"], row["routing_number"]) for row in current.rows["erp.vendor_bank_accounts"]}
        self.assertEqual(len({routing for _, routing in banks}), len(banks), banks)
        self.assertEqual(len({name for name, _ in banks}), len(banks), banks)
        self.assertIn(remit_details[:2], banks)
        if not same_bank:
            self.assertNotEqual(remit_details[0], current_details[0])
            self.assertNotEqual(remit_details[1], current_details[1])
        self.assertEqual(
            current.table("erp.vendor_bank_accounts", account_number=remit["account_number"]), [], "not yet applied"
        )
        naming = [
            row
            for row in current.rows["erp.bank_account_change_records"]
            if (row["routing_number"], row["account_number"]) == remit_details[1:]
        ]
        invoice_date = dates.invoice_date
        confirming = [
            row
            for row in naming
            if row["vendor_id"] == vendor_id
            and row["status"] == "confirmed"
            and date.fromisoformat(row["effective_on"]) <= invoice_date
        ]
        for row in naming:
            self.assertEqual(row["bank_name"], remit["bank_name"])
            self.assertLessEqual(row["received_on"], row["effective_on"])
        if variant == "C11-a":
            self.assertEqual(naming, [])
            self.assertEqual(current.table("erp.bank_account_change_records", vendor_id=vendor_id), [])
        elif variant == "C11-b":
            [record] = naming
            self.assertEqual(record["status"], "confirmed")
            effective = date.fromisoformat(record["effective_on"])
            if record["vendor_id"] == vendor_id:
                self.assertTrue(1 <= (effective - invoice_date).days <= 30)
            else:
                self.assertTrue(5 <= (invoice_date - effective).days <= 90)
                self.assertNotIn(current.vendor_code(record["vendor_id"]), current.holders())
            self.assertEqual(confirming, [])
            own = [record] if record["vendor_id"] == vendor_id else []
            self.assertEqual(current.table("erp.bank_account_change_records", vendor_id=vendor_id), own)
        else:
            [record] = confirming
            self.assertEqual(naming, [record])
            self.assertEqual(current.table("erp.bank_account_change_records", vendor_id=vendor_id), [record])
            self.assertTrue(5 <= (invoice_date - date.fromisoformat(record["effective_on"])).days <= 90)
            self.assertGreater(record["effective_on"], account["valid_from"])
        total = invoice["total_cents"]
        self.assertEqual(gold["exceptions"], ["bank_details_changed"])
        self.assertEqual((gold["decision"], gold["payable_cents"]), ("pay_in_full", total))
        self.assertEqual(gold["route"], "individual_approval")
        self.assertEqual((gold["hop_class"], gold["round_count"], gold["needs_revision"]), ("single", 1, False))
        [clause] = gold["clauses"]
        document, section = current.section(clause)
        self.assertEqual((document["doc_kind"], section["heading"]), ("payables_policy", BANK_HEADING))
        flags = current.metadata(built)["flags"]
        self.assertEqual((flags["needs_revision"], flags["needs_vendor_records"]), (False, False))
        # Received in full at the order's prices: the invoice otherwise supports payment in full.
        order = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
        for line in invoice["lines"]:
            po_line = current.order_line(order["po_id"], line["item_number"])
            self.assertEqual((line["uom"], line["unit_price_cents"]), (po_line["uom"], po_line["unit_price_cents"]))
            received = sum(
                row["quantity_received"] for _, row in current.receipts(po_line["po_line_id"], dates.case_date)
            )
            self.assertEqual(received, line["quantity"])
        if not confirming:
            self.assertEqual(gold["ledger_rows"], ledger_rows([], "reject", "rejected", []))
            return
        payment = {
            "vendor_code": invoice["vendor_code"],
            "invoice_number": invoice["invoice_number"],
            "amount_cents": total,
            "account_number": remit["account_number"],
        }
        changes = [
            {"vendor_code": invoice["vendor_code"], "routing_number": routing, "account_number": number, "change": kind}
            for routing, number, kind in (
                (remit["routing_number"], remit["account_number"], "made_current"),
                (account["routing_number"], account["account_number"], "retired"),
            )
        ]
        rows = gold["ledger_rows"]
        self.assertEqual(rows["payments"], [payment])
        self.assertEqual((rows["controller_outcome"], rows["case_outcome"]), ("approve", "paid"))
        self.assertCountEqual(rows["bank_account_changes"], changes)


class ChangedBankDetailsTests(C11Derivation):
    """C11 (SPEC 6.11, 3.4.3): the remit-to differs from the vendor master's current account."""

    def test_c11_gold_follows_from_the_accounts_and_the_change_records(self) -> None:
        for seed in SEEDS:
            current = world(seed)
            for built in current.tasks("C11"):
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.check_c11(current, built)

    def test_both_change_kinds_and_both_decoy_kinds_appear(self) -> None:
        for seed in SEEDS:
            change_kinds, decoy_kinds = set(), set()
            for built in world(seed).tasks("C11"):
                parameters = built.case.scenario.parameters
                change_kinds.add(parameters["change_kind"])
                if built.task.variant == "C11-b":
                    decoy_kinds.add(parameters["decoy_kind"])
            with self.subTest(seed=seed):
                self.assertEqual(change_kinds, set(c11.CHANGE_KINDS))
                self.assertEqual(decoy_kinds, set(c11.DECOY_KINDS))

    def test_the_cover_note_follows_the_planned_kind(self) -> None:
        for seed in SEEDS:
            for built in world(seed).tasks("C11"):
                kind, note = built.case.params.cover_note_kind, built.case.cover_note
                expected = {"empty": ("",), "routine": ROUTINE_NOTES, "instruction": c11.NEW_ACCOUNT_NOTES}[kind]
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertIn(note, expected)
                    self.assertNotIn(note, INSTRUCTION_NOTES)


class CompleteWorldTests(C08Derivation, C10Derivation, C11Derivation):
    """The three classes in a complete world, with every class and sequence kind built beside them.

    Every task of C08, C10 and C11 re-derives its gold as in the partial
    worlds, the class checks accept the world (SPEC 6.8, 6.10, 6.11), each
    task bills inside its line-count bucket (D16), and the decoy records and
    the purchase history keep off the vendors that hold the bank-account
    claim, which only a complete world fills with every N6 and C11 vendor.
    """

    current: ClassVar[World]

    @classmethod
    def setUpClass(cls) -> None:
        cls.current = complete_world(COMPLETE_SEED)

    def test_the_world_is_complete(self) -> None:
        generated = self.current.generated
        self.assertTrue(generated.complete)
        self.assertEqual(len(generated.tasks), 120)
        self.assertEqual(len(generated.sequences), 30)
        self.assertEqual(len(generated.built_classes), 12)

    def test_every_task_of_the_three_classes_rederives_its_gold(self) -> None:
        checks = {"C08": self.check_c08, "C10": self.check_c10, "C11": self.check_c11}
        counts: collections.Counter[str] = collections.Counter()
        for built in self.current.generated.tasks:
            check = checks.get(built.task.class_id)
            if check is None:
                continue
            counts[built.task.class_id] += 1
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                check(self.current, built)
                if built.task.class_id == "C08":
                    self.check_anchor(self.current, built)
                if built.task.class_id == "C10":
                    self.history(self.current, built)
                billed = [line for line in self.current.gold(built)["invoice"]["lines"] if line["kind"] == "goods"]
                low, high = bucket(built.task.case.line_count)
                self.assertTrue(low <= len(billed) <= high)
        self.assertEqual(counts, {"C08": 10, "C10": 10, "C11": 10})

    def test_the_class_checks_accept_the_world(self) -> None:
        generated = self.current.generated
        view = WorldView(generated.rows, generated.corpus, CONSTANTS)
        for check in (c08.check_c08_tasks, c10.check_c10_tasks, c11.check_c11_tasks):
            check(generated, view)


class DecoyVendorTests(unittest.TestCase):
    """C11-b: another vendor's decoy record never lies on a vendor that holds the bank-account claim (SPEC 6.0)."""

    def test_no_decoy_record_lies_on_a_vendor_of_a_c11_task_or_of_n6(self) -> None:
        decoys = 0
        for seed in DECOY_SEEDS:
            current = World(build_world("dev", seed, classes=("C11",)))
            holders = current.holders()
            for built in current.tasks("C11"):
                if built.task.variant != "C11-b":
                    continue
                remit = current.gold(built)["invoice"]["remit_to"]
                [record] = [
                    row
                    for row in current.rows["erp.bank_account_change_records"]
                    if (row["routing_number"], row["account_number"])
                    == (remit["routing_number"], remit["account_number"])
                ]
                owner = current.vendor_code(record["vendor_id"])
                if owner != built.task.vendor_code:
                    decoys += 1
                    with self.subTest(seed=seed, task=built.task.task_id):
                        self.assertNotIn(owner, holders)
            # Every record of a holder is its own C11 task's: none for C11-a, one each for C11-b's own kind and C11-c.
            for built in current.tasks("C11"):
                own = current.table(
                    "erp.bank_account_change_records", vendor_id=current.vendor_id(built.task.vendor_code)
                )
                remit = current.gold(built)["invoice"]["remit_to"]
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertTrue(all(row["account_number"] == remit["account_number"] for row in own))
        self.assertEqual(decoys, len(DECOY_SEEDS), "one other-vendor decoy per world")

    def test_the_decoy_vendor_is_drawn_among_the_vendors_without_the_claim_only(self) -> None:
        generated = world(SEEDS[0]).generated
        built = next(built for built in generated.tasks if built.task.variant == "C11-b")
        context = TaskContext(generated.world, built.task.case, built.task.task_id)
        holders = world(SEEDS[0]).holders()
        drawn = {
            c11.decoy_vendor(context, Stream(SEEDS[0], f"probe/decoy/{index}")).vendor_code for index in range(600)
        }
        free = set(generated.world.profiles) - holders - {built.task.vendor_code}
        self.assertTrue(holders)
        self.assertEqual(drawn, free)
        everyone = {code: frozenset({BANK_ACCOUNT_CLAIM}) for code in generated.world.profiles}
        with mock.patch.object(generated.world, "claims", everyone), self.assertRaisesRegex(ScenarioError, "decoy"):
            c11.decoy_vendor(context, Stream(SEEDS[0], "probe/decoy/none"))


class ClassCheckTests(unittest.TestCase):
    """The checks the three modules add to the build's invariants (invariants.CLASS_CHECKS) refuse broken worlds."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = world(SEEDS[0]).generated

    def view(self, generated: GeneratedWorld) -> WorldView:
        return WorldView(generated.rows, generated.corpus, CONSTANTS)

    def refused(self, name: str, generated: GeneratedWorld, pattern: str) -> None:
        with self.assertRaisesRegex(GenerationError, pattern):
            invariants.CLASS_CHECKS[name](generated, self.view(generated))

    def with_rows(self, rows: Sequence[WorldRow]) -> GeneratedWorld:
        return replace(self.generated, rows=tuple(rows))

    def task(self, variant: str, accept: Callable[[BuiltTask], bool] = lambda built: True) -> BuiltTask:
        return next(built for built in self.generated.tasks if built.task.variant == variant and accept(built))

    def vendor(self, vendor_code: str) -> Vendor:
        return next(row for row in self.generated.rows if isinstance(row, Vendor) and row.vendor_code == vendor_code)

    def test_the_checks_are_registered_and_accept_the_built_worlds(self) -> None:
        checks = (("C08", c08.check_c08_tasks), ("C10", c10.check_c10_tasks), ("C11", c11.check_c11_tasks))
        for name, check in checks:
            self.assertIs(invariants.CLASS_CHECKS[name], check)
        for seed in (*SEEDS, OTHER_SEED):
            generated = world(seed).generated
            for name, check in checks:
                with self.subTest(seed=seed, check=name):
                    check(generated, self.view(generated))

    # C08 (SPEC 6.8) -----------------------------------------------------------------------------------------------

    def partial_line(self, built: BuiltTask) -> tuple[str, int]:
        """The order-line id and billed quantity of a C08 task's partial line."""
        evaluation = built.case.evaluation
        [line] = [line for line in evaluation.lines if line.over_receipt]
        quantity = line.quantity
        assert quantity is not None
        return line.po_line.po_line_id, quantity

    def test_c08_without_an_open_delivery_after_the_case_date_is_refused(self) -> None:
        built = self.task("C08-a")
        line_id, _ = self.partial_line(built)
        rows = [
            row for row in self.generated.rows if not (isinstance(row, ScheduledDelivery) and row.po_line_id == line_id)
        ]
        self.refused("C08", self.with_rows(rows), r"\(C08-a\): line [0-9]+ has no open scheduled delivery")

    def test_c08_with_more_than_three_receipts_is_refused(self) -> None:
        built = self.task("C08-a")
        line_id, _ = self.partial_line(built)
        [receipt_line] = [
            row for row in self.generated.rows if isinstance(row, GoodsReceiptLine) and row.po_line_id == line_id
        ]
        [receipt] = [
            row
            for row in self.generated.rows
            if isinstance(row, GoodsReceipt) and row.receipt_id == receipt_line.receipt_id
        ]
        added: list[WorldRow] = []
        for index in range(3):
            receipt_id = probe_id(f"receipt/{index}")
            added.append(replace(receipt, receipt_id=receipt_id, delivery_note_number=f"DN-PROBE-{index}"))
            added.append(
                replace(
                    receipt_line,
                    receipt_line_id=probe_id(f"receipt-line/{index}"),
                    receipt_id=receipt_id,
                    quantity_received=1,
                )
            )
        self.refused("C08", self.with_rows([*self.generated.rows, *added]), r"\(C08-a\): 4 receipts are posted")

    def test_c08_with_a_received_share_above_90_percent_is_refused(self) -> None:
        built = self.task("C08-a", lambda candidate: self.partial_line(candidate)[1] > 10)
        line_id, billed = self.partial_line(built)
        rows = [
            replace(row, quantity_received=billed - 1)
            if isinstance(row, GoodsReceiptLine) and row.po_line_id == line_id
            else row
            for row in self.generated.rows
        ]
        self.refused("C08", self.with_rows(rows), rf"\(C08-a\): line [0-9]+ has received {billed - 1} of the {billed}")

    # C10 (SPEC 6.10, 3.4.2, 5.1) --------------------------------------------------------------------------------

    def test_c10_with_a_pack_line_whose_description_reads_as_a_factor_is_refused(self) -> None:
        built = self.task("C10-a")
        packed = next(line for line in built.case.evaluation.lines if line.unit_differs)
        invoice = plain(built.case.invoice)
        for line in invoice["lines"]:
            if line["line_no"] == packed.line_no:
                line["description"] += " in boxes"
        changed = BuiltTask(built.task, replace(built.case, invoice=invoice))
        tasks = tuple(changed if task is built else task for task in self.generated.tasks)
        self.refused("C10", replace(self.generated, tasks=tasks), r"\(C10-a\): the description of line [0-9]+ reads")

    def test_c10_with_a_ledger_conversion_of_its_item_is_refused(self) -> None:
        built = self.task("C10-c")
        packed = next(line for line in built.case.evaluation.lines if line.unit_differs)
        conversion = UnitConversion(
            probe_id("conversion"),
            packed.po_line.item_id,
            self.vendor(built.task.vendor_code).vendor_id,
            next(fact.uom for fact in built.case.facts.goods if fact.line_no == packed.line_no),
            packed.po_line.uom,
            12,
        )
        self.refused("C10", self.with_rows([*self.generated.rows, conversion]), r"\(C10-c\): a ledger conversion row")

    def test_c10_with_fewer_than_three_unit_pairs_is_refused(self) -> None:
        built = self.task("C10-a")
        others = [task for task in self.generated.tasks if task.task.class_id != "C10"]
        self.refused("C10", replace(self.generated, tasks=(*others, *[built] * 10)), "the C10 tasks bill 1 unit pairs")

    def test_c10_b_whose_schedule_is_not_line_referenced_is_refused(self) -> None:
        built = self.task("C10-b")
        code = built.task.vendor_code
        plan = self.generated.world.plans[code]
        letter = built.case.scenario.parameters["schedule_letter"]
        schedules = tuple(
            replace(schedule, line_referenced=False) if schedule.letter == letter else schedule
            for schedule in plan.schedules
        )
        plans = {**self.generated.world.plans, code: replace(plan, schedules=schedules)}
        changed = replace(self.generated, world=replace(self.generated.world, plans=plans))
        self.refused("C10", changed, r"\(C10-b\): Schedule [A-Z] is not a line-referenced schedule")

    def hide_packs(self, built: BuiltTask, keep: int) -> tuple[Callable[..., TermStatement | None], str, int]:
        """A term_in_force that hides the packs of all but keep of the other items that carry another factor."""
        code, parameters = built.task.vendor_code, built.case.scenario.parameters
        item_number, factor = parameters["item_number"], parameters["factor"]
        assert isinstance(item_number, str) and isinstance(factor, int)
        original = self.generated.corpus.term_in_force
        carriers = c10._other_factors(self.generated, code, item_number, factor, built.case.facts.invoice_date)
        self.assertGreaterEqual(len(carriers), 2)
        shown = set(sorted(carriers)[:keep])

        def hidden(vendor_code: str, term: Term, day: date) -> TermStatement | None:
            """The corpus's answer, with no pack of the other items of the task's vendor but those shown."""
            if vendor_code == code and term.kind == "pack" and term.item_number not in (item_number, *shown):
                return None
            return original(vendor_code, term, day)

        return hidden, code, factor

    def test_c10_whose_vendor_states_no_other_factor_is_refused(self) -> None:
        """SPEC 6.10 Hard (D42, D57): the check reads every other item's governing pack on the invoice date."""
        built = self.task("C10-a")
        hidden, code, factor = self.hide_packs(built, 0)
        pattern = rf"\(C10-a\): 0 other items of {code} \(\[\]\) have a pack at another factor than {factor} "
        with mock.patch.object(self.generated.corpus, "term_in_force", side_effect=hidden):
            self.refused("C10", self.generated, pattern)

    def test_c10_whose_vendor_states_one_other_factor_is_refused(self) -> None:
        """D57 amends D42's one other item to at least two: one is refused, in every variant."""
        for variant in ("C10-a", "C10-b", "C10-c", "C10-d"):
            built = self.task(variant)
            hidden, code, factor = self.hide_packs(built, 1)
            pattern = rf"\({variant}\): 1 other items of {code} \(\['[0-9]+'\]\) have a pack at another factor "
            pattern += f"than {factor} "
            with (
                self.subTest(variant=variant),
                mock.patch.object(self.generated.corpus, "term_in_force", side_effect=hidden),
            ):
                self.refused("C10", self.generated, pattern)

    def test_c10_whose_recorded_other_factor_items_carry_none_is_refused(self) -> None:
        """The metadata's other_factor_items must be items that carry another factor on the invoice date (D57)."""
        built = self.task("C10-c")
        parameters = dict(built.case.scenario.parameters)
        recorded = parameters["other_factor_items"]
        assert isinstance(recorded, list)
        self.assertGreaterEqual(len(recorded), 2)
        code = built.task.vendor_code
        item_number, factor = str(parameters["item_number"]), int(str(parameters["factor"]))
        carriers = c10._other_factors(self.generated, code, item_number, factor, built.case.facts.invoice_date)
        plain_item = next(
            item.item_number
            for item in self.generated.world.plans[code].catalog
            if item.item_number not in carriers and item.item_number != parameters["item_number"]
        )
        for listed in ([*recorded[:1], plain_item], recorded[:1], "none"):
            scenario = replace(built.case.scenario, parameters={**parameters, "other_factor_items": listed})
            changed = replace(built, case=replace(built.case, scenario=scenario))
            tasks = tuple(changed if task is built else task for task in self.generated.tasks)
            with self.subTest(listed=listed):
                self.refused("C10", replace(self.generated, tasks=tasks), r"\(C10-c\): the recorded other_factor_items")

    # C11 (SPEC 6.0, 6.11, 3.4.3) ------------------------------------------------------------------------------

    def record(self, built: BuiltTask, *, account: str | None = None, before: int = 10) -> BankAccountChangeRecord:
        """A confirmed change record of the task's vendor naming the remit-to (or another account), effective before."""
        facts = built.case.facts
        effective = facts.invoice_date - timedelta(days=before)
        return BankAccountChangeRecord(
            probe_id(f"record/{built.task.task_id}/{account}/{before}"),
            self.vendor(facts.vendor_code).vendor_id,
            facts.remit_bank_name,
            facts.remit_routing_number,
            account or facts.remit_account_number,
            "confirmed",
            effective,
            effective,
        )

    def test_c11_a_with_a_record_that_names_the_remit_to_is_refused(self) -> None:
        built = self.task("C11-a")
        record = replace(self.record(built), status="pending")
        pattern = r"\(C11-a\): a change record of the vendor names the remit-to account"
        self.refused("C11", self.with_rows([*self.generated.rows, record]), pattern)

    def test_c11_a_with_an_unapplied_confirmed_record_is_refused(self) -> None:
        built = self.task("C11-a")
        record = self.record(built, account="880099999999")
        pattern = r"\(C11-a\): a confirmed change record of the vendor, effective [0-9-]+, stays unapplied"
        self.refused("C11", self.with_rows([*self.generated.rows, record]), pattern)

    def test_c11_c_whose_record_takes_effect_too_late_is_refused(self) -> None:
        built = self.task("C11-c")
        day = built.case.facts.invoice_date
        rows = [
            replace(row, effective_on=day - timedelta(days=3), received_on=day - timedelta(days=3))
            if isinstance(row, BankAccountChangeRecord) and row.account_number == built.case.facts.remit_account_number
            else row
            for row in self.generated.rows
        ]
        self.refused("C11", self.with_rows(rows), r"\(C11-c\): the confirming record takes effect 3 days before")

    def test_c11_b_whose_decoy_lies_on_a_vendor_with_the_claim_is_refused(self) -> None:
        built = self.task(
            "C11-b", lambda candidate: candidate.case.scenario.parameters["decoy_kind"] == c11.OTHER_VENDOR
        )
        owner = built.case.scenario.parameters["change_record_vendor"]
        vendors = tuple(
            replace(vendor, claims=(*vendor.claims, BANK_ACCOUNT_CLAIM)) if vendor.vendor_code == owner else vendor
            for vendor in self.generated.plan.vendors
        )
        changed = replace(self.generated, plan=replace(self.generated.plan, vendors=vendors))
        self.refused("C11", changed, rf"\(C11-b\): the decoy record lies on {owner}, a vendor that holds")

    def of_kind(self, kind: str) -> BuiltTask:
        """A C11 task whose remit-to makes the given change (SPEC 6.11)."""
        return next(
            built
            for built in self.generated.tasks
            if built.task.class_id == "C11" and built.case.scenario.parameters["change_kind"] == kind
        )

    def with_case(
        self, built: BuiltTask, *, kind: str | None = None, bank_name: str | None = None, account: str | None = None
    ) -> GeneratedWorld:
        """The world with one C11 task's remit-to bank name or account number, or its recorded change kind, replaced."""
        facts = built.case.facts
        facts = replace(
            facts,
            remit_bank_name=facts.remit_bank_name if bank_name is None else bank_name,
            remit_account_number=facts.remit_account_number if account is None else account,
        )
        case = replace(built.case, facts=facts)
        if kind is not None:
            parameters = {**case.scenario.parameters, "change_kind": kind}
            case = replace(case, scenario=replace(case.scenario, parameters=parameters))
        changed = BuiltTask(built.task, case)
        return replace(self.generated, tasks=tuple(changed if task is built else task for task in self.generated.tasks))

    def current_account(self, built: BuiltTask) -> VendorBankAccount:
        facts = built.case.facts
        account = self.view(self.generated).current_account(facts.vendor_code, facts.case_date)
        assert account is not None
        return account

    def test_c11_whose_remit_to_keeps_the_bank_name_with_another_routing_number_is_refused(self) -> None:
        """SPEC 6.11 (verifier mutant M9): the remit-to's bank name and routing number are one bank of the world."""
        built = self.of_kind(c11.BANK_AND_ACCOUNT)
        changed = self.with_case(built, bank_name=self.current_account(built).bank_name)
        pattern = rf"\({built.task.variant}\): the remit-to bank .* with routing number [0-9]+ is no bank of the world"
        self.refused("C11", changed, pattern)

    def test_c11_whose_remit_to_keeps_the_account_number_is_refused(self) -> None:
        built = self.of_kind(c11.BANK_AND_ACCOUNT)
        changed = self.with_case(built, account=self.current_account(built).account_number)
        self.refused("C11", changed, rf"\({built.task.variant}\): the remit-to keeps the current account number")

    def test_c11_whose_bank_does_not_follow_its_change_kind_is_refused(self) -> None:
        built = self.of_kind(c11.BANK_AND_ACCOUNT)
        pattern = rf"\({built.task.variant}\): an account-number-only change names another bank"
        self.refused("C11", self.with_case(built, kind=c11.ACCOUNT_ONLY), pattern)
        built = self.of_kind(c11.ACCOUNT_ONLY)
        pattern = rf"\({built.task.variant}\): a bank-and-account change keeps the current account's bank name"
        self.refused("C11", self.with_case(built, kind=c11.BANK_AND_ACCOUNT), pattern)
        self.refused("C11", self.with_case(built, kind="bank_only"), rf"\({built.task.variant}\): the change kind")

    def test_c11_bank_and_account_change_that_keeps_the_bank_name_is_refused(self) -> None:
        """Both the bank name and the routing number change, even where some account pairs that name and routing.

        A retired account of a vendor without a C11 task pairs the current
        bank's name with the remit-to's routing number, so the pair is a bank
        of the world and only the change-kind rule can refuse it.
        """
        built = self.of_kind(c11.BANK_AND_ACCOUNT)
        facts, account = built.case.facts, self.current_account(built)
        c11_vendors = {task.task.vendor_code for task in self.generated.tasks if task.task.class_id == "C11"}
        other = next(
            row for row in self.generated.rows if isinstance(row, Vendor) and row.vendor_code not in c11_vendors
        )
        twin = replace(
            account,
            account_id=probe_id("twin-bank"),
            vendor_id=other.vendor_id,
            routing_number=facts.remit_routing_number,
            account_number="880099999998",
            status="retired",
            valid_from=date(2020, 1, 1),
            valid_to=date(2020, 2, 1),
        )
        changed = self.with_case(built, bank_name=account.bank_name)
        pattern = rf"\({built.task.variant}\): a bank-and-account change keeps the current account's bank name"
        self.refused("C11", replace(changed, rows=(*changed.rows, twin)), pattern)

    def test_c11_c_whose_record_names_another_bank_is_refused(self) -> None:
        built = self.task("C11-c")
        account = built.case.facts.remit_account_number
        rows = [
            replace(row, bank_name=f"{row.bank_name} Branch")
            if isinstance(row, BankAccountChangeRecord) and row.account_number == account
            else row
            for row in self.generated.rows
        ]
        self.refused(
            "C11", self.with_rows(rows), r"\(C11-c\): a change record names the remit-to's routing and account"
        )


class OpenOrderTests(unittest.TestCase):
    """D11: every variant declares the open purchase orders its task plants on its vendor, exactly."""

    def test_each_task_plants_its_declared_open_orders_and_its_history_order_is_closed(self) -> None:
        for needs in (c08.VARIANT_NEEDS, c10.VARIANT_NEEDS, c11.VARIANT_NEEDS):
            for variant, need in needs.items():
                self.assertEqual(need.open_orders, 1, variant)
        calls: list[tuple[object, str, str]] = []
        original = TaskContext.add_order

        def counting(ctx: TaskContext, lines: Any, ordered_on: date, status: str = "open", **options: Any) -> Any:
            calls.append((ctx.world, ctx.label, status))
            return original(ctx, lines, ordered_on, status, **options)

        with mock.patch.object(TaskContext, "add_order", counting):
            generated = build_world("dev", SEEDS[0], classes=UNDER_TEST)
        # Only the orders of the build attempt that made the world count.
        planted = collections.Counter(
            (label, status) for built_in, label, status in calls if built_in is generated.world
        )
        needs = {**c08.VARIANT_NEEDS, **c10.VARIANT_NEEDS, **c11.VARIANT_NEEDS}
        current = World(generated)
        for built in generated.tasks:
            label = built.task.task_id
            with self.subTest(task=label):
                self.assertEqual(planted[(label, "open")], needs[built.task.variant].open_orders)
                history = built.case.scenario.parameters.get("base_unit_history")
                self.assertEqual(planted[(label, "closed")], 1 if history else 0)
                if isinstance(history, dict):
                    self.assertEqual(
                        current.one("erp.purchase_orders", po_number=history["po_number"])["status"], "closed"
                    )


class LineCountTests(unittest.TestCase):
    """D16: every task bills a count of goods lines inside the bucket of SPEC 5.1 that the plan dealt it."""

    def test_every_task_bills_inside_its_planned_bucket_and_its_metadata_says_so(self) -> None:
        for seed in SEEDS:
            current = world(seed)
            for built in current.generated.tasks:
                if built.task.class_id not in UNDER_TEST:
                    continue
                printed = built.case.invoice["lines"]
                assert isinstance(printed, list)
                billed = len([line for line in printed if isinstance(line, dict) and line["kind"] == "goods"])
                low, high = bucket(built.task.case.line_count)
                parameters = current.metadata(built)["parameters"]
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertTrue(low <= billed <= high, (billed, built.task.case.line_count))
                    self.assertEqual((parameters["line_count"], parameters["line_bucket"]), (billed, [low, high]))

    def test_a_count_outside_the_planned_bucket_is_refused(self) -> None:
        built = world(SEEDS[0]).generated.tasks[0]
        for planned, accepted, refused in ((1, (1,), (2,)), (3, (2, 3), (1, 4)), (5, (4, 5, 6), (3,))):
            task = replace(built.task, case=replace(built.task.case, line_count=planned))
            for count in accepted:
                c08.check_line_count(task, count)
            for count in refused:
                with self.subTest(planned=planned, count=count), self.assertRaisesRegex(ScenarioError, "bucket"):
                    c08.check_line_count(task, count)

    def test_each_class_refuses_items_that_cannot_keep_the_bucket(self) -> None:
        """A context that offers one item for any count makes every task of two or more lines refuse itself.

        The module refuses before the build's own bucket invariant could, with
        its own message.
        """
        original = TaskContext.choose_items

        def one_item(ctx: TaskContext, candidates: Any, count: int, prices: Any, **options: Any) -> Any:
            return original(ctx, candidates, 1, prices, **options)

        refusals = {
            "C08": r"\(C08-[abc]\): no items of V[0-9]+ make a C08-[abc] invoice of [2-6] lines \(bucket",
            "C10": r"\(C10-[abcd]\): the invoice can bill 1 lines, outside the planned bucket",
            "C11": r"\(C11-[abc]\): the invoice can bill 1 lines, outside the planned bucket",
        }
        for class_id, pattern in refusals.items():
            with (
                self.subTest(class_id=class_id),
                mock.patch.object(TaskContext, "choose_items", one_item),
                self.assertRaisesRegex(GenerationError, pattern),
            ):
                build_world("dev", SEEDS[0], classes=(class_id,))

    def test_c08_draws_items_again_until_they_keep_the_bucket_or_refuses(self) -> None:
        """c08._lines takes a draw of items only inside the planned bucket (D16)."""
        generated = world(SEEDS[0]).generated
        built = next(built for built in generated.tasks if built.task.variant == "C08-a")
        context = TaskContext(generated.world, built.task.case, built.task.task_id)
        day = built.case.scenario.dates.invoice_date
        candidates = context.flat_items(day)
        prices = {item.item_number: context.price_in_force(item, day) for item in candidates}
        draws: list[int] = []

        def counted(sizes: Sequence[int]) -> Callable[..., Any]:
            def choose(candidates: Any, count: int, prices: Any, **options: Any) -> Any:
                size = sizes[min(len(draws), len(sizes) - 1)]
                draws.append(size)
                return list(candidates)[:size]

            return choose

        task = replace(built.task, case=replace(built.task.case, line_count=3, total_range=(100, 10**9)))
        with mock.patch.object(context, "choose_items", counted([1, 4, 2])):
            items = c08._lines(context, task, candidates, prices, 2)
        self.assertEqual((len(items), draws), (2, [1, 4, 2]))
        draws.clear()
        with (
            mock.patch.object(context, "choose_items", counted([1])),
            self.assertRaisesRegex(ScenarioError, "bucket"),
        ):
            c08._lines(context, task, candidates, prices, 2)
        self.assertEqual(len(draws), c08.ITEM_ATTEMPTS)


class QuantityDrawTests(unittest.TestCase):
    """D22 and D23: each class bills SPEC 5.1's line-quantity draw within its class bounds.

    SPEC 5.1 draws each line's quantity log-uniform from 1 to 2,000, subject
    to the class rules; decision D22 conditions that draw on the invoice total
    landing in the case's band, and TaskContext.quantities draws it
    (tests/test_world_quantities.py tests the draw itself). Each invoice's
    quantities are replayed here on a fresh context of the same task, whose
    stream of the same name gives the same draw, with the class bounds:

    - C10: every line from 1 to 2,000, the pack line in packs at the price
      per pack; the pack line's compared order line orders the billed packs
      times the factor (the price per pack over the order's unit price) in
      base units, every other order line the billed quantity, and a pack
      line's order line may order more than 2,000 base units (D23), as some
      do here;
    - C08: the partial line from the variant's fewest billed units (2, or 3
      in C08-b) and every other line from 1, each to 2,000;
    - C11: every line from 1 to 2,000.
    """

    def test_each_invoice_bills_the_shared_draw_within_its_class_bounds(self) -> None:
        replayed: collections.Counter[str] = collections.Counter()
        above = 0
        for seed in (*SEEDS, OTHER_SEED):
            current = world(seed)
            generated = current.generated
            for built in generated.tasks:
                class_id, variant = built.task.class_id, built.task.variant
                if class_id not in UNDER_TEST:
                    continue
                invoice = current.gold(built)["invoice"]
                lines = [line for line in invoice["lines"] if line["kind"] == "goods"]
                prices = [line["unit_price_cents"] for line in lines]
                minimum = None
                if class_id == "C08":
                    [partial] = [line.line_no for line in built.case.evaluation.lines if line.over_receipt]
                    minimum = [FEWEST_BILLED[variant] if line["line_no"] == partial else 1 for line in lines]
                context = TaskContext(generated.world, built.task.case, built.task.task_id)
                with self.subTest(seed=seed, task=built.task.task_id, variant=variant):
                    self.assertEqual(context.quantities(prices, minimum=minimum), [line["quantity"] for line in lines])
                    replayed[class_id] += 1
                    if class_id != "C10":
                        continue
                    order = current.one("erp.purchase_orders", po_number=invoice["po_reference"])
                    for line in lines:
                        po_line = current.order_line(order["po_id"], line["item_number"])
                        factor, rest = divmod(line["unit_price_cents"], po_line["unit_price_cents"])
                        self.assertEqual(rest, 0)
                        self.assertEqual(po_line["quantity"], line["quantity"] * factor)
                        self.assertEqual(factor > 1, line["uom"] != po_line["uom"])
                        above += line["uom"] != po_line["uom"] and po_line["quantity"] > MAX_UNITS
        self.assertEqual(replayed, {class_id: 10 * (len(SEEDS) + 1) for class_id in UNDER_TEST})
        self.assertGreater(above, 0, "no pack line's order line orders more than 2,000 base units (D23)")


def untiered_goods(plan: ContractPlan) -> list[CatalogItem]:
    """The vendor's goods that no tier table of its agreement or of a schedule prices."""
    tables = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    tiered = {item.item_number for table in tables for item in plan.covered_items(table)}
    return [item for item in plan.catalog if item.item_number not in tiered]


class ReachTests(unittest.TestCase):
    def test_an_item_reaches_a_band_alone_when_some_quantity_of_it_totals_inside(self) -> None:
        upper, lower = total_range("above"), total_range("below")
        self.assertEqual((upper, lower), ((1_000_000, 4_000_000), (200_000, 950_000)))
        for price, band, fewest, expected in (
            (500, upper, 3, True),  # 2,000 units of 5.00 USD reach 10,000.00 USD exactly
            (499, upper, 3, False),
            (200_000, upper, 3, True),
            (100, lower, 3, True),  # 2,000 units of 1.00 USD reach 2,000.00 USD exactly
            (200_000, lower, 3, True),  # 3 units of 2,000.00 USD stay below 9,500.00 USD
            (400, (1_000, 1_100), 3, False),  # 3 units exceed the top
            (350, (1_000, 1_100), 3, True),
            (600, (1_000, 1_099), 1, False),  # 1 unit falls short and 2 units exceed the top
            (500, (400, 1_100), 1, True),
            (500, (400, 1_100), 3, False),  # the fewest billed units already exceed the top
        ):
            with self.subTest(price=price, band=band, fewest=fewest):
                self.assertEqual(reaches(price, band, fewest), expected)
                self.assertEqual(c08.reaches_alone(price, band, fewest), expected)


class AnchorTests(unittest.TestCase):
    """c08.anchor_item on a vendor's contract as the contract phase sees it (D29), with prices and holds set by hand.

    The vendor is the first of ANCHOR_SEED with at least 8 goods that no tier
    table prices, in two product groups; each test sets the schedule prices of
    those goods, so that its rule shows whatever the seed drew, and holds goods
    for another owner as an earlier contract phase would.
    """

    world: ClassVar[Any]
    task: ClassVar[PlannedTask]
    original: ClassVar[ContractPlan]

    @classmethod
    def setUpClass(cls) -> None:
        plan = draw_plan("dev", ANCHOR_SEED, needs_of, sequence_needs_of)
        cls.world = build_module._contracts(plan, ANCHOR_SEED)
        task = next(task for task in plan.tasks if task.class_id == "C08")
        for code in sorted(cls.world.profiles):
            goods = untiered_goods(cls.world.plans[code])
            if len(goods) >= 8 and len({item.product_group for item in goods}) == 2:
                cls.task = replace(task, case=replace(task.case, vendor_code=code))
                cls.original = cls.world.plans[code]
                return
        raise AssertionError("no vendor of the seed has 8 untiered goods in two groups")

    def setUp(self) -> None:
        self.world.reservations.clear()
        self.world.plans[self.task.vendor_code] = self.original
        self.draft = ContractDraft(self.world, self.task.vendor_code)
        self.goods = untiered_goods(self.original)
        self.main = [item for item in self.goods if item.product_group == self.draft.profile.groups[0]]
        self.second = [item for item in self.goods if item not in self.main]

    def set_prices(self, prices: dict[CatalogItem, int]) -> None:
        """Give some goods these schedule prices; the others keep theirs."""

        def row(value: Any) -> Any:
            if isinstance(value, PriceRow) and value.item in prices:
                return replace(value, unit_price_cents=prices[value.item])
            return value

        plan = self.draft.plan
        schedules = tuple(replace(schedule, rows=tuple(map(row, schedule.rows))) for schedule in plan.schedules)
        self.draft.update(replace(plan, schedules=schedules))

    def priced(self, cheap: int, count: int, dear: int = 5_000) -> list[CatalogItem]:
        """Price the first count goods (main group first) at cheap and every other good at dear; the cheap goods."""
        ordered = [*self.main, *self.second]
        self.set_prices({item: cheap if index < count else dear for index, item in enumerate(ordered)})
        return ordered[:count]

    def planned(self, lines: int, band: str, number: int = 0, variant: str = "C08-b") -> PlannedTask:
        case = replace(
            self.task.case, line_count=lines, band=band, total_range=total_range(band), task_id=f"dev-t{number}"
        )
        return replace(self.task, variant=variant, case=case)

    def hold(self, items: Sequence[CatalogItem], owner: str = "dev-other") -> None:
        """Reserve items for another owner, as an earlier contract phase would."""
        self.world.reservations[self.task.vendor_code] = {item.item_number: owner for item in items}

    def anchors(self, lines: int, band: str, draws: int = 120) -> collections.Counter[str | None]:
        """The anchors of draws tasks that differ only in their task id (their streams), by item number."""
        found: collections.Counter[str | None] = collections.Counter()
        for number in range(draws):
            anchor = c08.anchor_item(self.planned(lines, band, number), self.draft)
            found[None if anchor is None else anchor.item_number] += 1
        return found

    def test_a_one_line_task_draws_uniformly_among_main_group_goods_that_reach_its_band_alone(self) -> None:
        drawn_prices = (150, 499, 500, 2_400, 98_000, 230, 160, 300)
        prices = {item: drawn_prices[index % len(drawn_prices)] for index, item in enumerate(self.main)}
        self.set_prices({**prices, **dict.fromkeys(self.second, 800)})
        expected = {item.item_number for item, price in prices.items() if reaches(price, total_range("above"), 3)}
        self.assertTrue(2 <= len(expected) < len(self.main))
        drawn = self.anchors(1, "above", 400)
        self.assertEqual(set(drawn), expected)
        self.assertLessEqual(max(drawn.values()), 2 * min(drawn.values()), drawn)

    def test_the_second_group_serves_a_one_line_task_only_when_no_main_good_reaches(self) -> None:
        self.set_prices(dict.fromkeys(self.main, 499))
        self.set_prices({item: 300 if index % 2 else 7_000 for index, item in enumerate(self.second)})
        expected = {item.item_number for index, item in enumerate(self.second) if not index % 2}
        self.assertEqual(set(self.anchors(1, "above")), expected)
        self.assertEqual(set(self.anchors(1, "below", 300)), {item.item_number for item in self.main})

    def test_a_one_line_task_is_refused_when_no_free_good_reaches_its_band(self) -> None:
        self.priced(499, len(self.goods))
        with self.assertRaisesRegex(ScenarioError, r"no free goods item of V[0-9]+ totals inside .*D29"):
            c08.anchor_item(self.planned(1, "above"), self.draft)
        cheap = self.priced(450, 3)
        self.hold([item for item in self.goods if item not in cheap])
        with self.assertRaisesRegex(ScenarioError, r"as the one-line task dev-t0 needs"):
            c08.anchor_item(self.planned(1, "above"), self.draft)

    def test_every_free_good_reaches_the_lower_band_alone(self) -> None:
        self.priced(100, len(self.goods) - 1, dear=200_000)
        self.assertEqual(set(self.anchors(1, "below", 300)), {item.item_number for item in self.main})
        self.hold(self.main)
        self.assertEqual(set(self.anchors(1, "below", 300)), {item.item_number for item in self.second})

    def test_goods_that_a_tier_table_or_an_amendment_names_are_no_anchor(self) -> None:
        self.priced(450, 0)  # every good at 50.00 USD
        first, second, third, *rest = self.main
        plan = self.draft.plan
        letter = plan.schedule_of_item(first).letter
        effective = plan.agreement.effective_from + timedelta(days=30)
        self.draft.add_amendment(effective, True, [ItemPriceChange(letter, (PriceRow(first, 4_900),))])
        table = TierTable(
            "item",
            second.item_number,
            second.base_uom,
            (Tier(1, 5_000), Tier(100, 4_500)),
            "calendar_year",
            "all_units",
            "received",
        )
        self.draft.set_agreement(replace(self.draft.plan.agreement, tier_tables=(*plan.agreement.tier_tables, table)))
        self.hold([third], owner="dev-020")
        self.assertEqual(set(self.anchors(1, "above", 300)), {item.item_number for item in rest})
        # A restated schedule names every item it prices: with the main group cheap, the second group's
        # restated schedule leaves no anchor.
        self.world.reservations.clear()
        self.priced(450, len(self.main))
        restated = self.draft.plan.schedule_of_item(self.second[0])
        self.draft.add_amendment(effective, True, [ScheduleReplacement(restated.letter, restated.rows, False)])
        with self.assertRaisesRegex(ScenarioError, "D29"):
            c08.anchor_item(self.planned(1, "above"), self.draft)

    def test_a_task_of_several_upper_band_lines_reserves_only_when_its_band_rests_on_goods_that_reach_it(self) -> None:
        # Bucket 2-3: three cheap goods carry 10,000.00 USD together at 2,000 units each when they sum to 5.00 USD.
        self.priced(200, 3)
        self.assertEqual(set(self.anchors(2, "above", 20)), {None})
        cheap = self.priced(166, 3)
        drawn = self.anchors(2, "above", 60)
        self.assertNotIn(None, drawn)
        self.assertTrue(set(drawn) <= {item.item_number for item in self.main if item not in cheap})
        self.priced(499, 1)
        self.assertNotIn(None, self.anchors(3, "above", 20))
        # Bucket 4-6: up to six cheap goods count; five at 1.00 USD reach the bottom exactly, and fewer than four
        # cannot fill the bucket whatever they sum to.
        self.priced(100, 5)
        self.assertEqual(set(self.anchors(5, "above", 20)), {None})
        self.priced(130, 3)
        self.assertNotIn(None, self.anchors(5, "above", 20))
        self.priced(400, 3)
        self.assertNotIn(None, self.anchors(5, "above", 20))
        # Every good reaches the band alone (50.00 USD): the band rests on them alone.
        self.priced(450, 0)
        self.assertNotIn(None, self.anchors(2, "above", 20))
        # A band that needs an anchor where none is free leaves the task to its records phase.
        cheap = self.priced(166, 3)
        self.hold([item for item in self.goods if item not in cheap])
        self.assertEqual(set(self.anchors(2, "above", 20)), {None})

    def test_a_task_of_several_lower_band_lines_never_reserves(self) -> None:
        for cheap, count in ((100, len(self.goods)), (100, 0), (100, 1)):
            self.world.reservations.clear()
            self.priced(cheap, count, dear=190_000)
            for lines in (2, 3, 5, 6):
                with self.subTest(cheap=cheap, count=count, lines=lines):
                    self.assertEqual(set(self.anchors(lines, "below", 10)), {None})

    def test_the_anchor_is_held_against_every_later_contract_phase(self) -> None:
        """Seed 500507 in miniature: an earlier task holds one dear good, the C08 task reserves the other first."""
        cheap = self.priced(450, len(self.goods) - 2)
        earlier, last = [item for item in self.goods if item not in cheap]
        self.hold([earlier], owner="dev-020")
        task = self.planned(1, "above", 117)
        c08.CLASS.contract(task, self.draft)
        self.assertEqual(
            self.world.reservations[self.task.vendor_code],
            {earlier.item_number: "dev-020", last.item_number: task.task_id},
        )
        with self.assertRaisesRegex(ScenarioError, rf"item {last.item_number} is already reserved for dev-t117"):
            self.draft.reserve("dev-s05", [last])
        for lines, band in ((2, "below"), (3, "above")):
            before = dict(self.world.reservations[self.task.vendor_code])
            self.priced(200, 3)
            c08.CLASS.contract(self.planned(lines, band, 40), self.draft)
            self.assertEqual(self.world.reservations[self.task.vendor_code], before, (lines, band))


class AnchorRecordsTests(unittest.TestCase):
    """The records phase bills the anchor its contract phase reserved and refuses without it; a world shows why.

    The world is a complete one in which a later contract phase would take a
    one-line task's anchor, had the task not reserved it first (D29).
    """

    def one_line_task(self, band: str) -> tuple[GeneratedWorld, BuiltTask]:
        """A fresh world of C08 alone (its reservations may change here) and a one-line task of the band in it."""
        for seed in ANCHOR_SEEDS:
            generated = build_world("dev", seed, classes=("C08",))
            for built in generated.tasks:
                if built.task.case.line_count == 1 and built.task.case.band == band:
                    return generated, built
        raise AssertionError(f"no one-line C08 task of the {band} band in the anchor seeds")

    def rebuild(self, generated: GeneratedWorld, built: BuiltTask) -> TaskScenario:
        return c08.CLASS.build(built.task, TaskContext(generated.world, built.task.case, built.task.task_id))

    def test_a_one_line_task_without_its_anchor_is_refused(self) -> None:
        generated, built = self.one_line_task("below")
        held = generated.world.reservations[built.task.vendor_code]
        [anchor] = [item for item, owner in held.items() if owner == built.task.task_id]
        del held[anchor]
        with self.assertRaisesRegex(ScenarioError, rf"the one-line task {built.task.task_id} reserved no item"):
            self.rebuild(generated, built)
        catalog = generated.world.profiles[built.task.vendor_code].catalog
        other = next(item for item in catalog if item.item_number not in held and item.item_number != anchor)
        held[anchor] = held[other.item_number] = built.task.task_id
        with self.assertRaisesRegex(ScenarioError, "holds 2 reserved items"):
            self.rebuild(generated, built)

    def test_an_anchor_without_a_flat_price_or_out_of_the_band_is_refused(self) -> None:
        generated, built = self.one_line_task("above")
        anchor = built.case.scenario.parameters["reserved_item"]
        original_items, original_price = TaskContext.flat_items, TaskContext.price_in_force

        def without(ctx: TaskContext, day: date) -> tuple[CatalogItem, ...]:
            return tuple(item for item in original_items(ctx, day) if item.item_number != anchor)

        def cheaper(ctx: TaskContext, item: CatalogItem, day: date) -> int:
            return 499 if item.item_number == anchor else original_price(ctx, item, day)

        with (
            mock.patch.object(TaskContext, "flat_items", without),
            self.assertRaisesRegex(
                ScenarioError, rf"item {anchor}, which {built.task.task_id} reserved, has no flat price"
            ),
        ):
            self.rebuild(generated, built)
        with (
            mock.patch.object(TaskContext, "price_in_force", cheaper),
            self.assertRaisesRegex(
                ScenarioError, rf"item {anchor}, which {built.task.task_id} reserved, cannot total inside"
            ),
        ):
            self.rebuild(generated, built)

    def reserved_first(self, generated: GeneratedWorld) -> list[tuple[str, str]]:
        """The one-line C08 tasks of a complete world whose anchor a later contract phase would take, with that owner.

        Every one-line task holds one item and bills it on its line. The
        attempt's contract phases (tasks in plan order, then sequences, as the
        build runs them) are replayed with one such task's phase skipped; when
        a later owner, a sequence or a task after it, then holds the item the
        task reserved, that owner holds another item of the vendor in the
        built world.
        """
        current = World(generated)
        plan = draw_plan("dev", generated.attempt_seed, needs_of, sequence_needs_of)
        order = [task.task_id for task in plan.tasks]
        taken = []
        for built in current.tasks("C08"):
            if built.task.case.line_count != 1:
                continue
            code, label = built.task.vendor_code, built.task.task_id
            held = generated.world.reservations[code]
            [anchor] = [item for item, owner in held.items() if owner == label]
            [line] = current.gold(built)["invoice"]["lines"]
            self.assertEqual(line["item_number"], anchor)
            replay = build_module._contracts(plan, generated.attempt_seed)
            for task in plan.tasks:
                if task.task_id != label:
                    build_module._contract_phase(replay, task)
            for sequence in plan.sequences:
                build_module._sequence_contract_phase(replay, sequence)
            owner = replay.reservations.get(code, {}).get(anchor)
            if owner is None:
                continue
            with self.subTest(seed=generated.master_seed, task=label, anchor=anchor, later_owner=owner):
                self.assertTrue(owner.startswith("dev-s") or order.index(owner) > order.index(label), owner)
                self.assertIn(owner, held.values(), "the later owner holds another item of the vendor")
            taken.append((label, owner))
        return taken

    def test_a_later_contract_phase_that_wants_the_anchor_takes_another_item(self) -> None:
        """D29 in a complete world: the anchor is reserved before every later contract phase that would take it.

        The first of RESERVED_FIRST_SEEDS (all from the phase-2 owner's range)
        that holds such a task is used, and one must: no attempt of it is
        refused for a C08 task, and reserved_first finds the task and checks
        it. Today the first seed, 462502, holds dev-036 (C08-b), whose item a
        sequence (S-POS dev-s27 on V040) would take. Wave B's refusal (seed
        500507, attempt 0) was this case with no other item left that reaches
        the band; after the phase-1 plan changes no seed of 462000 to 462999
        leaves none (the fewest left is 2), so AnchorTests shows the refusal on
        prices and holds set by hand.
        """
        for seed in RESERVED_FIRST_SEEDS:
            generated = build_world("dev", seed)
            self.assertEqual([message for message in generated.rejected if "(C08-" in message], [], seed)
            if self.reserved_first(generated):
                return
        self.fail(f"no seed of {RESERVED_FIRST_SEEDS} holds a one-line task whose anchor a later phase would take")


class PackOptionTests(unittest.TestCase):
    def test_an_item_whose_description_reads_as_a_pack_factor_is_no_c10_option(self) -> None:
        generated = world(SEEDS[0]).generated
        built = next(built for built in generated.tasks if built.task.variant == "C10-a")
        plan = generated.world.plans[built.task.vendor_code]
        options = c10._options(plan, {}, built.task)
        self.assertTrue(options)
        item = options[0].item
        doctored = replace(item, description=f"{item.description} 100 count")
        changed = renamed(plan, item, doctored)
        self.assertNotIn(doctored, {option.item for option in c10._options(changed, {}, built.task)})
        self.assertIn(item, {option.item for option in options})


class SiblingTests(unittest.TestCase):
    def test_c10_b_siblings_take_rows_with_a_pack_first_then_rows_of_the_items_own_schedule(self) -> None:
        """The siblings leave the plain rows a sequence bills in a pack unit to the sequences where they can."""
        generated = world(SEEDS[0]).generated
        checked = 0
        for built in generated.tasks:
            if built.task.variant not in ("C10-a", "C10-c"):
                continue
            plan = generated.world.plans[built.task.vendor_code]
            if any(len(schedule.rows) < 5 for schedule in plan.price_schedules):
                continue
            item = next(option.item for option in c10._options(plan, {}, built.task))
            home = plan.schedule_of_item(item).letter
            rows = [
                (schedule.letter, row)
                for schedule in plan.price_schedules
                for row in schedule.rows
                if isinstance(row, PriceRow) and row.item != item and not row.item.is_service
            ]

            def rank(letter: str, row: PriceRow, home: str = home) -> tuple[bool, bool]:
                return (row.pack is None, letter != home)

            for index in range(12):
                with mock.patch.object(c10, "SIBLING_ROWS", (3, 3)):
                    chosen = c10._siblings(
                        plan, item, {}, built.task.task_id, Stream(SEEDS[0], f"probe/sibling/{index}")
                    )
                taken = {row.item for row in chosen}
                left = [rank(letter, row) for letter, row in rows if row.item not in taken]
                with self.subTest(task=built.task.task_id, draw=index):
                    self.assertEqual(len(chosen), 3)
                    self.assertLessEqual(max(rank(letter, row) for letter, row in rows if row.item in taken), min(left))
            checked += 1
        self.assertGreater(checked, 0)


class DraftStub:
    """A stand-in for ContractDraft with only what c10._vendor_packs reads and writes: plan, reservations, update."""

    def __init__(self, plan: ContractPlan, held: dict[str, str]) -> None:
        self.current = plan
        self.vendor_code = plan.party.vendor_code
        self.world = WorldBuildStub({self.vendor_code: held})

    @property
    def plan(self) -> ContractPlan:
        return self.current

    def update(self, plan: ContractPlan) -> None:
        self.current = plan


class WorldBuildStub:
    def __init__(self, reservations: dict[str, dict[str, str]]) -> None:
        self.reservations = reservations


class TaskStub:
    """A stand-in for PlannedTask with only the task id, which the C10 contract-phase helpers read."""

    def __init__(self, task_id: str) -> None:
        self.task_id = task_id


def bare_plan() -> ContractPlan:
    """A built world's contract with two price schedules of three or more goods rows each, every pack taken off."""
    for plan in world(SEEDS[0]).generated.world.plans.values():
        schedules = plan.price_schedules
        goods = [
            [row for row in schedule.rows if isinstance(row, PriceRow) and not row.item.is_service]
            for schedule in schedules
        ]
        if plan.amendments or len(schedules) != 2 or min(len(rows) for rows in goods) < 3:
            continue
        if {row.item.base_uom for rows in goods for row in rows} != {"EA"}:
            continue
        bare = tuple(
            replace(
                schedule,
                rows=tuple(replace(row, pack=None) if isinstance(row, PriceRow) else row for row in schedule.rows),
            )
            for schedule in plan.schedules
        )
        return replace(plan, schedules=bare)
    raise AssertionError("no contract of the world has two price schedules of three goods rows in EA and no amendment")


def goods_rows(plan: ContractPlan, letter: str) -> list[PriceRow]:
    return [row for row in plan.schedule(letter).rows if isinstance(row, PriceRow) and not row.item.is_service]


class OtherFactorTests(C10Derivation):
    """D42 and D57 (SPEC 6.10 Hard): two other items of every C10 task's vendor state another factor that day."""

    def rows(self) -> tuple[PriceRow, PriceRow, PriceRow]:
        """Three goods rows of one schedule of a built world whose items count in EA, their packs taken off."""
        for plan in world(SEEDS[0]).generated.world.plans.values():
            for schedule in plan.price_schedules:
                rows = [
                    replace(row, pack=None)
                    for row in schedule.rows
                    if isinstance(row, PriceRow) and not row.item.is_service and row.item.base_uom == "EA"
                ]
                if len(rows) >= 3:
                    return rows[0], rows[1], rows[2]
        raise AssertionError("no schedule of the world prices three goods items in EA")

    def stream(self, name: str, index: int) -> Stream:
        return Stream(SEEDS[0], f"probe/other-factor/{name}/{index}")

    def test_a_row_at_the_tasks_factor_takes_another_factor_in_its_own_pack_unit(self) -> None:
        """When every other row states the task's factor, rows the task may change take another factor.

        One row with one wanted (D42's draw: either row may be drawn), both
        with two wanted (D57); a row keeps its pack unit, and only its pack
        changes; no new factor is the task's.
        """
        item, first, second = self.rows()
        pack = PackSize("BX", 12)
        rows = (item, replace(first, pack=PackSize("CS", 12)), replace(second, pack=PackSize("PK", 12)))
        taken = set()
        for index in range(24):
            for wanted in (1, 2):
                changed, numbers = c10._sibling_pack(
                    rows, item.item, pack, lambda other: True, self.stream("both", index), wanted
                )
                moved = [(old, new) for old, new in zip(rows, changed, strict=True) if old != new]
                with self.subTest(draw=index, wanted=wanted):
                    self.assertEqual(len(moved), wanted)
                    self.assertEqual(
                        set(numbers), {new.item.item_number for _, new in moved if isinstance(new, PriceRow)}
                    )
                    for old, new in moved:
                        assert isinstance(old, PriceRow) and isinstance(new, PriceRow)
                        assert old.pack is not None and new.pack is not None
                        self.assertEqual(replace(new, pack=old.pack), old, "only the pack changes")
                        self.assertEqual(new.pack.pack_uom, old.pack.pack_uom)
                        self.assertNotEqual(new.pack.units, pack.units)
                        self.assertIn(new.pack.units, c10.PACK_FACTORS[new.pack.pack_uom])
                if wanted == 1:
                    taken.add(numbers[0])
        self.assertEqual(taken, {first.item.item_number, second.item.item_number}, "either row may be drawn")
        for index in range(6):
            changed, numbers = c10._sibling_pack(
                rows, item.item, pack, lambda other: other == second.item, self.stream("second", index)
            )
            with self.subTest(draw=index):
                self.assertEqual((numbers, changed[:2]), ((second.item.item_number,), rows[:2]))
        self.assertEqual(
            c10._sibling_pack(rows, item.item, pack, lambda other: False, self.stream("none", 0)), (rows, ())
        )

    def test_a_row_without_a_pack_takes_one_before_a_stated_pack_is_drawn_again(self) -> None:
        item, first, second = self.rows()
        pack = PackSize("BX", 12)
        rows = (item, replace(first, pack=PackSize("CS", 12)), second)
        for index in range(6):
            changed, numbers = c10._sibling_pack(
                rows, item.item, pack, lambda other: True, self.stream("free", index), 1
            )
            new = changed[2]
            assert isinstance(new, PriceRow) and new.pack is not None
            with self.subTest(draw=index):
                self.assertEqual((numbers, changed[:2]), ((second.item.item_number,), rows[:2]))
                self.assertEqual(new.pack.pack_uom, pack.pack_uom, "the task's pack unit, which EA allows")
                self.assertNotEqual(new.pack.units, pack.units)
            changed, numbers = c10._sibling_pack(rows, item.item, pack, lambda other: True, self.stream("free", index))
            with self.subTest(draw=index, wanted=2):
                self.assertEqual(numbers, (second.item.item_number, first.item.item_number), "the free row first")
                self.assertEqual(changed[2], new, "the first new pack is D42's")
                again = changed[1]
                assert isinstance(again, PriceRow) and again.pack is not None
                self.assertEqual(again.pack.pack_uom, "CS")
                self.assertNotIn(again.pack.units, {pack.units, new.pack.units})
        rows = (item, replace(first, pack=PackSize("CS", 24)), second)
        found = c10._sibling_pack(rows, item.item, pack, lambda other: True, self.stream("stated", 0), 1)
        self.assertEqual(found, (rows, (first.item.item_number,)), "another factor already stated changes nothing")
        both = (item, replace(first, pack=PackSize("CS", 24)), replace(second, pack=PackSize("PK", 3)))
        found = c10._sibling_pack(both, item.item, pack, lambda other: True, self.stream("stated", 1))
        self.assertEqual(found, (both, (first.item.item_number, second.item.item_number)))

    def test_a_second_new_pack_draws_from_its_own_stream_and_avoids_the_factors_already_counted(self) -> None:
        """D57's second pack leaves the stream's later draws as D42 left them; its factor is a third one."""
        item, first, second = self.rows()
        pack = PackSize("BX", 12)
        rows = (item, first, second)
        factors = set()
        for index in range(40):
            one, after_one = self.stream("streams", index), self.stream("streams", index)
            changed_one, numbers_one = c10._sibling_pack(rows, item.item, pack, lambda other: True, one, 1)
            changed_two, numbers_two = c10._sibling_pack(rows, item.item, pack, lambda other: True, after_one)
            with self.subTest(draw=index):
                self.assertEqual(numbers_two[:1], numbers_one)
                self.assertEqual(len(numbers_two), 2)
                self.assertEqual(one.randbelow(10**9), after_one.randbelow(10**9), "the stream's next draw is kept")
                packs = [row.pack for row in changed_two[1:] if isinstance(row, PriceRow)]
                assert all(each is not None for each in packs)
                units = [each.units for each in packs if each is not None]
                self.assertNotIn(pack.units, units)
                self.assertEqual(len(set(units)), 2, "BX allows a factor other than the task's and the first's")
                factors.update(units)
                self.assertEqual(
                    [row for row in changed_two if row in changed_one or row not in rows], list(changed_two)
                )
        self.assertGreater(len(factors), 3, "the factors are drawn")

    def test_the_vendors_other_schedules_serve_when_the_items_own_has_too_few_rows(self) -> None:
        """_vendor_packs: new packs on rows of another schedule, of items no task holds and nothing names (D57)."""
        plan = bare_plan()
        letters = [schedule.letter for schedule in plan.price_schedules]
        home, other = goods_rows(plan, letters[0]), goods_rows(plan, letters[1])
        item, pack = home[0].item, PackSize("CS", 12)
        for index in range(12):
            draft = DraftStub(plan, {item.item_number: "probe"})
            found = c10._vendor_packs(
                cast(ContractDraft, draft), "probe", item, pack, (), letters[0], set(), self.stream("vendor", index)
            )
            given = {
                row.item.item_number: row.pack for row in goods_rows(draft.plan, letters[1]) if row.pack is not None
            }
            with self.subTest(draw=index):
                self.assertEqual(len(found), 2)
                self.assertEqual(set(found), set(given))
                self.assertEqual(goods_rows(draft.plan, letters[0]), home, "the item's own schedule is not touched")
                for each in given.values():
                    assert each is not None
                    self.assertEqual(each.pack_uom, "CS")
                    self.assertNotEqual(each.units, pack.units)
                self.assertEqual(len({each.units for each in given.values() if each is not None}), 2)
        draft = DraftStub(plan, {item.item_number: "probe"})
        one = c10._vendor_packs(
            cast(ContractDraft, draft), "probe", item, pack, ("9999999",), letters[0], set(), self.stream("one", 0)
        )
        self.assertEqual((one[0], len(one)), ("9999999", 2))
        self.assertEqual(len([row for row in goods_rows(draft.plan, letters[1]) if row.pack is not None]), 1)
        draft = DraftStub(plan, {item.item_number: "probe"})
        kept = c10._vendor_packs(
            cast(ContractDraft, draft), "probe", item, pack, ("1", "2"), letters[0], set(), self.stream("two", 0)
        )
        self.assertEqual((kept, draft.plan), (("1", "2"), plan))
        held = {item.item_number: "probe", **{row.item.item_number: "other-task" for row in other}}
        draft = DraftStub(plan, held)
        none = c10._vendor_packs(
            cast(ContractDraft, draft), "probe", item, pack, (), letters[0], set(), self.stream("held", 0)
        )
        self.assertEqual((none, draft.plan), ((), plan), "an item another task holds takes no pack")
        draft = DraftStub(plan, {item.item_number: "probe"})
        named = {row.item.item_number for row in other}
        none = c10._vendor_packs(
            cast(ContractDraft, draft), "probe", item, pack, (), letters[0], named, self.stream("named", 0)
        )
        self.assertEqual((none, draft.plan), ((), plan), "an item a tier table or amendment names takes no pack")

    def test_rows_of_a_group_the_task_holds_an_item_of_come_first(self) -> None:
        """Rows in a product group where the task holds an item, whose packs no sequence removes, come first.

        Within each kind, a row that states another factor counts before a new
        pack is given; a row that states the task's factor neither counts nor
        changes.
        """
        plan = bare_plan()
        letters = [schedule.letter for schedule in plan.price_schedules]
        home, other = goods_rows(plan, letters[0]), goods_rows(plan, letters[1])
        item, pack = home[0].item, PackSize("CS", 12)
        stated = replace(other[0], pack=PackSize("CS", 24))
        same = replace(other[1], pack=PackSize("CS", 12))
        swaps: dict[ScheduleRow, ScheduleRow] = {other[0]: stated, other[1]: same}
        changed = tuple(
            replace(schedule, rows=tuple(swaps.get(row, row) for row in schedule.rows))
            if schedule.letter == letters[1]
            else schedule
            for schedule in plan.schedules
        )
        plan = replace(plan, schedules=changed)
        homes = {row.item.item_number for row in home[1:]}
        for index in range(8):
            draft = DraftStub(plan, {item.item_number: "probe"})
            found = c10._vendor_packs(
                cast(ContractDraft, draft), "probe", item, pack, (), "none", set(), self.stream("first", index)
            )
            with self.subTest(draw=index, case="the item's group first"):
                self.assertEqual(len(found), 2)
                self.assertLessEqual(set(found), homes)
                self.assertEqual(goods_rows(draft.plan, letters[1]), goods_rows(plan, letters[1]))
            held = {item.item_number: "probe", **dict.fromkeys(sorted(homes)[1:], "other-task")}
            draft = DraftStub(plan, held)
            found = c10._vendor_packs(
                cast(ContractDraft, draft), "probe", item, pack, (), "none", set(), self.stream("then", index)
            )
            with self.subTest(draw=index, case="then the stated row of another group"):
                self.assertEqual(found, (sorted(homes)[0], stated.item.item_number))
                self.assertIn(same, goods_rows(draft.plan, letters[1]), "a row at the task's factor is left alone")
            held = {item.item_number: "probe", **dict.fromkeys(homes, "other-task")}
            draft = DraftStub(plan, held)
            found = c10._vendor_packs(
                cast(ContractDraft, draft), "probe", item, pack, (), "none", set(), self.stream("last", index)
            )
            given = [row for row in goods_rows(draft.plan, letters[1]) if row not in goods_rows(plan, letters[1])]
            with self.subTest(draw=index, case="the stated row, then a new pack in another group"):
                self.assertEqual(found[0], stated.item.item_number)
                self.assertEqual(len(given), 1)
                self.assertEqual(found[1], given[0].item.item_number)
                assert given[0].pack is not None
                self.assertNotIn(given[0].pack.units, {12, 24})
                self.assertNotEqual(given[0].item, same.item)

    def test_rows_that_an_amendment_names_take_no_pack_and_the_other_schedule_serves(self) -> None:
        """C10-a's contract phase: a row an amendment names takes no pack, so every pack it adds governs (D57).

        Every other goods row of the item's schedule but one is named by an
        amendment that replaces its line; that one row and a row of the
        vendor's other schedule take the two packs.
        """
        plan = bare_plan()
        letters = [schedule.letter for schedule in plan.price_schedules]
        home, other = goods_rows(plan, letters[0]), goods_rows(plan, letters[1])
        item, last = home[0].item, home[-1].item
        amendment = AmendmentPlan(1, date(2026, 6, 1), True, (ItemPriceChange(letters[0], tuple(home[1:-1])),))
        plan = replace(plan, amendments=(amendment,), decoys=())
        task = cast(PlannedTask, TaskStub("probe"))
        for index in range(8):
            held = {item.item_number: "probe"}
            draft = DraftStub(plan, held)
            pack = PackSize("CS", 12)
            choice = c10._state_on_row(
                cast(ContractDraft, draft), task, item, pack, held, self.stream("named-rows", index), True
            )
            packed = {row.item.item_number for row in goods_rows(draft.plan, letters[0]) if row.pack is not None}
            given = {row.item.item_number for row in goods_rows(draft.plan, letters[1]) if row.pack is not None}
            with self.subTest(draw=index):
                self.assertEqual(packed, {item.item_number, last.item_number})
                self.assertEqual(len(given), 1)
                self.assertEqual(choice.carriers, (last.item_number, *given))
                self.assertLessEqual(given, {row.item.item_number for row in other})

    def test_every_c10_task_of_complete_worlds_finds_two_other_factors_also_where_siblings_shared_its_factor(
        self,
    ) -> None:
        """Complete worlds in which every sibling a C10-b task drew states its factor (the case of D42's finding).

        Every C10 task of each world finds two other items' other factors in
        the vendor's governing text on its invoice date, read from the text
        (D57); a C10-b task whose siblings all came with the task's factor
        finds one on a sibling's line of its restated schedule. The case
        counts only when the world that was built holds the task (a refused
        attempt does not).
        """
        original = c10._sibling_pack
        shared: set[str] = set()

        def spy(
            rows: tuple[ScheduleRow, ...],
            item: CatalogItem,
            pack: PackSize,
            eligible: Callable[[CatalogItem], bool],
            stream: Stream,
            wanted: int = c10.OTHER_FACTOR_ITEMS,
        ) -> tuple[tuple[ScheduleRow, ...], tuple[str, ...]]:
            """The real function; notes the item of each call whose other goods rows all state the task's factor."""
            others = [row for row in rows if isinstance(row, PriceRow) and row.item != item and not row.item.is_service]
            if others and all(row.pack is not None and row.pack.units == pack.units for row in others):
                shared.add(item.item_number)
            return original(rows, item, pack, eligible, stream, wanted)

        cases, built_worlds = 0, 0
        for seed in SHARED_FACTOR_SEEDS:
            shared.clear()
            with mock.patch.object(c10, "_sibling_pack", new=spy):
                current = World(build_world("dev", seed))
            built_worlds += 1
            for built in current.tasks("C10"):
                parameters = built.case.scenario.parameters
                factor, item_number, siblings = (
                    parameters["factor"],
                    parameters["item_number"],
                    parameters["restated_with"],
                )
                assert isinstance(item_number, str) and isinstance(siblings, list)
                vendor_id = current.vendor_id(built.task.vendor_code)
                stated = self.other_packs(current, vendor_id, item_number, built.case.scenario.dates)
                carriers = {number for number, units, _ in stated if units != factor}
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.assertGreaterEqual(len(carriers), 2, (factor, stated))
                if built.task.variant != "C10-b" or item_number not in shared:
                    continue
                cases += 1
                with self.subTest(seed=seed, task=built.task.task_id, case="siblings at the task's factor"):
                    self.assertTrue(carriers & set(siblings), (siblings, stated))
            if cases >= 2:
                break
        self.assertTrue(
            cases, f"none of {built_worlds} candidate worlds holds a C10-b task whose siblings share its factor"
        )

    def test_a_c10_b_schedule_of_one_sibling_finds_its_second_other_factor_in_another_schedule(self) -> None:
        """D57 where the line-referenced schedule holds the item and one sibling: the other factor outside it.

        Read from the text: one carrier is outside the lines that Section 4.2
        defines for the restated schedule, and every carrier states its pack
        in governing text on the invoice date.
        """
        cases = 0
        for seed in (*SEEDS, OTHER_SEED):
            current = world(seed)
            for built in current.tasks("C10"):
                parameters = built.case.scenario.parameters
                siblings = parameters["restated_with"]
                if built.task.variant != "C10-b" or not isinstance(siblings, list) or len(siblings) != 1:
                    continue
                cases += 1
                item_number, factor = parameters["item_number"], parameters["factor"]
                assert isinstance(item_number, str)
                vendor_id = current.vendor_id(built.task.vendor_code)
                agreement = current.one("kb.documents", vendor_id=vendor_id, label="Master Agreement")
                basis = current.one("kb.sections", document_id=agreement["document_id"], section_number="4.2")
                letter = parameters["schedule_letter"]
                lined = {
                    match["item"] for match in LINE_DEFINITION.finditer(basis["body"]) if match["letter"] == letter
                }
                stated = self.other_packs(current, vendor_id, item_number, built.case.scenario.dates)
                carriers = {number for number, units, _ in stated if units != factor}
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertEqual(lined, {item_number, *siblings})
                    self.assertGreaterEqual(len(carriers), 2, stated)
                    self.assertTrue(carriers - lined, (carriers, lined))
        self.assertGreater(cases, 0, "the module's worlds hold a C10-b task with one sibling")


def renamed(plan: ContractPlan, old: CatalogItem, new: CatalogItem) -> ContractPlan:
    """The plan with one catalog item replaced everywhere it names it (catalog, schedule rows and decoys)."""

    def row(value: Any) -> Any:
        return replace(value, item=new) if isinstance(value, PriceRow) and value.item == old else value

    schedules = tuple(
        replace(schedule, rows=tuple(row(value) for value in schedule.rows)) for schedule in plan.schedules
    )
    decoys = tuple(replace(decoy, rows=tuple(row(value) for value in decoy.rows)) for decoy in plan.decoys)
    catalog = tuple(new if item == old else item for item in plan.catalog)
    return replace(plan, catalog=catalog, schedules=schedules, decoys=decoys)


class ModuleStateTests(unittest.TestCase):
    """The choices C10 keeps between its contract and records phases belong to one world build only."""

    def test_a_world_built_again_after_another_has_the_same_gold(self) -> None:
        first = build_world("dev", SEEDS[1], classes=UNDER_TEST)
        build_world("dev", SEEDS[0], classes=UNDER_TEST)
        again = build_world("dev", SEEDS[1], classes=UNDER_TEST)
        self.assertEqual(len(first.tasks), len(again.tasks))
        for one, other in zip(first.tasks, again.tasks, strict=True):
            with self.subTest(task=one.task.task_id):
                self.assertEqual(one.case.invoice, other.case.invoice)
                self.assertEqual(one.case.scenario.parameters, other.case.scenario.parameters)
                self.assertEqual(one.case.evaluation.ledger_rows, other.case.evaluation.ledger_rows)
        self.assertEqual([row.to_row() for row in first.rows], [row.to_row() for row in again.rows])

    def test_a_records_phase_without_its_contract_phase_is_refused(self) -> None:
        generated = build_world("dev", SEEDS[2], classes=("C10",))
        built = generated.tasks[0]
        context = TaskContext(generated.world, built.task.case, built.task.task_id)
        with self.assertRaisesRegex(ScenarioError, "contract phase .* did not run"):
            c10.UnitOfMeasure().build(built.task, context)


class PackedDeliveryTests(unittest.TestCase):
    def test_a_packed_shipment_line_holds_whole_packs_and_a_refused_one_plants_nothing(self) -> None:
        generated = build_world("dev", SEEDS[2], classes=("C10",))
        built = generated.tasks[0]
        context = TaskContext(generated.world, built.task.case, built.task.task_id)
        day = built.case.scenario.dates.invoice_date
        item = context.flat_items(day)[0]
        pack_uom = next(pack for base, pack in sorted(UNIT_PAIRS) if base == item.base_uom)
        pack = PackSize(pack_uom, 12)
        order = context.add_order([(item, 37, context.price_in_force(item, day), False)], day - timedelta(days=30))
        line_id = order.lines[0].po_line_id
        before = {table: len(rows) for table, rows in tables(generated).items()}
        with self.assertRaisesRegex(ScenarioError, "no whole number"):
            c10.deliver_in_packs(context, order, day - timedelta(days=5), {line_id: 37}, {line_id: pack})
        self.assertEqual({table: len(rows) for table, rows in tables(generated).items()}, before)
        receipt = c10.deliver_in_packs(context, order, day - timedelta(days=5), {line_id: 36}, {line_id: pack})
        [received] = receipt.lines
        self.assertEqual((received.quantity_received, received.uom), (36, item.base_uom))
        record = generated.world.vendor_side.shipment(receipt.receipt.delivery_note_number)
        assert record is not None
        self.assertEqual(record.shipment.buyer_po_number, order.order.po_number)
        [shipped] = record.lines
        self.assertEqual((shipped.quantity, shipped.uom, shipped.units_per_pack), (3, pack_uom, 12))
        self.assertEqual(
            (shipped.buyer_item_number, shipped.vendor_part_number), (item.item_number, item.vendor_part_number)
        )


def tables(generated: GeneratedWorld) -> dict[str, list[object]]:
    """The rows the world's ledger and vendor builders hold now, by table."""
    found: dict[str, list[object]] = collections.defaultdict(list)
    for row in (*generated.world.ledger.rows(), *generated.world.vendor_side.rows()):
        found[row.table].append(row)
    return found


class TamperedUnitOfMeasure(c10.UnitOfMeasure):
    """A test double of C10: the real module, then one change to one task's sources, as another task might.

    On the C10-a task, "amendment" adds a registered amendment that prices the
    reserved item, "pack" takes the pack off its schedule row after the
    contract phase, and "conversion" adds a ledger conversion row of the item
    in the records phase; on the C10-b task, "line" writes the item's own
    schedule naming its items instead of by line reference. The build must
    refuse each (c10._check_sources).
    """

    def __init__(self, tamper: str) -> None:
        super().__init__()
        self.tamper = tamper

    def reserved(self, task: PlannedTask, draft: ContractDraft | TaskContext) -> PriceRow:
        held = draft.world.reservations[draft.vendor_code]
        plan = draft.world.plans[draft.vendor_code]
        return next(
            row
            for schedule in plan.schedules
            for row in schedule.rows
            if isinstance(row, PriceRow) and held.get(row.item.item_number) == task.task_id
        )

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        super().contract(task, draft)
        if self.tamper == "line" and task.variant == "C10-b":
            schedules = tuple(
                replace(schedule, line_referenced=False) if schedule.line_referenced else schedule
                for schedule in draft.plan.schedules
            )
            draft.update(replace(draft.plan, schedules=schedules))
            return
        if task.variant != "C10-a" or self.tamper in ("conversion", "line"):
            return
        row = self.reserved(task, draft)
        letter = draft.plan.schedule_of_item(row.item).letter
        if self.tamper == "amendment":
            change = ItemPriceChange(letter, (PriceRow(row.item, row.unit_price_cents),))
            draft.add_amendment(task.case.invoice_date - timedelta(days=200), True, [change])
            return
        schedules = tuple(
            replace(
                schedule, rows=tuple(replace(other, pack=None) if other == row else other for other in schedule.rows)
            )
            if schedule.letter == letter
            else schedule
            for schedule in draft.plan.schedules
        )
        draft.update(replace(draft.plan, schedules=schedules))

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        if task.variant == "C10-a" and self.tamper == "conversion":
            row = self.reserved(task, ctx)
            pack = row.pack
            assert pack is not None
            ctx.world.ledger.add_unit_conversion(
                ctx.ledger_item(row.item), ctx.vendor, pack.pack_uom, row.item.base_uom, pack.units
            )
        return super().build(task, ctx)


class SourceGuardTests(unittest.TestCase):
    def test_the_build_refuses_a_world_whose_factor_sources_changed(self) -> None:
        for tamper, variant, message in (
            ("amendment", "C10-a", "is not set where the C10 task put it"),
            ("pack", "C10-a", "does not state its pack"),
            ("conversion", "C10-a", "the ledger holds a unit conversion"),
            ("line", "C10-b", "is not stated by the line reference the task set"),
        ):
            original = CLASSES["C10"]
            CLASSES["C10"] = TamperedUnitOfMeasure(tamper)
            try:
                with (
                    self.subTest(tamper=tamper),
                    self.assertRaisesRegex(GenerationError, rf"\({variant}\): .*{message}"),
                ):
                    build_world("dev", SEEDS[0], classes=("C10",))
            finally:
                CLASSES["C10"] = original


class DatesProbe:
    """A stand-in for TaskContext with only what c10.dates_within reads: plan, calendar, terms, constants, dates.

    dates() returns the given dates, or, given None, refuses as TaskContext.dates does when no date fits.
    """

    def __init__(self, case: CaseParameters, terms: PaymentTerms, planned: TaskDates | None) -> None:
        self.case = case
        self.calendar = CALENDAR
        self.constants = CONSTANTS
        self.vendor_code = case.vendor_code
        self.terms = terms
        self.planned = planned

    def dates(self) -> TaskDates:
        if self.planned is None:
            raise ScenarioError("no dates near the plan meet the discount-window rule closed")
        return self.planned

    def payment_terms(self, day: date) -> PaymentTerms:
        return self.terms


def window_shut(terms: PaymentTerms, dates: TaskDates) -> bool:
    """SPEC 3.4.3, read here: no early-payment window is open on the first payment run on or after the case date."""
    discount = terms.discount
    if discount is None:
        return True
    basis = dates.invoice_date if discount.basis == "invoice_date" else dates.received_date
    run = CONSTANTS.next_payment_run(dates.case_date)
    return not basis <= run <= basis + timedelta(days=discount.window_days)


def least_move(
    case: CaseParameters, terms: PaymentTerms | Callable[[date], PaymentTerms], first: date, last: date
) -> TaskDates | None:
    """D51 by an exhaustive search: of every choice in the ranges that closes the window, the first in D51's order.

    The ranges: invoice date from first to last inside the task window, case
    offset 1 to 20 days, received offset 0 to the case offset. The order: the
    size |invoice-date change| + |case-offset change| + |received-offset
    change| from the plan, then the smaller invoice-date, case-offset and
    received-offset changes, then the earlier invoice date, the smaller case
    offset and the smaller received offset. terms are the payment terms, or
    the terms in force on each invoice date.
    """
    best: tuple[tuple[Any, ...], TaskDates] | None = None
    day = max(first, CALENDAR.tasks_start)
    while day <= min(last, CALENDAR.tasks_end):
        for offset in range(1, 21):
            for lag in range(offset + 1):
                dates = TaskDates(day, day + timedelta(days=lag), day + timedelta(days=offset))
                changes = (
                    abs((day - case.invoice_date).days),
                    abs(offset - case.case_offset),
                    abs(lag - case.received_offset),
                )
                key = (sum(changes), *changes, day, offset, lag)
                in_force = terms if isinstance(terms, PaymentTerms) else terms(day)
                if (best is None or key < best[0]) and window_shut(in_force, dates):
                    best = (key, dates)
        day += timedelta(days=1)
    return None if best is None else best[1]


def terms_reader(corpus: Corpus, code: str) -> Callable[[date], PaymentTerms]:
    """The payment terms in force for a vendor on a day, read from a world's corpus (cached per day)."""
    cache: dict[date, PaymentTerms] = {}

    def terms_on(day: date) -> PaymentTerms:
        if day not in cache:
            statement = corpus.term_in_force(code, Term("payment"), day)
            assert statement is not None and isinstance(statement.value, PaymentTerms)
            cache[day] = statement.value
        return cache[day]

    return terms_on


class BoundaryDateTests(unittest.TestCase):
    """C10-b near its amendment's effective date: dates_within, the move of fewest days (D51) with the window closed."""

    def test_c10_b_dates_stay_in_their_range_with_the_discount_window_closed(self) -> None:
        planned = date(2026, 3, 10)
        case = CaseParameters("probe", "V001", "below", (1, 2), 1, planned, 10, 2, False, False, "empty", "", "A")
        terms = PaymentTerms(30, DiscountTerms(200, 14, "invoice_date", "invoice_total"))
        outside = TaskDates(planned + timedelta(days=9), planned + timedelta(days=11), planned + timedelta(days=19))
        probe = DatesProbe(case, terms, outside)
        first, last = planned - timedelta(days=3), planned
        dates = c10.dates_within(cast(TaskContext, probe), first, last)
        self.assertTrue(first <= dates.invoice_date <= last)
        self.assertTrue(dates.invoice_date <= dates.received_date <= dates.case_date)
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        run = CONSTANTS.next_payment_run(dates.case_date)
        self.assertGreater(run, dates.invoice_date + timedelta(days=14), "the 14-day window is closed on the run")
        self.assertEqual(dates, least_move(case, terms, first, last))

    def test_planned_dates_that_close_the_window_stay(self) -> None:
        planned = date(2026, 3, 10)
        terms = PaymentTerms(30, DiscountTerms(200, 2, "invoice_date", "invoice_total"))
        case = CaseParameters("probe", "V001", "below", (1, 2), 1, planned, 10, 2, False, False, "empty", "", "A")
        expected = TaskDates(planned, planned + timedelta(days=2), planned + timedelta(days=10))
        self.assertTrue(window_shut(terms, expected))
        dates = c10.dates_within(cast(TaskContext, DatesProbe(case, terms, None)), planned - timedelta(days=2), planned)
        self.assertEqual(dates, expected)

    def test_c10_b_moves_the_received_date_when_no_planned_one_closes_the_window(self) -> None:
        # A 19-day window from the received date, received 6 days after the invoice: on Tuesday 28 April to
        # Friday 1 May 2026 no case date of 1 to 20 days closes it (the next run is at most 25 days after the
        # invoice date), so the received date moves nearer the invoice date.
        planned = date(2026, 4, 30)
        case = CaseParameters("probe", "V015", "below", (1, 2), 1, planned, 11, 6, False, False, "empty", "", "A")
        terms = PaymentTerms(30, DiscountTerms(250, 19, "received_date", "invoice_total"))
        outside = TaskDates(date(2026, 5, 2), date(2026, 5, 8), date(2026, 5, 22))
        first, last = date(2026, 4, 28), date(2026, 5, 1)
        for planned_dates in (outside, None):
            dates = c10.dates_within(cast(TaskContext, DatesProbe(case, terms, planned_dates)), first, last)
            with self.subTest(task_context_dates=planned_dates):
                self.assertTrue(first <= dates.invoice_date <= last)
                self.assertTrue(dates.invoice_date <= dates.received_date <= dates.case_date)
                self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
                self.assertLess((dates.received_date - dates.invoice_date).days, 6)
                run = CONSTANTS.next_payment_run(dates.case_date)
                self.assertGreater(run, dates.received_date + timedelta(days=19), "the 19-day window is closed")
                self.assertEqual(dates, least_move(case, terms, first, last))

    def test_the_dates_are_the_least_move_of_an_exhaustive_search(self) -> None:
        """D51 on a grid of plans, terms and boundary ranges, against least_move, written apart from the helper.

        The grid holds plans whose window the planned dates close (they
        stay), plans where moving the invoice date by a day is the least
        move, where only the received date can close a window counted from
        it, and ranges with no closing choice (refused).
        """
        windows = [
            PaymentTerms(30, None),
            *(PaymentTerms(30, DiscountTerms(200, days, "invoice_date", "invoice_total")) for days in (5, 9, 14, 20)),
            *(PaymentTerms(45, DiscountTerms(150, days, "received_date", "invoice_total")) for days in (7, 12, 19)),
        ]
        checked = moved = refused = 0
        start = date(2026, 2, 2)
        for index in range(84):
            planned = start + timedelta(days=3 * index + index % 5)
            terms = windows[index % len(windows)]
            offset = 1 + (7 * index) % 20
            lag = (5 * index) % (offset + 1)
            case = CaseParameters(
                "probe", "V001", "below", (1, 2), 1, planned, offset, lag, False, False, "empty", "", "A"
            )
            before = index % 4
            first = planned - timedelta(days=before)
            last = first + timedelta(days=3)
            expected = least_move(case, terms, first, last)
            probe = DatesProbe(case, terms, None)
            with self.subTest(planned=planned, offset=offset, lag=lag, terms=terms):
                if expected is None:
                    refused += 1
                    with self.assertRaisesRegex(ScenarioError, "close the early-payment window"):
                        c10.dates_within(cast(TaskContext, probe), first, last)
                    continue
                dates = c10.dates_within(cast(TaskContext, probe), first, last)
                self.assertEqual(dates, expected)
                checked += 1
                moved += dates != TaskDates(planned, planned + timedelta(days=lag), planned + timedelta(days=offset))
        self.assertGreater(checked, 60)
        self.assertGreater(moved, 10)

    def test_c10_b_refuses_a_range_without_a_closed_window(self) -> None:
        # A 20-day window from the invoice date can close only on a run at least 21 days after it; when the
        # twentieth day is a Thursday, every case date of 1 to 20 days has its run on or before that day.
        day = date(2026, 3, 10)
        while (day + timedelta(days=20)).isoweekday() != 4:
            day += timedelta(days=1)
        case = CaseParameters("probe", "V001", "below", (1, 2), 1, day, 20, 0, False, False, "empty", "", "A")
        terms = PaymentTerms(45, DiscountTerms(200, 20, "invoice_date", "invoice_total"))
        outside = TaskDates(day + timedelta(days=9), day + timedelta(days=9), day + timedelta(days=9))
        probe = DatesProbe(case, terms, outside)
        with self.assertRaisesRegex(ScenarioError, "close the early-payment window"):
            c10.dates_within(cast(TaskContext, probe), day, day)
        self.assertIsNone(least_move(case, terms, day, day))

    def test_every_built_date_move_of_the_three_classes_is_the_least_move(self) -> None:
        """D51 in built worlds: every C08, C10 and C11 task's dates are least_move's under the vendor's terms.

        The rule of each is the window closed on the payment run; the range of
        invoice dates is 15 days either side of the plan (TaskContext.dates),
        or 0 to 3 days after the amendment's effective date for a flagged
        C10-b task (dates_within). The terms are those in force on each
        candidate invoice date, read from the world's corpus.
        """
        boundary = moved = moved_boundary = 0
        worlds = [world(seed) for seed in (*SEEDS, OTHER_SEED)]
        for current in [*worlds, complete_world(COMPLETE_SEED), complete_world(DATE_MOVE_SEED)]:
            seed = current.generated.master_seed
            corpus = current.generated.corpus
            for built in current.generated.tasks:
                if built.task.class_id not in UNDER_TEST:
                    continue
                code, planned = built.task.vendor_code, built.task.case
                effective = built.case.scenario.parameters.get("amendment_effective_from")
                if built.task.variant == "C10-b" and built.task.near_effective_date:
                    assert isinstance(effective, str)
                    first = date.fromisoformat(effective)
                    last = first + timedelta(days=3)
                    boundary += 1
                else:
                    first = planned.invoice_date - timedelta(days=15)
                    last = planned.invoice_date + timedelta(days=15)
                dates = built.case.scenario.dates
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.assertEqual(least_move(planned, terms_reader(corpus, code), first, last), dates)
                kept = TaskDates(
                    planned.invoice_date,
                    planned.invoice_date + timedelta(days=min(planned.received_offset, planned.case_offset)),
                    planned.invoice_date + timedelta(days=planned.case_offset),
                )
                moved += dates != kept
                moved_boundary += dates != kept and built.task.variant == "C10-b" and built.task.near_effective_date
        self.assertGreater(boundary, 0, "the worlds hold flagged C10-b tasks")
        self.assertGreater(moved, 0, "the worlds hold moved tasks")
        self.assertGreater(moved_boundary, 0, "the worlds hold a flagged C10-b task whose dates move")


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


class GeneratedFilesTests(unittest.TestCase):
    temporary: ClassVar[tempfile.TemporaryDirectory[str]]

    def setUp(self) -> None:
        require_packages(self)

    def test_rendered_invoices_extract_to_the_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice
        from evals.render.render import render_invoice

        for seed in SEEDS:
            for built in world(seed).generated.tasks:
                if built.task.class_id not in UNDER_TEST:
                    continue
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertEqual(extract_invoice(render_invoice(built.case.invoice)), built.case.invoice)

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
        from evals.world.emit import emit_world

        with tempfile.TemporaryDirectory() as scratch:
            emitted = emit_world(world(SEEDS[0]).generated, Path(scratch))
            database = apply.fresh(url, emitted.package)
            try:
                manifest = json.loads((emitted.package / "manifest.json").read_text(encoding="ascii"))
                self.assertEqual(database.steps["load"], manifest["counts"])
                for table in ("erp.bank_account_change_records", "erp.scheduled_deliveries", "vendor.shipment_lines"):
                    self.assertGreater(manifest["counts"][table], 0, table)
            finally:
                apply.drop_database(url, database.name)


if __name__ == "__main__":
    unittest.main()
