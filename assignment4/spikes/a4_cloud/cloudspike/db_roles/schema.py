"""The SQL of the migration job: schemas, tables, grants and the connection census. Nothing here runs
a statement.

Only the migration role owns objects. desk_rw reads payments and holds no DDL right: no CREATE on
any database or on any schema, and no TEMPORARY. The migration revokes PUBLIC's default CONNECT and
TEMPORARY on the spike database and, where it may, on every other database that accepts
connections. gate_rw inserts payments and reads and writes the rows of the A2A task store. Every
statement is idempotent, so the job can run again.

The connection census of spike A-4 is a function owned by the migration role that runs with that
role's rights (SECURITY DEFINER). PostgreSQL shows the backend type of another role's session only
to a role with the privileges of pg_read_all_stats, and Cloud SQL documents that members of
cloudsqlsuperuser, such as the migration role, see the statements of all users, which needs those
privileges. The service roles may only execute the function, which returns counts, never a query
text, and every row names the observer and whether it reads all statistics.
"""

from __future__ import annotations

from psycopg import sql

from .. import names

Statement = sql.SQL | sql.Composed  # what psycopg's execute takes besides a plain string

SCHEMAS = ("erp", "checkpoint", "vendor", "spike_meta")
TASK_TABLE = names.TASK_TABLE
SERVICE_ROLES = (names.ROLE_DESK, names.ROLE_GATE)
DESK = names.ROLE_DESK
GATE = names.ROLE_GATE

TABLES: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS erp.payments (
    payment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    invoice_id text NOT NULL UNIQUE,
    amount numeric(14, 2) NOT NULL CHECK (amount > 0),
    created_at timestamptz NOT NULL DEFAULT now()
)""",
    """CREATE TABLE IF NOT EXISTS spike_meta.migration_runs (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    executed_as text NOT NULL DEFAULT current_user,
    session_role text NOT NULL DEFAULT session_user,
    execution text NOT NULL,
    started_at timestamptz NOT NULL,
    finished_at timestamptz NOT NULL DEFAULT now(),
    steps jsonb NOT NULL
)""",
    # What the migration found and left: PUBLIC's rights per database and the census observer.
    "ALTER TABLE spike_meta.migration_runs ADD COLUMN IF NOT EXISTS outcomes jsonb NOT NULL DEFAULT '{}'::jsonb",
)

CENSUS_FUNCTION = "spike_meta.client_sessions"
# One row per database, role and backend type, counted over every session of the instance. The
# backend type is NULL for a session whose details the observer may not see; a row without a role
# is a server process, which uses no connection slot.
CENSUS_FUNCTION_SQL = f"""CREATE OR REPLACE FUNCTION {CENSUS_FUNCTION}()
RETURNS TABLE (
    observer text,
    observer_reads_all_stats boolean,
    database_name text,
    role_name text,
    session_type text,
    sessions bigint
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $census$
    SELECT current_user::text,
           pg_has_role(current_user, 'pg_read_all_stats', 'USAGE'),
           coalesce(datname::text, ''),
           coalesce(usename::text, ''),
           backend_type,
           count(*)
    FROM pg_stat_activity
    GROUP BY datname, usename, backend_type
$census$"""
# Created together, so that PUBLIC never keeps its default EXECUTE on the function.
FUNCTIONS: tuple[str, ...] = (
    CENSUS_FUNCTION_SQL,
    f"REVOKE ALL ON FUNCTION {CENSUS_FUNCTION}() FROM PUBLIC",
)

# After the checkpointer setup and the task store table exist.
GRANTS: tuple[str, ...] = (
    f"GRANT USAGE ON SCHEMA erp TO {DESK}, {GATE}",
    f"GRANT SELECT ON erp.payments TO {DESK}",
    f"GRANT SELECT, INSERT ON erp.payments TO {GATE}",
    f"GRANT USAGE ON SCHEMA spike_meta TO {DESK}, {GATE}",
    f"GRANT SELECT ON spike_meta.migration_runs TO {DESK}, {GATE}",
    f"GRANT EXECUTE ON FUNCTION {CENSUS_FUNCTION}() TO {DESK}, {GATE}",
    f"GRANT USAGE ON SCHEMA checkpoint TO {DESK}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA checkpoint TO {DESK}",
    f"GRANT USAGE ON SCHEMA vendor TO {GATE}",
    f"GRANT SELECT, INSERT, UPDATE, DELETE ON vendor.{TASK_TABLE} TO {GATE}",
)

# The census needs its owner, the role that runs the migration, to have the privileges of
# pg_read_all_stats; the migration grants them only when the role lacks them, if Cloud SQL lets it.
READS_ALL_STATS_SQL = "SELECT pg_has_role(current_user, 'pg_read_all_stats', 'USAGE') AS reads_all_stats"
GRANT_READ_ALL_STATS = "GRANT pg_read_all_stats TO CURRENT_USER"

CONNECTABLE_DATABASES_SQL = "SELECT datname FROM pg_database WHERE datallowconn ORDER BY datname"
# The rights PUBLIC holds on a database: its ACL, or the default ACL (CONNECT and TEMPORARY) while none is set.
PUBLIC_DATABASE_RIGHTS_SQL = (
    "SELECT coalesce(array_agg(acl.privilege_type ORDER BY acl.privilege_type), ARRAY[]::text[]) AS kept "
    "FROM pg_database AS d CROSS JOIN LATERAL aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) AS acl "
    "WHERE d.datname = %s AND acl.grantee = 0::oid"
)


def role_statement(role: str, password: str, *, exists: bool) -> sql.Composed:
    """CREATE or ALTER a login role. It names no attribute: CREATE ROLE defaults to NOSUPERUSER,
    NOCREATEDB, NOCREATEROLE, NOREPLICATION and NOBYPASSRLS, which the A-4 probe checks, and only a
    superuser may name SUPERUSER, REPLICATION or BYPASSRLS in ALTER ROLE at all. The password is a
    literal in the statement, so the caller reports a failure by its SQLSTATE only."""
    verb = sql.SQL("ALTER" if exists else "CREATE")
    return sql.SQL("{} ROLE {} WITH LOGIN PASSWORD {}").format(verb, sql.Identifier(role), sql.Literal(password))


def database_statements(database: str) -> list[Statement]:
    """Remove the default rights of PUBLIC (TEMPORARY included), let the service roles connect,
    and create the schemas, owned by the migration role."""
    target = sql.Identifier(database)
    service_roles = sql.SQL(", ").join(sql.Identifier(role) for role in SERVICE_ROLES)
    statements: list[Statement] = [
        sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(target),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(target, service_roles),
        sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"),
    ]
    statements += [sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)) for schema in SCHEMAS]
    return statements


def revoke_public_database_rights(database: str) -> sql.Composed:
    """PUBLIC's default CONNECT and TEMPORARY on another database. It takes effect only where the
    migration role may revoke them (as a member of the database's owner role); elsewhere PostgreSQL
    refuses it or revokes nothing, which the migration reads back."""
    return sql.SQL("REVOKE CONNECT, TEMPORARY ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database))
