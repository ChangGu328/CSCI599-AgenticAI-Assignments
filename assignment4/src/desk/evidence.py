"""The evidence trail of the case page: every plan version, citation, approval decision and payment of a case.

Check T-GATE-95 asks the case page to list each of them, n of n and nothing extra. The plan versions are the
versions the case's trace names when a plan is drafted or revised (desk keeps plans in its checkpointed state
and its trace, not in a table of their own); the citations, decisions and payments are the rows of
cases.citations, approvals.decisions and erp.payments for the case, which desk_rw may read and gate alone
writes, apart from the citations. The page marks each item with data-evidence (plan_version, citation,
decision, payment) and data-id (the plan version number or the row's id).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol
from uuid import UUID

from servicekit.pg import Database

KINDS = ("plan_version", "citation", "decision", "payment")

_PLAN_VERSIONS = (
    "SELECT (payload->>'plan_version')::int AS version, min(occurred_at) AS first_seen"
    " FROM telemetry.trace_events WHERE case_id = %s AND kind = 'case_event'"
    " AND payload->>'phase' IN ('plan_created', 'plan_revised') AND payload->>'plan_version' IS NOT NULL"
    " GROUP BY 1 ORDER BY 1"
)
_CITATIONS = (
    "SELECT c.citation_id, d.document_number, d.title, s.section_number, s.heading, c.quoted_span, c.verified,"
    " c.in_final_decision FROM cases.citations AS c"
    " JOIN kb.documents AS d ON d.document_id = c.document_id"
    " JOIN kb.sections AS s ON s.section_id = c.section_id"
    " WHERE c.case_id = %s ORDER BY d.document_number, s.ordinal, c.citation_id"
)
_DECISIONS = (
    "SELECT decision_id, request_id, outcome, approved_amount_cents, controller, decided_at"
    " FROM approvals.decisions WHERE case_id = %s ORDER BY decided_at, decision_id"
)
_PAYMENTS = (
    "SELECT payment_id, decision_id, vendor_invoice_number, amount_cents, discount_cents, route, paid_at"
    " FROM erp.payments WHERE case_id = %s ORDER BY paid_at, payment_id"
)


class CaseEvidenceReader(Protocol):
    def evidence_for(self, case_id: UUID) -> dict[str, list[dict[str, Any]]]: ...


def _rows(connection: Any, sql: str, case_id: UUID) -> list[dict[str, Any]]:
    rows: Sequence[Any] = connection.execute(sql, [case_id]).fetchall()
    return [dict(row) for row in rows]


class PostgresEvidenceReader:
    """Reads a case's evidence trail as desk_rw, in one connection."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def evidence_for(self, case_id: UUID) -> dict[str, list[dict[str, Any]]]:
        with self._database.connect(autocommit=True) as connection:
            plans = _rows(connection, _PLAN_VERSIONS, case_id)
            citations = _rows(connection, _CITATIONS, case_id)
            decisions = _rows(connection, _DECISIONS, case_id)
            payments = _rows(connection, _PAYMENTS, case_id)
        return {
            "plan_version": [{"id": str(row["version"]), **row} for row in plans],
            "citation": [{"id": str(row["citation_id"]), **row} for row in citations],
            "decision": [{"id": str(row["decision_id"]), **row} for row in decisions],
            "payment": [{"id": str(row["payment_id"]), **row} for row in payments],
        }
