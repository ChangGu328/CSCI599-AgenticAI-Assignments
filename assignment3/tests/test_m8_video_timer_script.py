"""Offline tests of ``scripts/m8_video_timer.py``: the timed 16-step video dry run (T-VID-01).

The operator and the clock are TEST DOUBLES: a scripted list of answers stands for the key
presses, and a fake clock moves forward only when an answer is given (it fails the test if
the timer ever tries to pause). These tests show what the timer computes from such presses.
No rehearsal has been run, and nothing here shows how long a real one takes.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import secrets
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _entry in (str(SCRIPTS), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import test_no_sleep_polling as sleep_scan  # noqa: E402

SCRIPT = SCRIPTS / "m8_video_timer.py"
RELATIVE = "scripts/m8_video_timer.py"
TEST_PLAN = ROOT / "planning" / "TEST_PLAN.md"
ZONE = ZoneInfo("America/Los_Angeles")


def _load(path: Path, name: str) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: dataclasses look their module up by name.
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


timer: Any = _load(SCRIPT, "a3_m8_video_timer_under_test")
routing: Any = _load(SCRIPTS / "m8_routing_log.py", "a3_m8_routing_log_for_timer_tests")

# A made-up recording start (10:00:55 PST) for the fake clock.
T0 = datetime(2026, 11, 16, 18, 0, 55, tzinfo=UTC)
BUDGETS = [step.budget for step in timer.STEPS]
YES = ("y", "y", "y", "y")


class FakeClock:
    """TEST DOUBLE of ``m8_common.Clock``: moves only when told to; a pause fails the test."""

    def __init__(self, start: datetime = T0) -> None:
        self.moment = start

    def now(self) -> datetime:
        return self.moment

    def monotonic(self) -> float:
        return (self.moment - T0).total_seconds()

    def sleep(self, seconds: float) -> None:
        raise AssertionError("the timer must never pause; it waits on the operator only")

    def advance(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


class Presses:
    """TEST DOUBLE of the operator: each answer first moves the clock, then is returned. When
    the script is used up, it ends the input like a closed terminal (EOFError)."""

    def __init__(self, clock: FakeClock, answers: Sequence[tuple[float, str]]) -> None:
        self.clock = clock
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        seconds, text = self.answers.pop(0)
        self.clock.advance(seconds)
        return text


def press_script(
    durations: Sequence[float],
    marks: Mapping[int, Sequence[tuple[float, str]]] | None = None,
) -> list[tuple[float, str]]:
    """Enter at the start of step 1, then after each step's duration (the last one is the
    end of step 16). ``marks[step]`` holds (seconds into the step, mark) answers."""
    answers = [(0.0, "")]
    for number, duration in enumerate(durations, start=1):
        used = 0.0
        for offset, mark in (marks or {}).get(number, ()):
            answers.append((offset - used, mark))
            used = offset
        answers.append((duration - used, ""))
    return answers


def at(seconds: float, start: datetime = T0) -> str:
    return (start + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def with_overrun(**over: float) -> list[float]:
    """The budgets with some steps longer: ``with_overrun(s5=31)``."""
    durations = list(map(float, BUDGETS))
    for name, seconds in over.items():
        durations[int(name[1:]) - 1] += seconds
    return durations


def window(durations: Sequence[float]) -> tuple[float, float]:
    """Seconds into the run of the start of step 13 and of the end of step 15."""
    return sum(durations[:12]), sum(durations[:15])


class Run:
    """One timer run in a temporary folder with the fake clock and operator."""

    def __init__(self, folder: Path, start: datetime = T0) -> None:
        self.folder = folder
        self.clock = FakeClock(start)
        self.start = start
        self.printed: list[str] = []
        self.presses: Presses | None = None

    def run(
        self,
        answers: Sequence[tuple[float, str]],
        *extra: str,
        rehearsal: int = 1,
        env: dict[str, str] | None = None,
    ) -> int:
        self.presses = Presses(self.clock, answers)
        argv = ["run", "--rehearsal", str(rehearsal), "--out-dir", str(self.folder), *extra]
        code = timer.main(
            argv,
            env={} if env is None else env,
            clock=self.clock,
            input_fn=self.presses,
            echo=self.printed.append,
        )
        return int(code)

    def rehearsal(
        self,
        durations: Sequence[float],
        *,
        alert_at: float | None,
        planned_at: float | None,
        questions: Sequence[str] = YES,
        number: int = 1,
    ) -> int:
        """A whole run: presses, the alert mark ``alert_at`` seconds in, the four answers,
        and Enter for the arrival time (the marked time)."""
        marks: dict[int, list[tuple[float, str]]] = {}
        if alert_at is not None:
            elapsed = 0.0
            for step, duration in enumerate(durations, start=1):
                if elapsed <= alert_at < elapsed + duration:
                    marks[step] = [(alert_at - elapsed, "a")]
                    break
                elapsed += duration
        answers = press_script(durations, marks)
        answers += [(0.0, answer) for answer in questions]
        answers.append((0.0, ""))
        if planned_at is None:
            # Without --planned-alert the timer asks for it first; Enter gives none.
            return self.run([(0.0, ""), *answers], rehearsal=number)
        extra = ["--planned-alert", at(planned_at, self.start)]
        return self.run(answers, *extra, rehearsal=number)

    def result(self, number: int = 1) -> dict[str, Any]:
        path = sorted(self.folder.glob(f"*-rehearsal-{number}.jsonl"))[-1]
        records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        results = [record["result"] for record in records if record["kind"] == "rehearsal_result"]
        found: dict[str, Any] = results[-1]
        return found


def plan_table() -> tuple[list[tuple[int, str, str, int]], int | None]:
    """The step rows and the total of the table in TEST_PLAN Section 15 (backticks left out)."""
    text = TEST_PLAN.read_text(encoding="utf-8")
    section = text.split("\n## 15.", 1)[1].split("\n## 16.", 1)[0]
    rows: list[tuple[int, str, str, int]] = []
    total = None
    for line in section.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip().replace("`", "") for cell in line.strip().strip("|").split("|")]
        if len(cells) != 4 or not cells[3].isdigit():
            continue
        if cells[0].isdigit():
            rows.append((int(cells[0]), cells[1], cells[2], int(cells[3])))
        elif cells[1] == "Total budget":
            total = int(cells[3])
    return rows, total


class PlanTests(unittest.TestCase):
    def test_the_16_budgets_sum_to_645_and_equal_the_test_plan_table(self) -> None:
        rows, total = plan_table()
        self.assertEqual(len(rows), 16)
        self.assertEqual(total, 645)
        self.assertEqual(sum(BUDGETS), 645)
        self.assertEqual(timer.PLANNED_TOTAL_SECONDS, 645)
        self.assertEqual(
            [(step.number, step.action, step.visible, step.budget) for step in timer.STEPS],
            rows,
        )

    def test_the_rule_constants_follow_section_15(self) -> None:
        self.assertEqual(timer.HARD_LIMIT_SECONDS, 720)
        self.assertEqual(timer.INVESTIGATE_OVER_SECONDS, 30)
        self.assertEqual(timer.STEP10_LIMIT_SECONDS, 1800)
        self.assertEqual(timer.ALERT_TOLERANCE_SECONDS, 150)
        self.assertEqual(timer.WINDOW_START_OFFSET, 515)
        self.assertEqual(timer.WINDOW_END_OFFSET, 635)
        self.assertEqual(timer.DEFAULT_TARGET_OFFSET, 575)
        self.assertEqual(timer.planned_start(14), 560)

    def test_the_request_steps_and_the_sends_format_match_the_routing_tool(self) -> None:
        self.assertEqual(timer.REQUEST_STEPS, tuple(item.step for item in routing.DEFAULT_REQUESTS))
        self.assertEqual(timer.SENDS_SCHEMA, routing.SENDS_SCHEMA)

    def test_the_plan_text_is_the_same_every_time(self) -> None:
        first: list[str] = []
        second: list[str] = []
        self.assertEqual(timer.main(["plan"], env={}, clock=FakeClock(), echo=first.append), 0)
        self.assertEqual(timer.main(["plan"], env={}, clock=FakeClock(), echo=second.append), 0)
        self.assertEqual(first, second)
        text = "\n".join(first)
        for fragment in ("645 s (10:45)", "720 s (12:00)", "9:20", "(8:35)", "(10:35)"):
            self.assertIn(fragment, text)
        self.assertTrue(text.isascii())


class RunTests(unittest.TestCase):
    def test_presses_give_durations_a_flag_31_s_over_and_a_pass_at_700_s(self) -> None:
        durations = with_overrun(s5=31, s16=24)
        self.assertEqual(sum(durations), 700)
        start13, end15 = window(durations)
        alert = start13 + 55
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            code = run.rehearsal(durations, alert_at=alert, planned_at=alert - 20)
            result = run.result()
        self.assertEqual(code, 0, result["criteria"])
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(result["total_seconds"], 700.0)
        self.assertEqual(result["steps_complete"], 16)
        self.assertEqual([row["seconds"] for row in result["steps"]], durations)
        self.assertEqual(result["investigate_steps"], [5])
        fifth = result["steps"][4]
        self.assertEqual((fifth["over_budget_seconds"], fifth["investigate"]), (31.0, True))
        self.assertIs(result["steps"][15]["investigate"], False)  # 24 s over: not flagged
        self.assertEqual(result["alert"]["offset_seconds"], 20.0)
        self.assertIs(result["alert"]["in_window_computed"], True)
        self.assertEqual(result["alert"]["window_start_utc"], at(start13).replace("Z", ".000Z"))
        self.assertEqual(result["alert"]["window_end_utc"], at(end15).replace("Z", ".000Z"))
        self.assertEqual(result["alert"]["step14_start_seconds_into_recording"], start13 + 45)
        self.assertEqual(result["step10_end_minus_step4_start_seconds"], sum(durations[3:10]))
        self.assertEqual(set(result["criteria"].values()), {"pass"}, result["criteria"])

    def test_a_step_exactly_30_s_over_is_not_flagged(self) -> None:
        durations = with_overrun(s5=30)
        start13, _end15 = window(durations)
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            run.rehearsal(durations, alert_at=start13 + 50, planned_at=start13 + 50)
            self.assertEqual(run.result()["investigate_steps"], [])

    def test_a_total_of_721_s_fails_and_720_s_passes(self) -> None:
        for extra, verdict in ((76.0, "fail"), (75.0, "pass")):
            durations = with_overrun(s16=extra)
            start13, _end15 = window(durations)
            with self.subTest(total=sum(durations)), tempfile.TemporaryDirectory() as folder:
                run = Run(Path(folder))
                code = run.rehearsal(durations, alert_at=start13 + 50, planned_at=start13 + 50)
                result = run.result()
                self.assertEqual(result["criteria"]["total_at_most_720_s"], verdict)
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(code, 0 if verdict == "pass" else 1)
                self.assertEqual(result["investigate_steps"], [16])

    def test_no_input_marks_every_step_skipped(self) -> None:
        def not_called(prompt: str) -> str:
            raise AssertionError("no operator is attached")

        with tempfile.TemporaryDirectory() as folder:
            clock = FakeClock()
            printed: list[str] = []
            code = timer.main(
                ["run", "--rehearsal", "2", "--no-input", "--out-dir", folder],
                env={},
                clock=clock,
                input_fn=not_called,
                echo=printed.append,
            )
            files = sorted(Path(folder).iterdir())
            self.assertEqual(code, 0)
            self.assertEqual(len(files), 1)  # no sends file without an operator
            records = [json.loads(line) for line in files[0].read_text().splitlines()]
        skipped = [record for record in records if record["kind"] == "step"]
        self.assertEqual([record["status"] for record in skipped], ["skipped"] * 16)
        result = records[-1]["result"]
        self.assertEqual({row["status"] for row in result["steps"]}, {"skipped"})
        self.assertEqual(set(result["criteria"].values()), {"skipped"})
        self.assertEqual(result["verdict"], "skipped")
        self.assertIs(result["no_input"], True)
        self.assertEqual(clock.moment, T0)
        self.assertTrue(any("skipped" in line for line in printed))

    def test_send_marks_make_a_sends_file_that_the_routing_check_reads(self) -> None:
        marks = {4: [(9.0, "s")], 5: [(14.0, "s")], 7: [(12.0, "s")], 9: [(11.0, "s")]}
        # Enter for the planned alert time (none), the presses, four answers, the arrival.
        answers = [(0.0, ""), *press_script(BUDGETS, marks), *[(0.0, "y")] * 4, (0.0, "")]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            run.run(answers)
            result = run.result()
            sends_files = list(Path(folder).glob("*-rehearsal-1-sends.json"))
            self.assertEqual(len(sends_files), 1)
            document = json.loads(sends_files[0].read_text(encoding="utf-8"))
        expected = [
            T0 + timedelta(seconds=timer.planned_start(step) + marks[step][0][0])
            for step in (4, 5, 7, 9)
        ]
        self.assertEqual(
            [item["sent_utc"] for item in document["requests"]],
            [routing.stamp_text(moment) for moment in expected],
        )
        self.assertEqual(sorted(result["send_marks"]), ["4", "5", "7", "9"])
        requests = routing.load_sends(
            document, local_model="gemma4-a3:e2b-mlx", cloud_model="cloud-model-double"
        )
        self.assertEqual([item.sent for item in requests], expected)
        self.assertEqual(
            [item.label for item in requests], [item.label for item in routing.DEFAULT_REQUESTS]
        )
        self.assertEqual([item.target for item in requests], ["local", "cloud", "cloud", "local"])
        self.assertEqual(requests[2].reason, "privacy_sensitive_local_unavailable")

    def test_a_missing_send_mark_leaves_a_null_that_the_check_refuses(self) -> None:
        marks = {4: [(9.0, "s")], 3: [(5.0, "s")]}
        answers = [(0.0, ""), *press_script(BUDGETS, marks), *[(0.0, "y")] * 4, (0.0, "")]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            run.run(answers)
            document = json.loads(
                next(Path(folder).glob("*-sends.json")).read_text(encoding="utf-8")
            )
        self.assertIsNotNone(document["requests"][0]["sent_utc"])
        self.assertEqual([item["sent_utc"] for item in document["requests"][1:]], [None] * 3)
        with self.assertRaises(routing.InputError):
            routing.load_sends(document, local_model="x", cloud_model="y")

    def test_an_alert_outside_the_window_fails_even_with_a_yes(self) -> None:
        durations = list(map(float, BUDGETS))
        start13, _end15 = window(durations)
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            code = run.rehearsal(durations, alert_at=start13 - 40, planned_at=start13 - 40)
            result = run.result()
        self.assertEqual(code, 1)
        self.assertIs(result["alert"]["in_window_computed"], False)
        self.assertEqual(result["criteria"]["alert_in_window"], "fail")
        self.assertEqual(result["criteria"]["alert_offset_within_150_s"], "pass")

    def test_the_alert_offset_rule_and_a_no_from_the_operator(self) -> None:
        durations = list(map(float, BUDGETS))
        start13, _end15 = window(durations)
        cases = (
            (start13 + 50 - 151, ("y", "y", "y", "y"), "fail", "pass"),
            (start13 + 50 + 150, ("y", "y", "y", "y"), "pass", "pass"),
            (start13 + 50, ("n", "y", "y", "y"), "pass", "fail"),
            (None, ("y", "y", "y", "y"), "needs_review", "pass"),
        )
        for planned, questions, offset_verdict, window_verdict in cases:
            with self.subTest(planned=planned), tempfile.TemporaryDirectory() as folder:
                run = Run(Path(folder))
                if planned is None:
                    marks = {14: [(5.0, "a")]}
                    answers = press_script(durations, marks)
                    answers = [(0.0, ""), *answers, *[(0.0, q) for q in questions], (0.0, "")]
                    run.run(answers)
                else:
                    run.rehearsal(
                        durations, alert_at=start13 + 50, planned_at=planned, questions=questions
                    )
                criteria = run.result()["criteria"]
                self.assertEqual(criteria["alert_offset_within_150_s"], offset_verdict)
                self.assertEqual(criteria["alert_in_window"], window_verdict)

    def test_the_planned_and_arrival_times_can_be_typed_as_desktop_clock_times(self) -> None:
        durations = list(map(float, BUDGETS))
        start13, _end15 = window(durations)
        arrival = T0 + timedelta(seconds=start13 + 60)
        planned = arrival - timedelta(seconds=30)
        answers = [(0.0, planned.astimezone(ZONE).strftime("%H:%M:%S"))]
        answers += press_script(durations)
        answers += [(0.0, "y")] * 4
        answers += [(0.0, "not a time"), (0.0, arrival.astimezone(ZONE).strftime("%H:%M:%S"))]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            run.run(answers)
            alert = run.result()["alert"]
        self.assertEqual(alert["planned_utc"], routing.stamp_text(planned))
        self.assertEqual(alert["arrival_utc"], routing.stamp_text(arrival))
        self.assertEqual(alert["offset_seconds"], 30.0)
        self.assertIsNone(alert["marked_utc"])

    def test_q_stops_the_run_and_the_steps_after_it_are_incomplete(self) -> None:
        # The starts of steps 1 to 6, then q at the prompt of step 7.
        answers = press_script(BUDGETS)[:6] + [(3.0, "q")] + [(0.0, "y")] * 4 + [(0.0, "")]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            code = run.run(answers, "--planned-alert", at(600))
            result = run.result()
        self.assertEqual(code, 1)
        self.assertEqual(result["stopped_at_step"], 7)
        self.assertEqual(result["steps_complete"], 5)
        self.assertEqual(result["steps"][5]["status"], "incomplete")
        self.assertIsNone(result["total_seconds"])
        self.assertEqual(result["criteria"]["steps_complete_16_of_16"], "fail")
        self.assertEqual(result["criteria"]["total_at_most_720_s"], "fail")
        self.assertEqual(result["criteria"]["step10_within_30_min_of_step4"], "fail")

    def test_the_end_of_input_stops_the_run_without_asking_for_ever(self) -> None:
        # The starts of steps 1 to 4; the input ends at the prompt of step 5.
        answers = press_script(BUDGETS)[:4]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            code = run.run(answers, "--planned-alert", at(600))
            result = run.result()
            assert run.presses is not None
            prompts = len(run.presses.prompts)
        self.assertEqual(code, 1)
        self.assertEqual(result["stopped_at_step"], 5)
        self.assertEqual(set(result["answers"].values()), {"needs_review"})
        self.assertLess(prompts, 12)

    def test_typed_text_and_a_held_key_are_not_stored(self) -> None:
        key = "m8-api-" + secrets.token_hex(12)
        words = "typed-" + secrets.token_hex(6)
        answers = press_script(BUDGETS)
        answers[3] = (answers[3][0], words)
        answers[5] = (answers[5][0], key)
        answers += [(0.0, "y")] * 4 + [(0.0, "")]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            run.run(answers, "--planned-alert", at(600), env={"M8_API_KEY": key})
            stored = "\n".join(path.read_text() for path in Path(folder).iterdir())
            self.assertEqual(run.result()["steps_complete"], 16)
        self.assertNotIn(words, stored)
        self.assertNotIn(key, stored)
        self.assertNotIn(key, "\n".join(run.printed))

    def test_replay_shifts_every_time_to_the_recording(self) -> None:
        durations = list(map(float, BUDGETS))
        start13, _end15 = window(durations)
        marks = {14: [(10.0, "a")]}
        answers = [(0.0, "a")] + press_script(durations, marks)
        answers += [(0.0, "y")] * 4 + [(0.0, "")]
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder), start=datetime(2026, 11, 17, 9, 0, 0, tzinfo=UTC))
            code = run.run(
                answers,
                "--replay-start",
                at(0),
                "--planned-alert",
                at(start13 + 45 + 10 - 15),
            )
            result = run.result()
        self.assertEqual(code, 0, result["criteria"])
        self.assertIs(result["replay"], True)
        self.assertEqual(result["utc_start"], "2026-11-16T18:00:55.000Z")
        self.assertEqual(result["alert"]["marked_utc"], at(start13 + 55).replace("Z", ".000Z"))
        self.assertEqual(result["alert"]["offset_seconds"], 15.0)

    def test_a_bad_rehearsal_number_time_or_timezone_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            run = Run(Path(folder))
            self.assertEqual(run.run([], rehearsal=4), 2)
            self.assertEqual(run.run([], "--planned-alert", "soon"), 2)
            self.assertEqual(run.run([], "--replay-start", "25:00"), 2)
            self.assertEqual(run.run([], "--tz", "Not/AZone"), 2)
            self.assertEqual(list(Path(folder).iterdir()), [])


class TimeParsingTests(unittest.TestCase):
    def test_desktop_clock_times_are_read_in_the_desktop_zone(self) -> None:
        reference = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)
        parse = timer.parse_operator_time
        self.assertEqual(
            parse("10:10:30", reference=reference, zone=ZONE),
            datetime(2026, 11, 16, 18, 10, 30, tzinfo=UTC),
        )
        self.assertEqual(
            parse("10:10", reference=reference, zone=ZONE),
            datetime(2026, 11, 16, 18, 10, 0, tzinfo=UTC),
        )
        self.assertEqual(
            parse("2026-11-16T18:09:40Z", reference=reference, zone=None),
            datetime(2026, 11, 16, 18, 9, 40, tzinfo=UTC),
        )
        # Near midnight the nearest day is taken: 00:05 after 23:55 is the next day.
        late = datetime(2026, 11, 17, 7, 55, 0, tzinfo=UTC)
        self.assertEqual(
            parse("00:05:00", reference=late, zone=ZONE),
            datetime(2026, 11, 17, 8, 5, 0, tzinfo=UTC),
        )
        for text in ("25:00", "10:61", "soon", ""):
            self.assertIsNone(parse(text, reference=reference, zone=ZONE))
        self.assertIsNone(parse("10:10", reference=reference, zone=None))


class SummaryTests(unittest.TestCase):
    def rehearse(self, folder: Path, number: int, hour: int, *, inside: bool = True) -> int:
        durations = list(map(float, BUDGETS))
        start13, _end15 = window(durations)
        alert = start13 + 50 if inside else start13 - 60
        run = Run(folder, start=T0 + timedelta(hours=hour))
        return run.rehearsal(durations, alert_at=alert, planned_at=alert + 10, number=number)

    def summary(self, folder: Path) -> tuple[int, dict[str, Any]]:
        printed: list[str] = []
        code = timer.main(
            ["summary", "--results", str(folder)], env={}, clock=FakeClock(), echo=printed.append
        )
        report: dict[str, Any] = json.loads("\n".join(printed))
        return int(code), report

    def test_three_passing_rehearsals_give_3_of_3(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for number in (1, 2, 3):
                self.assertEqual(self.rehearse(folder, number, hour=number), 0)
            code, report = self.summary(folder)
        self.assertEqual(code, 0)
        self.assertEqual(report["verdict"], "pass")
        self.assertTrue(
            report["alert_clause"].startswith("3 of 3 rehearsals with the alert inside the window")
        )
        self.assertEqual(report["alert_clause_verdict"], "pass")
        self.assertEqual(report["totals_seconds"], [645.0, 645.0, 645.0])
        self.assertEqual(report["alert_offsets_seconds"], [-10.0, -10.0, -10.0])
        self.assertEqual([row["rehearsal"] for row in report["rehearsals"]], [1, 2, 3])

    def test_a_failed_and_a_missing_rehearsal_fail_the_summary(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self.rehearse(folder, 1, hour=1)
            self.rehearse(folder, 2, hour=2, inside=False)
            code, report = self.summary(folder)
        self.assertEqual(code, 1)
        self.assertTrue(report["alert_clause"].startswith("1 of 3 rehearsals"))
        self.assertEqual(report["alert_clause_verdict"], "fail")
        self.assertEqual(report["rehearsals"][2], {"rehearsal": 3, "recorded": False})
        self.assertEqual(report["rehearsals_passed"], "1 of 3")

    def test_a_later_run_of_the_same_number_supersedes_the_earlier_one(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self.rehearse(folder, 1, hour=1, inside=False)
            self.rehearse(folder, 1, hour=2)
            self.rehearse(folder, 2, hour=3)
            self.rehearse(folder, 3, hour=4)
            timer.main(
                ["run", "--rehearsal", "3", "--no-input", "--out-dir", name],
                env={},
                clock=FakeClock(T0 + timedelta(hours=5)),
                input_fn=None,
                echo=None,
            )
            (folder / "20261116T000000Z-rehearsal-9.jsonl").write_text("{broken", "utf-8")
            code, report = self.summary(folder)
        self.assertEqual(code, 0)
        self.assertEqual(len(report["superseded_runs"]), 1)
        self.assertEqual(report["superseded_runs"][0]["verdict"], "fail")
        self.assertEqual(report["ignored_runs"], 1)
        self.assertEqual(report["unreadable_files"], 1)


class AlertPlanTests(unittest.TestCase):
    def test_the_times_of_the_plan(self) -> None:
        slot = datetime(2026, 11, 16, 18, 10, 0, tzinfo=UTC)
        plan = timer.alert_plan(slot)
        expected = {
            "planned_alert": "2026-11-16T18:10:30Z",
            "recording_start": "2026-11-16T18:00:55Z",
            "window_start": "2026-11-16T18:09:30Z",
            "window_end": "2026-11-16T18:11:30Z",
            "lead_window_opens": "2026-11-16T18:09:00Z",
            "meeting_start": "2026-11-16T18:39:00Z",
            "create_before": "2026-11-16T17:55:00Z",
            "poll_minus_10": "2026-11-16T18:00:00Z",
            "poll_minus_5": "2026-11-16T18:05:00Z",
        }
        self.assertEqual({name: timer.utc_text(plan[name]) for name in expected}, expected)

    def test_the_slot_poll_is_the_first_one_inside_the_lead_window(self) -> None:
        slot = datetime(2026, 11, 16, 18, 10, 0, tzinfo=UTC)
        for phase in (0.0, 30.0, 59.0, timer.MAX_PHASE_SECONDS):
            plan = timer.alert_plan(slot, phase_seconds=phase, lead_minutes=30)
            poll = slot + timedelta(seconds=phase)
            earlier = poll - timedelta(minutes=5)
            with self.subTest(phase=phase):
                self.assertTrue(plan["lead_window_opens"] <= poll < plan["meeting_start"])
                self.assertLess(earlier, plan["lead_window_opens"])
                self.assertTrue(plan["window_start"] <= plan["planned_alert"] <= plan["window_end"])
                self.assertLess(plan["create_before"], plan["recording_start"])

    def test_the_command_prints_utc_and_desktop_times_the_same_way_each_time(self) -> None:
        argv = ["alert-plan", "--slot", "2026-11-16T18:10:00Z"]
        first: list[str] = []
        second: list[str] = []
        self.assertEqual(timer.main(argv, env={}, clock=FakeClock(), echo=first.append), 0)
        self.assertEqual(timer.main(argv, env={}, clock=FakeClock(), echo=second.append), 0)
        self.assertEqual(first, second)
        text = "\n".join(first)
        self.assertIn("2026-11-16T18:39:00Z (10:39:00 PST)", text)
        self.assertIn("2026-11-16T18:00:55Z (10:00:55 PST)", text)
        self.assertTrue(text.isascii())
        local: list[str] = []
        clock = FakeClock(datetime(2026, 11, 16, 17, 30, 0, tzinfo=UTC))
        argv_local = ["alert-plan", "--slot", "10:10"]
        self.assertEqual(timer.main(argv_local, env={}, clock=clock, echo=local.append), 0)
        self.assertEqual(local, first)

    def test_a_slot_off_the_watcher_grid_or_a_bad_option_is_refused(self) -> None:
        for extra in (
            ["--slot", "2026-11-16T18:12:00Z"],
            ["--slot", "2026-11-16T18:10:30Z"],
            ["--slot", "later"],
            ["--slot", "2026-11-16T18:10:00Z", "--phase", "200"],
            ["--slot", "2026-11-16T18:10:00Z", "--lead", "0"],
            ["--slot", "2026-11-16T18:10:00Z", "--target-offset", "800"],
            ["--slot", "2026-11-16T18:10:00Z", "--tz", "Not/AZone"],
        ):
            with self.subTest(extra=extra):
                code = timer.main(["alert-plan", *extra], env={}, clock=FakeClock(), echo=None)
                self.assertEqual(code, 2)


class NoWaitingTests(unittest.TestCase):
    """The timer never waits inside a loop and never pauses at all: it blocks on input."""

    def source(self) -> str:
        return SCRIPT.read_text(encoding="utf-8")

    def test_the_repository_scanner_finds_nothing(self) -> None:
        found = sleep_scan.scan_source(RELATIVE, self.source())
        self.assertEqual([str(item) for item in found], [])

    def test_nothing_is_found_with_settle_counted_as_a_sleep(self) -> None:
        tree = ast.parse(self.source(), RELATIVE)
        aliases = sleep_scan.name_aliases(tree)
        aliases["settle"] = "sleep"
        helpers = sleep_scan.blocking_helpers(tree, aliases)
        scanner = sleep_scan.LoopScanner(RELATIVE, aliases, helpers)
        scanner.visit(tree)
        self.assertEqual([str(item) for item in scanner.findings], [])

    def test_no_pause_is_called_anywhere(self) -> None:
        tree = ast.parse(self.source(), RELATIVE)
        called = {
            sleep_scan.callee_name(node.func, {})
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }
        self.assertEqual(called & {"sleep", "settle", "wait", "wait_for", "select"}, set())
        self.assertIsNone(re.search(r"\.sleep\(|settle\(", self.source()))

    def test_the_script_the_procedure_and_this_test_are_ascii(self) -> None:
        for path in (SCRIPT, ROOT / "deploy" / "m8-video-dry-run.md", Path(__file__)):
            with self.subTest(path=path.name):
                self.assertTrue(path.read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
