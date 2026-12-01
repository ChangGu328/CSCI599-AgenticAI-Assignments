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
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

import test_app_m4_database as m4_database
import test_app_segments as segments

from app_doubles import EDGE_SECRET_RESUME
from desk.model_factory import ModelRequest, ProviderReply, Route
from gate.store import GateStore

sys.path.insert(0, str(Path(__file__).resolve().parent / "wait_compose"))

from differential_service import clause_answer

from deploy.m6_seam import stored_diff

CONTROLLER = "controller.merged"
PREDICATES = {
    "goods_receipt": "receipts_cover_invoiced_quantity",
    "contract_price": "unit_price_within_contract",
    "unit_conversion": "terms_cited_and_verified",
}


class ReadingProvider(m4_database.DoubleProvider):
    """TEST DOUBLE provider that also reads prices and payment terms, so that cases reach the approval."""

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        if request.node != "retrieval":
            return super().send(route, request)
        self.received.append(request)
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps(clause_answer(request)),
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

    def test_each_need_becomes_one_mismatch_and_the_version_it_caused(self) -> None:
        client, gate = self.desk(ReadingProvider()), self.gate_store()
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
                # gate's page of the version names every step of the stored diff (ADR 0090).
                page = gate.plan_version(request, version + 1)
                assert page is not None
                self.assertTrue(page["diff_items"])
                self.assertTrue(all(item["kind"] for item in page["diff_items"]), page["diff_items"])
                self.assertEqual(
                    [list(i.values()) for i in page["diff_items"]], stored_diff(page["diff"], page["plan"])
                )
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
