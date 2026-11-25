"""Read-only database reports of the deployed skeleton, for a one-off execution of the migration job.

    python -m deploy.db_report grants          (check T-GATE-35)
    python -m deploy.db_report rows --case ID  (check T-GATE-33: the rows of one case)

The deployed database is reachable only through Cloud SQL's connector inside Cloud Run, and only the
migration job holds every role's password (its secrets). So these reports run as a one-off
execution of the existing job with its arguments replaced, which creates no resource:

    gcloud run jobs execute csci599-a4-migrate --args=python,-m,deploy.db_report,grants --wait ...

The image's entry point (deploy/launch.sh) runs the arguments instead of the migration. Each report
prints one JSON line, which Cloud Logging keeps; `python -m deploy.cloud.live grants` reads it back
and judges it. No URL, password or secret value is ever printed.

- grants: as migrator, db/catalog.py's compare() (the deployed grants of every role against the
  model of db/grants.py); for desk_rw and vendor_rw, the ADR 0037 measurements: CREATE on every
  schema, the role attributes, the memberships, and CONNECT, CREATE and TEMPORARY on every database
  of the server with a connection attempt, as the role, to every database on which it holds CONNECT
  (it creates nothing there); then db/catalog.py's run_probes(), each role logged in as itself,
  every statement in a transaction that is rolled back (the DDL attempts and desk_rw's money writes
  must fail with SQLSTATE 42501). Only the probes of desk_rw and vendor_rw, gate_rw's payment insert
  and any failed probe are printed, so that the line stays well inside Cloud Logging's entry size.
- rows: as eval_ro, the read-only role, the case's status and its count of payments, decisions,
  approval requests and outbox rows, and the total rows of those tables. It reads and writes nothing
  else.

The migrate image must carry this module and db/catalog.py (deploy/build_context.py stages them;
MIGRATE_DEPLOY_MODULES and DATABASE_MODULES there). psycopg is imported only when a report connects.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from db import apply, catalog, grants
from deploy import migrate

RECORD = "a4-db-report/1"
MEASURED_ROLES = ("desk_rw", "vendor_rw")
ATTRIBUTES = ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls", "rolcanlogin")
EVAL_ROLE = "eval_ro"
ROW_TABLES = ("cases.cases", "cases.approval_requests", "approvals.decisions", "approvals.outbox", "erp.payments")

DATABASE_RIGHTS = """
    SELECT d.datname,
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'CONNECT'),
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'CREATE'),
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'TEMPORARY')
    FROM pg_catalog.pg_database AS d
    ORDER BY d.datname
"""
SCHEMA_RIGHTS = """
    SELECT n.nspname, pg_catalog.has_schema_privilege(%(role)s, n.oid, 'CREATE')
    FROM pg_catalog.pg_namespace AS n
    ORDER BY n.nspname
"""
ROLE_ATTRIBUTES = f"SELECT {', '.join(ATTRIBUTES)} FROM pg_catalog.pg_roles WHERE rolname = %(role)s"
MEMBERSHIPS = """
    SELECT r.rolname
    FROM pg_catalog.pg_auth_members AS m
    JOIN pg_catalog.pg_roles AS r ON r.oid = m.roleid
    JOIN pg_catalog.pg_roles AS u ON u.oid = m.member
    WHERE u.rolname = %(role)s
    ORDER BY r.rolname
"""
CASE_ROWS = {
    "cases": "SELECT status FROM cases.cases WHERE case_id = %(case)s",
    "approval_requests": "SELECT count(*) FROM cases.approval_requests WHERE case_id = %(case)s",
    "decisions": "SELECT count(*) FROM approvals.decisions WHERE case_id = %(case)s",
    "outbox": "SELECT count(*) FROM approvals.outbox WHERE case_id = %(case)s",
    "payments": "SELECT count(*) FROM erp.payments WHERE case_id = %(case)s",
}

Attempt = Callable[[str, str], str | None]  # (role, database) -> None when accepted, else the SQLSTATE


def refused_by_rule(sqlstate: str | None) -> bool:
    """Whether a refused connection counts as the server keeping the role out (ADR 0037, item 2)."""
    return sqlstate is not None and (sqlstate.startswith("28") or sqlstate == catalog.DENIED)


def measure_role(conn: Any, role: str, application_database: str, attempt: Attempt) -> dict[str, Any]:
    """The ADR 0037 facts of one role, read as the observer, with the role's own connection attempts."""
    schema_create = sorted(str(name) for name, create in conn.execute(SCHEMA_RIGHTS, {"role": role}) if create)
    row = conn.execute(ROLE_ATTRIBUTES, {"role": role}).fetchone()
    attributes = None if row is None else dict(zip(ATTRIBUTES, (bool(value) for value in row), strict=True))
    memberships = [str(name) for (name,) in conn.execute(MEMBERSHIPS, {"role": role})]
    databases = []
    for name, can_connect, can_create, can_temporary in conn.execute(DATABASE_RIGHTS, {"role": role}):
        entry: dict[str, Any] = {
            "database": str(name),
            "application_database": str(name) == application_database,
            "connect": bool(can_connect),
            "create": bool(can_create),
            "temporary": bool(can_temporary),
            "attempted": bool(can_connect),
            "accepted": None,
            "sqlstate": None,
        }
        if can_connect:
            sqlstate = attempt(role, str(name))
            entry["accepted"] = sqlstate is None
            entry["sqlstate"] = sqlstate
        databases.append(entry)
    return {
        "schema_create": schema_create,
        "attributes": attributes,
        "memberships": memberships,
        "databases": databases,
    }


def kept_probe(probe: Mapping[str, Any]) -> bool:
    """The probes the judge needs, and every failed one."""
    gate_payment = probe.get("role") == "gate_rw" and probe.get("action") == "INSERT erp.payments"
    return probe.get("role") in MEASURED_ROLES or gate_payment or not probe.get("passed")


# A refused connection fails in the client before any result exists, so psycopg's error carries no
# SQLSTATE; the server's FATAL message names the refusal. Each phrase maps to the SQLSTATE the server
# logs for it (pg_hba rejection 28000, a failed password 28P01, no CONNECT right 42501). The message
# itself is never kept: it can name the host, which holds the project id on Cloud SQL.
SERVER_REFUSALS: tuple[tuple[str, str], ...] = (
    ("pg_hba.conf rejects connection", "28000"),
    ("password authentication failed", "28P01"),
    ("permission denied for database", "42501"),
)


def server_refusal(message: str) -> str | None:
    """The SQLSTATE of a refusal named in a connection error's message, or None."""
    for phrase, state in SERVER_REFUSALS:
        if phrase in message:
            return state
    return None


def _failure(error: Exception) -> str:
    state = getattr(error, "sqlstate", None)
    return f"SQLSTATE {state}" if state else type(error).__name__


def grants_report(settings: migrate.Settings) -> dict[str, Any]:
    import psycopg

    url = settings.admin_url()
    passwords = settings.role_passwords
    observer = apply.login_url(url, grants.MIGRATION_ROLE, passwords)

    def attempt(role: str, database: str) -> str | None:
        try:
            with psycopg.connect(
                apply.role_url(url, role, database, passwords.get(role)),
                autocommit=True,
                connect_timeout=apply.CONNECT_TIMEOUT_SECONDS,
            ) as session:
                session.execute("SELECT 1")
        except psycopg.Error as error:
            return error.sqlstate or server_refusal(str(error)) or type(error).__name__
        return None

    with apply.connect(observer) as conn:
        comparison = catalog.compare(conn, administrator=settings.admin_user)
        roles = {role: measure_role(conn, role, settings.database, attempt) for role in MEASURED_ROLES}
    probes = catalog.run_probes(
        {role: apply.login_url(url, role, passwords) for role in catalog.ROLES}, observer_url=observer
    )
    return {
        "mode": "grants",
        "database": settings.database,
        "administrator": settings.admin_user,
        "comparison": comparison,
        "roles": roles,
        "probes": {
            "failed": probes["failed"],
            "passed": probes["passed"],
            "total": len(probes["probes"]),
            "kept": [probe for probe in probes["probes"] if kept_probe(probe)],
        },
    }


def _count(conn: Any, query: str) -> int | None:
    row = conn.execute(query).fetchone()
    return None if row is None else int(row[0])


def rows_report(settings: migrate.Settings, case_id: uuid.UUID | None) -> dict[str, Any]:
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    report: dict[str, Any] = {"mode": "rows", "role": EVAL_ROLE, "case_id": str(case_id) if case_id else None}
    with apply.connect(reader) as conn:
        report["totals"] = {table: _count(conn, f"SELECT count(*) FROM {table}") for table in ROW_TABLES}
        if case_id is not None:
            found: dict[str, Any] = {}
            for key, query in CASE_ROWS.items():
                row = conn.execute(query, {"case": case_id}).fetchone()
                found[key] = None if row is None else (str(row[0]) if key == "cases" else int(row[0]))
            report["case"] = {"status": found.pop("cases"), **found}
    return report


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only reports of the deployed database (one JSON line).")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("grants", help="the deployed grants, the ADR 0037 facts and the role probes (T-GATE-35)")
    rows = modes.add_parser("rows", help="the rows of one case as eval_ro (T-GATE-33)")
    rows.add_argument("--case", type=uuid.UUID)
    arguments = parser.parse_args(argv)
    settings, problems = migrate.read_settings(os.environ if env is None else env)
    if settings is None:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "problems": problems}), flush=True)
        return 2
    try:
        report = grants_report(settings) if arguments.mode == "grants" else rows_report(settings, arguments.case)
    except ImportError as error:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": type(error).__name__}))
        return 1
    except (apply.ApplyError, grants.GrantsError) as error:
        # db/apply.py redacts the URL in its messages.
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": str(error)}))
        return 1
    except Exception as error:  # a psycopg error: its SQLSTATE only, never its text
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": _failure(error)}))
        return 1
    print(json.dumps({"record": RECORD, "ok": True, **report}, sort_keys=True, default=str), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
