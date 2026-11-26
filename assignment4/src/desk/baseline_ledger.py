"""The reads of the rules-only baseline: TEST-ONLY WIRING, labelled as such (plan Section 7; ADR 0054, item 7).

Every query runs as desk_rw and only reads: the structured ledger (schema erp), the registry
(kb.registry), the metadata of the corpus documents (kb.documents without their text) and of their
sections (number, heading and ordinal). One more query reads the body of one section and the version
hash of its document, and the baseline calls it only to copy the quoted span of a citation that its
rules have already chosen from the metadata; no rule reads clause text (plan Section 7: the baseline
may use the structured ledger and the registry). desk_rw's grants (db/grants.sql) allow every query
here and nothing that writes.

The rows come back as frozen records, one LedgerBook per vendor, so that the rules of desk.baseline
are pure functions of a book and the invoice facts, and a test can build a book by hand.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from servicekit.pg import Database


@dataclass(frozen=True)
class Settings:
    """The world constants of erp.company_settings that the payables policy uses."""

    threshold_cents: int
    tolerance_basis_points: int
    tolerance_cap_cents: int
    duplicate_window_days: int


@dataclass(frozen=True)
class Item:
    item_id: uuid.UUID
    item_number: str
    vendor_part_number: str | None = None


@dataclass(frozen=True)
class OrderLine:
    po_line_id: uuid.UUID
    line_no: int
    item_id: uuid.UUID
    quantity: int
    uom: str
    unit_price_cents: int
    closed_for_receiving: bool = False
    service_period_start: datetime.date | None = None
    service_period_end: datetime.date | None = None


@dataclass(frozen=True)
class PurchaseOrder:
    po_id: uuid.UUID
    po_number: str
    status: str
    ordered_on: datetime.date
    lines: tuple[OrderLine, ...]


@dataclass(frozen=True)
class Receipt:
    """One goods-receipt line: a delivery, a return (negative quantity) or a service confirmation."""

    po_line_id: uuid.UUID
    quantity: int
    uom: str
    received_on: datetime.date
    delivery_note_number: str
    kind: str
    delivered_in_full: bool = False
    service_period_start: datetime.date | None = None
    service_period_end: datetime.date | None = None


@dataclass(frozen=True)
class ScheduledDelivery:
    po_line_id: uuid.UUID
    quantity: int
    scheduled_on: datetime.date
    status: str


@dataclass(frozen=True)
class PostedLine:
    line_kind: str
    item_number: str | None
    quantity: int | None
    unit_price_cents: int | None
    amount_cents: int
    service_period_start: datetime.date | None = None
    service_period_end: datetime.date | None = None


@dataclass(frozen=True)
class PostedInvoice:
    """An invoice of the world's history: paid, or approved and queued for the payment run."""

    invoice_id: uuid.UUID
    vendor_invoice_number: str
    invoice_date: datetime.date
    po_number_as_billed: str | None
    subtotal_cents: int
    discount_cents: int
    total_cents: int
    status: str
    lines: tuple[PostedLine, ...]


@dataclass(frozen=True)
class Conversion:
    """One unit-conversion row of the ledger: one from_uom is factor to_uom, for this vendor and item."""

    item_id: uuid.UUID
    from_uom: str
    to_uom: str
    factor: int


@dataclass(frozen=True)
class Document:
    """A corpus document's metadata and its registry row; an unregistered document has registered False."""

    document_id: uuid.UUID
    vendor_id: uuid.UUID | None
    doc_kind: str
    label: str
    document_number: str
    version_hash: str
    registered: bool
    countersigned: bool = False
    effective_from: datetime.date | None = None
    effective_to: datetime.date | None = None
    superseded_by: uuid.UUID | None = None


@dataclass(frozen=True)
class Section:
    """A section's metadata: never its body."""

    section_id: uuid.UUID
    document_id: uuid.UUID
    section_number: str
    heading: str
    ordinal: int


@dataclass(frozen=True)
class SectionText:
    """The stored body of one section and the stored version hash of its document, for a citation."""

    section_id: uuid.UUID
    document_id: uuid.UUID
    body: str
    version_hash: str


@dataclass(frozen=True)
class LedgerBook:
    """Everything the baseline's rules read for one vendor's invoice."""

    settings: Settings
    vendor_name: str
    items: tuple[Item, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    receipts: tuple[Receipt, ...]
    scheduled: tuple[ScheduledDelivery, ...]
    posted: tuple[PostedInvoice, ...]
    paid_numbers: tuple[str, ...]
    conversions: tuple[Conversion, ...]
    documents: tuple[Document, ...]
    sections: tuple[Section, ...]


class BaselineSource(Protocol):
    """Where the baseline's rows come from: PostgresBaselineLedger, or a test's fake."""

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook: ...

    def section_text(self, section_id: uuid.UUID) -> SectionText | None: ...


_SETTINGS = (
    "SELECT individual_approval_threshold_cents, price_tolerance_basis_points, price_tolerance_cap_cents,"
    " duplicate_window_days FROM erp.company_settings WHERE settings_id = 1"
)
_VENDOR = "SELECT name FROM erp.vendors WHERE vendor_id = %s"
_ITEMS = (
    "SELECT i.item_id, i.item_number, vi.vendor_part_number FROM erp.items i"
    " LEFT JOIN erp.vendor_items vi ON vi.item_id = i.item_id AND vi.vendor_id = %s"
    " WHERE vi.vendor_id IS NOT NULL OR i.item_number = ANY(%s) ORDER BY i.item_number"
)
_ORDERS = (
    "SELECT po.po_id, po.po_number, po.status, po.ordered_on, l.po_line_id, l.line_no, l.item_id, l.quantity,"
    " l.uom, l.unit_price_cents, l.closed_for_receiving, l.service_period_start, l.service_period_end"
    " FROM erp.purchase_orders po JOIN erp.purchase_order_lines l ON l.po_id = po.po_id"
    " WHERE po.vendor_id = %s ORDER BY po.po_number, l.line_no"
)
_RECEIPTS = (
    "SELECT rl.po_line_id, rl.quantity_received, rl.uom, r.received_on, r.delivery_note_number, r.receipt_kind,"
    " r.delivered_in_full, r.service_period_start, r.service_period_end"
    " FROM erp.goods_receipt_lines rl JOIN erp.goods_receipts r ON r.receipt_id = rl.receipt_id"
    " JOIN erp.purchase_orders po ON po.po_id = r.po_id"
    " WHERE po.vendor_id = %s ORDER BY r.received_on, r.delivery_note_number"
)
_SCHEDULED = (
    "SELECT s.po_line_id, s.quantity, s.scheduled_on, s.status FROM erp.scheduled_deliveries s"
    " JOIN erp.purchase_order_lines l ON l.po_line_id = s.po_line_id"
    " JOIN erp.purchase_orders po ON po.po_id = l.po_id WHERE po.vendor_id = %s ORDER BY s.scheduled_on"
)
_POSTED = (
    "SELECT inv.invoice_id, inv.vendor_invoice_number, inv.invoice_date, inv.po_number_as_billed,"
    " inv.subtotal_cents, inv.discount_cents, inv.total_cents, inv.status, l.line_no, l.line_kind, i.item_number,"
    " l.quantity, l.unit_price_cents, l.amount_cents, l.service_period_start, l.service_period_end"
    " FROM erp.invoices inv LEFT JOIN erp.invoice_lines l ON l.invoice_id = inv.invoice_id"
    " LEFT JOIN erp.items i ON i.item_id = l.item_id"
    " WHERE inv.vendor_id = %s AND inv.status IN ('paid', 'queued_for_payment_run')"
    " ORDER BY inv.invoice_date, inv.vendor_invoice_number, l.line_no"
)
_PAID = "SELECT vendor_invoice_number FROM erp.payments WHERE vendor_id = %s ORDER BY vendor_invoice_number"
_CONVERSIONS = (
    "SELECT item_id, from_uom, to_uom, factor FROM erp.unit_conversions WHERE vendor_id = %s"
    " ORDER BY item_id, from_uom, to_uom"
)
_DOCUMENTS = (
    "SELECT d.document_id, d.vendor_id, d.doc_kind, d.label, d.document_number, d.version_hash,"
    " r.document_id IS NOT NULL AS registered, r.countersigned, r.effective_from, r.effective_to, r.superseded_by"
    " FROM kb.documents d LEFT JOIN kb.registry r ON r.document_id = d.document_id"
    " WHERE d.vendor_id = %s OR d.doc_kind = 'payables_policy' ORDER BY d.label, d.document_number"
)
_SECTIONS = (
    "SELECT section_id, document_id, section_number, heading, ordinal FROM kb.sections"
    " WHERE document_id = ANY(%s) ORDER BY document_id, ordinal"
)
_SECTION_TEXT = (
    "SELECT s.section_id, s.document_id, s.body, d.version_hash FROM kb.sections s"
    " JOIN kb.documents d ON d.document_id = s.document_id WHERE s.section_id = %s"
)


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _optional_uuid(value: Any) -> uuid.UUID | None:
    return None if value is None else _uuid(value)


def _orders(rows: Sequence[dict[str, Any]]) -> tuple[PurchaseOrder, ...]:
    heads: dict[uuid.UUID, dict[str, Any]] = {}
    lines: dict[uuid.UUID, list[OrderLine]] = {}
    for row in rows:
        po_id = _uuid(row["po_id"])
        heads.setdefault(po_id, row)
        lines.setdefault(po_id, []).append(
            OrderLine(
                po_line_id=_uuid(row["po_line_id"]),
                line_no=int(row["line_no"]),
                item_id=_uuid(row["item_id"]),
                quantity=int(row["quantity"]),
                uom=str(row["uom"]),
                unit_price_cents=int(row["unit_price_cents"]),
                closed_for_receiving=bool(row["closed_for_receiving"]),
                service_period_start=row["service_period_start"],
                service_period_end=row["service_period_end"],
            )
        )
    return tuple(
        PurchaseOrder(
            po_id=po_id,
            po_number=str(head["po_number"]),
            status=str(head["status"]),
            ordered_on=head["ordered_on"],
            lines=tuple(lines[po_id]),
        )
        for po_id, head in heads.items()
    )


def _posted(rows: Sequence[dict[str, Any]]) -> tuple[PostedInvoice, ...]:
    heads: dict[uuid.UUID, dict[str, Any]] = {}
    lines: dict[uuid.UUID, list[PostedLine]] = {}
    for row in rows:
        invoice_id = _uuid(row["invoice_id"])
        heads.setdefault(invoice_id, row)
        found = lines.setdefault(invoice_id, [])
        if row["line_kind"] is not None:
            found.append(
                PostedLine(
                    line_kind=str(row["line_kind"]),
                    item_number=row["item_number"],
                    quantity=None if row["quantity"] is None else int(row["quantity"]),
                    unit_price_cents=None if row["unit_price_cents"] is None else int(row["unit_price_cents"]),
                    amount_cents=int(row["amount_cents"]),
                    service_period_start=row["service_period_start"],
                    service_period_end=row["service_period_end"],
                )
            )
    return tuple(
        PostedInvoice(
            invoice_id=invoice_id,
            vendor_invoice_number=str(head["vendor_invoice_number"]),
            invoice_date=head["invoice_date"],
            po_number_as_billed=head["po_number_as_billed"],
            subtotal_cents=int(head["subtotal_cents"]),
            discount_cents=int(head["discount_cents"]),
            total_cents=int(head["total_cents"]),
            status=str(head["status"]),
            lines=tuple(lines[invoice_id]),
        )
        for invoice_id, head in heads.items()
    )


class PostgresBaselineLedger:
    """The baseline's reads as desk_rw, one connection per book."""

    label = "test-only wiring: rules-only baseline reads (desk_rw, read-only)"

    def __init__(self, database: Database) -> None:
        self._database = database

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook:
        with self._database.connect(autocommit=True) as connection:

            def rows(sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
                return [dict(row) for row in connection.execute(sql, list(params)).fetchall()]

            settings_row = rows(_SETTINGS, [])
            vendor_row = rows(_VENDOR, [vendor_id])
            items = rows(_ITEMS, [vendor_id, list(item_numbers)])
            orders = rows(_ORDERS, [vendor_id])
            receipts = rows(_RECEIPTS, [vendor_id])
            scheduled = rows(_SCHEDULED, [vendor_id])
            posted = rows(_POSTED, [vendor_id])
            paid = rows(_PAID, [vendor_id])
            conversions = rows(_CONVERSIONS, [vendor_id])
            documents = rows(_DOCUMENTS, [vendor_id])
            sections = rows(_SECTIONS, [[row["document_id"] for row in documents]])
        if not settings_row:
            raise LookupError("erp.company_settings holds no row")
        settings = settings_row[0]
        return LedgerBook(
            settings=Settings(
                threshold_cents=int(settings["individual_approval_threshold_cents"]),
                tolerance_basis_points=int(settings["price_tolerance_basis_points"]),
                tolerance_cap_cents=int(settings["price_tolerance_cap_cents"]),
                duplicate_window_days=int(settings["duplicate_window_days"]),
            ),
            vendor_name=str(vendor_row[0]["name"]) if vendor_row else "",
            items=tuple(
                Item(_uuid(row["item_id"]), str(row["item_number"]), row["vendor_part_number"]) for row in items
            ),
            purchase_orders=_orders(orders),
            receipts=tuple(
                Receipt(
                    po_line_id=_uuid(row["po_line_id"]),
                    quantity=int(row["quantity_received"]),
                    uom=str(row["uom"]),
                    received_on=row["received_on"],
                    delivery_note_number=str(row["delivery_note_number"]),
                    kind=str(row["receipt_kind"]),
                    delivered_in_full=bool(row["delivered_in_full"]),
                    service_period_start=row["service_period_start"],
                    service_period_end=row["service_period_end"],
                )
                for row in receipts
            ),
            scheduled=tuple(
                ScheduledDelivery(
                    _uuid(row["po_line_id"]), int(row["quantity"]), row["scheduled_on"], str(row["status"])
                )
                for row in scheduled
            ),
            posted=_posted(posted),
            paid_numbers=tuple(str(row["vendor_invoice_number"]) for row in paid),
            conversions=tuple(
                Conversion(_uuid(row["item_id"]), str(row["from_uom"]), str(row["to_uom"]), int(row["factor"]))
                for row in conversions
            ),
            documents=tuple(
                Document(
                    document_id=_uuid(row["document_id"]),
                    vendor_id=_optional_uuid(row["vendor_id"]),
                    doc_kind=str(row["doc_kind"]),
                    label=str(row["label"]),
                    document_number=str(row["document_number"]),
                    version_hash=str(row["version_hash"]),
                    registered=bool(row["registered"]),
                    countersigned=bool(row["countersigned"]),
                    effective_from=row["effective_from"],
                    effective_to=row["effective_to"],
                    superseded_by=_optional_uuid(row["superseded_by"]),
                )
                for row in documents
            ),
            sections=tuple(
                Section(
                    section_id=_uuid(row["section_id"]),
                    document_id=_uuid(row["document_id"]),
                    section_number=str(row["section_number"]),
                    heading=str(row["heading"]),
                    ordinal=int(row["ordinal"]),
                )
                for row in sections
            ),
        )

    def section_text(self, section_id: uuid.UUID) -> SectionText | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(_SECTION_TEXT, [section_id]).fetchone()
        if row is None:
            return None
        return SectionText(
            section_id=_uuid(row["section_id"]),
            document_id=_uuid(row["document_id"]),
            body=str(row["body"]),
            version_hash=str(row["version_hash"]),
        )
