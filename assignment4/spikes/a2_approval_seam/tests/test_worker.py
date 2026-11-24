"""The worker's tracer, crash hook and start-up check. No database is opened."""

from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from typing import NoReturn

import worker
from seam import CrashPoint, Phase


class ExitCalledError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def raise_exit(code: int) -> NoReturn:
    raise ExitCalledError(code)


class WorkerTest(unittest.TestCase):
    def test_tracer_writes_each_node_entry_as_one_json_line(self) -> None:
        """Checks: T-GATE-90"""
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            worker.JsonLineTracer(Phase.RESUME).node_entered("await_decision", "case-1")
        self.assertEqual(
            json.loads(output.getvalue()),
            {"event": "node", "node": "await_decision", "case_id": "case-1", "phase": "resume", "pid": os.getpid()},
        )

    def test_crash_hook_passes_other_points_and_waits_at_its_own(self) -> None:
        """Checks: T-GATE-11"""
        hook = worker.StopAtCrashPoint(CrashPoint.DURING_RESUME, io.StringIO(""), raise_exit)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            hook.reached(CrashPoint.BEFORE_RESUME_DELIVERY)
            self.assertEqual(output.getvalue(), "")
            with self.assertRaises(ExitCalledError) as stopped:
                hook.reached(CrashPoint.DURING_RESUME)
        self.assertEqual(stopped.exception.code, worker.EXIT_NOT_KILLED)
        self.assertEqual(json.loads(output.getvalue())["point"], CrashPoint.DURING_RESUME.value)

    def test_main_without_a_connection_string_exits_before_it_connects(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = worker.main(["--schema", "a2_spike_000000000000", "inspect", "--case", "case-1"], environ={})
        self.assertEqual(code, worker.EXIT_NO_DSN)
        self.assertIn(worker.DSN_ENV, errors.getvalue())

    def test_parse_args_refuses_an_unknown_crash_point(self) -> None:
        """Checks: T-GATE-11"""
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            worker.parse_args(["--schema", "a2_spike_000000000000", "--crash-at", "nowhere", "start", "--case", "c"])


if __name__ == "__main__":
    unittest.main()
