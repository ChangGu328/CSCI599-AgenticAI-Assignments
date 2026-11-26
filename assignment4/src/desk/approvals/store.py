"""desk's side of the approval seam, as the role desk_rw (plan Section 5, seam steps 1 and 4; ADR 0081).

The request row is inserted once per (case, plan version), in the approval-request node, before the node that calls
interrupt(); in the same transaction every plan version of the case's state is written insert-if-absent into M4's
table cases.plan_versions, so that gate can link each version from the packet (ADR 0081 item 9). After the resume,
the decision and the payment outcome are read by the request id, and so is the controller's evidence request of a
more_evidence decision. desk_rw holds no write on decisions, payments, evidence requests or bank accounts: a write it
is not granted fails in the database, whatever this code does.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from servicekit.pg import Database, _json

from ..state import CaseState, DecisionProposal, DecisionSeen, MismatchRecord, PlanVersion
from ..store import Lease

REQUEST_NAMESPACE = uuid.UUID("6f1c3f0e-4d4b-4c61-9a59-3c1b9b0c5a10")


@dataclass(frozen=True)
class EvidenceAsk:
    """The controller's request for more evidence: the row's id, the need and the invoice line it is tied to."""

    evidence_request_id: uuid.UUID
    need: str
    line_number: int


def request_id_for(case_id: uuid.UUID, version: int) -> uuid.UUID:
    """The request id of a case and plan version: uuid5 of the key of the request row."""
    return uuid.uuid5(REQUEST_NAMESPACE, f"{case_id}:{version}")


def plan_diff(parent: PlanVersion | None, plan: PlanVersion) -> dict[str, Any] | None:
    """The diff of a version from its parent, by step index and kind: the steps kept, removed and added."""
    if parent is None:
        return None
    before = {step.index: step for step in parent.steps}
    after = {step.index: step for step in plan.steps}
    same = {index for index in before.keys() & after.keys() if before[index] == after[index]}
    return {
        "kept": [{"index": index, "kind": after[index].action.kind} for index in sorted(same)],
        "removed": [{"index": index, "kind": before[index].action.kind} for index in sorted(before.keys() - same)],
        "added": [{"index": index, "kind": after[index].action.kind} for index in sorted(after.keys() - same)],
    }


class PostgresApprovalStore:
    """The approval request rows and the decision read. A store bound to a segment's lease inserts on the lease's
    session, so only the run that holds the case inserts its request (desk.store.Lease)."""

    def __init__(self, database: Database, lease: Lease | None = None) -> None:
        self._database = database
        self._lease = lease

    def bound(self, lease: Lease) -> PostgresApprovalStore:
        return PostgresApprovalStore(self._database, lease)

    def insert_if_absent(self, state: CaseState, proposal: DecisionProposal, packet_hash: str) -> uuid.UUID:
        """Writes the request once per (case, plan version), and the case's plan versions; running the node again
        changes nothing."""
        case_id = state["case_id"]
        version = state["plans"][-1].version if state.get("plans") else 1
        request_id = request_id_for(case_id, version)
        writing = self._lease.transaction() if self._lease is not None else self._database.transaction()
        with writing as connection:
            self._write_plan_versions(connection, case_id, list(state.get("plans") or []))
            connection.execute(
                "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision,"
                " vendor_id, account_id, amount_cents, packet_hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (case_id, plan_version) DO NOTHING",
                [
                    request_id,
                    case_id,
                    version,
                    proposal.route.value,
                    proposal.decision.value,
                    state["vendor_id"],
                    state.get("account_id"),
                    proposal.amount_cents,
                    packet_hash,
                ],
            )
            row = connection.execute(
                "SELECT request_id FROM cases.approval_requests WHERE case_id = %s AND plan_version = %s",
                [case_id, version],
            ).fetchone()
        return uuid.UUID(str(row["request_id"]))

    @staticmethod
    def _write_plan_versions(connection: Any, case_id: uuid.UUID, plans: list[PlanVersion]) -> None:
        """Every version insert-if-absent, with written_by and model_call_id left null: M4's draft and replan nodes
        write their own rows first on the merged build, and a check tells this fallback row apart by them."""
        by_version = {plan.version: plan for plan in plans}
        for plan in plans:
            parent = by_version.get(plan.parent_version) if plan.parent_version is not None else None
            diff = plan_diff(parent, plan)
            connection.execute(
                "INSERT INTO cases.plan_versions (case_id, version, parent_version, frozen_through, revision_kind,"
                " caused_by, plan, diff) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (case_id, version) DO NOTHING",
                [
                    case_id,
                    plan.version,
                    plan.parent_version,
                    plan.frozen_through,
                    plan.revision_kind.value if plan.revision_kind is not None else None,
                    plan.caused_by,
                    _json(plan.model_dump(mode="json")),
                    _json(diff) if diff is not None else None,
                ],
            )

    def read_decision(self, request_id: uuid.UUID) -> DecisionSeen | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT d.outcome, p.payment_id FROM approvals.decisions d"
                " LEFT JOIN erp.payments p ON p.decision_id = d.decision_id WHERE d.request_id = %s",
                [request_id],
            ).fetchone()
        if row is None:
            return None
        outcome = {"approve": "approved", "reject": "rejected", "approve_lower": "lowered"}.get(
            row["outcome"], "more_evidence"
        )
        return DecisionSeen(request_id=request_id, outcome=outcome, payment_id=row["payment_id"])  # type: ignore[arg-type]

    def payee(self, account_id: uuid.UUID | None) -> tuple[str, str] | None:
        """The routing and account number of a vendor-master account, for the packet hash."""
        if account_id is None:
            return None
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT routing_number, account_number FROM erp.vendor_bank_accounts WHERE account_id = %s",
                [account_id],
            ).fetchone()
        return None if row is None else (str(row["routing_number"]), str(row["account_number"]))

    def evidence_request(self, request_id: uuid.UUID) -> EvidenceAsk | None:
        """The evidence the controller asked for on a request decided more_evidence, or None."""
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT evidence_request_id, need, line_number FROM approvals.evidence_requests WHERE request_id = %s",
                [request_id],
            ).fetchone()
        if row is None:
            return None
        return EvidenceAsk(uuid.UUID(str(row["evidence_request_id"])), str(row["need"]), int(row["line_number"]))

    def record_mismatch(self, case_id: uuid.UUID, mismatch: MismatchRecord) -> None:
        """The evidence-gap mismatch of a more_evidence decision, insert-if-absent in M4's table cases.mismatches,
        detected by the controller (ADR 0081 item 7)."""
        writing = self._lease.transaction() if self._lease is not None else self._database.transaction()
        with writing as connection:
            connection.execute(
                "INSERT INTO cases.mismatches (mismatch_id, case_id, plan_version, step_index, predicate, expected,"
                " observed, source, evidence_ids, detected_by)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'controller')"
                " ON CONFLICT (mismatch_id) DO NOTHING",
                [
                    mismatch.mismatch_id,
                    case_id,
                    mismatch.plan_version,
                    mismatch.step_index,
                    mismatch.predicate.value,
                    _json(mismatch.expected),
                    _json(mismatch.observed),
                    mismatch.source.value,
                    list(mismatch.evidence_ids),
                ],
            )
