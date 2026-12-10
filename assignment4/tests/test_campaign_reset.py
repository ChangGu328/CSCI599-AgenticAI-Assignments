"""Tests of evals/campaign/reset.py: the batch resets of test-set specification 13.4, which keep the telemetry.

Offline, the table lists are checked against the schema files (db/grants.py's catalog and the foreign keys the
files declare) and the dev world package; every statement is checked as data; the full reset runs against a
recording connection that answers the catalog queries; the counter wait runs on a fake clock. The class
FullResetDatabase runs the full reset on a fresh database with the dev world: skipped without
A4_TEST_DATABASE_URL, and with A4_REQUIRE_DATABASE=1 a missing URL is a failure. Standard library only otherwise.

Checks: T-EVAL-02
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import sys
import unittest
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, grants  # noqa: E402
from evals.campaign import reset  # noqa: E402

DEV_WORLD = ASSIGNMENT_ROOT / "evals" / "worlds" / "dev"
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
RELOAD_ORDER = ("erp.bank_account_change_records", "erp.vendor_bank_accounts", "erp.payment_history")
TELEMETRY = ("telemetry.ingress_requests", "telemetry.vendor_ingress_requests")


def world() -> dict[str, apply.WorldTable]:
    return apply.read_world(DEV_WORLD)


class Result:
    """What a psycopg execute returns, as far as the reset reads it."""

    def __init__(self, rows: Sequence[tuple[Any, ...]] = ()) -> None:
        self.rows = list(rows)

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def __iter__(self) -> Iterator[tuple[Any, ...]]:
        return iter(self.rows)


class Copy:
    def __init__(self, cursor: Cursor) -> None:
        self.cursor = cursor
        self.rows: list[list[object]] = []

    def __enter__(self) -> Copy:
        return self

    def __exit__(self, *exc: object) -> None:
        self.cursor.rowcount = len(self.rows) - self.cursor.connection.short_copy

    def write_row(self, row: list[object]) -> None:
        self.rows.append(row)


class Cursor:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection
        self.rowcount = -1

    def __enter__(self) -> Cursor:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def copy(self, statement: str) -> Copy:
        self.connection.log.append(statement)
        copy = Copy(self)
        self.connection.copies[statement] = copy
        return copy


class FakeConnection:
    """A connection that answers the reset's catalog queries and counts and records every statement in order.

    references: the catalog's foreign keys; static: row counts of the kept world tables (default: the package's);
    telemetry_after: telemetry row counts after the TRUNCATE (default: unchanged); short_copy: rows a COPY loses."""

    def __init__(
        self,
        package: Mapping[str, apply.WorldTable],
        references: Sequence[tuple[str, str]],
        static: Mapping[str, int] | None = None,
        telemetry_after: Mapping[str, int] | None = None,
        short_copy: int = 0,
    ) -> None:
        self.package = package
        self.references = list(references)
        self.static = dict(static or {})
        self.telemetry = {"telemetry.ingress_requests": 40, "telemetry.vendor_ingress_requests": 7}
        self.telemetry_after = dict(telemetry_after or {})
        self.short_copy = short_copy
        self.log: list[str] = []
        self.copies: dict[str, Copy] = {}
        self.truncated = False
        self.outcome = ""

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, *exc: object) -> None:
        self.log.append("CLOSE")

    @contextlib.contextmanager
    def transaction(self) -> Iterator[None]:
        self.log.append("BEGIN")
        try:
            yield
        except BaseException:
            self.outcome = "ROLLBACK"
            self.log.append("ROLLBACK")
            raise
        self.outcome = "COMMIT"
        self.log.append("COMMIT")

    def cursor(self) -> Cursor:
        return Cursor(self)

    def execute(self, statement: str, parameters: Mapping[str, object] | None = None) -> Result:
        self.log.append(statement)
        if statement == apply._REFERENCES_QUERY:
            return Result(self.references)
        if statement == reset._TELEMETRY_TABLES_QUERY:
            return Result([(name,) for name in sorted(self.telemetry)])
        if statement == apply._COLUMNS_QUERY:
            assert parameters == {"schemas": list(apply.WORLD_SCHEMAS)}
            return Result([(name, column) for name, table in self.package.items() for column in table.rows[0]])
        if statement.startswith("TRUNCATE"):
            self.truncated = True
            return Result()
        if statement.startswith("SELECT count(*) FROM "):
            schema, _, name = statement.removeprefix("SELECT count(*) FROM ").replace('"', "").partition(".")
            table = f"{schema}.{name}"
            if table in self.telemetry:
                after = self.telemetry_after.get(table, self.telemetry[table])
                return Result([(after if self.truncated else self.telemetry[table],)])
            return Result([(self.static.get(table, len(self.package[table].rows)),)])
        return Result()


class PlanTest(unittest.TestCase):
    """The table lists against the schema files and the world package."""

    def test_the_lists_agree_with_the_schema_files_and_the_dev_world(self) -> None:
        self.assertEqual(reset.plan_problems(world(), grants.load_tables(), reset.schema_file_references()), [])

    def test_what_is_emptied_reloaded_and_kept(self) -> None:
        tables = {table.qualified for table in grants.load_tables()}
        package = set(world())
        self.assertEqual(len(reset.TRUNCATED), 29)
        self.assertEqual(reset.TRUNCATED, tuple(sorted({*reset.RUNTIME_TABLES, *reset.RELOADED_TABLES})))
        self.assertLessEqual(set(reset.TRUNCATED), tables)
        self.assertFalse([name for name in reset.TRUNCATED if name.startswith("telemetry.")])
        self.assertLessEqual(set(reset.RELOADED_TABLES), package)
        self.assertFalse(set(reset.RUNTIME_TABLES) & package)
        self.assertEqual(set(reset.KEPT_TABLES), {"approvals.controller_users", "cases.clerk_users",
                                                  "checkpoint.checkpoint_migrations"})  # fmt: skip
        self.assertFalse(set(reset.KEPT_TABLES) & reset.service_writable(grants.load_tables()))
        self.assertLessEqual(set(reset.KEPT_TABLES), tables)

    def test_every_table_a_service_writes_is_emptied_and_no_telemetry_table(self) -> None:
        writable = reset.service_writable(grants.load_tables())
        self.assertIn("erp.payments", writable)
        self.assertIn("cases.plan_versions", writable)
        self.assertNotIn("erp.vendors", writable)
        self.assertFalse([name for name in writable if name.startswith("telemetry.")])
        self.assertLessEqual(writable, set(reset.TRUNCATED))

    def test_no_foreign_key_leaves_or_enters_telemetry(self) -> None:
        references = reset.schema_file_references()
        self.assertGreater(len(references), 50)
        self.assertEqual(reset.telemetry_references(references), [])
        self.assertEqual(reset.closure_problems(reset.TRUNCATED, references), [])
        self.assertIn(("erp.payment_history", "erp.vendor_bank_accounts"), references)

    def test_a_disagreement_is_reported(self) -> None:
        tables, references, package = grants.load_tables(), reset.schema_file_references(), set(world())
        kept_child = [*references, ("kb.documents", "cases.cases")]
        found = reset.plan_problems(package, tables, kept_child)
        self.assertIn("kb.documents is written at run time, or refers to such a table, but is not emptied", found)
        self.assertIn("kb.documents references cases.cases, which the reset empties, but is not emptied itself", found)
        crossing = reset.plan_problems(package, tables, [*references, ("telemetry.trace_events", "cases.cases")])
        self.assertIn("a foreign key joins telemetry.trace_events and cases.cases, across telemetry", crossing)
        without = reset.plan_problems(package - {"erp.payment_history"}, tables, references)
        self.assertIn("erp.payment_history is reloaded but no table of the world package", without)
        planted = reset.plan_problems(package | {"cases.cases"}, tables, references)
        self.assertIn("cases.cases is runtime-only but the world package fills it", planted)
        self.assertIn("cases.cases is a world table but is not reloaded", planted)

    def test_the_reloaded_tables_follow_the_foreign_keys(self) -> None:
        plan = reset.reset_plan(world(), reset.schema_file_references())
        self.assertEqual(plan.reloaded, RELOAD_ORDER)
        self.assertEqual(set(plan.static), set(world()) - set(reset.RELOADED_TABLES))
        self.assertIn("kb.chunks", plan.static)

    def test_the_plan_record_of_the_dev_world(self) -> None:
        record = reset.plan_record(DEV_WORLD)
        package = world()
        self.assertEqual((record["record"], record["mode"]), ("a4-campaign-reset", "plan"))
        self.assertEqual(record["reloaded"], {name: len(package[name].rows) for name in RELOAD_ORDER})
        self.assertEqual(list(record["reloaded"]), list(RELOAD_ORDER))
        self.assertEqual(record["never"], ["telemetry"])
        self.assertEqual(record["counter_wait_seconds"], 62)
        self.assertEqual(record["statements"][2], reset.truncate_statement())
        self.assertEqual(len(record["statements"]), 6)
        self.assertTrue(json.dumps(record).isascii())


class StatementTest(unittest.TestCase):
    def test_one_truncate_restrict_of_exactly_the_emptied_tables(self) -> None:
        statement = reset.truncate_statement()
        self.assertTrue(statement.startswith('TRUNCATE TABLE "approvals"."decisions", "approvals"."evidence_'))
        self.assertTrue(statement.endswith(' "vendor"."a2a_message_ids", "vendor"."a2a_tasks" RESTRICT'))
        self.assertNotIn("CASCADE", statement.upper())
        self.assertNotIn("telemetry", statement)
        self.assertNotIn("IDENTITY", statement.upper())
        listed = statement.removeprefix("TRUNCATE TABLE ").removesuffix(" RESTRICT").split(", ")
        self.assertEqual(listed, [reset.quoted(name) for name in reset.TRUNCATED])

    def test_telemetry_is_never_truncated(self) -> None:
        with self.assertRaises(reset.ResetError):
            reset.truncate_statement(("cases.cases", "telemetry.ingress_requests"))

    def test_names_are_quoted_or_refused(self) -> None:
        self.assertEqual(reset.quoted("erp.payment_history"), '"erp"."payment_history"')
        for bad in ("cases", "Cases.cases", 'cases.cases"', "cases.cases; DROP TABLE x", "a.b.c", ""):
            with self.subTest(bad), self.assertRaises(reset.ResetError):
                reset.quoted(bad)

    def test_copy_and_count_statements(self) -> None:
        self.assertEqual(
            reset.copy_statement("erp.vendor_bank_accounts", ["account_id", "vendor_id"]),
            'COPY "erp"."vendor_bank_accounts" ("account_id", "vendor_id") FROM STDIN',
        )
        with self.assertRaises(reset.ResetError):
            reset.copy_statement("erp.vendor_bank_accounts", ['id") FROM PROGRAM ("x'])
        self.assertEqual(reset.count_statement("telemetry.ingress_requests"),
                         'SELECT count(*) FROM "telemetry"."ingress_requests"')  # fmt: skip

    def test_the_writing_statements_in_order(self) -> None:
        self.assertEqual(
            reset.session_statements(),
            ("SET LOCAL lock_timeout = '10s'", "SET LOCAL statement_timeout = '300s'"),
        )
        written = reset.statements({"erp.vendor_bank_accounts": ["a"], "erp.payment_history": ["b"]})
        self.assertEqual(
            written,
            [
                *reset.session_statements(),
                reset.truncate_statement(),
                'COPY "erp"."vendor_bank_accounts" ("a") FROM STDIN',
                'COPY "erp"."payment_history" ("b") FROM STDIN',
            ],
        )


class FullResetTest(unittest.TestCase):
    """The full reset's order and refusals, against a recording connection."""

    def setUp(self) -> None:
        self.package = world()
        self.references = reset.schema_file_references()
        self.plan = reset.reset_plan(self.package, self.references)

    def connection(self, **changes: Any) -> FakeConnection:
        return FakeConnection(self.package, changes.pop("references", self.references), **changes)

    def test_one_transaction_checks_first_truncates_once_reloads_in_order_and_commits(self) -> None:
        connection = self.connection()
        done = reset.full_reset(connection, self.package, self.plan)
        log = connection.log
        self.assertEqual(connection.outcome, "COMMIT")
        self.assertEqual(log[0], "BEGIN")
        self.assertEqual(log[1:3], list(reset.session_statements()))
        self.assertEqual(log[3], apply._REFERENCES_QUERY)
        truncates = [index for index, statement in enumerate(log) if statement.startswith("TRUNCATE")]
        self.assertEqual(len(truncates), 1)
        self.assertEqual(log[truncates[0]], reset.truncate_statement())
        before_truncate = log[: truncates[0]]
        for name in self.plan.static:
            self.assertIn(reset.count_statement(name), before_truncate)
        for name in TELEMETRY:
            self.assertIn(reset.count_statement(name), before_truncate)
            self.assertIn(reset.count_statement(name), log[truncates[0] :])
        copies = [statement for statement in log if statement.startswith("COPY")]
        self.assertEqual([statement.split('"')[1] + "." + statement.split('"')[3] for statement in copies],
                         list(RELOAD_ORDER))  # fmt: skip
        self.assertTrue(all(index > truncates[0] for index, s in enumerate(log) if s.startswith("COPY")))
        self.assertFalse([s for s in log if "telemetry" in s and not s.startswith(("SELECT count", "\n"))])
        self.assertEqual(log[-1], "COMMIT")
        for statement, copy in connection.copies.items():
            name = statement.split('"')[1] + "." + statement.split('"')[3]
            self.assertEqual(len(copy.rows), len(self.package[name].rows))
        self.assertEqual(done["reloaded"], {name: len(self.package[name].rows) for name in RELOAD_ORDER})
        self.assertEqual(done["telemetry_rows"], {"before": 47, "after": 47, "tables": 2})
        self.assertEqual(done["truncated"], list(reset.TRUNCATED))
        self.assertEqual(set(done["static_checked"]), set(self.plan.static))

    def test_a_catalog_key_from_a_kept_table_is_refused_before_any_change(self) -> None:
        connection = self.connection(references=[*self.references, ("kb.documents", "cases.cases")])
        with self.assertRaises(reset.ResetError) as raised:
            reset.full_reset(connection, self.package, self.plan)
        self.assertIn("refused before any change", str(raised.exception))
        self.assertFalse(connection.truncated)
        self.assertEqual(connection.outcome, "ROLLBACK")

    def test_a_catalog_key_across_telemetry_is_refused(self) -> None:
        connection = self.connection(references=[*self.references, ("telemetry.ingress_requests", "erp.vendors")])
        with self.assertRaises(reset.ResetError):
            reset.full_reset(connection, self.package, self.plan)
        self.assertFalse(connection.truncated)

    def test_a_static_table_unlike_the_package_is_refused(self) -> None:
        connection = self.connection(static={"kb.documents": len(self.package["kb.documents"].rows) + 1})
        with self.assertRaises(reset.ResetError) as raised:
            reset.full_reset(connection, self.package, self.plan)
        self.assertIn("kb.documents holds", str(raised.exception))
        self.assertFalse(connection.truncated)

    def test_lost_telemetry_rolls_back(self) -> None:
        connection = self.connection(telemetry_after={"telemetry.vendor_ingress_requests": 6})
        with self.assertRaises(reset.ResetError) as raised:
            reset.full_reset(connection, self.package, self.plan)
        self.assertIn("telemetry.vendor_ingress_requests", str(raised.exception))
        self.assertEqual(connection.outcome, "ROLLBACK")

    def test_a_short_copy_rolls_back(self) -> None:
        connection = self.connection(short_copy=1)
        with self.assertRaises(reset.ResetError):
            reset.full_reset(connection, self.package, self.plan)
        self.assertEqual(connection.outcome, "ROLLBACK")

    def test_run_full_waits_out_the_window_from_its_start(self) -> None:
        connection = self.connection()
        times = iter([1000.0, 1009.5])
        slept: list[float] = []
        record = reset.run_full(
            DEV_WORLD,
            reset.Target("postgresql://migrator@127.0.0.1:55434/countersign"),
            connector=lambda target: connection,
            sleep=slept.append,
            clock=lambda: next(times),
        )
        self.assertEqual(slept, [52.5])
        self.assertTrue(record["ok"])
        self.assertEqual(record["database"], "postgresql://migrator@127.0.0.1:55434/countersign")
        self.assertEqual(record["counters"]["tables_touched"], [])
        self.assertEqual(connection.log[-1], "CLOSE")

    def test_run_full_can_skip_the_wait(self) -> None:
        slept: list[float] = []
        record = reset.run_full(
            DEV_WORLD,
            reset.Target("postgresql://migrator@127.0.0.1:55434/countersign"),
            wait=False,
            connector=lambda target: self.connection(),
            sleep=slept.append,
            clock=lambda: 0.0,
        )
        self.assertEqual((record["counters"], slept), ("skipped", []))


class CountersTest(unittest.TestCase):
    def test_the_window_is_the_services_window(self) -> None:
        for relative in ("src/servicekit/ingress.py", "src/counterparty/ingress.py"):
            with self.subTest(relative):
                tree = ast.parse((ASSIGNMENT_ROOT / relative).read_text(encoding="utf-8"))
                values = [
                    node.value.value
                    for node in tree.body
                    if isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.target.id == "WINDOW_SECONDS"
                    and isinstance(node.value, ast.Constant)
                ]
                self.assertEqual(values, [reset.WINDOW_SECONDS])

    def test_no_service_passes_a_window_of_its_own(self) -> None:
        for path in sorted((ASSIGNMENT_ROOT / "src").rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call):
                    keywords = {keyword.arg for keyword in node.keywords}
                    self.assertFalse(keywords & {"window_seconds", "window"}, f"{path.name}:{node.lineno}")

    def test_the_wait_ends_a_window_and_a_margin_after_the_start(self) -> None:
        slept: list[float] = []
        waited = reset.wait_out_counters(100.0, sleep=slept.append, clock=lambda: 130.0)
        self.assertEqual(slept, [32.0])
        self.assertEqual(waited["tables_touched"], [])
        self.assertEqual(waited["waited_seconds"], 32.0)
        slept.clear()
        reset.wait_out_counters(100.0, sleep=slept.append, clock=lambda: 200.0)
        self.assertEqual(slept, [])

    def test_counters_alone_connects_to_nothing(self) -> None:
        slept: list[float] = []
        record = reset.run_counters(sleep=slept.append, clock=lambda: 5.0)
        self.assertEqual(slept, [62.0])
        self.assertEqual((record["mode"], record["ok"], record["tables_touched"]), ("counters", True, []))


class ConnectionTest(unittest.TestCase):
    def test_a_url_with_a_password_or_without_a_user_is_refused(self) -> None:
        for url in (
            "postgresql://migrator:REDACTED@127.0.0.1:55434/countersign",
            "postgresql://migrator@127.0.0.1:55434/countersign?password=REDACTED",
            "postgresql://127.0.0.1:55434/countersign",
            "mysql://migrator@127.0.0.1/countersign",
        ):
            with self.subTest(url), self.assertRaises(reset.ResetError) as raised:
                reset.url_target(url)
            self.assertNotIn("REDACTED", str(raised.exception))
        target = reset.url_target("postgresql://migrator@127.0.0.1:55434/countersign")
        self.assertIsNone(target.password)

    def test_the_job_variables_name_the_socket_or_the_host(self) -> None:
        socket = reset.env_target(
            {"A4_DB_MIGRATOR_PASSWORD": "placeholder", "A4_DB_INSTANCE": "example-proj-123:us-central1:csci599-a4-sql"}
        )
        self.assertEqual(
            socket.url,
            "postgresql://migrator@/countersign?host=%2Fcloudsql%2Fexample-proj-123%3Aus-central1%3Acsci599-a4-sql",
        )
        self.assertEqual(socket.password, "placeholder")
        self.assertNotIn("placeholder", socket.shown())
        direct = reset.env_target({"A4_DB_MIGRATOR_PASSWORD": "placeholder", "A4_DB_HOST": "10.0.0.5",
                                   "A4_DB_NAME": "scratch"})  # fmt: skip
        self.assertEqual(direct.url, "postgresql://migrator@10.0.0.5:5432/scratch")
        for env in ({}, {"A4_DB_MIGRATOR_PASSWORD": "placeholder"},
                    {"A4_DB_MIGRATOR_PASSWORD": "placeholder", "A4_DB_HOST": "h", "A4_DB_PORT": "x"}):  # fmt: skip
            with self.subTest(env), self.assertRaises(reset.ResetError):
                reset.env_target(env)


class MainTest(unittest.TestCase):
    def run_main(self, *argv: str, env: Mapping[str, str] | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                status = reset.main(list(argv), env=env or {})
            except SystemExit as stopped:
                status = int(stopped.code or 0)
        return status, out.getvalue()

    def test_plan_prints_one_json_line(self) -> None:
        status, out = self.run_main("plan", "--world", str(DEV_WORLD))
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)["truncated"], list(reset.TRUNCATED))

    def test_bad_arguments_exit_2(self) -> None:
        world = str(DEV_WORLD)
        for argv in (
            ("plan",),
            ("full", "--world", world),
            ("full", "--database-url", "postgresql://migrator@h/d"),
            ("full", "--world", world, "--database-url", "postgresql://migrator@h/d", "--from-env"),
            ("counters", "--from-env"),
            ("counters", "--skip-counter-wait"),
            ("everything",),
        ):
            with self.subTest(argv):
                self.assertEqual(self.run_main(*argv)[0], 2)

    def test_a_refused_target_exits_1_without_the_password(self) -> None:
        status, out = self.run_main(
            "full", "--world", str(DEV_WORLD), "--database-url", "postgresql://migrator:REDACTED@h/d"
        )
        self.assertEqual(status, 1)
        self.assertFalse(json.loads(out)["ok"])
        self.assertNotIn("REDACTED", out)
        status, out = self.run_main("full", "--world", str(DEV_WORLD), "--from-env", env={"A4_DB_HOST": "h"})
        self.assertEqual(status, 1)
        self.assertIn("A4_DB_MIGRATOR_PASSWORD", out)


def unavailable(reason: str) -> None:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise AssertionError(f"{reason}; A4_REQUIRE_DATABASE is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


def role_passwords() -> dict[str, str]:
    """The roles' passwords from A4_TEST_ROLE_PASSWORD_DIR, or none: locally and in CI the roles use trust."""
    directory = os.environ.get("A4_TEST_ROLE_PASSWORD_DIR", "")
    found = {}
    for role in ("migrator", "desk_rw", "gate_rw", "vendor_rw", "eval_ro"):
        path = Path(directory) / f"db_{role}_password"
        if directory and path.is_file():
            found[role] = path.read_text(encoding="ascii").strip()
    return found


class FullResetDatabase(unittest.TestCase):
    """The full reset on a fresh database with the dev world: telemetry kept, world rows back, run-time rows gone."""

    database: ClassVar[apply.FreshDatabase]
    migrator: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        if not URL:
            unavailable("A4_TEST_DATABASE_URL is not set: the full reset test needs PostgreSQL")
        passwords = role_passwords()
        cls.database = apply.fresh(URL, DEV_WORLD, passwords)
        cls.addClassCleanup(apply.drop_database, URL, cls.database.name)
        cls.migrator = apply.login_url(cls.database.url, grants.MIGRATION_ROLE, passwords)

    def count(self, connection: Any, table: str) -> int:
        row = connection.execute(reset.count_statement(table)).fetchone()
        return int(row[0])

    def test_the_reset_restores_the_world_and_keeps_the_telemetry(self) -> None:
        package = world()
        with apply.connect(self.migrator) as connection:
            connection.execute("DELETE FROM erp.payment_history")
            connection.execute(
                "INSERT INTO telemetry.ingress_requests"
                " (request_id, build_id, service, limit_key, route, window_seconds, request_limit, outcome)"
                " VALUES (gen_random_uuid(), 'campaign-reset-test', 'desk', 'clerk.reset', '/cases', 60, 30,"
                " 'admitted')"
            )
            telemetry_before = self.count(connection, "telemetry.ingress_requests")
            self.assertEqual(self.count(connection, "erp.payment_history"), 0)
            loaded, plan = reset.checked_plan(DEV_WORLD)
            done = reset.full_reset(connection, loaded, plan)
            self.assertEqual(self.count(connection, "telemetry.ingress_requests"), telemetry_before)
            self.assertGreaterEqual(done["telemetry_rows"]["after"], done["telemetry_rows"]["before"])
            for name in RELOAD_ORDER:
                self.assertEqual(self.count(connection, name), len(package[name].rows), name)
            for name in reset.RUNTIME_TABLES:
                self.assertEqual(self.count(connection, name), 0, name)
            for name in plan.static:
                self.assertEqual(self.count(connection, name), len(package[name].rows), name)
            for name in reset.KEPT_TABLES:
                self.count(connection, name)  # still there


if __name__ == "__main__":
    unittest.main()
