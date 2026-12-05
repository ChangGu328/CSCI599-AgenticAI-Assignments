"""Tests of evals/report/tokens.py: tokens and list-price cost per session from exported model-call records.

The check T-GATE-57 reports mean, median and 95th percentile tokens per session, the quantile method, n (the full-system
sessions of the three passes, unless exclusions are listed with reasons) and the run ids, recomputed from the trace
records. These tests feed synthetic exported rows (test doubles shaped like rows of telemetry.model_calls,
vendor_agent_events and a2a_frames; no row comes from a running service) and check each definition choice: attempts
counted, vendor-agent calls linked through client frames, exclusions, unattributed calls and sessions without calls.
The result of record itself is the check's evidence. Standard library only.

Checks: T-GATE-57
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.report.metrics import MetricError  # noqa: E402
from evals.report.tokens import session_tokens  # noqa: E402

SESSIONS = [
    {"case_id": "case-1", "run_id": "run-a", "task_id": "dev-001", "pass_id": "pass-1"},
    {"case_id": "case-2", "run_id": "run-a", "task_id": "dev-002", "pass_id": "pass-1"},
    {"case_id": "case-3", "run_id": "run-b", "task_id": "dev-001", "pass_id": "pass-2"},
]


def call(
    case_id: str | None, tokens_in: int, tokens_out: int, outcome: str = "ok", cost: str = "0.01"
) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "run_id": "run-a",
        "payload": {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "attempt": 1,
            "outcome": outcome,
            "route": "primary",
            "cost_usd": cost,
        },
    }


CALLS = [
    call("case-1", 1000, 200),
    call("case-1", 500, 0, outcome="rate_limited", cost="0.004"),
    call("case-2", 3000, 400, cost="0.02"),
    call(None, 50, 5),
    call("case-other", 70, 7),
]


class TokenTests(unittest.TestCase):
    def test_every_attempt_counts_when_the_definition_says_so(self) -> None:
        result = session_tokens(SESSIONS, CALLS, count_failed_attempts=True, quantile_method="nearest_rank")
        sessions = {row["case_id"]: row for row in result["sessions"]}  # type: ignore[attr-defined]
        self.assertEqual(sessions["case-1"]["tokens"], 1700)
        self.assertEqual(sessions["case-1"]["calls"], 2)
        self.assertEqual(sessions["case-1"]["cost_usd"], "0.014")
        self.assertEqual(sessions["case-3"]["tokens"], 0)
        self.assertEqual(result["n"], 3)
        self.assertEqual(result["sessions_without_model_calls"], ["case-3"])
        self.assertEqual(result["unattributed_model_calls"], 2)
        self.assertEqual(result["run_ids"], ["run-a", "run-b"])
        self.assertEqual(result["total_cost_usd"], "0.034")
        tokens = result["tokens"]
        assert isinstance(tokens, dict)
        self.assertEqual(tokens["median"], 1700.0)
        self.assertEqual(tokens["quantiles"][1], {"q": 0.95, "value": 3400.0})
        self.assertEqual(tokens["quantile_method"], "nearest_rank")
        definition = result["definition"]
        assert isinstance(definition, dict)
        self.assertEqual(definition["attempts"], "every attempt")

    def test_only_ok_attempts_count_under_the_other_definition(self) -> None:
        result = session_tokens(SESSIONS, CALLS, count_failed_attempts=False, quantile_method="linear")
        sessions = {row["case_id"]: row for row in result["sessions"]}  # type: ignore[attr-defined]
        self.assertEqual(sessions["case-1"]["tokens"], 1200)
        self.assertEqual(result["attempts_not_counted"], 1)

    def test_exclusions_leave_n_and_are_listed_with_their_reason(self) -> None:
        result = session_tokens(
            SESSIONS,
            CALLS,
            count_failed_attempts=True,
            quantile_method="linear",
            exclusions={"case-3": "the case was never created: intake refused the upload"},
        )
        self.assertEqual(result["n"], 2)
        self.assertEqual(
            result["exclusions"],
            [{"case_id": "case-3", "reason": "the case was never created: intake refused the upload"}],
        )
        with self.assertRaises(MetricError):
            session_tokens(SESSIONS, CALLS, count_failed_attempts=True, quantile_method="linear", exclusions={"x": "y"})

    def test_vendor_agent_calls_link_through_client_frames(self) -> None:
        frames: list[dict[str, Any]] = [
            {"side": "client", "case_id": "case-2", "task_id": "a2a-task-1"},
            {"side": "server", "case_id": None, "task_id": "a2a-task-1"},
        ]
        vendor = [
            {"kind": "model_call", "task_id": "a2a-task-1", "payload": call(None, 400, 100)["payload"]},
            {"kind": "tool_call", "task_id": "a2a-task-1", "payload": {}},
            {"kind": "model_call", "task_id": "a2a-task-9", "payload": call(None, 10, 1)["payload"]},
        ]
        result = session_tokens(
            SESSIONS,
            CALLS,
            count_failed_attempts=True,
            quantile_method="linear",
            include_vendor_agents=True,
            vendor_events=vendor,
            frames=frames,
        )
        sessions = {row["case_id"]: row for row in result["sessions"]}  # type: ignore[attr-defined]
        self.assertEqual(sessions["case-2"]["tokens"], 3900)
        self.assertEqual(sessions["case-2"]["vendor_calls"], 1)
        self.assertEqual(result["unlinked_vendor_model_calls"], 1)
        without = session_tokens(SESSIONS, CALLS, count_failed_attempts=True, quantile_method="linear")
        self.assertEqual({row["case_id"]: row for row in without["sessions"]}["case-2"]["tokens"], 3400)  # type: ignore[attr-defined]

    def test_malformed_rows_are_refused(self) -> None:
        bad_rows: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = [
            ([{**SESSIONS[0], "run_id": ""}], []),
            ([SESSIONS[0], SESSIONS[0]], []),
            (SESSIONS, [call("case-1", -1, 0)]),
            (SESSIONS, [call("case-1", 1, 0, cost="lots")]),
            (SESSIONS, [call("case-1", 1, 0, cost="-1")]),
            (SESSIONS, [{"case_id": "case-1", "payload": "none"}]),
        ]
        for sessions, calls in bad_rows:
            with self.subTest(sessions=len(sessions), calls=calls), self.assertRaises(MetricError):
                session_tokens(sessions, calls, count_failed_attempts=True, quantile_method="linear")
        frames: list[dict[str, Any]] = [
            {"side": "client", "case_id": "case-1", "task_id": "a2a-task-1"},
            {"side": "client", "case_id": "case-2", "task_id": "a2a-task-1"},
        ]
        with self.assertRaises(MetricError):
            session_tokens(
                SESSIONS,
                [],
                count_failed_attempts=True,
                quantile_method="linear",
                include_vendor_agents=True,
                frames=frames,
            )


if __name__ == "__main__":
    unittest.main()
