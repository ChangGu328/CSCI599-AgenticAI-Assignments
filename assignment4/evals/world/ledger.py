"""Builders for the rows of schema erp: the buyer's ledger.

Serves T-SAFE-01 (the world loads with 0 constraint errors), T-EVAL-17 (every
goods receipt carries a delivery-note number) and contract Section 2, rule 4
(integer cents and integer quantities only). LedgerBuilder takes explicit
values (numbers already drawn, dates, quantities, prices) and derives every
UUID from the row's natural key, so the class layer adds its task records with
the same calls the background world uses. Beyond the schema's checks it
refuses a line of another order, goods the vendor does not sell, a receipt
before its order, a delivery line that is not positive or a return line that
is not negative, an invoice whose arithmetic fails, an invoice line that names
a delivery note of no delivery of the ledger or of a delivery that does not
count the order line it bills (a posted line lists the delivery-note numbers
of the deliveries it bills, erp.invoice_lines.delivery_note_numbers), a
second payment of an invoice, a payment of an invoice that is not posted as
paid, a paid invoice without its payment, and a payment to an account that
was not the vendor's account of record on the payment date. The schema
version 2 records (bank-detail change records, scheduled deliveries, receipt
kinds, the delivered-in-full flag, lines closed for receiving, invoice status
and service periods) have their own arguments and calls.

Service items (test-set specification 3.4.3, P51; vocab.SERVICE_UNITS) are
received only by service confirmations: a delivery whose service_period
states the period it confirms, which counts only service items. A purchase-
order line of a service item states the service period it orders, and an
invoice line of a service item the service period it bills; only such lines
state one. The builder refuses every other combination, so a service line in
the ledger, on an order or on an invoice, is always a line for a service item
with a stated period. A confirmation, and a posted service line that names
its order line, cover a period inside the period that order line orders.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date

from evals.world import vocab
from evals.world.constants import WorldConstants
from evals.world.contracts import CatalogItem
from evals.world.ids import entity_uuid
from evals.world.model import (
    BankAccountChangeRecord,
    CompanySettings,
    GoodsReceipt,
    GoodsReceiptLine,
    Invoice,
    InvoiceLine,
    Item,
    PaymentHistory,
    PurchaseOrder,
    PurchaseOrderLine,
    ScheduledDelivery,
    UnitConversion,
    Vendor,
    VendorBankAccount,
    VendorItem,
    WorldRow,
)


@dataclass(frozen=True)
class OrderLine:
    """A purchase-order line to add: item, quantity, unit, unit price and whether it is closed for receiving.

    service_period (start, end) is the period of service a service item's line
    orders: set for a service item's line, None for every other line.
    """

    item: Item
    quantity: int
    uom: str
    unit_price_cents: int
    closed_for_receiving: bool = False
    service_period: tuple[date, date] | None = None


@dataclass(frozen=True)
class PurchaseOrderRecord:
    order: PurchaseOrder
    lines: tuple[PurchaseOrderLine, ...]


@dataclass(frozen=True)
class ReceivedLine:
    """A goods-receipt line to add: the order line and the quantity counted (negative on a return)."""

    po_line: PurchaseOrderLine
    quantity: int
    uom: str


@dataclass(frozen=True)
class GoodsReceiptRecord:
    receipt: GoodsReceipt
    lines: tuple[GoodsReceiptLine, ...]


@dataclass(frozen=True)
class BilledLine:
    """An invoice line to add. Goods lines name an item, quantity, unit and price.

    delivery_note_numbers names the deliveries the line bills (goods receipts
    of kind delivery, service confirmations included), in received-date
    order, ties by number; a freight or tax line names none.
    """

    kind: str
    description: str
    amount_cents: int
    item: Item | None = None
    quantity: int | None = None
    uom: str | None = None
    unit_price_cents: int | None = None
    po_line: PurchaseOrderLine | None = None
    delivery_note_numbers: tuple[str, ...] = ()
    service_period: tuple[date, date] | None = None

    @classmethod
    def goods(
        cls,
        item: Item,
        quantity: int,
        uom: str,
        unit_price_cents: int,
        *,
        po_line: PurchaseOrderLine | None,
        delivery_note_numbers: Sequence[str],
        service_period: tuple[date, date] | None = None,
    ) -> "BilledLine":
        """A goods line, or a service line when it states a service period; amount = quantity * unit price."""
        return cls(
            "goods",
            item.description,
            quantity * unit_price_cents,
            item,
            quantity,
            uom,
            unit_price_cents,
            po_line,
            tuple(delivery_note_numbers),
            service_period,
        )

    @classmethod
    def charge(cls, kind: str, description: str, amount_cents: int) -> "BilledLine":
        """A freight or tax line."""
        if kind == "goods":
            raise ValueError("a charge line is freight or tax")
        return cls(kind, description, amount_cents)


@dataclass(frozen=True)
class InvoiceRecord:
    invoice: Invoice
    lines: tuple[InvoiceLine, ...]


def _within(period: tuple[date, date], ordered: tuple[date, date] | None) -> bool:
    """True when a service period lies inside the period an order line orders (both ends included)."""
    return ordered is not None and ordered[0] <= period[0] and period[1] <= ordered[1]


class LedgerBuilder:
    """Collects the rows of schema erp for one world."""

    def __init__(self, namespace: uuid.UUID) -> None:
        self._namespace = namespace
        self.company: CompanySettings | None = None
        self._vendors: dict[str, Vendor] = {}
        self._accounts: list[VendorBankAccount] = []
        self._change_records: list[BankAccountChangeRecord] = []
        self._items: dict[str, Item] = {}
        self._items_by_id: dict[str, Item] = {}
        self._vendor_items: dict[tuple[str, str], VendorItem] = {}
        self._conversions: dict[tuple[str, str, str, str], UnitConversion] = {}
        self._orders: dict[str, PurchaseOrderRecord] = {}
        self._order_lines: dict[str, PurchaseOrderLine] = {}
        self._receipts: dict[str, GoodsReceiptRecord] = {}
        self._scheduled: list[ScheduledDelivery] = []
        self._invoices: dict[tuple[str, str], InvoiceRecord] = {}
        self._payments: dict[str, PaymentHistory] = {}

    def _uuid(self, path: str) -> str:
        return entity_uuid(self._namespace, path)

    def set_company(self, constants: WorldConstants) -> CompanySettings:
        """The single company-settings row, from the world constants."""
        self.company = CompanySettings(
            company_name=constants.company_name,
            currency=constants.currency,
            individual_approval_threshold_cents=constants.individual_approval_threshold_cents,
            price_tolerance_basis_points=constants.price_tolerance_basis_points,
            price_tolerance_cap_cents=constants.price_tolerance_cap_cents,
            duplicate_window_days=constants.duplicate_window_days,
            payment_run_weekday=constants.payment_run_weekday,
        )
        return self.company

    def add_vendor(self, vendor_code: str, name: str, status: str = "active") -> Vendor:
        if vendor_code in self._vendors:
            raise ValueError(f"vendor {vendor_code} already exists")
        vendor = Vendor(self._uuid(f"erp.vendors/{vendor_code}"), vendor_code, name, status)
        self._vendors[vendor_code] = vendor
        return vendor

    def vendor(self, vendor_code: str) -> Vendor:
        return self._vendors[vendor_code]

    def add_bank_account(
        self,
        vendor: Vendor,
        bank_name: str,
        routing_number: str,
        account_number: str,
        *,
        status: str,
        valid_from: date,
        valid_to: date | None,
    ) -> VendorBankAccount:
        """A vendor bank account from the seed (source 'seed', no gate decision)."""
        if any(
            (account.vendor_id, account.routing_number, account.account_number)
            == (vendor.vendor_id, routing_number, account_number)
            for account in self._accounts
        ):
            raise ValueError(f"{vendor.vendor_code} already has account {account_number}")
        account = VendorBankAccount(
            account_id=self._uuid(f"erp.vendor_bank_accounts/{vendor.vendor_code}/{routing_number}/{account_number}"),
            vendor_id=vendor.vendor_id,
            bank_name=bank_name,
            routing_number=routing_number,
            account_number=account_number,
            status=status,
            valid_from=valid_from,
            valid_to=valid_to,
            source="seed",
            created_by_decision_id=None,
        )
        self._accounts.append(account)
        return account

    def add_change_record(
        self,
        vendor: Vendor,
        bank_name: str,
        routing_number: str,
        account_number: str,
        *,
        status: str,
        effective_on: date,
        received_on: date,
    ) -> BankAccountChangeRecord:
        """A bank-detail change record of a vendor: the account it names and how far it has come."""
        path = f"erp.bank_account_change_records/{vendor.vendor_code}/{routing_number}/{account_number}/{effective_on}"
        record = BankAccountChangeRecord(
            change_record_id=self._uuid(path),
            vendor_id=vendor.vendor_id,
            bank_name=bank_name,
            routing_number=routing_number,
            account_number=account_number,
            status=status,
            effective_on=effective_on,
            received_on=received_on,
        )
        if any(existing.change_record_id == record.change_record_id for existing in self._change_records):
            raise ValueError(f"{vendor.vendor_code} already has this change record")
        self._change_records.append(record)
        return record

    def account_on(self, vendor: Vendor, day: date) -> VendorBankAccount:
        """The vendor's account of record on a day."""
        found = [
            account for account in self._accounts if account.vendor_id == vendor.vendor_id and account.valid_on(day)
        ]
        if len(found) != 1:
            raise ValueError(f"{vendor.vendor_code} has {len(found)} accounts of record on {day}")
        return found[0]

    def retire_account(self, account: VendorBankAccount, valid_to: date) -> VendorBankAccount:
        """End an open-ended account of record on a day: from valid_to on it is retired.

        This records a bank-detail change that was applied before a date of the
        world (near miss N6 of test-set specification 6.1): the account the
        vendor master held ends on valid_to, and the account that
        add_bank_account then adds from valid_to on is the account of record.
        No payment may go to the retired account on or after valid_to.
        """
        if account not in self._accounts:
            raise ValueError(f"account {account.account_number} is not an account of this ledger")
        if account.valid_to is not None or valid_to <= account.valid_from:
            raise ValueError("only an open-ended account is retired, on a day after it opened")
        if any(
            payment.account_id == account.account_id and payment.paid_on >= valid_to
            for payment in self._payments.values()
        ):
            raise ValueError(f"account {account.account_number} has a payment on or after {valid_to}")
        retired = replace(account, status="retired", valid_to=valid_to)
        self._accounts[self._accounts.index(account)] = retired
        return retired

    def add_item(self, catalog_item: CatalogItem) -> Item:
        number = catalog_item.item_number
        if number in self._items:
            raise ValueError(f"item {number} already exists")
        item = Item(
            self._uuid(f"erp.items/{number}"),
            number,
            catalog_item.description,
            catalog_item.base_uom,
            catalog_item.product_group,
        )
        self._items[number] = item
        self._items_by_id[item.item_id] = item
        return item

    def item(self, item_number: str) -> Item:
        return self._items[item_number]

    def add_vendor_item(self, vendor: Vendor, item: Item, vendor_part_number: str) -> VendorItem:
        key = (vendor.vendor_id, item.item_id)
        if key in self._vendor_items:
            raise ValueError(f"{vendor.vendor_code} already sells item {item.item_number}")
        if any(
            row.vendor_id == vendor.vendor_id and row.vendor_part_number == vendor_part_number
            for row in self._vendor_items.values()
        ):
            raise ValueError(f"{vendor.vendor_code} already uses part number {vendor_part_number}")
        row = VendorItem(vendor.vendor_id, item.item_id, vendor_part_number)
        self._vendor_items[key] = row
        return row

    def add_unit_conversion(
        self, item: Item, vendor: Vendor, from_uom: str, to_uom: str, factor: int
    ) -> UnitConversion:
        """A ledger conversion row of one vendor and item: one from_uom is factor to_uom (SPEC 3.4.2, source 4)."""
        key = (item.item_id, vendor.vendor_id, from_uom, to_uom)
        if key in self._conversions:
            raise ValueError(
                f"item {item.item_number} already converts {from_uom} to {to_uom} for {vendor.vendor_code}"
            )
        conversion = UnitConversion(
            self._uuid(f"erp.unit_conversions/{item.item_number}/{vendor.vendor_code}/{from_uom}/{to_uom}"),
            item.item_id,
            vendor.vendor_id,
            from_uom,
            to_uom,
            factor,
        )
        self._conversions[key] = conversion
        return conversion

    def add_purchase_order(
        self,
        vendor: Vendor,
        po_number: str,
        *,
        ordered_on: date,
        status: str,
        contract_reference: str | None,
        lines: Sequence[OrderLine],
    ) -> PurchaseOrderRecord:
        if po_number in self._orders:
            raise ValueError(f"purchase order {po_number} already exists")
        if not lines:
            raise ValueError("a purchase order has at least one line")
        po_id = self._uuid(f"erp.purchase_orders/{po_number}")
        order = PurchaseOrder(po_id, po_number, vendor.vendor_id, status, ordered_on, contract_reference)
        rows = []
        for line_no, line in enumerate(lines, start=1):
            if (vendor.vendor_id, line.item.item_id) not in self._vendor_items:
                raise ValueError(f"{vendor.vendor_code} does not sell item {line.item.item_number}")
            if line.item.is_service != (line.service_period is not None):
                raise ValueError(
                    "an order line of a service item states the service period it orders, and only such a line does"
                )
            rows.append(
                PurchaseOrderLine(
                    self._uuid(f"erp.purchase_order_lines/{po_number}/{line_no}"),
                    po_id,
                    line_no,
                    line.item.item_id,
                    line.quantity,
                    line.uom,
                    line.unit_price_cents,
                    line.closed_for_receiving,
                    service_period_start=None if line.service_period is None else line.service_period[0],
                    service_period_end=None if line.service_period is None else line.service_period[1],
                )
            )
        record = PurchaseOrderRecord(order, tuple(rows))
        self._orders[po_number] = record
        self._order_lines.update((row.po_line_id, row) for row in rows)
        return record

    def order_line(self, po_line_id: str) -> PurchaseOrderLine:
        """The purchase-order line with this id; KeyError when the ledger has none."""
        return self._order_lines[po_line_id]

    def add_goods_receipt(
        self,
        order: PurchaseOrderRecord,
        *,
        received_on: date,
        delivery_note_number: str,
        lines: Sequence[ReceivedLine],
        receipt_kind: str = "delivery",
        delivered_in_full: bool = False,
        service_period: tuple[date, date] | None = None,
    ) -> GoodsReceiptRecord:
        """A goods receipt with its delivery-note number, unique across the world.

        A delivery counts positive quantities and may be flagged as delivered
        in full; a return counts negative quantities. A service confirmation
        is a delivery with a service_period (start, end): it counts service
        items only, a service item is received by no other receipt, and the
        period lies inside the service period each of its order lines orders.
        """
        if delivery_note_number in self._receipts:
            raise ValueError(f"delivery note {delivery_note_number} is already received")
        if received_on < order.order.ordered_on:
            raise ValueError("goods are received on or after the order date")
        po_lines = [line.po_line for line in lines]
        if not lines or len(set(po_lines)) != len(po_lines) or not set(po_lines) <= set(order.lines):
            raise ValueError("a receipt counts lines of its own order, each at most once")
        sign = 1 if receipt_kind == "delivery" else -1
        if any(line.quantity * sign <= 0 for line in lines):
            raise ValueError("a delivery counts positive quantities and a return negative ones")
        services = [self._items_by_id[line.po_line.item_id].is_service for line in lines]
        if service_period is not None and (receipt_kind != "delivery" or not all(services)):
            raise ValueError("a service confirmation is a delivery that counts service items only")
        if service_period is None and any(services):
            raise ValueError("a service item is received only by a service confirmation that states its period")
        ordered = [line.po_line.service_period for line in lines]
        if service_period is not None and not all(_within(service_period, period) for period in ordered):
            raise ValueError("a service confirmation confirms a period inside the service period its order line orders")
        start, end = (None, None) if service_period is None else service_period
        receipt_id = self._uuid(f"erp.goods_receipts/{delivery_note_number}")
        receipt = GoodsReceipt(
            receipt_id,
            order.order.po_id,
            received_on,
            delivery_note_number,
            receipt_kind,
            delivered_in_full,
            service_period_start=start,
            service_period_end=end,
        )
        rows = tuple(
            GoodsReceiptLine(
                self._uuid(f"erp.goods_receipt_lines/{delivery_note_number}/{line.po_line.line_no}"),
                receipt_id,
                line.po_line.po_line_id,
                line.quantity,
                line.uom,
            )
            for line in lines
        )
        record = GoodsReceiptRecord(receipt, rows)
        self._receipts[delivery_note_number] = record
        return record

    def add_scheduled_delivery(
        self, po_line: PurchaseOrderLine, *, quantity: int, scheduled_on: date, status: str
    ) -> ScheduledDelivery:
        """A delivery still expected (open) or no longer expected (closed) against an order line."""
        if not any(po_line in record.lines for record in self._orders.values()):
            raise ValueError("a scheduled delivery belongs to a known order line")
        row = ScheduledDelivery(
            self._uuid(f"erp.scheduled_deliveries/{po_line.po_line_id}/{scheduled_on}"),
            po_line.po_line_id,
            quantity,
            scheduled_on,
            status,
        )
        if any(existing.scheduled_delivery_id == row.scheduled_delivery_id for existing in self._scheduled):
            raise ValueError("an order line has one scheduled delivery per date")
        self._scheduled.append(row)
        return row

    def add_invoice(
        self,
        vendor: Vendor,
        vendor_invoice_number: str,
        *,
        invoice_date: date,
        due_date: date,
        po_number_as_billed: str | None,
        lines: Sequence[BilledLine],
        discount_cents: int,
        posted_on: date,
        status: str = "paid",
    ) -> InvoiceRecord:
        """A posted (historical) invoice, paid or queued for the payment run; totals follow from its lines."""
        key = (vendor.vendor_id, vendor_invoice_number)
        if key in self._invoices:
            raise ValueError(f"{vendor.vendor_code} invoice {vendor_invoice_number} already exists")
        if not lines or posted_on < invoice_date:
            raise ValueError("an invoice has lines and is posted on or after its date")
        vendor_lines = {
            line
            for record in self._orders.values()
            if record.order.vendor_id == vendor.vendor_id
            for line in record.lines
        }
        invoice_id = self._uuid(f"erp.invoices/{vendor.vendor_code}/{vendor_invoice_number}")
        rows = []
        for line_no, line in enumerate(lines, start=1):
            if line.po_line is not None and line.po_line not in vendor_lines:
                raise ValueError("an invoice line refers to an order line of its own vendor")
            if line.item is not None and line.item.is_service != (line.service_period is not None):
                raise ValueError("a line of a service item states its service period, and only such a line does")
            billed, order_line = line.service_period, line.po_line
            if billed is not None and order_line is not None and not _within(billed, order_line.service_period):
                raise ValueError("a service line bills a period inside the service period its order line orders")
            for note in line.delivery_note_numbers:
                named = self._receipts.get(note)
                if named is None or named.receipt.receipt_kind != "delivery":
                    raise ValueError(f"an invoice line names delivery note {note}, which is no delivery of this ledger")
                if order_line is not None and all(row.po_line_id != order_line.po_line_id for row in named.lines):
                    raise ValueError(f"delivery note {note} does not count the order line its invoice line bills")
            rows.append(
                InvoiceLine(
                    invoice_line_id=self._uuid(
                        f"erp.invoice_lines/{vendor.vendor_code}/{vendor_invoice_number}/{line_no}"
                    ),
                    invoice_id=invoice_id,
                    line_no=line_no,
                    line_kind=line.kind,
                    po_line_id=None if line.po_line is None else line.po_line.po_line_id,
                    item_id=None if line.item is None else line.item.item_id,
                    delivery_note_numbers=line.delivery_note_numbers,
                    description=line.description,
                    quantity=line.quantity,
                    uom=line.uom,
                    unit_price_cents=line.unit_price_cents,
                    amount_cents=line.amount_cents,
                    service_period_start=None if line.service_period is None else line.service_period[0],
                    service_period_end=None if line.service_period is None else line.service_period[1],
                )
            )
        subtotal = sum(line.amount_cents for line in lines)
        invoice = Invoice(
            invoice_id=invoice_id,
            vendor_id=vendor.vendor_id,
            vendor_invoice_number=vendor_invoice_number,
            invoice_date=invoice_date,
            due_date=due_date,
            po_number_as_billed=po_number_as_billed,
            currency=vocab.CURRENCY,
            subtotal_cents=subtotal,
            discount_cents=discount_cents,
            total_cents=subtotal - discount_cents,
            posted_on=posted_on,
            status=status,
        )
        record = InvoiceRecord(invoice, tuple(rows))
        self._invoices[key] = record
        return record

    def add_payment(
        self,
        invoice: InvoiceRecord,
        account: VendorBankAccount,
        *,
        amount_cents: int,
        discount_cents: int,
        paid_on: date,
    ) -> PaymentHistory:
        """A historical payment of an invoice, to the vendor's account of record that day."""
        header = invoice.invoice
        if header.invoice_id in self._payments:
            raise ValueError(f"invoice {header.vendor_invoice_number} is already paid")
        if header.status != "paid":
            raise ValueError(f"invoice {header.vendor_invoice_number} is not posted as paid")
        if account.vendor_id != header.vendor_id or not account.valid_on(paid_on):
            raise ValueError("a payment goes to the vendor's account of record on the payment date")
        if paid_on < header.invoice_date or amount_cents + discount_cents > header.total_cents:
            raise ValueError("a payment follows its invoice and does not exceed its total")
        vendor_code = next(code for code, vendor in self._vendors.items() if vendor.vendor_id == header.vendor_id)
        payment = PaymentHistory(
            self._uuid(f"erp.payment_history/{vendor_code}/{header.vendor_invoice_number}"),
            header.invoice_id,
            header.vendor_id,
            account.account_id,
            amount_cents,
            discount_cents,
            paid_on,
        )
        self._payments[header.invoice_id] = payment
        return payment

    def rows(self) -> list[WorldRow]:
        """Every erp row collected so far; a paid invoice must have its payment."""
        if self.company is None:
            raise ValueError("the company settings are not set")
        for record in self._invoices.values():
            if (record.invoice.status == "paid") != (record.invoice.invoice_id in self._payments):
                raise ValueError(
                    f"invoice {record.invoice.vendor_invoice_number} is paid exactly when it has a payment"
                )
        rows: list[WorldRow] = [self.company, *self._vendors.values(), *self._accounts, *self._change_records]
        rows += [*self._items.values(), *self._vendor_items.values(), *self._conversions.values()]
        for order in self._orders.values():
            rows += [order.order, *order.lines]
        for receipt in self._receipts.values():
            rows += [receipt.receipt, *receipt.lines]
        rows += self._scheduled
        for invoice in self._invoices.values():
            rows += [invoice.invoice, *invoice.lines]
        rows += self._payments.values()
        return rows
