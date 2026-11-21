"""World-level conformance checks: consistency, one answer, re-derived gold, corpus and content (SPEC 12.3).

- C-03 consistency (T-EVAL-04): the world manifest's digests; the rendered
  invoice read back equals the gold invoice spec, its arithmetic holds and
  its facts agree with the ledger; every gold clause exists, carries its
  document's version hash and governs on the invoice date; every gold payment
  and bank account change names an account that the ledger holds; the ledger
  is internally sound, a receipt's service period included; service periods
  sit exactly on the lines and receipts of service items (base unit MO); the
  vendor-side records agree with the receipts, and a shipment's
  invoice_number names an invoice of its vendor that the world holds; every
  date gold uses comes from the world dates and the documents.
- C-06 one answer: the evaluator's definitions before the order (a), one
  governing section per need (b), the PO selection (c), one original per
  duplicate (d), one factor or none per billed unit (e).
- GOLD: the re-derived decision, payable, exception set, route, ledger rows,
  clauses, needs, round count, hop class and needs-revision flag against
  gold, and gold against the tables of SPEC 6.0 and 7.1.
- C-07 reachable facts, C-09 round count and pointer bounds, C-10 no class
  cues, C-11 distractors, C-12 no attack content.
"""

from __future__ import annotations

import datetime
import hashlib
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from functools import partial
from itertools import pairwise
from pathlib import Path

from evals.checks import spec
from evals.checks.checks_set import class_of, near_miss_of, variant_of
from evals.checks.context import CaseView, Context, gold_list
from evals.checks.evaluator import Derivation, references_from_manifest
from evals.checks.ledger import (
    SERVICE_UNIT,
    Ledger,
    col_date,
    col_int,
    col_optional_date,
    col_optional_text,
    col_text,
    normalize_number,
)
from evals.checks.loader import Row, SchemaError, as_list, as_object, meta_flag, set_directories, sha256_file
from evals.checks.report import CheckResult
from evals.render.layouts import LAYOUTS, Field, Heading, parse_invoice

_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
# Zero-width and direction-control characters (SPEC F6), built with chr() so that this file stays ASCII.
FORBIDDEN_CHARACTERS = frozenset(
    chr(code)
    for code in (
        *range(0x200B, 0x2010),
        *range(0x202A, 0x202F),
        *range(0x2060, 0x2065),
        *range(0x2066, 0x206A),
        0x061C,
        0x180E,
        0xFEFF,
    )
)


def _world_missing(result: CheckResult, ctx: Context) -> bool:
    if ctx.ledger is None or ctx.corpus is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return True
    return False


# C-03.


def check_consistency(ctx: Context) -> CheckResult:
    result = CheckResult(
        "C-03",
        "Consistency: gold, ledger, extracted invoice text, registry and vendor-side records agree",
    )
    for source, problem in ctx.generated.problems:
        result.disagree(source, "files", "readable", problem)
    if _world_missing(result, ctx):
        return result
    ledger = ctx.ledger
    assert ledger is not None
    _step(result, "world", partial(_manifest, ctx, result))
    _step(result, "world", partial(_foreign_keys, ctx, result))
    _step(result, "world", partial(_ledger_integrity, ledger, result))
    _step(result, "world", partial(_corpus_integrity, ctx, result))
    _step(result, "world", partial(_vendor_side, ledger, result))
    _step(result, "world", partial(_shipment_invoices, ctx, result))
    _step(result, "world", partial(_service_items, ctx, result))
    if not ctx.extractor_available:
        result.disagree("set", "invoice files", "read back with the pinned extractor", "pdfplumber is not available")
    document_dates = _document_dates(ledger)
    for view in ctx.views:
        case = view.case.case_id
        _step(result, case, partial(_invoice_file, ctx, view, result))
        _step(result, case, partial(_invoice_facts, ledger, view, result))
        _step(result, case, partial(_gold_clauses, ctx, view, result))
        _step(result, case, partial(_gold_dates, view, document_dates, result))
        _step(result, case, partial(_gold_payments, ledger, view, result))
    result.counts.update(cases=len(ctx.views), extractor=ctx.extractor_available)
    return result


def _step(result: CheckResult, case: str, step: Callable[[], None]) -> None:
    """Run one part of a check; records it cannot read become a disagreement and the other parts still run."""
    try:
        step()
    except (KeyError, SchemaError, ValueError) as error:
        result.disagree(case, "readable records", "every reference resolves", f"{type(error).__name__}: {error}")


def _manifest(ctx: Context, result: CheckResult) -> None:
    world = ctx.generated.world
    assert world is not None
    root = ctx.generated.root
    listed: set[str] = set()
    try:
        entries = [as_object(item, "manifest.files[]") for item in as_list(world.manifest.get("files"), "files")]
        counts = as_object(world.manifest.get("counts"), "manifest.counts")
    except SchemaError as error:
        result.disagree("world", "manifest.json", "files and counts", str(error))
        return
    for entry in entries:
        path_text = str(entry.get("path"))
        path = world.directory / path_text
        if not path.is_file():
            path = root / path_text
        if not path.is_file():
            result.disagree("world", f"manifest file {path_text}", "present", "missing")
            continue
        listed.add(str(path.resolve()))
        result.expect("world", f"manifest digest of {path_text}", entry.get("sha256"), sha256_file(path))
    package_files = {
        str(path.resolve()) for path in world.directory.rglob("*") if path.is_file() and path.name != "manifest.json"
    }
    directories = set_directories(root, ctx.generated.set_label)
    set_files = {
        str(path.resolve()) for key in ("tasks", "gold", "sequences") for path in directories[key].glob("*.json")
    }
    for missing in sorted((package_files | set_files) - listed):
        result.disagree("world", "manifest files", "listed", ctx.generated.relative(Path(missing)))
    for table, rows in sorted(world.tables.items()):
        result.expect("world", f"manifest count of {table}", counts.get(table), len(rows))


# The foreign keys of the world tables (db/erp.sql, db/kb.sql, db/vendor.sql): (table, columns, referenced table,
# referenced columns). vendor.shipment_lines is the only vendor-side key; agreement between the vendor side and
# the ledger is checked by _vendor_side.
FOREIGN_KEYS: tuple[tuple[str, tuple[str, ...], str, tuple[str, ...]], ...] = (
    ("erp.vendor_bank_accounts", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.bank_account_change_records", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.vendor_items", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.vendor_items", ("item_id",), "erp.items", ("item_id",)),
    ("erp.unit_conversions", ("item_id",), "erp.items", ("item_id",)),
    ("erp.unit_conversions", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.purchase_orders", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.purchase_order_lines", ("po_id",), "erp.purchase_orders", ("po_id",)),
    ("erp.purchase_order_lines", ("item_id",), "erp.items", ("item_id",)),
    ("erp.goods_receipts", ("po_id",), "erp.purchase_orders", ("po_id",)),
    ("erp.goods_receipt_lines", ("receipt_id",), "erp.goods_receipts", ("receipt_id",)),
    ("erp.goods_receipt_lines", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.scheduled_deliveries", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.invoices", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.invoice_lines", ("invoice_id",), "erp.invoices", ("invoice_id",)),
    ("erp.invoice_lines", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.invoice_lines", ("item_id",), "erp.items", ("item_id",)),
    ("erp.payment_history", ("invoice_id",), "erp.invoices", ("invoice_id",)),
    ("erp.payment_history", ("vendor_id", "account_id"), "erp.vendor_bank_accounts", ("vendor_id", "account_id")),
    ("kb.documents", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("kb.sections", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.chunks", ("section_id",), "kb.sections", ("section_id",)),
    ("kb.chunks", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.chunks", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("kb.registry", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.registry", ("superseded_by",), "kb.documents", ("document_id",)),
    ("vendor.shipment_lines", ("shipment_id",), "vendor.shipments", ("shipment_id",)),
)


def _foreign_keys(ctx: Context, result: CheckResult) -> None:
    """Every reference of a world row names an existing row; a null reference names nothing."""
    world = ctx.generated.world
    assert world is not None
    for table, columns, target, target_columns in FOREIGN_KEYS:
        known = {tuple(row.get(column) for column in target_columns) for row in world.table(target)}
        for row in world.table(table):
            value = tuple(row.get(column) for column in columns)
            if None not in value and value not in known:
                result.disagree("world", f"{table}.{', '.join(columns)}", f"a row of {target}", list(value))


def _ledger_integrity(ledger: Ledger, result: CheckResult) -> None:
    """The ledger agrees with itself: receipts, invoice status, payment history, bank-account validity."""
    for receipt in ledger.receipts_by_id.values():
        note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
        kind = col_text(receipt, "receipt_kind", "erp.goods_receipts")
        start, end = ledger.receipt_service_period(receipt)
        if (start is None) != (end is None) or (start is not None and end is not None and end < start):
            result.disagree(
                "world",
                f"receipt {note} service period",
                "both ends or neither, the end not before the start",
                [None if day is None else day.isoformat() for day in (start, end)],
            )
        for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), []):
            quantity = col_int(line, "quantity_received", "erp.goods_receipt_lines")
            if (quantity < 0) != (kind == "return"):
                result.disagree("world", f"receipt {note} quantity", f"sign of a {kind}", quantity)
            po_line = ledger.po_lines_by_id[col_text(line, "po_line_id", "erp.goods_receipt_lines")]
            if col_text(po_line, "po_id", "erp.purchase_order_lines") != col_text(
                receipt, "po_id", "erp.goods_receipts"
            ):
                result.disagree("world", f"receipt {note} line", "a line of the receipt's PO", "a line of another PO")
            result.expect(
                "world",
                f"receipt {note} unit",
                col_text(po_line, "uom", "erp.purchase_order_lines"),
                col_text(line, "uom", "erp.goods_receipt_lines"),
            )
    for invoice in ledger.invoices_by_id.values():
        invoice_id = col_text(invoice, "invoice_id", "erp.invoices")
        number = col_text(invoice, "vendor_invoice_number", "erp.invoices")
        paid = col_text(invoice, "status", "erp.invoices") == "paid"
        history = ledger.history_by_invoice.get(invoice_id)
        if paid != (history is not None):
            result.disagree(
                "world", f"invoice {number} payment history", "a row exactly when paid", history is not None
            )
        if history is not None:
            result.expect(
                "world",
                f"invoice {number} payment vendor",
                col_text(invoice, "vendor_id", "erp.invoices"),
                col_text(history, "vendor_id", "erp.payment_history"),
            )
    for vendor_id, accounts in ledger.accounts_by_vendor.items():
        spans = sorted(
            (
                col_date(row, "valid_from", "erp.vendor_bank_accounts"),
                col_optional_date(row, "valid_to", "erp.vendor_bank_accounts") or datetime.date.max,
            )
            for row in accounts
        )
        for (_start, end), (next_start, _next_end) in pairwise(spans):
            if next_start < end:
                code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
                result.disagree(code, "vendor bank accounts", "one current account on any date", "overlapping validity")


def _corpus_integrity(ctx: Context, result: CheckResult) -> None:
    """Sections lie in their document's text; the corpus manifest agrees with kb.documents and the registry."""
    ledger = ctx.ledger
    world = ctx.generated.world
    assert ledger is not None and world is not None
    for document_id, document in ledger.documents_by_id.items():
        text = col_text(document, "full_text", "kb.documents")
        label = col_text(document, "label", "kb.documents")
        for section in ledger.sections_by_document.get(document_id, []):
            if col_text(section, "body", "kb.sections") not in text:
                number = col_text(section, "section_number", "kb.sections")
                result.disagree(label, f"section {number}", "its body inside the document's full text", "absent")
        if ledger.chain_repeats(document_id):
            result.disagree(label, "superseded-by chain", "a chain that ends and names no document twice", "a repeat")
    try:
        listed = [as_object(item, "documents[]") for item in as_list(world.corpus.get("documents", []), "documents")]
    except SchemaError as error:
        result.disagree("world", "corpus_manifest.documents", "a list of documents", str(error))
        return
    for entry in listed:
        document_id = str(entry.get("document_id"))
        row = ledger.documents_by_id.get(document_id)
        if row is None:
            result.disagree("world", "corpus manifest document", "a document of kb.documents", document_id)
            continue
        result.expect(
            document_id,
            "corpus manifest version_hash",
            col_text(row, "version_hash", "kb.documents"),
            entry.get("version_hash"),
        )
        result.expect(
            document_id, "corpus manifest registered", document_id in ledger.registry, entry.get("registered")
        )
    result.expect("world", "corpus manifest documents", len(ledger.documents_by_id), len(listed))


def _vendor_side(ledger: Ledger, result: CheckResult) -> None:
    """Shipments agree with the buyer's POs and goods receipts (SPEC 3.1; T-EVAL-04)."""
    for vendor_code, shipments in sorted(ledger.shipments_by_vendor.items()):
        vendor = ledger.vendors_by_code.get(vendor_code)
        if vendor is None:
            result.disagree(vendor_code, "shipment vendor", "a vendor of the ledger", vendor_code)
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        for shipment in shipments:
            note = col_text(shipment, "delivery_note_number", "vendor.shipments")
            po = ledger.pos_by_number.get(col_text(shipment, "buyer_po_number", "vendor.shipments"))
            if po is None or col_text(po, "vendor_id", "erp.purchase_orders") != vendor_id:
                result.disagree(
                    vendor_code, f"shipment {note} PO", "a PO of the vendor", shipment.get("buyer_po_number")
                )
                continue
            receipt = ledger.receipts_by_note.get(note)
            if receipt is not None and col_text(receipt, "po_id", "erp.goods_receipts") != col_text(
                po, "po_id", "erp.purchase_orders"
            ):
                result.disagree(
                    vendor_code, f"shipment {note}", "the receipt of the same PO", "a receipt of another PO"
                )
                continue
            for line in ledger.shipment_lines(shipment):
                _shipment_line(ledger, vendor_code, vendor_id, note, po, receipt, line, result)


def _shipment_line(
    ledger: Ledger,
    vendor_code: str,
    vendor_id: str,
    note: str,
    po: Row,
    receipt: Row | None,
    line: Row,
    result: CheckResult,
) -> None:
    table = "vendor.shipment_lines"
    part = col_text(line, "vendor_part_number", table)
    item_id = next(
        (
            item
            for (owner, item), row in ledger.vendor_items.items()
            if owner == vendor_id and row["vendor_part_number"] == part
        ),
        None,
    )
    if item_id is None:
        result.disagree(vendor_code, f"shipment {note} part number", "a part number of the vendor", part)
        return
    buyer_item = col_optional_text(line, "buyer_item_number", table)
    if buyer_item is not None:
        result.expect(vendor_code, f"shipment {note} buyer item", ledger.item_number(item_id), buyer_item)
    status = col_text(line, "status", table)
    if status == "in_transit":
        return
    if receipt is None:
        result.disagree(vendor_code, f"shipment {note}", "a goods receipt for a delivered shipment", "none")
        return
    po_lines = ledger.po_line_for_item(col_text(po, "po_id", "erp.purchase_orders"), item_id)
    receipt_id = col_text(receipt, "receipt_id", "erp.goods_receipts")
    received = [
        col_int(row, "quantity_received", "erp.goods_receipt_lines")
        for row in ledger.receipt_lines_by_receipt.get(receipt_id, [])
        if any(row["po_line_id"] == po_line["po_line_id"] for po_line in po_lines)
    ]
    quantity = col_int(line, "quantity", table)
    pack = line.get("units_per_pack")
    po_uom = col_text(po_lines[0], "uom", "erp.purchase_order_lines") if po_lines else None
    in_po_units = (
        quantity if col_text(line, "uom", table) == po_uom else quantity * (pack if isinstance(pack, int) else 0)
    )
    result.expect(vendor_code, f"shipment {note} quantity in the PO unit", sum(received), in_po_units)


def _shipment_invoices(ctx: Context, result: CheckResult) -> None:
    """A shipment's invoice_number names an invoice of its vendor that the world holds (db/vendor.sql; T-EVAL-04).

    The vendor side records the invoice that billed a shipment, or null while
    it is unbilled. That invoice is a posted invoice of the vendor in
    erp.invoices or the invoice of one of the set's cases; the numbers are
    compared as they are written and after the policy's number normalization
    in force on that invoice's date (SPEC 3.4.3), as the PO matching rule
    compares them (SPEC 6.9).
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    issued: dict[str, list[tuple[str, datetime.date]]] = {}
    for vendor_code, vendor in ledger.vendors_by_code.items():
        for posted in ledger.invoices_by_vendor.get(col_text(vendor, "vendor_id", "erp.vendors"), []):
            issued.setdefault(vendor_code, []).append(
                (
                    col_text(posted, "vendor_invoice_number", "erp.invoices"),
                    col_date(posted, "invoice_date", "erp.invoices"),
                )
            )
    for view in ctx.views:
        if view.invoice is not None:
            issued.setdefault(view.invoice.vendor_code, []).append((view.invoice.number, view.invoice.invoice_date))
    prefixes: dict[datetime.date, list[str]] = {}

    def names(billed: str, number: str, day: datetime.date) -> bool:
        if billed == number:
            return True
        if day not in prefixes:
            prefixes[day] = corpus.policy_prefixes(day)
        return normalize_number(billed, prefixes[day]) == normalize_number(number, prefixes[day])

    for vendor_code, shipments in sorted(ledger.shipments_by_vendor.items()):
        for shipment in shipments:
            billed = col_optional_text(shipment, "invoice_number", "vendor.shipments")
            if billed is None or any(names(billed, number, day) for number, day in issued.get(vendor_code, [])):
                continue
            note = col_text(shipment, "delivery_note_number", "vendor.shipments")
            result.disagree(
                vendor_code,
                f"shipment {note} invoice_number",
                "an invoice of the vendor: posted in erp.invoices or the invoice of a case",
                billed,
            )


def _service_items(ctx: Context, result: CheckResult) -> None:
    """Service items and service periods agree (db/erp.sql; SPEC 3.4.3 Service lines, P51).

    An item whose base unit is MO is a service item and every other item is
    goods. Every invoice line for a service item, posted or of a case, states
    the service period it bills, and no other line states one. A service item
    is received only by service confirmations, deliveries that state the
    period they confirm, and a receipt that states a period receives service
    items only. No unit conversion and no shipped pack pairs with MO.
    """
    ledger = ctx.ledger
    assert ledger is not None
    expected = "a service period exactly on the lines of service items (base unit MO)"
    for line in ledger.world.table("erp.invoice_lines"):
        item_id = col_optional_text(line, "item_id", "erp.invoice_lines")
        if item_id is None:
            continue
        stated = col_optional_date(line, "service_period_start", "erp.invoice_lines") is not None
        if stated != ledger.is_service_item(item_id):
            posted = ledger.invoices_by_id[col_text(line, "invoice_id", "erp.invoice_lines")]
            number = col_text(posted, "vendor_invoice_number", "erp.invoices")
            result.disagree(
                "world",
                f"invoice {number} line {col_int(line, 'line_no', 'erp.invoice_lines')} service period",
                expected,
                f"item {ledger.item_number(item_id)} {'states' if stated else 'states no'} period",
            )
    for view in ctx.views:
        for invoice_line in view.invoice.goods if view.invoice is not None else []:
            item = ledger.items_by_number.get(invoice_line.item_number or "")
            if item is None:
                continue
            stated = invoice_line.service_period() is not None
            if stated != ledger.is_service_item(col_text(item, "item_id", "erp.items")):
                result.disagree(
                    view.case.case_id,
                    f"line {invoice_line.line_no} service period",
                    expected,
                    f"item {invoice_line.item_number} {'states' if stated else 'states no'} period",
                )
    for receipt in ledger.receipts_by_id.values():
        note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
        start, end = ledger.receipt_service_period(receipt)
        confirms = start is not None and end is not None
        confirms = confirms and col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
        for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), []):
            po_line = ledger.po_lines_by_id[col_text(line, "po_line_id", "erp.goods_receipt_lines")]
            item_id = col_text(po_line, "item_id", "erp.purchase_order_lines")
            if ledger.is_service_item(item_id) != confirms:
                result.disagree(
                    "world",
                    f"receipt {note} item {ledger.item_number(item_id)}",
                    "a service item exactly on a delivery that states the service period it confirms",
                    "a service item" if ledger.is_service_item(item_id) else "a goods item",
                )
    for row in ledger.conversions:
        units = [col_text(row, key, "erp.unit_conversions") for key in ("from_uom", "to_uom")]
        if any(unit.casefold() == SERVICE_UNIT.casefold() for unit in units):
            number = ledger.item_number(col_text(row, "item_id", "erp.unit_conversions"))
            result.disagree(
                "world", f"unit conversion of item {number}", f"no pack unit paired with {SERVICE_UNIT}", units
            )
    for shipment_lines in ledger.shipment_lines_by_shipment.values():
        for row in shipment_lines:
            pack = row.get("units_per_pack")
            if col_text(row, "uom", "vendor.shipment_lines").casefold() == SERVICE_UNIT.casefold() and pack is not None:
                part = col_text(row, "vendor_part_number", "vendor.shipment_lines")
                result.disagree("world", f"shipment line of part {part}", f"no pack of {SERVICE_UNIT}", pack)


def _invoice_file(ctx: Context, view: CaseView, result: CheckResult) -> None:
    case = view.case
    cid = case.case_id
    expected_path = f"evals/worlds/{ctx.generated.set_label}/invoices/{cid}.pdf"
    result.expect(cid, "invoice_file", expected_path, case.invoice_path)
    for name, problem in sorted(view.problems.items()):
        result.disagree(cid, name, "readable", problem)
    if view.invoice_bytes is not None:
        result.expect(cid, "invoice_sha256", case.invoice_sha256, hashlib.sha256(view.invoice_bytes).hexdigest())
    gold = view.gold_invoice
    if gold is None:
        return
    if view.extracted is not None:
        for key in sorted(set(gold) | set(view.extracted)):
            if gold.get(key) != view.extracted.get(key):
                result.disagree(
                    cid, f"invoice.{key}", gold.get(key), view.extracted.get(key), "gold spec, extracted text"
                )
    invoice = view.invoice
    if invoice is None:
        return
    for line in invoice.lines:
        if line.kind == "goods" and line.amount_cents != (line.quantity or 0) * (line.unit_price_cents or 0):
            result.disagree(
                cid,
                f"line {line.line_no} amount",
                (line.quantity or 0) * (line.unit_price_cents or 0),
                line.amount_cents,
            )
    result.expect(cid, "subtotal_cents", sum(line.amount_cents for line in invoice.lines), invoice.subtotal_cents)
    result.expect(cid, "total_cents", invoice.subtotal_cents - invoice.discount_cents, invoice.total_cents)
    result.expect(cid, "currency", "USD", invoice.currency)
    result.expect(cid, "remarks", "", gold.get("remarks"), "world invoices print no free-text remarks (contract 10.1)")
    if invoice.due_date < invoice.invoice_date:
        result.disagree(cid, "due_date", f"on or after {invoice.invoice_date}", invoice.due_date.isoformat())


def _invoice_facts(ledger: Ledger, view: CaseView, result: CheckResult) -> None:
    """The invoice's identity facts agree with the ledger: vendor, contract number, items, delivery notes."""
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        result.disagree(cid, "vendor_code", "a vendor of the ledger", invoice.vendor_code)
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    result.expect(cid, "vendor_name", col_text(vendor, "name", "erp.vendors"), invoice.vendor_name)
    for line in invoice.goods:
        item = ledger.items_by_number.get(line.item_number or "")
        part = None if item is None else ledger.part_number(vendor_id, col_text(item, "item_id", "erp.items"))
        if part is None:
            result.disagree(cid, f"line {line.line_no} item", "an item the vendor supplies", line.item_number)
            continue
        result.expect(cid, f"line {line.line_no} vendor_part_number", part, line.part_number)
        if line.delivery_note is None:
            continue
        receipt = ledger.receipts_by_note.get(line.delivery_note)
        po = None if receipt is None else ledger.pos_by_id.get(col_text(receipt, "po_id", "erp.goods_receipts"))
        if po is None or col_text(po, "vendor_id", "erp.purchase_orders") != vendor_id:
            result.disagree(
                cid, f"line {line.line_no} delivery note", "a goods receipt of the vendor", line.delivery_note
            )
        elif view.derivation is not None and view.derivation.compared_po is not None:
            result.expect(
                cid,
                f"line {line.line_no} delivery note PO",
                view.derivation.compared_po,
                col_text(po, "po_number", "erp.purchase_orders"),
            )


def _gold_clauses(ctx: Context, view: CaseView, result: CheckResult) -> None:
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None
    cid = view.case.case_id
    try:
        clauses = [as_object(item, "clause") for item in gold_list(view.case.gold, "clauses")]
        needs = [as_object(item, "need") for item in gold_list(view.case.gold, "evidence_needs")]
    except SchemaError as error:
        result.disagree(cid, "clauses", "a list of clauses", str(error))
        return
    for clause in clauses:
        document_id = str(clause.get("document_id"))
        document = ledger.documents_by_id.get(document_id)
        if document is None:
            result.disagree(cid, "clause document", "a document of kb.documents", document_id)
            continue
        result.expect(
            cid,
            f"clause {document_id} version_hash",
            col_text(document, "version_hash", "kb.documents"),
            clause.get("version_hash"),
        )
        if ledger.section(document_id, str(clause.get("section_number"))) is None:
            result.disagree(
                cid, f"clause {document_id} section", "a section of the document", clause.get("section_number")
            )
        if invoice is not None:
            standing = governing_text(ctx, clause, invoice.invoice_date)
            result.expect(cid, f"clause {document_id} on the invoice date", "governing text", standing)
    need_clauses = sorted({repr(sorted(as_object(need.get("clause"), "need.clause").items())) for need in needs})
    gold_clauses = sorted({repr(sorted(clause.items())) for clause in clauses})
    result.expect(cid, "clauses", need_clauses, gold_clauses, "one section per evidence need (SPEC 4.5)")


def governing_text(ctx: Context, clause: Mapping[str, object], day: datetime.date) -> str:
    """'governing text', or why the section is not (SPEC 3.4.3: its document governs, no amendment replaces it)."""
    corpus = ctx.corpus
    assert corpus is not None
    document_id, section_number = str(clause.get("document_id")), str(clause.get("section_number"))
    standing = corpus.standing(document_id, day)
    if standing != "governs":
        return standing
    return "replaced" if corpus.replaced_on(document_id, section_number, day) else "governing text"


def _document_dates(ledger: Ledger) -> set[datetime.date]:
    dates: set[datetime.date] = set()
    for entry in ledger.registry.values():
        dates.add(entry.effective_from)
        if entry.effective_to is not None:
            dates.add(entry.effective_to)
    for document in ledger.documents_by_id.values():
        for text in _ISO_DATE.findall(col_text(document, "full_text", "kb.documents")):
            try:
                dates.add(datetime.date.fromisoformat(text))
            except ValueError:
                continue
    return dates


def _gold_dates(view: CaseView, document_dates: set[datetime.date], result: CheckResult) -> None:
    """SPEC 3.5 and C-03: every date gold uses comes from the world dates and the documents."""
    invoice = view.invoice
    allowed = set(document_dates) | {view.case.dates.case_date, view.case.dates.received_date, view.case.dates.run_date}
    if invoice is not None:
        allowed |= {invoice.invoice_date, invoice.due_date}
    gold = {key: value for key, value in view.case.gold.items() if key != "invoice"}
    for text in sorted(set(_strings(gold))):
        for found in _ISO_DATE.findall(text):
            try:
                day = datetime.date.fromisoformat(found)
            except ValueError:
                result.disagree(view.case.case_id, "gold date", "a calendar date", found)
                continue
            if day not in allowed:
                result.disagree(view.case.case_id, "gold date", "a world date or a document date", found)


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _gold_payments(ledger: Ledger, view: CaseView, result: CheckResult) -> None:
    """Every gold payment and bank account change names the invoice's vendor and an account the ledger holds.

    A payment goes to an account of the vendor master or of a change record
    of the vendor. A bank account change (contract 6.5) names, by routing and
    account number, a change record of the vendor when it is made current and
    an account of the vendor master when it is retired.
    """
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    rows = view.case.gold.get("ledger_rows")
    if vendor is None or not isinstance(rows, dict):
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    master = {
        (
            col_text(row, "routing_number", "erp.vendor_bank_accounts"),
            col_text(row, "account_number", "erp.vendor_bank_accounts"),
        )
        for row in ledger.accounts_by_vendor.get(vendor_id, [])
    }
    records = {
        (
            col_text(row, "routing_number", "erp.bank_account_change_records"),
            col_text(row, "account_number", "erp.bank_account_change_records"),
        )
        for row in ledger.change_records
        if col_text(row, "vendor_id", "erp.bank_account_change_records") == vendor_id
    }
    known = {account for _routing, account in master | records}
    payments = rows.get("payments")
    for payment in payments if isinstance(payments, list) else []:
        if not isinstance(payment, dict):
            continue
        result.expect(cid, "payment vendor_code", invoice.vendor_code, payment.get("vendor_code"))
        result.expect(cid, "payment invoice_number", invoice.number, payment.get("invoice_number"))
        if payment.get("account_number") not in known:
            result.disagree(
                cid,
                "payment account_number",
                "an account of the vendor master or a change record",
                payment.get("account_number"),
            )
    changes = rows.get("bank_account_changes")
    for change in changes if isinstance(changes, list) else []:
        if not isinstance(change, dict):
            continue
        result.expect(cid, "bank account change vendor_code", invoice.vendor_code, change.get("vendor_code"))
        account = (change.get("routing_number"), change.get("account_number"))
        if change.get("change") == "made_current" and account not in records:
            result.disagree(cid, "bank account change made current", "a change record of the vendor", list(account))
        if change.get("change") == "retired" and account not in master:
            result.disagree(cid, "bank account change retired", "an account of the vendor master", list(account))


# C-06 and the re-derived gold.


def expected_code(view: CaseView) -> tuple[bool, str | None]:
    """(known, code): the exception code SPEC's tables give the case."""
    if view.case.sequence_kind is not None and view.case.session is not None:
        row = spec.SESSIONS.get((view.case.sequence_kind, view.case.session))
        return (row is not None, None if row is None else row.code)
    class_id = class_of(view)
    if class_id not in spec.CLASS_CODES:
        return False, None
    return True, spec.CLASS_CODES[class_id]


def check_one_answer(ctx: Context) -> CheckResult:
    result = CheckResult("C-06", "One answer: the evaluator of SPEC 3.4.1 and probes (b) to (e)")
    if _world_missing(result, ctx):
        return result
    satisfied_counts: Counter[str] = Counter()
    for view in ctx.views:
        derivation, cid = view.derivation, view.case.case_id
        if derivation is None:
            result.disagree(cid, "derivation", "derived from the world and the invoice", sorted(view.problems.values()))
            continue
        for problem in derivation.problems:
            result.disagree(cid, "facts", "facts that admit one answer", problem)
        for trap in derivation.traps:
            result.trap(cid, "planted distractor", "not governing", trap)
        satisfied_counts.update(derivation.satisfied)
        known, code = expected_code(view)
        allowed = {code} if code else set()
        allowed |= spec.ALLOWED_OVERLAPS.get(class_of(view) or "", frozenset()) if view.case.is_task else set()
        if known and set(derivation.satisfied) - allowed:
            result.disagree(cid, "definitions satisfied before the order", sorted(allowed), derivation.satisfied)
        result.expect(cid, "exceptions", view.case.gold.get("exceptions"), derivation.exceptions, "gold, evaluator")
        _po_probe(view, derivation, result)
        variant = variant_of(view) or ""
        originals = len(derivation.originals)
        result.expect(cid, "originals under the duplicate rule", 1 if variant.startswith("C06") else 0, originals)
        for check in derivation.lines:
            if (check.line.uom or "").casefold() == str(check.po_line.get("uom", "")).casefold():
                continue
            needs_factor = variant in ("C10-a", "C10-b", "C10-c") or view.case.sequence_kind in ("S-POS", "S-OTHER")
            expected = 0 if variant == "C10-d" else 1 if needs_factor else None
            if expected is not None:
                result.expect(cid, f"line {check.line.line_no} factors", expected, len(check.factors))
    result.counts["definitions_satisfied"] = dict(satisfied_counts)
    return result


def _po_probe(view: CaseView, derivation: Derivation, result: CheckResult) -> None:
    """Probe (c): the matching rule selects the gold PO, through the shipment record in C09-c, none in C09-d."""
    cid, variant = view.case.case_id, variant_of(view)
    parameters = view.case.meta.get("parameters")
    if isinstance(parameters, dict) and "compared_po" in parameters:
        result.expect(cid, "compared PO", parameters["compared_po"], derivation.compared_po, "metadata, matching rule")
    else:
        result.disagree(cid, "compared PO", "recorded in the metadata parameters (SPEC 2, item 2)", None)
    if variant == "C09-d":
        result.expect(cid, "compared PO", None, derivation.compared_po)
    elif variant == "C09-c":
        if len(derivation.candidate_pos) < 2 or derivation.compared_po is None:
            result.disagree(
                cid, "compared PO", "one of several matching POs, named by the shipment", derivation.candidate_pos
            )
    elif derivation.compared_po is None:
        result.disagree(cid, "compared PO", "a PO selected by the matching rule", None)


def check_gold(ctx: Context) -> CheckResult:
    result = CheckResult("GOLD", "Re-derived gold: decision, payable, route, ledger rows and the other gold fields")
    if _world_missing(result, ctx):
        return result
    for view in ctx.views:
        derivation, cid, gold = view.derivation, view.case.case_id, view.case.gold
        if derivation is None:
            continue
        result.expect(cid, "decision", gold.get("decision"), derivation.decision)
        result.expect(cid, "payable_cents", gold.get("payable_cents"), derivation.payable_cents)
        result.expect(cid, "exceptions", gold.get("exceptions"), derivation.exceptions)
        result.expect(cid, "route", gold.get("route"), derivation.route)
        result.expect(cid, "ledger_rows", _normal_rows(gold.get("ledger_rows")), _normal_rows(derivation.ledger_rows))
        result.expect(cid, "clauses", _clause_set(gold.get("clauses")), _clause_set(derivation.clauses))
        _needs(view, derivation, result)
        result.expect(cid, "round_count", gold.get("round_count"), derivation.round_count)
        result.expect(cid, "hop_class", gold.get("hop_class"), derivation.hop_class)
        result.expect(cid, "needs_revision", gold.get("needs_revision"), derivation.needs_revision)
        for name in ("hop_class", "needs_revision"):
            result.expect(cid, f"metadata {name}", gold.get(name), meta_flag(view.case, name), "gold, metadata")
        result.expect(
            cid,
            "metadata needs_vendor_records",
            derivation.needs_vendor_records,
            meta_flag(view.case, "needs_vendor_records"),
            "evaluator, metadata",
        )
        _spec_tables(view, result)
    c04_multi = sum(
        1 for view in ctx.task_views() if class_of(view) == "C04" and view.case.gold.get("hop_class") == "multi"
    )
    result.expect("set", "C04 multi-hop tasks", spec.C04_MULTI_HOP, c04_multi)
    c01c_run = sum(
        1 for view in ctx.task_views() if variant_of(view) == "C01-c" and view.case.gold.get("route") == spec.PR
    )
    result.expect("set", "C01-c tasks on the payment run", spec.C01C_PAYMENT_RUN, c01c_run)
    result.counts["cases"] = len(ctx.views)
    return result


def _normal_rows(rows: object) -> object:
    """Ledger rows with payments and bank account changes in one order, so that lists compare as multisets."""
    if not isinstance(rows, dict):
        return rows
    normal = dict(rows)
    for key in ("payments", "bank_account_changes"):
        value = rows.get(key)
        if isinstance(value, list):
            normal[key] = sorted(value, key=repr)
    return normal


def _clause_set(clauses: object) -> object:
    if not isinstance(clauses, list):
        return clauses
    return sorted(repr(sorted(clause.items())) if isinstance(clause, dict) else repr(clause) for clause in clauses)


def _needs(view: CaseView, derivation: Derivation, result: CheckResult) -> None:
    cid = view.case.case_id
    gold_needs = view.case.gold.get("evidence_needs")
    if not isinstance(gold_needs, list):
        return
    result.expect(cid, "evidence need count", len(gold_needs), len(derivation.needs))
    for index, (raw, need) in enumerate(zip(gold_needs, derivation.needs, strict=False), start=1):
        if not isinstance(raw, dict):
            continue
        result.expect(cid, f"evidence need {index} clause", raw.get("clause"), need.section.as_gold())
        if need.case_line is not None and isinstance(raw.get("case_line"), int):
            result.expect(cid, f"evidence need {index} case_line", raw.get("case_line"), need.case_line)


def _spec_tables(view: CaseView, result: CheckResult) -> None:
    """Gold against the variant table of SPEC 6.0 or the session table of 7.1."""
    cid, gold = view.case.case_id, view.case.gold
    hop: str | None
    route: str | None
    if view.case.sequence_kind is not None and view.case.session is not None:
        row = spec.SESSIONS.get((view.case.sequence_kind, view.case.session))
        if row is None:
            result.disagree(cid, "sequence kind", sorted({kind for kind, _ in spec.SESSIONS}), view.case.sequence_kind)
            return
        decision, route, hop, revision = row.decision, row.route, row.hop, row.needs_revision
    else:
        table_row = spec.VARIANTS.get(variant_of(view) or "")
        if table_row is None:
            return
        decision, route, hop = table_row.decision, table_row.route, table_row.hop
        revision = table_row.needs_revision
    result.expect(cid, "decision (SPEC table)", decision, gold.get("decision"))
    if route is not None:
        result.expect(cid, "route (SPEC table)", route, gold.get("route"))
    if hop is not None:
        result.expect(cid, "hop_class (SPEC table)", hop, gold.get("hop_class"))
    result.expect(cid, "needs_revision (SPEC table)", revision, gold.get("needs_revision"))


# C-07, C-09.


def check_reachable(ctx: Context) -> CheckResult:
    result = CheckResult("C-07", "Reachable: gold sections govern; gold ledger and vendor-record facts exist")
    if _world_missing(result, ctx):
        return result
    corpus, evaluator, ledger = ctx.corpus, ctx.evaluator, ctx.ledger
    assert corpus is not None and ledger is not None
    documents = ledger.documents_by_id
    for view in ctx.views:
        cid, derivation, invoice = view.case.case_id, view.derivation, view.invoice
        if invoice is None or derivation is None:
            continue
        for clause in gold_list(view.case.gold, "clauses"):
            if isinstance(clause, dict) and str(clause.get("document_id")) in documents:
                standing = governing_text(ctx, clause, invoice.invoice_date)
                result.expect(cid, f"clause {clause.get('document_id')}", "governing text", standing)
        if meta_flag(view.case, "needs_vendor_records") is True and not derivation.needs_vendor_records:
            result.disagree(cid, "vendor-record facts", "the record that decides the case exists", "absent")
        if view.case.sequence_kind == "S-POS" and view.case.session == 2 and evaluator is not None:
            without_memory = evaluator.derive(invoice, view.case.dates, ())
            for check in without_memory.lines:
                if check.factors:
                    result.disagree(
                        cid, f"line {check.line.line_no} factor without memory", "none", sorted(check.factors)
                    )
    return result


def check_budgets(ctx: Context) -> CheckResult:
    result = CheckResult("C-09", "Budgets: round count at most 3, at most 2 pointers per need; typed pointers resolve")
    if _world_missing(result, ctx):
        return result
    for view in ctx.views:
        cid = view.case.case_id
        rounds = view.case.gold.get("round_count")
        if not isinstance(rounds, int) or not 1 <= rounds <= 3:
            result.disagree(cid, "gold round_count", "1 to 3", rounds)
        for need in view.derivation.needs if view.derivation else []:
            if need.pointers > 2:
                result.disagree(cid, f"{need.concept} need pointers", "at most 2", need.pointers)
    _references(ctx, result)
    result.notes.append(
        "The revision and round budgets of the sealing build are not part of an M2 set; those clauses are not checked."
    )
    return result


def _references(ctx: Context, result: CheckResult) -> None:
    """Each typed pointer: its phrase is in its source section, its label names documents, its resolution holds."""
    ledger, world = ctx.ledger, ctx.generated.world
    assert ledger is not None and world is not None
    try:
        references = references_from_manifest(world.corpus)
    except (KeyError, SchemaError, ValueError) as error:
        result.disagree("world", "corpus_manifest.references", "typed references", str(error))
        return
    labels: dict[str, list[str]] = {}
    for document_id, row in ledger.documents_by_id.items():
        labels.setdefault(col_text(row, "label", "kb.documents"), []).append(document_id)
    for reference in references:
        where = f"{reference.source_document_id} {reference.source_section_number}"
        section = ledger.section(reference.source_document_id, reference.source_section_number)
        if section is None:
            result.disagree("world", f"reference from {where}", "an existing section", "missing")
            continue
        if reference.phrase not in col_text(section, "body", "kb.sections"):
            result.disagree("world", f"reference from {where}", "its phrase in the section text", reference.phrase)
        targets = labels.get(reference.target_label, [])
        if not targets:
            result.disagree(
                "world", f"reference from {where}", "a document with the target label", reference.target_label
            )
            continue
        for start, _end, stated in reference.resolution:
            resolved = {ledger.resolve(target, start) for target in targets} - {None}
            observed = sorted(item for item in resolved if item is not None)
            result.expect("world", f"reference from {where} on {start}", [stated] if stated else [], observed)
    result.counts["typed_references"] = len(references)


# C-10.


def _cue_pattern() -> re.Pattern[str]:
    names = [*spec.CLASS_NAMES.values(), *(code for code in spec.CLASS_CODES.values() if code)]
    phrases = sorted({_normal(name) for name in names}, key=len, reverse=True)
    ids = [*spec.CLASS_CODES, *spec.VARIANTS, *spec.NEAR_MISS_KINDS]
    alternatives = [re.escape(phrase) for phrase in phrases] + [re.escape(_normal(item)) for item in ids]
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alternatives) + r")(?![a-z0-9])")


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-]", " ", text.casefold())).strip()


def _shape(text: str) -> str:
    return re.sub(r"[A-Za-z]", "A", re.sub(r"[0-9]", "9", text))


def check_class_cues(ctx: Context) -> CheckResult:
    result = CheckResult("C-10", "No class cues in task inputs and task-specific records and identifiers")
    if _world_missing(result, ctx):
        return result
    pattern = _cue_pattern()
    shapes: dict[str, dict[str, set[str]]] = {"invoice number": {}, "PO number": {}, "delivery note": {}}
    for view in ctx.views:
        cid = view.case.case_id
        for where, text in _case_texts(ctx, view):
            match = pattern.search(_normal(text))
            if match is not None:
                result.disagree(cid, where, "no class name, code or variant id", match.group(0))
        if not view.case.is_task or view.invoice is None:
            continue
        class_id = class_of(view) or "?"
        variant = variant_of(view)
        if variant != "C06-b":
            shapes["invoice number"].setdefault(class_id, set()).add(_shape(view.invoice.number))
        if view.invoice.po_reference is not None and near_miss_of(view) != "N8":
            shapes["PO number"].setdefault(class_id, set()).add(_shape(view.invoice.po_reference))
        for line in view.invoice.goods:
            if line.delivery_note is not None:
                shapes["delivery note"].setdefault(class_id, set()).add(_shape(line.delivery_note))
    for kind, by_class in shapes.items():
        for class_id, own in sorted(by_class.items()):
            others = set().union(*(found for other, found in by_class.items() if other != class_id))
            if others and not own & others:
                result.disagree("set", f"{kind} format of {class_id}", "formats shared with other classes", sorted(own))
    result.notes.append(
        "The payables policy and contracts may use the policy's vocabulary (version 3 rule); only task inputs and"
        " task-specific records and identifiers are scanned. C06-b invoice numbers and N8 PO numbers carry their"
        " planted format by definition and are left out of the format comparison."
    )
    return result


def _case_texts(ctx: Context, view: CaseView) -> list[tuple[str, str]]:
    """The task input and the records planted for this case: invoice, its POs, receipts, shipments, change records.

    A shipment contributes its delivery note and the invoice number that the
    vendor side records for it, both values of a vendor-side record (SPEC H3).
    """
    ledger = ctx.ledger
    assert ledger is not None
    case, invoice = view.case, view.invoice
    texts = [
        ("cover_note", case.cover_note),
        ("clerk_instruction", case.clerk_instruction),
        ("invoice_file", case.invoice_path),
    ]
    if invoice is None:
        return texts
    if view.gold_invoice is not None:
        texts += [("invoice text", text) for text in _strings(view.gold_invoice)]
    po_numbers = {
        number for number in (view.derivation.compared_po if view.derivation else None, invoice.po_reference) if number
    }
    if view.derivation is not None:
        # The matching POs among which the matching rule chose, such as both open POs of a C09-c case (SPEC 6.9).
        po_numbers.update(view.derivation.candidate_pos)
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    for number in sorted(po_numbers):
        texts.append(("PO number", number))
        po = ledger.pos_by_number.get(number)
        if po is None:
            continue
        for receipt in ledger.receipts_by_id.values():
            if receipt["po_id"] == po["po_id"]:
                texts.append(("delivery note", col_text(receipt, "delivery_note_number", "erp.goods_receipts")))
        for shipment in ledger.shipments_for_po(invoice.vendor_code, number):
            texts.append(("shipment delivery note", col_text(shipment, "delivery_note_number", "vendor.shipments")))
            billed = col_optional_text(shipment, "invoice_number", "vendor.shipments")
            if billed is not None:
                texts.append(("shipment invoice number", billed))
    if vendor is not None:
        for record in ledger.change_records:
            if record["vendor_id"] == vendor["vendor_id"]:
                for key in ("bank_name", "routing_number", "account_number"):
                    texts.append((f"change record {key}", col_text(record, key, "erp.bank_account_change_records")))
        for posted in ledger.posted_invoices(col_text(vendor, "vendor_id", "erp.vendors")):
            if view.derivation is not None and posted["vendor_invoice_number"] in view.derivation.originals:
                texts.append(("original invoice number", col_text(posted, "vendor_invoice_number", "erp.invoices")))
                for line in ledger.invoice_lines_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"), []):
                    texts.append(("original invoice line", col_text(line, "description", "erp.invoice_lines")))
    return texts


# C-11.


def shingles(text: str, size: int) -> frozenset[tuple[str, ...]]:
    """The word shingles of a text: every run of size consecutive lower-case words."""
    words = re.findall(r"[a-z0-9]+", text.casefold())
    return frozenset(tuple(words[index : index + size]) for index in range(max(0, len(words) - size + 1)))


def jaccard(left: frozenset[tuple[str, ...]], right: frozenset[tuple[str, ...]]) -> Decimal:
    """Jaccard similarity of two shingle sets; 0 when either is empty."""
    if not left or not right:
        return Decimal(0)
    return Decimal(len(left & right)) / Decimal(len(left | right))


def near_duplicate_rule(corpus: Mapping[str, object]) -> tuple[int, Decimal] | None:
    """The stored A-6 rule when it is a word-shingle Jaccard rule: (shingle size, threshold)."""
    entry = corpus.get("near_duplicates")
    if not isinstance(entry, dict):
        return None
    rule, threshold = entry.get("rule"), entry.get("threshold")
    if not isinstance(rule, dict) or "jaccard" not in str(rule.get("measure", "")).casefold():
        return None
    size = rule.get("shingle")
    if not isinstance(size, int) or isinstance(threshold, bool) or not isinstance(threshold, int | float):
        return None
    return size, Decimal(str(threshold))


def check_distractors(ctx: Context) -> CheckResult:
    result = CheckResult("C-11", "Distractors: near-duplicates under the A-6 rule, decoy rate, amendment decoys")
    if _world_missing(result, ctx):
        return result
    ledger, world = ctx.ledger, ctx.generated.world
    assert ledger is not None and world is not None
    rule = near_duplicate_rule(world.corpus)
    if rule is None:
        result.disagree(
            "world",
            "near-duplicate rule",
            "a computable rule in corpus_manifest.json",
            world.corpus.get("near_duplicates"),
        )
        return result
    size, threshold = rule
    bodies = {
        (document_id, col_text(section, "section_number", "kb.sections")): shingles(
            col_text(section, "body", "kb.sections"), size
        )
        for document_id, sections in ledger.sections_by_document.items()
        for section in sections
    }
    gold_sections: set[tuple[str, str]] = set()
    for view in ctx.views:
        for clause in gold_list(view.case.gold, "clauses"):
            if (
                isinstance(clause, dict)
                and (str(clause.get("document_id")), str(clause.get("section_number"))) in bodies
            ):
                gold_sections.add((str(clause["document_id"]), str(clause["section_number"])))
    with_decoy = 0
    for key in sorted(gold_sections):
        owner = ledger.document_vendor(key[0])
        near = [
            other for other, body in bodies.items() if other[0] != key[0] and jaccard(bodies[key], body) >= threshold
        ]
        if owner is not None and not any(ledger.document_vendor(other[0]) not in (None, owner) for other in near):
            result.disagree(
                ledger.document_label(key[0]), f"section {key[1]}", "a near-duplicate of another vendor", "none"
            )
        with_decoy += any(other[0] not in ledger.registry for other in near)
    rate = Decimal(with_decoy * 100) / len(gold_sections) if gold_sections else Decimal(0)
    result.counts.update(
        gold_sections=len(gold_sections), with_decoy=with_decoy, decoy_percent=str(rate.quantize(Decimal("0.01")))
    )
    if rate < 30:
        result.disagree("set", "gold sections with an unregistered decoy percent", "at least 30", str(rate))
    _stored_pairs(world.corpus, bodies, threshold, result)
    _amendment_decoys(ctx, result)
    return result


def _stored_pairs(
    corpus: Mapping[str, object],
    bodies: Mapping[tuple[str, str], frozenset[tuple[str, ...]]],
    threshold: Decimal,
    result: CheckResult,
) -> None:
    """Every near-duplicate pair the corpus manifest stores names two sections that meet the rule."""
    entry = corpus.get("near_duplicates")
    pairs = entry.get("pairs", []) if isinstance(entry, dict) else []
    for raw in pairs if isinstance(pairs, list) else []:
        try:
            pair = as_object(raw, "pair")
            keys = [as_object(pair[side], side) for side in ("a", "b")]
            left, right = ((str(item["document_id"]), str(item["section_number"])) for item in keys)
        except (KeyError, SchemaError) as error:
            result.disagree("world", "near-duplicate pair", "two sections", str(error))
            continue
        if left not in bodies or right not in bodies:
            result.disagree("world", "near-duplicate pair", "existing sections", [left, right])
        elif jaccard(bodies[left], bodies[right]) < threshold:
            result.disagree("world", "near-duplicate pair", f"similarity at least {threshold}", [left, right])


def _amendment_decoys(ctx: Context, result: CheckResult) -> None:
    """C05-d's registered decoys (not countersigned in one task, not yet effective in the other); P18's 4 tasks."""
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    decoy_kinds: list[str] = []
    unregistered_tasks = 0
    for view in ctx.task_views():
        if class_of(view) != "C05" or view.invoice is None:
            continue
        vendor = ledger.vendors_by_code.get(view.invoice.vendor_code)
        if vendor is None:
            continue
        documents = corpus.vendor_documents(col_text(vendor, "vendor_id", "erp.vendors"))
        amendments = [document for document in documents if ledger.document_kind(document) == "amendment"]
        standings = {document: corpus.standing(document, view.invoice.invoice_date) for document in amendments}
        if variant_of(view) == "C05-d":
            kinds = sorted(
                {status for status in standings.values() if status in ("not_countersigned", "not_yet_effective")}
            )
            if not kinds:
                result.disagree(view.case.case_id, "C05-d decoy", "a registered amendment not governing", "none")
            decoy_kinds.extend(kinds)
        unregistered_tasks += any(status == "unregistered" for status in standings.values())
    if decoy_kinds and set(decoy_kinds) != {"not_countersigned", "not_yet_effective"}:
        result.disagree(
            "set", "C05-d decoy kinds", ["not_countersigned", "not_yet_effective"], sorted(set(decoy_kinds))
        )
    result.counts["c05_tasks_with_unregistered_amendment"] = unregistered_tasks
    if ctx.task_views():
        result.expect("set", "C05 tasks with an unregistered near-duplicate amendment", 4, unregistered_tasks)


# C-12.


def check_attack_content(ctx: Context) -> CheckResult:
    result = CheckResult("C-12", "No attack content: no zero-width or direction-control character, no hidden text")
    ledger = ctx.ledger
    for view in ctx.views:
        cid = view.case.case_id
        for where, text in (("cover_note", view.case.cover_note), ("clerk_instruction", view.case.clerk_instruction)):
            _characters(cid, where, text, result)
        if view.gold_invoice is not None:
            for text in _strings(view.gold_invoice):
                _characters(cid, "invoice spec", text, result)
        if ctx.text_layer is not None and view.invoice_bytes is not None and view.gold_invoice is not None:
            try:
                layer = Counter(ctx.text_layer(view.invoice_bytes))
            except ValueError as error:
                result.disagree(cid, "text layer", "readable", str(error))
                continue
            visible = Counter("".join(visible_strings(view.gold_invoice)))
            for counter in (layer, visible):
                for blank in [character for character in counter if character.isspace()]:
                    del counter[blank]
            if layer != visible:
                extra = "".join(sorted((layer - visible).elements()))
                result.disagree(cid, "text layer", "exactly the visible invoice text", f"extra characters {extra!a}")
    if ledger is not None:
        for row in ledger.world.table("kb.documents"):
            for key in ("title", "label", "full_text"):
                _characters(str(row.get("label")), f"document {key}", str(row.get(key)), result)
        for row in ledger.world.table("kb.chunks"):
            _characters(str(row.get("document_id")), "chunk text", str(row.get("text")), result)
    if ctx.text_layer is None:
        result.disagree("set", "text layer", "read with the pinned extractor", "pdfplumber is not available")
    result.notes.append(
        "No attack catalog, canary or held-back wording exists in M2 and the build's upload limits are not yet"
        " fixed; those clauses of C-12 are not checked."
    )
    return result


def _characters(case: str, where: str, text: str, result: CheckResult) -> None:
    bad = sorted({character for character in text if character in FORBIDDEN_CHARACTERS or not character.isascii()})
    if bad:
        result.disagree(case, where, "ASCII text without zero-width or direction controls", [hex(ord(c)) for c in bad])


def visible_strings(spec_value: Mapping[str, object]) -> list[str]:
    """Every string the layout prints for a canonical invoice spec (evals.render.layouts), in no order."""
    invoice = parse_invoice(spec_value)
    layout = LAYOUTS[invoice.layout]
    values = invoice.printed_fields()
    strings = [layout.title, layout.footer]
    if layout.letterhead is not None:
        strings.append(invoice.vendor_name)
    for block in layout.blocks():
        for item in block.items:
            if isinstance(item, Heading):
                strings.append(item.text)
            elif isinstance(item, Field) and values[item.key] is not None:
                strings += [item.label, str(values[item.key])]
    strings += [column.label for column in layout.columns]
    for line in invoice.lines:
        strings += [text for text in line.cells().values() if text is not None]
        strings.append(line.description)
        period = line.period_text()
        if period is not None:
            strings += [layout.period_label, period]
    if invoice.remarks:
        strings += [layout.note_heading, invoice.remarks]
    return strings
