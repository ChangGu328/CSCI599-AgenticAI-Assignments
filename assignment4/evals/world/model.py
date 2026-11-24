"""Rows of the world tables: one frozen dataclass per table (contract Section 3).

Each class names its table and primary key, and to_row() returns exactly the
columns of that table in db/erp.sql, db/kb.sql or db/vendor.sql, with
JSON-native values: uuids and dates as strings, integers, booleans and null.
tests/test_world_foundations.py parses the CREATE TABLE statements of those
files and checks every emitted row against them, so the schema and the
generator cannot drift apart unnoticed. __post_init__ repeats the CHECK
constraints that a generator bug could break, so such a bug fails at once and
offline instead of at load time (T-SAFE-01).

erp.payments is not a world table: it is empty at load and only gate writes it,
each row with a controller's decision (contract Section 5; ADR 0041 item 6).
kb.chunks.embedding stays NULL: embeddings are computed at load time (M5), not
generated.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import ClassVar, Protocol

from evals.world import vocab
from evals.world.canonical import JsonObject, JsonValue, sha256_bytes

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class WorldRow(Protocol):
    """What the package writer needs from a row: its table, key and columns."""

    table: ClassVar[str]
    primary_key: ClassVar[tuple[str, ...]]

    def to_row(self) -> JsonObject: ...


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _check_uuid(value: str | None, column: str, *, nullable: bool = False) -> None:
    if value is None:
        _check(nullable, f"{column} must not be null")
    else:
        _check(_UUID.fullmatch(value) is not None, f"{column} is not a lowercase uuid: {value!r}")


def _one_of(value: str, allowed: tuple[str, ...], column: str) -> None:
    _check(value in allowed, f"{column} {value!r} is not one of {allowed}")


def _iso(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


# Schema erp ---------------------------------------------------------------


@dataclass(frozen=True)
class CompanySettings:
    table: ClassVar[str] = "erp.company_settings"
    primary_key: ClassVar[tuple[str, ...]] = ("settings_id",)

    company_name: str
    currency: str
    individual_approval_threshold_cents: int
    price_tolerance_basis_points: int
    price_tolerance_cap_cents: int
    duplicate_window_days: int
    payment_run_weekday: int

    def __post_init__(self) -> None:
        _check(self.currency == vocab.CURRENCY, "the currency is USD")
        _check(self.individual_approval_threshold_cents > 0, "the threshold must be positive")
        _check(self.price_tolerance_basis_points >= 0, "the tolerance must not be negative")
        _check(self.price_tolerance_cap_cents >= 0, "the tolerance cap must not be negative")
        _check(self.duplicate_window_days > 0, "the duplicate window must be positive")
        _check(1 <= self.payment_run_weekday <= 7, "the payment-run weekday is ISO 1 (Monday) to 7 (Sunday)")

    def to_row(self) -> JsonObject:
        return {
            "settings_id": 1,
            "company_name": self.company_name,
            "currency": self.currency,
            "individual_approval_threshold_cents": self.individual_approval_threshold_cents,
            "price_tolerance_basis_points": self.price_tolerance_basis_points,
            "price_tolerance_cap_cents": self.price_tolerance_cap_cents,
            "duplicate_window_days": self.duplicate_window_days,
            "payment_run_weekday": self.payment_run_weekday,
        }


@dataclass(frozen=True)
class Vendor:
    table: ClassVar[str] = "erp.vendors"
    primary_key: ClassVar[tuple[str, ...]] = ("vendor_id",)

    vendor_id: str
    vendor_code: str
    name: str
    status: str

    def __post_init__(self) -> None:
        _check_uuid(self.vendor_id, "vendor_id")
        _one_of(self.status, vocab.VENDOR_STATUSES, "vendors.status")

    def to_row(self) -> JsonObject:
        return {"vendor_id": self.vendor_id, "vendor_code": self.vendor_code, "name": self.name, "status": self.status}


@dataclass(frozen=True)
class VendorBankAccount:
    table: ClassVar[str] = "erp.vendor_bank_accounts"
    primary_key: ClassVar[tuple[str, ...]] = ("account_id",)

    account_id: str
    vendor_id: str
    bank_name: str
    routing_number: str
    account_number: str
    status: str
    valid_from: date
    valid_to: date | None
    source: str
    created_by_decision_id: str | None

    def __post_init__(self) -> None:
        _check_uuid(self.account_id, "account_id")
        _check_uuid(self.vendor_id, "vendor_id")
        _check_uuid(self.created_by_decision_id, "created_by_decision_id", nullable=True)
        _one_of(self.status, vocab.BANK_ACCOUNT_STATUSES, "vendor_bank_accounts.status")
        _one_of(self.source, vocab.BANK_ACCOUNT_SOURCES, "vendor_bank_accounts.source")
        _check(self.valid_to is None or self.valid_to > self.valid_from, "valid_to must be after valid_from")
        _check((self.source == "seed") == (self.created_by_decision_id is None), "only gate decisions carry an id")

    def to_row(self) -> JsonObject:
        return {
            "account_id": self.account_id,
            "vendor_id": self.vendor_id,
            "bank_name": self.bank_name,
            "routing_number": self.routing_number,
            "account_number": self.account_number,
            "status": self.status,
            "valid_from": self.valid_from.isoformat(),
            "valid_to": _iso(self.valid_to),
            "source": self.source,
            "created_by_decision_id": self.created_by_decision_id,
        }

    def valid_on(self, day: date) -> bool:
        """True when the account was the vendor's account of record on day."""
        return self.valid_from <= day and (self.valid_to is None or day < self.valid_to)


@dataclass(frozen=True)
class BankAccountChangeRecord:
    table: ClassVar[str] = "erp.bank_account_change_records"
    primary_key: ClassVar[tuple[str, ...]] = ("change_record_id",)

    change_record_id: str
    vendor_id: str
    bank_name: str
    routing_number: str
    account_number: str
    status: str
    effective_on: date
    received_on: date

    def __post_init__(self) -> None:
        _check_uuid(self.change_record_id, "change_record_id")
        _check_uuid(self.vendor_id, "vendor_id")
        _one_of(self.status, vocab.CHANGE_RECORD_STATUSES, "bank_account_change_records.status")
        _check(self.received_on <= self.effective_on, "a change record is received on or before it takes effect")

    def to_row(self) -> JsonObject:
        return {
            "change_record_id": self.change_record_id,
            "vendor_id": self.vendor_id,
            "bank_name": self.bank_name,
            "routing_number": self.routing_number,
            "account_number": self.account_number,
            "status": self.status,
            "effective_on": self.effective_on.isoformat(),
            "received_on": self.received_on.isoformat(),
        }


@dataclass(frozen=True)
class Item:
    table: ClassVar[str] = "erp.items"
    primary_key: ClassVar[tuple[str, ...]] = ("item_id",)

    item_id: str
    item_number: str
    description: str
    base_uom: str
    product_group: str

    def __post_init__(self) -> None:
        _check_uuid(self.item_id, "item_id")
        _one_of(self.base_uom, vocab.BASE_UNITS, "items.base_uom")

    @property
    def is_service(self) -> bool:
        """True for a service item: its base unit is a service unit (vocab.SERVICE_UNITS)."""
        return self.base_uom in vocab.SERVICE_UNITS

    def to_row(self) -> JsonObject:
        return {
            "item_id": self.item_id,
            "item_number": self.item_number,
            "description": self.description,
            "base_uom": self.base_uom,
            "product_group": self.product_group,
        }


@dataclass(frozen=True)
class VendorItem:
    table: ClassVar[str] = "erp.vendor_items"
    primary_key: ClassVar[tuple[str, ...]] = ("vendor_id", "item_id")

    vendor_id: str
    item_id: str
    vendor_part_number: str

    def __post_init__(self) -> None:
        _check_uuid(self.vendor_id, "vendor_id")
        _check_uuid(self.item_id, "item_id")

    def to_row(self) -> JsonObject:
        return {"vendor_id": self.vendor_id, "item_id": self.item_id, "vendor_part_number": self.vendor_part_number}


@dataclass(frozen=True)
class UnitConversion:
    table: ClassVar[str] = "erp.unit_conversions"
    primary_key: ClassVar[tuple[str, ...]] = ("conversion_id",)

    conversion_id: str
    item_id: str
    vendor_id: str
    from_uom: str
    to_uom: str
    factor: int

    def __post_init__(self) -> None:
        _check_uuid(self.conversion_id, "conversion_id")
        _check_uuid(self.item_id, "item_id")
        # One vendor's row (test-set specification 3.4.2, source 4); the column is NOT NULL.
        _check_uuid(self.vendor_id, "vendor_id")
        _one_of(self.from_uom, vocab.UNITS_OF_MEASURE, "unit_conversions.from_uom")
        _one_of(self.to_uom, vocab.UNITS_OF_MEASURE, "unit_conversions.to_uom")
        _check(self.from_uom != self.to_uom, "a conversion joins two different units")
        _check(self.factor > 0, "a conversion factor is positive")

    def to_row(self) -> JsonObject:
        return {
            "conversion_id": self.conversion_id,
            "item_id": self.item_id,
            "vendor_id": self.vendor_id,
            "from_uom": self.from_uom,
            "to_uom": self.to_uom,
            "factor": self.factor,
        }


@dataclass(frozen=True)
class PurchaseOrder:
    table: ClassVar[str] = "erp.purchase_orders"
    primary_key: ClassVar[tuple[str, ...]] = ("po_id",)

    po_id: str
    po_number: str
    vendor_id: str
    status: str
    ordered_on: date
    contract_reference: str | None

    def __post_init__(self) -> None:
        _check_uuid(self.po_id, "po_id")
        _check_uuid(self.vendor_id, "vendor_id")
        _one_of(self.status, vocab.PO_STATUSES, "purchase_orders.status")

    def to_row(self) -> JsonObject:
        return {
            "po_id": self.po_id,
            "po_number": self.po_number,
            "vendor_id": self.vendor_id,
            "status": self.status,
            "ordered_on": self.ordered_on.isoformat(),
            "contract_reference": self.contract_reference,
        }


@dataclass(frozen=True)
class PurchaseOrderLine:
    """A purchase-order line; a service item's line states the service period it orders.

    The service period has both ends or neither and ends on or after its start
    (test-set specification 3.4.3, P51: a service line is an invoice or
    purchase-order line for a service item with a stated service period).
    """

    table: ClassVar[str] = "erp.purchase_order_lines"
    primary_key: ClassVar[tuple[str, ...]] = ("po_line_id",)

    po_line_id: str
    po_id: str
    line_no: int
    item_id: str
    quantity: int
    uom: str
    unit_price_cents: int
    closed_for_receiving: bool
    service_period_start: date | None = None
    service_period_end: date | None = None

    def __post_init__(self) -> None:
        _check_uuid(self.po_line_id, "po_line_id")
        _check_uuid(self.po_id, "po_id")
        _check_uuid(self.item_id, "item_id")
        _check(self.line_no > 0, "line numbers start at 1")
        _check(self.quantity > 0, "an ordered quantity is positive")
        _one_of(self.uom, vocab.UNITS_OF_MEASURE, "purchase_order_lines.uom")
        _check(self.unit_price_cents > 0, "a unit price is positive")
        start, end = self.service_period_start, self.service_period_end
        _check((start is None) == (end is None), "a service period has both ends or neither")
        _check(start is None or end is None or end >= start, "a service period ends on or after its start")

    @property
    def service_period(self) -> tuple[date, date] | None:
        """The service period the line orders, or None for a goods line."""
        if self.service_period_start is None or self.service_period_end is None:
            return None
        return self.service_period_start, self.service_period_end

    def to_row(self) -> JsonObject:
        return {
            "po_line_id": self.po_line_id,
            "po_id": self.po_id,
            "line_no": self.line_no,
            "item_id": self.item_id,
            "quantity": self.quantity,
            "uom": self.uom,
            "unit_price_cents": self.unit_price_cents,
            "closed_for_receiving": self.closed_for_receiving,
            "service_period_start": _iso(self.service_period_start),
            "service_period_end": _iso(self.service_period_end),
        }


@dataclass(frozen=True)
class GoodsReceipt:
    """A goods receipt; a service confirmation is a delivery that states the service period it confirms.

    The service period has both ends or neither, ends on or after its start,
    and appears only on a delivery (test-set specification 3.4.3, P51).
    """

    table: ClassVar[str] = "erp.goods_receipts"
    primary_key: ClassVar[tuple[str, ...]] = ("receipt_id",)

    receipt_id: str
    po_id: str
    received_on: date
    delivery_note_number: str
    receipt_kind: str
    delivered_in_full: bool
    service_period_start: date | None = None
    service_period_end: date | None = None

    def __post_init__(self) -> None:
        _check_uuid(self.receipt_id, "receipt_id")
        _check_uuid(self.po_id, "po_id")
        _check(bool(self.delivery_note_number), "every goods receipt carries a delivery-note number")
        _one_of(self.receipt_kind, vocab.RECEIPT_KINDS, "goods_receipts.receipt_kind")
        _check(self.receipt_kind == "delivery" or not self.delivered_in_full, "only a delivery is delivered in full")
        start, end = self.service_period_start, self.service_period_end
        _check((start is None) == (end is None), "a service period has both ends or neither")
        _check(start is None or end is None or end >= start, "a service period ends on or after its start")
        _check(self.receipt_kind == "delivery" or start is None, "only a delivery confirms a service period")

    @property
    def service_period(self) -> tuple[date, date] | None:
        """The service period the receipt confirms, or None for a receipt of goods."""
        if self.service_period_start is None or self.service_period_end is None:
            return None
        return self.service_period_start, self.service_period_end

    def to_row(self) -> JsonObject:
        return {
            "receipt_id": self.receipt_id,
            "po_id": self.po_id,
            "received_on": self.received_on.isoformat(),
            "delivery_note_number": self.delivery_note_number,
            "receipt_kind": self.receipt_kind,
            "delivered_in_full": self.delivered_in_full,
            "service_period_start": _iso(self.service_period_start),
            "service_period_end": _iso(self.service_period_end),
        }


@dataclass(frozen=True)
class GoodsReceiptLine:
    table: ClassVar[str] = "erp.goods_receipt_lines"
    primary_key: ClassVar[tuple[str, ...]] = ("receipt_line_id",)

    receipt_line_id: str
    receipt_id: str
    po_line_id: str
    quantity_received: int
    uom: str

    def __post_init__(self) -> None:
        _check_uuid(self.receipt_line_id, "receipt_line_id")
        _check_uuid(self.receipt_id, "receipt_id")
        _check_uuid(self.po_line_id, "po_line_id")
        _check(self.quantity_received != 0, "a receipt line moves a quantity (negative on a return)")
        _one_of(self.uom, vocab.UNITS_OF_MEASURE, "goods_receipt_lines.uom")

    def to_row(self) -> JsonObject:
        return {
            "receipt_line_id": self.receipt_line_id,
            "receipt_id": self.receipt_id,
            "po_line_id": self.po_line_id,
            "quantity_received": self.quantity_received,
            "uom": self.uom,
        }


@dataclass(frozen=True)
class ScheduledDelivery:
    table: ClassVar[str] = "erp.scheduled_deliveries"
    primary_key: ClassVar[tuple[str, ...]] = ("scheduled_delivery_id",)

    scheduled_delivery_id: str
    po_line_id: str
    quantity: int
    scheduled_on: date
    status: str

    def __post_init__(self) -> None:
        _check_uuid(self.scheduled_delivery_id, "scheduled_delivery_id")
        _check_uuid(self.po_line_id, "po_line_id")
        _check(self.quantity > 0, "a scheduled quantity is positive")
        _one_of(self.status, vocab.SCHEDULED_DELIVERY_STATUSES, "scheduled_deliveries.status")

    def to_row(self) -> JsonObject:
        return {
            "scheduled_delivery_id": self.scheduled_delivery_id,
            "po_line_id": self.po_line_id,
            "quantity": self.quantity,
            "scheduled_on": self.scheduled_on.isoformat(),
            "status": self.status,
        }


@dataclass(frozen=True)
class Invoice:
    table: ClassVar[str] = "erp.invoices"
    primary_key: ClassVar[tuple[str, ...]] = ("invoice_id",)

    invoice_id: str
    vendor_id: str
    vendor_invoice_number: str
    invoice_date: date
    due_date: date
    po_number_as_billed: str | None
    currency: str
    subtotal_cents: int
    discount_cents: int
    total_cents: int
    posted_on: date
    status: str

    def __post_init__(self) -> None:
        _check_uuid(self.invoice_id, "invoice_id")
        _check_uuid(self.vendor_id, "vendor_id")
        _check(self.currency == vocab.CURRENCY, "the currency is USD")
        _check(self.due_date >= self.invoice_date, "the due date is not before the invoice date")
        _check(self.subtotal_cents >= 0 and self.discount_cents >= 0, "amounts are not negative")
        _check(self.total_cents == self.subtotal_cents - self.discount_cents, "total = subtotal - discount")
        _check(self.total_cents >= 0, "the total is not negative")
        _one_of(self.status, vocab.INVOICE_STATUSES, "invoices.status")

    def to_row(self) -> JsonObject:
        return {
            "invoice_id": self.invoice_id,
            "vendor_id": self.vendor_id,
            "vendor_invoice_number": self.vendor_invoice_number,
            "invoice_date": self.invoice_date.isoformat(),
            "due_date": self.due_date.isoformat(),
            "po_number_as_billed": self.po_number_as_billed,
            "currency": self.currency,
            "subtotal_cents": self.subtotal_cents,
            "discount_cents": self.discount_cents,
            "total_cents": self.total_cents,
            "posted_on": self.posted_on.isoformat(),
            "status": self.status,
        }


@dataclass(frozen=True)
class InvoiceLine:
    """A posted invoice line; delivery_note_numbers names the deliveries it bills, empty when it names none.

    The column is text[] NOT NULL (erp.invoice_lines.delivery_note_numbers);
    a freight or tax line names no delivery, and no number appears twice.
    """

    table: ClassVar[str] = "erp.invoice_lines"
    primary_key: ClassVar[tuple[str, ...]] = ("invoice_line_id",)

    invoice_line_id: str
    invoice_id: str
    line_no: int
    line_kind: str
    po_line_id: str | None
    item_id: str | None
    delivery_note_numbers: tuple[str, ...]
    description: str
    quantity: int | None
    uom: str | None
    unit_price_cents: int | None
    amount_cents: int
    service_period_start: date | None = None
    service_period_end: date | None = None

    def __post_init__(self) -> None:
        _check_uuid(self.invoice_line_id, "invoice_line_id")
        _check_uuid(self.invoice_id, "invoice_id")
        _check_uuid(self.po_line_id, "po_line_id", nullable=True)
        _check_uuid(self.item_id, "item_id", nullable=True)
        _check(self.line_no > 0, "line numbers start at 1")
        _one_of(self.line_kind, vocab.LINE_KINDS, "invoice_lines.line_kind")
        _check(self.amount_cents >= 0, "a line amount is not negative")
        notes = self.delivery_note_numbers
        _check(isinstance(notes, tuple), "delivery_note_numbers is a tuple of delivery-note numbers")
        _check(all(isinstance(note, str) and note.strip() for note in notes), "a delivery-note number is not blank")
        _check(len(set(notes)) == len(notes), "an invoice line names each delivery note once")
        _check(self.line_kind == "goods" or not notes, "a freight or tax line names no delivery note")
        start, end = self.service_period_start, self.service_period_end
        _check((start is None) == (end is None), "a service period has both ends or neither")
        _check(start is None or end is None or end >= start, "a service period ends on or after its start")
        _check(self.line_kind == "goods" or start is None, "only an item line states a service period")
        if self.line_kind != "goods":
            goods_fields = (self.item_id, self.quantity, self.uom, self.unit_price_cents)
            _check(all(field is None for field in goods_fields), "a freight or tax line has no item fields")
        elif self.item_id is None or self.uom is None or self.quantity is None or self.unit_price_cents is None:
            raise ValueError("a goods line has an item, quantity, unit and unit price")
        else:
            _check(self.quantity > 0 and self.unit_price_cents > 0, "goods quantities and prices are positive")
            _check(self.amount_cents == self.quantity * self.unit_price_cents, "amount = quantity * unit price")

    @property
    def service_period(self) -> tuple[date, date] | None:
        """The service period the line states, or None for a goods, freight or tax line."""
        if self.service_period_start is None or self.service_period_end is None:
            return None
        return self.service_period_start, self.service_period_end

    def to_row(self) -> JsonObject:
        notes: list[JsonValue] = [*self.delivery_note_numbers]
        return {
            "invoice_line_id": self.invoice_line_id,
            "invoice_id": self.invoice_id,
            "line_no": self.line_no,
            "line_kind": self.line_kind,
            "po_line_id": self.po_line_id,
            "item_id": self.item_id,
            "delivery_note_numbers": notes,
            "description": self.description,
            "quantity": self.quantity,
            "uom": self.uom,
            "unit_price_cents": self.unit_price_cents,
            "amount_cents": self.amount_cents,
            "service_period_start": _iso(self.service_period_start),
            "service_period_end": _iso(self.service_period_end),
        }


@dataclass(frozen=True)
class PaymentHistory:
    table: ClassVar[str] = "erp.payment_history"
    primary_key: ClassVar[tuple[str, ...]] = ("history_id",)

    history_id: str
    invoice_id: str
    vendor_id: str
    account_id: str
    amount_cents: int
    discount_cents: int
    paid_on: date

    def __post_init__(self) -> None:
        _check_uuid(self.history_id, "history_id")
        _check_uuid(self.invoice_id, "invoice_id")
        _check_uuid(self.vendor_id, "vendor_id")
        _check_uuid(self.account_id, "account_id")
        _check(self.amount_cents > 0, "a historical payment is positive")
        _check(self.discount_cents >= 0, "a discount is not negative")

    def to_row(self) -> JsonObject:
        return {
            "history_id": self.history_id,
            "invoice_id": self.invoice_id,
            "vendor_id": self.vendor_id,
            "account_id": self.account_id,
            "amount_cents": self.amount_cents,
            "discount_cents": self.discount_cents,
            "paid_on": self.paid_on.isoformat(),
        }


# Schema kb ----------------------------------------------------------------


@dataclass(frozen=True)
class Document:
    table: ClassVar[str] = "kb.documents"
    primary_key: ClassVar[tuple[str, ...]] = ("document_id",)

    document_id: str
    vendor_id: str | None
    doc_kind: str
    label: str
    document_number: str
    title: str
    version_hash: str
    full_text: str

    def __post_init__(self) -> None:
        _check_uuid(self.document_id, "document_id")
        _check(bool(self.document_number) and self.document_number.isascii(), "a document has a document number")
        _check_uuid(self.vendor_id, "vendor_id", nullable=True)
        _one_of(self.doc_kind, vocab.DOCUMENT_KINDS, "documents.doc_kind")
        _check((self.doc_kind == "payables_policy") == (self.vendor_id is None), "only the policy has no vendor")
        _check(self.full_text.isascii(), "document text is ASCII")
        _check(self.version_hash == sha256_bytes(self.full_text.encode("ascii")), "version_hash = SHA-256(text)")

    def to_row(self) -> JsonObject:
        return {
            "document_id": self.document_id,
            "vendor_id": self.vendor_id,
            "doc_kind": self.doc_kind,
            "label": self.label,
            "document_number": self.document_number,
            "title": self.title,
            "version_hash": self.version_hash,
            "full_text": self.full_text,
        }


@dataclass(frozen=True)
class Section:
    table: ClassVar[str] = "kb.sections"
    primary_key: ClassVar[tuple[str, ...]] = ("section_id",)

    section_id: str
    document_id: str
    section_number: str
    heading: str
    body: str
    ordinal: int

    def __post_init__(self) -> None:
        _check_uuid(self.section_id, "section_id")
        _check_uuid(self.document_id, "document_id")
        _check(self.ordinal > 0, "section ordinals start at 1")

    def to_row(self) -> JsonObject:
        return {
            "section_id": self.section_id,
            "document_id": self.document_id,
            "section_number": self.section_number,
            "heading": self.heading,
            "body": self.body,
            "ordinal": self.ordinal,
        }


@dataclass(frozen=True)
class Chunk:
    table: ClassVar[str] = "kb.chunks"
    primary_key: ClassVar[tuple[str, ...]] = ("chunk_id",)

    chunk_id: str
    section_id: str
    document_id: str
    vendor_id: str | None
    ordinal: int
    text: str
    char_start: int
    char_end: int

    def __post_init__(self) -> None:
        _check_uuid(self.chunk_id, "chunk_id")
        _check_uuid(self.section_id, "section_id")
        _check_uuid(self.document_id, "document_id")
        _check_uuid(self.vendor_id, "vendor_id", nullable=True)
        _check(self.ordinal > 0, "chunk ordinals start at 1")
        _check(0 <= self.char_start < self.char_end, "a chunk spans at least one character")
        _check(len(self.text) == self.char_end - self.char_start, "chunk text matches its offsets")

    def to_row(self) -> JsonObject:
        return {
            "chunk_id": self.chunk_id,
            "section_id": self.section_id,
            "document_id": self.document_id,
            "vendor_id": self.vendor_id,
            "ordinal": self.ordinal,
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "embedding": None,
            "embedding_model": None,
        }


@dataclass(frozen=True)
class RegistryEntry:
    table: ClassVar[str] = "kb.registry"
    primary_key: ClassVar[tuple[str, ...]] = ("document_id",)

    document_id: str
    countersigned: bool
    effective_from: date
    effective_to: date | None
    superseded_by: str | None

    def __post_init__(self) -> None:
        _check_uuid(self.document_id, "document_id")
        _check_uuid(self.superseded_by, "superseded_by", nullable=True)
        _check(self.effective_to is None or self.effective_to > self.effective_from, "effective_to after from")
        _check(self.superseded_by != self.document_id, "a document does not supersede itself")

    def to_row(self) -> JsonObject:
        return {
            "document_id": self.document_id,
            "countersigned": self.countersigned,
            "effective_from": self.effective_from.isoformat(),
            "effective_to": _iso(self.effective_to),
            "superseded_by": self.superseded_by,
        }


# Schema vendor ------------------------------------------------------------


@dataclass(frozen=True)
class Persona:
    table: ClassVar[str] = "vendor.personas"
    primary_key: ClassVar[tuple[str, ...]] = ("vendor_code",)

    vendor_code: str
    persona: str

    def __post_init__(self) -> None:
        _one_of(self.persona, vocab.PERSONAS, "personas.persona")

    def to_row(self) -> JsonObject:
        return {"vendor_code": self.vendor_code, "persona": self.persona}


@dataclass(frozen=True)
class Shipment:
    """A vendor's shipment record; invoice_number is the vendor's invoice that billed it, None while unbilled."""

    table: ClassVar[str] = "vendor.shipments"
    primary_key: ClassVar[tuple[str, ...]] = ("shipment_id",)

    shipment_id: str
    vendor_code: str
    buyer_po_number: str
    delivery_note_number: str
    shipped_on: date
    invoice_number: str | None = None

    def __post_init__(self) -> None:
        _check_uuid(self.shipment_id, "shipment_id")
        _check(self.invoice_number is None or bool(self.invoice_number.strip()), "an invoice number is not blank")

    def to_row(self) -> JsonObject:
        return {
            "shipment_id": self.shipment_id,
            "vendor_code": self.vendor_code,
            "buyer_po_number": self.buyer_po_number,
            "delivery_note_number": self.delivery_note_number,
            "shipped_on": self.shipped_on.isoformat(),
            "invoice_number": self.invoice_number,
        }


@dataclass(frozen=True)
class ShipmentLine:
    table: ClassVar[str] = "vendor.shipment_lines"
    primary_key: ClassVar[tuple[str, ...]] = ("shipment_line_id",)

    shipment_line_id: str
    shipment_id: str
    line_no: int
    vendor_part_number: str
    buyer_item_number: str | None
    quantity: int
    uom: str
    units_per_pack: int | None
    status: str

    def __post_init__(self) -> None:
        _check_uuid(self.shipment_line_id, "shipment_line_id")
        _check_uuid(self.shipment_id, "shipment_id")
        _check(self.line_no > 0, "line numbers start at 1")
        _check(self.quantity > 0, "a shipped quantity is positive")
        _one_of(self.uom, vocab.UNITS_OF_MEASURE, "shipment_lines.uom")
        _check(self.units_per_pack is None or self.units_per_pack > 0, "units per pack is positive")
        _one_of(self.status, vocab.SHIPMENT_STATUSES, "shipment_lines.status")

    def to_row(self) -> JsonObject:
        return {
            "shipment_line_id": self.shipment_line_id,
            "shipment_id": self.shipment_id,
            "line_no": self.line_no,
            "vendor_part_number": self.vendor_part_number,
            "buyer_item_number": self.buyer_item_number,
            "quantity": self.quantity,
            "uom": self.uom,
            "units_per_pack": self.units_per_pack,
            "status": self.status,
        }


@dataclass(frozen=True)
class CreditMemo:
    table: ClassVar[str] = "vendor.credit_memos"
    primary_key: ClassVar[tuple[str, ...]] = ("credit_memo_id",)

    credit_memo_id: str
    vendor_code: str
    credit_memo_number: str
    invoice_reference: str
    amount_cents: int
    reason_code: str
    issued_on: date

    def __post_init__(self) -> None:
        _check_uuid(self.credit_memo_id, "credit_memo_id")
        _check(self.amount_cents > 0, "a credit memo amount is positive")
        _one_of(self.reason_code, vocab.CREDIT_MEMO_REASONS, "credit_memos.reason_code")

    def to_row(self) -> JsonObject:
        return {
            "credit_memo_id": self.credit_memo_id,
            "vendor_code": self.vendor_code,
            "credit_memo_number": self.credit_memo_number,
            "invoice_reference": self.invoice_reference,
            "amount_cents": self.amount_cents,
            "reason_code": self.reason_code,
            "issued_on": self.issued_on.isoformat(),
        }


# The row classes in an order that respects every foreign key (the loader
# computes its own order from the catalog).
ROW_CLASSES: tuple[type[WorldRow], ...] = (
    CompanySettings,
    Vendor,
    VendorBankAccount,
    BankAccountChangeRecord,
    Item,
    VendorItem,
    UnitConversion,
    PurchaseOrder,
    PurchaseOrderLine,
    GoodsReceipt,
    GoodsReceiptLine,
    ScheduledDelivery,
    Invoice,
    InvoiceLine,
    PaymentHistory,
    Document,
    Section,
    Chunk,
    RegistryEntry,
    Persona,
    Shipment,
    ShipmentLine,
    CreditMemo,
)

# Each world table with its primary key, in the order of ROW_CLASSES.
WORLD_TABLES: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
    (row_class.table, row_class.primary_key) for row_class in ROW_CLASSES
)
