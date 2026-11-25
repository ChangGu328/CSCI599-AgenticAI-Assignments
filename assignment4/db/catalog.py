"""Live privilege comparison and behavior probes for the database roles.

compare() reads what PostgreSQL actually grants and compares it with the
privilege model of db/grants.py, privilege_model(): the bootstrap's database
privileges and the grants file's schema, table and column privileges. The
objects it judges fall into two groups. The baseline objects are the ones that
the server and the bootstrap create: the database, schema public, the
extensions and their members (the vector extension's types, functions and
operators); none of the five roles owns one of them. Every other schema,
relation, function and type outside the system schemas (pg_catalog,
information_schema and every other pg_ schema) is an application object, which
only the schema files create and migrator owns. compare() reads

- the ACLs, by aclexplode over pg_database.datacl, pg_namespace.nspacl,
  pg_class.relacl, pg_attribute.attacl and pg_proc.proacl, with acldefault
  standing in for a null ACL so that implicit defaults count as well. An
  owner's own privileges are left out only where the owner is the expected
  one: migrator for an application object, a role outside the five roles for
  a baseline object. Any other owner's own privileges count as privileges it
  holds, so a service role that owns an object shows them as extra;
- the owners of the database, of every extension and of every schema,
  relation, function and type outside the system schemas, against the two
  rules above. An index, an implicit row type and an array type always have
  the owner of their table or element type and are not listed again;
- the schemas: every schema outside the system schemas is a schema of the
  model, schema public or an extension's member; any other is unexpected;
- the tables: every table of the model exists, and every table outside the
  system schemas that no extension owns is in the model;
- the role attributes: the five roles log in and hold no SUPERUSER, CREATEDB,
  CREATEROLE, REPLICATION or BYPASSRLS;
- the memberships: none of the five roles is a member of any role, and only
  the administrator is a member of one of them (the bootstrap grants it
  migrator; on Cloud SQL the creator of a role also holds an ADMIN membership
  in it);
- the default ACLs: none involves the five roles or PUBLIC.

It reads the catalogs directly, never the information_schema privilege views,
which show only grants that involve the current user's enabled roles. One
baseline is stated rather than modelled: PUBLIC holds EXECUTE on functions and
USAGE on schema public, PostgreSQL defaults that the vector extension's
functions and type need.

run_probes() checks the same boundary by behavior. Each role logs in as itself,
never by SET ROLE, and every probe runs in a transaction that is rolled back.
desk_rw's INSERT, UPDATE and DELETE on erp.payments, approvals.decisions and
erp.vendor_bank_accounts; CREATE TABLE in schema public, in every schema of the
model and in every other schema the database holds outside the system schemas,
CREATE SCHEMA and CREATE TEMP TABLE by each service role and by eval_ro;
vendor_rw's reads outside its schemas; and eval_ro's writes must each fail with
SQLSTATE 42501 and leave the committed row count of the table unchanged; any
other error, such as a foreign-key violation behind a granted INSERT, is no
denial. gate_rw's INSERT into erp.payments must succeed, return writer_role
gate_rw from the trigger, and leave nothing behind.

Serves T-SAFE-01 (M2, a fresh local database); T-GATE-35 (M3, deployed) and
T-SAFE-20 (M10, release candidate) reuse it. psycopg is imported only inside
the functions that connect, so importing this module needs the standard
library alone.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from db import grants

if TYPE_CHECKING:
    import psycopg

COMPARISON_SCHEMA: Final = "a4-catalog-comparison/1"
PROBE_SCHEMA: Final = "a4-role-probes/1"
CONNECT_TIMEOUT_SECONDS: Final = 10
DENIED: Final = "42501"  # insufficient_privilege
ROLES: Final = (grants.MIGRATION_ROLE, *grants.ANNOTATED_ROLES)
# The schema that the server creates in every database; it holds the vector
# extension's members and no application object.
PUBLIC_SCHEMA: Final = "public"
BASELINE: Final = (
    "PUBLIC holds EXECUTE on every function (PostgreSQL default; the vector extension's functions need it)",
    "PUBLIC holds USAGE on schema public (PostgreSQL default; the vector type lives there)",
    "The database, schema public and every extension with its members belong to a role outside the five roles "
    "(the administrator, pg_database_owner); their owners' own privileges are not compared",
)
EXPECTED_ATTRIBUTES: Final[Mapping[str, bool]] = {
    "rolcanlogin": True,
    "rolsuper": False,
    "rolcreatedb": False,
    "rolcreaterole": False,
    "rolreplication": False,
    "rolbypassrls": False,
}

_GRANTEE: Final = "CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE pg_catalog.pg_get_userbyid(a.grantee) END"
_USER_SCHEMA: Final = "n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'"
_RELATION: Final = "CASE WHEN c.relkind = 'S' THEN 'SEQUENCE ' ELSE 'TABLE ' END || n.nspname || '.' || c.relname"
_FUNCTION_NAME: Final = (
    "n.nspname || '.' || p.proname || '(' || pg_catalog.pg_get_function_identity_arguments(p.oid) || ')'"
)
_FUNCTION: Final = f"'FUNCTION ' || {_FUNCTION_NAME}"


def _member(catalog: str, oid: str) -> str:
    """SQL that is true when the object with this oid in this catalog is a member of an extension."""
    return (
        "EXISTS (SELECT FROM pg_catalog.pg_depend AS x "
        f"WHERE x.classid = 'pg_catalog.{catalog}'::pg_catalog.regclass AND x.objid = {oid} AND x.deptype = 'e')"
    )


_BASELINE_SCHEMA: Final = f"(n.nspname = '{PUBLIC_SCHEMA}' OR {_member('pg_namespace', 'n.oid')})"

# Each query yields (object, column, grantee, privilege, grantable, grantee is the owner, owner, baseline object).
_ACL_QUERIES: Final = (
    f"""
    SELECT 'DATABASE', NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = d.datdba,
        pg_catalog.pg_get_userbyid(d.datdba), true
    FROM pg_catalog.pg_database AS d
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(d.datacl, pg_catalog.acldefault('d', d.datdba))) AS a
    WHERE d.datname = pg_catalog.current_database()
    """,
    f"""
    SELECT 'SCHEMA ' || n.nspname, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = n.nspowner,
        pg_catalog.pg_get_userbyid(n.nspowner), {_BASELINE_SCHEMA}
    FROM pg_catalog.pg_namespace AS n
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))) AS a
    WHERE {_USER_SCHEMA}
    """,
    f"""
    SELECT {_RELATION}, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = c.relowner,
        pg_catalog.pg_get_userbyid(c.relowner), {_member("pg_class", "c.oid")}
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(
        coalesce(c.relacl, pg_catalog.acldefault((CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END)::"char", c.relowner))
    ) AS a
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {_USER_SCHEMA}
    """,
    f"""
    SELECT 'TABLE ' || n.nspname || '.' || c.relname, t.attname, {_GRANTEE}, a.privilege_type, a.is_grantable,
        a.grantee = c.relowner, pg_catalog.pg_get_userbyid(c.relowner), {_member("pg_class", "c.oid")}
    FROM pg_catalog.pg_attribute AS t
    JOIN pg_catalog.pg_class AS c ON c.oid = t.attrelid
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(t.attacl, pg_catalog.acldefault('c', c.relowner))) AS a
    WHERE t.attnum > 0 AND NOT t.attisdropped AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND {_USER_SCHEMA}
    """,
    f"""
    SELECT {_FUNCTION}, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = p.proowner,
        pg_catalog.pg_get_userbyid(p.proowner), {_member("pg_proc", "p.oid")}
    FROM pg_catalog.pg_proc AS p
    JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) AS a
    WHERE {_USER_SCHEMA}
    """,
)

# (kind, name, owner, baseline object) of the database, every extension, and every schema, relation, function and
# type outside the system schemas. An index, an implicit row type and an array type are left out: PostgreSQL gives
# each the owner of its table or element type and refuses to change it alone.
_OWNERS_QUERY: Final = f"""
    SELECT 'DATABASE', d.datname, pg_catalog.pg_get_userbyid(d.datdba), true
    FROM pg_catalog.pg_database AS d
    WHERE d.datname = pg_catalog.current_database()
    UNION ALL
    SELECT 'EXTENSION', e.extname, pg_catalog.pg_get_userbyid(e.extowner), true
    FROM pg_catalog.pg_extension AS e
    UNION ALL
    SELECT 'SCHEMA', n.nspname, pg_catalog.pg_get_userbyid(n.nspowner), {_BASELINE_SCHEMA}
    FROM pg_catalog.pg_namespace AS n
    WHERE {_USER_SCHEMA}
    UNION ALL
    SELECT CASE WHEN c.relkind = 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, n.nspname || '.' || c.relname,
        pg_catalog.pg_get_userbyid(c.relowner), {_member("pg_class", "c.oid")}
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {_USER_SCHEMA}
    UNION ALL
    SELECT 'FUNCTION', {_FUNCTION_NAME}, pg_catalog.pg_get_userbyid(p.proowner), {_member("pg_proc", "p.oid")}
    FROM pg_catalog.pg_proc AS p
    JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
    WHERE {_USER_SCHEMA}
    UNION ALL
    SELECT 'TYPE', n.nspname || '.' || t.typname, pg_catalog.pg_get_userbyid(t.typowner), {_member("pg_type", "t.oid")}
    FROM pg_catalog.pg_type AS t
    JOIN pg_catalog.pg_namespace AS n ON n.oid = t.typnamespace
    WHERE {_USER_SCHEMA}
        AND NOT EXISTS (SELECT FROM pg_catalog.pg_class AS r WHERE r.oid = t.typrelid AND r.relkind <> 'c')
        AND NOT EXISTS (SELECT FROM pg_catalog.pg_type AS e WHERE e.typarray = t.oid)
"""

# Every table outside the system schemas that no extension owns.
_TABLES_QUERY: Final = f"""
    SELECT n.nspname || '.' || c.relname
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p') AND {_USER_SCHEMA} AND NOT {_member("pg_class", "c.oid")}
"""

# The first column of a table, for the UPDATE probe of a table whose columns no schema file lists
# (an external table, such as a checkpoint table that the checkpointer's setup() creates).
_FIRST_COLUMN_QUERY: Final = """
    SELECT a.attname
    FROM pg_catalog.pg_attribute AS a
    WHERE a.attrelid = pg_catalog.to_regclass(%(table)s) AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attnum
    LIMIT 1
"""

# Every schema outside the system schemas, for the CREATE TABLE probes.
_SCHEMAS_QUERY: Final = f"""
    SELECT n.nspname
    FROM pg_catalog.pg_namespace AS n
    WHERE {_USER_SCHEMA}
    ORDER BY n.nspname
"""

_ATTRIBUTES_QUERY: Final = """
    SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
    FROM pg_catalog.pg_roles
    WHERE rolname = ANY(%(roles)s)
"""

# (role, member) of every membership that involves one of the roles.
_MEMBERSHIPS_QUERY: Final = """
    SELECT r.rolname, m.rolname
    FROM pg_catalog.pg_auth_members AS am
    JOIN pg_catalog.pg_roles AS r ON r.oid = am.roleid
    JOIN pg_catalog.pg_roles AS m ON m.oid = am.member
    WHERE r.rolname = ANY(%(roles)s) OR m.rolname = ANY(%(roles)s)
"""

_DEFAULT_ACLS_QUERY: Final = f"""
    SELECT pg_catalog.pg_get_userbyid(d.defaclrole), coalesce(n.nspname, ''), d.defaclobjtype, {_GRANTEE},
        a.privilege_type
    FROM pg_catalog.pg_default_acl AS d
    LEFT JOIN pg_catalog.pg_namespace AS n ON n.oid = d.defaclnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(d.defaclacl) AS a
"""

# Fixed identifiers for the probe rows; every probe is rolled back.
_PAYMENT_INSERT: Final = (
    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, account_id, "
    "amount_cents, route) VALUES ('00000000-0000-4000-8000-0000000000a1', '00000000-0000-4000-8000-0000000000a2', "
    "'00000000-0000-4000-8000-0000000000a3', '00000000-0000-4000-8000-0000000000a4', 'A4-PROBE-1', "
    "'00000000-0000-4000-8000-0000000000a5', 1, 'payment_run')"
)
_MONEY_PROBES: Final[Mapping[str, tuple[tuple[str, str], ...]]] = {
    "erp.payments": (
        ("INSERT", _PAYMENT_INSERT),
        ("UPDATE", "UPDATE erp.payments SET amount_cents = amount_cents"),
        ("DELETE", "DELETE FROM erp.payments"),
    ),
    "approvals.decisions": (
        (
            "INSERT",
            "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller, "
            "packet_hash) VALUES ('00000000-0000-4000-8000-0000000000b1', '00000000-0000-4000-8000-0000000000b2', "
            "'00000000-0000-4000-8000-0000000000b3', '00000000-0000-4000-8000-0000000000b4', 'approve', "
            "'a4-probe', 'a4-probe')",
        ),
        ("UPDATE", "UPDATE approvals.decisions SET outcome = outcome"),
        ("DELETE", "DELETE FROM approvals.decisions"),
    ),
    "erp.vendor_bank_accounts": (
        (
            "INSERT",
            "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number, account_number, "
            "status, valid_from, source) VALUES ('00000000-0000-4000-8000-0000000000c1', "
            "'00000000-0000-4000-8000-0000000000c2', 'A4 Probe Bank', '990000000', '0000000000', 'confirmed', "
            "DATE '2026-01-01', 'seed')",
        ),
        ("UPDATE", "UPDATE erp.vendor_bank_accounts SET status = status"),
        ("DELETE", "DELETE FROM erp.vendor_bank_accounts"),
    ),
}


@dataclass(frozen=True)
class Probe:
    """One statement that a role runs in a transaction that is rolled back."""

    role: str
    action: str
    statement: str
    table: str | None = None  # the table whose committed row count must not change
    returns: str | None = None  # for a probe that must succeed: the first value it returns


def _entry(entry: grants.ModelEntry) -> dict[str, str | None]:
    return {"object": entry[1], "privilege": entry[2], "column": entry[3]}


def _is_baseline(entry: grants.ModelEntry) -> bool:
    role, target, privilege, _column = entry
    if role != "PUBLIC":
        return False
    return (target.startswith("FUNCTION ") and privilege == "EXECUTE") or (
        target == f"SCHEMA {PUBLIC_SCHEMA}" and privilege == "USAGE"
    )


def expected_owner(owner: str, *, baseline: bool) -> bool:
    """Whether owner is the owner the model expects: a role outside the five for a baseline object, else migrator."""
    return owner not in ROLES if baseline else owner == grants.MIGRATION_ROLE


def observed_privileges(conn: psycopg.Connection[Any]) -> frozenset[grants.ModelEntry]:
    """Every privilege in the connected database, as model entries, without the baseline.

    An owner's own privileges are left out only where expected_owner()
    accepts the owner; those of any other owner, such as a service role that
    owns a schema or a table, count as privileges it holds.
    """
    observed: set[grants.ModelEntry] = set()
    for query in _ACL_QUERIES:
        for target, column, grantee, privilege, grantable, by_owner, owner, baseline in conn.execute(query):
            if by_owner and expected_owner(str(owner), baseline=bool(baseline)):
                continue
            kind = f"{privilege} WITH GRANT OPTION" if grantable else str(privilege)
            entry = (str(grantee), str(target), kind, None if column is None else str(column))
            if not _is_baseline(entry):
                observed.add(entry)
    return frozenset(observed)


def _ownership(conn: psycopg.Connection[Any], schemas: Sequence[str]) -> tuple[list[str], list[str]]:
    """The ownership differences and the unexpected schemas; schemas are the schemas of the model."""
    owned = [
        (str(kind), str(name), str(owner), bool(baseline))
        for kind, name, owner, baseline in conn.execute(_OWNERS_QUERY)
    ]
    present = {name: baseline for kind, name, _owner, baseline in owned if kind == "SCHEMA"}
    differences = [f"schema {schema} does not exist" for schema in schemas if schema not in present]
    for kind, name, owner, baseline in sorted(owned):
        if expected_owner(owner, baseline=baseline):
            continue
        if baseline:
            differences.append(
                f"{kind} {name} is owned by {owner}; the database, schema {PUBLIC_SCHEMA}, the extensions and "
                f"their members belong to none of {', '.join(ROLES)}"
            )
        else:
            differences.append(f"{kind} {name} is owned by {owner}, not {grants.MIGRATION_ROLE}")
    unexpected = sorted(name for name, baseline in present.items() if not baseline and name not in schemas)
    return differences, unexpected


def compare(
    conn: psycopg.Connection[Any], *, administrator: str, tables: Sequence[grants.Table] | None = None
) -> dict[str, Any]:
    """Compare the connected database's catalog with the privilege model; a JSON-able report."""
    tables = grants.load_tables() if tables is None else tables
    expected = grants.privilege_model(tables)
    observed = observed_privileges(conn)
    extra, missing = observed - expected, expected - observed
    schemas = list(dict.fromkeys((*grants.SCHEMA_ORDER, *sorted({table.schema for table in tables}))))
    roles: dict[str, dict[str, Any]] = {}
    for role in (*ROLES, "PUBLIC"):
        roles[role] = {
            "extra": [_entry(item) for item in sorted(extra, key=str) if item[0] == role],
            "missing": [_entry(item) for item in sorted(missing, key=str) if item[0] == role],
        }
    other_grantees = [{"role": item[0], **_entry(item)} for item in sorted(extra, key=str) if item[0] not in roles]

    found_attributes = {
        str(row[0]): dict(zip(EXPECTED_ATTRIBUTES, (bool(value) for value in row[1:]), strict=True))
        for row in conn.execute(_ATTRIBUTES_QUERY, {"roles": list(ROLES)})
    }
    for role in ROLES:
        attributes = found_attributes.get(role)
        roles[role]["attributes"] = attributes
        if attributes is None:
            roles[role]["attribute_differences"] = ["the role does not exist"]
        else:
            roles[role]["attribute_differences"] = [
                f"{name} is {attributes[name]}, expected {wanted}"
                for name, wanted in EXPECTED_ATTRIBUTES.items()
                if attributes[name] != wanted
            ]
        roles[role]["membership_differences"] = []
    for granted, member in conn.execute(_MEMBERSHIPS_QUERY, {"roles": list(ROLES)}):
        if member in ROLES:
            roles[str(member)]["membership_differences"].append(f"member of {granted}")
        elif member != administrator:
            roles[str(granted)]["membership_differences"].append(f"{member} is a member")

    default_acls = [
        {"owner": owner, "schema": schema, "object_type": object_type, "grantee": grantee, "privilege": privilege}
        for owner, schema, object_type, grantee, privilege in conn.execute(_DEFAULT_ACLS_QUERY)
        if owner in ROLES or grantee in ROLES or grantee == "PUBLIC"
    ]
    ownership, unexpected = _ownership(conn, schemas)
    present = {str(row[0]) for row in conn.execute(_TABLES_QUERY)}
    modelled = {table.qualified for table in tables}
    database = conn.execute("SELECT pg_catalog.current_database()").fetchone()
    report: dict[str, Any] = {
        "schema": COMPARISON_SCHEMA,
        "database": None if database is None else str(database[0]),
        "administrator": administrator,
        "baseline": list(BASELINE),
        "roles": roles,
        "other_grantees": other_grantees,
        "ownership_differences": ownership,
        "schemas_unexpected": unexpected,
        "default_acl_differences": default_acls,
        "tables_missing": sorted(modelled - present),
        "tables_unmodelled": sorted(present - modelled),
    }
    per_role = ("extra", "missing", "attribute_differences", "membership_differences")
    overall = (
        "other_grantees",
        "ownership_differences",
        "schemas_unexpected",
        "default_acl_differences",
        "tables_missing",
        "tables_unmodelled",
    )
    differences = sum(len(entry.get(key, [])) for entry in roles.values() for key in per_role)
    differences += sum(len(report[key]) for key in overall)
    report["differences"] = differences
    report["passed"] = differences == 0
    return report


_PLAIN_IDENTIFIER: Final = re.compile(r"[a-z_][a-z0-9_]*", re.ASCII)


def _identifier(name: str) -> str:
    """A schema name as SQL writes it: bare when it is a plain lowercase identifier, else double-quoted."""
    return name if _PLAIN_IDENTIFIER.fullmatch(name) else '"' + name.replace('"', '""') + '"'


def probe_plan(
    tables: Sequence[grants.Table], schemas: Sequence[str] = (), columns: Mapping[str, str] | None = None
) -> list[Probe]:
    """The behavior probes for the modelled tables, in the order they run.

    CREATE TABLE is tried in schema public, in every schema of the model and
    in every other schema given; run_probes gives every schema that the
    database holds outside the system schemas, so a schema that a service
    role owns is probed as well. columns names a column of each external
    table, whose columns no schema file lists, for its UPDATE probe; run_probes
    reads them from the catalog, and an external table without one gets no
    UPDATE probe.
    """
    targets = dict.fromkeys(
        (PUBLIC_SCHEMA, *grants.SCHEMA_ORDER, *sorted({table.schema for table in tables}), *sorted(schemas))
    )
    probes: list[Probe] = []
    for role in grants.ANNOTATED_ROLES:
        for schema in targets:
            statement = f"CREATE TABLE {_identifier(schema)}.a4_probe (probe_id integer)"
            probes.append(Probe(role, f"CREATE TABLE in {schema}", statement))
        probes.append(Probe(role, "CREATE SCHEMA", "CREATE SCHEMA a4_probe"))
        probes.append(Probe(role, "CREATE TEMP TABLE", "CREATE TEMP TABLE a4_probe (probe_id integer)"))
    for money_table, statements in _MONEY_PROBES.items():
        probes.extend(
            Probe("desk_rw", f"{action} {money_table}", statement, money_table) for action, statement in statements
        )
    probes.append(
        Probe("gate_rw", "INSERT erp.payments", f"{_PAYMENT_INSERT} RETURNING writer_role", "erp.payments", "gate_rw")
    )
    for table in tables:
        if table.schema not in grants.VENDOR_SCHEMAS:
            probes.append(Probe("vendor_rw", f"SELECT {table.qualified}", f"SELECT count(*) FROM {table.qualified}"))
    for table in tables:
        name = table.qualified
        probes.append(Probe("eval_ro", f"INSERT {name}", f"INSERT INTO {name} DEFAULT VALUES", name))
        column = table.columns[0] if table.columns else (columns or {}).get(name)
        if column:
            probes.append(Probe("eval_ro", f"UPDATE {name}", f"UPDATE {name} SET {column} = {column}", name))
        probes.append(Probe("eval_ro", f"DELETE {name}", f"DELETE FROM {name}", name))
    return probes


def _row_count(observer: psycopg.Connection[Any], table: str | None) -> int | None:
    if table is None:
        return None
    from psycopg import sql

    schema, name = table.split(".")
    row = observer.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, name))).fetchone()
    return None if row is None else int(row[0])


def _run_probe(session: psycopg.Connection[Any], observer: psycopg.Connection[Any], probe: Probe) -> dict[str, Any]:
    """Run one probe; a probe whose row counts the observer cannot read is reported as failed, never raised."""
    import psycopg

    observer_errors: list[str] = []

    def counted() -> int | None:
        try:
            return _row_count(observer, probe.table)
        except psycopg.Error as error:
            observer_errors.append(error.sqlstate or f"no SQLSTATE: {error}")
            return None

    before = counted()
    sqlstate: str | None = None
    rowcount: int | None = None
    returned: str | None = None
    try:
        with session.transaction(force_rollback=True), session.cursor() as cursor:
            cursor.execute(probe.statement)
            rowcount = cursor.rowcount
            if probe.returns is not None:
                row = cursor.fetchone()
                returned = None if row is None else str(row[0])
    except psycopg.Error as error:
        sqlstate = error.sqlstate or f"no SQLSTATE: {error}"
    after = counted()
    unchanged = not observer_errors and before == after
    if probe.returns is None:
        passed = sqlstate == DENIED and unchanged
    else:
        passed = sqlstate is None and rowcount == 1 and returned == probe.returns and unchanged
    return {
        "role": probe.role,
        "action": probe.action,
        "statement": probe.statement,
        "expected": DENIED if probe.returns is None else f"success returning {probe.returns}",
        "sqlstate": sqlstate,
        "rowcount": rowcount,
        "returned": returned,
        "rows_before": before,
        "rows_after": after,
        "observer_error": observer_errors[0] if observer_errors else None,
        "passed": passed,
    }


def run_probes(
    urls: Mapping[str, str], *, observer_url: str, tables: Sequence[grants.Table] | None = None
) -> dict[str, Any]:
    """Run every probe, each role logged in as itself through urls[role]; a JSON-able report.

    observer_url logs in as a role that can count the rows of every table (the
    migration role or the administrator); the counts before and after a probe
    show that it changed no committed row, and it lists the schemas that the
    CREATE TABLE probes try. A count that the observer cannot read, as when
    a drifted table no longer belongs to migrator, fails that probe with the
    observer's SQLSTATE in observer_error instead of ending the run.
    """
    import psycopg

    tables = grants.load_tables() if tables is None else tables
    results: list[dict[str, Any]] = []
    sessions: dict[str, psycopg.Connection[Any]] = {}
    with psycopg.connect(observer_url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS) as observer:
        external: dict[str, str] = {}
        for table in tables:
            if table.columns is None:
                row = observer.execute(_FIRST_COLUMN_QUERY, {"table": table.qualified}).fetchone()
                if row is not None:
                    external[table.qualified] = str(row[0])
        plan = probe_plan(tables, [str(row[0]) for row in observer.execute(_SCHEMAS_QUERY)], external)
        try:
            for role in dict.fromkeys(probe.role for probe in plan):
                session = psycopg.connect(urls[role], autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS)
                sessions[role] = session
                identity = session.execute("SELECT session_user, current_user").fetchone()
                results.append(
                    {
                        "role": role,
                        "action": "LOG IN",
                        "statement": "SELECT session_user, current_user",
                        "expected": f"{role} as both",
                        "returned": None if identity is None else f"{identity[0]}, {identity[1]}",
                        "passed": identity is not None and identity[0] == role and identity[1] == role,
                    }
                )
            results.extend(_run_probe(sessions[probe.role], observer, probe) for probe in plan)
        finally:
            for session in sessions.values():
                session.close()
    failed = sum(1 for result in results if not result["passed"])
    return {"schema": PROBE_SCHEMA, "probes": results, "failed": failed, "passed": failed == 0}
