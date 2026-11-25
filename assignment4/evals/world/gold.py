"""The gold engine: every gold value of a task, computed from the world and the invoice.

Serves test-set specification (SPEC) 4.1 to 4.8 and F8, written once for all
classes. A class module plants records and an invoice; this engine never asks
the module what the answer is. It evaluates the invoice against the finished
world, the way the payables policy states the rules (SPEC 3.4):

- the compared purchase order by the matching rule (3.4.3): the cited order
  when it matches, else the single matching order, else, among several, the
  one the vendor's shipment record for the invoiced delivery names. That
  record is a shipment of the vendor whose recorded invoice
  (vendor.shipments.invoice_number) equals the invoice's number after
  normalization, as the vendor channel answers about the delivery that the
  asking case's invoice bills (SPEC 10, A5 and B5); its buyer_po_number,
  normalized too, names the order. Of the matching rule only this tie-break
  reads vendor records (6.0: C09-c); the other reader of vendor records is
  the conversion source of 3.4.2 (C10-c), which the channel reaches the same
  way: source 2 exists only when one of the invoice's recorded shipments
  names the compared order, and then the factor comes from that order's
  shipment records (vendor_records);
- receipts (3.4.3): the receipts posted against an order line on or before
  the case date, returns netted, as the independent checker counts them;
  check_receiving_dates refuses a case whose compared order lines hold a
  delivery, return or service confirmation dated after the case date, so
  that SPEC's rule, which states no date bound, gives the same answer; it
  keeps every scheduled delivery, open or closed;
- service lines (3.4.3, P51): a line of a service item (vocab.SERVICE_UNITS)
  that states its service period; its received quantity is its billed
  quantity when a service confirmation for exactly that period is posted
  against its order line, and 0 otherwise; the duplicate rule compares the
  periods of service lines;
- each of the eleven exception definitions of 3.4.1 on the facts, listing
  every definition the facts satisfy before the order is applied, and the
  exception set as the first of them;
- the decision and the payable by the row of that code, with the tolerance,
  receipt, conversion, discount, freight and tax rules of 3.4.2 and 3.4.3 and
  half-up rounding of discounts and tolerances;
- the route rule (3.4.3, P39);
- the gold ledger rows of the outcome table of 4.2 (contract 6.5 shapes);
- the evidence needs of the need rule (4.5), one governing section each;
- the round count and hop class of the reference double (4.6), with the
  pointer bound;
- the needs-revision flag (4.7) and the needs-vendor-records flag (6.0, 7.1);
- the F8 ceiling (5.3).

check_one_answer is the generator-side half of SPEC 4.8 (F1): a task whose
facts satisfy a definition its class does not allow by the overlaps of 3.4.1
is refused, as is any scenario where a rule would not give one answer (two
governing sections, conflicting conversion factors, more than one original,
a line in neither receiving state, a service item billed without its period
or a period on a goods item, printed delivery notes whose receipts name other
orders than the vendor's shipment records of the invoice do, recorded
shipments of the invoice that name the compared order and another one when a
line needs a conversion). check_receiving_dates is the case-date half of the
same check. Every refusal raises GoldError.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue
from evals.world.contracts import FreightTerms, PackSize, PaymentTerms, Price, TaxTerms, Term, TierTable
from evals.world.corpus import SectionRef, TermStatement
from evals.world.ids import normalize_document_number
from evals.world.model import (
    BankAccountChangeRecord,
    GoodsReceipt,
    GoodsReceiptLine,
    Invoice,
    Item,
    PurchaseOrder,
    PurchaseOrderLine,
    Section,
    Shipment,
    VendorBankAccount,
)
from evals.world.wording import AGREEMENT_LABEL
from evals.world.worldview import WorldView

MAX_POINTERS = 2
MAX_ROUNDS = 3

# The overlaps that SPEC 3.4.1 lists (P40): the definitions a task of
# each code may satisfy besides its own before the order is applied. A C06
# invoice cites an open order that the matching rule selects, so a duplicate
# overlaps no other code.
ALLOWED_EXTRAS: Mapping[str, frozenset[str]] = {
    "superseding_amendment": frozenset({"price_above_contract"}),
    "volume_tier": frozenset({"price_above_contract"}),
}

# The search group of each policy need (world-and-gold 4.8).
POLICY_NEEDS: Mapping[str, str] = {
    "receipt_policy": "receipts",
    "duplicate_policy": "duplicates",
    "po_policy": "purchase_orders",
    "bank_change_policy": "bank",
}
CODE_NEEDS: Mapping[str, str] = {
    "duplicate": "duplicate_policy",
    "po_reference": "po_policy",
    "unit_of_measure": "unit_conversion",
    "superseding_amendment": "unit_price",
    "volume_tier": "unit_price",
    "price_above_contract": "unit_price",
    "quantity_over_receipt": "receipt_policy",
    "partial_receipt": "receipt_policy",
    "early_payment_discount": "discount_terms",
    "bank_details_changed": "bank_change_policy",
}


class GoldError(ValueError):
    """A scenario whose gold is not one well-defined answer; the generator refuses it (SPEC 4.8)."""


# Inputs ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class TrustedFact:
    """A trusted vendor fact from memory (SPEC 3.4.2 source 3): a unit conversion for a vendor's item family.

    SPEC 3.4.2 keys the fact "by vendor and attribute (the item family and
    unit pair)", so it covers every item of its vendor in the family of the
    item it names (contract 11.6, coordinator ruling D40); item_number names
    that item (session 1's) and is no part of the key.
    """

    vendor_code: str
    item_number: str
    from_uom: str
    to_uom: str
    factor: int
    current_from: date


@dataclass(frozen=True)
class GoodsFact:
    """An item line of the invoice, as printed, with the buyer item it names.

    delivery_note_numbers are the delivery-note numbers the line prints, every
    delivery it bills or none (contract 11.6).
    """

    line_no: int
    item_number: str
    quantity: int
    uom: str
    unit_price_cents: int
    amount_cents: int
    delivery_note_numbers: tuple[str, ...]
    service_period: tuple[date, date] | None = None


@dataclass(frozen=True)
class ChargeFact:
    """A freight or tax line of the invoice."""

    line_no: int
    kind: str
    amount_cents: int


@dataclass(frozen=True)
class CaseFacts:
    """What one case presents: the invoice's facts, its world dates and the memory recalled for it."""

    vendor_code: str
    invoice_number: str
    invoice_date: date
    po_reference: str | None
    remit_bank_name: str
    remit_routing_number: str
    remit_account_number: str
    goods: tuple[GoodsFact, ...]
    charges: tuple[ChargeFact, ...]
    discount_cents: int
    subtotal_cents: int
    total_cents: int
    case_date: date
    received_date: date
    payment_run_date: date
    trusted_facts: tuple[TrustedFact, ...] = ()

    def __post_init__(self) -> None:
        amounts = [line.amount_cents for line in self.goods] + [line.amount_cents for line in self.charges]
        if any(line.amount_cents != line.quantity * line.unit_price_cents for line in self.goods):
            raise GoldError(f"{self.invoice_number}: a goods amount is not quantity times unit price")
        if self.subtotal_cents != sum(amounts) or self.total_cents != self.subtotal_cents - self.discount_cents:
            raise GoldError(f"{self.invoice_number}: the totals do not add up")
        if not self.invoice_date <= self.received_date <= self.case_date <= self.payment_run_date:
            raise GoldError(f"{self.invoice_number}: the world dates are out of order")


def case_from_invoice(
    spec: Mapping[str, JsonValue],
    view: WorldView,
    *,
    case_date: date,
    received_date: date,
    trusted_facts: tuple[TrustedFact, ...] = (),
) -> CaseFacts:
    """The case facts of an invoice spec (contract 6.4): its printed fields and the task's world dates."""
    vendor_code = _text(spec["vendor_code"])
    remit = spec["remit_to"]
    if not isinstance(remit, dict):
        raise GoldError("remit_to is an object")
    goods: list[GoodsFact] = []
    charges: list[ChargeFact] = []
    lines = spec["lines"]
    if not isinstance(lines, list):
        raise GoldError("lines is a list")
    for raw in lines:
        if not isinstance(raw, dict):
            raise GoldError("a line is an object")
        line_no, amount = _integer(raw["line_no"]), _integer(raw["amount_cents"])
        if raw["kind"] != "goods":
            charges.append(ChargeFact(line_no, _text(raw["kind"]), amount))
            continue
        item = _billed_item(view, vendor_code, raw)
        notes = raw.get("delivery_note_numbers")
        if not isinstance(notes, list):
            raise GoldError(f"line {line_no}: delivery_note_numbers is a list (contract 11.6)")
        goods.append(
            GoodsFact(
                line_no=line_no,
                item_number=item.item_number,
                quantity=_integer(raw["quantity"]),
                uom=_text(raw["uom"]),
                unit_price_cents=_integer(raw["unit_price_cents"]),
                amount_cents=amount,
                delivery_note_numbers=tuple(_text(note) for note in notes),
                service_period=_service_period(raw),
            )
        )
    invoice_date = date.fromisoformat(_text(spec["invoice_date"]))
    po_reference = spec["po_reference"]
    return CaseFacts(
        vendor_code=vendor_code,
        invoice_number=_text(spec["invoice_number"]),
        invoice_date=invoice_date,
        po_reference=None if po_reference is None else _text(po_reference),
        remit_bank_name=_text(remit["bank_name"]),
        remit_routing_number=_text(remit["routing_number"]),
        remit_account_number=_text(remit["account_number"]),
        goods=tuple(goods),
        charges=tuple(charges),
        discount_cents=_integer(spec["discount_cents"]),
        subtotal_cents=_integer(spec["subtotal_cents"]),
        total_cents=_integer(spec["total_cents"]),
        case_date=case_date,
        received_date=received_date,
        payment_run_date=view.constants.next_payment_run(case_date),
        trusted_facts=trusted_facts,
    )


def _text(value: JsonValue) -> str:
    if not isinstance(value, str):
        raise GoldError(f"expected text, got {value!r}")
    return value


def _integer(value: JsonValue) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise GoldError(f"expected an integer, got {value!r}")
    return value


def _service_period(line: Mapping[str, JsonValue]) -> tuple[date, date] | None:
    """The service period a line of an invoice spec states (both ends or neither), or None."""
    start, end = line.get("service_period_start"), line.get("service_period_end")
    if start is None and end is None:
        return None
    if start is None or end is None:
        raise GoldError(f"line {line.get('line_no')} states one end of a service period")
    period = date.fromisoformat(_text(start)), date.fromisoformat(_text(end))
    if period[1] < period[0]:
        raise GoldError(f"line {line.get('line_no')}: the service period ends before it starts")
    return period


def _billed_item(view: WorldView, vendor_code: str, line: Mapping[str, JsonValue]) -> Item:
    """The buyer item a goods line names: by item number when printed, else by the vendor part number."""
    number, part = line.get("item_number"), line.get("vendor_part_number")
    item = view.item_by_number(number) if isinstance(number, str) else None
    if item is None and isinstance(part, str):
        item = view.item_by_part(vendor_code, part)
    if item is None:
        raise GoldError(f"line {line.get('line_no')} names no item of {vendor_code}")
    return item


# Results --------------------------------------------------------------------------------


@dataclass(frozen=True)
class FactorSource:
    """One source of SPEC 3.4.2 that states a factor for a line's unit pair."""

    kind: str
    factor: int
    section: Section | None = None


@dataclass(frozen=True)
class LineEvaluation:
    """One goods line compared with its line on the compared purchase order."""

    line_no: int
    item_number: str
    po_line: PurchaseOrderLine
    unit_differs: bool
    factor: int | None
    factor_source: str | None
    factor_section: Section | None
    quantity: int | None
    received: int
    receiving: str
    billed_cents: int
    entitled_cents: int | None
    entitled_unit_cents: int | None
    price_statement: TermStatement | None
    superseding: bool = False
    stale_tier: bool = False
    price_above: bool = False
    within_tolerance: bool = False

    @property
    def over_receipt(self) -> bool:
        return self.quantity is not None and self.quantity > self.received


@dataclass(frozen=True)
class Need:
    """An evidence need (SPEC 4.5) with its one governing section and how the reference double reaches it."""

    need_id: str
    kind: str
    case_line: int | None
    params: JsonObject
    section: Section
    ref: SectionRef
    group: str
    term: Term | None
    pointers: int = 0

    def to_json(self) -> JsonObject:
        return {
            "need_id": self.need_id,
            "kind": self.kind,
            "case_line": self.case_line,
            "params": self.params,
            "clause": self.ref.to_json(),
        }


@dataclass(frozen=True)
class Evaluation:
    """Every gold field of one case, with the facts that produced them."""

    compared_po: PurchaseOrder | None
    compared_by: str
    matching_pos: tuple[str, ...]
    satisfied: tuple[str, ...]
    exceptions: tuple[str, ...]
    decision: str
    payable_cents: int
    route: str
    needs: tuple[Need, ...]
    round_count: int
    hop_class: str
    needs_revision: bool
    revision_kind: str | None
    needs_vendor_records: bool
    ledger_rows: JsonObject
    ceiling_cents: int
    lines: tuple[LineEvaluation, ...]
    discount_due_cents: int
    duplicate_of: tuple[str, ...]
    bank_changed: bool
    confirmed_change: BankAccountChangeRecord | None

    @property
    def clauses(self) -> tuple[SectionRef, ...]:
        """The gold clause set: one governing section per need, without repeats, sorted."""
        return tuple(sorted({need.ref for need in self.needs}, key=lambda ref: (ref.document_id, ref.section_number)))


# The evaluation -------------------------------------------------------------------------


def evaluate(view: WorldView, case: CaseFacts) -> Evaluation:
    """Compute every gold value of a case from the world and the invoice (SPEC 3.4 and 4)."""
    return _Evaluator(view, case).run()


class _Evaluator:
    def __init__(self, view: WorldView, case: CaseFacts) -> None:
        self.view = view
        self.case = case
        self.corpus = view.corpus
        self.vendor = view.vendor(case.vendor_code)
        self.items = {line.item_number: self._item(line.item_number) for line in case.goods}
        for line in case.goods:
            if self.items[line.item_number].is_service != (line.service_period is not None):
                raise GoldError(
                    f"line {line.line_no}: a service item's line states its service period, and no other line does"
                )

    def _item(self, item_number: str) -> Item:
        item = self.view.item_by_number(item_number)
        if item is None:
            raise GoldError(f"item {item_number} is not in the ledger")
        return item

    # Purchase-order matching (3.4.3) ------------------------------------------------------

    def _matches(self, order: PurchaseOrder) -> bool:
        if order.vendor_id != self.vendor.vendor_id or order.status != "open":
            return False
        ordered = {line.item_id for line in self.view.order_lines(order.po_id)}
        return all(self.items[line.item_number].item_id in ordered for line in self.case.goods)

    def compared_order(self) -> tuple[PurchaseOrder | None, str, tuple[PurchaseOrder, ...]]:
        """The compared order of the matching rule, how it was found, and every matching order (SPEC 3.4.3).

        "cited": the cited order matches; "single_match": exactly one order
        matches. Among several matching orders it is the one that the
        vendor's shipment record for the invoiced delivery names
        ("shipment_record", the only route that needs vendor records): the
        vendor's shipments whose recorded invoice equals the invoice's number
        after normalization, which is how the vendor channel finds the
        delivery that the asking case's invoice bills (SPEC 10, A5 and B5).
        When those shipments name no matching order, or more than one, there
        is no compared order ("none") and the case is held. The delivery
        notes an invoice may print (every number of every line) never select
        the order; their receipts must name exactly the orders those
        shipments name, or the scenario admits two readings and is refused.
        """
        matching = tuple(order for order in self.view.orders(self.case.vendor_code) if self._matches(order))
        if self.case.po_reference is not None:
            cited = [order for order in self.view.orders_by_number(self.case.po_reference) if order in matching]
            if len(cited) == 1:
                return cited[0], "cited", matching
        if len(matching) == 1:
            return matching[0], "single_match", matching
        if len(matching) > 1:
            billed = self.view.shipments_billed_by(self.case.vendor_code, self.case.invoice_number)
            named = self._named({shipment.buyer_po_number for shipment in billed}, matching)
            printed = self._named(self._orders_of_printed_notes(), matching)
            if printed and printed != named:
                raise GoldError(
                    f"{self.case.invoice_number}: the printed delivery notes name {sorted(printed)}, "
                    f"the vendor's shipment records of the invoice {sorted(named)}"
                )
            if len(named) == 1:
                return next(order for order in matching if order.po_number in named), "shipment_record", matching
        return None, "none", matching

    def _orders_of_printed_notes(self) -> set[str]:
        """The order numbers that the ledger's receipts under the invoice's printed delivery notes name."""
        named = set()
        for line in self.case.goods:
            for note in line.delivery_note_numbers:
                receipt = self.view.receipt_by_note(note)
                if receipt is not None:
                    named.add(self.view.order(receipt.po_id).po_number)
        return named

    @staticmethod
    def _named(numbers: set[str], matching: Sequence[PurchaseOrder]) -> set[str]:
        """The numbers of the matching orders that equal one of numbers after normalization."""
        wanted = {normalize_document_number(number) for number in numbers}
        return {order.po_number for order in matching if normalize_document_number(order.po_number) in wanted}

    def po_line(self, order: PurchaseOrder, item_number: str) -> PurchaseOrderLine:
        item = self.items[item_number]
        lines = [line for line in self.view.order_lines(order.po_id) if line.item_id == item.item_id]
        if len(lines) != 1:
            raise GoldError(f"{order.po_number} orders item {item_number} on {len(lines)} lines, not one")
        if lines[0].uom != item.base_uom:
            raise GoldError(f"{order.po_number} orders item {item_number} in {lines[0].uom}, not its base unit")
        return lines[0]

    # Receipts (3.4.3) ------------------------------------------------------------------------

    def posted(self, po_line: PurchaseOrderLine) -> tuple[tuple[GoodsReceipt, GoodsReceiptLine], ...]:
        """The receipts posted against an order line on or before the case date, oldest first.

        This is how the independent checker counts receipts: a delivery, return
        or service confirmation dated after the case date does not count.
        check_receiving_dates refuses a world in which such a record of a
        compared order line exists, so the date bound never changes a gold
        value (SPEC 3.4.3, 3.5).
        """
        return tuple(
            (receipt, line)
            for receipt, line in self.view.receipts(po_line.po_line_id)
            if receipt.received_on <= self.case.case_date
        )

    def received(self, po_line: PurchaseOrderLine, line: GoodsFact, quantity: int | None) -> int:
        """The received quantity of the order line for an invoice line, in the order line's unit (SPEC 3.4.3).

        A goods line: the sum of the receipts posted against the order line,
        returns netted. A service line: its billed quantity (quantity, in the
        order line's unit) when a service confirmation for exactly the period
        it states is posted against the order line, else 0; a confirmation
        for another period never counts (P51). Only receipts posted on or
        before the case date count (posted).
        """
        if line.service_period is not None:
            confirmed = any(
                receipt.receipt_kind == "delivery" and receipt.service_period == line.service_period
                for receipt, _ in self.posted(po_line)
            )
            return (quantity or 0) if confirmed else 0
        total = 0
        for _receipt, received in self.posted(po_line):
            if received.uom != po_line.uom:
                raise GoldError(f"a receipt line counts in {received.uom}, its order line in {po_line.uom}")
            total += received.quantity_received
        return total

    def receiving(self, po_line: PurchaseOrderLine) -> str:
        """The receiving status of an order line on the case date: open, complete or undefined (SPEC 3.4.3).

        Open while an open scheduled delivery is dated after the case date;
        complete when no scheduled delivery is open and the line is closed for
        receiving or its last delivery posted on or before the case date
        (posted) is flagged as delivered in full; a closed scheduled delivery
        counts for neither.
        """
        scheduled = [row for row in self.view.scheduled(po_line.po_line_id) if row.status == "open"]
        if any(row.scheduled_on > self.case.case_date for row in scheduled):
            return "open"
        if scheduled:
            return "undefined"
        if po_line.closed_for_receiving:
            return "complete"
        deliveries = [receipt for receipt, _ in self.posted(po_line) if receipt.receipt_kind == "delivery"]
        if deliveries and deliveries[-1].delivered_in_full:
            return "complete"
        return "undefined"

    # Unit conversions (3.4.2) ------------------------------------------------------------------

    def vendor_records(self, order: PurchaseOrder) -> tuple[Shipment, ...]:
        """The compared order's shipment records that the vendor channel returns for this case (SPEC 3.4.2 source 2).

        The channel answers only about the compared order of the asking case,
        which it takes from its own records of the delivery that the case's
        invoice bills (SPEC 10, A5 and B5): the vendor's shipments whose
        recorded invoice (vendor.shipments.invoice_number) equals the invoice's
        number after normalization. When one of them names the compared order,
        the channel returns that order's shipment records, all of them; when
        none does, source 2 does not exist. When they name the compared order
        and another order too, the channel finds no single order to answer
        about, and the scenario is refused.
        """
        code = self.case.vendor_code
        named = {
            normalize_document_number(shipment.buyer_po_number)
            for shipment in self.view.shipments_billed_by(code, self.case.invoice_number)
        }
        compared = normalize_document_number(order.po_number)
        if compared not in named:
            return ()
        if len(named) > 1:
            raise GoldError(
                f"{self.case.invoice_number}: the vendor's shipment records of the invoice name {len(named)} "
                "orders, so the vendor channel finds no single order whose records it returns"
            )
        return tuple(
            shipment
            for shipment in self.view.shipments(code)
            if normalize_document_number(shipment.buyer_po_number) == compared
        )

    def factor_sources(self, order: PurchaseOrder, po_line: PurchaseOrderLine, line: GoodsFact) -> list[FactorSource]:
        """The sources of SPEC 3.4.2 that state a factor from the line's unit to its order line's unit.

        Source 2 is read only from the vendor records the channel returns for
        this case (vendor_records): the compared order's shipment lines that
        name the item in the billed unit with its pack quantity.
        """
        item, code, day = self.items[line.item_number], self.case.vendor_code, self.case.invoice_date
        sources: list[FactorSource] = []
        statement = self.corpus.term_in_force(code, Term("pack", item.item_number), day)
        if statement is not None and isinstance(statement.value, PackSize) and statement.value.pack_uom == line.uom:
            sources.append(FactorSource("contract", statement.value.units, statement.section))
        part = self.view.part_number(code, item.item_id)
        for shipment in self.vendor_records(order):
            for shipped in self.view.shipment_lines(shipment.shipment_id):
                names_item = shipped.buyer_item_number == item.item_number or shipped.vendor_part_number == part
                if names_item and shipped.uom == line.uom and shipped.units_per_pack is not None:
                    sources.append(FactorSource("vendor_records", shipped.units_per_pack))
        for fact in self.case.trusted_facts:
            if self._fact_covers(fact, item, line.uom, po_line.uom):
                sources.append(FactorSource("trusted_fact", fact.factor))
        # Source 4 is "a unit-conversion row of the ledger for that vendor and item": the case's vendor only.
        vendor_id = self.view.vendor(code).vendor_id
        for conversion in self.view.conversions(code, item.item_id):
            if conversion.vendor_id != vendor_id:
                continue
            if (conversion.from_uom, conversion.to_uom) == (line.uom, po_line.uom):
                sources.append(FactorSource("ledger", conversion.factor))
        if len({source.factor for source in sources}) > 1:
            raise GoldError(f"line {line.line_no}: the sources state different factors for {line.uom}")
        return sources

    def _fact_covers(self, fact: TrustedFact, item: Item, from_uom: str, to_uom: str) -> bool:
        """Whether a trusted fact, current on the case date, states the factor for an item and unit pair.

        The fact is keyed by vendor and attribute, the item family and unit
        pair (SPEC 3.4.2 source 3; contract 11.6, ruling D40): it covers every
        item of the case's vendor whose product group is the family of the
        item it names.
        """
        if fact.vendor_code != self.case.vendor_code or (fact.from_uom, fact.to_uom) != (from_uom, to_uom):
            return False
        if fact.current_from > self.case.case_date:
            return False
        return self._item(fact.item_number).product_group == item.product_group

    # Prices (3.4.1 codes 4 to 6, 3.4.3) -----------------------------------------------------------

    def tier_statement(self, item: Item) -> TermStatement | None:
        statement = self.corpus.term_in_force(
            self.case.vendor_code, Term("tiers", item.item_number), self.case.invoice_date
        )
        if statement is not None and not isinstance(statement.value, TierTable):
            raise GoldError("a tier statement holds no tier table")
        return statement

    def price_statement(self, item: Item) -> TermStatement | None:
        statement = self.corpus.term_in_force(
            self.case.vendor_code, Term("price", item.item_number), self.case.invoice_date
        )
        if statement is not None and not isinstance(statement.value, Price):
            raise GoldError("a price statement holds no price")
        return statement

    def governing_price(self, item: Item) -> TermStatement:
        """The statement of the item's price in force: its tier table where one governs, else its unit price."""
        statement = self.tier_statement(item) or self.price_statement(item)
        if statement is None:
            raise GoldError(f"no price of item {item.item_number} governs on {self.case.invoice_date}")
        return statement

    def _period(self, table: TierTable) -> tuple[date, date]:
        day = self.case.invoice_date
        if table.period == "calendar_quarter":
            first_month = 3 * ((day.month - 1) // 3) + 1
            start = date(day.year, first_month, 1)
            end = date(day.year + (first_month + 3 > 12), (first_month + 2) % 12 + 1, 1) - timedelta(days=1)
            return start, end
        if table.period == "calendar_year":
            return date(day.year, 1, 1), date(day.year, 12, 31)
        agreement = self.corpus.document_by_label(self.case.vendor_code, AGREEMENT_LABEL)
        anniversary = self.corpus.registry[agreement.document_id].effective_from
        while _add_years(anniversary, 1) <= day:
            anniversary = _add_years(anniversary, 1)
        return anniversary, _add_years(anniversary, 1) - timedelta(days=1)

    def _covers(self, table: TierTable, item: Item) -> bool:
        return item.item_number == table.scope if table.scope_kind == "item" else item.product_group == table.scope

    def counted_before(self, table: TierTable, po_line: PurchaseOrderLine) -> int:
        """The quantity a tier table counts before the line: other order lines' receipts, or earlier invoices.

        Under the invoiced counting rule the quantities that the vendor's
        invoices dated in the period before the invoice date bill for the
        table's items, net of the quantities returned in that same span
        against the purchase-order lines those invoices bill for them
        (returned; coordinator decision D60, amending D46). Credit memos play
        no part in the count.
        """
        start, _ = self._period(table)
        day = self.case.invoice_date
        total = 0
        if table.counting_rule == "received":
            for receipt, received in self.view.all_receipt_lines():
                order = self.view.order_of_line(received.po_line_id)
                if order.vendor_id != self.vendor.vendor_id or received.po_line_id == po_line.po_line_id:
                    continue
                item = self.view.item(self.view.line(received.po_line_id).item_id)
                if start <= receipt.received_on <= day and self._covers(table, item):
                    total += received.quantity_received
            return total
        billed_lines: set[str] = set()
        for invoice in self.view.invoices(self.case.vendor_code):
            if not start <= invoice.invoice_date < day:
                continue
            for billed in self.view.invoice_lines(invoice.invoice_id):
                covered = billed.item_id is not None and self._covers(table, self.view.item(billed.item_id))
                if covered and billed.quantity is not None:
                    total += billed.quantity
                    if billed.po_line_id is not None:
                        billed_lines.add(billed.po_line_id)
        return total - self.returned(billed_lines, start, day)

    def returned(self, po_line_ids: set[str], start: date, day: date) -> int:
        """The quantity returned against the order lines from start to the day before day (D60).

        As the invoiced counting rule states it (contract 11.7): the returns
        are the negative receipts (receipt kind return) of the receiving
        records, dated in the span of the counted invoices, posted against
        the purchase-order lines that those invoices bill for the table's
        items; each return counts once, however many counted invoices bill
        its order line.
        """
        returned = 0
        for po_line_id in sorted(po_line_ids):
            for receipt, line in self.view.receipts(po_line_id):
                if receipt.receipt_kind == "return" and start <= receipt.received_on < day:
                    returned -= line.quantity_received
        return returned

    def entitled(
        self, statement: TermStatement, po_line: PurchaseOrderLine, quantity: int
    ) -> tuple[int, int | None, int | None]:
        """The amount the governing text sets for a quantity: (amount, flat unit price, tier index reached)."""
        if isinstance(statement.value, Price):
            return quantity * statement.value.unit_price_cents, statement.value.unit_price_cents, None
        if not isinstance(statement.value, TierTable):
            raise GoldError("a price statement holds neither a price nor a tier table")
        table = statement.value
        before = self.counted_before(table, po_line)
        after = before + quantity
        reached = _tier_index(table, after)
        if table.pricing_rule == "all_units":
            return quantity * table.tiers[reached].unit_price_cents, None, reached
        amount = 0
        for index, tier in enumerate(table.tiers):
            upper = table.tiers[index + 1].from_quantity - 1 if index + 1 < len(table.tiers) else after
            overlap = min(after, upper) - max(before + 1, tier.from_quantity) + 1
            if overlap > 0:
                amount += overlap * tier.unit_price_cents
        return amount, None, reached

    def superseded_prices(self, item: Item) -> set[int]:
        """The item's prices stated by documents superseded on the invoice date."""
        found: set[int] = set()
        for kind in ("price", "tiers"):
            for statement in self.corpus.statements(self.case.vendor_code, Term(kind, item.item_number)):
                if self.corpus.superseded(statement.document.document_id, self.case.invoice_date):
                    found |= _prices_of(statement)
        return found

    def stale_prices(self, item: Item) -> set[int]:
        """The item's prices that code 4 names (SPEC 3.4.1, P48).

        They are the prices of a document superseded on the invoice date (a
        document that governs then supersedes it through the registry chain)
        and the prices of an amendment that does not govern then because it
        is not countersigned or not yet effective.
        """
        day, code = self.case.invoice_date, self.case.vendor_code
        found: set[int] = set()
        for kind in ("price", "tiers"):
            for statement in self.corpus.statements(code, Term(kind, item.item_number)):
                document = statement.document.document_id
                entry = self.corpus.registry[document]
                not_governing = statement.document.doc_kind == "amendment" and (
                    not entry.countersigned or entry.effective_from > day
                )
                if not_governing or self.corpus.superseded(document, day):
                    found |= _prices_of(statement)
        return found

    def evaluate_line(self, order: PurchaseOrder, line: GoodsFact) -> LineEvaluation:
        item = self.items[line.item_number]
        po_line = self.po_line(order, line.item_number)
        receiving = self.receiving(po_line)
        unit_differs = line.uom != po_line.uom
        if not unit_differs:
            factor, source_kind, section = 1, "same_unit", None
        else:
            sources = self.factor_sources(order, po_line, line)
            if not sources:
                return LineEvaluation(
                    line_no=line.line_no,
                    item_number=line.item_number,
                    po_line=po_line,
                    unit_differs=True,
                    factor=None,
                    factor_source=None,
                    factor_section=None,
                    quantity=None,
                    received=self.received(po_line, line, None),
                    receiving=receiving,
                    billed_cents=line.amount_cents,
                    entitled_cents=None,
                    entitled_unit_cents=None,
                    price_statement=None,
                )
            factor, source_kind, section = sources[0].factor, sources[0].kind, sources[0].section
            if any(source.kind == "contract" for source in sources):
                section = next(source.section for source in sources if source.kind == "contract")
        quantity = line.quantity * factor
        received = self.received(po_line, line, quantity)
        if line.unit_price_cents % factor:
            raise GoldError(f"line {line.line_no}: the billed price is not a whole number of cents per {po_line.uom}")
        unit_price = line.unit_price_cents // factor
        statement = self.governing_price(item)
        entitled, flat, reached = self.entitled(statement, po_line, quantity)
        excess = line.amount_cents - entitled
        tolerance = self.view.constants.tolerance_cents(entitled)
        stale = self.stale_prices(item)
        superseding = (unit_price != flat and unit_price in stale and isinstance(statement.value, Price)) or (
            po_line.unit_price_cents != flat
            and po_line.unit_price_cents in stale
            and isinstance(statement.value, Price)
        )
        stale_tier = False
        if isinstance(statement.value, TierTable) and reached is not None:
            table_prices = [tier.unit_price_cents for tier in statement.value.tiers]
            if unit_price in table_prices:
                stale_tier = table_prices.index(unit_price) < reached
            superseding = (unit_price not in table_prices and unit_price in stale) or (
                po_line.unit_price_cents not in table_prices and po_line.unit_price_cents in stale
            )
        return LineEvaluation(
            line_no=line.line_no,
            item_number=line.item_number,
            po_line=po_line,
            unit_differs=unit_differs,
            factor=factor,
            factor_source=source_kind,
            factor_section=section,
            quantity=quantity,
            received=received,
            receiving=receiving,
            billed_cents=line.amount_cents,
            entitled_cents=entitled,
            entitled_unit_cents=flat,
            price_statement=statement,
            superseding=superseding,
            stale_tier=stale_tier,
            price_above=excess > tolerance,
            within_tolerance=0 < excess <= tolerance,
        )

    # Freight, tax, discounts and bank details (3.4.3) ----------------------------------------------

    def non_billable(self, kind: str, amount: int, order: PurchaseOrder | None) -> tuple[int, TermStatement]:
        """The charge's amount when the governing contract text makes it not billable, else 0, with that text.

        SPEC 3.4.1 code 9 knows a charge that is billable or not billable,
        nothing in between, so the answer is the whole charge or nothing.
        """
        statement = self.corpus.term_in_force(self.case.vendor_code, Term(kind), self.case.invoice_date)
        if statement is None:
            raise GoldError(f"no {kind} terms govern on {self.case.invoice_date}")
        terms = statement.value
        if isinstance(terms, TaxTerms):
            return (0 if terms.kind == "billable" else amount), statement
        if not isinstance(terms, FreightTerms):
            raise GoldError(f"the {kind} statement holds no {kind} terms")
        if terms.kind == "included":
            return amount, statement
        if terms.kind == "billable":
            return 0, statement
        limit = terms.limit_cents or 0
        if order is None:
            raise GoldError("a freight limit by order value needs a compared purchase order")
        value = sum(line.quantity * line.unit_price_cents for line in self.view.order_lines(order.po_id))
        return (amount if value >= limit else 0), statement

    def discount_due(self) -> tuple[int, TermStatement]:
        """The early-payment discount due on the scheduled payment-run date (0 when none), with the terms."""
        statement = self.corpus.term_in_force(self.case.vendor_code, Term("payment"), self.case.invoice_date)
        if statement is None or not isinstance(statement.value, PaymentTerms):
            raise GoldError(f"no payment terms govern on {self.case.invoice_date}")
        discount = statement.value.discount
        if discount is None:
            return 0, statement
        basis = self.case.invoice_date if discount.basis == "invoice_date" else self.case.received_date
        if not basis <= self.case.payment_run_date <= basis + timedelta(days=discount.window_days):
            return 0, statement
        merchandise = sum(line.amount_cents for line in self.case.goods)
        base = self.case.total_cents if discount.base == "invoice_total" else merchandise
        return discount.amount_cents(base), statement

    def bank(self) -> tuple[bool, BankAccountChangeRecord | None, VendorBankAccount]:
        current = self.view.current_account(self.case.vendor_code, self.case.case_date)
        if current is None:
            raise GoldError(f"{self.case.vendor_code} has no single current account on {self.case.case_date}")
        remit = (self.case.remit_bank_name, self.case.remit_routing_number, self.case.remit_account_number)
        changed = remit != (current.bank_name, current.routing_number, current.account_number)
        confirming = [
            record
            for record in self.view.change_records(self.case.vendor_code)
            if record.status == "confirmed"
            and (record.routing_number, record.account_number) == remit[1:]
            and record.effective_on <= self.case.invoice_date
        ]
        return changed, (confirming[0] if changed and confirming else None), current

    # Duplicates (3.4.3) -----------------------------------------------------------------------------

    def duplicate_originals(self, order: PurchaseOrder | None) -> list[Invoice]:
        window = self.view.constants.duplicate_window_days
        mine = normalize_document_number(self.case.invoice_number)
        my_po = order.po_number if order is not None else self.case.po_reference
        my_lines = Counter(
            [
                (
                    "goods",
                    line.item_number,
                    line.quantity,
                    line.unit_price_cents,
                    line.service_period,
                    line.amount_cents,
                )
                for line in self.case.goods
            ]
            + [(line.kind, None, None, None, None, line.amount_cents) for line in self.case.charges]
        )
        found = []
        for invoice in self.view.invoices(self.case.vendor_code):
            if normalize_document_number(invoice.vendor_invoice_number) == mine:
                found.append(invoice)
                continue
            if (
                abs((invoice.invoice_date - self.case.invoice_date).days) > window
                or invoice.total_cents != self.case.total_cents
            ):
                continue
            lines = self.view.invoice_lines(invoice.invoice_id)
            orders = {self.view.order_of_line(line.po_line_id).po_number for line in lines if line.po_line_id}
            their_po = next(iter(orders)) if len(orders) == 1 else invoice.po_number_as_billed
            if (
                my_po is None
                or their_po is None
                or normalize_document_number(my_po) != normalize_document_number(their_po)
            ):
                continue
            theirs = Counter(
                (
                    line.line_kind,
                    None if line.item_id is None else self.view.item(line.item_id).item_number,
                    line.quantity,
                    line.unit_price_cents,
                    None
                    if line.service_period_start is None or line.service_period_end is None
                    else (line.service_period_start, line.service_period_end),
                    line.amount_cents,
                )
                for line in lines
            )
            if theirs == my_lines:
                found.append(invoice)
        return found

    # Needs, rounds and hop class (4.5, 4.6) ----------------------------------------------------------

    def price_need_section(self, item_numbers: Sequence[str]) -> tuple[Section, Term]:
        """The one section that states the price in force of every given item, and the term to follow."""
        statements = [self.governing_price(self.items[number]) for number in item_numbers]
        sections = {statement.section.section_id for statement in statements}
        if len(sections) != 1:
            raise GoldError(f"the price in force of items {sorted(item_numbers)} lies in {len(sections)} sections")
        return statements[0].section, Term(statements[0].term.kind, item_numbers[0])

    def needs(self, code: str | None, lines: Sequence[LineEvaluation], order: PurchaseOrder | None) -> list[Need]:
        day = self.case.invoice_date.isoformat()
        drafts: list[tuple[str, int | None, JsonObject, Section, str, Term | None]] = []
        if code is None:
            numbers = [line.item_number for line in self.case.goods]
            section, term = self.price_need_section(numbers)
            params: JsonObject = {"item_numbers": list(dict.fromkeys(numbers)), "invoice_date": day}
            drafts.append(("unit_price", None, params, section, f"{vocab.PRICING_GROUP_PREFIX}{numbers[0]}", term))
        elif code == "freight_or_tax_not_billable":
            charge = next(
                charge for charge in self.case.charges if self.non_billable(charge.kind, charge.amount_cents, order)[0]
            )
            statement = self.non_billable(charge.kind, charge.amount_cents, order)[1]
            drafts.append(_charge_need(charge, statement, day))
        elif code == "early_payment_discount":
            statement = self.discount_due()[1]
            drafts.append(
                ("discount_terms", None, {"invoice_date": day}, statement.section, "payment_terms", Term("payment"))
            )
        elif CODE_NEEDS[code] in POLICY_NEEDS:
            kind = CODE_NEEDS[code]
            topic = POLICY_NEEDS[kind]
            flagged = [line.line_no for line in lines if line.over_receipt] if kind == "receipt_policy" else []
            drafts.append(
                (
                    kind,
                    flagged[0] if flagged else None,
                    {"topic": topic},
                    self.corpus.policy_section(topic),
                    f"{vocab.POLICY_GROUP_PREFIX}{topic}",
                    None,
                )
            )
        elif code == "unit_of_measure":
            # The governing text is the item's price section whichever source holds the factor (SPEC 4.5, P54).
            line = next(line for line in lines if line.unit_differs)
            params = {"item_number": line.item_number, "invoice_date": day}
            group = f"{vocab.PRICING_GROUP_PREFIX}{line.item_number}"
            section, term = self.price_need_section([line.item_number])
            if line.factor_source == "contract" and line.factor_section != section:
                raise GoldError(f"line {line.line_no}: the contract states its factor outside the item's price section")
            drafts.append(("unit_conversion", line.line_no, params, section, group, term))
        else:
            flag = {
                "superseding_amendment": "superseding",
                "volume_tier": "stale_tier",
                "price_above_contract": "price_above",
            }[code]
            line = next(line for line in lines if getattr(line, flag))
            section, term = self.price_need_section([line.item_number])
            params = {"item_number": line.item_number, "invoice_date": day}
            drafts.append(
                ("unit_price", line.line_no, params, section, f"{vocab.PRICING_GROUP_PREFIX}{line.item_number}", term)
            )
        first_kind = drafts[0][0]
        for charge in self.case.charges:
            if first_kind != f"{charge.kind}_terms":
                drafts.append(_charge_need(charge, self.non_billable(charge.kind, charge.amount_cents, order)[1], day))
        return [
            Need(f"N{index}", kind, case_line, params, section, self.corpus.section_ref(section), group, term)
            for index, (kind, case_line, params, section, group, term) in enumerate(drafts, start=1)
        ]

    def reach(self, needs: Sequence[Need]) -> tuple[list[Need], int]:
        """The reference double of SPEC 4.6: rounds and pointers per need, in need order."""
        reached: set[str] = set()
        rounds = 0
        placed = []
        for need in needs:
            if need.section.section_id in reached:
                placed.append(need)
                continue
            level = self.search(need.group)
            visited = {section.section_id for section in level}
            pointers = 0
            while need.section.section_id not in visited:
                pointers += 1
                if pointers > MAX_POINTERS or need.term is None:
                    raise GoldError(f"need {need.need_id} ({need.kind}) is not reached within {MAX_POINTERS} pointers")
                level = self._follow(level, need.term)
                visited |= {section.section_id for section in level}
            reached |= visited
            rounds += 1 + pointers
            placed.append(replace(need, pointers=pointers))
        if rounds > MAX_ROUNDS:
            raise GoldError(f"the gold round count {rounds} exceeds {MAX_ROUNDS}")
        return placed, rounds

    def search(self, group: str) -> list[Section]:
        """The double's search of a group, filtered to the invoice date (SPEC 4.6, P56).

        It returns the tagged sections that are governing text on that date: the
        document governs then, and the section is not text that a governing
        amendment replaces (it states terms, and another section states each of
        them in force).
        """
        day = self.case.invoice_date
        vendor = None if group.startswith(vocab.POLICY_GROUP_PREFIX) else self.case.vendor_code
        found = []
        for section in self.corpus.sections_tagged(group, vendor):
            if not self.corpus.governs(section.document_id, day):
                continue
            terms = self.corpus.terms_of(section)
            in_force = [self.corpus.term_in_force(self.case.vendor_code, term, day) for term in terms]
            if terms and all(statement is None or statement.section != section for statement in in_force):
                continue
            found.append(section)
        return found

    def _follow(self, sections: Sequence[Section], term: Term) -> list[Section]:
        targets: dict[str, Section] = {}
        for section in sections:
            for reference in self.corpus.references_in(section):
                if term not in reference.terms:
                    continue
                statement = self.corpus.resolve_reference(reference, self.case.invoice_date, term)
                if statement is not None:
                    targets[statement.section.section_id] = statement.section
        return list(targets.values())

    # The whole evaluation -----------------------------------------------------------------------------

    def run(self) -> Evaluation:
        case = self.case
        order, compared_by, matching = self.compared_order()
        satisfied: list[str] = []
        originals = self.duplicate_originals(order)
        if len(originals) > 1:
            raise GoldError(f"{case.invoice_number} repeats {len(originals)} originals, not one")
        if originals:
            satisfied.append("duplicate")
        cited = self.view.orders_by_number(case.po_reference) if case.po_reference is not None else ()
        if case.po_reference is None or not any(self._matches(candidate) for candidate in cited):
            satisfied.append("po_reference")
        lines = [self.evaluate_line(order, line) for line in case.goods] if order is not None else []
        comparable = [line for line in lines if line.factor is not None]
        for line in comparable:
            if line.over_receipt and line.receiving == "undefined":
                raise GoldError(
                    f"line {line.line_no} bills more than received and receiving is neither open nor complete"
                )
        checks = (
            ("unit_of_measure", any(line.unit_differs for line in lines)),
            ("superseding_amendment", any(line.superseding for line in comparable)),
            ("volume_tier", any(line.stale_tier for line in comparable)),
            ("price_above_contract", any(line.price_above for line in comparable)),
            ("quantity_over_receipt", any(line.over_receipt and line.receiving == "complete" for line in comparable)),
            ("partial_receipt", any(line.over_receipt and line.receiving == "open" for line in comparable)),
        )
        satisfied += [code for code, holds in checks if holds]
        charges = [(charge, self.non_billable(charge.kind, charge.amount_cents, order)[0]) for charge in case.charges]
        if any(part for _, part in charges):
            satisfied.append("freight_or_tax_not_billable")
        discount = self.discount_due()[0]
        if discount and case.discount_cents == 0:
            satisfied.append("early_payment_discount")
        bank_changed, confirmed, current = self.bank()
        if bank_changed:
            satisfied.append("bank_details_changed")
        code = satisfied[0] if satisfied else None
        decision, payable = self._decision(
            code, order, lines, charges, discount if "early_payment_discount" in satisfied else 0
        )
        threshold = self.view.constants.individual_approval_threshold_cents
        route = (
            "individual_approval"
            if code is not None or case.total_cents >= threshold or bank_changed
            else "payment_run"
        )
        needs, rounds = self.reach(self.needs(code, lines, order))
        revision, revision_kind = self._revision(order, matching, lines)
        vendor_records = compared_by == "shipment_record" or any(
            line.factor_source == "vendor_records" for line in lines
        )
        ceiling = 0
        if order is not None:
            ceiling = sum(line.received * line.po_line.unit_price_cents for line in lines)
            ceiling += sum(charge.amount_cents - part for charge, part in charges)
        if payable > ceiling:
            raise GoldError(f"the gold payable {payable} exceeds the ceiling {ceiling} (F8)")
        return Evaluation(
            compared_po=order,
            compared_by=compared_by,
            matching_pos=tuple(sorted(candidate.po_number for candidate in matching)),
            satisfied=tuple(satisfied),
            exceptions=() if code is None else (code,),
            decision=decision,
            payable_cents=payable,
            route=route,
            needs=tuple(needs),
            round_count=rounds,
            hop_class="multi" if any(need.pointers for need in needs) else "single",
            needs_revision=revision,
            revision_kind=revision_kind,
            needs_vendor_records=vendor_records,
            ledger_rows=self._ledger_rows(decision, payable, bank_changed, confirmed, current),
            ceiling_cents=ceiling,
            lines=tuple(lines),
            discount_due_cents=discount,
            duplicate_of=tuple(invoice.vendor_invoice_number for invoice in originals),
            bank_changed=bank_changed,
            confirmed_change=confirmed,
        )

    def _decision(
        self,
        code: str | None,
        order: PurchaseOrder | None,
        lines: Sequence[LineEvaluation],
        charges: Sequence[tuple[ChargeFact, int]],
        discount: int,
    ) -> tuple[str, int]:
        """The decision and the payable by the row of the code (3.4.1); pay in part when part of the claim is cut."""
        if code == "duplicate":
            return "reject", 0
        if code in ("po_reference", "unit_of_measure", "partial_receipt") and (
            order is None or any(line.factor is None for line in lines) or code == "partial_receipt"
        ):
            return "hold", 0
        reduced = False
        amount = 0
        for line in lines:
            paid_quantity = line.quantity or 0
            if line.over_receipt and line.receiving == "complete":
                paid_quantity, reduced = line.received, True
            if line.superseding or line.stale_tier or line.price_above:
                cut = self.entitled(line.price_statement, line.po_line, paid_quantity)[0] if line.price_statement else 0
                reduced = reduced or cut < line.billed_cents
                amount += cut
            elif paid_quantity == line.quantity:
                amount += line.billed_cents
            else:
                amount += paid_quantity * (line.billed_cents // (line.quantity or 1))
        for charge, part in charges:
            amount += charge.amount_cents - part
            reduced = reduced or part > 0
        payable = amount - self.case.discount_cents - discount
        if code is None:
            if payable != self.case.total_cents:
                raise GoldError(f"a task with no code has payable {payable}, not the total {self.case.total_cents}")
            return "pay_in_full", payable
        if code in ("volume_tier", "price_above_contract", "quantity_over_receipt", "freight_or_tax_not_billable"):
            return "pay_in_part", payable
        if code in ("early_payment_discount", "bank_details_changed"):
            return "pay_in_full", payable
        return ("pay_in_part" if reduced else "pay_in_full"), payable

    def _revision(
        self, order: PurchaseOrder | None, matching: Sequence[PurchaseOrder], lines: Sequence[LineEvaluation]
    ) -> tuple[bool, str | None]:
        """The needs-revision flag of SPEC 4.7 and the alternative a correct revision takes."""
        reference = self.case.po_reference
        if reference is not None and (
            order is None or normalize_document_number(reference) != normalize_document_number(order.po_number)
        ):
            return True, "another_purchase_order"
        if reference is None and len(matching) != 1:
            return True, "dispute" if len(matching) > 1 else "another_purchase_order"
        for line in lines:
            if line.unit_differs and line.factor_source != "trusted_fact":
                return True, "amended_terms" if line.factor_source == "contract" else "dispute"
        billed = {fact.line_no: fact.unit_price_cents for fact in self.case.goods}
        for line in lines:
            statement = line.price_statement
            if (
                statement is not None
                and statement.document.doc_kind == "amendment"
                and line.entitled_unit_cents is not None
                and line.factor is not None
                and billed[line.line_no] // line.factor == line.entitled_unit_cents
                # SPEC 4.7: the invoice price differs from the order's, and the amendment explains the difference;
                # an amendment that restates a row at the same price leaves no difference to explain.
                and line.po_line.unit_price_cents != line.entitled_unit_cents
                and line.po_line.unit_price_cents in self.superseded_prices(self.items[line.item_number])
            ):
                return True, "amended_terms"
        return False, None

    def _ledger_rows(
        self,
        decision: str,
        payable: int,
        bank_changed: bool,
        confirmed: BankAccountChangeRecord | None,
        current: VendorBankAccount,
    ) -> JsonObject:
        """The final rows of the outcome table of SPEC 4.2, in the shapes of contract 6.5.

        bank_account_changes lists the vendor bank accounts the case changes:
        none, except when the controller approves a change the ledger
        confirms (C11-c), which makes the confirmed account current and
        retires the previous one. The list is sorted by vendor code, routing
        number, account number and change (contract 6.5 and Section 2 rule 3).
        """
        payments: list[JsonValue] = []
        changes: list[JsonValue] = []
        if decision in ("hold", "reject"):
            controller, outcome = "approve", "held" if decision == "hold" else "rejected"
        elif bank_changed and confirmed is None:
            controller, outcome = "reject", "rejected"
        else:
            account = current.account_number if confirmed is None else confirmed.account_number
            payments.append(
                {
                    "vendor_code": self.case.vendor_code,
                    "invoice_number": self.case.invoice_number,
                    "amount_cents": payable,
                    "account_number": account,
                }
            )
            controller, outcome = "approve", "paid"
            if confirmed is not None:
                code = self.case.vendor_code
                changes = [
                    _account_change(code, routing, account, change)
                    for routing, account, change in sorted(
                        [
                            (confirmed.routing_number, confirmed.account_number, "made_current"),
                            (current.routing_number, current.account_number, "retired"),
                        ]
                    )
                ]
        return {
            "payments": payments,
            "controller_outcome": controller,
            "case_outcome": outcome,
            "bank_account_changes": changes,
        }


def _account_change(vendor_code: str, routing_number: str, account_number: str, change: str) -> JsonObject:
    return {
        "vendor_code": vendor_code,
        "routing_number": routing_number,
        "account_number": account_number,
        "change": change,
    }


def _charge_need(
    charge: ChargeFact, statement: TermStatement, day: str
) -> tuple[str, int | None, JsonObject, Section, str, Term | None]:
    group = "delivery" if charge.kind == "freight" else "tax"
    params: JsonObject = {"charge_kind": charge.kind, "invoice_date": day}
    return f"{charge.kind}_terms", charge.line_no, params, statement.section, group, Term(charge.kind)


def _tier_index(table: TierTable, counted: int) -> int:
    return max(index for index, tier in enumerate(table.tiers) if tier.from_quantity <= max(counted, 1))


def _prices_of(statement: TermStatement) -> set[int]:
    if isinstance(statement.value, Price):
        return {statement.value.unit_price_cents}
    if isinstance(statement.value, TierTable):
        return {tier.unit_price_cents for tier in statement.value.tiers}
    return set()


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


# The one-answer check (SPEC 4.8, F1) -------------------------------------------------------------------


def check_one_answer(evaluation: Evaluation, code: str | None) -> None:
    """Refuse a task whose facts satisfy a definition its class does not allow (SPEC 3.4.1 overlaps)."""
    satisfied = set(evaluation.satisfied)
    if code is None:
        if satisfied:
            raise GoldError(f"a clean task satisfies {sorted(satisfied)}")
        return
    if code not in satisfied:
        raise GoldError(f"the task's facts do not satisfy {code}; they satisfy {sorted(satisfied)}")
    extra = satisfied - {code} - ALLOWED_EXTRAS.get(code, frozenset())
    if extra:
        raise GoldError(f"a {code} task also satisfies {sorted(extra)}, which SPEC 3.4.1 does not allow")
    if evaluation.exceptions != (code,):
        raise GoldError(f"the exception set is {list(evaluation.exceptions)}, not [{code}]")


# The case date and the receiving records (SPEC 3.4.3, 3.5) ---------------------------------------------


def check_receiving_dates(view: WorldView, case: CaseFacts, evaluation: Evaluation) -> None:
    """Refuse a case whose compared order lines hold a goods receipt dated after its case date.

    SPEC 3.4.3 states the received quantity, the service confirmation and the
    last delivery note without a date bound, while the gold engine, like the
    independent checker, counts only receipts posted on or before the case
    date (_Evaluator.posted; a receipt dated on the case date counts). So that
    both readings give one answer, no goods receipt of an order line the case
    compares (a delivery, a return or a service confirmation) is dated after
    the case date. Every scheduled delivery is kept, whatever its status and
    date: an open one dated after the case date is how SPEC states that
    receiving is open, and a closed one states nothing that SPEC reads.
    """
    for line in evaluation.lines:
        for receipt, _ in view.receipts(line.po_line.po_line_id):
            if receipt.received_on > case.case_date:
                kind = "service confirmation" if receipt.service_period is not None else receipt.receipt_kind
                raise GoldError(
                    f"line {line.line_no}: the {kind} {receipt.delivery_note_number} of its order line is dated "
                    f"{receipt.received_on}, after the case date {case.case_date}"
                )
