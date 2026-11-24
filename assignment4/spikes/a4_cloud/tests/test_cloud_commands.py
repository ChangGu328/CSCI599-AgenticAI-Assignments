"""The deploy creates exactly the approved resources with explicit cost flags, and the teardown
removes all of them (the removal step of the owner's go-ahead, and the cost rule); the spike probes run on them."""

from __future__ import annotations

import unittest
from pathlib import Path

from cloudspike import commands, deploy, names, teardown
from cloudspike.steps import Command, Delete, EnsureSecret, Step

from .fakes import PROJECT

# (name, kind) of every resource the owner approved.
APPROVED = {
    ("csci599-a4-spike-sql", "Cloud SQL instance"),
    ("csci599-a4-spike-desk", "Cloud Run service"),
    ("csci599-a4-spike-gate", "Cloud Run service"),
    ("csci599-a4-spike-migrate", "Cloud Run job"),
    ("csci599-a4-spike-sched", "Cloud Run job"),
    ("csci599-a4-spike-desk", "service account"),
    ("csci599-a4-spike-gate", "service account"),
    ("csci599-a4-spike-sched", "service account"),
    ("csci599-a4-spike-migrate", "service account"),
    ("csci599-a4-spike-db-migrate", "secret"),
    ("csci599-a4-spike-db-desk-rw", "secret"),
    ("csci599-a4-spike-db-gate-rw", "secret"),
    ("csci599-a4-spike", "repository"),
}
LABELS = "--labels=app=csci599-a4,purpose=m1-spike"


def created(steps: list[Step]) -> set[tuple[str, str]]:
    found = set()
    for step in steps:
        if isinstance(step, EnsureSecret):
            found.add((step.secret, "secret"))
        if not isinstance(step, Command):
            continue
        argv = step.argv
        if argv[1:4] == ("iam", "service-accounts", "create"):
            found.add((argv[4], "service account"))
        elif argv[1:4] == ("artifacts", "repositories", "create"):
            found.add((argv[4], "repository"))
        elif argv[1:5] == ("beta", "sql", "instances", "create"):
            found.add((argv[5], "Cloud SQL instance"))
        elif argv[1:3] == ("run", "deploy"):
            found.add((argv[3], "Cloud Run service"))
        elif argv[1:4] == ("run", "jobs", "deploy"):
            found.add((argv[4], "Cloud Run job"))
    return found


def deleted(steps: list[Step]) -> set[tuple[str, str]]:
    found = set()
    for step in steps:
        if not isinstance(step, Delete):
            continue
        argv = step.argv
        if argv[1:4] == ("run", "jobs", "delete"):
            found.add((argv[4], "Cloud Run job"))
        elif argv[1:4] == ("run", "services", "delete"):
            found.add((argv[4], "Cloud Run service"))
        elif argv[1:4] == ("sql", "instances", "delete"):
            found.add((argv[4], "Cloud SQL instance"))
        elif argv[1:3] == ("secrets", "delete"):
            found.add((argv[3], "secret"))
        elif argv[1:4] == ("iam", "service-accounts", "delete"):
            found.add((argv[4].split("@", 1)[0], "service account"))
        elif argv[1:4] == ("artifacts", "repositories", "delete"):
            found.add((argv[4], "repository"))
    return found


def all_commands(steps: list[Step]) -> list[tuple[str, ...]]:
    found = []
    for step in steps:
        if isinstance(step, Command):
            found.append(step.argv)
            if step.exists is not None:
                found.append(step.exists)
        elif isinstance(step, EnsureSecret):
            found += [
                commands.secret_exists(PROJECT, step.secret),
                commands.create_secret(PROJECT, step.secret),
                commands.access_secret(PROJECT, step.secret),
            ]
    return found


class DeployPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.steps = deploy.build_plan(PROJECT, Path("build/image"))

    def test_creates_exactly_the_approved_resources(self) -> None:
        self.assertEqual(created(self.steps), APPROVED)

    def test_every_resource_carries_the_prefix(self) -> None:
        for name, _ in created(self.steps):
            self.assertTrue(name.startswith(names.PREFIX), name)

    def test_the_compute_engine_api_is_not_enabled_by_default(self) -> None:
        enable = commands.enable_apis(PROJECT)
        self.assertNotIn(commands.COMPUTE_API, enable)
        for api in ("run.googleapis.com", "sqladmin.googleapis.com", "cloudbuild.googleapis.com"):
            self.assertIn(api, enable)

    def test_billing_is_checked_before_anything_is_created(self) -> None:
        first = self.steps[0]
        self.assertIsInstance(first, Command)
        assert isinstance(first, Command)
        self.assertEqual(first.argv[:4], ("gcloud", "billing", "projects", "describe"))
        self.assertEqual(first.expect, "True")

    def test_the_image_is_built_before_the_cloud_sql_instance_exists(self) -> None:
        titles = [step.title for step in self.steps]
        build = titles.index("Build the image with Cloud Build")
        sql = next(index for index, title in enumerate(titles) if title.startswith("Create the Cloud SQL instance"))
        self.assertLess(build, sql)

    def test_the_project_appears_once_per_command_and_only_as_given(self) -> None:
        for argv in all_commands(self.steps):
            mentions = [arg for arg in argv if arg in (PROJECT, f"--project={PROJECT}")]
            self.assertEqual(len(mentions), 1, argv)

    def test_no_password_travels_as_an_argument(self) -> None:
        for argv in all_commands(self.steps):
            for argument in argv:
                self.assertFalse(argument.startswith(("--password", "--root-password", "--prompt-for-password")))

    def test_every_labelled_create_carries_both_labels(self) -> None:
        for step in self.steps:
            if isinstance(step, Command) and any(
                step.argv[1:4] == prefix
                for prefix in (("artifacts", "repositories", "create"), ("run", "jobs", "deploy"))
            ):
                self.assertIn(LABELS, step.argv)
        self.assertIn(LABELS, commands.create_sql_instance(PROJECT))
        self.assertIn(LABELS, commands.create_secret(PROJECT, "csci599-a4-spike-db-migrate"))
        for service in names.SERVICES:
            self.assertIn(LABELS, commands.deploy_service(PROJECT, service, "image"))


class CostFlagTests(unittest.TestCase):
    def test_cloud_sql_spells_out_every_cost_flag(self) -> None:
        argv = commands.create_sql_instance(PROJECT)
        for flag in (
            "--database-version=POSTGRES_17",
            "--edition=ENTERPRISE",
            "--tier=db-f1-micro",
            "--availability-type=ZONAL",
            "--storage-type=SSD",
            "--storage-size=10",
            "--no-backup",
            "--no-storage-auto-increase",
            "--no-final-backup",
            "--no-retain-backups-on-delete",
            "--region=us-central1",
        ):
            self.assertEqual(argv.count(flag), 1, flag)
        self.assertEqual(argv[:5], ("gcloud", "beta", "sql", "instances", "create"))

    def test_services_use_request_based_billing_and_deny_unauthenticated_calls(self) -> None:
        for service in names.SERVICES:
            argv = commands.deploy_service(PROJECT, service, "image")
            for flag in ("--cpu-throttling", "--min-instances=0", "--no-allow-unauthenticated", "--invoker-iam-check"):
                self.assertIn(flag, argv)
            self.assertNotIn("--no-cpu-throttling", argv)
            self.assertNotIn("--allow-unauthenticated", argv)
            maximum = next(arg for arg in argv if arg.startswith("--max-instances="))
            self.assertLessEqual(int(maximum.split("=")[1]), 3)
            self.assertIn(f"--service-account={names.service_account_email(service, PROJECT)}", argv)

    def test_each_service_reads_only_its_own_database_secret(self) -> None:
        desk = commands.deploy_service(PROJECT, names.DESK, "image")
        gate = commands.deploy_service(PROJECT, names.GATE, "image")
        self.assertIn("--set-secrets=SPIKE_DB_PASSWORD=csci599-a4-spike-db-desk-rw:latest", desk)
        self.assertIn("--set-secrets=SPIKE_DB_PASSWORD=csci599-a4-spike-db-gate-rw:latest", gate)
        readers = {(secret, account) for secret, account in deploy.SECRET_READERS}
        self.assertNotIn((names.SECRET_BY_ROLE[names.ROLE_GATE], names.DESK), readers)
        self.assertNotIn((names.SECRET_BY_ROLE[names.ROLE_MIGRATE], names.DESK), readers)

    def test_pool_ceilings_keep_three_connections_per_instance(self) -> None:
        for psycopg_pool, task_store_pool in commands.POOLS_OF_SERVICE.values():
            self.assertEqual(psycopg_pool + task_store_pool, 3)


class TeardownPlanTests(unittest.TestCase):
    def test_removes_everything_the_deploy_creates(self) -> None:
        created_set = created(deploy.build_plan(PROJECT, Path("build/image")))
        self.assertTrue(created_set <= deleted(teardown.build_plan(PROJECT)))

    def test_removes_the_bindings_and_the_build_bucket(self) -> None:
        steps = teardown.build_plan(PROJECT)
        self.assertTrue(any(isinstance(step, teardown.RevokeProjectBindings) for step in steps))
        removals = [step.argv for step in steps if isinstance(step, Delete)]
        self.assertIn(commands.delete_build_bucket(PROJECT), removals)

    def test_every_deletion_is_skipped_when_its_resource_is_gone(self) -> None:
        for step in teardown.build_plan(PROJECT):
            self.assertNotIsInstance(step, Command, step.title)  # Command skips a step when its resource exists
            if isinstance(step, Delete):
                self.assertIsNotNone(step.present, step.title)


class ImageTests(unittest.TestCase):
    def test_the_base_image_is_pinned_by_digest(self) -> None:
        dockerfile = (Path(deploy.SPIKE_DIR) / "Dockerfile").read_text(encoding="ascii")
        base = [line for line in dockerfile.splitlines() if line.startswith("FROM ")]
        self.assertEqual(len(base), 1)
        self.assertRegex(base[0], r"^FROM python:3\.13-slim@sha256:[0-9a-f]{64}$")


class NameTests(unittest.TestCase):
    def test_project_ids(self) -> None:
        self.assertEqual(names.check_project_id("spike-test-project"), "spike-test-project")
        for bad in ("Short", "a", "ends-with-", "1starts-with-digit", "has_underscore", "x" * 31, "--project=x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                names.check_project_id(bad)

    def test_the_cloud_sql_socket_path_fits_the_limit_for_the_longest_project_id(self) -> None:
        longest = "p" * 30
        path = f"{names.socket_directory(names.instance_connection_name(longest))}/{names.SOCKET_FILE}"
        self.assertLess(len(path), names.SOCKET_PATH_LIMIT)


if __name__ == "__main__":
    unittest.main()
