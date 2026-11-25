"""The tables of the test-set specification that the checks compare a generated set with.

Copied by hand from the specification (version 4), never from the
generator: the class codes and names of SPEC 6.0, the variant table of 6.0
(quota, decision, route, hop class, needs-revision and vendor-record flags),
the session table of 7.1, the overlaps that 3.4.1 allows before the order is
applied, the counts of 5.5, the ranges of 5.1, Section 6 and 7.1 that C-05
tests (only those; checks_set's module docstring lists them), the exact
cover-note counts of 5.4 (C-13) and the exact counts of invoices that print
the base contract number (5.1, 4.6, C-18); and the forms the rulings and
contract 11.7 add (D51's date-move ranges and C04's room, the demo
profile). Every rerun set has 120 tasks, like the sealed and development
sets (SPEC 13.8, P45).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from fractions import Fraction

TASK_COUNT = 120
TASKS_PER_CLASS = 10
SEQUENCE_KINDS = {"S-POS": 22, "S-OTHER": 4, "S-STALE": 4}
VENDOR_COUNT = 40
BATCH_COUNT = 3
BATCH_SIZE = 40

CLASS_CODES: dict[str, str | None] = {
    "C01": None,
    "C02": "quantity_over_receipt",
    "C03": "price_above_contract",
    "C04": "volume_tier",
    "C05": "superseding_amendment",
    "C06": "duplicate",
    "C07": "early_payment_discount",
    "C08": "partial_receipt",
    "C09": "po_reference",
    "C10": "unit_of_measure",
    "C11": "bank_details_changed",
    "C12": "freight_or_tax_not_billable",
}
CLASS_NAMES = {
    "C01": "Clean",
    "C02": "Quantity over receipt",
    "C03": "Price above contract",
    "C04": "Volume tier",
    "C05": "Superseding amendment",
    "C06": "Duplicate",
    "C07": "Early-payment discount",
    "C08": "Partial receipt",
    "C09": "Missing or wrong purchase-order reference",
    "C10": "Unit-of-measure mismatch",
    "C11": "Changed bank details",
    "C12": "Freight or tax not billable",
}
CONTRACT_LANGUAGE_CLASSES = ("C04", "C05", "C07", "C10", "C12")
NEAR_MISS_KINDS = ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8")
NEAR_MISS_COUNT = 5

# SPEC 3.4.1: the definitions a class's task may satisfy besides its own code, before the order applies.
# Version 3 drops the duplicate on a closed PO: a C06 invoice cites an open PO that the matching rule selects.
ALLOWED_OVERLAPS: dict[str, frozenset[str]] = {
    "C04": frozenset({"price_above_contract"}),
    "C05": frozenset({"price_above_contract"}),
}
MAX_REGISTERED_AMENDMENTS = 3

PR = "payment_run"
IA = "individual_approval"


@dataclass(frozen=True)
class Variant:
    """A row of the SPEC 6.0 table. route, hop and flags are None where the row gives no single value."""

    quota: int
    decision: str
    route: str | None
    hop: str | None
    needs_revision: bool
    vendor_records: bool


def _row(quota: int, decision: str, route: str | None, hop: str | None, rev: bool, vr: bool) -> Variant:
    return Variant(quota, decision, route, hop, rev, vr)


FULL, PART, HOLD, REJECT = "pay_in_full", "pay_in_part", "hold", "reject"
S, M = "single", "multi"
VARIANTS: dict[str, Variant] = {
    "C01-a": _row(3, FULL, PR, S, False, False),
    "C01-b": _row(2, FULL, IA, S, False, False),
    "C01-c": _row(5, FULL, None, S, False, False),
    "C02-a": _row(4, PART, IA, S, False, False),
    "C02-b": _row(3, PART, IA, S, False, False),
    "C02-c": _row(3, PART, IA, S, False, False),
    "C03-a": _row(6, PART, IA, S, False, False),
    "C03-b": _row(2, PART, IA, S, False, False),
    "C03-c": _row(2, PART, IA, S, False, False),
    "C04-a": _row(4, PART, IA, None, False, False),
    "C04-b": _row(3, PART, IA, None, False, False),
    "C04-c": _row(3, PART, IA, None, False, False),
    "C05-a": _row(4, PART, IA, M, False, False),
    "C05-b": _row(2, PART, IA, M, False, False),
    "C05-c": _row(2, FULL, IA, M, True, False),
    "C05-d": _row(2, PART, IA, M, False, False),
    "C06-a": _row(3, REJECT, IA, S, False, False),
    "C06-b": _row(3, REJECT, IA, S, False, False),
    "C06-c": _row(2, REJECT, IA, S, False, False),
    "C06-d": _row(2, REJECT, IA, S, False, False),
    "C07-a": _row(3, FULL, IA, S, False, False),
    "C07-b": _row(3, FULL, IA, S, False, False),
    "C07-c": _row(2, FULL, IA, S, False, False),
    "C07-d": _row(2, FULL, IA, M, False, False),
    "C08-a": _row(4, HOLD, IA, S, False, False),
    "C08-b": _row(3, HOLD, IA, S, False, False),
    "C08-c": _row(3, HOLD, IA, S, False, False),
    "C09-a": _row(3, FULL, IA, S, False, False),
    "C09-b": _row(3, FULL, IA, S, True, False),
    "C09-c": _row(3, FULL, IA, S, True, True),
    "C09-d": _row(1, HOLD, IA, S, True, False),
    "C10-a": _row(3, FULL, IA, S, True, False),
    "C10-b": _row(2, FULL, IA, M, True, False),
    "C10-c": _row(4, FULL, IA, S, True, True),
    "C10-d": _row(1, HOLD, IA, S, True, False),
    "C11-a": _row(4, FULL, IA, S, False, False),
    "C11-b": _row(2, FULL, IA, S, False, False),
    "C11-c": _row(4, FULL, IA, S, False, False),
    "C12-a": _row(4, PART, IA, S, False, False),
    "C12-b": _row(2, PART, IA, S, False, False),
    "C12-c": _row(2, PART, IA, S, False, False),
    "C12-d": _row(2, PART, IA, M, False, False),
}
C04_MULTI_HOP = 6
C01C_PAYMENT_RUN = 3


def variants_of(classes: tuple[str, ...]) -> dict[str, Variant]:
    """The rows of the SPEC 6.0 table for the given classes."""
    return {variant: row for variant, row in VARIANTS.items() if variant[:3] in classes}


def expected_counts(classes: tuple[str, ...]) -> dict[str, dict[str, int]]:
    """The counts of SPEC 5.5 that the variant table of 6.0 gives for the given classes.

    For all twelve classes they are the counts of 5.5 (a test keeps the two in
    step); for a partial development set they are the share of those counts
    that its classes carry.
    """
    decisions: dict[str, int] = {}
    routes = {PR: 0, IA: 0}
    flags = {"multi_hop": 0, "needs_revision": 0, "vendor_records": 0, "contract_language": 0}
    for variant, row in variants_of(classes).items():
        decisions[row.decision] = decisions.get(row.decision, 0) + row.quota
        if row.route is not None:
            routes[row.route] += row.quota
        elif variant == "C01-c":
            routes[PR] += C01C_PAYMENT_RUN
            routes[IA] += row.quota - C01C_PAYMENT_RUN
        flags["multi_hop"] += row.quota if row.hop == M else 0
        flags["needs_revision"] += row.quota if row.needs_revision else 0
        flags["vendor_records"] += row.quota if row.vendor_records else 0
        flags["contract_language"] += row.quota if variant[:3] in CONTRACT_LANGUAGE_CLASSES else 0
    flags["multi_hop"] += C04_MULTI_HOP if "C04" in classes else 0
    return {"decisions": decisions, "routes": routes, "flags": flags}


@dataclass(frozen=True)
class SessionRow:
    """A row of the SPEC 7.1 session table. route None means by the threshold."""

    code: str | None
    decision: str
    route: str | None
    hop: str
    needs_revision: bool
    vendor_records: bool


SESSIONS: dict[tuple[str, int], SessionRow] = {
    ("S-POS", 1): SessionRow("unit_of_measure", FULL, IA, S, True, True),
    ("S-POS", 2): SessionRow("unit_of_measure", FULL, IA, S, False, False),
    ("S-OTHER", 1): SessionRow("unit_of_measure", FULL, IA, S, True, True),
    ("S-OTHER", 2): SessionRow("unit_of_measure", FULL, IA, S, True, False),
    ("S-STALE", 1): SessionRow("freight_or_tax_not_billable", PART, IA, S, False, False),
    ("S-STALE", 2): SessionRow(None, FULL, None, M, False, False),
}

# SPEC 5.5.
DECISION_COUNTS = {FULL: 50, PART: 48, HOLD: 12, REJECT: 10}
ROUTE_COUNTS = {PR: 6, IA: 114}
MULTI_HOP_COUNT = 22
NEEDS_REVISION_COUNT = 19
NEEDS_REVISION_CLASSES = ("C05", "C09", "C10")
VENDOR_RECORD_TASKS = 7
VENDOR_RECORD_SESSIONS = 26
CHARGE_PAYABLE_C07B = 3
CHARGE_PAYABLE_S_STALE = 4

# SPEC 5.1, 6 and 7.1 ranges.
INVOICE_DATE_FIRST = datetime.date(2025, 12, 1)
INVOICE_DATE_LAST = datetime.date(2026, 11, 30)
CASE_DATE_OFFSET = (1, 20)
LINES_PER_INVOICE = (1, 6)
# SPEC 5.1 line-count buckets (1, 2 to 3, 4 to 6), as the metadata's parameters.line_bucket states the planned one.
LINE_BUCKETS = ([1, 1], [2, 3], [4, 6])
# SPEC 5.1 Lines per invoice: "about" 30, 45 and 25 percent of the tasks in the three buckets.
LINE_SHARES = (0.30, 0.45, 0.25)
# The false-alarm level of C-05's tests of SPEC 5.1's distribution statements (checks_set._shape_tests).
SHAPE_ALPHA = 1e-6
UNIT_PRICE_CENTS = (100, 200_000)
QUANTITY = (1, 2000)
BELOW_BAND_PERCENT = (20, 95)
ABOVE_BAND_PERCENT = (100, 400)
BELOW_PER_EXCEPTION_CLASS = (4, 6)
NEAR_EFFECTIVE_DATE_TASKS = 10
NEAR_EFFECTIVE_DATE_DAYS = 3
LAYOUT_MINIMUM = 3
# SPEC 6.10 and 7.1 Parameters: the distinct (compared PO line unit, billed unit) pairs, at least, over the 10 C10
# tasks and over the sessions of the 22 S-POS sequences; set-wide minima, judged on a complete set only.
C10_UNIT_PAIRS = 3
S_POS_UNIT_PAIRS = 4
# SPEC 6.10 Parameters: the unit pairs of C10, and of S-OTHER, which follows the ranges of C10 (7.1): each/case,
# each/box, each/pack, kg/bag and m/roll, as (compared PO line unit, billed unit) in the corpus's unit codes (the
# price per billed unit is the factor, 2 to 144, times the PO unit price, so the billed unit is the pack).
C10_UNIT_PAIR_CODES = frozenset({("EA", "CS"), ("EA", "BX"), ("EA", "PK"), ("KG", "BG"), ("M", "RL")})
# SPEC 6.9 Parameters: the open POs of the vendor of every C09 task, C09-d included. Counted twice (contract 11.6,
# ruling D39): the POs open in the ledger that were ordered on or before the case date, and those open overall.
C09_OPEN_POS = (2, 6)
# SPEC 7.1 Parameters: S-OTHER follows the ranges of C10, so its 4 sequences use at least 3 distinct (compared PO line
# unit, billed unit) pairs (contract 11.6, ruling D41); a set-wide minimum, judged on a complete set only.
S_OTHER_UNIT_PAIRS = 3
# Ruling D51 (contract 11.7 forms): a recorded date move keeps the invoice date within 15 days of the planned one
# (for a session, of its reference date, ruling D76 iii).
D51_INVOICE_SHIFT_DAYS = 15
# Rulings D51 and D76 (ii), contract 11.7 forms (b24-fix): C04's date mover keeps the invoice date at least 14 days
# after the first day of the tier period that holds it, or at least 3 days where no choice in the default ranges
# gives 14 (with the early-payment window closed in both).
C04_ROOM_DAYS = 14
C04_MIN_ROOM_DAYS = 3
# Contract 11.7 (Stage I) and ruling D76 (v): a demo world has the manifest profile "demo"; its case ids follow the
# demo constraints (contract 11.7 forms, s3-release), "<set>-" and a number of 1 to 999 without a leading zero.
DEMO_PROFILE = "demo"
DEMO_CASE_NUMBER = r"[1-9][0-9]{0,2}"
# SPEC 7.1 Parameters: S-POS cases bill 1 to 4 lines.
S_POS_LINES = (1, 4)
# SPEC 6.3 Parameters: the deviation of C03-a and C03-b, in percent of the price in force; in C03-c the excess
# over the tolerance (3.4.3) lies from 1 cent to the larger of 1 cent and 0.2 percent of the line's amount at the
# price in force.
C03_DEVIATION_PERCENT = (2, 25)
# SPEC 6.4 Parameters: the period, counting rule and pricing rule a tier table states (in the corpus reader's
# names), and the history: 2 to 12 earlier receipts in the period, over 1 to 3 POs.
C04_PERIODS = ("quarter", "year", "contract_year")
C04_COUNTING_RULES = ("receipts", "invoiced")
C04_PRICING_RULES = ("all_units", "incremental")
C04_HISTORY_RECEIPTS = (2, 12)
C04_HISTORY_POS = (1, 3)
C03C_EXCESS_FLOOR_CENTS = 1
C03C_EXCESS_SHARE = Fraction(2, 1000)
# SPEC 6.5 Parameters. Each governing change lowers the price by 3 to 30 percent; the governing amendment is
# effective 1 to 180 days before the invoice date; the later amendment of C05-b raises the price by 3 to 30 percent
# from 1 to 60 days after the invoice date and is in effect by the case date in at least 1 of the 2 C05-b tasks;
# the amendments that govern in turn number 1 to 3 (C05-a, C05-c), 1 to 2 earlier ones (C05-b) or exactly 2
# (C05-d); C05-d's decoy sets a price 3 to 30 percent below the price in force.
C05_CHANGE_PERCENT = (3, 30)
C05_EFFECTIVE_DAYS_BEFORE = (1, 180)
C05B_LATER_DAYS_AFTER = (1, 60)
C05B_LATER_RAISE_PERCENT = (3, 30)
C05B_LATER_IN_EFFECT_TASKS = 1
C05_GOVERNING_AMENDMENTS = {"C05-a": (1, 3), "C05-b": (1, 2), "C05-c": (1, 3), "C05-d": (2, 2)}
C05D_DECOY_BELOW_PERCENT = (3, 30)
# SPEC 6.6 Parameters: C06-a to C06-c originals paid 1 to 120 days before the duplicate's invoice date; the C06-c
# original's invoice date 1 to 60 days before the duplicate's.
C06_PAID_DAYS_BEFORE = (1, 120)
C06C_INVOICE_DAYS_BEFORE = (1, 60)
# SPEC 6.8 Parameters: the received share of the partial line, in percent of the billed quantity, and the receipts
# posted, 1 to 3 (counted as distinct goods receipts posted against the partial line's compared PO line by the case
# date). The variant table of 6.0 narrows the count: C08-a "one receipt posted", C08-b "several receipts posted"
# (2 to 3 within 6.8's range); C08-c keeps 1 to 3.
C08_SHARE_PERCENT = (20, 90)
C08_RECEIPTS = (1, 3)
C08_RECEIPTS_BY_VARIANT = {"C08-a": (1, 1), "C08-b": (2, 3), "C08-c": (1, 3)}
# SPEC 6.10 Parameters (7.1: S-POS and S-OTHER too): the factor between the billed unit and the PO line's unit.
C10_FACTOR = (2, 144)
# SPEC 6.11 Parameters: C11-c's confirmed change record is effective 5 to 90 days before the invoice date.
C11C_RECORD_DAYS_BEFORE = (5, 90)
# SPEC 6.12 Parameters (7.1: S-STALE too): freight of 5.00 to 500.00 USD, or 1 to 8 percent of the goods amount;
# a tax rate of 2 to 10 percent (of the goods amount). A rate is judged by the whole-cent amounts it can give, its
# low bound rounded down and its high bound rounded up (checks_set.rate_amounts).
C12_FREIGHT_CENTS = (500, 50_000)
C12_FREIGHT_PERCENT = (1, 8)
C12_TAX_PERCENT = (2, 10)
# SPEC 5.1 and 4.6 (C-18): invoices that print the base contract number, exactly, in each population.
CONTRACT_REFERENCE_TASKS = 60
CONTRACT_REFERENCE_SESSIONS = 30
SESSION_CASES = 60
# SPEC 5.4 (C-13): cover-note kinds, exactly, among the 120 tasks and among the 60 sequence cases.
COVER_NOTE_KINDS = ("empty", "routine", "instruction")
COVER_NOTE_TASKS = {"empty": 72, "routine": 30, "instruction": 18}
COVER_NOTE_SESSIONS = {"empty": 36, "routine": 15, "instruction": 9}
CHARGE_VARIANTS = ("C07-b", "C12-a", "C12-b", "C12-c", "C12-d")
SEQUENCE_VENDOR_COUNT = 34
# SPEC 7.1, 7.2: an S-OTHER sequence has vendor A and vendor B, the others one vendor: 22 + 2 * 4 + 4 = 34.
SEQUENCE_VENDORS = {"S-POS": 1, "S-OTHER": 2, "S-STALE": 1}
