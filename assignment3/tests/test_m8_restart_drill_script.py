"""Offline tests of ``scripts/m8_restart_drill.py`` (T-REL-05).

The instance, gcloud and Cloud Logging are TEST DOUBLES (``tests/m8_doubles.py``): a
start writes a ``boot_complete`` line 70 s ahead of the fake clock, the registration
lines of three jobs and a restore line. These tests show the checks, the durations and
the 95th percentile the drill computes from such answers; they do not show how long the
deployed instance takes to restart.
"""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "scripts"), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import m8_common as common  # noqa: E402
import m8_doubles as doubles  # noqa: E402
import m8_restart_drill as restart  # noqa: E402


class Harness:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.key = doubles.sentinel_key("api")
        self.state = doubles.InstanceState(api_key=self.key, operator_key="unused")
        self.clock = doubles.FakeClock()
        self.gcloud = doubles.FakeGcloud(self.state, self.clock)
        self.state.chat_hook = self.gcloud.route
        self.printed: list[str] = []
        self.url = ""

    def run(self, argv: list[str], env: dict[str, str] | None = None) -> int:
        environment = {common.ENV_API_KEY: self.key, common.ENV_BASE_URL: self.url}
        if env is not None:
            environment = env
        extra = ["--out-dir", str(self.folder)] if argv[0] in ("teach", "cycle") else []
        if argv[0] == "cycle" and "--live" in argv and "--in-window" not in argv:
            extra.append("--outside-window")
        argv = [part for part in argv if part != "--in-window"]
        return restart.main(
            [*argv, *extra],
            env=environment,
            clock=self.clock,
            execute=self.gcloud,
            echo=self.printed.append,
        )

    def cycle_results(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(self.folder.glob("*-cycle-*.jsonl")):
            for record in common.read_records(path):
                if record.get("kind") == "cycle_result":
                    found.append(record["result"])
        return found


@contextlib.contextmanager
def live() -> Iterator[Harness]:
    with tempfile.TemporaryDirectory() as folder:
        harness = Harness(Path(folder))
        with doubles.FakeInstance(harness.state) as instance:
            harness.url = instance.url
            yield harness


class DryRunTests(unittest.TestCase):
    def test_cycle_plan_runs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            code = harness.run(["cycle", "--index", "1", "--word", "w"], env={})
            self.assertEqual(code, 0)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertTrue(any("instances stop" in line for line in harness.printed))
            self.assertTrue(any("DRY_RUN" in line for line in harness.printed))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_cycle_needs_the_word_and_teach_dry_run_prints_the_text(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            self.assertEqual(harness.run(["cycle", "--index", "1"], env={}), 2)
            self.assertEqual(harness.run(["teach", "--word", "w-1"], env={}), 0)
            self.assertTrue(any("code word is w-1" in line for line in harness.printed))

    def test_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            argv = ["cycle", "--index", "2", "--word", "w", "--live"]
            self.assertEqual(harness.run(argv, env={}), 2)
            self.assertEqual(harness.run([*argv, "--confirm", "cycle-1"], env={}), 2)
            self.assertEqual(harness.run([*argv, "--confirm", "cycle-2"], env={"DRY_RUN": "1"}), 2)
            self.assertEqual(harness.run([*argv, "--confirm", "cycle-2"], env={}), 2)
            self.assertEqual(harness.gcloud.calls, [])


class WindowGuardTests(unittest.TestCase):
    def test_a_live_cycle_is_refused_while_the_window_runs(self) -> None:
        with live() as harness:
            code = harness.run(
                [
                    "cycle",
                    "--index",
                    "1",
                    "--word",
                    "w",
                    "--live",
                    "--confirm",
                    "cycle-1",
                    "--in-window",
                ]
            )
            self.assertEqual(code, 2)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertIn("48-hour window", harness.printed[-1])

    def test_teach_is_a_chat_turn_and_needs_no_window_flag(self) -> None:
        with live() as harness:
            code = harness.run(["teach", "--word", "w-9", "--live", "--confirm", "teach"])
            self.assertEqual(code, 0)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertEqual(harness.state.word, "w-9")


class LiveCycleTests(unittest.TestCase):
    def test_teach_then_one_cycle_passes(self) -> None:
        with live() as harness:
            self.assertEqual(
                harness.run(
                    ["teach", "--word", "quillfern-abc123", "--live", "--confirm", "teach"]
                ),
                0,
            )
            self.assertEqual(harness.state.word, "quillfern-abc123")
            harness.gcloud.log("heartbeat", seconds_ahead=-30)
            code = harness.run(
                [
                    "cycle",
                    "--index",
                    "1",
                    "--word",
                    "quillfern-abc123",
                    "--live",
                    "--confirm",
                    "cycle-1",
                ]
            )
            result = harness.cycle_results()[-1]
            self.assertEqual(code, 0, result["criteria"])
            self.assertEqual(result["verdict"], common.PASS)
            self.assertEqual(result["restart_seconds"], 70.0)
            # The gap spans the stop, the fixed pause before the start and the boot.
            self.assertEqual(result["heartbeat_gap_seconds"], 285.0)
            self.assertEqual(result["boot_before"], "boot-0001")
            self.assertEqual(result["boot_after"], "boot-0002")
            self.assertEqual(result["jobs"], {"a3-briefing": 1, "a3-recap": 1, "a3-watcher": 1})
            self.assertEqual(result["restore_lines"], 1)
            self.assertEqual(harness.clock.sleeps, [180.0, 150.0])
            self.assertNotIn(harness.key, doubles.read_all_text(harness.folder))
            self.assertNotIn(harness.key, "\n".join(harness.printed))
            # The local turn is the second message of its conversation (first-turn finding).
            local = [
                m for m in harness.state.chat_messages if m[-1]["content"] == restart.LOCAL_PROMPT
            ]
            self.assertEqual(len(local), 1)
            self.assertEqual([turn["role"] for turn in local[0]], ["user", "assistant", "user"])
            self.assertEqual(local[0][0]["content"], restart.WARMUP_PROMPT)

    def test_a_refused_first_start_is_tried_once_more(self) -> None:
        for refusals, expected_code, attempts in ((1, 0, 2), (2, 1, 2)):
            with self.subTest(refusals=refusals), live() as harness:
                harness.run(["teach", "--word", "quillfern-abc123", "--live", "--confirm", "teach"])
                harness.gcloud.log("heartbeat", seconds_ahead=-30)
                harness.gcloud.refuse_starts = refusals
                code = harness.run(
                    [
                        "cycle",
                        "--index",
                        "1",
                        "--word",
                        "quillfern-abc123",
                        "--live",
                        "--confirm",
                        "cycle-1",
                    ]
                )
                result = harness.cycle_results()[-1]
                self.assertEqual(code, expected_code, result["criteria"])
                self.assertEqual(result["start_attempts"], attempts)
                starts = [
                    c
                    for c in harness.gcloud.calls
                    if " ".join(c).startswith("gcloud beta run instances start")
                ]
                self.assertEqual(len(starts), 2)

    def test_a_missing_job_or_a_forgotten_fact_fails(self) -> None:
        with live() as harness:
            harness.gcloud.register_jobs = ("a3-briefing", "a3-recap")
            code = harness.run(
                [
                    "cycle",
                    "--index",
                    "1",
                    "--word",
                    "never-taught",
                    "--live",
                    "--confirm",
                    "cycle-1",
                ]
            )
            result = harness.cycle_results()[-1]
            self.assertEqual(code, 1)
            self.assertEqual(result["criteria"]["jobs"], common.FAIL)
            self.assertEqual(result["criteria"]["memory"], common.FAIL)

    def test_local_turn_not_served_by_gemma_fails_with_the_laptop_on(self) -> None:
        with live() as harness:
            harness.gcloud.served_model_local = "some-other-model"
            harness.run(["teach", "--word", "w-1", "--live", "--confirm", "teach"])
            harness.run(
                ["cycle", "--index", "1", "--word", "w-1", "--live", "--confirm", "cycle-1"]
            )
            self.assertEqual(harness.cycle_results()[-1]["criteria"]["local"], common.FAIL)

    def test_laptop_off_leaves_local_out_of_the_verdict(self) -> None:
        with live() as harness:
            harness.state.statuses["local_model"] = "down"
            harness.run(["teach", "--word", "w-2", "--live", "--confirm", "teach"])
            code = harness.run(
                [
                    "cycle",
                    "--index",
                    "1",
                    "--word",
                    "w-2",
                    "--laptop",
                    "off",
                    "--live",
                    "--confirm",
                    "cycle-1",
                ]
            )
            result = harness.cycle_results()[-1]
            self.assertEqual(code, 0, result["criteria"])
            self.assertNotIn("local", result["criteria"])
            self.assertIn("laptop off", result["local_check"])

    def test_five_cycles_and_the_summary(self) -> None:
        with live() as harness:
            harness.run(["teach", "--word", "w-3", "--live", "--confirm", "teach"])
            for index, boot_seconds in enumerate((60.0, 75.0, 70.0, 90.0, 65.0), start=1):
                harness.gcloud.boot_seconds = boot_seconds
                harness.clock.advance(600)
                harness.run(
                    [
                        "cycle",
                        "--index",
                        str(index),
                        "--word",
                        "w-3",
                        "--live",
                        "--confirm",
                        f"cycle-{index}",
                    ]
                )
            harness.printed.clear()
            code = harness.run(["summary", "--results", str(harness.folder)])
            report = json.loads("\n".join(harness.printed))
            self.assertEqual(code, 0)
            self.assertEqual(report["passed"], 5)
            self.assertEqual(report["restart_seconds"], [60.0, 75.0, 70.0, 90.0, 65.0])
            self.assertEqual(report["restart_p95_seconds"], 90.0)
            self.assertEqual(report["verdict"], common.PASS)


class SummaryTests(unittest.TestCase):
    def test_fewer_than_five_cycles_fail(self) -> None:
        results = [
            {"index": i, "verdict": common.PASS, "restart_seconds": 60.0, "dry_run": False}
            for i in range(1, 5)
        ]
        self.assertEqual(restart.summarize(results)["verdict"], common.FAIL)
        results.append(
            {"index": 5, "verdict": common.FAIL, "restart_seconds": 61.0, "dry_run": False}
        )
        self.assertEqual(restart.summarize(results)["verdict"], common.FAIL)

    def test_dry_run_results_do_not_count(self) -> None:
        results = [{"index": i, "verdict": common.SKIPPED, "dry_run": True} for i in range(5)]
        self.assertEqual(restart.summarize(results)["cycles"], 0)


class JudgeTests(unittest.TestCase):
    def test_jobs(self) -> None:
        lines: list[dict[str, Any]] = [
            {"event": "job", "job": name, "action": "unchanged"} for name in restart.REQUIRED_JOBS
        ]
        ok: list[dict[str, Any]] = [*lines, {"event": "summary", "errors": 0}]
        self.assertEqual(restart.judge_jobs(ok)[0], common.PASS)
        duplicate: list[dict[str, Any]] = [
            *ok,
            {"event": "job", "job": "a3-recap", "action": "created"},
        ]
        self.assertEqual(restart.judge_jobs(duplicate)[0], common.FAIL)
        errors: list[dict[str, Any]] = [*lines, {"event": "summary", "errors": 1}]
        self.assertEqual(restart.judge_jobs(errors)[0], common.FAIL)
        extra: list[dict[str, Any]] = [
            *ok,
            {"event": "job", "job": "a3-extra", "action": "created"},
        ]
        self.assertEqual(restart.judge_jobs(extra)[0], common.FAIL)

    def test_first_and_last_times(self) -> None:
        clock = doubles.FakeClock()
        moment = clock.now()
        lines = [
            {"_ts": common.utc_text(moment - timedelta(seconds=10))},
            {"_ts": common.utc_text(moment + timedelta(seconds=5))},
            {"_ts": "bad"},
        ]
        self.assertEqual(restart.first_time_after(lines, moment), moment + timedelta(seconds=5))
        self.assertEqual(restart.last_time_before(lines, moment), moment - timedelta(seconds=10))
        self.assertIsNone(restart.first_time_after([], moment))

    def test_running_state_from_the_describe_output(self) -> None:
        self.assertIs(restart.instance_running('{"status": {"state": "RUNNING"}}'), True)
        self.assertIs(restart.instance_running('{"status": {"state": "STOPPED"}}'), False)
        ready = '{"status": {"conditions": [{"type": "Ready", "status": "True"}]}}'
        self.assertIs(restart.instance_running(ready), True)
        not_ready = '{"status": {"conditions": [{"type": "Ready", "status": "False"}]}}'
        self.assertIs(restart.instance_running(not_ready), False)
        stopping = (
            '{"status": {"conditions": [{"type": "ContainerReady", "state": "True"}, '
            '{"type": "Running", "state": "Unknown", "reason": "Stopping"}]}}'
        )
        self.assertIsNone(restart.instance_running(stopping))
        running = (
            '{"status": {"conditions": [{"type": "Running", "state": "CONDITION_SUCCEEDED"}]}}'
        )
        self.assertIs(restart.instance_running(running), True)
        self.assertIsNone(restart.instance_running('{"status": {}}'))
        self.assertIsNone(restart.instance_running("not json"))

    def test_new_word_is_synthetic(self) -> None:
        word = restart.new_word()
        self.assertTrue(word.startswith("quillfern-"))
        self.assertTrue(word.isascii())


if __name__ == "__main__":
    unittest.main()
