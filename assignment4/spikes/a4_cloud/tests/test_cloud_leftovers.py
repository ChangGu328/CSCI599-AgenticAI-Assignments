"""After the teardown, every resource type is listed by name prefix and by label (the removal step of
the owner's approval), and the project-level bindings of the spike accounts are removed. The
teardown deletes the Cloud SQL instance first, tries every deletion even after a failure, skips one
only on gcloud's own not-found answer to its check, reports a check that did not run as a failure,
reports every failure and always writes its record, with the project number redacted."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from cloudspike import commands, leftovers, names, teardown
from cloudspike.steps import STOP_REASON_LIMIT, Context, Delete, StepError, describe_command_path

from .fakes import (
    PROJECT,
    PROJECT_NUMBER,
    FakeRunner,
    RaisingRunner,
    exactly,
    failed,
    gcloud_missing,
    left_in_part,
    ok,
)

SPIKE_LABELS = {"app": "csci599-a4", "purpose": "m1-spike"}
SPIKE_MEMBER = f"serviceAccount:csci599-a4-spike-desk@{PROJECT}.iam.gserviceaccount.com"
# What gcloud answers the read-only check of each resource type when the resource does not exist, in
# the forms its describe commands use (synthetic examples for these tests, not captured output).
NOT_FOUND_ANSWERS = {
    "gcloud.sql.instances.describe": "HTTPError 404: The Cloud SQL instance does not exist.",
    "gcloud.run.jobs.describe": "Cannot find job [{name}].",
    "gcloud.run.services.describe": "Cannot find service [{name}].",
    "gcloud.secrets.describe": "NOT_FOUND: Secret [projects/123/secrets/{name}] not found.",
    "gcloud.iam.service-accounts.describe": "NOT_FOUND: Unknown service account",
    "gcloud.artifacts.repositories.describe": "NOT_FOUND: Requested entity was not found.",
    "gcloud.storage.buckets.describe": "{name} not found: 404.",
}


def listing_runner(overrides: dict[tuple[str, ...], str]) -> FakeRunner:
    """Every listing prints an empty JSON list unless overridden."""
    runner = FakeRunner()
    for argv, stdout in overrides.items():
        runner.when(exactly(argv), ok(stdout))
    runner.when(lambda command: True, ok("[]"))
    return runner


class SurveyTests(unittest.TestCase):
    def test_an_empty_project_has_nothing_left(self) -> None:
        report = leftovers.survey(PROJECT, listing_runner({}))
        self.assertTrue(report["nothing_left"])
        self.assertEqual(len(report["types"]), 8)
        self.assertEqual(report["label"], "purpose=m1-spike")

    def test_reports_what_is_left_by_name_and_by_label(self) -> None:
        services = [
            {"metadata": {"name": "csci599-a4-spike-gate", "labels": SPIKE_LABELS}},
            {"metadata": {"name": "some-other-service", "labels": {}}},
        ]
        secrets = [{"name": "projects/123/secrets/renamed-but-labelled", "labels": SPIKE_LABELS}]
        buckets = [{"name": f"{PROJECT}_cloudbuild"}, {"name": "unrelated-bucket"}]
        policy = {"bindings": [{"role": "roles/cloudsql.client", "members": [SPIKE_MEMBER, "user:someone"]}]}
        runner = listing_runner(
            {
                commands.list_services(PROJECT): json.dumps(services),
                commands.list_secrets(PROJECT): json.dumps(secrets),
                commands.list_buckets(PROJECT): json.dumps(buckets),
                commands.project_policy(PROJECT): json.dumps(policy),
            }
        )
        report = leftovers.survey(PROJECT, runner)
        rows = {row["type"]: row for row in report["types"]}
        self.assertFalse(report["nothing_left"])
        self.assertEqual(rows["Cloud Run service"]["left_by_name"], ["csci599-a4-spike-gate"])
        self.assertEqual(rows["Cloud Run service"]["left_by_label"], ["csci599-a4-spike-gate"])
        self.assertEqual(rows["Secret Manager secret"]["left_by_name"], [])
        self.assertEqual(rows["Secret Manager secret"]["left_by_label"], ["renamed-but-labelled"])
        self.assertEqual(rows["Cloud Storage bucket"]["left_by_name"], [f"{PROJECT}_cloudbuild"])
        self.assertEqual(rows["Project IAM binding"]["left_by_name"], [f"roles/cloudsql.client {SPIKE_MEMBER}"])
        self.assertFalse(rows["Service account"]["takes_labels"])
        lines = leftovers.describe(report)
        self.assertIn("Cloud Run service: LEFT: csci599-a4-spike-gate", lines)
        self.assertIn("Cloud Run job: nothing left", lines)

    def test_a_failed_listing_means_unknown_not_empty(self) -> None:
        runner = FakeRunner().when(lambda command: command == commands.list_sql_instances(PROJECT), failed())
        runner.when(lambda command: True, ok("[]"))
        report = leftovers.survey(PROJECT, runner)
        self.assertFalse(report["nothing_left"])
        self.assertIn(
            "Cloud SQL instance: the listing failed, so it is unknown what is left", leftovers.describe(report)
        )

    def test_labels_of_cloud_sql_come_from_user_labels(self) -> None:
        instances = [{"name": "renamed-instance", "settings": {"userLabels": SPIKE_LABELS}}]
        runner = listing_runner({commands.list_sql_instances(PROJECT): json.dumps(instances)})
        rows = {row["type"]: row for row in leftovers.survey(PROJECT, runner)["types"]}
        self.assertEqual(rows["Cloud SQL instance"]["left_by_label"], ["renamed-instance"])


class BindingTests(unittest.TestCase):
    def test_finds_only_unconditional_bindings_of_spike_accounts(self) -> None:
        policy = {
            "bindings": [
                {"role": "roles/cloudsql.client", "members": [SPIKE_MEMBER, "user:someone"]},
                {"role": "roles/viewer", "members": [SPIKE_MEMBER], "condition": {"expression": "true"}},
            ]
        }
        self.assertEqual(teardown.spike_bindings(policy), [(SPIKE_MEMBER, "roles/cloudsql.client")])

    def test_the_revoke_step_removes_each_binding_found(self) -> None:
        policy = {"bindings": [{"role": "roles/cloudsql.client", "members": [SPIKE_MEMBER]}]}
        runner = FakeRunner().when(lambda command: command == commands.project_policy(PROJECT), ok(json.dumps(policy)))
        ctx = Context(runner=runner, out=io.StringIO(), live=True)
        teardown.RevokeProjectBindings("Remove bindings", PROJECT).apply(ctx)
        self.assertIn(commands.revoke_project_role(PROJECT, SPIKE_MEMBER, "roles/cloudsql.client"), runner.commands())

    def test_the_revoke_step_tries_every_binding_after_a_failed_one(self) -> None:
        roles = ("roles/cloudsql.client", "roles/logging.logWriter")
        policy = {"bindings": [{"role": role, "members": [SPIKE_MEMBER]} for role in roles]}
        first, second = (commands.revoke_project_role(PROJECT, SPIKE_MEMBER, role) for role in roles)
        runner = FakeRunner().when(exactly(commands.project_policy(PROJECT)), ok(json.dumps(policy)))
        runner.when(exactly(first), failed(stderr="ERROR: concurrent policy change"))
        ctx = Context(runner=runner, out=io.StringIO(), live=True)
        with self.assertRaises(StepError) as raised:
            teardown.RevokeProjectBindings("Remove bindings", PROJECT).apply(ctx)
        self.assertIn(second, runner.commands())
        self.assertIn("1 of 2 removals failed", str(raised.exception))


class TeardownRunTests(unittest.TestCase):
    def test_a_deletion_is_skipped_only_when_gcloud_answers_that_the_resource_does_not_exist(self) -> None:
        present, delete = commands.job_exists(PROJECT, names.SCHED), commands.delete_job(PROJECT, names.SCHED)
        job = "ERROR: (gcloud.run.jobs.describe)"
        cases = [
            (ok(names.SCHED), True),  # the resource exists: it is deleted
            (failed(stderr=f"{job} Cannot find job [{names.SCHED}]."), False),
            (failed(stderr=f"WARNING: a notice first\n{job} NOT_FOUND: Requested entity was not found."), False),
            # No proof of absence, so the deletion is tried:
            (failed(stderr=f"{job} PERMISSION_DENIED: the caller lacks a permission"), True),
            (failed(stderr=f"{job} NOT_FOUND: Project not found or permission denied."), True),
            (failed(stderr=f"{job} UNAVAILABLE: the route was not found; trace 404ab"), True),
            (failed(stderr="ERROR: (gcloud.run.services.describe) Cannot find service [x]."), True),  # another command
            (failed(stderr="ERROR: (gcloud) The configuration [x] does not exist."), True),  # gcloud's own setup
            (failed(stderr="ERROR: NOT_FOUND: Requested entity was not found."), True),  # no command named
            (gcloud_missing(), True),  # the runner's own message: the check did not run
            (failed(127, f"{job} Cannot find job [{names.SCHED}]."), True),  # a status that says it did not run
        ]
        for outcome, deleted in cases:
            runner = FakeRunner().when(exactly(present), outcome)
            ctx = Context(runner=runner, out=io.StringIO(), live=True)
            with self.subTest(stderr=outcome.stderr):
                with contextlib.suppress(StepError):  # a check that did not run is a failure; tested below
                    Delete("Delete it", delete, present=present).apply(ctx)
                self.assertEqual(delete in runner.commands(), deleted)
                statuses = [entry["status"] for entry in ctx.journal]
                self.assertEqual(statuses[-1], "deleted" if deleted else "already gone")

    def test_every_deletion_of_the_plan_is_skipped_on_gcloud_s_own_not_found_answer(self) -> None:
        deletions = [step for step in teardown.build_plan(PROJECT) if isinstance(step, Delete)]
        self.assertEqual(len(deletions), 14)
        for step in deletions:
            path = describe_command_path(step.present)
            assert path is not None, step.title
            name = step.present[step.present.index("describe") + 1]
            stderr = f"ERROR: ({path}) {NOT_FOUND_ANSWERS[path].format(name=name)}"
            runner = FakeRunner().when(exactly(step.present), failed(stderr=stderr))
            ctx = Context(runner=runner, out=io.StringIO(), live=True)
            with self.subTest(step=step.title):
                step.apply(ctx)
                self.assertNotIn(step.argv, runner.commands())
                self.assertEqual(ctx.journal[-1]["status"], "already gone")

    def test_a_check_that_did_not_run_is_a_failure_even_when_the_deletion_succeeds(self) -> None:
        present, delete = commands.job_exists(PROJECT, names.SCHED), commands.delete_job(PROJECT, names.SCHED)
        not_run = [
            gcloud_missing(),  # the live runner's own outcome
            failed(127, "gcloud: line 1: exec: python3: not found"),  # a shell's report of a missing tool
            failed(126, "gcloud: Permission denied"),
            failed(124, ""),
            failed(1, "command not found: gcloud"),  # the runner's message, whatever the status
        ]
        for check in not_run:
            for deletion in (ok(), gcloud_missing()):
                runner = FakeRunner().when(exactly(present), check).when(exactly(delete), deletion)
                ctx = Context(runner=runner, out=io.StringIO(), live=True)
                with self.subTest(check=check, deletion=deletion.returncode):
                    with self.assertRaises(StepError) as raised:
                        Delete("Delete it", delete, present=present).apply(ctx)
                    self.assertIn(delete, runner.commands())  # tried: nothing proves the job gone
                    self.assertIn(f"the check did not run (exit status {check.returncode})", str(raised.exception))
                    statuses = [entry["status"] for entry in ctx.journal]
                    self.assertEqual(statuses[0], f"check did not run (exit status {check.returncode})")
                    self.assertEqual(statuses[-1], "deleted" if deletion.ok else "failed with exit status 127")

    def test_with_gcloud_missing_every_step_is_a_reported_failure(self) -> None:
        runner = FakeRunner().when(lambda command: True, gcloud_missing())
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "teardown.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = teardown.main(["--project", PROJECT, "--live", "--record", str(path)], runner=runner)
            record = json.loads(path.read_text(encoding="ascii"))
        plan = teardown.build_plan(PROJECT)
        deletions = [step for step in plan if isinstance(step, Delete)]
        self.assertEqual(status, 1)
        self.assertEqual([failure["step"] for failure in record["failures"]], [step.title for step in plan])
        self.assertNotIn("already gone", [entry["status"] for entry in record["steps"]])
        for step in deletions:
            self.assertIn(step.argv, runner.commands())
        errors = {failure["step"]: failure["error"] for failure in record["failures"]}
        for step in deletions:
            self.assertIn("the check did not run (exit status 127)", errors[step.title])
            self.assertIn("command not found: gcloud", errors[step.title])
        self.assertTrue(record["complete"])  # every step was tried
        self.assertFalse(record["leftovers"]["nothing_left"])

    def test_the_error_of_an_unexpected_stop_is_redacted_before_it_is_cut(self) -> None:
        # The identifier starts a few characters before the 300th character of the message, or of the
        # whole error text: where a cut made before the redaction would leave its first characters.
        head = "RuntimeError: "
        for literal, before in ((PROJECT_NUMBER, 6), (PROJECT, 10)):
            for start in (STOP_REASON_LIMIT - before, STOP_REASON_LIMIT - before - len(head)):
                message = "w" * start + literal + " named by the failed call"
                runner = RaisingRunner("delete", RuntimeError(message))
                runner.when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
                with self.subTest(literal=literal, start=start), tempfile.TemporaryDirectory() as temporary:
                    path = Path(temporary) / "teardown.json"
                    argv = ["--project", PROJECT, "--live", "--record", str(path)]
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
                        teardown.main(argv, runner=runner)
                    text = path.read_text(encoding="ascii")
                    error = json.loads(text)["error"]
                    self.assertNotIn(literal, text)
                    self.assertFalse(left_in_part(error, literal), error[-20:])
                    self.assertTrue(error.startswith(f"{head}www"))
                    self.assertLessEqual(len(error), STOP_REASON_LIMIT)

    def test_the_cloud_sql_instance_is_deleted_first(self) -> None:
        first = teardown.build_plan(PROJECT)[0]
        self.assertIsInstance(first, Delete)
        assert isinstance(first, Delete)
        self.assertEqual(first.argv, commands.delete_sql_instance(PROJECT))

    def test_every_deletion_is_tried_after_a_failure_and_every_failure_is_recorded(self) -> None:
        stderr = f"ERROR: operation failed in project {PROJECT_NUMBER}; see {Path.home()}/.config/gcloud/logs/a.log"
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), ok(f"{PROJECT_NUMBER}\n"))
        runner.when(exactly(commands.delete_sql_instance(PROJECT)), failed(stderr=stderr))
        runner.when(exactly(commands.delete_job(PROJECT, names.SCHED)), failed(stderr="ERROR: execution running"))
        runner.when(exactly(commands.project_policy(PROJECT)), ok(json.dumps({"bindings": []})))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "teardown.json"
            argv = ["--project", PROJECT, "--live", "--record", str(path)]
            with contextlib.redirect_stdout(io.StringIO()) as out:
                status = teardown.main(argv, runner=runner)
            text = path.read_text(encoding="ascii")
        self.assertEqual(status, 1)
        done = runner.commands()
        later = [commands.delete_job(PROJECT, names.MIGRATE), commands.delete_build_bucket(PROJECT)]
        later += [commands.delete_service(PROJECT, service) for service in names.SERVICES]
        later += [commands.delete_secret(PROJECT, secret) for secret in names.SECRET_BY_ROLE.values()]
        later += [commands.delete_service_account(PROJECT, account) for account in names.SERVICE_ACCOUNTS]
        later.append(commands.delete_repository(PROJECT))
        for argv_later in later:
            self.assertIn(argv_later, done)
        self.assertIn(commands.list_sql_instances(PROJECT), done)  # the survey ran after the failures
        record = json.loads(text)
        self.assertEqual(len(record["failures"]), 2)
        self.assertTrue(record["complete"])  # every step was tried
        self.assertIsNotNone(record["leftovers"])
        self.assertNotIn(PROJECT_NUMBER, text)
        self.assertNotIn(str(Path.home()), text)
        self.assertIn("2 of", out.getvalue())

    def test_without_the_project_number_the_teardown_still_runs_and_redacts_long_numbers(self) -> None:
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), failed(stderr="ERROR: denied"))
        runner.when(
            exactly(commands.delete_sql_instance(PROJECT)), failed(stderr=f"ERROR: project {PROJECT_NUMBER} busy")
        )
        runner.when(exactly(commands.project_policy(PROJECT)), ok(json.dumps({"bindings": []})))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "teardown.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = teardown.main(["--project", PROJECT, "--live", "--record", str(path)], runner=runner)
            text = path.read_text(encoding="ascii")
        self.assertEqual(status, 1)
        self.assertIn(commands.delete_repository(PROJECT), runner.commands())
        self.assertNotIn(PROJECT_NUMBER, text)
        self.assertIn("project <number> busy", text)

    def test_without_the_project_number_a_number_glued_to_a_letter_is_redacted(self) -> None:
        # The Cloud SQL service agent's address glues the number to a letter; the address rule keeps
        # it, as it keeps every service identity, so the number rule must replace the number.
        agent = f"p{PROJECT_NUMBER}-ab12cd@gcp-sa-cloud-sql.iam.gserviceaccount.com"
        stderr = f"ERROR: (gcloud.sql.instances.delete) the service agent {agent} lacks a role"
        runner = FakeRunner().when(exactly(commands.project_number(PROJECT)), failed(stderr="ERROR: denied"))
        runner.when(exactly(commands.delete_sql_instance(PROJECT)), failed(stderr=stderr))
        runner.when(exactly(commands.project_policy(PROJECT)), ok(json.dumps({"bindings": []})))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "teardown.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = teardown.main(["--project", PROJECT, "--live", "--record", str(path)], runner=runner)
            text = path.read_text(encoding="ascii")
        self.assertEqual(status, 1)
        self.assertNotIn(PROJECT_NUMBER, text)
        self.assertIn("the service agent p<number>-ab12cd@gcp-sa-cloud-sql.iam.gserviceaccount.com", text)


if __name__ == "__main__":
    unittest.main()
