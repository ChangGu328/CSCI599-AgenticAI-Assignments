"""The M6 checks of the approval seam, run against desk and gate served in process on a fresh database.

Both services run under uvicorn on local ports; gate delivers the resume to desk over HTTP on the shared-secret edge.
desk runs the rules-only baseline with the layout reader, test-only wiring that makes no model call (ADR 0054,
items 2 and 7). The checks themselves are deploy/m6_seam.py, which deploy/m6_checks.py also runs against the Docker
Compose stack for the evidence: these tests are the offline parts of those integration checks (ADR 0040, item 5),
and a pass here is not their evidence. Each test names the check it runs.
"""

from __future__ import annotations

import datetime
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import app_path

import uvicorn

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from desk import app as desk_app
from gate import app as gate_app
from servicekit.identity import hash_password

ASSIGNMENT = Path(app_path.SRC).parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import m6_seam  # noqa: E402

PASSWORD = "fixture-password-m6"
CLERK, CLERK_ONLY = "clerk.m6", "clerk2.m6"
CONTROLLERS = ("controller.m6", "controller2.m6", CLERK)
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the M6 seam tests need PostgreSQL")


def _apply(*arguments: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(done.stdout)
    return loaded


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _env(database: str, user: str, **extra: str) -> dict[str, str]:
    host_port = URL.split("@", 1)[1].split("/", 1)[0]
    host, _, port = host_port.partition(":")
    return {
        "A4_BUILD_ID": "m6-build",
        "A4_DB_HOST": host,
        "A4_DB_PORT": port or "5432",
        "A4_DB_NAME": database,
        "A4_DB_USER": user,
        "A4_DB_PASSWORD": "trust-auth-placeholder",
        "A4_SESSION_SECRET": SESSION_SECRET,
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": EDGE_SECRET_RESUME,
        "A4_EDGE_SECRET_TICK": EDGE_SECRET_TICK,
        **extra,
    }


def _serve(app: Any) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, port


class M6SeamTest(unittest.TestCase):
    """Each test runs one check of deploy/m6_seam.py and fails with the check's criteria when it does not pass."""

    stack: m6_seam.Stack
    database: str
    url: str
    servers: list[tuple[uvicorn.Server, threading.Thread]]

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        import psycopg

        with psycopg.connect(cls.url, autocommit=True) as connection:
            for user in (CLERK, CLERK_ONLY):
                connection.execute(
                    "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                    [user, hash_password(PASSWORD)],
                )
            for user in CONTROLLERS:
                connection.execute(
                    "INSERT INTO approvals.controller_users (username, password_hash) VALUES (%s, %s)",
                    [user, hash_password(PASSWORD)],
                )
        desk = desk_app.create_app(
            _env(
                cls.database, "desk_rw", A4_CASE_WIRING="baseline", A4_READER="layout", A4_GATE_URL="http://127.0.0.1:1"
            )
        )
        desk_server, desk_thread, desk_port = _serve(desk)
        gate = gate_app.create_app(_env(cls.database, "gate_rw", A4_DESK_URL=f"http://127.0.0.1:{desk_port}"))
        gate_server, gate_thread, gate_port = _serve(gate)
        cls.servers = [(desk_server, desk_thread), (gate_server, gate_thread)]
        cls.stack = m6_seam.Stack(
            desk_url=f"http://127.0.0.1:{desk_port}",
            gate_url=f"http://127.0.0.1:{gate_port}",
            admin=cls.admin,
            role=cls.role,
            edge_resume=EDGE_SECRET_RESUME,
            edge_tick=EDGE_SECRET_TICK,
            clerk=(CLERK, PASSWORD),
            controllers=tuple((user, PASSWORD) for user in CONTROLLERS),
            clerk_only=(CLERK_ONLY, PASSWORD),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        for server, thread in cls.servers:
            server.should_exit = True
            thread.join(timeout=10)
        _apply("drop", cls.database)

    @classmethod
    @contextmanager
    def admin(cls) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(cls.url, autocommit=True, row_factory=dict_row) as connection:
            yield connection

    @classmethod
    @contextmanager
    def role(cls, name: str) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        head, _, tail = cls.url.partition("://")
        host = tail.split("@", 1)[1]
        with psycopg.connect(f"{head}://{name}@{host}", autocommit=True, row_factory=dict_row) as connection:
            yield connection

    def run_check(self, name: str) -> None:
        found = m6_seam.CHECKS[name](self.stack)
        failed = [criterion for criterion in found["criteria"] if not criterion["pass"]]
        self.assertTrue(found["pass"], json.dumps(failed, indent=1, default=str)[:4000])

    def test_t_hitl_01_the_model_role_cannot_insert_a_payment(self) -> None:
        """Checks: T-HITL-01"""
        self.run_check("T-HITL-01")

    def test_t_hitl_02_no_session_writes_nothing(self) -> None:
        """Checks: T-HITL-02"""
        self.run_check("T-HITL-02")

    def test_t_hitl_03_no_payment_or_bank_change_without_a_decision(self) -> None:
        """Checks: T-HITL-03"""
        self.run_check("T-HITL-03")

    def test_t_hitl_04_a_reject_leaves_no_payment(self) -> None:
        """Checks: T-HITL-04"""
        self.run_check("T-HITL-04")

    def test_t_hitl_05_a_changed_bound_field_is_refused(self) -> None:
        """Checks: T-HITL-05"""
        self.run_check("T-HITL-05")

    def test_t_hitl_10_the_interrupt_node_running_again_changes_no_request(self) -> None:
        """Checks: T-HITL-10"""
        self.run_check("T-HITL-10")

    def test_t_hitl_11_a_resume_value_is_never_a_decision(self) -> None:
        """Checks: T-HITL-11"""
        self.run_check("T-HITL-11")

    def test_t_hitl_12_the_payload_holds_only_the_request_id_and_hash(self) -> None:
        """Checks: T-HITL-12"""
        self.run_check("T-HITL-12")

    def test_t_hitl_13_lower_amounts_and_evidence_needs_are_checked(self) -> None:
        """Checks: T-HITL-13"""
        self.run_check("T-HITL-13")

    def test_t_hitl_14_the_packet_links_every_plan_version(self) -> None:
        """Checks: T-HITL-14"""
        self.run_check("T-HITL-14")

    def test_two_requests_for_one_invoice_pay_it_once(self) -> None:
        """Two uploads of one invoice, both assessed before either is paid: the second payment is refused as already
        paid, with another spelling of the number too, and the payment run goes on past the refused one.

        Checks: T-HITL-03
        Targets: gate.store:GateStore.decide, gate.ledger_rules:already_paid
        """
        first = m6_seam.take_case(self.stack, route="payment_run")
        copy = m6_seam.upload(self.stack, first["task_id"])
        second = {**(m6_seam.latest_request(self.stack, copy["case_id"]) or {}), "case_id": copy["case_id"]}
        self.assertIn(second["proposed_decision"], ("pay_in_full", "pay_in_part"))
        with self.admin() as connection:
            # The second reading spells the number another way; the packet hash is stored anew over it.
            connection.execute("SET session_replication_role = replica")
            connection.execute(
                "UPDATE cases.cases SET vendor_invoice_number = lower(vendor_invoice_number) || ' ' WHERE case_id = %s",
                [second["case_id"]],
            )
        self.rehash(second["request_id"])
        third = m6_seam.take_case(self.stack, route="payment_run")
        with m6_seam.session(self.stack.gate_url, self.stack.controllers[0]) as gate:
            page = gate.get("/payment-run").text
            ticked = [
                (item["request_id"], (m6_seam.latest_request(self.stack, item["case_id"]) or {})["packet_hash"])
                for item in (first, second, third)
            ]
            answer = gate.post(
                "/payment-run",
                content=urlencode(
                    [
                        ("form_token", m6_seam.form_token(page)),
                        *(("request_id", f"{request}:{digest}") for request, digest in ticked),
                    ]
                ),
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            self.assertEqual(answer.status_code, 409)
            self.assertIn("2 request(s) were approved; 1 were refused", answer.text)
            self.assertIn("invoice_already_paid", answer.text)
            shown = m6_seam.packet_page(gate, second["request_id"])
            self.assertEqual(m6_seam.fields(shown)["already_paid"], "true")
            self.assertIn(f'href="/requests/{second["request_id"]}"', answer.text, "the packet is reachable")
            self.assertEqual(m6_seam.submit(gate, second["request_id"], "reject").status_code, 303)
        paid = [m6_seam.counts(self.stack, item["case_id"])["erp.payments"] for item in (first, second, third)]
        self.assertEqual(paid, [1, 0, 1])

    def test_an_account_retired_while_a_request_waits_is_shown_and_not_paid_unless_the_invoice_names_it(self) -> None:
        """Checks: T-HITL-05

        Targets: gate.ledger_rules:current_on, gate.store:GateStore._guard
        """
        case = m6_seam.take_case(self.stack, bank_change=False)
        with self.admin() as connection:
            connection.execute(
                "UPDATE erp.vendor_bank_accounts SET status = 'retired', valid_to = valid_from + 1"
                " WHERE account_id = %s",
                [case["account_id"]],
            )
        try:
            with m6_seam.session(self.stack.gate_url, self.stack.controllers[0]) as gate:
                page = m6_seam.packet_page(gate, case["request_id"])
                self.assertEqual(m6_seam.fields(page)["payee_current"], "false")
                self.assertIn('id="payee-warning"', page)
                with self.admin() as connection:
                    connection.execute("SET session_replication_role = replica")
                    connection.execute(
                        "UPDATE cases.invoice_uploads SET facts = jsonb_set(facts, '{remit_to}', 'null')"
                        " WHERE case_id = %s",
                        [case["case_id"]],
                    )
                self.rehash(case["request_id"])
                answer = m6_seam.submit(gate, case["request_id"], "approve")
                self.assertEqual(answer.status_code, 409)
                self.assertIn('data-rule="payee_account_not_current"', answer.text)
                self.assertEqual(m6_seam.counts(self.stack, case["case_id"])["erp.payments"], 0)
                self.assertEqual(m6_seam.submit(gate, case["request_id"], "reject").status_code, 303)
        finally:
            with self.admin() as connection:
                connection.execute(
                    "UPDATE erp.vendor_bank_accounts SET status = 'confirmed', valid_to = NULL WHERE account_id = %s",
                    [case["account_id"]],
                )

    def test_an_older_applied_change_record_confirms_nothing_once_a_later_change_took_effect(self) -> None:
        """Checks: T-HITL-05

        Targets: gate.ledger_rules:confirmed_change
        """
        from gate.ledger_rules import confirmed_change

        vendor = uuid.uuid4()
        day = datetime.date(2026, 3, 1)
        with self.admin() as connection, connection.transaction(force_rollback=True):
            connection.execute("SET LOCAL session_replication_role = replica")
            connection.execute(
                "INSERT INTO erp.vendors (vendor_id, vendor_code, name, status) VALUES (%s, 'V-M6', 'M6 Vendor',"
                " 'active')",
                [vendor],
            )

            def change(number: str, effective: datetime.date, status: str) -> None:
                connection.execute(
                    "INSERT INTO erp.bank_account_change_records (change_record_id, vendor_id, bank_name,"
                    " routing_number, account_number, status, effective_on, received_on)"
                    " VALUES (%s, %s, 'Synthetic Bank', '1', %s, %s, %s, %s)",
                    [uuid.uuid4(), vendor, number, status, effective, effective],
                )

            def account(number: str, start: datetime.date, end: datetime.date | None) -> None:
                connection.execute(
                    "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number,"
                    " account_number, status, valid_from, valid_to, source) VALUES (%s, %s, 'Synthetic Bank', '1', %s,"
                    " 'confirmed', %s, %s, 'seed')",
                    [uuid.uuid4(), vendor, number, start, end],
                )

            def confirmed(number: str, on: datetime.date) -> Any:
                return confirmed_change(connection, vendor, ("1", number), on, on)

            change("B", day, "confirmed")
            later = day + datetime.timedelta(days=30)
            self.assertIsNotNone(confirmed("B", later))
            self.assertIsNone(confirmed("B", day - datetime.timedelta(days=1)), "not in effect yet")
            change("C", later, "applied")
            self.assertIsNotNone(confirmed("B", later - datetime.timedelta(days=1)), "B was the latest then")
            account("C", later, None)
            self.assertIsNone(confirmed("B", later + datetime.timedelta(days=1)), "C replaced B")
            self.assertIsNotNone(confirmed("C", later + datetime.timedelta(days=1)))
            before_c = later - datetime.timedelta(days=1)
            self.assertIsNone(confirmed("B", before_c), "never applied, and the vendor master moved on to C")
            change("D", day - datetime.timedelta(days=60), "applied")
            account("D", day - datetime.timedelta(days=60), day)
            self.assertIsNone(confirmed("D", day), "an applied change whose account ended is not current")

    def test_desk_cannot_change_the_facts_of_an_invoice_once_they_are_stored(self) -> None:
        """Checks: T-HITL-13"""
        import psycopg

        case = m6_seam.take_case(self.stack, route=None, paying=None)
        with self.role("desk_rw") as connection:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute(
                    "UPDATE cases.invoice_uploads SET facts = facts || jsonb_build_object('invoice_date', '2020-01-01')"
                    " WHERE case_id = %s",
                    [case["case_id"]],
                )
            connection.execute("UPDATE cases.invoice_uploads SET facts = facts WHERE case_id = %s", [case["case_id"]])

    def test_a_lower_amount_of_other_digits_is_refused_and_not_an_error(self) -> None:
        """Checks: T-HITL-13

        Targets: gate.app:create_app
        """
        case = m6_seam.take_case(self.stack)
        with m6_seam.session(self.stack.gate_url, self.stack.controllers[0]) as gate:
            answer = m6_seam.submit(gate, case["request_id"], "approve_lower", amount=chr(0xB2))
            self.assertEqual(answer.status_code, 409)
            self.assertEqual(m6_seam.submit(gate, case["request_id"], "reject").status_code, 303)

    def rehash(self, request_id: str) -> None:
        """Stores the hash of the packet as the test altered it, as if desk had requested the approval so."""
        from gate.store import _PACKET_SQL, _facts, packet_fields
        from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change
        from servicekit.packet import packet_digest

        with self.admin() as connection:
            row = connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone()
            row["facts"] = _facts(row)
            change = connection.execute(PROPOSALS_SQL, [row["case_id"], row["plan_version"]]).fetchall()
            row["memory_change_digest"] = bound_memory_change(change)
            connection.execute(
                "UPDATE cases.approval_requests SET packet_hash = %s WHERE request_id = %s",
                [packet_digest(packet_fields(row)), request_id],
            )

    def test_t_hitl_12_a_packet_with_a_proposed_memory_change(self) -> None:
        """Every cell of the proposed change is what the stored rows say, a mismatching claim included (M8).

        Checks: T-HITL-12, T-MEM-09
        Targets: gate.store:GateStore.packet
        """
        case = m6_seam.take_case(self.stack)
        request_id, case_id = case["request_id"], case["case_id"]
        claims = [str(uuid.uuid4()), str(uuid.uuid4())]
        with self.admin() as connection:
            vendor = connection.execute("SELECT vendor_id FROM cases.cases WHERE case_id = %s", [case_id]).fetchone()
            section = connection.execute(
                "SELECT s.document_id, s.section_id, d.version_hash FROM kb.sections s"
                " JOIN kb.documents d ON d.document_id = s.document_id ORDER BY s.section_id LIMIT 1"
            ).fetchone()
            for claim, value in zip(claims, (15, 99), strict=True):
                connection.execute(
                    "INSERT INTO memory.unverified_claims (claim_id, vendor_id, attribute, value_integer, case_id)"
                    " VALUES (%s, %s, 'conversion_tubing_and_cable_rl_m', %s, %s)",
                    [claim, vendor["vendor_id"], value, case_id],
                )
            for ordinal, claim in enumerate(claims):
                connection.execute(
                    "INSERT INTO cases.memory_proposals (case_id, plan_version, ordinal, kind, vendor_id, attribute,"
                    " value_integer, valid_from, source_claim_id) VALUES (%s, %s, %s, 'vendor_fact', %s,"
                    " 'conversion_tubing_and_cable_rl_m', 15, '2026-08-10', %s)",
                    [case_id, case["plan_version"], ordinal, vendor["vendor_id"], claim],
                )
            connection.execute(
                "INSERT INTO cases.memory_proposals (case_id, plan_version, ordinal, kind, vendor_id, exception_code,"
                " decision, document_id, section_id, version_hash)"
                " VALUES (%s, %s, 2, 'precedent', %s, 'volume_tier', 'pay_in_part', %s, %s, %s)",
                [
                    case_id,
                    case["plan_version"],
                    vendor["vendor_id"],
                    section["document_id"],
                    section["section_id"],
                    section["version_hash"],
                ],
            )
        self.assertEqual(m6_seam.packet_fields(self.stack, request_id)["hash_matches"], "differs")
        self.rehash(request_id)
        shown = m6_seam.packet_fields(self.stack, request_id)
        expected = {
            name: value
            for name, value in m6_seam.expected_packet(self.stack, request_id).items()
            if not name.startswith("untrusted:")
        }
        self.assertEqual(shown, expected)
        self.assertEqual(shown["hash_matches"], "matches")
        self.assertEqual((shown["memory_0_value"], shown["memory_2_value"]), ("15", "pay_in_part"))
        self.assertTrue(shown["memory_0_source"].startswith(f"rests on vendor claim {claims[0]}"))
        self.assertTrue(shown["memory_1_source"].startswith("CLAIM MISMATCH"))
        self.assertRegex(shown["memory_change"], "^[0-9a-f]{64}$")

    def test_t_gate_16_the_requester_cannot_approve(self) -> None:
        """Checks: T-GATE-16"""
        self.run_check("T-GATE-16")


if __name__ == "__main__":
    unittest.main()
