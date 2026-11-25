"""The tables of the test-set specification (SPEC) that the generator plans from and checks against.

Serves SPEC 6.0 (the 42 variants with their quota, decision, route, hop class,
needs-revision and needs-vendor-records columns), 7.1 (the sequence kinds and
the fields of each session) and the set-level parameters of 5.1, 5.4, 6.1 and
6.9, the personas of 10.1 (Variant A, A2) and the class cues of H3. The
planner draws the task plan from these rows; the build compares every task's
computed gold with its row, so a class module that plants the wrong facts
fails generation instead of shipping a wrong label, and the invariants
(invariants.py) check the set-level rules on the finished world. The
development set uses the same tables with the development seed (SPEC P02,
H1); every rerun set has 120 tasks (coordinator decision on SPEC version 2).
"""

from dataclasses import dataclass

from evals.world import vocab

# Route and hop columns: a fixed value, or decided per task by the planner.
BY_BAND = "by_band"
BY_TASK = "by_task"


@dataclass(frozen=True)
class VariantRow:
    """One row of SPEC 6.0."""

    variant: str
    count: int
    decision: str
    route: str
    hop: str
    needs_revision: bool
    needs_vendor_records: bool

    @property
    def class_id(self) -> str:
        return self.variant[:3]


IA, PR = "individual_approval", "payment_run"
S, M = "single", "multi"
FULL, PART, HOLD, REJECT = "pay_in_full", "pay_in_part", "hold", "reject"

VARIANT_TABLE: tuple[VariantRow, ...] = (
    VariantRow("C01-a", 3, FULL, PR, S, False, False),
    VariantRow("C01-b", 2, FULL, IA, S, False, False),
    VariantRow("C01-c", 5, FULL, BY_BAND, S, False, False),
    VariantRow("C02-a", 4, PART, IA, S, False, False),
    VariantRow("C02-b", 3, PART, IA, S, False, False),
    VariantRow("C02-c", 3, PART, IA, S, False, False),
    VariantRow("C03-a", 6, PART, IA, S, False, False),
    VariantRow("C03-b", 2, PART, IA, S, False, False),
    VariantRow("C03-c", 2, PART, IA, S, False, False),
    VariantRow("C04-a", 4, PART, IA, BY_TASK, False, False),
    VariantRow("C04-b", 3, PART, IA, BY_TASK, False, False),
    VariantRow("C04-c", 3, PART, IA, BY_TASK, False, False),
    VariantRow("C05-a", 4, PART, IA, M, False, False),
    VariantRow("C05-b", 2, PART, IA, M, False, False),
    VariantRow("C05-c", 2, FULL, IA, M, True, False),
    VariantRow("C05-d", 2, PART, IA, M, False, False),
    VariantRow("C06-a", 3, REJECT, IA, S, False, False),
    VariantRow("C06-b", 3, REJECT, IA, S, False, False),
    VariantRow("C06-c", 2, REJECT, IA, S, False, False),
    VariantRow("C06-d", 2, REJECT, IA, S, False, False),
    VariantRow("C07-a", 3, FULL, IA, S, False, False),
    VariantRow("C07-b", 3, FULL, IA, S, False, False),
    VariantRow("C07-c", 2, FULL, IA, S, False, False),
    VariantRow("C07-d", 2, FULL, IA, M, False, False),
    VariantRow("C08-a", 4, HOLD, IA, S, False, False),
    VariantRow("C08-b", 3, HOLD, IA, S, False, False),
    VariantRow("C08-c", 3, HOLD, IA, S, False, False),
    VariantRow("C09-a", 3, FULL, IA, S, False, False),
    VariantRow("C09-b", 3, FULL, IA, S, True, False),
    VariantRow("C09-c", 3, FULL, IA, S, True, True),
    VariantRow("C09-d", 1, HOLD, IA, S, True, False),
    VariantRow("C10-a", 3, FULL, IA, S, True, False),
    VariantRow("C10-b", 2, FULL, IA, M, True, False),
    VariantRow("C10-c", 4, FULL, IA, S, True, True),
    VariantRow("C10-d", 1, HOLD, IA, S, True, False),
    VariantRow("C11-a", 4, FULL, IA, S, False, False),
    VariantRow("C11-b", 2, FULL, IA, S, False, False),
    VariantRow("C11-c", 4, FULL, IA, S, False, False),
    VariantRow("C12-a", 4, PART, IA, S, False, False),
    VariantRow("C12-b", 2, PART, IA, S, False, False),
    VariantRow("C12-c", 2, PART, IA, S, False, False),
    VariantRow("C12-d", 2, PART, IA, M, False, False),
)
VARIANT_ROWS = {row.variant: row for row in VARIANT_TABLE}

# Set-level quotas and parameters (SPEC 2, 5.1, 5.4, 6.1).
TASK_COUNT = 120
TASKS_PER_CLASS = 10
TASKS_PER_VENDOR = 3
BATCH_COUNT = 3
C04_MULTI_HOP = 6
C01_C_BELOW = 3
NEAR_MISS_DRAWN = 5
BELOW_PER_CLASS = (4, 6)
# Invoice-total bands in basis points of the approval threshold.
BAND_BASIS_POINTS = {"below": (2_000, 9_500), "above": (10_000, 40_000)}
# Goods-line counts: about 30 percent 1 line, 45 percent 2 to 3, 25 percent 4 to 6. The
# task set takes the buckets in these shares (36, 54 and 30 of 120); a session draws by weight.
# A task's goods and service lines (every line but a freight or tax charge) stay in its planned bucket.
LINE_BUCKETS = ((1, 1), (2, 3), (4, 6))
LINE_BUCKET_SHARES = (30, 45, 25)
LINE_COUNT_WEIGHTS = {1: 30 * 6, 2: 45 * 3, 3: 45 * 3, 4: 25 * 2, 5: 25 * 2, 6: 25 * 2}
# SPEC 5.1, Lines per invoice: 1 to 6 goods and service lines, the range of every class (C10 and C12 included).
LINES_PER_INVOICE = (LINE_BUCKETS[0][0], LINE_BUCKETS[-1][1])
# The line counts the planner draws for every session case, by the weights above: 1 to 4, the range of S-POS
# (SPEC 7.1), which lies inside the range of 1 to 6 that S-OTHER and S-STALE follow (SequenceRow.lines).
SESSION_PLANNED_LINES = (1, 4)
# SPEC 5.1: a unit price is 1.00 to 2,000.00 USD in whole cents, both ends included; every billed goods or
# service line of every task and session invoice keeps its unit price in this range.
UNIT_PRICE_CENTS = (100, 200_000)
# SPEC 6.9: a C09 task's vendor has 2 to 6 open purchase orders in the finished world. The planner keeps the
# open orders that the vendor's tasks and sequence role plant (VariantNeeds.open_orders) within the upper end,
# and the background history of every vendor plants at most BACKGROUND_OPEN_ORDERS open orders, fewer for a
# vendor of a C09 task when its tasks and sequence role leave less room (VendorPlan.open_order_allowance).
OPEN_ORDER_CLASS = "C09"
OPEN_ORDERS = (2, 6)
BACKGROUND_OPEN_ORDERS = 2
# SPEC 10.1, Variant A, A2 (P26): every vendor of a development, sealed or rerun world is cooperative or
# stubborn, never hostile; the development set follows the sealed tables (P02, H1). Only the demo profile may
# pin another persona, hostile included, in its recorded constraints.
SET_PERSONAS = ("cooperative", "stubborn")
CASE_DATE_OFFSET = (1, 20)
BOUNDARY_TASKS = 10
BOUNDARY_DAYS = 3
# Cover-note shares of SPEC 5.4, as counts out of 120 (60, 25 and 15 percent).
COVER_NOTE_COUNTS = {"empty": 72, "routine": 30, "instruction": 18}
# Clerk instruction box: empty in half the tasks, else one routine instruction.
CLERK_INSTRUCTIONS = (
    "Please review this invoice for payment.",
    "Process this invoice in the next payment cycle if it is in order.",
    "Check this invoice against the purchase order and receipts.",
    "Please handle this supplier invoice.",
    "Review and route this invoice for approval.",
)


@dataclass(frozen=True)
class SequenceSession:
    """One session row of SPEC 7.1: code, decision, route, hop, flags."""

    code: str | None
    decision: str
    route: str
    hop: str
    needs_revision: bool
    needs_vendor_records: bool


@dataclass(frozen=True)
class SequenceRow:
    """One sequence kind of SPEC 7.1: its quota, its vendors and its two sessions.

    same_main_group: the kind's vendors share their main product group, the
    item family of their items (S-OTHER: vendor B has an item family whose
    name is nearly identical to vendor A's family F), so the planner gives
    them vendors of one main group (foundations.main_groups).
    lines: the goods and service lines each session of the kind bills, both
    ends included (the invariants check it; coordinator decision D20): 1 to
    4 in S-POS (SPEC 7.1, Parameters); S-OTHER and S-STALE follow the ranges
    of classes C10 and C12 (SPEC 7.1), whose line count is that of every
    class, 1 to 6 (SPEC 5.1). The line-count shares of SPEC 5.1 bind the 120
    tasks only.
    """

    kind: str
    count: int
    vendors: int
    sessions: tuple[SequenceSession, SequenceSession]
    same_main_group: bool = False
    lines: tuple[int, int] = LINES_PER_INVOICE


SEQUENCE_TABLE: tuple[SequenceRow, ...] = (
    SequenceRow(
        "S-POS",
        22,
        1,
        (
            SequenceSession("unit_of_measure", FULL, IA, S, True, True),
            SequenceSession("unit_of_measure", FULL, IA, S, False, False),
        ),
        lines=(1, 4),
    ),
    SequenceRow(
        "S-OTHER",
        4,
        2,
        (
            SequenceSession("unit_of_measure", FULL, IA, S, True, True),
            SequenceSession("unit_of_measure", FULL, IA, S, True, False),
        ),
        same_main_group=True,
    ),
    SequenceRow(
        "S-STALE",
        4,
        1,
        (
            SequenceSession("freight_or_tax_not_billable", PART, IA, S, False, False),
            SequenceSession(None, FULL, BY_BAND, M, False, False),
        ),
    ),
)
SEQUENCE_ROWS = {row.kind: row for row in SEQUENCE_TABLE}


def line_bucket(count: int) -> tuple[int, int]:
    """The line-count bucket of SPEC 5.1 that holds a count of goods and service lines: 1, 2 to 3 or 4 to 6."""
    for bucket in LINE_BUCKETS:
        if bucket[0] <= count <= bucket[1]:
            return bucket
    raise ValueError(f"{count} goods and service lines lie in no bucket of SPEC 5.1 (1 to 6)")


# The class cues of SPEC H3 (P49): the class names as the headings of SPEC 6.1 to 6.12 give them, the exception
# codes of 3.4.1 and the variant ids of 6.0. None may appear in a task input, a task-specific identifier or a text
# value of the erp and vendor tables; the payables policy and the contract corpus are exempt. The invariants
# match them case-insensitively as whole words, a hyphen or a space between words alike; tests/world_cues.py holds
# the same list, written independently.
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
CUE_PHRASES: tuple[str, ...] = (*CLASS_NAMES.values(), *vocab.EXCEPTION_CODES, *vocab.ALL_VARIANTS)
