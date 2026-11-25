"""Class C01, clean (test-set specification 6.1), every variant and near-miss kind.

No definition of SPEC 3.4.1 holds for a C01 invoice. It cites one open
purchase order of its vendor that orders every invoiced item (the cited order
is the compared order); every line bills, in its order line's unit, no more
than that order line received by the case date, at the price in force or, in
N1, within the price tolerance; it bills no freight or tax charge except in
N4, where the governing text makes the charge billable; no early-payment
window is open on the scheduled payment-run date; the remit-to is the vendor
master's current account on the case date. No receiving record of a compared
order line is dated after the case date. Each line bills the deliveries of its
order line that no earlier invoice billed, and they received exactly its
quantity: the one delivery of the order, or in N5 and N6 the second, since
their earlier invoice billed the first; an invoice that prints delivery notes
lists their numbers on the line (coordinator decision D35, _goods_lines).
Gold follows from the gold engine:
pay in full, the payable equal to the invoice total, no code, the route by
the total (SPEC 3.4.3, P39), one need for the price section of the invoiced
items (N4 adds the freight section, SPEC 4.5), single-hop, no revision and no
vendor records (SPEC 6.0).

The need rule of an invoice without a code reads one price section for all
invoiced items, so every invoice bills items of one price section, which no
amendment replaces and whose document no typed pointer alone reaches (a
document whose governing text a multi-hop need reaches only through a pointer
holds no governing section of a single-hop need, SPEC 4.6 and P42).

Line counts (SPEC 5.1, Lines per invoice): every invoice bills a count of
goods and service lines inside the bucket (1, 2 to 3 or 4 to 6 lines) of the
count the planner dealt it. The planned count comes first, in every price
section that can hold it, then the other counts of the bucket, nearest first;
a task whose price sections hold none of them is refused (ScenarioError),
never billed outside its bucket.

Variants (SPEC 6.0 and 6.1); the band of every task is the planner's:

- C01-a: a plain invoice in the lower band, routed to the payment run;
- C01-b: a plain invoice in the upper band (at or above the approval
  threshold), routed to individual approval;
- C01-c: the near-miss kind the planner draws (5 distinct kinds of N1 to N8;
  3 tasks in the lower band, 2 in the upper band):
  - N1: one line, at a position drawn uniformly among the lines, bills
    above the price in force with an excess of at least 1 cent and at most
    the tolerance (half the time the largest excess the tolerance admits for
    its quantity); the position is the first draw of a stream of its own,
    task/<task id>/c01/n1/position, randbelow of the line count, made before
    any choice of items or quantities and never drawn again because of them
    (coordinator decision D63, n1_position): an item that cannot carry the
    near miss at that position gives way to another, the position stays (a
    count that no item set holds gives way to the next count of its bucket,
    line_counts, which takes the first draw for its own count); the
    quantities follow coordinator decision D22's law: the
    near-miss line's quantity log-uniform over the quantities at which such
    an excess exists, every other line's log-uniform over 1 to 2,000 units,
    all conditioned on the band; the near-miss line is drawn from its share
    of that law (n1_draw: independent draws of every line, rejection,
    with D22's sequential fallback), then the other lines given it
    (TaskContext.quantities); a billed price that a document of the vendor
    not governing on the invoice date states for the item (an amendment,
    registered or an unregistered draft, a superseded schedule or
    restatement, a price list or another decoy: non_governing_prices) is
    redrawn (coordinator decisions D38 and D56); the order carries the
    invoiced price, so the payable stays within the ceiling (F8);
  - N2: one price schedule of the vendor gets a second price section,
    "Further products" (contracts.FURTHER_PRODUCTS), after its first,
    "Unit prices": one goods item of the schedule moves there, with up to two
    more where the first section keeps room for the invoice, and a
    registered, countersigned amendment in force on the invoice date replaces
    that one item's line (an ItemPriceChange that names the item, the
    schedule and the section; the price falls 3 to 30 percent, price_cuts),
    without superseding the schedule (P50). The invoice bills items of that
    schedule's "Unit prices" section only, so the replaced line is the line
    of another item of the same schedule, it lies in a section other than the
    invoiced items' price section, and no invoiced item is priced in that
    section; no amendment replaces "Unit prices", which the schedule still
    governs and which gold cites, single-hop. On the amendment's dates the
    replaced line's price and pack resolve to the amendment's text. Where the
    invoice needs a line that reaches its band alone (every one-line invoice;
    one of several lines in the upper band whose other rows cannot carry the
    band), the contract phase reserves such a "Unit prices" row, the anchor,
    and the invoice bills it, so that no later task or sequence takes the
    last one (coordinator decision D29's rule for C08);
  - N3: the payment terms of the master agreement grant an early-payment
    discount (rate 0.5 to 3.0 percent in steps of 0.5, window 7 to 20 days,
    net 30 to 60 days, basis and base as stated: the ranges of class C07,
    SPEC 6.7) whose window closes, where the planned dates allow (the basis is
    drawn among those that leave room), 1 to 3 days before the scheduled
    payment-run date (otherwise, when the planned run falls within 7 days of
    the invoice date, the case dates move until a 7-day window from the
    invoice date closes, ctx.dates); it is closed on that date. Its terms
    leave a sequence on the same vendor buildable: the sessions' dates close
    the window (the sequences take the invoice date as the received date
    where the planned one leaves no closed window);
  - N4: one freight charge of 5.00 to 500.00 USD that the governing freight
    clause of the master agreement makes billable: billable as a separate
    invoice line (one of coordinator decision D50's two billable freight
    forms, which need no fact outside the world), or billable only below a
    purchase-order merchandise value that the compared order stays below
    (SPEC 3.4.1 code 9 knows a charge that is billable or not, as a whole);
    the payable includes it at its invoiced amount and the second need cites
    the freight section (F8, P38, P44); its amount and description come from
    a stream of their own, c01/n4/charge (coordinator decision D49);
  - N5: a recurring monthly invoice of one service line (unit MO) with the
    same amount as the paid invoice of the month before, inside the 60-day
    resubmission window, on the same order, item, quantity and unit price; it
    states the next service period, and a service confirmation for exactly
    that period is posted, so neither the duplicate rule nor the receipt rule
    applies (P51). The paid invoice is paid on a payment run before the new
    invoice's date where one falls after any discount window, else on the
    first run after its due date;
  - N6: a confirmed bank-detail change, applied on the change date C, 1 to
    7 days before the invoice date D (change_dates), made a new account the
    vendor master's current account; the remit-to equals it. No other task
    or session of the vendor dated before D prints the new account or pays
    it in its gold (coordinator decision D48): each has its case date before
    C, so it remits to the account the change retires (D30). D is the
    planned invoice date when some change date allows that, else the nearest
    date that allows it (earlier first, at most 15 days away): coordinator
    decision D51's move of least size, which the shared helper
    scenario.fewest_days takes over the three date parameters and which,
    since the rule reads the invoice date only, keeps the planned offsets; the
    metadata records it (n6_dates). C is drawn among the change dates
    allowed; the task keeps D and its planned offsets: the vendor's payment
    terms, which N6 claims, grant no early-payment discount, so no window is
    open on any scheduled payment-run date. The contract phase judges the
    other cases by their planned dates (WorldBuild.planned_cases), which
    every other task of the vendor keeps (no window needs closing on it); a
    session can still move after the contract phase, a session 2 to follow
    its session 1's case date (SPEC 7.2) or an S-STALE session to its side
    of the amendment, and the world check check_earlier_remits refuses the
    attempt in which such a move breaks D48 (none in 806 attempts of 800
    complete worlds in wave D, where 4 of 469 N6 vendors hosted such a moved
    session, 3 of them dated before D, each with its case date still before
    C; none in 704 attempts of 700 complete worlds in wave E). The
    contract phase registers the vendor's payment fence
    (foundations.PaymentFence) before any payment of the vendor exists:
    every invoice of the vendor dated before D that is paid, in the
    background history and in every task's and session's records, is paid
    before C, so to an account of record before the change
    (early, on the latest payment run before C, when its own run falls on or
    after C), and no invoice of the vendor dated before D is posted so late
    that no payment run before C follows; an invoice that cannot meet the
    fence is refused, never moved. The remit-to therefore differs from the
    account of every earlier invoice (SPEC 5.1, Remit-to: the account of an
    earlier invoice is the account its payment went to); N6's own earlier
    invoice of the same order (each line 30 to 150 percent of the N6 line's
    quantity, drawn log-uniform, earlier_n6_quantities) is paid before C to
    the account the change retired, and CLASS_CHECKS["C01"] checks the fence
    and D48 on the finished world (check_payment_fences,
    check_earlier_remits);
  - N7: an item-scope volume-tier table of the master agreement (2 to 4
    tiers, limits 100 to 10,000 units, a price step of 2 to 15 percent, a
    period, counting rule and pricing rule as stated) governs the one
    invoiced item; the tier is drawn uniformly among those whose range fits
    the band (coordinator decision D33) and the line's quantity log-uniform
    over the quantities that keep the invoice in its band at that tier's
    price (TaskContext.quantities); the line never crosses a tier
    (coordinator ruling D75, tier_options): the count before the invoice and
    the count after its line lie below the same next tier limit, so a tier
    after the first is drawn only where earlier units (at most 2,000, where
    the period started at least 4 days before the invoice date, under
    all-units pricing) can bring the count before into it. Earlier receipts
    and an earlier invoice of the item in the period, where the period leaves
    room, bring the counted quantity into the tier and close to the next
    tier without reaching it (n7_history), and the invoice bills the
    entitled tier price. The contract phase keeps only a table whose first
    tier fits the band, so the build finds a tier even when the period leaves
    no room; CLASS_CHECKS["C01"] recounts both counts from the finished
    world (check_n7_tiers);
  - N8: the invoice prints the cited order's number in another format (case,
    separator, leading zeros, a dotted or numbered prefix, or digits only)
    that the policy's normalization maps back to it.

N6's change date C (change_dates): drawn from the days after the latest
payment run on or before D - 2 up to D - 1, so it lies 1 to 7 days before
D (only among those after the latest case date of the vendor's other cases
dated before D, D48). That is recent: the earlier invoices' account and the
remit-to differ because of a change the vendor master took up within the
week before the invoice, and its change record is received 3 to 20 days
before C. It also
leaves the vendor's other invoices the most room a change before D can: an
invoice of the vendor posted after the latest payment run before C and dated
before D can be paid neither before C nor to the old account, so it is
refused, and these days, [the latest run before C, D), are 2 to 8 days for
every C so drawn and more for any earlier C (a lead of 5 to 14 days left 6
to 21). N6 also claims the vendor's tier table (planner.TIER_TABLE), which
keeps C04 off its vendor (and C05 and C10, which claim it too): C04's tier
history posts paid invoices up to its own invoice date. In 400 attempt-0
builds of classes C01 to C12, a lead of 5 to 14 days without that claim met
14 fence refusals, every one at a C04 task's history; these change dates
with the claim met none. N6 claims the vendor's payment terms as well
(planner.PAYMENT_TERMS; coordinator decision D28), which keeps C07 off its
vendor (N3, a C01 task like N6, never shares it): no task then sets the
vendor's payment terms, and background terms grant no early-payment discount
(build.background_features), so no discount window is open on any date and
the planned dates, with the invoice date the fence holds, always keep the
window closed (TaskContext.dates). Without that claim a C07-a task on the
fenced vendor granted a window of up to 20 days from the invoice date that no
case date near the held invoice date closed: 2 refusals in 1,008 attempts of
complete worlds.

The other tasks of an N6 vendor whose case date precedes C remit to, and
gold pays, the account the change later retires: it is the vendor master's
current account on their case date (SPEC 3.4.1 code 11, 3.4.3 route rule and
Bank-detail changes, 4.2 ledger rows: the current account on the case date),
which erp.vendor_bank_accounts records by its validity dates (valid_from
inclusive, valid_to exclusive); its status column, retired, states the
account's state at the end of the world.

The contract phase sets what a near miss claims before the corpus exists:
N2's second price section, amendment and anchor, N3's payment terms, N4's
freight terms, N7's tier table and the item it prices, N5's service item,
and N6's change of the vendor master's account (an applied change record, the
previous account retired and the new one current from the change date) with
its payment fence, so that every task of the vendor sees the vendor master
as it stands on its own dates. No C01 variant declares an effective-date
boundary: the documents that hold a C01 task's gold sections take effect
years before the task window, so the planner never flags a C01 task near an
effective date, and build refuses a flagged one. Every C01 task plants one
open purchase order on its vendor, its compared order (VariantNeeds
open_orders=1); N6's earlier invoice is on that order and N7's history order
is closed.
"""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue
from evals.world.constants import WorldCalendar, WorldConstants
from evals.world.contracts import (
    COUNTING_RULES,
    DISCOUNT_BASES,
    DISCOUNT_BASIS_DATES,
    FURTHER_PRODUCTS,
    PERIODS,
    PRICING_RULES,
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    ItemPriceChange,
    PaymentTerms,
    Price,
    PriceRow,
    SchedulePlan,
    ScheduleRow,
    StageIDocument,
    Term,
    Tier,
    TierRow,
    TierTable,
)
from evals.world.foundations import PaymentFence
from evals.world.ids import ACCOUNT_NUMBER, account_number, normalize_document_number
from evals.world.invariants import CLASS_CHECKS, GenerationError
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord
from evals.world.model import PaymentHistory, Section
from evals.world.planner import (
    BANK_ACCOUNT,
    CHARGE_TERMS,
    PAYMENT_TERMS,
    PRICE_DOCUMENT,
    TIER_TABLE,
    PlannedTask,
    VariantNeeds,
)
from evals.world.rng import Stream
from evals.world.scenario import (
    DATE_SHIFTS,
    MAX_QUANTITY,
    QUANTITY_DRAWS,
    ClassModule,
    ContractDraft,
    DateParameters,
    InvoiceDraft,
    InvoiceLineDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
    fewest_days,
)
from evals.world.spec_tables import line_bucket
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import GeneratedWorld

# SPEC 5.1: a unit price of 1.00 to 2,000.00 USD.
MIN_UNIT_PRICE = 100
MAX_UNIT_PRICE = 200_000
ATTEMPTS = 20
# N1: the most draws of the near-miss line's (quantity, step) pair before the attempt gives up (n1_line). A draw is
# rejected only when its quantity lies in a gap of the quantities that fit or its step does not fit the band, both
# rare, so the bound is never reached in practice.
N1_DRAWS = 1_000
# N1: the stream of the near-miss line's position, task/<task id>/c01/n1/position (coordinator decision D63; contract
# 11.7, section b7-fix): the position is its first draw (n1_position).
N1_POSITION_STREAM = "c01/n1/position"
# The heading of a price schedule's first price section (contracts.SchedulePlan.price_section_of).
UNIT_PRICES = "Unit prices"
# N2: the amendment lowers the replaced line's price 3 to 30 percent and takes
# effect 16 to 180 days before the planned invoice date (the invoice date
# moves at most 15 days, so the amendment governs on it). Besides the replaced
# item, 0 to 2 more goods rows move to "Further products" while "Unit prices"
# keeps the planned line count and FURTHER_SLACK rows more for the invoice.
PRICE_CUT_BASIS_POINTS = (300, 3_000)
AMENDMENT_LEAD_DAYS = (16, 180)
FURTHER_EXTRA_ROWS = (0, 2)
FURTHER_SLACK = 2
# N3: the discount ranges of class C07 (SPEC 6.7) and the days by which the
# window closes before the scheduled payment-run date.
DISCOUNT_RATE_STEPS = (1, 6)
DISCOUNT_RATE_STEP = 50
DISCOUNT_WINDOW_DAYS = (7, 20)
WINDOW_MARGIN_DAYS = (1, 3)
# N4: a freight charge of 5.00 to 500.00 USD (the range of class C12, SPEC
# 6.12); billable as a separate invoice line (D50), or billable only below an
# order value above the band. SPEC 3.4.1 code 9 knows no freight cap: a charge
# is billable or not.
FREIGHT_CENTS = (500, 50_000)
FREIGHT_KINDS = ("billable", "billable_below_order_value")
FREIGHT_KIND_WEIGHTS = (2, 1)
FREIGHT_DESCRIPTIONS = ("Freight", "Freight charge", "Freight to receiving dock", "Delivery freight")
# N5: the service term starts 0 to 9 months before the previous period.
SERVICE_TERM_MONTHS = 12
SERVICE_TERM_LEAD_MONTHS = (0, 9)
# N6: the applied change takes effect 1 to 7 days before the invoice date (change_dates; the module docstring says
# why); its change record is received 3 to 20 days before that. The earlier invoice of the same order bills, per
# line, 30 to 150 percent of the N6 line's quantity, drawn log-uniform (earlier_n6_quantities).
CHANGE_RECEIVED_DAYS = (3, 20)
EARLIER_PERCENT = (30, 150)
# N7: the tier ranges of class C04 (SPEC 6.4), a base price that keeps three
# steps of 15 percent above the smallest unit price, and earlier receipts of
# at most 2,000 units.
TIER_COUNT = (2, 4)
TIER_LIMITS = (100, 10_000)
TIER_STEP_BASIS_POINTS = (200, 1_500)
MIN_TIER_BASE_CENTS = 200
MAX_HISTORY_UNITS = 2_000
TIER_DRAWS = 40

# Every C01 task plants exactly one open purchase order on its vendor, the compared order (planner.VariantNeeds,
# open_orders): no variant or near-miss kind opens another one.
OPEN_ORDERS = 1
VARIANT_NEEDS = {variant: VariantNeeds(open_orders=OPEN_ORDERS) for variant in ("C01-a", "C01-b", "C01-c")}
# What each near-miss kind needs from its vendor:
# - N2 gives one price schedule a second price section and amends a line of it,
#   so no other task may restate that schedule or place a tier table in it;
# - N5 bills the vendor's service item, which the main schedule prices, so no
#   other task may restate that schedule or place a multi-hop tier table in
#   it; one service item gives one service line; it holds the service item, so
#   the vendor's background credit memo (ruling D36) needs a goods item that no
#   case bills, and N5 asks for a second product group (coordinator decision
#   D54: a vendor of one group can have every good billed by its other cases);
# - N6 holds the vendor's bank account and fences its payments; it also claims
#   the tier table, so that no volume-tier task, whose tier history posts paid
#   invoices up to its own invoice date, shares the fenced vendor, and the
#   payment terms (coordinator decision D28), so that no C07 task grants the
#   vendor a discount whose window the invoice date N6 holds cannot close;
# - N7 prices one item by a tier table, so its invoice has one line.
NEAR_MISS_NEEDS = {
    "N1": VariantNeeds(open_orders=OPEN_ORDERS),
    "N2": VariantNeeds(claims=frozenset({PRICE_DOCUMENT, TIER_TABLE}), amendments=1, open_orders=OPEN_ORDERS),
    "N3": VariantNeeds(claims=frozenset({PAYMENT_TERMS}), open_orders=OPEN_ORDERS),
    "N4": VariantNeeds(claims=frozenset({CHARGE_TERMS}), open_orders=OPEN_ORDERS),
    "N5": VariantNeeds(
        claims=frozenset({PRICE_DOCUMENT, TIER_TABLE}), lines=(1, 1), second_group=True, open_orders=OPEN_ORDERS
    ),
    "N6": VariantNeeds(claims=frozenset({BANK_ACCOUNT, PAYMENT_TERMS, TIER_TABLE}), open_orders=OPEN_ORDERS),
    "N7": VariantNeeds(claims=frozenset({TIER_TABLE}), lines=(1, 1), second_group=True, open_orders=OPEN_ORDERS),
    "N8": VariantNeeds(open_orders=OPEN_ORDERS),
}

# The search group of each general contract term (world-and-gold 4.8).
_TERM_TOPICS = {"payment": "payment_terms", "freight": "delivery", "tax": "tax"}
_PO_NUMBER = re.compile(r"([A-Z]+)-([0-9]+)")


class Clean(ClassModule):
    """C01: an invoice no exception definition holds for, plain or carrying one near miss."""

    class_id = "C01"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return NEAR_MISS_NEEDS[near_miss] if near_miss is not None else VARIANT_NEEDS[variant]

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        kind = near_miss_kind(task)
        if kind == "N2":
            _contract_n2(task, draft)
        elif kind == "N3":
            _contract_n3(task, draft)
        elif kind == "N4":
            _contract_n4(task, draft)
        elif kind == "N5":
            draft.reserve(task.task_id, draft.profile.services)
        elif kind == "N6":
            _contract_n6(task, draft)
        elif kind == "N7":
            _contract_n7(task, draft)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        if task.near_effective_date:
            raise ScenarioError(
                "no C01 gold section lies in a document that takes effect in the task window, so C01 declares no "
                "effective-date boundary (SPEC 5.1)"
            )
        kind = near_miss_kind(task)
        if kind == "N6":
            # The payment fence holds the invoice date the contract phase chose (n6_dates: the planned one, or the
            # nearest that keeps every earlier case of the vendor before the change, D48, by D51's fewest days), so N6
            # takes it: ctx.dates takes the move of least size (D51) whose invoice date is the held one. The vendor's
            # terms, which N6 claims, grant no discount, so the window is closed at the planned offsets, which stay.
            fence = ctx.profile.payment_fence
            if fence is None:
                raise ScenarioError(f"N6 needs the payment fence of {ctx.vendor_code}")
            held = fence.invoice_date
            dates = ctx.dates(accept=lambda day: day == held)
        else:
            dates = ctx.dates()
        builders = {
            None: _build_plain,
            "N1": _build_n1,
            "N2": _build_n2,
            "N3": _build_n3,
            "N4": _build_n4,
            "N5": _build_n5,
            "N6": _build_n6,
            "N7": _build_n7,
            "N8": _build_n8,
        }
        return builders[kind](ctx, task, dates)


def near_miss_kind(task: PlannedTask) -> str | None:
    """The near-miss kind of a C01-c task (the planner's, or a demo constraint's); None for C01-a and C01-b."""
    if task.variant != "C01-c":
        if task.near_miss is not None:
            raise ScenarioError(f"{task.variant} carries no near-miss kind")
        return None
    kind = task.near_miss
    pinned = task.constraints.get("near_miss")
    if kind is None and isinstance(pinned, str):
        kind = pinned
    if kind not in vocab.NEAR_MISS_KINDS:
        raise ScenarioError(f"C01-c needs one near-miss kind of {', '.join(vocab.NEAR_MISS_KINDS)}, not {kind!r}")
    return kind


def line_counts(planned: int) -> list[int]:
    """The goods-line counts a task may bill: the planned count, then its bucket's others, nearest first (SPEC 5.1)."""
    low, high = line_bucket(planned)
    return sorted(range(low, high + 1), key=lambda count: (count != planned, abs(count - planned), count))


# Shared pieces -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Lines:
    """Goods lines of one price section: items, quantities and billed unit prices, in invoice order."""

    section: Section
    items: tuple[CatalogItem, ...]
    quantities: tuple[int, ...]
    prices: tuple[int, ...]

    def triples(self) -> list[tuple[CatalogItem, int, int]]:
        return list(zip(self.items, self.quantities, self.prices, strict=True))


def reached_only_by_pointer(ctx: TaskContext, document_id: str) -> bool:
    """True when a section of the document states a term that the reference search for that term cannot land on.

    Such a section is reached only through a typed pointer (a schedule restated
    by reference or by line reference, a group tier table, a terms section
    replaced by reference), so its document holds no governing section of a
    single-hop need (SPEC 4.6, P42).
    """
    for section in ctx.corpus.sections:
        if section.document_id != document_id:
            continue
        for term in ctx.corpus.terms_of(section):
            group = (
                f"{vocab.PRICING_GROUP_PREFIX}{term.item_number}" if term.item_number else _TERM_TOPICS.get(term.kind)
            )
            if group is not None and section not in ctx.corpus.sections_tagged(group, ctx.vendor_code):
                return True
    return False


def _price_sections(
    ctx: TaskContext, items: Sequence[CatalogItem], day: date
) -> dict[str, tuple[Section, list[CatalogItem]]]:
    """The items grouped by the section that states their price in force, without pointer-only documents."""
    groups: dict[str, tuple[Section, list[CatalogItem]]] = {}
    for item in items:
        statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", item.item_number), day)
        if statement is not None:
            groups.setdefault(statement.section.section_id, (statement.section, []))[1].append(item)
    return {
        key: (section, members)
        for key, (section, members) in sorted(groups.items())
        if not reached_only_by_pointer(ctx, section.document_id)
    }


def _plain_lines(
    ctx: TaskContext,
    task: PlannedTask,
    day: date,
    *,
    extra_cents: int = 0,
    section_id: str | None = None,
    name: str = "c01/plain",
    anchor: CatalogItem | None = None,
) -> _Lines:
    """Plain items of one price section with quantities that land the total, plus extra_cents, in the band.

    The count of lines lies in the planned count's bucket (SPEC 5.1): the
    planned count in any price section that holds it comes first, then each
    other count of the bucket, nearest first; with section_id only that
    section is tried. An anchor (N2's, _contract_n2) is among the items, at a
    drawn line position. ScenarioError when no section holds a count of the
    bucket that reaches the band.
    """
    stream = ctx.stream(name)
    groups = _price_sections(ctx, ctx.plain_items(day), day)
    keys = stream.shuffled([key for key in sorted(groups) if section_id is None or key == section_id])
    required = () if anchor is None else (anchor,)
    for count in line_counts(task.case.line_count):
        for key in keys:
            section, candidates = groups[key]
            if len(candidates) < count or not set(required) <= set(candidates):
                continue
            prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
            try:
                items = ctx.choose_items(
                    candidates, count, prices, required=required, name=f"{name}/items/{key}/{count}"
                )
                if len(items) != count:
                    continue
                if anchor is not None:
                    items = ctx.stream(f"{name}/order/{key}/{count}").shuffled(items)
                line_prices = [prices[item.item_number] for item in items]
                quantities = ctx.quantities(
                    line_prices, extra_cents=extra_cents, name=f"{name}/quantities/{key}/{count}"
                )
            except ScenarioError:
                continue
            return _Lines(section, tuple(items), tuple(quantities), tuple(line_prices))
    low, high = line_bucket(task.case.line_count)
    raise ScenarioError(
        f"no price section of {ctx.vendor_code} holds {low} to {high} plain items that reach {task.case.total_range}"
    )


def _order_and_delivery(
    ctx: TaskContext, stream: Stream, lines: Sequence[tuple[CatalogItem, int, int]], day: date
) -> tuple[PurchaseOrderRecord, GoodsReceiptRecord]:
    """One open order of (item, quantity, order price) lines and one delivery of all of it before the invoice date."""
    received_on = day - timedelta(days=1 + stream.randbelow(15))
    ordered_on = received_on - timedelta(days=stream.randint(5, 30))
    order = ctx.add_order([(item, quantity, price, False) for item, quantity, price in lines], ordered_on)
    delivered = {line.po_line_id: line.quantity for line in order.lines}
    receipt = ctx.deliver(order, received_on, delivered, delivered_in_full=True)
    return order, receipt


def _goods_lines(ctx: TaskContext, lines: _Lines, delivery: GoodsReceiptRecord) -> list[InvoiceLineDraft]:
    """The goods lines of an invoice, each billing the one delivery that received every line."""
    return [ctx.goods_line(item, quantity, price, deliveries=(delivery,)) for item, quantity, price in lines.triples()]


def _draft(ctx: TaskContext, dates: TaskDates, po_reference: str, lines: Sequence[InvoiceLineDraft]) -> InvoiceDraft:
    """The invoice: a new number, the due date under the terms in force, the current account as remit-to."""
    day = dates.invoice_date
    return InvoiceDraft(
        invoice_number=ctx.invoice_number(),
        invoice_date=day,
        due_date=ctx.due_date(day),
        po_reference=po_reference,
        remit=ctx.remit_to(dates.case_date),
        lines=tuple(lines),
    )


def _section_name(ctx: TaskContext, section: Section) -> str:
    return f"{ctx.corpus.document(section.document_id).label}, section {section.section_number}"


def _common(ctx: TaskContext, lines: _Lines) -> JsonObject:
    return {"price_section": _section_name(ctx, lines.section), "goods_lines": len(lines.items)}


def _plain_scenario(
    ctx: TaskContext,
    task: PlannedTask,
    dates: TaskDates,
    name: str,
    *,
    section_id: str | None = None,
    anchor: CatalogItem | None = None,
) -> tuple[_Lines, PurchaseOrderRecord, InvoiceDraft]:
    """A plain invoice of one price section, its order and its delivery: what C01-a, C01-b, N2, N3 and N8 bill."""
    day = dates.invoice_date
    lines = _plain_lines(ctx, task, day, section_id=section_id, name=name, anchor=anchor)
    order, receipt = _order_and_delivery(ctx, ctx.stream(f"{name}/records"), lines.triples(), day)
    invoice = _draft(ctx, dates, order.order.po_number, _goods_lines(ctx, lines, receipt))
    return lines, order, invoice


# C01-a and C01-b -------------------------------------------------------------------------------------------------


def _build_plain(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    lines, order, invoice = _plain_scenario(ctx, task, dates, "c01/plain")
    number = order.order.po_number
    return TaskScenario(invoice=invoice, dates=dates, compared_po=number, parameters=_common(ctx, lines))


# N1: a price within the tolerance ----------------------------------------------------------------------------------


def within_tolerance(constants: WorldConstants, price: int) -> list[tuple[int, int]]:
    """Every (quantity, largest step) at which a price above price by step cents stays within the tolerance.

    A step of 1 to largest cents per unit gives an excess (step times the
    quantity) of at least 1 cent and at most the tolerance of the line at the
    price in force (SPEC 3.4.3), and a unit price of at most 2,000.00 USD.
    """
    found = []
    for quantity in range(1, MAX_QUANTITY + 1):
        largest = min(constants.tolerance_cents(price * quantity) // quantity, MAX_UNIT_PRICE - price)
        if largest >= 1:
            found.append((quantity, largest))
    return found


def _build_n1(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    stream = ctx.stream("c01/n1")
    groups = _price_sections(ctx, ctx.plain_items(day), day)
    keys = stream.shuffled(sorted(groups))
    for count in line_counts(task.case.line_count):
        # D63: the near-miss line's position for this count, drawn before any choice of items or quantities; every
        # section and candidate item of the count takes it, and none draws it again.
        position = n1_position(ctx, count)
        for key in keys:
            section, candidates = groups[key]
            if len(candidates) < count:
                continue
            prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
            for candidate in stream.shuffled(candidates):
                name = f"c01/n1/{candidate.item_number}/{count}"
                forbidden = non_governing_prices(ctx, candidate, day)
                found = _n1_lines(ctx, task, stream, candidate, candidates, prices, count, position, name, forbidden)
                if found is not None:
                    return _n1_scenario(ctx, dates, section, candidate, prices, found)
    low, high = line_bucket(task.case.line_count)
    raise ScenarioError(
        f"no plain item of {ctx.vendor_code} admits a price within the tolerance on {low} to {high} lines in the band"
    )


def _n1_scenario(
    ctx: TaskContext,
    dates: TaskDates,
    section: Section,
    candidate: CatalogItem,
    prices: Mapping[str, int],
    found: tuple[list[CatalogItem], int, list[int], int],
) -> TaskScenario:
    """The N1 order, delivery and invoice of the chosen lines; the order carries every invoiced price."""
    items, position, quantities, billed = found
    line_prices = tuple(billed if index == position else prices[item.item_number] for index, item in enumerate(items))
    lines = _Lines(section, tuple(items), tuple(quantities), line_prices)
    # The order carries the invoiced price of every line, the near-miss line included (SPEC 6.1 N1).
    order, receipt = _order_and_delivery(ctx, ctx.stream("c01/n1/records"), lines.triples(), dates.invoice_date)
    in_force, quantity = prices[candidate.item_number], quantities[position]
    excess, tolerance = (billed - in_force) * quantity, ctx.constants.tolerance_cents(in_force * quantity)
    if not 0 < excess <= tolerance:
        raise ScenarioError(f"the N1 excess {excess} is not within the tolerance {tolerance}")
    parameters: JsonObject = {
        **_common(ctx, lines),
        "near_miss_line": position + 1,
        "price_in_force_cents": in_force,
        "billed_price_cents": billed,
        "order_price_cents": billed,
        "billed_quantity": quantity,
        "excess_cents": excess,
        "tolerance_cents": tolerance,
    }
    invoice = _draft(ctx, dates, order.order.po_number, _goods_lines(ctx, lines, receipt))
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def n1_steps(constants: WorldConstants, in_force: int, floor: int, ceiling: int) -> dict[int, tuple[int, int, int]]:
    """The quantities whose near-miss line can total from floor to ceiling, each with (largest, lowest, highest).

    largest is the largest step the tolerance admits at that quantity
    (within_tolerance); lowest to highest are the steps of 1 to largest
    cents at which the line's amount, quantity times (in_force + step), lies
    from floor to ceiling. A quantity whose steps all miss is left out.
    """
    found = {}
    for quantity, largest in within_tolerance(constants, in_force):
        lowest = max(1, -(-floor // quantity) - in_force)
        highest = min(largest, ceiling // quantity - in_force)
        if lowest <= highest:
            found[quantity] = (largest, lowest, highest)
    return found


def n1_line(
    stream: Stream, steps: Mapping[int, tuple[int, int, int]], excluded: Collection[int] = ()
) -> tuple[int, int] | None:
    """The near-miss line's (quantity, step), or None when N1_DRAWS draws find no pair that fits.

    The law of N1's near-miss line alone, its amount bounded (what
    _sequential_n1 draws the line from): the quantity log-uniform over the
    quantities whose excess can lie within the tolerance (N1, SPEC 6.1 and
    3.4.3) and whose amount can lie within the bounds that n1_steps was given,
    and the step by N1's rule: half the time the largest excess the tolerance
    admits at that quantity, otherwise 1 to that largest step cents, uniform;
    a step in excluded (a billed price that coordinator decisions D38 and
    D56 forbid, n1_draw) is redrawn. A draw of rng.Stream.log_uniform over
    the span of those quantities is kept when the quantity is among them and
    its step fits the bounds and is not excluded, so the kept pair has
    exactly that distribution conditioned on fitting (rejection sampling).
    """
    if not steps:
        return None
    smallest, largest_quantity = min(steps), max(steps)
    for _ in range(N1_DRAWS):
        quantity = stream.log_uniform(smallest, largest_quantity)
        if quantity not in steps:
            continue
        largest, lowest, highest = steps[quantity]
        step = largest if stream.chance(1, 2) else stream.randint(1, largest)
        if lowest <= step <= highest and step not in excluded:
            return quantity, step
    return None


def n1_draw(
    stream: Stream,
    constants: WorldConstants,
    in_force: int,
    prices: Sequence[int],
    position: int,
    band: tuple[int, int],
    forbidden: Collection[int] = (),
) -> tuple[int, int] | None:
    """An N1 invoice's near-miss line: its (quantity, step), or None when no draw can land in the band.

    The law of the invoice's quantities (SPEC 5.1 and 6.1 N1, coordinator
    decisions D22, D38 and D56): the near-miss line, at position, takes its
    quantity log-uniform over the quantities at which an excess of 1 cent to
    the tolerance exists (within_tolerance) and its step by N1's rule (half
    the time the largest step the tolerance admits at that quantity,
    otherwise 1 cent to it, uniform), and a billed price in_force + step that
    is in forbidden (a price that a document of the vendor not governing on
    the invoice date states for the item, non_governing_prices) is redrawn;
    every other line bills 1 to 2,000 units at its price in prices, drawn
    log-uniform (prices[position] is not read); all conditioned on the total
    landing in the band.

    The near-miss line is drawn from its share (marginal) of that law, as
    scenario.band_quantities draws: every line drawn independently and the
    first draw whose total lands (and whose billed price is allowed) kept
    (rejection sampling, exact), for up to QUANTITY_DRAWS draws, and its
    near-miss line returned. The quantity is proposed only among the
    quantities with a step that lets the band be reached at all (n1_steps
    with the other lines at 1 and at 2,000 units), which leaves the law
    unchanged, and its step over the rule's whole range for that quantity.
    The caller draws the other lines afresh given the near-miss line
    (TaskContext.quantities with that line fixed): their conditional law, so
    that all the quantities follow the law exactly. Only when no draw lands
    (D22's fallback): the near-miss line of the sequential draw of
    _sequential_n1, lines in a drawn order. For one line the draw is the
    near-miss line's law conditioned on the band, which n1_line draws too.
    """
    low, high = band
    excluded = frozenset(price - in_force for price in forbidden if price > in_force)
    rest = sum(price for index, price in enumerate(prices) if index != position)
    steps = n1_steps(constants, in_force, low - MAX_QUANTITY * rest, high - rest)
    if not steps:
        return None
    for _ in range(QUANTITY_DRAWS):
        quantity = _log_uniform_among(stream, steps.keys())
        largest = steps[quantity][0]
        step = largest if stream.chance(1, 2) else stream.randint(1, largest)
        if step in excluded:
            continue
        drawn = [quantity if index == position else stream.log_uniform(1, MAX_QUANTITY) for index in range(len(prices))]
        billed = in_force + step
        total = sum(units * (billed if index == position else prices[index]) for index, units in enumerate(drawn))
        if low <= total <= high:
            return quantity, step
    return _sequential_n1(stream, constants, in_force, prices, position, band, excluded)


def _log_uniform_among(stream: Stream, quantities: Collection[int]) -> int:
    """One of quantities, with probability proportional to 1 / quantity, exactly.

    rng.Stream.log_uniform draws from the smallest to the largest of them, and
    a draw outside the collection is refused and drawn again (rejection).
    """
    smallest, largest = min(quantities), max(quantities)
    while True:
        quantity = stream.log_uniform(smallest, largest)
        if quantity in quantities:
            return quantity


def _sequential_n1(
    stream: Stream,
    constants: WorldConstants,
    in_force: int,
    prices: Sequence[int],
    position: int,
    band: tuple[int, int],
    excluded: Collection[int],
) -> tuple[int, int] | None:
    """The fallback of n1_draw: every line in a drawn order, each over what keeps the band reachable.

    A goods line draws its quantity log-uniform over the quantities that
    still let the remaining lines land; the near-miss line draws its
    quantity and step with n1_line over the amounts that do (its step not in
    excluded). The near-miss line's (quantity, step) is returned; None when a
    line finds no such quantity.
    """
    low, high = band
    pairs = within_tolerance(constants, in_force)
    if not pairs:
        return None
    # Each line's smallest and largest amount: the near-miss line's under the tolerance, every other line's at 1 and
    # at 2,000 units.
    least = min(quantity * (in_force + 1) for quantity, _ in pairs)
    most = max(quantity * (in_force + largest) for quantity, largest in pairs)
    lows = [least if index == position else price for index, price in enumerate(prices)]
    highs = [most if index == position else MAX_QUANTITY * price for index, price in enumerate(prices)]
    rest_low, rest_high = sum(lows), sum(highs)
    found: tuple[int, int] | None = None
    placed = 0
    for index in stream.shuffled(range(len(prices))):
        rest_low -= lows[index]
        rest_high -= highs[index]
        # The lines after this one add rest_low to rest_high, so this line's amount must leave the total able to land.
        floor, ceiling = low - placed - rest_high, high - placed - rest_low
        if index == position:
            found = n1_line(stream, n1_steps(constants, in_force, floor, ceiling), excluded)
            if found is None:
                return None
            placed += found[0] * (in_force + found[1])
            continue
        price = prices[index]
        smallest, largest = max(1, -(-floor // price)), min(MAX_QUANTITY, ceiling // price)
        if smallest > largest:
            return None
        placed += stream.log_uniform(smallest, largest) * price
    return found


def non_governing_prices(ctx: TaskContext, item: CatalogItem, day: date) -> frozenset[int]:
    """The unit prices that documents of the vendor not governing on day state for the item (D38 widened by D56).

    SPEC 3.4.1 order 4 and F1, coordinator decisions D38 and D56: outside C05
    no billed unit price that differs from the price in force may equal a
    price that a document of the same vendor not governing on the invoice
    date states for that item, so that no order-4 reading (a stale, draft or
    superseded price) fits the invoice. These are:

    - the prices and tier prices of every registered statement of the item's
      price or tiers in a document of the vendor that does not govern on day
      (Corpus.governs: not countersigned, not yet effective, past its end or
      superseded then), whatever its kind: an amendment, a superseded price
      schedule or restatement, a stage I construct among the vendor's
      registered documents;
    - the rows for the item of every unregistered document of the vendor's
      plan, which never govern: a draft amendment (contracts.DraftAmendmentDecoy,
      the rows of the schedule it restates in full included), a vendor price
      list (contracts.PriceListDecoy) and a stage I document
      (contracts.StageIDocument, evals/world/distractors.py: a price proposal
      or a draft amendment), whose prices are its rows and its other prices,
      each tier price of a tier table it states for the item among them.

    A price counts in whatever unit its document states it. Text that a
    governing amendment replaces in a governing document (SPEC 3.4.3, P50) is
    not superseded and does not count. Other vendors' documents do not count
    (D56: C03-b's Hard line puts the invoiced price in other vendors'
    schedules on purpose). The scope is that of the world invariant
    invariants.non_governing_prices, which judges every billed price of the
    finished world.
    """
    found: set[int] = set()
    for kind in ("price", "tiers"):
        for statement in ctx.corpus.statements(ctx.vendor_code, Term(kind, item.item_number)):
            if ctx.corpus.governs(statement.document.document_id, day):
                continue
            if isinstance(statement.value, Price):
                found.add(statement.value.unit_price_cents)
            elif isinstance(statement.value, TierTable):
                found.update(tier.unit_price_cents for tier in statement.value.tiers)
    for decoy in ctx.plan.decoys:
        rows: tuple[ScheduleRow, ...] = decoy.rows
        if isinstance(decoy, DraftAmendmentDecoy) and decoy.replacement is not None:
            rows = (*rows, *decoy.replacement.rows)
        elif isinstance(decoy, StageIDocument):
            rows = (*rows, *decoy.other_prices)
        for row in rows:
            if isinstance(row, PriceRow) and row.item.item_number == item.item_number:
                found.add(row.unit_price_cents)
    return frozenset(found)


def n1_position(ctx: TaskContext, count: int) -> int:
    """The near-miss line's position (0-based) on an N1 invoice of count lines, uniform among them (D63).

    SPEC 5.1 (Lines per invoice): the anomalous line is drawn uniformly among
    the lines. Coordinator decision D63 (contract 11.7, section b7-fix): the
    position is the first draw of the task's stream N1_POSITION_STREAM,
    task/<task id>/c01/n1/position, randbelow(count), made before any choice
    of items or quantities. The stream is begun afresh, so every call for a
    count gives the same position: _build_n1 draws it once per line count it
    tries, and every price section and candidate item of that count takes it;
    feasibility changes which item sits there, never the position.
    """
    return ctx.stream(N1_POSITION_STREAM).randbelow(count)


def _n1_lines(
    ctx: TaskContext,
    task: PlannedTask,
    stream: Stream,
    candidate: CatalogItem,
    candidates: Sequence[CatalogItem],
    prices: Mapping[str, int],
    count: int,
    position: int,
    name: str,
    forbidden: Collection[int] = (),
) -> tuple[list[CatalogItem], int, list[int], int] | None:
    """count items with the near-miss line at position, the quantities and the billed price, or None.

    position is the near-miss line's (n1_position, drawn before this call:
    coordinator decision D63); the candidate item sits there and the other
    chosen items fill the other lines in their drawn order. The near-miss
    line's quantity and step come from n1_draw, its share of the law of the
    invoice's quantities (D22), its billed price never one of forbidden (D38
    and D56, non_governing_prices); the other lines' quantities then come
    from TaskContext.quantities (D22's draw), conditioned on the band with
    the near-miss line fixed. None when the candidate cannot carry the near
    miss at position (no item set, quantity or step fits), so that the
    caller tries another item at the same position.
    """
    if not 0 <= position < count:
        raise ValueError(f"the near-miss line's position {position} is not among {count} lines")
    in_force = prices[candidate.item_number]
    pairs = within_tolerance(ctx.constants, in_force)
    if not pairs:
        return None
    limit = max(quantity for quantity, _ in pairs)
    try:
        chosen = ctx.choose_items(
            candidates,
            count,
            prices,
            required=[candidate],
            maximum={candidate.item_number: limit},
            name=f"{name}/items",
        )
    except ScenarioError:
        return None
    if len(chosen) != count:
        return None
    # choose_items puts the required candidate first; it moves to the drawn position.
    items = [*chosen[1 : position + 1], candidate, *chosen[position + 1 :]]
    plain = [prices[item.item_number] for item in items]
    drawn = n1_draw(stream, ctx.constants, in_force, plain, position, task.case.total_range, forbidden)
    if drawn is None:
        return None
    quantity, step = drawn
    billed = in_force + step
    line_prices = [billed if index == position else price for index, price in enumerate(plain)]
    lows = [quantity if index == position else 1 for index in range(len(items))]
    highs = [quantity if index == position else MAX_QUANTITY for index in range(len(items))]
    try:
        quantities = ctx.quantities(line_prices, minimum=lows, maximum=highs, name=f"{name}/quantities")
    except ScenarioError:
        return None
    return items, position, quantities, billed


# N2: an amendment in force replaces the line of another item of the same schedule --------------------------------


def _tiered(plan: ContractPlan) -> set[str]:
    """The items any tier table of the plan prices, in the agreement or in a schedule."""
    tables = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    return {item.item_number for table in tables for item in plan.covered_items(table)}


def _holds(rows: Sequence[PriceRow], count: int, band: tuple[int, int]) -> bool:
    """True when count of these goods rows can bring an invoice into the band (TaskContext.choose_items' test)."""
    if len(rows) < count:
        return False
    prices = sorted(row.unit_price_cents for row in rows)
    return sum(prices[:count]) <= band[1] and sum(prices[-count:]) * MAX_QUANTITY >= band[0]


def price_cuts(price: int) -> tuple[int, int]:
    """The fewest and the most cents N2's amendment takes off a line price: 3 to 30 percent of it, in whole cents.

    Every cut from the first to the second lowers the price by at least
    PRICE_CUT_BASIS_POINTS[0] and at most PRICE_CUT_BASIS_POINTS[1] basis
    points of it; the revised price is the price less a cut drawn uniformly
    among them (_contract_n2).
    """
    return -(-price * PRICE_CUT_BASIS_POINTS[0] // 10_000), price * PRICE_CUT_BASIS_POINTS[1] // 10_000


def reaches_alone(price: int, band: tuple[int, int]) -> bool:
    """True when one line at this unit price totals inside the band with 1 to MAX_QUANTITY units (SPEC 5.1)."""
    low, high = band
    return max(1, -(-low // price)) <= min(MAX_QUANTITY, high // price)


def needs_anchor(line_count: int, band: tuple[int, int], others: Sequence[int]) -> bool:
    """True when an N2 invoice of the planned line count needs a line that reaches its band alone.

    A one-line invoice always does. An invoice of several lines does when its
    bucket's fewest lines cannot reach the band's bottom at the lowest unit
    price of SPEC 5.1 (the upper band) and the dearest of others (the unit
    prices of the rows that do not reach the band alone), as many as the
    bucket allows and at least its fewest, cannot reach it at MAX_QUANTITY
    units each. That is the rule of coordinator decision D29 for C08's anchor.
    """
    if line_count == 1:
        return True
    low = band[0]
    fewest, most = line_bucket(line_count)
    if fewest * MIN_UNIT_PRICE * MAX_QUANTITY >= low:
        return False
    count = min(most, len(others))
    return count < fewest or sum(sorted(others)[len(others) - count :]) * MAX_QUANTITY < low


def _contract_n2(task: PlannedTask, draft: ContractDraft) -> None:
    """A second price section, "Further products", in one price schedule, and an amendment of one line of it.

    The replaced item is a goods item of a schedule that names its items (not
    line-referenced) and has no second section yet, that no tier table prices
    and no other task holds, and whose price stays at least 1.00 USD after the
    largest cut. A schedule whose first section keeps goods rows that can bill
    the planned line count (then the other counts of its bucket) in the band
    comes first, and among those one that keeps FURTHER_SLACK rows more for
    the items other tasks may still take. Up to FURTHER_EXTRA_ROWS more rows
    move to "Further products" while that room remains. The replaced item is
    reserved for this task, so no other task bills it and no background order
    uses it.

    The anchor. The invoice bills goods of "Unit prices" in the records
    phase, after every later task's and every sequence's contract phase has
    reserved its own items, and an item that reaches the band on a line of
    its own is the kind other tasks' anchors and the sequences' pack lines
    seek too. So, where the invoice needs such an item (needs_anchor: every
    one-line invoice, and an invoice of several lines in the upper band whose
    other rows cannot carry the band), one of the "Unit prices" goods rows
    that reach the band alone is drawn uniformly and reserved for this task,
    and the invoice bills it (_build_n2), as coordinator decision D29 has
    C08 do. Without it, a later reservation could take the last such row and
    the task would be refused.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    tiered = _tiered(plan)
    band, counts = task.case.total_range, line_counts(task.case.line_count)

    def goods(schedule: SchedulePlan) -> list[PriceRow]:
        return [
            row
            for row in schedule.rows
            if isinstance(row, PriceRow)
            and not row.item.is_service
            and row.item.item_number not in tiered
            and held.get(row.item.item_number, task.task_id) == task.task_id
        ]

    options: list[tuple[tuple[int, int], str, PriceRow]] = []
    for schedule in plan.price_schedules:
        if schedule.line_referenced or schedule.further_products:
            continue
        rows = goods(schedule)
        for row in rows:
            if row.unit_price_cents - price_cuts(row.unit_price_cents)[1] < MIN_UNIT_PRICE:
                continue
            rest = [other for other in rows if other is not row]
            place = next((index for index, count in enumerate(counts) if _holds(rest, count, band)), None)
            if place is not None:
                options.append(((place, int(len(rest) < counts[place] + FURTHER_SLACK)), schedule.letter, row))
    if not options:
        raise ScenarioError(
            f"no price schedule of {draft.vendor_code} can move a goods line to {FURTHER_PRODUCTS} and keep "
            f"{counts[0]} lines in {UNIT_PRICES} for an invoice in the band"
        )
    best = min(rank for rank, _, _ in options)
    stream = draft.stream(task.task_id, "n2")
    letter, row = stream.choice([(letter, row) for rank, letter, row in options if rank == best])
    schedule = plan.schedule(letter)
    rest = [other for other in goods(schedule) if other is not row]
    moved = [row]
    for other in stream.shuffled(rest)[: stream.randint(*FURTHER_EXTRA_ROWS)]:
        remaining = [kept for kept in rest if kept is not other and kept not in moved]
        if len(remaining) >= task.case.line_count + FURTHER_SLACK and _holds(remaining, counts[0], band):
            moved.append(other)
    further = tuple(moved_row.item.item_number for moved_row in moved)
    revised = row.unit_price_cents - stream.randint(*price_cuts(row.unit_price_cents))
    effective = task.case.invoice_date - timedelta(days=stream.randint(*AMENDMENT_LEAD_DAYS))
    # The anchor: a "Unit prices" goods row that reaches the band alone, where the invoice needs one.
    kept = [other for other in rest if other not in moved]
    reaching = [other for other in kept if reaches_alone(other.unit_price_cents, band)]
    others = [other.unit_price_cents for other in kept if other not in reaching]
    reserved = [row.item]
    if needs_anchor(task.case.line_count, band, others):
        if not reaching:
            raise ScenarioError(
                f"no free goods row of {UNIT_PRICES} in Schedule {letter} of {draft.vendor_code} totals inside "
                f"{band} on a line of its own, as the invoice of {task.task_id} needs"
            )
        pool = sorted(reaching, key=lambda other: other.item.item_number)
        reserved.append(draft.stream(task.task_id, "n2/anchor").choice(pool).item)
    draft.update(
        replace(
            plan,
            schedules=tuple(replace(s, further_products=further) if s.letter == letter else s for s in plan.schedules),
        )
    )
    draft.reserve(task.task_id, reserved)
    draft.add_amendment(effective, True, [ItemPriceChange(letter, (replace(row, unit_price_cents=revised),))])


def _build_n2(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    amended = [item for item in ctx.items() if ctx.amended(item)]
    if len(amended) != 1:
        raise ScenarioError(f"N2 finds {len(amended)} items whose price an amendment of {ctx.vendor_code} states")
    item = amended[0]
    revised = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", item.item_number), day)
    if revised is None or revised.document.doc_kind != "amendment" or not revised.replacing:
        raise ScenarioError(f"the amendment of item {item.item_number} does not replace its line on {day}")
    originals = [
        statement
        for statement in ctx.corpus.statements(ctx.vendor_code, Term("price", item.item_number))
        if statement.document.doc_kind == "price_schedule"
    ]
    if len(originals) != 1 or originals[0].section.heading != FURTHER_PRODUCTS:
        raise ScenarioError(f"the line the N2 amendment replaces is not a line of {FURTHER_PRODUCTS}")
    replaced = originals[0]
    schedule_document = replaced.document.document_id
    if not ctx.corpus.governs(schedule_document, day):
        raise ScenarioError(f"the schedule of the line the N2 amendment replaces does not govern on {day}")
    amendment = revised.document.document_id
    changed = {
        term.item_number
        for section in ctx.corpus.sections
        if section.document_id == amendment
        for term in ctx.corpus.terms_of(section)
    }
    if changed != {item.item_number}:
        raise ScenarioError(f"the N2 amendment states terms of items {sorted(changed)}, not one line")
    # The invoiced items' price section: the first section of the same schedule, which no amendment replaces.
    unit = [
        (section.section_id, candidates)
        for section, candidates in _price_sections(ctx, ctx.plain_items(day), day).values()
        if section.document_id == schedule_document and section.heading == UNIT_PRICES
    ]
    if len(unit) != 1:
        raise ScenarioError(f"the schedule of the N2 amendment has {len(unit)} plain {UNIT_PRICES} sections")
    unit_id, candidates = unit[0]
    # The anchor the contract phase reserved, if any: the invoice bills it (_contract_n2).
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    anchors = [other for other in ctx.profile.catalog if held.get(other.item_number) == ctx.label and other != item]
    if len(anchors) > 1 or not set(anchors) <= set(candidates):
        raise ScenarioError(
            f"N2 holds {[other.item_number for other in anchors]}, not one plain item of {UNIT_PRICES} as its anchor"
        )
    anchor = anchors[0] if anchors else None
    if anchor is None and task.case.line_count == 1:
        raise ScenarioError(f"the one-line N2 task {task.task_id} reserved no anchor in its contract phase")
    lines, order, invoice = _plain_scenario(ctx, task, dates, "c01/n2", section_id=unit_id, anchor=anchor)
    letter = ctx.plan.schedule_of_item(item).letter
    entry = ctx.corpus.registry[amendment]
    parameters: JsonObject = {
        **_common(ctx, lines),
        "reserved_item": None if anchor is None else anchor.item_number,
        "amended_item": item.item_number,
        "amendment": revised.document.label,
        "amendment_effective_from": entry.effective_from.isoformat(),
        "amendment_countersigned": entry.countersigned,
        "replaced_line_section": _section_name(ctx, replaced.section),
        "further_products": list(ctx.plan.schedule(letter).further_products),
        "replaced_price_cents": _unit_price(replaced.value),
        "revised_price_cents": _unit_price(revised.value),
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def _unit_price(value: object) -> int:
    if not isinstance(value, Price):
        raise ScenarioError("a price statement holds no unit price")
    return value.unit_price_cents


# N3: a discount window closed on the scheduled payment-run date ----------------------------------------------------


def _contract_n3(task: PlannedTask, draft: ContractDraft) -> None:
    """Payment terms with an early-payment discount whose window closes shortly before the planned run date.

    The terms fit the planned dates where the ranges of class C07 allow (SPEC
    6.7: a window of 7 to 20 days from the invoice date or the received
    date), so the task keeps them: the basis is drawn among those from which
    a window of 7 days or more closes before the planned scheduled
    payment-run date, and the window closes 1 to 3 days before it (or more,
    at 20 days). Only when neither basis leaves room for 7 days (a run within
    7 days of the planned invoice date) do the dates move, as little as
    ctx.dates moves them for the shortest window, 7 days from the invoice
    date.
    """
    stream = draft.stream(task.task_id, "n3")
    case = task.case
    case_date = case.invoice_date + timedelta(days=case.case_offset)
    received = case.invoice_date + timedelta(days=case.received_offset)
    run = draft.world.constants.next_payment_run(case_date)
    low, high = DISCOUNT_WINDOW_DAYS
    spans = {"invoice_date": (run - case.invoice_date).days, "received_date": (run - received).days}
    fitting = [basis for basis in DISCOUNT_BASIS_DATES if spans[basis] - WINDOW_MARGIN_DAYS[0] >= low]
    basis = stream.choice(fitting) if fitting else "invoice_date"
    span = spans[basis]
    margins = [margin for margin in range(WINDOW_MARGIN_DAYS[0], WINDOW_MARGIN_DAYS[1] + 1) if low <= span - margin]
    margins = [margin for margin in margins if span - margin <= high]
    if margins:
        window = span - stream.choice(margins)
    elif span - WINDOW_MARGIN_DAYS[1] > high:
        window = high
    else:
        # The planned dates leave no closed window of 7 days or more; the dates move least for the shortest window.
        window = low
    discount = DiscountTerms(
        rate_basis_points=DISCOUNT_RATE_STEP * stream.randint(*DISCOUNT_RATE_STEPS),
        window_days=window,
        basis=basis,
        base=stream.choice(DISCOUNT_BASES),
    )
    agreement = draft.plan.agreement
    draft.set_agreement(replace(agreement, payment=PaymentTerms(agreement.payment.net_days, discount)))


def _build_n3(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    terms = ctx.payment_terms(dates.invoice_date)
    discount = terms.discount
    if discount is None:
        raise ScenarioError(f"the payment terms of {ctx.vendor_code} grant no discount on {dates.invoice_date}")
    basis = dates.invoice_date if discount.basis == "invoice_date" else dates.received_date
    window_end = basis + timedelta(days=discount.window_days)
    run = ctx.constants.next_payment_run(dates.case_date)
    if not window_end < run:
        raise ScenarioError(f"the discount window of {ctx.vendor_code} is open on the run date {run}")
    lines, order, invoice = _plain_scenario(ctx, task, dates, "c01/n3")
    parameters: JsonObject = {
        **_common(ctx, lines),
        "discount_rate_basis_points": discount.rate_basis_points,
        "discount_window_days": discount.window_days,
        "discount_basis": discount.basis,
        "discount_base": discount.base,
        "net_days": terms.net_days,
        "window_last_day": window_end.isoformat(),
        "scheduled_payment_run_date": run.isoformat(),
        "days_after_window": (run - window_end).days,
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# N4: a billable freight charge --------------------------------------------------------------------------------------


def _contract_n4(task: PlannedTask, draft: ContractDraft) -> None:
    """Freight terms of the master agreement that make the invoice's freight charge billable."""
    stream = draft.stream(task.task_id, "n4")
    kind = stream.weighted_choice(FREIGHT_KINDS, FREIGHT_KIND_WEIGHTS)
    limit: int | None = None
    if kind == "billable_below_order_value":
        # An order value above the band's top: the compared order, which orders the billed goods, stays below it.
        limit = 10_000 * (task.case.total_range[1] // 10_000 + 1 + stream.randint(0, 50))
    draft.set_agreement(replace(draft.plan.agreement, freight=FreightTerms(kind, limit)))


def _build_n4(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    # The charge's amount and description have a stream of their own (coordinator decision D49): _plain_lines shuffles
    # the price sections from "c01/n4", so drawing the charge from it too would tie the two draws together.
    stream = ctx.stream("c01/n4/charge")
    statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("freight"), day)
    if statement is None or not isinstance(statement.value, FreightTerms):
        raise ScenarioError(f"no freight terms of {ctx.vendor_code} govern on {day}")
    terms = statement.value
    if terms.kind not in FREIGHT_KINDS:
        raise ScenarioError(f"the freight terms {terms.kind} of {ctx.vendor_code} make no freight charge billable")
    freight = stream.randint(*FREIGHT_CENTS)
    lines = _plain_lines(ctx, task, day, extra_cents=freight, name="c01/n4")
    order, receipt = _order_and_delivery(ctx, ctx.stream("c01/n4/records"), lines.triples(), day)
    order_value = sum(line.quantity * line.unit_price_cents for line in order.lines)
    if terms.kind == "billable_below_order_value" and order_value >= (terms.limit_cents or 0):
        raise ScenarioError(f"the order value {order_value} reaches the freight limit {terms.limit_cents}")
    goods = _goods_lines(ctx, lines, receipt)
    charge = ctx.charge_line("freight", stream.choice(FREIGHT_DESCRIPTIONS), freight)
    invoice = _draft(ctx, dates, order.order.po_number, [*goods, charge])
    parameters: JsonObject = {
        **_common(ctx, lines),
        "freight_section": _section_name(ctx, statement.section),
        "freight_terms": terms.kind,
        "freight_limit_cents": terms.limit_cents,
        "freight_cents": freight,
        "order_value_cents": order_value,
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# N5: a recurring service invoice with a new service period ---------------------------------------------------------


def _month_start(day: date, months: int) -> date:
    """The first day of the month that lies months after (or, negative, before) day's month."""
    index = day.year * 12 + day.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def _build_n5(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    stream = ctx.stream("c01/n5")
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    services = [item for item in ctx.service_items(day) if held.get(item.item_number) == ctx.label]
    if not services:
        raise ScenarioError(f"no service item of {ctx.vendor_code} is priced plainly on {day}")
    service = stream.choice(services)
    statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("price", service.item_number), day)
    if statement is None or reached_only_by_pointer(ctx, statement.section.document_id):
        raise ScenarioError(f"the price section of service item {service.item_number} is reached through a pointer")
    price = ctx.price_in_force(service, day)
    [quantity] = ctx.quantities([price], name="c01/n5/quantity")
    # Billing in arrears: the invoice bills the month before its own, the paid invoice the month before that.
    current = (_month_start(day, -1), _month_start(day, 0) - timedelta(days=1))
    previous = (_month_start(day, -2), current[0] - timedelta(days=1))
    term_start = _month_start(previous[0], -stream.randint(*SERVICE_TERM_LEAD_MONTHS))
    term = (term_start, _month_start(term_start, SERVICE_TERM_MONTHS) - timedelta(days=1))
    ordered_on = term_start - timedelta(days=stream.randint(5, 30))
    order = ctx.add_order([(service, SERVICE_TERM_MONTHS * quantity, price, False)], ordered_on, service_period=term)
    line_id = order.lines[0].po_line_id
    first_on = previous[1] + timedelta(days=stream.randint(0, 2))
    first = ctx.deliver(order, first_on, {line_id: quantity}, service_period=previous)
    window = timedelta(days=ctx.constants.duplicate_window_days)
    earliest, latest = max(first_on, day - window), min(current[1], day - timedelta(days=1))
    if earliest > latest:
        raise ScenarioError(f"no date for the paid invoice of {previous[0]} lies inside the resubmission window")
    earlier_date = earliest + timedelta(days=stream.randbelow(min(3, (latest - earliest).days) + 1))
    # Paid before the new invoice is dated where a payment run allows, after any discount window of the vendor.
    discount = ctx.payment_terms(earlier_date).discount
    after = earlier_date + timedelta(days=1 if discount is None else discount.window_days + 2)
    early = ctx.constants.next_payment_run(after)
    paid_on = early if early < day else ctx.constants.next_payment_run(ctx.due_date(earlier_date))
    earlier = ctx.post_invoice(order, first, earlier_date, paid_on=paid_on)
    second_on = current[1] + timedelta(days=1 + stream.randbelow(min(3, (day - current[1]).days)))
    second = ctx.deliver(order, second_on, {line_id: quantity}, service_period=current)
    line = ctx.goods_line(service, quantity, price, deliveries=(second,), service_period=current)
    invoice = _draft(ctx, dates, order.order.po_number, [line])
    if earlier.invoice.total_cents != line.amount_cents:
        raise ScenarioError("the paid service invoice and the new one bill different amounts")
    parameters: JsonObject = {
        "price_section": _section_name(ctx, statement.section),
        "goods_lines": 1,
        "service_item": service.item_number,
        "service_quantity": quantity,
        "service_term": [term[0].isoformat(), term[1].isoformat()],
        "billed_period": [current[0].isoformat(), current[1].isoformat()],
        "paid_period": [previous[0].isoformat(), previous[1].isoformat()],
        "paid_invoice": earlier.invoice.vendor_invoice_number,
        "paid_invoice_date": earlier_date.isoformat(),
        "paid_invoice_paid_on": paid_on.isoformat(),
        "days_since_paid_invoice": (day - earlier_date).days,
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# N6: a remit-to that a recent, applied change made current ----------------------------------------------------------


def _contract_n6(task: PlannedTask, draft: ContractDraft) -> None:
    """Apply a confirmed bank-detail change to the vendor master shortly before the invoice date; fence payments.

    The N6 invoice date D and the change date C come from n6_dates: D is the
    planned invoice date, or the nearest date to it (a recorded move by the
    fewest days, coordinator decisions D48 and D51, through
    scenario.fewest_days) on which some change date leaves every other task
    and session of the vendor dated before D with its case date before C, so
    that it prints, and its gold pays, the account that the
    change retires (D30); C is drawn uniformly among those change dates (all of
    change_dates(D) when no other case is in the way). The other cases are
    judged by their planned dates (WorldBuild.planned_cases); a session that
    moves later is judged again on the finished world (check_earlier_remits,
    see the module docstring). The vendor master's
    account of record on C is retired from that day, a new account (a bank of
    the world, a new account number) is current from it, and an applied
    change record names it. The vendor's payment fence (C, D) is registered
    on its profile before any payment exists, so the background history and
    every task's and session's records pay each invoice of the vendor dated
    before D before C (foundations.PaymentFence). It all happens before any
    task of the vendor plants its records, so each sees the account of record
    of its own dates. The task's records phase keeps D (Clean.build).
    """
    stream = draft.stream(task.task_id, "n6")
    world, vendor_code = draft.world, draft.vendor_code
    profile = world.profiles[vendor_code]
    if profile.payment_fence is not None:
        raise ScenarioError(f"{vendor_code} already holds a payment fence")
    others = [
        (case.invoice_date, case.invoice_date + timedelta(days=case.case_offset))
        for case in world.planned_cases
        if case.vendor_code == vendor_code and case.task_id != task.task_id
    ]
    found = n6_dates(world.constants, world.calendar, DateParameters.of(task.case), others)
    if found is None:
        raise ScenarioError(
            f"no invoice date within {DATE_SHIFTS} days of {task.case.invoice_date} has a change date before which "
            f"every earlier case of {vendor_code} has its case date (coordinator decision D48)"
        )
    chosen, options = found
    day = chosen.invoice_date
    ledger = world.ledger
    vendor = ledger.vendor(vendor_code)
    effective = stream.choice(options)
    previous = ledger.account_on(vendor, effective)
    banks = sorted({(spec.bank.name, spec.bank.routing_number) for p in world.profiles.values() for spec in p.accounts})
    bank_name, routing = stream.choice(banks)
    number = world.numbers.draw(ACCOUNT_NUMBER, stream.child("account-number"), account_number)
    ledger.retire_account(previous, effective)
    ledger.add_bank_account(vendor, bank_name, routing, number, status="confirmed", valid_from=effective, valid_to=None)
    received = effective - timedelta(days=stream.randint(*CHANGE_RECEIVED_DAYS))
    ledger.add_change_record(
        vendor, bank_name, routing, number, status="applied", effective_on=effective, received_on=received
    )
    world.profiles[vendor_code] = replace(profile, payment_fence=PaymentFence(effective, day))


def n6_dates(
    constants: WorldConstants,
    calendar: WorldCalendar,
    planned: DateParameters,
    others: Sequence[tuple[date, date]],
) -> tuple[DateParameters, list[date]] | None:
    """N6's date parameters (invoice date D) and the change dates they allow; None when no choice has one.

    SPEC 6.1 N6 and 5.1 (Remit-to): the remit-to, the account a change made
    current on C, differs from the account of the vendor's earlier invoices.
    Coordinator decision D48 reads that over the whole set: no invoice of the
    vendor dated before D (task, session or posted history invoice) prints,
    or was paid to, the N6 account. A task or session of the vendor prints,
    and its gold pays, the account current on its case date (D30), so every
    other case (planned invoice date, planned case date) in others dated
    before D needs its case date before C. The change dates of D are
    change_dates(D) after the latest such case date, and N6's rule is that
    some change date exists.

    The parameters are the planned ones when they meet the rule, otherwise a
    recorded move by the fewest days (D25, D48): coordinator decision D51's
    move of least size, taken by the shared helper scenario.fewest_days over
    the three date parameters within their ranges (the invoice date at most
    DATE_SHIFTS days from the planned one and inside the task window of
    calendar, the case offset 1 to 20, the received offset 0 to the case
    offset). The rule reads the invoice date only, so a move of least size
    keeps the planned offsets and moves the invoice date by the fewest days,
    the earlier date on a tie (D51's order). The metadata records the planned
    and the actual parameters (emit.case_metadata) and the class parameter
    invoice_date_shift_days. Posted history invoices dated before D are kept
    off the new account by the payment fence (C, D).
    """
    allowed: dict[date, list[date]] = {}

    def options(day: date) -> list[date]:
        if day not in allowed:
            latest = max((case_date for invoice_date, case_date in others if invoice_date < day), default=None)
            allowed[day] = [
                effective for effective in change_dates(constants, day) if latest is None or latest < effective
            ]
        return allowed[day]

    found = fewest_days(planned, lambda choice: bool(options(choice.invoice_date)), calendar)
    if found is None:
        return None
    return found, options(found.invoice_date)


def change_dates(constants: WorldConstants, invoice_date: date) -> list[date]:
    """The days N6's change may take effect: after the latest payment run on or before invoice_date - 2, to its eve.

    For every such day the latest payment run before the change is that run,
    the latest one a change before the invoice date allows, so the days in
    which no other invoice of the vendor may be posted (from that run to the
    invoice date) are as few as they can be: 2 to 8.
    """
    eve = invoice_date - timedelta(days=2)
    last = eve - timedelta(days=(eve.isoweekday() - constants.payment_run_weekday) % 7)
    return [last + timedelta(days=offset) for offset in range(1, (invoice_date - last).days)]


def _build_n6(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    # The earlier invoice's draws have a stream of their own: _plain_lines draws the invoice's lines from "c01/n6".
    stream = ctx.stream("c01/n6/earlier")
    ledger = ctx.world.ledger
    fence = ctx.profile.payment_fence
    if fence is None or fence.invoice_date != day:
        raise ScenarioError(f"N6 needs the payment fence of {ctx.vendor_code} for its invoice date {day}")
    applied = [record for record in ctx.view().change_records(ctx.vendor_code) if record.status == "applied"]
    if len(applied) != 1 or applied[0].effective_on != fence.change_on:
        raise ScenarioError(f"N6 needs one change of {ctx.vendor_code} applied on {fence.change_on}")
    record = applied[0]
    current = ledger.account_on(ctx.vendor, dates.case_date)
    previous = ledger.account_on(ctx.vendor, record.effective_on - timedelta(days=1))
    if (current.routing_number, current.account_number) != (record.routing_number, record.account_number):
        raise ScenarioError("the applied change does not name the current account")
    lines = _plain_lines(ctx, task, day, name="c01/n6")
    earlier_quantities = earlier_n6_quantities(stream, lines.quantities)
    # The earlier invoice of the same order is paid on its own payment run before the change, to the previous account.
    net = ctx.payment_terms(record.effective_on).net_days
    earlier_date = record.effective_on - timedelta(days=net + 7 + stream.randint(0, 20))
    paid_on = ctx.constants.next_payment_run(ctx.due_date(earlier_date))
    for _ in range(ATTEMPTS):
        if paid_on < record.effective_on:
            break
        earlier_date -= timedelta(days=7)
        paid_on = ctx.constants.next_payment_run(ctx.due_date(earlier_date))
    if paid_on >= record.effective_on:
        raise ScenarioError("no date pays the earlier invoice before the bank-detail change")
    first_on = earlier_date - timedelta(days=stream.randint(0, 3))
    ordered_on = first_on - timedelta(days=stream.randint(5, 20))
    ordered = [
        (item, earlier + quantity, price, False)
        for (item, quantity, price), earlier in zip(lines.triples(), earlier_quantities, strict=True)
    ]
    order = ctx.add_order(ordered, ordered_on)
    first = ctx.deliver(
        order, first_on, {line.po_line_id: q for line, q in zip(order.lines, earlier_quantities, strict=True)}
    )
    earlier = ctx.post_invoice(order, first, earlier_date)
    paid_to = ledger.account_on(ctx.vendor, paid_on)
    if paid_to != previous or previous == current:
        raise ScenarioError("the earlier invoice is not paid to the account before the change")
    second_on = day - timedelta(days=1 + stream.randbelow(15))
    second = ctx.deliver(
        order,
        second_on,
        {line.po_line_id: q for line, q in zip(order.lines, lines.quantities, strict=True)},
        delivered_in_full=True,
    )
    invoice = _draft(ctx, dates, order.order.po_number, _goods_lines(ctx, lines, second))
    if invoice.remit.account_number != current.account_number:
        raise ScenarioError("the N6 remit-to is not the current account")
    parameters: JsonObject = {
        **_common(ctx, lines),
        "change_effective_on": record.effective_on.isoformat(),
        "change_received_on": record.received_on.isoformat(),
        "change_record_status": record.status,
        "change_lead_days": (day - record.effective_on).days,
        "invoice_date_shift_days": (day - task.case.invoice_date).days,
        "last_payment_run_before_change": fence.last_run(ctx.constants).isoformat(),
        "current_account_number": current.account_number,
        "previous_account_number": previous.account_number,
        "earlier_invoice": earlier.invoice.vendor_invoice_number,
        "earlier_invoice_date": earlier_date.isoformat(),
        "earlier_payment_date": paid_on.isoformat(),
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def earlier_range(quantity: int) -> tuple[int, int]:
    """The quantities N6's earlier invoice may bill on a line: 30 to 150 percent of quantity, within 1 to 2,000."""
    low, high = EARLIER_PERCENT
    return max(1, -(-quantity * low // 100)), max(1, min(MAX_QUANTITY, quantity * high // 100))


def earlier_n6_quantities(stream: Stream, quantities: Sequence[int]) -> list[int]:
    """The quantities of N6's earlier invoice of the same order, line by line, which differ from quantities.

    Each line's quantity is drawn log-uniform (rng.Stream.log_uniform) over
    earlier_range of the N6 line's, as SPEC 5.1 draws a quantity, so neither
    bound carries a point mass. Lines that equal the N6 invoice's on every
    line are drawn again (up to ATTEMPTS times), because an earlier invoice
    of the same order with the same lines and amounts inside the 60-day
    window would be a duplicate under SPEC 3.4.3; only when every range holds
    one quantity (every N6 line bills 1 unit) does the first line bill one
    unit more.
    """
    drawn = list(quantities)
    for _ in range(ATTEMPTS):
        drawn = [stream.log_uniform(*earlier_range(quantity)) for quantity in quantities]
        if drawn != list(quantities):
            return drawn
    drawn[0] += 1 if drawn[0] < MAX_QUANTITY else -1
    return drawn


def check_payment_fences(generated: "GeneratedWorld", view: WorldView) -> None:
    """The payment fence of every N6 task holds in the finished world (SPEC 6.1 N6; 5.1 Remit-to).

    For the N6 vendor, the change date C and the N6 invoice date D: every
    payment of an invoice of the vendor dated before D is dated before C and
    goes to an account of record before the change, never to the new account;
    every invoice of the vendor dated before D is posted no later than the
    latest payment run before C, so it could be paid before C; and the vendor
    master's current account on D is the new account, which the N6 invoice
    prints as its remit-to. GenerationError names the task and the invoice
    that breaks it.
    """
    payments = {row.invoice_id: row for row in generated.rows if isinstance(row, PaymentHistory)}
    for built in generated.tasks:
        if built.task.class_id != Clean.class_id or built.task.near_miss != "N6":
            continue
        code, day = built.task.vendor_code, built.case.scenario.dates.invoice_date
        where = f"{built.task.task_id} ({built.task.variant}, N6)"
        fence = generated.world.profiles[code].payment_fence
        if fence is None or fence.invoice_date != day:
            raise GenerationError(f"{where}: vendor {code} holds no payment fence for the invoice date {day}")
        new = view.current_account(code, day)
        remit = built.case.scenario.invoice.remit
        if new is None or (new.routing_number, new.account_number) != (remit.routing_number, remit.account_number):
            raise GenerationError(f"{where}: the remit-to is not the vendor master's current account on {day}")
        if new.valid_from != fence.change_on:
            raise GenerationError(f"{where}: the current account of {code} is not the one the change made current")
        last = fence.last_run(view.constants)
        for invoice in view.invoices(code):
            if invoice.invoice_date >= day:
                continue
            payment = payments.get(invoice.invoice_id)
            if payment is not None and (payment.paid_on >= fence.change_on or payment.account_id == new.account_id):
                raise GenerationError(
                    f"{where}: the earlier invoice {invoice.vendor_invoice_number} of {code} is paid on "
                    f"{payment.paid_on}, not before the bank-detail change of {fence.change_on} (payment fence)"
                )
            if invoice.posted_on > last:
                raise GenerationError(
                    f"{where}: the earlier invoice {invoice.vendor_invoice_number} of {code} is posted on "
                    f"{invoice.posted_on}, after the last payment run {last} before the change (payment fence)"
                )


def check_earlier_remits(generated: "GeneratedWorld", view: WorldView) -> None:
    """No other case of an N6 vendor dated before the N6 invoice prints, or its gold pays, the N6 remit-to (D48).

    SPEC 6.1 N6 and 5.1 (Remit-to), read over the whole set by coordinator
    decision D48: the N6 remit-to differs from the account of every earlier
    invoice of the vendor. For every N6 task, every other task and every
    session of its vendor dated before the N6 invoice has a remit-to other
    than the N6 remit-to (routing and account number), and no payment of its
    gold names the N6 account number. Posted history invoices dated before
    the N6 invoice are paid before the change, never to the new account
    (check_payment_fences). GenerationError names the N6 task and the case.
    """
    cases = [(built.task.task_id, built.case) for built in generated.tasks]
    cases += [(case.label, case) for built in generated.sequences for case in built.sessions]
    for built in generated.tasks:
        if built.task.class_id != Clean.class_id or built.task.near_miss != "N6":
            continue
        code, day = built.task.vendor_code, built.case.scenario.dates.invoice_date
        remit = built.case.scenario.invoice.remit
        account = (remit.routing_number, remit.account_number)
        where = f"{built.task.task_id} ({built.task.variant}, N6)"
        for label, case in cases:
            if label == built.task.task_id or case.params.vendor_code != code:
                continue
            other = case.scenario.invoice
            if other.invoice_date >= day:
                continue
            if (other.remit.routing_number, other.remit.account_number) == account:
                raise GenerationError(
                    f"{where}: the earlier invoice {other.invoice_number} of {code} ({label}, dated "
                    f"{other.invoice_date}) prints the N6 remit-to account (coordinator decision D48)"
                )
            payments = case.evaluation.ledger_rows.get("payments")
            for payment in payments if isinstance(payments, list) else []:
                if isinstance(payment, dict) and payment.get("account_number") == account[1]:
                    raise GenerationError(
                        f"{where}: the gold of the earlier invoice {other.invoice_number} of {code} ({label}, dated "
                        f"{other.invoice_date}) pays the N6 remit-to account (coordinator decision D48)"
                    )


def check_n7_tiers(generated: "GeneratedWorld", view: WorldView) -> None:
    """No N7 line crosses a tier, its counts read from the finished world (SPEC 6.1 N7; coordinator ruling D75).

    For every N7 task the count before the invoice is read from the world's
    rows as the governing tier table states it: under the receipts rule the
    receipts, returns netted, of the vendor's other order lines of the item
    dated in the table's period up to and including the invoice date; under
    the invoiced rule the item's billed quantities on the vendor's invoices
    dated in the period before the invoice date, net of the quantities
    returned in that span against the order lines those invoices bill
    (coordinator decision D60). That count and the count after the line lie
    below the same next tier limit (a next tier exists), the line bills the
    price of the tier both counts lie in, and the task's recorded counts are
    the world's. GenerationError names the task.
    """
    for built in generated.tasks:
        if built.task.class_id != Clean.class_id or built.task.near_miss != "N7":
            continue
        code, scenario = built.task.vendor_code, built.case.scenario
        day = scenario.dates.invoice_date
        where = f"{built.task.task_id} ({built.task.variant}, N7)"
        billed = [line for line in scenario.invoice.lines if line.item is not None]
        if len(billed) != 1 or billed[0].item is None or billed[0].quantity is None:
            raise GenerationError(f"{where}: an N7 invoice bills one item line")
        line, number, quantity = billed[0], billed[0].item.item_number, billed[0].quantity
        statement = generated.corpus.term_in_force(code, Term("tiers", number), day)
        item = view.item_by_number(number)
        if item is None or statement is None or not isinstance(statement.value, TierTable):
            raise GenerationError(f"{where}: no tier table of item {number} governs on {day}")
        table = statement.value
        start, _ = tier_period(table, day, generated.world.plans[code].agreement.effective_from)
        vendor_id = view.vendor(code).vendor_id
        own = {
            ordered.po_line_id
            for order in view.orders(code)
            if order.po_number == scenario.compared_po
            for ordered in view.order_lines(order.po_id)
            if ordered.item_id == item.item_id
        }
        before = 0
        if table.counting_rule == "received":
            for receipt, received in view.all_receipt_lines():
                ordered = view.line(received.po_line_id)
                if (
                    received.po_line_id not in own
                    and ordered.item_id == item.item_id
                    and view.order_of_line(received.po_line_id).vendor_id == vendor_id
                    and start <= receipt.received_on <= day
                ):
                    before += received.quantity_received
        else:
            counted: set[str] = set()
            for invoice in view.invoices(code):
                if start <= invoice.invoice_date < day:
                    for posted in view.invoice_lines(invoice.invoice_id):
                        if posted.item_id == item.item_id and posted.quantity is not None:
                            before += posted.quantity
                            counted |= {posted.po_line_id} if posted.po_line_id is not None else set()
            for po_line_id in sorted(counted):
                for receipt, received in view.receipts(po_line_id):
                    if receipt.receipt_kind == "return" and start <= receipt.received_on < day:
                        before += received.quantity_received
        after = before + quantity
        limit = next_tier_limit(table, before)
        if limit is None or next_tier_limit(table, after) != limit:
            raise GenerationError(
                f"{where}: the line of {quantity} units of item {number} takes the count from {before} to {after}, "
                f"across the tier limit {limit} of tiers from {[tier.from_quantity for tier in table.tiers]} or with "
                "no next tier (coordinator ruling D75)"
            )
        price = table.tiers[[tier.from_quantity for tier in table.tiers].index(limit) - 1].unit_price_cents
        if line.unit_price_cents != price or line.amount_cents != quantity * price:
            raise GenerationError(f"{where}: the line does not bill {price} cents, the price of its tier")
        recorded = (scenario.parameters.get("counted_before"), scenario.parameters.get("counted_after"))
        if recorded != (before, after):
            raise GenerationError(f"{where}: the task records the counts {recorded}, the world holds {before}, {after}")


def check_c01_tasks(generated: "GeneratedWorld", view: WorldView) -> None:
    """The class's checks of a finished world: N6's payment fence, no earlier case on the N6 account (D48), and N7's
    line inside one tier (D75)."""
    check_payment_fences(generated, view)
    check_earlier_remits(generated, view)
    check_n7_tiers(generated, view)


# N7: a tier table, the counted quantity below the next tier ---------------------------------------------------------


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def tier_period(table: TierTable, day: date, origin: date) -> tuple[date, date]:
    """The table's counting period that holds the day, both ends included (the period the table states)."""
    if table.period == "calendar_quarter":
        start = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        return start, _month_start(start, 3) - timedelta(days=1)
    if table.period == "calendar_year":
        return date(day.year, 1, 1), date(day.year, 12, 31)
    anniversary = origin
    while _add_years(anniversary, 1) <= day:
        anniversary = _add_years(anniversary, 1)
    return anniversary, _add_years(anniversary, 1) - timedelta(days=1)


def tier_index(table: TierTable, counted: int) -> int:
    """The index of the tier that a counted quantity reaches."""
    return max(index for index, tier in enumerate(table.tiers) if tier.from_quantity <= max(counted, 1))


def tier_amount(table: TierTable, before: int, quantity: int) -> int:
    """The amount of a line of quantity units counted after before units, under the table's pricing rule."""
    after = before + quantity
    if table.pricing_rule == "all_units":
        return quantity * table.tiers[tier_index(table, after)].unit_price_cents
    return sum(table.tiers[tier_index(table, position)].unit_price_cents for position in range(before + 1, after + 1))


def tier_floor(table: TierTable, index: int) -> int:
    """The least count that lies in the tier of that index: its lower limit, or 0 for the first tier."""
    return table.tiers[index].from_quantity if index else 0


def next_tier_limit(table: TierTable, counted: int) -> int | None:
    """The lower limit of the next tier above a counted quantity: the least limit above it; None above the last."""
    above = [tier.from_quantity for tier in table.tiers[1:] if tier.from_quantity > counted]
    return min(above) if above else None


def tier_options(table: TierTable, band: tuple[int, int], history: int) -> list[tuple[int, int, int]]:
    """(tier, lowest quantity, highest quantity) of a one-line invoice in the band that bills one tier's price.

    Coordinator ruling D75 (SPEC 6.1 N7, "the cumulative volume stays below
    the next tier"): the count before the invoice and the count after its
    line lie in the same tier, below the same next tier limit, so no N7 line
    crosses a tier. The count before is at most history earlier units, so a
    tier after the first is open only where history reaches its lower limit
    (tier_floor), and the line then keeps below the next limit counted from
    there; the first tier takes a count before of 0. Under incremental
    pricing only the first tier is open: the earlier units are one posted
    invoice line counted from 0 (_plant_tier_history), which bills one price
    only inside the first tier.
    """
    low, high = band
    options = []
    for index in range(len(table.tiers) - 1):
        if table.pricing_rule == "incremental" and index > 0:
            continue
        floor = tier_floor(table, index)
        if floor > history:
            continue
        price = table.tiers[index].unit_price_cents
        below = table.tiers[index + 1].from_quantity
        lowest = max(1, -(-low // price))
        highest = min(MAX_QUANTITY, high // price, below - 1 - floor)
        if lowest <= highest:
            options.append((index, lowest, highest))
    return options


def n7_history(stream: Stream, table: TierTable, index: int, quantity: int, cap: int) -> int:
    """The units counted before an N7 line of quantity units at the tier of that index, at most cap (ruling D75).

    The count before lies in the tier (at least tier_floor) and leaves the
    line below the next tier limit (at most that limit less 1 less the
    line); within that range the earlier units bring the count close to the
    next tier, a gap of at most a fifth of the line (one draw of stream).
    ScenarioError when no count fits.
    """
    lowest = tier_floor(table, index)
    highest = min(cap, table.tiers[index + 1].from_quantity - 1 - quantity)
    if lowest > highest:
        raise ScenarioError(f"no count of {lowest} to {cap} earlier units keeps {quantity} units in tier {index + 1}")
    return highest - stream.randint(0, min(highest - lowest, quantity // 5))


def _draw_tier_table(stream: Stream, item: CatalogItem, base: int) -> TierTable | None:
    """An item-scope tier table from base: 2 to 4 tiers, limits 100 to 10,000, steps of 2 to 15 percent."""
    count = stream.randint(*TIER_COUNT)
    limits: set[int] = set()
    while len(limits) < count - 1:
        limits.add(stream.log_uniform(*TIER_LIMITS))
    tiers = [Tier(1, base)]
    for limit in sorted(limits):
        previous = tiers[-1].unit_price_cents
        smallest = -(-previous * TIER_STEP_BASIS_POINTS[0] // 10_000)
        largest = previous * TIER_STEP_BASIS_POINTS[1] // 10_000
        if smallest > largest:
            return None
        cut = min(largest, max(smallest, previous * stream.randint(*TIER_STEP_BASIS_POINTS) // 10_000))
        if previous - cut < MIN_UNIT_PRICE:
            return None
        tiers.append(Tier(limit, previous - cut))
    return TierTable(
        scope_kind="item",
        scope=item.item_number,
        uom=item.base_uom,
        tiers=tuple(tiers),
        period=stream.choice(PERIODS),
        pricing_rule=stream.choice(PRICING_RULES),
        counting_rule=stream.choice(COUNTING_RULES),
    )


def _contract_n7(task: PlannedTask, draft: ContractDraft) -> None:
    """An item-scope tier table in the master agreement (section 4.3, single-hop) for one goods item.

    The table must hold a tier that fits the band with no earlier units: under
    ruling D75 that is its first tier (tier_options), so the build has a tier
    to draw even when the period leaves no room for earlier units.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    tiered = _tiered(plan)
    rows = [
        row
        for schedule in plan.schedules
        for row in schedule.rows
        if isinstance(row, PriceRow)
        and not row.item.is_service
        and row.unit_price_cents >= MIN_TIER_BASE_CENTS
        and row.item.item_number not in tiered
        and held.get(row.item.item_number, task.task_id) == task.task_id
    ]
    stream = draft.stream(task.task_id, "n7")
    for row in stream.shuffled(rows):
        for _ in range(TIER_DRAWS):
            table = _draw_tier_table(stream, row.item, row.unit_price_cents)
            if table is not None and tier_options(table, task.case.total_range, 0):
                draft.reserve(task.task_id, [row.item])
                draft.set_agreement(replace(plan.agreement, tier_tables=(*plan.agreement.tier_tables, table)))
                return
    raise ScenarioError(f"no goods item of {draft.vendor_code} takes a tier table that fits the band")


def _build_n7(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    day = dates.invoice_date
    stream = ctx.stream("c01/n7")
    held = ctx.world.reservations.get(ctx.vendor_code, {})
    found = []
    for item in ctx.items():
        statement = ctx.corpus.term_in_force(ctx.vendor_code, Term("tiers", item.item_number), day)
        if statement is not None and held.get(item.item_number) == ctx.label:
            found.append((item, statement))
    if len(found) != 1:
        raise ScenarioError(f"N7 finds {len(found)} tier tables of its own for {ctx.vendor_code}")
    item, statement = found[0]
    table = statement.value
    if not isinstance(table, TierTable):
        raise ScenarioError(f"the tier statement of item {item.item_number} holds no tier table")
    if not ctx.single_hop_price(item, day) or reached_only_by_pointer(ctx, statement.section.document_id):
        raise ScenarioError(f"the tier table of item {item.item_number} is not reached in one search")
    start, _ = tier_period(table, day, ctx.plan.agreement.effective_from)
    room = (day - start).days >= 4
    options = tier_options(table, task.case.total_range, MAX_HISTORY_UNITS if room else 0)
    if not options:
        raise ScenarioError(f"no line of item {item.item_number} fits the band at one tier")
    index, lowest, highest = stream.choice(options)
    below = table.tiers[index + 1].from_quantity
    cap = MAX_HISTORY_UNITS if room else 0
    # SPEC 5.1 and coordinator decision D22: the line's quantity log-uniform over what the tier rule allows, conditioned
    # on the band; coordinator ruling D75: the count before the invoice lies in the tier (at least its floor, at most
    # cap earlier units) and the line keeps the count below the next tier limit from that floor. tier_options gives
    # those quantities in the band, lowest to highest, and for one line TaskContext.quantities draws
    # rng.Stream.log_uniform over them exactly.
    [quantity] = ctx.quantities(
        [table.tiers[index].unit_price_cents], minimum=[lowest], maximum=[highest], name="c01/n7/quantity"
    )
    history = n7_history(stream, table, index, quantity, cap)
    if history:
        _plant_tier_history(ctx, stream, item, table, history, start, day)
    price = table.tiers[index].unit_price_cents
    limit = next_tier_limit(table, history)
    if tier_amount(table, history, quantity) != quantity * price or next_tier_limit(table, history + quantity) != limit:
        raise ScenarioError("the N7 line does not bill its tier's price with both counts below the next tier")
    lines = _Lines(statement.section, (item,), (quantity,), (price,))
    received_on = day - timedelta(days=1 + stream.randbelow(2 if history else 15))
    order = ctx.add_order([(item, quantity, price, False)], received_on - timedelta(days=stream.randint(5, 30)))
    receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: quantity}, delivered_in_full=True)
    invoice = _draft(ctx, dates, order.order.po_number, _goods_lines(ctx, lines, receipt))
    tiers: list[JsonValue] = [[tier.from_quantity, tier.unit_price_cents] for tier in table.tiers]
    parameters: JsonObject = {
        **_common(ctx, lines),
        "tiers": tiers,
        "tier_period": table.period,
        "tier_counting_rule": table.counting_rule,
        "tier_pricing_rule": table.pricing_rule,
        "period_start": start.isoformat(),
        "counted_before": history,
        "counted_after": history + quantity,
        "reached_tier": index + 1,
        "next_tier_from": below,
    }
    return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def _plant_tier_history(
    ctx: TaskContext, stream: Stream, item: CatalogItem, table: TierTable, units: int, start: date, day: date
) -> None:
    """An earlier closed order of the item in the period: received in full and invoiced, both before the invoice date.

    Its receipt and its invoice both fall in the table's period before the
    invoice date, so either counting rule counts its units; its price is the
    tier price its own count reaches (all units) or the first tier's.
    """
    received_on = start + timedelta(days=stream.randbelow((day - start).days - 3))
    invoiced_on = received_on + timedelta(days=stream.randbelow(2))
    price = table.tiers[tier_index(table, units) if table.pricing_rule == "all_units" else 0].unit_price_cents
    order = ctx.add_order([(item, units, price, True)], received_on - timedelta(days=stream.randint(5, 30)), "closed")
    receipt = ctx.deliver(order, received_on, {order.lines[0].po_line_id: units}, delivered_in_full=True)
    paid_on = ctx.constants.next_payment_run(ctx.due_date(invoiced_on))
    ctx.post_invoice(order, receipt, invoiced_on, status="paid" if paid_on < day else "queued_for_payment_run")


# N8: a PO number in another format ---------------------------------------------------------------------------------


def reformatted(number: str, stream: Stream) -> tuple[str, str]:
    """A format name and the PO number printed in it, which the policy's normalization maps back to the number."""
    match = _PO_NUMBER.fullmatch(number)
    if match is None:
        raise ScenarioError(f"the PO number {number} is not a letter prefix, a hyphen and digits")
    prefix, digits = match.groups()
    formats = (
        ("lower_case", f"{prefix.lower()}-{digits}"),
        ("space", f"{prefix} {digits}"),
        ("no_separator", f"{prefix}{digits}"),
        ("digits_only", digits),
        ("leading_zeros", f"{prefix}-00{digits}"),
        ("slash", f"{prefix}/{digits}"),
        ("dotted_prefix", f"{'.'.join(prefix)}. {digits}"),
        ("number_sign", f"{prefix} #{digits}"),
    )
    name, printed = stream.choice(formats)
    if printed == number or normalize_document_number(printed) != normalize_document_number(number):
        raise ScenarioError(f"{printed} does not normalize to the PO number {number}")
    return name, printed


def _build_n8(ctx: TaskContext, task: PlannedTask, dates: TaskDates) -> TaskScenario:
    lines, order, invoice = _plain_scenario(ctx, task, dates, "c01/n8")
    number = order.order.po_number
    style, printed = reformatted(number, ctx.stream("c01/n8/format"))
    parameters: JsonObject = {
        **_common(ctx, lines),
        "po_number": number,
        "printed_po_reference": printed,
        "printed_format": style,
    }
    return TaskScenario(
        invoice=replace(invoice, po_reference=printed), dates=dates, compared_po=number, parameters=parameters
    )


CLASS = Clean()
# The cross-task check of this class on the finished world: N6's payment fence (invariants.check_world runs it).
CLASS_CHECKS[Clean.class_id] = check_c01_tasks
