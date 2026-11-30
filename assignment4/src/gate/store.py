"""gate's reads and its one decision transaction, as the role gate_rw (plan Section 5, seam step 2; ADR 0054).

A decision is one transaction: the guarded update of the approval request from pending to decided,
which fails when the request is not pending; the insert of the decision; for an approval of a
proposed payment, the insert of the payment under its unique key per vendor invoice; and the insert of
the outbox row that the resume is delivered from. The payment is made here and nowhere else.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from servicekit.memory_change import PROPOSALS_SQL, memory_change_digest
from servicekit.pg import Database

from .memory.writes import (
    MemoryChangeRefusedError,
    Written,
    claim_matches,
    record_lowered_count,
    set_writer_revision,
    write_trusted_rows,
)

OUTCOMES = ("approve", "reject", "approve_lower", "more_evidence")
PAYING_DECISIONS = ("pay_in_full", "pay_in_part")


class NotPendingError(Exception):
    """The request is not pending: it was decided already or does not exist; nothing was written."""


class DecisionRefusedError(ValueError):
    """The decision cannot be recorded as given (an unknown outcome, a missing or wrong amount)."""


@dataclass(frozen=True)
class Decided:
    request_id: uuid.UUID
    decision_id: uuid.UUID
    outbox_id: uuid.UUID
    payment_id: uuid.UUID | None
    memory_rows: tuple[Written, ...] = ()


_PACKET_SQL = """
SELECT r.request_id, r.case_id, r.vendor_id, r.plan_version, r.route, r.proposed_decision, r.amount_cents,
       r.packet_hash, r.status, r.account_id, c.vendor_invoice_number, c.requester, c.tamper_flag, v.vendor_code,
       u.clerk_instruction, u.facts,
       EXISTS (SELECT 1 FROM erp.bank_account_change_records b
               WHERE b.vendor_id = r.vendor_id AND b.status IN ('confirmed', 'applied')
                 AND b.routing_number = u.facts #>> '{remit_to,routing_number}'
                 AND b.account_number = u.facts #>> '{remit_to,account_number}') AS bank_change_confirmed,
       COALESCE((SELECT array_agg(e.exception_code ORDER BY e.exception_code) FROM cases.case_exceptions e
                 WHERE e.case_id = r.case_id), '{}') AS exceptions
FROM cases.approval_requests r
JOIN cases.cases c ON c.case_id = r.case_id
JOIN erp.vendors v ON v.vendor_id = r.vendor_id
LEFT JOIN cases.invoice_uploads u ON u.case_id = r.case_id
"""


class GateStore:
    def __init__(self, database: Database, revision: str = "unset") -> None:
        self._database = database
        # gate's revision, stamped on every trusted memory row this store writes (M8).
        self._revision = revision

    def pending(self, route: str) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                _PACKET_SQL + " WHERE r.status = 'pending' AND r.route = %s ORDER BY r.created_at", [route]
            ).fetchall()
        return [_packet(row) for row in rows]

    def packet(self, request_id: uuid.UUID) -> dict[str, Any] | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone()
            if row is None:
                return None
            # M8: the proposed memory change, as stored, which the packet hash covers.
            change = [dict(item) for item in connection.execute(PROPOSALS_SQL, [row["case_id"], row["plan_version"]])]
            shown = [
                {**item, "claim_matches": item["kind"] == "vendor_fact" and claim_matches(connection, row, item)}
                for item in change
            ]
        packet = _packet(row)
        packet["memory_change"] = shown
        packet["memory_change_digest"] = memory_change_digest(change)
        return packet

    def decide(
        self, request_id: uuid.UUID, outcome: str, controller: str, approved_amount_cents: int | None = None
    ) -> Decided:
        if outcome not in OUTCOMES:
            raise DecisionRefusedError("unknown outcome")
        if (outcome == "approve_lower") != (approved_amount_cents is not None):
            raise DecisionRefusedError("a lower amount goes with approve_lower only")
        with self._database.transaction() as connection:
            set_writer_revision(connection, self._revision)
            request = connection.execute(
                "UPDATE cases.approval_requests SET status = 'decided', decided_at = now()"
                " WHERE request_id = %s AND status = 'pending'"
                " RETURNING case_id, vendor_id, account_id, amount_cents, proposed_decision, route, packet_hash",
                [request_id],
            ).fetchone()
            if request is None:
                raise NotPendingError("the request is not pending")
            if approved_amount_cents is not None and not 0 < approved_amount_cents < request["amount_cents"]:
                raise DecisionRefusedError("a lower amount must be above zero and below the proposed amount")
            decision_id = uuid.uuid4()
            connection.execute(
                "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome,"
                " approved_amount_cents, controller, packet_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    decision_id,
                    request_id,
                    request["case_id"],
                    request["vendor_id"],
                    outcome,
                    approved_amount_cents,
                    controller,
                    request["packet_hash"],
                ],
            )
            # M8: an approve decision writes the request's proposed memory change in this transaction; a change that
            # desk's rules could not propose refuses the decision.
            memory_rows: list[Written] = []
            if outcome == "approve":
                try:
                    memory_rows += write_trusted_rows(connection, decision_id=decision_id, request_id=request_id)
                except MemoryChangeRefusedError as refusal:
                    raise DecisionRefusedError(str(refusal)) from refusal
            if outcome == "approve_lower":
                memory_rows.append(
                    record_lowered_count(
                        connection, decision_id=decision_id, controller=controller, case_id=request["case_id"]
                    )
                )
            payment_id = None
            if outcome in ("approve", "approve_lower") and request["proposed_decision"] in PAYING_DECISIONS:
                if request["account_id"] is None:
                    raise DecisionRefusedError("the request names no bank account to pay")
                case = connection.execute(
                    "SELECT vendor_invoice_number FROM cases.cases WHERE case_id = %s", [request["case_id"]]
                ).fetchone()
                payment_id = uuid.uuid4()
                connection.execute(
                    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number,"
                    " account_id, amount_cents, route) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        payment_id,
                        decision_id,
                        request["case_id"],
                        request["vendor_id"],
                        case["vendor_invoice_number"],
                        request["account_id"],
                        approved_amount_cents or request["amount_cents"],
                        request["route"],
                    ],
                )
            outbox_id = uuid.uuid4()
            connection.execute(
                "INSERT INTO approvals.outbox (outbox_id, request_id, decision_id, case_id) VALUES (%s, %s, %s, %s)",
                [outbox_id, request_id, decision_id, request["case_id"]],
            )
        return Decided(request_id, decision_id, outbox_id, payment_id, tuple(memory_rows))

    def undelivered(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                "SELECT outbox_id, request_id, attempts FROM approvals.outbox WHERE delivered_at IS NULL"
                " ORDER BY created_at LIMIT %s",
                [limit],
            ).fetchall()
        return [dict(row) for row in rows]

    def mark(self, outbox_id: uuid.UUID, delivered: bool) -> None:
        with self._database.transaction() as connection:
            if delivered:
                connection.execute(
                    "UPDATE approvals.outbox SET delivered_at = now(), attempts = attempts + 1"
                    " WHERE outbox_id = %s AND delivered_at IS NULL",
                    [outbox_id],
                )
            else:
                connection.execute(
                    "UPDATE approvals.outbox SET attempts = attempts + 1 WHERE outbox_id = %s", [outbox_id]
                )


def _packet(row: Any) -> dict[str, Any]:
    packet = dict(row)
    facts = packet.get("facts")
    packet["facts"] = json.loads(facts) if isinstance(facts, str) else facts
    packet["exceptions"] = list(packet.get("exceptions") or [])
    total = (packet["facts"] or {}).get("total_cents")
    # M3: the ceiling shown is the invoice total; gate's own recomputation from the ledger comes in M6.
    packet["ceiling_cents"] = int(total) if total is not None else None
    packet["bank_change"] = "bank_details_changed" in packet["exceptions"]
    return packet
