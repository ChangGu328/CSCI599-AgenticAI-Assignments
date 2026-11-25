"""Class C07, early-payment discount (contract language) (test-set specification 6.7), every variant.

Code 10 of SPEC 3.4.1: the governing payment terms grant an early-payment
discount whose window is open on the scheduled payment-run date, and the
invoice does not deduct it. The invoice prints its due date (the net term)
and no discount; gold is pay in full at the total less the discount, rounded
half up to the cent.

World dates. The terms are drawn to fit the task's dates, not the dates to
fit drawn terms, so a C07 task keeps the invoice date, the case offset and
the received offset that the planner draws alike for every class wherever a
window can fit them (SPEC 5.1; no date pattern of its own). Counted from the
invoice date (C07-a, C07-b, C07-d) the window must reach the scheduled
payment run, so the run lies at most 20 days after the invoice date. C07-c's
window, counted from the date the buyer receives the invoice, reaches the run
(at most 20 days after that date) and ends before the run counted from the
invoice date (at least 8 days after it), so the invoice arrives at least a
day after its date. When the planned dates admit no window of 7 to 20 days
(window_range), they move by the fewest days (coordinator decision D51,
amending D25 and D32; discount_dates): the move that opens a window and keeps
every SPEC range with the least |invoice-date change| + |case-offset change|
+ |received-offset change|, ties by D51's order, through the framework's
scenario.fewest_days. Every move is recorded: the task metadata holds the
planned invoice date and offsets beside the actual ones, and the class
parameters hold invoice_date_shift_days, case_offset_days and
received_offset_days.

Contract phase. The task sets its vendor's payment terms (the planner gives
the vendor to no other task that sets them): a rate of 0.5 to 3.0 percent in
steps of 0.5, a net term of 30 to 60 days and a window of 7 to 20 days drawn
uniformly among those that the task's dates admit (window_range), with the
basis and the base that the variant states:

- C07-a: in Section 8.2 of the master agreement; basis the invoice date, base
  the invoice total;
- C07-b: as C07-a, with base the merchandise value (goods lines only, freight
  and tax excluded), and the charge terms that make the invoice's one freight
  or tax charge billable (the task's planner facet: freight billable, freight
  billable below an order value that the order stays under, or tax billable);
- C07-c: as C07-a, with basis the date the buyer receives the invoice;
- C07-d: the vendor's payment terms become a payment-terms schedule of their
  own (the next free letter; document kind terms_schedule), to which Section
  8.2 points ("Schedule P as amended"); a registered, countersigned amendment
  restates that schedule in full (ScheduleReplacement, worded by row number
  or in full) with the discount terms, and the registry records the schedule
  as superseded by it; the amendment is effective 0 to 3 days before the
  invoice date when the plan flags the task near an effective date and 4 to
  150 days before it otherwise. In half the tasks the restated schedule had an
  earlier, different discount. The search for the payment terms lands on
  Section 8.2 and follows one pointer (SPEC 4.6).

Records phase. One open purchase order of the vendor (the only open order a
task plants: VariantNeeds.open_orders = 1) orders every invoiced item at its
price in force (items whose only price is their schedule's), one delivery
receives it in full before the invoice date, and the invoice bills it at
those prices, citing the order and the delivery note. The invoice bills the
planned number of goods lines when the vendor's items allow it, else another
count of the same bucket of SPEC 5.1 (1, 2 to 3 or 4 to 6), and the task
refuses otherwise. C07-b bills exactly one charge: freight of 5.00 to 500.00
USD, or sales tax at 2 to 10 percent of the goods amount; the governing text
makes it billable, the discount base leaves it out, and the gold payable
includes it (SPEC F8, P44).

Gold follows from the gold engine: pay in full, the total less the discount,
code early_payment_discount, clause the governing payment-terms section (the
amendment's in C07-d) and, in C07-b, the section that makes the charge
billable.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import ClassVar

from evals.world.canonical import JsonObject
from evals.world.constants import WorldCalendar, WorldConstants
from evals.world.contracts import (
    AgreementTerms,
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    FreightTerms,
    PaymentTerms,
    PaymentTermsRow,
    SchedulePlan,
    ScheduleReplacement,
    TaxTerms,
)
from evals.world.planner import CHARGE_TERMS, PAYMENT_TERMS, PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.scenario import (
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

RATE_STEPS = (1, 6)
RATE_STEP_BASIS_POINTS = 50
WINDOW_DAYS = (7, 20)
NET_DAYS = (30, 35, 40, 45, 50, 55, 60)
BOUNDARY_DAYS = (0, 3)
AMENDMENT_DAYS = (4, 150)
FREIGHT_CENTS = (500, 50_000)
TAX_BASIS_POINTS = (200, 1_000)
TAX_STEP_BASIS_POINTS = 25
LIMIT_PERCENT = (125, 300)
ATTEMPTS = 40
# The first PLANNED_ATTEMPTS attempts bill the planned number of lines; later ones the other counts of its bucket.
PLANNED_ATTEMPTS = 24
LETTERS = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
# The open purchase orders a task plants on its vendor: the compared order.
OPEN_ORDERS = 1
# The billable charge each C07-b task bills (planner facets: each kind once).
CHARGE_FACETS = ("freight/billable", "freight/billable_below_order_value", "tax/billable")
VARIANT_NEEDS = {
    "C07-a": VariantNeeds(claims=frozenset({PAYMENT_TERMS}), open_orders=OPEN_ORDERS),
    "C07-b": VariantNeeds(
        claims=frozenset({PAYMENT_TERMS, CHARGE_TERMS}), facets=CHARGE_FACETS, open_orders=OPEN_ORDERS
    ),
    "C07-c": VariantNeeds(claims=frozenset({PAYMENT_TERMS}), open_orders=OPEN_ORDERS),
    "C07-d": VariantNeeds(claims=frozenset({PAYMENT_TERMS}), amendments=1, boundary=True, open_orders=OPEN_ORDERS),
}
BASES = {"C07-b": "merchandise"}
BASES_DEFAULT = "invoice_total"
RECEIVED_BASIS = "C07-c"


class EarlyPaymentDiscount(ClassModule):
    """C07: the discount window is open on the scheduled payment-run date."""

    class_id = "C07"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        stream = draft.stream(task.task_id, "c07")
        dates = discount_dates(task, draft.world.calendar, draft.world.constants)
        basis = "received_date" if task.variant == RECEIVED_BASIS else "invoice_date"
        window = window_range(task.variant, dates, draft.world.constants)
        terms = draw_terms(stream, basis, BASES.get(task.variant, BASES_DEFAULT), window)
        if task.variant == "C07-d":
            _restate(task, draft, stream, terms, dates.invoice_date)
            return
        agreement = replace(draft.plan.agreement, payment=terms)
        if task.variant == "C07-b":
            agreement = _charge_terms(task, agreement, stream, draft.world.master_seed)
        draft.set_agreement(agreement)

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        stream = ctx.stream("c07")
        dates = discount_dates(task, ctx.calendar, ctx.constants)
        day = dates.invoice_date
        terms = ctx.payment_terms(day)
        discount = terms.discount
        if discount is None:
            raise ScenarioError(f"the payment terms of {ctx.vendor_code} on {day} grant no discount")
        run = ctx.constants.next_payment_run(dates.case_date)
        basis = day if discount.basis == "invoice_date" else dates.received_date
        if not basis <= run <= basis + timedelta(days=discount.window_days):
            raise ScenarioError(f"the discount window from {basis} is closed on the payment run {run}")
        if task.variant == RECEIVED_BASIS and run <= day + timedelta(days=discount.window_days):
            raise ScenarioError(f"the discount window counted from the invoice date {day} is open on {run}")
        candidates = ctx.plain_items(day)
        prices = {item.item_number: ctx.price_in_force(item, day) for item in candidates}
        charge_kind, charge_rate = _charge_plan(task, stream, ctx.world.master_seed)
        items, quantities, charge = _goods(task, ctx, stream, candidates, prices, charge_kind, charge_rate)
        received_on = day - timedelta(days=1 + stream.randbelow(9))
        ordered_on = received_on - timedelta(days=stream.randint(5, 30))
        order = ctx.add_order(
            [
                (item, quantity, prices[item.item_number], False)
                for item, quantity in zip(items, quantities, strict=True)
            ],
            ordered_on,
        )
        received = {line.po_line_id: line.quantity for line in order.lines}
        delivery = ctx.deliver(order, received_on, received, delivered_in_full=True)
        lines: list[InvoiceLineDraft] = [
            ctx.goods_line(item, quantity, prices[item.item_number], deliveries=(delivery,))
            for item, quantity in zip(items, quantities, strict=True)
        ]
        if charge_kind is not None:
            lines.append(ctx.charge_line(charge_kind, "Freight" if charge_kind == "freight" else "Sales tax", charge))
        invoice = InvoiceDraft(
            invoice_number=ctx.invoice_number(),
            invoice_date=day,
            due_date=ctx.due_date(day),
            po_reference=order.order.po_number,
            remit=ctx.remit_to(dates.case_date),
            lines=tuple(lines),
        )
        goods = sum(line.amount_cents for line in lines if line.kind == "goods")
        total = goods + charge
        base = total if discount.base == "invoice_total" else goods
        planned = ctx.case
        parameters: JsonObject = {
            "rate_basis_points": discount.rate_basis_points,
            "window_days": discount.window_days,
            "net_days": terms.net_days,
            "basis": discount.basis,
            "base": discount.base,
            "window_start": basis.isoformat(),
            "window_end": (basis + timedelta(days=discount.window_days)).isoformat(),
            "payment_run_date": run.isoformat(),
            "discount_base_cents": base,
            "discount_cents": discount.amount_cents(base),
            "invoice_date_window_end": (day + timedelta(days=discount.window_days)).isoformat(),
            "goods_lines": len(items),
            "invoice_date_shift_days": (day - planned.invoice_date).days,
            "case_offset_days": (dates.case_date - day).days,
            "received_offset_days": (dates.received_date - day).days,
        }
        if charge_kind is not None:
            rule = task_charge_facet(task, ctx.world.master_seed)
            parameters.update(charge_kind=charge_kind, charge_cents=charge, charge_rule=rule)
            if charge_rate is not None:
                parameters["tax_rate_basis_points"] = charge_rate
        if task.variant == "C07-d":
            parameters.update(_amendment_parameters(ctx, day))
        return TaskScenario(invoice=invoice, dates=dates, compared_po=order.order.po_number, parameters=parameters)


# World dates and the window ---------------------------------------------------------------------------------------


def window_range(variant: str, dates: TaskDates, constants: WorldConstants) -> tuple[int, int]:
    """The windows of 7 to 20 days that put the run inside the window, empty when the first exceeds the second.

    Counted from the invoice date the window must reach the scheduled payment
    run; C07-c's window, counted from the received date, must reach the run
    and, counted from the invoice date, end before it (SPEC 6.0: open only by
    that count; 3.4.3: a window of N days from a basis date is open from the
    basis date through the basis date plus N days).
    """
    run = constants.next_payment_run(dates.case_date)
    from_invoice = (run - dates.invoice_date).days
    if variant == RECEIVED_BASIS:
        return max(WINDOW_DAYS[0], (run - dates.received_date).days), min(WINDOW_DAYS[1], from_invoice - 1)
    return max(WINDOW_DAYS[0], from_invoice), WINDOW_DAYS[1]


def discount_dates(task: PlannedTask, calendar: WorldCalendar, constants: WorldConstants) -> TaskDates:
    """The task's world dates (SPEC 3.5): the planned ones, moved only as far as a window of 7 to 20 days needs.

    Both phases compute them from the plan alone, so the terms drawn in the
    contract phase fit the dates of the records phase. The rule a move must
    meet is that some window of 7 to 20 days opens on the scheduled payment
    run (window_range: from the invoice date, or for C07-c from the received
    date while closed counted from the invoice date). Coordinator decision
    D51 (amending D25 and D32): among the choices that meet it and keep every
    range (the invoice date at most DATE_SHIFTS days from the planned one and
    inside the task window, the case offset 1 to 20 days, the received offset
    from 0 to the case offset), the one of least size, |invoice-date change| +
    |case-offset change| + |received-offset change| in days, ties by the
    smaller invoice-date change, then case-offset change, then
    received-offset change, then the earlier invoice date, the smaller case
    offset and the smaller received offset (scenario.fewest_days). The
    planned dates come first when a window fits them.
    """
    planned = DateParameters.of(task.case)

    def opens(choice: DateParameters) -> bool:
        low, high = window_range(task.variant, choice.task_dates(), constants)
        return low <= high

    found = fewest_days(planned, opens, calendar)
    if found is None:
        raise ScenarioError(
            f"no dates near {task.case.invoice_date} admit a discount window of the variant {task.variant}"
        )
    return found.task_dates()


# Contract phase ------------------------------------------------------------------------------------------------


def draw_terms(stream: Stream, basis: str, base: str, window: tuple[int, int] = WINDOW_DAYS) -> PaymentTerms:
    """Payment terms with a discount: rate 0.5 to 3.0 percent in steps of 0.5, net 30 to 60, a window from window."""
    if not WINDOW_DAYS[0] <= window[0] <= window[1] <= WINDOW_DAYS[1]:
        raise ScenarioError(f"no window of {WINDOW_DAYS[0]} to {WINDOW_DAYS[1]} days lies in {window}")
    discount = DiscountTerms(
        rate_basis_points=RATE_STEP_BASIS_POINTS * stream.randint(*RATE_STEPS),
        window_days=stream.randint(*window),
        basis=basis,
        base=base,
    )
    return PaymentTerms(stream.choice(NET_DAYS), discount)


def task_charge_facet(task: PlannedTask, master_seed: int) -> str:
    """The C07-b task's charge and its rule: its planner facet, else drawn from the task's own stream.

    Demo cases have no facet; the draw then comes from a stream of the task
    alone, so both phases read the same charge.
    """
    if task.facet is not None and task.facet in CHARGE_FACETS:
        return task.facet
    return Stream(master_seed, f"task/{task.task_id}/c07-charge").choice(CHARGE_FACETS)


def _charge_terms(task: PlannedTask, agreement: AgreementTerms, stream: Stream, master_seed: int) -> AgreementTerms:
    """The charge terms that make C07-b's charge billable; a freight limit lies above every order of the band."""
    kind, rule = task_charge_facet(task, master_seed).split("/")
    if kind == "tax":
        return replace(agreement, tax=TaxTerms("billable"))
    if rule == "billable":
        return replace(agreement, freight=FreightTerms("billable"))
    high = task.case.total_range[1]
    limit = -(-high * stream.randint(*LIMIT_PERCENT) // 100 // 10_000) * 10_000
    return replace(agreement, freight=FreightTerms("billable_below_order_value", limit))


def _restate(task: PlannedTask, draft: ContractDraft, stream: Stream, terms: PaymentTerms, invoice_date: date) -> None:
    """C07-d: the payment terms in a schedule of their own, restated in full by a registered amendment.

    The schedule (document kind terms_schedule) holds the agreement's earlier
    terms in its one row; the amendment's ScheduleReplacement restates it
    whole, worded by row number or in full, and the registry records the
    schedule as superseded by the amendment from its effective date.
    """
    plan = draft.plan
    if plan.payment_terms_schedule is not None:
        raise ScenarioError(f"{draft.vendor_code} already has a payment-terms schedule")
    earlier = plan.agreement.payment
    if stream.chance(1, 2):
        replaced = draw_terms(stream.child("earlier"), "invoice_date", BASES_DEFAULT).discount
        if replaced is not None and replaced != terms.discount and replaced.window_days < earlier.net_days:
            earlier = PaymentTerms(earlier.net_days, replaced)
    taken = {schedule.letter for schedule in plan.schedules}
    letter = next(candidate for candidate in LETTERS if candidate > max(taken))
    schedule = SchedulePlan(letter, plan.agreement.effective_from, (PaymentTermsRow(earlier),))
    agreement = replace(plan.agreement, payment=earlier)
    draft.update(replace(plan, agreement=agreement, schedules=(*plan.schedules, schedule)))
    days = stream.randint(*(BOUNDARY_DAYS if task.near_effective_date else AMENDMENT_DAYS))
    restatement = ScheduleReplacement(letter, (PaymentTermsRow(terms),), by_reference=stream.chance(1, 2))
    draft.add_amendment(invoice_date - timedelta(days=days), True, [restatement])


# Records phase -------------------------------------------------------------------------------------------------


def _charge_plan(task: PlannedTask, stream: Stream, master_seed: int) -> tuple[str | None, int | None]:
    """C07-b's charge kind and, for tax, its rate in basis points; no charge in the other variants (SPEC P44)."""
    if task.variant != "C07-b":
        return None, None
    kind = task_charge_facet(task, master_seed).split("/")[0]
    if kind == "tax":
        steps = (TAX_BASIS_POINTS[1] - TAX_BASIS_POINTS[0]) // TAX_STEP_BASIS_POINTS
        return kind, TAX_BASIS_POINTS[0] + TAX_STEP_BASIS_POINTS * stream.randint(0, steps)
    return kind, None


def line_counts(planned: int) -> list[int]:
    """The goods-line counts a task may bill: the planned one, then its bucket's others, nearest first (SPEC 5.1)."""
    low, high = line_bucket(planned)
    return sorted(range(low, high + 1), key=lambda count: (count != planned, abs(count - planned), count))


def attempt_count(counts: Sequence[int], attempt: int) -> int:
    """The line count an attempt bills: the planned count for PLANNED_ATTEMPTS attempts, then the others in turn."""
    if attempt < PLANNED_ATTEMPTS or len(counts) == 1:
        return counts[0]
    return counts[1 + (attempt - PLANNED_ATTEMPTS) % (len(counts) - 1)]


def _goods(
    task: PlannedTask,
    ctx: TaskContext,
    stream: Stream,
    candidates: Sequence[CatalogItem],
    prices: Mapping[str, int],
    charge_kind: str | None,
    charge_rate: int | None,
) -> tuple[list[CatalogItem], list[int], int]:
    """The goods lines' items and quantities and the charge, so that the invoice total lies in the band.

    The invoice bills a line count of the planned bucket (line_counts).
    Freight is a drawn amount; tax is its rate of the goods amount, rounded
    half up, so the goods are drawn below the band's top less the tax that
    the top could carry, and a total that falls below the band is drawn again.
    """
    low, high = ctx.case.total_range
    freight = stream.log_uniform(*FREIGHT_CENTS) if charge_kind == "freight" else 0
    counts = line_counts(task.case.line_count)
    for attempt in range(ATTEMPTS):
        count = attempt_count(counts, attempt)
        try:
            items = ctx.choose_items(candidates, count, prices, name=f"c07/items/{attempt}")
            if len(items) != count:
                continue
            line_prices = [prices[item.item_number] for item in items]
            extra = freight if charge_rate is None else -(-high * charge_rate // (10_000 + charge_rate))
            quantities = ctx.quantities(line_prices, extra_cents=extra, name=f"c07/quantities/{attempt}")
        except ScenarioError:
            continue
        goods = sum(quantity * price for quantity, price in zip(quantities, line_prices, strict=True))
        charge = freight if charge_rate is None else _half_up(goods * charge_rate, 10_000)
        if low <= goods + charge <= high:
            return items, quantities, charge
    bucket = line_bucket(task.case.line_count)
    raise ScenarioError(
        f"no goods of {ctx.vendor_code} with a {charge_kind or 'no'} charge land in the band in an invoice of "
        f"{bucket[0]} to {bucket[1]} lines"
    )


def _half_up(numerator: int, denominator: int) -> int:
    return int((Decimal(numerator) / Decimal(denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _amendment_parameters(ctx: TaskContext, day: date) -> JsonObject:
    """C07-d's diagnostics: the payment-terms schedule, the amendment that restates it, the earlier discount."""
    plan: ContractPlan = ctx.plan
    schedule = plan.payment_terms_schedule
    if schedule is None or not isinstance(schedule.rows[0], PaymentTermsRow):
        raise ScenarioError(f"{ctx.vendor_code} has no payment-terms schedule")
    letter = schedule.letter
    amendment = next(
        amendment
        for amendment in plan.amendments
        if any(
            isinstance(change, ScheduleReplacement) and change.schedule_letter == letter for change in amendment.changes
        )
    )
    restatement = next(
        change
        for change in amendment.changes
        if isinstance(change, ScheduleReplacement) and change.schedule_letter == letter
    )
    earlier = schedule.rows[0].terms.discount
    restated: JsonObject | None = None
    if earlier is not None:
        restated = {
            "rate_basis_points": earlier.rate_basis_points,
            "window_days": earlier.window_days,
            "basis": earlier.basis,
            "base": earlier.base,
        }
    return {
        "terms_schedule": f"Schedule {letter}",
        "amendment_number": amendment.number,
        "amendment_effective_from": amendment.effective_from.isoformat(),
        "amendment_days_before_invoice": (day - amendment.effective_from).days,
        "restated_by_reference": restatement.by_reference,
        "superseded_discount": restated,
    }


CLASS = EarlyPaymentDiscount()
