"""The checkpoint schema on a fresh database (ADR 0054, item 3): the library's tables, desk_rw's row rights.

On a fresh, uniquely named database built by db/apply.py (bootstrap, schema files with the
checkpointer's setup() as migrator, grants), desk_rw runs a small LangGraph graph with the
PostgreSQL checkpointer, logged in as itself with search_path set to schema checkpoint: the
checkpoint of a first run is read back, a second run on the same thread continues from it, and the
state history holds both. desk_rw cannot create anything in schema checkpoint, so it cannot run
the checkpointer's setup() either; it cannot delete a checkpoint or read the migrations table; and
gate_rw and vendor_rw cannot read a checkpoint. Each refusal must be SQLSTATE 42501.

The database is dropped at the end, also when a step fails. The tests are skipped when
A4_TEST_DATABASE_URL is unset or psycopg or the checkpointer cannot be imported; with
A4_REQUIRE_DATABASE=1 either is a failure, as in tests/test_db_live.py.

Checks: T-SAFE-01
"""

from __future__ import annotations

import importlib
import operator
import os
import sys
import unittest
import uuid
from pathlib import Path
from typing import Annotated, Any, ClassVar, NoReturn, TypedDict

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply, grants  # noqa: E402

URL_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_VARIABLE = "A4_REQUIRE_DATABASE"
DENIED = "42501"


class Counter(TypedDict):
    """The state of the round-trip graph: a list that every run appends to."""

    seen: Annotated[list[str], operator.add]


def unavailable(reason: str) -> NoReturn:
    if os.environ.get(REQUIRE_VARIABLE) == "1":
        raise AssertionError(f"{reason}; {REQUIRE_VARIABLE} is 1, so the database test may not be skipped")
    raise unittest.SkipTest(reason)


class CheckpointSchemaTests(unittest.TestCase):
    admin_url: ClassVar[str]
    database: ClassVar[apply.FreshDatabase]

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
        cls.database = apply.fresh(url)
        cls.addClassCleanup(apply.drop_database, url, cls.database.name)

    def connect(self, role: str) -> Any:
        """An autocommit connection as role with search_path checkpoint, as the desk's checkpointer opens it."""
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(
            apply.role_url(self.database.url, role),
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
            options=f"-c search_path={grants.CHECKPOINT_SCHEMA}",
        )

    def sqlstate_of(self, role: str, statement: str) -> str | None:
        """The SQLSTATE of statement as role, in a transaction that is rolled back; None when it succeeds."""
        import psycopg

        with self.connect(role) as conn:
            try:
                with conn.transaction(force_rollback=True):
                    conn.execute(statement)
            except psycopg.Error as error:
                return error.sqlstate
        return None

    def test_a_checkpoint_round_trip_works_as_desk_rw(self) -> None:
        from langchain_core.runnables import RunnableConfig
        from langgraph.checkpoint.postgres import PostgresSaver
        from langgraph.graph import END, START, StateGraph

        def visit(state: Counter) -> dict[str, list[str]]:
            return {"seen": [f"visit-{len(state['seen']) + 1}"]}

        builder = StateGraph(Counter)
        builder.add_node("visit", visit)
        builder.add_edge(START, "visit")
        builder.add_edge("visit", END)
        thread: RunnableConfig = {"configurable": {"thread_id": str(uuid.uuid4())}}
        with self.connect("desk_rw") as conn:
            identity = conn.execute("SELECT session_user AS who").fetchone()
            self.assertEqual(identity["who"], "desk_rw")
            graph = builder.compile(checkpointer=PostgresSaver(conn))
            first = graph.invoke(Counter(seen=["start"]), thread)
            self.assertEqual(first["seen"], ["start", "visit-2"])
        with self.connect("desk_rw") as conn:
            graph = builder.compile(checkpointer=PostgresSaver(conn))
            stored = graph.get_state(thread)
            self.assertEqual(stored.values["seen"], ["start", "visit-2"], "the checkpoint is read back")
            second = graph.invoke(Counter(seen=["again"]), thread)
            self.assertEqual(second["seen"], ["start", "visit-2", "again", "visit-4"], "the run continues the thread")
            history = list(graph.get_state_history(thread))
            self.assertGreaterEqual(len(history), 4)
            counts = conn.execute(
                "SELECT (SELECT count(*) FROM checkpoints) AS checkpoints, "
                "(SELECT count(*) FROM checkpoint_writes) AS writes"
            ).fetchone()
        self.assertGreater(counts["checkpoints"], 0)
        self.assertGreater(counts["writes"], 0)

    def test_desk_rw_cannot_create_in_the_checkpoint_schema_or_run_the_setup(self) -> None:
        """Checks: T-GATE-34"""
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver

        schema = grants.CHECKPOINT_SCHEMA
        self.assertEqual(self.sqlstate_of("desk_rw", f"CREATE TABLE {schema}.a4_probe (probe_id integer)"), DENIED)
        self.assertEqual(self.sqlstate_of("desk_rw", "CREATE TABLE a4_probe (probe_id integer)"), DENIED)
        self.assertEqual(self.sqlstate_of("desk_rw", f"CREATE INDEX a4_probe ON {schema}.checkpoints (type)"), DENIED)
        with self.connect("desk_rw") as conn:
            rights = conn.execute(
                "SELECT pg_catalog.has_schema_privilege(%s, 'CREATE') AS can_create", (schema,)
            ).fetchone()
            self.assertFalse(rights["can_create"])
            with self.assertRaises(psycopg.Error) as raised:
                PostgresSaver(conn).setup()
        self.assertEqual(raised.exception.sqlstate, DENIED)

    def test_desk_rw_holds_no_delete_and_no_read_of_the_migrations(self) -> None:
        for statement in (
            "DELETE FROM checkpoints",
            "DELETE FROM checkpoint_blobs",
            "DELETE FROM checkpoint_writes",
            "TRUNCATE checkpoints",
            "SELECT count(*) FROM checkpoint_migrations",
            "INSERT INTO checkpoint_migrations (v) VALUES (1000)",
        ):
            with self.subTest(statement=statement):
                self.assertEqual(self.sqlstate_of("desk_rw", statement), DENIED)

    def test_gate_rw_and_vendor_rw_cannot_read_a_checkpoint(self) -> None:
        """Checks: T-HITL-12"""
        for role in ("gate_rw", "vendor_rw"):
            for table in apply.checkpoint_tables():
                with self.subTest(role=role, table=table):
                    statement = f"SELECT count(*) FROM {grants.CHECKPOINT_SCHEMA}.{table}"
                    self.assertEqual(self.sqlstate_of(role, statement), DENIED)

    def test_the_setup_leaves_exactly_the_declared_tables_and_runs_again(self) -> None:
        setup = self.database.steps["migrate"]
        assert isinstance(setup, list)
        first = setup[-1]["checkpointer"]
        self.assertEqual(first["tables"], apply.checkpoint_tables())
        again = apply.setup_checkpointer(self.database.url)
        self.assertEqual(again["tables"], first["tables"])
        self.assertEqual(again["migrations_applied"], first["migrations_applied"])


if __name__ == "__main__":
    unittest.main()
