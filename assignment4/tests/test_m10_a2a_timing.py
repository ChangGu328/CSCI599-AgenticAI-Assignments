"""Tests of evals/release/a2a_timing.py: the A2A exchange durations against desk's client bound and the request
timeouts of desk and counterparty, offline.

Standard library only. The frames, the vendor events, the run ids, the revisions and the timeouts are synthetic; a
sentinel string in every content field shows that no content reaches a result. The live run on Cloud Run stays the
M10 live check of T-A2A-17, whose evidence is the result file it writes, never these tests.

Checks: T-A2A-17
"""

from __future__ import annotations

import copy
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import names  # noqa: E402
from evals.release import a2a_timing  # noqa: E402

SENTINEL = "SENTINEL-CONTENT-QX"
BOUND = 150.0


def frame(run_id: str | None, elapsed_ms: Any, *, side: str = "client", method: str = "SendMessage") -> dict[str, Any]:
    return {
        "frame_id": f"frame-{run_id}-{elapsed_ms}",
        "build_id": "build-synthetic",
        "run_id": run_id,
        "side": side,
        "vendor_code": "V-SYN",
        "http_method": "POST",
        "path": f"/vendors/V-SYN/a2a?note={SENTINEL}",
        "rpc_method": method,
        "message_id": f"message-{SENTINEL}",
        "payload": {
            "request": {"params": {"message": {"parts": [{"text": SENTINEL}]}}},
            "response": {"result": {"artifacts": [{"text": SENTINEL}]}},
            "redactions": [f"$.request.{SENTINEL}"],
            "request_bytes": 120,
            "response_bytes": 340,
            "elapsed_ms": elapsed_ms,
            "url": f"https://counterparty.example.test/{SENTINEL}",
        },
    }


def rows(frames: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "frames": frames
        if frames is not None
        else [
            frame("run-a", 1200),
            frame("run-a", 3400, method="GetTask"),
            frame("run-b", 900),
            frame("run-b", 800, side="server"),
        ],
        "vendor_events": [
            {"kind": "model_call", "payload": {"latency_ms": 700, "input": SENTINEL, "output": SENTINEL}},
            {"kind": "tool_call", "payload": {"arguments": SENTINEL}},
        ],
    }


def services(desk: Any = 300, counterparty: Any = 300) -> dict[str, Any]:
    return {
        names.DESK: {
            "spec": {"template": {"spec": {"timeoutSeconds": desk}}},
            "status": {"latestReadyRevisionName": f"{names.DESK}-00007-abc"},
        },
        names.COUNTERPARTY: {
            "spec": {"template": {"spec": {"timeoutSeconds": counterparty}}},
            "status": {"latestReadyRevisionName": f"{names.COUNTERPARTY}-00004-def"},
        },
    }


def judged(
    row_set: dict[str, Any] | None = None, described: dict[str, Any] | None = None, **options: Any
) -> dict[str, Any]:
    reduced = a2a_timing.reduce_rows(rows() if row_set is None else row_set)
    parsed = a2a_timing.parse_services(services() if described is None else described)
    return a2a_timing.judge([reduced], parsed, bound=BOUND, **options)


def criteria(record: dict[str, Any]) -> dict[str, Any]:
    return {item["id"]: item for item in record["criteria"]}


class JudgeTests(unittest.TestCase):
    def test_synthetic_exchanges_below_the_bound_pass_with_the_figures_runs_and_revisions(self) -> None:
        record = judged()
        self.assertTrue(record["passed"], json.dumps(record["criteria"], indent=1))
        self.assertEqual(record["check"], "T-A2A-17")
        self.assertEqual(record["run_ids"], ["run-a", "run-b"])
        self.assertEqual(record["overall"]["exchanges"], {"n": 3, "median_ms": 1200.0, "max_ms": 3400.0})
        self.assertEqual(record["overall"]["send_message_exchanges"]["n"], 2)
        self.assertEqual(record["overall"]["vendor_model_calls"]["n"], 1)
        self.assertEqual([run["run_id"] for run in record["runs"]], ["run-a", "run-b"])
        self.assertEqual(record["runs"][0]["exchanges"]["n"], 2)
        self.assertEqual(record["request_timeout_seconds"], {names.DESK: 300.0, names.COUNTERPARTY: 300.0})
        self.assertEqual(record["revisions"][names.COUNTERPARTY], f"{names.COUNTERPARTY}-00004-def")
        self.assertEqual(record["dropped"], {"server_frames": 1, "other_runs": 0})
        self.assertEqual(record["exchanges"][0], {"run_id": "run-a", "rpc_method": "SendMessage", "elapsed_ms": 1200.0})

    def test_an_exchange_at_the_bound_fails(self) -> None:
        record = judged(rows([frame("run-a", 1200), frame("run-a", BOUND * 1000)]))
        criterion = criteria(record)["exchanges-below-bound"]
        self.assertIs(criterion["passed"], False)
        self.assertEqual(criterion["measured"]["at_or_above_bound"], 1)
        self.assertTrue(judged(rows([frame("run-a", BOUND * 1000 - 1)]))["passed"])

    def test_a_timeout_below_the_bound_fails(self) -> None:
        record = judged(described=services(desk=120))
        criterion = criteria(record)["bound-below-timeouts"]
        self.assertIs(criterion["passed"], False)
        self.assertEqual(criterion["measured"]["request_timeout_seconds"][names.DESK], 120.0)
        self.assertIs(criteria(judged(described=services(counterparty=BOUND)))["bound-below-timeouts"]["passed"], False)

    def test_a_timeout_that_could_not_be_read_leaves_the_criterion_unmeasured(self) -> None:
        described = services()
        del described[names.COUNTERPARTY]
        record = judged(described=described)
        self.assertIsNone(criteria(record)["bound-below-timeouts"]["passed"])
        self.assertIs(criteria(record)["figures-stored"]["passed"], False)
        self.assertFalse(record["passed"])

    def test_zero_exchanges_is_a_failure(self) -> None:
        record = judged(rows([frame("run-a", 800, side="server")]))
        self.assertFalse(record["passed"])
        self.assertIs(criteria(record)["exchanges-below-bound"]["passed"], False)
        self.assertIs(criteria(record)["figures-stored"]["passed"], False)
        self.assertIn("zero exchanges", criteria(record)["exchanges-below-bound"]["note"])

    def test_an_exchange_without_a_run_id_fails_the_storage_criterion(self) -> None:
        record = judged(rows([frame("run-a", 1200), frame(None, 900)]))
        criterion = criteria(record)["figures-stored"]
        self.assertIs(criterion["passed"], False)
        self.assertEqual(criterion["measured"]["exchanges_without_a_run_id"], 1)

    def test_an_exchange_without_a_duration_cannot_be_judged(self) -> None:
        for value in (None, "slow", True, -5):
            with self.subTest(value=value):
                criterion = criteria(judged(rows([frame("run-a", 1200), frame("run-a", value)])))[
                    "exchanges-below-bound"
                ]
                self.assertIs(criterion["passed"], False)
                self.assertEqual(criterion["measured"]["without_a_duration"], 1)

    def test_a_run_filter_counts_only_those_runs(self) -> None:
        record = judged(run_ids=["run-b"])
        self.assertEqual(record["run_ids"], ["run-b"])
        self.assertEqual(record["overall"]["exchanges"]["n"], 1)
        self.assertEqual(record["dropped"]["other_runs"], 2)

    def test_content_fields_never_reach_the_result(self) -> None:
        reduced = a2a_timing.reduce_rows(rows())
        self.assertNotIn(SENTINEL, json.dumps(reduced))
        self.assertEqual(set(reduced["frames"][0]), {"side", "rpc_method", "run_id", "payload"})
        self.assertEqual(set(reduced["frames"][0]["payload"]), {"elapsed_ms"})
        record = judged()
        self.assertNotIn(SENTINEL, json.dumps(record))

    def test_a_saved_db_reads_read_gives_the_rows_under_its_report(self) -> None:
        """evals/release/db_reads.py a2a-timing writes the db_report rows under "report".

        Targets: evals.release.a2a_timing:reduce_rows
        """
        wrapped = {"mode": "a2a-timing", "passed": True, "execution": "csci599-a4-migrate-x1", "report": rows()}
        self.assertEqual(a2a_timing.reduce_rows(wrapped), a2a_timing.reduce_rows(rows()))

    def test_rows_without_frames_are_bad_input(self) -> None:
        with self.assertRaises(a2a_timing.TimingError):
            a2a_timing.reduce_rows({"vendor_events": []})


class CommandTests(unittest.TestCase):
    def test_the_timeout_read_is_value_free(self) -> None:
        argv = a2a_timing.service_timeout("example-proj", names.DESK)
        self.assertEqual(argv[:5], ("gcloud", "run", "services", "describe", names.DESK))
        self.assertIn("--format=json(spec.template.spec.timeoutSeconds,status.latestReadyRevisionName)", argv)
        self.assertNotIn("env", " ".join(argv))
        self.assertIn("--project=example-proj", argv)

    def test_the_bound_is_read_from_the_source_without_an_import(self) -> None:
        bound = a2a_timing.client_bound()
        self.assertIsInstance(bound, float)
        self.assertGreater(bound, 0)

    def test_the_command_writes_a_new_file_without_content_and_exits_by_the_result(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "rows.json").write_text(json.dumps(rows()), encoding="utf-8")
            (root / "services.json").write_text(json.dumps(services()), encoding="utf-8")
            slow = copy.deepcopy(services(desk=60))
            (root / "slow.json").write_text(json.dumps(slow), encoding="utf-8")
            (root / "bad.json").write_text(json.dumps({"frames": "none"}), encoding="utf-8")
            base = ["--rows", str(root / "rows.json")]
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                passed = a2a_timing.main(
                    [*base, "--services", str(root / "services.json"), "--out", str(root / "a.json")]
                )
                again = a2a_timing.main(
                    [*base, "--services", str(root / "services.json"), "--out", str(root / "a.json")]
                )
                failed = a2a_timing.main([*base, "--services", str(root / "slow.json"), "--out", str(root / "b.json")])
                bad = a2a_timing.main(
                    [
                        "--rows",
                        str(root / "bad.json"),
                        "--services",
                        str(root / "services.json"),
                        "--out",
                        str(root / "c.json"),
                    ]
                )
                unread = a2a_timing.main([*base, "--out", str(root / "d.json")])
            self.assertEqual((passed, again, failed, bad, unread), (0, 2, 1, 2, 2))
            text = (root / "a.json").read_text(encoding="ascii")
            self.assertNotIn(SENTINEL, text)
            written = json.loads(text)
            self.assertEqual(written["sources"][0]["path"], "rows.json")
            self.assertTrue(written["passed"])
            self.assertFalse((root / "c.json").exists())


if __name__ == "__main__":
    unittest.main()
