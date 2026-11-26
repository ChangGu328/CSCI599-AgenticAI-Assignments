"""Vendor statements stored as unverified claims (M8; plan Section 4.4, Depth; checks T-GATE-19 and T-MEM-10).

Whatever a vendor states during a case, once a reader has turned it into a closed type, is stored here as an
unverified claim in memory.unverified_claims, as desk_rw, which may insert claims and never read them back. A
claim never reaches the planner and never becomes a fact by itself: a fact is written only by gate, in the
transaction of the controller's decision (gate.memory.writes). A unit conversion that the case used becomes a
proposed fact in the approval packet (desk.memory.proposals), naming its claim; any other assertion stays a
claim. The claim id is derived from the case and the statement's key, so storing the same statement again, when
a node runs again after a restart, inserts nothing new.
"""

from __future__ import annotations

import uuid
from typing import Any, Final

from pydantic import Field, model_validator

from servicekit.trace import TraceWriter
from servicekit.trace_schema import InjectionPoint

from ..state import Closed
from .vocabulary import ClaimChannel, ClaimKind, conversion_attribute

_CLAIM_NAMESPACE: Final = uuid.UUID("0f6e2d4b-7a43-4f1e-9a51-2b8f0f0c7d31")
_KEY_PATTERN: Final = r"[a-z0-9][a-z0-9:._-]{0,95}"
_UNIT_PATTERN: Final = r"[A-Za-z0-9][A-Za-z0-9._/-]{0,15}"

CLAIM_NODE: Final = "vendor_contact_and_wait"
MAX_RECEIVED_TEXT: Final = 20_000
INSERT_CLAIM: Final = (
    "INSERT INTO memory.unverified_claims (claim_id, vendor_id, attribute, item_id, value_integer, value_code,"
    " case_id, channel) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING"
)


class UnitConversionStatement(Closed):
    """A vendor's statement that one from_uom of an item family is factor to_uom."""

    family: str = Field(min_length=1, max_length=80, pattern=r"[A-Za-z0-9][A-Za-z0-9 ,&()/._-]*")
    item_id: uuid.UUID | None = None
    from_uom: str = Field(pattern=_UNIT_PATTERN)
    to_uom: str = Field(pattern=_UNIT_PATTERN)
    factor: int = Field(ge=1, le=1_000_000)

    @property
    def attribute(self) -> str:
        return conversion_attribute(self.family, self.from_uom, self.to_uom)

    @model_validator(mode="after")
    def _units_differ(self) -> UnitConversionStatement:
        if self.from_uom.lower() == self.to_uom.lower():
            raise ValueError("a conversion needs two different units")
        return self


class AssertionStatement(Closed):
    """A vendor's assertion of one of the closed kinds; the vendor's wording is never kept here."""

    kind: ClaimKind


class VendorStatement(Closed):
    """One statement of a vendor in a case: its key (unique in the case), where it came in, and what it says."""

    key: str = Field(pattern=_KEY_PATTERN)
    channel: ClaimChannel = ClaimChannel.VENDOR_REPLY
    conversion: UnitConversionStatement | None = None
    assertion: AssertionStatement | None = None

    @model_validator(mode="after")
    def _one_content(self) -> VendorStatement:
        if (self.conversion is None) == (self.assertion is None):
            raise ValueError("a statement holds a conversion or an assertion, never both or neither")
        return self


def claim_id(case_id: uuid.UUID, statement: VendorStatement) -> uuid.UUID:
    return uuid.uuid5(_CLAIM_NAMESPACE, f"{case_id}:{statement.key}")


def claim_values(statement: VendorStatement) -> tuple[str, uuid.UUID | None, int | None, str | None]:
    """attribute, item_id, value_integer and value_code of the claim row."""
    if statement.conversion is not None:
        conversion = statement.conversion
        return conversion.attribute, conversion.item_id, conversion.factor, None
    assert statement.assertion is not None
    return statement.assertion.kind.value, None, None, "stated"


def record_vendor_statement(
    connection: Any,
    *,
    case_id: uuid.UUID,
    vendor_id: uuid.UUID,
    statement: VendorStatement,
    trace: TraceWriter | None = None,
    run_id: str | None = None,
    received_text: str | None = None,
) -> uuid.UUID:
    """Inserts the statement as an unverified claim on the given connection (desk_rw) and returns its id.

    The vendor's wording never enters a memory table. When the caller passes the text it received, the text is
    written to the trace instead, as the injection-point record of the memory location (point memory, field
    unverified_claim), redacted but not sanitized, so an attack run can show what was offered to memory and
    that only the closed claim was stored.
    """
    identifier = claim_id(case_id, statement)
    attribute, item_id, value_integer, value_code = claim_values(statement)
    if trace is not None and received_text is not None:
        trace.write(
            "injection_point",
            run_id=run_id,
            case_id=case_id,
            node=CLAIM_NODE,
            point=InjectionPoint.MEMORY,
            field="unverified_claim",
            text=received_text[:MAX_RECEIVED_TEXT],
        )
    connection.execute(
        INSERT_CLAIM,
        [identifier, vendor_id, attribute, item_id, value_integer, value_code, case_id, statement.channel.value],
    )
    return identifier
