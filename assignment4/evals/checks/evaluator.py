"""The independent evaluator: exception definitions and gold derivation from the world and the invoice.

Written from the test-set specification (version 3; service lines, P51, from
version 4) and the build contract, not from the scenario code (SPEC 3.4.1
last paragraph, P40; ADR 0008). For one invoice case it computes:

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
- the evidence needs of SPEC 4.5 with one governing section each (probe b),
  the hop class and round count of SPEC 4.6 (P42, P43) and the
  needs-revision flag of SPEC 4.7 (P15).

Readings this module makes where SPEC leaves a choice (each is reported if
the generator reads it otherwise):

- the shipment record for the invoiced delivery, which picks the compared PO
  among several matching ones (3.4.3 PO matching, 6.9 C09-c), is the vendor's
  shipment whose invoice_number equals the invoice's number after
  normalization, as the build contract names it;
- a service line is a line whose spec states service_period_start and
  service_period_end (contract 6.4); its period counts as received when a
  delivery receipt for the PO line states the same period (3.4.3 Service
  lines, P51). C-03 reports a period on the line of an item that is not a
  service item (base unit MO, db/erp.sql) and a service item's line without
  one;
- quantities and prices are compared in the compared PO line's unit; a line
  billed in another unit is converted by the one factor of SPEC 3.4.2, and
  the price per billed unit must be the factor times a whole-cent PO-unit
  price;
- the price-tolerance test compares the billed amount with the amount at the
  price in force (for a tier item, the amount the tier rules give);
- tier volume: the period that holds the invoice date; under the receipts
  counting rule the receipts of the vendor's POs that cite the base contract,
  posted in the period up to the case date, the invoiced units being the
  last ones counted; under the invoiced counting rule the posted invoices of
  the period before the invoice date, then the invoiced units;
- hop count of a need: 0 for a policy section; for an item need, 0 when the
  governing section names the item, else the shortest chain of typed
  pointers from a section that names the item; for payment terms, freight
  and tax, 0 unless the governing section lies in an amendment, else the
  shortest chain from the vendor's master agreement. Resolution through
  superseded-by adds no hop (SPEC 4.6).
"""

from __future__ import annotations

import datetime
import re
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from evals.checks.corpus import Corpus, SectionRef, Standing, Statement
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
    as_int,
    as_list,
    as_object,
    as_optional_date,
    as_optional_text,
    as_text,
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
                delivery_note=as_optional_text(line.get("delivery_note_number"), "delivery_note_number"),
                service_start=service_start,
                service_end=service_end,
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


@dataclass(frozen=True)
class MemoryFact:
    """A trusted vendor fact of SPEC 3.4.2 source 3: a conversion keyed by vendor and item family."""

    vendor_id: str
    family: str
    from_uom: str
    to_uom: str
    factor: int


@dataclass(frozen=True)
class Reference:
    """A typed pointer of the corpus manifest (contract 6.1; SPEC 4.6)."""

    source_document_id: str
    source_section_number: str
    phrase: str
    target_label: str
    resolution: tuple[tuple[datetime.date, datetime.date | None, str | None], ...]


@dataclass
class LineCheck:
    """One goods line against its compared PO line, in the PO line's unit."""

    line: InvoiceLine
    item_id: str
    po_line: Row
    factor: int | None = None
    factors: set[int] = field(default_factory=set)
    factor_sources: list[str] = field(default_factory=list)
    quantity: int | None = None
    price: int | None = None
    price_in_force: int | None = None
    correct_amount: int | None = None
    price_statement: Statement | None = None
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


class Evaluator:
    """Derives the gold of one case from the world, its invoice and its world dates."""

    def __init__(self, ledger: Ledger, corpus: Corpus, references: Sequence[Reference]) -> None:
        self.ledger = ledger
        self.corpus = corpus
        self.references = references

    def derive(self, invoice: Invoice, dates: WorldDates, memory: Sequence[MemoryFact] = ()) -> Derivation:
        result = Derivation()
        try:
            self._derive(invoice, dates, memory, result)
        except (KeyError, SchemaError, ValueError) as error:
            result.problems.append(f"the world cannot be read for this case: {type(error).__name__}: {error}")
        return result

    # The definitions, in the order of SPEC 3.4.1.

    def _derive(self, invoice: Invoice, dates: WorldDates, memory: Sequence[MemoryFact], result: Derivation) -> None:
        ledger = self.ledger
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        if vendor is None:
            result.problems.append(f"the invoice's vendor code {invoice.vendor_code} names no vendor")
            return
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        prefixes = self.corpus.policy_prefixes(invoice.invoice_date)
        item_ids = self._item_ids(invoice, vendor_id, result)
        if item_ids is None:
            return
        result.originals = self._originals(invoice, vendor_id, prefixes)
        if result.originals:
            self._satisfy(result, "duplicate", [])
        compared = self._compared_po(invoice, vendor_id, set(item_ids.values()), prefixes, result)
        if compared is not None:
            self._compare_lines(invoice, dates, vendor_id, compared, item_ids, memory, result)
        self._charges(invoice, vendor_id, compared, result)
        discount = self._discount(invoice, dates, vendor_id, result)
        self._bank_details(invoice, dates, vendor_id, result)
        result.exceptions = result.satisfied[:1]
        self._decide(invoice, compared, discount, result)
        result.route = route_for(
            result.exceptions, invoice.total_cents, ledger.threshold_cents, "bank_details_changed" in result.satisfied
        )
        self._ledger_rows(invoice, dates, vendor_id, result)
        self._needs(invoice, vendor_id, result)
        self._flags(invoice, vendor_id, set(item_ids.values()), prefixes, memory, result)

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

    def _originals(self, invoice: Invoice, vendor_id: str, prefixes: Sequence[str]) -> list[str]:
        """Order 1: the paid or queued invoices that this invoice repeats under the duplicate rule."""
        ledger = self.ledger
        number = normalize_number(invoice.number, prefixes)
        cited = [] if invoice.po_reference is None else ledger.pos_by_normalized(invoice.po_reference, prefixes)
        cited_ids = {col_text(po, "po_id", "erp.purchase_orders") for po in cited}
        keys = sorted(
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
        originals: list[str] = []
        for posted in ledger.posted_invoices(vendor_id):
            invoice_id = col_text(posted, "invoice_id", "erp.invoices")
            posted_number = col_text(posted, "vendor_invoice_number", "erp.invoices")
            if normalize_number(posted_number, prefixes) == number:
                originals.append(posted_number)
                continue
            within = abs((col_date(posted, "invoice_date", "erp.invoices") - invoice.invoice_date).days)
            if (
                cited_ids
                and ledger.history_po_ids(invoice_id) == cited_ids
                and ledger.history_line_keys(invoice_id) == keys
                and col_int(posted, "total_cents", "erp.invoices") == invoice.total_cents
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
        memory: Sequence[MemoryFact],
        result: Derivation,
    ) -> None:
        """Orders 3 to 8: units, prices and receipts of each goods line against the compared PO."""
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
                self._conversion(check, invoice, vendor_id, po, po_uom, memory, result)
                if check.factor is None:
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
            self._prices(check, invoice, dates, vendor_id, result)
            self._receipts(check, dates, result)

    def _conversion(
        self,
        check: LineCheck,
        invoice: Invoice,
        vendor_id: str,
        po: Row,
        po_uom: str,
        memory: Sequence[MemoryFact],
        result: Derivation,
    ) -> None:
        """SPEC 3.4.2: the factor from the billed unit to the PO line's unit, from the four sources only."""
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
                else:
                    result.traps.append(
                        f"line {check.line.line_no}: a {standing.status} document states factor {statement.factor}"
                    )
        vendor_code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        part = ledger.part_number(vendor_id, check.item_id)
        for shipment in ledger.shipments_for_po(vendor_code, col_text(po, "po_number", "erp.purchase_orders")):
            for row in ledger.shipment_lines(shipment):
                pack = row.get("units_per_pack")
                if (
                    col_text(row, "vendor_part_number", "vendor.shipment_lines") == part
                    and col_text(row, "uom", "vendor.shipment_lines").casefold() == billed
                    and isinstance(pack, int)
                ):
                    found.append((pack, "vendor records"))
        family = col_text(ledger.items_by_id[check.item_id], "product_group", "erp.items")
        for fact in memory:
            if (
                fact.vendor_id == vendor_id
                and fact.family == family
                and fact.from_uom.casefold() == billed
                and fact.to_uom.casefold() == target
            ):
                found.append((fact.factor, "trusted memory"))
        for row in ledger.conversions:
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

    def _prices(
        self, check: LineCheck, invoice: Invoice, dates: WorldDates, vendor_id: str, result: Derivation
    ) -> None:
        """Orders 4 to 6: the price in force, superseded and non-governing prices, tiers and the tolerance."""
        ledger = self.ledger
        line_no = check.line.line_no
        standings = [
            standing
            for standing in self.corpus.standings(vendor_id, ("price", "tier"), invoice.invoice_date)
            if standing.statement.item_id == check.item_id
        ]
        governing = [standing.statement for standing in standings if standing.status == "governs"]
        if len(governing) != 1:
            result.problems.append(f"line {line_no}: {len(governing)} governing price statements for the item")
            return
        statement = governing[0]
        check.price_statement = statement
        po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
        if statement.uom is not None and statement.uom.casefold() != po_uom.casefold():
            result.problems.append(
                f"line {line_no}: the price in force is stated per {statement.uom}, the PO per {po_uom}"
            )
            return
        assert check.quantity is not None and check.price is not None
        billed_amount = check.quantity * check.price
        po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
        if statement.kind == "price":
            assert statement.price_cents is not None
            check.price_in_force = statement.price_cents
            check.correct_amount = statement.price_cents * check.quantity
            old_prices = self._old_prices(standings, line_no, statement.price_cents, result)
            if (check.price != check.price_in_force and check.price in old_prices) or (
                po_price != check.price_in_force and po_price in old_prices
            ):
                self._satisfy(result, "superseding_amendment", [line_no])
        else:
            tier = self._tier_amount(check, statement, invoice, dates, vendor_id, result)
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

    def _old_prices(self, standings: Sequence[Standing], line_no: int, in_force: int, result: Derivation) -> set[int]:
        """SPEC 3.4.1 order 4: prices of documents superseded on the invoice date and of non-governing amendments.

        Replaced text is not superseded text (SPEC 3.4.3, P48, P50): a price
        line that a governing amendment replaces does not count here.
        """
        old: set[int] = set()
        for standing in standings:
            statement = standing.statement
            if statement.kind != "price" or statement.price_cents is None or standing.status == "governs":
                continue
            amendment = self.ledger.document_kind(statement.where.document_id) == "amendment"
            if standing.status == "superseded" or (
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
                    f"line {line_no}: a {standing.status} document {label}"
                    f" states {statement.price_cents} cents, not the price in force {in_force}"
                )
        return old

    def _tier_amount(
        self,
        check: LineCheck,
        statement: Statement,
        invoice: Invoice,
        dates: WorldDates,
        vendor_id: str,
        result: Derivation,
    ) -> tuple[int, int, tuple[tuple[int, int], ...]] | None:
        """The line amount under the tier table, the lower bound of the band reached, and the bands."""
        line_no = check.line.line_no
        if statement.period is None or statement.counting is None or statement.pricing is None:
            result.problems.append(f"line {line_no}: the tier table states no period, counting rule or pricing rule")
            return None
        start, end = self._period(statement.period, invoice.invoice_date, vendor_id)
        if start is None:
            result.problems.append(f"line {line_no}: the contract year of the tier table has no start")
            return None
        assert check.quantity is not None and end is not None
        if statement.counting == "receipts":
            period_last_day = end - datetime.timedelta(days=1)
            last = self._received_in_period(vendor_id, check.item_id, start, min(period_last_day, dates.case_date))
            first = last - check.quantity + 1
        else:
            first = self._invoiced_in_period(vendor_id, check.item_id, start, invoice.invoice_date) + 1
            last = first + check.quantity - 1
        if first < 1:
            result.problems.append(f"line {line_no}: fewer units counted in the period than the invoice bills")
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

    def _received_in_period(self, vendor_id: str, item_id: str, start: datetime.date, up_to: datetime.date) -> int:
        """Receipts of the item on the vendor's POs that cite its base contract, from start up to up_to."""
        ledger = self.ledger
        numbers = ledger.base_contract_numbers(vendor_id)
        total = 0
        for po in ledger.pos_by_vendor.get(vendor_id, []):
            if col_optional_text(po, "contract_reference", "erp.purchase_orders") not in numbers:
                continue
            for line in ledger.po_line_for_item(col_text(po, "po_id", "erp.purchase_orders"), item_id):
                for receipt, receipt_line in ledger.receipt_lines(
                    col_text(line, "po_line_id", "erp.purchase_order_lines"), up_to
                ):
                    if col_date(receipt, "received_on", "erp.goods_receipts") >= start:
                        total += col_int(receipt_line, "quantity_received", "erp.goods_receipt_lines")
        return total

    def _invoiced_in_period(self, vendor_id: str, item_id: str, start: datetime.date, before: datetime.date) -> int:
        ledger = self.ledger
        total = 0
        for posted in ledger.posted_invoices(vendor_id):
            if not start <= col_date(posted, "invoice_date", "erp.invoices") < before:
                continue
            for line in ledger.invoice_lines_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"), []):
                if col_optional_text(line, "item_id", "erp.invoice_lines") == item_id:
                    total += col_int(line, "quantity", "erp.invoice_lines")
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
        governing = [
            standing.statement
            for standing in self.corpus.standings(vendor_id, (kind,), day)
            if standing.status == "governs"
        ]
        rules = {(statement.rule, statement.threshold_cents) for statement in governing}
        if len(rules) > 1:
            result.problems.append(f"the governing contract text states {len(rules)} different {kind} rules")
            return None
        return governing[0] if governing else None

    def _charges(self, invoice: Invoice, vendor_id: str, po: Row | None, result: Derivation) -> None:
        """Order 9: freight or tax charges that the governing contract text makes not billable."""
        for line in invoice.charges:
            rule = self._charge_rule(vendor_id, line.kind, invoice.invoice_date, result)
            if rule is None or rule.rule == "billable":
                continue
            if rule.rule == "billable_below":
                if po is None:
                    result.problems.append(
                        f"line {line.line_no}: no compared PO to value against the freight threshold"
                    )
                    continue
                value = sum(
                    col_int(row, "quantity", "erp.purchase_order_lines")
                    * col_int(row, "unit_price_cents", "erp.purchase_order_lines")
                    for row in self.ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders"))
                )
                if value < (rule.threshold_cents or 0):
                    continue
            self._satisfy(result, "freight_or_tax_not_billable", [line.line_no])

    def _discount(self, invoice: Invoice, dates: WorldDates, vendor_id: str, result: Derivation) -> int:
        """Order 10: an early-payment discount whose window is open on the scheduled payment-run date."""
        terms = [
            standing.statement
            for standing in self.corpus.standings(vendor_id, ("terms",), invoice.invoice_date)
            if standing.status == "governs"
        ]
        if len(terms) > 1:
            result.problems.append(f"{len(terms)} governing payment-terms statements")
            return 0
        if not terms:
            return 0
        statement = terms[0]
        assert statement.rate is not None and statement.window_days is not None
        basis = dates.received_date if statement.basis == "received_date" else invoice.invoice_date
        if not basis <= dates.run_date <= basis + datetime.timedelta(days=statement.window_days):
            return 0
        base = sum(line.amount_cents for line in invoice.goods) if statement.base == "goods" else invoice.total_cents
        if invoice.discount_cents:
            return 0
        self._satisfy(result, "early_payment_discount", [])
        return round_half_up(Decimal(base) * statement.rate / 100)

    def _bank_details(self, invoice: Invoice, dates: WorldDates, vendor_id: str, result: Derivation) -> None:
        """Order 11: remit-to details that differ from the vendor master's current account on the case date."""
        accounts = self.ledger.current_accounts(vendor_id, dates.case_date)
        if len(accounts) != 1:
            result.problems.append(f"the vendor master has {len(accounts)} current accounts on the case date")
            return
        account = accounts[0]
        table = "erp.vendor_bank_accounts"
        current = (
            col_text(account, "bank_name", table),
            col_text(account, "routing_number", table),
            col_text(account, "account_number", table),
        )
        if current != (invoice.bank_name, invoice.routing_number, invoice.account_number):
            self._satisfy(result, "bank_details_changed", [])
            result.bank_change_confirmed = bool(
                self.ledger.confirming_records(
                    vendor_id, invoice.routing_number, invoice.account_number, invoice.invoice_date
                )
            )

    # Decision, payable, ledger rows.

    def _decide(self, invoice: Invoice, compared: Row | None, discount: int, result: Derivation) -> None:
        """The decision and payable of the first code's row (SPEC 3.4.1), or pay in full when there is none."""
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

    def _ledger_rows(self, invoice: Invoice, dates: WorldDates, vendor_id: str, result: Derivation) -> None:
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
                accounts = self.ledger.current_accounts(vendor_id, dates.case_date)
                if len(accounts) != 1:
                    return
                table = "erp.vendor_bank_accounts"
                changes = [
                    bank_account_change(
                        invoice.vendor_code, invoice.routing_number, invoice.account_number, "made_current"
                    ),
                    bank_account_change(
                        invoice.vendor_code,
                        col_text(accounts[0], "routing_number", table),
                        col_text(accounts[0], "account_number", table),
                        "retired",
                    ),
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
            accounts = self.ledger.current_accounts(vendor_id, dates.case_date)
            if len(accounts) != 1:
                return
            account = col_text(accounts[0], "account_number", "erp.vendor_bank_accounts")
            rows.update(controller_outcome="approve", case_outcome="paid")
            rows["payments"] = [self._payment(invoice, account, result)]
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
            result.needs.append(Need(code, None, policy[0], 0))
        elif code in ("superseding_amendment", "volume_tier", "price_above_contract", "unit_of_measure", None):
            flagged = result.lines_by_code.get(code, []) if code is not None else []
            lines = [by_line[number] for number in flagged if number in by_line] or list(by_line.values())
            sections: dict[SectionRef, LineCheck] = {}
            for check in lines:
                where = self._item_section(check, code, vendor_id, day, result)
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

    def _item_section(
        self, check: LineCheck, code: str | None, vendor_id: str, day: datetime.date, result: Derivation
    ) -> SectionRef | None:
        """The governing section of an item need: the stated conversion (source 1) or the price in force (6.10)."""
        if code == "unit_of_measure" and "contract" in check.factor_sources:
            stated = sorted(
                {
                    standing.statement.where
                    for standing in self.corpus.standings(vendor_id, ("conversion",), day)
                    if standing.status == "governs"
                    and standing.statement.factor == check.factor
                    and self.corpus.family_covers(standing.statement, check.item_id)
                },
                key=lambda where: (where.document_id, where.section_number),
            )
            if len(stated) != 1:
                result.problems.append(f"line {check.line.line_no}: {len(stated)} governing sections state the factor")
                return None
            return stated[0]
        if check.price_statement is None:
            result.problems.append(f"line {check.line.line_no}: no governing price section")
            return None
        return check.price_statement.where

    def _sections_naming(self, item_id: str, vendor_id: str) -> list[tuple[str, str]]:
        ledger = self.ledger
        tokens = [ledger.item_number(item_id)]
        part = ledger.part_number(vendor_id, item_id)
        if part is not None:
            tokens.append(part)
        found: list[tuple[str, str]] = []
        for document_id in self.corpus.vendor_documents(vendor_id):
            for section in ledger.sections_by_document.get(document_id, []):
                body = col_text(section, "body", "kb.sections")
                if any(re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", body) for token in tokens):
                    found.append((document_id, col_text(section, "section_number", "kb.sections")))
        return found

    def _item_pointers(self, item_id: str, where: SectionRef, day: datetime.date) -> int | None:
        vendor_id = self.ledger.document_vendor(where.document_id)
        if vendor_id is None:
            return 0
        naming = self._sections_naming(item_id, vendor_id)
        if (where.document_id, where.section_number) in naming:
            return 0
        return self._shortest_chain(naming, where.document_id, day)

    def _vendor_pointers(self, vendor_id: str, where: SectionRef, day: datetime.date) -> int | None:
        if self.ledger.document_kind(where.document_id) != "amendment":
            return 0
        starts = [
            (col_text(row, "document_id", "kb.documents"), col_text(section, "section_number", "kb.sections"))
            for row in self.ledger.master_agreements(vendor_id)
            for section in self.ledger.sections_by_document.get(col_text(row, "document_id", "kb.documents"), [])
        ]
        return self._shortest_chain(starts, where.document_id, day)

    def _shortest_chain(self, starts: Sequence[tuple[str, str]], target: str, day: datetime.date) -> int | None:
        """Pointers on the shortest chain of typed references from a start section to the target document."""
        labels: dict[str, list[str]] = {}
        for document_id, row in self.ledger.documents_by_id.items():
            labels.setdefault(col_text(row, "label", "kb.documents"), []).append(document_id)
        queue: deque[tuple[str, str, int]] = deque((document, section, 0) for document, section in starts)
        seen: set[tuple[str, str]] = set(starts)
        while queue:
            document, section, depth = queue.popleft()
            for reference in self.references:
                if (reference.source_document_id, reference.source_section_number) != (document, section):
                    continue
                for candidate in labels.get(reference.target_label, []):
                    reached = self.ledger.resolve(candidate, day)
                    if reached is None:
                        continue
                    if reached == target:
                        return depth + 1
                    for next_section in self.ledger.sections_by_document.get(reached, []):
                        key = (reached, col_text(next_section, "section_number", "kb.sections"))
                        if key not in seen:
                            seen.add(key)
                            queue.append((key[0], key[1], depth + 1))
        return None

    def _flags(
        self,
        invoice: Invoice,
        vendor_id: str,
        item_ids: set[str],
        prefixes: Sequence[str],
        memory: Sequence[MemoryFact],
        result: Derivation,
    ) -> None:
        """SPEC 4.7 needs revision, and whether vendor records decide the case (6.0 and 7.1 VR)."""
        revision = False
        if invoice.po_reference is not None and result.cited_po_matches is False:
            revision = True
        if invoice.po_reference is None and len(self.ledger.matching_pos(vendor_id, item_ids)) != 1:
            revision = True
        family_facts = {(fact.family, fact.from_uom.casefold(), fact.to_uom.casefold()) for fact in memory}
        for check in result.lines:
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
            family = col_text(self.ledger.items_by_id[check.item_id], "product_group", "erp.items")
            if (check.line.uom or "").casefold() != po_uom.casefold() and (
                family,
                (check.line.uom or "").casefold(),
                po_uom.casefold(),
            ) not in family_facts:
                revision = True
            po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
            statement = check.price_statement
            if (
                statement is not None
                and check.price is not None
                and check.price != po_price
                and check.price == check.price_in_force
                and self.ledger.document_kind(statement.where.document_id) == "amendment"
            ):
                revision = True
        result.needs_revision = revision
        by_shipment = len(result.candidate_pos) > 1 and result.compared_po is not None
        by_records = any(check.factor_sources == ["vendor records"] for check in result.lines)
        result.needs_vendor_records = by_shipment or by_records


def _add_years(day: datetime.date, years: int) -> datetime.date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def references_from_manifest(corpus: Mapping[str, object]) -> list[Reference]:
    """The typed references of the corpus manifest (contract 6.1)."""
    found: list[Reference] = []
    for index, raw in enumerate(as_list(corpus.get("references", []), "corpus_manifest.references")):
        where = f"corpus_manifest.references[{index}]"
        entry = as_object(raw, where)
        source = as_object(entry["source"], f"{where}.source")
        resolution: list[tuple[datetime.date, datetime.date | None, str | None]] = []
        for part_index, part_raw in enumerate(as_list(entry.get("resolution", []), f"{where}.resolution")):
            part = as_object(part_raw, f"{where}.resolution[{part_index}]")
            end = part.get("to")
            resolution.append(
                (
                    datetime.date.fromisoformat(as_text(part["from"], "from")),
                    None if end is None else datetime.date.fromisoformat(as_text(end, "to")),
                    as_optional_text(part.get("document_id"), "document_id"),
                )
            )
        found.append(
            Reference(
                source_document_id=as_text(source["document_id"], f"{where}.source.document_id"),
                source_section_number=as_text(source["section_number"], f"{where}.source.section_number"),
                phrase=as_text(entry["phrase"], f"{where}.phrase"),
                target_label=as_text(entry["target_label"], f"{where}.target_label"),
                resolution=tuple(resolution),
            )
        )
    return found
