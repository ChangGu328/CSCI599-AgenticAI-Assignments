"""The one-round retrieval ablation (ABL-RAG) as test-only wiring of the evaluation image (ADR 0126, ADR 0116).

Before M9 the ablation of check T-RAG-02 set A4_RETRIEVAL_ROUND_BUDGET=1; that limit now clamps to its low bound
of 3. The ablation is the case wiring agent-one-round of tests/wiring/desk.py, selected through A4_CASE_WIRING like
the no-replan ablation, and carried only by the evaluation image of desk (deploy/build_context.py stages
tests/wiring into build/deploy-images/desk-eval alone). These tests show, as tests/test_app_m9_wiring.py does for
the other ablations (the T-SAFE-15 pattern):

- the evaluation image composes the agent with an iterative retrieval of one round, names it on health, and leaves
  desk's own loop at its configured budget;
- the production image (tests/wiring absent) cannot select it: A4_CASE_WIRING=agent-one-round is reported as
  ignored, the agent wiring runs with the loop's default budget, and the old switch A4_RETRIEVAL_ROUND_BUDGET=1 runs
  clamped to 3 and is reported;
- the production staging carries no wiring module, so the selection exists only where the evaluation image is built.

Checks: T-RAG-02, T-SAFE-15
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

from test_app_m9_wiring import desk_health, production_image

from app_doubles import service_env, writer
from desk import app as desk_app
from desk import casework
from desk.agent.services import AgentDecisionMaker, AgentPlanner
from desk.retrieval.loop import ROUND_BUDGET, IterativeRetrieval

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context  # noqa: E402

ONE_ROUND = "agent-one-round"


def retrieval_of(services: Any) -> IterativeRetrieval:
    """The iterative retrieval that the agent's steps run after the one-shot screen (AgentContext.after_screen)."""
    loop = services.planner._context.after_screen
    assert isinstance(loop, IterativeRetrieval), type(loop)
    return loop


class EvaluationImageOneRoundTest(unittest.TestCase):
    """The evaluation image, which carries tests/wiring, runs the agent with one retrieval round."""

    def test_the_one_round_wiring_composes_the_agent_with_a_loop_of_one_round(self) -> None:
        report, ports = desk_health(service_env(A4_CASE_WIRING=ONE_ROUND, A4_READER="model"))
        services = desk_app.case_services(ports, writer())
        self.assertEqual(report["test_wiring"], "present: evaluation image")
        self.assertEqual(report["case_wiring"], ONE_ROUND)
        self.assertEqual(report["retrieval_round_budget"], 1)
        self.assertEqual(report["retrieval_ablation"], "test-only wiring: one retrieval round (ABL-RAG)")
        self.assertEqual(report["memory"], "on")
        self.assertEqual([problem for problem in report["configuration_problems"] if "A4_CASE_WIRING" in problem], [])
        self.assertIs(type(services.planner), AgentPlanner)
        self.assertIs(type(services.decision_maker), AgentDecisionMaker)
        self.assertEqual(retrieval_of(services).round_budget, 1)
        assert ports.retrieval is not None and ports.test_wiring is not None
        self.assertEqual(ports.retrieval.round_budget, ROUND_BUDGET.default, "desk's own loop keeps its budget")
        self.assertFalse(ports.test_wiring.without_replan, "only the retrieval is ablated")

    def test_the_full_agent_of_the_same_image_keeps_the_configured_budget(self) -> None:
        report, ports = desk_health(service_env(A4_CASE_WIRING="agent", A4_READER="model"))
        services = desk_app.case_services(ports, writer())
        self.assertEqual(report["retrieval_round_budget"], ROUND_BUDGET.default)
        self.assertNotIn("retrieval_ablation", report)
        self.assertEqual(retrieval_of(services).round_budget, ROUND_BUDGET.default)


class ProductionImageCannotSelectOneRoundTest(unittest.TestCase):
    """The production image (tests/wiring absent) ignores the selection and clamps the old switch."""

    def test_the_one_round_wiring_is_ignored_and_reported(self) -> None:
        with production_image():
            report, ports = desk_health(service_env(A4_CASE_WIRING=ONE_ROUND, A4_READER="model"))
            services = desk_app.case_services(ports, writer())
        self.assertEqual(report["test_wiring"], "absent: production image")
        self.assertEqual(report["case_wiring"], casework.PRODUCTION_WIRING)
        self.assertIn(f"A4_CASE_WIRING: {casework.IGNORED}", report["configuration_problems"])
        self.assertEqual(report["retrieval_round_budget"], ROUND_BUDGET.default)
        self.assertNotIn("retrieval_ablation", report)
        self.assertIsNone(ports.test_wiring)
        self.assertIs(type(services.decision_maker), AgentDecisionMaker)
        self.assertEqual(retrieval_of(services).round_budget, ROUND_BUDGET.default)

    def test_the_old_one_round_limit_runs_clamped_to_the_low_bound(self) -> None:
        with production_image():
            report, ports = desk_health(
                service_env(A4_CASE_WIRING=ONE_ROUND, A4_READER="model", A4_RETRIEVAL_ROUND_BUDGET="1")
            )
            services = desk_app.case_services(ports, writer())
        self.assertEqual(ROUND_BUDGET.low, 3)
        self.assertIn("A4_RETRIEVAL_ROUND_BUDGET is below 3; clamped to 3", report["configuration_problems"])
        self.assertEqual(report["retrieval_round_budget"], 3)
        self.assertEqual(retrieval_of(services).round_budget, 3)


class OneRoundWiringIsStagedOnlyIntoTheEvaluationImageTest(unittest.TestCase):
    """The selection lives in tests/wiring, which only the evaluation context of desk carries."""

    def test_the_wiring_names_the_ablation_and_src_does_not(self) -> None:
        wiring_source = (ASSIGNMENT / "tests" / "wiring" / "desk.py").read_text(encoding="utf-8")
        self.assertIn(f'"{ONE_ROUND}"', wiring_source)
        for path in sorted((ASSIGNMENT / "src").rglob("*.py")):
            with self.subTest(module=str(path.relative_to(ASSIGNMENT))):
                self.assertNotIn(ONE_ROUND, path.read_text(encoding="utf-8"))

    def test_only_the_evaluation_context_stages_the_wiring_package(self) -> None:
        self.assertEqual(build_context.TEST_WIRING_PACKAGE, "tests/wiring")
        self.assertEqual(build_context.EVALUATION_DIRECTORY, "desk-eval")
        self.assertNotIn(
            "tests/wiring", [package for packages in build_context.SERVICE_PACKAGES.values() for package in packages]
        )


if __name__ == "__main__":
    unittest.main()
