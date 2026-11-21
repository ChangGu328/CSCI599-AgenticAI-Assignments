"""Live privilege comparison and behavior probes for the database roles.

compare() reads what PostgreSQL actually grants and compares it with the
privilege model of db/grants.py, privilege_model(): the bootstrap's database
privileges and the grants file's schema, table and column privileges. It reads

- the ACLs, by aclexplode over pg_database.datacl, pg_namespace.nspacl,
  pg_class.relacl, pg_attribute.attacl and pg_proc.proacl, with acldefault
  standing in for a null ACL so that implicit defaults count as well; an
  owner's own privileges are not grants and are left out, because ownership
  is checked instead;
- the owners: migrator owns every application schema, table and function;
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
erp.vendor_bank_accounts; CREATE TABLE in every schema, CREATE SCHEMA and CREATE
TEMP TABLE by each service role and by eval_ro; vendor_rw's reads outside its
schemas; and eval_ro's writes must each fail with SQLSTATE 42501 and leave the
committed row count of the table unchanged. gate_rw's INSERT into erp.payments
must succeed, return writer_role gate_rw from the trigger, and leave nothing
behind.

Serves T-SAFE-01 (M2, a fresh local database); T-GATE-35 (M3, deployed) and
T-SAFE-20 (M10, release candidate) reuse it. psycopg is imported only inside
the functions that connect, so importing this module needs the standard
library alone.
"""

from __future__ import annotations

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
BASELINE: Final = (
    "PUBLIC holds EXECUTE on every function (PostgreSQL default; the vector extension's functions need it)",
    "PUBLIC holds USAGE on schema public (PostgreSQL default; the vector type lives there)",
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
_FUNCTION: Final = (
    "'FUNCTION ' || n.nspname || '.' || p.proname || '(' || pg_catalog.pg_get_function_identity_arguments(p.oid) || ')'"
)

# Each query yields (object, column, grantee, privilege, grantable, grantee is the owner).
_ACL_QUERIES: Final = (
    f"""
    SELECT 'DATABASE', NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = d.datdba
    FROM pg_catalog.pg_database AS d
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(d.datacl, pg_catalog.acldefault('d', d.datdba))) AS a
    WHERE d.datname = pg_catalog.current_database()
    """,
    f"""
    SELECT 'SCHEMA ' || n.nspname, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = n.nspowner
    FROM pg_catalog.pg_namespace AS n
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(n.nspacl, pg_catalog.acldefault('n', n.nspowner))) AS a
    WHERE {_USER_SCHEMA}
    """,
    f"""
    SELECT {_RELATION}, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = c.relowner
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(
        coalesce(c.relacl, pg_catalog.acldefault((CASE WHEN c.relkind = 'S' THEN 's' ELSE 'r' END)::"char", c.relowner))
    ) AS a
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND {_USER_SCHEMA}
    """,
    f"""
    SELECT 'TABLE ' || n.nspname || '.' || c.relname, t.attname, {_GRANTEE}, a.privilege_type, a.is_grantable,
        a.grantee = c.relowner
    FROM pg_catalog.pg_attribute AS t
    JOIN pg_catalog.pg_class AS c ON c.oid = t.attrelid
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(t.attacl, pg_catalog.acldefault('c', c.relowner))) AS a
    WHERE t.attnum > 0 AND NOT t.attisdropped AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND {_USER_SCHEMA}
    """,
    f"""
    SELECT {_FUNCTION}, NULL, {_GRANTEE}, a.privilege_type, a.is_grantable, a.grantee = p.proowner
    FROM pg_catalog.pg_proc AS p
    JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(coalesce(p.proacl, pg_catalog.acldefault('f', p.proowner))) AS a
    WHERE {_USER_SCHEMA}
    """,
)

# (object, owner) of every schema, relation and function in the given schemas.
_OWNERS_QUERY: Final = f"""
    SELECT 'SCHEMA ' || n.nspname, pg_catalog.pg_get_userbyid(n.nspowner)
    FROM pg_catalog.pg_namespace AS n
    WHERE n.nspname = ANY(%(schemas)s)
    UNION ALL
    SELECT {_RELATION}, pg_catalog.pg_get_userbyid(c.relowner)
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S') AND n.nspname = ANY(%(schemas)s)
    UNION ALL
    SELECT {_FUNCTION}, pg_catalog.pg_get_userbyid(p.proowner)
    FROM pg_catalog.pg_proc AS p
    JOIN pg_catalog.pg_namespace AS n ON n.oid = p.pronamespace
    WHERE n.nspname = ANY(%(schemas)s)
"""

_TABLES_QUERY: Final = """
    SELECT n.nspname || '.' || c.relname
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p') AND n.nspname = ANY(%(schemas)s)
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
        target == "SCHEMA public" and privilege == "USAGE"
    )


def observed_privileges(conn: psycopg.Connection[Any]) -> frozenset[grants.ModelEntry]:
    """Every grant in the connected database, as model entries, without owners' own privileges and the baseline."""
    observed: set[grants.ModelEntry] = set()
    for query in _ACL_QUERIES:
        for target, column, grantee, privilege, grantable, by_owner in conn.execute(query):
            if by_owner:
                continue
            kind = f"{privilege} WITH GRANT OPTION" if grantable else str(privilege)
            entry = (str(grantee), str(target), kind, None if column is None else str(column))
            if not _is_baseline(entry):
                observed.add(entry)
    return frozenset(observed)


def compare(
    conn: psycopg.Connection[Any], *, administrator: str, tables: Sequence[grants.Table] | None = None
) -> dict[str, Any]:
    """Compare the connected database's catalog with the privilege model; a JSON-able report."""
    tables = grants.load_tables() if tables is None else tables
    expected = grants.privilege_model(tables)
    observed = observed_privileges(conn)
    extra, missing = observed - expected, expected - observed
    schemas = list(grants.SCHEMA_ORDER)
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
    owners = {str(target): str(owner) for target, owner in conn.execute(_OWNERS_QUERY, {"schemas": schemas})}
    ownership = [f"schema {schema} does not exist" for schema in schemas if f"SCHEMA {schema}" not in owners]
    ownership.extend(
        f"{target} is owned by {owner}, not {grants.MIGRATION_ROLE}"
        for target, owner in sorted(owners.items())
        if owner != grants.MIGRATION_ROLE
    )
    present = {str(row[0]) for row in conn.execute(_TABLES_QUERY, {"schemas": schemas})}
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
        "default_acl_differences": default_acls,
        "tables_missing": sorted(modelled - present),
        "tables_unmodelled": sorted(present - modelled),
    }
    per_role = ("extra", "missing", "attribute_differences", "membership_differences")
    overall = (
        "other_grantees",
        "ownership_differences",
        "default_acl_differences",
        "tables_missing",
        "tables_unmodelled",
    )
    differences = sum(len(entry.get(key, [])) for entry in roles.values() for key in per_role)
    differences += sum(len(report[key]) for key in overall)
    report["differences"] = differences
    report["passed"] = differences == 0
    return report


def probe_plan(tables: Sequence[grants.Table]) -> list[Probe]:
    """The behavior probes for the modelled tables, in the order they run."""
    probes: list[Probe] = []
    for role in grants.ANNOTATED_ROLES:
        for schema in ("public", *grants.SCHEMA_ORDER):
            statement = f"CREATE TABLE {schema}.a4_probe (probe_id integer)"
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
        if table.columns:
            column = table.columns[0]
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
    import psycopg

    before = _row_count(observer, probe.table)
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
    after = _row_count(observer, probe.table)
    if probe.returns is None:
        passed = sqlstate == DENIED and before == after
    else:
        passed = sqlstate is None and rowcount == 1 and returned == probe.returns and before == after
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
        "passed": passed,
    }


def run_probes(
    urls: Mapping[str, str], *, observer_url: str, tables: Sequence[grants.Table] | None = None
) -> dict[str, Any]:
    """Run every probe, each role logged in as itself through urls[role]; a JSON-able report.

    observer_url logs in as a role that can count the rows of every table (the
    migration role or the administrator); the counts before and after a probe
    show that it changed no committed row.
    """
    import psycopg

    plan = probe_plan(grants.load_tables() if tables is None else tables)
    results: list[dict[str, Any]] = []
    sessions: dict[str, psycopg.Connection[Any]] = {}
    with psycopg.connect(observer_url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS) as observer:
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
