"""What memory keeps of a vendor's reply, and the conversions it may propose from one (M8; ADR 0104).

VendorReplyMemory.on_reply has the shape of the hook that the vendor contact of M7 calls on every completed round,
accepted or not, before the evidence is stored. It stores each assertion and each read pack factor of the closed
reading, and each pack factor of the vendor's record that code accepted, as an unverified claim. The vendor's words
are not read here. Running it again with the same reading inserts nothing new, and another reading is kept as other
claims (a claim's id covers its content).

ReplyConversions is the ConversionSource of the proposer: the accepted pack factors of the case for a unit that one
of its invoice lines bills. The vendor's record names the billed unit only; the other unit is the item's base unit,
which is the unit of every purchase-order line of the generated worlds, and the family is the item's product group.
A read factor that code did not accept stays a claim and is never proposed.

The types of the vendor contact are named by shape (Protocol), so this module needs none of its code.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final, Protocol

from servicekit.pg import Database

from ..state import CaseState
from .claims import AssertionStatement, UnitConversionStatement, VendorStatement, claim_id, record_vendor_statement
from .proposals import ConfirmedConversion
from .vocabulary import ClaimKind

# Accepted facts of the vendor's record have one key per case, so that the claim a proposed fact rests on can be
# named again without reading claims, which desk_rw may not do.
RECORD_KEY: Final = "vendor-record"
_ITEMS_SQL: Final = "SELECT item_number, item_id, base_uom, product_group FROM erp.items WHERE item_number = ANY(%s)"


class ReadFactor(Protocol):
    @property
    def item_number(self) -> Any: ...
    @property
    def units_per_pack(self) -> int: ...


class RecordFactor(Protocol):
    @property
    def item_number(self) -> Any: ...
    @property
    def uom(self) -> Any: ...
    @property
    def units_per_pack(self) -> int | None: ...


def billed_units(state: CaseState) -> dict[str, set[str]]:
    """The units each item is billed in on the case's invoice."""
    units: dict[str, set[str]] = {}
    facts = state.get("facts")
    for line in facts.lines if facts is not None else ():
        if line.item_number is not None:
            units.setdefault(str(line.item_number), set()).add(str(line.unit))
    return units


def conversion(item: Mapping[str, Any], unit: str, factor: int) -> UnitConversionStatement | None:
    if unit.lower() == str(item["base_uom"]).lower():
        return None
    return UnitConversionStatement(
        family=str(item["product_group"]), from_uom=unit, to_uom=str(item["base_uom"]), factor=factor
    )


def _items(connection: Any, numbers: Iterable[str]) -> dict[str, Mapping[str, Any]]:
    rows = connection.execute(_ITEMS_SQL, [sorted(set(numbers))]).fetchall()
    return {str(row["item_number"]): row for row in rows}


def record_statement(item: Mapping[str, Any], factor: RecordFactor, billed: Mapping[str, set[str]]) -> Any:
    """The statement of an accepted record factor for a unit the invoice bills, or None."""
    unit = str(factor.uom)
    if factor.units_per_pack is None or unit not in billed.get(str(factor.item_number), set()):
        return None
    said = conversion(item, unit, factor.units_per_pack)
    return None if said is None else VendorStatement(key=RECORD_KEY, conversion=said)


class VendorReplyMemory:
    """Stores the claims of one completed round, as desk_rw, in one transaction."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def on_reply(self, state: CaseState, round_: Any, reply: Any) -> None:
        reading = reply.reading
        record = list(reply.accepted_facts.conversions) if reply.accepted_facts is not None else []
        read: list[ReadFactor] = list(reading.pack_factors) if reading is not None else []
        key = "reply:" + hashlib.sha256(str(round_.task_id).encode()).hexdigest()[:32]
        billed = billed_units(state)
        numbers = [str(factor.item_number) for factor in (*read, *record) if factor.item_number is not None]
        statements: list[VendorStatement] = [
            VendorStatement(key=key, assertion=AssertionStatement(kind=ClaimKind(str(kind))))
            for kind in (reading.assertions if reading is not None else ())
        ]
        with self._database.transaction() as connection:
            items = _items(connection, numbers)
            for factor in read:
                number = None if factor.item_number is None else str(factor.item_number)
                item = items.get(number) if number is not None else None
                for unit in sorted(billed.get(number, set())) if number is not None and item is not None else ():
                    said = conversion(item, unit, factor.units_per_pack) if item is not None else None
                    if said is not None:
                        statements.append(VendorStatement(key=key, conversion=said))
            for accepted in record:
                item = items.get(str(accepted.item_number))
                statement = record_statement(item, accepted, billed) if item is not None else None
                if statement is not None:
                    statements.append(statement)
            for statement in statements:
                record_vendor_statement(
                    connection, case_id=state["case_id"], vendor_id=state["vendor_id"], statement=statement
                )


class ReplyConversions:
    """ConversionSource over the accepted facts of a case (desk.vendors.reply_facts of M7)."""

    def __init__(self, database: Database, reply_facts: Callable[[Database, uuid.UUID], Iterable[Any]]) -> None:
        self._database = database
        self._reply_facts = reply_facts

    def confirmed_conversions(self, state: CaseState) -> list[ConfirmedConversion]:
        case_id = state["case_id"]
        factors = [fact for fact in self._reply_facts(self._database, case_id) if hasattr(fact, "units_per_pack")]
        if not factors:
            return []
        billed = billed_units(state)
        with self._database.connect(autocommit=True) as connection:
            items = _items(connection, [str(factor.item_number) for factor in factors])
        found = []
        for factor in factors:
            item = items.get(str(factor.item_number))
            if item is None:
                continue
            statement = record_statement(item, factor, billed)
            if statement is not None:
                found.append(
                    ConfirmedConversion(
                        statement.conversion,
                        claim_id(case_id, statement),
                        item["item_id"],
                        str(factor.item_number),
                    )
                )
        return found
