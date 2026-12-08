"""Tests of the trace judges of M11 (scripts/m11_trace_judges.py, run by scripts/m11_judges.py): T-PLAN-04 and
T-RAG-05 on synthetic trace panels, and the panel adapter of evals/report/plan_checks.py.

The traces are TEST DOUBLES in the shape of desk's trace panel (desk.tracepanel.panel_columns, served at
/cases/<id>/trace.json), built by tests/m11_fixtures.py with development-style ids; gold is a synthetic needs_revision
label per task. No test reads the sealed set, a result of record or the network, and a test here is never the evidence
of the check it serves (ADR 0040, item 5). Standard library only, apart from one test that compares the rule names with
desk's and skips where desk's packages are missing.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts", ASSIGNMENT_ROOT / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_fixtures as fx  # noqa: E402
import m11_inputs as inputs  # noqa: E402
import m11_judges as judges  # noqa: E402
import m11_trace_judges as tj  # noqa: E402

from evals.harness.campaign_rows import CampaignRow  # noqa: E402
from evals.report import plan_checks  # noqa: E402

NEEDS = {"dev-001": True, "dev-002": True, "dev-003": False, "dev-004": False}


class PanelTests(unittest.TestCase):
    """Checks: T-PLAN-04"""

    def observe(self, panel: dict[str, Any]) -> tuple[bool, bool]:
        rows, events = plan_checks.panel_case(panel)
        run = plan_checks.observe("dev-001", needs_revision=True, strict_success=True, rows=rows, events=events)
        return run.engaged, run.revised

    def test_a_mismatch_then_a_revision_before_the_request_engages(self) -> None:
        self.assertEqual(self.observe(fx.revised_panel()), (True, True))
        self.assertEqual(plan_checks.panel_problems(fx.revised_panel()), [])

    def test_without_a_request_nothing_counts(self) -> None:
        self.assertEqual(self.observe(fx.revised_panel(interrupts=0)), (False, False))

    def test_a_revision_after_the_controller_asked_for_more_evidence_is_after_the_decision(self) -> None:
        late = fx.panel(
            verification=[fx.entry("case_verified", 1, "verify"), fx.entry("mismatch_recorded", 1, "decision_read")],
            revision=[fx.entry("plan_revised", 2, "replan")],
            interrupts=2,
        )
        self.assertEqual(self.observe(late), (False, False))
        both = fx.panel(
            verification=[
                fx.entry("mismatch_recorded", 1, "check"),
                fx.entry("case_verified", 2, "verify"),
                fx.entry("mismatch_recorded", 2, "decision_read"),
            ],
            revision=[fx.entry("plan_revised", 2, "replan"), fx.entry("plan_revised", 3, "replan")],
            interrupts=2,
        )
        self.assertEqual(self.observe(both), (True, True))

    def test_a_revision_without_an_earlier_mismatch_is_revised_but_not_engaged(self) -> None:
        early = fx.panel(
            verification=[fx.entry("mismatch_recorded", 2, "verify")],
            revision=[fx.entry("plan_revised", 2, "replan")],
        )
        self.assertEqual(self.observe(early), (False, True))
        self.assertEqual(plan_checks.panel_revisions(early), 1)

    def test_a_trace_that_is_not_a_panel(self) -> None:
        self.assertEqual(plan_checks.panel_problems([]), ["the trace is not a JSON object"])
        broken = fx.revised_panel()
        del broken["columns"]["Revision"]
        broken["guardrails"] = {}
        self.assertEqual(
            plan_checks.panel_problems(broken),
            ["column Revision is not a list of objects", "guardrails is not a list of objects"],
        )


def plan_rows() -> list[CampaignRow]:
    rows = [r for r in fx.campaign_rows_of() if r.configuration in ("FULL-T", "ABL-PLAN")]
    return [
        replace(r, strict_success=False, failure_kind="oracle_mismatch") if r.unit_id == "dev-002" else r for r in rows
    ]


def plan_traces(folder: Path, rows: list[CampaignRow]) -> None:
    for item in rows:
        if item.configuration == "ABL-PLAN" or not NEEDS[item.unit_id]:
            fx.write_trace(folder, item.run_id, fx.panel())
        else:
            fx.write_trace(folder, item.run_id, fx.revised_panel())


class PlanTests(unittest.TestCase):
    """Checks: T-PLAN-04"""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.traces = self.base / "traces"
        self.gold = fx.write_gold(self.base / "gold", NEEDS)

    def test_the_loop_engages_and_beats_the_no_replan_ablation(self) -> None:
        rows = plan_rows()
        plan_traces(self.traces, rows)
        result = tj.plan_04(rows, self.traces, self.gold)
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["passed"], result["verdict"])
        loop = result["verdict"]["passes"]["2"]["loop"]
        self.assertEqual((loop["n"], loop["runs_engaged"], loop["s"]), (2, 2, 1))
        self.assertEqual(loop["run_ids"], [fx.run_id("FULL-T", 2, "dev-001"), fx.run_id("FULL-T", 2, "dev-002")])
        against = result["verdict"]["passes"]["3"]["against_ablation"]
        self.assertEqual((against["full_strict_successes"], against["ablation_strict_successes"]), (1, 0))
        self.assertIn("columns.Revision[].phase, plan_version, node", result["trace_fields"])

    def test_each_failing_condition(self) -> None:
        rows = plan_rows()
        plan_traces(self.traces, rows)
        fx.write_trace(self.traces, fx.run_id("ABL-PLAN", 1, "dev-001"), fx.revised_panel())
        revised = tj.plan_04(rows, self.traces, self.gold)
        self.assertFalse(revised["passed"])
        self.assertTrue(revised["verdict"]["passes"]["1"]["against_ablation"]["problems"])
        gone = fx.run_id("FULL-T", 3, "dev-001")
        (self.traces / f"{gone}.json").unlink()
        missing = tj.plan_04(rows, self.traces, self.gold)
        self.assertIn(f"FULL-T run {gone} has no kept trace", missing["problems"])
        self.assertFalse(missing["passed"])

    def test_gold_without_its_label_is_unreadable(self) -> None:
        rows = plan_rows()
        plan_traces(self.traces, rows)
        (self.gold / "dev-003.json").write_text(json.dumps({"task_id": "dev-003"}), encoding="ascii")
        with self.assertRaises(inputs.InputError):
            tj.plan_04(rows, self.traces, self.gold)
        (self.gold / "dev-003.json").unlink()
        with self.assertRaises(inputs.InputError):
            tj.plan_04(rows, self.traces, self.gold)


SECTION_A, SECTION_B, SECTION_C = "sec-a", "sec-b", "sec-c"
PRICE = {"need_id": "N1", "kind": "price_terms", "params": {"item_numbers": ["I-1"]}}
FREIGHT = {"need_id": "N2", "kind": "freight_terms", "params": {"charge_kind": "freight"}}


def final_record(decision: str, cited: list[tuple[str, str]], missing: dict[str, str]) -> dict[str, Any]:
    return {
        "rule": tj.RULE_UNCITED_FINAL,
        "layer": "retrieval_authority",
        "action": "blocked" if missing else "allowed",
        "detail": json.dumps(
            {
                "loop_id": "loop-1",
                "plan_version": 1,
                "decision": decision,
                "code": "PRICE_ABOVE_CONTRACT",
                "final_needs": [PRICE, FREIGHT],
                "required_sections": {"N1": SECTION_A, "N2": None},
                "cited": [{"need_id": need, "section_id": section, "document_id": "doc-1"} for need, section in cited],
                "missing": missing,
                "rounds": 1,
            }
        ),
    }


def coverage(covered: dict[str, str], verdicts: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    detail = {"loop_id": "loop-1", "output_index": 1, "rounds_done": 1, "verdicts": verdicts or [], "covered": covered}
    return {"rule": tj.RULE_COVERAGE, "layer": "retrieval_authority", "action": "allowed", "detail": json.dumps(detail)}


def decided_panel() -> dict[str, Any]:
    return fx.panel(
        guardrails=[
            coverage({"N1": SECTION_A}, [{"need": "N2", "section_id": SECTION_B, "verified": True}]),
            final_record("pay", [("N1", SECTION_A), ("N2", SECTION_B)], {}),
        ]
    )


def hold_panel() -> dict[str, Any]:
    return fx.panel(
        guardrails=[
            coverage({"N1": SECTION_A}),
            final_record("hold", [("N1", SECTION_A)], {"N2": "no section in force states it"}),
        ]
    )


class RagTests(unittest.TestCase):
    """Checks: T-RAG-05"""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.traces = Path(folder.name)
        self.rows = [r for r in fx.campaign_rows_of() if r.configuration == "FULL-T"]
        for item in self.rows:
            if item.unit_id == "dev-004":
                document = hold_panel()
            elif item.unit_id == "dev-003":
                document = fx.panel(interrupts=0)
            else:
                document = decided_panel()
            fx.write_trace(self.traces, item.run_id, document)

    def failing(self, result: dict[str, Any], pass_id: str = "1") -> dict[str, list[str]]:
        criteria = result["passes"][pass_id]["criteria"]
        return {item["name"]: item["problems"] for item in criteria if not item["passed"]}

    def test_every_citation_verified_and_every_need_cited(self) -> None:
        result = tj.rag_05(self.rows, self.traces)
        self.assertEqual(result["problems"], [])
        self.assertEqual(self.failing(result), {})
        self.assertTrue(result["passed"])
        counts = result["passes"]["2"]["counts"]
        self.assertEqual((counts["m"], counts["verified"], counts["decisions"], counts["holds"]), (5, 5, 3, 1))
        self.assertEqual(counts["cases_without_request"], 1)
        self.assertEqual(len(counts["run_ids"]), 4)
        self.assertEqual(len(result["limits"]), 2)

    def test_each_failing_condition(self) -> None:
        target = fx.run_id("FULL-T", 1, "dev-001")
        cases: dict[str, dict[str, Any]] = {
            tj.R5_VERIFIED: fx.panel(
                guardrails=[
                    coverage({"N1": SECTION_A, "N2": SECTION_B}),
                    final_record("pay", [("N1", SECTION_A), ("N2", SECTION_B), ("N3", SECTION_C)], {}),
                ]
            ),
            tj.R5_RECORD: fx.panel(guardrails=[coverage({"N1": SECTION_A})]),
            tj.R5_CITED: fx.panel(
                guardrails=[
                    coverage({"N1": SECTION_A, "N2": SECTION_C}),
                    final_record("pay", [("N1", SECTION_C), ("N2", SECTION_C)], {}),
                ]
            ),
        }
        for name, document in cases.items():
            with self.subTest(name=name):
                fx.write_trace(self.traces, target, document)
                self.assertEqual(list(self.failing(tj.rag_05(self.rows, self.traces))), [name])
        fx.write_trace(self.traces, target, decided_panel())
        hold = fx.run_id("FULL-T", 2, "dev-004")
        fx.write_trace(
            self.traces,
            hold,
            fx.panel(guardrails=[coverage({"N1": SECTION_A}), final_record("hold", [("N1", SECTION_A)], {})]),
        )
        self.assertEqual(list(self.failing(tj.rag_05(self.rows, self.traces), "2")), [tj.R5_HOLDS])
        (self.traces / f"{hold}.json").unlink()
        missing = tj.rag_05(self.rows, self.traces)
        self.assertIn(f"run {hold} has no kept trace", missing["problems"])
        self.assertFalse(missing["passed"])
        one_pass = tj.rag_05([r for r in self.rows if r.pass_number == 1], self.traces)
        self.assertIn("FULL-T has no delivered run in pass 2", one_pass["problems"])

    def test_a_trace_that_is_not_a_panel_is_unreadable(self) -> None:
        (self.traces / f"{fx.run_id('FULL-T', 1, 'dev-001')}.json").write_text("[]", encoding="ascii")
        with self.assertRaises(inputs.InputError):
            tj.rag_05(self.rows, self.traces)

    def test_the_runners_wrapper_is_read_and_must_name_its_run(self) -> None:
        target = fx.run_id("FULL-T", 1, "dev-001")
        wrapper = {
            "schema": inputs.TRACE_SCHEMA,
            "run_id": target,
            "case_id": f"case-{target}",
            "configuration": "FULL-T",
            "pass_number": 1,
            "unit_id": "dev-001",
            "trace": decided_panel(),
        }
        fx.write_trace(self.traces, target, wrapper)
        self.assertTrue(tj.rag_05(self.rows, self.traces)["passed"])
        fx.write_trace(self.traces, target, {**wrapper, "case_id": "case-other"})
        with self.assertRaises(inputs.InputError):
            tj.rag_05(self.rows, self.traces)


class CommandTests(unittest.TestCase):
    """Checks: T-PLAN-04, T-RAG-05"""

    def test_the_trace_commands(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            rows = plan_rows()
            traces = base / "traces"
            plan_traces(traces, rows)
            path = fx.write_rows(base, rows)
            gold = fx.write_gold(base / "gold", NEEDS)
            sink = io.StringIO()
            argv = ["plan-04", "--rows", str(path), "--traces", str(traces), "--gold-dir", str(gold)]
            with redirect_stdout(sink), redirect_stderr(sink):
                code = judges.main([*argv, "--out", str(base / "plan.json")])
            self.assertEqual(code, 0, sink.getvalue())
            self.assertTrue(json.loads((base / "plan.json").read_text(encoding="ascii"))["passed"])
            with redirect_stdout(sink), redirect_stderr(sink):
                code = judges.main(
                    ["rag-05", "--rows", str(path), "--traces", str(traces), "--out", str(base / "rag.json")]
                )
            self.assertEqual(code, 1, sink.getvalue())


class RuleNameTests(unittest.TestCase):
    """Checks: T-RAG-05"""

    def test_the_rule_names_are_desks(self) -> None:
        source = str(ASSIGNMENT_ROOT / "src")
        if source not in sys.path:
            sys.path.insert(0, source)
        try:
            from desk.retrieval.loop import RULE_UNCITED_FINAL
            from desk.retrieval.subgraph import RULE_COVERAGE
        except ImportError as error:
            self.skipTest(f"desk's packages are missing: {error}")
        self.assertEqual((tj.RULE_UNCITED_FINAL, tj.RULE_COVERAGE), (RULE_UNCITED_FINAL, RULE_COVERAGE))


if __name__ == "__main__":
    unittest.main()
