"""The T-DEP-06 restart drill (evals/release/restart_drill.py) with a fake Docker runner and fake probe readers.

No Docker command runs here; the evidence of T-DEP-06 is the drill's own report on the release-candidate images
(ADR 0040, item 5).

Checks: T-DEP-06
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from evals.release import restart_drill as rd  # noqa: E402

PROJECT = "csci599-a4-m10-test"
ENV = {"A4_COMPOSE_PROJECT": PROJECT, "PATH": "/usr/bin"}
VOLUME = f"{PROJECT}_db-data 2026-12-01T09:00:00Z"
COMPOSE = (
    "docker",
    "compose",
    "-p",
    PROJECT,
    "-f",
    "deploy/compose/compose.yaml",
    "-f",
    "deploy/compose/compose.db-port.yaml",
)
TICK_CONTAINER = f"{PROJECT}-tick-1"


def digest(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()


def probes(a2a: bool = False) -> list[dict[str, str]]:
    kinds = [*rd.PROBE_KINDS, rd.A2A_PROBE_KIND] if a2a else list(rd.PROBE_KINDS)
    return [{"kind": kind, "probe": f"{kind}-1", "sha256": digest(kind)} for kind in kinds]


def completion(a2a: bool = False, resends: int = 0, completed: bool = True) -> dict[str, Any]:
    kinds = ["parked_case", rd.A2A_PROBE_KIND] if a2a else ["parked_case"]
    return {"cases": [{"kind": k, "probe": f"{k}-1", "completed": completed} for k in kinds], "resends": resends}


class FakeDocker:
    """Answers the drill's commands; counts the steps so a test can change what a later read sees."""

    def __init__(
        self,
        *,
        unhealthy_after: str | None = None,
        volume_after_stack: str | None = None,
        tick_up_after: str | None = None,
        fail_stop: bool = False,
    ) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.unhealthy_after = unhealthy_after
        self.volume_after_stack = volume_after_stack
        self.tick_up_after = tick_up_after
        self.fail_stop = fail_stop
        self.tick = "running"
        self.last_step = ""
        self.t = 0.0

    def __call__(self, arguments: Sequence[str]) -> tuple[int, str]:
        argv = tuple(arguments)
        self.calls.append(argv)
        if argv[:3] == ("docker", "volume", "inspect"):
            if self.volume_after_stack and self.last_step == "up":
                return 0, self.volume_after_stack + "\n"
            return 0, VOLUME + "\n"
        if argv[:2] == ("docker", "inspect") and argv[-1] == TICK_CONTAINER:
            if self.tick == "absent":
                return 1, ""
            return 0, self.tick + "\n"
        if argv[:2] == ("docker", "inspect"):
            if self.unhealthy_after and self.last_step == self.unhealthy_after and argv[-1].endswith("-db-1"):
                return 0, "starting\n"
            return 0, "healthy\n"
        if argv[-2:] == ("stop", "tick"):
            if self.fail_stop:
                return 1, ""
            self.tick = "exited"
        elif argv[-1] == "tick" and "up" in argv:
            self.tick = "running"
        elif "restart" in argv:
            self.last_step = argv[-1]
        elif "down" in argv:
            self.last_step, self.tick = "down", "absent"
        elif "stack-up" in argv:
            self.last_step = "up"
        if self.tick_up_after and self.last_step == self.tick_up_after:
            self.tick = "running"
        return 0, ""

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def monotonic(self) -> float:
        return self.t


def run_drill(docker: FakeDocker, reader: Any = None, done: Any = None, a2a: bool = False) -> dict[str, Any]:
    return rd.drill(
        docker,
        ENV,
        reader or (lambda: probes(a2a)),
        done or (lambda: completion(a2a)),
        a2a_claimed=a2a,
        timeout=30.0,
        sleep=docker.sleep,
        monotonic=docker.monotonic,
        clock=lambda: "2026-12-01T09:00:00Z",
    )


def criteria(report: dict[str, Any]) -> dict[str, bool]:
    return {item["name"]: item["pass"] for item in report["criteria"]}


class StepsTest(unittest.TestCase):
    def test_the_five_steps_restart_each_container_then_recreate_the_stack_keeping_volumes(self) -> None:
        plan = rd.steps(PROJECT)
        self.assertEqual(
            [step.name for step in plan][:4], ["restart desk", "restart gate", "restart counterparty", "restart db"]
        )
        self.assertEqual(plan[0].commands, ((*COMPOSE, "restart", "desk"),))
        self.assertEqual(plan[3].commands, ((*COMPOSE, "restart", "db"),))
        self.assertEqual(plan[4].commands[0], (*COMPOSE, "down"))
        self.assertEqual(
            plan[4].commands[1], (sys.executable, "-m", "evals.release.probes", "stack-up", "--images", "production")
        )
        self.assertEqual(rd.volume_argv(PROJECT)[-1], f"{PROJECT}_db-data")
        self.assertEqual(rd.up_command("/keys/model.env")[-2:], ("--model-key-file", "/keys/model.env"))

    def test_no_drill_command_ever_removes_a_volume(self) -> None:
        for step in rd.steps(PROJECT, up=rd.up_command("/keys/model.env")):
            for command in step.commands:
                self.assertFalse(rd.removes_volumes(command), command)
                if "down" in command:
                    self.assertFalse({"-v", "--volumes"} & set(command))
        for removing in (
            (*COMPOSE, "down", "-v"),
            (*COMPOSE, "down", "--volumes"),
            (*COMPOSE, "down", "--remove-orphans", "-tv"),
            (*COMPOSE, "rm", "-fv", "db"),
            ("docker", "volume", "rm", f"{PROJECT}_db-data"),
            ("docker", "volume", "prune", "-f"),
        ):
            self.assertTrue(rd.removes_volumes(removing), removing)
        self.assertFalse(rd.removes_volumes(rd.volume_argv(PROJECT)))

    def test_the_probe_kinds_are_the_kinds_db_report_reads(self) -> None:
        from deploy import db_report

        self.assertEqual((*rd.PROBE_KINDS, rd.A2A_PROBE_KIND), tuple(db_report.PROBE_TABLES))
        self.assertEqual(rd.A2A_PROBE_KIND, "vendor_wait")

    def test_the_guard_refuses_before_the_runner_sees_the_command(self) -> None:
        docker = FakeDocker()
        call, issued = rd.guarded(docker)
        with self.assertRaises(rd.DrillError):
            call((*COMPOSE, "down", "-v"))
        self.assertEqual(docker.calls, [])
        self.assertEqual(issued, [])


class DrillTest(unittest.TestCase):
    def test_a_clean_drill_passes_every_criterion(self) -> None:
        docker = FakeDocker()
        report = run_drill(docker)
        self.assertTrue(report["pass"], report["criteria"])
        self.assertEqual(report["schema"], rd.SCHEMA)
        self.assertEqual(len(report["steps"]), 5)
        self.assertTrue(all(step["pass"] for step in report["steps"]))
        self.assertEqual(
            report["steps"][2]["probes"], {"n": 4, "equal": 4, "changed": [], "missing": [], "all_equal": True}
        )
        self.assertTrue(all(step["volume"] == VOLUME for step in report["steps"]))
        self.assertEqual(report["steps"][4]["commands"][1][0], Path(sys.executable).name)
        self.assertFalse(any(rd.removes_volumes(call) for call in docker.calls))
        self.assertNotIn(str(Path.home()), json.dumps(report))

    def test_while_a2a_is_claimed_the_vendor_wait_is_required(self) -> None:
        missing = run_drill(FakeDocker(), reader=lambda: probes(False), done=lambda: completion(False), a2a=True)
        self.assertFalse(missing["pass"])
        self.assertFalse(criteria(missing)[next(name for name in criteria(missing) if name.startswith("the probe"))])
        self.assertTrue(run_drill(FakeDocker(), a2a=True)["pass"])

    def test_a_changed_hash_after_a_step_fails_that_step(self) -> None:
        docker = FakeDocker()

        def reader() -> list[dict[str, str]]:
            found = probes()
            if docker.last_step == "db":
                found[3]["sha256"] = digest("changed")
            return found

        report = run_drill(docker, reader=reader)
        self.assertFalse(report["pass"])
        self.assertEqual([step["pass"] for step in report["steps"]], [True, True, True, False, True])
        self.assertEqual(report["steps"][3]["probes"]["changed"], [{"kind": "memory_fact", "probe": "memory_fact-1"}])

    def test_a_volume_recreated_by_the_stack_step_fails(self) -> None:
        report = run_drill(FakeDocker(volume_after_stack=f"{PROJECT}_db-data 2026-12-01T10:00:00Z"))
        self.assertFalse(report["pass"])
        self.assertFalse(report["steps"][4]["volume_kept"])

    def test_containers_that_stay_unhealthy_stop_the_drill(self) -> None:
        docker = FakeDocker(unhealthy_after="db")
        report = run_drill(docker)
        self.assertFalse(report["pass"])
        self.assertFalse(report["steps"][3]["pass"])
        self.assertEqual(report["steps"][3]["health"]["db"], "starting")
        self.assertEqual(
            report["steps"][4], {"step": "down without removing volumes, then up", "ran": False, "pass": False}
        )
        self.assertGreaterEqual(docker.t, 30.0)

    def test_an_incomplete_case_or_a_resend_fails(self) -> None:
        self.assertFalse(run_drill(FakeDocker(), done=lambda: completion(resends=1))["pass"])
        self.assertFalse(run_drill(FakeDocker(), done=lambda: completion(completed=False))["pass"])
        self.assertFalse(run_drill(FakeDocker(), done=lambda: {"cases": [], "resends": 0})["pass"])

    def test_a_repeated_probe_record_is_refused_and_the_tick_is_still_started_again(self) -> None:
        docker = FakeDocker()
        with self.assertRaises(rd.DrillError), contextlib.redirect_stderr(io.StringIO()):
            run_drill(docker, reader=lambda: probes() + probes()[:1])
        self.assertEqual(docker.calls[-1], (*COMPOSE, "up", "-d", "--no-deps", "--no-build", "tick"))
        self.assertEqual(docker.tick, "running")


class TickWindowTest(unittest.TestCase):
    """No tick may run between the first and the last probe read: it would complete the parked case and the wait."""

    def test_the_tick_is_stopped_before_the_first_read_and_started_after_the_last(self) -> None:
        docker = FakeDocker()
        reads: list[int] = []

        def reader() -> list[dict[str, str]]:
            self.assertNotEqual(docker.tick, "running")
            reads.append(len(docker.calls))
            return probes()

        def done() -> dict[str, Any]:
            self.assertEqual(docker.tick, "running")
            return completion()

        report = run_drill(docker, reader=reader, done=done)
        self.assertTrue(report["pass"], report["criteria"])
        stop = docker.calls.index((*COMPOSE, "stop", "tick"))
        start = docker.calls.index((*COMPOSE, "up", "-d", "--no-deps", "--no-build", "tick"))
        self.assertLess(stop, reads[0])
        self.assertGreater(start, reads[-1])
        self.assertEqual(len(reads), 6)
        self.assertEqual([step["tick"]["stopped"] for step in report["steps"]], [True] * 5)
        self.assertEqual(report["steps"][4]["tick"]["state"], "no container")
        self.assertTrue(criteria(report)[next(name for name in criteria(report) if name.startswith("no tick"))])

    def test_a_tick_running_after_a_step_fails_that_step_and_the_window(self) -> None:
        report = run_drill(FakeDocker(tick_up_after="up"))
        self.assertFalse(report["pass"])
        self.assertFalse(report["steps"][4]["pass"])
        self.assertEqual(report["steps"][4]["tick"], {"state": "running", "stopped": False})
        self.assertFalse(criteria(report)[next(name for name in criteria(report) if name.startswith("no tick"))])

    def test_a_tick_that_cannot_be_stopped_reads_nothing_and_is_started_again(self) -> None:
        docker = FakeDocker(fail_stop=True)
        reads: list[bool] = []

        def reader() -> list[dict[str, str]]:
            reads.append(True)
            return probes()

        report = run_drill(docker, reader=reader)
        self.assertFalse(report["pass"])
        self.assertEqual(reads, [])
        self.assertTrue(all(step["ran"] is False for step in report["steps"]))
        self.assertEqual(docker.calls[-1], (*COMPOSE, "up", "-d", "--no-deps", "--no-build", "tick"))

    def test_the_restored_tick_is_printed_when_it_fails(self) -> None:
        class NoStart(FakeDocker):
            def __call__(self, arguments: Sequence[str]) -> tuple[int, str]:
                if tuple(arguments)[-1] == "tick" and "up" in arguments:
                    self.calls.append(tuple(arguments))
                    return 1, ""
                return super().__call__(arguments)

        printed = io.StringIO()
        with contextlib.redirect_stderr(printed):
            report = run_drill(NoStart())
        self.assertFalse(report["pass"])
        self.assertIn("start it by hand", printed.getvalue())
        self.assertEqual(report["ticks"]["start"]["exit_status"], 1)


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "drill.json"
        module = types.ModuleType("m10_fake_probes")
        module.read_probes = lambda env: probes()  # type: ignore[attr-defined]
        module.completion = lambda env: completion()  # type: ignore[attr-defined]
        sys.modules["m10_fake_probes"] = module
        self.addCleanup(sys.modules.pop, "m10_fake_probes", None)

    def call(self, env: dict[str, str], docker: FakeDocker, factories: list[bool]) -> int:
        def factory(environment: Any) -> rd.Runner:
            factories.append(True)
            return docker

        printed = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=True),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(printed),
            mock.patch.object(rd, "POLL_SECONDS", 0.0),
        ):
            return rd.main(["--out", str(self.out), "--probe-module", "m10_fake_probes"], runner=factory)

    def test_the_default_project_is_refused_in_main(self) -> None:
        factories: list[bool] = []
        self.assertEqual(self.call({"PATH": "/usr/bin"}, FakeDocker(), factories), 2)
        self.assertEqual(factories, [])
        self.assertFalse(self.out.exists())

    def test_main_writes_a_new_report(self) -> None:
        docker = FakeDocker()
        self.assertEqual(self.call(dict(ENV), docker, []), 0)
        self.assertEqual(json.loads(self.out.read_text(encoding="ascii"))["check"], "T-DEP-06")
        self.assertEqual(self.call(dict(ENV), docker, []), 2)


if __name__ == "__main__":
    unittest.main()
