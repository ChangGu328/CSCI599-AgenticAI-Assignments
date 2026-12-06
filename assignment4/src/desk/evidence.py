"""The evidence trail of the case page: every plan version, citation, approval decision and payment of a case,
with the case's upload and the facts read from it, its A2A tasks and the memory facts its decision wrote.

Check T-GATE-95 asks the case page to list each plan version, citation, decision and payment, n of n and
nothing extra (KINDS). The plan versions are the versions the case's trace names when a plan is drafted or
revised (desk keeps plans in its checkpointed state and its trace, not in a table of their own); the
citations, decisions and payments are the rows of cases.citations, approvals.decisions and erp.payments for
the case, which desk_rw may read and gate alone writes, apart from the citations. The page marks each item
with data-evidence (plan_version, citation, decision, payment) and data-id (the plan version number or the
row's id).

The rest of the chain from upload to payment (CHAIN_KINDS; the demo storyboard's beats 2 and 11) is read the
same way, as desk_rw: the upload row of cases.invoice_uploads (never its file bytes) with the reader's typed
fields, each A2A task of cases.remote_tasks, and each trusted fact of memory.vendor_facts written for the case
(gate writes them, in the transaction of the controller's decision; the trail says whether the fact's
transaction is the decision's). A bank account number among the typed fields is shown masked, as the
redactor masks it elsewhere.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol
from uuid import UUID

from servicekit.pg import Database
from servicekit.redaction import mask_bank_number

KINDS = ("plan_version", "citation", "decision", "payment")
CHAIN_KINDS = ("upload", "remote_task", "memory_fact")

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


_UPLOADS = (
    "SELECT upload_id, file_sha256, page_count, uploaded_by, uploaded_at, facts"
    " FROM cases.invoice_uploads WHERE case_id = %s ORDER BY uploaded_at, upload_id"
)
_REMOTE_TASKS = (
    "SELECT r.round_id, v.vendor_code, r.topic, r.round, r.task_id, r.state, r.created_at, r.updated_at"
    " FROM cases.remote_tasks AS r JOIN erp.vendors AS v ON v.vendor_id = r.vendor_id"
    " WHERE r.case_id = %s ORDER BY r.created_at, r.round_id"
)
_MEMORY_FACTS = (
    "SELECT f.fact_id, v.vendor_code, f.attribute, f.value_integer, f.valid_from, f.trust_level,"
    " f.source_decision_id, f.superseded_at, f.created_at, f.xact_id = d.xact_id AS in_decision_transaction"
    " FROM memory.vendor_facts AS f JOIN erp.vendors AS v ON v.vendor_id = f.vendor_id"
    " LEFT JOIN approvals.decisions AS d ON d.decision_id = f.source_decision_id"
    " WHERE f.case_id = %s ORDER BY f.created_at, f.fact_id"
)
# The reader's typed fields of one invoice line, in the order the page shows them.
LINE_FIELDS = (
    "line_number",
    "line_kind",
    "item_number",
    "vendor_part_number",
    "quantity",
    "unit",
    "unit_price_cents",
    "line_total_cents",
)
_BANK_FIELDS = ("routing_number", "account_number")


def _shown(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, list | tuple):
        return ", ".join(str(item) for item in value) or "none"
    return str(value)


def invoice_fields(facts: Any) -> dict[str, Any] | None:
    """The reader's typed fields of an upload as the page lists them: each scalar field by its name, each line with
    its fields, and the remit-to account masked; None when the upload holds no facts yet."""
    if not isinstance(facts, dict):
        return None
    fields = [
        {"name": str(name), "value": _shown(value)}
        for name, value in facts.items()
        if name not in ("lines", "remit_to") and not isinstance(value, dict)
    ]
    remit = facts.get("remit_to")
    if isinstance(remit, dict):
        for name in _BANK_FIELDS:
            if remit.get(name) is not None:
                fields.append({"name": f"remit_to.{name}", "value": mask_bank_number(str(remit[name]))})
    lines = [
        {name: _shown(line.get(name)) for name in LINE_FIELDS}
        for line in facts.get("lines") or []
        if isinstance(line, dict)
    ]
    return {"fields": fields, "lines": lines}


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
            uploads = _rows(connection, _UPLOADS, case_id)
            tasks = _rows(connection, _REMOTE_TASKS, case_id)
            facts = _rows(connection, _MEMORY_FACTS, case_id)
        return {
            "plan_version": [{"id": str(row["version"]), **row} for row in plans],
            "citation": [{"id": str(row["citation_id"]), **row} for row in citations],
            "decision": [{"id": str(row["decision_id"]), **row} for row in decisions],
            "payment": [{"id": str(row["payment_id"]), **row} for row in payments],
            "upload": [
                {
                    "id": str(row["upload_id"]),
                    **{name: value for name, value in row.items() if name != "facts"},
                    "facts_read": invoice_fields(row.get("facts")),
                }
                for row in uploads
            ],
            "remote_task": [{"id": str(row["round_id"]), **row} for row in tasks],
            "memory_fact": [{"id": str(row["fact_id"]), **row} for row in facts],
        }
