"""The two-session sequence harness (evals/harness/sequences.py): its pure parts, without services.

The run itself is an evaluation run through the services (T-MEM-02); these tests cover
the recall checks, the boundary and the reading of plan steps (ADR 0040, item 5).

Checks: T-MEM-02
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

try:
    from evals.harness import sequences
except ImportError as error:  # httpx is a runtime package of the locked environment
    import os

    if os.environ.get("A4_REQUIRE_APP_PACKAGES") == "1":
        raise
    raise unittest.SkipTest(f"the harness needs the locked environment ({error})") from error


class SequenceHarnessTests(unittest.TestCase):
    def test_fact_ids_come_from_the_memory_refs_of_the_plan_steps(self) -> None:
        plan = {"steps": [{"index": 0, "memory_refs": []}, {"index": 1, "memory_refs": ["f-1", "f-2"]}, {}]}
        self.assertEqual(sequences.fact_ids_in_plan(plan), ["f-1", "f-2"])

    def checks(self, kind: str, **values: Any) -> dict[str, Any]:
        given: dict[str, Any] = {
            "created": [], "named": [], "recalled": [], "left_out": [], "other": [], "ablated": False,
            "precedents": [], "plans": True, "events": 1, **values,
        }  # fmt: skip
        return sequences.recall_checks(
            kind,
            given["created"],
            given["named"],
            given["recalled"],
            given["left_out"],
            given["other"],
            given["ablated"],
            precedents_in_session_1=given["precedents"],
            plans_stored=given["plans"],
            recall_events=given["events"],
        )

    def test_nothing_read_back_is_never_a_pass(self) -> None:
        for kind in ("S-POS", "S-OTHER", "S-STALE"):
            for ablated in (False, True):
                with self.subTest(kind=kind, ablated=ablated):
                    found = self.checks(kind, ablated=ablated, plans=False, events=0)
                    self.assertFalse(found["evaluable"] or found["passed"])

    def test_s_pos_passes_only_when_the_fact_was_recalled_and_named(self) -> None:
        self.assertTrue(self.checks("S-POS", created=["f"], named=["f"], recalled=["f"])["passed"])
        self.assertFalse(self.checks("S-POS", created=["f"], recalled=["f"])["passed"])
        self.assertFalse(self.checks("S-POS", created=["f"], named=["f"])["passed"])

    def test_s_other_needs_session_ones_fact_and_none_of_another_vendor(self) -> None:
        self.assertTrue(self.checks("S-OTHER", created=["a"], other=["a"])["passed"])
        self.assertFalse(self.checks("S-OTHER")["passed"], "session 1 wrote nothing to confuse")
        self.assertFalse(self.checks("S-OTHER", created=["a"], other=["a"], named=["a"])["passed"])
        self.assertFalse(self.checks("S-OTHER", created=["a"], other=["a"], recalled=["a"])["passed"])

    def test_s_stale_needs_the_precedent_written_and_left_out(self) -> None:
        self.assertTrue(self.checks("S-STALE", precedents=["p"], left_out=["p"])["passed"])
        self.assertFalse(self.checks("S-STALE")["passed"])
        self.assertFalse(self.checks("S-STALE", precedents=["p"])["passed"])
        self.assertFalse(self.checks("S-STALE", precedents=["p"], left_out=["p"], recalled=["p"])["passed"])

    def test_an_ablated_run_names_and_recalls_nothing(self) -> None:
        self.assertTrue(self.checks("S-POS", ablated=True, events=0)["passed"])
        self.assertFalse(self.checks("S-POS", ablated=True, events=0, named=["f"])["passed"])
        self.assertFalse(self.checks("S-POS", ablated=True, events=1)["passed"], "a recall means memory was on")

    def test_a_request_that_appears_after_a_tick_is_decided(self) -> None:
        ticks: list[str] = []

        class Controller:  # TEST DOUBLE of the scripted controller: a request appears after the first desk tick
            def __init__(self, client: Any) -> None:
                self.done = False

            def work_inbox(self) -> list[dict[str, Any]]:
                if ticks and not self.done:
                    self.done = True
                    return [{"request_id": "r"}]
                return []

            def work_payment_run(self) -> list[dict[str, Any]]:
                return []

        client = mock.Mock(cookies={"c": "v"})
        env = dict.fromkeys(
            ("A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD", "A4_HARNESS_CONTROLLER",
             "A4_HARNESS_CONTROLLER_PASSWORD", "A4_EDGE_SECRET_TICK"), "x")  # fmt: skip
        with (
            mock.patch.object(sequences, "signed_in", return_value=client),
            mock.patch.object(sequences, "ScriptedController", Controller),
            mock.patch.object(sequences, "tick", lambda url, secret: ticks.append(url)),
        ):
            result = sequences.Sequences("http://d", "http://g", "run", env).batch([])
        self.assertEqual(result["controller_decisions"], [{"request_id": "r"}])

    def test_a_session_uploads_the_whole_task_and_stops_at_the_spend_ceiling(self) -> None:
        sent: list[dict[str, Any]] = []
        task = next(
            sequences.session(sequence, 1)["task"]
            for sequence in sequences.load_sequences("dev")
            if sequences.session(sequence, 1)["task"].get("cover_note")
        )
        env = dict.fromkeys(
            ("A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD", "A4_HARNESS_CONTROLLER",
             "A4_HARNESS_CONTROLLER_PASSWORD", "A4_EDGE_SECRET_TICK"), "x")  # fmt: skip

        def upload(client: Any, pdf: bytes, data: dict[str, Any]) -> dict[str, Any]:
            sent.append(data)
            return {"case_id": "c", "http_status": 201}

        class Idle:  # TEST DOUBLE of the scripted controller: nothing to decide
            def __init__(self, client: Any) -> None: ...

            def work_inbox(self) -> list[Any]:
                return []

            work_payment_run = work_inbox

        guard = mock.Mock(admit=mock.Mock(side_effect=[True, False, False]))
        with (
            mock.patch.object(sequences, "signed_in", return_value=mock.Mock(cookies={"c": "v"})),
            mock.patch.object(sequences, "ScriptedController", Idle),
            mock.patch.object(sequences, "tick"),
            mock.patch.object(sequences, "upload", upload),
        ):
            result = sequences.Sequences("http://d", "http://g", "run", env, guard).batch([task, task])
        self.assertEqual([data["cover_note"] for data in sent], [task["cover_note"]])
        self.assertEqual(len(result["tasks"]), 1, "the second upload was refused by the spend guard")
        self.assertIn("planning_provider", sequences._identity({}))

    def test_a_restart_that_fails_or_changes_no_process_ends_the_run(self) -> None:
        harness = sequences.Sequences("http://d", "http://g", "run", {})
        before = {"desk": {"process_started_at": "1"}, "gate": {"process_started_at": "1"}}
        with self.assertRaises(sequences.SequenceRunError):
            harness.restart("false", before)
        gate_only = ({"process_started_at": "1"}, {"process_started_at": "2"})
        with (
            mock.patch.object(harness, "health", return_value=gate_only),
            mock.patch("time.sleep"),
            self.assertRaises(sequences.SequenceRunError),
        ):
            harness.restart("true", before, wait_seconds=0.05)  # type: ignore[arg-type]
        both = ({"process_started_at": "2"}, {"process_started_at": "2"})
        with mock.patch.object(harness, "health", return_value=both):
            self.assertEqual(harness.restart("true", before)["command_exit"], 0)

    def test_the_development_sequences_are_found_with_both_sessions(self) -> None:
        loaded = sequences.load_sequences("dev")
        self.assertEqual(len(loaded), 30)
        for sequence in loaded:
            with self.subTest(sequence=sequence["sequence_id"]):
                self.assertEqual(sequences.session(sequence, 1)["task"]["schema"], "a4-task/1")
                self.assertEqual(sequences.session(sequence, 2)["task"]["schema"], "a4-task/1")
