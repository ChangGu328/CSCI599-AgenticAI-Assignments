"""The executor of the deploy and teardown: dry run runs nothing, live stops at the first failure (or
keeps going for the teardown), transport and OS errors end a step rather than the script, existing
resources are skipped, generated secret values travel on standard input only, and the deploy record
is always written, with relative local paths and the project number redacted. The live runner tells
its own outcomes (a command not found, not executable or timed out) from a command's answer."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

import httpx
from cloudspike import commands, deploy, names
from cloudspike.evidence import ASSIGNMENT_DIR, project_redactor, render
from cloudspike.runner import NOT_EXECUTABLE, NOT_FOUND, Outcome, SubprocessRunner, shown
from cloudspike.steps import (
    IMAGE_REF,
    STOP_REASON_LIMIT,
    Command,
    Context,
    EnsureSecret,
    Step,
    StepError,
    decode_secret_payload,
    execute,
    journal_record,
)

from .fakes import (
    PROJECT,
    PROJECT_NUMBER,
    FakeRunner,
    RaisingRunner,
    exactly,
    failed,
    has,
    left_in_part,
    local_path,
    ok,
    starts,
)

DIGEST = f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4-spike/spike@sha256:{'ab' * 32}"
CONTEXT = Path("build/image")


def context(runner: FakeRunner, live: bool = True) -> tuple[Context, io.StringIO]:
    out = io.StringIO()
    return Context(runner=runner, out=out, live=live, sleep=lambda seconds: None), out


@dataclass(frozen=True)
class Raising:
    """A step double whose apply raises the given error."""

    title: str
    error: Exception

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")

    def apply(self, ctx: Context) -> None:
        raise self.error


class DryRunTests(unittest.TestCase):
    def test_prints_every_command_with_the_project_and_runs_nothing(self) -> None:
        runner = FakeRunner()
        ctx, out = context(runner, live=False)
        steps = deploy.build_plan(PROJECT, CONTEXT)
        self.assertEqual(execute(steps, ctx), 0)
        self.assertEqual(runner.calls, [])
        printed = out.getvalue()
        self.assertIn("Dry run: nothing below is run", printed)
        for step in steps:
            if isinstance(step, Command):
                self.assertIn(shown(step.argv), printed)
        self.assertIn(f"--project={PROJECT}", printed)


class LiveRunTests(unittest.TestCase):
    def test_stops_when_billing_is_not_enabled(self) -> None:
        runner = FakeRunner().when(starts("gcloud", "billing"), ok("False\n"))
        ctx, out = context(runner)
        status = execute(deploy.build_plan(PROJECT, CONTEXT), ctx)
        self.assertEqual(status, 1)
        self.assertEqual(len(runner.calls), 1)
        self.assertIn("expected the output 'True'", out.getvalue())
        self.assertEqual(ctx.journal[-1]["status"], "stopped")
        self.assertFalse(ctx.finished)

    def test_a_failed_command_stops_the_run(self) -> None:
        runner = FakeRunner().when(starts("gcloud", "services", "enable"), failed(stderr="ERROR: no permission"))
        runner.when(starts("gcloud", "billing"), ok("True"))
        ctx, out = context(runner)
        self.assertEqual(execute(deploy.build_plan(PROJECT, CONTEXT), ctx), 1)
        self.assertEqual(len(runner.calls), 2)
        self.assertIn("ERROR: no permission", out.getvalue())

    def test_an_existing_resource_is_skipped(self) -> None:
        create = ("gcloud", "create-something")
        runner = FakeRunner().when(has("describe-something"), ok("found"))
        ctx, _ = context(runner)
        Command("Create it", create, exists=("gcloud", "describe-something")).apply(ctx)
        self.assertNotIn(create, runner.commands())
        self.assertEqual(ctx.journal[-1]["status"], "exists")

    def test_the_image_placeholder_is_filled_from_the_captured_digest(self) -> None:
        runner = FakeRunner().when(has("describe-image"), ok(DIGEST + "\n"))
        ctx, _ = context(runner)
        Command("Read the digest", ("gcloud", "describe-image"), capture="image").apply(ctx)
        Command("Deploy", ("gcloud", "run", "deploy", f"--image={IMAGE_REF}")).apply(ctx)
        self.assertIn(("gcloud", "run", "deploy", f"--image={DIGEST}"), runner.commands())

    def test_a_capture_that_prints_nothing_is_an_error(self) -> None:
        ctx, _ = context(FakeRunner())
        with self.assertRaises(StepError):
            Command("Read the digest", ("gcloud", "describe-image"), capture="image").apply(ctx)


class StepErrorTests(unittest.TestCase):
    """Transport and OS errors end their step and are journaled; they never escape the executor."""

    def test_an_os_error_ends_the_step_and_is_journaled(self) -> None:
        ctx, out = context(FakeRunner())
        status = execute([Raising("Stage the build context", PermissionError(13, "Permission denied"))], ctx)
        self.assertEqual(status, 1)
        self.assertEqual(ctx.journal[-1]["status"], "stopped")
        self.assertIn("PermissionError", str(ctx.journal[-1]["error"]))
        self.assertEqual(len(ctx.failures), 1)
        self.assertIn("stopped: Stage the build context", out.getvalue())

    def test_a_transport_error_ends_the_step(self) -> None:
        ctx, _ = context(FakeRunner())
        self.assertEqual(execute([Raising("Call an API", httpx.ConnectError("unreachable"))], ctx), 1)
        self.assertIn("ConnectError", str(ctx.failures[0]["error"]))

    def test_keep_going_tries_every_step_and_reports_every_failure(self) -> None:
        runner = FakeRunner()
        ctx, out = context(runner)
        steps: list[Step] = [
            Raising("First", StepError("First: exit status 1")),
            Command("Second", ("gcloud", "second")),
            Raising("Third", OSError("disk")),
        ]
        self.assertEqual(execute(steps, ctx, keep_going=True), 1)
        self.assertIn(("gcloud", "second"), runner.commands())
        self.assertEqual([failure["step"] for failure in ctx.failures], ["First", "Third"])
        self.assertEqual((ctx.steps_attempted, ctx.steps_total), (3, 3))
        self.assertTrue(ctx.finished)
        self.assertIn("2 of 3 steps failed", out.getvalue())

    def test_the_build_failure_names_the_compute_engine_api_when_it_is_the_cause(self) -> None:
        build = next(
            step
            for step in deploy.build_plan(PROJECT, CONTEXT)
            if isinstance(step, Command) and step.title == "Build the image with Cloud Build"
        )
        stderr = "ERROR: (gcloud.builds.submit) Compute Engine API has not been used in project 1 or it is disabled"
        ctx, _ = context(FakeRunner().when(starts("gcloud", "builds", "submit"), failed(stderr=stderr)))
        with self.assertRaises(StepError) as raised:
            build.apply(ctx)
        self.assertIn("Hint:", str(raised.exception))
        self.assertIn(commands.COMPUTE_API, str(raised.exception))
        other = FakeRunner().when(starts("gcloud", "builds", "submit"), failed(stderr="ERROR: quota exceeded"))
        ctx, _ = context(other)
        with self.assertRaises(StepError) as raised:
            build.apply(ctx)
        self.assertNotIn("Hint:", str(raised.exception))


class SecretTests(unittest.TestCase):
    def test_a_new_secret_gets_a_generated_value_on_standard_input_only(self) -> None:
        runner = FakeRunner().when(starts("gcloud", "secrets", "describe"), failed())
        ctx, out = context(runner)
        EnsureSecret("Create the secret", PROJECT, "csci599-a4-spike-db-migrate", keep_as="migrate").apply(ctx)
        command, value = runner.calls[-1]
        self.assertEqual(command[:3], ("gcloud", "secrets", "create"))
        self.assertIn("--data-file=-", command)
        self.assertIsNotNone(value)
        assert value is not None
        self.assertEqual(len(value), 43)
        self.assertEqual(ctx.secrets["migrate"], value)
        self.assertFalse(any(value in argument for argument in command))
        self.assertNotIn(value, out.getvalue())
        self.assertNotIn(value, json.dumps(ctx.journal))
        self.assertNotIn(value, repr(ctx))

    def test_an_existing_secret_is_read_back_into_memory_when_a_later_step_needs_it(self) -> None:
        stored = "stored-value-for-tests"
        payload = base64.urlsafe_b64encode(stored.encode()).decode().rstrip("=")
        runner = FakeRunner().when(starts("gcloud", "secrets", "versions", "access"), ok(payload + "\n"))
        ctx, _ = context(runner)
        EnsureSecret("Create the secret", PROJECT, "csci599-a4-spike-db-migrate", keep_as="migrate").apply(ctx)
        self.assertEqual(ctx.secrets["migrate"], stored)
        self.assertFalse(any(command[:3] == ("gcloud", "secrets", "create") for command in runner.commands()))

    def test_an_undecodable_payload_is_an_error(self) -> None:
        with self.assertRaises(StepError):
            decode_secret_payload("%%%")


def sqladmin(bodies: list[dict[str, str]]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/users"):
            return httpx.Response(200, json={"items": [{"name": "postgres"}]})
        if request.method == "POST":
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"name": "op-1", "status": "PENDING"})
        return httpx.Response(200, json={"name": "op-1", "status": "DONE"})

    return httpx.MockTransport(answer)


class FullDeployTests(unittest.TestCase):
    """A live deploy against fakes: every step runs once, in order, and no secret value leaks."""

    def test_fresh_project(self) -> None:
        runner = FakeRunner()
        runner.when(starts("gcloud", "billing"), ok("True\n"))
        runner.when(starts("gcloud", "artifacts", "docker", "images", "describe"), ok(DIGEST))
        runner.when(starts("gcloud", "auth", "print-access-token"), ok("fake-access-for-tests\n"))
        runner.when(has("describe"), failed())  # every other describe: the resource does not exist yet
        bodies: list[dict[str, str]] = []
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ctx, out = context(runner)
            ctx.http_factory = lambda: httpx.Client(transport=sqladmin(bodies))
            status = execute(deploy.build_plan(PROJECT, CONTEXT, root), ctx)
            self.assertEqual(status, 0, out.getvalue())
            self.assertTrue((root / CONTEXT / "Dockerfile").is_file())
            self.assertTrue((root / CONTEXT / "cloudspike" / "service.py").is_file())
            self.assertFalse(list((root / CONTEXT).rglob("*.md")))
        generated = {stdin for _, stdin in runner.calls if stdin is not None}
        self.assertEqual(len(generated), len(names.SECRET_BY_ROLE))
        self.assertEqual(len(bodies), 1)
        self.assertIn(bodies[0]["password"], generated)
        self.assertEqual(bodies[0]["name"], names.ROLE_MIGRATE)
        deployed = [command for command in runner.commands() if command[1:3] == ("run", "deploy")]
        self.assertTrue(all(f"--image={DIGEST}" in command for command in deployed))
        record = render(journal_record("deploy", ctx, status), project_redactor(PROJECT, PROJECT_NUMBER))
        for value in generated:
            self.assertNotIn(value, out.getvalue())
            self.assertNotIn(value, record)
            self.assertFalse(any(value in argument for command in runner.commands() for argument in command))
        self.assertNotIn(PROJECT, record)
        self.assertTrue(json.loads(record)["complete"])


class RecordPathTests(unittest.TestCase):
    """No absolute local path or home directory enters a command, a printed plan or a record."""

    def test_the_default_plan_names_only_paths_relative_to_the_assignment_directory(self) -> None:
        steps = deploy.build_plan(PROJECT)
        stage = next(step for step in steps if isinstance(step, deploy.StageBuildContext))
        build = next(step for step in steps if isinstance(step, Command) and step.argv[1:3] == ("builds", "submit"))
        relative = "spikes/a4_cloud/build/image"
        self.assertIn(relative, build.argv)
        self.assertIn(f"{relative}/requirements.txt", stage.export_command())
        for argument in (*build.argv, *stage.export_command()):
            self.assertFalse(argument.startswith("/"), argument)
            self.assertNotIn(str(ASSIGNMENT_DIR), argument)
        ctx, out = context(FakeRunner(), live=False)
        execute(steps, ctx)
        self.assertNotIn(str(ASSIGNMENT_DIR), out.getvalue())
        self.assertNotIn(str(Path.home()), out.getvalue())

    def test_the_deploy_record_holds_no_absolute_path(self) -> None:
        stderr = "\n".join(
            [
                f"Uploading tarball of [{ASSIGNMENT_DIR}/spikes/a4_cloud/build/image] to [gs://x_cloudbuild/s.tgz]",
                f"Creating temporary archive at {local_path('var', 'folders', 'ab', 'T', 'tmp1', 'file.tgz')}",
                f"ERROR: build failed; see {Path.home()}/.config/gcloud/logs/2026.11.20/run.log",
            ]
        )
        runner = FakeRunner()
        runner.when(starts("gcloud", "billing"), ok("True\n"))
        runner.when(starts("gcloud", "builds", "submit"), failed(stderr=stderr))
        with tempfile.TemporaryDirectory() as temporary:
            ctx, _ = context(runner)
            status = execute(deploy.build_plan(PROJECT, CONTEXT, Path(temporary)), ctx)
            text = render(journal_record("deploy", ctx, status), project_redactor(PROJECT, PROJECT_NUMBER))
            self.assertNotIn(temporary, text)
        self.assertEqual(status, 1)
        self.assertNotIn(str(ASSIGNMENT_DIR), text)
        self.assertNotIn(str(Path.home()), text)
        self.assertNotIn(local_path("var", "folders"), text)
        self.assertIn("[spikes/a4_cloud/build/image]", text)
        self.assertIn("<home>/.config/gcloud/logs", text)
        self.assertIn("gs://x_cloudbuild/s.tgz", text)
        self.assertIn("--output-file build/image/requirements.txt", text)


class RunnerTests(unittest.TestCase):
    """The live runner makes up the outcome of a command that cannot run, and Outcome.ran tells such
    an outcome, or a shell's report of one, from a command's own answer. The only commands run here
    are a name that no system has and an empty file without the execute permission."""

    def test_a_missing_command_gets_an_outcome_the_runner_made_up(self) -> None:
        name = "cloudspike-test-command-that-does-not-exist"
        outcome = SubprocessRunner().run((name, "--version"))
        self.assertEqual(
            (outcome.returncode, outcome.stdout, outcome.stderr), (NOT_FOUND, "", f"command not found: {name}")
        )
        self.assertTrue(outcome.synthesized)
        self.assertFalse(outcome.ran)
        self.assertFalse(Outcome(1, "", outcome.stderr).ran)  # the runner's message, whatever the status

    def test_a_file_that_is_not_executable_gets_an_outcome_the_runner_made_up(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            (Path(temporary) / "not-executable").write_text("", encoding="ascii")
            outcome = SubprocessRunner(cwd=Path(temporary)).run(("./not-executable",))
        self.assertEqual(outcome.returncode, NOT_EXECUTABLE)
        self.assertTrue(outcome.stderr.startswith("could not run ./not-executable: "), outcome.stderr)
        self.assertFalse(outcome.ran)
        self.assertFalse(Outcome(1, "", outcome.stderr).ran)

    def test_ran_tells_a_command_s_answer_from_a_command_that_did_not_run(self) -> None:
        cases = [
            (Outcome(0, "found", ""), True),
            (Outcome(1, "", "ERROR: (gcloud.run.jobs.describe) Cannot find job [x]."), True),
            (Outcome(2, "", "ERROR: (gcloud) Invalid choice: 'x'."), True),
            (Outcome(1, "", "ERROR: (gcloud.secrets.describe) it says command not found: gcloud in a line"), True),
            (Outcome(127, "", "gcloud: line 1: exec: python3: not found"), False),  # a shell's report
            (Outcome(126, "", "gcloud: Permission denied"), False),
            (Outcome(124, "", ""), False),
            (Outcome(1, "", "command not found: gcloud"), False),
            (Outcome(1, "", "timed out after 4000 seconds\n"), False),
            (Outcome(1, "", "could not run gcloud: PermissionError"), False),
        ]
        for outcome, ran in cases:
            with self.subTest(outcome=outcome):
                self.assertIs(outcome.ran, ran)


class DeployMainTests(unittest.TestCase):
    """deploy.main writes its record whatever happens, with the project number redacted."""

    def live(self, runner: FakeRunner, record: Path) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return deploy.main(["--project", PROJECT, "--live", "--record", str(record)], runner=runner)

    def test_the_record_redacts_the_project_number_and_marks_an_early_stop(self) -> None:
        stderr = (
            f"ERROR: API run.googleapis.com has not been used in project {PROJECT_NUMBER} before; "
            f"the build account {PROJECT_NUMBER}-compute@developer.gserviceaccount.com lacks a role"
        )
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
        runner.when(starts("gcloud", "billing"), ok("True\n"))
        runner.when(starts("gcloud", "services", "enable"), failed(stderr=stderr))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "deploy.json"
            self.assertEqual(self.live(runner, path), 1)
            text = path.read_text(encoding="ascii")
        self.assertNotIn(PROJECT_NUMBER, text)
        self.assertNotIn(PROJECT, text)
        self.assertIn("<project-number>-compute@developer.gserviceaccount.com", text)
        record = json.loads(text)
        self.assertFalse(record["complete"])
        self.assertEqual(len(record["failures"]), 1)

    def test_without_the_project_number_nothing_is_created_and_the_record_is_written(self) -> None:
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), failed(stderr="ERROR: denied"))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "deploy.json"
            self.assertEqual(self.live(runner, path), 1)
            record = json.loads(path.read_text(encoding="ascii"))
        self.assertEqual(runner.commands(), [commands.project_number(PROJECT)])
        self.assertFalse(record["complete"])
        self.assertIn("Read the project number", record["error"])

    def test_an_unexpected_error_still_writes_the_record_and_propagates(self) -> None:
        runner = RaisingRunner("enable", RuntimeError("a defect"))
        runner.when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
        runner.when(starts("gcloud", "billing"), ok("True\n"))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "deploy.json"
            with self.assertRaises(RuntimeError):
                self.live(runner, path)
            record = json.loads(path.read_text(encoding="ascii"))
        self.assertFalse(record["complete"])
        self.assertEqual(record["error"], "RuntimeError: a defect")

    def test_the_error_of_an_unexpected_stop_is_redacted_before_it_is_cut(self) -> None:
        # The identifier starts a few characters before the 300th character of the message, or of the
        # whole error text: where a cut made before the redaction would leave its first characters.
        head = "RuntimeError: "
        for literal, before in ((PROJECT_NUMBER, 6), (PROJECT, 10)):
            for start in (STOP_REASON_LIMIT - before, STOP_REASON_LIMIT - before - len(head)):
                message = "w" * start + literal + " named by the failed call"
                runner = RaisingRunner("enable", RuntimeError(message))
                runner.when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
                runner.when(starts("gcloud", "billing"), ok("True\n"))
                with self.subTest(literal=literal, start=start), tempfile.TemporaryDirectory() as temporary:
                    path = Path(temporary) / "deploy.json"
                    with self.assertRaises(RuntimeError):
                        self.live(runner, path)
                    text = path.read_text(encoding="ascii")
                    error = json.loads(text)["error"]
                    self.assertNotIn(literal, text)
                    self.assertFalse(left_in_part(error, literal), error[-20:])
                    self.assertTrue(error.startswith(f"{head}www"))
                    self.assertLessEqual(len(error), STOP_REASON_LIMIT)


if __name__ == "__main__":
    unittest.main()
