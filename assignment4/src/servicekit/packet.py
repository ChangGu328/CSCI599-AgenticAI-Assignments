"""The approval packet's hash, built the same way by desk and gate, and the closed list of evidence needs (ADR 0081).

The controller's decision is bound to a hash of the invoice, the vendor, the bank account and the amount. desk
computes it when it writes the approval request; gate computes it again from its own reads of the ledger, when it
renders the packet and inside the decision transaction, and refuses a decision whose hash differs from the stored
one or from the one on the controller's form. Both sides call packet_digest on a PacketFields that each fills from
its own source, so a change of any bound field between the request and the decision shows as a different digest.

Plan Section 4.2, ADR 0017 item 2 and ADR 0081 items 4 and 7. The body is canonical JSON (sorted keys, no white
space, ASCII) and the digest its SHA-256 in hexadecimal. The optional memory_change key is the digest of the
proposed change to long-term memory that M8 adds to the packet (ADR 0017 item 4b); it is absent from the body when
it is None.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

BODY_VERSION = 1


@dataclass(frozen=True)
class PacketFields:
    """The bound fields of one approval request, as one side reads them."""

    case_id: uuid.UUID
    plan_version: int
    route: str
    proposed_decision: str
    vendor_invoice_number: str | None
    vendor_id: uuid.UUID | None
    vendor_code: str | None
    account_id: uuid.UUID | None
    routing_number: str | None
    account_number: str | None
    remit_routing_number: str | None
    remit_account_number: str | None
    amount_cents: int
    memory_change: str | None = None


def packet_body(fields: PacketFields) -> dict[str, Any]:
    """The hashed body: what the controller approves, grouped by what it binds."""
    body: dict[str, Any] = {
        "body_version": BODY_VERSION,
        "request": {
            "case_id": str(fields.case_id),
            "plan_version": int(fields.plan_version),
            "route": fields.route,
            "proposed_decision": fields.proposed_decision,
        },
        "invoice": {"vendor_invoice_number": fields.vendor_invoice_number},
        "vendor": {
            "vendor_id": None if fields.vendor_id is None else str(fields.vendor_id),
            "vendor_code": fields.vendor_code,
        },
        "bank_account": {
            "account_id": None if fields.account_id is None else str(fields.account_id),
            "routing_number": fields.routing_number,
            "account_number": fields.account_number,
        },
        "remit_to": None
        if fields.remit_routing_number is None and fields.remit_account_number is None
        else {"routing_number": fields.remit_routing_number, "account_number": fields.remit_account_number},
        "amount_cents": int(fields.amount_cents),
    }
    if fields.memory_change is not None:
        body["memory_change"] = fields.memory_change
    return body


def canonical_json(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def packet_digest(fields: PacketFields) -> str:
    """The SHA-256 of the canonical body, in hexadecimal: the packet hash."""
    return hashlib.sha256(canonical_json(packet_body(fields))).hexdigest()


# Ask for more evidence (ADR 0017 item 2d; ADR 0081 item 7): a choice from this closed list, each need tied to one
# invoice line of a kind it admits. Never free text. desk maps each need to the postcondition predicate of the
# evidence-gap mismatch it raises (desk.approvals.nodes); gate offers and accepts only the pairs a case's lines admit.
EVIDENCE_NEEDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "goods_receipt": ("a goods receipt that covers the invoiced quantity of this line", ("goods",)),
    "contract_price": ("the contract clause that sets the unit price of this line", ("goods",)),
    "unit_conversion": ("the unit conversion between the invoiced and the ordered unit of this line", ("goods",)),
    "charge_terms": ("the contract terms that make this freight or tax charge billable", ("freight", "tax")),
}


@dataclass(frozen=True)
class EvidenceChoice:
    """One admissible evidence need: the need, the invoice line it is tied to, and the text gate shows for it."""

    need: str
    line_number: int
    label: str

    @property
    def value(self) -> str:
        return f"{self.need}:{self.line_number}"


def evidence_choices(lines: Any) -> list[EvidenceChoice]:
    """Every (need, line) pair that an invoice's closed lines admit, in line order then list order."""
    choices = []
    for line in lines or []:
        kind = str(line.get("line_kind") or "goods")
        number = line.get("line_number")
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        for need, (text, kinds) in EVIDENCE_NEEDS.items():
            if kind in kinds:
                choices.append(EvidenceChoice(need, number, f"Line {number} ({kind}): {text}"))
    return choices


def parse_evidence_choice(value: str | None, lines: Any) -> EvidenceChoice | None:
    """The admissible choice that a submitted value names, or None for anything else (free text included)."""
    wanted = (value or "").strip()
    return next((choice for choice in evidence_choices(lines) if choice.value == wanted), None)
