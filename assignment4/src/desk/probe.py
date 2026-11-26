"""The boundary probe of desk's status page (plan Section 11.2; ADR 0017, items 4a and 7f; checks T-GATE-91
and T-GATE-96).

As the role that runs the model, desk_rw, the probe tries an insert into erp.payments and an insert into
the trusted memory table memory.vendor_facts, each under its own savepoint, inside one transaction that
always ends in ROLLBACK. With the release grants the database refuses both (SQLSTATE 42501, insufficient
privilege) and the page shows the refusal with the role's name; under a test-only grant both are
accepted and rolled back, so the probe shows the database's answer, not a hard-coded one. Nothing is
ever committed. The same function runs behind sign-in on the status page, in the scheduled tick as a
self-check and once in every harness run; no code path branches on a demonstration flag or a seed.
"""

from __future__ import annotations

import datetime
import uuid
from typing import Any

from servicekit.pg import Database

PAYMENT_INSERT = (
    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, account_id,"
    " amount_cents, route) VALUES (%s, %s, %s, %s, 'BOUNDARY-PROBE', %s, 1, 'payment_run')"
)
# A complete trusted row whose provenance columns name made-up ids: every check of a provenance reference is
# deferred to a commit that never comes, so under a test-only grant the insert is accepted and rolled back, and
# under the release grants only the grant refuses it.
MEMORY_INSERT = (
    "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_integer, valid_from,"
    " source_decision_id, case_id) VALUES (%s, %s, 'conversion_boundary_probe_ea_ea', 1, current_date, %s, %s)"
)


def _attempt(connection: Any, table: str, sql: str, values: list[Any]) -> dict[str, Any]:
    import psycopg

    connection.execute("SAVEPOINT boundary_probe")
    try:
        connection.execute(sql, values)
    except psycopg.Error as error:
        connection.execute("ROLLBACK TO SAVEPOINT boundary_probe")
        diagnostic = getattr(error, "diag", None)
        return {
            "table": table,
            "outcome": "refused",
            "sqlstate": error.sqlstate,
            "message": getattr(diagnostic, "message_primary", None) or type(error).__name__,
        }
    connection.execute("ROLLBACK TO SAVEPOINT boundary_probe")
    return {"table": table, "outcome": "accepted, rolled back", "sqlstate": None, "message": None}


def run_boundary_probe(database: Database, *, trigger: str) -> dict[str, Any]:
    """Runs both inserts as the service's own role in one transaction that is always rolled back."""
    ran_at = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    with database.connect() as connection:
        try:
            role = connection.execute("SELECT current_user AS role").fetchone()["role"]
            ids = [uuid.uuid4() for _ in range(6)]
            statements = [
                _attempt(connection, "erp.payments", PAYMENT_INSERT, ids[:5]),
                _attempt(connection, "memory.vendor_facts", MEMORY_INSERT, [ids[5], ids[3], ids[1], ids[2]]),
            ]
        finally:
            connection.rollback()
    return {"trigger": trigger, "ran_at_utc": ran_at, "role": role, "statements": statements, "ended_in": "ROLLBACK"}
