"""The spend guard of the evaluation harness, offline: labelled meter doubles, no database and no provider.

It serves the cost rule, not a test-plan row; a guarded run is still judged by its own checks.
"""

from __future__ import annotations

import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from evals.harness import run as harness
from evals.harness.spend import CASE_RESERVE_USD, UNFINISHED_USD, Reading, SpendGuard


def reading(cost: str, unpriced: int = 0, unfinished: int = 0) -> Reading:
    return Reading(Decimal(cost), unpriced, unfinished)


class SpendGuardTest(unittest.TestCase):
    def guard(self, ceiling: str, *readings: Any) -> SpendGuard:
        return SpendGuard(Decimal(ceiling), mock.Mock(side_effect=list(readings)))

    def test_it_admits_up_to_the_ceiling_less_the_reserve_and_no_further(self) -> None:
        edge = Decimal("1.50") - CASE_RESERVE_USD
        guard = self.guard("1.50", reading("0"), reading(str(edge)), reading(str(edge + Decimal("0.0001"))))
        self.assertEqual([guard.admit(), guard.admit(), guard.admit()], [True, True, False])
        self.assertIn("ceiling", guard.as_json()["stopped"])

    def test_an_unfinished_attempt_counts_against_the_ceiling(self) -> None:
        edge = Decimal("1.50") - CASE_RESERVE_USD - UNFINISHED_USD
        self.assertTrue(self.guard("1.50", reading(str(edge), unfinished=1)).admit())
        self.assertFalse(self.guard("1.50", reading(str(edge), unfinished=2)).admit())

    def test_an_unreadable_unpriced_or_replaced_meter_stops_the_run(self) -> None:
        self.assertFalse(self.guard("1.50", OSError("down")).admit())
        self.assertFalse(self.guard("1.50", reading("0.1", unpriced=1)).admit())
        self.assertFalse(self.guard("1.50", reading("NaN")).admit())
        replaced = self.guard("1.50", reading("0.2"), reading("0"))
        self.assertEqual([replaced.admit(), replaced.admit()], [True, False])

    def test_a_refusal_is_final_and_reads_the_meter_no_more(self) -> None:
        read = mock.Mock(side_effect=[OSError("down"), reading("0")])
        guard = SpendGuard(Decimal("1.50"), read)
        self.assertEqual([guard.admit(), guard.admit()], [False, False])
        self.assertEqual(read.call_count, 1)

    def test_the_ceiling_is_a_positive_amount(self) -> None:
        for value in ("0", "-1", "NaN", "Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SpendGuard(Decimal(value), lambda: reading("0"))


class GuardedRunTest(unittest.TestCase):
    """The harness loop itself, with its HTTP calls replaced by labelled doubles."""

    def run_with(self, guard: SpendGuard | None, **extra: Any) -> tuple[dict[str, Any], mock.Mock, mock.Mock]:
        answer = mock.Mock(status_code=200)
        answer.json.return_value = {}
        session = mock.Mock(**{"post.return_value": answer, "get.return_value": mock.Mock(text="")})
        uploads = mock.Mock(return_value={"case_id": "c", "http_status": 201, "status": "waiting_approval"})
        ticks = mock.Mock()
        controller = mock.Mock(**{"work_inbox.return_value": [], "work_payment_run.return_value": []})
        with (
            mock.patch("evals.harness.run.httpx.get", return_value=answer),
            mock.patch.object(harness, "signed_in", return_value=session),
            mock.patch.object(harness, "form_token", return_value="t"),
            mock.patch.object(harness, "ScriptedController", return_value=controller),
            mock.patch.object(harness, "upload", uploads),
            mock.patch.object(harness, "tick", ticks),
        ):
            env = dict.fromkeys(
                (
                    "A4_HARNESS_CLERK",
                    "A4_HARNESS_CLERK_PASSWORD",
                    "A4_HARNESS_CONTROLLER",
                    "A4_HARNESS_CONTROLLER_PASSWORD",
                    "A4_EDGE_SECRET_TICK",
                ),
                "double",
            )
            result = harness.run("dev", "http://d", "http://g", "r", env=env, limit=3, guard=guard, **extra)
        return result, uploads, ticks

    def test_a_stop_ends_uploads_and_ticks_and_is_in_the_result(self) -> None:
        guard = SpendGuard(Decimal("1.50"), mock.Mock(side_effect=[reading("0"), reading("1.49")]))
        result, uploads, ticks = self.run_with(guard)
        self.assertEqual((uploads.call_count, ticks.call_count, len(result["tasks"])), (1, 0, 1))
        self.assertIsNotNone(result["spend"]["stopped"])

    def test_a_run_within_the_ceiling_is_whole_and_an_unguarded_one_is_unchanged(self) -> None:
        result, uploads, ticks = self.run_with(SpendGuard(Decimal("1.50"), lambda: reading("0.1")))
        self.assertEqual((uploads.call_count, ticks.call_count, result["spend"]["stopped"]), (3, 2, None))
        plain, uploads, _ = self.run_with(None)
        self.assertEqual(uploads.call_count, 3)
        self.assertNotIn("spend", plain)

    def test_the_result_is_kept_before_a_scoring_failure(self) -> None:
        kept: list[dict[str, Any]] = []
        with self.assertRaises(RuntimeError):
            self.run_with(None, keep=kept.append, scorer=mock.Mock(side_effect=RuntimeError("double")))
        self.assertEqual(len(kept[0]["tasks"]), 3)

    def test_a_ceiling_without_a_meter_is_refused(self) -> None:
        arguments = ["--set", "dev", "--desk", "d", "--gate", "g", "--run-id", "r", "--out", str(Path("x.json"))]
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            harness.main([*arguments, "--ceiling-usd", "1.50"])


if __name__ == "__main__":
    unittest.main()
