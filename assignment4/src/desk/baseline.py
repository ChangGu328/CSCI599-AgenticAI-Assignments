"""The rules-only baseline: TEST-ONLY WIRING, labelled as such (plan Section 7; ADR 0054, item 7).

A decision maker written to win from the structured ledger and the registry, with no model call: the
shape the public accounts-payable samples build (deterministic three-way match, tolerances, a
threshold route, duplicate checks, registry lookups). It runs through the same intake, gate form and
harness as the agent, and the result files name it.

What it reads (desk.baseline_ledger): the ledger rows of schema erp, the registry, and the metadata of
the documents and their sections (kind, label, number, heading, ordinal). It never interprets clause
language: no rule reads a section body for a price, a tier, a discount, a conversion factor or the
billability of a charge. The body of a section is read only after a rule has chosen the section, to
copy the citation's quoted span. Where a class needs clause language (volume tiers, superseding
amendments, early-payment discounts, conversions stated in contract text, freight or tax made not
billable), the baseline applies what the structured data alone supports and loses those cases.

The rules follow the payables policy (test-set specification 3.4.1 to 3.4.3) in the order of its
exception codes; the first code whose definition the facts satisfy is the case's code:

1. duplicate: a paid or queued invoice of the vendor with the same normalized number, or with the
   same purchase order, lines and amounts and an invoice date inside the resubmission window;
   reject, payable 0.
2. po_reference: no cited number, or one that names no matching open purchase order of the vendor;
   the single matching order is compared instead. When several orders match, the vendor's shipment
   record would name one; desk cannot read the vendor's records, so the baseline compares the
   invoice with every candidate and proceeds only when they all give the same result. Hold when no
   order matches or the candidates disagree.
3. unit_of_measure: a line in another unit than its order line; reconciled through a unit-conversion
   row of the ledger for the vendor and item (the only structured source of a factor), hold without
   one.
4. superseding_amendment, as far as the registry shows it: a line bills less than its order line, and
   a price chain of the registry is governed on the invoice date by another document than on the
   order date, so the order carries a superseded price and the invoice the price in force; pay in
   full. An invoice that bills a superseded price, or the price of an amendment that does not govern,
   can be found only from the prices in the contract text: not raised.
5. volume_tier needs the tier table of the contract text: never raised.
6. price_above_contract: the order line's price stands in for the price in force; a line above it by
   more than the tolerance (basis points and cap from erp.company_settings) is paid at that price.
7 and 8. quantity_over_receipt and partial_receipt: received quantities from the goods receipts of
   the order line (returns netted, service confirmations by period), the receiving status from the
   scheduled deliveries, the line's closed flag and the last delivery note.
9 and 10 (freight_or_tax_not_billable, early_payment_discount) need contract text: never raised; a
   charge is paid as billed, which the policy's default makes billable.
11. bank_details_changed: the remit-to differs from the vendor master's current account (intake's
   ledger comparison, carried in the case state).

The route is an individual approval when the case has a code, its total is at or above the threshold
or it carries a bank-detail change; otherwise the payment run. The citations follow the need rule of
the specification (Section 4.5): the section that governs the code (the policy's duplicate, matching,
receipt or bank-change section, found by heading), or the price section of the invoiced items when
there is no code or the code is a price or unit code, and a freight or tax section when the invoice
bills such a charge. The price section is the unit-price section of the vendor's first price
schedule (by label) as the registry resolves it on the invoice date: registered, countersigned,
effective, and not superseded by a document that governs on that date, following superseded-by
entries. Which schedule prices an item is stated only in clause text, so the first schedule is the
baseline's structural guess.
"""

from __future__ import annotations

import datetime
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from .baseline_ledger import (
    BaselineSource,
    Conversion,
    Document,
    Item,
    LedgerBook,
    OrderLine,
    PostedInvoice,
    PostgresBaselineLedger,
    PurchaseOrder,
    Receipt,
    Section,
)
from .state import (
    ApprovalRoute,
    CaseState,
    Citation,
    CodeText,
    DecisionProposal,
    ExceptionCode,
    InvoiceFacts,
    InvoiceLine,
    LedgerCode,
    LineKind,
    ProposedDecision,
)
from .store import Ledger

BASELINE_LABEL = "test-only wiring: rules-only baseline (no model call)"
# The prefixes that the policy's number normalization strips, besides the vendor's initials.
LISTED_PREFIXES = ("PO", "INV")
SPAN_LIMIT = 240

# Section topics, matched on the lower-cased heading: a heading matches a topic when it holds every word
# of one of the topic's alternatives.
DUPLICATES = (("duplicate",),)
MATCHING = (("matching",), ("match",))
RECEIPTS = (("receipt",), ("receiving",))
BANK_CHANGES = (("bank",),)
FREIGHT = (("freight",),)
TAXES = (("tax",),)
UNIT_PRICES = (("unit", "price"), ("replacement",), ("price",))
PREAMBLE = (("parties",), ("definition",), ("scope",))
VOLUME = (("volume",), ("tier",))

ORDER = (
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
POLICY_TOPICS = {
    ExceptionCode.DUPLICATE: DUPLICATES,
    ExceptionCode.PO_REFERENCE: MATCHING,
    ExceptionCode.QUANTITY_OVER_RECEIPT: RECEIPTS,
    ExceptionCode.PARTIAL_RECEIPT: RECEIPTS,
    ExceptionCode.BANK_DETAILS_CHANGED: BANK_CHANGES,
}


def normalize_number(text: str, vendor_name: str) -> str:
    """The policy's number normalization: upper case, no spaces or punctuation, a listed prefix and
    leading zeros removed (test-set specification 3.4.3)."""
    compact = "".join(ch for ch in text.upper() if ch.isascii() and ch.isalnum())
    initials = "".join(ch for ch in vendor_name.upper() if ch.isascii() and ch.isalpha())[:3]
    letters = 0
    while letters < len(compact) and compact[letters].isalpha():
        letters += 1
    if 0 < letters < len(compact) and compact[:letters] in (*LISTED_PREFIXES, initials):
        compact = compact[letters:]
    return compact.lstrip("0")


def round_half_up(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def tolerance_cents(price_in_force: Decimal, quantity: Decimal, basis_points: int, cap_cents: int) -> int:
    """The price tolerance of a line: basis points of its amount at the price in force, half up, capped."""
    return min(cap_cents, round_half_up(price_in_force * quantity * basis_points / Decimal(10_000)))


def _matches(heading: str, topic: Sequence[Sequence[str]]) -> bool:
    lowered = heading.lower()
    return any(all(word in lowered for word in alternative) for alternative in topic)


# Registry rules (test-set specification 3.4.3, governing documents).
def in_effect(document: Document, on: datetime.date) -> bool:
    """Registered, countersigned and effective on the date (from inclusive, to exclusive)."""
    return (
        document.registered
        and document.countersigned
        and document.effective_from is not None
        and document.effective_from <= on
        and (document.effective_to is None or on < document.effective_to)
    )


def governs(
    document: Document, on: datetime.date, by_id: dict[uuid.UUID, Document], seen: frozenset[uuid.UUID] = frozenset()
) -> bool:
    """In effect on the date and not superseded on it by a document of its chain that governs then."""
    if not in_effect(document, on):
        return False
    seen = seen | {document.document_id}
    following = document.superseded_by
    while following is not None and following not in seen:
        successor = by_id.get(following)
        if successor is None:
            return True
        if governs(successor, on, by_id, seen):
            return False
        seen = seen | {following}
        following = successor.superseded_by
    return True


def governing_in_chain(head: Document, on: datetime.date, by_id: dict[uuid.UUID, Document]) -> Document | None:
    """The one document of a superseded-by chain, starting at head, that governs on the date."""
    current: Document | None = head
    seen: set[uuid.UUID] = set()
    while current is not None and current.document_id not in seen:
        if governs(current, on, by_id):
            return current
        seen.add(current.document_id)
        current = by_id.get(current.superseded_by) if current.superseded_by is not None else None
    return None


class Registry:
    """The registry's chains over one vendor's documents: registered heads, and the document that governs a date."""

    def __init__(self, documents: Sequence[Document]) -> None:
        self.documents = tuple(documents)
        self.by_id = {document.document_id: document for document in documents}
        self.successors = {d.superseded_by for d in documents if d.superseded_by is not None}

    def heads(self, kind: str) -> list[Document]:
        """The registered documents of a kind that start a superseded-by chain, in label order."""
        found = [
            d for d in self.documents if d.doc_kind == kind and d.registered and d.document_id not in self.successors
        ]
        return sorted(found, key=lambda d: (d.label, d.document_number))

    def governing(self, head: Document, on: datetime.date) -> Document | None:
        return governing_in_chain(head, on, self.by_id)

    def changed(self, kind: str, before: datetime.date, after: datetime.date) -> list[Document]:
        """The chains of a kind whose governing document on the later date is another than on the earlier one."""
        found = []
        for head in self.heads(kind):
            now = self.governing(head, after)
            if now is not None and now != self.governing(head, before):
                found.append(head)
        return found


@dataclass(frozen=True)
class LineResult:
    """One invoice line compared with its order line, in the order line's unit."""

    line_number: int
    reduction_cents: int = 0
    unit_differs: bool = False
    unit_unresolved: bool = False
    price_above: bool = False
    price_below: bool = False
    over_receipt_complete: bool = False
    over_receipt_open: bool = False


@dataclass(frozen=True)
class Comparison:
    """The invoice compared with one purchase order."""

    lines: tuple[LineResult, ...] = field(default_factory=tuple)

    @property
    def hold(self) -> bool:
        return any(line.unit_unresolved or line.over_receipt_open for line in self.lines)

    @property
    def reduction_cents(self) -> int:
        return sum(line.reduction_cents for line in self.lines)

    def codes(self) -> list[ExceptionCode]:
        found = []
        if any(line.unit_differs for line in self.lines):
            found.append(ExceptionCode.UNIT_OF_MEASURE)
        if any(line.price_above for line in self.lines):
            found.append(ExceptionCode.PRICE_ABOVE_CONTRACT)
        if any(line.over_receipt_complete for line in self.lines):
            found.append(ExceptionCode.QUANTITY_OVER_RECEIPT)
        if any(line.over_receipt_open for line in self.lines):
            found.append(ExceptionCode.PARTIAL_RECEIPT)
        return found

    def outcome(self) -> Outcome:
        return Outcome(
            hold=self.hold,
            reduction_cents=self.reduction_cents,
            codes=tuple(self.codes()),
            price_below=any(line.price_below for line in self.lines),
        )


@dataclass(frozen=True)
class Outcome:
    """What a comparison gives; two candidate orders that give equal outcomes decide the case alike."""

    hold: bool
    reduction_cents: int
    codes: tuple[ExceptionCode, ...]
    price_below: bool


@dataclass(frozen=True)
class Assessment:
    """What the rules found before the decision is written."""

    codes: tuple[ExceptionCode, ...]
    hold: bool
    reject: bool
    reduction_cents: int
    order_date: datetime.date | None = None


class Rules:
    """The rules over one vendor's ledger book; every method is a pure function of the book and the facts."""

    def __init__(self, book: LedgerBook, facts: InvoiceFacts, case_date: datetime.date) -> None:
        self.book = book
        self.facts = facts
        self.case_date = case_date
        self.registry = Registry(book.documents)
        self._items_by_number = {item.item_number: item for item in book.items}
        self._items_by_part = {item.vendor_part_number: item for item in book.items if item.vendor_part_number}

    # Items and orders.
    def item_of(self, line: InvoiceLine) -> Item | None:
        if line.item_number is not None and str(line.item_number) in self._items_by_number:
            return self._items_by_number[str(line.item_number)]
        if line.vendor_part_number is not None:
            return self._items_by_part.get(str(line.vendor_part_number))
        return None

    def goods_lines(self) -> list[InvoiceLine]:
        return [line for line in self.facts.lines if line.line_kind == LineKind.GOODS]

    def normalized(self, number: str) -> str:
        return normalize_number(number, self.book.vendor_name)

    def matches(self, order: PurchaseOrder) -> bool:
        """Open and orders every invoiced item (the vendor is the book's)."""
        ordered = {line.item_id for line in order.lines}
        items = [self.item_of(line) for line in self.goods_lines()]
        return order.status == "open" and all(item is not None and item.item_id in ordered for item in items)

    def cited_order(self) -> PurchaseOrder | None:
        cited = self.facts.po_number_as_billed
        if cited is None:
            return None
        wanted = self.normalized(str(cited))
        return next(
            (order for order in self.book.purchase_orders if wanted and self.normalized(order.po_number) == wanted),
            None,
        )

    def order_line_for(self, order: PurchaseOrder, line: InvoiceLine) -> OrderLine | None:
        item = self.item_of(line)
        if item is None:
            return None
        candidates = [order_line for order_line in order.lines if order_line.item_id == item.item_id]
        if len(candidates) > 1:
            notes = {str(note) for note in line.delivery_note_numbers}
            noted = [
                order_line
                for order_line in candidates
                if any(r.delivery_note_number in notes for r in self.receipts_of(order_line))
            ]
            candidates = noted or candidates
        return min(candidates, key=lambda order_line: order_line.line_no) if candidates else None

    def receipts_of(self, order_line: OrderLine) -> list[Receipt]:
        return [receipt for receipt in self.book.receipts if receipt.po_line_id == order_line.po_line_id]

    # Units.
    def factor(self, item_id: uuid.UUID, billed_unit: str, order_unit: str) -> Decimal | None:
        """Order-line units per billed unit, from a unit-conversion row of the ledger for the vendor and item."""
        rows: Iterable[Conversion] = (row for row in self.book.conversions if row.item_id == item_id)
        for row in rows:
            if row.from_uom == billed_unit and row.to_uom == order_unit:
                return Decimal(row.factor)
            if row.from_uom == order_unit and row.to_uom == billed_unit:
                return Decimal(1) / Decimal(row.factor)
        return None

    # Receipts.
    def received(self, order_line: OrderLine, line: InvoiceLine, billed: Decimal) -> Decimal:
        receipts = self.receipts_of(order_line)
        if line.service_period_start is not None and line.service_period_end is not None:
            confirmed = any(
                receipt.kind == "delivery"
                and receipt.service_period_start == line.service_period_start
                and receipt.service_period_end == line.service_period_end
                for receipt in receipts
            )
            return billed if confirmed else Decimal(0)
        return Decimal(sum(receipt.quantity for receipt in receipts))

    def receiving_open(self, order_line: OrderLine) -> bool:
        return any(
            delivery.po_line_id == order_line.po_line_id
            and delivery.status == "open"
            and delivery.scheduled_on > self.case_date
            for delivery in self.book.scheduled
        )

    def receiving_complete(self, order_line: OrderLine) -> bool:
        if any(d.po_line_id == order_line.po_line_id and d.status == "open" for d in self.book.scheduled):
            return False
        deliveries = [receipt for receipt in self.receipts_of(order_line) if receipt.kind == "delivery"]
        last = max(deliveries, key=lambda r: (r.received_on, r.delivery_note_number)) if deliveries else None
        return order_line.closed_for_receiving or (last is not None and last.delivered_in_full)

    # The comparison of the invoice with one order.
    def compare_line(self, order: PurchaseOrder, line: InvoiceLine) -> LineResult:
        order_line = self.order_line_for(order, line)
        if order_line is None:
            return LineResult(line.line_number, unit_unresolved=True)
        billed_quantity = Decimal(line.quantity)
        billed_price = Decimal(line.unit_price_cents)
        unit_differs = str(line.unit) != order_line.uom
        if unit_differs:
            factor = self.factor(order_line.item_id, str(line.unit), order_line.uom)
            if factor is None:
                return LineResult(line.line_number, unit_differs=True, unit_unresolved=True)
            quantity = billed_quantity * factor
            price = billed_price / factor
        else:
            quantity, price = billed_quantity, billed_price
        settings = self.book.settings
        order_price = Decimal(order_line.unit_price_cents)
        payable_price = price
        price_above = False
        price_below = price < order_price
        if price > order_price:
            excess = (price - order_price) * quantity
            tolerance = tolerance_cents(
                order_price, quantity, settings.tolerance_basis_points, settings.tolerance_cap_cents
            )
            if excess > tolerance:
                price_above = True
                payable_price = order_price
        received = self.received(order_line, line, quantity)
        over_complete = over_open = False
        payable_quantity = quantity
        if quantity > received:
            if self.receiving_open(order_line):
                over_open = True
            elif self.receiving_complete(order_line):
                over_complete = True
                payable_quantity = max(received, Decimal(0))
            else:
                over_open = True
        payable = round_half_up(payable_price * payable_quantity)
        reduction = line.line_total_cents - payable if (price_above or over_complete) else 0
        return LineResult(
            line_number=line.line_number,
            reduction_cents=max(reduction, 0),
            unit_differs=unit_differs,
            price_above=price_above,
            price_below=price_below,
            over_receipt_complete=over_complete,
            over_receipt_open=over_open,
        )

    def compare(self, order: PurchaseOrder) -> Comparison:
        return Comparison(tuple(self.compare_line(order, line) for line in self.goods_lines()))

    # Duplicates.
    def _line_key(self, line: InvoiceLine) -> tuple[object, ...]:
        item = self.item_of(line)
        return (
            item.item_number if item is not None else str(line.item_number),
            Decimal(line.quantity),
            line.unit_price_cents,
            line.service_period_start,
            line.service_period_end,
        )

    def is_duplicate(self, order: PurchaseOrder | None) -> bool:
        number = self.normalized(str(self.facts.vendor_invoice_number))
        if number and any(self.normalized(paid) == number for paid in self.book.paid_numbers):
            return True
        order_numbers = {
            self.normalized(value)
            for value in (order.po_number if order is not None else None, self.facts.po_number_as_billed)
            if value
        }
        lines = Counter(self._line_key(line) for line in self.goods_lines())
        window = self.book.settings.duplicate_window_days
        for posted in self.book.posted:
            if number and self.normalized(posted.vendor_invoice_number) == number:
                return True
            if self._same_content(posted, order_numbers, lines, window):
                return True
        return False

    def _same_content(
        self, posted: PostedInvoice, order_numbers: set[str], lines: Counter[tuple[object, ...]], window: int
    ) -> bool:
        if posted.po_number_as_billed is None or self.normalized(posted.po_number_as_billed) not in order_numbers:
            return False
        if abs((self.facts.invoice_date - posted.invoice_date).days) > window:
            return False
        if (posted.subtotal_cents, posted.total_cents) != (self.facts.subtotal_cents, self.facts.total_cents):
            return False
        posted_lines = Counter(
            (
                line.item_number,
                Decimal(line.quantity or 0),
                line.unit_price_cents,
                line.service_period_start,
                line.service_period_end,
            )
            for line in posted.lines
            if line.line_kind == "goods"
        )
        return posted_lines == lines

    # The assessment in the policy's order.
    def superseded_order_price(self, order: PurchaseOrder, outcome: Outcome) -> bool:
        """A line bills less than its order line, and a price chain of the registry governs the invoice date
        with another document than the one that governed when the order was issued: the order carries the
        price of a document superseded on the invoice date, and the invoice bills the price in force."""
        return outcome.price_below and bool(
            self.registry.changed("price_schedule", order.ordered_on, self.facts.invoice_date)
        )

    def assess(self, bank_change: bool) -> Assessment:
        cited = self.cited_order()
        compared = cited if cited is not None and self.matches(cited) else None
        reference_problem = compared is None
        outcome: Outcome | None = None
        if compared is None:
            candidates = [order for order in self.book.purchase_orders if self.matches(order)]
            outcomes = {self.compare(order).outcome() for order in candidates}
            if len(outcomes) == 1:
                compared = candidates[0]
                outcome = outcomes.pop()
        if self.is_duplicate(compared):
            return Assessment((ExceptionCode.DUPLICATE,), hold=False, reject=True, reduction_cents=0)
        if compared is None:
            return Assessment((ExceptionCode.PO_REFERENCE,), hold=True, reject=False, reduction_cents=0)
        if outcome is None:
            outcome = self.compare(compared).outcome()
        found: list[ExceptionCode] = list(outcome.codes)
        if reference_problem:
            found.append(ExceptionCode.PO_REFERENCE)
        if self.superseded_order_price(compared, outcome):
            found.append(ExceptionCode.SUPERSEDING_AMENDMENT)
        if bank_change:
            found.append(ExceptionCode.BANK_DETAILS_CHANGED)
        first = next((code for code in ORDER if code in found), None)
        return Assessment(
            (first,) if first is not None else (),
            hold=outcome.hold,
            reject=False,
            reduction_cents=outcome.reduction_cents,
            order_date=compared.ordered_on,
        )


class Citations:
    """Chooses the governing sections from document and section metadata, then copies the quoted spans."""

    def __init__(self, book: LedgerBook, source: BaselineSource, on: datetime.date) -> None:
        self.book = book
        self.source = source
        self.on = on
        self.registry = Registry(book.documents)
        self.by_id = self.registry.by_id

    def sections_of(self, document: Document) -> list[Section]:
        found = [section for section in self.book.sections if section.document_id == document.document_id]
        return sorted(found, key=lambda section: section.ordinal)

    def policy_section(self, topic: Sequence[Sequence[str]]) -> Section | None:
        policies = [d for d in self.book.documents if d.doc_kind == "payables_policy"]
        governing = [d for d in policies if governs(d, self.on, self.by_id)] or policies
        for document in governing:
            for section in self.sections_of(document):
                if _matches(section.heading, topic):
                    return section
        return None

    def content_section(self, document: Document, topic: Sequence[Sequence[str]]) -> Section | None:
        """The section of a governing document that holds a topic, or the restated text of an amendment."""
        sections = self.sections_of(document)
        for section in sections:
            if _matches(section.heading, topic) and not _matches(section.heading, VOLUME):
                return section
        if document.doc_kind == "amendment":
            return next((s for s in sections if not _matches(s.heading, PREAMBLE)), None)
        return None

    def price_section(self, heads: Sequence[Document] | None = None) -> Section | None:
        """The unit-price section of the first price chain (by label) that a document governs on the date."""
        for head in self.registry.heads("price_schedule") if heads is None else heads:
            document = self.registry.governing(head, self.on)
            if document is not None:
                section = self.content_section(document, UNIT_PRICES)
                if section is not None:
                    return section
        return None

    def charge_section(self, topic: Sequence[Sequence[str]]) -> Section | None:
        """A freight or tax section: the terms schedule that holds the topic, as its chain governs, or the
        master agreement's section of that heading."""
        for head in self.registry.heads("terms_schedule"):
            if any(_matches(section.heading, topic) for section in self.sections_of(head)):
                document = self.registry.governing(head, self.on)
                if document is not None:
                    section = self.content_section(document, topic)
                    if section is not None:
                        return section
        for head in self.registry.heads("master_agreement"):
            document = self.registry.governing(head, self.on)
            if document is not None:
                section = next((s for s in self.sections_of(document) if _matches(s.heading, topic)), None)
                if section is not None:
                    return section
        return None

    def needed(self, assessment: Assessment, facts: InvoiceFacts) -> list[Section]:
        """One section per need (test-set specification 4.5)."""
        sections: list[Section | None] = []
        code = assessment.codes[0] if assessment.codes else None
        if code in POLICY_TOPICS:
            sections.append(self.policy_section(POLICY_TOPICS[code]))
        elif code == ExceptionCode.SUPERSEDING_AMENDMENT and assessment.order_date is not None:
            changed = self.registry.changed("price_schedule", assessment.order_date, self.on)
            sections.append(self.price_section(changed) or self.price_section())
        else:
            sections.append(self.price_section())
        kinds = {line.line_kind for line in facts.lines}
        if LineKind.FREIGHT in kinds:
            sections.append(self.charge_section(FREIGHT))
        if LineKind.TAX in kinds:
            sections.append(self.charge_section(TAXES))
        unique: dict[uuid.UUID, Section] = {}
        for section in sections:
            if section is not None:
                unique.setdefault(section.section_id, section)
        return list(unique.values())

    def cite(self, section: Section) -> Citation | None:
        """The citation of a chosen section; the span is the start of its stored body, cut at a word end."""
        document = self.by_id.get(section.document_id)
        stored = self.source.section_text(section.section_id)
        if document is None or stored is None:
            return None
        first_line = stored.body.split("\n", 1)[0].rstrip()
        if len(first_line) > SPAN_LIMIT:
            cut = first_line.rfind(" ", 0, SPAN_LIMIT)
            first_line = first_line[: cut if cut > 0 else SPAN_LIMIT].rstrip()
        span = first_line or stored.body[:SPAN_LIMIT]
        verified = bool(span) and span in stored.body and stored.version_hash == document.version_hash
        return Citation(
            document_id=document.document_id,
            version_hash=document.version_hash,
            section_id=section.section_id,
            section_number=LedgerCode(section.section_number),
            quoted_span=CodeText(span),
            verified=verified,
        )


class RulesDecisionMaker:
    """The baseline's decision maker; desk's decide node calls propose and writes the codes and citations."""

    label = BASELINE_LABEL

    def __init__(self, ledger: Ledger | BaselineSource) -> None:
        if isinstance(ledger, Ledger):
            self._source: BaselineSource = PostgresBaselineLedger(ledger.database)
        else:
            self._source = ledger

    def propose(self, state: CaseState) -> DecisionProposal:
        facts = state["facts"]
        item_numbers = sorted({str(line.item_number) for line in facts.lines if line.item_number is not None})
        book = self._source.book(state["vendor_id"], item_numbers)
        case_date = state.get("case_date") or facts.invoice_date
        bank_change = bool(state.get("bank_change"))
        assessment = Rules(book, facts, case_date).assess(bank_change)
        if assessment.reject:
            decision, amount = ProposedDecision.REJECT, 0
        elif assessment.hold:
            decision, amount = ProposedDecision.HOLD, 0
        else:
            amount = max(facts.total_cents - assessment.reduction_cents, 0)
            decision = ProposedDecision.PAY_IN_FULL if amount == facts.total_cents else ProposedDecision.PAY_IN_PART
        individual = bool(assessment.codes) or facts.total_cents >= book.settings.threshold_cents or bank_change
        citations = Citations(book, self._source, facts.invoice_date)
        cited = [citations.cite(section) for section in citations.needed(assessment, facts)]
        return DecisionProposal(
            decision=decision,
            route=ApprovalRoute.INDIVIDUAL_APPROVAL if individual else ApprovalRoute.PAYMENT_RUN,
            amount_cents=amount,
            exception_codes=assessment.codes,
            citations=tuple(citation for citation in cited if citation is not None),
        )
