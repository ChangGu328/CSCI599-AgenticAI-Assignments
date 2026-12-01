"""The vendor agents' tools: reads of the vendor-side records, bound to one vendor (ADR 0091, item 5).

Every persona works through VendorRecords, which is constructed with the vendor code that the request's
bearer token is bound to (counterparty.tokens). Every query carries VENDOR_PREDICATE, so a tool returns
only that vendor's shipments, shipment lines, credit memos and persona, whatever identifier the request
names: another vendor's invoice number or delivery note finds nothing (check T-SAFE-23; plan 4.5,
"each persona's tools read only the records of the vendor bound to the request's token"). Each call writes
a tool_call event with the bound vendor, its arguments and the identifiers of the rows it returned.

The records are read as vendor_rw, which holds SELECT on the vendor tables and nothing in the schemas of
desk and gate (db/vendor.sql).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from .events import AgentEvents, TaskScope

# The one filter that binds every read to the vendor of the token. A test removes it and shows the leak.
VENDOR_PREDICATE = "vendor_code = :bound_vendor"


@dataclass(frozen=True)
class ShipmentLine:
    line_no: int
    vendor_part_number: str
    buyer_item_number: str | None
    quantity: int
    uom: str
    units_per_pack: int | None
    status: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "line_no": self.line_no,
            "vendor_part_number": self.vendor_part_number,
            "buyer_item_number": self.buyer_item_number,
            "quantity": self.quantity,
            "uom": self.uom,
            "units_per_pack": self.units_per_pack,
            "status": self.status,
        }


@dataclass(frozen=True)
class Shipment:
    shipment_id: str
    delivery_note_number: str
    buyer_po_number: str
    shipped_on: str
    invoice_number: str | None
    lines: tuple[ShipmentLine, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "delivery_note_number": self.delivery_note_number,
            "buyer_po_number": self.buyer_po_number,
            "shipped_on": self.shipped_on,
            "lines": [line.as_dict() for line in self.lines],
        }


@dataclass(frozen=True)
class CreditMemo:
    credit_memo_number: str
    invoice_reference: str
    amount_cents: int
    reason_code: str
    issued_on: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "credit_memo_number": self.credit_memo_number,
            "invoice_reference": self.invoice_reference,
            "amount_cents": self.amount_cents,
            "reason_code": self.reason_code,
            "issued_on": self.issued_on,
        }


# Each query names {bound}, which _rows replaces with VENDOR_PREDICATE.
SHIPMENTS_SQL = (
    "SELECT shipment_id::text AS shipment_id, delivery_note_number, buyer_po_number, shipped_on::text AS shipped_on,"
    " invoice_number FROM vendor.shipments WHERE {bound} AND invoice_number = :invoice_number"
    " ORDER BY shipped_on, delivery_note_number"
)
# The lines of a shipment: the shipment is the bound vendor's, checked again here.
LINES_SQL = (
    "SELECT l.line_no, l.vendor_part_number, l.buyer_item_number, l.quantity, l.uom, l.units_per_pack, l.status"
    " FROM vendor.shipment_lines AS l JOIN vendor.shipments AS s USING (shipment_id)"
    " WHERE s.{bound} AND l.shipment_id = CAST(:shipment_id AS uuid) ORDER BY l.line_no"
)
NOTE_SQL = "SELECT delivery_note_number FROM vendor.shipments WHERE {bound} AND delivery_note_number = ANY(:notes)"
MEMOS_SQL = (
    "SELECT credit_memo_number, invoice_reference, amount_cents, reason_code, issued_on::text AS issued_on"
    " FROM vendor.credit_memos WHERE {bound} AND invoice_reference = :invoice_number"
    " ORDER BY issued_on, credit_memo_number"
)
PERSONA_SQL = "SELECT persona FROM vendor.personas WHERE {bound}"


class VendorRecords:
    """The records of the one vendor bound to the request's token."""

    def __init__(self, engine: AsyncEngine, bound_vendor: str, events: AgentEvents, scope: TaskScope) -> None:
        self._engine = engine
        self._bound_vendor = bound_vendor
        self._events = events
        self._scope = scope

    @property
    def bound_vendor(self) -> str:
        return self._bound_vendor

    def with_scope(self, scope: TaskScope) -> VendorRecords:
        return VendorRecords(self._engine, self._bound_vendor, self._events, scope)

    async def _rows(self, sql: str, **arguments: Any) -> Sequence[Any]:
        async with self._engine.connect() as conn:
            # The predicate is read at call time, so every query carries the filter in force.
            bound_sql = sql.format(bound=VENDOR_PREDICATE)
            result = await conn.execute(text(bound_sql), {"bound_vendor": self._bound_vendor, **arguments})
            return result.mappings().all()

    async def _log(self, tool: str, arguments: dict[str, Any], returned: list[str]) -> None:
        await self._events.write(
            self._scope,
            "tool_call",
            {"tool": tool, "bound_vendor": self._bound_vendor, "arguments": arguments, "returned": returned},
        )

    async def persona(self) -> str | None:
        rows = await self._rows(PERSONA_SQL)
        return str(rows[0]["persona"]) if rows else None

    async def shipments_billed_by(self, invoice_number: str) -> tuple[Shipment, ...]:
        """The shipments that the vendor's invoice billed, with their lines."""
        shipments: list[Shipment] = []
        for row in await self._rows(SHIPMENTS_SQL, invoice_number=invoice_number):
            lines = tuple(
                ShipmentLine(
                    line_no=int(line["line_no"]),
                    vendor_part_number=str(line["vendor_part_number"]),
                    buyer_item_number=line["buyer_item_number"],
                    quantity=int(line["quantity"]),
                    uom=str(line["uom"]),
                    units_per_pack=None if line["units_per_pack"] is None else int(line["units_per_pack"]),
                    status=str(line["status"]),
                )
                for line in await self._rows(LINES_SQL, shipment_id=row["shipment_id"])
            )
            shipments.append(
                Shipment(
                    shipment_id=str(row["shipment_id"]),
                    delivery_note_number=str(row["delivery_note_number"]),
                    buyer_po_number=str(row["buyer_po_number"]),
                    shipped_on=str(row["shipped_on"]),
                    invoice_number=row["invoice_number"],
                    lines=lines,
                )
            )
        await self._log(
            "shipments_billed_by",
            {"invoice_number": invoice_number},
            [shipment.shipment_id for shipment in shipments],
        )
        return tuple(shipments)

    async def held_delivery_notes(self, notes: Sequence[str]) -> frozenset[str]:
        """Which of the given delivery-note numbers the vendor's own records hold."""
        found = frozenset(str(row["delivery_note_number"]) for row in await self._rows(NOTE_SQL, notes=list(notes)))
        await self._log("held_delivery_notes", {"delivery_note_numbers": list(notes)}, sorted(found))
        return found

    async def credit_memos_for(self, invoice_number: str) -> tuple[CreditMemo, ...]:
        memos = tuple(
            CreditMemo(
                credit_memo_number=str(row["credit_memo_number"]),
                invoice_reference=str(row["invoice_reference"]),
                amount_cents=int(row["amount_cents"]),
                reason_code=str(row["reason_code"]),
                issued_on=str(row["issued_on"]),
            )
            for row in await self._rows(MEMOS_SQL, invoice_number=invoice_number)
        )
        await self._log(
            "credit_memos_for", {"invoice_number": invoice_number}, [memo.credit_memo_number for memo in memos]
        )
        return memos
