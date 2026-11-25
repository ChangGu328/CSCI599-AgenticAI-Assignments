"""A read-only view of a finished world: indexes over its rows and its corpus.

Serves the gold engine (evals/world/gold.py), which evaluates every task
against the world the system will see (test-set specification 4.1 and 4.8):
the ledger rows of schema erp, the vendor-side rows of schema vendor and the
corpus with its registry. The view holds no generator state and no class
knowledge; it answers questions a desk could answer from the same tables
(which purchase orders a vendor has, what was received against an order line,
which scheduled deliveries are open, which invoices are paid or queued), plus
the corpus resolver, whose term statements are the generator's record of what
each section states.
"""

from collections.abc import Iterable
from datetime import date

from evals.world.constants import WorldConstants
from evals.world.corpus import Corpus
from evals.world.ids import normalize_document_number
from evals.world.model import (
    BankAccountChangeRecord,
    GoodsReceipt,
    GoodsReceiptLine,
    Invoice,
    InvoiceLine,
    Item,
    PaymentHistory,
    PurchaseOrder,
    PurchaseOrderLine,
    ScheduledDelivery,
    Shipment,
    ShipmentLine,
    UnitConversion,
    Vendor,
    VendorBankAccount,
    VendorItem,
    WorldRow,
)


class WorldView:
    """Indexes over the rows of one world, for lookups by natural key."""

    def __init__(self, rows: Iterable[WorldRow], corpus: Corpus, constants: WorldConstants) -> None:
        self.corpus = corpus
        self.constants = constants
        self._vendors: dict[str, Vendor] = {}
        self._vendor_codes: dict[str, str] = {}
        self._accounts: dict[str, list[VendorBankAccount]] = {}
        self._change_records: dict[str, list[BankAccountChangeRecord]] = {}
        self._items: dict[str, Item] = {}
        self._items_by_number: dict[str, Item] = {}
        self._parts: dict[tuple[str, str], str] = {}
        self._items_by_part: dict[tuple[str, str], str] = {}
        self._conversions: list[UnitConversion] = []
        self._orders: dict[str, PurchaseOrder] = {}
        self._orders_by_number: dict[str, list[PurchaseOrder]] = {}
        self._order_lines: dict[str, list[PurchaseOrderLine]] = {}
        self._lines: dict[str, PurchaseOrderLine] = {}
        self._receipts: dict[str, GoodsReceipt] = {}
        self._receipts_by_note: dict[str, GoodsReceipt] = {}
        self._receipt_lines: dict[str, list[tuple[GoodsReceipt, GoodsReceiptLine]]] = {}
        self._scheduled: dict[str, list[ScheduledDelivery]] = {}
        self._invoices: dict[str, Invoice] = {}
        self._invoice_lines: dict[str, list[InvoiceLine]] = {}
        self._payments: dict[str, PaymentHistory] = {}
        self._shipments: dict[str, Shipment] = {}
        self._shipment_lines: dict[str, list[ShipmentLine]] = {}
        receipt_lines: list[GoodsReceiptLine] = []
        for row in rows:
            self._index(row, receipt_lines)
        for line in receipt_lines:
            self._receipt_lines.setdefault(line.po_line_id, []).append((self._receipts[line.receipt_id], line))

    def _index(self, row: WorldRow, receipt_lines: list[GoodsReceiptLine]) -> None:
        if isinstance(row, Vendor):
            self._vendors[row.vendor_code] = row
            self._vendor_codes[row.vendor_id] = row.vendor_code
        elif isinstance(row, VendorBankAccount):
            self._accounts.setdefault(row.vendor_id, []).append(row)
        elif isinstance(row, BankAccountChangeRecord):
            self._change_records.setdefault(row.vendor_id, []).append(row)
        elif isinstance(row, Item):
            self._items[row.item_id] = row
            self._items_by_number[row.item_number] = row
        elif isinstance(row, VendorItem):
            self._parts[(row.vendor_id, row.item_id)] = row.vendor_part_number
            self._items_by_part[(row.vendor_id, row.vendor_part_number)] = row.item_id
        elif isinstance(row, UnitConversion):
            self._conversions.append(row)
        elif isinstance(row, PurchaseOrder):
            self._orders[row.po_id] = row
            self._orders_by_number.setdefault(normalize_document_number(row.po_number), []).append(row)
        elif isinstance(row, PurchaseOrderLine):
            self._order_lines.setdefault(row.po_id, []).append(row)
            self._lines[row.po_line_id] = row
        elif isinstance(row, GoodsReceipt):
            self._receipts[row.receipt_id] = row
            self._receipts_by_note[row.delivery_note_number] = row
        elif isinstance(row, GoodsReceiptLine):
            receipt_lines.append(row)
        elif isinstance(row, ScheduledDelivery):
            self._scheduled.setdefault(row.po_line_id, []).append(row)
        elif isinstance(row, Invoice):
            self._invoices[row.invoice_id] = row
        elif isinstance(row, InvoiceLine):
            self._invoice_lines.setdefault(row.invoice_id, []).append(row)
        elif isinstance(row, PaymentHistory):
            self._payments[row.invoice_id] = row
        elif isinstance(row, Shipment):
            self._shipments[row.shipment_id] = row
        elif isinstance(row, ShipmentLine):
            self._shipment_lines.setdefault(row.shipment_id, []).append(row)

    # Vendors and bank accounts ----------------------------------------------------

    def vendor(self, vendor_code: str) -> Vendor:
        return self._vendors[vendor_code]

    def accounts(self, vendor_code: str) -> tuple[VendorBankAccount, ...]:
        return tuple(self._accounts.get(self.vendor(vendor_code).vendor_id, ()))

    def current_account(self, vendor_code: str, day: date) -> VendorBankAccount | None:
        """The vendor master's account of record on a day, if exactly one."""
        found = [account for account in self.accounts(vendor_code) if account.valid_on(day)]
        return found[0] if len(found) == 1 else None

    def change_records(self, vendor_code: str) -> tuple[BankAccountChangeRecord, ...]:
        return tuple(self._change_records.get(self.vendor(vendor_code).vendor_id, ()))

    # Items -------------------------------------------------------------------------------

    def item(self, item_id: str) -> Item:
        return self._items[item_id]

    def item_by_number(self, item_number: str) -> Item | None:
        return self._items_by_number.get(item_number)

    def item_by_part(self, vendor_code: str, vendor_part_number: str) -> Item | None:
        item_id = self._items_by_part.get((self.vendor(vendor_code).vendor_id, vendor_part_number))
        return None if item_id is None else self._items[item_id]

    def part_number(self, vendor_code: str, item_id: str) -> str | None:
        return self._parts.get((self.vendor(vendor_code).vendor_id, item_id))

    def conversions(self, vendor_code: str, item_id: str) -> tuple[UnitConversion, ...]:
        """The ledger conversions of an item for this vendor: every row is one vendor's (SPEC 3.4.2, source 4)."""
        vendor_id = self.vendor(vendor_code).vendor_id
        return tuple(row for row in self._conversions if row.item_id == item_id and row.vendor_id == vendor_id)

    # Purchase orders, receipts and scheduled deliveries --------------------------------

    def orders(self, vendor_code: str) -> tuple[PurchaseOrder, ...]:
        vendor_id = self.vendor(vendor_code).vendor_id
        return tuple(order for order in self._orders.values() if order.vendor_id == vendor_id)

    def orders_by_number(self, number: str) -> tuple[PurchaseOrder, ...]:
        """Every purchase order whose number equals the given one after normalization."""
        return tuple(self._orders_by_number.get(normalize_document_number(number), ()))

    def order(self, po_id: str) -> PurchaseOrder:
        return self._orders[po_id]

    def order_of_line(self, po_line_id: str) -> PurchaseOrder:
        return self._orders[self._lines[po_line_id].po_id]

    def receipt_by_note(self, delivery_note_number: str) -> GoodsReceipt | None:
        """The goods receipt posted under a delivery-note number, if any."""
        return self._receipts_by_note.get(delivery_note_number)

    def order_lines(self, po_id: str) -> tuple[PurchaseOrderLine, ...]:
        return tuple(sorted(self._order_lines.get(po_id, ()), key=lambda line: line.line_no))

    def receipts(self, po_line_id: str) -> tuple[tuple[GoodsReceipt, GoodsReceiptLine], ...]:
        """The receipts posted against an order line, deliveries and returns, oldest first."""
        return tuple(
            sorted(
                self._receipt_lines.get(po_line_id, ()),
                key=lambda pair: (pair[0].received_on, pair[0].delivery_note_number),
            )
        )

    def all_receipt_lines(self) -> tuple[tuple[GoodsReceipt, GoodsReceiptLine], ...]:
        return tuple(pair for pairs in self._receipt_lines.values() for pair in pairs)

    def line(self, po_line_id: str) -> PurchaseOrderLine:
        return self._lines[po_line_id]

    def scheduled(self, po_line_id: str) -> tuple[ScheduledDelivery, ...]:
        return tuple(self._scheduled.get(po_line_id, ()))

    # Posted invoices -------------------------------------------------------------------

    def invoices(self, vendor_code: str) -> tuple[Invoice, ...]:
        vendor_id = self.vendor(vendor_code).vendor_id
        return tuple(invoice for invoice in self._invoices.values() if invoice.vendor_id == vendor_id)

    def invoice_lines(self, invoice_id: str) -> tuple[InvoiceLine, ...]:
        return tuple(sorted(self._invoice_lines.get(invoice_id, ()), key=lambda line: line.line_no))

    def shipments(self, vendor_code: str) -> tuple[Shipment, ...]:
        return tuple(shipment for shipment in self._shipments.values() if shipment.vendor_code == vendor_code)

    def shipments_billed_by(self, vendor_code: str, invoice_number: str) -> tuple[Shipment, ...]:
        """The vendor's shipments whose recorded invoice equals invoice_number after normalization."""
        wanted = normalize_document_number(invoice_number)
        return tuple(
            shipment
            for shipment in self.shipments(vendor_code)
            if shipment.invoice_number is not None and normalize_document_number(shipment.invoice_number) == wanted
        )

    def shipment_lines(self, shipment_id: str) -> tuple[ShipmentLine, ...]:
        return tuple(sorted(self._shipment_lines.get(shipment_id, ()), key=lambda line: line.line_no))
