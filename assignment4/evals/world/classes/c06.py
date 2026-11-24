"""Class C06, duplicate (test-set specification 6.6), every variant.

Code 1 of SPEC 3.4.1: the invoice repeats an invoice of the same vendor that
is paid, or approved and queued for the payment run, under the duplicate rule
of SPEC 3.4.3: the same number after normalization, or another number with
the same purchase order, the same lines (item, quantity, unit price) and the
same amounts, and an invoice date at most 60 days before or after its own.

The module plants, for the vendor, one open purchase order of every invoiced
item at the price in force, with more units than the original bills, the
rest an open scheduled delivery dated after the case date; so the order is
still open on the duplicate's case date, orders every invoiced item, and the
matching rule selects it as the cited order (SPEC 6.6, C-06(c)). It is the
only open order the task plants (VariantNeeds.open_orders 1). One delivery
brings the billed units, and the original is the posted invoice of that
delivery at the order's prices (TaskContext.post_invoice), paid or queued.
The duplicate repeats the original's lines, quantities, unit prices and
amounts, names the same delivery note and cites the same order. Its items
are priced only by their schedule (no tier table prices them and no
amendment states their price), at one price over the whole history, so no
price code applies; every line bills its received quantity, so no receipt
code applies. The invoice bills the planned line count, or another count of
the planned bucket of SPEC 5.1 when no set of the planned count reaches the
total band, and the module refuses the task when no count of the bucket does
(choose_in_bucket). The billed quantities are SPEC 5.1's shared draw
(TaskContext.quantities, coordinator decision D22): log-uniform, conditioned
on the total landing in the band. The order adds 1 to half of each billed
quantity (at least 1) as its open delivery, so an order line may order more
than 2,000 units: SPEC 5.1's quantity range binds invoice lines (decision
D23).

Variants (SPEC 6.0 and 6.6):

- C06-a: the duplicate's number equals the original's; the original was paid
  1 to 120 days before the duplicate's invoice date, on the first payment run
  on or after its due date;
- C06-b: the duplicate's number equals the original's after the policy's
  normalization and differs from it in punctuation, letter case, leading
  zeros or a listed prefix (one kind drawn per task, the prefix dropped or
  swapped between INV and the vendor's initials, which its part numbers
  carry); paid as in C06-a;
- C06-c: a new number; the original's invoice date is 1 to 60 days before
  the duplicate's, inside the resubmission window, and it was paid 1 to 120
  days before the duplicate's invoice date: on the first payment run on or
  after its due date where that falls before the duplicate's invoice date,
  otherwise (a net term longer than the window allows) early, on a payment
  run at least EARLY_PAYMENT_AFTER days after its date, past any
  early-payment window, so no discount is left untaken;
- C06-d: the original is approved and queued for the payment run and not yet
  paid: its invoice date is 1 to 60 days before the duplicate's and its due
  date lies after the duplicate's case date, so its payment run is still to
  come; the duplicate repeats its number or, drawn, carries a new number
  inside the resubmission window.

A vendor whose near miss N6 (SPEC 6.1) set a payment fence pays every earlier
invoice before its bank-detail change (foundations.PaymentFence), and
TaskContext.post_invoice moves or refuses such a payment; the module draws
only original dates whose payment, as the fence leaves it, keeps the ranges
above (payment_date).

Gold follows from the gold engine: reject, payable 0, code duplicate, clause
the duplicate rule of the payables policy; single-hop, no revision, no vendor
records. The policy is in force from the start of the contracts, so no task
of this class sits within 3 days of an effective date (VariantNeeds.boundary
stays False and the planner never flags one). The module adds a check of the
finished world (invariants.CLASS_CHECKS["C06"], check_world): each task's
original, payment, cited order and number keep the ranges above whatever the
other tasks of the world planted.
"""

import re
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world import invariants
from evals.world.canonical import JsonObject
from evals.world.contracts import CatalogItem
from evals.world.ids import normalize_document_number
from evals.world.invariants import GenerationError
from evals.world.ledger import InvoiceRecord
from evals.world.model import Invoice, PaymentHistory
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
    ClassModule,
    InvoiceDraft,
    InvoiceLineDraft,
    ScenarioError,
    TaskContext,
    TaskDates,
    TaskScenario,
)
from evals.world.spec_tables import line_bucket
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltTask, GeneratedWorld

PAID_DAYS_BEFORE = (1, 120)
# The widest gap between the original's and the duplicate's invoice dates that
# C06-a and C06-b can need: the paid window, the longest net term (60 days) and
# a week to the next payment run.
LONGEST_GAP = PAID_DAYS_BEFORE[1] + 60 + 7
# An early payment falls this many days or more after the original's invoice
# date: after any early-payment window (at most 20 days from a basis date at
# most 3 days after the invoice date).
EARLY_PAYMENT_AFTER = 24
# TaskContext.post_invoice posts an invoice this many days after its invoice date (the payment fence reads it).
POSTED_AFTER = 1
OUTSTANDING_SCHEDULED_DAYS = (5, 45)
RECEIVED_BEFORE_INVOICE = (0, 3)
ORDERED_BEFORE_RECEIPT = (5, 30)

SAME_NUMBER = "same_number"
NORMALIZED_NUMBER = "normalized_number"
RESUBMISSION = "resubmission"
MATCHES = {"C06-a": SAME_NUMBER, "C06-b": NORMALIZED_NUMBER, "C06-c": RESUBMISSION}
QUEUED_MATCHES = (SAME_NUMBER, RESUBMISSION)
REFORMATS = ("punctuation", "letter_case", "leading_zeros", "prefix")
SEPARATORS = ("-", "/", " ", ".", "")
LISTED_PREFIX = "INV"
PAID, QUEUED = "paid", "queued_for_payment_run"
# Each task plants exactly one open order on its vendor: the cited order (SPEC 6.9 counts it on a C09 vendor).
VARIANT_NEEDS = {variant: VariantNeeds(open_orders=1) for variant in ("C06-a", "C06-b", "C06-c", "C06-d")}

# An invoice number of a vendor's style: a prefix of letters, an optional separator, digits without a leading zero.
_STYLED_NUMBER = re.compile(r"([A-Za-z]+)([^A-Za-z0-9]?)([1-9][0-9]*)")


class Duplicate(ClassModule):
    """C06: the invoice repeats a paid or queued original of the same vendor under the duplicate rule."""

    class_id = "C06"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        if task.near_effective_date:
            raise ScenarioError("the duplicate rule is in force since the contracts began; no C06 date sits near it")
        dates = ctx.dates()
        day = dates.invoice_date
        stream = ctx.stream("c06")
        queued = task.variant == "C06-d"
        match = MATCHES.get(task.variant) or stream.choice(QUEUED_MATCHES)
        original_date, early = _original_dates(ctx, stream.child("dates"), task.variant, dates)
        received_on = original_date - timedelta(days=stream.randint(*RECEIVED_BEFORE_INVOICE))
        ordered_on = received_on - timedelta(days=stream.randint(*ORDERED_BEFORE_RECEIPT))
        candidates = _stable_items(ctx, (ordered_on, original_date, day))
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        items = stream.shuffled(choose_in_bucket(ctx, candidates, task.case.line_count, prices, name="c06/items"))
        billed = ctx.quantities([prices[item.item_number] for item in items], name="c06/quantities")
        outstanding = [stream.randint(1, max(1, quantity // 2)) for quantity in billed]
        order = ctx.add_order(
            [
                (item, quantity + extra, prices[item.item_number], False)
                for item, quantity, extra in zip(items, billed, outstanding, strict=True)
            ],
            ordered_on,
        )
        receipt = ctx.deliver(
            order, received_on, {line.po_line_id: quantity for line, quantity in zip(order.lines, billed, strict=True)}
        )
        for line, extra in zip(order.lines, outstanding, strict=True):
            scheduled_on = dates.case_date + timedelta(days=stream.randint(*OUTSTANDING_SCHEDULED_DAYS))
            ctx.schedule_delivery(line, extra, scheduled_on)
        original_number = ctx.invoice_number()
        original = ctx.post_invoice(
            order,
            receipt,
            original_date,
            status=QUEUED if queued else PAID,
            invoice_number=original_number,
            paid_on=early,
        )
        number, reformatting = _duplicate_number(ctx, stream.child("number"), match, original_number)
        note = receipt.receipt.delivery_note_number
        lines = tuple(
            ctx.goods_line(item, quantity, prices[item.item_number], deliveries=(receipt,))
            for item, quantity in zip(items, billed, strict=True)
        )
        _check_repeat(ctx, original, lines)
        paid_on = None if queued else payment_date(ctx, original_date, early)
        natural = ctx.constants.next_payment_run(original.invoice.due_date)
        parameters: JsonObject = {
            "match": match,
            "number_reformatting": reformatting,
            "original_invoice_number": original_number,
            "original_status": original.invoice.status,
            "original_invoice_date": original_date.isoformat(),
            "original_days_before": (day - original_date).days,
            "original_due_date": original.invoice.due_date.isoformat(),
            "original_paid_on": None if paid_on is None else paid_on.isoformat(),
            "paid_days_before": None if paid_on is None else (day - paid_on).days,
            "early_payment": early is not None,
            "paid_before_payment_fence": paid_on is not None and paid_on != (early or natural),
            "delivery_note_number": note,
            "billed_units": list(billed),
            "ordered_units": [line.quantity for line in order.lines],
        }
        invoice = InvoiceDraft(
            invoice_number=number,
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=lines,
        )
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


def _original_dates(ctx: TaskContext, stream: Stream, variant: str, dates: TaskDates) -> tuple[date, date | None]:
    """The original's invoice date, and its payment date when it is paid early (else None).

    C06-d: queued; its invoice date lies 1 to 60 days before the duplicate's
    and its due date after the duplicate's case date. C06-a and C06-b: paid on
    the first payment run on or after its due date, 1 to 120 days before the
    duplicate's invoice date. C06-c: as C06-a with the invoice date 1 to 60
    days before the duplicate's; when the vendor's net term leaves no such
    date, paid early on a payment run 1 to 120 days before the duplicate's
    invoice date and EARLY_PAYMENT_AFTER days or more after its own.

    A vendor that holds a payment fence (near miss N6 of SPEC 6.1;
    foundations.PaymentFence) pays every earlier invoice before its
    bank-detail change, and TaskContext.post_invoice moves or refuses a
    payment that the fence binds; so only dates whose payment, as the fence
    leaves it, keeps the ranges above are drawn, and a queued original only on
    a date the fence admits.
    """
    day, window = dates.invoice_date, ctx.constants.duplicate_window_days
    fence = ctx.profile.payment_fence
    if variant == "C06-d":
        queued = []
        for gap in range(1, window + 1):
            original = day - timedelta(days=gap)
            posted_on = original + timedelta(days=POSTED_AFTER)
            if ctx.due_date(original) > dates.case_date and (
                fence is None or fence.admits(ctx.constants, original, posted_on)
            ):
                queued.append(original)
        if not queued:
            raise ScenarioError(f"no queued original of {ctx.vendor_code} can fall due after {dates.case_date}")
        return stream.choice(queued), None
    natural = []
    for gap in range(1, (window if variant == "C06-c" else LONGEST_GAP) + 1):
        original = day - timedelta(days=gap)
        if _keeps_ranges(ctx, day, original, payment_date(ctx, original, None)):
            natural.append(original)
    if natural:
        return stream.choice(natural), None
    if variant != "C06-c":
        raise ScenarioError(f"no original of {ctx.vendor_code} is paid 1 to 120 days before {day}")
    early: list[tuple[date, date | None]] = []
    for gap in range(EARLY_PAYMENT_AFTER + PAID_DAYS_BEFORE[0], window + 1):
        original = day - timedelta(days=gap)
        run = ctx.constants.next_payment_run(original + timedelta(days=EARLY_PAYMENT_AFTER))
        while (day - run).days >= PAID_DAYS_BEFORE[0]:
            if _keeps_ranges(ctx, day, original, payment_date(ctx, original, run)):
                early.append((original, run))
            run += timedelta(days=7)
    if not early:
        raise ScenarioError(f"no original of {ctx.vendor_code} inside the window can be paid before {day}")
    return stream.choice(early)


def payment_date(ctx: TaskContext, invoice_date: date, early: date | None) -> date | None:
    """The day TaskContext.post_invoice pays a paid invoice of this date; None when it would refuse the invoice.

    The invoice is paid on early when given, else on the first payment run on
    or after its due date; the vendor's payment fence, where it binds the
    invoice (foundations.PaymentFence.payment_date), moves that payment to the
    latest payment run before the fence's bank-detail change, or refuses the
    invoice when no run after its posting (POSTED_AFTER days after its date)
    is early enough.
    """
    paid = early or ctx.constants.next_payment_run(ctx.due_date(invoice_date))
    fence = ctx.profile.payment_fence
    if fence is None:
        return paid
    return fence.payment_date(ctx.constants, invoice_date, invoice_date + timedelta(days=POSTED_AFTER), paid)


def _keeps_ranges(ctx: TaskContext, day: date, original: date, paid: date | None) -> bool:
    """True when an original paid on this day keeps SPEC 6.6: 1 to 120 days before the duplicate's invoice date.

    A payment before the original's own payment run (an early payment, or one
    the payment fence moved) also falls EARLY_PAYMENT_AFTER days or more after
    its invoice date, past any early-payment window, so no discount is left
    untaken.
    """
    if paid is None or not PAID_DAYS_BEFORE[0] <= (day - paid).days <= PAID_DAYS_BEFORE[1]:
        return False
    own_run = ctx.constants.next_payment_run(ctx.due_date(original))
    return paid >= own_run or (paid - original).days >= EARLY_PAYMENT_AFTER


def choose_in_bucket(
    ctx: TaskContext,
    candidates: Sequence[CatalogItem],
    count: int,
    prices: Mapping[str, int],
    *,
    required: Sequence[CatalogItem] = (),
    name: str,
) -> list[CatalogItem]:
    """Items for the planned line count, else for another count of its bucket of SPEC 5.1; the required ones first.

    SPEC 5.1 deals the line counts of the 120 tasks in shares of buckets (1, 2
    to 3, 4 to 6 lines), so a task bills a count inside the bucket its planned
    count lies in. The planned count comes first; then the bucket's other
    counts, the nearest first and the smaller of two equally near. A count is
    taken only when TaskContext.choose_items returns exactly that many items
    whose prices can reach the case's total band; when no count of the bucket
    does, the task is refused (ScenarioError), never moved to another bucket.
    """
    low, high = line_bucket(count)
    for size in sorted(range(max(low, len(required)), high + 1), key=lambda size: (abs(size - count), size)):
        try:
            chosen = ctx.choose_items(candidates, size, prices, required=required, name=f"{name}/{size}")
        except ScenarioError:
            continue
        if len(chosen) == size:
            return chosen
    raise ScenarioError(
        f"no {low} to {high} goods items of {ctx.vendor_code} can reach the band {ctx.case.total_range} "
        f"(planned {count} lines)"
    )


def _stable_items(ctx: TaskContext, days: Sequence[date]) -> list[CatalogItem]:
    """Goods priced only by their schedule (no tier table, no amendment), at one price on every given day."""
    found = []
    for item in ctx.flat_items(days[-1]):
        if ctx.amended(item):
            continue
        try:
            prices = {ctx.price_in_force(item, day) for day in days}
        except ScenarioError:
            continue
        if len(prices) == 1:
            found.append(item)
    if not found:
        raise ScenarioError(f"no goods item of {ctx.vendor_code} keeps one schedule price from {days[0]} to {days[-1]}")
    return found


def _duplicate_number(ctx: TaskContext, stream: Stream, match: str, original: str) -> tuple[str, str | None]:
    """The duplicate's number and, in C06-b, the kind of difference from the original's number."""
    if match == SAME_NUMBER:
        return original, None
    if match == RESUBMISSION:
        return ctx.invoice_number(), None
    kind = stream.choice(REFORMATS)
    return reformatted(original, kind, stream, _initials(ctx)), kind


def _initials(ctx: TaskContext) -> str:
    """The vendor's initials, the prefix its part numbers carry (ids.vendor_part_number); empty when none."""
    prefix, separator, _ = ctx.profile.catalog[0].vendor_part_number.partition("-")
    return prefix if separator and prefix.isalpha() else ""


def reformatted(number: str, kind: str, stream: Stream, initials: str) -> str:
    """The number written differently and equal to it after the policy's normalization (SPEC 6.6, C06-b).

    kind is punctuation (another separator, a space included), letter_case
    (the prefix in lower or title case), leading_zeros (one or two zeros before
    the digits) or prefix (the prefix dropped, or swapped between INV and the
    vendor's initials).
    """
    found = _STYLED_NUMBER.fullmatch(number)
    if found is None:
        raise ScenarioError(f"invoice number {number} is not a prefix, a separator and digits")
    prefix, separator, digits = found.groups()
    if kind == "punctuation":
        written = f"{prefix}{stream.choice([other for other in SEPARATORS if other != separator])}{digits}"
    elif kind == "letter_case":
        cases = [case for case in (prefix.lower(), prefix.capitalize()) if case != prefix]
        written = f"{stream.choice(cases)}{separator}{digits}"
    elif kind == "leading_zeros":
        written = f"{prefix}{separator}{'0' * stream.randint(1, 2)}{digits}"
    elif kind == "prefix":
        swapped = stream.choice([other for other in (LISTED_PREFIX, initials) if other and other != prefix] + [""])
        written = f"{swapped}{separator if swapped else ''}{digits}"
    else:
        raise ScenarioError(f"unknown kind of number difference {kind}")
    if written == number or normalize_document_number(written) != normalize_document_number(number):
        raise ScenarioError(f"{written} is not a reformatting of {number} under the policy's normalization")
    return written


def _check_repeat(ctx: TaskContext, original: InvoiceRecord, lines: Sequence[InvoiceLineDraft]) -> None:
    """Refuse a duplicate whose lines, quantities, unit prices or amounts differ from the original's."""

    def key(item_number: str, quantity: int | None, price: int | None, amount: int) -> tuple[str, int, int, int]:
        return item_number, quantity or 0, price or 0, amount

    numbers = {ctx.ledger_item(item).item_id: item.item_number for item in ctx.profile.catalog}
    theirs = sorted(
        key(numbers.get(line.item_id or "", ""), line.quantity, line.unit_price_cents, line.amount_cents)
        for line in original.lines
    )
    mine = sorted(
        key(line.item.item_number if line.item else "", line.quantity, line.unit_price_cents, line.amount_cents)
        for line in lines
    )
    if theirs != mine or original.invoice.total_cents != sum(line.amount_cents for line in lines):
        raise ScenarioError(f"the duplicate does not repeat the lines of {original.invoice.vendor_invoice_number}")


# The check of the finished world (invariants.CLASS_CHECKS) ---------------------------------------------------------


def check_world(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every C06 task of a finished world keeps SPEC 6.6, read from the world's rows, not from the module's parameters.

    The original is the vendor's one posted invoice under the recorded
    number: paid once, 1 to 120 days before the duplicate's invoice date, in
    C06-a to C06-c (and its invoice date 1 to 60 days before in C06-c);
    queued without a payment and due after the case date in C06-d. The number
    differs as the variant says (C06-a equal; C06-b different text, equal
    normal form; C06-c a new normal form; C06-d equal or a new normal form).
    The cited order is the vendor's only order of that number, open, orders
    every invoiced item and has an open scheduled delivery of each invoiced
    line dated after the case date, so it is still open on the case date
    (C-06(c)). Other tasks' records (a payment fence, another order) can
    change none of this without the build refusing the world.
    """
    from evals.world.classes import CLASSES  # the registry imports this module, so it is read when the check runs

    if CLASSES[Duplicate.class_id] is not CLASS:
        return  # another module (a test double) builds the class: its tasks carry none of these parameters
    payments: dict[str, list[PaymentHistory]] = {}
    for row in generated.rows:
        if isinstance(row, PaymentHistory):
            payments.setdefault(row.invoice_id, []).append(row)
    for built in generated.tasks:
        if built.task.class_id == Duplicate.class_id:
            _check_task(built, view, payments)


def _check_task(built: "BuiltTask", view: WorldView, payments: Mapping[str, Sequence[PaymentHistory]]) -> None:
    task, scenario = built.task, built.case.scenario
    where = f"{task.task_id} ({task.variant})"
    day, case_date = scenario.dates.invoice_date, scenario.dates.case_date
    number = scenario.invoice.invoice_number
    theirs = str(scenario.parameters["original_invoice_number"])
    [original] = _posted(view, task.vendor_code, theirs, where)
    days_before = (day - original.invoice_date).days
    paid = payments.get(original.invoice_id, ())
    if task.variant == "C06-d":
        _require(original.status == QUEUED and not paid, where, f"the original {theirs} is not queued and unpaid")
        _require(original.due_date > case_date, where, f"the original {theirs} falls due by {case_date}")
        _require(1 <= days_before <= 60, where, f"the queued original is dated {days_before} days before")
    else:
        _require(original.status == PAID and len(paid) == 1, where, f"the original {theirs} is not paid once")
        paid_days = (day - paid[0].paid_on).days
        _require(1 <= paid_days <= PAID_DAYS_BEFORE[1], where, f"the original was paid {paid_days} days before")
    if task.variant == "C06-c":
        _require(1 <= days_before <= 60, where, f"the original is dated {days_before} days before")
    same = normalize_document_number(number) == normalize_document_number(theirs)
    expected = {
        "C06-a": number == theirs,
        "C06-b": number != theirs and same,
        "C06-c": not same,
        "C06-d": number == theirs or not same,
    }
    _require(expected[task.variant], where, f"{number} is no {task.variant} number beside the original {theirs}")
    reference = scenario.invoice.po_reference or ""
    cited = [order for order in view.orders_by_number(reference) if order.vendor_id == original.vendor_id]
    _require(len(cited) == 1 and cited[0].status == "open", where, f"the cited order {reference} is not open")
    lines = {line.item_id: line for line in view.order_lines(cited[0].po_id)}
    for line in scenario.invoice.lines:
        item = view.item_by_number(line.item.item_number if line.item else "")
        po_line = None if item is None else lines.get(item.item_id)
        if po_line is None:
            raise GenerationError(f"{where}: the cited order {reference} does not order every invoiced item (SPEC 6.6)")
        pending = [
            delivery
            for delivery in view.scheduled(po_line.po_line_id)
            if delivery.status == "open" and delivery.scheduled_on > case_date
        ]
        _require(bool(pending), where, f"line {po_line.line_no} of {reference} has no open delivery after {case_date}")


def _posted(view: WorldView, vendor_code: str, number: str, where: str) -> list[Invoice]:
    found = [invoice for invoice in view.invoices(vendor_code) if invoice.vendor_invoice_number == number]
    _require(len(found) == 1, where, f"{len(found)} posted invoices of {vendor_code} carry the number {number}")
    return found


def _require(condition: bool, where: str, reason: str) -> None:
    if not condition:
        raise GenerationError(f"{where}: {reason} (SPEC 6.6)")


CLASS = Duplicate()
invariants.CLASS_CHECKS[Duplicate.class_id] = check_world
