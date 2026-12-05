"""The thin agent's reads as desk_rw: the baseline's ledger book, section bodies, document integrity, the
vendor's invoice history, the product groups of the items, the world dates of the case's upload and the
case's model and tool usage so far (from its telemetry rows).

Every query only reads; desk_rw's grants (db/grants.sql) allow each of them. The ledger book and the
section text come from desk.baseline_ledger, which the rules-only baseline also uses, so both decision
makers read the same structured rows; the agent adds the reads that the language-dependent rules need.
A test passes its own AgentSource and needs no database.
"""

from __future__ import annotations

import datetime
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from servicekit.pg import Database

from ..baseline_ledger import LedgerBook, PostgresBaselineLedger, SectionText
from ..planning.fact_refs import PlanningFact, confirmed_facts
from ..state import InvoiceFacts


@dataclass(frozen=True)
class SectionBody:
    """A candidate section with its stored body, for the clause reader."""

    section_id: uuid.UUID
    document_id: uuid.UUID
    section_number: str
    heading: str
    ordinal: int
    body: str


@dataclass(frozen=True)
class DocumentIntegrity:
    """The stored version hash of a document, the SHA-256 of its stored text computed by code, and that text.

    The corpus builder writes a document's text as its title and then each section as its number, heading
    and body (evals/world/corpus.py, canonical_text), so a section's stored body is bound to the hashed text
    when "<number> <heading>\n<body>" appears verbatim in it.
    """

    document_id: uuid.UUID
    version_hash: str
    text_sha256: str
    text: str = ""


@dataclass(frozen=True)
class HistoryLine:
    """One goods line of an invoice of the vendor's history (paid, or approved and queued)."""

    invoice_date: datetime.date
    item_id: uuid.UUID | None
    po_line_id: uuid.UUID | None
    quantity: int | None


@dataclass(frozen=True)
class UploadDates:
    case_date: datetime.date | None
    invoice_received_date: datetime.date | None
    scheduled_payment_run_date: datetime.date | None


@dataclass(frozen=True)
class CaseUsage:
    """What a case has used so far by its telemetry rows (every model-call attempt and tool request is one
    row), so that the per-case budgets hold across run segments."""

    model_calls: int = 0
    model_tokens: int = 0
    tool_calls: int = 0
    # M9: the time desk's model-call attempts of the case recorded (latency), the working time of its earlier run
    # segments that the time budget counts; a wait for a controller or a vendor records none.
    model_seconds: float = 0.0


class AgentSource(Protocol):
    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook: ...

    def section_text(self, section_id: uuid.UUID) -> SectionText | None: ...

    def section_bodies(self, section_ids: Sequence[uuid.UUID]) -> list[SectionBody]: ...

    def document_integrity(self, document_id: uuid.UUID) -> DocumentIntegrity | None: ...

    def invoice_history(self, vendor_id: uuid.UUID) -> list[HistoryLine]: ...

    def product_groups(self, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]: ...

    def upload_dates(self, case_id: uuid.UUID) -> UploadDates | None: ...

    def payment_run_weekday(self) -> int | None: ...

    def case_usage(self, case_id: uuid.UUID) -> CaseUsage: ...


_BODIES = (
    "SELECT section_id, document_id, section_number, heading, ordinal, body FROM kb.sections"
    " WHERE section_id = ANY(%s) ORDER BY document_id, ordinal"
)
_INTEGRITY = "SELECT document_id, version_hash, full_text FROM kb.documents WHERE document_id = %s"
_HISTORY = (
    "SELECT inv.invoice_date, l.item_id, l.po_line_id, l.quantity FROM erp.invoices inv"
    " JOIN erp.invoice_lines l ON l.invoice_id = inv.invoice_id"
    " WHERE inv.vendor_id = %s AND l.line_kind = 'goods' ORDER BY inv.invoice_date, l.line_no"
)
_GROUPS = "SELECT item_id, product_group FROM erp.items WHERE item_id = ANY(%s)"
_DATES = (
    "SELECT case_date, invoice_received_date, scheduled_payment_run_date FROM cases.invoice_uploads"
    " WHERE case_id = %s ORDER BY uploaded_at DESC LIMIT 1"
)
_WEEKDAY = "SELECT payment_run_weekday FROM erp.company_settings WHERE settings_id = 1"
_USAGE = (
    # Model calls are counted as started attempts, so that an attempt cut off with its process counts too.
    "SELECT (SELECT count(*) FROM telemetry.trace_events WHERE case_id = %s AND kind = 'model_call_started')"
    " AS model_calls,"
    " (SELECT coalesce(sum((payload->>'input_tokens')::bigint + (payload->>'output_tokens')::bigint), 0)"
    " FROM telemetry.model_calls WHERE case_id = %s) AS model_tokens,"
    # Desk's own rows only: gate's page views and decisions (M6), the interrupt and the A2A frames of the vendor contact
    # (M7) are traced as tool calls too and are no request of the tool policy; the in-process meter counts none of
    # them either (ADR 0076). Nor is the recall of memory, the graph's first node (M8).
    " (SELECT count(*) FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'service' = 'desk'"
    " AND payload->>'node' IS DISTINCT FROM 'interrupt' AND payload->>'tool' IS DISTINCT FROM 'memory_recall'"
    " AND coalesce(payload->>'tool', '') NOT LIKE 'a2a.%%') AS tool_calls,"
    " (SELECT coalesce(sum((payload->>'latency_ms')::bigint), 0) FROM telemetry.model_calls WHERE case_id = %s"
    " AND payload->>'service' = 'desk') AS model_ms"
)


def _uuid(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


class PostgresAgentSource:
    """The agent's reads as desk_rw; the book and section text through the baseline's reads."""

    label = "thin agent reads (desk_rw, read-only)"

    def __init__(self, database: Database) -> None:
        self._database = database
        self._baseline = PostgresBaselineLedger(database)

    def _rows(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            return [dict(row) for row in connection.execute(sql, list(params)).fetchall()]

    def book(self, vendor_id: uuid.UUID, item_numbers: Sequence[str]) -> LedgerBook:
        return self._baseline.book(vendor_id, item_numbers)

    def section_text(self, section_id: uuid.UUID) -> SectionText | None:
        return self._baseline.section_text(section_id)

    def section_bodies(self, section_ids: Sequence[uuid.UUID]) -> list[SectionBody]:
        if not section_ids:
            return []
        return [
            SectionBody(
                section_id=_uuid(row["section_id"]),
                document_id=_uuid(row["document_id"]),
                section_number=str(row["section_number"]),
                heading=str(row["heading"]),
                ordinal=int(row["ordinal"]),
                body=str(row["body"]),
            )
            for row in self._rows(_BODIES, [list(section_ids)])
        ]

    def document_integrity(self, document_id: uuid.UUID) -> DocumentIntegrity | None:
        rows = self._rows(_INTEGRITY, [document_id])
        if not rows:
            return None
        text = str(rows[0]["full_text"])
        return DocumentIntegrity(
            document_id=_uuid(rows[0]["document_id"]),
            version_hash=str(rows[0]["version_hash"]),
            text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            text=text,
        )

    def confirmed_plan_facts(
        self,
        vendor: uuid.UUID,
        candidates: Sequence[uuid.UUID],
        invoice: InvoiceFacts,
        on: datetime.date | None = None,
    ) -> tuple[PlanningFact, ...]:
        return confirmed_facts(self._database, vendor, candidates, invoice, on)

    def order_by_number(self, number: str) -> tuple[uuid.UUID, str] | None:
        """Any purchase order of the ledger with exactly this number, whatever its vendor (M4: the number an
        invoice prints is loaded before code knows whether the order is the vendor's)."""
        rows = self._rows("SELECT po_id, po_number FROM erp.purchase_orders WHERE po_number = %s LIMIT 1", [number])
        return (_uuid(rows[0]["po_id"]), str(rows[0]["po_number"])) if rows else None

    def invoice_history(self, vendor_id: uuid.UUID) -> list[HistoryLine]:
        return [
            HistoryLine(
                invoice_date=row["invoice_date"],
                item_id=None if row["item_id"] is None else _uuid(row["item_id"]),
                po_line_id=None if row["po_line_id"] is None else _uuid(row["po_line_id"]),
                quantity=None if row["quantity"] is None else int(row["quantity"]),
            )
            for row in self._rows(_HISTORY, [vendor_id])
        ]

    def product_groups(self, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not item_ids:
            return {}
        return {_uuid(row["item_id"]): str(row["product_group"]) for row in self._rows(_GROUPS, [list(item_ids)])}

    def upload_dates(self, case_id: uuid.UUID) -> UploadDates | None:
        rows = self._rows(_DATES, [case_id])
        if not rows:
            return None
        row = rows[0]
        return UploadDates(row["case_date"], row["invoice_received_date"], row["scheduled_payment_run_date"])

    def payment_run_weekday(self) -> int | None:
        rows = self._rows(_WEEKDAY, [])
        return int(rows[0]["payment_run_weekday"]) if rows else None

    def case_usage(self, case_id: uuid.UUID) -> CaseUsage:
        row = self._rows(_USAGE, [case_id, case_id, case_id, case_id])[0]
        return CaseUsage(
            int(row["model_calls"]), int(row["model_tokens"]), int(row["tool_calls"]), int(row["model_ms"]) / 1000
        )
