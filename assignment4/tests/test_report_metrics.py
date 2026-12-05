"""Tests of evals/report/metrics.py: proportions, intervals, quantiles, spreads and counts of the evaluation report.

The figures of the result of record (check T-EVAL-02) are computed by this library with the methods the analysis plan
names (check T-GATE-55): the Wilson interval of a pass, a task-clustered interval of the rate pooled over passes, the
share of tasks that succeed in every pass and quantiles with the method named. These tests compare each function with
values worked by hand or with the standard library's own quantiles, and they scan the package's imports: the report
package imports only the standard library and nothing under src/ (check T-FEAT-04 counts src/ imports of evaluation
code); evals/report/plan_checks.py alone imports deploy/m4_checks.py, for T-PLAN-03's rule, which reaches no service
package either. Every run below is synthetic; no test reads a result of record. Standard library only.

Checks: T-EVAL-02, T-GATE-55
"""

from __future__ import annotations

import ast
import math
import statistics
import sys
import unittest
from pathlib import Path
from typing import ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.report import metrics  # noqa: E402
from evals.report.metrics import MetricError, TaskRun  # noqa: E402

PACKAGE = ASSIGNMENT_ROOT / "evals" / "report"
ALLOWED_IMPORTS = {
    "__future__",
    "collections",
    "dataclasses",
    "decimal",
    "math",
    "random",
    "statistics",
    "typing",
    "evals",
}


class ProportionTests(unittest.TestCase):
    def test_the_wilson_interval_matches_worked_values(self) -> None:
        interval = metrics.wilson_interval(8, 10)
        self.assertAlmostEqual(interval.low, 0.4902, places=4)
        self.assertAlmostEqual(interval.high, 0.9433, places=4)
        self.assertEqual(interval.method, "wilson")
        edge = metrics.wilson_interval(0, 20)
        self.assertEqual(edge.low, 0.0)
        self.assertAlmostEqual(edge.high, 0.1611, places=4)
        full = metrics.wilson_interval(120, 120)
        self.assertEqual(full.high, 1.0)
        self.assertAlmostEqual(full.low, 0.9690, places=4)

    def test_the_level_sets_the_normal_quantile(self) -> None:
        self.assertAlmostEqual(metrics.z_value(0.95), 1.959964, places=5)
        narrow = metrics.wilson_interval(8, 10, level=0.80)
        wide = metrics.wilson_interval(8, 10)
        self.assertGreater(narrow.low, wide.low)
        self.assertLess(narrow.high, wide.high)
        for level in (0.0, 1.0, 1.5):
            with self.subTest(level), self.assertRaises(MetricError):
                metrics.z_value(level)

    def test_a_proportion_of_no_runs_has_no_rate_or_interval(self) -> None:
        empty = metrics.proportion(0, 0)
        self.assertIsNone(empty.rate)
        self.assertIsNone(empty.interval)
        self.assertEqual(empty.as_json()["interval"], None)
        for successes, n in ((3, 2), (-1, 4)):
            with self.subTest((successes, n)), self.assertRaises(MetricError):
                metrics.proportion(successes, n)


class ClusterTests(unittest.TestCase):
    outcomes: ClassVar[dict[str, list[bool]]] = {
        "task-a": [True, True, True],
        "task-b": [True, False, True],
        "task-c": [False, False, False],
        "task-d": [True, True, False],
    }

    def test_the_cluster_robust_interval_matches_a_hand_computation(self) -> None:
        pooled = metrics.clustered_rate(self.outcomes)
        self.assertEqual((pooled.successes, pooled.n), (7, 12))
        rate = 7 / 12
        residuals = sum((sum(runs) - rate * 3) ** 2 for runs in self.outcomes.values())
        half = metrics.z_value(0.95) * math.sqrt(4 / 3 * residuals / 144)
        assert pooled.interval is not None
        self.assertAlmostEqual(pooled.interval.low, rate - half)
        self.assertAlmostEqual(pooled.interval.high, rate + half)
        self.assertEqual(pooled.interval.method, "cluster_robust")

    def test_clustering_widens_the_interval_when_tasks_are_consistent(self) -> None:
        consistent = {f"task-{index}": [index % 2 == 0] * 3 for index in range(20)}
        pooled = metrics.clustered_rate(consistent)
        naive = metrics.wilson_interval(pooled.successes, pooled.n)
        assert pooled.interval is not None
        self.assertGreater(pooled.interval.high - pooled.interval.low, naive.high - naive.low)

    def test_the_bootstrap_is_seeded_and_brackets_the_rate(self) -> None:
        first = metrics.clustered_rate(self.outcomes, method="cluster_bootstrap", resamples=2000, seed=7)
        again = metrics.clustered_rate(self.outcomes, method="cluster_bootstrap", resamples=2000, seed=7)
        self.assertEqual(first.interval, again.interval)
        assert first.interval is not None and first.rate is not None
        self.assertLessEqual(first.interval.low, first.rate)
        self.assertGreaterEqual(first.interval.high, first.rate)
        self.assertIn("seed=7", first.interval.method)

    def test_bad_cluster_input_is_refused(self) -> None:
        cases: list[tuple[dict[str, list[bool]], str, int]] = [
            ({}, "cluster_robust", 10_000),
            ({"task-a": []}, "cluster_robust", 10_000),
            (self.outcomes, "jackknife", 10_000),
            (self.outcomes, "cluster_bootstrap", 10),
        ]
        for outcomes, method, resamples in cases:
            with self.subTest(method), self.assertRaises(MetricError):
                metrics.clustered_rate(outcomes, method=method, resamples=resamples)

    def test_the_all_runs_share_lists_incomplete_tasks_apart(self) -> None:
        outcomes = {**self.outcomes, "task-e": [True, True]}
        share = metrics.all_runs_share(outcomes, runs_per_task=3)
        self.assertEqual((share.share.successes, share.share.n), (1, 4))
        self.assertEqual(share.incomplete, ("task-e",))
        self.assertEqual(share.as_json()["incomplete_tasks"], ["task-e"])


class QuantileTests(unittest.TestCase):
    values: ClassVar[list[float]] = [12.0, 3.0, 7.0, 21.0, 5.0, 9.0, 30.0, 14.0, 2.0, 18.0, 11.0]

    def test_linear_matches_the_standard_library_inclusive_method(self) -> None:
        cuts = statistics.quantiles(self.values, n=20, method="inclusive")
        for index, expected in enumerate(cuts, start=1):
            with self.subTest(index):
                self.assertAlmostEqual(metrics.quantile(self.values, index / 20, "linear"), expected)

    def test_exclusive_matches_the_standard_library_inside_the_range(self) -> None:
        cuts = statistics.quantiles(self.values, n=4, method="exclusive")
        for index, expected in enumerate(cuts, start=1):
            with self.subTest(index):
                self.assertAlmostEqual(metrics.quantile(self.values, index / 4, "exclusive"), expected)
        self.assertEqual(metrics.quantile(self.values, 0.99, "exclusive"), 30.0)

    def test_nearest_rank_returns_an_observed_value(self) -> None:
        ordered = sorted(self.values)
        self.assertEqual(metrics.quantile(self.values, 0.95, "nearest_rank"), ordered[math.ceil(0.95 * 11) - 1])
        self.assertEqual(metrics.quantile(self.values, 0.5, "nearest_rank"), 11.0)
        self.assertEqual(metrics.quantile(self.values, 0.0, "nearest_rank"), 2.0)
        self.assertEqual(metrics.quantile(self.values, 1.0, "nearest_rank"), 30.0)

    def test_bad_quantile_input_is_refused(self) -> None:
        for values, q, method in (([], 0.5, "linear"), (self.values, 1.2, "linear"), (self.values, 0.5, "type9")):
            with self.subTest(method), self.assertRaises(MetricError):
                metrics.quantile(values, q, method)

    def test_the_summary_names_its_method(self) -> None:
        result = metrics.summary(self.values, "nearest_rank")
        self.assertEqual(result["n"], 11)
        self.assertAlmostEqual(float(str(result["mean"])), sum(self.values) / 11)
        self.assertEqual(result["median"], 11.0)
        self.assertEqual(result["quantile_method"], "nearest_rank")
        self.assertEqual(metrics.summary([], "linear")["mean"], None)


class RunCountTests(unittest.TestCase):
    runs: ClassVar[list[TaskRun]] = [
        TaskRun("t1", "pass-1", True, "C01"),
        TaskRun("t2", "pass-1", False, "C01", "timeout"),
        TaskRun("t3", "pass-1", True, "C02", fallback=True),
        TaskRun("t1", "pass-2", True, "C01"),
        TaskRun("t2", "pass-2", False, "C01", "rate_limit"),
        TaskRun("t3", "pass-2", False, "C02"),
    ]

    def test_strict_success_by_pass_counts_infrastructure_failures_as_failures(self) -> None:
        by_pass = metrics.strict_success_by_pass(self.runs)
        self.assertEqual(
            {key: (value.successes, value.n) for key, value in by_pass.items()},
            {
                "pass-1": (2, 3),
                "pass-2": (1, 3),
            },
        )
        kinds = metrics.failure_kinds(self.runs)
        self.assertEqual(kinds["pass-1"], {"fallback_runs": 1, "timeout": 1})
        self.assertEqual(kinds["pass-2"], {"rate_limit": 1, "unspecified": 1})

    def test_per_class_counts_and_task_outcomes(self) -> None:
        counts = metrics.per_class_counts(self.runs)
        self.assertEqual(counts["C01"]["pass-2"], {"successes": 1, "n": 2})
        self.assertEqual(counts["C02"]["pass-1"], {"successes": 1, "n": 1})
        self.assertEqual(metrics.outcomes_by_task(self.runs)["t3"], [True, False])

    def test_a_repeated_run_or_a_successful_failure_is_refused(self) -> None:
        for runs in (
            [*self.runs, TaskRun("t1", "pass-1", False)],
            [TaskRun("t9", "pass-1", True, failure_kind="timeout")],
        ):
            with self.subTest(len(runs)), self.assertRaises(MetricError):
                metrics.strict_success_by_pass(runs)

    def test_spread_and_rate_difference(self) -> None:
        result = metrics.spread({"pass-2": 0.6, "pass-1": 0.7, "pass-3": 0.8})
        self.assertEqual(list(result["by_pass"]), ["pass-1", "pass-2", "pass-3"])  # type: ignore[call-overload]
        self.assertEqual((result["min"], result["max"]), (0.6, 0.8))
        self.assertAlmostEqual(float(str(result["mean"])), 0.7)
        with self.assertRaises(MetricError):
            metrics.spread({})
        difference = metrics.rate_difference(metrics.proportion(8, 10), metrics.proportion(5, 10))
        self.assertAlmostEqual(difference or 0.0, 0.3)
        self.assertIsNone(metrics.rate_difference(metrics.proportion(0, 0), metrics.proportion(5, 10)))


class ImportTests(unittest.TestCase):
    def test_the_report_package_imports_only_the_standard_library(self) -> None:
        modules = sorted(PACKAGE.glob("*.py"))
        self.assertTrue(modules)
        for path in modules:
            tree = ast.parse(path.read_text(encoding="ascii"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    with self.subTest(path=path.name, module=name):
                        if path.name == "plan_checks.py" and name == "deploy.m4_checks":
                            continue  # T-PLAN-03's rule, imported read-only (rule 4 of reuse, never rewrite)
                        self.assertIn(name.split(".")[0], ALLOWED_IMPORTS)
                        if name.startswith("evals"):
                            self.assertTrue(name.startswith("evals.report"))
        self.assertNotIn("src", {part for path in modules for part in path.parts[-3:]})

    def test_plan_checks_reaches_no_service_package(self) -> None:
        before = set(sys.modules)
        import evals.report.plan_checks  # noqa: F401

        loaded = {name.split(".")[0] for name in set(sys.modules) - before}
        self.assertFalse(loaded & {"desk", "gate", "servicekit", "counterparty", "httpx", "psycopg", "pydantic"})


if __name__ == "__main__":
    unittest.main()
