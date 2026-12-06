"""Tests of the cloud deploy and teardown under deploy/cloud/, offline. Standard library only.

Every command goes to a recording fake runner and every Cloud SQL Admin API call to a fake HTTP
client; both are test doubles, never evidence of a live run. The project id and number below are
synthetic. The live part of the check, the inventory of the deployed project compared with deploy/
and the deploy record, stays a live check of M3 (ADR 0040, item 5).

Checks: T-DEP-13
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context  # noqa: E402
from deploy.cloud import commands, deploy, leftovers, names, records, render, teardown  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from deploy.cloud.steps import (  # noqa: E402
    PLACEHOLDER,
    Command,
    Context,
    Delete,
    EnsureSecret,
    StepError,
    execute,
    read_project_number,
)

PROJECT = "example-proj-123"
OTHER_PROJECT = "other-proj-456"
NUMBER = "123456789012"
DIGEST = "sha256:" + "ab" * 32
HASH = "0" * 64
DEPLOY_ROOT = ASSIGNMENT_ROOT / "deploy"
# Synthetic vendor codes of the fake world: the vendor token secret holds one line per code.
FAKE_VENDOR_CODES = ("V001", "V002", "V010")
TOKEN_LINE = re.compile(r"A4_VENDOR_TOKEN_(V\d{3})=([A-Za-z0-9_-]{43})")
# Synthetic stand-ins for the pinned embedding weights that the desk image carries (plan Section 8).
FAKE_WEIGHTS = {"model.onnx": b"synthetic model\n", "tokenizer.json": b"{}\n"}
FAKE_WEIGHTS_SOURCE = build_context.WeightsSource(
    cache=PurePosixPath("build/embedding-weights/test"),
    name="test-model",
    repository="synthetic/test-model",
    revision="0" * 40,
    files=tuple((name, hashlib.sha256(data).hexdigest(), len(data)) for name, data in FAKE_WEIGHTS.items()),
)


def url_of(service: str) -> str:
    return f"https://{service}-{NUMBER}.{names.REGION}.run.app"


class FakeRunner:
    """A recording test double for the command runner; it answers like gcloud and uv would."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        number: str | None = NUMBER,
        present: bool = False,
        versions: bool | frozenset[str] = True,
        listings: Mapping[str, str] | None = None,
        billing: str = "True",
    ) -> None:
        self.root = root
        self.number = number
        self.present = present
        self.versions = versions
        self.listings = dict(listings or {})
        self.billing = billing
        self.calls: list[tuple[tuple[str, ...], str | None]] = []

    def argvs(self) -> list[tuple[str, ...]]:
        return [argv for argv, _ in self.calls]

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        a = tuple(argv)
        self.calls.append((a, stdin))
        if a[:2] == ("uv", "export"):
            assert self.root is not None
            target = self.root / a[-1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f"starlette==1.0.0 --hash=sha256:{HASH}\n", encoding="ascii")
            return Outcome(0, "", "")
        if a[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, f"{self.number}\n", "") if self.number else Outcome(1, "", "ERROR: denied")
        if a[:3] == ("gcloud", "billing", "projects"):
            return Outcome(0, f"{self.billing}\n", "")
        if a[:4] == ("gcloud", "artifacts", "docker", "images"):
            image = a[5].rsplit("/", 1)[-1].split(":", 1)[0]
            return Outcome(0, f"{names.REGION}-docker.pkg.dev/{PROJECT}/{names.REPOSITORY}/{image}@{DIGEST}\n", "")
        if "--format=value(status.url)" in a:
            return Outcome(0, url_of(a[4]) + "\n", "")
        if a[:4] == ("gcloud", "secrets", "versions", "list"):
            filled = self.versions if isinstance(self.versions, bool) else a[4] in self.versions
            return Outcome(0, "projects/p/secrets/s/versions/1\n" if filled else "", "")
        if a[:3] == ("gcloud", "auth", "print-access-token"):
            return Outcome(0, "token-for-tests\n", "")
        if "describe" in a:
            if self.present:
                return Outcome(0, "found\n", "")
            path = ".".join(a[: a.index("describe") + 1])
            return Outcome(1, "", f"ERROR: ({path}) NOT_FOUND: the resource was not found")
        if a[:3] == ("gcloud", "projects", "get-iam-policy"):
            return Outcome(0, self.listings.get("policy", '{"bindings": []}'), "")
        if "list" in a and "--format=json" in a:
            return Outcome(0, self.listings.get(a[1], "[]"), "")
        return Outcome(0, "", "")


class FakeHttp:
    """A test double for the Cloud SQL Admin API."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Mapping[str, Any] | None]] = []

    def request(
        self, method: str, url: str, headers: Mapping[str, str], body: Mapping[str, Any] | None = None
    ) -> tuple[int, dict[str, Any]]:
        self.requests.append((method, url, body))
        if method == "GET":
            return 200, {"items": [{"name": "postgres"}]}
        return 200, {"name": "operation-1", "status": "DONE"}


def fake_tree(root: Path) -> None:
    """The files the staging reads: the deploy files and a minimal src/."""
    (root / "deploy").mkdir(parents=True)
    for name in (
        "Dockerfile",
        "launch.sh",
        "migrate.py",
        "seed_users.py",
        "tick.py",
        "db_report.py",
        "attack_plant.py",
    ):
        shutil.copy2(DEPLOY_ROOT / name, root / "deploy" / name)
    for package in ("servicekit", "desk", "gate", "counterparty", "desk/embedding"):
        (root / "src" / package).mkdir(parents=True)
        (root / "src" / package / "__init__.py").write_text(f'"""{package}"""\n', encoding="ascii")
    for name in ("pins.py", "onnx_embedder.py"):
        (root / "src" / "desk" / "embedding" / name).write_text('"""Synthetic."""\n', encoding="ascii")
    (root / "db").mkdir()
    for name in ("__init__.py", "apply.py", "grants.py", "catalog.py", "embed.py"):
        (root / "db" / name).write_text('"""Synthetic."""\n', encoding="ascii")
    (root / "db" / "erp.sql").write_text("-- synthetic\n", encoding="ascii")
    for relative in build_context.MIGRATE_EVAL_MODULES:
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ASSIGNMENT_ROOT / relative, root / relative)
    for world in ("dev", "demo"):
        (root / "evals" / "worlds" / world / "tables").mkdir(parents=True)
        (root / "evals" / "worlds" / world / "manifest.json").write_text("{}\n", encoding="ascii")
        (root / "evals" / "worlds" / world / "tables" / "erp.vendors.jsonl").write_text(
            "".join(json.dumps({"vendor_code": code}) + "\n" for code in reversed(FAKE_VENDOR_CODES)), encoding="ascii"
        )
    (root / FAKE_WEIGHTS_SOURCE.cache).mkdir(parents=True)
    for name, data in FAKE_WEIGHTS.items():
        (root / FAKE_WEIGHTS_SOURCE.cache / name).write_bytes(data)


def command_argvs(steps: Sequence[object]) -> list[tuple[str, ...]]:
    """The creating commands of a plan, the generated secrets' included."""
    argvs: list[tuple[str, ...]] = []
    for step in steps:
        if isinstance(step, Command):
            argvs.append(step.argv)
        elif isinstance(step, EnsureSecret):
            argvs.append(commands.create_secret(step.project, step.secret))
    return argvs


# The kinds of creating command, with whether the resource type takes labels and where its name stands.
CREATING = {
    ("gcloud", "beta", "sql", "instances", "create"): True,
    ("gcloud", "run", "deploy"): True,
    ("gcloud", "run", "jobs", "deploy"): True,
    ("gcloud", "secrets", "create"): True,
    ("gcloud", "artifacts", "repositories", "create"): True,
    ("gcloud", "iam", "service-accounts", "create"): False,
    ("gcloud", "scheduler", "jobs", "create", "http"): False,
}


def dry_run(module: Any, *argv: str) -> str:
    with contextlib.redirect_stdout(io.StringIO()) as printed:
        status = module.main(list(argv), runner=FakeRunner())
    assert status == 0
    return printed.getvalue()


class NamingTests(unittest.TestCase):
    def test_every_resource_is_named_csci599_a4_and_the_label_is_the_assignment_label(self) -> None:
        resources = (
            names.SQL_INSTANCE,
            names.REPOSITORY,
            *names.SERVICES,
            *names.JOBS,
            *names.TRANSIENT_JOBS,
            *names.SERVICE_ACCOUNTS,
            *names.SCHEDULER_JOBS,
            *names.ALL_SECRETS,
        )
        for resource in resources:
            with self.subTest(resource=resource):
                self.assertTrue(resource.startswith("csci599-a4"))
        self.assertEqual(names.LABELS, {"app": "csci599-a4"})
        self.assertEqual(names.REGION, "us-central1")
        for account in names.SERVICE_ACCOUNTS:
            self.assertTrue(6 <= len(account) <= 30, account)

    def test_every_creating_command_names_its_resource_csci599_a4_and_labels_it_where_allowed(self) -> None:
        argvs = command_argvs(deploy.build_plan(PROJECT))
        creating = [argv for argv in argvs if "create" in argv or "deploy" in argv]
        self.assertTrue(creating)
        seen = set()
        for argv in creating:
            kinds = [kind for kind in CREATING if argv[: len(kind)] == kind]
            with self.subTest(command=" ".join(argv[:6])):
                self.assertEqual(len(kinds), 1, "every creating command is of a known kind")
                kind = kinds[0]
                seen.add(kind)
                self.assertTrue(argv[len(kind)].startswith("csci599-a4"))
                labelled = f"--labels={names.labels_flag()}" in argv
                self.assertEqual(labelled, CREATING[kind])
        self.assertEqual(seen, set(CREATING))

    def test_the_cost_flags_of_the_spike_are_kept(self) -> None:
        sql = commands.create_sql_instance(PROJECT)
        for flag in ("--database-version=POSTGRES_17", "--edition=ENTERPRISE", "--tier=db-f1-micro"):
            self.assertIn(flag, sql)
        for flag in ("--availability-type=ZONAL", "--storage-size=10", "--no-backup"):
            self.assertIn(flag, sql)
        for service in names.SERVICES:
            argv = commands.deploy_service(PROJECT, service)
            for flag in ("--cpu-throttling", "--min-instances=0", "--max-instances=2"):
                self.assertIn(flag, argv)
            if service == names.COUNTERPARTY:
                # counterparty serves no browser: the platform refuses callers without the invoker role.
                self.assertIn("--no-allow-unauthenticated", argv)
                self.assertNotIn("--allow-unauthenticated", argv)
            else:
                # The browsers reach desk and gate; the internal edges verify identity tokens in the app (ADR 0052).
                self.assertIn("--allow-unauthenticated", argv)
                self.assertNotIn("--no-allow-unauthenticated", argv)

    def test_each_service_reads_only_its_own_secrets_and_the_scheduler_uses_oidc_tokens(self) -> None:
        readers = {
            secret: {account for name, account in commands.SECRET_READERS if name == secret}
            for secret in names.ALL_SECRETS
        }
        self.assertEqual(readers[names.SECRET_DB[names.ROLE_DESK]], {names.DESK, names.MIGRATE})
        self.assertEqual(readers[names.SECRET_DB[names.ROLE_GATE]], {names.GATE, names.MIGRATE})
        self.assertEqual(readers[names.SECRET_DB[names.ROLE_VENDOR]], {names.COUNTERPARTY, names.MIGRATE})
        for role in (names.ROLE_ADMIN, names.ROLE_MIGRATOR, names.ROLE_EVAL):
            self.assertEqual(readers[names.SECRET_DB[role]], {names.MIGRATE})
        self.assertEqual(readers[names.SECRET_SIGN_IN_USERS], {names.MIGRATE})
        self.assertEqual(readers[names.SECRET_SESSION[names.GATE]], {names.GATE})
        # ADR 0067: the vendor agents on counterparty read the owner's model keys, and desk and counterparty
        # alone read the generated vendor tokens (before M8 counterparty read only its database password).
        for secret in (*names.MODEL_KEY_SECRETS, names.SECRET_VENDOR_TOKENS):
            self.assertEqual(readers[secret], {names.DESK, names.COUNTERPARTY}, secret)
        by_account = {
            account: {secret for secret, reader in commands.SECRET_READERS if reader == account}
            for account in names.SERVICES
        }
        self.assertEqual(
            by_account[names.COUNTERPARTY],
            {names.SECRET_DB[names.ROLE_VENDOR], *names.MODEL_KEY_SECRETS, names.SECRET_VENDOR_TOKENS},
        )
        self.assertEqual(
            by_account[names.DESK],
            {
                names.SECRET_DB[names.ROLE_DESK],
                names.SECRET_SESSION[names.DESK],
                *names.MODEL_KEY_SECRETS,
                names.SECRET_VENDOR_TOKENS,
            },
        )
        self.assertEqual(by_account[names.GATE], {names.SECRET_DB[names.ROLE_GATE], names.SECRET_SESSION[names.GATE]})
        for job in names.SCHEDULER_JOBS:
            argv = commands.create_scheduler_job(PROJECT, job)
            sched = names.service_account_email(names.SCHED, PROJECT)
            self.assertIn(f"--oidc-service-account-email={sched}", argv)
            self.assertIn("--http-method=POST", argv)
            self.assertTrue(any(item.endswith(names.TICK_PATH) for item in argv if item.startswith("--uri=")))

    def test_the_service_environment_follows_the_contract(self) -> None:
        desk = commands.service_environment(PROJECT, names.DESK)
        self.assertEqual(desk["A4_IDENTITY_MODE"], "google")
        self.assertEqual(desk["A4_COOKIE_SECURE"], "1")
        self.assertEqual(desk["A4_DB_NAME"], "countersign")
        self.assertEqual(desk["A4_DB_INSTANCE"], f"{PROJECT}:us-central1:csci599-a4-sql")
        self.assertEqual(desk["A4_ALLOWED_CALLERS_RESUME"], names.service_account_email(names.GATE, PROJECT))
        self.assertEqual(desk["A4_ALLOWED_CALLERS_TICK"], names.service_account_email(names.SCHED, PROJECT))
        gate = commands.service_environment(PROJECT, names.GATE)
        self.assertEqual(gate["A4_ALLOWED_CALLERS_TICK"], names.service_account_email(names.SCHED, PROJECT))
        self.assertNotIn("A4_ALLOWED_CALLERS_RESUME", gate)
        self.assertNotIn("PORT", desk)
        # ADR 0067: desk also reads the vendor agents' base URL, counterparty its own public base URL.
        self.assertEqual(
            set(commands.url_environment(names.DESK)), {"A4_SELF_URL", "A4_GATE_URL", "A4_VENDOR_BASE_URL"}
        )
        self.assertEqual(set(commands.url_environment(names.GATE)), {"A4_SELF_URL", "A4_DESK_URL"})
        self.assertEqual(
            set(commands.service_secret_env(names.DESK)),
            {"A4_DB_PASSWORD", "A4_SESSION_SECRET", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"},
        )
        self.assertEqual(
            set(commands.service_secret_env(names.DESK, model_keys=False)), {"A4_DB_PASSWORD", "A4_SESSION_SECRET"}
        )
        counterparty = commands.service_environment(PROJECT, names.COUNTERPARTY)
        self.assertEqual(
            set(counterparty),
            {"A4_IMAGE_DIGEST", "A4_DB_USER", "A4_DB_NAME", "A4_DB_INSTANCE", "A4_VENDOR_TOKEN_FILE"},
        )
        self.assertEqual(counterparty["A4_DB_USER"], "vendor_rw")
        self.assertNotIn("A4_IDENTITY_MODE", counterparty)
        self.assertEqual(
            commands.service_secret_env(names.COUNTERPARTY),
            {
                "A4_DB_PASSWORD": "csci599-a4-db-vendor-rw:latest",
                "ANTHROPIC_API_KEY": "csci599-a4-anthropic-key:latest",
                "GEMINI_API_KEY": "csci599-a4-gemini-key:latest",
            },
        )
        self.assertEqual(
            commands.service_secret_env(names.COUNTERPARTY, model_keys=False),
            {"A4_DB_PASSWORD": "csci599-a4-db-vendor-rw:latest"},
        )
        self.assertEqual(
            commands.url_environment(names.COUNTERPARTY), {"A4_PUBLIC_BASE_URL": commands.url_ref(names.COUNTERPARTY)}
        )
        self.assertNotIn("A4_VENDOR_TOKEN_FILE", gate)

    def test_three_services_run_with_three_distinct_service_accounts(self) -> None:
        self.assertEqual(len(names.SERVICES), 3)
        accounts = [
            next(item for item in commands.deploy_service(PROJECT, service) if item.startswith("--service-account="))
            for service in names.SERVICES
        ]
        self.assertEqual(len(set(accounts)), 3)
        self.assertIn(names.COUNTERPARTY, names.SERVICE_ACCOUNTS)
        # ADR 0067: desk is the one caller of counterparty (before M8 nothing called it).
        self.assertEqual({caller for callee, caller in commands.INVOKERS if callee == names.COUNTERPARTY}, {names.DESK})

    def test_the_migration_job_runs_as_the_administrator_and_migrator_with_every_role_password(self) -> None:
        environment = commands.migrate_environment(PROJECT)
        self.assertEqual(environment["A4_DB_ADMIN_USER"], "postgres")
        self.assertEqual(environment["A4_WORLD"], names.WORLD)
        self.assertNotIn("A4_DB_USER", environment)
        self.assertEqual(
            set(commands.MIGRATE_SECRET_ENV),
            {
                "A4_DB_ADMIN_PASSWORD",
                "A4_DB_MIGRATOR_PASSWORD",
                "A4_DB_DESK_RW_PASSWORD",
                "A4_DB_GATE_RW_PASSWORD",
                "A4_DB_VENDOR_RW_PASSWORD",
                "A4_DB_EVAL_RO_PASSWORD",
                "A4_SEED_USERS",
            },
        )
        self.assertNotIn("migrate", names.DATABASE_ROLES)
        self.assertEqual(names.ROLE_MIGRATOR, "migrator")

    def test_a_comma_in_a_value_switches_gclouds_pair_delimiter(self) -> None:
        self.assertEqual(commands.pairs({"A": "1", "B": "2"}), "A=1,B=2")
        self.assertEqual(commands.pairs({"A": "1,2", "B": "3"}), "^|^A=1,2|B=3")
        with self.assertRaises(ValueError):
            commands.pairs({"A": "1,2|3"})


class BuildBucketTests(unittest.TestCase):
    def test_the_bucket_names_follow_the_m1_pattern_with_the_number_at_run_time(self) -> None:
        self.assertEqual(names.staging_bucket(PROJECT), f"{PROJECT}_cloudbuild")
        self.assertEqual(names.logs_bucket(NUMBER), f"{NUMBER}-us-central1-cloudbuild-logs")
        self.assertEqual(names.logs_bucket(), "{project-number}-us-central1-cloudbuild-logs")

    def test_the_teardown_plan_deletes_both_build_buckets(self) -> None:
        deletions = [step.argv for step in teardown.build_plan(PROJECT) if isinstance(step, Delete)]
        self.assertIn(commands.delete_bucket(PROJECT, f"{PROJECT}_cloudbuild"), deletions)
        self.assertIn(commands.delete_bucket(PROJECT, "{project-number}-us-central1-cloudbuild-logs"), deletions)

    def test_the_teardown_plan_deletes_a_transient_probe_job_left_behind(self) -> None:
        deletions = [step.argv for step in teardown.build_plan(PROJECT) if isinstance(step, Delete)]
        self.assertIn(commands.delete_job(PROJECT, names.PROBE_DESK), deletions)
        self.assertNotIn(names.PROBE_DESK, [arg for argv in command_argvs(deploy.build_plan(PROJECT)) for arg in argv])

    def test_both_dry_runs_name_both_build_buckets(self) -> None:
        for module in (deploy, teardown):
            with self.subTest(script=module.__name__):
                printed = dry_run(module, "--project", PROJECT)
                self.assertIn(f"gs://{PROJECT}_cloudbuild", printed)
                self.assertIn("gs://{project-number}-us-central1-cloudbuild-logs", printed)

    def test_a_live_teardown_fills_the_number_deletes_both_buckets_and_redacts_the_record(self) -> None:
        runner = FakeRunner(present=True)
        with tempfile.TemporaryDirectory() as temporary:
            record_path = Path(temporary) / "teardown.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = teardown.main(["--project", PROJECT, "--live", "--record", str(record_path)], runner=runner)
            text = record_path.read_text(encoding="ascii")
        self.assertEqual(status, 0)
        self.assertIn(commands.delete_bucket(PROJECT, f"{PROJECT}_cloudbuild"), runner.argvs())
        self.assertIn(commands.delete_bucket(PROJECT, f"{NUMBER}-us-central1-cloudbuild-logs"), runner.argvs())
        first_deletion = next(argv for argv in runner.argvs() if "delete" in argv)
        self.assertEqual(first_deletion, commands.delete_sql_instance(PROJECT))
        self.assertNotIn(PROJECT, text)
        self.assertNotIn(NUMBER, text)
        self.assertIn("<project-number>-us-central1-cloudbuild-logs", text)
        record = json.loads(text)
        self.assertTrue(record["complete"])
        self.assertTrue(record["leftovers"]["nothing_left"])

    def test_without_the_number_the_logs_bucket_step_fails_and_every_other_deletion_still_runs(self) -> None:
        runner = FakeRunner(number=None, present=True)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            status = teardown.main(["--project", PROJECT, "--live"], runner=runner)
        self.assertEqual(status, 1)
        self.assertIn("the value of {project-number} is not known yet", printed.getvalue())
        self.assertIn(commands.delete_bucket(PROJECT, f"{PROJECT}_cloudbuild"), runner.argvs())
        self.assertFalse(any("cloudbuild-logs" in " ".join(argv) for argv in runner.argvs()))

    def test_the_survey_counts_every_bucket_whatever_its_name_and_matches_the_rest_by_prefix_or_label(self) -> None:
        listings = {
            "storage": json.dumps([{"name": f"{NUMBER}-us-central1-cloudbuild-logs"}, {"name": "unrelated"}]),
            "secrets": json.dumps(
                [{"name": "projects/p/secrets/kept", "labels": {"app": "csci599-a4"}}, {"name": "projects/p/secrets/x"}]
            ),
            "iam": json.dumps([{"email": f"{NUMBER}-compute@developer.gserviceaccount.com"}]),
            "scheduler": json.dumps([{"name": "projects/p/locations/l/jobs/csci599-a4-tick-desk"}]),
        }
        report = leftovers.survey(PROJECT, FakeRunner(listings=listings))
        rows = {row["type"]: row for row in report["types"]}
        self.assertFalse(report["nothing_left"])
        self.assertEqual(
            rows["Cloud Storage bucket"]["left_by_name"], [f"{NUMBER}-us-central1-cloudbuild-logs", "unrelated"]
        )
        self.assertEqual(rows["Secret Manager secret"]["left_by_label"], ["kept"])
        self.assertEqual(rows["Service account"]["left_by_name"], [])
        self.assertEqual(rows["Cloud Scheduler job"]["left_by_name"], ["csci599-a4-tick-desk"])


class LiveDeployTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "assignment"
        fake_tree(self.root)
        weights = mock.patch.object(build_context, "pinned_weights", return_value=FAKE_WEIGHTS_SOURCE)
        weights.start()
        self.addCleanup(weights.stop)

    def run_deploy(self, runner: FakeRunner, *, model_keys: bool = True) -> tuple[int, Context]:
        self.http = FakeHttp()
        ctx = Context(runner=runner, out=io.StringIO(), live=True, http=self.http, sleep=lambda _: None, root=self.root)
        read_project_number(ctx, PROJECT)
        return execute(deploy.build_plan(PROJECT, model_keys=model_keys), ctx), ctx

    def test_a_live_run_fills_every_placeholder_before_the_command_that_needs_it(self) -> None:
        runner = FakeRunner(self.root)
        status, ctx = self.run_deploy(runner)
        self.assertEqual((status, ctx.failures), (0, []))
        for argv, _ in runner.calls:
            self.assertIsNone(PLACEHOLDER.search(" ".join(argv)), argv)
        desk = next(argv for argv in runner.argvs() if argv[:4] == ("gcloud", "run", "deploy", names.DESK))
        self.assertIn(f"--image={names.REGION}-docker.pkg.dev/{PROJECT}/csci599-a4/desk@{DIGEST}", desk)
        self.assertTrue(any(f"A4_IMAGE_DIGEST={DIGEST}" in item for item in desk))
        update = next(
            argv for argv in runner.argvs() if argv[:5] == ("gcloud", "run", "services", "update", names.DESK)
        )
        self.assertIn(
            f"--update-env-vars=A4_SELF_URL={url_of(names.DESK)},A4_GATE_URL={url_of(names.GATE)}"
            f",A4_VENDOR_BASE_URL={url_of(names.COUNTERPARTY)}",
            update,
        )
        tick = next(argv for argv in runner.argvs() if names.TICK_GATE in argv and "create" in argv)
        self.assertIn(f"--oidc-token-audience={url_of(names.GATE)}", tick)
        self.assertIn(f"--uri={url_of(names.GATE)}/internal/tick", tick)
        built = [argv for argv in runner.argvs() if argv[:3] == ("gcloud", "builds", "submit")]
        self.assertEqual(len(built), 4)
        updates = [argv[4] for argv in runner.argvs() if argv[:4] == ("gcloud", "run", "services", "update")]
        self.assertEqual(updates, [names.DESK, names.GATE, names.COUNTERPARTY], "counterparty reads its own URL")
        self.assertTrue(all(re.search(r":build-[0-9a-f]{12}$", argv[5]) for argv in built))

    def test_generated_secrets_travel_on_standard_input_and_never_in_a_command_or_the_record(self) -> None:
        runner = FakeRunner(self.root)
        status, ctx = self.run_deploy(runner)
        self.assertEqual(status, 0)
        created = {argv[3]: stdin for argv, stdin in runner.calls if stdin is not None}
        self.assertEqual(set(created), set(names.GENERATED_SECRETS))
        tokens = created.pop(names.SECRET_VENDOR_TOKENS)
        assert tokens is not None
        lines = [TOKEN_LINE.fullmatch(line) for line in tokens.splitlines()]
        self.assertTrue(all(lines), "every line has the format of the Compose token file")
        self.assertEqual([line.group(1) for line in lines if line], list(FAKE_VENDOR_CODES))
        values = [*created.values(), *(line.group(2) for line in lines if line)]
        self.assertEqual(len(set(values)), len(values), "every generated value is a value of its own")
        everything = json.dumps([argv for argv, _ in runner.calls])
        record = deploy.deploy_record(ctx, status, "2026-11-24T00:00:00Z", None)
        urls = {key.removeprefix("url:"): value for key, value in ctx.values.items() if key.startswith("url:")}
        text = records.render(record, records.project_redactor(PROJECT, NUMBER, urls))
        printed = ctx.out.getvalue() if isinstance(ctx.out, io.StringIO) else ""
        self.assertTrue(printed)
        for value in values:
            assert value is not None
            self.assertRegex(value, r"^[A-Za-z0-9_-]{43}$")
            self.assertNotIn(value, everything)
            self.assertNotIn(value, text)
            self.assertNotIn(value, printed)
        login = next(body for method, _, body in self.http.requests if method == "PUT")
        self.assertEqual(login, {"name": "postgres", "password": ctx.secrets[names.ROLE_ADMIN]})

    def test_the_deploy_record_holds_the_billing_window_start_the_digests_and_no_identifier(self) -> None:
        runner = FakeRunner(self.root)
        status, ctx = self.run_deploy(runner)
        record = deploy.deploy_record(ctx, status, "2026-11-24T00:00:00Z", None)
        urls = {key.removeprefix("url:"): value for key, value in ctx.values.items() if key.startswith("url:")}
        text = records.render(record, records.project_redactor(PROJECT, NUMBER, urls))
        data = json.loads(text)
        self.assertEqual(data["billing_window_start_utc"], "2026-11-24T00:00:00Z")
        self.assertEqual(data["images"], dict.fromkeys(names.IMAGES, DIGEST))
        self.assertRegex(data["build_id"], r"^build-[0-9a-f]{12}$")
        self.assertEqual(
            data["build_buckets"], ["<project>_cloudbuild", "<project-number>-us-central1-cloudbuild-logs"]
        )
        self.assertTrue(data["complete"])
        self.assertNotIn(PROJECT, text)
        self.assertNotIn(NUMBER, text)

    def test_the_deploy_stops_before_anything_with_a_cost_until_the_owner_fills_the_model_keys(self) -> None:
        runner = FakeRunner(self.root, versions=False)
        status, ctx = self.run_deploy(runner)
        self.assertEqual(status, 1)
        self.assertIn("the owner adds the key", ctx.failures[0]["error"])
        self.assertFalse(any(argv[:2] == ("uv", "export") for argv in runner.argvs()))
        self.assertFalse(any("instances" in argv and "create" in argv for argv in runner.argvs()))
        self.assertFalse(
            any(argv[:3] == ("gcloud", "secrets", "versions") and "access" in argv for argv in runner.argvs())
        )

    def test_without_model_keys_desk_is_deployed_without_them_and_only_the_users_wait_for_the_owner(self) -> None:
        runner = FakeRunner(self.root, versions=frozenset({names.SECRET_SIGN_IN_USERS}))
        status, _ = self.run_deploy(runner, model_keys=False)
        self.assertEqual(status, 0)
        for service in (names.DESK, names.COUNTERPARTY):
            argv = next(argv for argv in runner.argvs() if argv[:4] == ("gcloud", "run", "deploy", service))
            self.assertFalse(any("ANTHROPIC_API_KEY" in item or "GEMINI_API_KEY" in item for item in argv), service)
            mounted = next(item for item in argv if item.startswith("--set-secrets="))
            self.assertIn(f"{names.SECRET_FILE_PATH[names.SECRET_VENDOR_TOKENS]}=", mounted, service)
        granted = [argv for argv in runner.argvs() if argv[:4] == ("gcloud", "secrets", "add-iam-policy-binding")]
        self.assertFalse(any(argv[4] in names.MODEL_KEY_SECRETS for argv in granted))

    def test_the_deploy_stops_before_anything_with_a_cost_until_the_owner_fills_the_sign_in_users(self) -> None:
        runner = FakeRunner(self.root, versions=frozenset(names.MODEL_KEY_SECRETS))
        status, ctx = self.run_deploy(runner, model_keys=False)
        self.assertEqual(status, 1)
        self.assertIn("the owner adds the sign-in users", ctx.failures[0]["error"])
        self.assertFalse(any(argv[:2] == ("uv", "export") for argv in runner.argvs()))
        self.assertFalse(any("instances" in argv and "create" in argv for argv in runner.argvs()))

    def test_a_command_with_an_unfilled_placeholder_never_runs(self) -> None:
        runner = FakeRunner(self.root)
        ctx = Context(runner=runner, out=io.StringIO(), live=True, root=self.root)
        with self.assertRaisesRegex(StepError, "not known yet"):
            Command("Deploy", commands.deploy_service(PROJECT, names.DESK)).apply(ctx)
        self.assertEqual(runner.calls, [])

    def test_a_failed_live_deploy_still_writes_its_record_with_the_billing_window_start(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            record_path = Path(temporary) / "deploy.json"
            with contextlib.redirect_stdout(io.StringIO()):
                status = deploy.main(
                    ["--project", PROJECT, "--live", "--record", str(record_path)], runner=FakeRunner(billing="False")
                )
            data = json.loads(record_path.read_text(encoding="ascii"))
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                deploy.main(["--project", PROJECT, "--live", "--record", str(record_path)], runner=FakeRunner())
        self.assertEqual(status, 1)
        self.assertFalse(data["complete"])
        self.assertRegex(data["billing_window_start_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(len(data["failures"]), 1)


class VendorLinkTests(unittest.TestCase):
    """desk's A2A link to the vendor agents on counterparty, and desk's memory limit (ADR 0067)."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "assignment"
        fake_tree(self.root)
        weights = mock.patch.object(build_context, "pinned_weights", return_value=FAKE_WEIGHTS_SOURCE)
        weights.start()
        self.addCleanup(weights.stop)

    def live_deploy(self, *, model_keys: bool = True) -> tuple[int, Context, FakeRunner]:
        runner = FakeRunner(self.root)
        ctx = Context(
            runner=runner, out=io.StringIO(), live=True, http=FakeHttp(), sleep=lambda _: None, root=self.root
        )
        read_project_number(ctx, PROJECT)
        return execute(deploy.build_plan(PROJECT, model_keys=model_keys), ctx), ctx, runner

    @staticmethod
    def flag(argv: Sequence[str], name: str) -> list[str]:
        return [item.split("=", 1)[1] for item in argv if item.startswith(f"--{name}=")]

    def test_desk_runs_with_one_gib_and_gate_and_counterparty_keep_512_mib(self) -> None:
        expected = {names.DESK: "1Gi", names.GATE: "512Mi", names.COUNTERPARTY: "512Mi"}
        services = {item["name"]: item for item in render.definitions(PROJECT)["cloud_run_services"]}
        for service, memory in expected.items():
            with self.subTest(service=service):
                argv = commands.deploy_service(PROJECT, service)
                self.assertEqual(self.flag(argv, "memory"), [memory], "exactly one memory flag")
                self.assertEqual(services[service]["memory"], memory)
                self.assertIn(f"--memory={memory}", services[service]["cost_settings"])
        self.assertFalse(any(item.startswith("--memory=") for item in commands.SERVICE_COST_FLAGS))

    def test_desk_alone_may_call_counterparty_and_the_deploy_grants_it(self) -> None:
        callers = {caller for callee, caller in commands.INVOKERS if callee == names.COUNTERPARTY}
        self.assertEqual(callers, {names.DESK})
        self.assertIn("--no-allow-unauthenticated", commands.deploy_service(PROJECT, names.COUNTERPARTY))
        grants = [
            step.argv
            for step in deploy.build_plan(PROJECT)
            if isinstance(step, Command) and step.argv[:4] == ("gcloud", "run", "services", "add-iam-policy-binding")
        ]
        on_counterparty = [argv for argv in grants if argv[4] == names.COUNTERPARTY]
        self.assertEqual(on_counterparty, [commands.grant_invoker(PROJECT, names.COUNTERPARTY, names.DESK)])
        services = {item["name"]: item for item in render.definitions(PROJECT)["cloud_run_services"]}
        self.assertEqual(services[names.COUNTERPARTY]["invokers"], [names.service_account_email(names.DESK, PROJECT)])

    def test_desk_and_counterparty_mount_the_vendor_token_secret_and_name_its_file(self) -> None:
        path = names.SECRET_FILE_PATH[names.SECRET_VENDOR_TOKENS]
        self.assertTrue(path.startswith("/") and path.count("/") >= 3, "a directory of its own")
        for service in names.SERVICES:
            with self.subTest(service=service):
                argv = commands.deploy_service(PROJECT, service)
                (secrets,) = self.flag(argv, "set-secrets")
                (environment,) = self.flag(argv, "set-env-vars")
                mounted = f"{path}={names.SECRET_VENDOR_TOKENS}:latest" in secrets.split(",")
                named = f"A4_VENDOR_TOKEN_FILE={path}" in environment.split(",")
                reads = service in (names.DESK, names.COUNTERPARTY)
                self.assertEqual((mounted, named), (reads, reads))
                self.assertNotIn("A4_VENDOR_TOKEN_", secrets.replace(path, ""), "no per-vendor variable")
        self.assertIn(names.SECRET_VENDOR_TOKENS, names.ALL_SECRETS)
        self.assertIn(names.SECRET_VENDOR_TOKENS, names.GENERATED_SECRETS)
        self.assertNotIn(names.SECRET_VENDOR_TOKENS, names.OWNER_SECRETS)
        deletions = [step.argv for step in teardown.build_plan(PROJECT) if isinstance(step, Delete)]
        self.assertIn(commands.delete_secret(PROJECT, names.SECRET_VENDOR_TOKENS), deletions)

    def test_counterparty_reads_the_owners_model_keys_unless_the_deploy_runs_without_them(self) -> None:
        for model_keys in (True, False):
            with self.subTest(model_keys=model_keys):
                for service in (names.DESK, names.COUNTERPARTY):
                    argv = commands.deploy_service(PROJECT, service, model_keys=model_keys)
                    (secrets,) = self.flag(argv, "set-secrets")
                    keys = {
                        f"ANTHROPIC_API_KEY={names.SECRET_ANTHROPIC}:latest",
                        f"GEMINI_API_KEY={names.SECRET_GEMINI}:latest",
                    }
                    self.assertEqual(keys <= set(secrets.split(",")), model_keys, service)
                    self.assertEqual("API_KEY" in secrets, model_keys, service)
        gate = self.flag(commands.deploy_service(PROJECT, names.GATE), "set-secrets")[0]
        self.assertNotIn("API_KEY", gate)

    def test_the_peer_urls_make_the_card_address_the_one_desk_expects(self) -> None:
        status, _, runner = self.live_deploy()
        self.assertEqual(status, 0)
        updates = {
            argv[4]: dict(item.split("=", 1) for item in self.flag(argv, "update-env-vars")[0].split(","))
            for argv in runner.argvs()
            if argv[:4] == ("gcloud", "run", "services", "update")
        }
        self.assertEqual(updates[names.DESK]["A4_VENDOR_BASE_URL"], url_of(names.COUNTERPARTY))
        self.assertEqual(updates[names.COUNTERPARTY], {"A4_PUBLIC_BASE_URL": url_of(names.COUNTERPARTY)})
        self.assertTrue(updates[names.COUNTERPARTY]["A4_PUBLIC_BASE_URL"].startswith("https://"))
        self.assertFalse(updates[names.COUNTERPARTY]["A4_PUBLIC_BASE_URL"].endswith("/"))
        # The URL update of counterparty runs after every URL is read and before desk is granted the invoker role.
        argvs = runner.argvs()
        update = next(
            index
            for index, argv in enumerate(argvs)
            if argv[:5] == ("gcloud", "run", "services", "update", names.COUNTERPARTY)
        )
        grant = argvs.index(commands.grant_invoker(PROJECT, names.COUNTERPARTY, names.DESK))
        last_read = max(index for index, argv in enumerate(argvs) if "--format=value(status.url)" in argv)
        self.assertLess(last_read, update)
        self.assertLess(update, grant)

    def test_no_vendor_token_reaches_a_command_the_output_the_record_or_the_rendered_plan(self) -> None:
        sentinels = iter(f"SENTINEL{index:035d}" for index in range(1000))
        with mock.patch("deploy.cloud.steps.generate_secret", side_effect=lambda: next(sentinels)):
            status, ctx, runner = self.live_deploy()
        self.assertEqual(status, 0)
        tokens = next(
            stdin
            for argv, stdin in runner.calls
            if argv[:4] == commands.create_secret(PROJECT, names.SECRET_VENDOR_TOKENS)[:4]
        )
        assert tokens is not None
        values = [match.group(2) for match in map(TOKEN_LINE.fullmatch, tokens.splitlines()) if match]
        self.assertEqual(len(values), len(FAKE_VENDOR_CODES))
        self.assertTrue(all(value.startswith("SENTINEL") for value in values))
        record = deploy.deploy_record(ctx, status, "2026-11-24T00:00:00Z", None)
        urls = {key.removeprefix("url:"): value for key, value in ctx.values.items() if key.startswith("url:")}
        texts = {
            "commands": json.dumps(runner.argvs()),
            "output": ctx.out.getvalue() if isinstance(ctx.out, io.StringIO) else "",
            "record": records.render(record, records.project_redactor(PROJECT, NUMBER, urls)),
            "rendered plan": json.dumps(render.definitions(PROJECT)),
            "dry run": dry_run(deploy, "--project", PROJECT),
        }
        for where, text in texts.items():
            with self.subTest(where=where):
                self.assertNotIn("SENTINEL", text)
        self.assertIn("vendor_code", (self.root / "evals/worlds/dev/tables/erp.vendors.jsonl").read_text("ascii"))

    def test_an_unreadable_vendor_table_stops_the_deploy_before_the_secret_is_created(self) -> None:
        (self.root / "evals" / "worlds" / names.WORLD / "tables" / "erp.vendors.jsonl").write_text(
            "{}\n", encoding="ascii"
        )
        status, ctx, runner = self.live_deploy()
        self.assertEqual(status, 1)
        self.assertIn("vendor codes", ctx.failures[0]["error"])
        self.assertFalse(
            any(argv[:4] == commands.create_secret(PROJECT, names.SECRET_VENDOR_TOKENS)[:4] for argv in runner.argvs())
        )
        self.assertFalse(any(argv[:3] == ("gcloud", "run", "deploy") for argv in runner.argvs()))


class DeskConfigurationTests(unittest.TestCase):
    """The case wiring and the source commit that the deploy gives the services."""

    def test_desk_gets_the_chosen_case_wiring_and_always_the_model_reader(self) -> None:
        for wiring in commands.CASE_WIRINGS:
            with self.subTest(wiring=wiring):
                environment = commands.service_environment(PROJECT, names.DESK, case_wiring=wiring)
                self.assertEqual((environment["A4_CASE_WIRING"], environment["A4_READER"]), (wiring, "model"))
        for service in (names.GATE, names.COUNTERPARTY):
            self.assertNotIn("A4_CASE_WIRING", commands.service_environment(PROJECT, service))
        # The production image ignores any other wiring (ADR 0116, item 7): the deploy offers the agent alone.
        self.assertEqual(commands.CASE_WIRINGS, ("agent",))
        for refused in ("skeleton", "baseline"):
            with self.subTest(refused=refused), self.assertRaises(ValueError):
                commands.service_environment(PROJECT, names.DESK, case_wiring=refused)
            with self.subTest(refused=refused), self.assertRaises(ValueError):
                deploy.build_plan(PROJECT, case_wiring=refused)
        self.assertEqual(commands.service_environment(PROJECT, names.DESK)["A4_CASE_WIRING"], "agent")
        argvs = command_argvs(deploy.build_plan(PROJECT, case_wiring="agent"))
        desk = next(argv for argv in argvs if argv[:4] == ("gcloud", "run", "deploy", names.DESK))
        self.assertIn("A4_CASE_WIRING=agent", next(arg for arg in desk if arg.startswith("--set-env-vars=")))

    def test_only_a_recreating_deploy_asks_the_migration_job_to_drop_the_database(self) -> None:
        def migration_run(plan: list[Any]) -> tuple[str, ...]:
            return next(
                step.argv
                for step in plan
                if isinstance(step, Command) and step.argv[:5] == ("gcloud", "run", "jobs", "execute", names.MIGRATE)
            )

        self.assertFalse(any("A4_RECREATE_DATABASE" in arg for arg in migration_run(deploy.build_plan(PROJECT))))
        self.assertIn(
            "--update-env-vars=A4_RECREATE_DATABASE=countersign",
            migration_run(deploy.build_plan(PROJECT, recreate_database=True)),
        )

    def test_every_service_shows_the_commit_only_when_one_is_given(self) -> None:
        commit = "0123456789abcdef0123456789abcdef01234567"
        for service in names.SERVICES:
            with self.subTest(service=service):
                self.assertEqual(
                    commands.service_environment(PROJECT, service, commit=commit)["A4_BUILD_COMMIT"], commit
                )
                self.assertNotIn("A4_BUILD_COMMIT", commands.service_environment(PROJECT, service))
        for malformed in ("0123abc", commit.upper(), commit + "0"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                commands.service_environment(PROJECT, names.DESK, commit=malformed)

    def test_the_source_commit_is_read_only_from_a_clean_checkout(self) -> None:
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(build_context.source_commit(root)[0], "")

            def git(*arguments: str) -> str:
                done = subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, text=True)
                return done.stdout.strip()

            git("init", "-q")
            (root / "a.txt").write_text("a\n", encoding="ascii")
            git("add", "a.txt")
            git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "a")
            head = git("rev-parse", "HEAD")
            self.assertEqual(build_context.source_commit(root), (head, "the working tree equals its commit"))
            (root / "b.txt").write_text("untracked\n", encoding="ascii")
            self.assertEqual(build_context.source_commit(root)[0], "")


class ProjectIdTests(unittest.TestCase):
    def test_the_project_comes_only_from_the_command_line(self) -> None:
        for given, other in ((PROJECT, OTHER_PROJECT), (OTHER_PROJECT, PROJECT)):
            for module in (deploy, teardown):
                with self.subTest(script=module.__name__, project=given):
                    printed = dry_run(module, "--project", given)
                    self.assertNotIn(other, printed)
                    self.assertEqual(set(re.findall(r"--project=([A-Za-z0-9<>_-]+)", printed)) - {"<project>"}, {given})

    def test_no_file_under_deploy_holds_a_project_id_or_number(self) -> None:
        literal = re.compile(
            r"--project=[a-z]|projects/[a-z]|[a-z][a-z0-9-]{4,28}[a-z0-9]_cloudbuild|@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam"
            r"|[a-z][a-z0-9-]{4,28}[a-z0-9]:us-central1:|(?<![0-9a-f])\d{10,}(?![0-9a-f])"
        )
        for path in sorted(DEPLOY_ROOT.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or "local-secrets" in path.parts:
                continue
            with self.subTest(path=path.relative_to(ASSIGNMENT_ROOT).as_posix()):
                self.assertIsNone(literal.search(path.read_text(encoding="ascii")))

    def test_a_malformed_project_id_is_refused(self) -> None:
        for bad in ("UPPER-case-1", "short", "ends-with-", "1starts-with-digit"):
            with self.subTest(project=bad), self.assertRaises(ValueError):
                deploy.build_plan(bad)


class RenderOnlyTests(unittest.TestCase):
    def test_the_rendered_definitions_are_the_commands_of_the_deploy(self) -> None:
        definitions = render.definitions(PROJECT)
        services = {item["name"]: item for item in definitions["cloud_run_services"]}
        self.assertEqual(set(services), set(names.SERVICES))
        for service in names.SERVICES:
            self.assertEqual(services[service]["deploy_command"], list(commands.deploy_service(PROJECT, service)))
            self.assertEqual(services[service]["labels"], names.LABELS)
        self.assertEqual(definitions["sql_instance"]["create_command"], list(commands.create_sql_instance(PROJECT)))
        self.assertEqual({item["name"] for item in definitions["secrets"]}, set(names.ALL_SECRETS))
        self.assertEqual(
            [item["name"] for item in definitions["cloud_build_buckets"]],
            [f"{PROJECT}_cloudbuild", "{project-number}-us-central1-cloudbuild-logs"],
        )
        self.assertEqual(render.definitions()["project"], render.PROJECT_PLACEHOLDER)

    def test_render_only_needs_neither_git_nor_gcloud_and_works_on_an_extracted_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            extracted = base / "extracted"
            shutil.copytree(
                DEPLOY_ROOT, extracted / "deploy", ignore=shutil.ignore_patterns("__pycache__", "local-secrets")
            )
            tools = base / "tools"
            tools.mkdir()
            marker = base / "called.txt"
            for tool in ("git", "gcloud", "uv", "docker"):
                script = tools / tool
                script.write_text(f'#!/bin/sh\necho "{tool}" >> "{marker}"\nexit 1\n', encoding="ascii")
                script.chmod(script.stat().st_mode | stat.S_IXUSR)
            environment = {"PATH": str(tools), "PYTHONDONTWRITEBYTECODE": "1"}
            for extra in ([], ["--project", PROJECT]):
                with self.subTest(arguments=extra):
                    completed = subprocess.run(
                        [sys.executable, "-m", "deploy.cloud.deploy", "--render-only", *extra],
                        cwd=extracted,
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=120,
                    )
                    self.assertEqual(completed.returncode, 0, completed.stderr)
                    definitions = json.loads(completed.stdout)
                    self.assertEqual(definitions["schema"], render.SCHEMA)
                    self.assertEqual(len(definitions["cloud_run_services"]), 3)
            self.assertFalse(marker.exists(), "render-only ran an external tool")
            self.assertFalse((extracted / ".git").exists())
            self.assertFalse((extracted / "src").exists())

    def test_render_only_refuses_the_live_flags(self) -> None:
        for flags in (["--live"], ["--record", "x.json"]):
            with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                deploy.main(["--render-only", *flags], runner=FakeRunner())


if __name__ == "__main__":
    unittest.main()
