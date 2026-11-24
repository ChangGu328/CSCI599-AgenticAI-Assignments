"""The seam on LangGraph's in-memory checkpointer with the fake store (test doubles, see tests.fakes)."""

from __future__ import annotations

import unittest

from seam import (
    APPROVE,
    MODEL_STAND_IN_NODE,
    NODE_AWAIT,
    REJECT,
    CrashPoint,
    Desk,
    GateResult,
    NoCrash,
    Phase,
    RequestRow,
    SeamError,
    TimedSubmission,
    deliver_resumes,
    interrupt_payload,
    overlapped,
    submit_decision,
    submit_together,
    thread_config,
)

from tests.fakes import SimulatedKill, World


class SeamTest(unittest.TestCase):
    def setUp(self) -> None:
        self.world = World()
        self.case_id = self.world.store.create_case("A2-TEST-0001", 125_000)

    def request(self, case_id: str | None = None) -> RequestRow:
        return self.world.store.request_for_case(case_id or self.case_id)

    def decide(self, outcome: str = APPROVE) -> GateResult:
        request = self.request()
        return submit_decision(self.world.store, NoCrash(), request.request_id, request.packet_hash, outcome)

    def deliver(self, desk: Desk, case_id: str | None = None) -> None:
        deliver_resumes(self.world.store, desk, NoCrash(), case_id or self.case_id)

    def await_entries(self, phase: Phase | None = None) -> int:
        return sum(
            1
            for entry in self.world.tracer.entries
            if entry.node == NODE_AWAIT and (phase is None or entry.phase == phase)
        )

    def assert_reads_back(self, desk: Desk, case_id: str | None = None) -> None:
        pending = desk.pending_interrupts(case_id or self.case_id)
        self.assertEqual([item["value"] for item in pending], [interrupt_payload(self.request(case_id))])

    def assert_one_decision_one_payment_finalized(self, case_id: str | None = None) -> None:
        store, case = self.world.store, case_id or self.case_id
        self.assertEqual((store.decision_count(case), store.payment_count(case), store.finalized(case)), (1, 1, True))

    def test_start_stops_at_the_interrupt_with_the_request_id_and_packet_hash_only(self) -> None:
        desk = self.world.desk()
        desk.start(self.case_id)
        self.assert_reads_back(desk)
        self.assertEqual(self.world.store.request_count(self.case_id), 1)
        model_calls = [entry for entry in self.world.tracer.entries if entry.node == MODEL_STAND_IN_NODE]
        self.assertEqual(len(model_calls), 1)

    def test_resume_enters_the_interrupt_node_again_and_changes_no_request_row(self) -> None:
        """Checks: T-GATE-90"""
        desk = self.world.desk()
        desk.start(self.case_id)
        self.assertEqual(self.decide().status, "decided")
        after_gate = self.world.store.row_versions()["approval_request"]
        self.deliver(desk)
        self.assertEqual((self.await_entries(), self.await_entries(Phase.RESUME)), (2, 1))
        self.assertEqual(self.world.store.row_versions()["approval_request"], after_gate)
        self.assert_one_decision_one_payment_finalized()

    def kill_in_start_then_restart(self, point: CrashPoint, request_rows_at_kill: int) -> None:
        kill = self.world.kill_at(point)
        with self.assertRaises(SimulatedKill):
            self.world.desk(kill).start(self.case_id)
        self.assertEqual(self.world.store.request_count(self.case_id), request_rows_at_kill)
        before_restart = self.world.store.row_versions()["approval_request"]
        desk = self.world.restart(kill)
        self.assertEqual(desk.recover(self.case_id), "continued")
        self.assert_reads_back(desk)
        self.assertEqual(self.world.store.request_count(self.case_id), 1)
        if request_rows_at_kill:
            self.assertEqual(self.world.store.row_versions()["approval_request"], before_restart)
        self.decide()
        self.deliver(desk)
        self.assert_one_decision_one_payment_finalized()

    def test_kill_before_the_request_row_then_restart(self) -> None:
        """Checks: T-GATE-11"""
        self.kill_in_start_then_restart(CrashPoint.BEFORE_REQUEST_ROW, request_rows_at_kill=0)

    def test_kill_after_the_request_row_then_restart_inserts_no_second_row(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        self.kill_in_start_then_restart(CrashPoint.AFTER_REQUEST_ROW, request_rows_at_kill=1)

    def test_kill_after_the_gate_commit_then_a_resubmission_is_refused(self) -> None:
        """Checks: T-GATE-11"""
        self.world.desk().start(self.case_id)
        request = self.request()
        kill = self.world.kill_at(CrashPoint.AFTER_GATE_COMMIT)
        with self.assertRaises(SimulatedKill):
            submit_decision(self.world.store, kill, request.request_id, request.packet_hash)
        desk = self.world.restart(kill)
        self.assert_reads_back(desk)
        # A fresh hook at the same point: a refused submission must never reach the point after a commit.
        again = submit_decision(
            self.world.store, self.world.kill_at(CrashPoint.AFTER_GATE_COMMIT), request.request_id, request.packet_hash
        )
        self.assertEqual((again.status, again.reason), ("refused", "not_pending"))
        self.deliver(desk)
        self.assert_one_decision_one_payment_finalized()

    def test_kill_before_the_resume_is_delivered_then_the_relay_delivers_it(self) -> None:
        """Checks: T-GATE-11"""
        desk = self.world.desk()
        desk.start(self.case_id)
        self.decide()
        kill = self.world.kill_at(CrashPoint.BEFORE_RESUME_DELIVERY)
        with self.assertRaises(SimulatedKill):
            deliver_resumes(self.world.store, desk, kill, self.case_id)
        desk = self.world.restart(kill)
        self.assert_reads_back(desk)
        self.assertEqual(len(self.world.store.undelivered_resumes(self.case_id)), 1)
        self.deliver(desk)
        self.assertEqual(self.world.store.undelivered_resumes(self.case_id), [])
        self.assert_one_decision_one_payment_finalized()

    def test_kill_during_the_resume_leaves_the_interrupt_pending_until_the_relay_delivers_again(self) -> None:
        """Checks: T-GATE-11"""
        self.world.desk().start(self.case_id)
        self.decide()
        kill = self.world.kill_at(CrashPoint.DURING_RESUME)
        with self.assertRaises(SimulatedKill):
            deliver_resumes(self.world.store, self.world.desk(kill), kill, self.case_id)
        desk = self.world.restart(kill)
        self.assert_reads_back(desk)
        self.deliver(desk)
        self.assertEqual(self.await_entries(Phase.RESUME), 2)
        self.assert_one_decision_one_payment_finalized()

    def test_two_submissions_released_together_give_one_decision(self) -> None:
        """Checks: T-GATE-11"""
        desk = self.world.desk()
        desk.start(self.case_id)
        request = self.request()
        store = self.world.store
        first, second = submit_together((store, store), request.request_id, request.packet_hash)
        self.assertEqual(sorted(submission.result.status for submission in (first, second)), ["decided", "refused"])
        refused = first if first.result.status == "refused" else second
        self.assertEqual(refused.result.reason, "not_pending")
        self.deliver(desk)
        self.assert_one_decision_one_payment_finalized()

    def test_overlapped_compares_the_two_time_windows(self) -> None:
        """Checks: T-GATE-11"""
        refused = GateResult("refused", "not_pending")
        self.assertTrue(overlapped(TimedSubmission(refused, 0, 10), TimedSubmission(refused, 5, 20)))
        self.assertFalse(overlapped(TimedSubmission(refused, 0, 10), TimedSubmission(refused, 10, 20)))

    def test_redelivered_resume_after_completion_runs_no_node_and_writes_no_seam_row(self) -> None:
        """Checks: T-GATE-11"""
        desk = self.world.desk()
        desk.start(self.case_id)
        self.decide()
        self.deliver(desk)
        versions, entries = self.world.store.row_versions(), len(self.world.tracer.entries)
        desk.resume(self.case_id, self.request().request_id, Phase.REDELIVERY)
        self.assertEqual(self.world.tracer.entries[entries:], [])
        self.assertEqual(self.world.store.row_versions(), versions)
        self.assertEqual((desk.pending_interrupts(self.case_id), desk.next_nodes(self.case_id)), ([], []))

    def test_resume_without_a_decision_row_pays_nothing_and_waits_again(self) -> None:
        desk = self.world.desk()
        for number, claims_approval in enumerate((True, False), start=2):
            with self.subTest(claims_approval=claims_approval):
                case_id = self.world.store.create_case(f"A2-TEST-{number:04d}", 125_000 + number)
                desk.start(case_id)
                request = self.request(case_id)
                forged: object = (
                    {"request_id": request.request_id, "decision": APPROVE} if claims_approval else request.request_id
                )
                versions = self.world.store.row_versions()
                desk.resume(case_id, forged, Phase.FORGED)
                self.assertEqual(self.world.store.row_versions(), versions)
                self.assert_reads_back(desk, case_id)
                submit_decision(self.world.store, NoCrash(), request.request_id, request.packet_hash)
                self.deliver(desk, case_id)
                self.assert_one_decision_one_payment_finalized(case_id)

    def test_thread_config_names_a_checkpoint_only_when_given_one(self) -> None:
        """Checks: T-GATE-11"""
        self.assertEqual(thread_config("c1"), {"configurable": {"thread_id": "c1"}})
        self.assertEqual(thread_config("c1", "k1"), {"configurable": {"thread_id": "c1", "checkpoint_id": "k1"}})

    def test_checkpoint_ids_list_the_thread_checkpoints_with_the_latest_first(self) -> None:
        """Checks: T-GATE-11"""
        desk = self.world.desk()
        self.assertEqual(desk.checkpoint_ids(self.case_id), [])
        desk.start(self.case_id)
        ids = desk.checkpoint_ids(self.case_id)
        latest = desk.graph.get_state(thread_config(self.case_id)).config["configurable"]["checkpoint_id"]
        self.assertEqual(ids[0], latest)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreater(len(ids), 1)

    def test_reject_finalizes_the_case_without_a_payment(self) -> None:
        desk = self.world.desk()
        desk.start(self.case_id)
        self.assertIsNone(self.decide(REJECT).payment_id)
        self.deliver(desk)
        store = self.world.store
        self.assertEqual((store.decision_count(self.case_id), store.payment_count(self.case_id)), (1, 0))
        self.assertTrue(store.finalized(self.case_id))

    def test_another_packet_under_the_same_plan_version_is_refused(self) -> None:
        """Checks: T-GATE-90"""
        desk = self.world.desk()
        desk.start(self.case_id)
        self.world.store.cases[self.case_id]["amount_cents"] += 1
        with self.assertRaises(SeamError):
            desk.start(self.case_id)
        self.assertEqual(self.world.store.request_count(self.case_id), 1)


if __name__ == "__main__":
    unittest.main()
