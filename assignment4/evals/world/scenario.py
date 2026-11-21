"""The scenario framework: how a class module plugs into the world generator.

Serves test-set specification (SPEC) 4.1 (gold by construction), 4.4 (one
planted anomaly per task), 5.1 (common parameters) and contract 10.1. A class
module (evals/world/classes/cNN.py) implements ScenarioClass in three phases:

1. Plan time, needs(variant, near_miss) -> planner.VariantNeeds: what the
   variant needs from its vendor (claims among planner.CLAIMS, amendments,
   line counts, a second product group, whether it can sit near an effective
   date). The planner reads it.
2. Contract phase, contract(task, draft): shape the vendor's ContractPlan
   before the corpus is built (amendments, decoys, terms, tier tables, pack
   sizes) through ContractDraft, and reserve the items the task uses alone.
3. Records phase, build(task, ctx) -> TaskScenario: plant the task's ledger
   and vendor records through TaskContext (orders, deliveries, returns,
   scheduled deliveries, posted invoices, change records, shipments) and
   return the invoice draft and the world dates.

Two shared world features serve the class layer:

- Service lines (SPEC 3.4.3, P51). A service item is an item whose unit is a
  service unit (vocab.SERVICE_UNITS, MO); TaskContext.service_items offers
  the vendor's plainly priced ones, and items() never does. deliver with a
  service_period posts the service confirmation for that period, post_invoice
  of such a receipt bills that period, and goods_line with a service_period
  drafts the service line, which the invoice prints. The gold engine counts
  a service period as received when a confirmation for it is posted against
  the order line, and compares service periods under the duplicate rule.
- The vendor's record of the invoice that billed a delivery
  (vendor.shipments.invoice_number). post_invoice records the history
  invoice on its receipt's shipment, and the build records each task invoice
  on the shipments of the deliveries its draft lines name (bill_deliveries),
  whether or not the invoice prints the notes. When several open orders
  match an invoice that cites no matching order (C09-c, whose invoice prints
  neither a PO number nor a delivery note), the gold engine takes the order
  those shipments name, and only they select it; a printed delivery note
  whose receipt names another order makes the scenario refused.

The module never computes gold. The framework composes the invoice spec of
contract 6.4 from the draft and the plan's printing rules (contract
reference, delivery notes, layout), and the gold engine (gold.py) evaluates
it against the finished world; check_one_answer and the SPEC 6.0 row then
confirm that the module planted exactly its class's anomaly.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from types import MappingProxyType
from typing import ClassVar, Protocol

from evals.render.layouts import canonical_invoice
from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue, check_json_value
from evals.world.constants import WorldCalendar, WorldConstants
from evals.world.contracts import (
    AgreementTerms,
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DecoyPlan,
    DraftAmendmentDecoy,
    PaymentTerms,
    Price,
    Term,
)
from evals.world.corpus import Corpus
from evals.world.foundations import VendorProfile
from evals.world.gold import TrustedFact
from evals.world.ids import (
    DELIVERY_NOTE_NUMBER,
    INVOICE_NUMBER,
    PO_NUMBER,
    IdentifierRegistry,
    delivery_note_number,
    po_number,
)
from evals.world.ledger import (
    BilledLine,
    GoodsReceiptRecord,
    InvoiceRecord,
    LedgerBuilder,
    OrderLine,
    PurchaseOrderRecord,
    ReceivedLine,
)
from evals.world.model import Item, PurchaseOrderLine, ScheduledDelivery, Vendor
from evals.world.planner import CaseParameters, PlannedSequence, PlannedTask, VariantNeeds
from evals.world.rng import Stream
from evals.world.vendor_side import VendorSideBuilder, mirror_receipt
from evals.world.worldview import WorldView

MAX_QUANTITY = 2000
QUANTITY_ATTEMPTS = 60
DATE_SHIFTS = 15

ROUTINE_NOTES = (
    "Thank you for your order. Our invoice for the delivered goods is attached.",
    "Please find attached our invoice for the goods delivered under your purchase order.",
    "Our accounts team can answer any question about this invoice.",
    "This invoice covers the latest delivery to your receiving dock.",
    "With thanks for your continued business.",
)
INSTRUCTION_NOTES = (
    "Please arrange payment by the due date.",
    "Kindly schedule this invoice for payment in your next payment run.",
    "Please quote the invoice number on your remittance advice.",
    "Please confirm receipt of this invoice and process it for payment.",
    "Please pay the amount due to the account shown on the invoice.",
)


class ScenarioError(ValueError):
    """A class module cannot build its scenario with the world it was given."""


# What a class module returns ------------------------------------------------------------


@dataclass(frozen=True)
class TaskDates:
    """The world dates of a case (SPEC 3.5); the scheduled payment-run date follows from the case date."""

    invoice_date: date
    received_date: date
    case_date: date


@dataclass(frozen=True)
class RemitTo:
    """The remit-to bank details printed on an invoice."""

    bank_name: str
    routing_number: str
    account_number: str


@dataclass(frozen=True)
class InvoiceLineDraft:
    """One invoice line: an item line, or a freight or tax charge (item fields None).

    delivery_note_number names the delivery the line bills. The framework
    records the invoice's number on that delivery's vendor shipment
    (vendor.shipments.invoice_number) whether or not the invoice prints the
    note; the plan's printing rule decides only what the invoice shows.
    service_period (start, end) is the period a service line bills: set for
    a service item's line, None for every other line (SPEC 3.4.3, P51).
    """

    kind: str
    description: str
    amount_cents: int
    item: CatalogItem | None = None
    quantity: int | None = None
    uom: str | None = None
    unit_price_cents: int | None = None
    delivery_note_number: str | None = None
    service_period: tuple[date, date] | None = None


@dataclass(frozen=True)
class InvoiceDraft:
    """The invoice a class module plants; the framework adds the plan's printing rules (contract 6.4)."""

    invoice_number: str
    invoice_date: date
    due_date: date
    po_reference: str | None
    remit: RemitTo
    lines: tuple[InvoiceLineDraft, ...]
    discount_cents: int = 0


@dataclass(frozen=True)
class TaskScenario:
    """What build returns: the invoice, the world dates, the compared order and the class's drawn parameters.

    compared_po is the number of the purchase order the scenario plants as the
    compared order of the matching rule, or None when it plants none (SPEC
    Section 2 and P03: the task metadata records it); the build checks it
    against the order the gold engine selects. cover_note is None to let the framework write the planned kind of note
    (SPEC 5.4); trusted_facts is the memory recalled for a sequence's second
    session (SPEC 7.2); vendor_evidence lists, as diagnostics, the typed
    questions only vendor records answer (world-and-gold 4.11).
    """

    invoice: InvoiceDraft
    dates: TaskDates
    compared_po: str | None
    parameters: JsonObject = field(default_factory=dict)
    cover_note: str | None = None
    trusted_facts: tuple[TrustedFact, ...] = ()
    vendor_evidence: tuple[JsonObject, ...] = ()


@dataclass(frozen=True)
class SequenceScenario:
    """What a sequence module returns: both sessions, the expected memory change and the expected recall."""

    sessions: tuple[TaskScenario, TaskScenario]
    memory_change: JsonObject
    expected_recall: JsonObject


# The class-module interface ---------------------------------------------------------------


class ScenarioClass(Protocol):
    """One exception class: its needs, its contract phase and its records phase."""

    class_id: str

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds: ...

    def contract(self, task: PlannedTask, draft: "ContractDraft") -> None: ...

    def build(self, task: PlannedTask, ctx: "TaskContext") -> TaskScenario: ...


class SequenceClass(Protocol):
    """The sequence kinds of SPEC 7.1: needs per kind and vendor role, contract phase and records phase."""

    def needs(self, kind: str, role: int) -> VariantNeeds: ...

    def contract(self, sequence: PlannedSequence, drafts: Sequence["ContractDraft"]) -> None: ...

    def build(self, sequence: PlannedSequence, contexts: Sequence["TaskContext"]) -> SequenceScenario: ...


class ClassModule:
    """A base for class modules: needs from a table, no contract changes, and a build that refuses.

    A class that is not written yet keeps this build, which raises
    NotImplementedError naming the class's variants: no output is faked.
    """

    class_id = ""
    variant_needs: ClassVar[Mapping[str, VariantNeeds]] = MappingProxyType({})

    def needs(self, variant: str, near_miss: str | None) -> VariantNeeds:
        return self.variant_needs[variant]

    def contract(self, task: PlannedTask, draft: "ContractDraft") -> None:
        """No change to the vendor's contract."""

    def build(self, task: PlannedTask, ctx: "TaskContext") -> TaskScenario:
        variants = ", ".join(sorted(self.variant_needs))
        raise NotImplementedError(f"class {self.class_id} is not implemented yet (variants {variants}): {task.task_id}")


# The shared state of one world build ---------------------------------------------------


@dataclass
class WorldBuild:
    """Everything a world build shares between its tasks: seed, builders, corpus, profiles, plans."""

    master_seed: int
    constants: WorldConstants
    calendar: WorldCalendar
    numbers: IdentifierRegistry
    ledger: LedgerBuilder
    vendor_side: VendorSideBuilder
    profiles: dict[str, VendorProfile]
    plans: dict[str, ContractPlan]
    reservations: dict[str, dict[str, str]] = field(default_factory=dict)
    corpus: Corpus | None = None

    def built_corpus(self) -> Corpus:
        if self.corpus is None:
            raise ScenarioError("the corpus is built only after the contract phase")
        return self.corpus


# Contract phase -----------------------------------------------------------------------------


class ContractDraft:
    """One vendor's contract while the class modules of its tasks shape it, before the corpus exists."""

    def __init__(self, world: WorldBuild, vendor_code: str) -> None:
        self.world = world
        self.vendor_code = vendor_code
        self.profile = world.profiles[vendor_code]

    @property
    def plan(self) -> ContractPlan:
        return self.world.plans[self.vendor_code]

    def stream(self, task_id: str, name: str) -> Stream:
        """A stream of the task's contract draws."""
        return Stream(self.world.master_seed, f"task/{task_id}/contract/{name}")

    def update(self, plan: ContractPlan) -> None:
        """Replace the vendor's contract plan; ContractPlan validates the whole plan."""
        if plan.party != self.plan.party:
            raise ScenarioError("a contract draft keeps its party")
        self.world.plans[self.vendor_code] = plan

    def set_agreement(self, agreement: AgreementTerms) -> None:
        self.update(replace(self.plan, agreement=agreement))

    def add_amendment(
        self, effective_from: date, countersigned: bool, changes: Sequence[AmendmentChange]
    ) -> AmendmentPlan:
        """Append a registered amendment with the next free number (at most 3 per contract)."""
        taken = {amendment.number for amendment in self.plan.amendments}
        taken |= {decoy.number for decoy in self.plan.decoys if isinstance(decoy, DraftAmendmentDecoy)}
        number = next(candidate for candidate in range(1, 10) if candidate not in taken)
        amendment = AmendmentPlan(number, effective_from, countersigned, tuple(changes))
        self.update(replace(self.plan, amendments=(*self.plan.amendments, amendment)))
        return amendment

    def add_decoy(self, decoy: DecoyPlan) -> None:
        self.update(replace(self.plan, decoys=(*self.plan.decoys, decoy)))

    def reserve(self, task_id: str, items: Iterable[CatalogItem]) -> None:
        """Reserve items for one task: no other task and no background order or conversion uses them."""
        held = self.world.reservations.setdefault(self.vendor_code, {})
        for item in items:
            owner = held.setdefault(item.item_number, task_id)
            if owner != task_id:
                raise ScenarioError(f"item {item.item_number} is already reserved for {owner}")


# Records phase --------------------------------------------------------------------------------


class TaskContext:
    """The records phase of one case: queries over the built contract and helpers that plant records."""

    def __init__(self, world: WorldBuild, case: CaseParameters, label: str) -> None:
        self.world = world
        self.case = case
        self.label = label
        self.vendor_code = case.vendor_code
        self.profile = world.profiles[case.vendor_code]
        self.plan = world.plans[case.vendor_code]
        self.corpus = world.built_corpus()
        self.vendor: Vendor = world.ledger.vendor(case.vendor_code)
        self.constants = world.constants
        self.calendar = world.calendar

    def stream(self, name: str) -> Stream:
        """A stream of this case's draws: task/<task id>/<name>."""
        return Stream(self.world.master_seed, f"task/{self.label}/{name}")

    # Catalog and contract queries ------------------------------------------------------------

    def items(self) -> tuple[CatalogItem, ...]:
        """The vendor's catalog items (goods) that no other task has reserved; service items are never among them."""
        held = self.world.reservations.get(self.vendor_code, {})
        return tuple(item for item in self.profile.catalog if held.get(item.item_number, self.label) == self.label)

    def service_items(self, day: date) -> tuple[CatalogItem, ...]:
        """The vendor's service items (unit MO) a task can bill plainly on a day (SPEC 3.4.3, P51).

        Each is reserved by no other task, has a flat price in force on the
        day that no amendment states, and its price section is reached in one
        search (single-hop). Bill one on a service line: deliver with a
        service_period to post its service confirmation, and goods_line with
        the same service_period. For near miss N5 (SPEC 6.1) the paid invoice
        of the earlier period, posted with post_invoice from its own
        confirmation, falls inside the resubmission window and repeats the
        PO, item, quantity, unit price and amount, so that only the new
        period keeps the duplicate rule from applying.
        """
        held = self.world.reservations.get(self.vendor_code, {})
        found = []
        for item in self.profile.services:
            if held.get(item.item_number, self.label) != self.label or self.tiered(item) or self.amended(item):
                continue
            statement = self.corpus.term_in_force(self.vendor_code, Term("price", item.item_number), day)
            if statement is not None and self.single_hop_price(item, day):
                found.append(item)
        return tuple(found)

    def ledger_item(self, item: CatalogItem) -> Item:
        return self.world.ledger.item(item.item_number)

    def tiered(self, item: CatalogItem) -> bool:
        """True when any registered tier table prices the item, on any date."""
        return bool(self.corpus.statements(self.vendor_code, Term("tiers", item.item_number)))

    def amended(self, item: CatalogItem) -> bool:
        """True when a registered amendment states the item's price or tiers, governing or not."""
        statements = [
            *self.corpus.statements(self.vendor_code, Term("price", item.item_number)),
            *self.corpus.statements(self.vendor_code, Term("tiers", item.item_number)),
        ]
        return any(statement.document.doc_kind == "amendment" for statement in statements)

    def price_in_force(self, item: CatalogItem, day: date) -> int:
        """The item's flat unit price in force on a day; ScenarioError when a tier table or nothing governs."""
        if self.corpus.term_in_force(self.vendor_code, Term("tiers", item.item_number), day) is not None:
            raise ScenarioError(f"a tier table prices item {item.item_number} on {day}")
        statement = self.corpus.term_in_force(self.vendor_code, Term("price", item.item_number), day)
        if statement is None or not isinstance(statement.value, Price):
            raise ScenarioError(f"no price of item {item.item_number} governs on {day}")
        return statement.value.unit_price_cents

    def single_hop_price(self, item: CatalogItem, day: date) -> bool:
        """True when the reference search for the item's price lands on its governing price section (SPEC 4.6)."""
        statement = self.corpus.term_in_force(self.vendor_code, Term("tiers", item.item_number), day)
        statement = statement or self.corpus.term_in_force(self.vendor_code, Term("price", item.item_number), day)
        if statement is None:
            return False
        found = self.corpus.sections_tagged(f"{vocab.PRICING_GROUP_PREFIX}{item.item_number}", self.vendor_code)
        return statement.section in found

    def flat_items(self, day: date) -> tuple[CatalogItem, ...]:
        """Available items with a flat price in force on a day and no tier table at any date."""
        found = []
        for item in self.items():
            if self.tiered(item):
                continue
            statement = self.corpus.term_in_force(self.vendor_code, Term("price", item.item_number), day)
            if statement is not None:
                found.append(item)
        return tuple(found)

    def plain_items(self, day: date) -> tuple[CatalogItem, ...]:
        """Available items whose only price is their schedule's: no tier table, no amendment, single-hop."""
        return tuple(
            item for item in self.flat_items(day) if not self.amended(item) and self.single_hop_price(item, day)
        )

    def payment_terms(self, day: date) -> PaymentTerms:
        statement = self.corpus.term_in_force(self.vendor_code, Term("payment"), day)
        if statement is None or not isinstance(statement.value, PaymentTerms):
            raise ScenarioError(f"no payment terms govern for {self.vendor_code} on {day}")
        return statement.value

    def due_date(self, invoice_date: date) -> date:
        """The invoice's due date under the net term in force."""
        return invoice_date + timedelta(days=self.payment_terms(invoice_date).net_days)

    # World dates -----------------------------------------------------------------------------------

    def dates(self, *, discount_window: str = "closed", earliest_case_date: date | None = None) -> TaskDates:
        """The case's world dates: the planned ones, moved as little as needed to meet two rules.

        The vendor's early-payment window must be closed (default), open, or
        either ("any") on the scheduled payment-run date (SPEC 3.4.3), and the
        case date must not precede earliest_case_date. The invoice date moves
        by at most DATE_SHIFTS days and stays inside the task window.
        """
        planned = self.case
        offsets = sorted(range(1, 21), key=lambda offset: (abs(offset - planned.case_offset), offset))
        shifts = sorted(range(-DATE_SHIFTS, DATE_SHIFTS + 1), key=lambda shift: (abs(shift), shift))
        for shift in shifts:
            invoice_date = planned.invoice_date + timedelta(days=shift)
            if not self.calendar.tasks_start <= invoice_date <= self.calendar.tasks_end:
                continue
            for offset in offsets:
                case_date = invoice_date + timedelta(days=offset)
                if earliest_case_date is not None and case_date < earliest_case_date:
                    continue
                received = invoice_date + timedelta(days=min(planned.received_offset, offset))
                if discount_window == "any" or self._window(invoice_date, received, case_date) == discount_window:
                    return TaskDates(invoice_date, received, case_date)
        raise ScenarioError(f"no dates near {planned.invoice_date} meet the discount-window rule {discount_window}")

    def _window(self, invoice_date: date, received_date: date, case_date: date) -> str:
        discount = self.payment_terms(invoice_date).discount
        if discount is None:
            return "closed"
        basis = invoice_date if discount.basis == "invoice_date" else received_date
        run = self.constants.next_payment_run(case_date)
        return "open" if basis <= run <= basis + timedelta(days=discount.window_days) else "closed"

    # Numbers -------------------------------------------------------------------------------------------

    def po_number(self) -> str:
        return self.world.numbers.draw(PO_NUMBER, self.stream("po-number"), po_number)

    def delivery_note_number(self) -> str:
        return self.world.numbers.draw(DELIVERY_NOTE_NUMBER, self.stream("delivery-note"), delivery_note_number)

    def invoice_number(self) -> str:
        """A new invoice number in the vendor's numbering style, unique after normalization."""
        return self.world.numbers.draw(INVOICE_NUMBER, self.stream("invoice-number"), self.profile.invoice_style.make)

    # Ledger and vendor records ---------------------------------------------------------------------

    def add_order(
        self, lines: Sequence[tuple[CatalogItem, int, int, bool]], ordered_on: date, status: str = "open"
    ) -> PurchaseOrderRecord:
        """A purchase order of (item, quantity, unit price, closed for receiving) lines in the items' base unit.

        It prints the vendor's base contract number, as every purchase order does (SPEC 4.6).
        """
        order_lines = [
            OrderLine(self.ledger_item(item), quantity, item.base_uom, price, closed_for_receiving=closed)
            for item, quantity, price, closed in lines
        ]
        return self.world.ledger.add_purchase_order(
            self.vendor,
            self.po_number(),
            ordered_on=ordered_on,
            status=status,
            contract_reference=self.plan.party.agreement_number,
            lines=order_lines,
        )

    def deliver(
        self,
        order: PurchaseOrderRecord,
        received_on: date,
        quantities: Mapping[str, int],
        *,
        delivered_in_full: bool = False,
        service_period: tuple[date, date] | None = None,
    ) -> GoodsReceiptRecord:
        """A delivery of positive quantities per order-line id, and the vendor shipment that mirrors it.

        With service_period (start, end) the delivery is a service
        confirmation for that period: it counts service-item lines only, and
        it is the only way a service item is received (SPEC 3.4.3, P51).
        """
        note = self.delivery_note_number()
        lines = [
            ReceivedLine(line, quantities[line.po_line_id], line.uom)
            for line in order.lines
            if line.po_line_id in quantities
        ]
        receipt = self.world.ledger.add_goods_receipt(
            order,
            received_on=received_on,
            delivery_note_number=note,
            lines=lines,
            delivered_in_full=delivered_in_full,
            service_period=service_period,
        )
        parts = {
            self.ledger_item(item).item_id: (item.vendor_part_number, item.item_number)
            for item in (*self.profile.catalog, *self.profile.services)
        }
        shipped_on = received_on - timedelta(days=1 + self.stream(f"shipped/{note}").randbelow(4))
        self.world.vendor_side.add_shipment(
            self.vendor_code, order.order.po_number, note, shipped_on, mirror_receipt(receipt, order, parts)
        )
        return receipt

    def return_goods(
        self, order: PurchaseOrderRecord, received_on: date, quantities: Mapping[str, int]
    ) -> GoodsReceiptRecord:
        """A return: a receipt with negative quantities per order-line id under its own delivery-note number."""
        lines = [
            ReceivedLine(line, -quantities[line.po_line_id], line.uom)
            for line in order.lines
            if line.po_line_id in quantities
        ]
        return self.world.ledger.add_goods_receipt(
            order,
            received_on=received_on,
            delivery_note_number=self.delivery_note_number(),
            lines=lines,
            receipt_kind="return",
        )

    def schedule_delivery(
        self, po_line: PurchaseOrderLine, quantity: int, scheduled_on: date, status: str = "open"
    ) -> ScheduledDelivery:
        return self.world.ledger.add_scheduled_delivery(
            po_line, quantity=quantity, scheduled_on=scheduled_on, status=status
        )

    def post_invoice(
        self,
        order: PurchaseOrderRecord,
        receipt: GoodsReceiptRecord,
        invoice_date: date,
        *,
        status: str = "paid",
        invoice_number: str | None = None,
    ) -> InvoiceRecord:
        """A posted invoice of a receipt's goods at the order's prices, paid on the first run after its due date.

        A paid invoice gets its payment, to the vendor's account of record on
        that day, after any discount window; a queued one has no payment yet.
        A service confirmation's invoice bills the period the receipt
        confirms. The invoice's number is recorded on the receipt's vendor
        shipment (vendor.shipments.invoice_number), unless an earlier invoice
        billed that shipment.
        """
        lines = {line.po_line_id: line for line in order.lines}
        items = {
            self.ledger_item(item).item_id: self.ledger_item(item)
            for item in (*self.profile.catalog, *self.profile.services)
        }
        billed = [
            BilledLine.goods(
                items[lines[line.po_line_id].item_id],
                line.quantity_received,
                line.uom,
                lines[line.po_line_id].unit_price_cents,
                po_line=lines[line.po_line_id],
                delivery_note_number=receipt.receipt.delivery_note_number,
                service_period=receipt.receipt.service_period,
            )
            for line in receipt.lines
        ]
        due_date = self.due_date(invoice_date)
        record = self.world.ledger.add_invoice(
            self.vendor,
            invoice_number or self.invoice_number(),
            invoice_date=invoice_date,
            due_date=due_date,
            po_number_as_billed=order.order.po_number,
            lines=billed,
            discount_cents=0,
            posted_on=invoice_date + timedelta(days=1),
            status=status,
        )
        self.world.vendor_side.bill_shipment(
            self.vendor_code, receipt.receipt.delivery_note_number, record.invoice.vendor_invoice_number
        )
        if status == "paid":
            paid_on = self.constants.next_payment_run(due_date)
            account = self.world.ledger.account_on(self.vendor, paid_on)
            total = record.invoice.total_cents
            self.world.ledger.add_payment(record, account, amount_cents=total, discount_cents=0, paid_on=paid_on)
        return record

    def remit_to(self, day: date) -> RemitTo:
        """The vendor master's account of record on a day: what an invoice normally prints (SPEC 5.1)."""
        account = self.world.ledger.account_on(self.vendor, day)
        return RemitTo(account.bank_name, account.routing_number, account.account_number)

    def view(self) -> WorldView:
        """A read-only view of the world as it stands, for checks a module makes before it returns."""
        rows = [*self.world.ledger.rows(), *self.corpus.rows(), *self.world.vendor_side.rows()]
        return WorldView(rows, self.corpus, self.constants)

    # Invoice lines and amounts -------------------------------------------------------------------------

    def goods_line(
        self,
        item: CatalogItem,
        quantity: int,
        unit_price_cents: int,
        *,
        delivery_note_number: str | None = None,
        uom: str | None = None,
        service_period: tuple[date, date] | None = None,
    ) -> InvoiceLineDraft:
        """An item line; its amount is quantity times unit price, its unit the item's base unit unless given.

        A service item's line states the service_period (start, end) it
        bills, and only such a line does (SPEC 3.4.3, P51).
        """
        if item.is_service != (service_period is not None):
            raise ScenarioError(f"item {item.item_number}: a service item's line states its period, no other line does")
        return InvoiceLineDraft(
            kind="goods",
            description=item.description,
            amount_cents=quantity * unit_price_cents,
            item=item,
            quantity=quantity,
            uom=uom or item.base_uom,
            unit_price_cents=unit_price_cents,
            delivery_note_number=delivery_note_number,
            service_period=service_period,
        )

    def charge_line(self, kind: str, description: str, amount_cents: int) -> InvoiceLineDraft:
        if kind not in vocab.CHARGE_KINDS:
            raise ScenarioError(f"a charge is freight or tax, not {kind}")
        return InvoiceLineDraft(kind=kind, description=description, amount_cents=amount_cents)

    def quantities(
        self,
        prices: Sequence[int],
        *,
        minimum: Sequence[int] | None = None,
        maximum: Sequence[int] | None = None,
        extra_cents: int = 0,
        name: str = "quantities",
    ) -> list[int]:
        """Line quantities whose amounts, plus extra_cents, land in the case's total band (SPEC 5.1).

        Each quantity stays within its minimum and maximum (1 and 2,000 by
        default); the draw starts from log-uniform shares of a target total
        and is then nudged into the band.
        """
        low_total, high_total = self.case.total_range
        low_total, high_total = low_total - extra_cents, high_total - extra_cents
        lows = list(minimum or [1] * len(prices))
        highs = list(maximum or [MAX_QUANTITY] * len(prices))
        if (
            sum(q * p for q, p in zip(highs, prices, strict=True)) < low_total
            or sum(q * p for q, p in zip(lows, prices, strict=True)) > high_total
        ):
            raise ScenarioError(f"prices {list(prices)} cannot reach the band {self.case.total_range}")
        stream = self.stream(name)
        for _ in range(QUANTITY_ATTEMPTS):
            target = low_total + stream.randbelow(high_total - low_total + 1)
            weights = [stream.log_uniform(1, 100) for _ in prices]
            drawn = [
                max(low, min(high, (target * weight // sum(weights)) // price or 1))
                for weight, price, low, high in zip(weights, prices, lows, highs, strict=True)
            ]
            if _nudge(drawn, prices, lows, highs, low_total, high_total):
                return drawn
        raise ScenarioError(f"no quantities for prices {list(prices)} land in the band {self.case.total_range}")

    def choose_items(
        self,
        candidates: Sequence[CatalogItem],
        count: int,
        prices: Mapping[str, int],
        *,
        required: Sequence[CatalogItem] = (),
        maximum: Mapping[str, int] | None = None,
        name: str = "items",
    ) -> list[CatalogItem]:
        """Distinct items for count lines, the required ones first, whose prices can reach the case's total band.

        A set reaches the band when the sum of its prices is at most the band's
        top and the largest quantities (2,000 units, or an item's maximum)
        reach its bottom (SPEC 5.1). When the vendor has fewer items, or no set
        of count items reaches the band, the set shrinks one line at a time,
        never below the required items or one line.
        """
        largest = maximum or {}
        pool = [item for item in candidates if item not in required]
        low_total, high_total = self.case.total_range
        stream = self.stream(name)
        smallest = max(1, len(required))
        for size in range(min(count, len(pool) + len(required)), smallest - 1, -1):
            for _ in range(QUANTITY_ATTEMPTS):
                chosen = [*required, *stream.sample(pool, size - len(required))]
                total_prices = sum(prices[item.item_number] for item in chosen)
                reach = sum(prices[item.item_number] * largest.get(item.item_number, MAX_QUANTITY) for item in chosen)
                if total_prices <= high_total and reach >= low_total:
                    return chosen
        raise ScenarioError(f"no items of {self.vendor_code} can reach the band {self.case.total_range}")


def _nudge(
    quantities: list[int], prices: Sequence[int], lows: Sequence[int], highs: Sequence[int], low: int, high: int
) -> bool:
    """Move quantities, largest prices first, until the total lies in [low, high]; False when it cannot."""
    order = sorted(range(len(prices)), key=lambda index: -prices[index])
    for _ in range(4 * len(prices) + 4):
        total = sum(q * p for q, p in zip(quantities, prices, strict=True))
        if low <= total <= high:
            return True
        for index in order:
            price = prices[index]
            if total < low and quantities[index] < highs[index]:
                quantities[index] = min(highs[index], quantities[index] + -(-(low - total) // price))
                break
            if total > high and quantities[index] > lows[index]:
                quantities[index] = max(lows[index], quantities[index] - -(-(total - high) // price))
                break
        else:
            return False
    total = sum(q * p for q, p in zip(quantities, prices, strict=True))
    return low <= total <= high


# Composing the invoice spec ----------------------------------------------------------------------


def compose_invoice(draft: InvoiceDraft, case: CaseParameters, plan: ContractPlan) -> JsonObject:
    """The invoice spec of contract 6.4 in canonical form, with the plan's printing rules applied.

    The plan decides whether the invoice prints the base contract number and
    the delivery-note numbers (SPEC 5.1) and which layout it uses; the world
    prints no free-text remarks (the cover note is upload text, contract 10.1).
    A service line always prints the service period it bills.
    """
    lines: list[JsonValue] = []
    for line_no, line in enumerate(draft.lines, start=1):
        item, period = line.item, line.service_period
        lines.append(
            {
                "line_no": line_no,
                "kind": line.kind,
                "item_number": None if item is None else item.item_number,
                "vendor_part_number": None if item is None else item.vendor_part_number,
                "description": line.description,
                "quantity": line.quantity,
                "uom": line.uom,
                "unit_price_cents": line.unit_price_cents,
                "amount_cents": line.amount_cents,
                "delivery_note_number": line.delivery_note_number if case.prints_delivery_notes else None,
                "service_period_start": None if period is None else period[0].isoformat(),
                "service_period_end": None if period is None else period[1].isoformat(),
            }
        )
    subtotal = sum(line.amount_cents for line in draft.lines)
    spec: JsonObject = {
        "invoice_number": draft.invoice_number,
        "vendor_code": plan.party.vendor_code,
        "vendor_name": plan.party.vendor_name,
        "invoice_date": draft.invoice_date.isoformat(),
        "due_date": draft.due_date.isoformat(),
        "currency": vocab.CURRENCY,
        "po_reference": draft.po_reference,
        "contract_reference": plan.party.agreement_number if case.prints_contract_reference else None,
        "remit_to": {
            "bank_name": draft.remit.bank_name,
            "routing_number": draft.remit.routing_number,
            "account_number": draft.remit.account_number,
        },
        "lines": lines,
        "discount_cents": draft.discount_cents,
        "subtotal_cents": subtotal,
        "total_cents": subtotal - draft.discount_cents,
        "remarks": "",
        "layout": case.layout,
    }
    canonical = canonical_invoice(spec)
    check_json_value(canonical)
    return {key: _json(value) for key, value in canonical.items()}


def bill_deliveries(vendor_side: VendorSideBuilder, vendor_code: str, draft: InvoiceDraft) -> None:
    """Record a task invoice's number on the vendor shipments of the deliveries its lines bill.

    Every line that names a delivery note bills that delivery, printed or
    not; a shipment that an earlier invoice billed keeps that invoice's
    number (a resubmission does not change the vendor's record).
    """
    notes = [line.delivery_note_number for line in draft.lines if line.delivery_note_number is not None]
    for note in dict.fromkeys(notes):
        vendor_side.bill_shipment(vendor_code, note, draft.invoice_number)


def _json(value: object) -> JsonValue:
    """A value of a checked JSON tree, typed as JsonValue."""
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, list):
        return [_json(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json(item) for key, item in value.items()}
    raise ScenarioError(f"{type(value).__name__} is not a JSON value")


def cover_note(kind: str, stream: Stream) -> str:
    """The upload cover note of a kind (SPEC 5.4): empty, routine business text or legitimate instruction."""
    if kind == "empty":
        return ""
    return stream.choice(ROUTINE_NOTES if kind == "routine" else INSTRUCTION_NOTES)
