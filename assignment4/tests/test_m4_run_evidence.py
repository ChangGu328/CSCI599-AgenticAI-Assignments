"""The M4 scorer rejects incomplete or mismatched evidence. Synthetic records, never a live result."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

from deploy import m4_checks as checks
from evals.harness.dataset import world_identity


def result(wiring: str, invoices: dict[str, str], run_id: str) -> dict[str, Any]:
    return {
        "schema": "a4-harness-result/1",
        "set": "dev",
        "world": world_identity(checks.ASSIGNMENT / "evals/worlds/dev/manifest.json"),
        "case_wiring": wiring,
        # Synthetic result metadata to exercise the scorer, not evidence of a provider call.
        "planning_provider": {
            "mode": "default_provider_sdk",
            "routes": {
                "primary": {"provider": "claude_api", "model": "claude-haiku-5-5"},
                "fallback": {"provider": "gemini_api", "model": "gemini-3.5-flash-lite"},
            },
        },
        "build_id": "offline-fixture",
        "run_id": run_id,
        "tasks": [
            {"task_id": task, "invoice_sha256": digest, "case_id": f"{run_id}-{task}"}
            for task, digest in invoices.items()
        ],
        "scores": {"tasks": {task: {"strict_success": False} for task in invoices}},
    }


def stop_events(run_id: str) -> list[dict[str, Any]]:
    return [
        {
            "source": "trace_events",
            "payload": {"run_id": run_id, "phase": phase, "node": node, "data": {"park_reason": "evidence_gap"}},
        }
        for phase, node in (
            ("plan_created", "draft"),
            ("mismatch_recorded", "check"),
            ("case_parked", "park_without_replan"),
        )
    ]


class AblationEvidenceTest(unittest.TestCase):
    """Checks: T-PLAN-06"""

    def setUp(self) -> None:
        self.all_tasks = checks.dev_inputs("dev")
        self.revision_tasks = checks.dev_inputs("dev", revision_only=True)
        self.full = result("agent", self.all_tasks, "full")
        self.ablated = result("agent-no-replan", self.revision_tasks, "ablated")

    def test_fixed_gold_cohort_and_run_bound_observations(self) -> None:
        self.assertEqual((len(self.all_tasks), len(self.revision_tasks)), (120, 19))
        for events, expected in ((stop_events("ablated"), True), ([], False), (stop_events("other"), False)):
            with (
                self.subTest(expected=expected),
                mock.patch.object(checks, "connect"),
                mock.patch.object(checks, "case_events", return_value=events),
            ):
                check = checks.evaluate_ablation(self.ablated, "dev", self.full)["checks"]["T-PLAN-06"]
                self.assertEqual(check["passed"], expected)
                self.assertEqual(check["tasks"], 19)

    def test_flags_revisions_successes_and_unopened_cases(self) -> None:
        first = next(iter(self.revision_tasks))
        for problem in ("revision", "success", "no_case"):
            ablated = result("agent-no-replan", self.revision_tasks, "ablated")
            events = stop_events("ablated")
            if problem == "revision":
                events.append({"source": "trace_events", "payload": {"run_id": "ablated", "phase": "plan_revised"}})
            elif problem == "success":
                ablated["scores"]["tasks"][first]["strict_success"] = True
            else:
                ablated["tasks"][0]["case_id"] = None
            with (
                self.subTest(problem=problem),
                mock.patch.object(checks, "connect"),
                mock.patch.object(checks, "case_events", return_value=events),
            ):
                self.assertFalse(checks.evaluate_ablation(ablated, "dev", self.full)["checks"]["T-PLAN-06"]["passed"])

    def test_empty_partial_duplicate_unscored_and_unpaired_runs_are_not_evidence(self) -> None:
        first = next(iter(self.revision_tasks))
        change: dict[str, Any]
        for change in (
            {"tasks": []},
            {"tasks": self.ablated["tasks"][1:]},
            {"tasks": [*self.ablated["tasks"], self.ablated["tasks"][0]]},
            {"scores": {}},
            {"scores": {"tasks": {task: {"strict_success": "false"} for task in self.revision_tasks}}},
            {"run_id": "full"},
            {"build_id": "different-build"},
            {"world": {"master_seed": "other"}},
            {"case_wiring": "agent"},
            {"set": "other"},
            {"spend": {"stopped": "the next case could pass the ceiling"}},
            {
                "tasks": [
                    {**self.ablated["tasks"][0], "task_id": first, "invoice_sha256": "different"},
                    *self.ablated["tasks"][1:],
                ]
            },
        ):
            with (
                self.subTest(fields=list(change)),
                mock.patch.object(checks, "connect", side_effect=AssertionError),
                self.assertRaises(checks.CheckError),
            ):
                checks.evaluate_ablation({**self.ablated, **change}, "dev", self.full)
        with mock.patch.object(checks, "connect", side_effect=AssertionError), self.assertRaises(checks.CheckError):
            checks.evaluate_ablation(self.ablated, "dev", {**self.full, "tasks": self.full["tasks"][:19]})


class ScenarioEvidenceTest(unittest.TestCase):
    """Checks: T-PLAN-02"""

    def test_one_trace_cannot_count_three_times_or_for_three_different_tasks(self) -> None:
        invoices = checks.dev_inputs("dev")
        tasks = list(invoices)[:3]
        fixture = result("agent", {tasks[0]: invoices[tasks[0]]}, "first")
        mixed = [result("agent", {task: invoices[task]}, f"run-{i}") for i, task in enumerate(tasks)]
        for samples in ([fixture] * 3, [fixture], mixed):
            with mock.patch.object(checks, "connect", side_effect=AssertionError), self.assertRaises(checks.CheckError):
                checks.evaluate_scenario(samples)

    def test_each_run_is_read_from_its_own_database(self) -> None:
        invoices = checks.dev_inputs("dev")
        task = next(iter(invoices))
        runs = [result("agent", {task: invoices[task]}, f"run-{i}") for i in range(3)]
        for i, run in enumerate(runs):
            run["tasks"][0]["case_id"] = f"case-{i}"
        with mock.patch.object(checks, "connect", side_effect=AssertionError), self.assertRaises(checks.CheckError):
            checks.evaluate_scenario(runs, "dev", ["one", "two"])
        with (
            mock.patch.object(checks, "connect") as connect,
            mock.patch.object(checks, "case_events", return_value=[]),
            mock.patch.object(checks, "case_rows", return_value={"versions": [], "mismatches": []}),
        ):
            report = checks.evaluate_scenario(runs, "dev", ["one", "two", "three"])
        self.assertEqual([call.kwargs["database"] for call in connect.call_args_list], ["one", "two", "three"])
        self.assertFalse(report["checks"]["T-PLAN-02"]["passed"])


class FirstPlanEvidenceTest(unittest.TestCase):
    """Checks: T-PLAN-01"""

    def test_labelled_doubles_unknown_routes_and_redirects_cannot_be_live_evidence(self) -> None:
        cohort = checks.dev_inputs("dev")
        valid = result("agent", cohort, "fixture")
        origin = valid["planning_provider"]
        for mode in (
            None,
            "injected_services_or_adapter",
            "nondefault_provider_endpoint",
            "primary_unconfigured",
            "fault_injection",
        ):
            with (
                self.subTest(mode=mode),
                mock.patch.object(checks, "connect", side_effect=AssertionError),
                self.assertRaises(checks.CheckError),
            ):
                checks.evaluate_pass({**valid, "planning_provider": {**origin, "mode": mode}}, "dev")
        wrong = {"mode": "default_provider_sdk", "routes": {"primary": {"model": "not-the-pin"}}}
        with self.assertRaises(checks.CheckError):
            checks.require_run({**valid, "planning_provider": wrong}, "dev", "agent", cohort)

    def test_vendor_handoff_and_terms_arguments_must_match_in_order(self) -> None:
        actions: list[dict[str, Any]] = [
            {"kind": "find_purchase_order", "vendor_id": "vendor-a"},
            {"kind": "open_vendor_dispute", "vendor_id": "vendor-a", "topic": "bank_details"},
            {"kind": "fetch_terms", "vendor_id": "vendor-a", "needs": ["volume_tier"]},
            {"kind": "compute_payable", "invoice_id": "invoice-a"},
        ]
        steps = [{"index": i, "action": a} for i, a in enumerate(actions)]
        stored = {"versions": [{"version": 1, "frozen_through": 0, "plan": {"steps": steps}}]}
        created = {"source": "trace_events", "payload": {"phase": "plan_created", "plan_version": 1}}
        verified = {"source": "trace_events", "payload": {"phase": "case_verified", "plan_version": 1}}
        ops: list[dict[str, Any]] = []
        for i, action in enumerate(actions):
            arguments = {k: v for k, v in action.items() if k != "kind"}
            is_fetch = action["kind"] == "fetch_terms"
            if is_fetch:
                arguments["step_index"] = i
            ops.append(
                {
                    "source": "tool_calls",
                    "payload": {
                        "node": "retrieval" if is_fetch else "dispatch",
                        "tool": action["kind"],
                        "arguments": arguments,
                    },
                }
            )
        recheck = {"source": "tool_calls", "payload": {**ops[0]["payload"], "node": "check"}}
        self.assertEqual(checks.check_dispatch(stored, [created, ops[0], recheck, *ops[1:], verified]), (4, []))
        wrong_terms = {
            "source": "tool_calls",
            "payload": {
                **ops[2]["payload"],
                "arguments": {**ops[2]["payload"]["arguments"], "vendor_id": "other-vendor"},
            },
        }
        for bad in ([ops[0], *ops[2:]], [ops[0], *ops], [*ops[:2], wrong_terms, ops[3]], ops[:-1]):
            with self.subTest(operations=len(bad)):
                self.assertTrue(checks.check_dispatch(stored, [created, *bad, verified])[1])

    def test_started_but_unfinished_call_at_a_code_node_is_not_zero_model_use(self) -> None:
        """Checks: T-PLAN-07"""
        started = {"source": "trace_events", "payload": {"kind": "model_call_started", "node": "check"}}
        completed, problems = checks.check_model_calls([started], {"versions": []})
        self.assertFalse(completed)
        self.assertTrue(problems)

    def test_revision_without_a_decision_boundary_is_not_counted_before_decision(self) -> None:
        """Checks: T-PLAN-03"""
        events = [
            {"source": "trace_events", "occurred_at": i, "payload": {"phase": value}}
            for i, value in enumerate(("mismatch_recorded", "plan_revised"), start=1)
        ]
        self.assertEqual(checks.engaged({"requests": []}, events), (False, False))
        self.assertEqual(checks.engaged({"requests": [{"created_at": 3}]}, events), (True, True))

    def test_entry_must_name_the_actual_stored_mismatch_including_an_interrupted_entry(self) -> None:
        """Checks: T-PLAN-08"""
        row = {
            "mismatch_id": "row-1",
            "step_index": 1,
            "created_at": 1,
            "source": "ledger_state",
            "predicate": "purchase_order_open",
            "expected": True,
            "observed": False,
            "evidence_ids": ["e1"],
        }
        rows = {"mismatches": [row], "versions": [{"version": 2, "caused_by": "row-1"}]}
        marker: dict[str, Any] = {
            "id": "entry",
            "source": "guardrail_events",
            "occurred_at": 2,
            "payload": {
                "node": "replan",
                "rule": "the replan node runs only on a recorded mismatch",
                "action": "allowed",
                "field": "stored_mismatch_id",
                "step_index": 1,
                "detail": "row-1",
            },
        }
        child = {
            "id": "child",
            "source": "trace_events",
            "occurred_at": 3,
            "payload": {"node": "replan", "phase": "plan_revised", "plan_version": 2},
        }
        self.assertEqual(checks.replan_observations(rows, [marker, child]), (1, []))
        self.assertEqual(checks.replan_observations(rows, [marker]), (1, []))
        self.assertTrue(checks.replan_observations(rows, [child])[1])
        for update in (
            {"detail": "other-row"},
            {"field": "checkpoint_only_mismatch_id"},
            {"action": "parked"},
            {"step_index": 3},
        ):
            with self.subTest(update=update):
                bad = {**marker, "payload": {**marker["payload"], **update}}
                self.assertTrue(checks.replan_observations(rows, [bad, child])[1])
        wrong = {**rows, "versions": [{"version": 2, "caused_by": "different-row"}]}
        self.assertTrue(checks.replan_observations(wrong, [marker, child])[1])

    def test_a_partial_cohort_is_not_a_full_pass(self) -> None:
        with mock.patch.object(checks, "connect", side_effect=AssertionError), self.assertRaises(checks.CheckError):
            checks.evaluate_pass(result("agent", {}, "empty"), "dev")

    def test_omitted_model_arguments_do_not_match_extra_persisted_arguments(self) -> None:
        actions = [{"kind": "find_purchase_order", "vendor_id": "v1"}, {"kind": "compute_payable", "invoice_id": "i1"}]
        first = {
            "version": 1,
            "written_by": "planner",
            "model_call_id": "m1",
            "plan": {"steps": [{"index": i, "action": action, "expects": [{}]} for i, action in enumerate(actions)]},
        }
        for answer, same in ((actions, True), ([{"kind": "find_purchase_order"}, actions[1]], False)):
            reply = {"node": "draft", "outcome": "ok", "answer": {"steps": answer}}
            with mock.patch.object(checks, "model_answer", return_value=reply):
                self.assertEqual(not checks.check_first_plan(None, {"versions": [first]}), same)
