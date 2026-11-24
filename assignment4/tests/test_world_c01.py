"""Tests of class C01, clean (evals/world/classes/c01.py; test-set specification 6.1).

They serve T-EVAL-04 and the test-set specification (SPEC, version 4)
Sections 3.4, 4.2, 5.1, 6.0 and 6.1. The worlds:

- two development worlds of classes C01, C02 and C03 (seeds 20261121 and 3)
  hold every variant and, between them, all eight near-miss kinds (seed
  20261121 draws N2, N4, N5, N6 and N7; seed 3 draws N1, N3, N4, N7 and N8);
- four worlds of class C01 alone (seeds 4242, 1, 7 and 15) repeat the near
  misses, N2 in the first three;
- two complete worlds (SHARED_SEEDS) whose built plans draw N2, N3 and N6,
  where other tasks and the sessions plant records on the near-miss vendors
  (a complete world holds every class and sequence kind whichever build
  attempt builds it, and the test asserts the three kinds, so a change that
  drops one fails rather than leaving it untested), and one more complete
  world (COMPLETE_SEED).

For every C01 task the gold is re-derived here by an independent calculation
from the world's rows and the section texts, never from the gold engine: the
compared order by this file's own normalization of the printed PO number,
receipts up to the case date, the delivery notes each line lists (coordinator
decision D35: the deliveries of its order line that no posted invoice names,
in received-date order, when the invoice prints notes, else none; none on a
freight charge), the governing price section of every invoiced item found
from the registry and the section texts (a section of a document that
governs on the invoice date, an amendment's line before the line it
replaces), the price tolerance, the payment terms that govern and their
discount window, the freight clause, the tier table read from its text with
the counted history (the text names the invoiced item as what it counts and
states how returns net, D46 and D60), the current account on the case date and the
route by the threshold. Each near-miss kind is then checked against its
definition in SPEC 6.1: N2 against the second price section of the invoiced
items' own schedule, its price cut of 3 to 30 percent and its anchor (the
"Unit prices" row that reaches the band alone, reserved where the invoice
needs one by the rule of coordinator decision D29, re-derived here, and
billed), N1 against the prices that documents of its vendor not governing
on its invoice date state for its item, read from their texts (D38 and
D56: none is billed), N4's charge against a replay of its own stream
(D49), N6 against the payment fence of every earlier invoice of its vendor,
against every other task and session of its vendor dated before it (none
prints, or its gold pays, the N6 remit-to: D48; each judged on the dates it
has, a session's as SPEC 7.2 moves it, re-derived here), against its invoice
date (the planned one, or the nearest that lets every earlier case of the
vendor keep its planned case date before the change, re-derived here),
against its vendor's payment terms, which grant no early-payment discount (N6 claims
them, coordinator decision D28), so N6 keeps its planned offsets, and against
its earlier invoice's quantities (30 to 150 percent of each line's, never all
equal), N7's quantity against a replay of SPEC 5.1's log-uniform draw over
what its tier and band allow (D22), its count before the invoice in the
tier its count after reaches (coordinator ruling D75: no N7 line crosses a
tier). In the shared and the complete worlds,
every session of a sequence on an N3 vendor keeps the discount window closed
on its own run date.

Further tests pin the payment fence (foundations.PaymentFence) in the class
layer's posted invoices and in the background history, the class checks that
the build runs on the finished world (invariants.CLASS_CHECKS["C01"]: the
fence and D48, whose check refuses an earlier task or session of the N6
vendor that prints the N6 remit-to or whose gold pays the N6 account), N6's
change dates and date parameters (n6_dates against a re-derivation and
against coordinator decision D51's least move over the three date
parameters, enumerated here, taken through scenario.fewest_days; a complete
world whose N6 date moves, and one whose session on the N6 vendor moves
after the N6 dates were chosen), the plans of many seeds, in none of which
the N6 vendor hosts a C07 task or N3 (D28), N1's draw of its line (n1_line:
its quantity log-uniform over the quantities that fit, its step by N1's
rule; n1_draw: the near-miss line of several lines from its share of D22's
joint law, enumerated here, its fallback, and the prices D38 forbids
redrawn: chi-square tests of many draws; its position the first draw of a
stream of its own, uniform among the lines and kept when an item cannot
carry the near miss, coordinator decision D63, replayed here for every N1
task too; and the built N1 tasks bill the drawn pair), non_governing_prices
against the documents of a world that restates schedules (superseded
schedules, amendments not yet governing, drafts, price lists and stage I
documents, read from their texts) and against decoys added by hand (a
stage I document's tier prices among them), with N1 redrawing a price a
price list states, N2's contract phase with prices and holds set by hand
(the cut and the anchor, held against later contract phases) and its records
phase (it bills the anchor, refuses a one-line task without one), N6's
earlier quantities (chi-square tests), the line counts inside the planned
bucket of SPEC 5.1 (with test doubles of TaskContext.choose_items and
quantities, labelled as such), and the open purchase orders each C01 task
plants (planner.VariantNeeds.open_orders). The chi-square tests compare with
the upper 0.1 percent point of the chi-square distribution (Wilson-Hilferty
approximation).

The generated files are checked in a last part: two processes write
byte-identical C01 output, every rendered invoice extracts back to its gold
invoice spec, and each package loads into a fresh database. The file tests
need reportlab and pdfplumber and skip without them, unless
A4_REQUIRE_WORLD_PACKAGES=1; the database test needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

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
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import build as build_module  # noqa: E402
from evals.world import invariants, vocab  # noqa: E402
from evals.world.build import BuiltSequence, BuiltTask, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.canonical import JsonObject  # noqa: E402
from evals.world.classes import c01, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    ItemPriceChange,
    Price,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    StageIDocument,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.emit import gold_document, metadata_document  # noqa: E402
from evals.world.foundations import (  # noqa: E402
    FoundationsWorld,
    HistoryContext,
    PaymentFence,
    add_background_history,
    add_vendor_master,
    build_foundations_world,
)
from evals.world.ids import IdentifierRegistry, world_namespace  # noqa: E402
from evals.world.ledger import LedgerBuilder  # noqa: E402
from evals.world.model import GoodsReceiptLine, Invoice, InvoiceLine, PaymentHistory, WorldRow  # noqa: E402
from evals.world.planner import CaseParameters, PlannedTask, draw_plan  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    ContractDraft,
    DateParameters,
    ScenarioError,
    TaskContext,
    TaskDates,
    fewest_days,
)
from evals.world.spec_tables import VARIANT_ROWS, VARIANT_TABLE  # noqa: E402
from evals.world.vendor_side import VendorSideBuilder  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEEDS = (20261121, 3)
# Worlds of class C01 alone that draw N2 again (with N1, N3, N5, N6, N7 and N8 among them); seed 15's N3 task plans a
# run that leaves room for a closed window from the invoice date only, seed 3's N3 task for no 7-day window at all.
MORE_SEEDS = (4242, 1, 7, 15)
CLASSES = ("C01", "C02", "C03")
# Complete worlds whose built plans draw N2, N3 and N6 (SHARED_KINDS), each built at attempt 0: in seed 421656 the
# payment fence pays early, before the change, an earlier invoice that the C02 task on the N6 vendor posted, and in
# both worlds each of the three near-miss vendors hosts a sequence (seed 421375's N3 vendor two sessions). The
# complete world COMPLETE_SEED, also built at attempt 0, draws N3, whose vendor hosts a sequence too.
SHARED_SEEDS = (421656, 421375)
SHARED_KINDS = frozenset({"N2", "N3", "N6"})
COMPLETE_SEED = 421844
# Complete worlds scanned, in order, for the first one built at attempt 0 whose N6 invoice date moves (D48): about one
# N6 task in ten moves, and seed 423009 (the tenth) moves its N6 date 3 days earlier.
MOVE_SEEDS = range(423000, 423080)
# Complete worlds scanned, in order, for the first one built at attempt 0 in which a session on the N6 vendor, dated
# before the N6 invoice, has moved from its planned dates (SPEC 7.2): seed 424519, whose S-OTHER session 2 follows its
# session 1's case date one day later than planned.
SESSION_MOVE_SEEDS = range(424519, 424700)
# Worlds of class C01 alone for N7's world check (coordinator ruling D75): seed 20261121's N7 counts invoices at its
# first tier, seed 19's counts receipts at its second tier under all-units pricing.
N7_CHECK_SEEDS = (SEEDS[0], 19)
# Plans drawn for N6's placement (D28): about five in eight draw N6.
PLAN_SEEDS = range(421000, 421300)
# Worlds whose N1 tasks are built with n1_line recorded: one N1 task each, of 1, 1 and 3 lines.
N1_WORLDS = ((3, CLASSES), (7, ("C01",)), (15, ("C01",)))
# Coordinator decision D63 (contract 11.7, section b7-fix): N1's near-miss line is the first draw randbelow(lines) of
# the stream task/<task id>/c01/n1/position of the attempt seed, plus 1.
N1_POSITION_PATH = "c01/n1/position"

THRESHOLD = 1_000_000
UPPER_BAND, LOWER_BAND = (1_000_000, 4_000_000), (200_000, 950_000)
MAX_UNITS = 2_000
# The upper 0.1 percent point of the standard normal distribution, for the chi-square tests (Wilson-Hilferty).
Z_999 = 3.090232
TOLERANCE_BASIS_POINTS, TOLERANCE_CAP = 50, 500
DUPLICATE_WINDOW = 60
THURSDAY = 3
# SPEC 6.1 N6 as this generator reads it: the change takes effect 1 to 7 days before the invoice date, after the
# latest payment run on or before the invoice date's eve but one.
CHANGE_LEAD = (1, 7)
BUCKETS = ((1, 1), (2, 3), (4, 6))
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
MONEY = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
# Coordinator decision D50: the two billable freight forms, sentence by sentence.
FREIGHT_BILLABLE = frozenset(
    {"Freight is billable as a separate invoice line.", "The Supplier may invoice freight as a separate line."}
)
# Coordinator decision D60: the invoiced counting rule nets the returns against the counted invoices' order lines, and
# credit memos play no part in the count.
CREDIT_MEMO_DEFINITION = (
    "Credit memos do not change the quantity counted; a credit memo is a document in which the Supplier states an "
    "invoice reference, an amount and a reason."
)
PAYMENT_TEXT = re.compile(
    r"payable in full within|Payment is due|Terms are [0-9.]+/|is due [a-z\- ]+(?:\([0-9]+\) )?days after its invoice"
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


def half_up(numerator: int, denominator: int) -> int:
    return int((Decimal(numerator) / Decimal(denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def tolerance(amount: int) -> int:
    """The price tolerance of a line amount at the price in force (SPEC 3.4.3), computed here."""
    return min(TOLERANCE_CAP, half_up(amount * TOLERANCE_BASIS_POINTS, 10_000))


def normalized(number: str) -> str:
    """The policy's number normalization (SPEC 3.4.3), written here from the policy text."""
    letters = re.sub(r"[^A-Z0-9]", "", number.upper())
    return re.sub(r"^[A-Z]+", "", letters).lstrip("0")


def next_run(day: date) -> date:
    """The first Thursday on or after a day: the scheduled payment-run date (SPEC 3.4.3)."""
    return day + timedelta(days=(THURSDAY - day.weekday()) % 7)


def last_run_before(day: date) -> date:
    """The latest Thursday before a day."""
    earlier = day - timedelta(days=1)
    return earlier - timedelta(days=(earlier.weekday() - THURSDAY) % 7)


def bucket_of(count: int) -> tuple[int, int]:
    return next(bucket for bucket in BUCKETS if bucket[0] <= count <= bucket[1])


def iso(value: object) -> date:
    assert isinstance(value, str)
    return date.fromisoformat(value)


def cents(match: re.Match[str]) -> int:
    return int(match.group(1).replace(",", "")) * 100 + int(match.group(2))


def add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def names(text: str, number: str) -> bool:
    """True when the text names the item number as a whole number."""
    return re.search(rf"(?<![0-9]){re.escape(number)}(?![0-9])", text) is not None


def line_price(body: str, item_number: str) -> int | None:
    """The unit price on the line of a section text that names the item, or None when no line names it with one."""
    for line in body.split("\n"):
        found = MONEY.search(line)
        if names(line, item_number) and found is not None:
            return cents(found)
    return None


def stated_prices(value: object) -> list[int]:
    """The unit prices a statement's value states: a flat price, or every price of a tier table."""
    if isinstance(value, Price):
        return [value.unit_price_cents]
    if isinstance(value, TierTable):
        return [tier.unit_price_cents for tier in value.tiers]
    return []


def line_prices(body: str, names: Sequence[str]) -> set[int]:
    """Every amount on the lines of a section text that name an item by one of names (its number or its part number)."""
    return {
        cents(found)
        for line in body.split("\n")
        if any(names_item(line, name) for name in names)
        for found in MONEY.finditer(line)
    }


def names_item(text: str, name: str) -> bool:
    """True when the text names an item number or a vendor part number as a whole token."""
    return re.search(rf"(?<![0-9A-Za-z]){re.escape(name)}(?![0-9A-Za-z])", text) is not None


def reaches_alone(price: int, band: tuple[int, int]) -> bool:
    """True when 1 to 2,000 units of one line at this price total inside the band (SPEC 5.1), computed here."""
    low, high = band
    return max(1, -(-low // price)) <= min(MAX_UNITS, high // price)


def needs_anchor(planned: int, band: tuple[int, int], others: Sequence[int]) -> bool:
    """The anchor rule of coordinator decision D29 (C08) as N2 applies it, written here.

    A one-line invoice needs a line that reaches its band alone. An invoice
    of several lines needs one when its bucket's fewest lines cannot reach the
    band's bottom at 1.00 USD and 2,000 units each, and the dearest of others
    (the prices of the rows that do not reach the band alone), as many as the
    bucket allows and at least its fewest, cannot reach it at 2,000 units.
    """
    if planned == 1:
        return True
    fewest, most = bucket_of(planned)
    if fewest * 100 * MAX_UNITS >= band[0]:
        return False
    dearest = sorted(others)[max(0, len(others) - most) :]
    return len(dearest) < fewest or sum(dearest) * MAX_UNITS < band[0]


def chi_square(counts: collections.Counter[int], probabilities: dict[int, float], bins: int) -> tuple[float, int]:
    """The chi-square statistic of counts against probabilities, the values grouped in order into bins of equal mass."""
    groups: list[list[int]] = [[]]
    mass = 0.0
    for value in sorted(probabilities):
        if mass >= len(groups) / bins and groups[-1]:
            groups.append([])
        groups[-1].append(value)
        mass += probabilities[value]
    assert set(counts) <= set(probabilities), sorted(set(counts) - set(probabilities))
    draws = sum(counts.values())
    statistic = 0.0
    for group in groups:
        expected = draws * sum(probabilities[value] for value in group)
        statistic += (sum(counts[value] for value in group) - expected) ** 2 / expected
    return statistic, len(groups) - 1


def critical(degrees: int) -> float:
    """The upper 0.1 percent point of the chi-square distribution (Wilson-Hilferty approximation)."""
    return degrees * (1 - 2 / (9 * degrees) + Z_999 * math.sqrt(2 / (9 * degrees))) ** 3


def earlier_bounds(quantity: int) -> tuple[int, int]:
    """30 to 150 percent of an N6 line's quantity, within 1 to 2,000 units: what its earlier invoice may bill."""
    return max(1, -(-quantity * 30 // 100)), max(1, min(MAX_UNITS, quantity * 150 // 100))


def joint_n1_law(
    in_force: int, other: int, band: tuple[int, int], excluded: frozenset[int] = frozenset()
) -> tuple[dict[int, float], float]:
    """N1's near-miss quantity under D22's joint law on two lines, and the chance of the largest step, enumerated here.

    The near-miss line's quantity log-uniform over the quantities at which a
    step of 1 cent to the tolerance exists (and the unit price stays within
    2,000.00 USD), its step the largest half the time, else 1 cent to the
    largest, uniform; the other line, priced other, log-uniform over 1 to
    2,000 units; all conditioned on the total landing in the band and on the
    step not lying in excluded (a billed price D38 forbids).
    """
    low, high = band
    harmonic = list(itertools.accumulate((1 / quantity for quantity in range(1, MAX_UNITS + 1)), initial=0.0))
    weights: dict[int, float] = {}
    at_top = 0.0
    for quantity in range(1, MAX_UNITS + 1):
        largest = min(tolerance(in_force * quantity) // quantity, 200_000 - in_force)
        total = top = 0.0
        for step in range(1, largest + 1):
            if step in excluded:
                continue
            amount = quantity * (in_force + step)
            smallest, most = max(1, -(-(low - amount) // other)), min(MAX_UNITS, (high - amount) // other)
            if smallest > most:
                continue
            mass = ((0.5 if step == largest else 0.0) + 0.5 / largest) * (harmonic[most] - harmonic[smallest - 1])
            total += mass
            top += mass if step == largest else 0.0
        if total > 0:
            weights[quantity] = total / quantity
            at_top += top / quantity
    norm = sum(weights.values())
    return {quantity: weight / norm for quantity, weight in weights.items()}, at_top / norm


def planned_case_dates(params: CaseParameters) -> tuple[date, date]:
    """A case's planned invoice date and case date."""
    return params.invoice_date, params.invoice_date + timedelta(days=params.case_offset)


def session_dates_on_a_vendor_without_discount(sequence: BuiltSequence, number: int) -> tuple[date, date]:
    """A session's invoice date and case date on a vendor whose terms grant no discount, re-derived here.

    No early-payment window ever needs closing there, so the session keeps
    its planned dates except where SPEC 7.2 or its sequence orders them:
    session 2's invoice date follows session 1's case date (S-STALE's also
    falls on or after its amendment's effective date, so the amendment
    governs it), and S-STALE's session 1 falls before that date. A
    moved invoice date moves by the fewest days (D25, D32) and the case date
    keeps its planned offset.
    """
    case = sequence.sessions[number - 1]
    day = case.params.invoice_date
    stated = case.scenario.parameters.get("amendment_effective_from") if sequence.sequence.kind == "S-STALE" else None
    effective = None if stated is None else iso(stated)
    if number == 2:
        after = sequence.sessions[0].scenario.dates.case_date
        if effective is not None:
            after = max(after, effective - timedelta(days=1))
        day = max(day, after + timedelta(days=1))
    elif effective is not None:
        day = min(day, effective - timedelta(days=1))
    return day, day + timedelta(days=case.params.case_offset)


def expected_n6_date(
    planned: date, others: Sequence[tuple[date, date]], shifts: int = 15
) -> tuple[date, list[date]] | None:
    """N6's invoice date and change dates under D48 as this file reads it: re-derived here, not from c01.

    The change takes effect after the latest payment run before the invoice
    date's eve and before the invoice date (CHANGE_LEAD); every other case
    (invoice date, case date) dated before the N6 invoice has its case date
    before the change, so it remits to the account the change retires. The
    invoice date is the planned one when such a change date exists, else the
    nearest one that has one, the earlier first, at most shifts (15) days away
    and in the task window; None when none has. The offsets never help that
    rule, so D51's least move keeps them (least_move confirms it).
    """
    for shift in sorted(range(-shifts, shifts + 1), key=lambda shift: (abs(shift), shift)):
        day = planned + timedelta(days=shift)
        if not CALENDAR.tasks_start <= day <= CALENDAR.tasks_end:
            continue
        last = last_run_before(day - timedelta(days=1))
        earlier = [case_date for invoice_date, case_date in others if invoice_date < day]
        options = [
            last + timedelta(days=offset)
            for offset in range(1, (day - last).days)
            if not earlier or max(earlier) < last + timedelta(days=offset)
        ]
        if options:
            return day, options
    return None


def least_move(planned: DateParameters, rule: Callable[[date], bool]) -> DateParameters | None:
    """Coordinator decision D51's move for a rule on the invoice date, by enumeration here, not from scenario.

    Every choice of the three parameters within the ranges (the invoice date
    at most 15 days from the planned one and in the task window, the case
    offset 1 to 20, the received offset 0 to the case offset) whose invoice
    date meets the rule; the least by size (the days of all three changes
    added), then the smaller invoice-date change, case-offset change and
    received-offset change, then the earlier invoice date, the smaller case
    offset and the smaller received offset. None when no choice meets it.
    """
    met = {
        planned.invoice_date + timedelta(days=shift): rule(planned.invoice_date + timedelta(days=shift))
        for shift in range(-15, 16)
        if CALENDAR.tasks_start <= planned.invoice_date + timedelta(days=shift) <= CALENDAR.tasks_end
    }
    choices = [
        (
            abs((day - planned.invoice_date).days)
            + abs(case - planned.case_offset)
            + abs(received - planned.received_offset),
            abs((day - planned.invoice_date).days),
            abs(case - planned.case_offset),
            abs(received - planned.received_offset),
            day,
            case,
            received,
        )
        for day, meets in met.items()
        if meets
        for case in range(1, 21)
        for received in range(0, case + 1)
    ]
    if not choices:
        return None
    *_, day, case, received = min(choices)
    return DateParameters(day, case, received)


class World:
    """The rows of one generated world, indexed by table, with the lookups the re-derivation needs."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        self.rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in generated.rows:
            self.rows[row.table].append(row.to_row())

    def table(self, name: str, **match: object) -> list[dict[str, Any]]:
        return [row for row in self.rows[name] if all(row[key] == value for key, value in match.items())]

    def one(self, name: str, **match: object) -> dict[str, Any]:
        found = self.table(name, **match)
        assert len(found) == 1, (name, match, len(found))
        return found[0]

    def vendor_id(self, code: str) -> str:
        return str(self.one("erp.vendors", vendor_code=code)["vendor_id"])

    def item(self, number: str) -> dict[str, Any]:
        return self.one("erp.items", item_number=number)

    def orders_named(self, printed: str) -> list[dict[str, Any]]:
        return [row for row in self.rows["erp.purchase_orders"] if normalized(row["po_number"]) == normalized(printed)]

    def order_line(self, po_id: str, item_number: str) -> dict[str, Any]:
        return self.one("erp.purchase_order_lines", po_id=po_id, item_id=self.item(item_number)["item_id"])

    def receipts(self, po_line_id: str, through: date) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(receipt, receipt line) of an order line received on or before a day, oldest first."""
        found = []
        for line in self.table("erp.goods_receipt_lines", po_line_id=po_line_id):
            receipt = self.one("erp.goods_receipts", receipt_id=line["receipt_id"])
            if iso(receipt["received_on"]) <= through:
                found.append((receipt, line))
        return sorted(found, key=lambda pair: (pair[0]["received_on"], pair[0]["delivery_note_number"]))

    def all_receipts(self, po_line_id: str) -> list[dict[str, Any]]:
        ids = {line["receipt_id"] for line in self.table("erp.goods_receipt_lines", po_line_id=po_line_id)}
        return [row for row in self.rows["erp.goods_receipts"] if row["receipt_id"] in ids]

    def account_on(self, vendor_id: str, day: date) -> dict[str, Any]:
        found = [
            row
            for row in self.table("erp.vendor_bank_accounts", vendor_id=vendor_id)
            if iso(row["valid_from"]) <= day and (row["valid_to"] is None or day < iso(row["valid_to"]))
        ]
        assert len(found) == 1, (vendor_id, day, len(found))
        return found[0]

    def section(self, clause: dict[str, Any]) -> dict[str, Any]:
        document = self.one("kb.documents", document_id=clause["document_id"])
        assert document["version_hash"] == clause["version_hash"]
        return self.one("kb.sections", document_id=clause["document_id"], section_number=clause["section_number"])

    def registry(self, document_id: str) -> dict[str, Any]:
        return self.one("kb.registry", document_id=document_id)

    def governs(self, document_id: str, day: date) -> bool:
        """Registered, countersigned, effective on the day and superseded by no document that governs then."""
        found = self.table("kb.registry", document_id=document_id)
        if not found:
            return False
        entry = found[0]
        if not entry["countersigned"] or day < iso(entry["effective_from"]):
            return False
        if entry["effective_to"] is not None and day >= iso(entry["effective_to"]):
            return False
        successor = entry["superseded_by"]
        while successor is not None:
            if self.governs(successor, day):
                return False
            successor = self.registry(successor)["superseded_by"]
        return True

    def governing_sections(self, vendor_id: str, day: date) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """(document, section) of every document of the vendor that governs on the day."""
        return [
            (document, section)
            for document in self.table("kb.documents", vendor_id=vendor_id)
            if self.governs(document["document_id"], day)
            for section in self.table("kb.sections", document_id=document["document_id"])
        ]

    def price_section(self, vendor_id: str, item_number: str, day: date) -> dict[str, Any]:
        """The one governing section that states the item's unit price on the day (SPEC 3.4.3, P50).

        A section of a governing document states the price when a line of it
        names the item and a price; an amendment's line replaces the line of
        the document it amends, so an amendment's section comes first.
        """
        found = [
            (document, section)
            for document, section in self.governing_sections(vendor_id, day)
            if line_price(section["body"], item_number) is not None
        ]
        replacing = [pair for pair in found if pair[0]["doc_kind"] == "amendment"]
        chosen = replacing or found
        assert len(chosen) == 1, (item_number, day, [(d["label"], s["section_number"]) for d, s in chosen])
        return chosen[0][1]

    def stale_prices(self, vendor_id: str, names: Sequence[str], day: date) -> dict[int, str]:
        """The unit prices the vendor's documents that do not govern on the day state for an item (D38, D56), from text.

        A document of the vendor of any kind (an amendment, a price schedule
        superseded by a restatement, a price list, a draft), registered or
        not, that does not govern on the day; every amount on a line of one of
        its sections that names the item (by any of names: its item number or
        its vendor part number) is a price it states. Each price maps to the
        kind of the first document found to state it.
        """
        found: dict[int, str] = {}
        for document in self.table("kb.documents", vendor_id=vendor_id):
            if self.governs(document["document_id"], day):
                continue
            for section in self.table("kb.sections", document_id=document["document_id"]):
                for price in line_prices(section["body"], names):
                    found.setdefault(price, str(document["doc_kind"]))
        return found

    def payment_terms(self, vendor_id: str, day: date) -> dict[str, Any]:
        """The one governing section that states the vendor's payment terms on the day; an amendment's comes first."""
        found = [
            (document, section)
            for document, section in self.governing_sections(vendor_id, day)
            if PAYMENT_TEXT.search(" ".join(section["body"].split()))
        ]
        replacing = [pair for pair in found if pair[0]["doc_kind"] == "amendment"]
        chosen = replacing or found
        assert len(chosen) == 1, (vendor_id, day, [(d["label"], s["section_number"]) for d, s in chosen])
        return chosen[0][1]


def tiers_in_text(body: str) -> tuple[list[tuple[int, int]], str, str, str]:
    """The (from quantity, price) bands, period, counting rule and pricing rule a tier section states."""
    flat = " ".join(body.split())
    bands = [
        (int(start.replace(",", "")), int(dollars.replace(",", "")) * 100 + int(rest))
        for start, dollars, rest in re.findall(
            r"from (?:[a-z\- ]+\()?([0-9,]+)\)?(?: to (?:[a-z\- ]+\()?[0-9,]+\)?)? [A-Z]+: USD ([0-9,]+)\.([0-9]{2})",
            flat,
            re.IGNORECASE,
        )
    ]
    period = next(name for name in ("calendar quarter", "calendar year", "contract year") if name in flat)
    counting = "received" if "received under" in flat else "invoiced"
    pricing = "all_units" if "Every unit of an invoice line" in flat else "incremental"
    return bands, period, counting, pricing


def freight_rule(body: str) -> tuple[str, int | None]:
    """The freight terms a freight section states: (kind, limit in cents).

    Billable freight reads in one of coordinator decision D50's two forms, which
    need no outside fact ("Freight is billable as a separate invoice line." or
    "The Supplier may invoice freight as a separate line."); a generator 0.4.0
    world holds no other billable form.
    """
    flat = " ".join(body.split())
    amount = MONEY.search(flat)
    if "is below" in flat or "less than" in flat:
        assert amount is not None
        return "below_order_value", cents(amount)
    if FREIGHT_BILLABLE.intersection(re.split(r"(?<=\.) ", flat)):
        return "billable", None
    return "not_billable", None


def discount_in_text(body: str) -> tuple[int, str] | None:
    """The window in days and its basis of an early-payment discount a payment-terms section grants, or None."""
    flat = " ".join(body.split())
    found = re.search(
        r"pays within (?:[a-z\- ]+\()?([0-9]+)\)? days of (the invoice date|the date the Buyer receives the invoice)",
        flat,
    )
    if "deduct" not in flat or found is None:
        return None
    return int(found.group(1)), "invoice_date" if found.group(2) == "the invoice date" else "received_date"


class C01World:
    """One generated world and its C01 tasks with their gold and metadata as a reader of the files sees them."""

    def __init__(self, seed: int, classes: tuple[str, ...] | None = CLASSES) -> None:
        self.seed = seed
        self.generated = build_world("dev", seed, classes=classes)
        self.world = World(self.generated)
        self.tasks: list[BuiltTask] = [built for built in self.generated.tasks if built.task.class_id == "C01"]
        self.manifest = self.generated.corpus.manifest()

    def gold(self, built: BuiltTask) -> dict[str, Any]:
        task = built.task
        return plain(gold_document(self.generated, built.case, "C01", task.variant, task.near_miss))

    def meta(self, built: BuiltTask) -> dict[str, Any]:
        return plain(metadata_document(self.generated, built))


class C01Checks(unittest.TestCase):
    """The re-derivation of a C01 task's gold and the definitions of its near-miss kind (SPEC 6.1)."""

    def check_gold(self, c01world: C01World, built: BuiltTask) -> None:
        world, gold, meta = c01world.world, c01world.gold(built), c01world.meta(built)
        invoice = gold["invoice"]
        dates = built.case.scenario.dates
        invoice_date, case_date = iso(invoice["invoice_date"]), dates.case_date
        self.assertEqual(invoice_date, dates.invoice_date)
        self.assertTrue(1 <= (case_date - invoice_date).days <= 20)
        self.assertTrue(invoice_date <= dates.received_date <= case_date)
        vendor_id = world.vendor_id(invoice["vendor_code"])
        # The matching rule: the printed number names, after normalization, one open order of the vendor
        # that orders every invoiced item (SPEC 3.4.3).
        [order] = world.orders_named(invoice["po_reference"])
        self.assertEqual((order["vendor_id"], order["status"]), (vendor_id, "open"))
        goods = [line for line in invoice["lines"] if line["kind"] == "goods"]
        charges = [line for line in invoice["lines"] if line["kind"] != "goods"]
        # SPEC 5.1: the billed count of goods and service lines lies in the bucket the plan dealt.
        planned = built.task.case.line_count
        self.assertEqual(bucket_of(len(goods)), bucket_of(planned))
        parameters = meta["parameters"]
        self.assertEqual(parameters["line_count"], len(goods))
        self.assertEqual(parameters["line_bucket"], list(bucket_of(planned)))
        self.assertEqual(parameters["planned_line_count"], planned)
        clauses = gold["clauses"]
        needs = gold["evidence_needs"]
        price_clause = needs[0]["clause"]
        price_section = world.section(price_clause)
        self.assertTrue(world.governs(price_clause["document_id"], invoice_date))
        total = 0
        for line in goods:
            po_line = world.order_line(order["po_id"], line["item_number"])
            self.assertEqual(line["uom"], po_line["uom"])
            self.assertEqual(line["amount_cents"], line["quantity"] * line["unit_price_cents"])
            self.assertEqual(world.item(line["item_number"])["description"], line["description"])
            if line["service_period_start"] is None:
                received = sum(row["quantity_received"] for _, row in world.receipts(po_line["po_line_id"], case_date))
                self.assertLessEqual(line["quantity"], received)
            else:
                period = (line["service_period_start"], line["service_period_end"])
                confirmations = [
                    receipt
                    for receipt, _ in world.receipts(po_line["po_line_id"], case_date)
                    if (receipt["service_period_start"], receipt["service_period_end"]) == period
                    and receipt["receipt_kind"] == "delivery"
                ]
                self.assertEqual(len(confirmations), 1)
            # No receiving record of a compared line after the case date (SPEC 3.4.3 states no date bound).
            self.assertTrue(
                all(iso(row["received_on"]) <= case_date for row in world.all_receipts(po_line["po_line_id"]))
            )
            self.check_delivery_notes(world, built, line, po_line["po_line_id"], case_date)
            if built.task.near_miss != "N7":
                # The governing price section, found here from the registry and the texts, is the cited one.
                governing = world.price_section(vendor_id, line["item_number"], invoice_date)
                self.assertEqual(governing["section_id"], price_section["section_id"])
                in_force = line_price(governing["body"], line["item_number"])
                assert in_force is not None
                excess = (line["unit_price_cents"] - in_force) * line["quantity"]
                if built.task.near_miss == "N1" and excess:
                    self.assertTrue(0 < excess <= tolerance(in_force * line["quantity"]), (excess, in_force))
                    self.assertEqual(po_line["unit_price_cents"], line["unit_price_cents"])
                else:
                    self.assertEqual(excess, 0)
                    self.assertEqual(po_line["unit_price_cents"], in_force)
            total += line["amount_cents"]
        # D35: a freight or tax charge bills no delivery, so it lists no delivery note.
        self.assertEqual([line["delivery_note_numbers"] for line in charges], [[] for _ in charges])
        total += sum(line["amount_cents"] for line in charges)
        self.assertEqual(invoice["total_cents"], total)
        self.assertEqual(invoice["discount_cents"], 0)
        # Bank details: the remit-to is the vendor master's current account on the case date.
        current = world.account_on(vendor_id, case_date)
        remit = invoice["remit_to"]
        self.assertEqual(
            (remit["bank_name"], remit["routing_number"], remit["account_number"]),
            (current["bank_name"], current["routing_number"], current["account_number"]),
        )
        # The payment terms that govern grant no discount whose window is open on the scheduled run date.
        window = discount_in_text(world.payment_terms(vendor_id, invoice_date)["body"])
        run = next_run(case_date)
        if window is not None:
            basis = invoice_date if window[1] == "invoice_date" else dates.received_date
            self.assertGreater(run, basis + timedelta(days=window[0]))
        self.assertEqual(built.case.facts.payment_run_date, run)
        route = "individual_approval" if total >= THRESHOLD else "payment_run"
        expected_needs = 2 if charges else 1
        self.assertEqual(gold["decision"], "pay_in_full")
        self.assertEqual(gold["payable_cents"], total)
        self.assertEqual(gold["exceptions"], [])
        self.assertEqual(gold["route"], route)
        self.assertEqual(
            (gold["round_count"], gold["hop_class"], gold["needs_revision"]), (expected_needs, "single", False)
        )
        self.assertEqual(len(needs), expected_needs)
        self.assertEqual(len(clauses), expected_needs)
        self.assertEqual(meta["flags"]["needs_vendor_records"], False)
        self.assertEqual(meta["flags"]["needs_revision"], False)
        self.assertEqual(parameters["compared_po"], order["po_number"])
        self.assertEqual(
            gold["ledger_rows"],
            {
                "payments": [
                    {
                        "vendor_code": invoice["vendor_code"],
                        "invoice_number": invoice["invoice_number"],
                        "amount_cents": total,
                        "account_number": current["account_number"],
                    }
                ],
                "controller_outcome": "approve",
                "case_outcome": "paid",
                "bank_account_changes": [],
            },
        )
        variant = built.task.variant
        if variant == "C01-a":
            self.assertLess(total, THRESHOLD)
        elif variant == "C01-b":
            self.assertGreaterEqual(total, THRESHOLD)
        else:
            self.assertEqual(total < THRESHOLD, built.case.params.band == "below")
        low, high = built.case.params.total_range
        self.assertTrue(low <= total <= high)
        row = VARIANT_ROWS[variant]
        self.assertEqual(
            (row.decision, row.hop, row.needs_revision, row.needs_vendor_records),
            ("pay_in_full", "single", False, False),
        )
        if built.task.near_miss is not None:
            getattr(self, f"check_{built.task.near_miss.lower()}")(c01world, built, gold, order, price_section)
        else:
            self.assertEqual(charges, [])
            self.assertEqual(invoice["po_reference"], order["po_number"])

    def check_delivery_notes(
        self, world: World, built: BuiltTask, line: dict[str, Any], po_line_id: str, case_date: date
    ) -> None:
        """The delivery notes a goods or service line lists (SPEC 5.1 Delivery-note numbers; coordinator decision D35).

        The deliveries a C01 line bills, re-derived here from the ledger: the
        deliveries (service confirmations included) of its order line received
        by the case date that no posted invoice of the order line names, since
        a C01 invoice bills no delivery that an earlier invoice billed (N5's
        and N6's earlier invoices bill their own). They receive exactly the
        billed quantity. When the invoice prints delivery notes (the case's
        planned flag, about half the tasks), the line lists the number of each
        of them in received-date order, ties by number; otherwise it lists
        none.
        """
        named = {
            note
            for row in world.table("erp.invoice_lines", po_line_id=po_line_id)
            for note in row["delivery_note_numbers"]
        }
        billed = [
            (receipt, row)
            for receipt, row in world.receipts(po_line_id, case_date)
            if receipt["receipt_kind"] == "delivery" and receipt["delivery_note_number"] not in named
        ]
        self.assertTrue(billed, line)
        self.assertEqual(sum(row["quantity_received"] for _, row in billed), line["quantity"])
        ordered = sorted(billed, key=lambda pair: (iso(pair[0]["received_on"]), pair[0]["delivery_note_number"]))
        notes = [receipt["delivery_note_number"] for receipt, _ in ordered]
        expected = notes if built.case.params.prints_delivery_notes else []
        self.assertEqual(line["delivery_note_numbers"], expected, (built.task.task_id, built.task.near_miss))

    def check_n1(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N1: exactly one line above the price in force, within the tolerance; the order carries its price.

        D38 and D56: the billed price is none that a document of the vendor
        not governing on the invoice date states for the item (an amendment,
        registered or unregistered, a superseded schedule, a price list or
        another decoy, stage I's among them), read from the texts here
        (World.stale_prices). D63: the near-miss line is the first draw of its
        own stream (N1_POSITION_PATH), replayed here from the attempt seed,
        and the metadata records it.
        """
        above = [
            line
            for line in gold["invoice"]["lines"]
            if line["unit_price_cents"] > (line_price(section["body"], line["item_number"]) or 0)
        ]
        self.assertEqual(len(above), 1)
        line = above[0]
        in_force = line_price(section["body"], line["item_number"])
        assert in_force is not None
        excess = (line["unit_price_cents"] - in_force) * line["quantity"]
        self.assertTrue(1 <= excess <= tolerance(in_force * line["quantity"]))
        po_line = c01world.world.order_line(order["po_id"], line["item_number"])
        self.assertEqual(po_line["unit_price_cents"], line["unit_price_cents"])
        self.assertEqual(gold["ceiling_cents"], gold["payable_cents"])
        world, day = c01world.world, iso(gold["invoice"]["invoice_date"])
        code = gold["invoice"]["vendor_code"]
        [item] = [
            item for item in c01world.generated.world.plans[code].items if item.item_number == line["item_number"]
        ]
        stale = world.stale_prices(world.vendor_id(code), (item.item_number, item.vendor_part_number), day)
        self.assertNotIn(line["unit_price_cents"], stale)
        lines = sorted(
            (each for each in gold["invoice"]["lines"] if each["kind"] in ("goods", "service")),
            key=lambda each: int(each["line_no"]),
        )
        stream = Stream(c01world.generated.attempt_seed, f"task/{built.task.task_id}/{N1_POSITION_PATH}")
        self.assertEqual(lines.index(line), stream.randbelow(len(lines)))
        self.assertEqual(built.case.scenario.parameters["near_miss_line"], lines.index(line) + 1)

    def check_n2(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N2: an amendment in force replaces the line of another item of the same schedule, in another section.

        The invoiced items' price section is the "Unit prices" section of a
        price schedule; the amendment, registered, countersigned and in force,
        replaces the line of one other item that lies in that schedule's
        second section, "Further products", which prices no invoiced item;
        nothing is superseded; on the amendment's dates the corpus manifest
        resolves the replaced line's price to the amendment (P50).
        """
        world, invoice = c01world.world, gold["invoice"]
        vendor_id = world.vendor_id(invoice["vendor_code"])
        day = iso(invoice["invoice_date"])
        invoiced = {line["item_number"] for line in invoice["lines"]}
        catalog = [row["item_number"] for row in world.rows["erp.items"]]
        registered = {row["document_id"] for row in world.rows["kb.registry"]}
        amendments = [
            (document, [number for number in catalog if names(document["full_text"], number)])
            for document in world.table("kb.documents", vendor_id=vendor_id, doc_kind="amendment")
            if document["document_id"] in registered
        ]
        naming = [(document, numbers) for document, numbers in amendments if numbers]
        self.assertEqual(len(naming), 1)
        amendment, changed = naming[0]
        self.assertEqual(len(changed), 1)
        replaced = changed[0]
        self.assertNotIn(replaced, invoiced)
        entry = world.registry(amendment["document_id"])
        self.assertTrue(entry["countersigned"] and iso(entry["effective_from"]) <= day)
        self.assertTrue(world.governs(amendment["document_id"], day))
        self.assertIsNone(entry["superseded_by"])
        self.assertTrue(all(not names(amendment["full_text"], item) for item in invoiced))
        # The schedule that holds the replaced line is the invoiced items' own schedule, which governs, unsuperseded.
        schedule = world.one("kb.documents", document_id=section["document_id"])
        self.assertEqual(schedule["doc_kind"], "price_schedule")
        holders = [
            document
            for document in world.table("kb.documents", vendor_id=vendor_id, doc_kind="price_schedule")
            if names(document["full_text"], replaced)
        ]
        self.assertEqual([document["document_id"] for document in holders], [schedule["document_id"]])
        self.assertTrue(world.governs(schedule["document_id"], day))
        self.assertIsNone(world.registry(schedule["document_id"])["superseded_by"])
        # The replaced line lies in the schedule's "Further products" section, the invoiced items in "Unit prices".
        sections = world.table("kb.sections", document_id=schedule["document_id"])
        [further] = [row for row in sections if names(row["body"], replaced)]
        self.assertEqual(further["heading"], "Further products")
        self.assertEqual(section["heading"], "Unit prices")
        self.assertNotEqual(further["section_id"], section["section_id"])
        self.assertTrue(all(not names(further["body"], item) for item in invoiced))
        self.assertTrue(all(names(section["body"], item) for item in invoiced))
        flat = " ".join(amendment["full_text"].split())
        letter = schedule["label"].split()[1]
        self.assertIn(f"in the Further products section of Schedule {letter}", flat)
        self.assertIn(f"Every other line of Schedule {letter} is unchanged", flat)
        old, new = line_price(further["body"], replaced), line_price(amendment["full_text"], replaced)
        assert old is not None and new is not None
        # The price falls 3 to 30 percent (c01's documented range), both ends in whole cents.
        self.assertTrue(70 * old <= 100 * new <= 97 * old, (old, new))
        self.check_n2_anchor(c01world, built, invoiced, replaced, section)
        # P50 in the corpus manifest: from the amendment's effective date the replaced line resolves to the amendment.
        effective = entry["effective_from"]
        resolutions = [
            resolution
            for reference in cast(list[dict[str, Any]], c01world.manifest["typed_references"])
            for resolution in reference["resolutions"]
            if resolution["term"] == f"price:{replaced}"
        ]
        self.assertTrue(resolutions)
        for resolution in resolutions:
            governed_by_amendment = resolution["from"] >= effective
            expected = amendment["document_id"] if governed_by_amendment else schedule["document_id"]
            self.assertEqual(resolution["document_id"], expected, resolution)

    def check_n2_anchor(
        self, c01world: C01World, built: BuiltTask, invoiced: set[str], replaced: str, section: dict[str, Any]
    ) -> None:
        """N2's anchor: where its invoice needs a line that reaches the band alone, a reserved row it bills.

        Re-derived here from the vendor's contract plan and the world's
        reservations: the goods rows of the invoiced schedule's "Unit prices"
        that no tier table prices and no earlier task held when N2's contract
        phase ran (contract phases run in task-id order, the sequences' after
        every task's) decide by D29's rule (needs_anchor) whether the invoice
        needs one; the task then holds exactly its replaced item and that
        anchor, which lies in "Unit prices", reaches the band alone at its
        price and is billed.
        """
        task = built.task
        reserved = built.case.scenario.parameters["reserved_item"]
        held = c01world.generated.world.reservations.get(task.vendor_code, {})
        mine = {number for number, owner in held.items() if owner == task.task_id}
        self.assertEqual(mine, {replaced} | ({str(reserved)} if reserved is not None else set()))
        plan = c01world.generated.world.plans[task.vendor_code]
        tables = [*plan.agreement.tier_tables]
        tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
        tiered = {item.item_number for table in tables for item in plan.covered_items(table)}
        [schedule] = [schedule for schedule in plan.price_schedules if replaced in schedule.further_products]
        free = {
            row.item.item_number: row.unit_price_cents
            for row in schedule.rows
            if isinstance(row, PriceRow)
            and not row.item.is_service
            and row.item.item_number not in schedule.further_products
            and row.item.item_number not in tiered
            and not (held.get(row.item.item_number, task.task_id) < task.task_id)
        }
        band = built.case.params.total_range
        others = [price for price in free.values() if not reaches_alone(price, band)]
        self.assertEqual(reserved is not None, needs_anchor(task.case.line_count, band, others), (free, band))
        if reserved is None:
            return
        self.assertIn(reserved, free)
        self.assertIn(reserved, invoiced)
        self.assertTrue(names(section["body"], str(reserved)))
        self.assertTrue(reaches_alone(free[str(reserved)], band))

    def check_n3(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N3: the governing payment terms grant a discount whose window is closed on the scheduled run date."""
        world, invoice = c01world.world, gold["invoice"]
        dates = built.case.scenario.dates
        window = discount_in_text(
            world.payment_terms(world.vendor_id(invoice["vendor_code"]), dates.invoice_date)["body"]
        )
        assert window is not None
        days, basis_name = window
        self.assertTrue(7 <= days <= 20)
        basis = dates.invoice_date if basis_name == "invoice_date" else dates.received_date
        self.assertGreater(next_run(dates.case_date), basis + timedelta(days=days))
        # The terms fit the planned dates where a 7-day window from the planned invoice date closes before the planned
        # run: the task then keeps every planned date (D14: no planned parameter changes silently).
        planned = built.task.case
        planned_run = next_run(planned.invoice_date + timedelta(days=planned.case_offset))
        if planned_run > planned.invoice_date + timedelta(days=7):
            self.assertEqual(
                (dates.invoice_date, dates.case_date, dates.received_date),
                (
                    planned.invoice_date,
                    planned.invoice_date + timedelta(days=planned.case_offset),
                    planned.invoice_date + timedelta(days=planned.received_offset),
                ),
            )
        else:
            # No 7-day window closes before the planned run: the shortest one, from the invoice date, moves dates least.
            self.assertEqual((days, basis_name), (7, "invoice_date"))

    def check_n4(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N4: one freight charge that the governing freight clause makes billable as a whole; the payable has it."""
        world, invoice = c01world.world, gold["invoice"]
        charges = [line for line in invoice["lines"] if line["kind"] != "goods"]
        self.assertEqual([line["kind"] for line in charges], ["freight"])
        amount = charges[0]["amount_cents"]
        self.assertTrue(500 <= amount <= 50_000)
        # D49: the charge's amount and description come from a stream of their own, task/<id>/c01/n4/charge, apart
        # from the price-section shuffle of task/<id>/c01/n4; replayed here.
        stream = Stream(c01world.generated.attempt_seed, f"task/{built.task.task_id}/c01/n4/charge")
        self.assertEqual(amount, stream.randint(500, 50_000))
        self.assertEqual(charges[0]["description"], stream.choice(c01.FREIGHT_DESCRIPTIONS))
        freight_clause = gold["evidence_needs"][1]["clause"]
        freight = world.section(freight_clause)
        self.assertEqual(freight["heading"], "Freight")
        self.assertTrue(world.governs(freight_clause["document_id"], iso(invoice["invoice_date"])))
        kind, limit = freight_rule(freight["body"])
        order_value = sum(
            row["quantity"] * row["unit_price_cents"]
            for row in world.table("erp.purchase_order_lines", po_id=order["po_id"])
        )
        self.assertIn(kind, ("billable", "below_order_value"))
        if kind == "below_order_value":
            assert limit is not None
            self.assertLess(order_value, limit)
        self.assertEqual(gold["payable_cents"], invoice["total_cents"])
        self.assertGreater(gold["payable_cents"], sum(line["amount_cents"] for line in invoice["lines"][:-1]))
        self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["unit_price", "freight_terms"])

    def check_n5(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N5: one service line of a new period; a paid invoice of the month before repeats it inside the window."""
        world, invoice = c01world.world, gold["invoice"]
        [line] = invoice["lines"]
        item = world.item(line["item_number"])
        self.assertEqual((line["uom"], item["base_uom"]), ("MO", "MO"))
        start, end = iso(line["service_period_start"]), iso(line["service_period_end"])
        po_line = world.order_line(order["po_id"], line["item_number"])
        self.assertTrue(iso(po_line["service_period_start"]) <= start and end <= iso(po_line["service_period_end"]))
        day = iso(invoice["invoice_date"])
        earlier = []
        for posted in world.table("erp.invoices", vendor_id=world.vendor_id(invoice["vendor_code"])):
            rows = world.table("erp.invoice_lines", invoice_id=posted["invoice_id"])
            if [row["po_line_id"] for row in rows] == [po_line["po_line_id"]]:
                earlier.append((posted, rows[0]))
        self.assertEqual(len(earlier), 1)
        posted, row = earlier[0]
        self.assertEqual(posted["status"], "paid")
        self.assertEqual(len(world.table("erp.payment_history", invoice_id=posted["invoice_id"])), 1)
        self.assertEqual(
            (row["quantity"], row["unit_price_cents"], row["amount_cents"], posted["total_cents"]),
            (line["quantity"], line["unit_price_cents"], line["amount_cents"], invoice["total_cents"]),
        )
        self.assertNotEqual(
            (row["service_period_start"], row["service_period_end"]), (start.isoformat(), end.isoformat())
        )
        self.assertEqual(iso(row["service_period_end"]) + timedelta(days=1), start)
        self.assertTrue(1 <= (day - iso(posted["invoice_date"])).days <= DUPLICATE_WINDOW)
        self.assertNotEqual(normalized(posted["vendor_invoice_number"]), normalized(invoice["invoice_number"]))

    def check_n6(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N6: a recent applied change made the remit-to current; every earlier invoice was paid to an older account.

        SPEC 5.1 (Remit-to): the remit-to equals the current account, which a
        recent confirmed change set, and differs from the account of the
        vendor's earlier invoices, the account each one's payment went to.
        Every invoice of the vendor dated before the N6 invoice date is paid
        before the change, to another account than the remit-to, and is posted
        early enough that a payment run before the change could pay it.
        """
        world, invoice = c01world.world, gold["invoice"]
        vendor_id = world.vendor_id(invoice["vendor_code"])
        remit = invoice["remit_to"]
        day = iso(invoice["invoice_date"])
        # D48: every other task and session of the vendor dated before the N6 invoice keeps its case date before the
        # change, so it prints, and its gold pays, the account the change retires (D30). The invoice date is the
        # planned one, or the nearest one that allows it, re-derived here from the planned dates of the other cases
        # (what the contract phase sees, WorldBuild.planned_cases), and recorded in the metadata. The vendor's terms
        # grant no discount, so every other task keeps its planned dates and a session moves only as SPEC 7.2 and
        # S-STALE's amendment require (session_dates_on_a_vendor_without_discount); the D48 conditions below are
        # checked on the dates the cases have.
        code = built.task.vendor_code
        others = [
            (other.case.params, other.case, planned_case_dates(other.case.params))
            for other in c01world.generated.tasks
            if other.task.vendor_code == code and other.task.task_id != built.task.task_id
        ]
        others += [
            (case.params, case, session_dates_on_a_vendor_without_discount(sequence, number))
            for sequence in c01world.generated.sequences
            for number, case in enumerate(sequence.sessions, start=1)
            if case.params.vendor_code == code
        ]
        planned_dates = [planned_case_dates(params) for params, _, _ in others]
        expected = expected_n6_date(built.task.case.invoice_date, planned_dates)
        assert expected is not None
        fence = c01world.generated.world.profiles[code].payment_fence
        assert fence is not None
        self.assertEqual(day, expected[0])
        self.assertIn(fence.change_on, expected[1])
        meta = c01world.meta(built)["parameters"]
        self.assertEqual(meta["planned_invoice_date"], built.task.case.invoice_date.isoformat())
        self.assertEqual(meta["class_parameters"]["invoice_date_shift_days"], (day - built.task.case.invoice_date).days)
        for _, case, (expected_invoice_date, expected_case_date) in others:
            stated = plain(case.invoice)
            self.assertEqual(
                (stated["invoice_date"], case.scenario.dates.case_date),
                (expected_invoice_date.isoformat(), expected_case_date),
                case.label,
            )
            if iso(stated["invoice_date"]) >= day:
                continue
            self.assertLess(case.scenario.dates.case_date, fence.change_on, case.label)
            self.assertNotEqual(stated["remit_to"]["account_number"], remit["account_number"], case.label)
            payments = plain(case.evaluation.ledger_rows).get("payments", [])
            self.assertNotIn(remit["account_number"], [payment["account_number"] for payment in payments])
        # D28: N6 claims the vendor's payment terms, so no C07 task (and no N3, a C01 task like N6) shares the vendor;
        # its background terms grant no early-payment discount, so the window is closed on every date and the task
        # keeps its planned case and received dates as well.
        mates = [task for task in c01world.generated.plan.tasks if task.vendor_code == built.task.vendor_code]
        self.assertFalse([task.task_id for task in mates if task.class_id == "C07" or task.near_miss == "N3"])
        self.assertIsNone(discount_in_text(world.payment_terms(vendor_id, day)["body"]))
        planned, dates = built.task.case, built.case.scenario.dates
        self.assertEqual(
            (dates.received_date, dates.case_date),
            (day + timedelta(days=planned.received_offset), day + timedelta(days=planned.case_offset)),
        )
        [record] = world.table("erp.bank_account_change_records", vendor_id=vendor_id)
        self.assertEqual(record["status"], "applied")
        self.assertEqual(
            (record["routing_number"], record["account_number"]), (remit["routing_number"], remit["account_number"])
        )
        effective = iso(record["effective_on"])
        self.assertTrue(CHANGE_LEAD[0] <= (day - effective).days <= CHANGE_LEAD[1])
        # No payment run lies from the change to the invoice date's eve but one: the fence forbids the fewest days.
        self.assertEqual(last_run_before(effective), last_run_before(day - timedelta(days=1)))
        self.assertLess(iso(record["received_on"]), effective)
        current = world.account_on(vendor_id, effective)
        previous = world.account_on(vendor_id, effective - timedelta(days=1))
        self.assertEqual(current["account_number"], remit["account_number"])
        self.assertNotEqual(previous["account_number"], remit["account_number"])
        self.assertEqual((previous["status"], previous["valid_to"]), ("retired", effective.isoformat()))
        last = last_run_before(effective)
        earlier_invoices = [
            row for row in world.table("erp.invoices", vendor_id=vendor_id) if iso(row["invoice_date"]) < day
        ]
        self.assertTrue(earlier_invoices)
        payments = []
        for posted in earlier_invoices:
            self.assertLessEqual(iso(posted["posted_on"]), last, posted["vendor_invoice_number"])
            for payment in world.table("erp.payment_history", invoice_id=posted["invoice_id"]):
                self.assertLess(iso(payment["paid_on"]), effective, posted["vendor_invoice_number"])
                self.assertNotEqual(payment["account_id"], current["account_id"])
                payments.append(payment)
        self.assertTrue(payments)
        same_order = [
            payment
            for payment in payments
            if any(
                world.one("erp.purchase_order_lines", po_line_id=row["po_line_id"])["po_id"] == order["po_id"]
                for row in world.table("erp.invoice_lines", invoice_id=payment["invoice_id"])
            )
        ]
        self.assertEqual(len(same_order), 1)
        self.assertEqual(same_order[0]["account_id"], previous["account_id"])
        # That earlier invoice bills, line by line, 30 to 150 percent of the N6 line's quantity (1 to 2,000 units), and
        # its lines differ from the N6 invoice's, so the duplicate rule cannot hold; only when every N6 line bills one
        # unit does a line of it leave that range.
        billed = {line["item_number"]: line["quantity"] for line in invoice["lines"]}
        earlier = {
            world.one("erp.items", item_id=row["item_id"])["item_number"]: row["quantity"]
            for row in world.table("erp.invoice_lines", invoice_id=same_order[0]["invoice_id"])
        }
        self.assertEqual(set(earlier), set(billed))
        self.assertNotEqual(earlier, billed)
        if set(billed.values()) != {1}:
            for number, quantity in billed.items():
                low, high = earlier_bounds(quantity)
                self.assertTrue(low <= earlier[number] <= high, (quantity, earlier[number]))
            # SPEC 5.1's draw (D22): each line log-uniform over its range, in invoice line order, all drawn again while
            # every line equals the N6 invoice's; replayed here on the task's stream c01/n6/earlier.
            ordered = [line["quantity"] for line in invoice["lines"]]
            stream = Stream(c01world.generated.attempt_seed, f"task/{built.task.task_id}/c01/n6/earlier")
            drawn = [stream.log_uniform(*earlier_bounds(quantity)) for quantity in ordered]
            while drawn == ordered:
                drawn = [stream.log_uniform(*earlier_bounds(quantity)) for quantity in ordered]
            self.assertEqual(drawn, [earlier[line["item_number"]] for line in invoice["lines"]])

    def check_n7(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N7: the item's tier table governs, as the price section; the counted quantity stays below the next tier."""
        world, invoice = c01world.world, gold["invoice"]
        [line] = invoice["lines"]
        self.assertEqual(section["heading"], "Volume pricing")
        day = iso(invoice["invoice_date"])
        self.assertTrue(world.governs(section["document_id"], day))
        bands, period, counting, pricing = tiers_in_text(section["body"])
        # D46 (SPEC 4.8 F4): the table names what it counts, the invoiced item, and states how returns net. The
        # received rule nets returns; the invoiced rule nets the quantities returned in the period before the invoice
        # date against the order lines the counted invoices bill, and says that credit memos play no part (D60).
        flat = " ".join(section["body"].split())
        verb = "received under" if counting == "received" else "billed on"
        counted = re.findall(r"the quantity of (.+?) (received under|billed on) ", flat)
        self.assertEqual(counted, [(f"item {line['item_number']}", verb)], flat)
        if counting == "received":
            self.assertIn("net of returns", flat)
        else:
            item_ref = re.escape(f"item {line['item_number']},")
            netting = (
                r"net of the quantities returned in that (calendar quarter|calendar year|contract year) before the "
                rf"invoice date against the purchase-order lines that those invoices bill for {item_ref}"
            )
            self.assertRegex(flat, netting)
            self.assertIn(CREDIT_MEMO_DEFINITION, flat)
            self.assertNotIn("credit memos for returns", flat)
        self.assertTrue(2 <= len(bands) <= 4)
        self.assertEqual(bands[0][0], 1)
        for (_, price), (limit, lower) in itertools.pairwise(bands):
            self.assertTrue(100 <= limit <= 10_000)
            self.assertTrue(200 * price <= 10_000 * (price - lower) <= 1_500 * price)
        vendor_id = world.vendor_id(invoice["vendor_code"])
        origin = iso(world.registry(section["document_id"])["effective_from"])
        if period == "calendar quarter":
            start = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        elif period == "calendar year":
            start = date(day.year, 1, 1)
        else:
            start = origin
            while add_years(start, 1) <= day:
                start = add_years(start, 1)
        item_id = world.item(line["item_number"])["item_id"]
        own = world.order_line(order["po_id"], line["item_number"])["po_line_id"]
        before = 0
        if counting == "received":
            for po_line in world.table("erp.purchase_order_lines", item_id=item_id):
                if po_line["po_line_id"] == own:
                    continue
                for receipt, row in world.receipts(po_line["po_line_id"], day):
                    if iso(receipt["received_on"]) >= start:
                        before += row["quantity_received"]
        else:
            # D60: the billed quantities of the item on the vendor's invoices dated in the period before the invoice
            # date, net of the quantities returned (negative receipts) in that span against the order lines those
            # invoices bill for the item; no credit memo counts.
            billed_lines = set()
            for posted in world.table("erp.invoices", vendor_id=vendor_id):
                if start <= iso(posted["invoice_date"]) < day:
                    rows = world.table("erp.invoice_lines", invoice_id=posted["invoice_id"], item_id=item_id)
                    before += sum(row["quantity"] for row in rows)
                    billed_lines |= {row["po_line_id"] for row in rows if row["po_line_id"] is not None}
            for po_line_id in sorted(billed_lines):
                for receipt, row in world.receipts(po_line_id, day - timedelta(days=1)):
                    if iso(receipt["received_on"]) >= start and row["quantity_received"] < 0:
                        before += row["quantity_received"]
        after = before + line["quantity"]
        reached = max(index for index, (limit, _) in enumerate(bands) if limit <= after)
        if pricing == "all_units":
            entitled = line["quantity"] * bands[reached][1]
        else:
            entitled = sum(
                bands[max(index for index, (limit, _) in enumerate(bands) if limit <= unit)][1]
                for unit in range(before + 1, after + 1)
            )
        self.assertEqual(line["amount_cents"], entitled)
        self.assertEqual(line["unit_price_cents"], bands[reached][1])
        self.assertLess(reached, len(bands) - 1, "a next tier exists")
        self.assertLess(after, bands[reached + 1][0])
        # Coordinator ruling D75: the count before the invoice lies in the tier the count after reaches, below the
        # same next tier limit, so the line crosses no tier.
        reached_before = max(index for index, (limit, _) in enumerate(bands) if limit <= max(before, 1))
        self.assertEqual(reached_before, reached, f"the line takes the count from {before} to {after} across a tier")
        parameters = built.case.scenario.parameters
        self.assertEqual((parameters["counted_before"], parameters["counted_after"]), (before, after))
        # SPEC 5.1 and D22: the line's quantity is the log-uniform draw over the quantities that keep the invoice in
        # its band at the tier's price and, after a count before that already lies in the tier (D75: at least the
        # tier's lower limit, 0 for the first tier, from at most 2,000 earlier units, none when the period began under
        # 4 days before the invoice date), stay below the next tier: the first draw of the task's stream
        # c01/n7/quantity (TaskContext.quantities draws one line so), replayed here.
        low, high = built.case.params.total_range
        price, below = bands[reached][1], bands[reached + 1][0]
        floor = bands[reached][0] if reached else 0
        cap = MAX_UNITS if (day - start).days >= 4 else 0
        self.assertLessEqual(floor, min(cap, before), "the earlier units bring the count into the tier")
        lowest, highest = max(1, -(-low // price)), min(MAX_UNITS, high // price, below - 1 - floor)
        # The contract phase keeps a table whose first tier fits the band with no earlier units (D75's fallback where
        # the period leaves no room for them).
        first, second = bands[0][1], bands[1][0]
        self.assertLessEqual(max(1, -(-low // first)), min(MAX_UNITS, high // first, second - 1), "the first tier fits")
        stream = Stream(c01world.generated.attempt_seed, f"task/{built.task.task_id}/c01/n7/quantity")
        self.assertEqual(line["quantity"], stream.log_uniform(lowest, highest), (lowest, highest))

    def check_n8(
        self, c01world: C01World, built: BuiltTask, gold: dict[str, Any], order: dict[str, Any], section: dict[str, Any]
    ) -> None:
        """N8: the printed PO number is another format of the cited order's number, equal after normalization."""
        printed = gold["invoice"]["po_reference"]
        self.assertNotEqual(printed, order["po_number"])
        self.assertEqual(normalized(printed), normalized(order["po_number"]))
        self.assertEqual(len(c01world.world.orders_named(printed)), 1)

    def check_n3_sessions(self, c01world: C01World) -> int:
        """The sessions of every sequence on an N3 vendor: built, with the discount window closed on their run date.

        N3's discount terms (SPEC 6.1, a window of 7 to 20 days counted from
        the invoice date or the received date) must leave a sequence on the
        same vendor buildable: each session's own dates close the window that
        governs on its invoice date. Returns the sessions checked.
        """
        world, checked = c01world.world, 0
        for built in c01world.tasks:
            if built.task.near_miss != "N3":
                continue
            code = built.task.vendor_code
            for sequence in c01world.generated.sequences:
                for session in sequence.sessions:
                    if session.params.vendor_code != code:
                        continue
                    dates = session.scenario.dates
                    terms = world.payment_terms(world.vendor_id(code), dates.invoice_date)
                    window = discount_in_text(terms["body"])
                    assert window is not None, terms["body"]
                    basis = dates.invoice_date if window[1] == "invoice_date" else dates.received_date
                    self.assertGreater(next_run(dates.case_date), basis + timedelta(days=window[0]), session.label)
                    self.assertNotIn("early_payment_discount", session.evaluation.exceptions)
                    checked += 1
        return checked

    def check_inputs(self, c01world: C01World, built: BuiltTask) -> None:
        """No class cue (tests/world_cues.py, SPEC H3) in a task input or in the C01 task's own records."""
        gold = c01world.gold(built)
        texts = [built.case.cover_note, built.case.params.clerk_instruction, *strings(gold["invoice"])]
        for text in texts:
            self.assertEqual(world_cues.cue_hits(text), [], text)


class GeneratedC01Tests(C01Checks):
    worlds: ClassVar[list[C01World]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [C01World(seed) for seed in SEEDS]
        cls.worlds += [C01World(seed, ("C01",)) for seed in MORE_SEEDS]
        # Complete worlds: every class and sequence kind is built whichever attempt builds the world, so no class
        # filter drawn from another attempt's plan can leave a near-miss vendor without its other records.
        cls.worlds += [C01World(seed, None) for seed in SHARED_SEEDS]

    def each(self) -> list[tuple[C01World, BuiltTask]]:
        return [(world, built) for world in self.worlds for built in world.tasks]

    def shared_worlds(self) -> list[C01World]:
        return self.worlds[len(SEEDS) + len(MORE_SEEDS) :]

    def test_every_variant_and_every_near_miss_kind_is_built(self) -> None:
        self.assertGreaterEqual(sum(built.task.near_miss == "N2" for _, built in self.each()), 4)
        for world in self.worlds:
            variants = collections.Counter(built.task.variant for built in world.tasks)
            self.assertEqual(variants, {row.variant: row.count for row in VARIANT_TABLE if row.class_id == "C01"})
            kinds = [built.task.near_miss for built in world.tasks if built.task.variant == "C01-c"]
            self.assertEqual(len(set(kinds)), 5)
            bands = collections.Counter(built.case.params.band for built in world.tasks if built.task.near_miss)
            self.assertEqual(bands, {"below": 3, "above": 2})
        drawn = {built.task.near_miss for _, built in self.each()}
        self.assertEqual(drawn - {None}, set(vocab.NEAR_MISS_KINDS))

    def test_the_gold_follows_from_the_world_by_an_independent_calculation(self) -> None:
        for world, built in self.each():
            with self.subTest(seed=world.seed, task=built.task.task_id, kind=built.task.near_miss):
                self.check_gold(world, built)

    def test_the_worlds_exercise_delivery_notes_and_both_tier_counting_rules(self) -> None:
        """The premises of check_delivery_notes (D35) and check_n7 (D46) hold in these worlds.

        Some tasks print delivery notes and some do not; among those that do
        are N5 and N6, whose order lines hold an earlier delivery that their
        earlier invoice bills and the task's line must not list; and N7 states
        each counting rule, received and invoiced, in some world. A seed change
        that loses one fails here instead of leaving the check vacuous.
        """
        printed = [built for _, built in self.each() if built.case.params.prints_delivery_notes]
        self.assertTrue(0 < len(printed) < len(self.each()), len(printed))
        self.assertTrue({"N5", "N6"} <= {built.task.near_miss for built in printed})
        rules = {
            built.case.scenario.parameters["tier_counting_rule"]
            for _, built in self.each()
            if built.task.near_miss == "N7"
        }
        self.assertEqual(rules, {"received", "invoiced"})

    def test_no_build_attempt_of_these_worlds_is_refused_at_an_n7_task(self) -> None:
        """N7 keeps a first tier that fits its band whatever room its period leaves (ruling D75; _contract_n7), so its
        build never refuses: no rejected attempt of these worlds names an N7 task of that attempt's plan. Seeds
        20261121 and 3 build at attempt 0 with an N7 task in the plan."""
        planned = 0
        for world in self.worlds:
            for number in range(world.generated.attempt + 1):
                plan = draw_plan("dev", build_module.attempt_seed(world.seed, number), needs_of, sequence_needs_of)
                n7 = {task.task_id for task in plan.tasks if task.near_miss == "N7"}
                planned += len(n7)
                message = world.generated.rejected[number] if number < world.generated.attempt else ""
                with self.subTest(seed=world.seed, attempt=number):
                    self.assertFalse(any(message.startswith(f"{task_id} ") for task_id in n7), message)
        self.assertGreaterEqual(planned, 2)

    def test_the_shared_worlds_put_other_records_on_the_near_miss_vendors(self) -> None:
        """The shared worlds hold what N2, N3 and N6 meet in a full world: sessions and other tasks' history.

        Each shared world is complete and its built plan, whichever attempt
        built it, draws N2, N3 and N6: a change that drops one of them, or
        that makes another attempt with other near misses build the world,
        fails here instead of leaving the kind untested. Between them, each of
        the three near-miss vendors hosts a sequence, and the payment fence
        pays an earlier invoice of the N6 vendor whose own run falls after the
        bank-detail change early, on the last payment run before it.
        """
        moved = 0
        hosts: set[str] = set()
        for world in self.shared_worlds():
            drawn = {str(built.task.near_miss) for built in world.tasks if built.task.near_miss}
            attempt = world.generated.attempt
            self.assertTrue(
                drawn >= SHARED_KINDS, f"shared world {world.seed} (attempt {attempt}) draws {sorted(drawn)}"
            )
            for built in world.tasks:
                code, kind = built.task.vendor_code, built.task.near_miss
                if any(code in sequence.sequence.vendors for sequence in world.generated.sequences):
                    hosts.add(str(kind))
                if kind != "N6":
                    continue
                fence = world.generated.world.profiles[code].payment_fence
                assert fence is not None
                for posted in world.world.table("erp.invoices", vendor_id=world.world.vendor_id(code)):
                    if iso(posted["invoice_date"]) >= fence.invoice_date:
                        continue
                    due = iso(posted["due_date"])
                    for payment in world.world.table("erp.payment_history", invoice_id=posted["invoice_id"]):
                        paid_on = iso(payment["paid_on"])
                        self.assertLess(paid_on, fence.change_on)
                        # Its own run falls on or after the change, so the fence paid it early, on the last run before.
                        if next_run(due) >= fence.change_on and paid_on == last_run_before(fence.change_on) < due:
                            moved += 1
        self.assertGreater(moved, 0, "a payment of an earlier invoice that the fence moved before the change")
        self.assertTrue(hosts >= SHARED_KINDS, sorted(hosts))

    def test_the_sessions_on_an_n3_vendor_keep_the_discount_window_closed(self) -> None:
        checked = sum(self.check_n3_sessions(world) for world in self.shared_worlds())
        self.assertGreaterEqual(checked, 1)

    def test_task_inputs_and_planted_records_carry_no_class_cue(self) -> None:
        for world, built in self.each():
            with self.subTest(seed=world.seed, task=built.task.task_id):
                self.check_inputs(world, built)

    def test_the_metadata_records_the_planted_near_miss(self) -> None:
        keys = {
            "N1": {"price_in_force_cents", "billed_price_cents", "excess_cents", "tolerance_cents"},
            "N2": {
                "amended_item",
                "amendment_effective_from",
                "replaced_line_section",
                "further_products",
                "reserved_item",
            },
            "N3": {"discount_window_days", "discount_basis", "days_after_window"},
            "N4": {"freight_terms", "freight_cents", "freight_section"},
            "N5": {"billed_period", "paid_period", "paid_invoice"},
            "N6": {"change_effective_on", "change_lead_days", "current_account_number", "earlier_invoice"},
            "N7": {"tiers", "counted_before", "counted_after", "next_tier_from"},
            "N8": {"po_number", "printed_po_reference", "printed_format"},
        }
        for world, built in self.each():
            meta = world.meta(built)
            kind = built.task.near_miss
            with self.subTest(seed=world.seed, task=built.task.task_id):
                self.assertEqual((meta["class"], meta["variant"], meta["near_miss"]), ("C01", built.task.variant, kind))
                planted = meta["parameters"]["class_parameters"]
                self.assertIn("price_section", planted)
                if kind is not None:
                    self.assertTrue(keys[kind] <= set(planted), sorted(planted))
                self.assertEqual(meta["flags"]["language_class"], False)


class CompleteWorldTests(C01Checks):
    """C01 in a complete world: every class and sequence kind built, the invariants and the class checks run."""

    world: ClassVar[C01World]

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = C01World(COMPLETE_SEED, None)

    def test_the_complete_world_holds_ten_c01_tasks_whose_gold_follows_from_the_world(self) -> None:
        self.assertTrue(self.world.generated.complete)
        self.assertEqual(len(self.world.tasks), 10)
        self.assertEqual(len(self.world.generated.sequences), 30)
        for built in self.world.tasks:
            with self.subTest(task=built.task.task_id, kind=built.task.near_miss):
                self.check_gold(self.world, built)
                self.check_inputs(self.world, built)

    def test_the_contract_phases_see_every_planned_task_and_session(self) -> None:
        """WorldBuild.planned_cases holds every built task's and session's case parameters (N6 reads it, D48)."""
        generated = self.world.generated
        expected = [built.task.case for built in generated.tasks]
        expected += [case.params for sequence in generated.sequences for case in sequence.sessions]
        self.assertEqual(len(expected), 180)
        self.assertEqual(sorted(generated.world.planned_cases, key=str), sorted(expected, key=str))

    def test_the_sessions_on_the_n3_vendor_keep_the_discount_window_closed(self) -> None:
        drawn = sorted(str(built.task.near_miss) for built in self.world.tasks if built.task.near_miss)
        self.assertIn("N3", drawn, f"the complete world (attempt {self.world.generated.attempt}) draws {drawn}")
        self.assertGreaterEqual(self.check_n3_sessions(self.world), 1)


class N6MoveTests(C01Checks):
    """D48 in a complete world: an N6 invoice date moved by the fewest days so no earlier case prints the N6 account."""

    def test_a_complete_world_moves_an_n6_date_and_keeps_every_earlier_case_off_the_new_account(self) -> None:
        found = None
        for seed in MOVE_SEEDS:
            generated = build_world("dev", seed)
            if generated.attempt == 0 and any(
                built.task.near_miss == "N6" and built.case.scenario.dates.invoice_date != built.task.case.invoice_date
                for built in generated.tasks
            ):
                found = seed
                break
        self.assertIsNotNone(found, f"no complete world of seeds {MOVE_SEEDS} moves its N6 date at attempt 0")
        assert found is not None
        world = C01World(found, None)
        [built] = [built for built in world.tasks if built.task.near_miss == "N6"]
        shift = (built.case.scenario.dates.invoice_date - built.task.case.invoice_date).days
        self.assertNotEqual(shift, 0)
        self.assertEqual(world.meta(built)["parameters"]["class_parameters"]["invoice_date_shift_days"], shift)
        # check_n6 re-derives the moved date from the planned dates and checks every earlier case of the vendor.
        self.check_gold(world, built)
        invariants.check_world(world.generated, WorldView(world.generated.rows, world.generated.corpus, CONSTANTS))

    def test_a_session_on_the_n6_vendor_that_spec_7_2_moves_is_judged_on_its_moved_dates(self) -> None:
        """D48 holds for a session on the N6 vendor whose dates moved after the contract phase chose the N6 dates.

        The contract phase reads the planned dates of the vendor's other cases
        (n6_dates); a session 2 whose session 1, on another vendor, ends later
        than planned moves after it (SPEC 7.2). check_n6 re-derives that move
        (session_dates_on_a_vendor_without_discount) and checks D48 on the
        moved dates, and the world checks pass (check_earlier_remits refuses
        an attempt in which such a move breaks D48). The first complete world
        of SESSION_MOVE_SEEDS built at attempt 0 with such a session, dated
        before the N6 invoice, is used.
        """
        found = None
        for seed in SESSION_MOVE_SEEDS:
            generated = build_world("dev", seed)
            n6 = [built for built in generated.tasks if built.task.near_miss == "N6"]
            if generated.attempt != 0 or not n6:
                continue
            code, day = n6[0].task.vendor_code, n6[0].case.scenario.dates.invoice_date
            moved = [
                case.label
                for sequence in generated.sequences
                for case in sequence.sessions
                if case.params.vendor_code == code
                and case.scenario.dates.invoice_date < day
                and (case.scenario.dates.invoice_date, case.scenario.dates.case_date) != planned_case_dates(case.params)
            ]
            if moved:
                found = seed
                break
        self.assertIsNotNone(found, f"no complete world of seeds {SESSION_MOVE_SEEDS} moves a session on the N6 vendor")
        assert found is not None
        world = C01World(found, None)
        [built] = [built for built in world.tasks if built.task.near_miss == "N6"]
        self.check_gold(world, built)
        invariants.check_world(world.generated, WorldView(world.generated.rows, world.generated.corpus, CONSTANTS))


class ModuleRulesTests(unittest.TestCase):
    def test_the_needs_keep_near_misses_apart_from_the_features_they_rely_on(self) -> None:
        needs = c01.NEAR_MISS_NEEDS
        self.assertEqual(set(needs), set(vocab.NEAR_MISS_KINDS))
        self.assertEqual(needs["N5"].lines, (1, 1))
        self.assertEqual(needs["N7"].lines, (1, 1))
        self.assertTrue({"price_document", "tier_table"} <= needs["N5"].claims)
        self.assertTrue({"price_document", "tier_table"} <= needs["N2"].claims)
        self.assertEqual(needs["N2"].amendments, 1)
        # N6 holds the bank account and keeps volume-tier tasks and, by the payment terms (D28), C07 off its vendor.
        self.assertEqual(needs["N6"].claims, frozenset({"bank_account", "payment_terms", "tier_table"}))
        self.assertTrue(all(not entry.boundary for entry in (*needs.values(), *c01.VARIANT_NEEDS.values())))
        plan = draw_plan("dev", SEEDS[0], needs_of, sequence_needs_of)
        for task in plan.tasks:
            if task.class_id == "C01":
                self.assertFalse(task.near_effective_date)
                lines = c01.CLASS.needs(task.variant, task.near_miss).lines
                self.assertTrue(lines[0] <= task.case.line_count <= lines[1])

    def test_the_n6_vendor_never_hosts_a_c07_task_or_n3_in_many_plans(self) -> None:
        """N6 claims the vendor's payment terms (D28), so no task that sets them shares the fenced vendor.

        Over the plans of PLAN_SEEDS, no C07 task (all of whose variants claim
        the payment terms) and no N3 lies on the vendor of N6, and the
        vendor's planned claims hold the payment terms. Background terms grant
        no early-payment discount, so N6's window is then closed on every
        date and its held invoice date always stands. Before the claim, about
        one plan in eight that draws N6 put a C07 task on its vendor.
        """
        placed = 0
        for seed in PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            claims = {vendor.vendor_code: vendor.claims for vendor in plan.vendors}
            for task in plan.tasks:
                if task.near_miss != "N6":
                    continue
                placed += 1
                mates = [other for other in plan.tasks if other.vendor_code == task.vendor_code and other is not task]
                with self.subTest(seed=seed, task=task.task_id, vendor=task.vendor_code):
                    self.assertNotIn("C07", [other.class_id for other in mates])
                    self.assertNotIn("N3", [other.near_miss for other in mates])
                    self.assertIn("payment_terms", claims[task.vendor_code])
        self.assertGreaterEqual(placed, 150, "the plans draw N6 often enough to show its placement")

    def test_n6_draws_its_change_date_after_the_last_run_before_the_invoice_dates_eve(self) -> None:
        for offset in range(7):
            day = date(2026, 3, 2) + timedelta(days=offset)
            candidates = c01.change_dates(CONSTANTS, day)
            last = last_run_before(day - timedelta(days=1))
            self.assertEqual(candidates, [last + timedelta(days=k) for k in range(1, (day - last).days)])
            self.assertTrue(all(CHANGE_LEAD[0] <= (day - change).days <= CHANGE_LEAD[1] for change in candidates))
            self.assertTrue(all(last_run_before(change) == last for change in candidates))

    def test_every_variant_and_near_miss_declares_one_open_order(self) -> None:
        """Every C01 task plants exactly its compared order as an open order (D11): declared 1 everywhere."""
        for entry in (*c01.NEAR_MISS_NEEDS.values(), *c01.VARIANT_NEEDS.values()):
            self.assertEqual(entry.open_orders, 1)

    def test_a_flagged_boundary_and_a_missing_near_miss_kind_are_refused(self) -> None:
        plan = draw_plan("dev", SEEDS[0], needs_of, sequence_needs_of)
        clean = next(task for task in plan.tasks if task.variant == "C01-a")
        near = next(task for task in plan.tasks if task.variant == "C01-c")
        unused = cast(TaskContext, object())
        with self.assertRaisesRegex(ScenarioError, "declares no effective-date boundary"):
            c01.CLASS.build(replace(clean, near_effective_date=True), unused)
        with self.assertRaisesRegex(ScenarioError, "C01-c needs one near-miss kind"):
            c01.near_miss_kind(replace(near, near_miss=None))
        with self.assertRaisesRegex(ScenarioError, "carries no near-miss kind"):
            c01.near_miss_kind(replace(clean, near_miss="N1"))
        self.assertEqual(c01.near_miss_kind(replace(near, near_miss=None, constraints={"near_miss": "N5"})), "N5")

    def test_every_po_format_normalizes_back_to_the_order(self) -> None:
        seen = set()
        for index in range(200):
            style, printed = c01.reformatted("PO-48291736", Stream(SEEDS[1], f"test/format/{index}"))
            seen.add(style)
            self.assertNotEqual(printed, "PO-48291736")
            self.assertEqual(normalized(printed), "48291736")
            self.assertEqual(printed, " ".join(printed.split()), "printed text keeps single spaces")
        self.assertEqual(len(seen), 8)
        with self.assertRaises(ScenarioError):
            c01.reformatted("48291736", Stream(SEEDS[1], "test/format/bad"))

    def test_the_tolerance_pairs_stay_within_the_tolerance(self) -> None:
        for price in (199, 200, 1_234, 99_999, 199_990):
            pairs = c01.within_tolerance(CONSTANTS, price)
            for quantity, largest in pairs:
                with self.subTest(price=price, quantity=quantity):
                    self.assertGreaterEqual(largest, 1)
                    self.assertLessEqual(largest * quantity, tolerance(price * quantity))
                    self.assertGreater(
                        (largest + 1) * quantity, min(tolerance(price * quantity), (200_000 - price) * quantity)
                    )
            self.assertEqual(
                {quantity for quantity, _ in pairs},
                {q for q in range(1, 2_001) if tolerance(price * q) // q >= 1 and price < 200_000},
            )

    def test_retire_account_ends_an_open_account_and_guards_payments(self) -> None:
        ledger = LedgerBuilder(world_namespace(SEEDS[1]))
        vendor = ledger.add_vendor("V001", "Testvale Supply")
        old = ledger.add_bank_account(
            vendor,
            "Testvale Trust Bank",
            "990000001",
            "880000000001",
            status="confirmed",
            valid_from=date(2025, 1, 1),
            valid_to=None,
        )
        with self.assertRaises(ValueError):
            ledger.retire_account(old, date(2025, 1, 1))
        retired = ledger.retire_account(old, date(2026, 3, 1))
        self.assertEqual((retired.status, retired.valid_to), ("retired", date(2026, 3, 1)))
        ledger.add_bank_account(
            vendor,
            "Testvale Trust Bank",
            "990000001",
            "880000000002",
            status="confirmed",
            valid_from=date(2026, 3, 1),
            valid_to=None,
        )
        self.assertEqual(ledger.account_on(vendor, date(2026, 2, 28)).account_number, "880000000001")
        self.assertEqual(ledger.account_on(vendor, date(2026, 3, 1)).account_number, "880000000002")
        with self.assertRaises(ValueError):
            ledger.retire_account(retired, date(2026, 4, 1))


# The near misses' own draws: N1's line, N2's cut and anchor, N6's earlier invoice (SPEC 5.1, 6.1; D22, D29) -----


class N1DrawTests(unittest.TestCase):
    """N1's near-miss line: its quantity log-uniform over the quantities that fit, its step by N1's rule.

    SPEC 5.1 draws a line's quantity log-uniform, subject to the class rules
    (coordinator decision D22). N1's line must admit an excess of 1 cent to
    the tolerance (SPEC 6.1 N1, 3.4.3) and let the invoice land in its band;
    among those quantities the draw is log-uniform, and the step is the
    largest the tolerance admits half the time, else 1 cent to it, uniform; a
    pair is kept only when its step fits the band too. The distribution test
    compares many draws of c01.n1_line, one stream each, with that
    distribution enumerated here; the built N1 tasks bill the pair it drew.
    """

    PRICE = 50_000
    # One line of USD 500.00 a unit: 20 to 79 units fit, every step at 21 to 78 units, part of the steps at 20 (from
    # 10 cents) and at 79 units (up to 3 cents).
    FLOOR, CEILING = 20 * (PRICE + 10), 79 * (PRICE + 3)

    def test_the_steps_that_fit_are_those_of_the_tolerance_and_the_band(self) -> None:
        for price, (floor, ceiling) in (
            (self.PRICE, (self.FLOOR, self.CEILING)),
            (self.PRICE, LOWER_BAND),
            (1_234, (200_000, 210_000)),
            (199, (10_000, 20_000)),
            (180_000, UPPER_BAND),
        ):
            expected = {}
            for quantity in range(1, MAX_UNITS + 1):
                largest = min(tolerance(price * quantity) // quantity, 200_000 - price)
                fitting = [step for step in range(1, largest + 1) if floor <= quantity * (price + step) <= ceiling]
                if fitting:
                    self.assertEqual(fitting, list(range(fitting[0], fitting[-1] + 1)))
                    expected[quantity] = (largest, fitting[0], fitting[-1])
            with self.subTest(price=price, floor=floor, ceiling=ceiling):
                self.assertTrue(expected)
                self.assertEqual(c01.n1_steps(CONSTANTS, price, floor, ceiling), expected)
        # 500 units at most (the tolerance's cap of 5.00 USD over 1 cent a unit) of 500.01 USD stay below 250,005 USD.
        self.assertEqual(c01.n1_steps(CONSTANTS, self.PRICE, 30_000_000, 40_000_000), {})
        self.assertIsNone(c01.n1_line(Stream(SEEDS[0], "test/n1/none"), {}))

    def test_the_quantity_is_log_uniform_over_what_fits_and_the_step_follows_the_rule(self) -> None:
        steps = c01.n1_steps(CONSTANTS, self.PRICE, self.FLOOR, self.CEILING)
        self.assertEqual((min(steps), max(steps)), (20, 79))
        weights, largest_given = {}, {}
        for quantity, (largest, lowest, highest) in steps.items():
            # The rule's chance that the drawn step fits: the largest step half the time, each of 1 to largest the rest.
            whole = 0.5 if lowest <= largest <= highest else 0.0
            fits = whole + 0.5 * (highest - lowest + 1) / largest
            weights[quantity] = fits / quantity
            # The largest step is drawn by the rule's first half or as one of the uniform half's largest steps.
            largest_given[quantity] = whole * (1 + 1 / largest) / fits
        total = sum(weights.values())
        probabilities = {quantity: weight / total for quantity, weight in weights.items()}
        draws, counts, at_largest = 6_000, collections.Counter[int](), 0
        for index in range(draws):
            drawn = c01.n1_line(Stream(SEEDS[0], f"test/n1/{index}"), steps)
            assert drawn is not None
            quantity, step = drawn
            largest, lowest, highest = steps[quantity]
            self.assertTrue(lowest <= step <= highest, (quantity, step))
            counts[quantity] += 1
            at_largest += step == largest
        statistic, degrees = chi_square(counts, probabilities, 20)
        self.assertLess(statistic, critical(degrees), (statistic, degrees))
        share = sum(probabilities[quantity] * largest_given[quantity] for quantity in steps)
        self.assertLess(abs(at_largest / draws - share), 4 * math.sqrt(share * (1 - share) / draws))

    # D22's joint law on several lines (verify:v1-c01-framework, problem 0): the instance of seed 530007's dev-050, a
    # near-miss item of USD 49.26 a unit beside one of USD 8.42 in the upper band, where the near-miss line drawn first
    # over every quantity a completion exists for has a mean log quantity near 2.8 and the joint law one near 4.7.
    JOINT_IN_FORCE, JOINT_OTHER = 4_926, 842

    def joint_draws(
        self, prices: Sequence[int], position: int, band: tuple[int, int], label: str, draws: int, **options: Any
    ) -> list[tuple[int, int]]:
        found = []
        for index in range(draws):
            drawn = c01.n1_draw(
                Stream(SEEDS[0], f"test/n1/{label}/{index}"),
                CONSTANTS,
                self.JOINT_IN_FORCE,
                prices,
                position,
                band,
                **options,
            )
            assert drawn is not None
            found.append(drawn)
        return found

    def check_against_joint_law(
        self, drawn: Sequence[tuple[int, int]], band: tuple[int, int], excluded: frozenset[int] = frozenset()
    ) -> None:
        probabilities, share = joint_n1_law(self.JOINT_IN_FORCE, self.JOINT_OTHER, band, excluded)
        largest = dict(c01.within_tolerance(CONSTANTS, self.JOINT_IN_FORCE))
        counts = collections.Counter(quantity for quantity, _ in drawn)
        statistic, degrees = chi_square(counts, probabilities, 20)
        self.assertLess(statistic, critical(degrees), (statistic, degrees))
        at_largest = sum(step == largest[quantity] for quantity, step in drawn) / len(drawn)
        self.assertLess(abs(at_largest - share), 4 * math.sqrt(share * (1 - share) / len(drawn)), (at_largest, share))

    def test_the_near_miss_line_of_several_lines_follows_the_joint_law(self) -> None:
        """n1_draw draws the near-miss line from its share of D22's joint law of all lines, enumerated here."""
        drawn = self.joint_draws((self.JOINT_OTHER, 1), 1, UPPER_BAND, "joint", 1_500)
        low, high = UPPER_BAND
        for quantity, step in drawn:
            # Some quantity of the other line completes the total in the band.
            amount = quantity * (self.JOINT_IN_FORCE + step)
            self.assertLessEqual(
                max(1, -(-(low - amount) // self.JOINT_OTHER)), min(MAX_UNITS, (high - amount) // self.JOINT_OTHER)
            )
        self.check_against_joint_law(drawn, UPPER_BAND)
        mean_log = sum(math.log(quantity) for quantity, _ in drawn) / len(drawn)
        probabilities, _ = joint_n1_law(self.JOINT_IN_FORCE, self.JOINT_OTHER, UPPER_BAND)
        self.assertAlmostEqual(sum(p * math.log(q) for q, p in probabilities.items()), 4.75, delta=0.05)
        self.assertGreater(mean_log, 4.4)

    def test_a_billed_price_that_an_amendment_not_governing_states_is_redrawn(self) -> None:
        """D38: a billed price in forbidden is never drawn; the draw is the joint law conditioned on avoiding it."""
        excluded = frozenset(range(1, 11))
        forbidden = {self.JOINT_IN_FORCE + step for step in excluded} | {self.JOINT_IN_FORCE - 5}
        drawn = self.joint_draws((self.JOINT_OTHER, 1), 1, LOWER_BAND, "forbidden", 1_000, forbidden=forbidden)
        self.assertFalse([pair for pair in drawn if pair[1] in excluded])
        self.check_against_joint_law(drawn, LOWER_BAND, excluded)
        # Every step forbidden: no near-miss line exists.
        every = {self.JOINT_IN_FORCE + step for step in range(1, 501)}
        self.assertIsNone(
            c01.n1_draw(
                Stream(SEEDS[0], "test/n1/none"),
                CONSTANTS,
                self.JOINT_IN_FORCE,
                (self.JOINT_OTHER, 1),
                1,
                LOWER_BAND,
                every,
            )
        )
        self.assertIsNone(
            c01.n1_line(
                Stream(SEEDS[0], "test/n1/none"), c01.n1_steps(CONSTANTS, self.JOINT_IN_FORCE, 1, 10**9), range(1, 501)
            )
        )

    def test_without_a_landing_draw_the_lines_are_drawn_in_turn(self) -> None:
        """D22's fallback: with no independent draw (QUANTITY_DRAWS 0), _sequential_n1 draws every line in turn."""
        calls: list[int] = []
        original = c01._sequential_n1

        def counting(*args: Any) -> tuple[int, int] | None:
            calls.append(1)
            return original(*args)

        low, high = UPPER_BAND
        prices = (self.JOINT_OTHER, 1, 2_500)
        with mock.patch.object(c01, "QUANTITY_DRAWS", 0), mock.patch.object(c01, "_sequential_n1", counting):
            drawn = self.joint_draws(prices, 1, UPPER_BAND, "fallback", 200, forbidden={self.JOINT_IN_FORCE + 24})
        self.assertEqual(len(calls), 200)
        rest = (self.JOINT_OTHER, 2_500)
        for quantity, step in drawn:
            amount = quantity * (self.JOINT_IN_FORCE + step)
            self.assertNotEqual(step, 24)
            self.assertTrue(1 <= step <= dict(c01.within_tolerance(CONSTANTS, self.JOINT_IN_FORCE))[quantity])
            # The other lines, at 1 to 2,000 units each, can complete the total in the band.
            self.assertTrue(amount + sum(rest) <= high and amount + MAX_UNITS * sum(rest) >= low, (quantity, step))
        self.assertGreater(len(set(drawn)), 50)

    def test_the_built_n1_tasks_bill_the_pair_n1_draw_drew(self) -> None:
        recorded: list[tuple[str, tuple[int, int] | None]] = []
        original = c01.n1_draw

        def recording(stream: Stream, *args: Any) -> tuple[int, int] | None:
            drawn = original(stream, *args)
            recorded.append((stream.path, drawn))
            return drawn

        checked = 0
        with mock.patch.object(c01, "n1_draw", recording):
            for seed, classes in N1_WORLDS:
                recorded.clear()
                generated = build_world("dev", seed, classes=classes)
                for built in generated.tasks:
                    if built.task.near_miss != "N1":
                        continue
                    parameters = built.case.scenario.parameters
                    path = f"task/{built.task.task_id}/c01/n1"
                    mine = [drawn for name, drawn in recorded if name == path and drawn is not None]
                    billed, in_force = parameters["billed_price_cents"], parameters["price_in_force_cents"]
                    with self.subTest(seed=seed, task=built.task.task_id):
                        self.assertTrue(mine)
                        self.assertEqual(
                            mine[-1], (parameters["billed_quantity"], cast(int, billed) - cast(int, in_force))
                        )
                    checked += 1
        self.assertEqual(checked, len(N1_WORLDS))


class NonGoverningPriceTests(unittest.TestCase):
    """non_governing_prices (D38, D56): what N1 never bills, read from a world whose C05 tasks restate schedules.

    The world (SEEDS[0], classes C01 and C05) holds every kind of document a
    vendor's item price can be stated in without governing: price schedules
    superseded by a restatement, registered amendments not yet effective or
    not countersigned, unregistered draft amendments, vendor price lists and
    stage I's documents (price proposals and draft amendments,
    evals/world/distractors.py).
    """

    generated: ClassVar[GeneratedWorld]
    KINDS = ("price_schedule", "amendment", "price_list")

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEEDS[0], classes=("C01", "C05"))

    def context(self, code: str, label: str) -> TaskContext:
        task = self.generated.tasks[0].task
        return TaskContext(self.generated.world, replace(task.case, vendor_code=code), label)

    def test_every_price_a_document_not_governing_states_is_found_and_no_other(self) -> None:
        """For every vendor, item and registry date (and the eve of each), from the texts and the plans.

        Found: every amount on a line that names the item (number or vendor
        part number) in a document of the vendor that does not govern on the
        day, whatever its kind (World.stale_prices, from text); every row of
        the vendor's unregistered decoys (drafts, price lists and stage I
        documents, whose other prices count too) for the item; and every
        price and tier price of a registered price or tier
        statement of the item in a document not governing that day (which
        also covers a restatement by row number or by line reference, whose
        text names no item). Nothing else: every price returned is one of
        those. The price in force, stated only by a governing document, is
        never returned. The world holds each kind of source.
        """
        generated = self.generated
        world, corpus = World(generated), generated.corpus
        kinds: collections.Counter[str] = collections.Counter()
        for code, plan in sorted(generated.world.plans.items()):
            ctx = self.context(code, "test/d56")
            vendor_id = world.vendor_id(code)
            entries = [
                entry
                for document in world.table("kb.documents", vendor_id=vendor_id)
                for entry in world.table("kb.registry", document_id=document["document_id"])
            ]
            days = {self.generated.tasks[0].task.case.invoice_date}
            days |= {iso(entry["effective_from"]) - timedelta(days=delta) for entry in entries for delta in (0, 1)}
            for item in plan.items:
                for day in sorted(days):
                    found = c01.non_governing_prices(ctx, item, day)
                    stated = world.stale_prices(vendor_id, (item.item_number, item.vendor_part_number), day)
                    decoys = {
                        row.unit_price_cents: type(decoy).__name__
                        for decoy in plan.decoys
                        for row in (*decoy.rows, *(decoy.other_prices if isinstance(decoy, StageIDocument) else ()))
                        if isinstance(row, PriceRow) and row.item == item
                    }
                    statements = [
                        (kind, statement)
                        for kind in ("price", "tiers")
                        for statement in corpus.statements(code, Term(kind, item.item_number))
                        if not corpus.governs(statement.document.document_id, day)
                    ]
                    registered = {price for _, statement in statements for price in stated_prices(statement.value)}
                    with self.subTest(vendor=code, item=item.item_number, day=day):
                        self.assertFalse(set(stated) - found, "a price a document not governing states is missed")
                        self.assertFalse(set(decoys) - found, "a price an unregistered decoy states is missed")
                        self.assertFalse(registered - found, "a registered price or tier statement is missed")
                        self.assertFalse(
                            found - set(stated) - set(decoys) - registered, "a price no such document states"
                        )
                        governing = corpus.term_in_force(code, Term("price", item.item_number), day)
                        if governing is not None and isinstance(governing.value, Price):
                            price = governing.value.unit_price_cents
                            if price not in stated and price not in decoys and price not in registered:
                                self.assertNotIn(price, found)
                                kinds["governing price left out"] += 1
                    kinds.update(stated.values())
                    kinds.update(decoys.values())
                    kinds.update(f"registered {kind} statement" for kind, _ in statements)
        for kind in self.KINDS:
            self.assertGreater(kinds[kind], 0, f"no {kind} states a price while not governing: {kinds}")
        self.assertGreater(kinds["DraftAmendmentDecoy"], 0, kinds)
        self.assertGreater(kinds["PriceListDecoy"], 0, kinds)
        self.assertGreater(kinds["StageIDocument"], 0, kinds)
        self.assertGreater(kinds["governing price left out"], 0, kinds)
        self.assertGreater(kinds["registered price statement"], 0, kinds)
        self.assertGreater(kinds["registered tiers statement"], 0, kinds)

    def test_a_superseded_schedule_s_and_a_not_yet_effective_restatement_s_prices_are_found(self) -> None:
        """A schedule a countersigned restatement supersedes: the restatement's price counts first, then its own."""
        generated, corpus = self.generated, self.generated.corpus
        checked = 0
        for code, _ in sorted(generated.world.plans.items()):
            ctx = self.context(code, "test/d56/superseded")
            for document in corpus.documents:
                entry = corpus.registry.get(document.document_id)
                if document.doc_kind != "price_schedule" or entry is None or entry.superseded_by is None:
                    continue
                successor = corpus.registry[entry.superseded_by]
                if not successor.countersigned:
                    continue
                for kind in ("price",):
                    for item in generated.world.plans[code].items:
                        statements = corpus.statements(code, Term(kind, item.item_number))
                        old = [s for s in statements if s.document.document_id == document.document_id]
                        new = [s for s in statements if s.document.document_id == entry.superseded_by]
                        if not old or not new:
                            continue
                        old_price, new_price = (stated_prices(s[0].value)[0] for s in (old, new))
                        if old_price == new_price:
                            continue
                        after, before = successor.effective_from, successor.effective_from - timedelta(days=1)
                        if not corpus.governs(entry.superseded_by, after) or not corpus.governs(
                            document.document_id, before
                        ):
                            continue
                        with self.subTest(vendor=code, schedule=document.label, item=item.item_number):
                            self.assertIn(old_price, c01.non_governing_prices(ctx, item, after))
                            self.assertNotIn(new_price, c01.non_governing_prices(ctx, item, after))
                            self.assertIn(new_price, c01.non_governing_prices(ctx, item, before))
                            self.assertNotIn(old_price, c01.non_governing_prices(ctx, item, before))
                        checked += 1
        self.assertGreater(checked, 0)

    def test_an_amendment_s_line_counts_before_it_governs_and_not_once_it_governs(self) -> None:
        """A registered amendment that replaces an item's line (ItemPriceChange): its price counts until it governs.

        On the eve of its effective date the amendment does not govern, so its
        price counts; from that date a countersigned amendment governs, and
        its price no longer counts unless another document of the vendor that
        does not govern then states it too.
        """
        generated = self.generated
        world = World(generated)
        checked = 0
        for code, plan in sorted(generated.world.plans.items()):
            ctx = self.context(code, "test/d56/amendment")
            for amendment in plan.amendments:
                for change in amendment.changes:
                    if not isinstance(change, ItemPriceChange):
                        continue
                    for row in change.rows:
                        item, price = row.item, row.unit_price_cents
                        before, on = amendment.effective_from - timedelta(days=1), amendment.effective_from
                        with self.subTest(vendor=code, amendment=amendment.number, item=item.item_number):
                            self.assertIn(price, c01.non_governing_prices(ctx, item, before))
                            names = (item.item_number, item.vendor_part_number)
                            elsewhere = price in world.stale_prices(world.vendor_id(code), names, on) or any(
                                other.item == item and other.unit_price_cents == price
                                for decoy in plan.decoys
                                for other in decoy.rows
                            )
                            if amendment.countersigned and not elsewhere:
                                self.assertNotIn(price, c01.non_governing_prices(ctx, item, on))
                                checked += 1
        self.assertGreater(checked, 0)

    def test_the_rows_of_a_price_list_a_draft_and_a_stage_i_document_are_found(self) -> None:
        """A price list (D56), a draft amendment (D38) and a stage I document (D56) added to a plan.

        Each row's price counts for its item; a stage I document's other
        prices (a tier table's prices for the item, contracts.StageIDocument)
        count too, and its prices for another vendor's item count for no item
        of this vendor.
        """
        generated = build_world("dev", SEEDS[0], classes=("C01",))
        task = generated.tasks[0].task
        code, plan = task.vendor_code, generated.world.plans[task.vendor_code]
        item, other = plan.catalog[0], plan.catalog[1]
        foreign = next(
            each for vendor, p in sorted(generated.world.plans.items()) if vendor != code for each in p.catalog
        )
        day = date(2026, 6, 1)
        ctx = TaskContext(generated.world, task.case, "test/d56/rows")
        before = c01.non_governing_prices(ctx, item, day)
        other_before = c01.non_governing_prices(ctx, other, day)
        prices = [price for price in range(150_001, 150_100) if price not in before | other_before][:6]
        listed = PriceListDecoy(1999, (PriceRow(item, prices[0]),))
        drafted = DraftAmendmentDecoy(9, day, (PriceRow(item, prices[1]),), marked_draft=True)
        # A test double of a stage I proposal: its row and its tier prices state prices for the item; a row of another
        # vendor's item states a price for no item of this vendor.
        proposal = StageIDocument(
            label="Proposal 99",
            doc_kind="price_schedule",
            title="test double",
            sections=(("1", "Unit prices", "text", ()),),
            near_duplicate_of=(None,),
            stated_effective_from=day,
            rows=(PriceRow(item, prices[2]),),
            other_prices=(PriceRow(item, prices[3]), PriceRow(item, prices[4]), PriceRow(foreign, prices[5])),
        )
        cases = ((listed, {prices[0]}), (drafted, {prices[1]}), (proposal, {prices[2], prices[3], prices[4]}))
        for decoy, added in cases:
            generated.world.plans[code] = replace(plan, decoys=(*plan.decoys, decoy))
            try:
                # A context reads its vendor's plan when it is made (TaskContext.plan).
                changed = TaskContext(generated.world, task.case, "test/d56/rows")
                with self.subTest(decoy=type(decoy).__name__):
                    self.assertEqual(c01.non_governing_prices(changed, item, day), before | added)
                    self.assertEqual(c01.non_governing_prices(changed, other, day), other_before)
            finally:
                generated.world.plans[code] = plan

    def test_the_n1_build_never_bills_a_price_that_non_governing_prices_gives(self) -> None:
        """_build_n1 hands each candidate's non_governing_prices to its draw: with each largest step forbidden, none."""
        generated = build_world("dev", SEEDS[0], classes=("C01",))
        task = next(built.task for built in generated.tasks if built.task.variant == "C01-a")
        near = replace(task, variant="C01-c", near_miss="N1")
        day = task.case.invoice_date
        dates = TaskDates(day, day, day + timedelta(days=5))

        def stale(context: TaskContext, item: CatalogItem, when: date) -> frozenset[int]:
            price = context.price_in_force(item, when)
            return frozenset(price + largest for _, largest in c01.within_tolerance(CONSTANTS, price))

        built = 0
        with mock.patch.object(c01, "non_governing_prices", side_effect=stale):
            for index in range(10):
                context = TaskContext(generated.world, task.case, f"test/d38/{index}")
                parameters = c01._build_n1(context, near, dates).parameters
                in_force, quantity = parameters["price_in_force_cents"], parameters["billed_quantity"]
                assert isinstance(in_force, int) and isinstance(quantity, int)
                largest = dict(c01.within_tolerance(CONSTANTS, in_force))[quantity]
                self.assertNotEqual(parameters["billed_price_cents"], in_force + largest)
                built += 1
        self.assertEqual(built, 10)

    def test_n1_redraws_a_price_that_a_price_list_of_its_vendor_states(self) -> None:
        """D56 end to end: price lists that state small excesses for every item; the N1 build bills none of them.

        Without the price lists, some of the builds bill a step of 1 to 5
        cents (the premise); with price lists stating the price in force plus
        1 to 5 cents for every plain item of the vendor, none does.
        """
        generated = build_world("dev", SEEDS[0], classes=("C01",))
        task = next(built.task for built in generated.tasks if built.task.variant == "C01-a")
        code, plan = task.vendor_code, generated.world.plans[task.vendor_code]
        near = replace(task, variant="C01-c", near_miss="N1")
        day = task.case.invoice_date
        dates = TaskDates(day, day, day + timedelta(days=5))
        context = TaskContext(generated.world, task.case, "test/d56/plain")
        plain_items = context.plain_items(day)
        decoys = tuple(
            PriceListDecoy(
                1990 + step, tuple(PriceRow(item, context.price_in_force(item, day) + step) for item in plain_items)
            )
            for step in range(1, 6)
        )

        def steps(label: str) -> list[int]:
            billed = []
            for index in range(40):
                parameters = c01._build_n1(
                    TaskContext(generated.world, task.case, f"{label}/{index}"), near, dates
                ).parameters
                in_force, price = parameters["price_in_force_cents"], parameters["billed_price_cents"]
                assert isinstance(in_force, int) and isinstance(price, int)
                billed.append(price - in_force)
            return billed

        without = steps("test/d56/n1")
        self.assertTrue([step for step in without if step <= 5], without)
        generated.world.plans[code] = replace(plan, decoys=(*plan.decoys, *decoys))
        try:
            with_lists = steps("test/d56/n1")
        finally:
            generated.world.plans[code] = plan
        self.assertFalse([step for step in with_lists if step <= 5], with_lists)


def goods_rows(plan: ContractPlan, schedule: SchedulePlan) -> list[PriceRow]:
    """The schedule's goods rows that no tier table of the plan prices."""
    tables = [*plan.agreement.tier_tables]
    tables += [row.table for other in plan.schedules for row in other.rows if isinstance(row, TierRow)]
    tiered = {item.item_number for table in tables for item in plan.covered_items(table)}
    return [
        row
        for row in schedule.rows
        if isinstance(row, PriceRow) and not row.item.is_service and row.item.item_number not in tiered
    ]


class N2ContractTests(unittest.TestCase):
    """N2's contract phase on a vendor's contract as it sees it: the price cut and the anchor, prices and holds by hand.

    The vendor is the first of SEEDS[0] whose only price schedule that names
    its items holds at least 8 goods rows that no tier table prices. Each
    test prices those rows and holds rows for an earlier task, as an earlier
    contract phase would, then runs c01.CLASS.contract for an N2 task of a
    line count and a band. Seed 422284 at build attempt 0 (as 421777 before
    it) showed why N2 reserves an anchor: an S-POS sequence on the vendor
    reserved, after N2's contract phase, the last "Unit prices" row that
    reaches the upper band alone, and the one-line N2 task was refused.
    """

    world: ClassVar[Any]
    base: ClassVar[PlannedTask]
    original: ClassVar[ContractPlan]
    letter: ClassVar[str]
    original_priced: ContractPlan

    @classmethod
    def setUpClass(cls) -> None:
        plan = draw_plan("dev", SEEDS[0], needs_of, sequence_needs_of)
        cls.world = build_module._contracts(plan, SEEDS[0])
        near = next(task for task in plan.tasks if task.variant == "C01-c")
        for code in sorted(cls.world.plans):
            contract = cls.world.plans[code]
            named = [s for s in contract.price_schedules if not s.line_referenced and not s.further_products]
            if len(named) == 1 and len(goods_rows(contract, named[0])) >= 8:
                cls.base = replace(near, near_miss="N2", case=replace(near.case, vendor_code=code))
                cls.original, cls.letter = contract, named[0].letter
                return
        raise AssertionError("no vendor of the seed has one price schedule of 8 untiered goods rows")

    def setUp(self) -> None:
        self.world.reservations.clear()
        self.world.plans[self.base.vendor_code] = self.original
        self.draft = ContractDraft(self.world, self.base.vendor_code)
        self.rows = goods_rows(self.original, self.original.schedule(self.letter))

    def price(self, prices: Sequence[int]) -> list[str]:
        """Give the schedule's goods rows these prices, in order, every other one the last; their item numbers."""
        wanted = {row.item: prices[min(index, len(prices) - 1)] for index, row in enumerate(self.rows)}

        def priced(value: Any) -> Any:
            return replace(value, unit_price_cents=wanted[value.item]) if value.item in wanted else value

        plan = self.original
        schedules = tuple(
            replace(schedule, rows=tuple(map(priced, schedule.rows))) if schedule.letter == self.letter else schedule
            for schedule in plan.schedules
        )
        self.draft.update(replace(plan, schedules=schedules))
        self.original_priced = self.draft.plan
        return [row.item.item_number for row in self.rows]

    def planned(self, lines: int, band: str, number: int = 50) -> PlannedTask:
        total = UPPER_BAND if band == "above" else LOWER_BAND
        case = replace(self.base.case, line_count=lines, band=band, total_range=total, task_id=f"dev-{number:03d}")
        return replace(self.base, case=case)

    def contract(self, task: PlannedTask, holds: dict[str, str] | None = None) -> tuple[set[str], str | None, int]:
        """Run N2's contract phase on the priced plan: the items moved, the anchor (or None) and the revised price."""
        self.world.plans[self.base.vendor_code] = self.original_priced
        self.world.reservations.clear()
        self.world.reservations[self.base.vendor_code] = dict(holds or {})
        c01.CLASS.contract(task, self.draft)
        schedule = self.draft.plan.schedule(self.letter)
        held = self.world.reservations[self.base.vendor_code]
        mine = {number for number, owner in held.items() if owner == task.task_id}
        moved = set(schedule.further_products)
        [change] = self.draft.plan.amendments[-1].changes
        [row] = cast(Any, change).rows
        self.assertIn(row.item.item_number, mine & moved)
        anchors = mine - moved
        self.assertLessEqual(len(anchors), 1)
        return moved, (anchors.pop() if anchors else None), row.unit_price_cents

    def test_the_price_falls_3_to_30_percent_in_whole_cents_over_the_whole_range(self) -> None:
        """Every revised price of a 1.43 USD line lies from 1.01 to 1.38 USD, and every one of them occurs."""
        self.price([143])
        revised = {self.contract(self.planned(2, "below", number))[2] for number in range(600)}
        self.assertEqual(revised, set(range(101, 139)))
        for price in range(142, 200_001):
            fewest, most = c01.price_cuts(price)
            if not (100 * (fewest - 1) < 3 * price <= 100 * fewest and 100 * most <= 30 * price < 100 * (most + 1)):
                self.fail(f"the cuts of {price} cents are {fewest} to {most} cents")

    def test_a_one_line_task_reserves_and_holds_a_unit_prices_row_that_reaches_its_band_alone(self) -> None:
        items = self.price([5_000, 5_000, 5_000, 300])
        reaching = set(items[:3])
        anchors = collections.Counter[str]()
        by_number = {row.item.item_number: row.item for row in self.rows}
        for number in range(60):
            moved, anchor, _ = self.contract(self.planned(1, "above", number))
            with self.subTest(number=number):
                assert anchor is not None
                self.assertIn(anchor, reaching - moved)
                with self.assertRaisesRegex(ScenarioError, f"already reserved for dev-{number:03d}"):
                    self.draft.reserve("dev-s28", [by_number[anchor]])
            anchors[anchor] += 1
        self.assertEqual(set(anchors), reaching, "every reaching row is drawn")
        # In the lower band every unit price of SPEC 5.1 reaches the band alone: the anchor is any row kept.
        lower = {self.contract(self.planned(1, "below", number))[1] for number in range(60)}
        self.assertTrue(lower - reaching, "rows below 5.00 USD serve the lower band")

    def test_the_last_row_that_reaches_the_band_is_held_against_every_later_contract_phase(self) -> None:
        """Seed 422284 in miniature: an earlier task holds one dear row, N2 keeps and reserves the other."""
        items = self.price([5_000, 5_000, 300])
        last = next(row.item for row in self.rows if row.item.item_number == items[1])
        for number in range(50, 70):
            moved, anchor, _ = self.contract(self.planned(1, "above", number), {items[0]: "dev-001"})
            with self.subTest(number=number):
                self.assertNotIn(items[1], moved)
                self.assertEqual(anchor, items[1])
                with self.assertRaisesRegex(ScenarioError, f"already reserved for dev-{number:03d}"):
                    self.draft.reserve("dev-s28", [last])

    def test_several_lines_reserve_an_anchor_only_where_the_other_rows_cannot_carry_the_upper_band(self) -> None:
        self.price([300])
        for lines, band in ((2, "above"), (4, "above"), (2, "below"), (3, "below"), (5, "below"), (6, "below")):
            with self.subTest(lines=lines, band=band):
                self.assertIsNone(self.contract(self.planned(lines, band))[1])
        # Rows of 1.00 USD cannot carry 10,000.00 USD on 2 or 3 lines of 2,000 units, so one of 50.00 USD is reserved;
        # the other one, the replaced line, moves to Further products (a 1.00 USD line cannot fall 30 percent).
        items = self.price([5_000, 5_000, 100])
        for number in range(20):
            moved, anchor, _ = self.contract(self.planned(2, "above", number))
            with self.subTest(number=number):
                self.assertEqual(moved & set(items[:2]) | {anchor}, set(items[:2]))
                self.assertIn(anchor, items[:2])
            self.assertIsNone(self.contract(self.planned(2, "below", number))[1])


class N2RecordsTests(unittest.TestCase):
    """N2's records phase bills the anchor its contract phase reserved and refuses a one-line task without it."""

    def one_line_n2(self) -> tuple[GeneratedWorld, BuiltTask]:
        """A fresh C01 world (its reservations may change here) and its one-line N2 task, which holds an anchor."""
        generated = build_world("dev", MORE_SEEDS[1], classes=("C01",))
        built = next(built for built in generated.tasks if built.task.near_miss == "N2")
        self.assertEqual(built.task.case.line_count, 1)
        return generated, built

    def rebuild(self, generated: GeneratedWorld, built: BuiltTask) -> Any:
        ctx = TaskContext(generated.world, built.task.case, built.task.task_id)
        return c01._build_n2(ctx, built.task, built.case.scenario.dates)

    def test_the_invoice_bills_the_anchor_when_every_other_item_is_taken(self) -> None:
        generated, built = self.one_line_n2()
        anchor = built.case.scenario.parameters["reserved_item"]
        self.assertEqual([line.item.item_number for line in built.case.scenario.invoice.lines if line.item], [anchor])
        held = generated.world.reservations[built.task.vendor_code]
        for item in generated.world.profiles[built.task.vendor_code].catalog:
            held.setdefault(item.item_number, "dev-s99")
        scenario = self.rebuild(generated, built)
        self.assertEqual([line.item.item_number for line in scenario.invoice.lines if line.item], [anchor])

    def test_a_one_line_task_without_its_anchor_or_with_two_is_refused(self) -> None:
        generated, built = self.one_line_n2()
        anchor = str(built.case.scenario.parameters["reserved_item"])
        held = generated.world.reservations[built.task.vendor_code]
        del held[anchor]
        with self.assertRaisesRegex(ScenarioError, f"one-line N2 task {built.task.task_id} reserved no anchor"):
            self.rebuild(generated, built)
        catalog = generated.world.profiles[built.task.vendor_code].catalog
        other = next(item for item in catalog if item.item_number not in held and item.item_number != anchor)
        held[anchor] = held[other.item_number] = built.task.task_id
        with self.assertRaisesRegex(ScenarioError, "not one plain item of Unit prices as its anchor"):
            self.rebuild(generated, built)


class EarlierQuantityTests(unittest.TestCase):
    """N6's earlier invoice: each line 30 to 150 percent of the N6 line's quantity, log-uniform, never all equal."""

    def test_each_line_is_log_uniform_over_30_to_150_percent_of_the_n6_line(self) -> None:
        for quantity in (100, 1_500, 3):
            low, high = earlier_bounds(quantity)
            self.assertEqual(c01.earlier_range(quantity), (low, high))
            # A draw equal to the N6 line is drawn again (one line here), so the rest of the range keeps 1 / q.
            weights = {value: 1 / value for value in range(low, high + 1) if value != quantity}
            total = sum(weights.values())
            probabilities = {value: weight / total for value, weight in weights.items()}
            counts = collections.Counter[int]()
            for index in range(4_000):
                [drawn] = c01.earlier_n6_quantities(Stream(SEEDS[1], f"test/earlier/{quantity}/{index}"), [quantity])
                counts[drawn] += 1
            statistic, degrees = chi_square(counts, probabilities, min(20, len(probabilities)))
            with self.subTest(quantity=quantity):
                self.assertLess(statistic, critical(max(1, degrees)), (statistic, degrees))
        self.assertEqual((c01.earlier_range(1), c01.earlier_range(2_000)), ((1, 1), (600, 2_000)))

    def test_the_lines_differ_from_the_n6_invoice(self) -> None:
        for index in range(300):
            drawn = c01.earlier_n6_quantities(Stream(SEEDS[1], f"test/earlier/pair/{index}"), [2, 3])
            self.assertNotEqual(drawn, [2, 3])
            for quantity, earlier in zip((2, 3), drawn, strict=True):
                self.assertTrue(earlier_bounds(quantity)[0] <= earlier <= earlier_bounds(quantity)[1])
        # Only when every N6 line bills one unit is there no other quantity in range: the first line bills two.
        self.assertEqual(c01.earlier_n6_quantities(Stream(SEEDS[1], "test/earlier/ones"), [1, 1, 1]), [2, 1, 1])


# The payment fence of N6 (SPEC 6.1 N6, 5.1 Remit-to) -----------------------------------------------------------


class N6DateTests(unittest.TestCase):
    """n6_dates (D48, D51): N6's date parameters and change dates, against expected_n6_date, least_move and by hand."""

    PLANNED = date(2026, 3, 12)
    # The planned case offset and received offset handed to n6_dates (D51: a move may change them too).
    OFFSETS = (6, 2)

    def dates(self, *others: tuple[int, int]) -> tuple[date, list[date]] | None:
        """n6_dates for other cases, (invoice date, case date) in days after PLANNED: its invoice date and options.

        The planned offsets come back unchanged: N6's rule reads the invoice
        date only, so a move of least size changes nothing else (D51).
        """
        stated = [
            (self.PLANNED + timedelta(days=first), self.PLANNED + timedelta(days=second)) for first, second in others
        ]
        planned = DateParameters(self.PLANNED, *self.OFFSETS)
        found = c01.n6_dates(CONSTANTS, CALENDAR, planned, stated)
        expected = expected_n6_date(self.PLANNED, stated)
        if found is None:
            self.assertIsNone(expected)
            return None
        self.assertEqual((found[0].case_offset, found[0].received_offset), self.OFFSETS)
        self.assertEqual((found[0].invoice_date, found[1]), expected)
        return found[0].invoice_date, found[1]

    def test_the_parameters_are_d51_s_least_move_taken_by_the_shared_helper(self) -> None:
        """D51: n6_dates takes scenario.fewest_days over the three parameters; its choice is least_move's, re-derived.

        Random planned parameters (offsets anywhere in their ranges, invoice
        dates near both ends of the task window) and random other cases: the
        choice equals the first candidate, in D51's order of every choice
        within the ranges, whose invoice date has a change date that every
        other case dated before it leaves free (expected_n6_date's rule).
        """
        stream = Stream(SEEDS[0], "test/n6/least-move")
        span = (CALENDAR.tasks_end - CALENDAR.tasks_start).days
        moved = 0
        for index in range(120):
            start = stream.choice((0, span - 10, stream.randint(0, span)))
            day = CALENDAR.tasks_start + timedelta(days=min(span, start + stream.randint(0, 10)))
            case_offset = stream.randint(1, 20)
            planned = DateParameters(day, case_offset, stream.randint(0, case_offset))
            others = []
            for _ in range(stream.randint(0, 5)):
                first = day + timedelta(days=stream.randint(-25, 25))
                others.append((first, first + timedelta(days=stream.randint(1, 20))))

            def rule(invoice_date: date, others: list[tuple[date, date]] = others) -> bool:
                found = expected_n6_date(invoice_date, others, shifts=0)
                return found is not None

            with self.subTest(index=index, planned=planned):
                expected = least_move(planned, rule)
                with mock.patch.object(c01, "fewest_days", side_effect=fewest_days) as helper:
                    found = c01.n6_dates(CONSTANTS, CALENDAR, planned, others)
                self.assertEqual(helper.call_count, 1)
                self.assertEqual(helper.call_args.args[0], planned)
                self.assertIs(helper.call_args.args[2], CALENDAR)
                if expected is None:
                    self.assertIsNone(found)
                    continue
                assert found is not None
                self.assertEqual(found[0], expected)
                moved += expected != planned
        self.assertGreater(moved, 10)

    def test_no_earlier_case_leaves_the_planned_date_and_every_change_date(self) -> None:
        planned = (self.PLANNED, c01.change_dates(CONSTANTS, self.PLANNED))
        self.assertEqual(self.dates(), planned)
        # Cases dated on or after the N6 invoice, or before it with their case date before every change date.
        self.assertEqual(self.dates((0, 20), (3, 4), (-30, -12)), planned)

    def test_an_earlier_case_dated_into_the_change_window_leaves_the_later_change_dates(self) -> None:
        found = self.dates((-10, -3))
        assert found is not None
        self.assertEqual(found[0], self.PLANNED)
        self.assertEqual(
            found[1],
            [day for day in c01.change_dates(CONSTANTS, self.PLANNED) if day > self.PLANNED - timedelta(days=3)],
        )
        self.assertLess(len(found[1]), len(c01.change_dates(CONSTANTS, self.PLANNED)))

    def test_the_date_moves_by_the_fewest_days_the_earlier_first(self) -> None:
        # Dated 2 days before with its case date after the N6 invoice: no change date fits until the invoice date
        # falls on or before that case's invoice date (2 days earlier); 2 days later its case date still follows.
        self.assertEqual(
            self.dates((-2, 5)),
            (self.PLANNED - timedelta(days=2), c01.change_dates(CONSTANTS, self.PLANNED - timedelta(days=2))),
        )
        # Far earlier with a case date of the planned date: only a later invoice date, 2 days after, leaves room.
        found = self.dates((-20, 0))
        assert found is not None
        self.assertEqual(found[0], self.PLANNED + timedelta(days=2))
        self.assertEqual(found[1], [self.PLANNED + timedelta(days=1)])

    def test_no_date_within_the_shifts_refuses(self) -> None:
        self.assertIsNone(self.dates((-20, 20)))
        self.assertIsNone(self.dates((-16, 14), (-1, 15)))

    def test_many_random_cases_agree_with_the_re_derivation(self) -> None:
        stream = Stream(SEEDS[0], "test/n6/dates")
        moved = refused = 0
        for _ in range(400):
            others = []
            for _ in range(stream.randint(0, 5)):
                first = stream.randint(-25, 25)
                others.append((first, first + stream.randint(1, 20)))
            found = self.dates(*others)
            moved += found is not None and found[0] != self.PLANNED
            refused += found is None
        self.assertGreater(moved, 20)
        self.assertGreater(refused, 0)


class N6ContractTests(unittest.TestCase):
    """_contract_n6 (D48): the fence it registers holds the invoice date and a change date n6_dates allows.

    Each case draws a plan, builds its vendors and contracts (build._contracts)
    and hands _contract_n6 other cases of the N6 vendor set by hand
    (WorldBuild.planned_cases), as the build hands it every planned case.
    """

    def contract(self, seed: int, *others: tuple[int, int]) -> tuple[PlannedTask, PaymentFence, list[date]]:
        """The N6 task of the seed's plan, its fence, and the change dates expected_n6_date allows."""
        plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
        [task] = [task for task in plan.tasks if task.near_miss == "N6"]
        world = build_module._contracts(plan, seed)
        day = task.case.invoice_date
        stated = [(day + timedelta(days=first), day + timedelta(days=second)) for first, second in others]
        cases = [
            replace(task.case, task_id=f"test-{index}", invoice_date=first, case_offset=(second - first).days)
            for index, (first, second) in enumerate(stated)
        ]
        world.planned_cases = (*cases, task.case)
        c01._contract_n6(task, ContractDraft(world, task.vendor_code))
        fence = world.profiles[task.vendor_code].payment_fence
        assert fence is not None
        expected = expected_n6_date(day, stated)
        assert expected is not None
        self.assertEqual(fence.invoice_date, expected[0])
        self.assertIn(fence.change_on, expected[1])
        vendor = world.ledger.vendor(task.vendor_code)
        self.assertEqual(world.ledger.account_on(vendor, fence.change_on).valid_from, fence.change_on)
        return task, fence, expected[1]

    def seeds(self) -> list[int]:
        """The first plans of PLAN_SEEDS that draw N6."""
        found = [
            seed
            for seed in PLAN_SEEDS[:40]
            if any(task.near_miss == "N6" for task in draw_plan("dev", seed, needs_of, sequence_needs_of).tasks)
        ]
        self.assertGreaterEqual(len(found), 8)
        return found[:8]

    def test_an_earlier_case_dated_to_the_eve_but_one_leaves_one_change_date(self) -> None:
        for seed in self.seeds():
            task, fence, allowed = self.contract(seed, (-6, -2))
            with self.subTest(seed=seed, task=task.task_id):
                self.assertEqual(allowed, [task.case.invoice_date - timedelta(days=1)])
                self.assertEqual(fence.change_on, task.case.invoice_date - timedelta(days=1))

    def test_an_earlier_case_whose_case_date_follows_moves_the_invoice_date(self) -> None:
        for seed in self.seeds()[:3]:
            task, fence, _ = self.contract(seed, (-2, 5))
            with self.subTest(seed=seed, task=task.task_id):
                self.assertEqual(fence.invoice_date, task.case.invoice_date - timedelta(days=2))

    def test_no_date_within_the_shifts_is_refused(self) -> None:
        with self.assertRaisesRegex(ScenarioError, "D48"):
            self.contract(self.seeds()[0], (-20, 20))


class PaymentFenceTests(unittest.TestCase):
    """foundations.PaymentFence: the dates on which an earlier invoice of an N6 vendor may be paid."""

    # A change on Wednesday 2026-03-25 ahead of an invoice of 2026-04-04: the last run before it is 2026-03-19.
    FENCE = PaymentFence(date(2026, 3, 25), date(2026, 4, 4))

    def test_the_last_run_is_the_latest_thursday_before_the_change(self) -> None:
        for change, last in (
            (date(2026, 3, 25), date(2026, 3, 19)),
            (date(2026, 3, 26), date(2026, 3, 19)),
            (date(2026, 3, 27), date(2026, 3, 26)),
        ):
            fence = PaymentFence(change, change + timedelta(days=10))
            self.assertEqual(fence.last_run(CONSTANTS), last)
            self.assertEqual(last, last_run_before(change))
        with self.assertRaises(ValueError):
            PaymentFence(date(2026, 4, 4), date(2026, 4, 4))

    def test_a_payment_before_the_change_and_an_invoice_on_or_after_the_invoice_date_keep_their_dates(self) -> None:
        fence = self.FENCE
        self.assertEqual(
            fence.payment_date(CONSTANTS, date(2026, 1, 8), date(2026, 1, 9), date(2026, 3, 12)), date(2026, 3, 12)
        )
        for invoice_date in (date(2026, 4, 4), date(2026, 4, 10)):
            self.assertFalse(fence.binds(invoice_date))
            self.assertEqual(
                fence.payment_date(CONSTANTS, invoice_date, invoice_date, date(2026, 5, 7)), date(2026, 5, 7)
            )
            self.assertTrue(fence.admits(CONSTANTS, invoice_date, invoice_date + timedelta(days=1)))

    def test_a_late_payment_of_an_earlier_invoice_moves_to_the_last_run_before_the_change(self) -> None:
        fence = self.FENCE
        for paid_on in (date(2026, 3, 26), date(2026, 4, 2), date(2026, 5, 14)):
            self.assertEqual(
                fence.payment_date(CONSTANTS, date(2026, 2, 20), date(2026, 2, 21), paid_on), date(2026, 3, 19)
            )
        # Posted on the last run itself, it can still be paid on it.
        self.assertEqual(
            fence.payment_date(CONSTANTS, date(2026, 3, 18), date(2026, 3, 19), date(2026, 4, 30)), date(2026, 3, 19)
        )

    def test_an_earlier_invoice_posted_after_the_last_run_cannot_meet_the_fence(self) -> None:
        fence = self.FENCE
        for invoice_date in (date(2026, 3, 19), date(2026, 3, 24), date(2026, 3, 25), date(2026, 4, 3)):
            posted = invoice_date + timedelta(days=1)
            self.assertIsNone(fence.payment_date(CONSTANTS, invoice_date, posted, date(2026, 5, 7)))
            self.assertFalse(fence.admits(CONSTANTS, invoice_date, posted))
        self.assertTrue(fence.admits(CONSTANTS, date(2026, 3, 17), date(2026, 3, 18)))


class FencedPostingTests(unittest.TestCase):
    """TaskContext.post_invoice on an N6 vendor: every earlier invoice is paid before the change, or refused."""

    generated: ClassVar[GeneratedWorld]
    task: ClassVar[PlannedTask]
    fence: ClassVar[PaymentFence]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEEDS[0], classes=("C01",))
        cls.task = next(built.task for built in cls.generated.tasks if built.task.near_miss == "N6")
        fence = cls.generated.world.profiles[cls.task.vendor_code].payment_fence
        assert fence is not None
        cls.fence = fence

    def context(self, label: str) -> TaskContext:
        return TaskContext(self.generated.world, self.task.case, f"test/fence/{label}")

    def posted(self, label: str, invoice_date: date, **options: Any) -> tuple[Invoice, list[PaymentHistory]]:
        """Post an invoice of one fresh delivery of the N6 vendor; the posted header and its payments."""
        ctx = self.context(label)
        item = ctx.flat_items(invoice_date)[0]
        price = ctx.price_in_force(item, invoice_date)
        order = ctx.add_order([(item, 10, price, False)], invoice_date - timedelta(days=20))
        receipt = ctx.deliver(order, invoice_date - timedelta(days=5), {order.lines[0].po_line_id: 10})
        record = ctx.post_invoice(order, receipt, invoice_date, **options)
        rows = self.generated.world.ledger.rows()
        payments = [
            row for row in rows if isinstance(row, PaymentHistory) and row.invoice_id == record.invoice.invoice_id
        ]
        return record.invoice, payments

    def account(self, day: date) -> str:
        return self.generated.world.ledger.account_on(self.context("account").vendor, day).account_id

    def test_an_earlier_invoice_whose_run_falls_after_the_change_is_paid_early_to_the_old_account(self) -> None:
        fence = self.fence
        invoice, [payment] = self.posted("moved", fence.change_on - timedelta(days=20))
        self.assertGreaterEqual(next_run(invoice.due_date), fence.change_on)
        self.assertEqual(payment.paid_on, last_run_before(fence.change_on))
        self.assertLess(payment.paid_on, invoice.due_date)
        self.assertEqual((payment.amount_cents, payment.discount_cents), (invoice.total_cents, 0))
        self.assertEqual(payment.account_id, self.account(fence.change_on - timedelta(days=1)))
        self.assertNotEqual(payment.account_id, self.account(fence.change_on))

    def test_a_chosen_payment_date_on_or_after_the_change_also_moves_before_it(self) -> None:
        fence = self.fence
        _, [payment] = self.posted("chosen", fence.change_on - timedelta(days=30), paid_on=next_run(fence.change_on))
        self.assertEqual(payment.paid_on, last_run_before(fence.change_on))

    def test_an_earlier_invoice_too_late_to_be_paid_before_the_change_is_refused(self) -> None:
        fence = self.fence
        last = last_run_before(fence.change_on)
        for label, invoice_date in (
            ("last-run", last),
            ("change", fence.change_on),
            ("eve", fence.invoice_date - timedelta(days=1)),
        ):
            with self.subTest(invoice_date=invoice_date), self.assertRaisesRegex(ScenarioError, "payment fence"):
                self.posted(label, invoice_date)
        with self.assertRaisesRegex(ScenarioError, "payment fence"):
            self.posted("queued-late", last, status="queued_for_payment_run")
        queued, payments = self.posted("queued-early", last - timedelta(days=10), status="queued_for_payment_run")
        self.assertEqual((queued.status, payments), ("queued_for_payment_run", []))

    def test_an_invoice_on_or_after_the_n6_invoice_date_is_not_bound(self) -> None:
        fence = self.fence
        invoice, [payment] = self.posted("later", fence.invoice_date)
        self.assertEqual(payment.paid_on, next_run(invoice.due_date))
        self.assertEqual(payment.account_id, self.account(fence.change_on))


class BackgroundFenceTests(unittest.TestCase):
    """add_background_history under a payment fence: payments before the change, a too-late invoice refused."""

    SEED = 20261121
    foundations: ClassVar[FoundationsWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.foundations = build_foundations_world(cls.SEED)

    def history(self, index: int, fence: PaymentFence | None) -> list[WorldRow]:
        """The background history of one vendor of the foundations world, rebuilt on a fresh ledger with the fence."""
        world = self.foundations
        profile = replace(world.profiles[index], payment_fence=fence)
        ledger = LedgerBuilder(world_namespace(self.SEED))
        ledger.set_company(CONSTANTS)
        vendor_side = VendorSideBuilder(world_namespace(self.SEED))
        add_vendor_master(ledger, vendor_side, (profile,))
        history = HistoryContext(
            ledger,
            vendor_side,
            world.corpus,
            IdentifierRegistry(),
            CONSTANTS,
            CALENDAR,
            profile,
            world.plans[index],
            ledger.vendor(profile.vendor_code),
        )
        add_background_history(history, Stream(self.SEED, f"history/{profile.vendor_code}"))
        return ledger.rows()

    def invoices(self, rows: Sequence[WorldRow]) -> list[tuple[Invoice, PaymentHistory]]:
        payments = {row.invoice_id: row for row in rows if isinstance(row, PaymentHistory)}
        return sorted(
            ((row, payments[row.invoice_id]) for row in rows if isinstance(row, Invoice)),
            key=lambda pair: pair[0].invoice_date,
        )

    def target(self) -> tuple[int, Invoice, PaymentHistory]:
        """A vendor and an invoice paid 30 days or more after its date, no other invoice posted in the week before."""
        for index in range(len(self.foundations.profiles)):
            pairs = self.invoices(self.history(index, None))
            for invoice, payment in pairs:
                # No other invoice dated before the run is posted after the run a week earlier.
                quiet = all(
                    not (other.invoice_date < payment.paid_on and other.posted_on > payment.paid_on - timedelta(days=7))
                    for other, _ in pairs
                    if other is not invoice
                )
                if (payment.paid_on - invoice.invoice_date).days >= 30 and quiet:
                    return index, invoice, payment
        raise AssertionError("no background invoice suits the test")

    def test_background_payments_of_earlier_invoices_fall_before_the_change(self) -> None:
        index, invoice, payment = self.target()
        unfenced = self.invoices(self.history(index, None))
        # The change falls the day before the invoice's own run, and the fenced invoice date is that run.
        fence = PaymentFence(payment.paid_on - timedelta(days=1), payment.paid_on)
        fenced = self.invoices(self.history(index, fence))
        self.assertEqual([pair[0] for pair in fenced], [pair[0] for pair in unfenced], "the same invoices")
        moved = 0
        for (posted, paid), (_, before) in zip(fenced, unfenced, strict=True):
            if posted.invoice_date < fence.invoice_date:
                self.assertLess(paid.paid_on, fence.change_on)
            if paid.paid_on != before.paid_on:
                moved += 1
                self.assertEqual(paid.paid_on, fence.last_run(CONSTANTS))
                self.assertEqual((paid.amount_cents, paid.discount_cents), (before.amount_cents, 0))
        self.assertGreaterEqual(moved, 1)
        [(_, target)] = [pair for pair in fenced if pair[0].invoice_id == invoice.invoice_id]
        self.assertEqual(target.paid_on, payment.paid_on - timedelta(days=7))

    def test_a_background_invoice_too_late_for_the_change_stops_the_attempt(self) -> None:
        index, invoice, _ = self.target()
        fence = PaymentFence(invoice.invoice_date, invoice.invoice_date + timedelta(days=10))
        with self.assertRaisesRegex(GenerationError, "payment fence"):
            self.history(index, fence)


class FenceCheckTests(unittest.TestCase):
    """invariants.CLASS_CHECKS["C01"] refuses a finished world whose N6 vendor breaks its payment fence or D48.

    D48's world check (check_earlier_remits) judges every other task and every
    session of the N6 vendor dated before the N6 invoice; the session cases
    use a world that also builds the S-POS sequences (SEEDS[0], classes C01
    and S-POS), whose N6 task is the same plan's.
    """

    generated: ClassVar[GeneratedWorld]
    with_sequences: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEEDS[0], classes=("C01",))
        cls.with_sequences = build_world("dev", SEEDS[0], classes=("C01", "S-POS"))

    def mutated(self, change: Callable[[WorldRow, PaymentFence], WorldRow | None]) -> tuple[GeneratedWorld, WorldView]:
        """The world with every row of the N6 vendor's earlier invoices passed through change (None keeps it)."""
        [built] = [built for built in self.generated.tasks if built.task.near_miss == "N6"]
        code = built.task.vendor_code
        fence = self.generated.world.profiles[code].payment_fence
        assert fence is not None
        vendor_id = self.generated.world.ledger.vendor(code).vendor_id
        earlier = {
            row.invoice_id
            for row in self.generated.rows
            if isinstance(row, Invoice) and row.vendor_id == vendor_id and row.invoice_date < fence.invoice_date
        }
        rows = []
        for row in self.generated.rows:
            if isinstance(row, Invoice | PaymentHistory) and row.invoice_id in earlier:
                row = change(row, fence) or row
            rows.append(row)
        generated = replace(self.generated, rows=tuple(rows))
        return generated, WorldView(rows, generated.corpus, CONSTANTS)

    def test_the_check_is_registered_and_the_built_world_passes_it(self) -> None:
        self.assertIs(invariants.CLASS_CHECKS["C01"], c01.check_c01_tasks)
        generated, view = self.mutated(lambda row, fence: None)
        invariants.check_world(generated, view)

    def with_case(self, shift: int, *, remit: bool = False, payment: bool = False) -> tuple[GeneratedWorld, WorldView]:
        """The world with a copy of another task placed on the N6 vendor, dated shift days after the N6 invoice.

        With remit the copy prints the N6 remit-to; with payment its gold pays the N6 account number.
        """
        [n6] = [built for built in self.generated.tasks if built.task.near_miss == "N6"]
        code, stated = n6.task.vendor_code, n6.case.scenario.invoice
        other = next(built for built in self.generated.tasks if built.task.vendor_code != code)
        invoice = replace(other.case.scenario.invoice, invoice_date=stated.invoice_date + timedelta(days=shift))
        if remit:
            invoice = replace(invoice, remit=stated.remit)
        evaluation = other.case.evaluation
        if payment:
            paid: JsonObject = {
                "vendor_code": code,
                "invoice_number": invoice.invoice_number,
                "amount_cents": 100,
                "account_number": stated.remit.account_number,
            }
            evaluation = replace(evaluation, ledger_rows={**evaluation.ledger_rows, "payments": [paid]})
        case = replace(
            other.case,
            params=replace(other.case.params, vendor_code=code),
            scenario=replace(other.case.scenario, invoice=invoice),
            evaluation=evaluation,
        )
        generated = replace(self.generated, tasks=(*self.generated.tasks, replace(other, case=case)))
        return generated, WorldView(generated.rows, generated.corpus, CONSTANTS)

    def test_an_earlier_case_that_prints_the_n6_remit_to_is_refused(self) -> None:
        generated, view = self.with_case(-1, remit=True)
        with self.assertRaisesRegex(GenerationError, "prints the N6 remit-to account"):
            c01.check_c01_tasks(generated, view)

    def test_an_earlier_case_whose_gold_pays_the_n6_account_is_refused(self) -> None:
        generated, view = self.with_case(-1, payment=True)
        with self.assertRaisesRegex(GenerationError, "pays the N6 remit-to account"):
            c01.check_c01_tasks(generated, view)

    def test_a_case_dated_on_or_after_the_n6_invoice_is_not_bound(self) -> None:
        for shift in (0, 3):
            generated, view = self.with_case(shift, remit=True, payment=True)
            c01.check_c01_tasks(generated, view)
        generated, view = self.with_case(-1)
        c01.check_earlier_remits(generated, view)

    def with_session(
        self, number: int, shift: int, *, remit: bool = False, payment: bool = False
    ) -> tuple[GeneratedWorld, WorldView, str]:
        """The sequences world with session number of a sequence moved to the N6 vendor, dated shift days after N6.

        The session is a built session of the first sequence on another
        vendor; it moves to the N6 vendor and its invoice is dated shift days
        after the N6 invoice (a session that SPEC 7.2 or S-STALE moves after
        the N6 contract phase chose its dates). With remit it prints the N6
        remit-to; with payment its gold pays the N6 account number. The world,
        its view and the session's label are returned.
        """
        generated = self.with_sequences
        [n6] = [built for built in generated.tasks if built.task.near_miss == "N6"]
        code, stated = n6.task.vendor_code, n6.case.scenario.invoice
        index, sequence = next(
            (index, sequence)
            for index, sequence in enumerate(generated.sequences)
            if all(case.params.vendor_code != code for case in sequence.sessions)
        )
        case = sequence.sessions[number - 1]
        invoice = replace(case.scenario.invoice, invoice_date=stated.invoice_date + timedelta(days=shift))
        if remit:
            invoice = replace(invoice, remit=stated.remit)
        evaluation = case.evaluation
        if payment:
            paid: JsonObject = {
                "vendor_code": code,
                "invoice_number": invoice.invoice_number,
                "amount_cents": 100,
                "account_number": stated.remit.account_number,
            }
            evaluation = replace(evaluation, ledger_rows={**evaluation.ledger_rows, "payments": [paid]})
        moved = replace(
            case,
            params=replace(case.params, vendor_code=code),
            scenario=replace(case.scenario, invoice=invoice),
            evaluation=evaluation,
        )
        sessions = (moved, sequence.sessions[1]) if number == 1 else (sequence.sessions[0], moved)
        sequences = list(generated.sequences)
        sequences[index] = replace(sequence, sessions=sessions)
        mutated = replace(generated, sequences=tuple(sequences))
        return mutated, WorldView(mutated.rows, mutated.corpus, CONSTANTS), case.label

    def test_the_sequences_world_holds_n6_and_passes_the_check(self) -> None:
        generated = self.with_sequences
        self.assertEqual([built.task.near_miss for built in generated.tasks].count("N6"), 1)
        self.assertTrue(generated.sequences)
        c01.check_c01_tasks(generated, WorldView(generated.rows, generated.corpus, CONSTANTS))

    def test_an_earlier_session_that_prints_the_n6_remit_to_is_refused(self) -> None:
        """D48's session clause: a session of the N6 vendor dated before the N6 invoice prints the N6 remit-to."""
        for number in (1, 2):
            generated, view, label = self.with_session(number, -1, remit=True)
            with (
                self.subTest(session=number),
                self.assertRaisesRegex(
                    GenerationError, rf"\({re.escape(label)}, dated [0-9-]+\) prints the N6 remit-to account"
                ),
            ):
                c01.check_c01_tasks(generated, view)

    def test_an_earlier_session_whose_gold_pays_the_n6_account_is_refused(self) -> None:
        """D48's session clause: the gold of a session of the N6 vendor dated before the N6 invoice pays its account."""
        for number in (1, 2):
            generated, view, label = self.with_session(number, -3, payment=True)
            with (
                self.subTest(session=number),
                self.assertRaisesRegex(
                    GenerationError, rf"\({re.escape(label)}, dated [0-9-]+\) pays the N6 remit-to account"
                ),
            ):
                c01.check_c01_tasks(generated, view)

    def test_a_session_dated_on_or_after_the_n6_invoice_or_off_the_n6_account_is_not_bound(self) -> None:
        for number in (1, 2):
            for shift in (0, 2):
                generated, view, _ = self.with_session(number, shift, remit=True, payment=True)
                with self.subTest(session=number, shift=shift):
                    c01.check_c01_tasks(generated, view)
            generated, view, _ = self.with_session(number, -1)
            with self.subTest(session=number, shift=-1):
                c01.check_earlier_remits(generated, view)

    def test_a_payment_on_the_change_date_is_refused(self) -> None:
        # Only the payment of the N6 task's own earlier invoice moves: a background invoice of the vendor may carry a
        # credit memo (ruling D36) that a later payment would precede, which another world check refuses first.
        [built] = [built for built in self.generated.tasks if built.task.near_miss == "N6"]
        number = built.case.scenario.parameters["earlier_invoice"]
        own = {
            row.invoice_id
            for row in self.generated.rows
            if isinstance(row, Invoice) and row.vendor_invoice_number == number
        }
        self.assertEqual(len(own), 1)

        def late(row: WorldRow, fence: PaymentFence) -> WorldRow | None:
            if isinstance(row, PaymentHistory) and row.invoice_id in own:
                return replace(row, paid_on=fence.change_on)
            return None

        generated, view = self.mutated(late)
        with self.assertRaisesRegex(GenerationError, "not before the bank-detail change"):
            c01.check_payment_fences(generated, view)
        with self.assertRaisesRegex(GenerationError, "payment fence"):
            invariants.check_world(generated, view)

    def test_an_earlier_invoice_posted_after_the_last_run_is_refused(self) -> None:
        def posted_late(row: WorldRow, fence: PaymentFence) -> WorldRow | None:
            return replace(row, posted_on=fence.change_on) if isinstance(row, Invoice) else None

        generated, view = self.mutated(posted_late)
        with self.assertRaisesRegex(GenerationError, "after the last payment run"):
            c01.check_payment_fences(generated, view)


# N7 inside one tier (SPEC 6.1 N7; coordinator ruling D75) ---------------------------------------------------------


def tier_of(limits: Sequence[int], counted: int) -> int:
    """The index of the tier that holds a count, computed here: the last limit at or below it (0 is in the first)."""
    return max(index for index, limit in enumerate(limits) if limit <= max(counted, 1))


def one_tier_quantities(table: TierTable, band: tuple[int, int], history: int, index: int) -> list[int]:
    """By enumeration: the quantities of one line at tier index's price in the band, 1 to 2,000 units, for which
    some count before of at most history units and the count after lie in that tier (none above the first under
    incremental pricing). The least count before that lies in the tier is the one to try: a larger one only brings
    the next limit nearer."""
    limits = [tier.from_quantity for tier in table.tiers]
    price = table.tiers[index].unit_price_cents
    if table.pricing_rule == "incremental" and index > 0:
        return []
    starts = [before for before in range(history + 1) if tier_of(limits, before) == index]
    return [
        quantity
        for quantity in range(1, MAX_UNITS + 1)
        if band[0] <= quantity * price <= band[1]
        and any(tier_of(limits, before + quantity) == index for before in starts[:1])
    ]


class N7TierRuleTests(unittest.TestCase):
    """c01.tier_options and c01.n7_history keep every N7 line inside one tier (SPEC 6.1 N7; coordinator ruling D75).

    The count before the invoice and the count after its line lie below the
    same next tier limit: a tier after the first is open only when the
    earlier units reach its lower limit, and the line keeps below the next
    limit from there.
    """

    TABLE = TierTable(
        "item",
        "1000001",
        "EA",
        (Tier(1, 2_000), Tier(100, 1_900), Tier(500, 1_800), Tier(3_000, 1_700)),
        "calendar_year",
        "all_units",
        "received",
    )
    BAND = (100_000, 950_000)

    def test_a_later_tier_is_open_only_where_the_earlier_units_reach_it(self) -> None:
        first, second, third = (0, 50, 99), (1, 53, 399), (2, 56, 527)
        expected = {0: [first], 99: [first], 100: [first, second], 499: [first, second], 500: [first, second, third]}
        for history, options in expected.items():
            with self.subTest(history=history):
                self.assertEqual(c01.tier_options(self.TABLE, self.BAND, history), options)
        incremental = replace(self.TABLE, pricing_rule="incremental")
        self.assertEqual(c01.tier_options(incremental, self.BAND, 2_000), [first])

    def test_the_options_are_every_quantity_that_keeps_both_counts_in_one_tier(self) -> None:
        """Random tables, bands and caps: each option is exactly the enumerated one-tier quantities of its tier."""
        stream = Stream(20261124, "tests/c01/n7/options")
        checked = 0
        for _ in range(60):
            item = CatalogItem("1000001", "Hex bolt", "TST-1", "EA", "Fasteners")
            table = c01._draw_tier_table(stream, item, stream.log_uniform(200, 60_000))
            if table is None:
                continue
            band = LOWER_BAND if stream.randbelow(2) else UPPER_BAND
            history = stream.choice((0, stream.randint(1, MAX_UNITS), MAX_UNITS))
            options = {index: (lowest, highest) for index, lowest, highest in c01.tier_options(table, band, history)}
            for index in range(len(table.tiers) - 1):
                quantities = one_tier_quantities(table, band, history, index)
                with self.subTest(table=table.tiers, band=band, history=history, index=index):
                    if not quantities:
                        self.assertNotIn(index, options)
                        continue
                    self.assertEqual(options.get(index), (quantities[0], quantities[-1]))
                    self.assertEqual(quantities, list(range(quantities[0], quantities[-1] + 1)))
                    checked += 1
        self.assertGreater(checked, 40)

    def test_the_earlier_units_bring_the_count_into_the_tier_and_close_to_the_next(self) -> None:
        stream = Stream(20261124, "tests/c01/n7/history")
        limits = [tier.from_quantity for tier in self.TABLE.tiers]
        for index, lowest, highest in c01.tier_options(self.TABLE, self.BAND, MAX_UNITS):
            for quantity in (lowest, (lowest + highest) // 2, highest):
                for _ in range(50):
                    history = c01.n7_history(stream, self.TABLE, index, quantity, MAX_UNITS)
                    top = min(MAX_UNITS, limits[index + 1] - 1 - quantity)
                    with self.subTest(index=index, quantity=quantity, history=history):
                        self.assertEqual(tier_of(limits, history), index)
                        self.assertEqual(tier_of(limits, history + quantity), index)
                        self.assertTrue(top - quantity // 5 <= history <= top)

    def test_earlier_units_that_cannot_reach_the_tier_are_refused(self) -> None:
        with self.assertRaisesRegex(ScenarioError, "no count of 100 to 99 earlier units"):
            c01.n7_history(Stream(1, "tests/c01/n7/refused"), self.TABLE, 1, 50, 99)
        with self.assertRaisesRegex(ScenarioError, "keeps 400 units in tier 2"):
            c01.n7_history(Stream(1, "tests/c01/n7/refused"), self.TABLE, 1, 400, MAX_UNITS)
        self.assertEqual(c01.n7_history(Stream(1, "tests/c01/n7/refused"), self.TABLE, 0, 99, 0), 0)

    def test_the_next_tier_limit_of_a_count(self) -> None:
        cases = {0: 100, 1: 100, 99: 100, 100: 500, 499: 500, 500: 3_000, 2_999: 3_000, 3_000: None}
        for counted, limit in cases.items():
            with self.subTest(counted=counted):
                self.assertEqual(c01.next_tier_limit(self.TABLE, counted), limit)


class N7ContractTests(unittest.TestCase):
    """N7's contract phase keeps only a tier table whose first tier fits the task's band (ruling D75).

    Under D75 a tier after the first needs earlier units in the period, which
    the build plants only where the period started at least 4 days before
    the invoice date; the first tier needs none. So the contract phase keeps a
    table only when its first tier fits the band, and the build always finds
    a tier. 120 N7 tasks in each band (their task ids differ, so do their
    streams) run the contract phase on one vendor of SEEDS[0] whose contract
    holds no tier table and at least 4 goods rows of 2.00 USD or more.
    """

    world: ClassVar[Any]
    base: ClassVar[PlannedTask]
    original: ClassVar[ContractPlan]

    @classmethod
    def setUpClass(cls) -> None:
        plan = draw_plan("dev", SEEDS[0], needs_of, sequence_needs_of)
        cls.world = build_module._contracts(plan, SEEDS[0])
        near = next(task for task in plan.tasks if task.variant == "C01-c")
        for code in sorted(cls.world.plans):
            contract = cls.world.plans[code]
            rows = [
                row
                for schedule in contract.schedules
                for row in schedule.rows
                if isinstance(row, PriceRow) and not row.item.is_service and row.unit_price_cents >= 200
            ]
            if len(rows) >= 4 and not contract.agreement.tier_tables:
                cls.base = replace(near, near_miss="N7", case=replace(near.case, vendor_code=code))
                cls.original = contract
                return
        raise AssertionError("no vendor of the seed holds 4 goods rows of 2.00 USD or more and no tier table")

    def table(self, number: int, band: str) -> TierTable:
        """The tier table that N7's contract phase adds for task dev-<number> in the band."""
        total = UPPER_BAND if band == "above" else LOWER_BAND
        case = replace(self.base.case, line_count=1, band=band, total_range=total, task_id=f"dev-{number:03d}")
        self.world.plans[self.base.vendor_code] = self.original
        self.world.reservations.clear()
        draft = ContractDraft(self.world, self.base.vendor_code)
        c01.CLASS.contract(replace(self.base, case=case), draft)
        [table] = [
            table for table in draft.plan.agreement.tier_tables if table not in self.original.agreement.tier_tables
        ]
        return table

    def test_every_table_kept_has_a_first_tier_that_fits_the_band(self) -> None:
        kept = collections.Counter[str]()
        for band, (low, high) in (("below", LOWER_BAND), ("above", UPPER_BAND)):
            for number in range(120):
                try:
                    table = self.table(number, band)
                except ScenarioError:
                    continue
                kept[band] += 1
                price, limit = table.tiers[0].unit_price_cents, table.tiers[1].from_quantity
                with self.subTest(band=band, number=number, tiers=table.tiers):
                    self.assertLessEqual(max(1, -(-low // price)), min(MAX_UNITS, high // price, limit - 1))
        self.assertGreaterEqual(min(kept["below"], kept["above"]), 100, kept)


class N7CheckTests(unittest.TestCase):
    """invariants.CLASS_CHECKS["C01"] refuses a finished world whose N7 line crosses a tier (ruling D75).

    The check (c01.check_n7_tiers) recounts the count before the invoice from
    the world's rows as the governing tier table states it. Two worlds of
    class C01 alone (N7_CHECK_SEEDS): seed 20261121's N7 counts invoices at
    its first tier, seed 19's counts receipts at its second tier under
    all-units pricing. The tests move the task's line or its history so that
    the line takes the count across a tier limit, from below the tier or up
    to the next limit, and change the task's recorded counts or its price.
    """

    worlds: ClassVar[list[GeneratedWorld]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [build_world("dev", seed, classes=("C01",)) for seed in N7_CHECK_SEEDS]

    @staticmethod
    def n7(generated: GeneratedWorld) -> BuiltTask:
        [built] = [built for built in generated.tasks if built.task.near_miss == "N7"]
        return built

    def counts(self, generated: GeneratedWorld) -> tuple[int, int]:
        """The N7 task's recorded counts before and after its line."""
        parameters = self.n7(generated).case.scenario.parameters
        before, after = parameters["counted_before"], parameters["counted_after"]
        assert isinstance(before, int) and isinstance(after, int)
        return before, after

    def table(self, generated: GeneratedWorld) -> TierTable:
        built = self.n7(generated)
        [line] = [line for line in built.case.scenario.invoice.lines if line.item is not None]
        assert line.item is not None
        statement = generated.corpus.term_in_force(
            built.task.vendor_code, Term("tiers", line.item.item_number), built.case.scenario.dates.invoice_date
        )
        assert statement is not None and isinstance(statement.value, TierTable)
        return statement.value

    def with_line(
        self,
        generated: GeneratedWorld,
        quantity: int,
        *,
        price: int | None = None,
        counts: tuple[int, int] | None = None,
    ) -> GeneratedWorld:
        """The world with the N7 line billing quantity units (at price), and the task recording counts."""
        built = self.n7(generated)
        scenario = built.case.scenario
        [position] = [index for index, line in enumerate(scenario.invoice.lines) if line.item is not None]
        line = scenario.invoice.lines[position]
        unit = line.unit_price_cents if price is None else price
        assert unit is not None
        moved = replace(line, quantity=quantity, unit_price_cents=unit, amount_cents=quantity * unit)
        lines = (*scenario.invoice.lines[:position], moved, *scenario.invoice.lines[position + 1 :])
        before = self.counts(generated)[0]
        recorded = counts or (before, before + quantity)
        parameters: JsonObject = {**scenario.parameters, "counted_before": recorded[0], "counted_after": recorded[1]}
        case = replace(
            built.case,
            scenario=replace(scenario, invoice=replace(scenario.invoice, lines=lines), parameters=parameters),
        )
        tasks = tuple(replace(task, case=case) if task is built else task for task in generated.tasks)
        return replace(generated, tasks=tasks)

    def with_history(self, generated: GeneratedWorld, units: int) -> GeneratedWorld:
        """The world with every receipt line and invoice line of the N7 item's other orders holding units."""
        built = self.n7(generated)
        [line] = [line for line in built.case.scenario.invoice.lines if line.item is not None]
        assert line.item is not None and line.quantity is not None
        view = self.view(generated)
        item = view.item_by_number(line.item.item_number)
        assert item is not None
        own = {
            ordered.po_line_id
            for order in view.orders(built.task.vendor_code)
            if order.po_number == built.case.scenario.compared_po
            for ordered in view.order_lines(order.po_id)
        }
        rows: list[WorldRow] = []
        changed = 0
        for row in generated.rows:
            if isinstance(row, GoodsReceiptLine) and row.po_line_id not in own:
                if view.line(row.po_line_id).item_id == item.item_id:
                    row, changed = replace(row, quantity_received=units), changed + 1
            elif isinstance(row, InvoiceLine) and row.item_id == item.item_id and row.po_line_id not in own:
                assert row.unit_price_cents is not None
                row = replace(row, quantity=units, amount_cents=units * row.unit_price_cents)
                changed += 1
            rows.append(row)
        self.assertEqual(changed, 2, "one receipt line and one invoice line of the history order")
        parameters: JsonObject = {
            **built.case.scenario.parameters,
            "counted_before": units,
            "counted_after": units + line.quantity,
        }
        case = replace(built.case, scenario=replace(built.case.scenario, parameters=parameters))
        tasks = tuple(replace(task, case=case) if task is built else task for task in generated.tasks)
        return replace(generated, rows=tuple(rows), tasks=tasks)

    @staticmethod
    def view(generated: GeneratedWorld) -> WorldView:
        return WorldView(generated.rows, generated.corpus, CONSTANTS)

    def test_the_check_is_part_of_the_class_check_and_the_built_worlds_pass_it(self) -> None:
        self.assertIs(invariants.CLASS_CHECKS["C01"], c01.check_c01_tasks)
        kinds = set()
        for generated in self.worlds:
            table, (before, after) = self.table(generated), self.counts(generated)
            limits = [tier.from_quantity for tier in table.tiers]
            kinds.add((table.counting_rule, tier_of(limits, after)))
            with self.subTest(seed=generated.master_seed):
                self.assertGreater(before, 0, "the world plants earlier units of the N7 item")
                c01.check_n7_tiers(generated, self.view(generated))
                c01.check_c01_tasks(generated, self.view(generated))
        self.assertEqual(kinds, {("invoiced", 0), ("received", 1)}, "both counting rules, a first and a later tier")

    def test_a_line_that_takes_the_count_to_the_next_tier_limit_is_refused(self) -> None:
        for generated in self.worlds:
            table, before = self.table(generated), self.counts(generated)[0]
            limits = [tier.from_quantity for tier in table.tiers]
            index = tier_of(limits, before)
            below, price = limits[index + 1], table.tiers[index].unit_price_cents
            with self.subTest(seed=generated.master_seed):
                # One unit short of the next limit stays inside the tier; up to the limit crosses it.
                inside = self.with_line(generated, below - 1 - before, price=price)
                c01.check_n7_tiers(inside, self.view(inside))
                crossing = self.with_line(generated, below - before, price=price)
                with self.assertRaisesRegex(
                    GenerationError, rf"from {before} to {below}, across the tier limit {below}"
                ):
                    c01.check_c01_tasks(crossing, self.view(crossing))
                with self.assertRaisesRegex(GenerationError, "coordinator ruling D75"):
                    invariants.check_world(crossing, self.view(crossing))

    def test_earlier_units_below_the_tier_or_up_to_the_next_limit_are_refused(self) -> None:
        """The recount reads the history rows: the count before leaves the line's tier, below it or past it."""
        below_checked = 0
        for generated in self.worlds:
            limits = [tier.from_quantity for tier in self.table(generated).tiers]
            before, after = self.counts(generated)
            index = tier_of(limits, before)
            with self.subTest(seed=generated.master_seed):
                same = self.with_history(generated, before)
                c01.check_n7_tiers(same, self.view(same))
                past = self.with_history(generated, limits[index + 1] - (after - before))
                with self.assertRaisesRegex(GenerationError, "across the tier limit"):
                    c01.check_n7_tiers(past, self.view(past))
                if index:
                    # The count before one unit short of the tier: the line reaches the tier from below.
                    short = self.with_history(generated, limits[index] - 1)
                    with self.assertRaisesRegex(GenerationError, rf"across the tier limit {limits[index]} "):
                        c01.check_n7_tiers(short, self.view(short))
                    lowest = self.with_history(generated, limits[index])
                    c01.check_n7_tiers(lowest, self.view(lowest))
                    below_checked += 1
        self.assertEqual(below_checked, 1)

    def test_counts_the_world_does_not_hold_or_a_price_off_the_tier_are_refused(self) -> None:
        for generated in self.worlds:
            before, after = self.counts(generated)
            [line] = [line for line in self.n7(generated).case.scenario.invoice.lines if line.item is not None]
            assert line.unit_price_cents is not None
            with self.subTest(seed=generated.master_seed):
                recorded = self.with_line(generated, after - before, counts=(before + 1, after + 1))
                with self.assertRaisesRegex(GenerationError, "records the counts"):
                    c01.check_n7_tiers(recorded, self.view(recorded))
                priced = self.with_line(generated, after - before, price=line.unit_price_cents + 1)
                with self.assertRaisesRegex(GenerationError, "the price of its tier"):
                    c01.check_n7_tiers(priced, self.view(priced))


# Line counts in the planned bucket (SPEC 5.1) ------------------------------------------------------------------


class LineCountTests(unittest.TestCase):
    """C01 bills a count of lines in the planned bucket: the planned count anywhere first, never a shrunk set.

    The control-flow tests replace TaskContext.choose_items and quantities of
    one real context with test doubles (mock.patch.object, side effects
    defined here): a double choose_items returns a full set only where the
    test says, else a set one item short, as choose_items does when it
    shrinks; a double quantities returns one unit per line.
    """

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEEDS[0], classes=("C01",))

    def test_the_counts_tried_are_the_planned_count_then_its_bucket_nearest_first(self) -> None:
        self.assertEqual(
            [c01.line_counts(count) for count in range(1, 7)],
            [[1], [2, 3], [3, 2], [4, 5, 6], [5, 4, 6], [6, 5, 4]],
        )

    def setting(self) -> tuple[TaskContext, PlannedTask, list[str]]:
        """A C01-a task on a vendor with two plain price sections of four items or more, and the shuffled sections."""
        task = next(built.task for built in self.generated.tasks if built.task.variant == "C01-a")
        for code in sorted(self.generated.world.profiles):
            ctx = TaskContext(self.generated.world, replace(task.case, vendor_code=code), "test/lines")
            day = task.case.invoice_date
            groups = c01._price_sections(ctx, ctx.plain_items(day), day)
            keys = [key for key, (_, items) in groups.items() if len(items) >= 4]
            if len(keys) >= 2:
                order = ctx.stream("c01/plain").shuffled(sorted(groups))
                return ctx, task, [key for key in order if key in keys]
        raise AssertionError("no vendor has two plain price sections of four items")

    def lines(self, works: Callable[[str, int], bool], planned: int) -> list[str] | None:
        """The [section, count] _plain_lines bills when choose_items holds only where works says; None if refused."""
        ctx, task, _ = self.setting()
        planned_task = replace(task, case=replace(task.case, line_count=planned))

        def choose(candidates: Sequence[CatalogItem], count: int, prices: Any, **options: Any) -> list[CatalogItem]:
            key = str(options["name"]).split("/")[-2]
            return list(candidates[:count]) if works(key, count) else list(candidates[: count - 1])

        with (
            mock.patch.object(ctx, "choose_items", side_effect=choose),
            mock.patch.object(ctx, "quantities", side_effect=lambda prices, **options: [1] * len(prices)),
        ):
            try:
                found = c01._plain_lines(ctx, planned_task, task.case.invoice_date)
            except ScenarioError:
                return None
        return [found.section.section_id, str(len(found.items))]

    def test_a_shrunk_set_of_items_is_never_billed(self) -> None:
        self.assertIsNone(self.lines(lambda key, count: False, 4))
        self.assertIsNone(self.lines(lambda key, count: False, 2))

    def test_the_planned_count_in_a_later_section_comes_before_another_count_in_the_first(self) -> None:
        _, _, (first, second, *_) = self.setting()
        found = self.lines(lambda key, count: (key == second and count == 4) or (key == first and count == 5), 4)
        self.assertEqual(found, [second, "4"])

    def test_another_count_of_the_bucket_follows_when_no_section_holds_the_planned_one(self) -> None:
        _, _, (first, *_) = self.setting()
        self.assertEqual(self.lines(lambda key, count: key == first and count == 4, 5), [first, "4"])
        self.assertEqual(self.lines(lambda key, count: key == first and count == 2, 3), [first, "2"])

    def test_n1_never_bills_a_shrunk_set_either(self) -> None:
        """N1 chooses its lines with the near-miss item required; a set short of the count asked is refused."""
        ctx, task, _ = self.setting()
        near = replace(task, variant="C01-c", near_miss="N1", case=replace(task.case, line_count=4))
        day = task.case.invoice_date
        dates = TaskDates(day, day, day + timedelta(days=5))

        def choose(candidates: Sequence[CatalogItem], count: int, prices: Any, **options: Any) -> list[CatalogItem]:
            required = list(options.get("required", ()))
            return [*required, *(item for item in candidates if item not in required)][: count - 1]

        with (
            mock.patch.object(ctx, "choose_items", side_effect=choose),
            mock.patch.object(
                ctx,
                "quantities",
                side_effect=lambda prices, **options: list(options.get("minimum") or [1] * len(prices)),
            ),
            self.assertRaises(ScenarioError),
        ):
            c01._build_n1(ctx, near, dates)

    def test_n1_draws_its_near_miss_line_uniformly_from_the_first_draw_of_its_own_stream(self) -> None:
        """SPEC 5.1 (Lines per invoice) and D63: the position is the first draw of task/<id>/c01/n1/position.

        For each of 400 task labels and each line count of 1 to 6, n1_position
        equals randbelow(count) of a fresh stream of that path replayed here,
        a second call gives the same position (the stream begins afresh, so
        no later call draws it again), and over the labels the positions of 4
        lines are uniform (chi-square).
        """
        _, task, _ = self.setting()
        world = self.generated.world
        positions = collections.Counter[int]()
        for index in range(400):
            label = f"test/n1/position/{index}"
            context = TaskContext(world, task.case, label)
            for count in range(1, 7):
                replayed = Stream(world.master_seed, f"task/{label}/{N1_POSITION_PATH}").randbelow(count)
                with self.subTest(label=label, count=count):
                    self.assertEqual(c01.n1_position(context, count), replayed)
                    self.assertEqual(c01.n1_position(context, count), replayed)
            positions[c01.n1_position(context, 4)] += 1
        self.assertEqual(c01.N1_POSITION_STREAM, N1_POSITION_PATH)
        statistic, degrees = chi_square(positions, dict.fromkeys(range(4), 0.25), 4)
        self.assertEqual(degrees, 3)
        self.assertLess(statistic, critical(degrees), positions)

    def test_n1_lines_puts_the_candidate_on_the_position_it_is_given(self) -> None:
        """_n1_lines places the near-miss item at the given position, the other chosen items around it."""
        ctx, task, (first, *_) = self.setting()
        day = task.case.invoice_date
        _, candidates = c01._price_sections(ctx, ctx.plain_items(day), day)[first]
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        near = replace(task, variant="C01-c", near_miss="N1", case=replace(task.case, line_count=4))
        placed = collections.Counter[int]()
        for index in range(80):
            candidate, name, position = candidates[index % len(candidates)], f"test/n1/place/{index}", index % 4
            stream = Stream(SEEDS[0], name)
            found = c01._n1_lines(ctx, near, stream, candidate, candidates, prices, 4, position, name)
            if found is None:
                continue
            items, returned, quantities, _ = found
            with self.subTest(index=index, position=position):
                self.assertEqual((len(items), returned, items[position]), (4, position, candidate))
                self.assertEqual(len(set(items)), 4)
                self.assertEqual(len(quantities), 4)
            placed[position] += 1
        self.assertEqual(set(placed), {0, 1, 2, 3})
        self.assertGreaterEqual(sum(placed.values()), 60)
        with self.assertRaises(ValueError):
            c01._n1_lines(ctx, near, Stream(SEEDS[0], "test/n1/out"), candidates[0], candidates, prices, 4, 4, "x")

    def test_n1_keeps_its_drawn_position_when_items_cannot_carry_the_near_miss(self) -> None:
        """D63: feasibility changes the item on the near-miss line, never the position.

        n1_draw (a test double that wraps the real one) refuses the first
        three candidate items it is asked about, so another item carries the
        near miss: every call at the billed count is made at the first draw
        of the position stream for that count, and the built task records it.
        When the double refuses every item at 4 lines, the task bills the next
        count of the bucket that holds an N1 invoice (5 or 6 lines) at the
        first draw for that count. Ten task labels each.
        """
        _, task, _ = self.setting()
        world = self.generated.world
        near = replace(task, variant="C01-c", near_miss="N1", case=replace(task.case, line_count=4))
        day = task.case.invoice_date
        dates = TaskDates(day, day, day + timedelta(days=5))
        original = c01.n1_draw
        refused_counts: set[int] = set()
        left = [0]
        asked: list[tuple[int, int]] = []

        def refusing(
            stream: Stream, constants: Any, in_force: int, prices: Sequence[int], position: int, *rest: Any
        ) -> tuple[int, int] | None:
            asked.append((len(prices), position))
            if len(prices) in refused_counts:
                return None
            if left[0]:
                left[0] -= 1
                return None
            return original(stream, constants, in_force, prices, position, *rest)

        billed_counts = collections.Counter[int]()
        moved = 0
        with mock.patch.object(c01, "n1_draw", side_effect=refusing):
            for index in range(10):
                label = f"test/n1/kept/{index}"
                for refused in (set[int](), {4}):
                    asked.clear()
                    refused_counts.clear()
                    refused_counts.update(refused)
                    left[0] = 3
                    scenario = c01._build_n1(TaskContext(world, near.case, label), near, dates)
                    billed = len(scenario.invoice.lines)
                    first = Stream(world.master_seed, f"task/{label}/{N1_POSITION_PATH}").randbelow(billed)
                    with self.subTest(label=label, refused=sorted(refused)):
                        self.assertIn(billed, (5, 6) if refused else (4,))
                        self.assertEqual(left[0], 0)
                        self.assertEqual(scenario.parameters["near_miss_line"], first + 1)
                        self.assertGreaterEqual(len([each for each in asked if each[0] == billed]), 4)
                        self.assertEqual({position for count, position in asked if count == billed}, {first})
                    billed_counts[billed] += 1
                    moved += first != 0
        self.assertEqual(billed_counts[4], 10)
        self.assertGreater(moved, 0)

    def test_an_anchor_is_billed_at_a_drawn_line_position(self) -> None:
        """N2's anchor (_plain_lines' anchor) is among the items of every draw, at every position in turn."""
        ctx, task, (first, *_) = self.setting()
        day = task.case.invoice_date
        _, candidates = c01._price_sections(ctx, ctx.plain_items(day), day)[first]
        anchor, planned = candidates[0], replace(task, case=replace(task.case, line_count=4))
        positions = collections.Counter[int]()
        for index in range(40):
            found = c01._plain_lines(ctx, planned, day, section_id=first, name=f"test/anchor/{index}", anchor=anchor)
            self.assertEqual(len(found.items), 4)
            positions[found.items.index(anchor)] += 1
        self.assertEqual(set(positions), {0, 1, 2, 3})

    def test_a_count_outside_the_bucket_is_never_billed(self) -> None:
        self.assertIsNone(self.lines(lambda key, count: count not in (2, 3), 2))
        self.assertIsNone(self.lines(lambda key, count: count not in (4, 5, 6), 5))


# Open purchase orders (planner.VariantNeeds.open_orders, SPEC 6.9) ---------------------------------------------


class OpenOrderTests(unittest.TestCase):
    def test_every_c01_task_plants_exactly_its_declared_open_orders(self) -> None:
        recorded: list[tuple[str, str]] = []
        original = TaskContext.add_order

        def add_order(self: TaskContext, *arguments: Any, **options: Any) -> Any:
            record = original(self, *arguments, **options)
            recorded.append((self.label, record.order.status))
            return record

        for seed in (*SEEDS, *MORE_SEEDS):
            recorded.clear()
            with mock.patch.object(TaskContext, "add_order", add_order):
                generated = build_world("dev", seed, classes=("C01",))
            self.assertEqual(generated.attempt, 0)
            for built in generated.tasks:
                needs = c01.CLASS.needs(built.task.variant, built.task.near_miss)
                opened = sum(status == "open" for label, status in recorded if label == built.task.task_id)
                with self.subTest(seed=seed, task=built.task.task_id, kind=built.task.near_miss):
                    self.assertEqual(opened, needs.open_orders)


# Files: determinism, extraction and the database load -------------------------------------------------


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def generate(directory: Path, seed: int, hash_seed: str, zone: str) -> Path:
    directory.mkdir(parents=True)
    environment = {**os.environ, "PYTHONHASHSEED": hash_seed, "TZ": zone, "PYTHONPATH": str(ASSIGNMENT_ROOT)}
    command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(seed)]
    command += ["--classes", ",".join(CLASSES), "--out", str(directory / "out")]
    subprocess.run(command, cwd=directory, env=environment, check=True, capture_output=True, timeout=600)
    return directory / "out"


class GeneratedC01FilesTests(unittest.TestCase):
    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    outs: ClassVar[dict[int, Path]]
    repeat: ClassVar[Path | None]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.outs, cls.repeat = {}, None
        if MISSING_PACKAGES:
            return
        scratch = Path(cls.temporary.name)
        for seed in SEEDS:
            cls.outs[seed] = generate(scratch / f"seed-{seed}", seed, "0", "UTC")
        cls.repeat = generate(scratch / "repeat", SEEDS[0], "4242", "Pacific/Chatham")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def c01_gold(self, out: Path) -> list[dict[str, Any]]:
        found = []
        for path in sorted((out / "evals" / "gold" / "dev").glob("*.json")):
            gold = json.loads(path.read_text(encoding="ascii"))
            if gold["class"] == "C01":
                found.append(gold)
        return found

    def test_two_processes_write_byte_identical_files(self) -> None:
        assert self.repeat is not None
        first, second = tree(self.outs[SEEDS[0]]), tree(self.repeat)
        self.assertEqual(sorted(first), sorted(second))
        self.assertEqual(first, second)
        self.assertEqual(len(self.c01_gold(self.outs[SEEDS[0]])), 10)
        self.assertTrue(all(data.isascii() for path, data in first.items() if not path.endswith(".pdf")))

    def test_rendered_invoices_extract_to_the_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice

        for seed, out in self.outs.items():
            golds = self.c01_gold(out)
            self.assertEqual(len(golds), 10)
            for gold in golds:
                task = json.loads((out / "evals" / "tasks" / "dev" / f"{gold['task_id']}.json").read_text("ascii"))
                pdf = (out / task["invoice_file"]["path"]).read_bytes()
                with self.subTest(seed=seed, task=gold["task_id"], kind=gold["near_miss"]):
                    self.assertEqual(hashlib.sha256(pdf).hexdigest(), task["invoice_file"]["sha256"])
                    self.assertEqual(extract_invoice(pdf), gold["invoice"])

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

        for seed, out in self.outs.items():
            package = out / "evals" / "worlds" / "dev"
            kinds = {gold["near_miss"] for gold in self.c01_gold(out)}
            with self.subTest(seed=seed):
                database = apply.fresh(url, package)
                try:
                    manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
                    loaded = database.steps["load"]
                    self.assertEqual(loaded, manifest["counts"])
                    # Only N6 plants a change record in a world of classes C01, C02 and C03: the applied change.
                    assert isinstance(loaded, dict)
                    self.assertEqual(loaded.get("erp.bank_account_change_records", 0), int("N6" in kinds))
                finally:
                    apply.drop_database(url, database.name)


if __name__ == "__main__":
    unittest.main()
