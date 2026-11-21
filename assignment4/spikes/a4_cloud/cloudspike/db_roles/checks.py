"""The checks of spike A-4 that run inside a service, as that service's own database role.

desk runs them as desk_rw and gate as gate_rw. Each attempt that could change something runs in a
transaction that is always rolled back, so the checks leave no rows behind. The rights are read for
every database that allows connections (CONNECT, CREATE, TEMPORARY) and for every schema of the
spike database (CREATE, USAGE). desk also tries a connection as desk_rw to every such database on
which it holds CONNECT and closes it at once, so that the record shows which databases accept its
connection instead of inferring it from the privilege. The connection census goes through the
census function of the migration, never through pg_stat_activity as the service role, which would
hide the type of other roles' sessions. The functions take a small Session interface and a
connection callable, so that they are tested offline with fakes.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol, TypedDict

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from .. import names
from ..settings import DatabaseSettings
from .schema import CENSUS_FUNCTION, SCHEMAS

SUCCEEDED = "ok"  # what Session.attempt returns when the statement ran (and was rolled back)
# The outcome of one connection attempt as the service's role: connect, then close; no statement runs.
ACCEPTED = "accepted"
REFUSED = "refused"  # the server answered with an error, kept with its SQLSTATE, message and detail
FAILED = "failed"  # no answer of the server (a transport error or a timeout), so no SQLSTATE
ATTEMPT_TIMEOUT_SECONDS = 10  # the connect timeout of the services' pools
# Attempts a connection to the named database as the service's role; returns the outcome.
ConnectionAttempt = Callable[[str], Awaitable[dict[str, Any]]]
# Opens an asyncpg connection from keyword arguments (asyncpg.connect, or a test double).
Connect = Callable[..., Awaitable[Any]]
PROBE_INVOICE = "INV-PROBE-0001"
CONNECTION_SETTINGS = ("max_connections", "reserved_connections", "superuser_reserved_connections")
CENSUS_SQL = (
    "SELECT observer, observer_reads_all_stats, database_name, role_name, session_type, sessions "
    f"FROM {CENSUS_FUNCTION}() ORDER BY database_name, role_name, session_type"
)
DATABASE_RIGHTS_SQL = (
    "SELECT datname AS database_name, has_database_privilege(oid, 'CONNECT') AS can_connect, "
    "has_database_privilege(oid, 'CREATE') AS can_create, "
    "has_database_privilege(oid, 'TEMPORARY') AS can_use_temporary "
    "FROM pg_database WHERE datallowconn ORDER BY datname"
)
# Every schema of the current database but the toast and temporary ones, which no role creates in.
SCHEMA_RIGHTS_SQL = (
    "SELECT nspname AS schema_name, has_schema_privilege(oid, 'CREATE') AS can_create, "
    "has_schema_privilege(oid, 'USAGE') AS can_use "
    "FROM pg_namespace WHERE nspname !~ '^pg_(toast|temp_|toast_temp_)' ORDER BY nspname"
)


class QueryError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"the query failed with SQLSTATE {sqlstate}")
        self.sqlstate = sqlstate


class Session(Protocol):
    async def rows(self, query: str, params: Sequence[object] = ()) -> list[dict[str, Any]]:
        """Returns the rows as plain values; raises QueryError."""
        ...

    async def attempt(self, query: str, params: Sequence[object] = ()) -> str:
        """Runs the statement in a transaction that is always rolled back; SUCCEEDED or a SQLSTATE."""
        ...


def _plain(value: object) -> object:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


class PsycopgSession:
    """Session over one pooled psycopg connection (autocommit, dict rows)."""

    def __init__(self, conn: AsyncConnection[DictRow]) -> None:
        self._conn = conn

    async def rows(self, query: str, params: Sequence[object] = ()) -> list[dict[str, Any]]:
        try:
            cursor = await self._conn.execute(query, params)
            fetched = await cursor.fetchall()
        except psycopg.Error as error:
            raise QueryError(error.sqlstate or "unknown") from None
        return [{key: _plain(value) for key, value in row.items()} for row in fetched]

    async def attempt(self, query: str, params: Sequence[object] = ()) -> str:
        try:
            async with self._conn.transaction(force_rollback=True):
                await self._conn.execute(query, params)
        except psycopg.Error as error:
            return error.sqlstate or "unknown"
        return SUCCEEDED


async def _first(session: Session, query: str, params: Sequence[object] = ()) -> dict[str, Any]:
    rows = await session.rows(query, params)
    return rows[0] if rows else {}


async def _section(report: dict[str, Any], key: str, fetch: Awaitable[Any]) -> None:
    try:
        report[key] = await fetch
    except QueryError as error:
        report[key] = {"failed_with_sqlstate": error.sqlstate}


async def connection_census(session: Session) -> list[dict[str, Any]]:
    """Sessions per database, role and backend type over the whole instance, counted by the census
    function with the rights of the migration role; every row names the observer and whether it
    reads all statistics."""
    return await session.rows(CENSUS_SQL)


def _outcome(outcome: str, sqlstate: object = None, message: object = None, detail: object = None) -> dict[str, Any]:
    return {
        "outcome": outcome,
        "sqlstate": None if sqlstate is None else str(sqlstate),
        "message": None if message is None else str(message),
        "detail": None if detail is None else str(detail),
    }


async def attempt_connection(db: DatabaseSettings, dbname: str, *, connect: Connect | None = None) -> dict[str, Any]:
    """Opens one connection as this role to the database `dbname` and closes it at once: no statement
    runs and nothing is created. asyncpg opens it because it keeps the SQLSTATE of a connection that
    the server refused; psycopg reports no SQLSTATE for a connection that failed to open. The
    outcome is accepted, refused (with the server's SQLSTATE, message and detail) or failed (no
    answer of the server, such as a transport error or a timeout)."""
    # Imported here, not at module level, so that a cold start of the service does not pay for it.
    import asyncpg  # type: ignore[import-untyped]

    opener: Connect = connect if connect is not None else asyncpg.connect
    try:
        conn = await opener(
            host=db.host,
            port=db.port,
            user=db.user,
            password=db.password,
            database=dbname,
            timeout=ATTEMPT_TIMEOUT_SECONDS,
            server_settings={"application_name": f"{names.PREFIX}-{db.user}-connect-check"},
        )
    except asyncpg.PostgresError as error:
        message = error.args[0] if error.args else str(error)
        return _outcome(REFUSED, error.sqlstate, message, error.detail)
    except Exception as error:  # no answer of the server; reported instead of a stack trace
        return _outcome(FAILED, message=f"{type(error).__name__}: {error}")
    accepted = _outcome(ACCEPTED)
    try:
        await conn.close(timeout=ATTEMPT_TIMEOUT_SECONDS)
    except Exception as error:  # the server accepted the connection; that it did not close cleanly is noted
        accepted["close_error"] = type(error).__name__
    return accepted


async def connection_attempts(rights: object, attempt: ConnectionAttempt) -> list[dict[str, Any]]:
    """Tries a connection as this role to every database of the rights rows on which it holds
    CONNECT, or whose CONNECT is unknown, one at a time, each closed at once. A database whose
    CONNECT this role plainly lacks is not tried: PostgreSQL refuses that connection when it starts.
    An attempt that raises is recorded as failed, and the other databases are still tried."""
    if not isinstance(rights, list):
        return []
    entries: list[dict[str, Any]] = []
    for row in rights:
        if not isinstance(row, dict) or row.get("can_connect") is False:
            continue
        name = str(row.get("database_name"))
        try:
            outcome = await attempt(name)
        except Exception as error:  # reported per database instead of losing the whole report
            outcome = _outcome(FAILED, message=f"{type(error).__name__}: {error}")
        entries.append({"database_name": name, **outcome})
    return entries


async def database_report(session: Session, attempt: ConnectionAttempt | None = None) -> dict[str, Any]:
    """Who this role is, what it may do, what it cannot do, and the connection settings. With
    `attempt` (desk), it also tries a connection as this role to every database on which it holds
    CONNECT and records the outcomes next to the privileges (database_connections)."""
    report: dict[str, Any] = {}
    await _section(
        report,
        "identity",
        _first(
            session,
            "SELECT current_user AS role_name, session_user AS session_role, current_database() AS database_name",
        ),
    )
    await _section(
        report,
        "attributes",
        _first(
            session,
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user",
        ),
    )
    await _section(report, "cloudsqlsuperuser_member", _superuser_group_member(session))
    await _section(report, "database_rights", session.rows(DATABASE_RIGHTS_SQL))
    if attempt is not None:
        report["database_connections"] = await connection_attempts(report["database_rights"], attempt)
    await _section(report, "schema_rights", session.rows(SCHEMA_RIGHTS_SQL))
    report["ddl_attempts"] = {
        "create_table": await session.attempt("CREATE TABLE erp.ddl_probe (id integer)"),
        "create_temporary_table": await session.attempt("CREATE TEMPORARY TABLE ddl_probe (id integer)"),
        "create_schema": await session.attempt("CREATE SCHEMA ddl_probe"),
    }
    report["payment_insert"] = await session.attempt(
        "INSERT INTO erp.payments (invoice_id, amount) VALUES (%s, %s)", (PROBE_INVOICE, Decimal("1.00"))
    )
    await _section(
        report,
        "vector_extension",
        session.rows("SELECT extversion AS version FROM pg_extension WHERE extname = 'vector'"),
    )
    await _section(
        report,
        "table_owners",
        session.rows(
            "SELECT schemaname AS schema_name, tablename AS table_name, tableowner AS owner "
            "FROM pg_tables WHERE schemaname = ANY(%s) ORDER BY 1, 2",
            (list(SCHEMAS),),
        ),
    )
    await _section(
        report,
        "migration_runs",
        session.rows(
            "SELECT executed_as, session_role, execution, started_at, finished_at, outcomes "
            "FROM spike_meta.migration_runs ORDER BY run_id DESC LIMIT 5"
        ),
    )
    await _section(
        report,
        "connection_settings",
        session.rows(
            "SELECT name, setting FROM pg_settings WHERE name = ANY(%s) ORDER BY name", (list(CONNECTION_SETTINGS),)
        ),
    )
    await _section(report, "connections", connection_census(session))
    return report


async def _superuser_group_member(session: Session) -> bool | None:
    """Whether this role is a member of cloudsqlsuperuser; None where that group does not exist."""
    group = await _first(
        session, "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cloudsqlsuperuser') AS present"
    )
    if not group.get("present"):
        return None
    member = await _first(session, "SELECT pg_has_role(current_user, 'cloudsqlsuperuser', 'MEMBER') AS member")
    return bool(member.get("member"))


class Counter(TypedDict):
    count: int


def _bump(state: Counter) -> Counter:
    return {"count": state["count"] + 1}


async def checkpointer_report(conn: AsyncConnection[DictRow]) -> dict[str, Any]:
    """desk only: setup() as the runtime role (expected to be refused), then a one-node graph that
    checkpoints as desk_rw, whose thread is deleted afterwards."""
    # Imported here, not at module level, so that a cold start of the service does not pay for it.
    from langchain_core.runnables import RunnableConfig
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.graph import END, START, StateGraph

    saver = AsyncPostgresSaver(conn)
    report: dict[str, Any] = {}
    try:
        await saver.setup()
        report["setup_as_runtime_role"] = SUCCEEDED
    except psycopg.Error as error:
        report["setup_as_runtime_role"] = error.sqlstate or "unknown"
    builder = StateGraph(Counter)
    builder.add_node("bump", _bump)
    builder.add_edge(START, "bump")
    builder.add_edge("bump", END)
    graph = builder.compile(checkpointer=saver)
    thread_id = f"a4-probe-{uuid.uuid4().hex}"
    config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
    try:
        await graph.ainvoke({"count": 0}, config)
        state = await graph.aget_state(config)
        await saver.adelete_thread(thread_id)
    except psycopg.Error as error:
        report["graph_round_trip"] = {"failed_with_sqlstate": error.sqlstate or "unknown"}
        return report
    report["graph_round_trip"] = {"count_after_one_step": state.values.get("count"), "thread_deleted": True}
    return report
