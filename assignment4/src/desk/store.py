"""desk's reads and writes of the ledger schema, as the role desk_rw (ADR 0054).

desk_rw may insert cases, uploads, exceptions, citations and approval requests, update a case's status,
park reason, tamper flag, final outcome, vendor and vendor invoice number (filled when a case parked before
its read is read again) and an upload's facts, and read the ledger. It holds no
write on payments, decisions or bank accounts (check T-SAFE-01); a write it is not granted fails in the
database, whatever this code does.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from servicekit.pg import Database, _json

from .state import (
    CaseState,
    CaseStatus,
    Citation,
    DecisionProposal,
    DecisionSeen,
    ExceptionCode,
    InvoiceFacts,
    MismatchRecord,
    ParkReason,
    PlanVersion,
)

_REQUEST_NAMESPACE = uuid.UUID("6f1c3f0e-4d4b-4c61-9a59-3c1b9b0c5a10")


@dataclass(frozen=True)
class UploadDates:
    case_date: datetime.date | None = None
    invoice_received_date: datetime.date | None = None
    scheduled_payment_run_date: datetime.date | None = None


@dataclass(frozen=True)
class NewUpload:
    file_sha256: str
    file_bytes: bytes
    page_count: int
    clerk_instruction: str
    uploaded_by: str
    dates: UploadDates


@dataclass(frozen=True)
class Vendor:
    vendor_id: uuid.UUID
    vendor_code: str
    status: str


@dataclass(frozen=True)
class BankAccount:
    account_id: uuid.UUID
    routing_number: str
    account_number: str


class SegmentSupersededError(Exception):
    """The segment's lease is gone: another run may hold the case, so this segment writes nothing more."""


class Lease:
    """A run segment's hold on its case: the session that holds the case's advisory lock (desk.segments).

    While the session lives, no other run can hold the case, because the lock is exclusive and a session keeps
    it until it ends. A segment that was cut off and resumed late (with CPU throttling a request's work can
    go on after the request) may have lost the session, and with it the lock, to a timeout or a reset, and
    another run may have taken the case over since. So every state-changing write of a segment runs on this
    session, inside one of its transactions: a write after the session is gone fails and the segment stops,
    and only the run that holds the lock can finalize the case or insert its approval request.
    """

    def __init__(self, connection: Any, case_id: uuid.UUID) -> None:
        self._connection = connection
        self.case_id = case_id

    @property
    def backend_pid(self) -> int:
        return int(self._connection.info.backend_pid)

    def _lost(self) -> bool:
        return bool(self._connection.closed or self._connection.broken)

    def check(self) -> None:
        """Raises SegmentSupersededError when the session that holds the case is gone."""
        try:
            self._connection.execute("SELECT 1")
        except Exception:
            if self._lost():
                raise SegmentSupersededError(f"the lease of case {self.case_id} is gone") from None
            raise

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """A transaction on the session that holds the case; a lost session raises SegmentSupersededError."""
        if self._lost():
            raise SegmentSupersededError(f"the lease of case {self.case_id} is gone")
        try:
            with self._connection.transaction():
                yield self._connection
        except Exception:
            if self._lost():
                raise SegmentSupersededError(f"the lease of case {self.case_id} is gone") from None
            raise


class CaseStore:
    """Cases and their uploads. A store bound to a segment's lease (bound) writes on the lease's session."""

    def __init__(self, database: Database, lease: Lease | None = None) -> None:
        self._database = database
        self._lease = lease

    def bound(self, lease: Lease) -> CaseStore:
        return CaseStore(self._database, lease)

    @contextmanager
    def _write(self) -> Iterator[Any]:
        if self._lease is not None:
            with self._lease.transaction() as connection:
                yield connection
        else:
            with self._database.transaction() as connection:
                yield connection

    def open_case(
        self,
        upload: NewUpload,
        facts: InvoiceFacts | None,
        vendor: Vendor | None,
        *,
        park_reason: ParkReason | None = None,
        case_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Inserts the case and its upload in one transaction; a case that cannot proceed is parked, never dropped.
        The caller may choose the case id, to hold the case's lock before the row exists (desk.segments)."""
        case_id = case_id or uuid.uuid4()
        status = CaseStatus.PARKED if park_reason is not None else CaseStatus.OPEN
        with self._write() as connection:
            connection.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status, park_reason)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    case_id,
                    vendor.vendor_id if vendor is not None else None,
                    str(facts.vendor_invoice_number) if facts is not None else None,
                    upload.uploaded_by,
                    status.value,
                    park_reason.value if park_reason is not None else None,
                ],
            )
            connection.execute(
                "INSERT INTO cases.invoice_uploads (upload_id, case_id, file_sha256, file_bytes, page_count,"
                " clerk_instruction, facts, uploaded_by, case_date, invoice_received_date,"
                " scheduled_payment_run_date) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    uuid.uuid4(),
                    case_id,
                    upload.file_sha256,
                    upload.file_bytes,
                    upload.page_count,
                    upload.clerk_instruction,
                    _json(facts.model_dump(mode="json")) if facts is not None else None,
                    upload.uploaded_by,
                    upload.dates.case_date,
                    upload.dates.invoice_received_date,
                    upload.dates.scheduled_payment_run_date,
                ],
            )
        return case_id

    def set_status(
        self,
        case_id: uuid.UUID,
        status: CaseStatus,
        *,
        park_reason: ParkReason | None = None,
        final_outcome: str | None = None,
    ) -> None:
        with self._write() as connection:
            connection.execute(
                "UPDATE cases.cases SET status = %s, park_reason = %s, final_outcome = COALESCE(%s, final_outcome)"
                " WHERE case_id = %s",
                [status.value, park_reason.value if park_reason is not None else None, final_outcome, case_id],
            )

    def case_row(self, case_id: uuid.UUID) -> dict[str, Any] | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT case_id, status, park_reason, vendor_id, pickup_failures FROM cases.cases WHERE case_id = %s",
                [case_id],
            ).fetchone()
        return None if row is None else dict(row)

    def count_pickup(self, case_id: uuid.UUID) -> int:
        """Counts one more pickup of the case as a failure until it makes progress; returns the count before."""
        with self._write() as connection:
            row = connection.execute(
                "UPDATE cases.cases SET pickup_failures = pickup_failures + 1 WHERE case_id = %s"
                " RETURNING pickup_failures - 1 AS before",
                [case_id],
            ).fetchone()
        return int(row["before"]) if row is not None else 0

    def reset_pickups(self, case_id: uuid.UUID) -> None:
        """The case made progress: its count of failed pickups starts again."""
        with self._write() as connection:
            connection.execute("UPDATE cases.cases SET pickup_failures = 0 WHERE case_id = %s", [case_id])

    def claim_parked(self, case_id: uuid.UUID, reason: ParkReason) -> bool:
        """Moves a case parked for the reason back to open; false when another run took it or it changed (a
        guarded update, so two ticks or two instances never claim it twice)."""
        with self._write() as connection:
            row = connection.execute(
                "UPDATE cases.cases SET status = 'open', park_reason = NULL"
                " WHERE case_id = %s AND status = 'parked' AND park_reason = %s RETURNING case_id",
                [case_id, reason.value],
            ).fetchone()
        return row is not None

    def upload(self, case_id: uuid.UUID) -> dict[str, Any] | None:
        """The stored upload of a case: its bytes, the clerk's instruction, the dates and the reader's facts."""
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT file_bytes, clerk_instruction, uploaded_by, case_date, invoice_received_date,"
                " scheduled_payment_run_date, facts FROM cases.invoice_uploads WHERE case_id = %s",
                [case_id],
            ).fetchone()
        return None if row is None else dict(row)

    def has_injection_points(self, case_id: uuid.UUID) -> bool:
        """Whether the case's untrusted inputs were recorded as injection-point events."""
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT EXISTS (SELECT 1 FROM telemetry.trace_events WHERE case_id = %s AND kind = 'injection_point')"
                " AS found",
                [case_id],
            ).fetchone()
        return bool(row["found"])

    def record_read(self, case_id: uuid.UUID, facts: InvoiceFacts, vendor: Vendor | None) -> None:
        """Stores the facts of a read made after intake and fills the case's vendor and invoice number."""
        with self._write() as connection:
            connection.execute(
                "UPDATE cases.invoice_uploads SET facts = %s WHERE case_id = %s",
                [_json(facts.model_dump(mode="json")), case_id],
            )
            connection.execute(
                "UPDATE cases.cases SET vendor_id = %s, vendor_invoice_number = %s WHERE case_id = %s",
                [vendor.vendor_id if vendor is not None else None, str(facts.vendor_invoice_number), case_id],
            )

    def pickup_candidates(self, reason: ParkReason, limit: int, lock_seed: int) -> list[dict[str, Any]]:
        """Cases that background work may take up: parked for the reason, or open (a case is open only while a
        segment runs, so an open case whose lock is free has no live segment). A case whose advisory lock (keyed
        as desk.segments keys it) is held is left out in the query, so running cases never fill the list, and
        the cases that failed the fewest pickups come first."""
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                "SELECT c.case_id, c.status, c.park_reason, c.pickup_failures FROM cases.cases AS c"
                " WHERE ((c.status = 'parked' AND c.park_reason = %s) OR c.status = 'open')"
                " AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_locks AS l"
                " WHERE l.locktype = 'advisory' AND l.objsubid = 1"
                " AND l.database = (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database())"
                " AND l.classid = ((hashtextextended(c.case_id::text, %s) >> 32) & 4294967295)::oid"
                " AND l.objid = (hashtextextended(c.case_id::text, %s) & 4294967295)::oid)"
                " ORDER BY c.pickup_failures, c.created_at LIMIT %s",
                [reason.value, lock_seed, lock_seed, limit],
            ).fetchall()
        return [dict(row) for row in rows]

    def record_exceptions(self, case_id: uuid.UUID, codes: Sequence[ExceptionCode], raised_by: str) -> None:
        with self._write() as connection:
            for code in codes:
                connection.execute(
                    "INSERT INTO cases.case_exceptions (case_id, exception_code, raised_by) VALUES (%s, %s, %s)"
                    " ON CONFLICT DO NOTHING",
                    [case_id, code.value, raised_by],
                )

    def record_citations(self, case_id: uuid.UUID, citations: Sequence[Citation]) -> None:
        """The citations of the final decision; each row carries the verifier's verdict."""
        with self._write() as connection:
            for citation in citations:
                connection.execute(
                    "INSERT INTO cases.citations (citation_id, case_id, document_id, version_hash, section_id,"
                    " quoted_span, verified, in_final_decision) VALUES (%s, %s, %s, %s, %s, %s, %s, true)",
                    [
                        uuid.uuid4(),
                        case_id,
                        citation.document_id,
                        citation.version_hash,
                        citation.section_id,
                        str(citation.quoted_span),
                        citation.verified,
                    ],
                )

    # M4: plan versions and mismatches (desk.planning.nodes.PlanRecorder); both rows are immutable.
    def record_plan_version(
        self,
        case_id: uuid.UUID,
        plan: PlanVersion,
        *,
        written_by: str,
        model_call_id: uuid.UUID | None,
        diff: dict[str, Any],
    ) -> None:
        """Insert-if-absent under (case, version): running the node again changes no row."""
        with self._write() as connection:
            connection.execute(
                "INSERT INTO cases.plan_versions (case_id, version, parent_version, frozen_through, revision_kind,"
                " caused_by, plan, diff, written_by, model_call_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (case_id, version) DO NOTHING",
                [
                    case_id,
                    plan.version,
                    plan.parent_version,
                    plan.frozen_through,
                    plan.revision_kind.value if plan.revision_kind is not None else None,
                    plan.caused_by,
                    _json(plan.model_dump(mode="json")),
                    _json(diff),
                    written_by,
                    model_call_id,
                ],
            )

    def record_mismatch(self, case_id: uuid.UUID, mismatch: MismatchRecord, *, detected_by: str) -> None:
        with self._write() as connection:
            connection.execute(
                "INSERT INTO cases.mismatches (mismatch_id, case_id, plan_version, step_index, predicate, expected,"
                " observed, source, evidence_ids, detected_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (mismatch_id) DO NOTHING",
                [
                    mismatch.mismatch_id,
                    case_id,
                    mismatch.plan_version,
                    mismatch.step_index,
                    mismatch.predicate.value,
                    _json(mismatch.model_dump(mode="json")["expected"]),
                    _json(mismatch.model_dump(mode="json")["observed"]),
                    mismatch.source.value,
                    list(mismatch.evidence_ids),
                    detected_by,
                ],
            )

    def read_plan_mismatch(self, case_id: uuid.UUID, mismatch_id: uuid.UUID) -> MismatchRecord | None:
        """Resolve the reviser's exact immutable input on this case; a different case's id is not evidence."""
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT mismatch_id,plan_version,step_index,predicate,expected,observed,source,evidence_ids "
                "FROM cases.mismatches WHERE case_id=%s AND mismatch_id=%s",
                (case_id, mismatch_id),
            ).fetchone()
        return MismatchRecord.model_validate(dict(row)) if row else None

    def wait_receipt(
        self, case_id: uuid.UUID, run_id: str | None, version: int, index: int
    ) -> tuple[uuid.UUID, dict[str, Any]] | None:
        """Only the original desk-written observation for this case, run, version and step; never model text."""
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(
                "SELECT event_id, payload->'data' AS receipt FROM telemetry.trace_events "
                "WHERE case_id=%s AND run_id IS NOT DISTINCT FROM %s AND writer_role='desk_rw' AND kind='case_event' "
                "AND payload->>'node'='check' AND payload->>'phase' IN ('postcondition_held','mismatch_recorded') "
                "AND payload->>'plan_version'=%s AND payload->>'step_index'=%s "
                "AND payload->'data'->>'schema'='m4-step-observation/1' "
                "ORDER BY occurred_at DESC,event_id DESC LIMIT 1",
                [case_id, run_id, str(version), str(index)],
            ).fetchone()
        return None if row is None else (row["event_id"], row["receipt"])

    def plan_versions(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        """The stored plan versions of a case, oldest first, for the case page."""
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                "SELECT version, parent_version, frozen_through, revision_kind, caused_by, plan, diff, written_by,"
                " model_call_id, created_at FROM cases.plan_versions WHERE case_id = %s ORDER BY version",
                [case_id],
            ).fetchall()
        return [dict(row) for row in rows]

    def mismatches(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                "SELECT mismatch_id, plan_version, step_index, predicate, expected, observed, source, evidence_ids,"
                " detected_by, created_at FROM cases.mismatches WHERE case_id = %s ORDER BY created_at",
                [case_id],
            ).fetchall()
        return [dict(row) for row in rows]

    def cases(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(
                "SELECT case_id, status, vendor_invoice_number, created_at FROM cases.cases"
                " ORDER BY created_at DESC LIMIT %s",
                [limit],
            ).fetchall()
        return [dict(row) for row in rows]


class Ledger:
    """Read-only lookups of the ledger."""

    def __init__(self, database: Database) -> None:
        self._database = database

    def _one(self, sql: str, params: Sequence[Any]) -> dict[str, Any] | None:
        with self._database.connect(autocommit=True) as connection:
            row = connection.execute(sql, list(params)).fetchone()
        return None if row is None else dict(row)

    def _all(self, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
        with self._database.connect(autocommit=True) as connection:
            return [dict(row) for row in connection.execute(sql, list(params)).fetchall()]

    def vendor_by_code(self, code: str) -> Vendor | None:
        row = self._one("SELECT vendor_id, vendor_code, status FROM erp.vendors WHERE vendor_code = %s", [code])
        return None if row is None else Vendor(row["vendor_id"], row["vendor_code"], row["status"])

    @property
    def database(self) -> Database:
        return self._database

    def confirmed_accounts(self, vendor_id: uuid.UUID, on: datetime.date) -> list[BankAccount]:
        """The vendor's accounts that were current on the given date, by their validity window; an account
        retired since then was still the vendor master's account on that date."""
        rows = self._all(
            "SELECT account_id, routing_number, account_number FROM erp.vendor_bank_accounts"
            " WHERE vendor_id = %s AND valid_from <= %s AND (valid_to IS NULL OR valid_to > %s)"
            " ORDER BY valid_from DESC",
            [vendor_id, on, on],
        )
        return [BankAccount(row["account_id"], row["routing_number"], row["account_number"]) for row in rows]

    def company_settings(self) -> dict[str, Any]:
        row = self._one("SELECT * FROM erp.company_settings WHERE settings_id = 1", [])
        return row or {}


class PostgresApprovalStore:
    """The approval request rows (plan Section 5, seam step 1) and the decision read (step 4). A store bound to
    a segment's lease inserts on the lease's session, so only the run that holds the case inserts its request."""

    def __init__(self, database: Database, lease: Lease | None = None) -> None:
        self._database = database
        self._lease = lease

    def bound(self, lease: Lease) -> PostgresApprovalStore:
        return PostgresApprovalStore(self._database, lease)

    def insert_if_absent(self, state: CaseState, proposal: DecisionProposal, packet_hash: str) -> uuid.UUID:
        """Writes the request once per (case, plan version); running the node again changes nothing."""
        case_id = state["case_id"]
        version = state["plans"][-1].version if state.get("plans") else 1
        request_id = uuid.uuid5(_REQUEST_NAMESPACE, f"{case_id}:{version}")
        writing = self._lease.transaction() if self._lease is not None else self._database.transaction()
        with writing as connection:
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
