"""The one-off migration job of spike A-4: bootstrap, schemas, grants and checkpointer setup.

It runs as the migration role in its own Cloud Run job (`python -m cloudspike.db_roles.migrate`),
so the service roles never run DDL: desk_rw and gate_rw are created here with LOGIN and nothing
more. It also creates the A2A task store table, which gate then uses with table creation off, and
the connection census function. Two steps are attempts whose outcome is recorded either way: the
revocation of PUBLIC's CONNECT and TEMPORARY on the other databases (each is tried, then what
PUBLIC keeps is read back), and the privileges of pg_read_all_stats for the census, granted only
when the migration role lacks them and Cloud SQL lets it. The job prints one JSON line, which
Cloud Logging keeps, and stores the same outcomes in spike_meta.migration_runs; no password appears
in either, and a failed statement is reported by its step and SQLSTATE only, since a role statement
carries a password.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

import psycopg
from a2a.server.tasks import DatabaseTaskStore
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from sqlalchemy.exc import SQLAlchemyError

from .. import names
from ..database import connect_kwargs, task_store_engine
from ..settings import DatabaseSettings, database_from_env
from . import schema

RECORD_KIND = "a4-migration"


class MigrationError(RuntimeError):
    def __init__(self, step: str, sqlstate: str | None) -> None:
        super().__init__(f"{step}: failed" + (f" with SQLSTATE {sqlstate}" if sqlstate else ""))
        self.step = step
        self.sqlstate = sqlstate


def _sqlstate(error: Exception) -> str | None:
    if isinstance(error, psycopg.Error):
        return error.sqlstate
    original = getattr(error, "orig", None)  # SQLAlchemy wraps the driver's error
    value = getattr(original, "sqlstate", None)
    return str(value) if value else None


def _guarded(step: str, action: Callable[[], object], done: list[str]) -> None:
    """Runs one step; a database error becomes a MigrationError without the statement's text."""
    try:
        action()
    except (psycopg.Error, SQLAlchemyError) as error:
        raise MigrationError(step, _sqlstate(error)) from None
    done.append(step)


def _connect(
    db: DatabaseSettings, *, dbname: str | None = None, search_path: str | None = None
) -> psycopg.Connection[DictRow]:
    return psycopg.connect(
        **connect_kwargs(db, dbname=dbname, search_path=search_path),
        autocommit=True,
        row_factory=dict_row,
        prepare_threshold=0,
    )


def _execute_all(conn: psycopg.Connection[DictRow], statements: Iterable[str | schema.Statement]) -> None:
    for statement in statements:
        conn.execute(statement)


def _ensure_database(conn: psycopg.Connection[DictRow], name: str) -> None:
    if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def _ensure_roles(conn: psycopg.Connection[DictRow], passwords: Mapping[str, str]) -> None:
    for role in schema.SERVICE_ROLES:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None
        conn.execute(schema.role_statement(role, passwords[role], exists=exists))


def _set_up_checkpointer(conn: psycopg.Connection[DictRow]) -> None:
    PostgresSaver(conn).setup()


async def _create_task_table(db: DatabaseSettings) -> None:
    engine = task_store_engine(db, pool_size=1)
    try:
        await DatabaseTaskStore(engine, create_table=True, table_name=schema.TASK_TABLE).initialize()
    finally:
        await engine.dispose()


def _attempt(conn: psycopg.Connection[DictRow], statement: str | schema.Statement) -> str:
    """Runs a statement that may be refused; "ok" or the SQLSTATE (autocommit: nothing is left open)."""
    try:
        conn.execute(statement)
    except psycopg.Error as error:
        return error.sqlstate or "unknown"
    return "ok"


def public_database_rights(conn: psycopg.Connection[DictRow], database: str) -> list[str]:
    """The rights PUBLIC holds on a database, read from its ACL."""
    row = conn.execute(schema.PUBLIC_DATABASE_RIGHTS_SQL, (database,)).fetchone()
    return sorted(str(item) for item in (row["kept"] if row else None) or [])


def restrict_public_database_rights(conn: psycopg.Connection[DictRow], own_database: str) -> list[dict[str, Any]]:
    """Tries to revoke PUBLIC's CONNECT and TEMPORARY on every other database that accepts
    connections (PUBLIC lost all its rights on the spike database in an earlier step), then reads
    back, for every such database, what PUBLIC keeps: whatever is left is recorded."""
    rows = conn.execute(schema.CONNECTABLE_DATABASES_SQL).fetchall()
    outcomes = []
    for database in sorted(str(row["datname"]) for row in rows):
        if database == own_database:
            revoke = "REVOKE ALL ran in an earlier step"
        else:
            revoke = _attempt(conn, schema.revoke_public_database_rights(database))
        kept = public_database_rights(conn, database)
        outcomes.append({"database": database, "revoke": revoke, "public_keeps": kept})
    return outcomes


def _reads_all_stats(conn: psycopg.Connection[DictRow]) -> bool:
    row = conn.execute(schema.READS_ALL_STATS_SQL).fetchone()
    return bool(row and row["reads_all_stats"])


def ensure_census_observer(conn: psycopg.Connection[DictRow]) -> dict[str, Any]:
    """The census function runs with the rights of this role, which needs the privileges of
    pg_read_all_stats to see the type of every role's sessions. They are granted only when the role
    lacks them, and only if Cloud SQL lets it; the outcome is recorded either way. Without them the
    census still counts every session by role and database, and the probe counts a session of
    hidden type as a client session."""
    before = _reads_all_stats(conn)
    grant = "not needed" if before else _attempt(conn, schema.GRANT_READ_ALL_STATS)
    return {
        "observer": "the role that ran this migration",
        "reads_all_stats_before": before,
        "grant_pg_read_all_stats": grant,
        "reads_all_stats": before or _reads_all_stats(conn),
    }


def run_migration(db: DatabaseSettings, passwords: Mapping[str, str], execution: str) -> dict[str, Any]:
    started = datetime.now(UTC)
    done: list[str] = []
    outcomes: dict[str, Any] = {}
    with _connect(db, dbname="postgres") as conn:
        _guarded("create the database", lambda: _ensure_database(conn, db.name), done)
    with _connect(db) as conn:

        def restrict() -> None:
            outcomes["public_database_rights"] = restrict_public_database_rights(conn, db.name)

        def observe() -> None:
            outcomes["census_observer"] = ensure_census_observer(conn)

        _guarded("create the vector extension", lambda: conn.execute("CREATE EXTENSION IF NOT EXISTS vector"), done)
        _guarded("create or update the service roles", lambda: _ensure_roles(conn, passwords), done)
        _guarded(
            "revoke the defaults of PUBLIC and create the schemas",
            lambda: _execute_all(conn, schema.database_statements(db.name)),
            done,
        )
        _guarded("create the tables", lambda: _execute_all(conn, schema.TABLES), done)
        _guarded("create the connection census function", lambda: _execute_all(conn, schema.FUNCTIONS), done)
        _guarded("revoke the defaults of PUBLIC on the other databases where this role may", restrict, done)
        _guarded("give the census the privileges of pg_read_all_stats where needed and allowed", observe, done)
    with _connect(db, search_path="checkpoint") as conn:
        _guarded("set up the LangGraph checkpointer", lambda: _set_up_checkpointer(conn), done)
    _guarded("create the A2A task store table", lambda: asyncio.run(_create_task_table(db)), done)
    with _connect(db) as conn:
        _guarded("grant the service roles", lambda: _execute_all(conn, schema.GRANTS), done)
        row = conn.execute(
            "INSERT INTO spike_meta.migration_runs (execution, started_at, steps, outcomes) VALUES (%s, %s, %s, %s) "
            "RETURNING executed_as, session_role",
            (execution, started, Jsonb(done), Jsonb(outcomes)),
        ).fetchone()
    return {
        "executed_as": row["executed_as"] if row else None,
        "session_role": row["session_role"] if row else None,
        "execution": execution,
        "steps": done,
        "outcomes": outcomes,
    }


def main() -> int:
    problems: list[str] = []
    db = database_from_env(os.environ, problems)
    passwords = {
        names.ROLE_DESK: os.environ.get("SPIKE_DB_DESK_PASSWORD", ""),
        names.ROLE_GATE: os.environ.get("SPIKE_DB_GATE_PASSWORD", ""),
    }
    if not all(passwords.values()):
        problems.append("SPIKE_DB_DESK_PASSWORD or SPIKE_DB_GATE_PASSWORD is missing")
    if db is None or problems:
        print(json.dumps({"spike_record": RECORD_KIND, "ok": False, "problems": problems}), flush=True)
        return 2
    execution = os.environ.get("CLOUD_RUN_EXECUTION", "local")
    try:
        summary = run_migration(db, passwords, execution)
    except MigrationError as error:
        print(
            json.dumps({"spike_record": RECORD_KIND, "ok": False, "step": error.step, "sqlstate": error.sqlstate}),
            flush=True,
        )
        return 1
    except psycopg.OperationalError as error:
        print(
            json.dumps({"spike_record": RECORD_KIND, "ok": False, "step": "connect", "sqlstate": error.sqlstate}),
            flush=True,
        )
        return 1
    print(json.dumps({"spike_record": RECORD_KIND, "ok": True, **summary}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
