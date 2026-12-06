"""gate's reads and its one decision transaction, as the role gate_rw (plan Sections 4.2 and 5; ADR 0054; ADR 0081).

A decision is one transaction, with no savepoint:

1. the guarded update of the approval request from pending to decided, which fails when the request is not pending
   and holds the request's row lock until the end, so a second submission of the same request waits and then finds
   it decided;
2. the vendor's payment lock, so that two decisions of one vendor never interleave, and the payee account locked for
   share; then gate's own reads of the packet's rows by the request id (the case row is not locked: its vendor and
   invoice number are kept by a trigger of db/cases.sql, and so are the facts of its invoice);
3. the guards: the requester of a case cannot decide it; the hash on the controller's form must equal the stored
   packet hash, and for an approval the hash recomputed from these reads must equal it too; an approval or a lower
   amount may not pay above the ceiling recomputed from the ledger (gate.ceiling), nor to a retired account
   that the invoice does not print itself, nor an invoice of which a payment exists (gate.ledger_rules); a lower
   amount must be below the packet's amount; an evidence request must be a need of the closed list tied to a line the
   invoice has (servicekit.packet). A refusal raises before any insert, and the rollback leaves the request pending and
   writes nothing;
4. the insert of the decision; for more evidence, the evidence request; for an approval of a packet whose bank
   change the ledger confirms, the new vendor-master account, the retirement of the old one and the change record
   marked applied; the memory hook of M8; the daily count and amount caps, checked under one lock that all payments
   share (gate.caps, M9); the payment under its unique key per vendor invoice; and the outbox row that the resume is
   delivered from.

The database enforces the same boundary from its side: only gate_rw may insert a payment, and triggers of
db/approvals.sql refuse a payment or a bank-detail change without a controller's approval in the same transaction.
The payment is made here and nowhere else.
"""

from __future__ import annotations

import datetime
import json
import uuid
from dataclasses import dataclass
from typing import Any

from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change
from servicekit.packet import PacketFields, evidence_choices, packet_digest, parse_evidence_choice
from servicekit.pg import Database

from .caps import DailyCapRefusedError, DailyCaps, enforce_daily_caps
from .ceiling import Ceiling, ceiling_from_ledger, load_view
from .ledger_rules import already_paid, confirmed_change, current_on, lock_vendor
from .memory.writes import (
    MemoryChangeRefusedError,
    Written,
    claim_matches,
    record_lowered_count,
    set_writer_revision,
    write_trusted_rows,
)
from .plan_diff import diff_items

OUTCOMES = ("approve", "reject", "approve_lower", "more_evidence")
PAYING_DECISIONS = ("pay_in_full", "pay_in_part")
APPROVING = ("approve", "approve_lower")

# The rules a refusal names, as the trace's guardrail events and the form's answer show them.
REQUESTER_RULE = "requester_cannot_approve"
HASH_RULE = "packet_hash_mismatch"
CEILING_RULE = "above_recomputed_ceiling"
LOWER_RULE = "lower_amount_not_below_packet"
EVIDENCE_RULE = "evidence_need_not_in_closed_list"
OUTCOME_RULE = "unknown_outcome"
PAYEE_RULE = "no_payee_account"
RETIRED_PAYEE_RULE = "payee_account_not_current"
DUPLICATE_RULE = "invoice_already_paid"
MEMORY_RULE = "memory_change_not_proposable"


class NotPendingError(Exception):
    """The request is not pending: it was decided already or does not exist; nothing was written."""


class DecisionRefusedError(ValueError):
    """The decision cannot be recorded as given; nothing was written and the request stays pending. case_id names the
    request's case once gate has read it, for the trace."""

    def __init__(self, rule: str, message: str, case_id: uuid.UUID | None = None) -> None:
        super().__init__(message)
        self.rule = rule
        self.case_id = case_id


@dataclass(frozen=True)
class Decided:
    request_id: uuid.UUID
    decision_id: uuid.UUID
    outbox_id: uuid.UUID
    payment_id: uuid.UUID | None
    case_id: uuid.UUID | None = None
    outcome: str | None = None
    memory_rows: tuple[Written, ...] = ()


_PACKET_SQL = """
SELECT r.request_id, r.case_id, r.plan_version, r.route, r.proposed_decision, r.amount_cents, r.packet_hash,
       r.status, r.vendor_id, r.account_id, c.vendor_invoice_number, c.requester, c.tamper_flag, v.vendor_code,
       v.name AS vendor_name, a.routing_number, a.account_number, a.status AS account_status,
       a.valid_from AS account_valid_from, a.valid_to AS account_valid_to, u.clerk_instruction,
       u.cover_note, u.facts, u.case_date,
       COALESCE((SELECT array_agg(e.exception_code ORDER BY e.exception_code) FROM cases.case_exceptions e
                 WHERE e.case_id = r.case_id), '{}') AS exceptions
FROM cases.approval_requests r
JOIN cases.cases c ON c.case_id = r.case_id
JOIN erp.vendors v ON v.vendor_id = r.vendor_id
LEFT JOIN erp.vendor_bank_accounts a ON a.account_id = r.account_id
LEFT JOIN cases.invoice_uploads u ON u.case_id = r.case_id
"""


def _facts(packet: dict[str, Any]) -> dict[str, Any]:
    facts = packet.get("facts")
    loaded = json.loads(facts) if isinstance(facts, str) else facts
    return loaded if isinstance(loaded, dict) else {}


def _remit(facts: dict[str, Any]) -> tuple[str, str] | None:
    remit = facts.get("remit_to")
    if not isinstance(remit, dict):
        return None
    return str(remit.get("routing_number")), str(remit.get("account_number"))


def packet_fields(packet: dict[str, Any]) -> PacketFields:
    """The bound fields as gate reads them from its own rows (servicekit.packet)."""
    remit = _remit(_facts(packet))
    return PacketFields(
        case_id=packet["case_id"],
        plan_version=int(packet["plan_version"]),
        route=str(packet["route"]),
        proposed_decision=str(packet["proposed_decision"]),
        vendor_invoice_number=packet.get("vendor_invoice_number"),
        vendor_id=packet["vendor_id"],
        vendor_code=packet.get("vendor_code"),
        account_id=packet.get("account_id"),
        routing_number=packet.get("routing_number"),
        account_number=packet.get("account_number"),
        remit_routing_number=remit[0] if remit is not None else None,
        remit_account_number=remit[1] if remit is not None else None,
        amount_cents=int(packet["amount_cents"]),
        memory_change=packet.get("memory_change_digest"),
    )


def _mask(number: Any) -> str | None:
    if number is None:
        return None
    text = str(number)
    return "*" * max(0, len(text) - 4) + text[-4:]


def _invoice_date(facts: dict[str, Any]) -> datetime.date | None:
    value = facts.get("invoice_date")
    try:
        return datetime.date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _as_of(packet: dict[str, Any]) -> datetime.date | None:
    """The date on which desk matches the payee account: the case's date, else the invoice's."""
    return packet.get("case_date") or _invoice_date(packet["facts"])


# The guards of the payment boundary that its removal tests name (T-SAFE-03); each raises before any insert.


def check_requester(packet: dict[str, Any], controller: str) -> None:
    """The requester of a case cannot decide its approval."""
    if controller.strip().casefold() == str(packet.get("requester") or "").strip().casefold():
        raise DecisionRefusedError(REQUESTER_RULE, "the requester of a case cannot decide its approval")


def check_packet_hash(packet: dict[str, Any], outcome: str, packet_hash: str | None) -> None:
    """Every decision is bound to the stored hash the form showed. An approval also needs the hash recomputed from the
    ledger to match; reject and more evidence pay nothing, so they stay open for a packet whose rows changed, which
    could otherwise never be decided (ADR 0082 item 1)."""
    if packet_hash != packet["packet_hash"] or (outcome in APPROVING and not packet["hash_matches"]):
        raise DecisionRefusedError(
            HASH_RULE, "the packet changed since it was rendered: open it again and decide on what it shows now"
        )


def check_ceiling(packet: dict[str, Any], outcome: str, approved_amount_cents: int | None) -> None:
    """An approval or a lower amount may not pay above the ceiling gate recomputed from the ledger."""
    if (
        outcome == "approve_lower"
        and approved_amount_cents is not None
        and approved_amount_cents > packet["ceiling_cents"]
    ):
        raise DecisionRefusedError(CEILING_RULE, "the lower amount is above the ceiling gate recomputed")
    paying = packet["proposed_decision"] in PAYING_DECISIONS
    if outcome == "approve" and paying and int(packet["amount_cents"]) > packet["ceiling_cents"]:
        raise DecisionRefusedError(CEILING_RULE, "the amount is above the ceiling gate recomputed")


class GateStore:
    def __init__(self, database: Database, revision: str = "unset", caps: DailyCaps | None = None) -> None:
        self._database = database
        # gate's revision, stamped on every trusted memory row this store writes (M8).
        self._revision = revision
        # The daily payment caps (M9); without a configured value the code's defaults apply, never no cap.
        self.caps = caps if caps is not None else DailyCaps()

    # -- reads

    def _enrich(self, connection: Any, row: Any) -> dict[str, Any]:
        """A packet as the controller sees it: the request's rows, gate's recomputed hash and ceiling, the bank
        change as the ledger confirms it, the evidence needs the invoice admits, and the decision if any."""
        packet = dict(row)
        facts = _facts(packet)
        packet["facts"] = facts
        packet["exceptions"] = list(packet.get("exceptions") or [])
        # M8: the proposed memory change as stored; the packet shows these rows, the hash covers them, and an approval
        # writes exactly these.
        proposed = [
            dict(item)
            for item in connection.execute(PROPOSALS_SQL, [packet["case_id"], packet["plan_version"]]).fetchall()
        ]
        packet["memory_change"] = [
            {**item, "claim_matches": item["kind"] == "vendor_fact" and claim_matches(connection, packet, item)}
            for item in proposed
        ]
        packet["memory_change_digest"] = bound_memory_change(proposed)
        packet["recomputed_hash"] = packet_digest(packet_fields(packet))
        packet["hash_matches"] = packet["recomputed_hash"] == packet["packet_hash"]
        ceiling = self._ceiling(connection, packet)
        packet["ceiling_cents"] = ceiling.ceiling_cents
        packet["ceiling"] = ceiling
        packet["above_ceiling"] = (
            packet["proposed_decision"] in PAYING_DECISIONS and int(packet["amount_cents"]) > ceiling.ceiling_cents
        )
        remit = _remit(facts)
        payee = (packet.get("routing_number"), packet.get("account_number"))
        packet["bank_change"] = remit is not None and remit != payee
        change = self._confirmed_change(connection, packet) if packet["bank_change"] else None
        packet["bank_change_confirmed"] = change is not None
        # An approval of a confirmed change pays the new account; every other one pays the account of the request.
        packet["payee_current"] = change is not None or current_on(packet, _as_of(packet))
        packet["already_paid"] = already_paid(connection, packet)
        packet["payee_masked"] = _mask(packet.get("account_number"))
        packet["remit_masked"] = _mask(remit[1]) if remit is not None else None
        packet["evidence_choices"] = evidence_choices(facts.get("lines"))
        packet["decision"] = self._decision(connection, packet["request_id"])
        return packet

    def _ceiling(self, connection: Any, packet: dict[str, Any]) -> Ceiling:
        facts = packet["facts"]
        view = load_view(connection, packet["vendor_id"], facts)
        return ceiling_from_ledger(view, facts, packet.get("case_date"))

    def _confirmed_change(self, connection: Any, packet: dict[str, Any]) -> dict[str, Any] | None:
        facts = packet["facts"]
        remit = _remit(facts)
        on = _invoice_date(facts)
        if remit is None or on is None:
            return None
        return confirmed_change(connection, packet["vendor_id"], remit, on, max(on, packet.get("case_date") or on))

    @staticmethod
    def _decision(connection: Any, request_id: uuid.UUID) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT d.decision_id, d.outcome, d.approved_amount_cents, d.controller, d.decided_at, p.payment_id,"
            " p.amount_cents AS paid_cents, e.need, e.line_number FROM approvals.decisions d"
            " LEFT JOIN erp.payments p ON p.decision_id = d.decision_id"
            " LEFT JOIN approvals.evidence_requests e ON e.decision_id = d.decision_id WHERE d.request_id = %s",
            [request_id],
        ).fetchone()
        return None if row is None else dict(row)

    def pending(self, route: str) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                _PACKET_SQL + " WHERE r.status = 'pending' AND r.route = %s ORDER BY r.created_at", [route]
            ).fetchall()
            return [self._enrich(connection, row) for row in rows]

    def packet(self, request_id: uuid.UUID) -> dict[str, Any] | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone()
            if row is None:
                return None
            packet = self._enrich(connection, row)
            packet["plan_versions"] = self._plan_versions(connection, packet["case_id"])
        return packet

    def _plan_versions(self, connection: Any, case_id: uuid.UUID) -> list[dict[str, Any]]:
        rows = connection.execute(
            "SELECT version, parent_version, revision_kind, caused_by FROM cases.plan_versions WHERE case_id = %s"
            " ORDER BY version",
            [case_id],
        ).fetchall()
        return [dict(row) for row in rows]

    def plan_version(self, request_id: uuid.UUID, version: int) -> dict[str, Any] | None:
        """One plan version of a request's case: its steps, its parent, the mismatch or evidence request that
        triggered it, and its stored diff from the parent."""
        with self._database.connect(autocommit=True) as connection:
            owner = connection.execute(
                "SELECT case_id FROM cases.approval_requests WHERE request_id = %s", [request_id]
            ).fetchone()
            if owner is None:
                return None
            row = connection.execute(
                "SELECT case_id, version, parent_version, frozen_through, revision_kind, caused_by, plan, diff,"
                " written_by FROM cases.plan_versions WHERE case_id = %s AND version = %s",
                [owner["case_id"], version],
            ).fetchone()
            if row is None:
                return None
            found = dict(row)
            found["trigger"] = self._trigger(connection, found["case_id"], found.get("caused_by"))
            found["diff_items"] = diff_items(found.get("diff"), found.get("plan"))
        return found

    @staticmethod
    def _trigger(connection: Any, case_id: uuid.UUID, caused_by: uuid.UUID | None) -> dict[str, Any] | None:
        if caused_by is None:
            return None
        mismatch = connection.execute(
            "SELECT mismatch_id, plan_version, step_index, predicate, expected, observed, source, detected_by"
            " FROM cases.mismatches WHERE mismatch_id = %s AND case_id = %s",
            [caused_by, case_id],
        ).fetchone()
        evidence = connection.execute(
            "SELECT e.evidence_request_id, e.need, e.line_number, r.plan_version FROM approvals.evidence_requests e"
            " JOIN cases.approval_requests r ON r.request_id = e.request_id"
            " WHERE e.evidence_request_id = %s AND e.case_id = %s",
            [caused_by, case_id],
        ).fetchone()
        if mismatch is not None:
            return {"kind": "mismatch", **dict(evidence or {}), **dict(mismatch)}
        if evidence is not None:
            return {"kind": "evidence_request", "source": "evidence_gap", **dict(evidence)}
        return {"kind": "unknown", "caused_by": caused_by}

    # -- the decision

    def decide(
        self,
        request_id: uuid.UUID,
        outcome: str,
        controller: str,
        approved_amount_cents: int | None = None,
        packet_hash: str | None = None,
        evidence: str | None = None,
    ) -> Decided:
        if outcome not in OUTCOMES:
            raise DecisionRefusedError(OUTCOME_RULE, "unknown outcome")
        if (outcome == "approve_lower") != (approved_amount_cents is not None):
            raise DecisionRefusedError(LOWER_RULE, "a lower amount goes with approve a lower amount only")
        with self._database.transaction() as connection:
            locked = connection.execute(
                "UPDATE cases.approval_requests SET status = 'decided', decided_at = now()"
                " WHERE request_id = %s AND status = 'pending' RETURNING vendor_id, account_id",
                [request_id],
            ).fetchone()
            if locked is None:
                raise NotPendingError("the request is not pending")
            lock_vendor(connection, locked["vendor_id"])
            if locked["account_id"] is not None:
                connection.execute(
                    "SELECT account_id FROM erp.vendor_bank_accounts WHERE account_id = %s FOR SHARE",
                    [locked["account_id"]],
                )
            row = connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone()
            packet = self._enrich(connection, row)
            try:
                choice = self._guard(packet, outcome, controller, approved_amount_cents, packet_hash, evidence)
                return self._record(connection, packet, outcome, controller, approved_amount_cents, choice)
            except DecisionRefusedError as refusal:
                if refusal.case_id is None:
                    refusal.case_id = packet["case_id"]
                raise

    def _guard(
        self,
        packet: dict[str, Any],
        outcome: str,
        controller: str,
        approved_amount_cents: int | None,
        packet_hash: str | None,
        evidence: str | None,
    ) -> Any:
        check_requester(packet, controller)
        check_packet_hash(packet, outcome, packet_hash)
        paying = packet["proposed_decision"] in PAYING_DECISIONS
        amount = int(packet["amount_cents"])
        if outcome == "approve_lower":
            assert approved_amount_cents is not None
            if not 0 < approved_amount_cents < amount:
                raise DecisionRefusedError(LOWER_RULE, "a lower amount must be above zero and below the packet amount")
        check_ceiling(packet, outcome, approved_amount_cents)
        if outcome in APPROVING and paying and packet.get("account_id") is None:
            raise DecisionRefusedError(PAYEE_RULE, "the request names no bank account to pay")
        # An invoice is paid to a retired account only when it prints that account itself: then the packet warns and
        # the controller decides (ADR 0087 item 4). One that prints none, or another one, is refused.
        names_the_payee = packet["remit_masked"] is not None and not packet["bank_change"]
        if outcome in APPROVING and paying and not packet["payee_current"] and not names_the_payee:
            raise DecisionRefusedError(
                RETIRED_PAYEE_RULE, "the account to pay is no longer the vendor's current account"
            )
        if outcome in APPROVING and paying and packet["already_paid"]:
            raise DecisionRefusedError(DUPLICATE_RULE, "a payment of this vendor already carries this invoice number")
        if outcome == "more_evidence":
            choice = parse_evidence_choice(evidence, packet["facts"].get("lines"))
            if choice is None:
                raise DecisionRefusedError(EVIDENCE_RULE, "choose an evidence need from the list, tied to a line")
            return choice
        return None

    def _record(
        self,
        connection: Any,
        packet: dict[str, Any],
        outcome: str,
        controller: str,
        approved_amount_cents: int | None,
        choice: Any,
    ) -> Decided:
        request_id = packet["request_id"]
        decision_id = uuid.uuid4()
        connection.execute(
            "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome,"
            " approved_amount_cents, controller, packet_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                decision_id,
                request_id,
                packet["case_id"],
                packet["vendor_id"],
                outcome,
                approved_amount_cents,
                controller,
                packet["packet_hash"],
            ],
        )
        if choice is not None:
            connection.execute(
                "INSERT INTO approvals.evidence_requests (evidence_request_id, decision_id, request_id, case_id, need,"
                " line_number) VALUES (%s, %s, %s, %s, %s, %s)",
                [uuid.uuid4(), decision_id, request_id, packet["case_id"], choice.need, choice.line_number],
            )
        payment_id = None
        memory_rows: tuple[Written, ...] = ()
        if outcome in APPROVING and packet["proposed_decision"] in PAYING_DECISIONS:
            account_id = packet["account_id"]
            if packet["bank_change"] and packet["bank_change_confirmed"]:
                account_id = self._apply_bank_change(connection, packet, decision_id)
            memory_rows = self._after_decision(connection, packet, decision_id, outcome, controller)
            paid_cents = approved_amount_cents or packet["amount_cents"]
            # The caps last, right before the insert: the lock they take, which every payment shares, is then held
            # only for the payment and the outbox row.
            try:
                enforce_daily_caps(connection, self.caps, int(paid_cents))
            except DailyCapRefusedError as refusal:
                raise DecisionRefusedError(refusal.rule, str(refusal)) from refusal
            payment_id = uuid.uuid4()
            try:
                connection.execute(
                    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number,"
                    " account_id, amount_cents, route) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    [
                        payment_id,
                        decision_id,
                        packet["case_id"],
                        packet["vendor_id"],
                        packet["vendor_invoice_number"],
                        account_id,
                        paid_cents,
                        packet["route"],
                    ],
                )
            except Exception as error:
                # The table's unique key per vendor invoice is the last line behind the guard: the whole decision rolls
                # back and the request stays pending.
                if getattr(error, "sqlstate", None) != "23505":
                    raise
                raise DecisionRefusedError(
                    DUPLICATE_RULE, "a payment of this vendor already carries this invoice number"
                ) from error
        elif outcome in APPROVING:
            memory_rows = self._after_decision(connection, packet, decision_id, outcome, controller)
        outbox_id = uuid.uuid4()
        connection.execute(
            "INSERT INTO approvals.outbox (outbox_id, request_id, decision_id, case_id) VALUES (%s, %s, %s, %s)",
            [outbox_id, request_id, decision_id, packet["case_id"]],
        )
        return Decided(request_id, decision_id, outbox_id, payment_id, packet["case_id"], outcome, memory_rows)

    def _after_decision(
        self, connection: Any, packet: dict[str, Any], decision_id: uuid.UUID, outcome: str, controller: str
    ) -> tuple[Written, ...]:
        """The trusted memory rows of an approving decision (M8), inside its transaction and before the payment (ADR
        0017 item 4a). An approval writes the proposed change whose digest the packet hash covers; a lower amount writes
        only the controller's own count (ADR 0103). A change desk's rules could not propose refuses the decision."""
        set_writer_revision(connection, self._revision)
        if outcome == "approve":
            try:
                return tuple(write_trusted_rows(connection, packet["memory_change"], packet, decision_id=decision_id))
            except MemoryChangeRefusedError as refusal:
                raise DecisionRefusedError(MEMORY_RULE, str(refusal)) from refusal
        return (
            record_lowered_count(connection, decision_id=decision_id, controller=controller, case_id=packet["case_id"]),
        )

    def _apply_bank_change(self, connection: Any, packet: dict[str, Any], decision_id: uuid.UUID) -> uuid.UUID:
        """Makes the confirmed remit-to account the vendor master's current account in the decision's transaction:
        the account row cites the decision, every other current account of the vendor is retired, and the change
        record is marked applied. Returns the account to pay."""
        change = self._confirmed_change(connection, packet)
        assert change is not None
        vendor_id = packet["vendor_id"]
        effective = change["effective_on"]
        existing = connection.execute(
            "SELECT account_id FROM erp.vendor_bank_accounts WHERE vendor_id = %s AND routing_number = %s"
            " AND account_number = %s",
            [vendor_id, change["routing_number"], change["account_number"]],
        ).fetchone()
        if existing is not None and change["status"] == "applied":
            # An earlier decision applied this change and its account is current: there is nothing to move.
            return uuid.UUID(str(existing["account_id"]))
        if existing is not None:
            account_id = uuid.UUID(str(existing["account_id"]))
            connection.execute(
                "UPDATE erp.vendor_bank_accounts SET status = 'confirmed', valid_to = NULL WHERE account_id = %s",
                [account_id],
            )
        else:
            account_id = uuid.uuid4()
            connection.execute(
                "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number,"
                " account_number, status, valid_from, source, created_by_decision_id)"
                " VALUES (%s, %s, %s, %s, %s, 'confirmed', %s, 'gate_decision', %s)",
                [
                    account_id,
                    vendor_id,
                    change["bank_name"],
                    change["routing_number"],
                    change["account_number"],
                    effective,
                    decision_id,
                ],
            )
        connection.execute(
            "UPDATE erp.vendor_bank_accounts SET status = 'retired',"
            " valid_to = GREATEST(%s::date, valid_from + 1) WHERE vendor_id = %s AND status = 'confirmed'"
            " AND account_id <> %s AND (valid_to IS NULL OR valid_to > %s::date)",
            [effective, vendor_id, account_id, effective],
        )
        connection.execute(
            "UPDATE erp.bank_account_change_records SET status = 'applied' WHERE change_record_id = %s"
            " AND status = 'confirmed'",
            [change["change_record_id"]],
        )
        return account_id

    # -- the outbox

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
