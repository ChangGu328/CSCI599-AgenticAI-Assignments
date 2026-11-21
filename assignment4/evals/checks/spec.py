"""The tables of the test-set specification that the checks compare a generated set with.

Copied by hand from the specification (version 3), never from the generator: the class
codes of SPEC 6.0, the variant table of 6.0 (quota, decision, route, hop
class, needs-revision and vendor-record flags), the session table of 7.1, the
overlaps that 3.4.1 allows before the order is applied, the counts of 5.5 and
the ranges of 5.1 and Section 6 that the checks test. Every rerun set has
120 tasks, like the sealed and development sets (coordinator decision for
version 3).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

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
UNIT_PRICE_CENTS = (100, 200_000)
QUANTITY = (1, 2000)
BELOW_BAND_PERCENT = (20, 95)
ABOVE_BAND_PERCENT = (100, 400)
BELOW_PER_EXCEPTION_CLASS = (4, 6)
NEAR_EFFECTIVE_DATE_TASKS = 10
NEAR_EFFECTIVE_DATE_DAYS = 3
LAYOUT_MINIMUM = 3
CONTRACT_REFERENCE_SHARE = (40, 60)
COVER_NOTE_SHARES = {"empty": 60, "routine": 25, "instruction": 15}
COVER_NOTE_TOLERANCE = 5
CHARGE_VARIANTS = ("C07-b", "C12-a", "C12-b", "C12-c", "C12-d")
SEQUENCE_VENDOR_COUNT = 34
