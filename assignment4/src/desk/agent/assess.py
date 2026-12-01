"""The payable rules of the thin agent: the payables policy applied by code to the ledger and to the closed
contract terms that the clause reader returned (test-set specification 3.4; plan Section 4.3).

The structured parts are the rules-only baseline's (desk.baseline.Rules): number normalization, purchase-
order matching, the duplicate rule, received quantities and receiving status, the ledger's unit-conversion
rows, the price tolerance and the threshold route. This module adds the parts that need contract language,
each from a closed term that code picked as governing (desk.agent.terms.governing_terms):

- the price in force of an item: its volume-pricing table where one governs (period, counting rule and
  pricing rule applied by code to the ledger's receipts or invoice history), else its unit price; the
  order line's price stands in only when no candidate section states one;
- a conversion factor stated in the item's contract text (a pack size), besides the ledger's rows, and last a
  unit conversion of the item's family that long-term memory recalled as a trusted vendor fact (M8; the factor
  source names the fact, memory:<fact id>), and only while the line then reconciles with receipts and price;
- whether a billed freight or tax charge is billable (billable when no governing text says otherwise);
- the early-payment discount, its window counted from the stated basis date to the scheduled payment-run
  date, on the stated base, rounded half up.

The exception code is the first, in the policy's order, whose definition the facts satisfy; the decision,
the payable and the route follow the policy's table, and one governing section is cited per evidence need
(specification 4.5). Nothing here calls a model or reads clause text.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal

from ..baseline import POLICY_TOPICS, Registry, Rules, governs, round_half_up, tolerance_cents
from ..baseline_ledger import LedgerBook, OrderLine, PurchaseOrder
from ..planning.vocabulary import PACK_UNITS
from ..state import ApprovalRoute, ExceptionCode, InvoiceFacts, InvoiceLine, LineKind, ProposedDecision
from .source import HistoryLine
from .terms import (
    Counting,
    DiscountBase,
    DiscountBasis,
    FreightBillability,
    GoverningTerms,
    Period,
    Pricing,
    TaxBillability,
    TierStatement,
)

ORDER: tuple[ExceptionCode, ...] = (
    ExceptionCode.DUPLICATE,
    ExceptionCode.PO_REFERENCE,
    ExceptionCode.UNIT_OF_MEASURE,
    ExceptionCode.SUPERSEDING_AMENDMENT,
    ExceptionCode.VOLUME_TIER,
    ExceptionCode.PRICE_ABOVE_CONTRACT,
    ExceptionCode.QUANTITY_OVER_RECEIPT,
    ExceptionCode.PARTIAL_RECEIPT,
    ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE,
    ExceptionCode.EARLY_PAYMENT_DISCOUNT,
    ExceptionCode.BANK_DETAILS_CHANGED,
)
PART_PAYMENT_CODES = frozenset(
    {
        ExceptionCode.VOLUME_TIER,
        ExceptionCode.PRICE_ABOVE_CONTRACT,
        ExceptionCode.QUANTITY_OVER_RECEIPT,
        ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE,
    }
)
FULL_PAYMENT_CODES = frozenset({ExceptionCode.EARLY_PAYMENT_DISCOUNT, ExceptionCode.BANK_DETAILS_CHANGED})


@dataclass(frozen=True)
class CaseDates:
    """The world dates of the case (specification 3.5); never the wall clock."""

    invoice_date: datetime.date
    case_date: datetime.date
    received_date: datetime.date | None = None
    payment_run_date: datetime.date | None = None


def remembered_factor(
    remembered: Mapping[tuple[str, str, str], tuple[int, uuid.UUID]], family: str, billed: str, ordered: str
) -> tuple[Decimal, str] | None:
    """Order-line units per billed unit from a recalled conversion of the family, either way round."""
    from ..memory.vocabulary import token

    key = (token(family), token(billed), token(ordered))
    if key in remembered:
        factor, fact_id = remembered[key]
        return Decimal(factor), f"memory:{fact_id}"
    reverse = (key[0], key[2], key[1])
    if reverse in remembered:
        factor, fact_id = remembered[reverse]
        return Decimal(1) / Decimal(factor), f"memory:{fact_id}"
    return None


@dataclass(frozen=True)
class VendorRecordFacts:
    """What vendor agents stated from their own records over A2A and desk's code accepted (M7, desk.vendors):
    the purchase order that the shipment record of the invoiced delivery names, and the pack factor of a billed
    unit, keyed by buyer item number and billed unit. Empty when no vendor was asked."""

    named_orders: tuple[str, ...] = ()
    pack_factors: Mapping[tuple[str, str], int] = field(default_factory=dict)


@dataclass(frozen=True)
class CaseInputs:
    """Everything the rules read for one case."""

    book: LedgerBook
    facts: InvoiceFacts
    dates: CaseDates
    terms: GoverningTerms
    history: tuple[HistoryLine, ...] = ()
    groups: Mapping[uuid.UUID, str] = field(default_factory=dict)
    bank_change: bool = False
    # M8: trusted unit conversions recalled from long-term memory, keyed by (family token, from unit, to unit).
    remembered: Mapping[tuple[str, str, str], tuple[int, uuid.UUID]] = field(default_factory=dict)
    # M8: whether every read of the plan in force was made, the price terms among them; before that a remembered
    # factor is judged on receipts alone.
    prices_read: bool = True
    vendor: VendorRecordFacts = field(default_factory=VendorRecordFacts)


class PriceSource:
    CONTRACT_PRICE = "contract_price"
    CONTRACT_TIERS = "contract_tiers"
    ORDER_PRICE = "order_price"


@dataclass(frozen=True)
class LineAssessment:
    """One goods line compared with its order line, in the order line's unit."""

    line_number: int
    item_number: str | None
    order_line: OrderLine | None
    unit_differs: bool = False
    factor: Decimal | None = None
    factor_source: str | None = None
    quantity: Decimal | None = None
    received: Decimal = Decimal(0)
    receiving: str = "complete"
    billed_cents: int = 0
    entitled_cents: int | None = None
    price_source: str = PriceSource.ORDER_PRICE
    price_section: uuid.UUID | None = None
    superseding: bool = False
    superseding_by_registry: bool = False
    stale_tier: bool = False
    price_above: bool = False
    price_below_order: bool = False
    # M8: a remembered factor that did not reconcile was set aside on this line (ADR 0104), and whether only the price
    # showed it, which the receipts step could not have seen.
    memory_dropped: bool = False
    memory_dropped_by_price: bool = False

    @property
    def from_memory(self) -> bool:
        return (self.factor_source or "").startswith("memory:")

    @property
    def unresolved(self) -> bool:
        return self.order_line is None or (self.unit_differs and self.factor is None)

    @property
    def over_receipt(self) -> bool:
        return self.quantity is not None and self.quantity > self.received


@dataclass(frozen=True)
class ChargeAssessment:
    line_number: int
    kind: LineKind
    amount_cents: int
    not_billable_cents: int
    section_id: uuid.UUID | None


class NeedTopic:
    PRICE = "price"
    POLICY = "policy"
    PAYMENT_TERMS = "payment_terms"
    FREIGHT_TERMS = "freight_terms"
    TAX_TERMS = "tax_terms"


@dataclass(frozen=True)
class NeedSection:
    """One evidence need and its governing section, or None when no candidate section stated it; the citation
    stage then finds the section from document and section metadata, as the baseline does."""

    topic: str
    code: ExceptionCode | None
    section_id: uuid.UUID | None
    item_number: str | None = None
    charge: LineKind | None = None


@dataclass(frozen=True)
class Assessment:
    code: ExceptionCode | None
    decision: ProposedDecision
    payable_cents: int
    route: ApprovalRoute
    compared_po: PurchaseOrder | None
    lines: tuple[LineAssessment, ...]
    charges: tuple[ChargeAssessment, ...]
    discount_cents: int
    ceiling_cents: int | None
    needs: tuple[NeedSection, ...]
    satisfied: tuple[ExceptionCode, ...]


def _add_years(day: datetime.date, years: int) -> datetime.date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def period_bounds(period: Period, day: datetime.date, agreement_from: datetime.date | None) -> datetime.date:
    """The first day of the tier period that contains the day (calendar quarter, calendar year, or the contract
    year that starts on the agreement's effective date or an anniversary of it)."""
    if period is Period.CALENDAR_QUARTER:
        return datetime.date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    if period is Period.CALENDAR_YEAR or agreement_from is None:
        return datetime.date(day.year, 1, 1)
    start = agreement_from
    while _add_years(start, 1) <= day:
        start = _add_years(start, 1)
    return start


def tier_index(table: TierStatement, counted: int) -> int:
    return max(index for index, tier in enumerate(table.tiers) if tier.from_quantity <= max(counted, 1))


def tier_amount(table: TierStatement, before: int, quantity: int) -> tuple[int, int]:
    """The amount a table sets for a line of quantity units after before counted units, and the tier reached."""
    after = before + quantity
    reached = tier_index(table, after)
    if table.pricing is Pricing.ALL_UNITS:
        return quantity * table.tiers[reached].unit_price_cents, reached
    amount = 0
    for index, tier in enumerate(table.tiers):
        upper = table.tiers[index + 1].from_quantity - 1 if index + 1 < len(table.tiers) else after
        overlap = min(after, upper) - max(before + 1, tier.from_quantity) + 1
        if overlap > 0:
            amount += overlap * tier.unit_price_cents
    return amount, reached


def scheduled_run(on_or_after: datetime.date, iso_weekday: int) -> datetime.date:
    """The first payment run on or after a date under a weekly calendar (ISO weekday 1 to 7)."""
    return on_or_after + datetime.timedelta(days=(iso_weekday - on_or_after.isoweekday()) % 7)


def discount_due(inputs: CaseInputs) -> tuple[int, uuid.UUID | None]:
    """The early-payment discount due on the scheduled payment-run date (0 when none), with its section."""
    payment = inputs.terms.payment
    if payment is None:
        return 0, None
    discount = payment.discount
    run = inputs.dates.payment_run_date
    if discount is None or run is None:
        return 0, payment.section_id
    basis = inputs.dates.invoice_date
    if discount.basis is DiscountBasis.RECEIVED_DATE:
        basis = inputs.dates.received_date or inputs.dates.invoice_date
    if not basis <= run <= basis + datetime.timedelta(days=discount.window_days):
        return 0, payment.section_id
    goods = sum(line.line_total_cents for line in inputs.facts.lines if line.line_kind == LineKind.GOODS)
    base = inputs.facts.total_cents if discount.base is DiscountBase.INVOICE_TOTAL else goods
    return round_half_up(Decimal(base) * discount.rate_basis_points / Decimal(10_000)), payment.section_id


class ContractRules:
    """The policy over one case's inputs; every method is a pure function of them."""

    def __init__(self, inputs: CaseInputs) -> None:
        self.inputs = inputs
        self.facts = inputs.facts
        self.book = inputs.book
        self.rules = Rules(inputs.book, inputs.facts, inputs.dates.case_date)
        self.registry = Registry(inputs.book.documents)
        self._item_numbers = {item.item_id: item.item_number for item in inputs.book.items}
        self._line_items = {
            line.po_line_id: line.item_id for order in inputs.book.purchase_orders for line in order.lines
        }

    # Volume pricing.
    def agreement_from(self) -> datetime.date | None:
        on = self.inputs.dates.invoice_date
        agreements = [d for d in self.book.documents if d.doc_kind == "master_agreement" and d.registered]
        governing = [d for d in agreements if governs(d, on, self.registry.by_id)] or agreements
        return governing[0].effective_from if governing else None

    def covers(self, table: TierStatement, item_id: uuid.UUID | None) -> bool:
        if item_id is None:
            return False
        number = self._item_numbers.get(item_id)
        if number is not None and number in {str(n) for n in table.item_numbers}:
            return True
        return table.product_group is not None and self.inputs.groups.get(item_id) == table.product_group

    def counted_before(self, table: TierStatement, order_line: OrderLine) -> int:
        """The quantity a table counts before the line, under its period and counting rule."""
        day = self.inputs.dates.invoice_date
        start = period_bounds(table.period, day, self.agreement_from())
        if table.counting is Counting.RECEIVED:
            return sum(
                receipt.quantity
                for receipt in self.book.receipts
                if receipt.po_line_id != order_line.po_line_id
                and start <= receipt.received_on <= day
                and self.covers(table, self._line_items.get(receipt.po_line_id))
            )
        total = 0
        billed_lines: set[uuid.UUID] = set()
        for line in self.inputs.history:
            if start <= line.invoice_date < day and line.quantity is not None and self.covers(table, line.item_id):
                total += line.quantity
                if line.po_line_id is not None:
                    billed_lines.add(line.po_line_id)
        returned = sum(
            -receipt.quantity
            for receipt in self.book.receipts
            if receipt.kind == "return" and receipt.po_line_id in billed_lines and start <= receipt.received_on < day
        )
        return total - returned

    # Prices.
    def entitled(self, line: LineAssessment, quantity: Decimal) -> int:
        """The amount the price in force sets for a quantity of the line's order unit."""
        assert line.order_line is not None
        item = line.item_number or ""
        table = self.inputs.terms.tiers.get(item)
        if line.price_source == PriceSource.CONTRACT_TIERS and table is not None:
            return tier_amount(table, self.counted_before(table, line.order_line), int(quantity))[0]
        price = self.inputs.terms.prices.get(item)
        if line.price_source == PriceSource.CONTRACT_PRICE and price is not None:
            return round_half_up(quantity * price.unit_price_cents)
        return round_half_up(quantity * line.order_line.unit_price_cents)

    def factor(self, line: InvoiceLine, order_line: OrderLine) -> tuple[Decimal | None, str | None]:
        """Order-line units per billed unit: from the item's contract text (a pack size), else a ledger row."""
        billed, ordered = str(line.unit), order_line.uom
        if billed == ordered:
            return Decimal(1), "same_unit"
        pack = self.inputs.terms.packs.get(str(line.item_number)) if line.item_number is not None else None
        if pack is not None:
            if str(pack.pack_unit) == billed and str(pack.base_unit) == ordered:
                return Decimal(pack.units_per_pack), "contract"
            if str(pack.pack_unit) == ordered and str(pack.base_unit) == billed:
                return Decimal(1) / Decimal(pack.units_per_pack), "contract"
        ledger = self.rules.factor(order_line.item_id, billed, ordered)
        if ledger is not None:
            return ledger, "ledger"
        # M7: a pack factor that the vendor's own shipment line states, accepted by desk.vendors: the base units in a
        # billed pack, so it converts to an order line in the base unit and to no other pack unit.
        if ordered not in PACK_UNITS and line.item_number is not None:
            vendor = self.inputs.vendor.pack_factors.get((str(line.item_number), billed))
            if vendor is not None:
                return Decimal(vendor), "vendor_record"
        # M8: last, a trusted conversion that recall returned; this case's own sources come before it.
        family = self.inputs.groups.get(order_line.item_id)
        if family is not None:
            remembered = remembered_factor(self.inputs.remembered, family, billed, ordered)
            if remembered is not None:
                return remembered
        return None, None

    def evaluate_line(self, order: PurchaseOrder, line: InvoiceLine) -> LineAssessment:
        item_number = str(line.item_number) if line.item_number is not None else None
        order_line = self.rules.order_line_for(order, line)
        if order_line is None:
            return LineAssessment(line.line_number, item_number, None, billed_cents=line.line_total_cents)
        factor, source = self.factor(line, order_line)
        unit_differs = str(line.unit) != order_line.uom
        base = LineAssessment(
            line_number=line.line_number,
            item_number=item_number,
            order_line=order_line,
            unit_differs=unit_differs,
            factor=factor,
            factor_source=source,
            billed_cents=line.line_total_cents,
        )
        if factor is None:
            return base
        quantity = Decimal(line.quantity) * factor
        unit_price = Decimal(line.unit_price_cents) / factor
        received = self.rules.received(order_line, line, quantity)
        if self.rules.receiving_open(order_line):
            receiving = "open"
        elif self.rules.receiving_complete(order_line):
            receiving = "complete"
        else:
            receiving = "undefined"
        table = self.inputs.terms.tiers.get(item_number or "")
        price = self.inputs.terms.prices.get(item_number or "")
        if table is not None and str(table.unit) == order_line.uom and quantity == quantity.to_integral_value():
            price_source, section = PriceSource.CONTRACT_TIERS, table.section_id
        elif price is not None and str(price.unit) == order_line.uom:
            price_source, section = PriceSource.CONTRACT_PRICE, price.section_id
        else:
            price_source, section = PriceSource.ORDER_PRICE, None
        assessed = LineAssessment(
            line_number=line.line_number,
            item_number=item_number,
            order_line=order_line,
            unit_differs=unit_differs,
            factor=factor,
            factor_source=source,
            quantity=quantity,
            received=received,
            receiving=receiving,
            billed_cents=line.line_total_cents,
            price_source=price_source,
            price_section=section,
            price_below_order=unit_price < order_line.unit_price_cents,
        )
        entitled = self.entitled(assessed, quantity)
        excess = line.line_total_cents - entitled
        settings = self.book.settings
        # The tolerance is the rate of the line's amount at the price in force, half up, capped (3.4.3).
        tolerance = tolerance_cents(
            Decimal(entitled), Decimal(1), settings.tolerance_basis_points, settings.tolerance_cap_cents
        )
        stale_tier = False
        if price_source == PriceSource.CONTRACT_TIERS and table is not None:
            prices = [tier.unit_price_cents for tier in table.tiers]
            reached = tier_index(table, self.counted_before(table, order_line) + int(quantity))
            if unit_price == unit_price.to_integral_value() and int(unit_price) in prices:
                stale_tier = prices.index(int(unit_price)) < reached
        judged = replace(assessed, entitled_cents=entitled, stale_tier=stale_tier, price_above=excess > tolerance)
        above = judged.price_above and self.inputs.prices_read
        if judged.from_memory and (judged.over_receipt or above):
            # A remembered factor counts only while the line reconciles with it (ADR 0104): one that leaves the line
            # above its receipts or its price may be stale, so the line is what it is without memory, unresolved.
            return replace(
                base,
                factor=None,
                factor_source=None,
                memory_dropped=True,
                memory_dropped_by_price=not judged.over_receipt,
            )
        return judged

    # Charges.
    def charges(self, order: PurchaseOrder | None) -> list[ChargeAssessment]:
        found = []
        terms = self.inputs.terms
        for line in self.facts.lines:
            if line.line_kind == LineKind.FREIGHT:
                part, section = 0, terms.freight.section_id if terms.freight is not None else None
                if terms.freight is not None:
                    billability = terms.freight.billability
                    if billability is FreightBillability.INCLUDED:
                        part = line.line_total_cents
                    elif billability is FreightBillability.BILLABLE_BELOW_LIMIT and order is not None:
                        value = sum(o.quantity * o.unit_price_cents for o in order.lines)
                        part = line.line_total_cents if value >= (terms.freight.limit_cents or 0) else 0
                found.append(ChargeAssessment(line.line_number, LineKind.FREIGHT, line.line_total_cents, part, section))
            elif line.line_kind == LineKind.TAX:
                part, section = 0, terms.tax.section_id if terms.tax is not None else None
                if terms.tax is not None and terms.tax.billability is TaxBillability.NOT_BILLABLE:
                    part = line.line_total_cents
                found.append(ChargeAssessment(line.line_number, LineKind.TAX, line.line_total_cents, part, section))
        return found

    # The whole case.
    def compare(self, order: PurchaseOrder) -> tuple[LineAssessment, ...]:
        return tuple(self.evaluate_line(order, line) for line in self.rules.goods_lines())

    def line_codes(self, lines: Sequence[LineAssessment]) -> list[ExceptionCode]:
        comparable = [line for line in lines if not line.unresolved]
        checks = (
            (ExceptionCode.UNIT_OF_MEASURE, any(line.unit_differs for line in lines)),
            (ExceptionCode.SUPERSEDING_AMENDMENT, any(line.superseding for line in comparable)),
            (ExceptionCode.VOLUME_TIER, any(line.stale_tier for line in comparable)),
            (ExceptionCode.PRICE_ABOVE_CONTRACT, any(line.price_above for line in comparable)),
            (
                ExceptionCode.QUANTITY_OVER_RECEIPT,
                any(line.over_receipt and line.receiving == "complete" for line in comparable),
            ),
            (
                ExceptionCode.PARTIAL_RECEIPT,
                any(line.over_receipt and line.receiving != "complete" for line in comparable),
            ),
        )
        return [code for code, holds in checks if holds]

    def with_registry_rule(self, order: PurchaseOrder, lines: tuple[LineAssessment, ...]) -> tuple[LineAssessment, ...]:
        """The superseding-amendment code from the registry (policy order 4), the same structured fact whether or
        not a candidate section states the item's price in force: a price chain of the registry is governed on
        the invoice date by another document than on the order date, so the order line's price is the price
        of a document that is superseded on the invoice date when it differs from the price in force.

        - The price in force is stated: the order line's price differs from it, so the line is superseding
          and is payable at the price in force (in full when the invoice bills that price, in part when it
          bills the order's superseded price).
        - No candidate section states it (the baseline's rule, desk.baseline.Rules.superseded_order_price):
          the line bills less than its order line, so the invoice carries the price in force and is paid as
          billed.

        Without the superseded documents' text the rule cannot tell that a billed price is the price of an
        amendment that does not govern yet (variant C05-b); that needs the pointer-following round of M5.
        """
        changed = bool(self.registry.changed("price_schedule", order.ordered_on, self.facts.invoice_date))
        if not changed:
            return lines
        revised = []
        for line in lines:
            stated = self.inputs.terms.prices.get(line.item_number or "")
            if line.unresolved or line.order_line is None:
                revised.append(line)
            elif line.price_source == PriceSource.ORDER_PRICE and line.price_below_order:
                revised.append(replace(line, superseding=True, superseding_by_registry=True))
            elif (
                line.price_source == PriceSource.CONTRACT_PRICE
                and stated is not None
                and line.order_line.unit_price_cents != stated.unit_price_cents
            ):
                revised.append(replace(line, superseding=True))
            else:
                revised.append(line)
        return tuple(revised)

    def payable(
        self,
        code: ExceptionCode | None,
        order: PurchaseOrder | None,
        lines: Sequence[LineAssessment],
        charges: Sequence[ChargeAssessment],
        discount: int,
    ) -> tuple[ProposedDecision, int]:
        """The decision and the payable by the row of the code (specification 3.4.1)."""
        if code == ExceptionCode.DUPLICATE:
            return ProposedDecision.REJECT, 0
        holds = code in (ExceptionCode.PO_REFERENCE, ExceptionCode.UNIT_OF_MEASURE, ExceptionCode.PARTIAL_RECEIPT)
        if holds and (order is None or any(line.unresolved for line in lines) or code == ExceptionCode.PARTIAL_RECEIPT):
            return ProposedDecision.HOLD, 0
        reduced = False
        amount = 0
        for line in lines:
            quantity = line.quantity or Decimal(0)
            paid = quantity
            if line.over_receipt and line.receiving == "complete":
                paid, reduced = line.received, True
            if line.superseding_by_registry:
                amount += line.billed_cents if paid == quantity else round_half_up(paid * line.billed_cents / quantity)
            elif line.superseding or line.stale_tier or line.price_above:
                cut = self.entitled(line, paid) if line.order_line is not None else 0
                reduced = reduced or cut < line.billed_cents
                amount += cut
            elif paid == quantity:
                amount += line.billed_cents
            else:
                amount += round_half_up(paid * (Decimal(line.billed_cents) / (quantity or Decimal(1))))
        for charge in charges:
            amount += charge.amount_cents - charge.not_billable_cents
            reduced = reduced or charge.not_billable_cents > 0
        payable = max(amount - self.facts.discount_cents - discount, 0)
        if code is None or code in FULL_PAYMENT_CODES:
            return ProposedDecision.PAY_IN_FULL, payable
        if code in PART_PAYMENT_CODES:
            return ProposedDecision.PAY_IN_PART, payable
        return (ProposedDecision.PAY_IN_PART if reduced else ProposedDecision.PAY_IN_FULL), payable

    def _outcome(self, order: PurchaseOrder) -> tuple[object, ...]:
        lines = self.with_registry_rule(order, self.compare(order))
        codes = self.line_codes(lines)
        charges = self.charges(order)
        decision, amount = self.payable(codes[0] if codes else None, order, lines, charges, 0)
        return (decision, amount, tuple(codes))

    def compared_order(self) -> tuple[PurchaseOrder | None, bool]:
        """The compared order and whether the cited number failed (the matching rule; when several orders
        match and the invoice cites none of them, the baseline's rule: proceed when they all give one result)."""
        cited = self.rules.cited_order()
        if cited is not None and self.rules.matches(cited):
            return cited, False
        candidates = [order for order in self.book.purchase_orders if self.rules.matches(order)]
        if len(candidates) == 1:
            return candidates[0], True
        if candidates and len({self._outcome(order) for order in candidates}) == 1:
            return candidates[0], True
        # M7: the order that the vendor's shipment record of the invoiced delivery names, when it is a candidate.
        named = [order for order in candidates if order.po_number in self.inputs.vendor.named_orders]
        if len(named) == 1:
            return named[0], True
        return None, True

    def assess(self, established: tuple[PurchaseOrder | None, bool] | None = None) -> Assessment:
        """The assessment of the case. established, when given, is the order that the plan's own steps
        established and whether the printed number failed (M4: the payable follows what the plan observed);
        without it the order comes from the matching rule (compared_order)."""
        facts, settings = self.facts, self.book.settings
        order, reference_problem = established if established is not None else self.compared_order()
        satisfied: list[ExceptionCode] = []
        if self.rules.is_duplicate(order):
            satisfied.append(ExceptionCode.DUPLICATE)
        if reference_problem:
            satisfied.append(ExceptionCode.PO_REFERENCE)
        lines = self.with_registry_rule(order, self.compare(order)) if order is not None else ()
        satisfied += self.line_codes(lines)
        charges = self.charges(order)
        if any(charge.not_billable_cents for charge in charges):
            satisfied.append(ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE)
        discount, discount_section = discount_due(self.inputs)
        if discount and facts.discount_cents == 0:
            satisfied.append(ExceptionCode.EARLY_PAYMENT_DISCOUNT)
        if self.inputs.bank_change:
            satisfied.append(ExceptionCode.BANK_DETAILS_CHANGED)
        ordered = [code for code in ORDER if code in satisfied]
        code = ordered[0] if ordered else None
        applied = discount if ExceptionCode.EARLY_PAYMENT_DISCOUNT in ordered else 0
        decision, payable = self.payable(code, order, lines, charges, applied)
        individual = code is not None or facts.total_cents >= settings.threshold_cents or self.inputs.bank_change
        ceiling = None
        if order is not None:
            ceiling = sum(
                round_half_up(line.received * line.order_line.unit_price_cents)
                for line in lines
                if line.order_line is not None
            ) + sum(charge.amount_cents - charge.not_billable_cents for charge in charges)
        return Assessment(
            code=code,
            decision=decision,
            payable_cents=payable,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL if individual else ApprovalRoute.PAYMENT_RUN,
            compared_po=order,
            lines=tuple(lines),
            charges=tuple(charges),
            discount_cents=applied,
            ceiling_cents=ceiling,
            needs=tuple(self.needs(code, lines, charges, discount_section)),
            satisfied=tuple(ordered),
        )

    # Evidence needs (specification 4.5): one governing section per need.
    def price_section(self, item_number: str | None) -> uuid.UUID | None:
        if item_number is None:
            return None
        table = self.inputs.terms.tiers.get(item_number)
        if table is not None:
            return table.section_id
        price = self.inputs.terms.prices.get(item_number)
        return price.section_id if price is not None else None

    def needs(
        self,
        code: ExceptionCode | None,
        lines: Sequence[LineAssessment],
        charges: Sequence[ChargeAssessment],
        discount_section: uuid.UUID | None,
    ) -> list[NeedSection]:
        found: list[NeedSection] = []
        first_charge: LineKind | None = None
        if code is None:
            goods = [str(line.item_number) for line in self.rules.goods_lines() if line.item_number is not None]
            sections = [self.price_section(number) for number in goods]
            known = [section for section in sections if section is not None]
            chosen = max(known, key=known.count) if known else None
            found.append(NeedSection(NeedTopic.PRICE, None, chosen, goods[0] if goods else None))
        elif code == ExceptionCode.FREIGHT_OR_TAX_NOT_BILLABLE:
            charge = next(charge for charge in charges if charge.not_billable_cents)
            first_charge = charge.kind
            topic = NeedTopic.FREIGHT_TERMS if charge.kind == LineKind.FREIGHT else NeedTopic.TAX_TERMS
            found.append(NeedSection(topic, code, charge.section_id, charge=charge.kind))
        elif code == ExceptionCode.EARLY_PAYMENT_DISCOUNT:
            found.append(NeedSection(NeedTopic.PAYMENT_TERMS, code, discount_section))
        elif code in POLICY_TOPICS:
            found.append(NeedSection(NeedTopic.POLICY, code, None))
        else:
            flag = {
                ExceptionCode.UNIT_OF_MEASURE: "unit_differs",
                ExceptionCode.SUPERSEDING_AMENDMENT: "superseding",
                ExceptionCode.VOLUME_TIER: "stale_tier",
                ExceptionCode.PRICE_ABOVE_CONTRACT: "price_above",
            }[code]
            line = next((line for line in lines if getattr(line, flag)), None)
            item = line.item_number if line is not None else None
            found.append(NeedSection(NeedTopic.PRICE, code, self.price_section(item), item))
        for charge in charges:
            if charge.kind != first_charge:
                topic = NeedTopic.FREIGHT_TERMS if charge.kind == LineKind.FREIGHT else NeedTopic.TAX_TERMS
                found.append(NeedSection(topic, None, charge.section_id, charge=charge.kind))
        return found


def default_payment_run(inputs_dates: CaseDates, weekday: int | None) -> CaseDates:
    """The case dates with the scheduled payment run filled from the weekly calendar when it is absent."""
    if inputs_dates.payment_run_date is not None or weekday is None or not 1 <= weekday <= 7:
        return inputs_dates
    run = scheduled_run(inputs_dates.case_date, weekday)
    return CaseDates(inputs_dates.invoice_date, inputs_dates.case_date, inputs_dates.received_date, run)
