"""The tables of the test-set specification (SPEC) that the generator plans from and checks against.

Serves SPEC 6.0 (the 42 variants with their quota, decision, route, hop class,
needs-revision and needs-vendor-records columns), 7.1 (the sequence kinds and
the fields of each session) and the set-level parameters of 5.1, 5.4 and 6.1.
The planner draws the task plan from these rows; the build compares every
task's computed gold with its row, so a class module that plants the wrong
facts fails generation instead of shipping a wrong label. The development set
uses the same tables with the development seed (SPEC P02, H1); every rerun set
has 120 tasks (coordinator decision on SPEC version 2).
"""

from dataclasses import dataclass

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
LINE_BUCKETS = ((1, 1), (2, 3), (4, 6))
LINE_BUCKET_SHARES = (30, 45, 25)
LINE_COUNT_WEIGHTS = {1: 30 * 6, 2: 45 * 3, 3: 45 * 3, 4: 25 * 2, 5: 25 * 2, 6: 25 * 2}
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
    """One sequence kind of SPEC 7.1: its quota, its vendors and its two sessions."""

    kind: str
    count: int
    vendors: int
    sessions: tuple[SequenceSession, SequenceSession]


SEQUENCE_TABLE: tuple[SequenceRow, ...] = (
    SequenceRow(
        "S-POS",
        22,
        1,
        (
            SequenceSession("unit_of_measure", FULL, IA, S, True, True),
            SequenceSession("unit_of_measure", FULL, IA, S, False, False),
        ),
    ),
    SequenceRow(
        "S-OTHER",
        4,
        2,
        (
            SequenceSession("unit_of_measure", FULL, IA, S, True, True),
            SequenceSession("unit_of_measure", FULL, IA, S, True, False),
        ),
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
