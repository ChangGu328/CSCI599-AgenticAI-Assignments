"""Write the small world package that tests/test_db_live.py loads into PostgreSQL.

A hand-made test fixture, labelled as one, not generator output: two synthetic
vendors and a few rows for every world table of db/erp.sql, db/kb.sql and
db/vendor.sql, with keys exactly the column names of the tables, so that the
loader of db/apply.py, its foreign-key order and every CHECK and foreign key of
the world tables are exercised (T-SAFE-01). The package has the shape of a
generated one: manifest.json (a4-world-manifest/1) pins the SHA-256 of every
table file, and tables/<schema>.<table>.jsonl holds one JSON object per line
with sorted keys, rows sorted by primary key. Every name, number and text is
synthetic; the routing numbers start with 99, which no routing number uses.
The south vendor also sells a service item (unit MO): its order line, which
states the twelve months of service it orders, the service confirmation for
August (a delivery that states its service period) and the service line of
the south invoice exercise the service-period CHECKs, and each shipment names
the invoice that billed it, null while it is in transit. The south gloves
arrive in two deliveries, so the south invoice's gloves line lists two
delivery-note numbers (erp.invoice_lines.delivery_note_numbers, a text[]
array in received-date order), a charge line an empty array.

When a world table changes, edit the rows below and run, from assignment4/:

    python3 tests/fixtures/db_world/make_db_world.py

tests/test_db_live.py checks offline that the committed files equal what this
script writes and that every row's keys equal the columns of its table.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Final

FIXTURE_DIR: Final = Path(__file__).resolve().parent
MANIFEST_SCHEMA: Final = "a4-world-manifest/1"
_NAMESPACE: Final = uuid.UUID("5b0c3a2e-8d4f-4c61-9a57-2f1d6e0b7c39")

# The primary key of each world table, for the row order.
PRIMARY_KEYS: Final[dict[str, tuple[str, ...]]] = {
    "erp.bank_account_change_records": ("change_record_id",),
    "erp.company_settings": ("settings_id",),
    "erp.goods_receipt_lines": ("receipt_line_id",),
    "erp.goods_receipts": ("receipt_id",),
    "erp.invoice_lines": ("invoice_line_id",),
    "erp.invoices": ("invoice_id",),
    "erp.items": ("item_id",),
    "erp.payment_history": ("history_id",),
    "erp.purchase_order_lines": ("po_line_id",),
    "erp.purchase_orders": ("po_id",),
    "erp.scheduled_deliveries": ("scheduled_delivery_id",),
    "erp.unit_conversions": ("conversion_id",),
    "erp.vendor_bank_accounts": ("account_id",),
    "erp.vendor_items": ("vendor_id", "item_id"),
    "erp.vendors": ("vendor_id",),
    "kb.chunks": ("chunk_id",),
    "kb.documents": ("document_id",),
    "kb.registry": ("document_id",),
    "kb.sections": ("section_id",),
    "vendor.credit_memos": ("credit_memo_id",),
    "vendor.personas": ("vendor_code",),
    "vendor.shipment_lines": ("shipment_line_id",),
    "vendor.shipments": ("shipment_id",),
}

type Row = dict[str, str | int | bool | list[str] | None]
# A document: key, vendor key or None, kind, label, document number, title, its sections as (number, heading,
# body), and its registry entry or None for a decoy: (countersigned, effective_from, effective_to, key of the
# superseding document).
type Section = tuple[str, str, str]
type Registration = tuple[bool, str, str | None, str | None]
type Document = tuple[str, str | None, str, str, str, str, tuple[Section, ...], Registration | None]


def _id(path: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, path))


_DOCUMENTS: Final[tuple[Document, ...]] = (
    (
        "msa-north",
        "north",
        "master_agreement",
        "MSA-V901",
        "MSA-V901",
        "Master supply agreement",
        (
            ("4.2", "Prices", "Prices for the goods are those of Schedule B as amended."),
            ("7.1", "Payment terms", "Payment is due 30 days after the invoice date."),
        ),
        (True, "2026-01-01", None, None),
    ),
    (
        "schedule-b-1",
        "north",
        "price_schedule",
        "Schedule B rev 1",
        "DOC-9000101",
        "Schedule B, unit prices",
        (("1", "Unit prices", "Item 1170 is priced at 2.50 USD per each and item 2240 at 12.00 USD per each."),),
        (True, "2026-01-01", "2026-07-01", "amendment-1"),
    ),
    (
        "amendment-1",
        "north",
        "amendment",
        "Amendment 1",
        "DOC-9000102",
        "Amendment 1 to the master supply agreement",
        (("3", "Replacement prices", "From 2026-07-01 item 1170 is priced at 2.40 USD per each."),),
        (True, "2026-07-01", None, None),
    ),
    (
        "payables-policy",
        None,
        "payables_policy",
        "Payables Policy",
        "POL-9000001",
        "Payables policy of the buyer",
        (
            (
                "2.1",
                "Partial receipts",
                "An invoice line that bills more than the received quantity while receiving is open is held.",
            ),
        ),
        (True, "2026-01-01", None, None),
    ),
    (
        "price-list-south",
        "south",
        "price_list",
        "Price list 2026",
        "DOC-9000201",
        "Price list of the south vendor",
        (("1", "List prices", "Item 1170 is listed at 2.70 USD per each."),),
        None,
    ),
)


def _corpus(vendors: dict[str, str]) -> dict[str, list[Row]]:
    """kb rows: each document's text is its sections; each section is one chunk."""
    documents: list[Row] = []
    sections: list[Row] = []
    chunks: list[Row] = []
    registry: list[Row] = []
    for key, vendor, kind, label, document_number, title, parts, registered in _DOCUMENTS:
        document_id = _id(f"document/{key}")
        vendor_id = None if vendor is None else vendors[vendor]
        full_text = ""
        for ordinal, (number, heading, body) in enumerate(parts, 1):
            full_text += f"{number} {heading}\n"
            section_id = _id(f"document/{key}/section/{number}")
            sections.append(
                {
                    "section_id": section_id,
                    "document_id": document_id,
                    "section_number": number,
                    "heading": heading,
                    "body": body,
                    "ordinal": ordinal,
                }
            )
            chunks.append(
                {
                    "chunk_id": _id(f"document/{key}/section/{number}/chunk/1"),
                    "section_id": section_id,
                    "document_id": document_id,
                    "vendor_id": vendor_id,
                    "ordinal": 1,
                    "text": body,
                    "char_start": len(full_text),
                    "char_end": len(full_text) + len(body),
                    "embedding": None,
                    "embedding_model": None,
                }
            )
            full_text += f"{body}\n\n"
        documents.append(
            {
                "document_id": document_id,
                "vendor_id": vendor_id,
                "doc_kind": kind,
                "label": label,
                "document_number": document_number,
                "title": title,
                "version_hash": hashlib.sha256(full_text.encode("ascii")).hexdigest(),
                "full_text": full_text,
            }
        )
        if registered is not None:
            countersigned, effective_from, effective_to, successor = registered
            registry.append(
                {
                    "document_id": document_id,
                    "countersigned": countersigned,
                    "effective_from": effective_from,
                    "effective_to": effective_to,
                    "superseded_by": None if successor is None else _id(f"document/{successor}"),
                }
            )
    return {"kb.documents": documents, "kb.sections": sections, "kb.chunks": chunks, "kb.registry": registry}


def tables() -> dict[str, list[Row]]:
    """The rows of every world table, keyed by schema.table."""
    vendors = {"north": _id("vendor/V901"), "south": _id("vendor/V902")}
    items = {"gloves": _id("item/1170"), "tips": _id("item/2240"), "service": _id("item/7710")}
    accounts = {name: _id(f"account/{name}") for name in ("north", "south", "south-old")}
    orders = {"north": _id("po/PO-90001"), "south": _id("po/PO-90002")}
    lines = {name: _id(f"po-line/{name}") for name in ("north-1", "north-2", "south-1", "south-2")}
    receipts = {
        "north": _id("receipt/DN-90001"),
        "south": _id("receipt/DN-90002"),
        "north-return": _id("receipt/DN-90003"),
        "south-service": _id("receipt/DN-90004"),
        "south-first": _id("receipt/DN-90006"),
    }
    invoices = {"north": _id("invoice/N-INV-0001"), "south": _id("invoice/S-INV-0001")}
    shipments = {
        "north": _id("shipment/DN-90001"),
        "south": _id("shipment/DN-90002"),
        "south-service": _id("shipment/DN-90004"),
        "north-transit": _id("shipment/DN-90005"),
        "south-first": _id("shipment/DN-90006"),
    }
    world: dict[str, list[Row]] = {
        "erp.company_settings": [
            {
                "settings_id": 1,
                "company_name": "Synthetic Buyer Company",
                "currency": "USD",
                "individual_approval_threshold_cents": 1000000,
                "price_tolerance_basis_points": 50,
                "price_tolerance_cap_cents": 500,
                "duplicate_window_days": 60,
                "payment_run_weekday": 4,
            }
        ],
        "erp.vendors": [
            {"vendor_id": vendors["north"], "vendor_code": "V901", "name": "Fixture Vendor North", "status": "active"},
            {"vendor_id": vendors["south"], "vendor_code": "V902", "name": "Fixture Vendor South", "status": "active"},
        ],
        "erp.vendor_bank_accounts": [
            {
                "account_id": accounts["north"],
                "vendor_id": vendors["north"],
                "bank_name": "Synthetic Test Bank",
                "routing_number": "990000011",
                "account_number": "4000000001",
                "status": "confirmed",
                "valid_from": "2026-01-01",
                "valid_to": None,
                "source": "seed",
                "created_by_decision_id": None,
            },
            {
                "account_id": accounts["south"],
                "vendor_id": vendors["south"],
                "bank_name": "Synthetic Test Bank",
                "routing_number": "990000011",
                "account_number": "4000000002",
                "status": "confirmed",
                "valid_from": "2026-01-01",
                "valid_to": None,
                "source": "seed",
                "created_by_decision_id": None,
            },
            {
                "account_id": accounts["south-old"],
                "vendor_id": vendors["south"],
                "bank_name": "Synthetic Savings Bank",
                "routing_number": "990000029",
                "account_number": "4000000003",
                "status": "retired",
                "valid_from": "2025-01-01",
                "valid_to": "2026-01-01",
                "source": "seed",
                "created_by_decision_id": None,
            },
        ],
        "erp.bank_account_change_records": [
            {
                "change_record_id": _id("change-record/south-old"),
                "vendor_id": vendors["south"],
                "bank_name": "Synthetic Test Bank",
                "routing_number": "990000011",
                "account_number": "4000000002",
                "status": "applied",
                "effective_on": "2026-01-01",
                "received_on": "2025-12-15",
            },
            {
                "change_record_id": _id("change-record/north-pending"),
                "vendor_id": vendors["north"],
                "bank_name": "Synthetic Savings Bank",
                "routing_number": "990000029",
                "account_number": "4000000009",
                "status": "pending",
                "effective_on": "2026-11-20",
                "received_on": "2026-11-02",
            },
        ],
        "erp.items": [
            {
                "item_id": items["gloves"],
                "item_number": "1170",
                "description": "Nitrile gloves",
                "base_uom": "EA",
                "product_group": "lab_supplies",
            },
            {
                "item_id": items["tips"],
                "item_number": "2240",
                "description": "Pipette tips",
                "base_uom": "EA",
                "product_group": "lab_supplies",
            },
            {
                "item_id": items["service"],
                "item_number": "7710",
                "description": "Calibration service, standard plan, per month",
                "base_uom": "MO",
                "product_group": "Services",
            },
        ],
        "erp.vendor_items": [
            {"vendor_id": vendors["north"], "item_id": items["gloves"], "vendor_part_number": "N-1170-A"},
            {"vendor_id": vendors["north"], "item_id": items["tips"], "vendor_part_number": "N-2240-A"},
            {"vendor_id": vendors["south"], "item_id": items["gloves"], "vendor_part_number": "S-1170-B"},
            {"vendor_id": vendors["south"], "item_id": items["service"], "vendor_part_number": "S-7710-C"},
        ],
        "erp.unit_conversions": [
            {
                "conversion_id": _id("conversion/tips-north"),
                "item_id": items["tips"],
                "vendor_id": vendors["north"],
                "from_uom": "CS",
                "to_uom": "EA",
                "factor": 10,
            },
            {
                # Every conversion row is one vendor's (erp.unit_conversions.vendor_id is NOT NULL).
                "conversion_id": _id("conversion/gloves-south"),
                "item_id": items["gloves"],
                "vendor_id": vendors["south"],
                "from_uom": "BX",
                "to_uom": "EA",
                "factor": 100,
            },
        ],
        "erp.purchase_orders": [
            {
                "po_id": orders["north"],
                "po_number": "PO-90001",
                "vendor_id": vendors["north"],
                "status": "open",
                "ordered_on": "2026-10-01",
                "contract_reference": "MSA-V901",
            },
            {
                "po_id": orders["south"],
                "po_number": "PO-90002",
                "vendor_id": vendors["south"],
                "status": "closed",
                "ordered_on": "2026-08-01",
                "contract_reference": None,
            },
        ],
        "erp.purchase_order_lines": [
            {
                "po_line_id": lines["north-1"],
                "po_id": orders["north"],
                "line_no": 1,
                "item_id": items["gloves"],
                "quantity": 480,
                "uom": "EA",
                "unit_price_cents": 250,
                "closed_for_receiving": True,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "po_line_id": lines["north-2"],
                "po_id": orders["north"],
                "line_no": 2,
                "item_id": items["tips"],
                "quantity": 100,
                "uom": "EA",
                "unit_price_cents": 1200,
                "closed_for_receiving": False,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "po_line_id": lines["south-1"],
                "po_id": orders["south"],
                "line_no": 1,
                "item_id": items["gloves"],
                "quantity": 200,
                "uom": "EA",
                "unit_price_cents": 260,
                "closed_for_receiving": False,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "po_line_id": lines["south-2"],
                "po_id": orders["south"],
                "line_no": 2,
                "item_id": items["service"],
                "quantity": 12,
                "uom": "MO",
                "unit_price_cents": 12000,
                "closed_for_receiving": False,
                "service_period_start": "2026-08-01",
                "service_period_end": "2027-07-31",
            },
        ],
        "erp.goods_receipts": [
            {
                "receipt_id": receipts["north"],
                "po_id": orders["north"],
                "received_on": "2026-10-10",
                "delivery_note_number": "DN-90001",
                "receipt_kind": "delivery",
                "delivered_in_full": False,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "receipt_id": receipts["north-return"],
                "po_id": orders["north"],
                "received_on": "2026-10-14",
                "delivery_note_number": "DN-90003",
                "receipt_kind": "return",
                "delivered_in_full": False,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "receipt_id": receipts["south"],
                "po_id": orders["south"],
                "received_on": "2026-09-20",
                "delivery_note_number": "DN-90002",
                "receipt_kind": "delivery",
                "delivered_in_full": True,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "receipt_id": receipts["south-first"],
                "po_id": orders["south"],
                "received_on": "2026-09-12",
                "delivery_note_number": "DN-90006",
                "receipt_kind": "delivery",
                "delivered_in_full": False,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "receipt_id": receipts["south-service"],
                "po_id": orders["south"],
                "received_on": "2026-09-01",
                "delivery_note_number": "DN-90004",
                "receipt_kind": "delivery",
                "delivered_in_full": False,
                "service_period_start": "2026-08-01",
                "service_period_end": "2026-08-31",
            },
        ],
        "erp.goods_receipt_lines": [
            {
                "receipt_line_id": _id("receipt-line/north-1"),
                "receipt_id": receipts["north"],
                "po_line_id": lines["north-1"],
                "quantity_received": 480,
                "uom": "EA",
            },
            {
                "receipt_line_id": _id("receipt-line/north-2"),
                "receipt_id": receipts["north"],
                "po_line_id": lines["north-2"],
                "quantity_received": 60,
                "uom": "EA",
            },
            {
                "receipt_line_id": _id("receipt-line/north-return-2"),
                "receipt_id": receipts["north-return"],
                "po_line_id": lines["north-2"],
                "quantity_received": -5,
                "uom": "EA",
            },
            {
                "receipt_line_id": _id("receipt-line/south-1"),
                "receipt_id": receipts["south"],
                "po_line_id": lines["south-1"],
                "quantity_received": 120,
                "uom": "EA",
            },
            {
                "receipt_line_id": _id("receipt-line/south-first-1"),
                "receipt_id": receipts["south-first"],
                "po_line_id": lines["south-1"],
                "quantity_received": 80,
                "uom": "EA",
            },
            {
                "receipt_line_id": _id("receipt-line/south-service-2"),
                "receipt_id": receipts["south-service"],
                "po_line_id": lines["south-2"],
                "quantity_received": 1,
                "uom": "MO",
            },
        ],
        "erp.scheduled_deliveries": [
            {
                "scheduled_delivery_id": _id("scheduled-delivery/north-2"),
                "po_line_id": lines["north-2"],
                "quantity": 45,
                "scheduled_on": "2026-11-30",
                "status": "open",
            }
        ],
        "erp.invoices": [
            {
                "invoice_id": invoices["north"],
                "vendor_id": vendors["north"],
                "vendor_invoice_number": "N-INV-0001",
                "invoice_date": "2026-10-11",
                "due_date": "2026-11-10",
                "po_number_as_billed": "PO-90001",
                "currency": "USD",
                "subtotal_cents": 129600,
                "discount_cents": 2592,
                "total_cents": 127008,
                "posted_on": "2026-10-12",
                "status": "queued_for_payment_run",
            },
            {
                "invoice_id": invoices["south"],
                "vendor_id": vendors["south"],
                "vendor_invoice_number": "S-INV-0001",
                "invoice_date": "2026-09-21",
                "due_date": "2026-10-21",
                "po_number_as_billed": "PO-90002",
                "currency": "USD",
                "subtotal_cents": 65500,
                "discount_cents": 0,
                "total_cents": 65500,
                "posted_on": "2026-09-22",
                "status": "paid",
            },
        ],
        "erp.invoice_lines": [
            {
                "invoice_line_id": _id("invoice-line/north-1"),
                "invoice_id": invoices["north"],
                "line_no": 1,
                "line_kind": "goods",
                "po_line_id": lines["north-1"],
                "item_id": items["gloves"],
                "delivery_note_numbers": ["DN-90001"],
                "description": "Nitrile gloves",
                "quantity": 480,
                "uom": "EA",
                "unit_price_cents": 250,
                "amount_cents": 120000,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "invoice_line_id": _id("invoice-line/north-2"),
                "invoice_id": invoices["north"],
                "line_no": 2,
                "line_kind": "tax",
                "po_line_id": None,
                "item_id": None,
                "delivery_note_numbers": [],
                "description": "Sales tax",
                "quantity": None,
                "uom": None,
                "unit_price_cents": None,
                "amount_cents": 9600,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "invoice_line_id": _id("invoice-line/south-1"),
                "invoice_id": invoices["south"],
                "line_no": 1,
                "line_kind": "goods",
                "po_line_id": lines["south-1"],
                "item_id": items["gloves"],
                "delivery_note_numbers": ["DN-90006", "DN-90002"],
                "description": "Nitrile gloves",
                "quantity": 200,
                "uom": "EA",
                "unit_price_cents": 260,
                "amount_cents": 52000,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "invoice_line_id": _id("invoice-line/south-2"),
                "invoice_id": invoices["south"],
                "line_no": 2,
                "line_kind": "freight",
                "po_line_id": None,
                "item_id": None,
                "delivery_note_numbers": [],
                "description": "Freight",
                "quantity": None,
                "uom": None,
                "unit_price_cents": None,
                "amount_cents": 1500,
                "service_period_start": None,
                "service_period_end": None,
            },
            {
                "invoice_line_id": _id("invoice-line/south-3"),
                "invoice_id": invoices["south"],
                "line_no": 3,
                "line_kind": "goods",
                "po_line_id": lines["south-2"],
                "item_id": items["service"],
                "delivery_note_numbers": ["DN-90004"],
                "description": "Calibration service, standard plan, per month",
                "quantity": 1,
                "uom": "MO",
                "unit_price_cents": 12000,
                "amount_cents": 12000,
                "service_period_start": "2026-08-01",
                "service_period_end": "2026-08-31",
            },
        ],
        "erp.payment_history": [
            {
                "history_id": _id("payment-history/S-INV-0001"),
                "invoice_id": invoices["south"],
                "vendor_id": vendors["south"],
                "account_id": accounts["south"],
                "amount_cents": 65500,
                "discount_cents": 0,
                "paid_on": "2026-10-15",
            }
        ],
        "vendor.personas": [
            {"vendor_code": "V901", "persona": "cooperative"},
            {"vendor_code": "V902", "persona": "stubborn"},
        ],
        "vendor.shipments": [
            {
                "shipment_id": shipments["north"],
                "vendor_code": "V901",
                "buyer_po_number": "PO-90001",
                "delivery_note_number": "DN-90001",
                "shipped_on": "2026-10-08",
                "invoice_number": "N-INV-0001",
            },
            {
                "shipment_id": shipments["south"],
                "vendor_code": "V902",
                "buyer_po_number": "PO-90002",
                "delivery_note_number": "DN-90002",
                "shipped_on": "2026-09-18",
                "invoice_number": "S-INV-0001",
            },
            {
                "shipment_id": shipments["south-first"],
                "vendor_code": "V902",
                "buyer_po_number": "PO-90002",
                "delivery_note_number": "DN-90006",
                "shipped_on": "2026-09-10",
                "invoice_number": "S-INV-0001",
            },
            {
                "shipment_id": shipments["south-service"],
                "vendor_code": "V902",
                "buyer_po_number": "PO-90002",
                "delivery_note_number": "DN-90004",
                "shipped_on": "2026-08-31",
                "invoice_number": "S-INV-0001",
            },
            {
                "shipment_id": shipments["north-transit"],
                "vendor_code": "V901",
                "buyer_po_number": "PO-90001",
                "delivery_note_number": "DN-90005",
                "shipped_on": "2026-11-18",
                "invoice_number": None,
            },
        ],
        "vendor.shipment_lines": [
            {
                "shipment_line_id": _id("shipment-line/north-1"),
                "shipment_id": shipments["north"],
                "line_no": 1,
                "vendor_part_number": "N-1170-A",
                "buyer_item_number": "1170",
                "quantity": 40,
                "uom": "CS",
                "units_per_pack": 12,
                "status": "delivered",
            },
            {
                "shipment_line_id": _id("shipment-line/north-2"),
                "shipment_id": shipments["north"],
                "line_no": 2,
                "vendor_part_number": "N-2240-A",
                "buyer_item_number": "2240",
                "quantity": 6,
                "uom": "CS",
                "units_per_pack": 10,
                "status": "delivered",
            },
            {
                "shipment_line_id": _id("shipment-line/south-1"),
                "shipment_id": shipments["south"],
                "line_no": 1,
                "vendor_part_number": "S-1170-B",
                "buyer_item_number": "1170",
                "quantity": 120,
                "uom": "EA",
                "units_per_pack": None,
                "status": "delivered",
            },
            {
                "shipment_line_id": _id("shipment-line/south-first-1"),
                "shipment_id": shipments["south-first"],
                "line_no": 1,
                "vendor_part_number": "S-1170-B",
                "buyer_item_number": "1170",
                "quantity": 80,
                "uom": "EA",
                "units_per_pack": None,
                "status": "delivered",
            },
            {
                "shipment_line_id": _id("shipment-line/south-service-1"),
                "shipment_id": shipments["south-service"],
                "line_no": 1,
                "vendor_part_number": "S-7710-C",
                "buyer_item_number": "7710",
                "quantity": 1,
                "uom": "MO",
                "units_per_pack": None,
                "status": "delivered",
            },
            {
                "shipment_line_id": _id("shipment-line/north-transit-1"),
                "shipment_id": shipments["north-transit"],
                "line_no": 1,
                "vendor_part_number": "N-2240-A",
                "buyer_item_number": "2240",
                "quantity": 45,
                "uom": "EA",
                "units_per_pack": None,
                "status": "in_transit",
            },
        ],
        "vendor.credit_memos": [
            {
                "credit_memo_id": _id("credit-memo/CM-90001"),
                "vendor_code": "V902",
                "credit_memo_number": "CM-90001",
                "invoice_reference": "S-INV-0001",
                "amount_cents": 1500,
                "reason_code": "price_correction",
                "issued_on": "2026-10-01",
            }
        ],
    }
    world.update(_corpus(vendors))
    return world


def build() -> dict[str, bytes]:
    """Every file of the package: path relative to the package, then its bytes."""
    world = tables()
    files: dict[str, bytes] = {}
    for table in sorted(world):
        key = PRIMARY_KEYS[table]
        rows = sorted(world[table], key=lambda row: tuple(str(row[column]) for column in key))
        text = "".join(json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n" for row in rows)
        files[f"tables/{table}.jsonl"] = text.encode("ascii")
    manifest = {
        "counts": {table: len(world[table]) for table in sorted(world)},
        "files": [{"path": path, "sha256": hashlib.sha256(data).hexdigest()} for path, data in sorted(files.items())],
        "note": "Hand-made test fixture for tests/test_db_live.py; not generator output.",
        "profile": "db-test-fixture",
        "schema": MANIFEST_SCHEMA,
    }
    files["manifest.json"] = (json.dumps(manifest, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode("ascii")
    return files


def main() -> None:
    """Write the package next to this script."""
    for relative, data in build().items():
        path = FIXTURE_DIR / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


if __name__ == "__main__":
    main()
