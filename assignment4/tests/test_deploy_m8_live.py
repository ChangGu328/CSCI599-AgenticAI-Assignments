"""The pure parts of the M8 live runner (deploy/m8_live.py): the conditions of T-MEM-01 and T-MEM-02 on crafted rows.
Nothing here runs Docker or calls a model; the evidence of both checks is the live run's own record (ADR 0040, item 5).

Checks: T-MEM-01, T-MEM-02
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import m8_live  # noqa: E402

FACT = "f-1"


def plan(*steps: tuple[str, dict[str, Any], list[str]], version: int = 1) -> dict[str, Any]:
    return {
        "version": version,
        "plan": {"steps": [{"action": {"kind": k, **a}, "memory_refs": r} for k, a, r in steps]},
    }


def trial() -> dict[str, Any]:
    """A trial that holds every condition."""
    containers = {name: f"{name}-1" for name in m8_live.SERVICES}
    with_memory = [
        plan(
            ("load_receipts", {"po_number": "PO-1"}, []),
            ("fetch_terms", {"vendor_id": "v", "needs": ["volume_tier", "unit_of_measure"]}, []),
            ("compute_payable", {"invoice_id": "c-2"}, [FACT]),
        )
    ]
    twin = [
        plan(
            ("load_receipts", {"po_number": "PO-1"}, []),
            ("fetch_terms", {"vendor_id": "v", "needs": ["volume_tier"]}, []),
            ("compute_payable", {"invoice_id": "c-t"}, []),
        ),
        plan(("open_vendor_dispute", {"topic": "unit_conversion"}, []), version=2),
    ]
    result = {"memory_refs": [FACT], "facts": [{"fact_id": FACT, "table": "memory.vendor_facts"}]}
    return {
        "before": {"containers": containers, "sessions": {"clerk": "a", "controller": "b"}, "volume": "v 1"},
        "after": {
            "containers": {name: f"{name}-2" for name in m8_live.SERVICES},
            "sessions": {"clerk": "c", "controller": "d"},
            "volume": "v 1",
        },
        "case_1": "c-1",
        "case_2": "c-2",
        "threads_1": ["t-1"],
        "threads_2": ["t-2"],
        "facts": [{"fact_id": FACT, "outcome": "approve", "paid": True}],
        "recalls": [{"payload": {"result": result}}],
        "plans": with_memory,
        "twin_plans": twin,
        "live_calls_2": 3,
        "live_calls_twin": 4,
    }


class DrillTests(unittest.TestCase):
    def failed(self, given: dict[str, Any]) -> list[str]:
        return [item["name"] for item in m8_live.drill_trial(given) if not item["pass"]]

    def test_a_sound_trial_passes_and_each_broken_one_fails_its_condition(self) -> None:
        self.assertEqual(self.failed(trial()), [])
        one_container = trial()
        one_container["after"]["containers"]["gate"] = "gate-1"
        fresh_volume = trial()
        fresh_volume["after"]["volume"] = "v 2"
        same_session = trial()
        same_session["after"]["sessions"]["clerk"] = "a"
        only_the_reference = trial()
        only_the_reference["plans"] = copy.deepcopy(only_the_reference["twin_plans"])
        only_the_reference["plans"][0]["plan"]["steps"][2]["memory_refs"] = [FACT]
        for expected, broken in (
            ("container ids", one_container),
            ("container ids", fresh_volume),
            ("container ids", same_session),
            ("another case", {**trial(), "threads_2": ["t-1"]}),
            ("another case", {**trial(), "case_2": "c-1"}),
            ("one trusted fact", {**trial(), "facts": []}),
            ("one trusted fact", {**trial(), "facts": [{"fact_id": FACT, "outcome": "approve", "paid": False}]}),
            (
                "names the session-1 fact",
                {**trial(), "facts": [{"fact_id": "f-2", "outcome": "approve", "paid": True}]},
            ),
            ("recall event", {**trial(), "recalls": []}),
            ("beyond the fact reference", only_the_reference),
            ("beyond the fact reference", {**trial(), "twin_plans": []}),
            ("live model calls", {**trial(), "live_calls_2": 0}),
        ):
            with self.subTest(expected=expected):
                found = self.failed(broken)
                self.assertTrue(any(expected in name for name in found), found)

    def test_the_shape_leaves_out_the_cases_own_ids_and_the_references(self) -> None:
        one = [plan(("compute_payable", {"invoice_id": "a"}, [FACT]))]
        two = [plan(("compute_payable", {"invoice_id": "b"}, []))]
        self.assertEqual(m8_live.plan_shape(one), m8_live.plan_shape(two))
        self.assertEqual(m8_live.named_facts(one), [FACT])


def arm(mode: str, passed: int) -> dict[str, Any]:
    sequences = [
        {"sequence_id": f"dev-s{n:02d}", "recall_checks": {"session_2_plan_names_a_memory_fact": mode == "memory"}}
        for n in range(1, 31)
    ]
    empty = {"passed": 0, "of": 30}
    return {
        "stack": {"build_id": "b", "memory": m8_live.MEMORY_STATE[mode]},
        "harness_exit": 0,
        "cost_usd": "0.1",
        "ceiling_usd": "2.00",
        "harness": {
            "session_1": {"tasks": [{}] * 30},
            "session_2": {"tasks": [{}] * 30},
            "run_id": f"run-{mode}",
            "world": {"master_seed": "1"},
            "scores": {
                "sequences": sequences,
                "session_2_strict_success": {"passed": passed, "of": 30},
                "session_1_strict_success": empty,
                "session_2_strict_success_s_pos": empty,
                "recall_checks_passed": empty,
                "cases_not_final": [],
                "not_evaluable": [],
            },
        },
    }


class EvaluationTests(unittest.TestCase):
    def passes(self, memory: dict[str, Any], ablation: dict[str, Any]) -> bool:
        return bool(m8_live.t_mem_02(memory, ablation)["pass"])

    def test_the_report_passes_only_on_two_comparable_complete_arms_with_a_difference(self) -> None:
        self.assertTrue(self.passes(arm("memory", 20), arm("ablation", 9)))
        self.assertFalse(self.passes(arm("memory", 9), arm("ablation", 9)))
        for path, value in (
            (("stack", "build_id"), "other"),
            (("stack", "memory"), "on"),
            (("harness_exit",), 3),
            (("cost_usd",), "2.01"),
            (("harness", "session_1", "tasks"), [{}] * 29),
            (("harness", "world"), None),
            (("harness", "scores", "cases_not_final"), ["c"]),
            (("harness", "scores", "not_evaluable"), ["dev-s01"]),
            (("harness", "run_id"), "run-memory"),
        ):
            broken = arm("ablation", 9)
            at: Any = broken
            for key in path[:-1]:
                at = at[key]
            at[path[-1]] = value
            with self.subTest(path=path):
                self.assertFalse(self.passes(arm("memory", 20), broken))
        named = arm("ablation", 9)
        named["harness"]["scores"]["sequences"][0]["recall_checks"]["session_2_plan_names_a_memory_fact"] = True
        self.assertFalse(self.passes(arm("memory", 20), named))


class RowsDouble:
    """TEST DOUBLE of Live.rows: answers each query from canned rows by a fragment of its SQL and keeps the calls."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, list[Any]]] = []

    def rows(self, sql: str, params: Any = ()) -> list[dict[str, Any]]:
        self.calls.append((sql, list(params)))
        for fragment, found in self.answers.items():
            if fragment in sql:
                return found
        return [{"n": 0}]


class TraceExportTests(unittest.TestCase):
    def test_a_case_keeps_its_trace_tables_its_frames_and_the_vendor_events_of_its_tasks(self) -> None:
        live = RowsDouble(
            {
                "a2a_frames": [{"task_id": "t-2"}, {"task_id": "t-1"}, {"task_id": None}],
                "vendor_agent_events": [{"kind": "model_call"}],
                "UNION ALL": [{"trace_table": "telemetry.trace_events", "id": "e-1"}],
            }
        )
        found = m8_live.case_trace(live, "c-1", "run-1")  # type: ignore[arg-type]
        self.assertEqual(found["trace"], [{"trace_table": "telemetry.trace_events", "id": "e-1"}])
        self.assertEqual(found["vendor_agent_events"], [{"kind": "model_call"}])
        union = next(sql for sql, _ in live.calls if "UNION ALL" in sql)
        for table in ("model_calls", "tool_calls", "guardrail_events", "trace_events"):
            self.assertIn(f"telemetry.{table}", union)
        self.assertEqual(next(params for sql, params in live.calls if "UNION ALL" in sql), ["c-1", "run-1"] * 4)
        self.assertEqual(next(params for sql, params in live.calls if "vendor_agent_events" in sql), [["t-1", "t-2"]])

    def test_the_rows_of_a_case_say_what_desk_took_from_each_vendor_reply(self) -> None:
        reply = {"topic": "unit_conversion", "accepted": False, "reason": "the vendor's reply reads as unclear"}
        live = RowsDouble({"cases.vendor_evidence": [reply], "checkpoint.checkpoints": [], "count(*)": [{"n": 1}]})
        found = m8_live.case_rows(live, "c-1")  # type: ignore[arg-type]
        self.assertEqual(found["vendor_evidence"], [reply])


if __name__ == "__main__":
    unittest.main()
