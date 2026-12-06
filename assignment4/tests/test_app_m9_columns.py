"""The catalog-checked repair of shifted identifier columns (desk.columns, ADR 0130).

On the merged build (T-GATE-97, row T-A2A-01) the live reader read dev-027 and dev-115, two layout C invoices whose
delivery-note column is empty, with the part number in the delivery notes and the item number in the part number.
desk then found no order that covers the lines and asked the vendor the wrong question. These tests take the
reader's recorded output for dev-027 literally, and every development invoice as the layout extractor reads it:
the repair puts the recorded misread back to the printed truth, leaves every true read unchanged, puts back the
same shift on every development invoice that prints both identifiers, and changes no printed value, so that the
grounding check of the upload holds after it exactly as before.

Checks: T-GATE-97
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any, ClassVar

import app_path  # noqa: F401

from desk import segments
from desk.columns import repair_shifted_columns
from desk.state import InvoiceFacts, InvoiceLine, LineKind
from desk.store import Vendor

ASSIGNMENT = Path(__file__).resolve().parent.parent
WORLD = ASSIGNMENT / "evals" / "worlds" / "dev"

# The live reader's output for dev-027 on the merged build (run m9-merged-t-a2a-01-20261205T211250Z, case
# 257fc715), as the model_call record of node intake_reader holds it; the bank numbers were masked in the record and
# are left out here.
RECORDED_DEV_027 = {
    "vendor_code": "V013",
    "vendor_invoice_number": "INV/9262688",
    "invoice_date": "2025-12-24",
    "due_date": "2026-02-07",
    "po_number_as_billed": "PO-66039629",
    "contract_reference": None,
    "currency": "USD",
    "lines": [
        {
            "line_number": 1,
            "line_kind": "goods",
            "item_number": None,
            "vendor_part_number": "4572005",
            "quantity": 1,
            "unit": "EA",
            "unit_price_cents": 2587,
            "line_total_cents": 2587,
            "delivery_note_numbers": ["YAR-24145"],
        },
        {
            "line_number": 2,
            "line_kind": "goods",
            "item_number": None,
            "vendor_part_number": "1242552",
            "quantity": 1283,
            "unit": "BX",
            "unit_price_cents": 3030,
            "line_total_cents": 3887490,
            "delivery_note_numbers": ["YAR-58145C"],
        },
        {
            "line_number": 3,
            "line_kind": "goods",
            "item_number": None,
            "vendor_part_number": "5138774",
            "quantity": 260,
            "unit": "EA",
            "unit_price_cents": 393,
            "line_total_cents": 102180,
            "delivery_note_numbers": ["YAR-26285B"],
        },
    ],
    "subtotal_cents": 3992257,
    "discount_cents": 0,
    "total_cents": 3992257,
}


def table(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (WORLD / "tables" / name).read_text().splitlines() if line.strip()]


def catalogs() -> dict[str, dict[str, str]]:
    """Each vendor code's catalog, item number to part number, from the development world's tables."""
    numbers = {row["item_id"]: row["item_number"] for row in table("erp.items.jsonl")}
    codes = {row["vendor_id"]: row["vendor_code"] for row in table("erp.vendors.jsonl")}
    found: dict[str, dict[str, str]] = {}
    for row in table("erp.vendor_items.jsonl"):
        found.setdefault(codes[row["vendor_id"]], {})[numbers[row["item_id"]]] = row["vendor_part_number"]
    return found


def printed(facts: InvoiceFacts) -> list[list[str]]:
    """The identifiers of each line, as a sorted list: the values the read took from the page."""
    return [
        sorted(
            str(value)
            for value in (line.item_number, line.vendor_part_number, *line.delivery_note_numbers)
            if value is not None
        )
        for line in facts.lines
    ]


def line(**fields: Any) -> dict[str, Any]:
    body = {
        "line_number": 1,
        "line_kind": "goods",
        "item_number": None,
        "vendor_part_number": None,
        "quantity": 1,
        "unit": "EA",
        "unit_price_cents": 100,
        "line_total_cents": 100,
        "delivery_note_numbers": [],
    }
    body.update(fields)
    return body


def facts_with(*lines: dict[str, Any]) -> InvoiceFacts:
    body = dict(RECORDED_DEV_027, lines=list(lines))
    total = sum(int(item["line_total_cents"]) for item in lines)
    body.update(subtotal_cents=total, total_cents=total)
    return InvoiceFacts.model_validate(body)


class RecordedMisreadTest(unittest.TestCase):
    def test_the_recorded_misread_of_dev_027_is_put_back_to_the_gold_identifiers(self) -> None:
        read = InvoiceFacts.model_validate(RECORDED_DEV_027)
        repaired, lines = repair_shifted_columns(read, catalogs()["V013"])
        self.assertEqual(lines, (1, 2, 3))
        gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / "dev-027.json").read_text())
        self.assertEqual(
            [(line.item_number, line.vendor_part_number, line.delivery_note_numbers) for line in repaired.lines],
            [(row["item_number"], row["vendor_part_number"], ()) for row in gold["invoice"]["lines"]],
        )
        self.assertEqual(printed(repaired), printed(read), "no printed value is added or dropped")
        unchanged = ("quantity", "unit", "unit_price_cents", "line_total_cents", "line_kind", "line_number")
        for before, after in zip(read.lines, repaired.lines, strict=True):
            self.assertEqual(
                [getattr(after, name) for name in unchanged], [getattr(before, name) for name in unchanged]
            )

    def test_intake_stores_the_repaired_facts_through_the_ledger_catalog(self) -> None:
        class Catalog:
            def vendor_catalog(self, vendor_id: Any) -> dict[str, str]:
                return catalogs()["V013"]

        read = InvoiceFacts.model_validate(RECORDED_DEV_027)
        vendor = Vendor(vendor_id="cccf3ce7-9e43-5746-b9fa-a275eccd26f0", vendor_code="V013", status="active")  # type: ignore[arg-type]
        fixed = segments.catalog_checked(Catalog(), read, vendor)  # type: ignore[arg-type]
        self.assertEqual([line.item_number for line in fixed.lines], ["4572005", "1242552", "5138774"])


class RulesTest(unittest.TestCase):
    CATALOG: ClassVar[dict[str, str]] = {"1000001": "PRT-1", "1000002": "PRT-2"}

    def repaired(self, *lines: dict[str, Any]) -> tuple[InvoiceFacts, InvoiceFacts, tuple[int, ...]]:
        read = facts_with(*lines)
        fixed, numbers = repair_shifted_columns(read, self.CATALOG)
        return read, fixed, numbers

    def test_a_line_that_names_a_catalog_item_is_left_as_read(self) -> None:
        for fields in (
            {"item_number": "1000001", "delivery_note_numbers": ["PRT-2"]},
            {"vendor_part_number": "PRT-1", "delivery_note_numbers": ["1000002"]},
        ):
            read, fixed, numbers = self.repaired(line(**fields))
            self.assertEqual((fixed, numbers), (read, ()))

    def test_a_line_that_matches_two_catalog_items_is_left_as_read(self) -> None:
        read, fixed, numbers = self.repaired(
            line(vendor_part_number="1000001", delivery_note_numbers=["PRT-1", "1000002", "PRT-2"])
        )
        self.assertEqual((fixed, numbers), (read, ()))

    def test_a_line_that_matches_no_catalog_item_is_left_as_read(self) -> None:
        read, fixed, numbers = self.repaired(line(vendor_part_number="1000001", delivery_note_numbers=["DN-9"]))
        self.assertEqual((fixed, numbers), (read, ()))

    def test_a_line_that_is_not_goods_is_left_as_read(self) -> None:
        read, fixed, numbers = self.repaired(
            line(line_kind="freight", vendor_part_number="1000001", delivery_note_numbers=["PRT-1"])
        )
        self.assertEqual((fixed, numbers), (read, ()))

    def test_a_further_identifier_stays_a_delivery_note_in_the_order_read(self) -> None:
        _, fixed, numbers = self.repaired(
            line(item_number="DN-7", vendor_part_number="1000002", delivery_note_numbers=["DN-8", "PRT-2"])
        )
        self.assertEqual(numbers, (1,))
        repaired: InvoiceLine = fixed.lines[0]
        self.assertEqual(
            (repaired.item_number, repaired.vendor_part_number, repaired.delivery_note_numbers),
            ("1000002", "PRT-2", ("DN-7", "DN-8")),
        )


class _Pdf(unittest.TestCase):
    def setUp(self) -> None:
        try:
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("pdfplumber (the app group) is not installed")


class GroundingTest(_Pdf):
    def test_the_grounding_check_holds_for_the_recorded_misread_and_for_its_repair(self) -> None:
        from desk.safety.grounding import check_grounded
        from desk.safety.upload_scan import scan_upload

        visible = scan_upload((WORLD / "invoices" / "dev-027.pdf").read_bytes()).visible_text
        read = InvoiceFacts.model_validate(RECORDED_DEV_027)
        check_grounded(read, visible)
        check_grounded(repair_shifted_columns(read, catalogs()["V013"])[0], visible)


class CommittedInvoicesTest(_Pdf):
    """Every development invoice, as the layout extractor reads it (the printed truth)."""

    def reads(self) -> list[tuple[str, InvoiceFacts, dict[str, str]]]:
        from desk.reading import facts_from_spec
        from evals.render.extract import extract_invoice

        catalog = catalogs()
        found = []
        for pdf in sorted((WORLD / "invoices").glob("dev-*.pdf")):
            facts = facts_from_spec(extract_invoice(pdf.read_bytes())).facts
            found.append((pdf.stem, facts, catalog.get(str(facts.vendor_code), {})))
        return found

    def test_no_true_read_is_changed(self) -> None:
        reads = self.reads()
        self.assertGreaterEqual(len(reads), 120)
        for name, facts, catalog in reads:
            with self.subTest(invoice=name):
                self.assertEqual(repair_shifted_columns(facts, catalog), (facts, ()))

    def test_the_shift_of_an_empty_delivery_note_column_is_put_back_on_every_invoice_that_prints_both(self) -> None:
        shifted_invoices = 0
        for name, facts, catalog in self.reads():
            lines = []
            for item in facts.lines:
                if (
                    item.line_kind == LineKind.GOODS
                    and not item.delivery_note_numbers
                    and item.item_number is not None
                    and item.vendor_part_number is not None
                ):
                    item = item.model_copy(
                        update={
                            "item_number": None,
                            "vendor_part_number": item.item_number,
                            "delivery_note_numbers": (item.vendor_part_number,),
                        }
                    )
                lines.append(item)
            misread = facts.model_copy(update={"lines": tuple(lines)})
            if misread == facts:
                continue
            shifted_invoices += 1
            with self.subTest(invoice=name):
                repaired, _ = repair_shifted_columns(misread, catalog)
                self.assertEqual(repaired, facts)
        self.assertGreaterEqual(shifted_invoices, 60, "the sweep covers most development invoices")


if __name__ == "__main__":
    unittest.main()
