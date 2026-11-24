"""The container helper's commands, with Docker replaced by a recorder (a test double): Docker never runs."""

from __future__ import annotations

import contextlib
import io
import unittest
from collections.abc import Sequence

import pg_container
from pg_container import Completed

PINNED_IMAGE = "pgvector/pgvector:pg17@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd"


class Recorder:
    """Stands in for Docker: records each command and answers with the next return code of its list."""

    def __init__(self, returncodes: Sequence[int]) -> None:
        self.commands: list[list[str]] = []
        self._returncodes = list(returncodes)

    def __call__(self, command: Sequence[str]) -> Completed:
        self.commands.append(list(command))
        return Completed(self._returncodes.pop(0), "docker output")


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def run_main(argv: list[str], recorder: Recorder) -> tuple[int, str]:
    clock = FakeClock()
    output = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        code = pg_container.main(argv, recorder, clock.sleep, clock)
    return code, output.getvalue()


class ContainerTest(unittest.TestCase):
    def test_start_publishes_on_the_loopback_address_only_with_the_pinned_image(self) -> None:
        command = pg_container.start_command()
        self.assertEqual(command[command.index("--publish") + 1], "127.0.0.1:55431:5432")
        self.assertEqual(command[command.index("--name") + 1], "csci599-a4-m1-pg")
        self.assertEqual(command[-1], PINNED_IMAGE)
        self.assertIn("--rm", command)
        self.assertIn("POSTGRES_HOST_AUTH_METHOD=trust", command)

    def test_dry_run_prints_the_commands_and_runs_nothing(self) -> None:
        recorder = Recorder([])
        code, output = run_main(["start", "--dry-run"], recorder)
        self.assertEqual((code, recorder.commands), (0, []))
        self.assertIn("127.0.0.1:55431:5432", output)

    def test_start_waits_until_postgresql_answers_then_prints_the_export_line(self) -> None:
        recorder = Recorder([0, 2, 2, 0])
        code, output = run_main(["start"], recorder)
        self.assertEqual(code, 0)
        self.assertEqual(recorder.commands, [pg_container.start_command()] + [pg_container.ready_command()] * 3)
        self.assertIn(f"export {pg_container.DSN_ENV}={pg_container.DATABASE_URL}", output)

    def test_start_gives_up_when_postgresql_never_answers(self) -> None:
        recorder = Recorder([0] + [2] * 200)
        self.assertEqual(run_main(["start"], recorder)[0], 1)

    def test_start_reports_a_failed_docker_run(self) -> None:
        code, output = run_main(["start"], Recorder([125]))
        self.assertEqual(code, 1)
        self.assertIn("docker run failed", output)

    def test_stop_and_status_run_one_command_each(self) -> None:
        for action, command in (("stop", pg_container.stop_command()), ("status", pg_container.status_command())):
            with self.subTest(action=action):
                recorder = Recorder([0])
                self.assertEqual(run_main([action], recorder)[0], 0)
                self.assertEqual(recorder.commands, [command])


if __name__ == "__main__":
    unittest.main()
