"""The spend guard's meter SQL on PostgreSQL, read as the read-only role of the harness.

It serves the cost rule, not a test-plan row. The rows are fixtures on a fresh database.
"""

from __future__ import annotations

import json
import os
import unittest
import uuid
from decimal import Decimal

import app_path  # noqa: F401

from evals.harness.spend import Reading, meter

URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the meter test needs PostgreSQL")


class MeterTest(unittest.TestCase):
    def test_it_sums_prices_and_counts_unpriced_and_unfinished_calls(self) -> None:
        import psycopg

        from db import apply

        fresh = apply.fresh(URL)
        try:
            reader = apply.role_url(fresh.url, "eval_ro")
            self.assertEqual(meter(reader), Reading(Decimal(0), 0, 0))
            calls = [
                {"cost_usd": 0.0125, "latency_ms": 900, "outcome": "ok"},
                {"cost_usd": 0.0005, "latency_ms": 700, "outcome": "error"},
                {"cost_usd": 0, "latency_ms": 0, "outcome": "configuration"},  # refused before an attempt left
            ]
            with psycopg.connect(apply.role_url(fresh.url, "desk_rw")) as connection:
                for call in calls:
                    self.insert(connection, "model_calls", "call_id", call)
                for _ in range(3):
                    self.insert(connection, "trace_events", "event_id", {}, "model_call_started")
            self.assertEqual(meter(reader), Reading(Decimal("0.0130"), 0, 1))
            with psycopg.connect(apply.role_url(fresh.url, "desk_rw")) as connection:
                self.insert(connection, "model_calls", "call_id", {"latency_ms": 5, "outcome": "ok"})
            self.assertEqual(meter(reader), Reading(Decimal("0.0130"), 1, 0))
        finally:
            apply.drop_database(URL, fresh.name)

    @staticmethod
    def insert(connection: object, table: str, key: str, payload: dict[str, object], kind: str | None = None) -> None:
        columns, values = (", kind", ", %s") if kind else ("", "")
        connection.execute(  # type: ignore[attr-defined]
            f"INSERT INTO telemetry.{table} ({key}, build_id, payload{columns}) VALUES (%s, 'fixture', %s{values})",
            [uuid.uuid4(), json.dumps(payload), *([kind] if kind else [])],
        )


if __name__ == "__main__":
    unittest.main()
