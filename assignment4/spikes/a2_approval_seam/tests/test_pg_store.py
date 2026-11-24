"""The PostgreSQL probe's row counts, on a connection test double that records queries. No database is opened.

Checks: T-GATE-11
"""

from __future__ import annotations

import unittest
from dataclasses import dataclass, field
from typing import Any, cast

import gates
import pg_store
import psycopg
from psycopg import sql
from psycopg.rows import DictRow

from tests.fakes import FakeProbe, FakeSeamStore, World


@dataclass
class CountingConnection:
    """Test double of an autocommit connection: answers each count query with the row count of its table."""

    rows_by_table: dict[str, int]
    queries: list[str] = field(default_factory=list)
    answer: int = 0

    def execute(self, query: sql.Composable, params: tuple[Any, ...] = ()) -> CountingConnection:
        text = query.as_string()
        self.queries.append(text)
        self.answer = next(count for table, count in self.rows_by_table.items() if text.endswith(f'"{table}"'))
        return self

    def fetchone(self) -> dict[str, int]:
        return {"row_count": self.answer}


class TableNamesTest(unittest.TestCase):
    def test_the_tables_that_the_gates_name_are_the_tables_that_the_store_and_the_doubles_read(self) -> None:
        self.assertEqual(tuple(table for table, _ in pg_store.SEAM_TABLES), gates.SEAM_TABLE_NAMES)
        self.assertEqual(tuple(table for table, _ in pg_store.CHECKPOINT_ROW_NAMES), gates.CHECKPOINT_TABLE_NAMES)
        created = [statement.split()[2] for statement in pg_store.SEAM_DDL]
        self.assertEqual(tuple(created), gates.SEAM_TABLE_NAMES)
        probe = FakeProbe(World())
        self.assertEqual(set(FakeSeamStore().row_versions()), set(gates.SEAM_TABLE_NAMES))
        self.assertEqual(set(probe.checkpoint_row_versions("thread")), set(gates.CHECKPOINT_TABLE_NAMES))
        self.assertEqual(set(probe.checkpoint_table_rows()), set(gates.CHECKPOINT_TABLE_NAMES))


class CheckpointTableRowsTest(unittest.TestCase):
    def test_pg_probe_counts_the_rows_of_each_checkpoint_table_of_the_run(self) -> None:
        rows = {"checkpoints": 7, "checkpoint_blobs": 12, "checkpoint_writes": 9}
        connection = CountingConnection(rows)
        probe = pg_store.PgProbe(cast("psycopg.Connection[DictRow]", connection))
        self.assertEqual(probe.checkpoint_table_rows(), rows)
        self.assertEqual(
            connection.queries,
            [f'SELECT count(*) AS row_count FROM "{table}"' for table in gates.CHECKPOINT_TABLE_NAMES],
        )


if __name__ == "__main__":
    unittest.main()
