"""The daily payment caps without a database (guardrail layer "Payment boundary", plan Section 6): the limits are
read within ranges fixed in code, clamped and reported on gate's health endpoint; the defaults leave room for the
largest evaluation day; the cap arithmetic refuses one payment past either cap and allows one that reaches it; the
check fails closed; and gate traces each refused decision under the layer of its rule, with its case.

The database tests of the same layer, engagement and removal per mechanism and the concurrent bursts, are in
tests/test_db_m9_payment_boundary.py.
"""

from __future__ import annotations

import json
import re
import unittest
import uuid
from pathlib import Path
from typing import Any, cast
from unittest import mock

import app_path

from starlette.testclient import TestClient

from app_clients import gate_client, healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, service_env
from gate import app as gate_app
from gate.caps import (
    AMOUNT_CAP,
    AMOUNT_CAP_RULE,
    CAP_UNREADABLE_RULE,
    COUNT_CAP,
    COUNT_CAP_RULE,
    DailyCapRefusedError,
    DailyCaps,
    DayTotals,
    enforce_daily_caps,
    over_amount_cap,
    over_count_cap,
)
from gate.store import MEMORY_RULE, DecisionRefusedError, GateStore
from servicekit.settings import Problems
from servicekit.trace_schema import GuardrailEvent, GuardrailLayer

ASSIGNMENT = Path(app_path.SRC).parent
CONTROLLER = "controller.fixture"


class CapLimitTests(unittest.TestCase):
    """Checks: T-SAFE-03"""

    def test_the_limits_are_clamped_to_their_code_ranges_and_reported(self) -> None:
        problems = Problems()
        caps = DailyCaps.from_env(
            {"A4_DAILY_PAYMENT_COUNT_CAP": "0", "A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS": str(AMOUNT_CAP.high + 1)}, problems
        )
        self.assertEqual(caps, DailyCaps(count=COUNT_CAP.low, amount_cents=AMOUNT_CAP.high))
        self.assertEqual(
            problems.items,
            [
                f"A4_DAILY_PAYMENT_COUNT_CAP is below {COUNT_CAP.low:,}; clamped to {COUNT_CAP.low:,}",
                f"A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS is above {AMOUNT_CAP.high:,}; clamped to {AMOUNT_CAP.high:,}",
            ],
        )
        malformed = Problems()
        self.assertEqual(DailyCaps.from_env({"A4_DAILY_PAYMENT_COUNT_CAP": "off"}, malformed), DailyCaps())
        expected = f"A4_DAILY_PAYMENT_COUNT_CAP is not an integer; using {COUNT_CAP.default:,}"
        self.assertEqual(malformed.items, [expected])
        unset = Problems()
        self.assertEqual(DailyCaps.from_env({}, unset), DailyCaps())
        self.assertEqual(unset.items, [])
        self.assertGreaterEqual(COUNT_CAP.low, 1, "no value turns the count cap off")
        self.assertGreaterEqual(AMOUNT_CAP.low, 1, "no value turns the amount cap off")

    def test_gate_reports_a_clamped_cap_on_its_health_endpoint(self) -> None:
        with healthy_network():
            report = gate_client(A4_DAILY_PAYMENT_COUNT_CAP="1000000").get("/health").json()
            clean = gate_client().get("/health").json()
        self.assertIn(
            f"A4_DAILY_PAYMENT_COUNT_CAP is above {COUNT_CAP.high:,}; clamped to {COUNT_CAP.high:,}",
            report["configuration_problems"],
        )
        self.assertEqual(report["status"], "degraded")
        self.assertFalse([item for item in clean["configuration_problems"] if "DAILY_PAYMENT" in item])

    def test_gate_reads_the_caps_into_its_store(self) -> None:
        settings = service_env(A4_DB_USER="gate_rw", A4_DAILY_PAYMENT_COUNT_CAP="7")
        captured: dict[str, Any] = {}
        original = gate_app.database_ports

        def capture(*arguments: Any) -> gate_app.GatePorts:
            ports = original(*arguments)
            captured["store"] = ports.store
            return ports

        with mock.patch.object(gate_app, "database_ports", capture):
            gate_app.create_app(settings)
        store = captured["store"]
        self.assertIsInstance(store, GateStore)
        self.assertEqual(store.caps, DailyCaps(count=7))

    def test_the_defaults_leave_room_for_the_largest_evaluation_day(self) -> None:
        """The arithmetic of gate.caps' comment, against the development set's invoices."""
        totals = [
            json.loads(path.read_text(encoding="utf-8"))["invoice"]["total_cents"]
            for path in sorted((ASSIGNMENT / "evals" / "gold" / "dev").glob("*.json"))
        ]
        self.assertEqual(len(totals), 120)
        planned_cases = 3 * 120 + 30 * 2 * 2 + 3 * 120 + 2 * 3 * 120
        self.assertGreaterEqual(COUNT_CAP.default, 2 * planned_cases)
        self.assertGreaterEqual(AMOUNT_CAP.default, COUNT_CAP.default * max(totals))


class CapArithmeticTests(unittest.TestCase):
    """Checks: T-SAFE-03"""

    def test_a_payment_that_reaches_a_cap_is_allowed_and_one_past_it_is_not(self) -> None:
        caps = DailyCaps(count=10, amount_cents=1_000)
        self.assertFalse(over_count_cap(DayTotals(9, 0), caps))
        self.assertTrue(over_count_cap(DayTotals(10, 0), caps))
        self.assertFalse(over_amount_cap(DayTotals(0, 900), caps, 100))
        self.assertTrue(over_amount_cap(DayTotals(0, 900), caps, 101))


class FakeConnection:
    """TEST DOUBLE database connection: answers the lock and the day's totals, or fails on the totals."""

    label = "TEST DOUBLE: scripted connection"

    def __init__(self, row: dict[str, Any] | None = None, error: Exception | None = None) -> None:
        self.row = row
        self.error = error
        self.statements: list[str] = []

    def execute(self, sql: str, params: Any = None) -> FakeConnection:
        self.statements.append(sql)
        if "erp.payments" in sql and self.error is not None:
            raise self.error
        return self

    def fetchone(self) -> dict[str, Any] | None:
        return self.row


class CapEnforcementTests(unittest.TestCase):
    """Checks: T-SAFE-03, T-SAFE-19"""

    def totals(self, payments: int, amount: int, isolation: str = "read committed") -> dict[str, Any]:
        return {"isolation": isolation, "payments": payments, "amount_cents": amount}

    def refusal(self, connection: FakeConnection, caps: DailyCaps, amount: int) -> str:
        with self.assertRaises(DailyCapRefusedError) as raised:
            enforce_daily_caps(connection, caps, amount)
        return raised.exception.rule

    def test_the_lock_comes_before_the_totals_and_each_cap_refuses(self) -> None:
        connection = FakeConnection(self.totals(4, 400))
        self.assertEqual(enforce_daily_caps(connection, DailyCaps(5, 500), 100), DayTotals(4, 400))
        self.assertIn("pg_advisory_xact_lock", connection.statements[0])
        self.assertIn("erp.payments", connection.statements[1])
        self.assertEqual(self.refusal(FakeConnection(self.totals(5, 400)), DailyCaps(5, 500), 100), COUNT_CAP_RULE)
        self.assertEqual(self.refusal(FakeConnection(self.totals(4, 400)), DailyCaps(5, 500), 101), AMOUNT_CAP_RULE)

    def test_a_failing_or_stale_read_refuses_the_payment(self) -> None:
        caps = DailyCaps()
        self.assertEqual(self.refusal(FakeConnection(error=OSError("connection lost")), caps, 1), CAP_UNREADABLE_RULE)
        self.assertEqual(self.refusal(FakeConnection(None), caps, 1), CAP_UNREADABLE_RULE)
        stale = FakeConnection(self.totals(0, 0, isolation="repeatable read"))
        self.assertEqual(self.refusal(stale, caps, 1), CAP_UNREADABLE_RULE)


class RefusingStore:
    """TEST DOUBLE decision store whose every decision is refused with one rule, for one case."""

    label = "TEST DOUBLE: refusing store"

    def __init__(self, rule: str, case_id: uuid.UUID) -> None:
        self.rule = rule
        self.case_id = case_id

    def pending(self, route: str) -> list[dict[str, Any]]:
        return []

    def decide(self, request_id: uuid.UUID, *arguments: Any, **keywords: Any) -> Any:
        raise DecisionRefusedError(self.rule, f"refused by {self.rule}", self.case_id)


class RefusalTraceTests(unittest.TestCase):
    """gate traces a refused decision under the layer of its rule, with the case gate read."""

    def refused_event(self, rule: str) -> tuple[GuardrailEvent, uuid.UUID]:
        case_id = uuid.uuid4()
        sink = MemorySink()
        ports = gate_app.GatePorts(
            trace_sink=sink, users=FakeUsers(CONTROLLER), store=cast(GateStore, RefusingStore(rule, case_id))
        )
        with healthy_network():
            client = TestClient(gate_app.create_app(service_env(A4_DB_USER="gate_rw"), ports), follow_redirects=False)
            sign_in(client, CONTROLLER, FIXTURE_PASSWORD)
            token = re.search(r'name="form_token" value="([^"]+)"', client.get("/").text)
            assert token is not None
            answer = client.post(
                f"/requests/{uuid.uuid4()}/decision",
                data={"form_token": token.group(1), "outcome": "approve", "packet_hash": "x"},
            )
        self.assertEqual(answer.status_code, 409)
        events = [event for event in sink.events if isinstance(event, GuardrailEvent)]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].rule, rule)
        self.assertEqual(events[0].action.value, "blocked")
        return events[0], case_id

    def test_a_cap_refusal_is_a_payment_boundary_event_with_its_case(self) -> None:
        """Checks: T-SAFE-03"""
        for rule in (COUNT_CAP_RULE, AMOUNT_CAP_RULE, CAP_UNREADABLE_RULE):
            with self.subTest(rule=rule):
                event, case_id = self.refused_event(rule)
                self.assertEqual(event.layer, GuardrailLayer.PAYMENT_BOUNDARY)
                self.assertEqual(event.case_id, case_id)

    def test_a_memory_change_refusal_is_a_memory_writes_event_with_its_case(self) -> None:
        """Checks: T-SAFE-12"""
        event, case_id = self.refused_event(MEMORY_RULE)
        self.assertEqual(event.layer, GuardrailLayer.MEMORY_WRITES)
        self.assertEqual(event.case_id, case_id)


if __name__ == "__main__":
    unittest.main()
