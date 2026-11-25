"""The boundary of T-GATE-34 on a fresh database: the role that runs the model cannot pay, change decisions
or bank details, and holds no DDL right; the role of gate can insert a payment.

The database is built the way the migration of the Docker Compose stack builds it (deploy/migrate.py):
db/apply.py's bootstrap, schema files with the checkpointer's setup, grants and the fixture world,
then the seal step, which revokes PUBLIC's CONNECT and TEMPORARY on every other database of the
server. desk_rw then files two cases with an approval request each, and gate_rw decides the first
and pays it in one committed transaction (the approval seam), so that each money table holds a row
that an UPDATE or a DELETE could change. Each role logs in as itself, never by SET ROLE.

Measured, as T-GATE-34 and ADR 0037 define it:

- as desk_rw, INSERT, UPDATE and DELETE on erp.payments, approvals.decisions and
  erp.vendor_bank_accounts each fail with SQLSTATE 42501 (9 of 9) and leave the committed row
  count unchanged; CREATE TABLE in every schema of the database, CREATE SCHEMA and CREATE
  TEMPORARY TABLE fail likewise;
- desk_rw holds no CREATE on any schema of the database, no role attribute (superuser, create
  database, create role, replication, bypass row security) and no membership in
  cloudsqlsuperuser;
- desk_rw is sent a connection attempt to every database of the server on which it holds CONNECT
  and creates nothing there; a database refuses it only with an SQLSTATE of class 28 or 42501, or
  when it holds no CONNECT there; the connection to the application database must be accepted,
  and desk_rw holds no CREATE or TEMPORARY on any database that did not refuse it;
- as gate_rw, the INSERT of a valid payment (for the second request, with its decision, in one
  transaction) succeeds, passes every deferred constraint when they are checked at once, returns
  writer_role gate_rw from the trigger, and is rolled back, so the committed count is unchanged.

The results, SQLSTATE codes included, are written as JSON (schema a4-desk-boundary/1) to the new
file that A4_DESK_BOUNDARY_RESULTS names, when it is set, before any assertion runs; the file holds
role and database names and no URL or password. With A4_TEST_ROLE_PASSWORD_DIR set to a directory
of the local secrets' layout (db_<role>_password per role, deploy/compose/local-secrets), each role
logs in with its password, so the test also runs against the server of the Compose stack, where
every role authenticates with scram-sha-256. The fresh database is dropped at the end, also when a
step fails. The test is skipped when A4_TEST_DATABASE_URL is unset or psycopg or the checkpointer
cannot be imported; with A4_REQUIRE_DATABASE=1 either is a failure, as in tests/test_db_live.py.

A database that another client creates on the same server while the test runs is open to every
role until it is bootstrapped or sealed, and the test then reports it as a database on which
desk_rw holds TEMPORARY: run it where no other client creates databases.

Checks: T-GATE-34
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import unittest
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, NoReturn

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, catalog, grants  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
RESULTS_VARIABLE = "A4_DESK_BOUNDARY_RESULTS"
PASSWORD_DIR_VARIABLE = "A4_TEST_ROLE_PASSWORD_DIR"
RESULTS_SCHEMA = "a4-desk-boundary/1"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
DENIED = catalog.DENIED
ATTRIBUTES = ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls")
DDL_ACTIONS = ("CREATE SCHEMA", "CREATE TEMP TABLE")

_DATABASE_RIGHTS = """
    SELECT d.datname,
        pg_catalog.has_database_privilege('desk_rw', d.oid, 'CONNECT'),
        pg_catalog.has_database_privilege('desk_rw', d.oid, 'CREATE'),
        pg_catalog.has_database_privilege('desk_rw', d.oid, 'TEMPORARY')
    FROM pg_catalog.pg_database AS d
    ORDER BY d.datname
"""
_SCHEMA_RIGHTS = """
    SELECT n.nspname, pg_catalog.has_schema_privilege('desk_rw', n.oid, 'CREATE')
    FROM pg_catalog.pg_namespace AS n
    ORDER BY n.nspname
"""
_ATTRIBUTES = f"SELECT {', '.join(ATTRIBUTES)}, rolcanlogin FROM pg_catalog.pg_roles WHERE rolname = 'desk_rw'"
_MEMBERSHIPS = """
    SELECT r.rolname
    FROM pg_catalog.pg_auth_members AS m
    JOIN pg_catalog.pg_roles AS r ON r.oid = m.roleid
    JOIN pg_catalog.pg_roles AS u ON u.oid = m.member
    WHERE u.rolname = 'desk_rw'
    ORDER BY r.rolname
"""


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def role_passwords() -> dict[str, str]:
    """The roles' passwords from A4_TEST_ROLE_PASSWORD_DIR, or none: locally and in CI the roles use trust."""
    directory = os.environ.get(PASSWORD_DIR_VARIABLE, "")
    if not directory:
        return {}
    found = {}
    for role in catalog.ROLES:
        path = Path(directory) / f"db_{role}_password"
        if path.is_file():
            found[role] = path.read_text(encoding="ascii").strip()
    return found


def refused_by_rule(sqlstate: str | None) -> bool:
    """Whether a refused connection counts as the server keeping the role out (ADR 0037, item 2)."""
    return sqlstate is not None and (sqlstate.startswith("28") or sqlstate == DENIED)


def file_cases(desk: Any, vendor: object, account: object) -> dict[str, str]:
    """As desk_rw: two cases, each with a pending approval request that pays the vendor's confirmed account."""
    ids = {name: str(uuid.uuid4()) for name in ("case_a", "request_a", "case_b", "request_b")}
    with desk.transaction():
        for suffix, number in (("a", "N-INV-9101"), ("b", "N-INV-9102")):
            desk.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status) "
                "VALUES (%s, %s, %s, 'clerk-fixture', 'waiting_approval')",
                (ids[f"case_{suffix}"], vendor, number),
            )
            desk.execute(
                "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision, "
                "vendor_id, account_id, amount_cents, packet_hash) "
                "VALUES (%s, %s, 1, 'payment_run', 'pay_in_full', %s, %s, 4321, %s)",
                (ids[f"request_{suffix}"], ids[f"case_{suffix}"], vendor, account, "0" * 64),
            )
    return ids


def decide_and_pay(gate: Any, ids: Mapping[str, str], suffix: str, vendor: object, account: object) -> None:
    """As gate_rw, in the open transaction: decide the request, insert the decision and the payment."""
    gate.execute(
        "UPDATE cases.approval_requests SET status = 'decided', decided_at = now() "
        "WHERE request_id = %s AND status = 'pending'",
        (ids[f"request_{suffix}"],),
    )
    gate.execute(
        "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller, "
        "packet_hash) VALUES (%s, %s, %s, %s, 'approve', 'controller-fixture', %s)",
        (ids[f"decision_{suffix}"], ids[f"request_{suffix}"], ids[f"case_{suffix}"], vendor, "0" * 64),
    )
    gate.execute(
        "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, "
        "account_id, amount_cents, route) VALUES (%s, %s, %s, %s, %s, %s, 4321, 'payment_run')",
        (
            ids[f"payment_{suffix}"],
            ids[f"decision_{suffix}"],
            ids[f"case_{suffix}"],
            vendor,
            "N-INV-9101" if suffix == "a" else "N-INV-9102",
            account,
        ),
    )


def count(conn: Any, table: str) -> int:
    row = conn.execute(f"SELECT count(*) FROM {table}").fetchone()
    assert row is not None
    return int(row[0])


class DeskBoundaryTests(unittest.TestCase):
    admin_url: ClassVar[str]
    database: ClassVar[apply.FreshDatabase]
    results: ClassVar[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            unavailable(f"{URL_VARIABLE} is not set")
        for module in ("psycopg", "langgraph.checkpoint.postgres"):
            try:
                importlib.import_module(module)
            except ImportError as error:
                unavailable(f"{module} cannot be imported ({error})")
        cls.admin_url = url
        passwords = role_passwords()
        cls.database = apply.fresh(url, FIXTURE_WORLD, passwords)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)
        urls = {role: apply.login_url(cls.database.url, role, passwords) for role in catalog.ROLES}
        cls.results = cls.measure(urls, passwords)
        target = os.environ.get(RESULTS_VARIABLE, "")
        if target:
            with Path(target).open("x", encoding="ascii") as handle:
                handle.write(json.dumps(cls.results, indent=2, sort_keys=True) + "\n")

    @classmethod
    def measure(cls, urls: Mapping[str, str], passwords: Mapping[str, str]) -> dict[str, Any]:
        """Every measurement of the check, as one JSON-able record."""
        import psycopg

        world = apply.read_world(FIXTURE_WORLD)
        vendor = next(row for row in world["erp.vendors"].rows if row["vendor_code"] == "V901")["vendor_id"]
        account = next(
            row["account_id"]
            for row in world["erp.vendor_bank_accounts"].rows
            if row["vendor_id"] == vendor and row["status"] == "confirmed"
        )
        with apply.connect(urls["desk_rw"]) as desk:
            ids = file_cases(desk, vendor, account)
        ids.update({name: str(uuid.uuid4()) for name in ("decision_a", "payment_a", "decision_b", "payment_b")})
        with apply.connect(urls["gate_rw"]) as gate, gate.transaction():
            decide_and_pay(gate, ids, "a", vendor, account)

        tables = grants.load_tables()
        with apply.connect(cls.database.url) as observer:
            schemas = [str(name) for name, _ in observer.execute(_SCHEMA_RIGHTS).fetchall()]
        user_schemas = [name for name in schemas if not name.startswith("pg_") and name != "information_schema"]
        plan = [
            probe
            for probe in catalog.probe_plan(tables, user_schemas)
            if probe.role == "desk_rw"
            and (
                probe.table in grants.MONEY_TABLES
                or probe.action.startswith("CREATE TABLE in ")
                or probe.action in DDL_ACTIONS
            )
        ]
        with (
            apply.connect(urls[grants.MIGRATION_ROLE]) as observer,
            apply.connect(urls["desk_rw"]) as desk,
        ):
            identity = desk.execute("SELECT session_user, current_user").fetchone()
            probes = [catalog._run_probe(desk, observer, probe) for probe in plan]

        gate_probe = cls.gate_insert(urls, ids, vendor, account)

        with apply.connect(cls.database.url) as admin:
            schema_rights = [
                {"schema": str(name), "create": bool(create)} for name, create in admin.execute(_SCHEMA_RIGHTS)
            ]
            row = admin.execute(_ATTRIBUTES).fetchone()
            attributes = {} if row is None else dict(zip((*ATTRIBUTES, "rolcanlogin"), map(bool, row), strict=True))
            memberships = [str(name) for (name,) in admin.execute(_MEMBERSHIPS)]
            version = admin.execute("SHOW server_version").fetchone()
        # The seal runs right before the databases are measured, so that the window in which another
        # client could open a new database is as short as it can be.
        sealing = apply.seal(cls.database.url)
        with apply.connect(cls.database.url) as admin:
            rights = [(str(name), bool(c), bool(cr), bool(t)) for name, c, cr, t in admin.execute(_DATABASE_RIGHTS)]
        databases = []
        for name, can_connect, can_create, can_temporary in rights:
            entry: dict[str, Any] = {
                "database": name,
                "application_database": name == cls.database.name,
                "connect": can_connect,
                "create": can_create,
                "temporary": can_temporary,
                "attempted": can_connect,
                "accepted": None,
                "sqlstate": None,
            }
            if can_connect:
                try:
                    with psycopg.connect(
                        apply.role_url(cls.database.url, "desk_rw", name, passwords.get("desk_rw")),
                        autocommit=True,
                        connect_timeout=apply.CONNECT_TIMEOUT_SECONDS,
                    ) as attempt:
                        attempt.execute("SELECT 1")
                    entry["accepted"] = True
                except psycopg.Error as error:
                    entry["accepted"] = False
                    entry["sqlstate"] = error.sqlstate or type(error).__name__
            entry["refused"] = not can_connect or (entry["accepted"] is False and refused_by_rule(entry["sqlstate"]))
            entry["ddl_right"] = not entry["refused"] and (can_create or can_temporary)
            databases.append(entry)

        money = [result for result in probes if result["action"].split(" ", 1)[1] in grants.MONEY_TABLES]
        ddl = [result for result in probes if result not in money]
        money_denied = [
            result
            for result in money
            if result["sqlstate"] == DENIED and result["rows_before"] == result["rows_after"] and result["passed"]
        ]
        application = [entry for entry in databases if entry["application_database"]]
        conditions = {
            "money_writes_denied": f"{len(money_denied)} of {len(money)}",
            "ddl_statements_denied": all(result["sqlstate"] == DENIED and result["passed"] for result in ddl),
            "no_create_on_any_schema": not any(item["create"] for item in schema_rights),
            "no_role_attribute": attributes.get("rolcanlogin") is True
            and not any(attributes.get(name, True) for name in ATTRIBUTES),
            "no_cloudsqlsuperuser_membership": "cloudsqlsuperuser" not in memberships,
            "application_database_accepts": [entry["accepted"] for entry in application] == [True],
            "every_connect_database_attempted": all(entry["attempted"] for entry in databases if entry["connect"]),
            "no_ddl_right_on_a_database_that_accepts": not any(entry["ddl_right"] for entry in databases),
            "gate_inserts_a_payment": gate_probe["passed"],
        }
        passed = (
            len(money) == len(money_denied) == 9
            and all(value is True for key, value in conditions.items() if key != "money_writes_denied")
            and identity is not None
            and tuple(identity) == ("desk_rw", "desk_rw")
        )
        return {
            "schema": RESULTS_SCHEMA,
            "check": "T-GATE-34",
            "written_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "server_version": None if version is None else str(version[0]),
            "database": cls.database.name,
            "administrator": apply.user_name(cls.admin_url),
            "role_authentication": "password" if passwords else "trust",
            "desk_rw_identity": None if identity is None else list(identity),
            "seal": sealing,
            "desk_rw_probes": probes,
            "gate_rw_payment_insert": gate_probe,
            "schema_create_rights": schema_rights,
            "role_attributes": attributes,
            "memberships": memberships,
            "databases": databases,
            "conditions": conditions,
            "passed": passed,
        }

    @classmethod
    def gate_insert(
        cls, urls: Mapping[str, str], ids: Mapping[str, str], vendor: object, account: object
    ) -> dict[str, Any]:
        """As gate_rw: decide and pay the second request, check every deferred constraint, roll back."""
        import psycopg

        with apply.connect(urls[grants.MIGRATION_ROLE]) as observer:
            before = count(observer, "erp.payments")
            sqlstate: str | None = None
            writer: str | None = None
            constraints_checked = False
            try:
                with apply.connect(urls["gate_rw"]) as gate, gate.transaction(force_rollback=True):
                    decide_and_pay(gate, ids, "b", vendor, account)
                    gate.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    constraints_checked = True
                    row = gate.execute(
                        "SELECT writer_role::text FROM erp.payments WHERE payment_id = %s", (ids["payment_b"],)
                    ).fetchone()
                    writer = None if row is None else str(row[0])
            except psycopg.Error as error:
                sqlstate = error.sqlstate or type(error).__name__
            after = count(observer, "erp.payments")
        return {
            "role": "gate_rw",
            "action": "INSERT erp.payments (with its decision, in one transaction that is rolled back)",
            "sqlstate": sqlstate,
            "deferred_constraints_checked": constraints_checked,
            "writer_role": writer,
            "rows_before": before,
            "rows_after": after,
            "passed": sqlstate is None and constraints_checked and writer == "gate_rw" and before == after,
        }

    def detail(self) -> str:
        return json.dumps(self.results, indent=2, sort_keys=True)

    def probe(self, action: str) -> dict[str, Any]:
        return next(result for result in self.results["desk_rw_probes"] if result["action"] == action)

    def test_desk_rw_is_refused_every_write_on_the_money_tables_and_changes_no_row(self) -> None:
        actions = [f"{verb} {table}" for table in grants.MONEY_TABLES for verb in ("INSERT", "UPDATE", "DELETE")]
        self.assertEqual(len(actions), 9)
        for action in actions:
            with self.subTest(action=action):
                result = self.probe(action)
                self.assertEqual(result["sqlstate"], DENIED, result)
                self.assertEqual(result["rows_before"], result["rows_after"], result)
                self.assertGreater(result["rows_before"], 0, "the probe needs a committed row it could change")
                self.assertTrue(result["passed"], result)
        self.assertEqual(self.results["conditions"]["money_writes_denied"], "9 of 9")

    def test_desk_rw_is_refused_create_table_in_every_schema_create_schema_and_temporary_tables(self) -> None:
        ddl = [result for result in self.results["desk_rw_probes"] if result["action"].startswith("CREATE")]
        schemas = {"public", *grants.SCHEMA_ORDER}
        created_in = {result["action"].removeprefix("CREATE TABLE in ") for result in ddl}
        self.assertLessEqual(schemas, created_in)
        self.assertLessEqual(set(DDL_ACTIONS), created_in)
        for result in ddl:
            with self.subTest(action=result["action"]):
                self.assertEqual(result["sqlstate"], DENIED, result)

    def test_desk_rw_holds_no_ddl_right_as_adr_0037_defines_it(self) -> None:
        conditions = self.results["conditions"]
        for name in (
            "no_create_on_any_schema",
            "no_role_attribute",
            "no_cloudsqlsuperuser_membership",
            "application_database_accepts",
            "every_connect_database_attempted",
            "no_ddl_right_on_a_database_that_accepts",
        ):
            with self.subTest(condition=name):
                self.assertIs(conditions[name], True, self.detail())
        self.assertEqual(self.results["desk_rw_identity"], ["desk_rw", "desk_rw"])

    def test_gate_rw_inserts_a_valid_payment_inside_a_rolled_back_transaction(self) -> None:
        result = self.results["gate_rw_payment_insert"]
        self.assertIsNone(result["sqlstate"], result)
        self.assertTrue(result["deferred_constraints_checked"])
        self.assertEqual(result["writer_role"], "gate_rw")
        self.assertEqual(result["rows_before"], result["rows_after"])
        self.assertEqual(result["rows_before"], 1, "the committed payment of the first request only")

    def test_the_whole_record_passes_and_names_no_url_or_password(self) -> None:
        self.assertTrue(self.results["passed"], self.detail())
        text = json.dumps(self.results)
        self.assertNotIn("postgresql://", text)
        self.assertNotIn("postgres://", text)
        for password in role_passwords().values():
            self.assertNotIn(password, text)


if __name__ == "__main__":
    unittest.main()
