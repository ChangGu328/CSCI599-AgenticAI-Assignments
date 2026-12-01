"""The controller's request for more evidence on the merged graph: M6's decision read and M4's replan together.

Until M4 was merged, the replan of a more_evidence decision ran on the rules-only wiring, whose planner is the M3
stub. Here desk runs in process with the agent wiring of the service (M4's planner, check, replan and reviser, as
tests/test_app_m4_database.py builds it) on PostgreSQL with the development world, and gate's own store decides. The
model is the labelled TEST DOUBLE provider of that module, whose clause reader is the double of the differential
injection test (tests/wait_compose/differential_service.py); no test calls a provider or the network. These are the
offline parts of the named checks; check T-GATE-97 (M9) reruns them on the merged build.
"""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import psycopg
import test_app_m4_database as m4_database
import test_app_segments as segments

from app_doubles import EDGE_SECRET_RESUME
from desk import app as desk_app
from desk.casetrace import case_event
from desk.model_factory import ModelRequest, ProviderReply, Route
from desk.planning import nodes as planning_nodes
from desk.planning.vocabulary import make_step
from desk.ports import StubVendorContact
from desk.state import ComputePayable, PlanVersion
from desk.store import CaseStore
from gate.store import GateStore
from servicekit.trace_schema import CasePhase

sys.path.insert(0, str(Path(__file__).resolve().parent / "wait_compose"))

from benign_terms import statements
from differential_service import clause_answer

from deploy import m5_checks, model_double
from deploy.m6_seam import stored_diff

CONTROLLER = "controller.merged"
PREDICATES = {
    "goods_receipt": "receipts_cover_invoiced_quantity",
    "contract_price": "unit_price_within_contract",
    "unit_conversion": "terms_cited_and_verified",
}


def drafted(*kinds: str) -> Callable[[ModelRequest], dict[str, Any]]:
    """TEST DOUBLE planner: the given steps in order; "prices" and "payment" are two fetch-terms steps that share the
    needs of the case, as the planner prompt asks for on some invoices."""

    def draft(request: ModelRequest) -> dict[str, Any]:
        default = model_double.planner_plan(request.output_schema)
        by_kind = {step["kind"]: step for step in default["steps"]}
        steps = []
        for kind in kinds:
            if kind in ("prices", "payment"):
                fetch = by_kind["fetch_terms"]
                needs = [need for need in fetch["needs"] if (need == "early_payment_discount") == (kind == "payment")]
                steps.append({**fetch, "needs": needs})
            else:
                steps.append(by_kind[kind])
        return {"steps": steps}

    return draft


def choosing(*preferences: str) -> Callable[[ModelRequest], Any]:
    return lambda request: model_double.reviser_choice(request.output_schema, list(preferences))


@dataclass
class ReadingProvider(m4_database.DoubleProvider):
    """TEST DOUBLE provider that also reads prices and payment terms, so that cases reach the approval. It states the
    payment terms that the sections of the request hold whatever else the request asks for."""

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        if request.node != "retrieval" or model_double.request_kind(request.system) == model_double.CHOOSER:
            return super().send(route, request)
        self.received.append(request)
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps({**clause_answer(request), "payment_terms": statements(request.user)}),
            tool_calls=(),
            input_tokens=500,
            output_tokens=50,
            stop="end_turn",
        )


class MergedReplanTest(m4_database.M4DatabaseTest):
    """A listed need resumes into M4's replan with one stored mismatch that names it.

    Checks: T-HITL-13, T-HITL-14, T-PLAN-08
    Targets: desk.approvals.nodes:make_decision_read, desk.planning.nodes:make_replan
    """

    def setUp(self) -> None:
        # TEST DOUBLE of the vendor: it answers every question and states no fact, so that a dispute holds. The seam
        # with the A2A link of M7 is tests/test_a2a_approval_seam.py.
        answered = mock.patch.object(desk_app, "vendor_contact_builder", lambda *_: lambda context: StubVendorContact())
        answered.start()
        self.addCleanup(answered.stop)

    def gate_store(self) -> GateStore:
        return segments.SegmentTest.gate_store(self)  # type: ignore[arg-type]

    def resume(self, client: Any, request_id: Any) -> dict[str, Any]:
        answer = client.post(
            "/internal/resume",
            json={"request_id": str(request_id)},
            headers={"x-a4-edge-token": EDGE_SECRET_RESUME},
        )
        self.assertEqual(answer.status_code, 200, answer.text)
        result: dict[str, Any] = answer.json()
        return result

    def ask_only(self, gate: GateStore, case: str, need: str) -> Any:
        """The controller's request for one line's need on the case's pending packet; the request's id."""
        request = self.rows(
            "SELECT request_id FROM cases.approval_requests WHERE case_id = %s AND status = 'pending'", [case]
        )[0][0]
        shown = gate.packet(request)
        assert shown is not None
        choice = next((c.value for c in shown["evidence_choices"] if c.value.startswith(need + ":")), None)
        self.assertIsNotNone(choice, [c.value for c in shown["evidence_choices"]])
        gate.decide(request, "more_evidence", CONTROLLER, packet_hash=shown["packet_hash"], evidence=choice)
        return request

    def ask(self, client: Any, gate: GateStore, case: str, need: str) -> dict[str, Any]:
        """The answer of the resume after a request for evidence."""
        return self.resume(client, self.ask_only(gate, case, need))

    def deliver(self, client: Any, request_id: Any) -> None:
        """A resume whose segment dies: the service answers 503 and gate would send it again."""
        answer = client.post(
            "/internal/resume",
            json={"request_id": str(request_id)},
            headers={"x-a4-edge-token": EDGE_SECRET_RESUME},
        )
        self.assertEqual(answer.status_code, 503, answer.text)

    def proposals(self, case: str) -> list[tuple[Any, ...]]:
        return self.rows(
            "SELECT plan_version, status, proposed_decision, amount_cents FROM cases.approval_requests"
            " WHERE case_id = %s ORDER BY plan_version",
            [case],
        )

    def test_a_request_for_evidence_keeps_what_the_ledger_and_the_contract_establish(self) -> None:
        """Nothing in the ledger or the contract changes between the two packets, so the second proposes what the first
        did: the terms, the order and the accepted observations of the plan are established again, whichever step the
        need points at and whichever alternative the reviser takes (ADR 0090).

        Checks: T-HITL-13
        Targets: desk.approvals.nodes:evidence_mismatch, desk.planning.revision:build_revision
        """
        order, receipts, fetch, payable = "load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"
        for task, need, plan, preferences in (
            ("dev-064", "unit_conversion", (), ("accept_observed", "recheck")),
            ("dev-062", "unit_conversion", (), ("accept_observed", "recheck")),
            ("dev-022", "goods_receipt", (order, "prices", receipts, "payment", payable), ("recheck",)),
            ("dev-022", "contract_price", ("prices", order, receipts, "payment", payable), ("recheck",)),
            ("dev-044", "goods_receipt", (order, "payment", receipts, "prices", payable), ("recheck",)),
            ("dev-044", "unit_conversion", (), ("amended_terms",)),
            ("dev-044", "unit_conversion", ("prices", order, receipts, "payment", payable), ("amended_terms",)),
            ("dev-003", "contract_price", (), ("amended_terms",)),
            ("dev-047", "goods_receipt", (), ("recheck",)),
            ("dev-047", "contract_price", (), ("recheck",)),
            ("dev-005", "goods_receipt", (order, fetch, receipts, payable), ("recheck",)),
        ):
            with self.subTest(task=task, need=need, plan=plan, preferences=preferences):
                provider = ReadingProvider(reviser=choosing(*preferences))
                if plan:
                    provider.drafter = drafted(*plan)
                client, gate = self.desk(provider), self.gate_store()
                case = self.intake(client, task)["case_id"]
                answer = self.ask(client, gate, case, need)
                self.assertEqual(answer["status"], "waiting_approval", (answer, self.proposals(case)))
                first, second = self.proposals(case)
                self.assertEqual((first[1], second[1]), ("decided", "pending"))
                self.assertEqual(second[0], first[0] + 1, "one request for evidence makes one version")
                self.assertEqual(first[2:], second[2:])

    def test_a_vendor_that_answered_is_not_asked_the_same_again(self) -> None:
        """Checks: T-HITL-13

        Targets: desk.agent.services:AgentContext.diagnose, desk.planning.revision:build_revision
        """
        for task, dispute in (
            ("dev-063", "vendor_dispute_shipment_quantity"),
            ("dev-001", "vendor_dispute_shipment_quantity"),
        ):
            with self.subTest(task=task):
                provider = ReadingProvider(reviser=choosing(dispute, "accept_observed", "recheck"))
                client, gate = self.desk(provider), self.gate_store()
                case = self.intake(client, task)["case_id"]
                answer = self.ask(client, gate, case, "goods_receipt")
                self.assertEqual(answer["status"], "waiting_approval", answer)
                offered = json.loads([r for r in provider.received if r.node == "replan"][-1].user)["alternatives"]
                self.assertNotIn(dispute, [item["id"] for item in offered])
                dispatched = self.rows(
                    "SELECT count(*) FROM telemetry.tool_calls WHERE case_id = %s"
                    " AND payload->>'tool' = 'open_vendor_dispute'",
                    [case],
                )
                self.assertEqual(dispatched[0][0], 1)
                first, second = self.proposals(case)
                self.assertEqual(first[2:], second[2:])

    def ran(self, case: str) -> list[str]:
        return [
            row[0]
            for row in self.rows(
                "SELECT payload->>'tool' FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' IN"
                " ('load_purchase_order', 'load_receipts', 'fetch_terms', 'compute_payable') ORDER BY occurred_at",
                [case],
            )
        ]

    def page_steps(self, gate: GateStore, request: Any, version: int) -> list[str]:
        page = gate.plan_version(request, version)
        assert page is not None
        return [step["action"]["kind"] for step in page["plan"]["steps"]]

    def dying_once(self, phase: CasePhase) -> Any:
        """TEST DOUBLE of a segment's death: after the version's row is committed and before the node's checkpoint."""
        died: list[str] = []

        def event(services: Any, state: Any, node: str, at: Any, *rest: Any, **named: Any) -> Any:
            if at == phase and not died:
                died.append(node)
                raise RuntimeError("the instance went away")
            return case_event(services, state, node, at, *rest, **named)

        return mock.patch.object(planning_nodes, "case_event", event)

    def test_a_segment_that_died_after_its_plan_row_runs_the_plan_that_is_stored(self) -> None:
        """A model that would answer differently when the node runs again does not make the case run another plan than
        the packet's page shows; it is not called again.

        Checks: T-HITL-14, T-PLAN-14
        Targets: desk.planning.nodes:stored_version
        """
        answers = [
            drafted("load_purchase_order", "fetch_terms", "load_receipts", "compute_payable"),
            drafted("load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"),
        ]
        provider = ReadingProvider()
        provider.drafter = lambda request: answers[min(len(provider.received), 2) - 1](request)
        client, gate = self.desk(provider), self.gate_store()
        with self.dying_once(CasePhase.PLAN_CREATED):
            case = self.intake(client, "dev-005")["case_id"]
        self.tick(client)
        self.assertEqual([r.node for r in provider.received].count("draft"), 1)
        request = self.rows("SELECT request_id FROM cases.approval_requests WHERE case_id = %s", [case])[0][0]
        self.assertEqual(self.ran(case), self.page_steps(gate, request, 1))

    def test_a_stored_revision_runs_whatever_the_model_would_answer_the_second_time(self) -> None:
        """Checks: T-HITL-13, T-HITL-14

        Targets: desk.planning.nodes:stored_version
        """

        def outage(request: ModelRequest) -> Any:
            raise ConnectionError("the provider is away")

        for label, second in (
            ("another alternative", choosing("amended_terms")),
            ("a park", lambda request: {"choice": "park_for_a_person"}),
            ("an outage", outage),
        ):
            with self.subTest(second=label):
                answers = [choosing("recheck"), second]
                provider = ReadingProvider()
                client, gate = self.desk(provider), self.gate_store()
                case = self.intake(client, "dev-005")["case_id"]
                provider.reviser = lambda request, answers=answers: answers.pop(0)(request)  # type: ignore[misc]
                with self.dying_once(CasePhase.PLAN_REVISED):
                    request = self.ask_only(gate, case, "contract_price")
                    self.deliver(client, request)
                self.assertEqual(self.resume(client, request)["status"], "waiting_approval")
                self.assertEqual(len(answers), 1, "the reviser is not called again")
                first, following = self.proposals(case)
                self.assertEqual(first[2:], following[2:])
                steps = self.page_steps(gate, request, 2)
                self.assertEqual(self.ran(case)[-len(steps) :], steps)

    def test_a_case_that_starts_again_takes_a_number_no_stored_version_has(self) -> None:
        """The segment dies after the row of version 2; the next one cannot confirm the mismatch and parks the case on
        its dependency, and the tick starts it again from its upload.

        Checks: T-HITL-14
        Targets: desk.planning.nodes:record_version
        """
        provider = ReadingProvider(reviser=choosing("recheck"))
        client, gate = self.desk(provider), self.gate_store()
        case = self.intake(client, "dev-005")["case_id"]
        with self.dying_once(CasePhase.PLAN_REVISED):
            request = self.ask_only(gate, case, "contract_price")
            self.deliver(client, request)
        with mock.patch.object(CaseStore, "read_plan_mismatch", side_effect=OSError("the database is away")):
            self.assertEqual(self.resume(client, request)["status"], "parked")
        provider.drafter = drafted("load_purchase_order", "fetch_terms", "load_receipts", "compute_payable")
        self.tick(client)
        version, pending = self.rows(
            "SELECT plan_version, request_id FROM cases.approval_requests WHERE case_id = %s AND status = 'pending'",
            [case],
        )[0]
        self.assertEqual(version, 3)
        steps = self.page_steps(gate, pending, version)
        self.assertEqual(steps, ["load_purchase_order", "fetch_terms", "load_receipts", "compute_payable"])
        self.assertEqual(self.ran(case)[-len(steps) :], steps)

    def test_a_plan_of_an_earlier_start_is_not_run_again(self) -> None:
        """A case that started again holds its newest plan only; the earlier start's row is no leftover of a death.

        Checks: T-HITL-14
        Targets: desk.planning.nodes:stored_version
        """

        class Rows:
            def plan_versions(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
                return [{"version": plan.version, "plan": plan.model_dump(mode="json")} for plan in (first, second)]

        step = make_step(0, ComputePayable(invoice_id=uuid.uuid4()))
        first, second = (PlanVersion(version=number, steps=(step,)) for number in (1, 2))
        services: Any = SimpleNamespace(cases=Rows())
        case_id = uuid.uuid4()
        for held, expected in ([second], None), ([first], second):
            state: Any = {"case_id": case_id, "plans": held}
            self.assertEqual(planning_nodes.stored_version(services, state, None, None), expected)

    def test_rows_that_are_no_tool_request_take_nothing_of_the_tool_budget(self) -> None:
        """A controller who opens the packet often, and the interrupt that runs again on each resume, are traced as tool
        calls; they leave the case the calls its plan needs (ADR 0076).

        Checks: T-HITL-13, T-PLAN-14
        Targets: desk.agent.source:PostgresAgentSource.case_usage
        """
        provider = ReadingProvider(reviser=choosing("recheck"))
        client, gate = self.desk(provider), self.gate_store()
        case = self.intake(client, "dev-005")["case_id"]
        for service, node, tool in (("gate", "packet_render", "render_packet"), ("desk", "interrupt", "interrupt")):
            self.admin(
                "INSERT INTO telemetry.tool_calls (call_id, build_id, case_id, payload)"
                " SELECT gen_random_uuid(), 'm5-seam', %s, %s FROM generate_series(1, 45)",
                [case, json.dumps({"kind": "tool_call", "service": service, "node": node, "tool": tool})],
            )
        answer = self.ask(client, gate, case, "contract_price")
        self.assertEqual(answer["status"], "waiting_approval", answer)

    def test_a_tick_on_an_open_vendor_round_adds_no_run_to_the_case(self) -> None:
        """The frames that desk's tick records for a case (M7) are of the tick's own run id; every other tool call of a
        case still has to carry the run id of its run (ADR 0076).

        Checks: T-RAG-01
        Targets: deploy.m5_checks:whole_run_criterion
        """
        client = self.desk(ReadingProvider())
        case = self.intake(client, "dev-005")["case_id"]
        with psycopg.connect(self.url, autocommit=True) as connection:
            for run, tool in (
                ("tick-vendor-rounds", "a2a.GetTask"),
                ("stray", "a2a.GetTask"),
                ("other", "fetch_terms"),
            ):
                connection.execute(
                    "INSERT INTO telemetry.tool_calls (call_id, build_id, run_id, case_id, payload)"
                    " VALUES (gen_random_uuid(), 'b', %s, %s, %s)",
                    [run, case, json.dumps({"kind": "tool_call", "service": "desk", "node": "x", "tool": tool})],
                )
            found = connection.execute(m5_checks._TAGS, [[case], [case]]).fetchall()
        runs = {row[2] for row in found}
        self.assertEqual(runs & {"tick-vendor-rounds", "stray", "other"}, {"stray", "other"})

    def test_a_unit_conversion_request_can_read_the_unit_terms(self) -> None:
        """dev-009 bills a pack unit whose factor is not in the ledger, and its plan accepted that.

        Checks: T-HITL-13
        Targets: desk.planning.revision:alternatives
        """
        provider = ReadingProvider(reviser=choosing("accept_observed", "amended_terms"))
        client, gate = self.desk(provider), self.gate_store()
        case = self.intake(client, "dev-009")["case_id"]
        self.ask(client, gate, case, "unit_conversion")
        offered = json.loads([r for r in provider.received if r.node == "replan"][-1].user)["alternatives"]
        self.assertEqual(
            [(item["id"], item["need"]) for item in offered],
            [
                ("recheck", None),
                ("amended_terms", "unit_of_measure"),
                ("vendor_dispute_unit_conversion", None),
                ("park_for_a_person", None),
            ],
        )
        plan = self.rows(
            "SELECT plan FROM cases.plan_versions WHERE case_id = %s ORDER BY version DESC LIMIT 1", [case]
        )[0][0]
        self.assertIn(["unit_of_measure"], [step["action"].get("needs") for step in plan["steps"]])

    def test_each_need_becomes_one_mismatch_and_the_version_it_caused(self) -> None:
        client, gate = self.desk(ReadingProvider()), self.gate_store()
        changes: set[str] = set()
        # dev-001 reaches its approval with an earlier revision; the others with the first version. The double reads no
        # charge terms, so no case with a charge line reaches an approval and the need charge_terms is not asked here.
        for task, need in (
            ("dev-001", "goods_receipt"),
            ("dev-003", "contract_price"),
            ("dev-005", "unit_conversion"),
        ):
            with self.subTest(task=task, need=need):
                case = self.intake(client, task)["case_id"]
                request, version = self.rows(
                    "SELECT request_id, plan_version FROM cases.approval_requests WHERE case_id = %s", [case]
                )[0]
                shown = gate.packet(request)
                assert shown is not None
                choice = next((c for c in shown["evidence_choices"] if c.value.startswith(need + ":")), None)
                if choice is None:
                    self.fail(f"{task} offers no {need}: {[c.value for c in shown['evidence_choices']]}")
                gate.decide(
                    request, "more_evidence", CONTROLLER, packet_hash=shown["packet_hash"], evidence=choice.value
                )
                self.assertEqual(self.resume(client, request)["status"], "waiting_approval")
                asked = self.rows(
                    "SELECT evidence_request_id, need FROM approvals.evidence_requests WHERE request_id = %s", [request]
                )
                self.assertEqual([row[1] for row in asked], [need])
                mismatches = self.rows(
                    "SELECT mismatch_id, plan_version, source, predicate FROM cases.mismatches"
                    " WHERE case_id = %s AND detected_by = 'controller'",
                    [case],
                )
                self.assertEqual(mismatches, [(asked[0][0], version, "evidence_gap", PREDICATES[need])])
                newest = self.rows(
                    "SELECT version, parent_version, caused_by, written_by FROM cases.plan_versions"
                    " WHERE case_id = %s ORDER BY version DESC LIMIT 1",
                    [case],
                )
                self.assertEqual(newest, [(version + 1, version, asked[0][0], "reviser")])
                # gate's pages list every step of every stored diff, real revisions among them (ADR 0090).
                for number in range(1, version + 2):
                    page = gate.plan_version(request, number)
                    assert page is not None
                    self.assertTrue(page["diff_items"])
                    self.assertTrue(all(item["kind"] for item in page["diff_items"]), page["diff_items"])
                    self.assertEqual(
                        [list(i.values()) for i in page["diff_items"]], stored_diff(page["diff"], page["plan"])
                    )
                    changes.update(item["change"] for item in page["diff_items"])
                # The next packet is of the new version, links every stored version, and its approval is the only
                # payment.
                following = self.rows(
                    "SELECT request_id, status FROM cases.approval_requests WHERE case_id = %s AND plan_version = %s",
                    [case, version + 1],
                )
                self.assertEqual([row[1] for row in following], ["pending"])
                packet = gate.packet(following[0][0])
                assert packet is not None
                self.assertEqual([v["version"] for v in packet["plan_versions"]], list(range(1, version + 2)))
                gate.decide(following[0][0], "approve", CONTROLLER, packet_hash=packet["packet_hash"])
                self.assertEqual(self.resume(client, following[0][0])["status"], "finalized")
                paid = self.rows("SELECT amount_cents FROM erp.payments WHERE case_id = %s", [case])
                pays = packet["proposed_decision"] in ("pay_in_full", "pay_in_part")
                self.assertEqual(paid, [(packet["amount_cents"],)] if pays else [])
        self.assertEqual(changes, {"kept", "removed", "added", "expectation"})
