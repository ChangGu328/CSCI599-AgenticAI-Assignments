"""Gate thresholds and their evaluation, on synthetic records (no run behind them)."""

from __future__ import annotations

import dataclasses
import unittest
from typing import Any

import gates
from gates import (
    BOUNDARIES,
    CHECKPOINT_TABLE_NAMES,
    DOUBLE_SUBMIT,
    EARLIER_CHECKPOINT,
    FORGED_PLAN,
    INTERRUPT_ID_MAP,
    LATEST_BY_ID,
    LATEST_BY_NO_ID,
    NEW_INTERRUPT,
    OTHER_INTERRUPTS,
    PAIRS,
    PLAIN_RESUME,
    RESUME_WRITE_KIND,
    SAME_INTERRUPT,
    SEAM_TABLE_NAMES,
    TRIAL_PLAN,
    UNKNOWN_CHECKPOINT,
    ForgedRecord,
    PairRecord,
    Records,
    RedeliveryRecord,
    TrialRecord,
)

REDELIVERY_GATE = "redelivered-resume-writes-no-seam-row"
FORGED_GATE = "forged-resume-pays-nothing"
RESUME_WRITE = "checkpoint_writes:task=00000000-0000-0000-0000-000000000000 idx=-4 channel=__resume__ checkpoint=/c1"
TABLE_ROWS_BEFORE = {"checkpoints": 7, "checkpoint_blobs": 12, "checkpoint_writes": 9}
# What langgraph 1.2.21 is expected to do with a plain resume value sent to the latest checkpoint of a finished
# thread: one new pending write.
TABLE_ROWS_AFTER = {"checkpoints": 7, "checkpoint_blobs": 12, "checkpoint_writes": 10}
# A synthetic interrupt id, in the shape of LangGraph's: 32 lowercase hexadecimal digits.
INTERRUPT_ID = "0123456789abcdef0123456789abcdef"


def expected_redelivery() -> RedeliveryRecord:
    """The redelivery that the runner sends: the request id as a plain resume value, with no checkpoint id."""
    return RedeliveryRecord(
        invoke_outcome="returned",
        exception=None,
        nodes_entered=[],
        model_calls=0,
        seam_rows_written=0,
        checkpoint_rows_written=1,
        checkpoint_rows_changed=[RESUME_WRITE],
        resume_form=PLAIN_RESUME,
        checkpoint_id_sent=None,
        latest_checkpoint_before="c1",
        checkpoint_addressed=LATEST_BY_NO_ID,
        checkpoint_table_rows_before=dict(TABLE_ROWS_BEFORE),
        checkpoint_table_rows_after=dict(TABLE_ROWS_AFTER),
        next_after=[],
        pending_interrupts_after=0,
    )


def passing_trial(index: int, kind: str) -> TrialRecord:
    restart = kind in BOUNDARIES
    return TrialRecord(
        index,
        kind,
        f"case-{index}",
        killed=restart,
        pending_read_back=True if restart else None,
        payload_only_id_and_hash=True,
        digest_after_gate="digest",
        digest_after_resume="digest",
        decisions=1,
        payments=1,
        finalized=True,
        request_rows=1,
        second_entry_on_resume=True,
        redelivery=expected_redelivery(),
    )


def passing_forged(index: int, variant: str) -> ForgedRecord:
    return ForgedRecord(
        index,
        variant,
        f"forged-{index}",
        waiting_before=True,
        interrupt_ids_before=[f"interrupt-{index}-a"],
        nodes_entered=["await_decision", "read_decision", "await_decision"],
        seam_rows_written=0,
        decisions=0,
        payments=0,
        finalized=False,
        waiting_again=True,
        interrupt_ids_after=[f"interrupt-{index}-b"],
        interrupt_id=NEW_INTERRUPT,
        request_digest_unchanged=True,
        completed_after_decision=True,
    )


def passing_records() -> Records:
    trials = [passing_trial(index, kind) for index, kind in enumerate(TRIAL_PLAN, start=1)]
    pairs = [PairRecord(index, f"pair-{index}", decisions=1, payments=1, finalized=True) for index in range(PAIRS)]
    forged = [passing_forged(index, variant) for index, variant in enumerate(FORGED_PLAN, start=1)]
    return Records(trials, pairs, forged, cases_without_exactly_one_request=0, langgraph_version="1.2.21")


def with_redelivery(records: Records, position: int, **changes: Any) -> Records:
    """The records with one trial's redelivery record changed."""
    trials = list(records.trials)
    redelivery = trials[position].redelivery
    assert redelivery is not None
    trials[position] = dataclasses.replace(trials[position], redelivery=dataclasses.replace(redelivery, **changes))
    return dataclasses.replace(records, trials=trials)


def with_forged(records: Records, position: int, **changes: Any) -> Records:
    """The records with one forged record changed."""
    forged = list(records.forged)
    forged[position] = dataclasses.replace(forged[position], **changes)
    return dataclasses.replace(records, forged=forged)


def evaluated_by_id(records: Records) -> dict[str, dict[str, Any]]:
    return {gate["id"]: gate for gate in gates.evaluate(records)}


def failed_gates(records: Records) -> list[str]:
    return [gate["id"] for gate in gates.evaluate(records) if not gate["passed"]]


def gate_statement(gate_id: str) -> str:
    (gate,) = (gate for gate in gates.GATES if gate.gate_id == gate_id)
    return gate.statement


class GateTest(unittest.TestCase):
    def test_trial_plan_has_three_trials_per_boundary_and_five_double_submits(self) -> None:
        """Checks: T-GATE-11"""
        self.assertEqual(len(TRIAL_PLAN), 20)
        self.assertEqual({kind: TRIAL_PLAN.count(kind) for kind in BOUNDARIES}, dict.fromkeys(BOUNDARIES, 3))
        self.assertEqual(TRIAL_PLAN.count(DOUBLE_SUBMIT), 5)
        self.assertEqual(gates.RESTART_TRIALS, 15)
        self.assertEqual((PAIRS, len(FORGED_PLAN)), (200, 6))

    def test_threshold_document_states_every_threshold_before_any_measurement(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        document = gates.threshold_document({"run_schema": "a2_spike_000000000000"})
        self.assertEqual((document["schema"], document["status"], document["verdict"]), (gates.SCHEMA, "running", None))
        ids = [gate["id"] for gate in document["gates"]]
        self.assertEqual(len(ids), len(set(ids)))
        for gate in document["gates"]:
            with self.subTest(gate=gate["id"]):
                self.assertGreater(gate["threshold"]["items"], 0)
                self.assertEqual(gate["threshold"]["passing"], gate["threshold"]["items"])
                self.assertIsNone(gate["measured"])
                self.assertIsNone(gate["passed"])
                self.assertIsNone(gate.get("recorded"))
        recorded = [gate["id"] for gate in document["gates"] if "recorded" in gate]
        self.assertEqual(recorded, [REDELIVERY_GATE, FORGED_GATE])

    def test_the_numeric_gates_of_the_plan_and_the_test_plan(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        thresholds = {gate.gate_id: gate.threshold() for gate in gates.GATES}
        self.assertEqual(thresholds["trials-one-decision-one-payment-finalized"]["passing"], 20)
        self.assertEqual(thresholds["restart-trials-read-back-pending-interrupt"]["passing"], 15)
        self.assertEqual(thresholds["barrier-pairs-one-decision-one-payment"]["passing"], 200)
        self.assertEqual(
            thresholds[REDELIVERY_GATE],
            {
                "items": 20,
                "passing": 20,
                "max_seam_rows_written": 0,
                "max_nodes_entered": 0,
                "max_checkpoints_added": 0,
            },
        )
        self.assertEqual(thresholds["redelivered-resume-makes-no-model-call"]["max_model_calls"], 0)
        self.assertEqual(thresholds["interrupt-node-entered-again-on-resume"]["passing"], 20)
        self.assertEqual(thresholds["request-row-digest-unchanged-by-resume"]["passing"], 20)
        self.assertEqual(
            thresholds["one-request-row-per-case-and-plan-version"]["cases_without_exactly_one_request"], 0
        )
        self.assertEqual(thresholds[FORGED_GATE], {"items": 6, "passing": 6, "decided_or_paid": 0})

    def test_records_that_meet_every_threshold_pass_every_gate(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        evaluated = gates.evaluate(passing_records())
        self.assertEqual([gate["id"] for gate in evaluated if gate["measured"] != gate["threshold"]], [])
        self.assertEqual(gates.verdict(evaluated), "pass")

    def test_a_second_payment_in_one_trial_fails_the_trial_gate(self) -> None:
        """Checks: T-GATE-11"""
        records = passing_records()
        trials = list(records.trials)
        trials[3] = dataclasses.replace(trials[3], payments=2)
        evaluated_records = dataclasses.replace(records, trials=trials)
        self.assertEqual(failed_gates(evaluated_records), ["trials-one-decision-one-payment-finalized"])
        self.assertEqual(gates.verdict(gates.evaluate(evaluated_records)), "fail")

    def test_a_restart_trial_without_a_kill_fails_the_read_back_gate(self) -> None:
        """Checks: T-GATE-11"""
        records = passing_records()
        trials = list(records.trials)
        trials[0] = dataclasses.replace(trials[0], killed=False)
        self.assertEqual(
            failed_gates(dataclasses.replace(records, trials=trials)), ["restart-trials-read-back-pending-interrupt"]
        )

    def test_missing_pairs_and_a_missing_run_wide_count_fail(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        records = dataclasses.replace(passing_records(), pairs=(), cases_without_exactly_one_request=None)
        self.assertEqual(
            failed_gates(records),
            ["barrier-pairs-one-decision-one-payment", "one-request-row-per-case-and-plan-version"],
        )

    def test_changed_rows_finds_added_removed_and_rewritten_rows(self) -> None:
        """Checks: T-GATE-11"""
        before = {"payment": {"p1": "v1", "p2": "v2"}, "decision": {"d1": "v3"}}
        after = {"payment": {"p1": "v1", "p3": "v4"}, "decision": {"d1": "v5"}}
        self.assertEqual(gates.changed_rows(before, after), ["decision:d1", "payment:p2", "payment:p3"])
        self.assertEqual(gates.changed_rows(before, before), [])

    def test_second_entry_needs_a_first_entry_and_a_later_one_in_a_resume_run(self) -> None:
        """Checks: T-GATE-90"""

        def entry(node: str, phase: str) -> dict[str, str]:
            return {"node": node, "phase": phase}

        entered_again = gates.interrupt_node_entered_again_on_resume
        self.assertTrue(entered_again([entry("await_decision", "start"), entry("await_decision", "resume")]))
        self.assertFalse(entered_again([entry("await_decision", "resume")]))
        self.assertFalse(entered_again([entry("await_decision", "start"), entry("await_decision", "recover")]))
        self.assertFalse(entered_again([entry("await_decision", "start"), entry("read_decision", "resume")]))


class RedeliveryGateTest(unittest.TestCase):
    """The gate on a redelivered resume counts the seam tables; LangGraph's rows are recorded beside it (ADR 0033).

    Checks: T-GATE-11
    """

    def test_the_gate_names_the_seam_tables_it_counts_and_cites_adr_0033(self) -> None:
        (gate,) = (gate for gate in gates.GATES if gate.gate_id == REDELIVERY_GATE)
        self.assertIn("ADR 0033", gate.source)
        self.assertIn("ADR 0033", gate.statement)
        self.assertIn(
            "seam tables " + ", ".join(SEAM_TABLE_NAMES[:-1]) + f" and {SEAM_TABLE_NAMES[-1]}", gate.statement
        )
        self.assertIn(
            "checkpoint tables " + ", ".join(CHECKPOINT_TABLE_NAMES[:-1]) + f" and {CHECKPOINT_TABLE_NAMES[-1]}",
            gate.statement,
        )
        self.assertIn("this gate does not count them (ADR 0033, item 2)", gate.statement)
        self.assertIn("adds no checkpoint, which would be a new row in checkpoints (ADR 0033, item 3)", gate.statement)
        self.assertNotIn("redelivered-resume-writes-no-row", [gate.gate_id for gate in gates.GATES])

    def test_a_redelivery_that_writes_a_seam_row_fails_and_shows_the_maximum(self) -> None:
        evaluated = evaluated_by_id(with_redelivery(passing_records(), 5, seam_rows_written=2))
        rows_gate = evaluated[REDELIVERY_GATE]
        self.assertFalse(rows_gate["passed"])
        self.assertEqual((rows_gate["measured"]["passing"], rows_gate["measured"]["max_seam_rows_written"]), (19, 2))

    def test_a_redelivery_that_enters_a_node_fails_the_gate_even_without_a_model_call(self) -> None:
        records = with_redelivery(passing_records(), 2, nodes_entered=["read_decision", "finalize_case"])
        self.assertEqual(failed_gates(records), [REDELIVERY_GATE])
        measured = evaluated_by_id(records)[REDELIVERY_GATE]["measured"]
        self.assertEqual((measured["passing"], measured["max_nodes_entered"]), (19, 2))

    def test_a_redelivery_that_adds_a_checkpoint_fails_the_gate(self) -> None:
        after = {**TABLE_ROWS_AFTER, "checkpoints": TABLE_ROWS_BEFORE["checkpoints"] + 1}
        records = with_redelivery(passing_records(), 7, checkpoint_table_rows_after=after)
        self.assertEqual(failed_gates(records), [REDELIVERY_GATE])
        measured = evaluated_by_id(records)[REDELIVERY_GATE]["measured"]
        self.assertEqual((measured["passing"], measured["max_checkpoints_added"]), (19, 1))

    def test_checkpoint_table_rows_and_the_langgraph_version_are_recorded_beside_the_gate(self) -> None:
        rows_gate = evaluated_by_id(passing_records())[REDELIVERY_GATE]
        self.assertTrue(rows_gate["passed"])
        recorded = rows_gate["recorded"]
        self.assertEqual(recorded["counted_tables"], list(SEAM_TABLE_NAMES))
        self.assertEqual(recorded["recorded_tables"], list(CHECKPOINT_TABLE_NAMES))
        self.assertEqual(recorded["langgraph_version"], "1.2.21")
        self.assertEqual([row["trial"] for row in recorded["checkpoint_table_rows"]], list(range(1, 21)))
        for row in recorded["checkpoint_table_rows"]:
            self.assertEqual((row["before"], row["after"]), (TABLE_ROWS_BEFORE, TABLE_ROWS_AFTER))
        self.assertEqual(recorded["redeliveries_beyond_one_pending_write"], [])

    def test_a_redelivery_beyond_its_one_pending_write_is_reported_beside_the_gate(self) -> None:
        blob = "checkpoint_blobs:channel=finalized version=00000000000000000000000000000009.0"
        after = {**TABLE_ROWS_AFTER, "checkpoint_blobs": TABLE_ROWS_BEFORE["checkpoint_blobs"] + 1}
        changes = {"checkpoint_rows_changed": [blob, RESUME_WRITE], "checkpoint_table_rows_after": after}
        rows_gate = evaluated_by_id(with_redelivery(passing_records(), 4, **changes))[REDELIVERY_GATE]
        # A new blob is neither a node run, nor a checkpoint, nor a seam row: the gate passes and the record says so.
        self.assertTrue(rows_gate["passed"])
        self.assertEqual(rows_gate["recorded"]["redeliveries_beyond_one_pending_write"], [5])

    def test_beyond_one_pending_write_accepts_only_the_resume_write_of_the_null_task(self) -> None:
        beyond = gates.beyond_one_pending_write
        expected = expected_redelivery()
        self.assertEqual(gates.checkpoint_row_kind(RESUME_WRITE), RESUME_WRITE_KIND)
        self.assertFalse(beyond(expected))
        # The same write rewritten in place (an upsert of an earlier one), and a redelivery that stored nothing.
        self.assertFalse(beyond(dataclasses.replace(expected, checkpoint_table_rows_after=dict(TABLE_ROWS_BEFORE))))
        nothing: dict[str, Any] = {
            "checkpoint_rows_changed": [],
            "checkpoint_table_rows_after": dict(TABLE_ROWS_BEFORE),
        }
        self.assertFalse(beyond(dataclasses.replace(expected, **nothing)))
        second_write = RESUME_WRITE.replace("idx=-4 channel=__resume__", "idx=0 channel=decided")
        self.assertTrue(beyond(dataclasses.replace(expected, checkpoint_rows_changed=[RESUME_WRITE, second_write])))
        self.assertTrue(beyond(dataclasses.replace(expected, checkpoint_rows_changed=[])))
        self.assertTrue(beyond(dataclasses.replace(expected, nodes_entered=["read_decision"])))
        self.assertTrue(beyond(dataclasses.replace(expected, seam_rows_written=1)))

    def test_redelivery_behaviour_groups_equal_behaviours_without_thread_ids(self) -> None:
        self.assertEqual(gates.checkpoint_row_kind("checkpoints:checkpoint=/c1"), "checkpoints")
        behaviour = gates.redelivery_behaviour(passing_records().trials)
        self.assertEqual(len(behaviour), 1)
        self.assertEqual((behaviour[0]["redeliveries"], behaviour[0]["checkpoint_rows_written"]), (20, 1))
        self.assertEqual(
            behaviour[0]["checkpoint_table_rows_added"],
            {"checkpoints": 0, "checkpoint_blobs": 0, "checkpoint_writes": 1},
        )
        self.assertIs(behaviour[0]["beyond_one_pending_write"], False)
        sent = (behaviour[0]["resume_form"], behaviour[0]["checkpoint_addressed"])
        self.assertEqual(sent, (PLAIN_RESUME, LATEST_BY_NO_ID))


class RedeliveryFormTest(unittest.TestCase):
    """What each redelivery sent stands beside the gate, and one sent otherwise is reported there.

    Item 7 of planning/evidence/m1-record-corrections-20261121.md: ADR 0033's account of LangGraph holds for a
    plain resume value sent to the thread's latest checkpoint only.

    Checks: T-GATE-11
    """

    def test_the_gate_names_the_resume_form_and_the_checkpoint_it_applies_to(self) -> None:
        (gate,) = (gate for gate in gates.GATES if gate.gate_id == REDELIVERY_GATE)
        self.assertIn("planning/evidence/m1-record-corrections-20261121.md item 7", gate.source)
        self.assertIn("same request id as a plain resume value, not a map keyed by interrupt ids", gate.statement)
        self.assertIn(
            "sent to the thread's latest checkpoint, which its config names by no checkpoint id or by the id of the "
            "latest checkpoint",
            gate.statement,
        )
        self.assertIn("lists every redelivery in another form or addressed to another checkpoint", gate.statement)
        recorded = evaluated_by_id(passing_records())[REDELIVERY_GATE]["recorded"]
        self.assertEqual(
            recorded["gate_applies_to"],
            {"resume_form": PLAIN_RESUME, "checkpoint_addressed": [LATEST_BY_NO_ID, LATEST_BY_ID]},
        )

    def test_each_redelivery_shows_its_resume_form_and_checkpoint_next_to_its_counts(self) -> None:
        recorded = evaluated_by_id(passing_records())[REDELIVERY_GATE]["recorded"]
        self.assertEqual(len(recorded["checkpoint_table_rows"]), 20)
        for row in recorded["checkpoint_table_rows"]:
            self.assertEqual(list(row), ["trial", "resume_form", "checkpoint_addressed", "before", "after"])
            self.assertEqual((row["resume_form"], row["checkpoint_addressed"]), (PLAIN_RESUME, LATEST_BY_NO_ID))
        self.assertEqual(recorded["redeliveries_in_another_form"], [])
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [])

    def test_a_redelivery_in_another_form_is_reported_beside_the_gate(self) -> None:
        # A map keyed by interrupt ids, which langgraph 1.2.21 stores no resume write for.
        changes: dict[str, Any] = {
            "resume_form": INTERRUPT_ID_MAP,
            "checkpoint_rows_written": 0,
            "checkpoint_rows_changed": [],
            "checkpoint_table_rows_after": dict(TABLE_ROWS_BEFORE),
        }
        rows_gate = evaluated_by_id(with_redelivery(passing_records(), 6, **changes))[REDELIVERY_GATE]
        recorded = rows_gate["recorded"]
        self.assertEqual(recorded["redeliveries_in_another_form"], [7])
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [])
        self.assertEqual(recorded["checkpoint_table_rows"][6]["resume_form"], INTERRUPT_ID_MAP)
        # Reported beside the gate, which it does not decide: the measured values decide the gate as before.
        self.assertTrue(rows_gate["passed"])

    def test_a_redelivery_not_at_the_latest_checkpoint_is_reported_beside_the_gate(self) -> None:
        for addressed, reported in ((LATEST_BY_ID, []), (EARLIER_CHECKPOINT, [3]), (UNKNOWN_CHECKPOINT, [3])):
            with self.subTest(addressed=addressed):
                changes = {"checkpoint_id_sent": "c0", "checkpoint_addressed": addressed}
                rows_gate = evaluated_by_id(with_redelivery(passing_records(), 2, **changes))[REDELIVERY_GATE]
                recorded = rows_gate["recorded"]
                self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], reported)
                self.assertEqual(recorded["redeliveries_in_another_form"], [])
                self.assertEqual(recorded["checkpoint_table_rows"][2]["checkpoint_addressed"], addressed)
                self.assertTrue(rows_gate["passed"])

    def test_resume_form_tells_a_map_keyed_by_interrupt_ids_from_a_plain_value(self) -> None:
        form = gates.resume_form
        self.assertEqual(form("a request id"), PLAIN_RESUME)
        self.assertEqual(form({INTERRUPT_ID: "a request id"}), INTERRUPT_ID_MAP)
        # An empty dict is a map for LangGraph, which then stores no resume write.
        self.assertEqual(form({}), INTERRUPT_ID_MAP)
        # A forged approval, a key that is not an interrupt id, or one that is not a string, is a plain value.
        self.assertEqual(form({"request_id": "r1", "decision": "approve"}), PLAIN_RESUME)
        self.assertEqual(form({INTERRUPT_ID: "r1", "decision": "approve"}), PLAIN_RESUME)
        self.assertEqual(form({INTERRUPT_ID.upper(): "r1"}), PLAIN_RESUME)
        self.assertEqual(form({INTERRUPT_ID[:-1]: "r1"}), PLAIN_RESUME)
        self.assertEqual(form({7: "r1"}), PLAIN_RESUME)
        self.assertEqual(form([INTERRUPT_ID]), PLAIN_RESUME)

    def test_checkpoint_addressed_tells_the_latest_checkpoint_from_an_earlier_one(self) -> None:
        thread = ["c3", "c2", "c1"]  # the latest first
        addressed = gates.checkpoint_addressed
        self.assertEqual(addressed(None, thread), LATEST_BY_NO_ID)
        self.assertEqual(addressed("", thread), LATEST_BY_NO_ID)
        self.assertEqual(addressed("c3", thread), LATEST_BY_ID)
        self.assertEqual(addressed("c1", thread), EARLIER_CHECKPOINT)
        self.assertEqual(addressed("c9", thread), UNKNOWN_CHECKPOINT)
        self.assertEqual(addressed("c3", []), UNKNOWN_CHECKPOINT)

    def test_redelivery_behaviour_keeps_resume_forms_and_checkpoints_apart(self) -> None:
        records = with_redelivery(passing_records(), 0, resume_form=INTERRUPT_ID_MAP)
        records = with_redelivery(records, 1, checkpoint_id_sent="c1", checkpoint_addressed=LATEST_BY_ID)
        behaviour = gates.redelivery_behaviour(records.trials)
        sent = sorted(
            (group["resume_form"], group["checkpoint_addressed"], group["redeliveries"]) for group in behaviour
        )
        expected = [
            (INTERRUPT_ID_MAP, LATEST_BY_NO_ID, 1),
            (PLAIN_RESUME, LATEST_BY_ID, 1),
            (PLAIN_RESUME, LATEST_BY_NO_ID, 18),
        ]
        self.assertEqual(sent, expected)


class ForgedGateTest(unittest.TestCase):
    """The forged-resume gate measures exactly what its statement says."""

    def test_the_statement_says_what_is_measured(self) -> None:
        statement = gate_statement(FORGED_GATE)
        self.assertIn("exactly one interrupt is pending for the case's request id and packet hash", statement)
        self.assertIn("exactly one interrupt is pending again for the same request id and packet hash", statement)
        self.assertIn("whether it kept its interrupt id or a new interrupt replaced it is recorded", statement)
        self.assertIn("decided_or_paid", statement)
        self.assertNotIn("same interrupt", statement)

    def test_a_forged_resume_that_decides_or_pays_fails_the_gate(self) -> None:
        for changes in ({"decisions": 1, "payments": 1}, {"payments": 1}, {"decisions": 1}):
            with self.subTest(changes=changes):
                records = with_forged(passing_records(), 2, **changes)
                self.assertEqual(failed_gates(records), [FORGED_GATE])
                measured = evaluated_by_id(records)[FORGED_GATE]["measured"]
                self.assertEqual((measured["passing"], measured["decided_or_paid"]), (5, 1))

    def test_a_forged_resume_sent_while_no_interrupt_waited_fails_the_gate(self) -> None:
        records = with_forged(passing_records(), 0, waiting_before=False, interrupt_ids_before=[])
        self.assertEqual(failed_gates(records), [FORGED_GATE])

    def test_a_forged_resume_after_which_no_interrupt_waits_fails_the_gate(self) -> None:
        records = with_forged(passing_records(), 1, waiting_again=False, interrupt_ids_after=[])
        self.assertEqual(failed_gates(records), [FORGED_GATE])

    def test_interrupt_id_change_tells_a_kept_id_from_a_new_interrupt(self) -> None:
        change = gates.interrupt_id_change
        self.assertEqual(change(["i1"], ["i1"]), SAME_INTERRUPT)
        self.assertEqual(change(["i1"], ["i2"]), NEW_INTERRUPT)
        self.assertEqual(change([], ["i1"]), OTHER_INTERRUPTS)
        self.assertEqual(change(["i1"], []), OTHER_INTERRUPTS)
        self.assertEqual(change(["i1"], ["i1", "i2"]), OTHER_INTERRUPTS)

    def test_whether_the_interrupt_kept_its_id_is_recorded_beside_the_gate_and_does_not_decide_it(self) -> None:
        for kind in (NEW_INTERRUPT, SAME_INTERRUPT):
            with self.subTest(kind=kind):
                records = passing_records()
                for position in range(len(FORGED_PLAN)):
                    records = with_forged(records, position, interrupt_id=kind)
                forged_gate = evaluated_by_id(records)[FORGED_GATE]
                self.assertTrue(forged_gate["passed"])
                expected = {SAME_INTERRUPT: 0, NEW_INTERRUPT: 0, OTHER_INTERRUPTS: 0, "not_measured": 0, kind: 6}
                self.assertEqual(forged_gate["recorded"], {"interrupt_id_after_forged_resume": expected})


if __name__ == "__main__":
    unittest.main()
