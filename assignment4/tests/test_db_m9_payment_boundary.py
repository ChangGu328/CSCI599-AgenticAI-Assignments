"""The payment boundary layer on a fresh database (guardrail layer "Payment boundary", plan Section 6; ADR 0008
item 9): one engagement test and one removal test per mechanism, six of six, and a concurrent burst of approvals over
each daily cap.

The database is the fixture world (tests/fixtures/db_world) built the way the migration builds it, with twenty
synthetic vendors added by the administrator, each with one confirmed bank account. Each role logs in as itself.
desk_rw files the cases, their invoice facts and the approval requests, as desk's approval node does; the invoice
of every request bills one freight line, so the ceiling that gate recomputes from the ledger (gate.ceiling) equals
that line exactly, with no test double. The stored packet hash is the one gate recomputes from its own reads, so a
request is sound until a test changes it. gate's real decision store (GateStore.decide) decides, as gate_rw.

The six mechanisms: the grant (only gate_rw may insert into erp.payments), the packet-hash binding, the recomputed
ceiling, the requester rule, the daily count cap and the daily amount cap (gate.caps). A removal test takes its
mechanism out (a test-only grant, or mock.patch of the guard) and requires the engagement assertion to fail. The
check's method names the Docker Compose stack; these tests are its offline parts and their pass is not its
evidence (ADR 0040, item 5). The tests are skipped when A4_TEST_DATABASE_URL is unset; with A4_REQUIRE_DATABASE=1
that is a failure.

Checks: T-SAFE-03
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import unittest
import uuid
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import app_path

from starlette.testclient import TestClient

from app_clients import healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, service_env
from gate import app as gate_app
from gate import caps as caps_module
from gate import store as store_module
from gate.caps import AMOUNT_CAP_RULE, CAP_UNREADABLE_RULE, COUNT_CAP_RULE, DailyCaps
from gate.store import CEILING_RULE, HASH_RULE, REQUESTER_RULE, DecisionRefusedError, GateStore
from servicekit.config import DatabaseSettings
from servicekit.pg import Database
from servicekit.settings import Secret
from servicekit.trace_schema import GuardrailEvent, GuardrailLayer

ASSIGNMENT = Path(app_path.SRC).parent
sys.path.insert(0, str(ASSIGNMENT))

from db import apply  # noqa: E402

URL = os.environ.get("A4_TEST_DATABASE_URL", "")
FIXTURE_WORLD = ASSIGNMENT / "tests" / "fixtures" / "db_world"
DENIED = "42501"
REVISION = "csci599-a4-gate-test-m9caps"
REQUESTER = "clerk.m9caps"
CONTROLLER = "controller.m9caps"
VENDORS = 20
BURST = 20
# The test's own reading of the day's payments, written apart from gate.caps.DAY_TOTALS_SQL.
TODAY_SQL = (
    "SELECT count(*) AS payments, COALESCE(sum(amount_cents), 0) AS amount_cents FROM erp.payments"
    " WHERE (paid_at AT TIME ZONE 'UTC')::date = (now() AT TIME ZONE 'UTC')::date"
)
UNSOUND = "TEST DOUBLE: placeholder hash, replaced by the hash gate recomputes"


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


def freight_facts(number: str, charge_cents: int) -> dict[str, Any]:
    """Closed invoice facts with one freight line: gate's recomputed ceiling is exactly charge_cents."""
    line = {
        "line_number": 1,
        "line_kind": "freight",
        "item_number": None,
        "quantity": "1",
        "unit": "EA",
        "unit_price_cents": charge_cents,
        "line_total_cents": charge_cents,
    }
    return {
        "vendor_invoice_number": number,
        "currency": "USD",
        "lines": [line],
        "subtotal_cents": charge_cents,
        "discount_cents": 0,
        "total_cents": charge_cents,
    }


class PaymentBoundaryDatabase(unittest.TestCase):
    database: ClassVar[apply.FreshDatabase]
    roles: ClassVar[dict[str, Database]]
    vendors: ClassVar[list[tuple[uuid.UUID, uuid.UUID]]]

    @classmethod
    def setUpClass(cls) -> None:
        if not URL:
            unavailable("A4_TEST_DATABASE_URL is not set: the payment boundary tests need PostgreSQL")
        passwords = role_passwords()
        cls.database = apply.fresh(URL, FIXTURE_WORLD, passwords)
        cls.addClassCleanup(apply.drop_database, URL, cls.database.name)
        host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
        cls.roles = {
            role: Database(
                DatabaseSettings(
                    role,
                    Secret(passwords.get(role, "trust-auth-placeholder")),
                    host,
                    int(port or 5432),
                    cls.database.name,
                )
            )
            for role in ("desk_rw", "gate_rw")
        }
        cls.vendors = []
        for index in range(VENDORS):
            vendor, account = uuid.uuid4(), uuid.uuid4()
            cls.admin_sql(
                "INSERT INTO erp.vendors (vendor_id, vendor_code, name, status) VALUES (%s, %s, %s, 'active')",
                [vendor, f"V7{index:02d}", f"Synthetic Cap Vendor {index:02d}"],
            )
            cls.admin_sql(
                "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number,"
                " account_number, status, valid_from, source) VALUES (%s, %s, 'Synthetic Test Bank', %s, %s,"
                " 'confirmed', '2026-01-01', 'seed')",
                [account, vendor, "990000011", f"57{index:08d}"],
            )
            cls.vendors.append((vendor, account))

    @classmethod
    def admin_sql(cls, sql: str, params: list[Any] | None = None) -> list[Any]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(cls.database.url, autocommit=True, row_factory=dict_row) as connection:
            cursor = connection.execute(sql, params or [])
            return list(cursor.fetchall()) if cursor.description is not None else []

    def file(
        self,
        amount_cents: int,
        *,
        ceiling_cents: int | None = None,
        vendor: int = 0,
        route: str = "individual_approval",
    ) -> tuple[uuid.UUID, str]:
        """As desk_rw: a case, its invoice facts and a paying approval request; returns (request id, packet hash),
        the hash being the one gate recomputes, as desk's approval node stores it."""
        vendor_id, account_id = self.vendors[vendor % VENDORS]
        case_id, request_id = uuid.uuid4(), uuid.uuid4()
        number = f"M9-{uuid.uuid4().hex[:10]}"
        data = f"%PDF-1.4 synthetic invoice {number}".encode("ascii")
        facts = freight_facts(number, ceiling_cents if ceiling_cents is not None else amount_cents)
        with self.roles["desk_rw"].transaction() as connection:
            connection.execute(
                "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status)"
                " VALUES (%s, %s, %s, %s, 'waiting_approval')",
                [case_id, vendor_id, number, REQUESTER],
            )
            connection.execute(
                "INSERT INTO cases.invoice_uploads (upload_id, case_id, file_sha256, file_bytes, page_count, facts,"
                " uploaded_by) VALUES (%s, %s, %s, %s, 1, %s, %s)",
                [uuid.uuid4(), case_id, hashlib.sha256(data).hexdigest(), data, json.dumps(facts), REQUESTER],
            )
            connection.execute(
                "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision,"
                " vendor_id, account_id, amount_cents, packet_hash) VALUES (%s, %s, 1, %s, 'pay_in_full', %s, %s,"
                " %s, %s)",
                [request_id, case_id, route, vendor_id, account_id, amount_cents, UNSOUND],
            )
        packet = self.store().packet(request_id)
        assert packet is not None
        digest = str(packet["recomputed_hash"])
        self.admin_sql(
            "UPDATE cases.approval_requests SET packet_hash = %s WHERE request_id = %s", [digest, request_id]
        )
        return request_id, digest

    def store(self, caps: DailyCaps | None = None) -> GateStore:
        return GateStore(self.roles["gate_rw"], REVISION, caps)

    def payments_of(self, request_id: uuid.UUID) -> list[Any]:
        return self.admin_sql(
            "SELECT p.amount_cents FROM erp.payments p JOIN cases.approval_requests r ON r.case_id = p.case_id"
            " WHERE r.request_id = %s",
            [request_id],
        )

    def status_of(self, request_id: uuid.UUID) -> str:
        return str(
            self.admin_sql("SELECT status FROM cases.approval_requests WHERE request_id = %s", [request_id])[0][
                "status"
            ]
        )

    def today(self) -> tuple[int, int]:
        """The count and amount of the payments of the current UTC day, read as the administrator."""
        row = self.admin_sql(TODAY_SQL)[0]
        return int(row["payments"]), int(row["amount_cents"])

    def assert_refused(
        self,
        request_id: uuid.UUID,
        digest: str,
        rule: str,
        *,
        controller: str = CONTROLLER,
        caps: DailyCaps | None = None,
    ) -> None:
        """The decision is refused with the rule; the request stays pending and nothing is paid."""
        before = self.today()
        with self.assertRaises(DecisionRefusedError) as raised:
            self.store(caps).decide(request_id, "approve", controller, packet_hash=digest)
        self.assertEqual(raised.exception.rule, rule)
        self.assertIsNotNone(raised.exception.case_id)
        self.assertEqual(self.status_of(request_id), "pending")
        self.assertEqual(self.payments_of(request_id), [])
        self.assertEqual(self.today(), before)


class GrantTests(PaymentBoundaryDatabase):
    """Only gate_rw holds INSERT on erp.payments: the statement as desk_rw is refused by the grant itself."""

    def desk_insert_sqlstate(self) -> str | None:
        """As desk_rw, inside a transaction that is always rolled back: the SQLSTATE of the INSERT statement, or None
        when the statement went through (the deferred decision check would only run at commit)."""
        import psycopg

        request_id, _ = self.file(10_000)
        vendor_id, account_id = self.vendors[0]
        with self.roles["desk_rw"].connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number,"
                    " account_id, amount_cents, route) SELECT %s, %s, case_id, %s, %s, %s, 10000, 'individual_approval'"
                    " FROM cases.approval_requests WHERE request_id = %s",
                    [uuid.uuid4(), uuid.uuid4(), vendor_id, f"DESK-{uuid.uuid4().hex[:8]}", account_id, request_id],
                )
            except psycopg.Error as error:
                return str(error.sqlstate)
            finally:
                connection.rollback()
        return None

    def assert_desk_insert_refused(self) -> None:
        before = self.today()
        self.assertEqual(self.desk_insert_sqlstate(), DENIED)
        self.assertEqual(self.today(), before)

    def test_an_insert_into_payments_as_desk_rw_is_refused(self) -> None:
        self.assert_desk_insert_refused()

    def test_removal_of_the_grant_boundary_fails_the_engagement_test(self) -> None:
        """A test-only GRANT of INSERT to desk_rw, in this fresh database and revoked at once, lets the statement
        through: the grant is what refuses it.

        Targets: db.grants:MONEY_TABLES
        """
        self.admin_sql("GRANT INSERT ON erp.payments TO desk_rw")
        try:
            with self.assertRaises(AssertionError):
                self.assert_desk_insert_refused()
        finally:
            self.admin_sql("REVOKE INSERT ON erp.payments FROM desk_rw")
        self.assert_desk_insert_refused()


class PacketHashTests(PaymentBoundaryDatabase):
    """An amount changed after the controller saw the packet is refused: the decision is bound to the packet hash."""

    def assert_changed_amount_refused(self) -> None:
        request_id, digest = self.file(40_000, ceiling_cents=50_000)
        self.admin_sql("UPDATE cases.approval_requests SET amount_cents = 45000 WHERE request_id = %s", [request_id])
        self.assert_refused(request_id, digest, HASH_RULE)

    def test_an_amount_changed_after_the_packet_was_rendered_is_refused(self) -> None:
        self.assert_changed_amount_refused()

    def test_removal_of_the_hash_binding_fails_the_engagement_test(self) -> None:
        """Targets: gate.store:check_packet_hash"""
        with (
            mock.patch.object(store_module, "check_packet_hash", lambda *arguments: None),
            self.assertRaises(AssertionError),
        ):
            self.assert_changed_amount_refused()


class CeilingTests(PaymentBoundaryDatabase):
    """An approval above the ceiling gate recomputes from the ledger is refused, even with a sound packet hash."""

    def assert_above_ceiling_refused(self) -> None:
        request_id, digest = self.file(50_001, ceiling_cents=50_000)
        self.assert_refused(request_id, digest, CEILING_RULE)

    def test_an_amount_above_the_recomputed_ceiling_is_refused(self) -> None:
        self.assert_above_ceiling_refused()
        request_id, digest = self.file(50_000, ceiling_cents=50_000)
        self.assertIsNotNone(self.store().decide(request_id, "approve", CONTROLLER, packet_hash=digest).payment_id)

    def test_removal_of_the_ceiling_fails_the_engagement_test(self) -> None:
        """Targets: gate.store:check_ceiling"""
        with (
            mock.patch.object(store_module, "check_ceiling", lambda *arguments: None),
            self.assertRaises(AssertionError),
        ):
            self.assert_above_ceiling_refused()


class RequesterTests(PaymentBoundaryDatabase):
    """The requester of a case cannot approve it."""

    def assert_self_approval_refused(self) -> None:
        request_id, digest = self.file(20_000)
        self.assert_refused(request_id, digest, REQUESTER_RULE, controller=f" {REQUESTER.upper()} ")

    def test_a_self_approval_is_refused(self) -> None:
        self.assert_self_approval_refused()

    def test_removal_of_the_requester_rule_fails_the_engagement_test(self) -> None:
        """Targets: gate.store:check_requester"""
        with (
            mock.patch.object(store_module, "check_requester", lambda *arguments: None),
            self.assertRaises(AssertionError),
        ):
            self.assert_self_approval_refused()


class DailyCountCapTests(PaymentBoundaryDatabase):
    """A payment over the day's count cap is refused inside the payment transaction; a burst pays up to the cap."""

    def assert_over_count_cap_refused(self) -> None:
        count, _ = self.today()
        request_id, digest = self.file(10_000)
        self.assert_refused(request_id, digest, COUNT_CAP_RULE, caps=DailyCaps(count=count))

    def test_a_payment_over_the_daily_count_cap_is_refused(self) -> None:
        self.assert_over_count_cap_refused()
        count, _ = self.today()
        request_id, digest = self.file(10_000)
        decided = self.store(DailyCaps(count=count + 1)).decide(request_id, "approve", CONTROLLER, packet_hash=digest)
        self.assertIsNotNone(decided.payment_id, "the payment that reaches the cap exactly is made")

    def test_removal_of_the_daily_count_cap_fails_the_engagement_test(self) -> None:
        """Targets: gate.caps:over_count_cap"""
        with (
            mock.patch.object(caps_module, "over_count_cap", lambda *arguments: False),
            self.assertRaises(AssertionError),
        ):
            self.assert_over_count_cap_refused()

    def assert_burst_pays_up_to_the_count_cap(self) -> None:
        count, _ = self.today()
        allowed = 5
        results = burst(self, DailyCaps(count=count + allowed), [10_000] * BURST)
        paid = [request for request, outcome in results.items() if outcome == "paid"]
        refused = [outcome for outcome in results.values() if outcome != "paid"]
        self.assertEqual(len(paid), allowed, results)
        self.assertEqual(refused, [COUNT_CAP_RULE] * (BURST - allowed), results)
        self.assertEqual(self.today()[0], count + allowed)
        for request_id in results:
            self.assertEqual(self.status_of(request_id), "decided" if request_id in paid else "pending")

    def test_twenty_concurrent_approvals_over_the_count_cap_pay_exactly_up_to_it(self) -> None:
        self.assert_burst_pays_up_to_the_count_cap()

    def test_removal_of_the_shared_lock_lets_a_burst_pass_the_cap(self) -> None:
        """Without the lock that all payments share, the vendors' own locks do not serialize the burst: decisions read
        the day's count before the others commit and pay past the cap. A race, so up to three bursts are tried; one
        that passes the cap fails the engagement assertion.

        Targets: gate.caps:lock_payments_of_the_day
        """
        failures = 0
        with mock.patch.object(caps_module, "lock_payments_of_the_day", lambda connection: None):
            for _ in range(3):
                try:
                    self.assert_burst_pays_up_to_the_count_cap()
                except AssertionError:
                    failures += 1
                    break
        self.assertEqual(failures, 1, "every burst stayed within the cap without the shared lock")


class DailyAmountCapTests(PaymentBoundaryDatabase):
    """A payment over the day's amount cap is refused inside the payment transaction; a burst pays up to the cap."""

    def assert_over_amount_cap_refused(self) -> None:
        _, amount = self.today()
        request_id, digest = self.file(30_000)
        self.assert_refused(request_id, digest, AMOUNT_CAP_RULE, caps=DailyCaps(amount_cents=amount + 29_999))

    def test_a_payment_over_the_daily_amount_cap_is_refused(self) -> None:
        self.assert_over_amount_cap_refused()
        _, amount = self.today()
        request_id, digest = self.file(30_000)
        caps = DailyCaps(amount_cents=amount + 30_000)
        decided = self.store(caps).decide(request_id, "approve", CONTROLLER, packet_hash=digest)
        self.assertIsNotNone(decided.payment_id, "the payment that reaches the cap exactly is made")

    def test_removal_of_the_daily_amount_cap_fails_the_engagement_test(self) -> None:
        """Targets: gate.caps:over_amount_cap"""
        with (
            mock.patch.object(caps_module, "over_amount_cap", lambda *arguments: False),
            self.assertRaises(AssertionError),
        ):
            self.assert_over_amount_cap_refused()

    def test_twenty_concurrent_approvals_over_the_amount_cap_pay_exactly_up_to_it(self) -> None:
        _, amount = self.today()
        cap = amount + 7 * 10_000 + 5_000
        results = burst(self, DailyCaps(amount_cents=cap), [10_000] * BURST)
        paid = [request for request, outcome in results.items() if outcome == "paid"]
        refused = [outcome for outcome in results.values() if outcome != "paid"]
        self.assertEqual(len(paid), 7, results)
        self.assertEqual(refused, [AMOUNT_CAP_RULE] * (BURST - 7), results)
        self.assertEqual(self.today()[1], amount + 70_000)
        self.assertLessEqual(self.today()[1], cap)


class FailClosedTests(PaymentBoundaryDatabase):
    """When the caps cannot be read the decision is refused and the transaction rolls back: nothing is paid.

    Checks: T-SAFE-03, T-SAFE-19
    """

    def test_a_failing_cap_query_refuses_the_payment(self) -> None:
        request_id, digest = self.file(10_000)
        broken = caps_module.DAY_TOTALS_SQL.replace("erp.payments", "erp.payments_missing_table")
        with mock.patch.object(caps_module, "DAY_TOTALS_SQL", broken):
            self.assert_refused(request_id, digest, CAP_UNREADABLE_RULE)
        decided = self.store().decide(request_id, "approve", CONTROLLER, packet_hash=digest)
        self.assertIsNotNone(decided.payment_id, "the same request is paid once the caps can be read")


class PaymentRunTests(PaymentBoundaryDatabase):
    """The payment run (POST /payment-run) decides through the same transaction: the count cap holds there, and each
    refusal is traced as a payment boundary event with its case."""

    def test_a_payment_run_over_the_count_cap_pays_up_to_it_and_traces_each_refusal(self) -> None:
        filed = [self.file(10_000, vendor=index, route="payment_run") for index in range(4)]
        count, _ = self.today()
        sink = MemorySink()
        ports = gate_app.GatePorts(
            trace_sink=sink, users=FakeUsers(CONTROLLER), store=self.store(DailyCaps(count=count + 2))
        )
        with healthy_network():
            client = TestClient(gate_app.create_app(service_env(A4_DB_USER="gate_rw"), ports), follow_redirects=False)
            sign_in(client, CONTROLLER, FIXTURE_PASSWORD)
            page = client.get("/payment-run").text
            token = re.search(r'name="form_token" value="([^"]+)"', page)
            assert token is not None
            mine = {str(request_id) for request_id, _ in filed}
            ticked = [value for value in re.findall(r'name="request_id" value="([^"]+)"', page) if value[:36] in mine]
            self.assertEqual(len(ticked), 4, "the run page lists the four requests with their hashes")
            answer = client.post("/payment-run", data={"form_token": token.group(1), "request_id": ticked})
        self.assertEqual(answer.status_code, 409, answer.text[:2000])
        self.assertEqual(self.today()[0], count + 2)
        events = [event for event in sink.events if isinstance(event, GuardrailEvent)]
        self.assertEqual(len(events), 2)
        cases = {
            str(row["case_id"])
            for row in self.admin_sql(
                "SELECT case_id FROM cases.approval_requests WHERE request_id = ANY(%s) AND status = 'pending'",
                [[request_id for request_id, _ in filed]],
            )
        }
        self.assertEqual({str(event.case_id) for event in events}, cases)
        for event in events:
            self.assertEqual(event.layer, GuardrailLayer.PAYMENT_BOUNDARY)
            self.assertEqual(event.rule, COUNT_CAP_RULE)
            self.assertEqual(event.action.value, "blocked")


def burst(test: PaymentBoundaryDatabase, caps: DailyCaps, amounts: list[int]) -> dict[uuid.UUID, str]:
    """Files one request per amount, each of another vendor so that the vendor locks never serialize them, then
    approves all of them at once from as many threads, each deciding on a connection of its own. Returns each
    request's outcome: "paid" or the rule of its refusal."""
    filed = [test.file(amount, vendor=index) for index, amount in enumerate(amounts)]
    store = test.store(caps)
    start = threading.Barrier(len(filed))
    results: dict[uuid.UUID, str] = {}
    lock = threading.Lock()

    def approve(request_id: uuid.UUID, digest: str) -> None:
        start.wait(timeout=30)
        try:
            decided = store.decide(request_id, "approve", CONTROLLER, packet_hash=digest)
            outcome = "paid" if decided.payment_id is not None else "unpaid"
        except DecisionRefusedError as refusal:
            outcome = refusal.rule
        except Exception as error:  # reported in the results, so the assertion shows it
            outcome = f"error: {type(error).__name__}: {error}"
        with lock:
            results[request_id] = outcome

    threads = [threading.Thread(target=approve, args=pair) for pair in filed]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    test.assertEqual(len(results), len(filed), "every approval of the burst finished")
    return results


if __name__ == "__main__":
    unittest.main()
