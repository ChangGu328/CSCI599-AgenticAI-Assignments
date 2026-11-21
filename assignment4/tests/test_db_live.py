"""PostgreSQL integration test of the M2 database (T-SAFE-01), with its offline companions.

FixtureWorldTests and ApplyHelperTests need only the standard library. The
first checks the fixture world package in tests/fixtures/db_world: its files
equal what its builder writes, its manifest pins every table file, every row's
keys are exactly the columns of its table in the schema files, and every world
table has rows. The second checks the parts of db/apply.py that need no
database: the role URLs, the foreign-key load order and the refusals of the
loader, of the grants step and of drop.

LiveDatabaseTests needs PostgreSQL with pgvector and psycopg. On a fresh,
uniquely named database it runs the bootstrap, the seven schema files as
migrator, the grants file (byte-equal to the regenerated one) and the fixture
world load; it then plays the approval seam once (desk_rw files a case and an
approval request, gate_rw decides, pays and writes the outbox row and a vendor
fact in one transaction), compares the catalog with the privilege model for
all five roles, runs the behavior probes of db/catalog.py and checks the
writer trigger. A second fresh database shows that the comparator and the
probes report drift. Every database it creates is dropped at the end, also when
a step fails. It is skipped when A4_TEST_DATABASE_URL is unset or psycopg cannot
be imported; with A4_REQUIRE_DATABASE=1 either is a failure. Run it as

    A4_TEST_DATABASE_URL=postgresql://postgres@<host>:<port>/<database> A4_REQUIRE_DATABASE=1 \\
        <python with psycopg> -m unittest tests.test_db_live

where the URL names the administrator (the image superuser) of a disposable
server that trusts local connections.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, NoReturn

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, catalog, grants  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
BUILDER = FIXTURE_WORLD / "make_db_world.py"


def load_builder() -> ModuleType:
    """The fixture builder, loaded from its file (tests/fixtures is no package)."""
    spec = importlib.util.spec_from_file_location("make_db_world", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def schema_columns() -> dict[str, tuple[str, ...] | None]:
    """The columns of every table of the committed schema files."""
    return {table.qualified: table.columns for table in grants.parse_schemas(grants.read_schema_files())}


def write_package(directory: Path, files: dict[str, bytes]) -> None:
    """Write a world package whose manifest pins every given file."""
    for relative, data in files.items():
        (directory / relative).parent.mkdir(parents=True, exist_ok=True)
        (directory / relative).write_bytes(data)
    entries = [{"path": path, "sha256": hashlib.sha256(data).hexdigest()} for path, data in sorted(files.items())]
    manifest = {"files": entries, "schema": apply.MANIFEST_SCHEMA}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="ascii")


class FixtureWorldTests(unittest.TestCase):
    def test_the_committed_files_equal_the_builder_output(self) -> None:
        built: dict[str, bytes] = load_builder().build()
        on_disk = {
            path.relative_to(FIXTURE_WORLD).as_posix(): path.read_bytes()
            for path in FIXTURE_WORLD.rglob("*")
            if path.is_file() and path != BUILDER and "__pycache__" not in path.parts
        }
        self.assertEqual(sorted(on_disk), sorted(built))
        for relative, data in built.items():
            with self.subTest(file=relative):
                self.assertEqual(on_disk[relative], data, "run: python3 tests/fixtures/db_world/make_db_world.py")
                self.assertTrue(data.isascii())

    def test_the_manifest_pins_every_table_file(self) -> None:
        world = apply.read_world(FIXTURE_WORLD)
        files = {path.name.removesuffix(".jsonl") for path in (FIXTURE_WORLD / "tables").glob("*.jsonl")}
        self.assertEqual(set(world), files)

    def test_every_row_has_exactly_the_columns_of_its_table(self) -> None:
        columns = schema_columns()
        for name, table in apply.read_world(FIXTURE_WORLD).items():
            expected = columns.get(name)
            self.assertIsNotNone(expected, f"{name} is no table of the schema files")
            for number, row in enumerate(table.rows, 1):
                with self.subTest(table=name, row=number):
                    self.assertEqual(sorted(row), sorted(expected or ()))

    def test_every_world_table_has_rows(self) -> None:
        world = apply.read_world(FIXTURE_WORLD)
        tables = {
            name
            for name in schema_columns()
            if name.split(".")[0] in apply.WORLD_SCHEMAS and name not in apply.RUNTIME_TABLES
        }
        self.assertEqual(set(world), tables)
        self.assertTrue(all(world[name].rows for name in tables))


class ApplyHelperTests(unittest.TestCase):
    password = "pw" * 4

    def test_a_role_url_replaces_the_user_and_drops_every_password(self) -> None:
        url = f"postgresql://postgres:{self.password}@127.0.0.1:55432/a4_test?sslmode=disable"
        self.assertEqual(apply.role_url(url, "desk_rw"), "postgresql://desk_rw@127.0.0.1:55432/a4_test?sslmode=disable")
        self.assertEqual(
            apply.role_url(url, "eval_ro", "a4_fresh_0123456789ab"),
            "postgresql://eval_ro@127.0.0.1:55432/a4_fresh_0123456789ab?sslmode=disable",
        )
        query_form = f"postgres://127.0.0.1/a4_test?user=postgres&password={self.password}&dbname=a4_test"
        self.assertEqual(apply.role_url(query_form, "gate_rw", "other"), "postgres://gate_rw@127.0.0.1/other")

    def test_a_database_url_keeps_the_user_and_its_password(self) -> None:
        url = f"postgresql://postgres:{self.password}@127.0.0.1:55432/a4_test?sslmode=disable"
        self.assertEqual(
            apply.database_url(url, "a4_fresh_0123456789ab"),
            f"postgresql://postgres:{self.password}@127.0.0.1:55432/a4_fresh_0123456789ab?sslmode=disable",
        )

    def test_a_redacted_url_holds_no_password(self) -> None:
        url = f"postgresql://postgres:{self.password}@127.0.0.1:55432/a4_test?password={self.password}&sslmode=disable"
        redacted = apply.redacted_url(url)
        self.assertNotIn(self.password, redacted)
        self.assertEqual(redacted, "postgresql://postgres@127.0.0.1:55432/a4_test?sslmode=disable")

    def test_the_user_name_comes_from_the_url_or_its_query(self) -> None:
        self.assertEqual(apply.user_name("postgresql://postgres@127.0.0.1/a4_test"), "postgres")
        self.assertEqual(apply.user_name("postgresql://postgres@127.0.0.1/a4_test?user=eval_ro"), "eval_ro")
        with self.assertRaises(apply.ApplyError):
            apply.user_name("postgresql://127.0.0.1/a4_test")

    def test_a_url_of_another_scheme_is_refused(self) -> None:
        with self.assertRaises(apply.ApplyError):
            apply.role_url("mysql://root@127.0.0.1/a4_test", "desk_rw")

    def test_the_load_order_follows_the_foreign_keys_and_breaks_ties_by_name(self) -> None:
        references = [("s.lines", "s.orders"), ("s.orders", "s.vendors"), ("s.lines", "s.items"), ("s.tree", "s.tree")]
        order = apply.load_order(["s.lines", "s.tree", "s.orders", "s.items", "s.vendors"], references)
        self.assertEqual(order, ["s.items", "s.tree", "s.vendors", "s.orders", "s.lines"])
        self.assertEqual(apply.load_order(["s.orders"], references), ["s.orders"])
        with self.assertRaises(apply.ApplyError):
            apply.load_order(["s.a", "s.b"], [("s.a", "s.b"), ("s.b", "s.a")])

    def test_drop_refuses_a_database_that_fresh_did_not_create(self) -> None:
        for name in ("a4_test", "postgres", "a4_fresh_", "a4_fresh_0123456789ab_x"):
            with self.subTest(name=name), self.assertRaises(apply.ApplyError):
                apply.drop_database("postgresql://postgres@127.0.0.1:1/a4_test", name)

    def test_the_grants_step_refuses_a_stale_grants_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_dir = Path(directory)
            for schema in grants.SCHEMA_ORDER:
                shutil.copyfile(grants.DB_DIR / f"{schema}.sql", db_dir / f"{schema}.sql")
            stale = (grants.DB_DIR / grants.GRANTS_FILE).read_bytes().replace(b"GRANT SELECT ON TABLE erp.items", b"")
            (db_dir / grants.GRANTS_FILE).write_bytes(stale)
            with self.assertRaises(apply.ApplyError) as raised:
                apply.apply_grants("postgresql://postgres@127.0.0.1:1/a4_test", db_dir)
            self.assertIn("python3 -m db.grants --write", str(raised.exception))

    def test_the_loader_refuses_a_package_that_breaks_the_format(self) -> None:
        vendor_row = b'{"vendor_code":"V1","vendor_id":"v1"}\n'
        cases = {
            "runtime table": ({"tables/erp.payments.jsonl": b""}, "written only at run time"),
            "runtime schema": ({"tables/cases.cases.jsonl": b""}, "fills only the schemas"),
            "float value": ({"tables/erp.vendors.jsonl": b'{"vendor_id":1.5}\n'}, "holds a float"),
            "nested value": ({"tables/erp.vendors.jsonl": b'{"vendor_id":[1]}\n'}, "holds a list"),
            "no final newline": ({"tables/erp.vendors.jsonl": vendor_row.rstrip(b"\n")}, "does not end with a newline"),
            "blank line": ({"tables/erp.vendors.jsonl": vendor_row + b"\n"}, "not JSON"),
            "not an object": ({"tables/erp.vendors.jsonl": b"[]\n"}, "a row is a JSON object"),
            "upper case name": ({"tables/erp.Vendors.jsonl": vendor_row}, "named tables/<schema>.<table>.jsonl"),
        }
        for label, (files, message) in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                write_package(Path(directory), files)
                with self.assertRaises(apply.ApplyError) as raised:
                    apply.read_world(Path(directory))
                self.assertIn(message, str(raised.exception))

    def test_the_loader_refuses_a_file_that_the_manifest_does_not_pin(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            shutil.copytree(FIXTURE_WORLD / "tables", package / "tables")
            shutil.copyfile(FIXTURE_WORLD / "manifest.json", package / "manifest.json")
            apply.read_world(package)
            changed = package / "tables" / "erp.vendors.jsonl"
            changed.write_bytes(changed.read_bytes().replace(b"Fixture Vendor North", b"Fixture Vendor Other"))
            with self.assertRaises(apply.ApplyError) as raised:
                apply.read_world(package)
            self.assertIn("differs from the one the manifest pins", str(raised.exception))
            (package / "tables" / "erp.extra.jsonl").write_bytes(b"")
            with self.assertRaises(apply.ApplyError) as raised:
                apply.read_world(package)
            self.assertIn("on disk only ['tables/erp.extra.jsonl']", str(raised.exception))


def scalar(conn: Any, query: str, parameters: object = None) -> Any:
    """The first value of the first row of a query."""
    row = conn.execute(query, parameters).fetchone()
    assert row is not None, query
    return row[0]


def play_seam(urls: dict[str, str], world: dict[str, apply.WorldTable]) -> dict[str, Any]:
    """desk_rw files a case and a request; gate_rw decides, pays, writes the outbox and a fact in one transaction."""
    vendor = next(row for row in world["erp.vendors"].rows if row["vendor_code"] == "V901")["vendor_id"]
    account = next(
        row["account_id"]
        for row in world["erp.vendor_bank_accounts"].rows
        if row["vendor_id"] == vendor and row["status"] == "confirmed"
    )
    item = world["erp.items"].rows[0]["item_id"]
    ids = {name: str(uuid.uuid4()) for name in ("case", "request", "decision", "payment", "outbox", "fact")}
    ids.update(desk_trace=str(uuid.uuid4()), vendor_trace=str(uuid.uuid4()))
    with apply.connect(urls["desk_rw"]) as desk:
        with desk.transaction():
            desk.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status) "
                "VALUES (%s, %s, 'N-INV-9001', 'clerk-fixture', 'waiting_approval')",
                (ids["case"], vendor),
            )
            desk.execute(
                "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision, "
                "vendor_id, account_id, amount_cents, packet_hash) "
                "VALUES (%s, %s, 1, 'individual_approval', 'pay_in_full', %s, %s, 12345, %s)",
                (ids["request"], ids["case"], vendor, account, "0" * 64),
            )
        desk_writer = scalar(
            desk,
            "INSERT INTO telemetry.tool_calls (call_id, build_id, case_id, payload, writer_role) "
            "VALUES (%s, 'fixture-build', %s, '{}', 'gate_rw') RETURNING writer_role",
            (ids["desk_trace"], ids["case"]),
        )
    with apply.connect(urls["gate_rw"]) as gate, gate.transaction():
        decided = gate.execute(
            "UPDATE cases.approval_requests SET status = 'decided', decided_at = now() "
            "WHERE request_id = %s AND status = 'pending'",
            (ids["request"],),
        ).rowcount
        gate.execute(
            "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller, "
            "packet_hash, writer_role) VALUES (%s, %s, %s, %s, 'approve', 'controller-fixture', %s, 'desk_rw')",
            (ids["decision"], ids["request"], ids["case"], vendor, "0" * 64),
        )
        gate.execute(
            "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, "
            "account_id, amount_cents, route) VALUES (%s, %s, %s, %s, 'N-INV-9001', %s, 12345, 'individual_approval')",
            (ids["payment"], ids["decision"], ids["case"], vendor, account),
        )
        gate.execute(
            "INSERT INTO approvals.outbox (outbox_id, request_id, decision_id, case_id) VALUES (%s, %s, %s, %s)",
            (ids["outbox"], ids["request"], ids["decision"], ids["case"]),
        )
        gate.execute(
            "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, item_id, value_integer, "
            "source_decision_id, case_id) VALUES (%s, %s, 'units_per_pack', %s, 12, %s, %s)",
            (ids["fact"], vendor, item, ids["decision"], ids["case"]),
        )
    with apply.connect(urls["vendor_rw"]) as counterparty:
        counterparty.execute(
            "INSERT INTO telemetry.model_calls (call_id, build_id, payload) VALUES (%s, 'fixture-build', '{}')",
            (ids["vendor_trace"],),
        )
    with apply.connect(urls["eval_ro"]) as reader:
        stamped = (
            ("decision", "approvals.decisions", "decision_id"),
            ("payment", "erp.payments", "payment_id"),
            ("outbox", "approvals.outbox", "outbox_id"),
            ("fact", "memory.vendor_facts", "fact_id"),
        )
        rows = reader.execute(
            " UNION ALL ".join(
                f"SELECT '{kind}', writer_role::text, xact_id::text FROM {table} WHERE {key} = %({kind})s"
                for kind, table, key in stamped
            ),
            ids,
        ).fetchall()
        vendor_writer = scalar(
            reader, "SELECT writer_role::text FROM telemetry.model_calls WHERE call_id = %s", (ids["vendor_trace"],)
        )
    return {
        "decided": decided,
        "gate_rows": {str(kind): (str(role), str(xact)) for kind, role, xact in rows},
        "desk_writer": desk_writer,
        "vendor_writer": vendor_writer,
    }


class LiveDatabaseTests(unittest.TestCase):
    admin_url: ClassVar[str]
    database: ClassVar[apply.FreshDatabase]
    tables: ClassVar[list[grants.Table]]
    urls: ClassVar[dict[str, str]]
    seam: ClassVar[dict[str, Any]]
    comparison: ClassVar[dict[str, Any]]
    probes: ClassVar[dict[str, Any]]

    @classmethod
    def unavailable(cls, reason: str) -> NoReturn:
        if os.environ.get(REQUIRE_VARIABLE) == "1":
            raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
        raise unittest.SkipTest(reason)

    @classmethod
    def setUpClass(cls) -> None:
        url = os.environ.get(URL_VARIABLE, "")
        if not url:
            cls.unavailable(f"{URL_VARIABLE} is not set")
        try:
            importlib.import_module("psycopg")
        except ImportError as error:
            cls.unavailable(f"psycopg cannot be imported ({error})")
        cls.admin_url = url
        cls.database = apply.fresh(url, FIXTURE_WORLD)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)
        cls.tables = grants.load_tables()
        cls.urls = {role: apply.role_url(cls.database.url, role) for role in catalog.ROLES}
        cls.seam = play_seam(cls.urls, apply.read_world(FIXTURE_WORLD))
        with apply.connect(cls.database.url) as conn:
            cls.comparison = catalog.compare(conn, administrator=apply.user_name(url), tables=cls.tables)
        cls.probes = catalog.run_probes(
            {role: cls.urls[role] for role in grants.ANNOTATED_ROLES},
            observer_url=cls.urls[grants.MIGRATION_ROLE],
            tables=cls.tables,
        )

    def probe_results(self, role: str) -> dict[str, dict[str, Any]]:
        return {
            result["action"]: result
            for result in self.probes["probes"]
            if result["role"] == role and result["action"] != "LOG IN"
        }

    def test_the_bootstrap_ran_as_the_administrator_and_the_schema_files_as_migrator(self) -> None:
        bootstrap = self.database.steps["bootstrap"]
        assert isinstance(bootstrap, dict)
        self.assertEqual(bootstrap["role"], apply.user_name(self.admin_url))
        applied = self.database.steps["migrate"]
        assert isinstance(applied, list)
        self.assertEqual([step["file"] for step in applied], [f"db/{schema}.sql" for schema in grants.SCHEMA_ORDER])
        for step in applied:
            with self.subTest(file=step["file"]):
                self.assertEqual(step["role"], grants.MIGRATION_ROLE)
                self.assertEqual(
                    step["sha256"], hashlib.sha256((ASSIGNMENT_ROOT / step["file"]).read_bytes()).hexdigest()
                )
        self.assertEqual(self.comparison["ownership_differences"], [])
        self.assertEqual(self.comparison["tables_missing"], [])

    def test_the_applied_grants_file_is_byte_equal_to_the_regenerated_one(self) -> None:
        generated = grants.generate(grants.read_schema_files()).encode("ascii")
        self.assertEqual((grants.DB_DIR / grants.GRANTS_FILE).read_bytes(), generated)
        step = self.database.steps["grants"]
        assert isinstance(step, dict)
        self.assertEqual(step["role"], grants.MIGRATION_ROLE)
        self.assertEqual(step["sha256"], hashlib.sha256(generated).hexdigest())

    def test_the_fixture_world_loads_in_foreign_key_order_with_the_row_counts_of_its_files(self) -> None:
        loaded = self.database.steps["load"]
        assert isinstance(loaded, dict)
        lines = {
            path.name.removesuffix(".jsonl"): path.read_bytes().count(b"\n")
            for path in (FIXTURE_WORLD / "tables").glob("*.jsonl")
        }
        self.assertEqual(dict(loaded), lines)
        order = list(loaded)
        for parent, child in (
            ("erp.vendors", "erp.purchase_orders"),
            ("erp.purchase_orders", "erp.purchase_order_lines"),
            ("erp.purchase_order_lines", "erp.goods_receipt_lines"),
            ("erp.invoices", "erp.payment_history"),
            ("erp.vendor_bank_accounts", "erp.payment_history"),
            ("kb.documents", "kb.sections"),
            ("kb.sections", "kb.chunks"),
            ("vendor.shipments", "vendor.shipment_lines"),
        ):
            self.assertLess(order.index(parent), order.index(child), f"{parent} before {child}")
        with apply.connect(self.urls["eval_ro"]) as reader:
            for name, count in lines.items():
                with self.subTest(table=name):
                    self.assertEqual(scalar(reader, f"SELECT count(*) FROM {name}"), count)

    def test_the_catalog_equals_the_privilege_model_for_all_five_roles(self) -> None:
        detail = json.dumps(self.comparison, indent=2, sort_keys=True)
        for role in catalog.ROLES:
            with self.subTest(role=role):
                entry = self.comparison["roles"][role]
                self.assertEqual(entry["extra"], [], detail)
                self.assertEqual(entry["missing"], [], detail)
                self.assertEqual(entry["attribute_differences"], [], detail)
                self.assertEqual(entry["membership_differences"], [], detail)
                self.assertEqual(entry["attributes"], dict(catalog.EXPECTED_ATTRIBUTES))
        self.assertEqual(self.comparison["roles"]["PUBLIC"], {"extra": [], "missing": []}, detail)
        self.assertEqual(self.comparison["differences"], 0, detail)
        self.assertTrue(self.comparison["passed"])

    def test_every_probe_passes(self) -> None:
        failed = [result for result in self.probes["probes"] if not result["passed"]]
        self.assertEqual(failed, [], json.dumps(failed, indent=2))
        logins = {
            result["role"]: result["returned"] for result in self.probes["probes"] if result["action"] == "LOG IN"
        }
        self.assertEqual(logins, {role: f"{role}, {role}" for role in grants.ANNOTATED_ROLES})

    def test_every_desk_rw_denial_probe_fails_with_42501_and_changes_no_row(self) -> None:
        results = self.probe_results("desk_rw")
        money = {f"{verb} {table}" for verb in ("INSERT", "UPDATE", "DELETE") for table in grants.MONEY_TABLES}
        ddl = {f"CREATE TABLE in {schema}" for schema in ("public", *grants.SCHEMA_ORDER)}
        self.assertEqual(set(results), money | ddl | {"CREATE SCHEMA", "CREATE TEMP TABLE"})
        for action, result in results.items():
            with self.subTest(action=action):
                self.assertEqual(result["sqlstate"], catalog.DENIED, result)
                self.assertEqual(result["rows_before"], result["rows_after"], result)
        for action in money:
            with self.subTest(action=action):
                self.assertGreater(results[action]["rows_before"], 0, "the probe needs a row it could change")

    def test_gate_rw_inserts_a_payment_inside_a_rolled_back_transaction(self) -> None:
        result = self.probe_results("gate_rw")["INSERT erp.payments"]
        self.assertIsNone(result["sqlstate"], result)
        self.assertEqual((result["rowcount"], result["returned"]), (1, "gate_rw"))
        self.assertEqual(result["rows_before"], result["rows_after"])

    def test_no_service_role_and_not_eval_ro_holds_a_ddl_right(self) -> None:
        for role in grants.ANNOTATED_ROLES:
            ddl = {action: result for action, result in self.probe_results(role).items() if action.startswith("CREATE")}
            with self.subTest(role=role):
                self.assertEqual(len(ddl), len(grants.SCHEMA_ORDER) + 3)
                self.assertEqual({result["sqlstate"] for result in ddl.values()}, {catalog.DENIED})
        with apply.connect(self.database.url) as conn:
            observed = catalog.observed_privileges(conn)
        rights = {(role, target, kind) for role, target, kind, _ in observed if kind in ("CREATE", "TEMPORARY")}
        self.assertEqual(rights, {(grants.MIGRATION_ROLE, "DATABASE", "CREATE")})

    def test_vendor_rw_holds_nothing_on_erp(self) -> None:
        with apply.connect(self.database.url) as conn:
            held = [entry for entry in catalog.observed_privileges(conn) if entry[0] == "vendor_rw"]
        self.assertFalse([entry for entry in held if entry[1] == "SCHEMA erp" or entry[1].startswith("TABLE erp.")])
        schemas = {entry[1].split(" ")[1].split(".")[0] for entry in held if entry[1] != "DATABASE"}
        self.assertEqual(schemas, {"vendor", "telemetry"})
        reads = {action: result for action, result in self.probe_results("vendor_rw").items() if " erp." in action}
        self.assertEqual(len(reads), len([table for table in self.tables if table.schema == "erp"]))
        self.assertEqual({result["sqlstate"] for result in reads.values()}, {catalog.DENIED})

    def test_eval_ro_holds_select_only(self) -> None:
        with apply.connect(self.database.url) as conn:
            held = [entry for entry in catalog.observed_privileges(conn) if entry[0] == "eval_ro"]
        self.assertEqual({entry[2] for entry in held}, {"CONNECT", "USAGE", "SELECT"})
        selected = {entry[1] for entry in held if entry[2] == "SELECT" and entry[3] is None}
        readable = {f"TABLE {table.qualified}" for table in self.tables if table.qualified not in grants.USER_TABLES}
        self.assertEqual(selected, readable)
        self.assertEqual(len(readable), len(self.tables) - len(grants.USER_TABLES))
        writes = self.probe_results("eval_ro")
        writes = {action: result for action, result in writes.items() if not action.startswith("CREATE")}
        self.assertEqual(len(writes), 3 * len(self.tables))
        for action, result in writes.items():
            with self.subTest(action=action):
                self.assertEqual(result["sqlstate"], catalog.DENIED, result)
                self.assertEqual(result["rows_before"], result["rows_after"])

    def test_the_writer_trigger_records_the_inserting_role(self) -> None:
        self.assertEqual(self.seam["decided"], 1)
        gate_rows = self.seam["gate_rows"]
        self.assertEqual(set(gate_rows), {"decision", "payment", "outbox", "fact"})
        self.assertEqual({role for role, _ in gate_rows.values()}, {"gate_rw"}, "a forged writer_role is replaced")
        self.assertEqual(len({xact for _, xact in gate_rows.values()}), 1, "one transaction, one identifier")
        self.assertEqual(self.seam["desk_writer"], "desk_rw")
        self.assertEqual(self.seam["vendor_writer"], "vendor_rw")

    def test_the_bootstrap_and_the_grants_run_again_without_drift(self) -> None:
        apply.bootstrap(self.database.url)
        apply.apply_grants(self.database.url)
        with apply.connect(self.database.url) as conn:
            report = catalog.compare(conn, administrator=apply.user_name(self.admin_url), tables=self.tables)
        self.assertEqual(report["differences"], 0, json.dumps(report, indent=2, sort_keys=True))

    def test_the_comparator_and_the_probes_report_drift(self) -> None:
        drifted = apply.fresh(self.admin_url)
        self.addCleanup(apply.drop_database, self.admin_url, drifted.name)
        migrator = apply.role_url(drifted.url, grants.MIGRATION_ROLE)
        with apply.connect(migrator) as conn:
            conn.execute("GRANT INSERT ON erp.payments TO desk_rw")
            conn.execute("GRANT UPDATE (status) ON erp.vendor_bank_accounts TO desk_rw")
            conn.execute("REVOKE SELECT ON kb.chunks FROM eval_ro")
            conn.execute("ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA erp GRANT SELECT ON TABLES TO vendor_rw")
            conn.execute("CREATE TABLE erp.unmodelled (probe_id integer)")
        with apply.connect(drifted.url) as conn:
            conn.execute(
                "DO $$ BEGIN EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database()); END $$"
            )
            report = catalog.compare(conn, administrator=apply.user_name(self.admin_url), tables=self.tables)
        roles = report["roles"]
        self.assertIn(
            {"object": "TABLE erp.payments", "privilege": "INSERT", "column": None}, roles["desk_rw"]["extra"]
        )
        self.assertIn(
            {"object": "TABLE erp.vendor_bank_accounts", "privilege": "UPDATE", "column": "status"},
            roles["desk_rw"]["extra"],
        )
        self.assertIn({"object": "TABLE kb.chunks", "privilege": "SELECT", "column": None}, roles["eval_ro"]["missing"])
        self.assertIn({"object": "DATABASE", "privilege": "TEMPORARY", "column": None}, roles["PUBLIC"]["extra"])
        self.assertIn(
            {"object": "TABLE erp.unmodelled", "privilege": "SELECT", "column": None}, roles["vendor_rw"]["extra"]
        )
        self.assertEqual(report["tables_unmodelled"], ["erp.unmodelled"])
        self.assertEqual([acl["grantee"] for acl in report["default_acl_differences"]], ["vendor_rw"])
        self.assertFalse(report["passed"])
        probes = catalog.run_probes(
            {role: apply.role_url(drifted.url, role) for role in grants.ANNOTATED_ROLES},
            observer_url=migrator,
            tables=self.tables,
        )
        failed = {(result["role"], result["action"]) for result in probes["probes"] if not result["passed"]}
        expected = {("desk_rw", "INSERT erp.payments"), ("desk_rw", "UPDATE erp.vendor_bank_accounts")}
        expected |= {(role, "CREATE TEMP TABLE") for role in grants.ANNOTATED_ROLES}
        self.assertEqual(failed, expected)


if __name__ == "__main__":
    unittest.main()
