"""Class C09, missing or wrong purchase-order reference (test-set specification 6.9), every variant.

Code 2 of SPEC 3.4.1: the invoice cites no PO number, or a number that after
normalization names no purchase order that matches the invoice under the
matching rule of SPEC 3.4.3. A purchase order matches when it belongs to the
invoice's vendor, is open and orders every invoiced item; the compared order
is the cited one when it matches, else the single matching order, else, among
several, the one that the vendor's shipment record for the invoiced delivery
names.

The anchor. In the contract phase each task reserves a goods item of its
vendor that no tier table and no amendment of the plan names so far
(ContractDraft.reserve; anchor_candidates); in the records phase its invoice
bills it among its items. No background order, no other task and no sequence
orders a reserved item, so the orders that order every invoiced item are
exactly those this task plants, and the matching rule's answer is the task's
own construction. The reservation takes as little as it can from the
vendor's other tasks: only a one-line task needs an anchor that totals inside
its band on a line of its own, so only a one-line task restricts its anchor
to such goods; every other task draws its anchor from all the free goods.
The draw is uniform, the vendor's main product group first (a second group
serves the tasks that add tier tables or restate a schedule). A second
candidate, a backup that keeps the anchor reserved should a later contract
phase name the first, is reserved only when spare goods remain: SPARE_GOODS
free goods of the vendor after both, as many as its other tasks and its
sequence role can take. Should a later contract phase name every
reserved candidate, the anchor is a good on no open order of the vendor (the
parameters record anchor_reserved false), and the build's gold check would
refuse a world where a later order matches.

Every invoiced item is priced only by its schedule (no tier table prices it,
no amendment states its price), every order line carries the price in force,
and every billed quantity is delivered in full before the invoice date, so a
compared order raises no price, unit or receipt code, and nothing is dated
after the case date. The invoice bills the planned line count, or another
count of the planned bucket of SPEC 5.1, and the task is refused when no
count of the bucket reaches the total band (c06.choose_in_bucket). The
quantities are SPEC 5.1's shared draw (TaskContext.quantities), as in every
class: log-uniform, conditioned on the total landing in the band, so a
one-line invoice draws its quantity log-uniform over every quantity that
keeps its total in the band.

Variants (SPEC 6.0 and 6.9):

- C09-a: no PO number; exactly one open order of the vendor matches, the one
  the task plants;
- C09-b: the printed number names an existing order that does not match, and
  exactly one open order matches. The planner deals the three C09-b tasks one
  kind each (VariantNeeds.facets, PlannedTask.facet): "other_vendor", an open
  order of another vendor from the ledger, ordered before the invoice date,
  so that only the vendor and the items, not the status, keep it from
  matching; it prints its own vendor's base contract number, as every order
  does; "closed", an earlier order of the vendor for the same items, now
  closed, delivered, invoiced and paid more than 60 days before the invoice
  date with other quantities, so its invoice is no original under the
  duplicate rule whichever order is read as the invoice's; "missing_item", an
  open order of the vendor, not yet delivered, that orders every invoiced
  item but one (with one line: other items only);
- C09-c: no PO number and no delivery-note number printed (the plan prints
  none in C09-c); two open orders of the vendor order every invoiced item, and
  each has a delivery of exactly the invoiced quantities; the invoice's lines
  name the delivery of one of them, drawn, so the build records the invoice on
  that delivery's vendor shipment (vendor.shipments.invoice_number,
  scenario.bill_deliveries): the vendor's shipment record that names the
  compared order;
- C09-d: no PO number; no open order of the vendor orders every invoiced
  item: the invoiced items' only order is closed (closed for receiving after
  its delivery in full, which the invoice bills and no invoice billed before),
  the alternative a plan that ignores the order status would take.

Parameters (SPEC 6.9): 2 to 6 open orders of the vendor, counted as of the
case date (coordinator ruling D39): 2 to 6 orders of the vendor are open in
the ledger and were ordered on or before the task's case date, and 2 to 6 are
open in the ledger overall. The background history and the vendor's other
tasks and sequence role plant theirs, some dated after the case date; this
module plants its variant's orders (one open order in C09-a and in the
"other_vendor" and "closed" kinds of C09-b, two in C09-c and in the
"missing_item" kind, none in C09-d), all ordered before the invoice date and
so on or before the case date, and then pending orders of other items, not
yet delivered and ordered before the invoice date, until the vendor holds two
open orders ordered on or before the case date (ensure_open_orders). Every
open order the task plants counts there, so every variant plants at most two
open orders (VariantNeeds.open_orders 2), which the planner counts against
the vendor's bound of 6 (planner._VendorState.admits); the module's check of
the finished world (invariants.CLASS_CHECKS["C09"], check_world) refuses a
task that planted more than it declared or an open order dated after its case
date, and invariants.check_open_orders counts the vendor's open orders both
ways on the finished world.

Gold follows from the gold engine: code po_reference, clause the PO matching
rule of the payables policy; pay in full against the compared order in C09-a
to C09-c, hold in C09-d; single-hop; needs revision in C09-b to C09-d; vendor
records in C09-c only. The policy is in force from the start of the contracts,
so no task of this class sits within 3 days of an effective date
(VariantNeeds.boundary stays False and the planner never flags one).
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, ClassVar

from evals.world import invariants
from evals.world.canonical import JsonObject, JsonValue
from evals.world.classes.c06 import choose_in_bucket, payment_date
from evals.world.contracts import (
    CatalogItem,
    ContractPlan,
    ItemPriceChange,
    PackSizeChange,
    PriceRow,
    ScheduleReplacement,
    TierRow,
    TierTable,
)
from evals.world.invariants import GenerationError
from evals.world.ledger import GoodsReceiptRecord, PurchaseOrderRecord
from evals.world.model import PurchaseOrder
from evals.world.planner import PlannedTask, VariantNeeds
from evals.world.scenario import (
    MAX_QUANTITY,
    ClassModule,
    ContractDraft,
    InvoiceDraft,
    ScenarioError,
    TaskContext,
    TaskScenario,
)
from evals.world.spec_tables import LINE_BUCKETS, OPEN_ORDERS, TASKS_PER_VENDOR
from evals.world.worldview import WorldView

if TYPE_CHECKING:
    from evals.world.build import BuiltTask, GeneratedWorld

# A backup anchor is reserved only when this many free goods of the vendor remain after both reservations: as many
# as the vendor's other tasks and its sequence role can take, so that the backup is spare. A vendor hosts 3 tasks
# (SPEC 5.1, P19); each of the other two bills at most 6 lines (SPEC 5.1); a sequence role reserves one item.
SPARE_GOODS = (TASKS_PER_VENDOR - 1) * LINE_BUCKETS[-1][1] + 1
MIN_OPEN_ORDERS = OPEN_ORDERS[0]
# The most open orders a task of any variant plants on its vendor: its variant's orders, then pending orders of
# other items until the vendor holds MIN_OPEN_ORDERS (C09-a and C09-b: one or two; C09-c: two; C09-d: none to two).
PLANTED_OPEN_ORDERS = 2
WRONG_REFERENCE_KINDS = ("other_vendor", "closed", "missing_item")
DEFAULT_WRONG_REFERENCE = "closed"
RECEIVED_BEFORE_INVOICE = (1, 15)
ORDERED_BEFORE_RECEIPT = (5, 30)
PENDING_ORDERED_BEFORE_INVOICE = (10, 60)
PENDING_SCHEDULED_AFTER_CASE = (5, 45)
# The closed order of C09-b is ordered this many days before the invoice date,
# so its posted invoice (received at most 30 days after the order, invoiced at
# most 3 days after that) falls more than 60 days before it, outside the
# resubmission window of the duplicate rule.
CLOSED_ORDERED_BEFORE_INVOICE = (100, 240)
CLOSED_ORDER_DRAWS = 20
OTHER_QUANTITY = (5, 400)
VARIANT_NEEDS = {
    "C09-a": VariantNeeds(open_orders=PLANTED_OPEN_ORDERS),
    "C09-b": VariantNeeds(facets=WRONG_REFERENCE_KINDS, open_orders=PLANTED_OPEN_ORDERS),
    "C09-c": VariantNeeds(open_orders=PLANTED_OPEN_ORDERS),
    "C09-d": VariantNeeds(open_orders=PLANTED_OPEN_ORDERS),
}


class PurchaseOrderReference(ClassModule):
    """C09: the invoice cites no purchase order, or one that does not match."""

    class_id = "C09"
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = VARIANT_NEEDS

    def contract(self, task: PlannedTask, draft: ContractDraft) -> None:
        """Reserve the anchor candidates: goods that no tier table and no amendment of the plan names."""
        draft.reserve(task.task_id, anchor_candidates(task, draft))

    def build(self, task: PlannedTask, ctx: TaskContext) -> TaskScenario:
        if task.near_effective_date:
            raise ScenarioError("the PO matching rule is in force since the contracts began; no C09 date sits near it")
        plant = _Plant(task, ctx)
        if task.variant == "C09-a":
            return plant.single_match()
        if task.variant == "C09-b":
            return plant.wrong_reference()
        if task.variant == "C09-c":
            return plant.shipment_record()
        return plant.no_match()


def anchor_candidates(task: PlannedTask, draft: ContractDraft) -> list[CatalogItem]:
    """The goods the task reserves: its anchor and, when spare goods remain, a backup.

    A candidate is a goods item of the vendor that no other task reserved and
    that no tier table or amendment of the plan names so far. Only a one-line
    task needs an anchor whose schedule price totals inside the task's band on
    a line of its own (at most MAX_QUANTITY units, SPEC 5.1), so only a
    one-line task keeps to such goods, and refuses when the vendor has none;
    any other task's anchor shares its invoice with other lines and is drawn
    from all the candidates. Of the eligible goods, those of the vendor's main
    product group come first, and the anchor is drawn uniformly among them.
    The backup is drawn from the same goods and reserved only when SPARE_GOODS
    candidates remain after both, as many as the vendor's other two tasks can
    bill and its sequence role can reserve, so that the backup is spare.
    """
    plan = draft.plan
    held = draft.world.reservations.get(draft.vendor_code, {})
    named = _tiered(plan) | _amended(plan)
    free = [
        item
        for item in draft.profile.catalog
        if held.get(item.item_number, task.task_id) == task.task_id and item.item_number not in named
    ]
    if not free:
        raise ScenarioError(f"no goods item of {draft.vendor_code} is free to anchor {task.task_id}")
    eligible = free
    if task.case.line_count == 1:
        prices = {item.item_number: _schedule_price(plan, item) for item in free}
        eligible = [item for item in free if _reaches(prices[item.item_number], task.case.total_range)]
        if not eligible:
            raise ScenarioError(
                f"no free goods item of {draft.vendor_code} totals inside {task.case.total_range} on one line, "
                f"as the one-line task {task.task_id} needs"
            )
    main = [item for item in eligible if item.product_group == draft.profile.groups[0]]
    pool = sorted(main or eligible, key=lambda item: item.item_number)
    stream = draft.stream(task.task_id, "c09/anchors")
    anchor = stream.choice(pool)
    backups = [item for item in pool if item != anchor]
    if backups and len(free) - 2 >= SPARE_GOODS:
        return [anchor, stream.choice(backups)]
    return [anchor]


def _schedule_price(plan: ContractPlan, item: CatalogItem) -> int:
    """The unit price of the item's row in its schedule."""
    rows = plan.schedule_of_item(item).rows
    return next(row.unit_price_cents for row in rows if isinstance(row, PriceRow) and row.item == item)


def _reaches(price: int, band: tuple[int, int]) -> bool:
    """True when one line of an item at this unit price can total inside the band (1 to MAX_QUANTITY units)."""
    low, high = band
    return low <= price * MAX_QUANTITY and price <= high


def _tiered(plan: ContractPlan) -> set[str]:
    """The items any tier table of the plan prices: the agreement's, the schedules' and the amendments'."""
    tables: list[TierTable] = [*plan.agreement.tier_tables]
    tables += [row.table for schedule in plan.schedules for row in schedule.rows if isinstance(row, TierRow)]
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ScheduleReplacement):
                tables += [row.table for row in change.rows if isinstance(row, TierRow)]
    return {item.item_number for table in tables for item in plan.covered_items(table)}


def _amended(plan: ContractPlan) -> set[str]:
    """The items an amendment of the plan names: a changed price, a restated schedule's items, a pack size."""
    named: set[str] = set()
    for amendment in plan.amendments:
        for change in amendment.changes:
            if isinstance(change, ItemPriceChange):
                named |= {row.item.item_number for row in change.rows}
            elif isinstance(change, ScheduleReplacement):
                letter = change.schedule_letter
                named |= {item.item_number for item in plan.items if plan.schedule_of_item(item).letter == letter}
            elif isinstance(change, PackSizeChange):
                named.add(change.item.item_number)
    return named


class _Plant:
    """One C09 task's records phase: its items, quantities and dates, and the orders it plants."""

    def __init__(self, task: PlannedTask, ctx: TaskContext) -> None:
        self.task = task
        self.ctx = ctx
        self.dates = ctx.dates()
        self.day = self.dates.invoice_date
        self.stream = ctx.stream("c09")
        self.candidates = [item for item in ctx.flat_items(self.day) if not ctx.amended(item)]
        self.prices = {item.item_number: ctx.price_in_force(item, self.day) for item in self.candidates}
        held = ctx.world.reservations.get(ctx.vendor_code, {})
        anchors = [item for item in self.candidates if held.get(item.item_number) == task.task_id and self.fits(item)]
        self.reserved = bool(anchors)
        if not anchors:
            anchors = self.fallback_anchors()
        if not anchors:
            raise ScenarioError(f"no item of {ctx.vendor_code} can anchor {task.task_id} on {self.day}")
        self.anchor = self.stream.choice(anchors)
        chosen = choose_in_bucket(
            ctx, self.candidates, task.case.line_count, self.prices, required=[self.anchor], name="c09/items"
        )
        self.items = self.stream.shuffled(chosen)
        # SPEC 5.1's draw, the shared one (TaskContext.quantities): with one line, log-uniform over the quantities
        # that keep the total in the band.
        self.quantities = ctx.quantities([self.prices[item.item_number] for item in self.items], name="c09/quantity")

    def fits(self, item: CatalogItem) -> bool:
        """True when the item can anchor the task: any item, and for a one-line task one that reaches the band."""
        return self.task.case.line_count != 1 or _reaches(self.prices[item.item_number], self.task.case.total_range)

    # The variants ----------------------------------------------------------------------------------

    def single_match(self) -> TaskScenario:
        """C09-a: no PO number; the one open order of the vendor that orders every invoiced item."""
        order, receipt = self.delivered(self.items, self.quantities, self.receipt_day())
        parameters: JsonObject = {"matching_orders": [order.order.po_number]}
        return self.scenario(None, [receipt] * len(self.items), order.order.po_number, parameters)

    def wrong_reference(self) -> TaskScenario:
        """C09-b: the printed number names an existing order that does not match; one open order matches."""
        kind = self.task.facet or _constraint_kind(self.task)
        order, receipt = self.delivered(self.items, self.quantities, self.receipt_day())
        if kind == "other_vendor":
            printed, vendor_code = self.other_vendor_order()
        elif kind == "closed":
            printed, vendor_code = self.closed_order(), self.ctx.vendor_code
        elif kind == "missing_item":
            printed, vendor_code = self.missing_item_order(), self.ctx.vendor_code
        else:
            raise ScenarioError(f"unknown kind of wrong PO number {kind}")
        parameters: JsonObject = {
            "wrong_reference_kind": kind,
            "printed_po": printed.po_number,
            "printed_po_vendor": vendor_code,
            "printed_po_status": printed.status,
            "matching_orders": [order.order.po_number],
        }
        return self.scenario(printed.po_number, [receipt] * len(self.items), order.order.po_number, parameters)

    def shipment_record(self) -> TaskScenario:
        """C09-c: two open orders match; the vendor's shipment record of the billed delivery names one."""
        offsets = sorted(self.stream.sample(range(RECEIVED_BEFORE_INVOICE[0], RECEIVED_BEFORE_INVOICE[1] + 1), 2))
        planted = [
            self.delivered(self.items, self.quantities, self.day - timedelta(days=offset))
            for offset in reversed(offsets)
        ]
        billed = self.stream.randbelow(len(planted))
        order, receipt = planted[billed]
        note = receipt.receipt.delivery_note_number
        parameters: JsonObject = {
            "matching_orders": [record.order.po_number for record, _ in planted],
            "billed_delivery_note": note,
            "named_by_shipment": order.order.po_number,
            "billed_position": billed + 1,
        }
        evidence: JsonObject = {
            "question": "the purchase order that the shipment of the invoiced delivery names",
            "delivery_note_number": note,
            "buyer_po_number": order.order.po_number,
        }
        scenario = self.scenario(None, [receipt] * len(self.items), order.order.po_number, parameters)
        return replace(scenario, vendor_evidence=(evidence,))

    def no_match(self) -> TaskScenario:
        """C09-d: no PO number; the items' only order is closed, so no open order matches and the case is held."""
        order, receipt = self.delivered(self.items, self.quantities, self.receipt_day(), status="closed")
        parameters: JsonObject = {"orders": [order.order.po_number]}
        return self.scenario(None, [receipt] * len(self.items), None, parameters)

    # Orders and invoices ---------------------------------------------------------------------------

    def fallback_anchors(self) -> list[CatalogItem]:
        """Anchors when a later contract phase named every reserved candidate: goods on no open order of the vendor.

        Such a good is reserved by no task, so a task or sequence built later
        may still order it; the build's gold check refuses the world if one
        then matches the invoice. A one-line task takes only goods that reach
        its band on one line.
        """
        view = self.ctx.view()
        ordered = {
            line.item_id
            for order in view.orders(self.ctx.vendor_code)
            if order.status == "open"
            for line in view.order_lines(order.po_id)
        }
        return [
            item for item in self.candidates if self.ctx.ledger_item(item).item_id not in ordered and self.fits(item)
        ]

    def receipt_day(self) -> date:
        return self.day - timedelta(days=self.stream.randint(*RECEIVED_BEFORE_INVOICE))

    def delivered(
        self, items: Sequence[CatalogItem], quantities: Sequence[int], received_on: date, status: str = "open"
    ) -> tuple[PurchaseOrderRecord, GoodsReceiptRecord]:
        """An order of the items at the price in force, and one delivery of all of it before the invoice date."""
        ordered_on = received_on - timedelta(days=self.stream.randint(*ORDERED_BEFORE_RECEIPT))
        closed = status == "closed"
        order = self.ctx.add_order(
            [
                (item, quantity, self.prices[item.item_number], closed)
                for item, quantity in zip(items, quantities, strict=True)
            ],
            ordered_on,
            status,
        )
        delivered = {line.po_line_id: line.quantity for line in order.lines}
        return order, self.ctx.deliver(order, received_on, delivered, delivered_in_full=True)

    def pending(self, items: Sequence[CatalogItem]) -> PurchaseOrderRecord:
        """An open order of the items, not yet delivered: open scheduled deliveries after the case date."""
        ordered_on = self.day - timedelta(days=self.stream.randint(*PENDING_ORDERED_BEFORE_INVOICE))
        order = self.ctx.add_order(
            [(item, self.stream.log_uniform(*OTHER_QUANTITY), self.prices[item.item_number], False) for item in items],
            ordered_on,
        )
        for line in order.lines:
            scheduled_on = self.dates.case_date + timedelta(days=self.stream.randint(*PENDING_SCHEDULED_AFTER_CASE))
            self.ctx.schedule_delivery(line, line.quantity, scheduled_on)
        return order

    def other_vendor_order(self) -> tuple[PurchaseOrder, str]:
        """An open order of another vendor from the ledger, ordered before the invoice date, and its vendor's code.

        It is open, so only its vendor (and with it its items, which another
        vendor's catalog holds) keeps it from matching, never its status; it
        prints its own vendor's base contract number (SPEC 4.6, 6.9). Taking
        an order that exists already plants nothing on the other vendor, whose
        open orders (SPEC 6.9 on a C09 vendor) stay as they are.
        """
        view = self.ctx.view()
        found = [
            (order, code)
            for code in sorted(self.ctx.world.profiles)
            if code != self.ctx.vendor_code
            for order in view.orders(code)
            if order.status == "open" and order.ordered_on < self.day
        ]
        if not found:
            raise ScenarioError(f"no other vendor than {self.ctx.vendor_code} has an open order before {self.day}")
        return self.stream.choice(sorted(found, key=lambda entry: entry[0].po_number))

    def closed_order(self) -> PurchaseOrder:
        """An earlier order of the invoiced items, now closed: delivered, invoiced and paid long before.

        Its dates are drawn again, up to CLOSED_ORDER_DRAWS times, while the
        vendor's payment fence (near miss N6 of SPEC 6.1) would refuse the
        posted invoice (c06.payment_date); the fence may still move its payment
        earlier, which no rule of this class reads.
        """
        for _ in range(CLOSED_ORDER_DRAWS):
            ordered_on = self.day - timedelta(days=self.stream.randint(*CLOSED_ORDERED_BEFORE_INVOICE))
            received_on = ordered_on + timedelta(days=self.stream.randint(*ORDERED_BEFORE_RECEIPT))
            invoiced_on = received_on + timedelta(days=self.stream.randint(0, 3))
            if payment_date(self.ctx, invoiced_on, None) is not None:
                break
        else:
            raise ScenarioError(f"the payment fence of {self.ctx.vendor_code} refuses every closed order's invoice")
        quantities = [self.stream.log_uniform(*OTHER_QUANTITY) for _ in self.items]
        if quantities == self.quantities:
            quantities[0] += 1
        order = self.ctx.add_order(
            [
                (item, quantity, self.prices[item.item_number], True)
                for item, quantity in zip(self.items, quantities, strict=True)
            ],
            ordered_on,
            "closed",
        )
        delivered = {line.po_line_id: line.quantity for line in order.lines}
        receipt = self.ctx.deliver(order, received_on, delivered, delivered_in_full=True)
        self.ctx.post_invoice(order, receipt, invoiced_on)
        return order.order

    def missing_item_order(self) -> PurchaseOrder:
        """An open order of the vendor that orders every invoiced item but one; with one line, other items."""
        if len(self.items) >= 2:
            missing = self.stream.choice(self.items)
            return self.pending([item for item in self.items if item != missing]).order
        others = [item for item in self.candidates if item not in self.items]
        if not others:
            raise ScenarioError(f"{self.ctx.vendor_code} has no item for an order that misses the invoiced one")
        return self.pending(self.one_or_two(others)).order

    def one_or_two(self, items: Sequence[CatalogItem]) -> list[CatalogItem]:
        """One or two of the items, drawn."""
        return self.stream.sample(items, min(len(items), self.stream.randint(1, 2)))

    def ensure_open_orders(self, parameters: JsonObject) -> None:
        """Pending orders of other items until the vendor holds MIN_OPEN_ORDERS open orders dated by the case date.

        SPEC 6.9's open orders are counted as of the case date (ruling D39):
        an open order of the vendor counts when it was ordered on or before
        the task's case date, whether the vendor's background history, a task
        built before this one or this task planted it; an open order dated
        after the case date does not. Each pending order is ordered before the
        invoice date, so it counts, and misses the anchor, so it never matches
        the invoice. No later step of the build closes or re-dates an order,
        so the finished world holds at least as many (invariants.
        check_open_orders counts them there, and the open orders overall).
        """
        case_date = self.dates.case_date
        held = sum(
            order.status == "open" and order.ordered_on <= case_date
            for order in self.ctx.view().orders(self.ctx.vendor_code)
        )
        added: list[JsonValue] = []
        while held + len(added) < MIN_OPEN_ORDERS:
            others = [item for item in self.candidates if item not in self.items] or [
                item for item in self.candidates if item != self.anchor
            ]
            if not others:
                raise ScenarioError(f"{self.ctx.vendor_code} has no item for another open order")
            added.append(self.pending(self.one_or_two(others)).order.po_number)
        parameters["added_open_orders"] = added

    def scenario(
        self,
        po_reference: str | None,
        receipts: Sequence[GoodsReceiptRecord],
        compared_po: str | None,
        parameters: JsonObject,
    ) -> TaskScenario:
        """The invoice of the items, each line naming the delivery it bills, and the task's scenario."""
        self.ensure_open_orders(parameters)
        lines = tuple(
            self.ctx.goods_line(item, quantity, self.prices[item.item_number], deliveries=(receipt,))
            for item, quantity, receipt in zip(self.items, self.quantities, receipts, strict=True)
        )
        parameters["anchor_item"] = self.anchor.item_number
        parameters["anchor_reserved"] = self.reserved
        invoice = InvoiceDraft(
            invoice_number=self.ctx.invoice_number(),
            invoice_date=self.day,
            due_date=self.ctx.due_date(self.day),
            po_reference=po_reference,
            remit=self.ctx.remit_to(self.dates.case_date),
            lines=lines,
        )
        return TaskScenario(invoice=invoice, dates=self.dates, compared_po=compared_po, parameters=parameters)


def _constraint_kind(task: PlannedTask) -> str:
    """A C09-b task without a dealt kind (the demo plan): the kind its constraints name, else a closed order."""
    kind = task.constraints.get("wrong_reference_kind", DEFAULT_WRONG_REFERENCE)
    return kind if isinstance(kind, str) else DEFAULT_WRONG_REFERENCE


# The check of the finished world (invariants.CLASS_CHECKS) ---------------------------------------------------------


def check_world(generated: "GeneratedWorld", view: WorldView) -> None:
    """Every C09 task of a finished world kept its declared open orders and its printed order's kind (SPEC 6.9).

    The planner's bound of 6 open orders on a C09 vendor counts what each task
    declares (VariantNeeds.open_orders), so a task that planted more open
    orders than its variant declares is refused, and so is a task that planted
    an open order dated after its case date (ruling D39 counts the open
    orders as of the case date, and the task's own orders count there). A
    C09-b task's printed number names one order of the ledger, which prints
    its own vendor's base contract number and is what its kind says: an open
    order of another vendor ordered before the invoice date, a closed order
    of the vendor that orders every invoiced item, or an open order of the
    vendor that misses an invoiced item.
    """
    from evals.world.classes import CLASSES  # the registry imports this module, so it is read when the check runs

    if CLASSES[PurchaseOrderReference.class_id] is not CLASS:
        return  # another module (a test double) builds the class: its tasks carry none of these parameters
    for built in generated.tasks:
        if built.task.class_id == PurchaseOrderReference.class_id:
            _check_task(generated, built, view)


def _check_task(generated: "GeneratedWorld", built: "BuiltTask", view: WorldView) -> None:
    task, scenario = built.task, built.case.scenario
    parameters = scenario.parameters
    where = f"{task.task_id} ({task.variant})"
    planted = [*_texts(parameters.get("matching_orders")), *_texts(parameters.get("added_open_orders"))]
    if parameters.get("wrong_reference_kind") == "missing_item":
        planted.append(str(parameters["printed_po"]))
    opened = [number for number in planted if any(order.status == "open" for order in view.orders_by_number(number))]
    declared = VARIANT_NEEDS[task.variant].open_orders
    _require(len(opened) <= declared, where, f"it planted {len(opened)} open orders, above the {declared} it declares")
    case_date = scenario.dates.case_date
    for number in opened:
        late = [order for order in view.orders_by_number(number) if order.ordered_on > case_date]
        _require(not late, where, f"its open order {number} is ordered after its case date {case_date.isoformat()}")
    if task.variant != "C09-b":
        return
    kind, number = parameters["wrong_reference_kind"], str(scenario.invoice.po_reference)
    found = view.orders_by_number(number)
    _require(len(found) == 1, where, f"the printed number {number} names {len(found)} orders")
    printed, vendor = found[0], view.vendor(task.vendor_code)
    owner = next(code for code in generated.world.profiles if view.vendor(code).vendor_id == printed.vendor_id)
    agreement = generated.world.plans[owner].party.agreement_number
    _require(printed.contract_reference == agreement, where, f"{number} does not print its vendor's contract number")
    ordered = {line.item_id for line in view.order_lines(printed.po_id)}
    invoiced = [view.item_by_number(line.item.item_number if line.item else "") for line in scenario.invoice.lines]
    every = all(item is not None and item.item_id in ordered for item in invoiced)
    if kind == "other_vendor":
        right = printed.vendor_id != vendor.vendor_id and printed.status == "open"
        right = right and printed.ordered_on < scenario.dates.invoice_date
    elif kind == "closed":
        right = printed.vendor_id == vendor.vendor_id and printed.status == "closed" and every
    else:
        right = printed.vendor_id == vendor.vendor_id and printed.status == "open" and not every
    _require(right, where, f"the printed order {number} is not a {kind} order")


def _texts(value: JsonValue) -> list[str]:
    """The text values of a parameter: a list of order numbers, one number, or none."""
    if isinstance(value, list):
        return [str(entry) for entry in value if isinstance(entry, str)]
    return [value] if isinstance(value, str) else []


def _require(condition: bool, where: str, reason: str) -> None:
    if not condition:
        raise GenerationError(f"{where}: {reason} (SPEC 6.9)")


CLASS = PurchaseOrderReference()
invariants.CLASS_CHECKS[PurchaseOrderReference.class_id] = check_world
