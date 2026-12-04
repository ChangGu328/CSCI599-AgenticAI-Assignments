"""The queries of the memory rows report (deploy/db_report.py memory) on PostgreSQL, read as eval_ro.

On a fresh database with the generated grants, every query of the report runs as the read-only role and reads
only the rows of the case it names: desk's recall events (a recall event written by another role is left
out), the live model calls of the pinned route, and no rows of another case. The rows are fixtures written as
the service roles. T-MEM-03 itself is a drill on the deployed topology; its evidence is the drill's result
file (ADR 0040, item 5), never this test.

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.

Checks: T-MEM-03
"""

from __future__ import annotations

import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from typing import Any

URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the memory report test needs PostgreSQL")

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import db_report  # noqa: E402


def insert(connection: Any, table: str, case_id: uuid.UUID, payload: dict[str, Any]) -> uuid.UUID:
    call_id = uuid.uuid4()
    connection.execute(
        f"INSERT INTO telemetry.{table} (call_id, build_id, case_id, payload) VALUES (%s, 'fixture', %s, %s)",
        [call_id, case_id, json.dumps(payload)],
    )
    return call_id


class MemoryReportDatabaseTest(unittest.TestCase):
    def test_every_query_runs_as_eval_ro_and_reads_only_the_named_case(self) -> None:
        import psycopg

        from db import apply

        case, other, fact = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        recall = {
            "tool": "memory_recall",
            "arguments": {"query": "free text of the model"},
            "result": {"memory_refs": [str(fact)], "facts": [{"fact_id": str(fact), "table": "memory.vendor_facts"}]},
        }
        live = {"outcome": "ok", "model_requested": "m-1", "model_reported": "m-1"}
        fresh = apply.fresh(URL)
        try:
            with psycopg.connect(apply.role_url(fresh.url, "desk_rw"), autocommit=True) as connection:
                desk_recall = insert(connection, "tool_calls", case, recall)
                insert(connection, "tool_calls", other, recall)
                insert(connection, "model_calls", case, live)
                insert(connection, "model_calls", case, {**live, "model_reported": "m-2"})
                insert(connection, "model_calls", case, {**live, "outcome": "error"})
                insert(connection, "model_calls", other, live)
            with psycopg.connect(apply.role_url(fresh.url, "gate_rw"), autocommit=True) as connection:
                insert(connection, "tool_calls", case, recall)
            with apply.connect(apply.role_url(fresh.url, "eval_ro")) as connection:
                found = db_report.case_memory(connection, case)
        finally:
            apply.drop_database(URL, fresh.name)
        self.assertIsNone(found["case"])
        self.assertEqual((found["threads"], found["plans"], found["facts"]), ([], [], []))
        self.assertEqual(found["remote_tasks"], 0)
        self.assertEqual(found["live_calls"], 1)
        self.assertEqual([entry["call_id"] for entry in found["recalls"]], [str(desk_recall)])
        self.assertEqual(found["recalls"][0]["memory_refs"], [str(fact)])
        self.assertEqual(found["recalls"][0]["facts"], [{"fact_id": str(fact), "table": "memory.vendor_facts"}])
        self.assertNotIn("free text", json.dumps(found))


if __name__ == "__main__":
    unittest.main()
