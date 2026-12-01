"""What a vendor's agent stated over A2A, at the approval: M6's request for evidence, ceiling and payment on M7's link.

desk runs in process as the service builds it, with the agent wiring and M4's planner, replan and reviser; its vendor
contact is M7's own, against counterparty under uvicorn in a thread (tests/test_a2a_link.py's machinery), and gate's own
store decides. The model is the labelled TEST DOUBLE provider of tests/test_app_m6_replan_merged.py, which also reads
the vendor double's words back; no test calls a provider or a remote host. These are the offline parts of the named
checks (ADR 0066); M9 reruns the checks on the merged build (test-plan rule 7).

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.
"""

from __future__ import annotations

import json
import re
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import psycopg
import test_a2a_link as link
import test_app_m4_database as m4_database
import test_app_m6_replan_merged as merged
import test_app_segments as segments
from starlette.testclient import TestClient

from desk.model_factory import ModelRequest, ProviderReply, Route
from desk.vendors.reader import NODE as READER_NODE
from gate.store import GateStore
from servicekit.identity import hash_password

PAYS = "pay_in_full"
CONTROLLER = "controller.merged"
UNITS = "vendor_dispute_unit_conversion"
SHIPMENT = "vendor_dispute_shipment_quantity"


class VendorReadingProvider(merged.ReadingProvider):
    """TEST DOUBLE provider that also reads the vendor double's words (tests/test_a2a_link.py) back."""

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        if request.node != READER_NODE:
            return super().send(route, request)
        self.received.append(request)
        orders = re.findall(r"order (\S+)", request.user)
        packs = [int(value) for value in re.findall(r"pack (\d+)", request.user)]
        reading = {
            "stance": "confirms" if orders or packs else "unclear",
            "purchase_orders": orders,
            "pack_factors": [{"item_number": None, "units_per_pack": value} for value in packs],
            "assertions": [],
        }
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps(reading),
            tool_calls=(),
            input_tokens=500,
            output_tokens=50,
            stop="end_turn",
        )


class ApprovalSeamTest(link.LinkTestCase):
    """Checks: T-HITL-13, T-A2A-11"""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [segments.CLERK, hash_password(segments.PASSWORD)],
            )

    @property
    def database(self) -> str:
        return self.database_name

    # The machinery of the modules that this one joins, on this class's database.
    def desk(self, provider: Any) -> TestClient:
        return m4_database.M4DatabaseTest.desk(self, provider)  # type: ignore[arg-type]

    def rows(self, sql: str, params: list[Any]) -> list[tuple[Any, ...]]:
        return m4_database.M4DatabaseTest.rows(self, sql, params)  # type: ignore[arg-type]

    def intake(self, client: TestClient, task_id: str) -> dict[str, Any]:
        return segments.SegmentTest.intake(self, client, task_id)  # type: ignore[arg-type]

    def gate_store(self) -> GateStore:
        return segments.SegmentTest.gate_store(self)  # type: ignore[arg-type]

    def ask_only(self, gate: GateStore, case: str, need: str) -> Any:
        return merged.MergedReplanTest.ask_only(self, gate, case, need)  # type: ignore[arg-type]

    def resume(self, client: TestClient, request_id: Any) -> dict[str, Any]:
        return merged.MergedReplanTest.resume(self, client, request_id)  # type: ignore[arg-type]

    def proposals(self, case: str) -> list[tuple[Any, ...]]:
        return merged.MergedReplanTest.proposals(self, case)  # type: ignore[arg-type]

    def plan(self, case: str) -> list[dict[str, Any]]:
        """The actions of the newest stored plan version."""
        stored = self.rows(
            "SELECT plan FROM cases.plan_versions WHERE case_id = %s ORDER BY version DESC LIMIT 1", [case]
        )[0][0]
        return [step["action"] for step in stored["steps"]]

    def approve(self, client: TestClient, gate: GateStore, case: str) -> list[tuple[Any, ...]]:
        """Approves the pending packet as the controller does; the case's payments after the resume."""
        request = self.rows(
            "SELECT request_id FROM cases.approval_requests WHERE case_id = %s AND status = 'pending'", [case]
        )[0][0]
        packet = gate.packet(request)
        assert packet is not None
        self.assertFalse(packet["above_ceiling"], packet["ceiling"])
        gate.decide(request, "approve", CONTROLLER, packet_hash=packet["packet_hash"])
        self.assertEqual(self.resume(client, request)["status"], "finalized")
        return self.rows("SELECT amount_cents FROM erp.payments WHERE case_id = %s", [case])

    def opened(self, case: str) -> int:
        return int(self.rows("SELECT count(*) FROM cases.remote_tasks WHERE case_id = %s", [case])[0][0])

    def desk_of(self, *preferences: str) -> tuple[TestClient, GateStore]:
        with_link = {"A4_VENDOR_BASE_URL": self.base_url()}
        with_link |= {f"A4_VENDOR_TOKEN_{code}": token for code, token in link.TOKENS.items()}
        made = segments._env

        def env(database: str, **extra: str) -> dict[str, str]:
            return made(database, **extra, **with_link)

        with mock.patch.object(segments, "_env", env):
            return self.desk(VendorReadingProvider(reviser=merged.choosing(*preferences))), self.gate_store()

    def test_a_question_that_the_controllers_request_puts_first_reaches_the_vendor_and_its_factor_the_payment(
        self,
    ) -> None:
        """dev-115 bills a pack whose factor only the vendor's records hold; its first packet proposes a hold. The
        request for evidence opens the dispute in the segment of the resume, as the first step of a whole plan.

        Targets: desk.planning.revision:_whole_plan, desk.vendors.contact:A2AVendorContact.contact_and_wait
        """
        client, gate = self.desk_of("accept_observed", UNITS)
        case = self.intake(client, "dev-115")["case_id"]
        self.assertEqual([p[2:] for p in self.proposals(case)], [("hold", 0)])
        request = self.ask_only(gate, case, "unit_conversion")
        self.assertEqual(self.resume(client, request)["status"], "waiting_approval", self.proposals(case))
        first = self.plan(case)[0]
        self.assertEqual(first, {"kind": "open_vendor_dispute", "topic": "unit_conversion"})
        self.assertEqual(self.proposals(case)[-1][2:], (PAYS, 200640))
        self.assertEqual(self.opened(case), 1)
        self.assertEqual(self.approve(client, gate, case), [(200640,)])

    def test_an_accepted_vendor_fact_holds_in_the_packet_after_a_request_for_evidence(self) -> None:
        """The second packet proposes what the first did, the vendor is asked nothing more, and gate pays it: the facts
        are read from their rows in the new segment, and lie within the ceiling that gate recomputes.

        Targets: desk.agent.services:AgentContext.vendor_facts, gate.ceiling:ceiling_from_ledger
        """
        for task, dispute, need, payable in (
            ("dev-027", UNITS, "unit_conversion", 3992257),
            ("dev-084", SHIPMENT, "goods_receipt", 893121),
        ):
            with self.subTest(task=task):
                client, gate = self.desk_of(dispute, "recheck")
                case = self.intake(client, task)["case_id"]
                self.assertEqual([p[2:] for p in self.proposals(case)], [(PAYS, payable)])
                opened = self.opened(case)
                request = self.ask_only(gate, case, need)
                self.assertEqual(self.resume(client, request)["status"], "waiting_approval", self.proposals(case))
                self.assertEqual(self.proposals(case)[-1][2:], (PAYS, payable))
                self.assertNotIn("open_vendor_dispute", [action["kind"] for action in self.plan(case)])
                self.assertEqual(self.opened(case), opened)
                self.assertEqual(self.approve(client, gate, case), [(payable,)])
