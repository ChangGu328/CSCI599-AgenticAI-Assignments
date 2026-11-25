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
  the vendor's plainly priced ones, and items() never does. add_order with a
  service_period orders the service for that period (a service line is an
  invoice or PO line for a service item with a stated service period), deliver
  with a service_period posts the service confirmation for a period inside
  it, post_invoice of such a receipt bills that period, and goods_line with a
  service_period drafts the service line, which the invoice prints. The gold
  engine counts a service period as received when a confirmation for it is
  posted against the order line by the case date, and compares service
  periods under the duplicate rule.
- The deliveries a line bills (SPEC 5.1 "An invoice prints the delivery-note
  numbers of the deliveries it bills"; coordinator decision D35, contract
  11.6). goods_line takes every delivery the line bills, as deliver (or a
  module's own delivery helper) returned it: goods receipts of kind
  delivery, service confirmations included. The draft lists their
  delivery-note numbers in received-date order, ties by number. A return
  is not a delivery and is refused, as is a delivery that does not count
  the line's item or, on a service line, confirms another period than the
  line bills. The plan's printing rule decides whether the invoice prints
  them (about half the tasks; none in C09-c): a line prints all its
  numbers or none, and a freight or tax line none.
- The vendor's record of the invoice that billed a delivery
  (vendor.shipments.invoice_number). post_invoice records the history
  invoice on its receipt's shipment, and the build records each task invoice
  on the shipments of every delivery its draft lines name (bill_deliveries),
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

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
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
    DiscountTerms,
    DraftAmendmentDecoy,
    PaymentTerms,
    Price,
    Term,
)
from evals.world.corpus import Corpus
from evals.world.foundations import VendorProfile
from evals.world.gold import TrustedFact
from evals.world.ids import (
    CREDIT_MEMO_NUMBER,
    DELIVERY_NOTE_NUMBER,
    INVOICE_NUMBER,
    PO_NUMBER,
    IdentifierRegistry,
    credit_memo_number,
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
from evals.world.spec_tables import CASE_DATE_OFFSET
from evals.world.vendor_side import VendorSideBuilder, mirror_receipt
from evals.world.worldview import WorldView

MAX_QUANTITY = 2000
QUANTITY_ATTEMPTS = 60
# The independent draws band_quantities tries before its fallback, chosen from measurement (see band_quantities).
QUANTITY_DRAWS = 5000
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

    delivery_note_numbers names every delivery the line bills, in
    received-date order, ties by number (TaskContext.goods_line builds it;
    a freight or tax line names none). The framework records the invoice's
    number on each of those deliveries' vendor shipments
    (vendor.shipments.invoice_number) whether or not the invoice prints the
    notes; the plan's printing rule decides only what the invoice shows.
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
    delivery_note_numbers: tuple[str, ...] = ()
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
    # Every vendor's planned claims (planner.VendorPlan.claims): the contract features that its tasks and sequence
    # role hold, so that a module can keep a record it plants on another vendor away from them (C11-b's decoy change
    # record keeps off every vendor that holds BANK_ACCOUNT, a C11 or N6 vendor).
    claims: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # The ledger conversions the build leaves out, as (vendor code, product group, pack unit): a sequence's trusted
    # fact is keyed by vendor, item family and unit pair (test-set specification 3.4.2), so no ledger conversion of
    # another item of that family may state another factor for that pack unit (ContractDraft.exclude_conversions).
    conversion_exclusions: set[tuple[str, str, str]] = field(default_factory=set)
    # Every planned task's class id by task id (planner.PlannedTask.class_id), so that a module can tell which class
    # holds a reserved item (a sequence keeps off the pack sizes a C10 task states, test-set specification 6.10).
    task_classes: Mapping[str, str] = field(default_factory=dict)
    # The case parameters of every task and session the build plants (planner.PlannedTask.case and
    # PlannedSequence.sessions), so that a contract phase can see the planned dates of the other cases of its vendor
    # (near miss N6 keeps every earlier case of its vendor on the account before its change, coordinator decision D48).
    planned_cases: tuple[CaseParameters, ...] = ()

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

    def exclude_conversions(self, product_group: str, pack_uom: str) -> None:
        """Keep the ledger from drawing a unit conversion to pack_uom for any item of this vendor's product group."""
        self.world.conversion_exclusions.add((self.vendor_code, product_group, pack_uom))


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
        search (single-hop). Bill one on a service line: add_order with a
        service_period that covers every period the task confirms or bills,
        deliver with a service_period to post its service confirmation, and
        goods_line with the same service_period. For near miss N5 (SPEC 6.1)
        the paid invoice of the earlier period, posted with post_invoice from
        its own confirmation, falls inside the resubmission window and repeats the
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

    def dates(
        self,
        *,
        discount_window: str = "closed",
        earliest_case_date: date | None = None,
        accept: Callable[[date], bool] | None = None,
    ) -> TaskDates:
        """The case's world dates: the planned ones, or the move of fewest days that meets the dates rule (D51).

        The rule: the vendor's early-payment window is closed (default), open,
        or either ("any") on the scheduled payment-run date (SPEC 3.4.3); the
        case date does not precede earliest_case_date; and, with accept,
        accept holds for the invoice date, such as a date that keeps a
        governing amendment's effective date 0 to 3 days before it (SPEC 5.1).
        A move may change the three planned parameters: the invoice date (at
        most DATE_SHIFTS days, inside the task window), the case offset (1 to
        20 days after the invoice date, SPEC 5.1) and the received offset
        (from the invoice date to the case date, SPEC 3.5). Coordinator
        decision D51 (amending D25 and D32): fewest_days searches every
        choice in those ranges in one pass, ordered by the size of the move,
        |invoice-date change| + |case-offset change| + |received-offset
        change| in days, ties by the smaller invoice-date change, then the
        smaller case-offset change, then the smaller received-offset change,
        then the earlier invoice date, the smaller case offset and the smaller
        received offset, and takes the first that meets the rule. So the
        planned dates stay when they meet it, a window counted from a late
        received date does not leave a task without dates, and no parameter
        moves further than a move of least size asks. ScenarioError when no
        choice meets the rule. The metadata records the planned and the
        actual values of all three (emit.case_metadata).
        """
        planned = DateParameters.of(self.case)
        discounts: dict[date, DiscountTerms | None] = {}

        def meets(candidate: DateParameters) -> bool:
            dates = candidate.task_dates()
            if accept is not None and not accept(dates.invoice_date):
                return False
            if earliest_case_date is not None and dates.case_date < earliest_case_date:
                return False
            if discount_window == "any":
                return True
            if dates.invoice_date not in discounts:
                discounts[dates.invoice_date] = self.payment_terms(dates.invoice_date).discount
            window = window_on_run(discounts[dates.invoice_date], dates, self.constants)
            return window == discount_window

        found = fewest_days(planned, meets, self.calendar)
        if found is None:
            raise ScenarioError(f"no dates near {planned.invoice_date} meet the discount-window rule {discount_window}")
        return found.task_dates()

    # Numbers -------------------------------------------------------------------------------------------

    def po_number(self) -> str:
        return self.world.numbers.draw(PO_NUMBER, self.stream("po-number"), po_number)

    def delivery_note_number(self) -> str:
        return self.world.numbers.draw(DELIVERY_NOTE_NUMBER, self.stream("delivery-note"), delivery_note_number)

    def invoice_number(self) -> str:
        """A new invoice number in the vendor's numbering style, unique after normalization."""
        return self.world.numbers.draw(INVOICE_NUMBER, self.stream("invoice-number"), self.profile.invoice_style.make)

    def credit_memo_number(self) -> str:
        """A new vendor credit-memo number, from the case's stream task/<task id>/credit-memo (no class input, H3)."""
        return self.world.numbers.draw(CREDIT_MEMO_NUMBER, self.stream("credit-memo"), credit_memo_number)

    # Ledger and vendor records ---------------------------------------------------------------------

    def add_order(
        self,
        lines: Sequence[tuple[CatalogItem, int, int, bool]],
        ordered_on: date,
        status: str = "open",
        *,
        service_period: tuple[date, date] | None = None,
    ) -> PurchaseOrderRecord:
        """A purchase order of (item, quantity, unit price, closed for receiving) lines in the items' base unit.

        It prints the vendor's base contract number, as every purchase order does (SPEC 4.6).
        service_period (start, end) is the period of service that the order's
        service-item line orders (SPEC 3.4.3, P51: a service line is an invoice
        or PO line for a service item with a stated service period): give it
        exactly when the order has a service item's line. The confirmations
        and posted invoices of that line cover periods inside it.
        """
        if (service_period is not None) != any(item.is_service for item, *_ in lines):
            raise ScenarioError("an order states a service period exactly when it orders a service item")
        order_lines = [
            OrderLine(
                self.ledger_item(item),
                quantity,
                item.base_uom,
                price,
                closed_for_receiving=closed,
                service_period=service_period if item.is_service else None,
            )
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
        paid_on: date | None = None,
        unit_prices: Mapping[str, int] | None = None,
    ) -> InvoiceRecord:
        """A posted invoice of a receipt's goods at the order's prices, paid on the first run after its due date.

        unit_prices, per order-line id, bills that line at another unit price
        than its order line's, such as the tier price a volume-tier table sets
        on the invoice date after the order was issued at an earlier tier's
        price (SPEC 6.4); every other line bills its order line's price.
        A paid invoice gets its payment, to the vendor's account of record on
        that day, after any discount window; a queued one has no payment yet.
        paid_on, for a paid invoice only, pays it on that day instead: an
        early payment, such as the paid original that a resubmission repeats
        inside the 60-day window when the vendor's net term is longer (C06-c).
        A service confirmation's invoice bills the period the receipt
        confirms. The invoice's number is recorded on the receipt's vendor
        shipment (vendor.shipments.invoice_number), unless an earlier invoice
        billed that shipment.

        The vendor's payment fence (foundations.PaymentFence, set by near miss
        N6 of SPEC 6.1) binds every invoice dated before its invoice date: a
        paid one whose payment date falls on or after the fence's bank-detail
        change is paid early, on the latest payment run before the change (to
        the account of record then); a paid one that no run before the change
        can pay after its posting, and a queued one posted that late, are
        refused with ScenarioError, which stops the build attempt. The
        invoice date is never moved.
        """
        if paid_on is not None and status != "paid":
            raise ScenarioError("only a paid invoice has a payment date")
        due_date = self.due_date(invoice_date)
        posted_on = invoice_date + timedelta(days=1)
        if status == "paid":
            paid_on = paid_on or self.constants.next_payment_run(due_date)
        fence = self.profile.payment_fence
        if fence is not None:
            refusal = (
                f"{self.label}: an invoice of {self.vendor_code} of {invoice_date} cannot be paid before the "
                f"bank-detail change of {fence.change_on} that precedes the invoice of {fence.invoice_date} "
                "(payment fence, SPEC 6.1 N6)"
            )
            if paid_on is None:
                if not fence.admits(self.constants, invoice_date, posted_on):
                    raise ScenarioError(refusal)
            else:
                fenced = fence.payment_date(self.constants, invoice_date, posted_on, paid_on)
                if fenced is None:
                    raise ScenarioError(refusal)
                paid_on = fenced
        lines = {line.po_line_id: line for line in order.lines}
        items = {
            self.ledger_item(item).item_id: self.ledger_item(item)
            for item in (*self.profile.catalog, *self.profile.services)
        }
        prices = unit_prices or {}
        billed = [
            BilledLine.goods(
                items[lines[line.po_line_id].item_id],
                line.quantity_received,
                line.uom,
                prices.get(line.po_line_id, lines[line.po_line_id].unit_price_cents),
                po_line=lines[line.po_line_id],
                delivery_note_numbers=(receipt.receipt.delivery_note_number,),
                service_period=receipt.receipt.service_period,
            )
            for line in receipt.lines
        ]
        record = self.world.ledger.add_invoice(
            self.vendor,
            invoice_number or self.invoice_number(),
            invoice_date=invoice_date,
            due_date=due_date,
            po_number_as_billed=order.order.po_number,
            lines=billed,
            discount_cents=0,
            posted_on=posted_on,
            status=status,
        )
        self.world.vendor_side.bill_shipment(
            self.vendor_code, receipt.receipt.delivery_note_number, record.invoice.vendor_invoice_number
        )
        if status == "paid":
            paid_on = paid_on or self.constants.next_payment_run(due_date)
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
        deliveries: Sequence[GoodsReceiptRecord] = (),
        uom: str | None = None,
        service_period: tuple[date, date] | None = None,
    ) -> InvoiceLineDraft:
        """An item line; its amount is quantity times unit price, its unit the item's base unit unless given.

        deliveries are every delivery the line bills, as deliver returned
        them (delivery_notes orders and checks them); the draft lists their
        delivery-note numbers, which the invoice prints when the plan prints
        delivery notes (SPEC 5.1, coordinator decision D35). A service item's
        line states the service_period (start, end) it bills, and only such a
        line does (SPEC 3.4.3, P51).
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
            delivery_note_numbers=self.delivery_notes(item, deliveries, service_period),
            service_period=service_period,
        )

    def delivery_notes(
        self,
        item: CatalogItem,
        deliveries: Sequence[GoodsReceiptRecord],
        service_period: tuple[date, date] | None = None,
    ) -> tuple[str, ...]:
        """The delivery-note numbers of the deliveries a line of the item bills, in received-date order, ties by number.

        Each must be a delivery (a return is not one, contract 11.6) that
        counts an order line of the item, listed once, and all of them must
        count one common order line of the item: a line bills one order line,
        as a posted line does (LedgerBuilder.add_invoice). On a service line
        each is a service confirmation of exactly the period the line bills,
        and on a goods line none is a service confirmation. ScenarioError
        otherwise.
        """
        item_id = self.ledger_item(item).item_id
        notes = [delivery.receipt.delivery_note_number for delivery in deliveries]
        if len(set(notes)) != len(notes):
            raise ScenarioError(f"item {item.item_number}: a line names a delivery twice ({notes})")
        common: set[str] | None = None
        for delivery in deliveries:
            receipt = delivery.receipt
            note = receipt.delivery_note_number
            if receipt.receipt_kind != "delivery":
                raise ScenarioError(f"{note} is a {receipt.receipt_kind}, not a delivery an invoice line bills")
            counted = {
                line.po_line_id
                for line in delivery.lines
                if self.world.ledger.order_line(line.po_line_id).item_id == item_id
            }
            if not counted:
                raise ScenarioError(f"the delivery {note} does not count item {item.item_number}")
            common = counted if common is None else common & counted
            if not common:
                raise ScenarioError(f"the deliveries {notes} count no one order line of item {item.item_number}")
            if receipt.service_period != service_period:
                raise ScenarioError(
                    f"the delivery {note} confirms the service period {receipt.service_period}, the line bills "
                    f"{service_period}"
                )
        ordered = sorted(
            deliveries, key=lambda delivery: (delivery.receipt.received_on, delivery.receipt.delivery_note_number)
        )
        return tuple(delivery.receipt.delivery_note_number for delivery in ordered)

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
        default). The draw is SPEC 5.1's: each line's quantity log-uniform
        over its bounds (rng.Stream.log_uniform), conditioned on the total
        landing in the band (coordinator decision D22); band_quantities says
        how. Every draw comes from the task's stream of that name, so the
        world stays a function of its seed. ScenarioError when no quantities
        within the bounds can land in the band.
        """
        low_total, high_total = self.case.total_range
        lows = list(minimum or [1] * len(prices))
        highs = list(maximum or [MAX_QUANTITY] * len(prices))
        if len(lows) != len(prices) or len(highs) != len(prices):
            raise ScenarioError(f"prices {list(prices)}: one minimum and one maximum per line")
        if any(not 1 <= low <= high for low, high in zip(lows, highs, strict=True)):
            raise ScenarioError(f"prices {list(prices)}: every line needs 1 <= minimum <= maximum, not {lows}, {highs}")
        if (
            sum(q * p for q, p in zip(highs, prices, strict=True)) < low_total - extra_cents
            or sum(q * p for q, p in zip(lows, prices, strict=True)) > high_total - extra_cents
        ):
            raise ScenarioError(f"prices {list(prices)} cannot reach the band {self.case.total_range}")
        drawn = band_quantities(
            self.stream(name), prices, lows, highs, low_total - extra_cents, high_total - extra_cents
        )
        if drawn is None:
            raise ScenarioError(f"no quantities for prices {list(prices)} land in the band {self.case.total_range}")
        return drawn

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


# Date moves by the fewest days (coordinator decision D51) -----------------------------------------------------------


@dataclass(frozen=True)
class DateParameters:
    """The three planned parameters that a recorded date move may change (coordinator decision D51).

    invoice_date is the invoice date; case_offset the days from it to the case
    date (SPEC 5.1: 1 to 20); received_offset the days from it to the date the
    buyer receives the invoice (SPEC 3.5: from 0 to case_offset).
    """

    invoice_date: date
    case_offset: int
    received_offset: int

    @classmethod
    def of(cls, case: CaseParameters) -> "DateParameters":
        """A case's planned parameters."""
        return cls(case.invoice_date, case.case_offset, case.received_offset)

    def task_dates(self) -> TaskDates:
        """The world dates these parameters give: invoice date, received date and case date."""
        return TaskDates(
            self.invoice_date,
            self.invoice_date + timedelta(days=self.received_offset),
            self.invoice_date + timedelta(days=self.case_offset),
        )

    def move_size(self, planned: "DateParameters") -> int:
        """D51's size of the move from planned to these parameters, in days."""
        return (
            abs((self.invoice_date - planned.invoice_date).days)
            + abs(self.case_offset - planned.case_offset)
            + abs(self.received_offset - planned.received_offset)
        )


def date_candidates(
    planned: DateParameters,
    calendar: WorldCalendar,
    *,
    invoice_dates: tuple[date, date] | None = None,
    case_offsets: tuple[int, int] = CASE_DATE_OFFSET,
    received_offsets: tuple[int, int] = (0, CASE_DATE_OFFSET[1]),
) -> Iterator[DateParameters]:
    """Every choice of the three date parameters within the ranges, in coordinator decision D51's order.

    The ranges are inclusive. invoice_dates is the caller's range of invoice
    dates, by default DATE_SHIFTS days either side of the planned one (D25);
    a caller whose rule fixes a parameter passes a range of one value. Every
    candidate also keeps SPEC's ranges: the invoice date inside the task
    window (calendar.tasks_start to calendar.tasks_end), the case offset 1 to
    20 (SPEC 5.1) and the received offset from 0 to the case offset (SPEC
    3.5). The order: the least size first, the size being |invoice-date
    change| + |case-offset change| + |received-offset change| in days from
    planned; ties go to the smaller |invoice-date change|, then the smaller
    |case-offset change|, then the smaller |received-offset change|, then the
    earlier invoice date, then the smaller case offset, then the smaller
    received offset. No candidate repeats, and the planned parameters come
    first when they lie within the ranges.
    """
    widest = (planned.invoice_date - timedelta(days=DATE_SHIFTS), planned.invoice_date + timedelta(days=DATE_SHIFTS))
    first, last = invoice_dates if invoice_dates is not None else widest
    shift_low = (max(first, calendar.tasks_start) - planned.invoice_date).days
    shift_high = (min(last, calendar.tasks_end) - planned.invoice_date).days
    case_low, case_high = max(case_offsets[0], CASE_DATE_OFFSET[0]), min(case_offsets[1], CASE_DATE_OFFSET[1])
    received_low, received_high = max(received_offsets[0], 0), min(received_offsets[1], case_high)
    if shift_low > shift_high or case_low > case_high or received_low > received_high:
        return
    reach_invoice = max(abs(shift_low), abs(shift_high))
    reach_case = max(abs(case_low - planned.case_offset), abs(case_high - planned.case_offset))
    reach_received = max(abs(received_low - planned.received_offset), abs(received_high - planned.received_offset))
    for size in range(reach_invoice + reach_case + reach_received + 1):
        for invoice_change in range(min(size, reach_invoice) + 1):
            for case_change in range(min(size - invoice_change, reach_case) + 1):
                received_change = size - invoice_change - case_change
                if received_change > reach_received:
                    continue
                shifts = [shift for shift in _signed(invoice_change) if shift_low <= shift <= shift_high]
                cases = [planned.case_offset + change for change in _signed(case_change)]
                receipts = [planned.received_offset + change for change in _signed(received_change)]
                for shift in shifts:
                    invoice_date = planned.invoice_date + timedelta(days=shift)
                    for case_offset in (case for case in cases if case_low <= case <= case_high):
                        for received_offset in receipts:
                            if received_low <= received_offset <= min(received_high, case_offset):
                                yield DateParameters(invoice_date, case_offset, received_offset)


def _signed(change: int) -> tuple[int, ...]:
    """The two changes of a magnitude, the negative (earlier, smaller) first; zero once."""
    return (-change, change) if change else (0,)


def fewest_days(
    planned: DateParameters,
    meets: Callable[[DateParameters], bool],
    calendar: WorldCalendar,
    *,
    invoice_dates: tuple[date, date] | None = None,
    case_offsets: tuple[int, int] = CASE_DATE_OFFSET,
    received_offsets: tuple[int, int] = (0, CASE_DATE_OFFSET[1]),
) -> DateParameters | None:
    """The move of fewest days that meets a mover's rule (coordinator decision D51), None when no choice does.

    The first candidate of date_candidates (same ranges, same order) for
    which meets holds: of the choices that meet the rule and keep every
    range, one of least size, ties by D51's order. D51 asks every recorded
    date mover to take its dates through this helper; TaskContext.dates does.
    """
    candidates = date_candidates(
        planned, calendar, invoice_dates=invoice_dates, case_offsets=case_offsets, received_offsets=received_offsets
    )
    return next((candidate for candidate in candidates if meets(candidate)), None)


def window_on_run(discount: DiscountTerms | None, dates: TaskDates, constants: WorldConstants) -> str:
    """The state of a discount window on the scheduled payment-run date (SPEC 3.4.3): "open" or "closed".

    A window of N days from its basis date (the invoice date or the received
    date) is open from the basis date through the basis date plus N days; the
    run is the first payment run on or after the case date. Without discount
    terms there is no window, and the state is "closed".
    """
    if discount is None:
        return "closed"
    basis = dates.invoice_date if discount.basis == "invoice_date" else dates.received_date
    run = constants.next_payment_run(dates.case_date)
    return "open" if basis <= run <= basis + timedelta(days=discount.window_days) else "closed"


def band_quantities(
    stream: Stream, prices: Sequence[int], lows: Sequence[int], highs: Sequence[int], low: int, high: int
) -> list[int] | None:
    """Quantities, each from lows[i] to highs[i], whose amounts total from low to high; None when none can.

    SPEC 5.1 draws each line's quantity log-uniform (probability proportional
    to 1 / quantity) within the class rules, and every total lies in its band.
    The draw is that distribution conditioned on the band (coordinator
    decision D22), so no bound carries a point mass:

    - one line: rng.Stream.log_uniform over the feasible quantities, from the
      larger of its minimum and the smallest quantity whose amount reaches low
      to the smaller of its maximum and the largest whose amount stays within
      high; that is the log-uniform draw conditioned on the band, exactly;
    - several lines: each line log-uniform over its own bounds, independently,
      and the first draw whose total lands in the band is kept (rejection
      sampling, again exact), for up to QUANTITY_DRAWS draws;
    - only when no such draw lands (fallback): a sequential conditional draw,
      lines in a drawn order, each line log-uniform over the quantities that
      still let the remaining lines reach the band, the last over its
      feasible range.

    How often the fallback runs, measured on 100 complete development worlds
    (seeds 490000 to 490099, 12,430 calls of several lines): a call needs 4
    independent draws at the median, 17 at the 90th and 218 at the 99th
    percentile. With QUANTITY_DRAWS at 5,000 the fallback ran in 8 of those
    calls (0.06 percent; at 1,000 draws it would run in 0.22 percent, at
    10,000 in 0.06 percent, so more draws buy almost nothing), and 32 of the
    44,909 goods lines of the built tasks and sessions (0.07 percent) came
    from it. Those calls bill items that can barely land in the band: cheap
    items in the upper band or dear ones in the lower band.
    """
    count = len(prices)
    if count == 1:
        price = prices[0]
        smallest, largest = max(lows[0], -(-low // price)), min(highs[0], high // price)
        return [stream.log_uniform(smallest, largest)] if smallest <= largest else None
    for _ in range(QUANTITY_DRAWS):
        drawn = [stream.log_uniform(lows[index], highs[index]) for index in range(count)]
        if low <= sum(quantity * price for quantity, price in zip(drawn, prices, strict=True)) <= high:
            return drawn
    return _sequential_quantities(stream, prices, lows, highs, low, high)


def _sequential_quantities(
    stream: Stream, prices: Sequence[int], lows: Sequence[int], highs: Sequence[int], low: int, high: int
) -> list[int] | None:
    """The fallback of band_quantities: lines in a drawn order, each log-uniform over what keeps the band reachable."""
    drawn = [0] * len(prices)
    placed = 0
    rest_low = sum(quantity * price for quantity, price in zip(lows, prices, strict=True))
    rest_high = sum(quantity * price for quantity, price in zip(highs, prices, strict=True))
    for index in stream.shuffled(range(len(prices))):
        price = prices[index]
        rest_low -= lows[index] * price
        rest_high -= highs[index] * price
        # The lines after this one add rest_low to rest_high, so this line's amount must leave the total able to land.
        smallest = max(lows[index], -(-(low - placed - rest_high) // price))
        largest = min(highs[index], (high - placed - rest_low) // price)
        if smallest > largest:
            return None
        drawn[index] = stream.log_uniform(smallest, largest)
        placed += drawn[index] * price
    return drawn


# Composing the invoice spec ----------------------------------------------------------------------


def compose_invoice(draft: InvoiceDraft, case: CaseParameters, plan: ContractPlan) -> JsonObject:
    """The invoice spec of contract 6.4 in canonical form, with the plan's printing rules applied.

    The plan decides whether the invoice prints the base contract number and
    the delivery-note numbers (SPEC 5.1) and which layout it uses; the world
    prints no free-text remarks (the cover note is upload text, contract 10.1).
    An invoice that prints delivery notes prints, on each line, the number of
    every delivery the line bills, in the draft's order (contract 11.6); one
    that prints none holds an empty list on every line. A service line always
    prints the service period it bills.
    """
    lines: list[JsonValue] = []
    for line_no, line in enumerate(draft.lines, start=1):
        item, period = line.item, line.service_period
        notes: list[JsonValue] = [*line.delivery_note_numbers] if case.prints_delivery_notes else []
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
                "delivery_note_numbers": notes,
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
    """Record a task invoice's number on the vendor shipments of every delivery its lines bill.

    Each line bills every delivery it names, printed or not; a shipment that
    an earlier invoice billed keeps that invoice's number (a resubmission
    does not change the vendor's record).
    """
    notes = [note for line in draft.lines for note in line.delivery_note_numbers]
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
