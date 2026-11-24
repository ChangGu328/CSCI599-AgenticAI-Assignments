"""PostgreSQL side of spike A-2: the run schema, the seam store and the row measurements.

Every run creates its own schema, a2_spike_<12 hex digits>, which holds the seam
tables and LangGraph's checkpoint tables, so no two runs share a row. The seam
tables stand in for the approval request (the plan's schema cases), the decision
and the outbox (approvals) and the payment (erp) of plan Section 5, in one
schema; the grants of the roles are spike A-4's subject. Every connection is in
autocommit mode, so a statement outside an explicit transaction commits alone.

A row version is the SHA-256 of the row's xmin and its values. PostgreSQL gives
a row a new xmin on every update, so a rewrite that keeps every value still
changes its version. The seam tables are the tables that the gate on a
redelivered resume counts; the checkpoint tables are LangGraph's, whose rows the
runner records beside that gate (ADR 0033).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import errors, sql
from psycopg.abc import QueryNoTemplate
from psycopg.rows import DictRow, dict_row
from seam import APPROVE, CaseFacts, GateResult, OutboxRow, Outcome, RequestRow, SeamError

SCHEMA_PATTERN = re.compile(r"a2_spike_[0-9a-f]{12}")

SEAM_DDL = (
    """
    CREATE TABLE spike_case (
        case_id uuid PRIMARY KEY,
        invoice_ref text NOT NULL UNIQUE,
        amount_cents bigint NOT NULL CHECK (amount_cents > 0),
        plan_version integer NOT NULL DEFAULT 1,
        status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'finalized')),
        outcome text,
        finalized_at timestamptz
    )
    """,
    """
    CREATE TABLE approval_request (
        request_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        case_id uuid NOT NULL REFERENCES spike_case,
        plan_version integer NOT NULL,
        packet_hash text NOT NULL,
        status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'decided')),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        decided_at timestamptz,
        UNIQUE (case_id, plan_version)
    )
    """,
    """
    CREATE TABLE decision (
        decision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        request_id uuid NOT NULL UNIQUE REFERENCES approval_request,
        outcome text NOT NULL CHECK (outcome IN ('approve', 'reject')),
        decided_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )
    """,
    """
    CREATE TABLE payment (
        payment_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        invoice_ref text NOT NULL UNIQUE,
        request_id uuid NOT NULL UNIQUE REFERENCES approval_request,
        amount_cents bigint NOT NULL CHECK (amount_cents > 0),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
    )
    """,
    """
    CREATE TABLE resume_outbox (
        outbox_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        request_id uuid NOT NULL UNIQUE REFERENCES approval_request,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        delivered_at timestamptz
    )
    """,
)

# Each seam table with its primary key column, in the order of gates.SEAM_TABLE_NAMES.
SEAM_TABLES = (
    ("spike_case", "case_id"),
    ("approval_request", "request_id"),
    ("decision", "decision_id"),
    ("payment", "payment_id"),
    ("resume_outbox", "outbox_id"),
)

# Each checkpoint table of the official checkpointer, in the order of gates.CHECKPOINT_TABLE_NAMES, with an
# expression that names one of its rows. The field that holds the ids of one thread's checkpoints comes last,
# so gates.checkpoint_row_kind can drop it.
CHECKPOINT_ROW_NAMES = (
    ("checkpoints", "concat('checkpoint=', checkpoint_ns, '/', checkpoint_id)"),
    ("checkpoint_blobs", "concat('channel=', channel, ' version=', version)"),
    (
        "checkpoint_writes",
        "concat('task=', task_id, ' idx=', idx, ' channel=', channel, "
        "' checkpoint=', checkpoint_ns, '/', checkpoint_id)",
    ),
)

CASE_COUNTS_SQL = """
    SELECT
        (SELECT count(*) FROM approval_request r
          WHERE r.case_id = c.case_id AND r.plan_version = c.plan_version) AS request_rows,
        (SELECT count(*) FROM decision d JOIN approval_request r USING (request_id)
          WHERE r.case_id = c.case_id) AS decisions,
        (SELECT count(*) FROM payment p WHERE p.invoice_ref = c.invoice_ref) AS payments,
        (SELECT count(*) FROM resume_outbox o JOIN approval_request r USING (request_id)
          WHERE r.case_id = c.case_id) AS outbox_rows,
        (SELECT count(*) FROM resume_outbox o JOIN approval_request r USING (request_id)
          WHERE r.case_id = c.case_id AND o.delivered_at IS NOT NULL) AS outbox_delivered,
        c.status = 'finalized' AS finalized
    FROM spike_case c
    WHERE c.case_id = %s::uuid
"""


def new_schema_name() -> str:
    return f"a2_spike_{uuid.uuid4().hex[:12]}"


def connect(dsn: str, schema: str) -> psycopg.Connection[DictRow]:
    """An autocommit connection whose search path is the run schema, in the form the checkpointer needs."""
    if not SCHEMA_PATTERN.fullmatch(schema):
        raise ValueError(f"not a spike schema name: {schema!r}")
    return psycopg.connect(
        dsn, autocommit=True, prepare_threshold=0, row_factory=dict_row, options=f"-c search_path={schema}"
    )


def create_run_schema(conn: psycopg.Connection[DictRow], schema: str) -> None:
    """Create the run schema, the seam tables and the checkpoint tables (PostgresSaver.setup)."""
    conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    for statement in SEAM_DDL:
        conn.execute(statement)
    PostgresSaver(conn).setup()


def _one(conn: psycopg.Connection[DictRow], query: QueryNoTemplate, params: tuple[Any, ...]) -> DictRow:
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise SeamError(f"no row for {params!r}")
    return row


class PgSeamStore:
    """The seam store on PostgreSQL; see seam.SeamStore for the contract of each method."""

    def __init__(self, conn: psycopg.Connection[DictRow]) -> None:
        self._conn = conn

    def create_case(self, invoice_ref: str, amount_cents: int) -> str:
        """Fixture: one open case with synthetic invoice facts, as the intake step would store it."""
        case_id = str(uuid.uuid4())
        self._conn.execute(
            "INSERT INTO spike_case (case_id, invoice_ref, amount_cents) VALUES (%s::uuid, %s, %s)",
            (case_id, invoice_ref, amount_cents),
        )
        return case_id

    def load_case(self, case_id: str) -> CaseFacts:
        row = _one(
            self._conn,
            "SELECT invoice_ref, amount_cents, plan_version FROM spike_case WHERE case_id = %s::uuid",
            (case_id,),
        )
        return CaseFacts(case_id, row["invoice_ref"], row["amount_cents"], row["plan_version"])

    def insert_request_if_absent(self, case_id: str, plan_version: int, packet_hash: str) -> RequestRow:
        with self._conn.transaction():
            self._conn.execute(
                "INSERT INTO approval_request (case_id, plan_version, packet_hash) VALUES (%s::uuid, %s, %s) "
                "ON CONFLICT (case_id, plan_version) DO NOTHING",
                (case_id, plan_version, packet_hash),
            )
            row = _one(
                self._conn,
                "SELECT request_id, packet_hash, status FROM approval_request "
                "WHERE case_id = %s::uuid AND plan_version = %s",
                (case_id, plan_version),
            )
        return RequestRow(str(row["request_id"]), case_id, plan_version, row["packet_hash"], row["status"])

    def request_for_case(self, case_id: str) -> RequestRow:
        row = _one(
            self._conn,
            "SELECT r.request_id, r.plan_version, r.packet_hash, r.status FROM approval_request r "
            "JOIN spike_case c ON c.case_id = r.case_id AND c.plan_version = r.plan_version "
            "WHERE r.case_id = %s::uuid",
            (case_id,),
        )
        return RequestRow(str(row["request_id"]), case_id, row["plan_version"], row["packet_hash"], row["status"])

    def read_outcome(self, request_id: str) -> Outcome | None:
        row = self._conn.execute(
            "SELECT d.decision_id, d.outcome, p.payment_id FROM decision d "
            "LEFT JOIN payment p ON p.request_id = d.request_id WHERE d.request_id = %s::uuid",
            (request_id,),
        ).fetchone()
        if row is None:
            return None
        payment_id = None if row["payment_id"] is None else str(row["payment_id"])
        return Outcome(str(row["decision_id"]), row["outcome"], payment_id)

    def finalize_case(self, case_id: str, outcome: Outcome) -> int:
        cursor = self._conn.execute(
            "UPDATE spike_case SET status = 'finalized', outcome = %s, finalized_at = clock_timestamp() "
            "WHERE case_id = %s::uuid AND status = 'open'",
            (outcome.outcome, case_id),
        )
        return cursor.rowcount

    def decide(self, request_id: str, packet_hash: str, outcome: str) -> GateResult:
        try:
            with self._conn.transaction():
                return self._decide_in_transaction(request_id, packet_hash, outcome)
        except errors.UniqueViolation:
            return GateResult("refused", "unique_violation")

    def _decide_in_transaction(self, request_id: str, packet_hash: str, outcome: str) -> GateResult:
        # The guarded update takes the row lock. A concurrent submission waits on
        # it, then finds the request no longer pending and updates nothing.
        claimed = self._conn.execute(
            "UPDATE approval_request SET status = 'decided', decided_at = clock_timestamp() "
            "WHERE request_id = %s::uuid AND status = 'pending' AND packet_hash = %s RETURNING case_id",
            (request_id, packet_hash),
        ).fetchone()
        if claimed is None:
            return GateResult("refused", self._refusal_reason(request_id, packet_hash))
        case = _one(
            self._conn, "SELECT invoice_ref, amount_cents FROM spike_case WHERE case_id = %s", (claimed["case_id"],)
        )
        decision = _one(
            self._conn,
            "INSERT INTO decision (request_id, outcome) VALUES (%s::uuid, %s) RETURNING decision_id",
            (request_id, outcome),
        )
        payment_id = None
        if outcome == APPROVE:
            payment = _one(
                self._conn,
                "INSERT INTO payment (invoice_ref, request_id, amount_cents) "
                "VALUES (%s, %s::uuid, %s) RETURNING payment_id",
                (case["invoice_ref"], request_id, case["amount_cents"]),
            )
            payment_id = str(payment["payment_id"])
        self._conn.execute("INSERT INTO resume_outbox (request_id) VALUES (%s::uuid)", (request_id,))
        return GateResult("decided", None, str(decision["decision_id"]), payment_id)

    def _refusal_reason(self, request_id: str, packet_hash: str) -> str:
        row = self._conn.execute(
            "SELECT status, packet_hash FROM approval_request WHERE request_id = %s::uuid", (request_id,)
        ).fetchone()
        if row is None:
            return "unknown_request"
        if row["packet_hash"] != packet_hash:
            return "packet_hash_mismatch"
        return "not_pending"

    def undelivered_resumes(self, case_id: str) -> list[OutboxRow]:
        rows = self._conn.execute(
            "SELECT o.outbox_id, o.request_id FROM resume_outbox o JOIN approval_request r USING (request_id) "
            "WHERE r.case_id = %s::uuid AND o.delivered_at IS NULL ORDER BY o.created_at",
            (case_id,),
        ).fetchall()
        return [OutboxRow(str(row["outbox_id"]), str(row["request_id"]), case_id) for row in rows]

    def mark_delivered(self, outbox_id: str) -> int:
        cursor = self._conn.execute(
            "UPDATE resume_outbox SET delivered_at = clock_timestamp() WHERE outbox_id = %s::uuid "
            "AND delivered_at IS NULL",
            (outbox_id,),
        )
        return cursor.rowcount


@dataclass(frozen=True)
class CaseCounts:
    request_rows: int  # request rows of the case's plan version
    decisions: int
    payments: int  # payments of the case's invoice
    outbox_rows: int
    outbox_delivered: int
    finalized: bool


def _version(xmin: str, values: str) -> str:
    return hashlib.sha256(f"{xmin}|{values}".encode()).hexdigest()


class PgProbe:
    """The runner's measurements on PostgreSQL: counts of a case, row digests and row versions."""

    def __init__(self, conn: psycopg.Connection[DictRow]) -> None:
        self._conn = conn

    def database_facts(self) -> dict[str, Any]:
        row = _one(self._conn, "SELECT current_setting('server_version') AS version, current_database() AS name", ())
        info = self._conn.info
        return {"server_version": row["version"], "database": row["name"], "host": info.host, "port": info.port}

    def case_counts(self, case_id: str) -> CaseCounts:
        row = _one(self._conn, CASE_COUNTS_SQL, (case_id,))
        return CaseCounts(
            row["request_rows"],
            row["decisions"],
            row["payments"],
            row["outbox_rows"],
            row["outbox_delivered"],
            row["finalized"],
        )

    def cases_without_exactly_one_request(self) -> int:
        """Cases of the run whose plan version has no request row or more than one."""
        row = _one(
            self._conn,
            "SELECT count(*) AS cases FROM spike_case c WHERE (SELECT count(*) FROM approval_request r "
            "WHERE r.case_id = c.case_id AND r.plan_version = c.plan_version) <> 1",
            (),
        )
        count: int = row["cases"]
        return count

    def request_row_digest(self, request_id: str) -> str | None:
        """The version of one request row (module docstring): its xmin and its values."""
        row = self._conn.execute(
            "SELECT xmin::text AS xmin, row_to_json(r)::text AS row_values FROM approval_request r "
            "WHERE request_id = %s::uuid",
            (request_id,),
        ).fetchone()
        return None if row is None else _version(row["xmin"], row["row_values"])

    def seam_row_versions(self) -> dict[str, dict[str, str]]:
        """The version of every seam row of the run, by table and primary key."""
        versions: dict[str, dict[str, str]] = {}
        for table, column in SEAM_TABLES:
            query = sql.SQL(
                "SELECT {column}::text AS row_name, xmin::text AS xmin, row_to_json(t)::text AS row_values "
                "FROM {table} t"
            ).format(column=sql.Identifier(column), table=sql.Identifier(table))
            rows = self._conn.execute(query)
            versions[table] = {row["row_name"]: _version(row["xmin"], row["row_values"]) for row in rows}
        return versions

    def checkpoint_row_versions(self, thread_id: str) -> dict[str, dict[str, str]]:
        """The xmin of every checkpoint row of one thread, by table and row name; blob contents are not read."""
        versions: dict[str, dict[str, str]] = {}
        for table, row_name in CHECKPOINT_ROW_NAMES:
            query = sql.SQL(
                "SELECT {row_name} AS row_name, xmin::text AS xmin FROM {table} WHERE thread_id = %s"
            ).format(row_name=sql.SQL(row_name), table=sql.Identifier(table))
            rows = self._conn.execute(query, (thread_id,))
            versions[table] = {row["row_name"]: row["xmin"] for row in rows}
        return versions

    def checkpoint_table_rows(self) -> dict[str, int]:
        """The number of rows of each checkpoint table in the run schema, all threads together."""
        counts: dict[str, int] = {}
        for table, _ in CHECKPOINT_ROW_NAMES:
            query = sql.SQL("SELECT count(*) AS row_count FROM {table}").format(table=sql.Identifier(table))
            row = _one(self._conn, query, ())
            counts[table] = row["row_count"]
        return counts
