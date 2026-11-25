"""Indexes of the world tables and the SPEC 3.4.3 rules that read only structured records.

The rules, as the test-set specification (version 4, SPEC) states them in
3.3, 3.4.3 and 4.6:

- Governing (P48): a document governs on a date when it is registered,
  countersigned, effective on that date (effective_from inclusive,
  effective_to exclusive) and not superseded on that date. A document is
  superseded on a date when a document that governs on that date supersedes
  it through the registry chain: its superseded-by entry names that
  document, or names one whose entry names it, and so on. A registered
  successor that does not govern on the date supersedes nothing.
- A pointer to a document resolves through the superseded-by chain to the
  version that governs on the date (SPEC 4.6).
- Number normalization: spaces and punctuation removed, letter case folded,
  leading zeros stripped, and the policy's prefixes stripped: the letters
  before the first digit when they are one of the prefixes the policy lists
  (PO, INV and the supplier's initials, contract 11.4), or every letter
  before the first digit when an older policy says so ("such as PO, INV or a
  supplier's initials").
- PO matching: a PO matches when it belongs to the vendor, is open and orders
  every invoiced item. When several match, the compared PO is the one that
  the vendor's shipment record for the invoiced delivery names: a row of
  vendor.shipments whose invoice_number, the vendor's invoice that billed the
  shipment, equals the invoice's number after normalization (SPEC 6.9).
- Received quantity: the sum of the receipt lines posted against the PO line
  up to the case date, returns netted as negative quantities. Receiving is
  open while a scheduled delivery for the line is open and dated after the
  case date; complete when no scheduled delivery is open and the line is
  closed for receiving or its last delivery note is flagged delivered in full.
- Service lines (SPEC 3.4.3, P51): a service period counts as received when a
  delivery receipt posted against the line by the case date states it in
  erp.goods_receipts.service_period_start and service_period_end. A service
  item is an item whose base unit is MO, one month of service (db/erp.sql);
  every other item is goods.
- Duplicate rule: a paid or queued invoice of the same vendor with the same
  number after normalization, or with the same PO, lines (for a service line
  with the service period it states), amounts and an invoice date within the
  resubmission window.
- Bank details: the vendor master's current account is the account valid on
  the case date; a change record confirms a change when it is the vendor's,
  confirmed, names the invoice's remit-to account and is effective on or
  before the invoice date. The banks of the world are the (bank name,
  routing number) pairs of the vendor accounts and the change records.
- Delivery notes: a posted invoice line names its deliveries in
  delivery_note_numbers (contract 11.6, D35; the single
  delivery_note_number in older worlds).
- Payment calendar: the scheduled payment-run date is the first run weekday
  on or after the case date (contract 10.3).
- Route: individual approval when the exception set is not empty, the total
  is at or above the approval threshold, or the bank details change;
  otherwise the payment run (SPEC 3.4.3, P39).

Every column name of the world tables is read here (schema files plus the
changes of contract 10.4).
"""

from __future__ import annotations

import datetime
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from evals.checks.loader import (
    Row,
    SchemaError,
    WorldPackage,
    as_bool,
    as_date,
    as_int,
    as_optional_date,
    as_optional_text,
    as_text,
    delivery_notes,
)

INDIVIDUAL_APPROVAL = "individual_approval"
PAYMENT_RUN = "payment_run"
# The base unit that marks a service item, one month of service (db/erp.sql, erp.items).
SERVICE_UNIT = "MO"


def col_text(row: Row, name: str, table: str) -> str:
    return as_text(_column(row, name, table), f"{table}.{name}")


def col_optional_text(row: Row, name: str, table: str) -> str | None:
    return as_optional_text(_column(row, name, table), f"{table}.{name}")


def col_int(row: Row, name: str, table: str) -> int:
    return as_int(_column(row, name, table), f"{table}.{name}")


def col_bool(row: Row, name: str, table: str) -> bool:
    return as_bool(_column(row, name, table), f"{table}.{name}")


def col_date(row: Row, name: str, table: str) -> datetime.date:
    return as_date(_column(row, name, table), f"{table}.{name}")


def col_optional_date(row: Row, name: str, table: str) -> datetime.date | None:
    return as_optional_date(_column(row, name, table), f"{table}.{name}")


def _column(row: Row, name: str, table: str) -> object:
    if name not in row:
        raise SchemaError(f"{table}: a row lacks the column {name}")
    return row[name]


_NOT_ALPHANUMERIC = re.compile(r"[^0-9A-Za-z]")
_LEADING_LETTERS = re.compile(r"^[a-z]+(?=[0-9])")
# The prefix rule of a policy that strips every letter before the first digit ("such as PO, INV or a
# supplier's initials"); normalize_number takes it in place of a list of prefixes.
LEADING_LETTERS = "<the letters before the first digit>"


def normalize_number(text: str, prefixes: Iterable[str]) -> str:
    """Normalize an invoice or PO number by the policy's rule (SPEC 3.4.3, Number normalization).

    Letters folded, spaces and punctuation removed, the policy's prefixes
    stripped, leading zeros removed. With LEADING_LETTERS every letter before
    the first digit is stripped; otherwise the letters before the first digit
    are stripped exactly when they are one of the listed prefixes ("the
    letters before the first digit are removed when they are one of the
    prefixes this policy lists", contract 11.4), so an unlisted run of letters
    stays whole.
    """
    listed = list(prefixes)
    value = _NOT_ALPHANUMERIC.sub("", text).casefold()
    run = _LEADING_LETTERS.match(value)
    if run is not None and (
        LEADING_LETTERS in listed or run.group(0) in {_NOT_ALPHANUMERIC.sub("", p).casefold() for p in listed}
    ):
        value = value[run.end() :]
    return value.lstrip("0")


def payment_run_date(case_date: datetime.date, weekday: int) -> datetime.date:
    """The first payment run on or after the case date; weekday is ISO (1 Monday to 7 Sunday)."""
    return case_date + datetime.timedelta(days=(weekday - case_date.isoweekday()) % 7)


def route_for(exceptions: Sequence[str], total_cents: int, threshold_cents: int, bank_change: bool) -> str:
    if exceptions or total_cents >= threshold_cents or bank_change:
        return INDIVIDUAL_APPROVAL
    return PAYMENT_RUN


@dataclass(frozen=True)
class RegistryEntry:
    document_id: str
    countersigned: bool
    effective_from: datetime.date
    effective_to: datetime.date | None
    superseded_by: str | None

    def effective_on(self, day: datetime.date) -> bool:
        return self.effective_from <= day and (self.effective_to is None or day < self.effective_to)


class Ledger:
    """Lookups over the world tables of one world package."""

    def __init__(self, world: WorldPackage) -> None:
        self.world = world
        settings = world.table("erp.company_settings")
        if len(settings) != 1:
            raise SchemaError(f"erp.company_settings: expected 1 row, found {len(settings)}")
        self.settings = settings[0]
        self.vendors_by_id = _index(world.table("erp.vendors"), "vendor_id", "erp.vendors")
        self.vendors_by_code = _index(world.table("erp.vendors"), "vendor_code", "erp.vendors")
        self.accounts_by_vendor = _group(
            world.table("erp.vendor_bank_accounts"), "vendor_id", "erp.vendor_bank_accounts"
        )
        self.change_records = world.table("erp.bank_account_change_records")
        self.items_by_id = _index(world.table("erp.items"), "item_id", "erp.items")
        self.items_by_number = _index(world.table("erp.items"), "item_number", "erp.items")
        self.vendor_items = {
            (col_text(row, "vendor_id", "erp.vendor_items"), col_text(row, "item_id", "erp.vendor_items")): row
            for row in world.table("erp.vendor_items")
        }
        self.conversions = world.table("erp.unit_conversions")
        self.pos_by_id = _index(world.table("erp.purchase_orders"), "po_id", "erp.purchase_orders")
        self.pos_by_number = _index(world.table("erp.purchase_orders"), "po_number", "erp.purchase_orders")
        self.pos_by_vendor = _group(world.table("erp.purchase_orders"), "vendor_id", "erp.purchase_orders")
        self.po_lines_by_id = _index(world.table("erp.purchase_order_lines"), "po_line_id", "erp.purchase_order_lines")
        self.po_lines_by_po = _group(world.table("erp.purchase_order_lines"), "po_id", "erp.purchase_order_lines")
        self.receipts_by_id = _index(world.table("erp.goods_receipts"), "receipt_id", "erp.goods_receipts")
        self.receipts_by_note = _index(world.table("erp.goods_receipts"), "delivery_note_number", "erp.goods_receipts")
        self.receipt_lines_by_po_line = _group(
            world.table("erp.goods_receipt_lines"), "po_line_id", "erp.goods_receipt_lines"
        )
        self.receipt_lines_by_receipt = _group(
            world.table("erp.goods_receipt_lines"), "receipt_id", "erp.goods_receipt_lines"
        )
        self.scheduled_by_po_line = _group(
            world.table("erp.scheduled_deliveries"), "po_line_id", "erp.scheduled_deliveries"
        )
        self.invoices_by_id = _index(world.table("erp.invoices"), "invoice_id", "erp.invoices")
        self.invoices_by_vendor = _group(world.table("erp.invoices"), "vendor_id", "erp.invoices")
        self.invoice_lines_by_invoice = _group(world.table("erp.invoice_lines"), "invoice_id", "erp.invoice_lines")
        self.history_by_invoice = _index(world.table("erp.payment_history"), "invoice_id", "erp.payment_history")
        self.documents_by_id = _index(world.table("kb.documents"), "document_id", "kb.documents")
        self.sections_by_document = _group(world.table("kb.sections"), "document_id", "kb.sections")
        self.registry = {
            col_text(row, "document_id", "kb.registry"): RegistryEntry(
                document_id=col_text(row, "document_id", "kb.registry"),
                countersigned=col_bool(row, "countersigned", "kb.registry"),
                effective_from=col_date(row, "effective_from", "kb.registry"),
                effective_to=col_optional_date(row, "effective_to", "kb.registry"),
                superseded_by=col_optional_text(row, "superseded_by", "kb.registry"),
            )
            for row in world.table("kb.registry")
        }
        self.shipments_by_vendor = _group(world.table("vendor.shipments"), "vendor_code", "vendor.shipments")
        self.shipment_lines_by_shipment = _group(
            world.table("vendor.shipment_lines"), "shipment_id", "vendor.shipment_lines"
        )
        # A memo without a vendor code or an invoice reference is a schema violation that C-03 reports; it is left
        # out here so that the rest of the world stays readable.
        self.credit_memos_by_vendor = _group(
            [
                row
                for row in world.table("vendor.credit_memos")
                if isinstance(row.get("vendor_code"), str) and isinstance(row.get("invoice_reference"), str)
            ],
            "vendor_code",
            "vendor.credit_memos",
        )

    # Company settings (contract 10.3 and 10.4).

    @property
    def threshold_cents(self) -> int:
        return col_int(self.settings, "individual_approval_threshold_cents", "erp.company_settings")

    @property
    def tolerance_basis_points(self) -> int:
        return col_int(self.settings, "price_tolerance_basis_points", "erp.company_settings")

    @property
    def tolerance_cap_cents(self) -> int:
        return col_int(self.settings, "price_tolerance_cap_cents", "erp.company_settings")

    @property
    def duplicate_window_days(self) -> int:
        return col_int(self.settings, "duplicate_window_days", "erp.company_settings")

    @property
    def payment_run_weekday(self) -> int:
        return col_int(self.settings, "payment_run_weekday", "erp.company_settings")

    # Registry.

    def successors(self, document_id: str) -> list[str]:
        """The documents the superseded-by chain of document_id names, in order, cut before any repeat."""
        chain: list[str] = []
        entry = self.registry.get(document_id)
        current = None if entry is None else entry.superseded_by
        while current is not None and current != document_id and current not in chain:
            chain.append(current)
            entry = self.registry.get(current)
            current = None if entry is None else entry.superseded_by
        return chain

    def chain_repeats(self, document_id: str) -> bool:
        """True when the superseded-by chain of document_id names a document twice (SPEC 3.4.3 forbids it)."""
        chain = self.successors(document_id)
        last = chain[-1] if chain else document_id
        entry = self.registry.get(last)
        return entry is not None and entry.superseded_by is not None

    def governs(self, document_id: str, day: datetime.date) -> bool:
        """SPEC 3.4.3 Governing documents (P48); a document on a repeating chain never governs through itself."""
        return self._governs(document_id, day, frozenset())

    def _governs(self, document_id: str, day: datetime.date, visiting: frozenset[str]) -> bool:
        entry = self.registry.get(document_id)
        if entry is None or not entry.countersigned or not entry.effective_on(day) or document_id in visiting:
            return False
        inner = visiting | {document_id}
        return not any(self._governs(successor, day, inner) for successor in self.successors(document_id))

    def superseded_on(self, document_id: str, day: datetime.date) -> bool:
        inner = frozenset({document_id})
        return any(self._governs(successor, day, inner) for successor in self.successors(document_id))

    def resolve(self, document_id: str, day: datetime.date) -> str | None:
        """The version a pointer to document_id reaches on day through the superseded-by chain (SPEC 4.6)."""
        return next(
            (version for version in (document_id, *self.successors(document_id)) if self.governs(version, day)), None
        )

    def document_label(self, document_id: str) -> str:
        return col_text(self.documents_by_id[document_id], "label", "kb.documents")

    def document_vendor(self, document_id: str) -> str | None:
        return col_optional_text(self.documents_by_id[document_id], "vendor_id", "kb.documents")

    def document_kind(self, document_id: str) -> str:
        return col_text(self.documents_by_id[document_id], "doc_kind", "kb.documents")

    def section(self, document_id: str, section_number: str) -> Row | None:
        for row in self.sections_by_document.get(document_id, []):
            if col_text(row, "section_number", "kb.sections") == section_number:
                return row
        return None

    def master_agreements(self, vendor_id: str) -> list[Row]:
        """The vendor's registered master agreements."""
        return [
            row
            for row in self.documents_by_id.values()
            if col_optional_text(row, "vendor_id", "kb.documents") == vendor_id
            and col_text(row, "doc_kind", "kb.documents") == "master_agreement"
            and col_text(row, "document_id", "kb.documents") in self.registry
        ]

    def base_contract_numbers(self, vendor_id: str) -> set[str]:
        return {col_text(row, "document_number", "kb.documents") for row in self.master_agreements(vendor_id)}

    # Items and purchase orders.

    def item_number(self, item_id: str) -> str:
        return col_text(self.items_by_id[item_id], "item_number", "erp.items")

    def is_service_item(self, item_id: str) -> bool:
        """Whether the item is a service item: its base unit is MO (db/erp.sql); every other item is goods."""
        return col_text(self.items_by_id[item_id], "base_uom", "erp.items").casefold() == SERVICE_UNIT.casefold()

    def part_number(self, vendor_id: str, item_id: str) -> str | None:
        row = self.vendor_items.get((vendor_id, item_id))
        return None if row is None else col_text(row, "vendor_part_number", "erp.vendor_items")

    def po_lines(self, po_id: str) -> list[Row]:
        return self.po_lines_by_po.get(po_id, [])

    def po_item_ids(self, po_id: str) -> set[str]:
        return {col_text(line, "item_id", "erp.purchase_order_lines") for line in self.po_lines(po_id)}

    def po_matches(self, po: Row, vendor_id: str, item_ids: set[str]) -> bool:
        """SPEC 3.4.3 PO matching: the vendor's, open, and ordering every invoiced item."""
        return (
            col_text(po, "vendor_id", "erp.purchase_orders") == vendor_id
            and col_text(po, "status", "erp.purchase_orders") == "open"
            and item_ids <= self.po_item_ids(col_text(po, "po_id", "erp.purchase_orders"))
        )

    def matching_pos(self, vendor_id: str, item_ids: set[str]) -> list[Row]:
        return [po for po in self.pos_by_vendor.get(vendor_id, []) if self.po_matches(po, vendor_id, item_ids)]

    def pos_by_normalized(self, number: str, prefixes: Iterable[str]) -> list[Row]:
        target = normalize_number(number, prefixes)
        return [po for name, po in self.pos_by_number.items() if normalize_number(name, prefixes) == target]

    def po_line_for_item(self, po_id: str, item_id: str) -> list[Row]:
        return [
            line for line in self.po_lines(po_id) if col_text(line, "item_id", "erp.purchase_order_lines") == item_id
        ]

    # Receipts.

    def receipt_lines(self, po_line_id: str, up_to: datetime.date) -> list[tuple[Row, Row]]:
        """The receipt lines posted against the PO line on or before up_to, each with its receipt."""
        result: list[tuple[Row, Row]] = []
        for line in self.receipt_lines_by_po_line.get(po_line_id, []):
            receipt = self.receipts_by_id[col_text(line, "receipt_id", "erp.goods_receipt_lines")]
            if col_date(receipt, "received_on", "erp.goods_receipts") <= up_to:
                result.append((receipt, line))
        return result

    def received_quantity(self, po_line_id: str, up_to: datetime.date) -> int:
        return sum(
            col_int(line, "quantity_received", "erp.goods_receipt_lines")
            for _receipt, line in self.receipt_lines(po_line_id, up_to)
        )

    @staticmethod
    def receipt_service_period(receipt: Row) -> tuple[datetime.date | None, datetime.date | None]:
        """The service period a goods receipt states, (None, None) when it states none."""
        return (
            col_optional_date(receipt, "service_period_start", "erp.goods_receipts"),
            col_optional_date(receipt, "service_period_end", "erp.goods_receipts"),
        )

    def service_confirmed(
        self, po_line_id: str, period: tuple[datetime.date, datetime.date], up_to: datetime.date
    ) -> bool:
        """Whether a delivery receipt posted against the PO line on or before up_to states the service period."""
        return any(
            col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
            and self.receipt_service_period(receipt) == period
            for receipt, _line in self.receipt_lines(po_line_id, up_to)
        )

    def receiving_status(self, po_line_id: str, case_date: datetime.date) -> str | None:
        """'open', 'complete', or None when the ledger puts the line in neither state (SPEC 3.4.3)."""
        open_deliveries = [
            row
            for row in self.scheduled_by_po_line.get(po_line_id, [])
            if col_text(row, "status", "erp.scheduled_deliveries") == "open"
        ]
        if any(col_date(row, "scheduled_on", "erp.scheduled_deliveries") > case_date for row in open_deliveries):
            return "open"
        if open_deliveries:
            return None
        line = self.po_lines_by_id[po_line_id]
        if col_bool(line, "closed_for_receiving", "erp.purchase_order_lines"):
            return "complete"
        deliveries = [
            receipt
            for receipt, _line in self.receipt_lines(po_line_id, case_date)
            if col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
        ]
        if deliveries:
            last = max(
                deliveries,
                key=lambda receipt: (
                    col_date(receipt, "received_on", "erp.goods_receipts"),
                    col_text(receipt, "delivery_note_number", "erp.goods_receipts"),
                ),
            )
            if col_bool(last, "delivered_in_full", "erp.goods_receipts"):
                return "complete"
        return None

    # Invoice history and the duplicate rule.

    def posted_invoices(self, vendor_id: str) -> list[Row]:
        """The vendor's posted invoices that are paid or approved and queued for the payment run."""
        return [
            row
            for row in self.invoices_by_vendor.get(vendor_id, [])
            if col_text(row, "status", "erp.invoices") in ("paid", "queued_for_payment_run")
        ]

    def history_po_ids(self, invoice_id: str) -> set[str]:
        ids: set[str] = set()
        for line in self.invoice_lines_by_invoice.get(invoice_id, []):
            po_line_id = col_optional_text(line, "po_line_id", "erp.invoice_lines")
            if po_line_id is not None:
                ids.add(col_text(self.po_lines_by_id[po_line_id], "po_id", "erp.purchase_order_lines"))
        return ids

    @staticmethod
    def posted_line_notes(line: Row) -> tuple[str, ...]:
        """The delivery-note numbers a posted invoice line names (erp.invoice_lines; contract 11.6, D35).

        delivery_note_numbers, a text array that is never null and is empty
        when the line names no delivery; the single delivery_note_number only
        in a world written before the refactor (loader.delivery_notes).
        """
        return delivery_notes(line, "erp.invoice_lines")

    def history_line_keys(self, invoice_id: str) -> list[tuple[object, ...]]:
        keys: list[tuple[object, ...]] = []
        for line in self.invoice_lines_by_invoice.get(invoice_id, []):
            item_id = col_optional_text(line, "item_id", "erp.invoice_lines")
            start = col_optional_date(line, "service_period_start", "erp.invoice_lines")
            end = col_optional_date(line, "service_period_end", "erp.invoice_lines")
            keys.append(
                (
                    col_text(line, "line_kind", "erp.invoice_lines"),
                    None if item_id is None else self.item_number(item_id),
                    _column(line, "quantity", "erp.invoice_lines"),
                    _column(line, "unit_price_cents", "erp.invoice_lines"),
                    col_int(line, "amount_cents", "erp.invoice_lines"),
                    None if start is None or end is None else (start, end),
                )
            )
        return sorted(keys, key=repr)

    # Bank details.

    def current_accounts(self, vendor_id: str, day: datetime.date) -> list[Row]:
        """The vendor master's accounts valid on day; a sound ledger has exactly one."""
        accounts: list[Row] = []
        for row in self.accounts_by_vendor.get(vendor_id, []):
            valid_from = col_date(row, "valid_from", "erp.vendor_bank_accounts")
            valid_to = col_optional_date(row, "valid_to", "erp.vendor_bank_accounts")
            if valid_from <= day and (valid_to is None or day < valid_to):
                accounts.append(row)
        return accounts

    def banks(self) -> set[tuple[str, str]]:
        """The banks of the world: each (bank name, routing number) of a vendor account or a change record.

        SPEC 6.11 and the remit-to rule of 5.1 read a bank as both values
        together: a bank-and-account change changes the bank name and the
        routing number, an account-number-only change keeps both. C-03 checks
        that the names and the routing numbers of the world pair one to one and
        that every remit-to names one of these banks.
        """
        accounts = [row for group in self.accounts_by_vendor.values() for row in group]
        found: set[tuple[str, str]] = set()
        for table, rows in (
            ("erp.vendor_bank_accounts", accounts),
            ("erp.bank_account_change_records", self.change_records),
        ):
            for row in rows:
                found.add((col_text(row, "bank_name", table), col_text(row, "routing_number", table)))
        return found

    def confirming_records(self, vendor_id: str, routing: str, account: str, invoice_date: datetime.date) -> list[Row]:
        """The change records that confirm a change to the invoice's remit-to account (SPEC 3.4.3)."""
        table = "erp.bank_account_change_records"
        return [
            row
            for row in self.change_records
            if col_text(row, "vendor_id", table) == vendor_id
            and col_text(row, "status", table) == "confirmed"
            and col_text(row, "routing_number", table) == routing
            and col_text(row, "account_number", table) == account
            and col_date(row, "effective_on", table) <= invoice_date
        ]

    # Vendor side.

    def shipments_for_po(self, vendor_code: str, po_number: str, prefixes: Sequence[str]) -> list[Row]:
        """The vendor's shipments whose buyer_po_number names the PO after the policy's normalization (SPEC 3.4.3)."""
        number = normalize_number(po_number, prefixes)
        return [
            row
            for row in self.shipments_by_vendor.get(vendor_code, [])
            if normalize_number(col_text(row, "buyer_po_number", "vendor.shipments"), prefixes) == number
        ]

    def vendor_pos_by_normalized(self, vendor_id: str, number: str, prefixes: Sequence[str]) -> list[Row]:
        """The vendor's POs whose number equals the given number after the policy's normalization."""
        target = normalize_number(number, prefixes)
        return [
            po
            for po in self.pos_by_vendor.get(vendor_id, [])
            if normalize_number(col_text(po, "po_number", "erp.purchase_orders"), prefixes) == target
        ]

    def shipments_billed_by(self, vendor_code: str, invoice_number: str, prefixes: Sequence[str]) -> list[Row]:
        """The vendor's shipments whose invoice_number equals invoice_number after normalization; null names none."""
        number = normalize_number(invoice_number, prefixes)
        found: list[Row] = []
        for row in self.shipments_by_vendor.get(vendor_code, []):
            billed = col_optional_text(row, "invoice_number", "vendor.shipments")
            if billed is not None and normalize_number(billed, prefixes) == number:
                found.append(row)
        return found

    def shipment_lines(self, shipment: Row) -> list[Row]:
        return self.shipment_lines_by_shipment.get(col_text(shipment, "shipment_id", "vendor.shipments"), [])

    def credit_memos_for(self, vendor_code: str, invoice_numbers: Iterable[str], prefixes: Sequence[str]) -> list[Row]:
        """The vendor's credit memos whose invoice_reference names one of the invoices after normalization."""
        wanted = {normalize_number(number, prefixes) for number in invoice_numbers}
        return [
            row
            for row in self.credit_memos_by_vendor.get(vendor_code, [])
            if normalize_number(col_text(row, "invoice_reference", "vendor.credit_memos"), prefixes) in wanted
        ]


def _index(rows: Sequence[Row], key: str, table: str) -> dict[str, Row]:
    index: dict[str, Row] = {}
    for row in rows:
        value = col_text(row, key, table)
        if value in index:
            raise SchemaError(f"{table}: {key} {value!a} is not unique")
        index[value] = row
    return index


def _group(rows: Sequence[Row], key: str, table: str) -> dict[str, list[Row]]:
    groups: defaultdict[str, list[Row]] = defaultdict(list)
    for row in rows:
        groups[col_text(row, key, table)].append(row)
    return dict(groups)
