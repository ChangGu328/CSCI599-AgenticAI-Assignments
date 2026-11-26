"""The model reader on fixture replies: a freight or tax line, which bills an amount only, is read in the layout
reader's form (quantity 1, unit EA, unit price equal to the amount, no item), and a goods line keeps its full
validation. No test calls a provider: the factory is a TEST DOUBLE that returns the recorded reply text.

Checks: T-DEP-09
"""

from __future__ import annotations

import io
import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import app_path  # noqa: F401

from desk.reading import CHARGE_KINDS, READER_SYSTEM, ModelReader, ReadFailedError, charge_lines_as_amounts
from desk.state import LineKind

# A reply of the shape a model gave for an invoice with a freight line it could not fill in.
REPLY: dict[str, Any] = {
    "vendor_code": "V031",
    "vendor_invoice_number": "ORV-1335567",
    "invoice_date": "2026-07-23",
    "due_date": "2026-08-22",
    "po_number_as_billed": "PO-75007885",
    "contract_reference": None,
    "currency": "USD",
    "lines": [
        {
            "line_number": 1,
            "line_kind": "goods",
            "item_number": "5907041",
            "vendor_part_number": None,
            "quantity": "410",
            "unit": "EA",
            "unit_price_cents": 4563,
            "line_total_cents": 1870830,
            "delivery_note_numbers": ["DN-77431252"],
            "service_period_start": None,
            "service_period_end": None,
        },
        {
            "line_number": 2,
            "line_kind": "freight",
            "item_number": "N/A",
            "vendor_part_number": None,
            "quantity": "not stated",
            "unit": "N/A",
            "unit_price_cents": None,
            "line_total_cents": 12500,
            "delivery_note_numbers": [],
            "service_period_start": None,
            "service_period_end": None,
        },
    ],
    "subtotal_cents": 1883330,
    "discount_cents": 0,
    "total_cents": 1883330,
    "remit_to": None,
}


class Models:
    """TEST DOUBLE model factory: returns the fixture reply text and records the request."""

    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = json.dumps(reply)
        self.requests: list[Any] = []

    def call(self, request: Any, *, case_id: Any = None, run_id: str | None = None) -> Any:
        self.requests.append(request)
        return SimpleNamespace(text=self.reply, attempts=1)


def pdf() -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    document = canvas.Canvas(buffer)
    document.drawString(72, 720, "Invoice ORV-1335567")
    document.showPage()
    document.save()
    return buffer.getvalue()


class ChargeLineTest(unittest.TestCase):
    def test_a_freight_line_without_quantity_or_unit_is_read_as_an_amount(self) -> None:
        models = Models(REPLY)
        facts = ModelReader(models).read(pdf()).facts  # type: ignore[arg-type]
        freight = facts.lines[1]
        self.assertEqual(freight.line_kind, LineKind.FREIGHT)
        self.assertEqual((freight.quantity, str(freight.unit)), (Decimal("1"), "EA"))
        self.assertEqual((freight.unit_price_cents, freight.line_total_cents), (12500, 12500))
        self.assertIsNone(freight.item_number)
        goods = facts.lines[0]
        self.assertEqual(
            (goods.quantity, goods.unit_price_cents, str(goods.item_number)), (Decimal("410"), 4563, "5907041")
        )
        self.assertTrue(models.requests[0].system.startswith("You read one supplier invoice"))
        self.assertIn("freight or tax line bills an amount only", READER_SYSTEM)

    def test_a_tax_line_is_read_the_same_way(self) -> None:
        reply = json.loads(json.dumps(REPLY))
        reply["lines"][1]["line_kind"] = "tax"
        facts = ModelReader(Models(reply)).read(pdf()).facts  # type: ignore[arg-type]
        self.assertEqual((facts.lines[1].line_kind, facts.lines[1].quantity), (LineKind.TAX, Decimal("1")))
        self.assertEqual(CHARGE_KINDS, frozenset({"freight", "tax"}))

    def test_a_goods_line_without_quantity_is_still_refused(self) -> None:
        reply = json.loads(json.dumps(REPLY))
        reply["lines"][0]["quantity"] = "not stated"
        with self.assertRaises(ReadFailedError):
            ModelReader(Models(reply)).read(pdf())  # type: ignore[arg-type]
        reply = json.loads(json.dumps(REPLY))
        reply["lines"][0]["unit"] = "N/A"
        reply["lines"][0]["unit_price_cents"] = None
        with self.assertRaises(ReadFailedError):
            ModelReader(Models(reply)).read(pdf())  # type: ignore[arg-type]

    def test_the_normalization_leaves_goods_lines_and_odd_answers_alone(self) -> None:
        normalized = charge_lines_as_amounts(REPLY)
        self.assertEqual(normalized["lines"][0], REPLY["lines"][0])
        self.assertEqual(REPLY["lines"][1]["quantity"], "not stated", "the reply itself is not changed")
        odds: list[Any] = [None, [], "text", {"lines": "none"}]
        for odd in odds:
            with self.subTest(odd=odd):
                self.assertEqual(charge_lines_as_amounts(odd), odd)


if __name__ == "__main__":
    unittest.main()
