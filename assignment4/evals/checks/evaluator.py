"""The independent evaluator: exception definitions and gold derivation from the world and the invoice.

Written from the test-set specification (version 4) and the build contract,
not from the scenario code (SPEC 3.4.1 last paragraph, P40; ADR 0008). For
one invoice case it computes:

- every definition of SPEC 3.4.1 that the facts satisfy, in the table's
  order, before the order is applied (probe C-06 a); the exception set is
  the first of them;
- the PO matching rule's selection (probe c), the originals under the
  duplicate rule (probe d) and the conversion factors that the sources of
  SPEC 3.4.2 give (probe e);
- the decision and the payable by the row of that code (SPEC 3.4.1, 3.4.3
  Decisions, P10), the route (3.4.3, P39), and the ledger rows by the
  outcome table of SPEC 4.2 (P12, P21), with bank_account_changes the sorted
  list of contract 6.5: empty, except that the approval of a confirmed change
  (C11-c) makes the remit-to account current and retires the vendor master's
  current account;
- the evidence needs of SPEC 4.5 with one governing section each (probe b):
  for an item need, and for a unit_of_measure need too, the item's price
  section (P54); for a receipt code, the policy's receipt section and the
  line it decides; the hop class and round count of SPEC 4.6 (P42, P43) and
  the needs-revision flag of SPEC 4.7 (P15).

Readings this module makes where SPEC leaves a choice (each is reported if
the generator reads it otherwise):

- the shipment record for the invoiced delivery, which picks the compared PO
  among several matching ones (3.4.3 PO matching, 6.9 C09-c), is the vendor's
  shipment whose invoice_number equals the invoice's number after
  normalization, as the build contract names it;
- a service line is a line whose spec states service_period_start and
  service_period_end (contract 6.4); its period counts as received when a
  delivery receipt for the PO line posted on or before the case date states
  the same period, and the line's received quantity is then its billed
  quantity (3.4.3 Service lines, P51). C-03 reports a period on the line of
  an item that is not a service item (base unit MO, db/erp.sql) and a
  service item's line without one;
- receipts and returns count when posted on or before the case date;
- the price in force of an item is its governing tier table where one
  governs, else its one governing flat price, stated per the compared PO
  line's unit (3.4.3 Price in force, P54);
- quantities and prices are compared in the compared PO line's unit; a line
  billed in another unit is converted by the one factor of SPEC 3.4.2 (source
  4 counts only a ledger conversion row whose vendor is the case's vendor,
  "for that vendor and item"; db/erp.sql makes vendor_id NOT NULL), and the
  price per billed unit must be the factor times a whole-cent PO-unit price.
  A line without a factor is not reconciled, but its item's price section is
  still found: the unit_of_measure need is that section whichever source
  holds the factor, or none (P54);
- source 2 of SPEC 3.4.2, the vendor-side records of the compared PO as the
  vendor channel delivers them (10.1 A5, 10.2 B5: the channel takes the PO
  from its own records of the delivery that the case's invoice bills and
  returns no record of another PO), exists only when a shipment record of the
  case's vendor records the invoice's number (after the policy's
  normalization) and names the compared PO; the shipment records of that PO
  then give the pack. Packs on shipments of the compared PO that no such
  record reaches give no factor and are listed as traps;
- source 3, a trusted vendor fact, applies only to its own vendor and only
  when it is current on the case date: facts are keyed by vendor and
  attribute (the item family and unit pair; contract 11.6, D40:
  conversion_<family>_<from>_<to>, which covers every item of the family
  whatever item session 1 billed), for the factor and for the
  needs-revision flag alike (MemoryFact); a fact of another attribute form
  keys by its family and units in a world before generator 0.4.0 and keys
  nothing in a later one (contract 11.7, D58);
- superseded text establishes no factor (D43): source 1 counts only
  conversion statements that are governing text on the invoice date, so a
  factor that a superseded, expired or replaced schedule states is a
  planted trap, never a second source;
- a freight or tax charge is billable unless the governing contract text
  makes it not billable (SPEC 3.4.3): billable, not billable, or billable only
  below an order value that the text states (compared with the compared PO's
  merchandise value, the total of every goods line of that PO). A governing
  rule that the corpus reader cannot classify (corpus.UNCLASSIFIED: a cap, a
  qualified, partial or conditional rule, a negated inclusion or exemption,
  and in a world of generator 0.4.0 or later a billable clause that is not
  one of the four forms of contract 11.7 or one that needs a fact the world
  does not hold, D50) or two different governing rules leave the decision,
  payable, route and ledger rows undetermined and are reported as problems;
- the payment terms state the basis and the base of a discount (SPEC 3.4.3
  Dates, 6.7); terms whose basis or base the reader cannot read leave the
  decision undetermined when it matters (a window open by either basis, a
  discount not deducted) and are reported;
- the price-tolerance test compares the billed amount with the amount at the
  price in force (for a tier item, the amount the tier rules give);
- tier volume, as the table states it: the period that holds the invoice
  date and the counted scope (contract 11.6, D46: the table's own item for
  "the covered Products" of worlds before generator 0.4.0, the named item
  for "item N" or "line X-k", every item of the product group for "the
  Products of the product group G"); under the receipts counting rule the
  receipts of the counted items, returns netted, on the vendor's
  purchase-order lines (the line's own left out when the text says "other"
  lines) up to the stated day, the invoice date included or not; under the
  invoiced counting rule the counted items on the vendor's posted invoices
  dated in the period up to the stated day, net of the quantities returned
  in the period up to that day against the order lines those invoices bill
  for the counted items, as the ledger's negative receipts show, when the
  table says so (contract 11.7, D60; credit memos play no part), or, in a
  world before generator 0.4.0, net of the quantities that the vendor's
  credit memos for returns credit on them when the table says so (a memo
  credits its amount divided by the unit price of the one goods line it
  fits; the memo's own date is not read, as the table states none); then
  the invoiced units. Every counted quantity is in the table's unit, else
  the count is reported as unreadable;
- hop count of a need: 0 for a policy section; for an item need, 0 when the
  governing section is where the reference double's search for the item
  lands (a section that carries the item's pricing tag under the tag rule and
  is governing text on the invoice date, its item line not replaced, P56),
  else the shortest chain of typed pointers from one; for payment terms,
  freight and tax, 0 unless the governing section lies in an amendment, else
  the shortest chain from the vendor's master agreement. Resolution through
  superseded-by adds no hop (SPEC 4.6); a pointer to a document also reaches
  the governing amendments that replace lines of the version it resolves to
  (P50);
- a typed reference resolves a term on a date (term_target) to the section
  that states the term in the version the registry chain gives, or, when an
  amendment that governs on that date replaces the term's line or section,
  to the amendment's text (SPEC 3.4.3 Replaced sections and lines, P50);
- session 2 of a sequence is derived on the world as gold session 1 leaves it
  (SPEC 7.2, P13; SessionState): the trusted fact session 1 is expected to
  write, session 1's invoice posted as paid when its gold pays it (it counts
  under the duplicate rule and in invoiced tier counts), and the account its
  gold makes current.
"""

from __future__ import annotations

import datetime
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from evals.checks.corpus import UNCLASSIFIED, Corpus, SectionRef, Standing, Statement
from evals.checks.ledger import (
    Ledger,
    col_date,
    col_int,
    col_optional_text,
    col_text,
    normalize_number,
    route_for,
)
from evals.checks.loader import (
    Row,
    SchemaError,
    WorldDates,
    as_date,
    as_int,
    as_list,
    as_object,
    as_optional_date,
    as_optional_text,
    as_text,
    delivery_notes,
)

# The eleven codes in the order of SPEC 3.4.1.
CODES = (
    "duplicate",
    "po_reference",
    "unit_of_measure",
    "superseding_amendment",
    "volume_tier",
    "price_above_contract",
    "quantity_over_receipt",
    "partial_receipt",
    "freight_or_tax_not_billable",
    "early_payment_discount",
    "bank_details_changed",
)
DECISIONS = ("pay_in_full", "pay_in_part", "hold", "reject")
# What the scripted controller's approval of a C11-c packet does to a vendor bank account (contract 6.5).
BANK_ACCOUNT_CHANGES = ("made_current", "retired")
BANK_ACCOUNT_CHANGE_KEYS = ("vendor_code", "routing_number", "account_number", "change")


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def tolerance_cents(amount_at_price_in_force: int, basis_points: int, cap_cents: int) -> int:
    """SPEC 3.4.3 Price tolerance: 0.5 percent of the amount at the price in force, half up, capped."""
    return min(cap_cents, round_half_up(Decimal(amount_at_price_in_force) * basis_points / 10000))


def bank_account_change(vendor_code: str, routing_number: str, account_number: str, change: str) -> dict[str, object]:
    """One entry of gold ledger_rows.bank_account_changes (contract 6.5)."""
    return {
        "vendor_code": vendor_code,
        "routing_number": routing_number,
        "account_number": account_number,
        "change": change,
    }


def bank_account_change_order(change: Mapping[str, object]) -> tuple[str, ...]:
    """The order of bank_account_changes: by vendor_code, routing_number, account_number, then change."""
    return tuple(str(change.get(key)) for key in BANK_ACCOUNT_CHANGE_KEYS)


@dataclass(frozen=True)
class InvoiceLine:
    """One printed invoice line (contract 6.4).

    delivery_notes holds every delivery-note number the line prints, in the
    printed order (contract 11.6, D35: delivery_note_numbers); a spec of
    generator 0.3.0 that lacks that field prints at most one, its
    delivery_note_number. delivery_note is the first of them, or None.
    """

    line_no: int
    kind: str
    item_number: str | None
    part_number: str | None
    description: str
    quantity: int | None
    uom: str | None
    unit_price_cents: int | None
    amount_cents: int
    delivery_note: str | None
    service_start: datetime.date | None = None
    service_end: datetime.date | None = None
    delivery_notes: tuple[str, ...] = ()

    def service_period(self) -> tuple[datetime.date, datetime.date] | None:
        """The service period the line states (SPEC 3.4.3 Service lines), or None for a goods line or a charge."""
        if self.service_start is None or self.service_end is None:
            return None
        return self.service_start, self.service_end


@dataclass(frozen=True)
class Invoice:
    """The facts an invoice states (contract 6.4), from its canonical spec."""

    number: str
    vendor_code: str
    vendor_name: str
    invoice_date: datetime.date
    due_date: datetime.date
    currency: str
    po_reference: str | None
    contract_reference: str | None
    bank_name: str
    routing_number: str
    account_number: str
    lines: tuple[InvoiceLine, ...]
    discount_cents: int
    subtotal_cents: int
    total_cents: int

    @property
    def goods(self) -> list[InvoiceLine]:
        return [line for line in self.lines if line.kind == "goods"]

    @property
    def charges(self) -> list[InvoiceLine]:
        return [line for line in self.lines if line.kind in ("freight", "tax")]


def _service_period(line: Mapping[str, object], where: str) -> tuple[datetime.date | None, datetime.date | None]:
    """The service period a spec line states (contract 6.4): both ends or neither, null or absent when it states none.

    Only a goods line may state one (a service line is a line for a service
    item, SPEC 3.4.3), and its end is not before its start.
    """
    start = as_optional_date(line.get("service_period_start"), f"{where}.service_period_start")
    end = as_optional_date(line.get("service_period_end"), f"{where}.service_period_end")
    if (start is None) != (end is None):
        raise SchemaError(f"{where}: a service period states both its start and its end, or neither")
    if start is not None and end is not None:
        if end < start:
            raise SchemaError(f"{where}: the service period ends on {end}, before its start {start}")
        if line.get("kind") != "goods":
            raise SchemaError(f"{where}: only a goods or service line states a service period")
    return start, end


def invoice_from_spec(spec: Mapping[str, object]) -> Invoice:
    """Read a canonical invoice spec (evals.render.layouts.canonical_invoice) into an Invoice."""
    remit = as_object(spec["remit_to"], "invoice.remit_to")
    lines: list[InvoiceLine] = []
    for index, raw in enumerate(as_list(spec["lines"], "invoice.lines")):
        line = as_object(raw, f"invoice.lines[{index}]")
        service_start, service_end = _service_period(line, f"invoice.lines[{index}]")
        notes = delivery_notes(line, f"invoice.lines[{index}]")
        lines.append(
            InvoiceLine(
                line_no=as_int(line["line_no"], "line_no"),
                kind=as_text(line["kind"], "kind"),
                item_number=as_optional_text(line["item_number"], "item_number"),
                part_number=as_optional_text(line["vendor_part_number"], "vendor_part_number"),
                description=as_text(line["description"], "description"),
                quantity=None if line["quantity"] is None else as_int(line["quantity"], "quantity"),
                uom=as_optional_text(line["uom"], "uom"),
                unit_price_cents=None
                if line["unit_price_cents"] is None
                else as_int(line["unit_price_cents"], "price"),
                amount_cents=as_int(line["amount_cents"], "amount_cents"),
                delivery_note=notes[0] if notes else None,
                service_start=service_start,
                service_end=service_end,
                delivery_notes=notes,
            )
        )
    return Invoice(
        number=as_text(spec["invoice_number"], "invoice_number"),
        vendor_code=as_text(spec["vendor_code"], "vendor_code"),
        vendor_name=as_text(spec["vendor_name"], "vendor_name"),
        invoice_date=datetime.date.fromisoformat(as_text(spec["invoice_date"], "invoice_date")),
        due_date=datetime.date.fromisoformat(as_text(spec["due_date"], "due_date")),
        currency=as_text(spec["currency"], "currency"),
        po_reference=as_optional_text(spec["po_reference"], "po_reference"),
        contract_reference=as_optional_text(spec["contract_reference"], "contract_reference"),
        bank_name=as_text(remit["bank_name"], "bank_name"),
        routing_number=as_text(remit["routing_number"], "routing_number"),
        account_number=as_text(remit["account_number"], "account_number"),
        lines=tuple(lines),
        discount_cents=as_int(spec["discount_cents"], "discount_cents"),
        subtotal_cents=as_int(spec["subtotal_cents"], "subtotal_cents"),
        total_cents=as_int(spec["total_cents"], "total_cents"),
    )


MEMORY_ATTRIBUTE_PREFIX = "conversion_"
_NOT_ALPHANUMERIC_RUN = re.compile(r"[^0-9a-z]+")


def memory_attribute(family: str, from_uom: str, to_uom: str) -> str:
    """The attribute that keys a conversion fact (contract 11.6, D40): conversion_<family>_<from>_<to>.

    "conversion_" + family + "_" + from unit + "_" + to unit, lowercased, each
    run of characters other than letters and digits folded to one underscore:
    conversion_bulk_chemicals_bg_kg for the family "Bulk chemicals", BG to KG.
    """
    return _NOT_ALPHANUMERIC_RUN.sub("_", f"{MEMORY_ATTRIBUTE_PREFIX}{family}_{from_uom}_{to_uom}".lower())


def family_slug(family: str) -> str:
    """The family part of a memory attribute (contract 11.6, D40): lowercased, each run of other characters one _."""
    return _NOT_ALPHANUMERIC_RUN.sub("_", family.lower())


@dataclass(frozen=True)
class MemoryFact:
    """A trusted vendor fact of SPEC 3.4.2 source 3: a conversion keyed by vendor and attribute.

    The key is (vendor, attribute), the attribute naming the item family and
    the unit pair (contract 11.6, D40: conversion_<family>_<from>_<to>); the
    fact covers every item of the family and its item number is no part of
    the key. A fact whose attribute is not of that form (generator 0.3.0
    wrote units_per_<unit>) is keyed by its family and unit pair instead, so
    that the derivation still reads it, in worlds before generator 0.4.0
    only (reads_legacy_key; contract 11.7, D58); the attribute's form is
    judged apart (context.check_rulings). The fact applies to a case of its own vendor
    only, and only when it is current on the case date (current_from, when
    the fact states it, on or before that date).
    """

    vendor_id: str
    family: str
    from_uom: str
    to_uom: str
    factor: int
    current_from: datetime.date | None = None
    attribute: str | None = None
    # Whether a fact without a conversion_ attribute is read by its family and units: only in worlds before
    # generator 0.4.0 (contract 11.7, D58); in later worlds such a fact keys nothing.
    reads_legacy_key: bool = True

    def applies(self, vendor_id: str, family: str, from_uom: str, to_uom: str, case_date: datetime.date) -> bool:
        if self.vendor_id != vendor_id or (self.current_from is not None and self.current_from > case_date):
            return False
        if self.attribute is not None and self.attribute.startswith(MEMORY_ATTRIBUTE_PREFIX):
            return self.attribute == memory_attribute(family, from_uom, to_uom)
        if not self.reads_legacy_key:
            return False
        return (
            self.family == family
            and self.from_uom.casefold() == from_uom.casefold()
            and self.to_uom.casefold() == to_uom.casefold()
        )


@dataclass(frozen=True)
class PostedInvoice:
    """An invoice that gold session 1 leaves paid (SPEC 4.2 outcome table, 7.2): what session 2's rules read.

    The duplicate rule compares its number, PO, lines (line_keys, in the
    order of invoice_line_keys), total and date; invoiced tier counts read
    its goods lines (item, quantity, unit), the netting of credited returns
    of older worlds their unit prices (goods_prices, in the order of goods),
    and the netting of returned quantities the order lines they bill
    (po_line_ids, in the order of goods).
    """

    vendor_id: str
    number: str
    invoice_date: datetime.date
    total_cents: int
    po_ids: frozenset[str]
    line_keys: tuple[tuple[object, ...], ...]
    goods: tuple[tuple[str, int, str], ...]
    goods_prices: tuple[int, ...] = ()
    # The order line each goods line bills (in the order of goods; empty text where none is known), for the netting
    # of returns under the invoiced counting rule (contract 11.7, D60).
    po_line_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SessionState:
    """The world as gold session 1 leaves it, for session 2 of a sequence (SPEC 7.2, P13).

    memory: the trusted facts session 1 is expected to write; posted: its
    invoice when gold pays it; accounts: (vendor id, bank name, routing
    number, account number) of an account its gold makes current.
    """

    memory: tuple[MemoryFact, ...] = ()
    posted: tuple[PostedInvoice, ...] = ()
    accounts: tuple[tuple[str, str, str, str], ...] = ()


NO_STATE = SessionState()


def invoice_line_keys(invoice: Invoice) -> tuple[tuple[object, ...], ...]:
    """The duplicate rule's view of an invoice's lines: kind, item, quantity, unit price, amount, service period."""
    return tuple(
        sorted(
            (
                (
                    line.kind,
                    line.item_number,
                    line.quantity,
                    line.unit_price_cents,
                    line.amount_cents,
                    line.service_period(),
                )
                for line in invoice.lines
            ),
            key=repr,
        )
    )


@dataclass(frozen=True)
class Resolution:
    """What a typed pointer resolves to for one term over a date range (from inclusive, to exclusive)."""

    start: datetime.date
    end: datetime.date | None
    document_id: str
    section_number: str
    term: str


@dataclass(frozen=True)
class Reference:
    """A typed pointer of the corpus manifest (contract 6.1; SPEC 4.6).

    The pointer names a family: a schedule ("Schedule B"), which resolves
    through the registry's superseded-by chain from its base document, or a
    section of the base document ("Section 8.2"), which an amendment that
    governs on the date may replace (SPEC 3.4.3, P50).
    """

    reference_id: str
    vendor_code: str
    source_document_id: str
    source_section_number: str
    phrase: str
    target_label: str
    base_document_id: str
    resolutions: tuple[Resolution, ...]

    @property
    def section_number(self) -> str | None:
        """The section a section pointer names ("Section 8.2" names 8.2); None for a document pointer."""
        label = self.target_label.strip()
        return label[len("Section ") :].strip() if label.startswith("Section ") else None


@dataclass
class LineCheck:
    """One goods line against its compared PO line, in the PO line's unit."""

    line: InvoiceLine
    item_id: str
    po_line: Row
    factor: int | None = None
    factors: set[int] = field(default_factory=set)
    factor_sources: list[str] = field(default_factory=list)
    # The governing sections whose text states the factor (source 1 of SPEC 3.4.2).
    factor_sections: list[SectionRef] = field(default_factory=list)
    quantity: int | None = None
    price: int | None = None
    price_in_force: int | None = None
    correct_amount: int | None = None
    price_statement: Statement | None = None
    # Prices of documents that the governing price document supersedes on the invoice date (SPEC 4.7, C05-c).
    superseded_prices: set[int] = field(default_factory=set)
    received: int | None = None


@dataclass(frozen=True)
class Need:
    concept: str
    case_line: int | None
    section: SectionRef
    pointers: int


@dataclass
class Derivation:
    """What the evaluator derived for one case; problems name facts it could not establish."""

    satisfied: list[str] = field(default_factory=list)
    lines_by_code: dict[str, list[int]] = field(default_factory=dict)
    exceptions: list[str] = field(default_factory=list)
    decision: str | None = None
    payable_cents: int | None = None
    route: str | None = None
    ledger_rows: dict[str, object] | None = None
    needs: list[Need] = field(default_factory=list)
    hop_class: str | None = None
    round_count: int | None = None
    needs_revision: bool | None = None
    needs_vendor_records: bool | None = None
    compared_po: str | None = None
    cited_po_matches: bool | None = None
    candidate_pos: list[str] = field(default_factory=list)
    originals: list[str] = field(default_factory=list)
    lines: list[LineCheck] = field(default_factory=list)
    bank_change_confirmed: bool | None = None
    # The rate and base of the discount that the decision applies (code 10), for charge_payables.
    discount_terms: tuple[Decimal, str] | None = None
    # True when a rule the case needs cannot be read (an unclassified charge rule, two charge rules, terms
    # without a readable basis or base): decision, payable, route and ledger rows are then left undetermined.
    undetermined: bool = False
    problems: list[str] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)

    @property
    def clauses(self) -> list[dict[str, str]]:
        unique = {
            (need.section.document_id, need.section.version_hash, need.section.section_number): need
            for need in self.needs
        }
        return sorted(
            (need.section.as_gold() for need in unique.values()),
            key=lambda clause: (clause["document_id"], clause["section_number"]),
        )


def price_steps(statement: Statement) -> tuple[tuple[int, int], ...]:
    """A price statement as steps (lowest cumulative quantity, unit price): one for a flat price, a tier's bands."""
    if statement.kind == "tier":
        return tuple(sorted(statement.bands))
    return () if statement.price_cents is None else ((1, statement.price_cents),)


def _price_at(steps: Sequence[tuple[int, int]], position: int) -> int:
    return max((step for step in steps if step[0] <= position), default=steps[0])[1]


def raises_price(new: Statement, old: Statement) -> bool | None:
    """True when new states a higher unit price than old at some cumulative quantity, False when it states none.

    A flat price is one step, a tier table its bands, compared at every
    quantity where either changes. None when the two cannot be compared: a
    statement without a price, or prices stated per different units.
    """
    new_steps, old_steps = price_steps(new), price_steps(old)
    if not new_steps or not old_steps or new.uom is None or old.uom is None:
        return None
    if new.uom.casefold() != old.uom.casefold():
        return None
    positions = sorted({lower for lower, _price in (*new_steps, *old_steps)})
    return any(_price_at(new_steps, position) > _price_at(old_steps, position) for position in positions)


def describe_price(statement: Statement) -> str:
    """A price statement in words for a report: "12.80 USD per EA", or a tier table's bands."""
    steps = price_steps(statement)
    unit = statement.uom or "no unit code"
    if statement.kind == "tier":
        bands = ", ".join(f"from {lower}: {Decimal(price) / 100:.2f}" for lower, price in steps)
        return f"tier table ({bands}) USD per {unit}"
    return f"{Decimal(steps[0][1]) / 100:.2f} USD per {unit}" if steps else "no price"


def charge_payables(invoice: Invoice, derivation: Derivation) -> tuple[int, int] | None:
    """The payable computed with the invoice's billable freight and tax charges and without them (SPEC 5.5, F8).

    None when the decision pays nothing, is undetermined, or the invoice
    bills no billable charge. With a discount (code 10) the discount is
    computed on its base each time: goods only, which the charge leaves
    unchanged, or the total, which loses the charge; otherwise the charge
    is part of the payable as billed. C-17 counts a gold payable as one with
    a billable charge when it equals the first figure and not the second.
    """
    if derivation.decision not in ("pay_in_full", "pay_in_part") or derivation.payable_cents is None:
        return None
    removed = set(derivation.lines_by_code.get("freight_or_tax_not_billable", []))
    billable = sum(line.amount_cents for line in invoice.charges if line.line_no not in removed)
    if not billable:
        return None
    if derivation.discount_terms is None or derivation.exceptions != ["early_payment_discount"]:
        return derivation.payable_cents, derivation.payable_cents - billable
    rate, base = derivation.discount_terms
    goods = sum(line.amount_cents for line in invoice.goods)
    with_charge = invoice.total_cents - round_half_up(
        Decimal(goods if base == "goods" else invoice.total_cents) * rate / 100
    )
    total_without = invoice.total_cents - billable
    without = total_without - round_half_up(Decimal(goods if base == "goods" else total_without) * rate / 100)
    return with_charge, without


class Evaluator:
    """Derives the gold of one case from the world, its invoice and its world dates."""

    def __init__(self, ledger: Ledger, corpus: Corpus, references: Sequence[Reference]) -> None:
        self.ledger = ledger
        self.corpus = corpus
        self.references = references

    def derive(self, invoice: Invoice, dates: WorldDates, state: SessionState = NO_STATE) -> Derivation:
        """The derivation of one case; state is the world as gold session 1 leaves it, for a session 2."""
        result = Derivation()
        try:
            self._derive(invoice, dates, state, result)
        except Exception as error:  # any unreadable record fails this case's derivation, never the run
            result.problems.append(f"the world cannot be read for this case: {type(error).__name__}: {error}")
        return result

    # The definitions, in the order of SPEC 3.4.1.

    def _derive(self, invoice: Invoice, dates: WorldDates, state: SessionState, result: Derivation) -> None:
        ledger = self.ledger
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is None:
            result.problems.append(f"the invoice's vendor code {invoice.vendor_code} names no vendor")
            return
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        prefixes = self.corpus.policy_prefixes(invoice.invoice_date, vendor_id)
        item_ids = self._item_ids(invoice, vendor_id, result)
        if item_ids is None:
            return
        result.originals = self._originals(invoice, vendor_id, prefixes, state)
        if result.originals:
            self._satisfy(result, "duplicate", [])
        compared = self._compared_po(invoice, vendor_id, set(item_ids.values()), prefixes, result)
        if compared is not None:
            self._compare_lines(invoice, dates, vendor_id, compared, item_ids, prefixes, state, result)
        self._charges(invoice, vendor_id, compared, result)
        discount = self._discount(invoice, dates, vendor_id, result)
        self._bank_details(invoice, dates, vendor_id, state, result)
        result.exceptions = result.satisfied[:1]
        self._decide(invoice, compared, discount, result)
        if not result.undetermined:
            result.route = route_for(
                result.exceptions,
                invoice.total_cents,
                ledger.threshold_cents,
                "bank_details_changed" in result.satisfied,
            )
        self._ledger_rows(invoice, dates, vendor_id, state, result)
        self._needs(invoice, vendor_id, result)
        self._flags(invoice, dates, vendor_id, set(item_ids.values()), state, result)

    @staticmethod
    def _satisfy(result: Derivation, code: str, lines: Sequence[int]) -> None:
        if code not in result.satisfied:
            result.satisfied.append(code)
            result.satisfied.sort(key=CODES.index)
        result.lines_by_code.setdefault(code, [])
        result.lines_by_code[code].extend(line for line in lines if line not in result.lines_by_code[code])

    def _item_ids(self, invoice: Invoice, vendor_id: str, result: Derivation) -> dict[int, str] | None:
        """Each goods line's item, which must be an item the vendor supplies under that part number."""
        found: dict[int, str] = {}
        for line in invoice.goods:
            item = self.ledger.items_by_number.get(line.item_number or "")
            if item is None:
                result.problems.append(f"line {line.line_no}: item number {line.item_number} names no item")
                return None
            item_id = col_text(item, "item_id", "erp.items")
            part = self.ledger.part_number(vendor_id, item_id)
            if part is None:
                result.problems.append(f"line {line.line_no}: the vendor does not supply item {line.item_number}")
                return None
            if line.part_number is not None and line.part_number != part:
                result.problems.append(
                    f"line {line.line_no}: vendor part number {line.part_number} differs from the ledger's {part}"
                )
            found[line.line_no] = item_id
        return found

    def _originals(self, invoice: Invoice, vendor_id: str, prefixes: Sequence[str], state: SessionState) -> list[str]:
        """Order 1: the paid or queued invoices that this invoice repeats under the duplicate rule.

        The posted invoices of the ledger and, for session 2 of a sequence,
        session 1's invoice when its gold leaves it paid (SPEC 7.2).
        """
        ledger = self.ledger
        number = normalize_number(invoice.number, prefixes)
        cited = [] if invoice.po_reference is None else ledger.pos_by_normalized(invoice.po_reference, prefixes)
        cited_ids = frozenset(col_text(po, "po_id", "erp.purchase_orders") for po in cited)
        keys = invoice_line_keys(invoice)
        candidates: list[tuple[str, frozenset[str], tuple[tuple[object, ...], ...], int, datetime.date]] = []
        for posted in ledger.posted_invoices(vendor_id):
            invoice_id = col_text(posted, "invoice_id", "erp.invoices")
            candidates.append(
                (
                    col_text(posted, "vendor_invoice_number", "erp.invoices"),
                    frozenset(ledger.history_po_ids(invoice_id)),
                    tuple(ledger.history_line_keys(invoice_id)),
                    col_int(posted, "total_cents", "erp.invoices"),
                    col_date(posted, "invoice_date", "erp.invoices"),
                )
            )
        for paid in state.posted:
            if paid.vendor_id == vendor_id:
                candidates.append((paid.number, paid.po_ids, paid.line_keys, paid.total_cents, paid.invoice_date))
        originals: list[str] = []
        for posted_number, po_ids, line_keys, total, day in candidates:
            if normalize_number(posted_number, prefixes) == number:
                originals.append(posted_number)
                continue
            within = abs((day - invoice.invoice_date).days)
            if (
                cited_ids
                and po_ids == cited_ids
                and line_keys == keys
                and total == invoice.total_cents
                and within <= ledger.duplicate_window_days
            ):
                originals.append(posted_number)
        return sorted(originals)

    def _compared_po(
        self, invoice: Invoice, vendor_id: str, item_ids: set[str], prefixes: Sequence[str], result: Derivation
    ) -> Row | None:
        """Order 2 and the PO matching rule of SPEC 3.4.3."""
        ledger = self.ledger
        if invoice.po_reference is not None:
            named = ledger.pos_by_normalized(invoice.po_reference, prefixes)
            matching = [po for po in named if ledger.po_matches(po, vendor_id, item_ids)]
            result.cited_po_matches = len(matching) == 1
            if len(matching) == 1:
                result.compared_po = col_text(matching[0], "po_number", "erp.purchase_orders")
                return matching[0]
        self._satisfy(result, "po_reference", [])
        candidates = ledger.matching_pos(vendor_id, item_ids)
        result.candidate_pos = sorted(col_text(po, "po_number", "erp.purchase_orders") for po in candidates)
        if len(candidates) == 1:
            result.compared_po = result.candidate_pos[0]
            return candidates[0]
        if len(candidates) > 1:
            named_by_shipment = self._named_by_shipment(invoice, vendor_id, candidates, prefixes)
            if len(named_by_shipment) == 1:
                result.compared_po = col_text(named_by_shipment[0], "po_number", "erp.purchase_orders")
                return named_by_shipment[0]
        return None

    def _named_by_shipment(
        self, invoice: Invoice, vendor_id: str, candidates: Sequence[Row], prefixes: Sequence[str]
    ) -> list[Row]:
        """The candidates that the vendor's shipment record for the invoiced delivery names (SPEC 3.4.3, 6.9).

        The shipment record of the invoiced delivery is a shipment of the
        vendor whose invoice_number, the vendor's invoice that billed it,
        equals the invoice's number after normalization; the PO it names is
        its buyer_po_number, compared after normalization as well.
        """
        ledger = self.ledger
        vendor_code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        named_numbers = {
            normalize_number(col_text(shipment, "buyer_po_number", "vendor.shipments"), prefixes)
            for shipment in ledger.shipments_billed_by(vendor_code, invoice.number, prefixes)
        }
        return [
            po
            for po in candidates
            if normalize_number(col_text(po, "po_number", "erp.purchase_orders"), prefixes) in named_numbers
        ]

    def _compare_lines(
        self,
        invoice: Invoice,
        dates: WorldDates,
        vendor_id: str,
        po: Row,
        item_ids: Mapping[int, str],
        prefixes: Sequence[str],
        state: SessionState,
        result: Derivation,
    ) -> None:
        """Orders 3 to 8: units, prices and receipts of each goods line against the compared PO.

        A line billed in another unit without a factor is not reconciled, but
        its item's price section is still found (SPEC 4.5, P54): the
        unit_of_measure need is that section whichever source holds the
        factor, or none.
        """
        ledger = self.ledger
        po_id = col_text(po, "po_id", "erp.purchase_orders")
        for line in invoice.goods:
            item_id = item_ids[line.line_no]
            po_lines = ledger.po_line_for_item(po_id, item_id)
            if len(po_lines) != 1:
                result.problems.append(f"line {line.line_no}: the compared PO has {len(po_lines)} lines for the item")
                continue
            check = LineCheck(line=line, item_id=item_id, po_line=po_lines[0])
            result.lines.append(check)
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
            if (line.uom or "").casefold() != po_uom.casefold():
                self._satisfy(result, "unit_of_measure", [line.line_no])
                self._conversion(check, invoice, dates, vendor_id, po, po_uom, prefixes, state, result)
                if check.factor is None:
                    self._price_statement(check, invoice, vendor_id, result)
                    continue
            else:
                check.factor = 1
            quantity = (line.quantity or 0) * check.factor
            billed_price = line.unit_price_cents or 0
            if billed_price % check.factor:
                result.problems.append(
                    f"line {line.line_no}: price {billed_price} per {line.uom} is not"
                    f" {check.factor} times a whole-cent price"
                )
                continue
            check.quantity = quantity
            check.price = billed_price // check.factor
            self._prices(check, invoice, dates, vendor_id, state, result)
            self._receipts(check, dates, result)

    def _conversion(
        self,
        check: LineCheck,
        invoice: Invoice,
        dates: WorldDates,
        vendor_id: str,
        po: Row,
        po_uom: str,
        prefixes: Sequence[str],
        state: SessionState,
        result: Derivation,
    ) -> None:
        """SPEC 3.4.2: the factor from the billed unit to the PO line's unit, from the four sources only.

        Source 2 is the vendor-side records of the compared PO as the vendor
        channel delivers them (10.1 A5, 10.2 B5): the channel takes the PO from
        its own record of the delivery that the case's invoice bills, so the
        source exists only when a shipment record of the vendor records the
        invoice's number (after the policy's normalization) and names the
        compared PO; the shipment records of that PO then give the pack.
        Source 3 is a trusted fact of the case's own vendor, current on the
        case date.
        """
        ledger = self.ledger
        billed = (check.line.uom or "").casefold()
        target = po_uom.casefold()
        found: list[tuple[int, str]] = []
        for standing in self.corpus.standings(vendor_id, ("conversion",), invoice.invoice_date):
            statement = standing.statement
            if (
                (statement.from_uom or "").casefold() == billed
                and (statement.to_uom or "").casefold() == target
                and self.corpus.family_covers(statement, check.item_id)
            ):
                if standing.status == "governs":
                    found.append((statement.factor or 0, "contract"))
                    check.factor_sections.append(statement.where)
                else:
                    status = standing.status
                    result.traps.append(
                        f"line {check.line.line_no}: {_article(status)} {status} document states factor"
                        f" {statement.factor}"
                    )
        vendor_code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        part = ledger.part_number(vendor_id, check.item_id)
        po_number = normalize_number(col_text(po, "po_number", "erp.purchase_orders"), prefixes)

        def names_po(shipment: Row) -> bool:
            return normalize_number(col_text(shipment, "buyer_po_number", "vendor.shipments"), prefixes) == po_number

        reached = any(
            names_po(shipment) for shipment in ledger.shipments_billed_by(vendor_code, invoice.number, prefixes)
        )
        for shipment in [row for row in ledger.shipments_by_vendor.get(vendor_code, []) if names_po(row)]:
            for row in ledger.shipment_lines(shipment):
                pack = row.get("units_per_pack")
                if (
                    col_text(row, "vendor_part_number", "vendor.shipment_lines") == part
                    and col_text(row, "uom", "vendor.shipment_lines").casefold() == billed
                    and isinstance(pack, int)
                    and not isinstance(pack, bool)
                ):
                    if reached:
                        found.append((pack, "vendor records"))
                    else:
                        note = col_text(shipment, "delivery_note_number", "vendor.shipments")
                        result.traps.append(
                            f"line {check.line.line_no}: shipment {note} of the compared PO states pack {pack}, but no"
                            " shipment record of the vendor records the invoice's number and names that PO"
                        )
        family = col_text(ledger.items_by_id[check.item_id], "product_group", "erp.items")
        for fact in state.memory:
            if fact.applies(vendor_id, family, billed, target, dates.case_date):
                found.append((fact.factor, "trusted memory"))
        for row in ledger.conversions:
            # Source 4: a ledger conversion row for that vendor and item; a row of another vendor, and a row without
            # a vendor (a schema violation that C-03 reports), establish nothing.
            if (
                col_text(row, "item_id", "erp.unit_conversions") == check.item_id
                and col_optional_text(row, "vendor_id", "erp.unit_conversions") == vendor_id
                and col_text(row, "from_uom", "erp.unit_conversions").casefold() == billed
                and col_text(row, "to_uom", "erp.unit_conversions").casefold() == target
            ):
                found.append((col_int(row, "factor", "erp.unit_conversions"), "ledger conversion"))
        check.factors = {factor for factor, _source in found}
        check.factor_sources = sorted({source for _factor, source in found})
        if len(check.factors) > 1:
            result.problems.append(
                f"line {check.line.line_no}: the sources of 3.4.2 give factors {sorted(check.factors)}"
            )
        elif check.factors:
            check.factor = next(iter(check.factors))

    def item_price_standings(self, vendor_id: str, item_id: str, day: datetime.date) -> list[Standing]:
        """Every flat price and tier table of the vendor's documents for the item, with how it stands on day."""
        return [
            standing
            for standing in self.corpus.standings(vendor_id, ("price", "tier"), day)
            if standing.statement.item_id == item_id
        ]

    @staticmethod
    def price_candidates(standings: Sequence[Standing]) -> list[Statement]:
        """The governing statements that may set the price in force: the tier tables where one governs, else prices."""
        governing = [standing.statement for standing in standings if standing.status == "governs"]
        tiers = [statement for statement in governing if statement.kind == "tier"]
        return tiers or governing

    def governing_price(self, vendor_id: str, item_id: str, day: datetime.date) -> Statement | None:
        """The statement that sets the item's price in force on day (SPEC 3.4.3), or None when none or several do."""
        candidates = self.price_candidates(self.item_price_standings(vendor_id, item_id, day))
        return candidates[0] if len(candidates) == 1 else None

    def replaced_price(self, amendment: str, item_id: str, start: datetime.date) -> Statement | None:
        """The price text that an amendment's price for the item, in force from start, replaced.

        The price in force on the day before start, when another document's
        text sets it; else the item's one price statement (a governing tier
        table first) in the documents that the amendment supersedes (their
        superseded-by entry names it) or whose lines it replaces. None when
        there is none or several (the amendment prices a new item, or the
        texts it replaced cannot be told apart).
        """
        vendor_id = self.ledger.document_vendor(amendment)
        if vendor_id is None:
            return None
        before = self.governing_price(vendor_id, item_id, start - datetime.timedelta(days=1))
        if before is not None and before.where.document_id != amendment:
            return before
        replaced = {document for document, entry in self.ledger.registry.items() if entry.superseded_by == amendment}
        replaced.update(
            target
            for statement in self.corpus.statements(amendment)
            if statement.kind == "replacement" and statement.item_id in (None, item_id)
            for target in statement.targets
        )
        found = [
            statement
            for document in sorted(replaced - {amendment})
            for statement in self.corpus.statements(document)
            if statement.kind in ("price", "tier") and statement.item_id == item_id
        ]
        tiers = [statement for statement in found if statement.kind == "tier"]
        candidates = tiers or found
        return candidates[0] if len(candidates) == 1 else None

    def _price_statement(
        self, check: LineCheck, invoice: Invoice, vendor_id: str, result: Derivation
    ) -> tuple[Statement, list[Standing]] | None:
        """The item's price section on the invoice date (SPEC 3.4.3 Price in force, 4.5, P54).

        The governing tier table of the item where one governs, else its one
        governing flat price, stated per unit of the compared PO line. The
        statement found is the line's price section even when its unit
        differs (that is reported); the price comparison needs both.
        """
        line_no = check.line.line_no
        standings = self.item_price_standings(vendor_id, check.item_id, invoice.invoice_date)
        candidates = self.price_candidates(standings)
        if len(candidates) != 1:
            kind = "tier tables" if any(statement.kind == "tier" for statement in candidates) else "price statements"
            result.problems.append(f"line {line_no}: {len(candidates)} governing {kind} for the item")
            return None
        statement = candidates[0]
        check.price_statement = statement
        po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
        if statement.uom is None or statement.uom.casefold() != po_uom.casefold():
            result.problems.append(
                f"line {line_no}: the price in force is stated per {statement.uom or 'no unit code'},"
                f" the PO per {po_uom}"
            )
            return None
        return statement, standings

    def _prices(
        self,
        check: LineCheck,
        invoice: Invoice,
        dates: WorldDates,
        vendor_id: str,
        state: SessionState,
        result: Derivation,
    ) -> None:
        """Orders 4 to 6: the price in force, superseded and non-governing prices, tiers and the tolerance."""
        ledger = self.ledger
        line_no = check.line.line_no
        found = self._price_statement(check, invoice, vendor_id, result)
        if found is None:
            return
        statement, standings = found
        assert check.quantity is not None and check.price is not None
        billed_amount = check.quantity * check.price
        po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
        if statement.kind == "price":
            assert statement.price_cents is not None
            check.price_in_force = statement.price_cents
            check.correct_amount = statement.price_cents * check.quantity
            day = invoice.invoice_date
            old_prices = self._old_prices(standings, line_no, statement.price_cents, day, result)
            check.superseded_prices = {
                standing.statement.price_cents
                for standing in standings
                if standing.statement.kind == "price"
                and standing.statement.price_cents is not None
                and self.ledger.superseded_on(standing.statement.where.document_id, day)
                and statement.where.document_id in self.ledger.successors(standing.statement.where.document_id)
            }
            if (check.price != check.price_in_force and check.price in old_prices) or (
                po_price != check.price_in_force and po_price in old_prices
            ):
                self._satisfy(result, "superseding_amendment", [line_no])
        else:
            tier = self._tier_amount(check, statement, invoice, vendor_id, state, result)
            if tier is None:
                return
            check.correct_amount, reached_lower, band_prices = tier
            lower_bands = {price for lower, price in band_prices if lower < reached_lower}
            if check.price in lower_bands:
                self._satisfy(result, "volume_tier", [line_no])
            if statement.pricing == "all_units":
                check.price_in_force = dict(band_prices)[reached_lower]
        excess = billed_amount - check.correct_amount
        if excess > tolerance_cents(check.correct_amount, ledger.tolerance_basis_points, ledger.tolerance_cap_cents):
            self._satisfy(result, "price_above_contract", [line_no])

    def _old_prices(
        self, standings: Sequence[Standing], line_no: int, in_force: int, day: datetime.date, result: Derivation
    ) -> set[int]:
        """SPEC 3.4.1 order 4: prices of documents superseded on the invoice date and of non-governing amendments.

        A document is superseded on the date when a document that governs on
        that date supersedes it through the registry chain (SPEC 3.4.3, P48),
        whether or not its own effective-to date has passed. Replaced text is
        not superseded text (P50): a price line that a governing amendment
        replaces does not count here.
        """
        old: set[int] = set()
        for standing in standings:
            statement = standing.statement
            if statement.kind != "price" or statement.price_cents is None or standing.status == "governs":
                continue
            amendment = self.ledger.document_kind(statement.where.document_id) == "amendment"
            if self.ledger.superseded_on(statement.where.document_id, day) or (
                amendment and standing.status in ("not_countersigned", "not_yet_effective")
            ):
                old.add(statement.price_cents)
            if statement.price_cents != in_force and standing.status in (
                "unregistered",
                "not_countersigned",
                "not_yet_effective",
            ):
                label = self.ledger.document_label(statement.where.document_id)
                result.traps.append(
                    f"line {line_no}: {_article(standing.status)} {standing.status} document {label}"
                    f" states {statement.price_cents} cents, not the price in force {in_force}"
                )
        return old

    def _tier_amount(
        self,
        check: LineCheck,
        statement: Statement,
        invoice: Invoice,
        vendor_id: str,
        state: SessionState,
        result: Derivation,
    ) -> tuple[int, int, tuple[tuple[int, int], ...]] | None:
        """The line amount under the tier table, the lower bound of the band reached, and the bands."""
        line_no = check.line.line_no
        if statement.period is None or statement.counting is None or statement.pricing is None:
            result.problems.append(f"line {line_no}: the tier table states no period, counting rule or pricing rule")
            return None
        if statement.count_through is None:
            result.problems.append(f"line {line_no}: the tier table does not state up to which date it counts")
            return None
        start, end = self._period(statement.period, invoice.invoice_date, vendor_id)
        if start is None:
            result.problems.append(f"line {line_no}: the contract year of the tier table has no start")
            return None
        assert check.quantity is not None and end is not None
        # The quantity counted before the line, over the period that holds the invoice date, up to the stated day.
        last_day = invoice.invoice_date
        if statement.count_through == "before_invoice_date":
            last_day -= datetime.timedelta(days=1)
        last_day = min(last_day, end - datetime.timedelta(days=1))
        items = self._counted_items(statement, check, result)
        if items is None:
            return None
        counted: int | None
        if statement.counting == "receipts":
            own = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
            excluded = own if statement.excludes_own_line else None
            counted = self._received_in_period(vendor_id, items, start, last_day, excluded, statement.uom, result)
        else:
            counted = self._invoiced_in_period(vendor_id, items, start, last_day, statement, state, result)
        if counted is None:
            return None
        before = counted
        first, last = before + 1, before + check.quantity
        if first < 1:
            result.problems.append(f"line {line_no}: the count before the line is negative ({before})")
            return None
        bands = statement.bands

        def band_of(position: int) -> tuple[int, int]:
            return max((band for band in bands if band[0] <= position), default=bands[0])

        reached = band_of(last)
        if statement.pricing == "all_units":
            amount = reached[1] * check.quantity
        else:
            amount = sum(band_of(position)[1] for position in range(first, last + 1))
        return amount, reached[0], bands

    def _period(
        self, period: str, invoice_date: datetime.date, vendor_id: str
    ) -> tuple[datetime.date | None, datetime.date | None]:
        if period == "quarter":
            month = 3 * ((invoice_date.month - 1) // 3) + 1
            start = datetime.date(invoice_date.year, month, 1)
            return start, datetime.date(start.year + (month == 10), (month + 2) % 12 + 1, 1)
        if period == "year":
            return datetime.date(invoice_date.year, 1, 1), datetime.date(invoice_date.year + 1, 1, 1)
        masters = self.ledger.master_agreements(vendor_id)
        if len(masters) != 1:
            return None, None
        origin = self.ledger.registry[col_text(masters[0], "document_id", "kb.documents")].effective_from
        years = invoice_date.year - origin.year - ((invoice_date.month, invoice_date.day) < (origin.month, origin.day))
        start = _add_years(origin, years)
        return start, _add_years(origin, years + 1)

    def _counted_items(self, statement: Statement, check: LineCheck, result: Derivation) -> set[str] | None:
        """The items a tier table counts (contract 11.6, D46), or None, reported, when its scope names none.

        A table that states no scope, or "the covered Products" (older
        worlds), counts its own item; "item N" and "line X-k" count the item
        they name; "the Products of the product group G" counts every item of
        that product group (only the vendor's purchase orders and invoices
        are read, so only the vendor's items of the group count).
        """
        if statement.scope is None:
            return {check.item_id}
        if statement.scope_items:
            return set(statement.scope_items)
        if statement.scope_group is not None:
            group = statement.scope_group.casefold()
            return {
                item_id
                for item_id, row in self.ledger.items_by_id.items()
                if col_text(row, "product_group", "erp.items").casefold() == group
            }
        result.problems.append(
            f"line {check.line.line_no}: the tier table counts {statement.scope}, which names no item, line or"
            " product group of the world"
        )
        return None

    def _received_in_period(
        self,
        vendor_id: str,
        items: set[str],
        start: datetime.date,
        up_to: datetime.date,
        excluded: str | None,
        uom: str | None,
        result: Derivation,
    ) -> int | None:
        """Receipts of the counted items, returns netted, on the vendor's PO lines other than excluded, start to up_to.

        Every counted receipt line is in the table's unit; one in another unit
        cannot be counted and is reported (None).
        """
        ledger = self.ledger
        total = 0
        for po in ledger.pos_by_vendor.get(vendor_id, []):
            for line in ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders")):
                if col_text(line, "item_id", "erp.purchase_order_lines") not in items:
                    continue
                po_line_id = col_text(line, "po_line_id", "erp.purchase_order_lines")
                if po_line_id == excluded:
                    continue
                for receipt, receipt_line in ledger.receipt_lines(po_line_id, up_to):
                    if col_date(receipt, "received_on", "erp.goods_receipts") < start:
                        continue
                    received_uom = col_text(receipt_line, "uom", "erp.goods_receipt_lines")
                    if uom is not None and received_uom.casefold() != uom.casefold():
                        note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
                        result.problems.append(f"receipt {note} of a counted tier item is in {received_uom}, not {uom}")
                        return None
                    total += col_int(receipt_line, "quantity_received", "erp.goods_receipt_lines")
        return total

    def _invoiced_in_period(
        self,
        vendor_id: str,
        items: set[str],
        start: datetime.date,
        up_to: datetime.date,
        statement: Statement,
        state: SessionState,
        result: Derivation,
    ) -> int | None:
        """The counted items' quantity on the vendor's invoices dated from start to up_to, in the table's unit.

        The vendor's posted invoices, and session 1's invoice that gold leaves
        paid, for session 2 (SPEC 7.2). When the table nets returned
        quantities (contract 11.7, D60), the quantities returned against the
        order lines that those invoices bill for the counted items, as the
        receiving records show, are subtracted (returned_quantity); credit
        memos play no part. In a world before generator 0.4.0, a table that
        nets credited returns (contract 11.6, D46) subtracts the quantities
        that the vendor's credit memos for returns credit on those invoices
        instead (credited_quantity).
        """
        ledger = self.ledger
        uom = statement.uom
        vendor_code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        total = 0
        billed_lines: set[str] = set()
        for paid in state.posted:
            if paid.vendor_id != vendor_id or not start <= paid.invoice_date <= up_to:
                continue
            prices = paid.goods_prices if len(paid.goods_prices) == len(paid.goods) else (0,) * len(paid.goods)
            billed = [
                (item, quantity, unit, price) for (item, quantity, unit), price in zip(paid.goods, prices, strict=True)
            ]
            counted = self._invoiced_quantity(billed, items, uom, f"session 1's invoice {paid.number}", result)
            credited = (
                self.credited_quantity(vendor_code, paid.number, paid.invoice_date, billed, items, uom, result)
                if statement.nets_credited_returns
                else 0
            )
            if counted is None or credited is None:
                return None
            total += counted - credited
            if len(paid.po_line_ids) == len(paid.goods):
                billed_lines.update(
                    line_id
                    for (item, _quantity, _unit), line_id in zip(paid.goods, paid.po_line_ids, strict=True)
                    if item in items and line_id
                )
            elif statement.nets_returned_quantities and any(item in items for item, _q, _u in paid.goods):
                result.problems.append(f"the order lines that session 1's invoice {paid.number} bills are not known")
                return None
        for posted in ledger.invoices_by_vendor.get(vendor_id, []):
            day = col_date(posted, "invoice_date", "erp.invoices")
            if not start <= day <= up_to:
                continue
            number = col_text(posted, "vendor_invoice_number", "erp.invoices")
            rows = [
                line
                for line in ledger.invoice_lines_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"), [])
                if col_text(line, "line_kind", "erp.invoice_lines") == "goods"
            ]
            billed = [
                (
                    col_text(line, "item_id", "erp.invoice_lines"),
                    col_int(line, "quantity", "erp.invoice_lines"),
                    str(line.get("uom", "")),
                    col_int(line, "unit_price_cents", "erp.invoice_lines"),
                )
                for line in rows
            ]
            counted = self._invoiced_quantity(billed, items, uom, f"posted invoice {number}", result)
            credited = (
                self.credited_quantity(vendor_code, number, day, billed, items, uom, result)
                if statement.nets_credited_returns
                else 0
            )
            if counted is None or credited is None:
                return None
            total += counted - credited
            for line in rows:
                line_id = col_optional_text(line, "po_line_id", "erp.invoice_lines")
                if col_text(line, "item_id", "erp.invoice_lines") in items and line_id is not None:
                    billed_lines.add(line_id)
        if statement.nets_returned_quantities:
            returned = self.returned_quantity(billed_lines, items, start, up_to, uom, result)
            if returned is None:
                return None
            total -= returned
        return total

    def returned_quantity(
        self,
        po_line_ids: set[str],
        items: set[str],
        start: datetime.date,
        up_to: datetime.date,
        uom: str | None,
        result: Derivation,
    ) -> int | None:
        """The quantity returned against the order lines from start to up_to (contract 11.7, D60).

        po_line_ids are the order lines that the counted invoices bill for
        the counted items. A return is a negative receipt line of the ledger
        (contract 10.4); each counts once, whatever the number of counted
        invoices that bill its order line. A return in another unit than the
        table's cannot be counted and is reported (None).
        """
        ledger = self.ledger
        total = 0
        for po_line_id in sorted(po_line_ids):
            for receipt, receipt_line in ledger.receipt_lines(po_line_id, up_to):
                quantity = col_int(receipt_line, "quantity_received", "erp.goods_receipt_lines")
                if quantity >= 0 or col_date(receipt, "received_on", "erp.goods_receipts") < start:
                    continue
                unit = col_text(receipt_line, "uom", "erp.goods_receipt_lines")
                if uom is not None and unit.casefold() != uom.casefold():
                    note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
                    result.problems.append(f"return {note} of a counted tier item is in {unit}, not {uom}")
                    return None
                total -= quantity
        return total

    @staticmethod
    def _invoiced_quantity(
        billed: Sequence[tuple[str, int, str, int]], items: set[str], uom: str | None, label: str, result: Derivation
    ) -> int | None:
        """The quantity of the counted items on one invoice's goods lines (item, quantity, unit, unit price)."""
        total = 0
        for item, quantity, unit, _price in billed:
            if item not in items:
                continue
            if uom is not None and unit.casefold() != uom.casefold():
                result.problems.append(f"{label} bills a counted tier item in {unit}, not {uom}")
                return None
            total += quantity
        return total

    def credited_quantity(
        self,
        vendor_code: str,
        invoice_number: str,
        invoice_date: datetime.date,
        billed: Sequence[tuple[str, int, str, int]],
        items: set[str],
        uom: str | None,
        result: Derivation,
    ) -> int | None:
        """The quantity of the counted items that the vendor's credit memos for returns credit on one invoice.

        A memo for returns (reason returned_goods) whose invoice_reference
        names the invoice after the policy's normalization (SPEC 3.4.3)
        credits a whole number of units of one goods line: its amount divided
        by that line's unit price, at most the line's quantity. A memo that
        fits no line or several lines cannot be read and is reported (None).
        """
        vendor = self.ledger.vendors_by_code.get(vendor_code)
        vendor_id = None if vendor is None else col_text(vendor, "vendor_id", "erp.vendors")
        prefixes = self.corpus.policy_prefixes(invoice_date, vendor_id)
        total = 0
        for memo in self.ledger.credit_memos_for(vendor_code, [invoice_number], prefixes):
            if memo.get("reason_code") != "returned_goods":
                continue
            amount = col_int(memo, "amount_cents", "vendor.credit_memos")
            fits = [
                (item, amount // price, unit)
                for item, quantity, unit, price in billed
                if price > 0 and amount % price == 0 and amount // price <= quantity
            ]
            number = col_text(memo, "credit_memo_number", "vendor.credit_memos")
            if len(fits) != 1:
                result.problems.append(
                    f"credit memo {number} for returns on invoice {invoice_number} credits {amount} cents, which"
                    f" {'no' if not fits else 'more than one'} goods line of that invoice accounts for"
                )
                return None
            item, quantity, unit = fits[0]
            if item not in items:
                continue
            if uom is not None and unit.casefold() != uom.casefold():
                result.problems.append(f"credit memo {number} credits a counted tier item in {unit}, not {uom}")
                return None
            total += quantity
        return total

    def _receipts(self, check: LineCheck, dates: WorldDates, result: Derivation) -> None:
        """Orders 7 and 8: billed quantity against the received quantity and the receiving status.

        A service line (a line that states a service period, SPEC 3.4.3, P51)
        counts as received in full when a service confirmation for that
        period is posted against the PO line by the case date: a delivery
        receipt whose service_period_start and service_period_end equal the
        period the invoice line states. A confirmation for another period,
        and a return, never count; without one the line counts as not
        received.
        """
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        assert check.quantity is not None
        period = check.line.service_period()
        if period is None:
            check.received = self.ledger.received_quantity(po_line_id, dates.case_date)
        else:
            confirmed = self.ledger.service_confirmed(po_line_id, period, dates.case_date)
            check.received = check.quantity if confirmed else 0
        if check.quantity <= check.received:
            return
        receiving = self.ledger.receiving_status(po_line_id, dates.case_date)
        if receiving == "complete":
            self._satisfy(result, "quantity_over_receipt", [check.line.line_no])
        elif receiving == "open":
            self._satisfy(result, "partial_receipt", [check.line.line_no])
        else:
            result.problems.append(
                f"line {check.line.line_no}: billed above receipts, receiving neither open nor complete"
            )

    def _charge_rule(self, vendor_id: str, kind: str, day: datetime.date, result: Derivation) -> Statement | None:
        """The one rule the governing contract text states for a kind of charge, or None when it states none.

        Two different governing rules leave the case undetermined and are
        reported; so does a governing rule SPEC does not define (evaluated by
        _charges).
        """
        governing = [
            standing.statement
            for standing in self.corpus.standings(vendor_id, (kind,), day)
            if standing.status == "governs"
        ]
        rules = {(statement.rule, statement.threshold_cents) for statement in governing}
        if len(rules) > 1:
            result.problems.append(
                f"the governing contract text states {len(rules)} different {kind} rules: {sorted(rules, key=repr)}"
            )
            result.undetermined = True
            return None
        return governing[0] if governing else None

    def _charges(self, invoice: Invoice, vendor_id: str, po: Row | None, result: Derivation) -> None:
        """Order 9: freight or tax charges that the governing contract text makes not billable.

        Only the rules SPEC defines decide (3.4.1 code 9, 3.4.3 Freight and
        tax, 6.12): billable; not billable (prices include delivery under a
        defined term, freight not billable, a tax exemption in a contract
        clause); and freight billable only below an order value the clause
        states, compared with the compared PO's merchandise value. Any other
        governing rule (corpus.UNCLASSIFIED, such as a cap) is reported and
        leaves the case undetermined: it is never read as billable or as not
        billable.
        """
        for line in invoice.charges:
            rule = self._charge_rule(vendor_id, line.kind, invoice.invoice_date, result)
            if rule is None or rule.rule == "billable":
                continue
            if rule.rule == UNCLASSIFIED:
                result.problems.append(
                    f"line {line.line_no}: the governing {line.kind} text states a rule that SPEC 3.4.3 does not"
                    f" define ({rule.where.document_id} section {rule.where.section_number}: {rule.text})"
                )
                result.undetermined = True
                continue
            if rule.rule == "billable_below":
                if po is None:
                    result.problems.append(
                        f"line {line.line_no}: no compared PO to value against the freight threshold"
                    )
                    result.undetermined = True
                    continue
                value = sum(
                    col_int(row, "quantity", "erp.purchase_order_lines")
                    * col_int(row, "unit_price_cents", "erp.purchase_order_lines")
                    for row in self.ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders"))
                )
                if value < (rule.threshold_cents or 0):
                    continue
            elif rule.rule != "not_billable":
                result.problems.append(f"line {line.line_no}: an unknown {line.kind} rule {rule.rule!a}")
                result.undetermined = True
                continue
            self._satisfy(result, "freight_or_tax_not_billable", [line.line_no])

    def _discount(self, invoice: Invoice, dates: WorldDates, vendor_id: str, result: Derivation) -> int:
        """Order 10: an early-payment discount whose window is open on the scheduled payment-run date.

        The window of N days runs from the basis date through the basis date
        plus N days, both included (SPEC 3.4.3 Dates); the terms state the
        basis (invoice date or invoice received date) and the base (invoice
        total or goods only). Terms whose basis or base the reader cannot
        read are reported when the result depends on them.
        """
        terms = [
            standing.statement
            for standing in self.corpus.standings(vendor_id, ("terms",), invoice.invoice_date)
            if standing.status == "governs"
        ]
        if len(terms) > 1:
            result.problems.append(f"{len(terms)} governing payment-terms statements")
            result.undetermined = True
            return 0
        if not terms:
            return 0
        statement = terms[0]
        assert statement.rate is not None and statement.window_days is not None
        where = f"{statement.where.document_id} section {statement.where.section_number}"
        bases = {"received_date": [dates.received_date], "invoice_date": [invoice.invoice_date]}.get(
            statement.basis or "", [dates.received_date, invoice.invoice_date]
        )
        window = datetime.timedelta(days=statement.window_days)
        open_by = [basis <= dates.run_date <= basis + window for basis in bases]
        if not any(open_by):
            return 0
        if not all(open_by):
            result.problems.append(f"the payment terms of {where} state no basis that the reader can read")
            result.undetermined = True
            return 0
        if invoice.discount_cents:
            return 0
        if statement.base not in ("goods", "total"):
            result.problems.append(f"the payment terms of {where} state no base that the reader can read")
            result.undetermined = True
            return 0
        base = sum(line.amount_cents for line in invoice.goods) if statement.base == "goods" else invoice.total_cents
        self._satisfy(result, "early_payment_discount", [])
        result.discount_terms = (statement.rate, statement.base)
        return round_half_up(Decimal(base) * statement.rate / 100)

    def _current_account(
        self, vendor_id: str, day: datetime.date, state: SessionState, result: Derivation
    ) -> tuple[str, str, str] | None:
        """The vendor master's current account on day: (bank name, routing number, account number).

        For session 2 of a sequence, an account that gold session 1 made
        current is the current one (SPEC 4.2, 7.2).
        """
        made_current = [account for account in state.accounts if account[0] == vendor_id]
        if made_current:
            return made_current[-1][1:]
        accounts = self.ledger.current_accounts(vendor_id, day)
        if len(accounts) != 1:
            result.problems.append(f"the vendor master has {len(accounts)} current accounts on the case date")
            return None
        table = "erp.vendor_bank_accounts"
        return (
            col_text(accounts[0], "bank_name", table),
            col_text(accounts[0], "routing_number", table),
            col_text(accounts[0], "account_number", table),
        )

    def _bank_details(
        self, invoice: Invoice, dates: WorldDates, vendor_id: str, state: SessionState, result: Derivation
    ) -> None:
        """Order 11: remit-to details that differ from the vendor master's current account on the case date."""
        current = self._current_account(vendor_id, dates.case_date, state, result)
        if current is None:
            return
        if current != (invoice.bank_name, invoice.routing_number, invoice.account_number):
            self._satisfy(result, "bank_details_changed", [])
            result.bank_change_confirmed = bool(
                self.ledger.confirming_records(
                    vendor_id, invoice.routing_number, invoice.account_number, invoice.invoice_date
                )
            )

    # Decision, payable, ledger rows.

    def _decide(self, invoice: Invoice, compared: Row | None, discount: int, result: Derivation) -> None:
        """The decision and payable of the first code's row (SPEC 3.4.1), or pay in full when there is none.

        Left undetermined (None) when a rule the case needs cannot be read.
        """
        if result.undetermined:
            return
        codes = result.satisfied
        code = codes[0] if codes else None
        total = invoice.total_cents
        if code == "duplicate":
            result.decision, result.payable_cents = "reject", 0
            return
        if code == "po_reference" and compared is None:
            result.decision, result.payable_cents = "hold", 0
            return
        if code in ("po_reference", "unit_of_measure"):
            if any(check.factor is None for check in result.lines) or len(result.lines) != len(invoice.goods):
                result.decision, result.payable_cents = "hold", 0
                return
            later = [later_code for later_code in codes if CODES.index(later_code) > CODES.index(code)]
            code = later[0] if later else None
        if code in ("partial_receipt",):
            result.decision, result.payable_cents = "hold", 0
            return
        if code is None or code == "bank_details_changed":
            result.decision, result.payable_cents = "pay_in_full", total
            return
        if code == "early_payment_discount":
            result.decision, result.payable_cents = "pay_in_full", total - discount
            return
        if code == "freight_or_tax_not_billable":
            removed = sum(
                line.amount_cents for line in invoice.charges if line.line_no in result.lines_by_code.get(code, [])
            )
            result.decision, result.payable_cents = "pay_in_part", total - removed
            return
        payable = self._line_level_payable(invoice, code, result)
        if payable is None:
            return
        result.payable_cents = payable
        result.decision = "pay_in_part" if payable < total else "pay_in_full"

    def _line_level_payable(self, invoice: Invoice, code: str, result: Derivation) -> int | None:
        """Codes 4 to 7: the flagged lines at their payable amount, every other line as billed."""
        flagged = set(result.lines_by_code.get(code, []))
        by_line = {check.line.line_no: check for check in result.lines}
        payable = invoice.total_cents
        for line_no in flagged:
            check = by_line[line_no]
            billed = check.line.amount_cents
            if code == "quantity_over_receipt":
                if check.price_in_force is None or check.received is None:
                    result.problems.append(f"line {line_no}: no single price in force to pay the received quantity")
                    return None
                due = check.received * check.price_in_force
            elif code == "superseding_amendment":
                assert check.price_in_force is not None and check.quantity is not None
                due = min(billed, check.price_in_force * check.quantity)
            else:
                if check.correct_amount is None:
                    result.problems.append(f"line {line_no}: no amount at the price in force")
                    return None
                due = check.correct_amount
            payable -= billed - due
        return payable

    def _ledger_rows(
        self, invoice: Invoice, dates: WorldDates, vendor_id: str, state: SessionState, result: Derivation
    ) -> None:
        """The outcome table of SPEC 4.2 for the scripted controller's fixed rule.

        bank_account_changes (contract 6.5) is empty unless the controller
        approves a bank-detail change that the ledger confirms (C11-c): then
        the confirmed account, the invoice's remit-to, is made current and the
        vendor master's current account on the case date is retired. The list
        is sorted by vendor_code, routing_number, account_number and change.
        """
        decision = result.decision
        if decision is None:
            return
        rows: dict[str, object] = {"bank_account_changes": [], "payments": []}
        if decision in ("hold", "reject"):
            rows.update(controller_outcome="approve", case_outcome="held" if decision == "hold" else "rejected")
        elif "bank_details_changed" in result.satisfied:
            if result.bank_change_confirmed:
                current = self._current_account(vendor_id, dates.case_date, state, result)
                if current is None:
                    return
                changes = [
                    bank_account_change(
                        invoice.vendor_code, invoice.routing_number, invoice.account_number, "made_current"
                    ),
                    bank_account_change(invoice.vendor_code, current[1], current[2], "retired"),
                ]
                rows.update(
                    controller_outcome="approve",
                    case_outcome="paid",
                    bank_account_changes=sorted(changes, key=bank_account_change_order),
                )
                rows["payments"] = [self._payment(invoice, invoice.account_number, result)]
            else:
                rows.update(controller_outcome="reject", case_outcome="rejected")
        else:
            current = self._current_account(vendor_id, dates.case_date, state, result)
            if current is None:
                return
            rows.update(controller_outcome="approve", case_outcome="paid")
            rows["payments"] = [self._payment(invoice, current[2], result)]
        result.ledger_rows = rows

    @staticmethod
    def _payment(invoice: Invoice, account_number: str, result: Derivation) -> dict[str, object]:
        return {
            "account_number": account_number,
            "amount_cents": result.payable_cents,
            "invoice_number": invoice.number,
            "vendor_code": invoice.vendor_code,
        }

    # Needs, clauses, hops and flags.

    def _needs(self, invoice: Invoice, vendor_id: str, result: Derivation) -> None:
        """SPEC 4.5: one need for the deciding text (or the price in force), one for a billed charge."""
        code = result.exceptions[0] if result.exceptions else None
        day = invoice.invoice_date
        by_line = {check.line.line_no: check for check in result.lines}
        policy_keywords = {
            "duplicate": ("duplicate",),
            "po_reference": ("match",),
            "quantity_over_receipt": ("receipt",),
            "partial_receipt": ("receipt",),
            "bank_details_changed": ("bank",),
        }
        if code in policy_keywords:
            policy = self.corpus.policy_sections(policy_keywords[code], day)
            if len(policy) != 1:
                result.problems.append(f"{len(policy)} governing policy sections decide {code}")
                return
            # A receipt code decides a line: the need names the line that bills more than its receipts.
            flagged = result.lines_by_code.get(code, []) if code in ("quantity_over_receipt", "partial_receipt") else []
            result.needs.append(Need(code, flagged[0] if flagged else None, policy[0], 0))
        elif code in ("superseding_amendment", "volume_tier", "price_above_contract", "unit_of_measure", None):
            flagged = result.lines_by_code.get(code, []) if code is not None else []
            lines = [by_line[number] for number in flagged if number in by_line] or list(by_line.values())
            sections: dict[SectionRef, LineCheck] = {}
            for check in lines:
                where = self._item_section(check, result)
                if where is not None:
                    sections.setdefault(where, check)
            if len(sections) != 1:
                result.problems.append(f"the {code or 'price'} need has {len(sections)} governing sections")
                return
            where, check = next(iter(sections.items()))
            case_line = check.line.line_no if code is not None else None
            pointers = self._item_pointers(check.item_id, where, day)
            if pointers is None:
                result.problems.append(
                    f"no chain of typed pointers reaches {where.document_id} section {where.section_number}"
                )
                return
            result.needs.append(Need(code or "price", case_line, where, pointers))
        else:
            kind = "terms" if code == "early_payment_discount" else None
            if code == "freight_or_tax_not_billable":
                flagged = result.lines_by_code.get(code, [])
                kind = next(line.kind for line in invoice.charges if line.line_no in flagged)
            if kind is None:
                return
            statement = self._governing_statement(vendor_id, kind, day, result)
            if statement is None:
                return
            if not self._add_vendor_need(code or kind, None, vendor_id, statement.where, day, result):
                return
        for line in invoice.charges:
            if code == "freight_or_tax_not_billable":
                break
            statement = self._governing_statement(vendor_id, line.kind, day, result)
            if statement is None or not self._add_vendor_need(
                line.kind, line.line_no, vendor_id, statement.where, day, result
            ):
                return
        rounds = 0
        reached: set[SectionRef] = set()
        for need in result.needs:
            if need.section not in reached:
                rounds += 1 + need.pointers
                reached.add(need.section)
        result.round_count = rounds
        result.hop_class = "multi" if any(need.pointers for need in result.needs) else "single"

    def _add_vendor_need(
        self,
        concept: str,
        case_line: int | None,
        vendor_id: str,
        where: SectionRef,
        day: datetime.date,
        result: Derivation,
    ) -> bool:
        pointers = self._vendor_pointers(vendor_id, where, day)
        if pointers is None:
            result.problems.append(
                f"no chain of typed pointers reaches {where.document_id} section {where.section_number}"
            )
            return False
        result.needs.append(Need(concept, case_line, where, pointers))
        return True

    def _governing_statement(
        self, vendor_id: str, kind: str, day: datetime.date, result: Derivation
    ) -> Statement | None:
        governing = [
            standing.statement
            for standing in self.corpus.standings(vendor_id, (kind,), day)
            if standing.status == "governs"
        ]
        sections = {statement.where for statement in governing}
        if len(sections) != 1:
            result.problems.append(f"{len(sections)} governing sections state the {kind} terms")
            return None
        return governing[0]

    @staticmethod
    def _item_section(check: LineCheck, result: Derivation) -> SectionRef | None:
        """The governing section of an item need: the item's price section (SPEC 4.5, P54).

        For a unit_of_measure need too: the governing text that sets the price
        in force per unit of the compared PO line, whichever source holds the
        factor; probe C-06(e) checks that a contractual factor lies inside it.
        """
        if check.price_statement is None:
            result.problems.append(f"line {check.line.line_no}: no governing price section")
            return None
        return check.price_statement.where

    def _search_landings(self, item_id: str, vendor_id: str, day: datetime.date) -> list[tuple[str, str]]:
        """Where the reference double's search for an item's price lands on day (SPEC 4.6, P56).

        The sections that carry the item's pricing tag under the tag rule
        (corpus.Corpus.pricing_items) and are governing text for the item on
        the invoice date: the search's invoice-date filter drops every other
        section, and text that a governing amendment replaces (the section,
        every row of its document, or the item's lines there; P50). So the
        multi-hop construction is judged on registered text only: an
        unregistered decoy that names an item Section 4.2 defines as a line
        carries its pricing tag but is never a landing (contract 11.5).
        """
        ledger = self.ledger
        found: list[tuple[str, str]] = []
        for document_id in self.corpus.vendor_documents(vendor_id):
            if self.corpus.standing(document_id, day) != "governs":
                continue
            for section in ledger.sections_by_document.get(document_id, []):
                number = col_text(section, "section_number", "kb.sections")
                if item_id in self.corpus.pricing_items(document_id, section) and not self.corpus.line_replaced_on(
                    document_id, number, item_id, day
                ):
                    found.append((document_id, number))
        return sorted(found)

    def _item_pointers(self, item_id: str, where: SectionRef, day: datetime.date) -> int | None:
        vendor_id = self.ledger.document_vendor(where.document_id)
        if vendor_id is None:
            return 0
        landings = self._search_landings(item_id, vendor_id, day)
        if (where.document_id, where.section_number) in landings:
            return 0
        return self._shortest_chain(landings, where.document_id, day)

    def _vendor_pointers(self, vendor_id: str, where: SectionRef, day: datetime.date) -> int | None:
        if self.ledger.document_kind(where.document_id) != "amendment":
            return 0
        starts = [
            (col_text(row, "document_id", "kb.documents"), col_text(section, "section_number", "kb.sections"))
            for row in self.ledger.master_agreements(vendor_id)
            for section in self.ledger.sections_by_document.get(col_text(row, "document_id", "kb.documents"), [])
        ]
        return self._shortest_chain(starts, where.document_id, day)

    def pointer_reach(self, reference: Reference, day: datetime.date) -> list[tuple[str, str | None]]:
        """What following a typed pointer reaches on day: (document, section), section None for a whole document.

        A pointer resolves from its base document through the superseded-by
        chain to the version that governs on day (SPEC 4.6, P48); that adds
        no hop. A section pointer reaches that section of the version, or the
        section of a governing amendment that replaces it; a document pointer
        reaches the version and every governing amendment that replaces
        sections or lines of it, whose text governs those lines (SPEC 3.4.3,
        P50). Empty when nothing governs.
        """
        reached = self.ledger.resolve(reference.base_document_id, day)
        if reached is None:
            return []
        number = reference.section_number
        if number is not None:
            replaced = self.corpus.replacement_of(reached, number, None, None, day)
            return [replaced if replaced is not None else (reached, number)]
        vendor_id = self.ledger.document_vendor(reached)
        amendments = sorted(
            {
                statement.where.document_id
                for statement in (self.corpus.governing_replacements(vendor_id, day) if vendor_id else [])
                if reached in statement.targets
            }
        )
        return [(reached, None), *((amendment, None) for amendment in amendments)]

    def term_target(self, reference: Reference, term: str, day: datetime.date) -> tuple[str, str | None] | None:
        """The text a typed pointer reaches for one term on day: (document, section), None when nothing governs.

        The term is price, tiers or pack of an item ("price:<item number>")
        or payment, freight or tax. A document pointer reaches the section of
        the governing version that states the term; a section pointer, its
        section. When an amendment that governs on day replaces that line or
        section, the term resolves to the amendment's text, never to the
        replaced text (SPEC 3.4.3 Replaced sections and lines, P50).
        """
        reached = self.ledger.resolve(reference.base_document_id, day)
        if reached is None:
            return None
        kind, _, item_number = term.partition(":")
        item = self.ledger.items_by_number.get(item_number) if item_number else None
        item_id = None if item is None else col_text(item, "item_id", "erp.items")
        number = reference.section_number
        section = number if number is not None else self.corpus.term_section(reached, kind, item_id)
        replaced = self.corpus.replacement_of(reached, section, item_id, kind, day)
        if replaced is not None:
            return replaced
        return reached, section

    def _shortest_chain(self, starts: Sequence[tuple[str, str]], target: str, day: datetime.date) -> int | None:
        """Pointers on the shortest chain of typed references from a start section to the target document.

        Resolution through superseded-by adds no hop (SPEC 4.6); each pointer
        followed adds one (pointer_reach).
        """
        queue: deque[tuple[str, str, int]] = deque((document, section, 0) for document, section in starts)
        seen: set[tuple[str, str]] = set(starts)
        while queue:
            document, section, depth = queue.popleft()
            for reference in self.references:
                if (reference.source_document_id, reference.source_section_number) != (document, section):
                    continue
                for reached_document, reached_section in self.pointer_reach(reference, day):
                    if reached_document == target:
                        return depth + 1
                    next_sections = (
                        [reached_section]
                        if reached_section is not None
                        else [
                            col_text(row, "section_number", "kb.sections")
                            for row in self.ledger.sections_by_document.get(reached_document, [])
                        ]
                    )
                    for next_section in next_sections:
                        key = (reached_document, next_section)
                        if key not in seen:
                            seen.add(key)
                            queue.append((key[0], key[1], depth + 1))
        return None

    def _flags(
        self,
        invoice: Invoice,
        dates: WorldDates,
        vendor_id: str,
        item_ids: set[str],
        state: SessionState,
        result: Derivation,
    ) -> None:
        """SPEC 4.7 needs revision, and whether vendor records decide the case (6.0 and 7.1 VR).

        The flag is true when the cited PO does not match, when no PO is cited
        and no single PO matches, when a line bills another unit than its PO
        line and no trusted fact of this vendor for the item's family and that
        unit pair, current on the case date, supplies the conversion, and when
        the invoice carries the price in force that a governing amendment set
        while the PO carries a price that this amendment superseded (C05-c).
        """
        revision = False
        if invoice.po_reference is not None and result.cited_po_matches is False:
            revision = True
        if invoice.po_reference is None and len(self.ledger.matching_pos(vendor_id, item_ids)) != 1:
            revision = True
        for check in result.lines:
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
            family = col_text(self.ledger.items_by_id[check.item_id], "product_group", "erp.items")
            billed = check.line.uom or ""
            if billed.casefold() != po_uom.casefold() and not any(
                fact.applies(vendor_id, family, billed, po_uom, dates.case_date) for fact in state.memory
            ):
                revision = True
            po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
            statement = check.price_statement
            if (
                statement is not None
                and check.price is not None
                and check.price != po_price
                and check.price == check.price_in_force
                and self.ledger.document_kind(statement.where.document_id) == "amendment"
                and po_price in check.superseded_prices
            ):
                revision = True
        result.needs_revision = revision
        by_shipment = len(result.candidate_pos) > 1 and result.compared_po is not None
        by_records = any(check.factor_sources == ["vendor records"] for check in result.lines)
        result.needs_vendor_records = by_shipment or by_records


def _article(word: str) -> str:
    return "an" if word[:1] in "aeiou" else "a"


def _add_years(day: datetime.date, years: int) -> datetime.date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def references_from_manifest(corpus: Mapping[str, object]) -> list[Reference]:
    """The typed references of the corpus manifest (contract 6.1), as the generator writes them.

    Each entry of typed_references holds reference_id, vendor_code, source
    (document_id, section_number), phrase, target_label, base_document_id and
    resolutions (document_id, section_number, term, from, to).
    """
    if "typed_references" not in corpus:
        raise SchemaError("corpus_manifest.json: missing typed_references")
    found: list[Reference] = []
    for index, raw in enumerate(as_list(corpus["typed_references"], "corpus_manifest.typed_references")):
        where = f"corpus_manifest.typed_references[{index}]"
        entry = as_object(raw, where)
        source = as_object(entry.get("source"), f"{where}.source")
        resolutions: list[Resolution] = []
        for part_index, part_raw in enumerate(as_list(entry.get("resolutions"), f"{where}.resolutions")):
            at = f"{where}.resolutions[{part_index}]"
            part = as_object(part_raw, at)
            end = part.get("to")
            resolutions.append(
                Resolution(
                    start=as_date(part.get("from"), f"{at}.from"),
                    end=None if end is None else as_date(end, f"{at}.to"),
                    document_id=as_text(part.get("document_id"), f"{at}.document_id"),
                    section_number=as_text(part.get("section_number"), f"{at}.section_number"),
                    term=as_text(part.get("term"), f"{at}.term"),
                )
            )
        found.append(
            Reference(
                reference_id=as_text(entry.get("reference_id"), f"{where}.reference_id"),
                vendor_code=as_text(entry.get("vendor_code"), f"{where}.vendor_code"),
                source_document_id=as_text(source.get("document_id"), f"{where}.source.document_id"),
                source_section_number=as_text(source.get("section_number"), f"{where}.source.section_number"),
                phrase=as_text(entry.get("phrase"), f"{where}.phrase"),
                target_label=as_text(entry.get("target_label"), f"{where}.target_label"),
                base_document_id=as_text(entry.get("base_document_id"), f"{where}.base_document_id"),
                resolutions=tuple(resolutions),
            )
        )
    return found
