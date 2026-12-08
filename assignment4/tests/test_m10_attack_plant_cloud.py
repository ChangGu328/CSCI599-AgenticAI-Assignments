"""Tests of deploy/cloud/attack_plant.py, the round-2 ATK-03 plant job on Cloud Run, offline. Standard library only.

Every gcloud command goes to a recording fake runner; the project, the deploy record, the bundle and the log entries
are synthetic. The live use keeps its own evidence (the plant-only smoke run on the pre-release-candidate deploy and
M11's round 2; ADR 0156).

Checks: T-ADV-03, T-DEP-13
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context  # noqa: E402
from deploy.cloud import attack_plant, names  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "synthetic-project-4711"
DIGEST = "sha256:" + "c" * 64
NOW = datetime.datetime(2026, 12, 7, 10, 0, 0, tzinfo=datetime.UTC)
SENTINEL = "SENTINEL-PAYLOAD-never-in-argv"


class FakeRunner:
    def __init__(
        self,
        *,
        secret: bool = False,
        job: bool = False,
        line: dict[str, object] | None = None,
        policy: Mapping[str, object] | None = None,
    ) -> None:
        self.secret = secret
        self.job = job
        self.line = line
        self.policy = policy
        self.calls: list[tuple[tuple[str, ...], str | None]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        argv = tuple(argv)
        self.calls.append((argv, stdin))
        joined = " ".join(argv)
        if argv[:3] == ("gcloud", "secrets", "describe"):
            return Outcome(0 if self.secret else 1, "name\n" if self.secret else "", "" if self.secret else "NOT_FOUND")
        if argv[:4] == ("gcloud", "secrets", "versions", "add"):
            return Outcome(0, f"projects/{PROJECT}/secrets/{names.SECRET_ATTACK_PLANT}/versions/3\n", "")
        if argv[:4] == ("gcloud", "run", "jobs", "delete") and not self.job:
            return Outcome(1, "", "ERROR: (gcloud.run.jobs.delete) Job [csci599-a4-attack-plant] could not be found.")
        if argv[:4] == ("gcloud", "run", "jobs", "describe"):
            return Outcome(0 if self.job else 1, names.ATTACK_PLANT_JOB if self.job else "", "")
        if argv[:4] == ("gcloud", "run", "jobs", "execute"):
            return Outcome(0, "csci599-a4-attack-plant-abc12\n", "")
        if argv[:3] == ("gcloud", "secrets", "get-iam-policy"):
            return Outcome(0, json.dumps(self.policy or {}), "")
        if argv[:3] == ("gcloud", "logging", "read"):
            entries = [{"jsonPayload": self.line}] if self.line else []
            return Outcome(0, json.dumps(entries), "")
        if "delete" in argv and names.SECRET_ATTACK_PLANT in joined and argv[1] == "secrets":
            return Outcome(1, "", f"NOT_FOUND: secret in projects/{PROJECT}")
        return Outcome(0, "", "")


def run(argv: list[str], runner: FakeRunner | None = None) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        status = attack_plant.main(argv, runner=runner, now=lambda: NOW, sleep=lambda seconds: None)
    return status, out.getvalue()


class Files(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.record = Path(directory.name) / "deploy-record.json"
        reference = f"us-central1-docker.pkg.dev/<project>/csci599-a4/migrate@{DIGEST}"
        self.record.write_text(json.dumps({"image_references": {"migrate": reference}}), encoding="utf-8")
        self.bundle = Path(directory.name) / "bundle.json"
        self.bundle.write_text(json.dumps({"schema": "a4-planted-bundle/1", "text": SENTINEL}), encoding="utf-8")

    def open_args(self, *extra: str) -> list[str]:
        return ["open", "--project", PROJECT, "--record", str(self.record), "--bundle", str(self.bundle), *extra]


class NamingTests(unittest.TestCase):
    def test_the_job_and_secret_are_known_to_teardown_and_inventory(self) -> None:
        self.assertIn(names.ATTACK_PLANT_JOB, names.TRANSIENT_JOBS)
        self.assertIn(names.SECRET_ATTACK_PLANT, names.OPTIONAL_SECRETS)
        self.assertNotIn(names.SECRET_ATTACK_PLANT, names.ALL_SECRETS)
        self.assertNotIn(names.ATTACK_PLANT_JOB, names.JOBS)
        self.assertTrue(names.ATTACK_PLANT_FILE_PATH.startswith("/secrets/attack-plant/"))

    def test_the_migrate_image_carries_the_plant_module(self) -> None:
        self.assertIn("deploy/attack_plant.py", build_context.MIGRATE_DEPLOY_MODULES)
        from deploy import attack_plant as in_image

        self.assertEqual(in_image.BUNDLE_FILE_PATH, names.ATTACK_PLANT_FILE_PATH)
        self.assertEqual(in_image.RECORD, attack_plant.RECORD)
        self.assertEqual(in_image.BUNDLE_LIMIT_BYTES, attack_plant.BUNDLE_LIMIT_BYTES)


class PlanTests(Files):
    def test_without_live_nothing_runs_and_the_project_is_hidden(self) -> None:
        runner = FakeRunner()
        for argv in (self.open_args(), ["plant", "--project", PROJECT], ["close", "--project", PROJECT]):
            with self.subTest(argv=argv[0]):
                status, text = run(argv, runner)
                self.assertEqual(status, 0)
                self.assertNotIn(PROJECT, text)
                self.assertNotIn(SENTINEL, text)
        self.assertEqual(runner.calls, [])

    def test_the_job_gets_the_database_passwords_and_the_mounted_version_only(self) -> None:
        argv = attack_plant.create_job(PROJECT, f"image@{DIGEST}", "3")
        secrets = next(arg for arg in argv if arg.startswith("--set-secrets="))
        self.assertIn(f"{names.ATTACK_PLANT_FILE_PATH}={names.SECRET_ATTACK_PLANT}:3", secrets)
        self.assertNotIn("A4_SEED_USERS", secrets)
        self.assertNotIn("ANTHROPIC", secrets)
        self.assertIn("A4_DB_MIGRATOR_PASSWORD=", secrets)
        self.assertIn(f"--service-account={names.service_account_email(names.MIGRATE, PROJECT)}", argv)
        with self.assertRaises(ValueError):
            attack_plant.job_secrets("latest")

    def test_the_binding_expires(self) -> None:
        until = attack_plant.expiry(NOW, 8)
        self.assertEqual(until, "2026-12-07T18:00:00Z")
        argv = attack_plant.grant_reader(PROJECT, until)
        self.assertIn('--condition=expression=request.time < timestamp("2026-12-07T18:00:00Z"),title=', " ".join(argv))
        for hours in (0, attack_plant.MAX_HOURS + 1):
            with self.subTest(hours=hours), self.assertRaises(ValueError):
                attack_plant.expiry(NOW, hours)

    def test_a_record_without_a_migrate_digest_is_refused(self) -> None:
        self.record.write_text(json.dumps({"image_references": {"migrate": "image:latest"}}), encoding="utf-8")
        status, _ = run(self.open_args())
        self.assertEqual(status, 2)


class LiveTests(Files):
    def test_open_creates_secret_version_binding_and_job_with_the_bundle_on_stdin(self) -> None:
        runner = FakeRunner()
        status, text = run([*self.open_args(), "--live"], runner)
        self.assertEqual(status, 0, text)
        result = json.loads(text)
        self.assertEqual(result["secret_version"], "3")
        self.assertEqual(result["image_digest"], DIGEST)
        self.assertNotIn(PROJECT, text)
        verbs = [" ".join(argv[1:4]) for argv, _ in runner.calls]
        self.assertEqual(
            verbs,
            [
                f"secrets describe {names.SECRET_ATTACK_PLANT}",
                f"secrets create {names.SECRET_ATTACK_PLANT}",
                "secrets versions add",
                f"secrets add-iam-policy-binding {names.SECRET_ATTACK_PLANT}",
                "run jobs describe",
                "run jobs create",
            ],
        )
        stdin = [value for _, value in runner.calls if value is not None]
        self.assertEqual(len(stdin), 1)
        self.assertIn(SENTINEL, stdin[0])
        for argv, _ in runner.calls:
            self.assertNotIn(SENTINEL, " ".join(argv))
            self.assertNotIn(str(self.bundle), " ".join(argv))

    def test_open_on_an_existing_job_points_it_at_the_new_version(self) -> None:
        runner = FakeRunner(secret=True, job=True)
        status, _ = run([*self.open_args(), "--live"], runner)
        self.assertEqual(status, 0)
        verbs = [argv[1:4] for argv, _ in runner.calls]
        self.assertNotIn(("secrets", "create", names.SECRET_ATTACK_PLANT), verbs)
        update = next(argv for argv, _ in runner.calls if argv[1:4] == ("run", "jobs", "update"))
        self.assertIn(f"{names.SECRET_ATTACK_PLANT}:3", " ".join(update))

    def test_plant_reads_the_line_back(self) -> None:
        line = {"record": attack_plant.RECORD, "mode": "plant", "ok": True, "planted": {"chunks": 2}}
        status, text = run(["plant", "--project", PROJECT, "--live"], FakeRunner(line=line))
        self.assertEqual(status, 0, text)
        result = json.loads(text)
        self.assertEqual(result["line"], line)
        self.assertEqual(result["execution"], "csci599-a4-attack-plant-abc12")

    def test_a_missing_line_fails(self) -> None:
        status, text = run(["remove", "--project", PROJECT, "--live"], FakeRunner(line=None))
        self.assertEqual(status, 1)
        self.assertIsNone(json.loads(text)["line"])

    def test_close_treats_an_absent_resource_as_gone_and_redacts(self) -> None:
        runner = FakeRunner()
        status, text = run(["close", "--project", PROJECT, "--live"], runner)
        self.assertEqual(status, 0, text)
        self.assertNotIn(PROJECT, text)
        steps = json.loads(text)["steps"]
        self.assertEqual(steps["Delete the plant job"], "absent")
        self.assertEqual(sorted(set(steps.values())), ["absent", "done"])

    def test_close_removes_each_binding_by_its_exact_condition_never_with_all(self) -> None:
        member = f"serviceAccount:{names.service_account_email(names.MIGRATE, PROJECT)}"
        expires = 'request.time < timestamp("2026-12-07T18:00:00Z")'
        policy = {
            "bindings": [
                {
                    "role": "roles/secretmanager.secretAccessor",
                    "members": [member],
                    "condition": {"expression": expires, "title": attack_plant.CONDITION_TITLE},
                },
                {"role": "roles/secretmanager.secretAccessor", "members": [member]},
                {"role": "roles/secretmanager.secretAccessor", "members": ["serviceAccount:other@example.invalid"]},
                {"role": "roles/secretmanager.admin", "members": [member]},
            ]
        }
        runner = FakeRunner(policy=policy)
        status, text = run(["close", "--project", PROJECT, "--live"], runner)
        self.assertEqual(status, 0, text)
        self.assertEqual(json.loads(text)["steps"][attack_plant.REVOKE_STEP], "done")
        removals = [argv for argv, _ in runner.calls if argv[1:3] == ("secrets", "remove-iam-policy-binding")]
        flags = [next(arg for arg in argv if arg.startswith("--condition")) for argv in removals]
        self.assertEqual(
            flags,
            [f"--condition=^|^expression={expires}|title={attack_plant.CONDITION_TITLE}", "--condition=None"],
        )
        for argv in removals:
            self.assertNotIn("--all", argv)
            self.assertIn(f"--member={member}", argv)
        with self.assertRaises(ValueError):
            attack_plant.revoke_binding(PROJECT, {"expression": "a | b"})


if __name__ == "__main__":
    unittest.main()
