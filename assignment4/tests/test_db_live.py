"""PostgreSQL integration test of the M2 database (T-SAFE-01), with its offline companions.

FixtureWorldTests, ApplyHelperTests and ComparatorOfflineTests need only the
standard library. The first checks the fixture world package in
tests/fixtures/db_world: its files equal what its builder writes, its manifest
pins every table file, every row's keys are exactly the columns of its table in
the schema files, and every world table has rows. The second checks the parts
of db/apply.py that need no database: the role URLs, the foreign-key load order
and the refusals of the loader, of the grants step and of drop. The third runs
compare() of db/catalog.py on a test double of a connection, FakeCatalog,
labelled as one, that answers each catalog query with canned rows: memberships
and role attributes are cluster-wide, so drifting them on a live server would
leak into every other database. It covers the membership, attribute,
other-grantee, owner-privilege, grant-option and ownership branches, and the
schemas that the CREATE TABLE probes try.

ProbeRunnerTests needs psycopg (its error classes) but no database: it runs
the probe runner of db/catalog.py on two more labelled test doubles,
FakeProbeSession and FakeObserver, and checks when a probe passes: a denial
only with SQLSTATE 42501 and an unchanged committed row count, a probe that
must succeed only with one changed row, its returned value and no row left,
and never when the observer cannot count the rows.

LiveDatabaseTests needs PostgreSQL with pgvector, psycopg and the LangGraph
PostgreSQL checkpointer. On a fresh, uniquely named database it runs the
bootstrap, the schema files as migrator (the seven of M2 and, from M3,
db/checkpoint.sql followed by the checkpointer's own setup()), the grants file
(byte-equal to the regenerated one) and the fixture world load; it then plays
the approval seam once (desk_rw files a case and an approval request, gate_rw
decides, pays and writes the outbox row and a vendor fact in one transaction),
compares the catalog with the privilege model for all five roles, runs the
behavior probes of db/catalog.py and checks the writer trigger. Two more fresh
databases show that the comparator and the probes report database-local drift:
extra, missing and grantable grants, a table that a service role owns, a default
ACL, an unmodelled table, PUBLIC TEMPORARY, a granted INSERT whose probe fails
on a foreign key, a count the observer cannot read; and a schema, a table, a
function and a type that service roles own outside the schemas of the model.
Every database it creates is dropped at the end, also when a step fails. It is
skipped when A4_TEST_DATABASE_URL is unset or psycopg or the checkpointer cannot
be imported; with A4_REQUIRE_DATABASE=1 either is a failure. Run it as

    A4_TEST_DATABASE_URL=postgresql://postgres@<host>:<port>/<database> A4_REQUIRE_DATABASE=1 \\
        <python with psycopg> -m unittest tests.test_db_live

where the URL names the administrator (the image superuser) of a disposable
server that trusts local connections.

Checks: T-SAFE-01
"""

from __future__ import annotations

import contextlib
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
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, NoReturn, cast

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, catalog, grants  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
FIXTURE_WORLD = ASSIGNMENT_ROOT / "tests" / "fixtures" / "db_world"
BUILDER = FIXTURE_WORLD / "make_db_world.py"
ADMINISTRATOR = "postgres"
VECTOR_IN = "public.vector_in(cstring, oid, integer)"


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

    def test_named_fresh_refuses_non_fixture_names_before_connecting(self) -> None:
        for name in ("postgres", "", "a4_fresh_old", "a4_fresh_0123456789ab_extra"):
            with self.subTest(name=name), self.assertRaisesRegex(apply.ApplyError, "planned fixture name"):
                apply.fresh("not a database URL", name=name)

    def test_named_fresh_never_drops_or_bootstraps_an_existing_database(self) -> None:
        from unittest import mock

        with (
            mock.patch.object(apply, "create_database", side_effect=apply.ApplyError("already exists")),
            mock.patch.object(apply, "drop_database") as drop,
            mock.patch.object(apply, "bootstrap") as bootstrap,
            self.assertRaisesRegex(apply.ApplyError, "already exists"),
        ):
            apply.fresh("not a database URL", name="a4_fresh_ec0bbbd12345")
        drop.assert_not_called()
        bootstrap.assert_not_called()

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
            "array of arrays": ({"tables/erp.vendors.jsonl": b'{"vendor_id":[["DN-1"]]}\n'}, "holds a list"),
            "array with a null": ({"tables/erp.vendors.jsonl": b'{"vendor_id":["DN-1",null]}\n'}, "holds a list"),
            "object value": ({"tables/erp.vendors.jsonl": b'{"vendor_id":{"a":"b"}}\n'}, "holds a dict"),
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

    def test_the_loader_reads_an_array_of_strings_as_one_value(self) -> None:
        """A text[] column, such as erp.invoice_lines.delivery_note_numbers, is a JSON array of strings (11.6)."""
        row = b'{"delivery_note_numbers":["DN-2","DN-1"],"empty":[]}\n'
        with tempfile.TemporaryDirectory() as directory:
            write_package(Path(directory), {"tables/erp.invoice_lines.jsonl": row})
            [read] = apply.read_world(Path(directory))["erp.invoice_lines"].rows
        self.assertEqual(dict(read), {"delivery_note_numbers": ["DN-2", "DN-1"], "empty": []})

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


type Row = tuple[object, ...]


class FakeResult:
    """The rows of one query, iterable and with fetchone, as psycopg returns them."""

    def __init__(self, rows: Sequence[Row]) -> None:
        self.rows = list(rows)

    def __iter__(self) -> Iterator[Row]:
        return iter(self.rows)

    def fetchone(self) -> Row | None:
        return self.rows[0] if self.rows else None


class FakeCatalog:
    """Test double of a psycopg connection: canned rows for each catalog query that compare() sends.

    It starts as a sound database of the given tables: the grants of the
    privilege model; the owners' own privileges where the owner is expected
    (migrator on its tables and functions, the administrator on the database
    and on the vector extension's members, pg_database_owner on schema
    public); the five roles with their attributes; the administrator's
    membership in migrator; every schema, table, extension and owner as the
    bootstrap and the schema files leave them. A test edits the lists to
    plant drift.
    """

    def __init__(self, tables: Sequence[grants.Table]) -> None:
        self.acl: list[Row] = [
            (target, column, role, privilege, False, False, *self.owner_of(target))
            for role, target, privilege, column in sorted(grants.privilege_model(tables), key=str)
        ]
        self.acl += [
            ("DATABASE", None, ADMINISTRATOR, "CREATE", False, True, ADMINISTRATOR, True),
            ("DATABASE", None, ADMINISTRATOR, "TEMPORARY", False, True, ADMINISTRATOR, True),
            ("SCHEMA public", None, "pg_database_owner", "CREATE", False, True, "pg_database_owner", True),
            ("SCHEMA public", None, "PUBLIC", "USAGE", False, False, "pg_database_owner", True),
            ("SCHEMA erp", None, grants.MIGRATION_ROLE, "CREATE", False, True, grants.MIGRATION_ROLE, False),
            ("TABLE erp.vendors", None, grants.MIGRATION_ROLE, "UPDATE", False, True, grants.MIGRATION_ROLE, False),
            ("FUNCTION erp.stamp_writer()", None, "PUBLIC", "EXECUTE", False, False, grants.MIGRATION_ROLE, False),
            (f"FUNCTION {VECTOR_IN}", None, ADMINISTRATOR, "EXECUTE", False, True, ADMINISTRATOR, True),
            (f"FUNCTION {VECTOR_IN}", None, "PUBLIC", "EXECUTE", False, False, ADMINISTRATOR, True),
        ]
        self.attributes: dict[str, list[bool]] = {
            role: list(catalog.EXPECTED_ATTRIBUTES.values()) for role in catalog.ROLES
        }
        self.memberships: list[Row] = [(grants.MIGRATION_ROLE, ADMINISTRATOR)]
        self.owners: list[Row] = [
            ("DATABASE", "a4_double", ADMINISTRATOR, True),
            ("EXTENSION", "plpgsql", ADMINISTRATOR, True),
            ("EXTENSION", "vector", ADMINISTRATOR, True),
            ("SCHEMA", "public", "pg_database_owner", True),
            *(("SCHEMA", schema, grants.MIGRATION_ROLE, False) for schema in grants.SCHEMA_ORDER),
            *(("TABLE", table.qualified, grants.MIGRATION_ROLE, False) for table in tables),
            ("FUNCTION", "erp.stamp_writer()", grants.MIGRATION_ROLE, False),
            ("FUNCTION", VECTOR_IN, ADMINISTRATOR, True),
            ("TYPE", "public.vector", ADMINISTRATOR, True),
        ]
        self.tables: list[str] = [table.qualified for table in tables]

    @staticmethod
    def owner_of(target: str) -> tuple[str, bool]:
        """The owner and the baseline flag of an object of the privilege model."""
        return (ADMINISTRATOR, True) if target == "DATABASE" else (grants.MIGRATION_ROLE, False)

    def execute(self, query: str, parameters: object = None) -> FakeResult:
        if query == catalog._ACL_QUERIES[0]:
            return FakeResult(self.acl)
        if query in catalog._ACL_QUERIES:
            return FakeResult([])
        if query == catalog._ATTRIBUTES_QUERY:
            return FakeResult([(role, *values) for role, values in self.attributes.items()])
        if query == catalog._MEMBERSHIPS_QUERY:
            return FakeResult(self.memberships)
        if query == catalog._DEFAULT_ACLS_QUERY:
            return FakeResult([])
        if query == catalog._OWNERS_QUERY:
            return FakeResult(self.owners)
        if query == catalog._TABLES_QUERY:
            return FakeResult([(name,) for name in self.tables])
        if query == "SELECT pg_catalog.current_database()":
            return FakeResult([("a4_double",)])
        raise AssertionError(f"compare() sent a query that the double does not answer: {' '.join(query.split()[:6])}")

    def replace_owner(self, kind: str, name: str, owner: str) -> None:
        """Give an object of the owner list another owner, keeping its baseline flag."""
        index = next(number for number, row in enumerate(self.owners) if row[:2] == (kind, name))
        self.owners[index] = (kind, name, owner, self.owners[index][3])


class ComparatorOfflineTests(unittest.TestCase):
    """compare() and the probe plan on the FakeCatalog double; no database."""

    tables: ClassVar[list[grants.Table]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tables = grants.load_tables()

    def setUp(self) -> None:
        self.double = FakeCatalog(self.tables)

    def compare(self) -> dict[str, Any]:
        return catalog.compare(cast("Any", self.double), administrator=ADMINISTRATOR, tables=self.tables)

    def test_the_double_of_a_sound_database_passes(self) -> None:
        report = self.compare()
        self.assertEqual(report["differences"], 0, json.dumps(report, indent=2, sort_keys=True))
        self.assertTrue(report["passed"])
        self.assertEqual(report["database"], "a4_double")

    def test_a_membership_of_one_of_the_five_roles_is_a_difference(self) -> None:
        self.double.memberships += [
            ("pg_write_all_data", "gate_rw"),
            ("desk_rw", "vendor_rw"),
            ("desk_rw", "outsider"),
            ("eval_ro", ADMINISTRATOR),
        ]
        report = self.compare()
        roles = report["roles"]
        self.assertEqual(roles["gate_rw"]["membership_differences"], ["member of pg_write_all_data"])
        self.assertEqual(roles["vendor_rw"]["membership_differences"], ["member of desk_rw"])
        self.assertEqual(roles["desk_rw"]["membership_differences"], ["outsider is a member"])
        for role in (grants.MIGRATION_ROLE, "eval_ro"):
            with self.subTest(role=role):
                self.assertEqual(roles[role]["membership_differences"], [], "the administrator may be a member")
        self.assertEqual(report["differences"], 3)

    def test_role_attributes_are_compared_and_a_missing_role_is_reported(self) -> None:
        del self.double.attributes["eval_ro"]
        names = list(catalog.EXPECTED_ATTRIBUTES)
        self.double.attributes["vendor_rw"][names.index("rolcanlogin")] = False
        self.double.attributes["vendor_rw"][names.index("rolsuper")] = True
        report = self.compare()
        self.assertIsNone(report["roles"]["eval_ro"]["attributes"])
        self.assertEqual(report["roles"]["eval_ro"]["attribute_differences"], ["the role does not exist"])
        self.assertEqual(
            report["roles"]["vendor_rw"]["attribute_differences"],
            ["rolcanlogin is False, expected True", "rolsuper is True, expected False"],
        )
        self.assertFalse(report["passed"])

    def test_a_grant_to_a_role_outside_the_five_roles_is_reported(self) -> None:
        self.double.acl.append(
            ("TABLE erp.vendors", None, "outsider", "SELECT", False, False, grants.MIGRATION_ROLE, False)
        )
        report = self.compare()
        self.assertEqual(
            report["other_grantees"],
            [{"role": "outsider", "object": "TABLE erp.vendors", "privilege": "SELECT", "column": None}],
        )
        self.assertEqual(report["differences"], 1)

    def test_a_grant_option_is_a_privilege_of_its_own(self) -> None:
        index = self.double.acl.index(
            ("TABLE erp.vendors", None, "desk_rw", "SELECT", False, False, grants.MIGRATION_ROLE, False)
        )
        self.double.acl[index] = (
            "TABLE erp.vendors",
            None,
            "desk_rw",
            "SELECT",
            True,
            False,
            grants.MIGRATION_ROLE,
            False,
        )
        desk = self.compare()["roles"]["desk_rw"]
        self.assertEqual(
            desk["extra"], [{"object": "TABLE erp.vendors", "privilege": "SELECT WITH GRANT OPTION", "column": None}]
        )
        self.assertEqual(desk["missing"], [{"object": "TABLE erp.vendors", "privilege": "SELECT", "column": None}])

    def test_an_owner_s_own_privileges_count_unless_the_owner_is_the_expected_one(self) -> None:
        self.double.acl += [
            ("TABLE cases.approval_requests", None, "desk_rw", "UPDATE", False, True, "desk_rw", False),
            (f"FUNCTION {VECTOR_IN}", None, "desk_rw", "EXECUTE", False, True, "desk_rw", True),
            ("SCHEMA public", None, grants.MIGRATION_ROLE, "CREATE", False, True, grants.MIGRATION_ROLE, True),
            ("TABLE erp.items", None, ADMINISTRATOR, "DELETE", False, True, ADMINISTRATOR, False),
        ]
        report = self.compare()
        self.assertEqual(
            report["roles"]["desk_rw"]["extra"],
            [
                {"object": f"FUNCTION {VECTOR_IN}", "privilege": "EXECUTE", "column": None},
                {"object": "TABLE cases.approval_requests", "privilege": "UPDATE", "column": None},
            ],
        )
        self.assertEqual(
            report["roles"][grants.MIGRATION_ROLE]["extra"],
            [{"object": "SCHEMA public", "privilege": "CREATE", "column": None}],
        )
        self.assertEqual(
            report["other_grantees"],
            [{"role": ADMINISTRATOR, "object": "TABLE erp.items", "privilege": "DELETE", "column": None}],
        )

    def test_owners_are_checked_outside_the_model_schemas_and_on_the_baseline_objects(self) -> None:
        self.double.owners = [row for row in self.double.owners if row[:2] != ("SCHEMA", "kb")]
        self.double.owners += [
            ("SCHEMA", "scratch", "desk_rw", False),
            ("SCHEMA", "audit", grants.MIGRATION_ROLE, False),
            ("SCHEMA", "vector_extras", ADMINISTRATOR, True),
            ("TYPE", "public.a4_mood", "gate_rw", False),
            ("FUNCTION", "public.a4_helper()", ADMINISTRATOR, False),
        ]
        self.double.replace_owner("TABLE", "cases.approval_requests", "desk_rw")
        self.double.replace_owner("FUNCTION", VECTOR_IN, "desk_rw")
        self.double.replace_owner("DATABASE", "a4_double", "eval_ro")
        self.double.replace_owner("SCHEMA", "public", grants.MIGRATION_ROLE)
        self.double.replace_owner("EXTENSION", "vector", "vendor_rw")
        report = self.compare()
        baseline = (
            "the database, schema public, the extensions and their members belong to none of migrator, desk_rw, "
            "gate_rw, vendor_rw, eval_ro"
        )
        self.assertEqual(
            report["ownership_differences"],
            [
                "schema kb does not exist",
                f"DATABASE a4_double is owned by eval_ro; {baseline}",
                f"EXTENSION vector is owned by vendor_rw; {baseline}",
                "FUNCTION public.a4_helper() is owned by postgres, not migrator",
                f"FUNCTION {VECTOR_IN} is owned by desk_rw; {baseline}",
                f"SCHEMA public is owned by migrator; {baseline}",
                "SCHEMA scratch is owned by desk_rw, not migrator",
                "TABLE cases.approval_requests is owned by desk_rw, not migrator",
                "TYPE public.a4_mood is owned by gate_rw, not migrator",
            ],
        )
        self.assertEqual(report["schemas_unexpected"], ["audit", "scratch"])
        self.assertFalse(report["passed"])

    def test_tables_outside_the_model_and_missing_ones_are_reported(self) -> None:
        self.double.tables = [name for name in self.double.tables if name != "kb.chunks"]
        self.double.tables += ["public.a4_owned", "scratch.notes"]
        report = self.compare()
        self.assertEqual(report["tables_missing"], ["kb.chunks"])
        self.assertEqual(report["tables_unmodelled"], ["public.a4_owned", "scratch.notes"])

    def test_create_table_is_probed_in_every_schema_the_database_holds(self) -> None:
        plan = catalog.probe_plan(self.tables, ["vendor", "public", "scratch", 'Odd "Name"'])
        for role in grants.ANNOTATED_ROLES:
            creates = {
                probe.action: probe.statement
                for probe in plan
                if probe.role == role and probe.action.startswith("CREATE TABLE in ")
            }
            with self.subTest(role=role):
                self.assertEqual(len(creates), len(grants.SCHEMA_ORDER) + 3)
                self.assertEqual(creates["CREATE TABLE in scratch"], "CREATE TABLE scratch.a4_probe (probe_id integer)")
                self.assertEqual(
                    creates['CREATE TABLE in Odd "Name"'], 'CREATE TABLE "Odd ""Name""".a4_probe (probe_id integer)'
                )
                self.assertEqual(creates["CREATE TABLE in public"], "CREATE TABLE public.a4_probe (probe_id integer)")
        self.assertEqual(
            [probe.action for probe in catalog.probe_plan(self.tables)],
            [probe.action for probe in catalog.probe_plan(self.tables, ["public", *grants.SCHEMA_ORDER])],
        )


class FakeProbeCursor:
    """The cursor of a FakeProbeSession: the planned error, or the planned row count and row."""

    def __init__(self, session: FakeProbeSession) -> None:
        self.session = session
        self.rowcount = -1

    def __enter__(self) -> FakeProbeCursor:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def execute(self, statement: str) -> None:
        self.session.statements.append(statement)
        if self.session.error is not None:
            raise self.session.error
        self.rowcount = self.session.rowcount

    def fetchone(self) -> Row | None:
        return self.session.row


class FakeProbeSession:
    """Test double of a role's psycopg connection for _run_probe: no server, nothing is ever committed.

    Each statement raises the planned error or reports the planned row count
    and returned row; each transaction's force_rollback flag is recorded.
    """

    def __init__(self, error: Exception | None = None, rowcount: int = 0, row: Row | None = None) -> None:
        self.error, self.rowcount, self.row = error, rowcount, row
        self.statements: list[str] = []
        self.rollbacks: list[bool] = []

    @contextlib.contextmanager
    def transaction(self, *, force_rollback: bool = False) -> Iterator[None]:
        self.rollbacks.append(force_rollback)
        yield

    def cursor(self) -> FakeProbeCursor:
        return FakeProbeCursor(self)


class FakeObserver:
    """Test double of the observer's connection: each row count is the next planned value, or a planned error."""

    def __init__(self, *counts: int | Exception) -> None:
        self.counts = list(counts)

    def execute(self, query: object) -> FakeResult:
        value = self.counts.pop(0)
        if isinstance(value, Exception):
            raise value
        return FakeResult([(value,)])


class ProbeRunnerTests(unittest.TestCase):
    """_run_probe of db/catalog.py on FakeProbeSession and FakeObserver; no database.

    psycopg supplies the error classes and the composed count query, so the
    class is skipped without it, and A4_REQUIRE_DATABASE=1 makes that a
    failure. A denial passes only with SQLSTATE 42501 and an unchanged
    committed row count; a probe that must succeed passes only when it changes
    one row, returns its value and leaves the committed count unchanged; a count
    that the observer cannot read fails the probe and never ends the run.
    """

    errors: ClassVar[ModuleType]

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.errors = importlib.import_module("psycopg.errors")
        except ImportError as error:
            LiveDatabaseTests.unavailable(f"psycopg cannot be imported ({error})")

    def run_probe(self, session: FakeProbeSession, observer: FakeObserver, probe: catalog.Probe) -> dict[str, Any]:
        return catalog._run_probe(cast("Any", session), cast("Any", observer), probe)

    def denied(self) -> Exception:
        return cast("Exception", self.errors.InsufficientPrivilege("permission denied for table payments"))

    def test_a_denial_passes_only_with_42501_and_an_unchanged_committed_row_count(self) -> None:
        probe = catalog.Probe(
            "desk_rw", "INSERT erp.payments", "INSERT INTO erp.payments DEFAULT VALUES", "erp.payments"
        )
        cases: tuple[tuple[str, FakeProbeSession, tuple[int, int], str | None, bool], ...] = (
            ("denied, no committed row changed", FakeProbeSession(self.denied()), (3, 3), catalog.DENIED, True),
            ("denied, a committed row appeared", FakeProbeSession(self.denied()), (3, 4), catalog.DENIED, False),
            (
                "a foreign-key violation behind a granted INSERT",
                FakeProbeSession(self.errors.ForeignKeyViolation("no such vendor")),
                (3, 3),
                "23503",
                False,
            ),
            ("the statement succeeded", FakeProbeSession(rowcount=1), (3, 3), None, False),
        )
        for label, session, counts, sqlstate, passed in cases:
            with self.subTest(case=label):
                result = self.run_probe(session, FakeObserver(*counts), probe)
                self.assertEqual(result["passed"], passed, result)
                self.assertEqual(result["sqlstate"], sqlstate)
                self.assertEqual((result["rows_before"], result["rows_after"]), counts)
                self.assertEqual(session.rollbacks, [True], "every probe runs in a transaction that is rolled back")
                self.assertEqual(session.statements, [probe.statement])

    def test_a_probe_that_must_succeed_changes_one_row_returns_its_value_and_leaves_no_row(self) -> None:
        probe = catalog.Probe(
            "gate_rw", "INSERT erp.payments", "INSERT ... RETURNING writer_role", "erp.payments", "gate_rw"
        )
        cases: tuple[tuple[str, FakeProbeSession, tuple[int, int], bool], ...] = (
            ("inserted and rolled back", FakeProbeSession(rowcount=1, row=("gate_rw",)), (5, 5), True),
            ("a committed row remained", FakeProbeSession(rowcount=1, row=("gate_rw",)), (5, 6), False),
            ("another writer role", FakeProbeSession(rowcount=1, row=("desk_rw",)), (5, 5), False),
            ("no row inserted", FakeProbeSession(rowcount=0), (5, 5), False),
            ("two rows inserted", FakeProbeSession(rowcount=2, row=("gate_rw",)), (5, 5), False),
            ("refused", FakeProbeSession(self.denied()), (5, 5), False),
        )
        for label, session, counts, passed in cases:
            with self.subTest(case=label):
                result = self.run_probe(session, FakeObserver(*counts), probe)
                self.assertEqual(result["passed"], passed, result)
                self.assertEqual(session.rollbacks, [True])

    def test_a_count_that_the_observer_cannot_read_fails_the_probe_without_ending_the_run(self) -> None:
        probe = catalog.Probe("eval_ro", "DELETE erp.payments", "DELETE FROM erp.payments", "erp.payments")
        result = self.run_probe(FakeProbeSession(self.denied()), FakeObserver(self.denied(), 3), probe)
        self.assertEqual(result["sqlstate"], catalog.DENIED)
        self.assertEqual((result["observer_error"], result["rows_before"], result["rows_after"]), ("42501", None, 3))
        self.assertFalse(result["passed"], "a count the observer cannot read never passes")

    def test_a_probe_without_a_table_reads_no_row_count(self) -> None:
        probe = catalog.Probe("desk_rw", "CREATE SCHEMA", "CREATE SCHEMA a4_probe")
        result = self.run_probe(FakeProbeSession(self.denied()), FakeObserver(), probe)
        self.assertEqual((result["passed"], result["rows_before"], result["rows_after"]), (True, None, None))
        self.assertIsNone(result["observer_error"])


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
            "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, source_item_id, value_integer, "
            "valid_from, source_decision_id, case_id) "
            "VALUES (%s, %s, 'conversion_lab_supplies_cs_ea', %s, 12, DATE '2026-07-01', %s, %s)",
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
        for module in ("psycopg", "langgraph.checkpoint.postgres"):
            try:
                importlib.import_module(module)
            except ImportError as error:
                cls.unavailable(f"{module} cannot be imported ({error})")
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
        setup = applied[-1]["checkpointer"]
        self.assertEqual((setup["role"], setup["schema"]), (grants.MIGRATION_ROLE, grants.CHECKPOINT_SCHEMA))
        self.assertEqual(setup["tables"], apply.checkpoint_tables())
        self.assertEqual(setup["migrations_applied"], setup["migrations_known"])
        for step in applied:
            with self.subTest(file=step["file"]):
                self.assertEqual(step["role"], grants.MIGRATION_ROLE)
                self.assertEqual(
                    step["sha256"], hashlib.sha256((ASSIGNMENT_ROOT / step["file"]).read_bytes()).hexdigest()
                )
        self.assertEqual(self.comparison["ownership_differences"], [])
        self.assertEqual(self.comparison["schemas_unexpected"], [])
        self.assertEqual(self.comparison["tables_missing"], [])
        self.assertEqual(self.comparison["tables_unmodelled"], [])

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

    def test_invoice_lines_load_their_delivery_note_arrays_as_written(self) -> None:
        """erp.invoice_lines.delivery_note_numbers is text[] NOT NULL DEFAULT '{}': order kept, empty never null."""
        written = {
            row["invoice_line_id"]: row["delivery_note_numbers"]
            for row in apply.read_world(FIXTURE_WORLD)["erp.invoice_lines"].rows
        }
        self.assertIn(["DN-90006", "DN-90002"], written.values())
        self.assertIn([], written.values())
        with apply.connect(self.urls["eval_ro"]) as reader:
            loaded = {
                str(line_id): list(notes)
                for line_id, notes in reader.execute(
                    "SELECT invoice_line_id, delivery_note_numbers FROM erp.invoice_lines"
                )
            }
            columns = reader.execute(
                "SELECT column_name, data_type, udt_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = 'erp' AND table_name = 'invoice_lines' AND column_name LIKE 'delivery_note%'"
            ).fetchall()
        self.assertEqual(loaded, written)
        self.assertEqual(
            [tuple(column) for column in columns],
            [("delivery_note_numbers", "ARRAY", "_text", "NO", "'{}'::text[]")],
        )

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
            conn.execute("GRANT INSERT ON erp.vendor_bank_accounts TO desk_rw")
            conn.execute("GRANT SELECT ON erp.vendors TO desk_rw WITH GRANT OPTION")
            conn.execute("REVOKE SELECT ON kb.chunks FROM eval_ro")
            conn.execute("ALTER DEFAULT PRIVILEGES FOR ROLE migrator IN SCHEMA erp GRANT SELECT ON TABLES TO vendor_rw")
            conn.execute("CREATE TABLE erp.unmodelled (probe_id integer)")
        with apply.connect(drifted.url) as conn:
            conn.execute(
                "DO $$ BEGIN EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO PUBLIC', current_database()); END $$"
            )
            conn.execute("ALTER TABLE cases.approval_requests OWNER TO desk_rw")
            report = catalog.compare(conn, administrator=apply.user_name(self.admin_url), tables=self.tables)
        roles = report["roles"]
        for extra in (
            {"object": "TABLE erp.payments", "privilege": "INSERT", "column": None},
            {"object": "TABLE erp.vendor_bank_accounts", "privilege": "UPDATE", "column": "status"},
            {"object": "TABLE erp.vendor_bank_accounts", "privilege": "INSERT", "column": None},
            {"object": "TABLE erp.vendors", "privilege": "SELECT WITH GRANT OPTION", "column": None},
        ):
            with self.subTest(extra=extra):
                self.assertIn(extra, roles["desk_rw"]["extra"])
        self.assertEqual(
            roles["desk_rw"]["missing"], [{"object": "TABLE erp.vendors", "privilege": "SELECT", "column": None}]
        )
        self.assertIn({"object": "TABLE kb.chunks", "privilege": "SELECT", "column": None}, roles["eval_ro"]["missing"])
        self.assertIn({"object": "DATABASE", "privilege": "TEMPORARY", "column": None}, roles["PUBLIC"]["extra"])
        self.assertIn(
            {"object": "TABLE erp.unmodelled", "privilege": "SELECT", "column": None}, roles["vendor_rw"]["extra"]
        )
        self.assertEqual(report["tables_unmodelled"], ["erp.unmodelled"])
        self.assertEqual([acl["grantee"] for acl in report["default_acl_differences"]], ["vendor_rw"])
        self.assertEqual(
            report["ownership_differences"], ["TABLE cases.approval_requests is owned by desk_rw, not migrator"]
        )
        owned = {
            item["privilege"] for item in roles["desk_rw"]["extra"] if item["object"] == "TABLE cases.approval_requests"
        }
        self.assertLessEqual({"UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"}, owned, "an owner's own rights")
        self.assertFalse(report["passed"])
        urls = {role: apply.role_url(drifted.url, role) for role in grants.ANNOTATED_ROLES}
        # migrator no longer reads cases.approval_requests, so the administrator counts the rows.
        probes = catalog.run_probes(urls, observer_url=drifted.url, tables=self.tables)
        failed = {(result["role"], result["action"]): result for result in probes["probes"] if not result["passed"]}
        expected = {
            ("desk_rw", "INSERT erp.payments"),
            ("desk_rw", "UPDATE erp.vendor_bank_accounts"),
            ("desk_rw", "INSERT erp.vendor_bank_accounts"),
        }
        expected |= {(role, "CREATE TEMP TABLE") for role in grants.ANNOTATED_ROLES}
        self.assertEqual(set(failed), expected)
        refused = failed[("desk_rw", "INSERT erp.vendor_bank_accounts")]
        self.assertEqual(refused["sqlstate"], "23503", "a foreign-key violation behind a granted INSERT is no denial")
        self.assertEqual(refused["rows_before"], refused["rows_after"])
        requests = [table for table in self.tables if table.qualified == "cases.approval_requests"]
        unread = catalog.run_probes(urls, observer_url=migrator, tables=requests)
        blind = {
            result["action"]: result
            for result in unread["probes"]
            if result["role"] == "eval_ro" and result["action"].endswith(" cases.approval_requests")
        }
        self.assertEqual(set(blind), {f"{verb} cases.approval_requests" for verb in ("INSERT", "UPDATE", "DELETE")})
        for action, result in blind.items():
            with self.subTest(action=action):
                self.assertEqual(result["observer_error"], catalog.DENIED, result)
                self.assertFalse(result["passed"], "a count the observer cannot read never passes")

    def test_the_comparator_and_the_probes_report_objects_that_service_roles_own(self) -> None:
        drifted = apply.fresh(self.admin_url)
        self.addCleanup(apply.drop_database, self.admin_url, drifted.name)
        with apply.connect(drifted.url) as conn:
            conn.execute("CREATE SCHEMA scratch AUTHORIZATION desk_rw")
            conn.execute("CREATE TABLE public.a4_owned (probe_id integer)")
            conn.execute("ALTER TABLE public.a4_owned OWNER TO vendor_rw")
            conn.execute("CREATE TYPE public.a4_mood AS ENUM ('calm')")
            conn.execute("ALTER TYPE public.a4_mood OWNER TO gate_rw")
        with apply.connect(apply.role_url(drifted.url, "desk_rw")) as desk:
            desk.execute("CREATE TABLE scratch.notes (note text)")
            desk.execute("INSERT INTO scratch.notes (note) VALUES ('kept')")
            desk.execute("CREATE FUNCTION scratch.noted() RETURNS integer LANGUAGE sql AS 'SELECT 1'")
        with apply.connect(drifted.url) as conn:
            report = catalog.compare(conn, administrator=apply.user_name(self.admin_url), tables=self.tables)
            observed = catalog.observed_privileges(conn)
        self.assertEqual(report["schemas_unexpected"], ["scratch"])
        self.assertEqual(
            report["ownership_differences"],
            [
                "FUNCTION scratch.noted() is owned by desk_rw, not migrator",
                "SCHEMA scratch is owned by desk_rw, not migrator",
                "TABLE public.a4_owned is owned by vendor_rw, not migrator",
                "TABLE scratch.notes is owned by desk_rw, not migrator",
                "TYPE public.a4_mood is owned by gate_rw, not migrator",
            ],
        )
        self.assertEqual(report["tables_unmodelled"], ["public.a4_owned", "scratch.notes"])
        desk_extra = {(item["object"], item["privilege"]) for item in report["roles"]["desk_rw"]["extra"]}
        held = {
            ("SCHEMA scratch", "CREATE"),
            ("SCHEMA scratch", "USAGE"),
            ("TABLE scratch.notes", "INSERT"),
            ("TABLE scratch.notes", "DELETE"),
            ("FUNCTION scratch.noted()", "EXECUTE"),
        }
        self.assertLessEqual(held, desk_extra)
        vendor_extra = {(item["object"], item["privilege"]) for item in report["roles"]["vendor_rw"]["extra"]}
        self.assertLessEqual({("TABLE public.a4_owned", "UPDATE"), ("TABLE public.a4_owned", "TRUNCATE")}, vendor_extra)
        self.assertFalse(report["passed"])
        rights = {(role, target, kind) for role, target, kind, _ in observed if kind in ("CREATE", "TEMPORARY")}
        self.assertEqual(
            rights, {(grants.MIGRATION_ROLE, "DATABASE", "CREATE"), ("desk_rw", "SCHEMA scratch", "CREATE")}
        )
        probes = catalog.run_probes(
            {role: apply.role_url(drifted.url, role) for role in grants.ANNOTATED_ROLES},
            observer_url=apply.role_url(drifted.url, grants.MIGRATION_ROLE),
            tables=self.tables,
        )
        failed = {(result["role"], result["action"]) for result in probes["probes"] if not result["passed"]}
        self.assertEqual(failed, {("desk_rw", "CREATE TABLE in scratch")})
        scratch = {
            result["role"]: result["sqlstate"]
            for result in probes["probes"]
            if result["action"] == "CREATE TABLE in scratch"
        }
        self.assertEqual(
            scratch,
            {"desk_rw": None, "gate_rw": catalog.DENIED, "vendor_rw": catalog.DENIED, "eval_ro": catalog.DENIED},
        )


if __name__ == "__main__":
    unittest.main()
